"""GRC Platformu'na kontrol sonucu ve kanıt teslimi (A1.5, F2-08, ADR-0061).

Görev çalışanının tek etkin örneğinde çalışır (ADR-0057): aynı teslim iki örnekten gitmez. Makine anahtarı yalnızca
burada, dosyadan okunur (``EVREN_GRC_API_KEY_FILE``); API GRC'ye bağlanmaz.

Her turda:

1. **GRC kontrol listesi** (saatte bir): GRC'deki etkin otomatik kontroller ``gov.grc_control``'e yazılır; panelde
   seçim listesidir. Listeden düşen kontrol ``present = false`` olur ve bağı panelde uyarı verir.
2. **Değerlendirme:** zamanı gelen etkin bağlar (sıklık veya "şimdi gönder" isteği) ``evren_core.controls`` ile
   değerlendirilir. Sonuç değiştirilemez kanıt anlık görüntüsü olarak sabitlenir (``insight.evidence_snapshot``,
   ``grc_control``), GRC gövdesi oluşturulup ``gov.grc_delivery``'ye yazılır. Kampanya çalışması bir kez gider.
3. **Teslim:** bekleyen teslimler sırayla gönderilir: önce kanıt dosyası (GRC özeti Evren özetiyle karşılaştırılır),
   sonra kontrol sonucu. İki istek de işlem anahtarı taşır; yanıt kaybolursa yeniden deneme ikinci kayıt üretmez.
   Geçici hatada üstel geri çekilme (en çok 10 deneme); kalıcı hata (kontrol otomatik değil, içerik çakışması, özet
   uyuşmazlığı) "reddedildi" olur ve panelde nedeniyle görünür.
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from evren_core import controls
from evren_core.connectors.http import HttpError
from evren_core.grc import (
    MAX_ATTEMPTS,
    GrcClient,
    GrcSimulator,
    Outcome,
    backoff,
    classify,
    content_sha256,
    due,
    evidence_upload,
    execution_body,
    idempotency_key,
    snapshot_content,
)
from evren_core.metadata import Metadata

__all__ = ["ACTOR", "GrcExporter"]

log = logging.getLogger("evren.governance.grc")
ACTOR = "evren:grc-aktarimi"
REFRESH_SECONDS = 3600


class GrcExporter:
    def __init__(self, metadata: Metadata, *, client: GrcClient | None, mode: str, public_url: str | None,
                 simulator: GrcSimulator | None = None, batch: int = 50,
                 frozen_controls: frozenset[str] = frozenset()) -> None:
        self.md = metadata
        self.frozen_controls = frozen_controls  # devredilen modülün kontrolü gönderilmez (O1, ADR-0096)
        self.client = client
        self.mode = mode
        self.public_url = public_url
        self.simulator = simulator
        self.batch = batch
        # hiç okunmadı: ilk tur makinenin açık kalma süresinden (time.monotonic) bağımsız çalışsın
        self._refreshed = float("-inf")
        self._ref_refreshed = float("-inf")
        self._exc_refreshed = float("-inf")
        self._ai_refreshed = float("-inf")

    @classmethod
    def from_config(cls, config: Any, metadata: Metadata) -> GrcExporter:
        frozen = config.handover.frozen_controls()
        if config.grc_simulate:
            sim = GrcSimulator()
            client = GrcClient("https://grc.simulator", key=sim.api_key, transport=sim)
            return cls(metadata, client=client, mode="simülatör", public_url=config.public_url, simulator=sim,
                       frozen_controls=frozen)
        if config.grc_url:
            client = GrcClient(config.grc_url, key_file=config.grc_key_file, ca_file=config.grc_ca_file,
                               allow_http=config.grc_allow_http)
            return cls(metadata, client=client, mode="açık", public_url=config.public_url, frozen_controls=frozen)
        return cls(metadata, client=None, mode="kapalı", public_url=config.public_url, frozen_controls=frozen)

    # ------------------------------------------------------------------ tur
    def cycle(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        if self.client is None:
            return
        try:
            self.refresh_controls(conn)
            self.refresh_reference(conn)
            self.refresh_exceptions(conn, totals)
            self.refresh_ai_systems(conn)
            self.enqueue(conn, totals)
            self.send(conn, totals)
        except psycopg.Error:
            raise
        except Exception as exc:  # GRC sorunu görev akışını durdurmaz; tür adı yeter (sır yok)
            log.warning("GRC aktarımı turu yarıda kaldı: %s", type(exc).__name__)
            totals["grc_failed"] = totals.get("grc_failed", 0) + 1

    def refresh_controls(self, conn: psycopg.Connection[Any], *, force: bool = False) -> int:
        """GRC'deki etkin otomatik kontrolleri okur (saatte bir). Hata olursa önceki liste kalır."""
        if not force and time.monotonic() - self._refreshed < REFRESH_SECONDS:
            return 0
        assert self.client is not None
        try:
            items = self.client.automatic_controls()
        except HttpError as exc:
            log.warning("GRC kontrol listesi okunamadı: %s", exc)
            return 0
        self._refreshed = time.monotonic()
        with conn.transaction():
            for c in items:
                conn.execute("""INSERT INTO gov.grc_control (id, code, name, frequency, criticality, present, seen_at)
                                VALUES (%(id)s, %(code)s, %(name)s, %(frequency)s, %(criticality)s, true, now())
                                ON CONFLICT (id) DO UPDATE SET code = EXCLUDED.code, name = EXCLUDED.name,
                                    frequency = EXCLUDED.frequency, criticality = EXCLUDED.criticality,
                                    present = true, seen_at = now()""", c)
            conn.execute("UPDATE gov.grc_control SET present = false WHERE present AND NOT (id = ANY(%s))",
                         ([c["id"] for c in items],))
        return len(items)

    def refresh_reference(self, conn: psycopg.Connection[Any], *, force: bool = False) -> int:
        """GRC'deki tedarikçi ve sözleşme kodlarını Evren'deki salt okunur yansımaya yazar (saatte bir; Z1.6b). Hak
        girişinde kodlar buna karşı denetlenir. Okuma başarısızsa ya da GRC boş dönerse önceki yansıma korunur."""
        if not force and time.monotonic() - self._ref_refreshed < REFRESH_SECONDS:
            return 0
        assert self.client is not None
        try:
            suppliers, contracts = self.client.reference()
        except HttpError as exc:
            log.warning("GRC tedarikçi ve sözleşme listesi okunamadı: %s", exc)
            conn.execute("UPDATE sam.grc_sync SET tried_at = now(), error = %s", (str(exc)[:200],))
            return 0
        self._ref_refreshed = time.monotonic()
        had = conn.execute("SELECT suppliers + contracts FROM sam.grc_sync").fetchone()[0]
        if not suppliers and not contracts and had:
            conn.execute("UPDATE sam.grc_sync SET tried_at = now(), error = %s",
                         ("GRC Platformu boş liste döndü; önceki yansıma korundu.",))
            return 0
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM sam.grc_contract")
            cur.execute("DELETE FROM sam.grc_supplier")
            cur.executemany("INSERT INTO sam.grc_supplier (code, name, status, tier) "
                            "VALUES (%(code)s, %(name)s, %(status)s, %(tier)s) ON CONFLICT DO NOTHING", suppliers)
            cur.executemany("""INSERT INTO sam.grc_contract (code, supplier, title, start_date, end_date, notice_days, status)
                               VALUES (%(code)s, %(supplier)s, %(title)s, %(start_date)s, %(end_date)s, %(notice_days)s,
                                       %(status)s) ON CONFLICT DO NOTHING""", contracts)
            cur.execute("UPDATE sam.grc_sync SET synced_at = now(), tried_at = now(), suppliers = %s, contracts = %s, "
                        "error = NULL", (len(suppliers), len(contracts)))
        return len(suppliers) + len(contracts)

    def refresh_exceptions(self, conn: psycopg.Connection[Any], totals: dict[str, int] | None = None, *,
                           force: bool = False) -> int:
        """GRC'deki politika istisnalarını salt okunur yansımaya yazar (saatte bir; C1.7, ADR-0088). Ardından GRC'de
        onayı kalkan (süresi dolan, geri alınan, silinen) ya da bitişi geçen istisnaya dayanan Evren istisnası
        kalkar: bulgu yeniden açılır, kural bir sonraki değerlendirmede sorumluya görev açar. Okuma başarısızsa
        (GRC makine anahtarına bu kaynağı açmamışsa 403) yansıma ve istisnalar olduğu gibi kalır; neden durum
        satırına yazılır. GRC boş liste dönerse önceki yansıma korunur (yanlışlıkla toplu yeniden açma olmasın)."""
        if not force and time.monotonic() - self._exc_refreshed < REFRESH_SECONDS:
            return 0
        assert self.client is not None
        try:
            items = self.client.policy_exceptions()
        except HttpError as exc:
            reason = ("GRC Platformu makine anahtarına politika istisnalarını açmıyor (403); istisna kodları yalnız "
                      "biçimce denetleniyor.") if exc.status == 403 else str(exc)[:200]
            log.warning("GRC politika istisnaları okunamadı: %s", reason)
            conn.execute("UPDATE gov.grc_exception_sync SET tried_at = now(), error = %s", (reason,))
            self._exc_refreshed = time.monotonic()
            return 0
        self._exc_refreshed = time.monotonic()
        had = conn.execute("SELECT items FROM gov.grc_exception_sync").fetchone()[0]
        if not items and had:
            conn.execute("UPDATE gov.grc_exception_sync SET tried_at = now(), error = %s",
                         ("GRC Platformu boş istisna listesi döndü; önceki yansıma korundu.",))
            return 0
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM gov.grc_exception")
            cur.executemany("""INSERT INTO gov.grc_exception (code, title, control_id, risk_level, start_date, end_date,
                                                             status)
                               VALUES (%(code)s, %(title)s, %(control_id)s, %(risk_level)s, %(start_date)s,
                                       %(end_date)s, %(status)s) ON CONFLICT DO NOTHING""", items)
            cur.execute("UPDATE gov.grc_exception_sync SET synced_at = now(), tried_at = now(), items = %s, "
                        "error = NULL", (len(items),))
            reopened = cur.execute(
                """UPDATE insight.finding f SET state = 'open', triage = false
                    WHERE f.state = 'excepted' AND f.grc_exception IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM gov.grc_exception e WHERE e.code = f.grc_exception
                                         AND e.status = 'approved' AND (e.end_date IS NULL OR e.end_date >= current_date))
                RETURNING f.sys_id""").fetchall()
        if reopened:
            log.info("GRC istisnası kalkan %d bulgu yeniden açıldı", len(reopened))
            if totals is not None:
                totals["grc_exception_reopened"] = totals.get("grc_exception_reopened", 0) + len(reopened)
        return len(items)

    def refresh_ai_systems(self, conn: psycopg.Connection[Any], *, force: bool = False) -> int:
        """GRC'deki yapay zekâ sistemleri envanterini salt okunur yansımaya yazar (saatte bir; G1, ADR-0107). Yapay
        zekâ kapısı GRC'ye bağlı kullanımda risk sınıfını, yaşam döngüsünü ve gözden geçirme tarihini buradan okur.
        Okuma başarısızsa (GRC bu kaynağı makine anahtarına açmamışsa 403) yansıma olduğu gibi kalır, neden durum
        satırına yazılır; yansıma hiç yoksa ya da yedi günden eskiyse kapı yerel etki değerlendirmesine bakar. GRC boş
        liste dönerse önceki yansıma korunur (yanlışlıkla bütün kullanımlar kapanmasın)."""
        if not force and time.monotonic() - self._ai_refreshed < REFRESH_SECONDS:
            return 0
        assert self.client is not None
        self._ai_refreshed = time.monotonic()
        try:
            items = self.client.ai_systems()
        except HttpError as exc:
            reason = ("GRC Platformu makine anahtarına yapay zekâ sistemleri envanterini açmıyor (403); kapı yerel etki "
                      "değerlendirmesine bakıyor.") if exc.status == 403 else str(exc)[:200]
            log.warning("GRC yapay zekâ sistemleri okunamadı: %s", reason)
            conn.execute("UPDATE gov.grc_ai_sync SET tried_at = now(), error = %s", (reason,))
            return 0
        had = conn.execute("SELECT items FROM gov.grc_ai_sync").fetchone()[0]
        if not items and had:
            conn.execute("UPDATE gov.grc_ai_sync SET tried_at = now(), error = %s",
                         ("GRC Platformu boş yapay zekâ envanteri döndü; önceki yansıma korundu.",))
            return 0
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM gov.grc_ai_system")
            cur.executemany("""INSERT INTO gov.grc_ai_system (code, name, lifecycle, risk_class, review_date,
                                                             last_evaluated_on, human_oversight)
                               VALUES (%(code)s, %(name)s, %(lifecycle)s, %(risk_class)s, %(review_date)s,
                                       %(last_evaluated_on)s, %(human_oversight)s) ON CONFLICT DO NOTHING""", items)
            cur.execute("UPDATE gov.grc_ai_sync SET synced_at = now(), tried_at = now(), items = %s, error = NULL",
                        (len(items),))
        return len(items)

    def enqueue(self, conn: psycopg.Connection[Any], totals: dict[str, int], *,
                now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        links = conn.execute("""SELECT sys_id, control, grc_control_id, grc_control_label, frequency, last_sent_at,
                                       send_requested_at, send_requested_by
                                  FROM gov.grc_link WHERE state = 'active' ORDER BY control""").fetchall()
        states = controls.breaker_states(conn)
        made = 0
        for sys_id, key, grc_id, label, frequency, last_sent, requested_at, requested_by in links:
            if key in self.frozen_controls:
                continue  # devredilen modülün kontrolü (ör. CMDB-07): sonucu GRC kendi üretir
            manual = requested_at is not None
            if not manual and not due(frequency, last_sent, now):
                continue
            with conn.transaction():
                # Bağ satırı kilitlenir ve yeniden okunur: aynı anda çalışan ikinci bir değerlendirme (tek etkin örnek
                # kilidi dışında) aynı istek için ikinci teslim açmaz (önizlemede bulundu)
                fresh = conn.execute("""SELECT frequency, last_sent_at, send_requested_at, send_requested_by
                                          FROM gov.grc_link WHERE sys_id = %s AND state = 'active'
                                           FOR UPDATE SKIP LOCKED""", (sys_id,)).fetchone()
                if fresh is None:
                    continue
                frequency, last_sent, requested_at, requested_by = fresh
                manual = requested_at is not None
                if not manual and not due(frequency, last_sent, now):
                    continue
                # Bekleyen teslim varken yenisi açılmaz (GRC erişilemezken birikmesin); istek o teslimle karşılanır
                if conn.execute("SELECT 1 FROM gov.grc_delivery WHERE link = %s AND state = 'pending'",
                                (sys_id,)).fetchone():
                    self._clear_request(conn, sys_id, manual)
                    continue
                result = controls.evaluate(conn, self.md, key, states=states, now=now)
                if result is None:  # kural çalışmamış veya kampanya çalışması sonuçlanmamış: gidecek sonuç yok
                    self._clear_request(conn, sys_id, manual)
                    continue
                if result.period and conn.execute("SELECT 1 FROM gov.grc_delivery WHERE link = %s AND period = %s",
                                                  (sys_id, result.period)).fetchone():
                    self._clear_request(conn, sys_id, manual)  # bu kampanya çalışması zaten gitti
                    continue
                content = snapshot_content(result, grc_control_id=grc_id, grc_control_label=label)
                sha = content_sha256(content)
                snapshot = conn.execute(
                    """INSERT INTO insight.evidence_snapshot (kind, generated_by, collection_status, content,
                                                              content_sha256, note)
                       VALUES ('grc_control', %s, %s, %s, %s, %s) RETURNING sys_id""",
                    (ACTOR, result.provenance.get("collection_status", "complete"), Jsonb(content), sha,
                     f"GRC Platformu kontrolü {grc_id} için {result.id}")).fetchone()[0]
                body = execution_body(result, grc_control_id=grc_id, snapshot_id=snapshot, sha=sha, evidence_id=None,
                                      executed_at=now, evren_url=self.public_url)
                conn.execute("""INSERT INTO gov.grc_delivery (link, control, grc_control_id, period, trigger,
                                                              requested_by, snapshot, sha256, status, sample_size,
                                                              exceptions, body)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                             (sys_id, key, grc_id, result.period,
                              "manual" if manual else ("run" if result.period else "schedule"),
                              requested_by if manual else None, snapshot, sha, body["status"],
                              body.get("sample_size"), body["exceptions"], Jsonb(body)))
                conn.execute("""UPDATE gov.grc_link SET last_sent_at = %s, last_period = COALESCE(%s, last_period),
                                       send_requested_at = NULL, send_requested_by = NULL WHERE sys_id = %s""",
                             (now, result.period, sys_id))
                made += 1
        totals["grc_enqueued"] = totals.get("grc_enqueued", 0) + made
        return made

    @staticmethod
    def _clear_request(conn: psycopg.Connection[Any], link: str, manual: bool) -> None:
        if manual:
            conn.execute("UPDATE gov.grc_link SET send_requested_at = NULL, send_requested_by = NULL "
                         "WHERE sys_id = %s", (link,))

    def send(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> int:
        rows = conn.execute("""SELECT id FROM gov.grc_delivery WHERE state = 'pending' AND next_attempt_at <= now()
                                ORDER BY id LIMIT %s""", (self.batch,)).fetchall()
        sent = 0
        for (did,) in rows:
            with conn.transaction():
                state = self.deliver_one(conn, did)
            sent += state == "sent"
            key = {"sent": "grc_sent", "rejected": "grc_rejected"}.get(state, "grc_retry")
            totals[key] = totals.get(key, 0) + 1
        return sent

    def deliver_one(self, conn: psycopg.Connection[Any], did: int) -> str:
        assert self.client is not None
        row = conn.execute("""SELECT d.state, d.attempts, d.grc_control_id, d.sha256, d.body, d.grc_evidence_id,
                                     s.sys_id, s.content, s.content_sha256
                                FROM gov.grc_delivery d JOIN insight.evidence_snapshot s ON s.sys_id = d.snapshot
                               WHERE d.id = %s FOR UPDATE OF d SKIP LOCKED""", (did,)).fetchone()
        if row is None or row[0] != "pending":
            return "skipped"
        _state, attempts, grc_id, sha, body, evidence_id, snap_id, content, snap_sha = row
        # Kurcalanmış kanıt gönderilmez: içerik kayıtlı özetle ve teslimdeki özetle aynı olmalı
        if content_sha256(content) != snap_sha or snap_sha != sha:
            return self._finish(conn, did, attempts, Outcome(
                "rejected", "Kanıt içeriği kayıtlı özetle uyuşmuyor; gönderilmedi (kurcalanmış olabilir)"))
        try:
            if evidence_id is None:
                upload = evidence_upload(content, snapshot_id=snap_id, sha=sha, grc_control_id=grc_id,
                                         evren_url=self.public_url)
                status, payload = self.client.upload_evidence(upload, idempotency_key("ev", did, sha))
                out = classify(status, payload)
                if out.state != "ok":
                    return self._finish(conn, did, attempts, out, stage="Kanıt dosyası")
                grc_sha = payload.get("sha256") if isinstance(payload, dict) else None
                if grc_sha != sha:
                    return self._finish(conn, did, attempts, Outcome(
                        "rejected", "GRC'deki kanıt dosyasının özeti Evren'dekiyle uyuşmuyor"))
                evidence_id = out.record_id
                conn.execute("UPDATE gov.grc_delivery SET grc_evidence_id = %s, grc_evidence_sha256 = %s "
                             "WHERE id = %s", (evidence_id, grc_sha, did))
            full = {**body, "evidence_ids": [evidence_id]} if evidence_id is not None else dict(body)
            status, payload = self.client.record_execution(
                full, idempotency_key("ex", did, content_sha256(full)))
            return self._finish(conn, did, attempts, classify(status, payload))
        except HttpError as exc:
            return self._finish(conn, did, attempts, Outcome("retry", f"GRC Platformu'na ulaşılamadı: {exc}"[:300]))
        except ValueError as exc:
            return self._finish(conn, did, attempts, Outcome("rejected", str(exc)[:300]))

    @staticmethod
    def _finish(conn: psycopg.Connection[Any], did: int, attempts: int, out: Outcome, *, stage: str = "") -> str:
        msg = f"{stage}: {out.message}" if stage else out.message
        if out.state == "ok":
            conn.execute("""UPDATE gov.grc_delivery SET state = 'sent', grc_execution_id = %s, grc_finding_id = %s,
                                   replayed = %s, sent_at = now(), last_error = NULL, attempts = attempts + 1
                             WHERE id = %s""", (out.record_id or 0, out.finding_id, out.replayed, did))
            return "sent"
        if out.state == "retry" and attempts + 1 < MAX_ATTEMPTS:
            conn.execute("""UPDATE gov.grc_delivery SET attempts = attempts + 1, next_attempt_at = now() + %s,
                                   last_error = %s WHERE id = %s""", (backoff(attempts + 1), msg[:300], did))
            log.warning("GRC teslimi %s yeniden denenecek: %s", did, msg)
            return "retry"
        if out.state == "retry":
            msg = f"{MAX_ATTEMPTS} denemede gönderilemedi: {msg}"
        conn.execute("UPDATE gov.grc_delivery SET state = 'rejected', attempts = attempts + 1, last_error = %s "
                     "WHERE id = %s", (msg[:300], did))
        log.warning("GRC teslimi %s reddedildi: %s", did, msg)
        return "rejected"

    def stats(self, conn: psycopg.Connection[Any]) -> dict[str, Any]:
        row = conn.execute("""SELECT count(*) FILTER (WHERE state = 'pending'),
                                     count(*) FILTER (WHERE state = 'rejected' AND created_at > now() - interval '7 days'),
                                     max(sent_at)
                                FROM gov.grc_delivery""").fetchone()
        return {"mode": self.mode, "pending": row[0], "rejected_7d": row[1],
                "last_sent_at": row[2].isoformat() if row[2] else None}

