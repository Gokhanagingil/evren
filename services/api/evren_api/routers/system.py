"""Sistem durumu (U8.1, ADR-0032): veritabanı, göçler, Kafka, OpenSearch, servis nabızları, olay yayını, kuyruklar ve
kaynak çalışmaları tek yanıtta.

Her bileşen ``ok`` (çalışıyor), ``warn`` (dikkat), ``bad`` (sorun var) veya ``off`` (bu kurulumda yok) durumundadır ve
durumun gerekçesi Türkçe yazılır. Kafka'ya API bağlanmaz: Kafka'nın durumu onu kullanan servislerin nabız
ayrıntısından (alım geçidi, alım tüketicisi, dizinleyici) okunur. Yalnızca ``platform`` okuma izni olan görür: yanıt iç
ayrıntı taşır (sürümler, bağlantı sayıları, kuyruklar); sır veya bağlantı bilgisi taşımaz.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends

from evren_core import backup as bk
from evren_core import retention as rt
from evren_core import webhooks as wh
from evren_core.opensearch_client import OpenSearchError
from evren_core.search import ALIAS
from evren_core.share import CONTRACT_VERSION, consumers_view

from ..config import REPO_ROOT
from ..deps import Ctx, context
from .audit import SEAL_LAG

router = APIRouter(prefix="/api/v1", tags=["system"])

STATE_TR = {"ok": "Çalışıyor", "warn": "Dikkat", "bad": "Sorun var", "off": "Bu kurulumda yok"}
SEVERITY = {"off": 0, "ok": 1, "warn": 2, "bad": 3}
#: Servis türü → (etiket, işlenen sayının adı, başarısızın adı)
SERVICES = {
    "requests": ("Uzlaştırıcı çalışanı", "Uygulanan istek", "Başarısız istek"),
    "ingest": ("Alım tüketicisi (Kafka → uzlaştırıcı)", "İşlenen kayıt", "DLQ'ya giden kayıt"),
    "indexer": ("Arama dizinleyicisi", "Dizinlenen CI", "Başarısız toplu yazım"),
    "connector": ("Bağlayıcı çalıştırıcı", "Tamamlanan çalışma", "Başarısız çalışma"),
    "gateway": ("Alım geçidi", "Kabul edilen kayıt", "Kafka teslim hatası"),
    "governance": ("Görev çalışanı (görevler, uyarılar, bildirimler)", "Teslim edilen görev", "Teslim hatası"),
    "sn_sync": ("ServiceNow replikası (sn-sync)", "Gönderilen CI", "Başarısız tur"),
}
#: Kafka tüketici gecikmesi bu sayıyı aşarsa dikkat (kayıt)
LAG_WARN = 10_000
#: Yayımlanmamış en eski olayın yaşı (dakika): dikkat / sorun
OUTBOX_WARN_MIN, OUTBOX_BAD_MIN = 5, 60


def _component(cid: str, label: str, state: str, summary: str, items: list[tuple[str, Any]] | None = None,
               note: str | None = None) -> dict[str, Any]:
    return {"id": cid, "label": label, "state": state, "state_label": STATE_TR[state], "summary": summary,
            "items": [{"label": k, "value": v} for k, v in (items or []) if v is not None], "note": note}


def _ago(ts: datetime | None, now: datetime) -> str | None:
    if ts is None:
        return None
    s = max(int((now - ts).total_seconds()), 0)
    if s < 90:
        return f"{s} sn önce"
    if s < 5400:
        return f"{s // 60} dk önce"
    if s < 172800:
        return f"{s // 3600} sa önce"
    return f"{s // 86400} gün önce"


def _num(n: int | float) -> str:
    return f"{int(n):,}".replace(",", ".")


def _mb(size: int | float) -> str:
    """Megabayt, Türkçe ondalık virgülüyle (ör. 106,3 MB)."""
    return f"{size / 1048576:.1f}".replace(".", ",") + " MB"


def _database(cur: Any, now: datetime) -> dict[str, Any]:
    cur.execute("""SELECT split_part(current_setting('server_version'), ' ', 1), pg_database_size(current_database()),
                          (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()),
                          current_setting('max_connections')::int, pg_postmaster_start_time()""")
    version, size, conns, max_conns, started = cur.fetchone()
    ratio = conns / max_conns if max_conns else 0
    state = "warn" if ratio >= 0.8 else "ok"
    return _component("database", "Veritabanı (PostgreSQL)", state,
                      f"PostgreSQL {version} · {size / 1048576:.0f} MB · {conns}/{max_conns} bağlantı",
                      [("Sürüm", version), ("Boyut", _mb(size)), ("Bağlantı", f"{conns} / {max_conns}"),
                       ("Çalışma süresi", _ago(started, now))],
                      "Bağlantıların %80'i dolu: havuz boyutlarını veya max_connections'ı gözden geçirin."
                      if state == "warn" else None)


def _migrations(cur: Any, migrations_dir: Any) -> dict[str, Any]:
    cur.execute("SELECT version, sha256, applied_at FROM meta.schema_migration ORDER BY version")
    ledger = {v: (sha, at) for v, sha, at in cur.fetchall()}
    files = {p.stem: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.sql"))} if migrations_dir.is_dir() else {}
    last = max(ledger) if ledger else None
    items = [("Uygulanan", len(ledger)), ("Depodaki göç", len(files) or None), ("Son göç", last),
             ("Son uygulama", ledger[last][1].astimezone(UTC).strftime("%d.%m.%Y %H:%M") if last else None)]
    if not ledger:
        return _component("migrations", "Göçler", "warn", "Göç defteri boş", items,
                          "Göçler göç aracı dışında uygulanmış (ör. psql ile); hangi göçün uygulandığı izlenmiyor. "
                          "Kurulumlarda python tools/migrate.py kullanın.")
    changed = sorted(v for v, (sha, _) in ledger.items() if v in files and files[v] != sha)
    pending = sorted(set(files) - set(ledger))
    if changed:
        return _component("migrations", "Göçler", "bad", f"Uygulandıktan sonra değişmiş göç: {', '.join(changed)}",
                          items, "Uygulanmış bir göç dosyası değiştirilmiş; göç aracı ilerlemeyi durdurur.")
    if pending:
        return _component("migrations", "Göçler", "warn", f"Bekleyen göç: {', '.join(pending)}", items,
                          "Yeni sürümün göçleri henüz uygulanmamış: python tools/migrate.py")
    return _component("migrations", "Göçler", "ok", f"{len(ledger)} göç uygulanmış, bekleyen yok", items)


def _heartbeats(cur: Any) -> dict[str, list[dict[str, Any]]]:
    """Son bir günde görülen örnekler (yeniden başlayan örnek yeni kimlikle gelir; eskiler gürültü olmasın)."""
    cur.execute("""SELECT kind, worker_id, started_at, seen_at, stopped_at, processed, failed, last_error_at,
                          poll_seconds, details,
                          stopped_at IS NULL AND seen_at > now() - greatest(2 * poll_seconds, 60) * interval '1 second'
                     FROM ingest.worker_heartbeat
                    WHERE seen_at > now() - interval '1 day'
                       OR worker_id IN (SELECT DISTINCT ON (kind) worker_id FROM ingest.worker_heartbeat
                                         ORDER BY kind, seen_at DESC)
                    ORDER BY kind, seen_at DESC""")
    out: dict[str, list[dict[str, Any]]] = {}
    for kind, wid, started, seen, stopped, processed, failed, err_at, poll, details, live in cur.fetchall():
        out.setdefault(kind, []).append({"worker_id": wid, "started": started, "seen": seen, "stopped": stopped,
                                         "processed": processed, "failed": failed, "error_at": err_at, "poll": poll,
                                         "details": details or {}, "live": live})
    return out


def _service(kind: str, rows: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    label, done_label, fail_label = SERVICES[kind]
    live = [r for r in rows if r["live"]]
    if not rows:
        return _component(f"svc_{kind}", label, "off", "Hiç çalışmadı",
                          note="Bu kurulumda bu servis yok veya henüz başlatılmadı.")
    latest = rows[0]
    items = [("Canlı örnek", len(live)), ("Son görülme", _ago(latest["seen"], now)),
             (done_label, _num(sum(r["processed"] for r in live or [latest]))),
             (fail_label, _num(sum(r["failed"] for r in live or [latest])))]
    kafka = [r["details"].get("kafka") for r in live if isinstance(r["details"].get("kafka"), dict)]
    lag = sum(int(k.get("lag") or 0) for k in kafka if k.get("ok"))
    if kafka and any(k.get("ok") for k in kafka) and kind in ("ingest", "indexer"):
        items.append(("Kafka gecikmesi", f"{_num(lag)} kayıt"))
    # Tek etkin örnekli servisler (ADR-0057): ayrıntı etkin örnekten; bekleyenler sıcak yedektir
    active = [r for r in live if r["details"].get("role") != "standby"]
    standby = len(live) - len(active)
    if kind in ("governance", "sn_sync") and live:
        items.append(("Etkin / bekleyen örnek", f"{len(active)} / {standby}"))
    if kind == "governance" and live:
        d = (active or live)[0]["details"]
        items += [("Kanal", {"kapalı": "ServiceNow ayarı yok (görevler Evren'de bekler)",
                             "simülatör": "simülatör (geliştirme)"}.get(d.get("channel"), "ServiceNow")),
                  ("Teslim bekleyen", _num(int(d.get("pending") or 0))),
                  ("Teslim edilemeyen", _num(int(d.get("failed") or 0)))]
        if d.get("webhooks"):
            items.append(("Olay abonelikleri (webhook)", d["webhooks"]))
        n = d.get("notify") or {}
        if n:
            items += [("Bildirim: e-posta / Teams", f"{n.get('email', '—')} / {n.get('teams', '—')}"),
                      ("Etkin uyarı", _num(int(n.get("alerts_firing") or 0)))]
    if kind == "sn_sync" and live:
        d = (active or live)[0]["details"]
        st = d.get("states") or {}
        items += [("Mod", {"off": "Kapalı", "shadow": "Gölge (yazmaz)", "active": "Etkin"}.get(d.get("mode"), "—")),
                  ("Bağlantı", {"yok": "ServiceNow ayarı yok", "simülatör": "simülatör (geliştirme)"}.get(
                      d.get("connection"), "ServiceNow")),
                  ("Eşit / çelişki / hata", f"{_num(int(st.get('in_sync') or 0))} / {_num(int(st.get('conflict') or 0))}"
                                            f" / {_num(int(st.get('error') or 0))}")]
    if kind == "requests":
        items.append(("Olay yayıncısı", "açık" if any(r["details"].get("outbox_publisher") for r in live) else
                      "kapalı (Kafka yapılandırılmamış)"))
    if live:
        state, summary, note = "ok", f"{len(live)} örnek çalışıyor", None
        if kind in ("governance", "sn_sync") and standby:
            summary = f"{len(active)} etkin, {standby} bekleyen örnek"
        live = active or live
        if kind in ("governance", "sn_sync") and not active:
            return _component(f"svc_{kind}", label, "warn", "Etkin örnek yok: hepsi bekliyor", items,
                              "Tek etkin örnek kilidi kapanmamış bir oturumda kalmış olabilir; eski bağlantıyı "
                              "kapatın (pg_stat_activity).")
        if kind == "ingest" and sum(r["failed"] for r in live):
            state, note = "warn", "DLQ'ya kayıt düştü: alım tüketicisinin işleyemediği kayıtlar DLQ konusunda bekliyor."
        if kafka and not all(k.get("ok") for k in kafka):
            state, note = "bad", "Kafka'ya ulaşılamıyor."
        elif kind == "sn_sync" and int(live[0]["details"].get("held") or 0):
            state, note = "warn", "Toplu itme onay bekliyor: ServiceNow Replikası sayfasından onaylayın."
        elif kind == "sn_sync" and live[0]["details"].get("mode") != "off" and live[0]["details"].get(
                "connection") == "yok":
            state, note = "warn", "Replika açık ama ServiceNow bağlantısı ayarlanmamış; hiçbir şey gönderilmiyor."
        elif kind == "governance" and int(live[0]["details"].get("failed") or 0):
            state, note = "warn", "ServiceNow'a teslim edilemeyen görev var: kanal ayarını ve bağlantıyı denetleyin."
        elif kind in ("ingest", "indexer") and lag > LAG_WARN:
            state, note = "warn", f"Tüketici gecikmesi yüksek ({_num(lag)} kayıt): örnek sayısını artırın."
        return _component(f"svc_{kind}", label, state, summary, items, note)
    if latest["stopped"] is not None:
        return _component(f"svc_{kind}", label, "warn", f"Durduruldu ({_ago(latest['stopped'], now)})", items,
                          "Servis düzgün kapatıldı ve yeniden başlatılmadı.")
    return _component(f"svc_{kind}", label, "bad", f"Yanıt vermiyor (son görülme {_ago(latest['seen'], now)})",
                      items, "Nabız beklenen sürede gelmedi: servis çökmüş veya veritabanına ulaşamıyor olabilir.")


def _kafka(beats: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Kafka'nın durumu, onu kullanan canlı servislerin bildirdiğinden (API Kafka'ya bağlanmaz)."""
    reports = [(SERVICES[k][0], r["details"]["kafka"]) for k in ("gateway", "ingest", "indexer")
               for r in beats.get(k, []) if r["live"] and isinstance(r["details"].get("kafka"), dict)]
    if not reports:
        return _component("kafka", "Kafka (olay omurgası)", "off", "Kafka kullanan çalışan servis yok",
                          note="Kafka yapılandırılmamış (geliştirme) veya alım geçidi, alım tüketicisi ve dizinleyici "
                               "çalışmıyor.")
    down = sorted({name for name, k in reports if not k.get("ok")})
    items = [("Bildiren servis", ", ".join(sorted({n for n, _ in reports})))]
    if down:
        return _component("kafka", "Kafka (olay omurgası)", "bad", f"Ulaşılamıyor: {', '.join(down)}", items,
                          "Bu servisler Kafka'ya bağlanamıyor; kayıtlar alınamaz veya işlenemez.")
    return _component("kafka", "Kafka (olay omurgası)", "ok", f"{len(reports)} servis bağlı", items)


def _opensearch(ctx: Ctx, cur: Any) -> dict[str, Any]:
    client = ctx.state.search
    label = "OpenSearch (arama)"
    if client is None:
        return _component("opensearch", label, "off", "Yapılandırılmamış",
                          note="Küresel arama PostgreSQL yedeğiyle çalışıyor (ADR-0018).")
    try:
        health = client.request("GET", "/_cluster/health")
        docs = int(client.request("GET", f"/{ALIAS}/_count").get("count", 0))
    except OpenSearchError as exc:
        return _component("opensearch", label, "bad", "Ulaşılamıyor",
                          note=f"Arama PostgreSQL yedeğine düşer. Ayrıntı: HTTP {exc.status or '—'}.")
    cur.execute("SELECT count(*) FROM cmdb.cmdb_ci")
    cis = cur.fetchone()[0]
    status = str(health.get("status", "red"))
    drift = abs(docs - cis)
    items = [("Küme", f"{status} · {health.get('number_of_nodes', '—')} düğüm"), ("Dizindeki CI", _num(docs)),
             ("Veritabanındaki CI", _num(cis))]
    if status == "red":
        return _component("opensearch", label, "bad", "Küme kırmızı: bazı parçalar kullanılamıyor", items)
    if drift > max(10, cis // 100):
        return _component("opensearch", label, "warn", f"Dizin {_num(drift)} CI geride", items,
                          "Dizinleyici yetişemiyor veya çalışmıyor; gerekirse tam yeniden dizinleme: "
                          "python -m evren_indexer --reindex")
    if status == "yellow":
        return _component("opensearch", label, "warn", "Küme sarı: kopya parçalar atanmamış", items,
                          "Tek düğümlü kurulumda olağan; üretimde düğüm eksikliğine işaret eder.")
    return _component("opensearch", label, "ok", f"Küme yeşil, dizin güncel ({_num(docs)} CI)", items)


def _outbox(cur: Any, beats: dict[str, list[dict[str, Any]]], now: datetime) -> dict[str, Any]:
    cur.execute("SELECT count(*), min(created_at) FROM events.outbox WHERE published_at IS NULL")
    waiting, oldest = cur.fetchone()
    publisher = any(r["live"] and r["details"].get("outbox_publisher") for r in beats.get("requests", []))
    label = "Olay yayını (outbox)"
    items = [("Bekleyen olay", _num(waiting)), ("En eski", _ago(oldest, now))]
    if not publisher:
        return _component(label=label, cid="outbox", state="off",
                          summary=f"Yayıncı çalışmıyor; {_num(waiting)} olay bekliyor", items=items,
                          note="Olaylar veritabanında kaybolmadan bekler; Kafka yapılandırılıp uzlaştırıcı çalışınca "
                               "yayımlanır. Arama dizini ve abonelikler o zamana kadar geride kalır.")
    age_min = (now - oldest).total_seconds() / 60 if oldest else 0
    state = "bad" if age_min >= OUTBOX_BAD_MIN else "warn" if age_min >= OUTBOX_WARN_MIN else "ok"
    summary = "Bekleyen olay yok" if not waiting else f"{_num(waiting)} olay bekliyor (en eskisi {_ago(oldest, now)})"
    return _component("outbox", label, state, summary, items,
                      "Olaylar yayımlanamıyor: Kafka'yı ve uzlaştırıcıyı denetleyin." if state != "ok" else None)


def _queues(cur: Any, beats: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    cur.execute("""SELECT (SELECT count(*) FROM ingest.match_candidate
                            WHERE applied_at IS NULL AND status IN ('accepted', 'created_new', 'rejected')),
                          (SELECT count(*) FROM ingest.manual_edit WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.manual_create WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.manual_relation WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.split_request WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.attestation_request WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.retirement_request WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.connector_run_request WHERE status IN ('pending', 'running')),
                          (SELECT count(*) FROM ingest.match_candidate WHERE status = 'open'),
                          (SELECT count(*) FROM ingest.match_candidate WHERE apply_error IS NOT NULL)""")
    decisions, edits, creates, rels, splits, attests, retires, runs, review, failed = cur.fetchone()
    pending = decisions + edits + creates + rels + splits + attests + retires
    items = [("Uygulanmayı bekleyen insan kararı", _num(pending)), ("Eşleştirme kuyruğunda inceleme bekleyen", _num(review)),
             ("Sırada/çalışan bağlayıcı isteği", _num(runs)), ("Uygulanamayan kuyruk kararı", _num(failed))]
    if failed:
        return _component("queues", "İstek kuyrukları", "warn", f"{_num(failed)} karar uygulanamadı", items,
                          "Eşleştirme kuyruğunda hata kimliğiyle görünür; karar yeniden verilebilir.")
    if pending and not any(r["live"] for r in beats.get("requests", [])):
        return _component("queues", "İstek kuyrukları", "warn",
                          f"{_num(pending)} istek bekliyor, uzlaştırıcı çalışmıyor", items,
                          "İstekler kaybolmaz; uzlaştırıcı çalışanı başlayınca sırayla uygulanır.")
    return _component("queues", "İstek kuyrukları", "ok",
                      f"{_num(pending)} istek uygulanmayı bekliyor" if pending else "Bekleyen istek yok", items)


def _sources(cur: Any, now: datetime) -> dict[str, Any]:
    cur.execute("""SELECT d.name, d.label_tr, r.finished_at, r.breaker_state, r.completed, r.mode,
                          (SELECT count(*) FROM ingest.source_run o WHERE o.data_source = d.name AND o.finished_at IS NULL
                             AND o.started_at < now() - interval '1 day')
                     FROM ingest.data_source d
                     LEFT JOIN LATERAL (SELECT finished_at, breaker_state, completed, mode FROM ingest.source_run s
                                         WHERE s.data_source = d.name AND s.finished_at IS NOT NULL
                                         ORDER BY s.finished_at DESC LIMIT 1) r ON true
                    WHERE d.lifecycle IN ('active', 'shadow', 'retiring') AND d.name NOT IN ('Manual', 'Evren')
                    ORDER BY d.name""")
    rows = cur.fetchall()
    items, opened, stuck = [], [], []
    for name, label, finished, breaker, completed, mode, abandoned in rows:
        if finished is None:
            items.append((label or name, "henüz çalışmadı"))
            continue
        state_tr = {"ok": "sağlıklı", "warn": "dikkat", "open": "devre kesici açık"}.get(breaker or "", breaker or "—")
        items.append((label or name, f"{_ago(finished, now)} · {state_tr}{'' if completed else ' · eksik'}"
                                      f"{' · delta' if mode == 'delta' else ''}"))
        if breaker == "open":
            opened.append(label or name)
        if abandoned:
            stuck.append(label or name)
    if stuck:
        return _component("sources", "Kaynak çalışmaları", "warn", f"Bir günden uzun süredir açık çalışma: {', '.join(stuck)}",
                          items, "Uzlaştırıcı terk edilmiş çalışmayı eksik olarak kapatır; bağlayıcıyı denetleyin.")
    if opened:
        return _component("sources", "Kaynak çalışmaları", "warn", f"Devre kesici açık: {', '.join(opened)}", items,
                          "Bu kaynakların son çalışmasında eskime, emekliye ayırma ve ilişki kaldırma durduruldu "
                          "(kural 4). Ayrıntı Veri Kaynakları sayfasında.")
    return _component("sources", "Kaynak çalışmaları", "ok",
                      f"{len(rows)} kaynak; son çalışmalar sağlıklı" if rows else "Etkin kaynak yok", items)


def _backup(cur: Any, now: datetime) -> dict[str, Any]:
    """Yedekleme ve kurtarma (ADR-0057): son temel yedek, WAL arşivi (RPO) ve son geri yükleme tatbikatı (RTO)."""
    cur.execute("""SELECT b.finished_at, b.backup_id, b.size_bytes, d.finished_at, d.status, d.details,
                          (SELECT max(finished_at) FROM ops.backup_event WHERE kind = 'base' AND status = 'failed'),
                          current_setting('archive_mode') <> 'off', a.last_archived_time, a.last_failed_time
                     FROM pg_stat_archiver a
                     LEFT JOIN LATERAL (SELECT finished_at, backup_id, size_bytes FROM ops.backup_event
                                         WHERE kind = 'base' AND status = 'ok'
                                         ORDER BY finished_at DESC, id DESC LIMIT 1) b ON true
                     LEFT JOIN LATERAL (SELECT finished_at, status, details FROM ops.backup_event WHERE kind = 'drill'
                                         ORDER BY finished_at DESC, id DESC LIMIT 1) d ON true""")
    (base_at, base_id, base_size, drill_at, drill_status, drill_details, base_failed, archive_on, wal_last,
     wal_failed_at) = cur.fetchone()
    drill_details = drill_details or {}
    seconds = drill_details.get("seconds")
    state, findings = bk.status_findings(
        now=now, last_base_ok=base_at, last_base_failed=base_failed, archive_on=archive_on, last_wal=wal_last,
        wal_failed_after=bool(wal_failed_at and (wal_last is None or wal_failed_at > wal_last)),
        last_drill=drill_at, last_drill_ok=None if drill_status is None else drill_status == "ok",
        last_drill_seconds=seconds)
    label = "Yedekleme ve kurtarma"
    policy = bk.POLICY.labels
    if state == "off":
        return _component("backup", label, "off", "Yedekleme kurulmadı",
                          [("Hedef", f"RPO {policy['rpo']} · RTO {policy['rto']}")],
                          "Kurulum ve tatbikat docs/12'de: temel yedek, WAL arşivi ve aylık geri yükleme tatbikatı.")
    failed = [c.get("label") for c in drill_details.get("checks", []) if isinstance(c, dict) and not c.get("ok")]
    drill_text = None
    if drill_at is not None:
        took = ""
        if isinstance(seconds, (int, float)):
            took = f" · {int(seconds)} sn" if seconds < 60 else f" · {int(seconds // 60)} dk {int(seconds % 60)} sn"
        drill_text = f"{_ago(drill_at, now)} · {'başarılı' if drill_status == 'ok' else 'BAŞARISIZ'}{took}"
    items = [("Son başarılı temel yedek", f"{_ago(base_at, now)} · {base_id} · {_mb(base_size or 0)}"
              if base_at else "yok"),
             ("Son başarısız yedek denemesi", _ago(base_failed, now)),
             ("WAL arşivi", ("açık · son arşiv " + (_ago(wal_last, now) or "yok")) if archive_on else "kapalı"),
             ("Son geri yükleme tatbikatı", drill_text or "yapılmadı"),
             ("Başarısız denetim", ", ".join(str(f) for f in failed) if failed and drill_status != "ok" else None),
             ("Hedef", f"RPO {policy['rpo']} · RTO {policy['rto']}")]
    summary = (findings[0] if findings else
               f"Son yedek {_ago(base_at, now)}, son tatbikat {_ago(drill_at, now)} başarılı")
    return _component("backup", label, state, summary, items, " ".join(findings[1:]) or None)


_MONTHS_TR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım",
              "Aralık")


def _history(cur: Any, now: datetime) -> dict[str, Any]:
    """Değişim geçmişi (ADR-0058): bölümler, çevrimiçi ufuk, arşiv ve saklama süreleri."""
    cur.execute("SELECT tbl, rows_estimate, oldest, purged_until, ahead_until, partitions, default_rows, expired_rows "
                "FROM audit.history_overview()")
    rows = {r[0]: r for r in cur.fetchall()}
    cur.execute("SELECT tbl, online_months, online_days, archive_years, personal_data, purpose, legal_basis, "
                "months_ahead FROM meta.retention_policy")
    pol_rows = cur.fetchall()
    cur.execute("""SELECT max(created_at) FILTER (WHERE kind = 'archive' AND status = 'ok'),
                          count(*) FILTER (WHERE status = 'failed' AND created_at > now() - interval '30 days')
                     FROM ops.history_archive""")
    last_archive, failed = cur.fetchone()
    label = "Değişim geçmişi ve saklama"
    if not pol_rows:
        return _component("history", label, "warn", "Saklama politikası yüklenmemiş",
                          note="metadata/retention.yaml yükleyiciyle (tools/load_metadata.py) yayımlanmalı.")
    policy = rt.RetentionPolicy({r[0]: rt.TablePolicy(*r[:7]) for r in pol_rows},
                                months_ahead=next((r[7] for r in pol_rows if r[0] == "audit.ci_change"), 3))
    statuses = [rt.TableStatus(table=t, oldest=r[2], rows_estimate=int(r[1] or 0), purged_until=r[3],
                               ahead_until=r[4], default_rows=int(r[6] or 0), expired_rows=int(r[7] or 0))
                for t, r in rows.items() if t in rt.CATALOG]
    state, findings = rt.status_findings(statuses, policy, now)
    if failed:
        state = "bad" if state == "bad" else "warn"
        findings.append(f"Son 30 günde {failed} arşivleme veya doğrulama başarısız.")
    ci = rows.get("audit.ci_change")
    items: list[tuple[str, Any]] = []
    if ci and ci[4]:
        last_open = ci[4] - timedelta(days=1)
        items.append(("Açık bölümler", f"{_MONTHS_TR[last_open.month - 1]} {last_open.year} sonuna kadar "
                                       f"({ci[5]} aylık bölüm)"))
    if ci:
        since = ci[3] or ci[2]
        items.append(("Çevrimiçi CI geçmişi", f"{since.strftime('%d.%m.%Y')} tarihinden beri · {_num(ci[1])} kayıt"
                      if since else "henüz kayıt yok"))
        if ci[3]:
            items.append(("Arşiv ufku", f"{rt.horizon_text(ci[3])} öncesi arşivde"))
    held = [f"{rt.CATALOG[t.table].label} {t.online_months} ay" for t in policy.tables.values()
            if not rt.CATALOG[t.table].derived]
    items.append(("Çevrimiçi saklama", ", ".join(held)))
    outbox = policy.get("events.outbox")
    if outbox:
        items.append(("Olay kaydı", f"yayımlanmış olaylar {outbox.online_days} gün tutulur"))
    items.append(("Son arşivleme", _ago(last_archive, now) or "henüz yok"))
    summary = findings[0] if findings else "Gelecek ayların bölümleri açık; saklama süresi dolan dönem yok"
    return _component("history", label, state, summary, items, " ".join(findings[1:]) or None)


def _webhooks(cur: Any, now: datetime) -> dict[str, Any]:
    """Olay abonelikleri (ADR-0059): abonelik durumları, etkin aboneliklerin bekleyen teslimleri, son 24 saat."""
    cur.execute("""SELECT count(*) FILTER (WHERE status = 'active'), count(*) FILTER (WHERE status = 'paused'),
                          coalesce(array_agg(name ORDER BY lower(name)) FILTER (WHERE status = 'suspended'), '{}')
                     FROM events.webhook_subscription""")
    active, paused, suspended = cur.fetchone()
    cur.execute("""SELECT count(*) FILTER (WHERE d.status = 'pending' AND s.status = 'active'),
                          min(d.created_at) FILTER (WHERE d.status = 'pending' AND s.status = 'active'),
                          count(*) FILTER (WHERE d.status = 'pending' AND s.status <> 'active'),
                          count(*) FILTER (WHERE d.status = 'delivered' AND d.delivered_at > now() - interval '1 day'),
                          coalesce(sum(d.attempts - (d.status = 'delivered')::int)
                                   FILTER (WHERE d.created_at > now() - interval '1 day'), 0)
                     FROM events.webhook_delivery d JOIN events.webhook_subscription s ON s.sys_id = d.subscription""")
    pending, oldest, held, delivered, failed = cur.fetchone()
    state, findings = wh.status_findings(active=active, paused=paused, suspended=suspended, pending=pending,
                                         oldest_pending=oldest, failed_24h=int(failed), delivered_24h=delivered,
                                         now=now)
    label = "Olay abonelikleri"
    if state == "off":
        return _component("webhooks", label, "off", "Olay aboneliği yok",
                          note="Dış sistemler CI değişikliklerine Kaynaklar → Olay abonelikleri sayfasından abone edilir.")
    items = [("Etkin / duraklatılmış / askıda", f"{active} / {paused} / {len(suspended)}"),
             ("Teslim bekleyen", _num(pending)),
             ("En eski bekleyen", _ago(oldest, now)),
             ("Biriken (duraklatılmış veya askıda)", _num(held) if held else None),
             ("Son 24 saatte teslim", _num(delivered)),
             ("Son 24 saatte başarısız deneme", _num(failed) if failed else None)]
    summary = findings[0] if findings else f"{active} etkin abonelik; teslimler zamanında"
    return _component("webhooks", label, state, summary, items, " ".join(findings[1:]) or None)


def _grc(cur: Any, now: datetime, beats: dict[str, list[Any]]) -> dict[str, Any]:
    """GRC Platformu aktarımı (ADR-0061): görev çalışanının kipi, bekleyen ve reddedilen gönderimler."""
    cur.execute("""SELECT details->>'grc' FROM ingest.worker_heartbeat
                    WHERE kind = 'governance' AND stopped_at IS NULL ORDER BY seen_at DESC LIMIT 1""")
    row = cur.fetchone()
    mode = row[0] if row and row[0] else None
    cur.execute("""SELECT (SELECT count(*) FROM gov.grc_link WHERE state = 'active'),
                          count(*) FILTER (WHERE state = 'pending'),
                          min(created_at) FILTER (WHERE state = 'pending'),
                          count(*) FILTER (WHERE state = 'rejected' AND created_at > now() - interval '7 days'),
                          max(sent_at)
                     FROM gov.grc_delivery""")
    links, pending, oldest, rejected, last = cur.fetchone()
    label = "GRC Platformu aktarımı"
    if not links:
        return _component("grc", label, "off", "GRC'ye bağlı kontrol yok",
                          note="Kontroller Kaynaklar → GRC kontrolleri sayfasından GRC Platformu'ndaki otomatik "
                               "kontrollere bağlanır.")
    findings = []
    if mode in (None, "kapalı"):
        findings.append("Görev çalışanında GRC adresi tanımlı değil; bağlı kontrollerin sonucu gönderilmiyor"
                        if mode else "Görev çalışanı çalışmıyor; GRC'ye gönderim yapılamıyor")
    if rejected:
        findings.append(f"Son 7 günde {rejected} gönderim reddedildi; nedeni GRC kontrolleri sayfasında")
    if pending and oldest and now - oldest > timedelta(hours=6):
        findings.append(f"{pending} gönderim 6 saatten uzun süredir bekliyor (GRC'ye ulaşılamıyor olabilir)")
    state = "warn" if findings else "ok"
    items = [("Kip", mode or "bilinmiyor"), ("Etkin bağ", _num(links)), ("Gönderilecek", _num(pending)),
             ("En eski bekleyen", _ago(oldest, now)), ("Son 7 günde reddedilen", _num(rejected) if rejected else None),
             ("Son gönderim", _ago(last, now))]
    summary = findings[0] if findings else f"{links} bağlı kontrol; gönderimler zamanında"
    return _component("grc", label, state, summary, items, " ".join(findings[1:]) or None)


def _audit_seals(cur: Any, now: datetime) -> dict[str, Any]:
    """Denetim izi mühürleri (ADR-0039): mühürleme sürüyor mu, doğrulama bozulma buldu mu."""
    cur.execute("""SELECT (SELECT max(period_end) FROM audit.seal), (SELECT count(*) FROM audit.seal),
                          (SELECT max(checked_at) FROM audit.seal_check),
                          (SELECT count(*) FROM audit.seal_check
                            WHERE NOT ok AND checked_at > now() - interval '30 days')""")
    last_end, seals, last_check, failed = cur.fetchone()
    label = "Denetim izi mühürleri"
    items = [("Mühür", _num(seals)), ("Son mühürlenen dönem", _ago(last_end, now)),
             ("Son doğrulama", _ago(last_check, now)),
             ("Doğrulanamayan (son 30 gün)", _num(failed) if failed else None)]
    if failed:
        return _component("audit_seals", label, "bad", f"Son 30 günde {failed} mühür doğrulanamadı", items,
                          "Kayıtlar mühürlendikten sonra değişmiş olabilir: Denetim → Bütünlük sayfasında dönemi "
                          "inceleyin ve bulgu olarak kaydedin.")
    if not seals:
        return _component("audit_seals", label, "warn", "Denetim izi henüz mühürlenmedi", items,
                          "Görev çalışanı denetim izini saatte bir mühürler; çalıştığını denetleyin.")
    if now - last_end > SEAL_LAG:
        return _component("audit_seals", label, "warn", f"Son mühür {_ago(last_end, now)}: mühürleme durmuş olabilir",
                          items, "Görev çalışanı denetim izini saatte bir mühürler; çalıştığını denetleyin.")
    return _component("audit_seals", label, "ok", f"Son mühür {_ago(last_end, now)}; doğrulamada bozulma yok", items)


#: Destek sonu değerleri saatte bir hesaplanır; bundan eskiyse görev çalışanı hesaplamıyor demektir.
SHARE_STALE = timedelta(hours=3)


def _share(cur: Any, now: datetime) -> dict[str, Any]:
    """Veri paylaşımı (P2, ADR-0108): Evren'in CI bilgisini postgres_fdw ile salt okunur okuyan uygulamalar, kapsamları,
    sözleşme sürümü ve politikaya bağlı değerlerin tazeliği. Tüketici yoksa "bu kurulumda yok" (öntanımlı)."""
    rows = consumers_view(cur)
    cur.execute("SELECT computed_at, items FROM gov.ci_support_run WHERE id = 1")
    run = cur.fetchone() or (None, 0)
    active = [r for r in rows if r["enabled"]]
    items: list[tuple[str, Any]] = [(r["name"], (f"{r['description']} — {r['scope']}" if r["enabled"]
                                                 else "kapalı (giriş kapandı)")) for r in rows]
    items += [("Sözleşme", f"share_v1 · sürüm {CONTRACT_VERSION}"),
              ("Destek sonu değerleri", f"{run[1]} CI · {_ago(run[0], now)}" if run[0] else "henüz hesaplanmadı")]
    note = ("Tüketiciler istenen durum dosyasından sahip rolüyle uygulanır: tools/share_consumers.py (ADR-0108, docs/19). "
            "Kullanıcı kimliği FDW'den geçmez; son kullanıcıya göre süzme tüketici uygulamanın işidir.")
    label = "Veri paylaşımı (FDW)"
    if not active:
        return _component("share", label, "off", "Kayıtlı tüketici yok: Evren'in CI bilgisini okuyan uygulama tanımlanmadı",
                          items, note)
    names = ", ".join(r["name"] for r in active)
    if run[0] is None or now - run[0] > SHARE_STALE:
        return _component("share", label, "warn", f"{len(active)} uygulama okuyor ({names}); destek sonu değerleri "
                          "güncel değil (görev çalışanı hesaplamıyor)", items, note)
    return _component("share", label, "ok", f"{len(active)} uygulama Evren'in CI bilgisini salt okunur okuyor: {names}",
                      items, note)


def platform_components(cur: Any, now: datetime) -> list[dict[str, Any]]:
    """API ve OpenSearch dışındaki bütün bileşenler: veritabanından hesaplanır. Sistem durumu sayfası ve kurulum
    sonrası duman testi (``tools/smoke_check.py --database``) aynı hesabı kullanır."""
    beats = _heartbeats(cur)
    return [
        _database(cur, now),
        _migrations(cur, REPO_ROOT / "db" / "migrations"),
        _kafka(beats),
        *[_service(kind, beats.get(kind, []), now) for kind in SERVICES],
        _outbox(cur, beats, now),
        _webhooks(cur, now),
        _grc(cur, now, beats),
        _share(cur, now),
        _queues(cur, beats),
        _sources(cur, now),
        _backup(cur, now),
        _history(cur, now),
        _audit_seals(cur, now),
    ]


AUTH_LABEL = {"entra": "Entra ID", "local": "yerel hesap (parola)", "dev": "geliştirme (dev)"}


def _gates(settings: Any) -> dict[str, Any]:
    """Entegrasyon kapıları (D1.3, ADR-0097): belirteçle girilen kapıların açık/kapalı durumu ve adı konmuş tüketiciler.
    Kapalı kapı sorun değildir (öntanımlı); tüketici bağlanınca açılır."""
    status = settings.consumers.status()
    items = [(g["label"], ("açık: " + ", ".join(g["consumers"])) if g["open"] else "kapalı") for g in status]
    opened = sum(1 for g in status if g["open"])
    if settings.auth_mode != "entra":
        why = ("Geliştirme girişi: belirteç ve tüketici denetimi uygulanmaz" if settings.auth_mode == "dev"
               else "Entra bağlı değil: belirteçle giriş yok, kapılar kapalı")
        return _component("gates", "Entegrasyon kapıları", "off", why, items)
    if not opened:
        return _component("gates", "Entegrasyon kapıları", "off",
                          "Belirteçle girilen kapılar kapalı: kayıtlı tüketici yok", items,
                          "Tüketici kaydı: EVREN_INTEGRATION_CONSUMERS_FILE (ADR-0097).")
    return _component("gates", "Entegrasyon kapıları", "ok", f"{opened} kapı adı konmuş tüketicilere açık", items,
                      "Alım geçidi bağlayıcı belirteciyle, olay aboneliği adlı abonelikle açılır.")


@router.get("/system/status")
def system_status(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Platformun bütün parçalarının durumu (yalnızca ``platform`` okuma izniyle)."""
    ctx.require("platform", "read")
    settings = ctx.state.settings
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT now()")
        now = cur.fetchone()[0]
        rest = platform_components(cur, now)
        components = [
            _component("api", "Evren API", "ok", "Bu yanıtı veren örnek",
                       [("Kimlik doğrulama", AUTH_LABEL.get(settings.auth_mode, settings.auth_mode))]),
            _gates(settings),
            *rest[:3],
            _opensearch(ctx, cur),
            *rest[3:],
        ]
    worst = max((c["state"] for c in components), key=lambda s: SEVERITY[s])
    overall = worst if worst != "off" else "ok"
    counts = {s: sum(1 for c in components if c["state"] == s) for s in STATE_TR}
    return {"checked_at": now.isoformat(), "overall": overall, "overall_label": STATE_TR[overall], "counts": counts,
            "components": components, "stale_after": str(timedelta(seconds=60))}
