"""Görev çalışanı (U8.4, ADR-0035).

Tur (``poll_seconds``'ta bir veya ``LISTEN evren_task`` bildirimiyle hemen):

1. **Teslim:** ServiceNow kanalındaki açık ve teslim bekleyen görev için ServiceNow'da kayıt açılır (önce
   ``correlation_id`` ile aranır; yeniden denemede ikinci kayıt açılmaz). ServiceNow'da atanacak karşılık yoksa
   (kişi ve grup ServiceNow'dan gelmiyor, varsayılan grup yok) görev Evren'de kalır (``kept_in_evren``).
2. **Eşitleme:** teslim edilmiş açık görevin ServiceNow kaydı okunur; ServiceNow'da kapatılmışsa görev Evren'de açık
   kalır, "kanalda kapatıldı" diye işaretlenir (karar Evren'de verilir).
3. **Kapatma:** Evren'de kapanan görevin ServiceNow kaydı kararla birlikte kapatılır.
4. **Denetim izi:** bitmiş saatlik dönemler zincirli mühürle kapatılır, günde bir son mühürler doğrulanır
   (``audit_seal``, ADR-0039).
5. **Uyarı ve bildirim:** platform sağlığı kurallarla izlenir (``ops_watch``); görev olayları ve uyarı geçişleri
   bildirime dönüşür, e-posta ve Teams'e teslim edilir (``notifier``, ADR-0040).

Hata: ServiceNow'a ulaşılamazsa görev ``failed`` olur ve sonraki turda yeniden denenir (en çok ``max_attempts``).
Hata iletisi sır ve sunucu gövdesi içermez. Çalışan CMDB'ye yazamaz; yalnızca görevin teslim alanlarını yazar.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from evren_core.connectors.http import HttpClient, HttpError, Transport, UrllibTransport
from evren_core.governance import (
    CAMPAIGN_KINDS,
    OUTCOMES,
    ChannelSettings,
    ServiceNowTaskChannel,
    ServiceNowTaskSimulator,
    TaskForChannel,
    campaign_scope,
    next_run,
)
from evren_core.leader import GOVERNANCE_LOCK, LeaderLock
from evren_core.metadata import Metadata, load_metadata
from evren_core.ops import AlertRule, load_rules
from evren_core.policy_layer import PolicyLayer

from .audit_seal import seal_streams, verify_recent
from .baselines import BaselineKeeper
from .config import GovernanceConfig
from .delivery import EmailChannel, MemoryEmail, MemoryTeams, SmtpEmail, TeamsChannel, WebhookTeams
from .exposure import ExposureTasks
from .grc import GrcExporter
from .history import HistoryKeeper
from .licenses import LicenseTasks
from .notifier import Notifier
from .ops_watch import watch
from .quality import RuleEvaluator, snapshot_health
from .share_support import SupportRefresher
from .sla_watch import watch as watch_sla
from .tasks import NoChannel, open_ci_tasks
from .trend import detect as detect_trends
from .webhooks import WebhookDispatcher

__all__ = ["CHANNEL", "GovernanceWorker"]

log = logging.getLogger("evren.governance")
CHANNEL = "evren_task"
ACTOR = "evren:gorev-calisani"
CAMPAIGN_ACTOR = "evren:kampanya"
REPO_ROOT = Path(__file__).resolve().parents[3]
#: Son tarihe bu kadar gün kala bir kez hatırlatma olayı yazılır (Size düşen işler ve ServiceNow'da zaten görünür)
REMIND_DAYS = 3


class GovernanceWorker:
    def __init__(self, config: GovernanceConfig, *, transport: Transport | None = None,
                 connect: Callable[[], psycopg.Connection[Any]] | None = None, metadata: Metadata | None = None,
                 email: EmailChannel | None = None, teams: TeamsChannel | None = None) -> None:
        self.config = config
        self._md = metadata
        self._layer: PolicyLayer | None = None   # yürürlükteki politika (Z1.3b, ADR-0067)
        self._live: Metadata | None = None
        self.stop = threading.Event()
        self.started_at = time.time()
        self.processed = 0
        self.failed = 0
        self._connect = connect or (lambda: psycopg.connect(config.conninfo))
        self._last_cycle = 0.0
        self._simulator: ServiceNowTaskSimulator | None = None
        if transport is None and config.simulate:
            self._simulator = ServiceNowTaskSimulator()
            transport = self._simulator
        self.transport = transport
        self._channel: tuple[str, ServiceNowTaskChannel] | None = None
        self._rules: list[AlertRule] | None = None
        self.notifier = Notifier(email=email if email is not None else self._email_channel(config),
                                 teams=teams if teams is not None else self._teams_channel(config),
                                 base_url=config.public_url, batch=max(config.batch, 50))
        self.leader = LeaderLock(GOVERNANCE_LOCK)  # tek etkin örnek: teslimler iki kez gitmez (ADR-0057)
        self.history = HistoryKeeper()              # bölümler ve olay kaydı temizliği (ADR-0058)
        self.baselines = BaselineKeeper(self.metadata)  # taban çizgisinin kopyası, saklama sınırından önce (ADR-0104)
        self.share_support = SupportRefresher()  # paylaşım sözleşmesinin destek sonu değerleri (ADR-0108)
        self._webhooks: WebhookDispatcher | None = None
        self._grc: GrcExporter | None = None
        self.exposure = ExposureTasks(self.metadata, self._event)  # maruziyet görevleri (ADR-0062)
        self.licenses = LicenseTasks(self.metadata, self._event)  # lisans görevleri (ADR-0071)

    @staticmethod
    def _email_channel(config: GovernanceConfig) -> EmailChannel | None:
        if config.notify_simulate:
            return MemoryEmail()
        if config.smtp_host and config.mail_from:
            return SmtpEmail(config.smtp_host, config.smtp_port, config.mail_from, tls=config.smtp_tls,
                             user=config.smtp_user, password=config.smtp_password, ca_file=config.smtp_ca_file)
        return None

    @staticmethod
    def _teams_channel(config: GovernanceConfig) -> TeamsChannel | None:
        if config.notify_simulate:
            return MemoryTeams()
        return WebhookTeams(config.teams_webhooks) if config.teams_webhooks else None

    @property
    def alert_rules(self) -> list[AlertRule]:
        if self._rules is None:
            self._rules = load_rules(self.metadata.alerts)
        return self._rules

    # ------------------------------------------------------------------ bağlantı ve kanal
    def open(self) -> psycopg.Connection[Any]:
        conn = self._connect()
        conn.autocommit = True
        if self.config.role:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(self.config.role)))
        conn.execute("SET application_name = 'evren-governance'")
        return conn

    @property
    def sn_ready(self) -> bool:
        return self.transport is not None or bool(self.config.sn_url)

    @property
    def channel_mode(self) -> str:
        """Sistem durumunda görünen kanal durumu: simülatör | servicenow | kapalı (ServiceNow ayarı yok)."""
        if self._simulator is not None:
            return "simülatör"
        return "servicenow" if self.sn_ready else "kapalı"

    def channel(self, settings_doc: dict[str, Any]) -> ServiceNowTaskChannel:
        """Kanal ayarı veritabanından (Konfigürasyon yöneticisi değiştirir); bağlantı ayarı ortamdan."""
        settings = ChannelSettings.from_json(settings_doc)
        key = repr(settings.to_json())
        if self._channel and self._channel[0] == key:
            return self._channel[1]
        c = self.config
        if c.sn_token:
            auth = HttpClient.bearer(c.sn_token)
        elif c.sn_user and c.sn_password:
            auth = HttpClient.basic(c.sn_user, c.sn_password)
        else:
            auth = HttpClient.basic("simulator", "simulator")  # yalnızca simülatör (simulate=1)
        transport = self.transport or UrllibTransport(ca_file=c.sn_ca_file, allow_http=c.sn_allow_http)
        http = HttpClient(c.sn_url or "https://servicenow.simulator", transport=transport, auth_header=auth,
                          retries=2, backoff=0.5)
        ch = ServiceNowTaskChannel(http, settings)
        self._channel = (key, ch)
        return ch

    # ------------------------------------------------------------------ tur
    def cycle(self, conn: psycopg.Connection[Any]) -> dict[str, int]:
        self._last_cycle = time.monotonic()
        totals = {"delivered": 0, "kept": 0, "failed": 0, "synced": 0, "external_closed": 0, "closed": 0,
                  "campaign_tasks": 0, "reminded": 0, "overdue": 0, "exceptions_expired": 0, "rules_inconclusive": 0,
                  "rules_triggered": 0, "findings_opened": 0, "findings_resolved": 0, "rule_tasks": 0,
                  "tasks_reprioritized": 0, "priority_pushed": 0, "campaign_tasks_cancelled": 0}
        if not self.leader.acquire(conn):  # başka örnek etkin (ADR-0057): yalnızca nabız
            self.heartbeat(conn)
            return totals
        self.refresh_policy(conn, totals)
        self.campaigns(conn, totals)
        evaluated = RuleEvaluator(self.metadata, self._event).cycle(conn, totals)
        handover = self.config.handover  # devredilen modüllerin işleri yapılmaz (O1, ADR-0096)
        if not handover.frozen("exposure"):
            try:
                self.exposure.cycle(conn, totals)
            except psycopg.Error as exc:
                log.warning("maruziyet turu tamamlanamadı (%s)", type(exc).__name__)
        try:
            self.licenses.cycle(conn, totals)
        except psycopg.Error as exc:
            log.warning("lisans görevleri turu tamamlanamadı (%s)", type(exc).__name__)
        self.due_events(conn, totals)
        totals["health_measured"] = int(snapshot_health(conn, self.metadata, force=evaluated > 0))
        if totals["health_measured"]:  # eğilim anomalileri (Z1.11, ADR-0076): yeni ölçümden sonra
            try:
                totals.update(detect_trends(conn, self.metadata))
            except psycopg.Error as exc:
                log.warning("eğilim sınaması tamamlanamadı (%s)", type(exc).__name__)
        if not handover.frozen("itsm"):
            try:  # iş süresi uyarı ve ihlali, karar bekleyen onaya hatırlatma (E1.4, ADR-0080): bildirimden önce
                sla = watch_sla(conn, self.metadata)
                totals.update({k: v for k, v in sla.items() if k != "notifications"})
                totals["sla_notifications"] = sla["notifications"]
            except psycopg.Error as exc:
                log.warning("iş süresi sınaması tamamlanamadı (%s)", type(exc).__name__)
        self.history.run(conn, totals)  # mühürlemeden önce: yeni ayın bölümü hazır olsun
        self.baselines.run(conn, totals)
        self.share_support.run(conn, self.metadata, totals)  # saatte bir ve politika değişince
        totals["audit_sealed"] = seal_streams(conn)
        totals["audit_verified"], totals["audit_seal_failed"] = verify_recent(conn)
        self.alerts_and_notifications(conn, totals)
        self.webhooks.cycle(conn, totals)
        self.grc.cycle(conn, totals)  # GRC Platformu'na kontrol sonucu ve kanıt (ADR-0061)
        sn = self._sn_settings(conn)
        ch = self.channel(sn) if sn is not None and self.sn_ready else None
        if ch is not None:
            self.deliver(conn, ch, totals)
            self.push_priority(conn, ch, totals)
            self.sync(conn, ch, totals)
            self.close(conn, ch, totals)
        self.transfer(conn, ch, totals)  # kanal devri (A1.4): ServiceNow kaydı olmayan görev bağlantısız da taşınır
        self.heartbeat(conn, failed_now=totals["failed"] > 0)
        if self.config.health_file:
            Path(self.config.health_file).touch()
        return totals

    @property
    def webhooks(self) -> WebhookDispatcher:
        """Olay aboneliği teslimi (ADR-0059); ilk kullanımda kurulur (metadata ve anahtar dosyası)."""
        if self._webhooks is None:
            self._webhooks = WebhookDispatcher.from_config(self.config, self.metadata)
        return self._webhooks

    @property
    def grc(self) -> GrcExporter:
        """GRC Platformu teslimi (ADR-0061); ilk kullanımda kurulur."""
        if self._grc is None:
            self._grc = GrcExporter.from_config(self.config, self.metadata)
        return self._grc

    def alerts_and_notifications(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        """Platform uyarıları, görev ve uyarı bildirimleri, dış kanallara teslim. Bir adımın hatası diğerlerini
        durdurmaz (bildirim sorunu görev akışını bekletmez)."""
        try:
            transitions = watch(conn, self.alert_rules)
            totals["alerts_fired"] = sum(t.action == "fired" for t in transitions)
            totals["alerts_resolved"] = sum(t.action == "resolved" for t in transitions)
            totals["notifications"] = (self.notifier.from_tasks(conn) + self.notifier.from_alerts(conn, transitions)
                                       + self.notifier.from_exceptions(conn) + self.notifier.from_staleness(conn)
                                       + self.notifier.from_queue(conn))
            totals["deliveries_planned"] = self.notifier.plan(conn)
            totals["deliveries_sent"], totals["deliveries_failed"] = self.notifier.send_due(conn)
        except psycopg.Error as exc:
            log.warning("uyarı/bildirim turu tamamlanamadı (%s)", type(exc).__name__)

    @staticmethod
    def _sn_settings(conn: psycopg.Connection[Any]) -> dict[str, Any] | None:
        row = conn.execute("SELECT settings FROM gov.task_channel WHERE kind = 'servicenow' AND lifecycle <> 'retired' "
                           "ORDER BY name LIMIT 1").fetchone()
        return dict(row[0]) if row else None

    def _event(self, conn: psycopg.Connection[Any], task: str, action: str, detail: dict[str, Any]) -> None:
        conn.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, %s, %s)",
                     (task, ACTOR, action, Jsonb(detail)))

    def deliver(self, conn: psycopg.Connection[Any], ch: ServiceNowTaskChannel, totals: dict[str, int]) -> None:
        rows = conn.execute(
            """SELECT t.sys_id, t.number, t.title, t.description, t.due_at, t.delivery_attempts, t.priority,
                      CASE WHEN u.source = 'servicenow' AND u.active THEN u.sys_id END,
                      CASE WHEN g.source = 'servicenow' AND g.active THEN g.sys_id END,
                      CASE WHEN EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.data_source d
                                          ON d.name = l.data_source
                                         WHERE l.ci_sys_id = t.ci_sys_id AND l.active AND d.role = 'itsm'
                                           AND l.source_key = t.ci_sys_id) THEN t.ci_sys_id END
                 FROM gov.task t
                 JOIN gov.task_channel ch ON ch.name = t.channel AND ch.kind = 'servicenow'
                 LEFT JOIN ref.sys_user u ON u.sys_id = t.assignee_user
                 LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignee_group
                WHERE t.state = 'open' AND t.delivery_status IN ('pending', 'failed') AND t.delivery_attempts < %s
                  AND t.transfer_to IS NULL
                ORDER BY t.created_at LIMIT %s""", (self.config.max_attempts, self.config.batch)).fetchall()
        for sys_id, number, title, desc, due, attempts, prio, user, group, ci in rows:
            link = f"{self.config.public_url}/#/gorevler/{sys_id}" if self.config.public_url else None
            task = TaskForChannel(sys_id, number, title, desc or "", due, user, group, ci, link, prio)
            if not ch.deliverable(task):
                conn.execute("""UPDATE gov.task SET delivery_status = 'kept_in_evren', delivery_note = %s
                                 WHERE sys_id = %s AND delivery_status IN ('pending', 'failed')""",
                             ("ServiceNow'da karşılığı olan sorumlu yok; görev Evren'de açık.", sys_id))
                self._event(conn, sys_id, "kept_in_evren", {"reason": "servicenow_sorumlu_yok"})
                totals["kept"] += 1
                continue
            try:
                rec = ch.create(task)
            except HttpError as exc:
                conn.execute("""UPDATE gov.task SET delivery_status = 'failed', delivery_note = %s,
                                       delivery_attempts = delivery_attempts + 1 WHERE sys_id = %s""",
                             (str(exc)[:300], sys_id))
                self._event(conn, sys_id, "delivery_failed", {"error": str(exc)[:300], "attempt": attempts + 1})
                totals["failed"] += 1
                self.failed += 1
                continue
            conn.execute("""UPDATE gov.task SET delivery_status = 'delivered', delivery_note = NULL,
                                   delivery_attempts = delivery_attempts + 1, external_ref = %s, external_number = %s,
                                   external_state = %s, external_closed = false, last_synced_at = now(),
                                   priority_sent = %s
                             WHERE sys_id = %s""", (rec.sys_id, rec.number, rec.state, prio, sys_id))
            self._event(conn, sys_id, "delivered", {"number": rec.number, "table": ch.settings.table})
            totals["delivered"] += 1
            self.processed += 1

    def push_priority(self, conn: psycopg.Connection[Any], ch: ServiceNowTaskChannel, totals: dict[str, int]) -> None:
        """Teslimden sonra önceliği değişen açık görev (hizmetin kritikliği değişti; P1.4): ServiceNow kaydına öncelik
        ve son tarih yazılır. Hata olursa sonraki turda yeniden denenir."""
        rows = conn.execute(
            """SELECT sys_id, external_ref, priority, due_at FROM gov.task
                WHERE state = 'open' AND delivery_status = 'delivered' AND NOT external_closed AND priority IS NOT NULL
                  AND priority IS DISTINCT FROM priority_sent
                ORDER BY priority, due_at LIMIT %s""", (self.config.batch,)).fetchall()
        for sys_id, ref, prio, due in rows:
            try:
                ch.reprioritize(ref, priority=prio, due_at=due)
            except HttpError as exc:
                log.warning("öncelik ServiceNow'a yazılamadı: %s (%s)", sys_id, exc)
                totals["failed"] += 1
                continue
            conn.execute("UPDATE gov.task SET priority_sent = %s WHERE sys_id = %s", (prio, sys_id))
            totals["priority_pushed"] = totals.get("priority_pushed", 0) + 1

    def sync(self, conn: psycopg.Connection[Any], ch: ServiceNowTaskChannel, totals: dict[str, int]) -> None:
        rows = conn.execute(
            """SELECT sys_id, external_ref FROM gov.task
                WHERE state = 'open' AND delivery_status = 'delivered' AND NOT external_closed
                  AND (last_synced_at IS NULL OR last_synced_at < now() - make_interval(mins => %s))
                ORDER BY last_synced_at NULLS FIRST LIMIT %s""", (self.config.sync_minutes, self.config.batch)).fetchall()
        for sys_id, ref in rows:
            try:
                rec = ch.get(ref)
            except HttpError as exc:
                log.warning("görev eşitlenemedi: %s (%s)", sys_id, exc)
                totals["failed"] += 1
                continue
            closed = ch.interpret(rec) != "open"
            conn.execute("""UPDATE gov.task SET external_state = %s, external_closed = %s, last_synced_at = now()
                             WHERE sys_id = %s""", (rec.state, closed, sys_id))
            totals["synced"] += 1
            if closed:
                self._event(conn, sys_id, "external_closed", {"number": rec.number, "state": rec.state})
                totals["external_closed"] += 1

    def close(self, conn: psycopg.Connection[Any], ch: ServiceNowTaskChannel, totals: dict[str, int]) -> None:
        rows = conn.execute(
            """SELECT sys_id, external_ref, outcome, coalesce(outcome_note, '') FROM gov.task
                WHERE state <> 'open' AND delivery_status = 'delivered' AND external_ref IS NOT NULL
                ORDER BY closed_at LIMIT %s""", (self.config.batch,)).fetchall()
        for sys_id, ref, outcome, note in rows:
            text = f"Evren'de kapatıldı: {OUTCOMES.get(outcome, outcome)}" + (f" — {note}" if note else "")
            try:
                rec = ch.close(ref, outcome=outcome, note=text)
            except HttpError as exc:
                log.warning("ServiceNow kaydı kapatılamadı: %s (%s)", sys_id, exc)
                totals["failed"] += 1
                continue
            conn.execute("""UPDATE gov.task SET delivery_status = 'closed_sent', external_state = %s,
                                   external_closed = true, last_synced_at = now(), transfer_to = NULL
                             WHERE sys_id = %s""",
                         (rec.state, sys_id))
            self._event(conn, sys_id, "closed_sent", {"number": rec.number, "state": rec.state})
            totals["closed"] += 1

    # ------------------------------------------------------------------ kanal devri (A1.4, ADR-0060)
    def transfer(self, conn: psycopg.Connection[Any], ch: ServiceNowTaskChannel | None, totals: dict[str, int]) -> None:
        """Taşınması istenen açık görevler: ServiceNow kaydı varsa taşıma durumuna kapatılır, sonra görevin kanalı
        değişir. Her görev ayrı işlemde: yarıda kesilen taşıma sonraki turda kaldığı yerden sürer; kaydı kapatılmış
        ama kanalı değişmemiş görevde kapatma yeniden denenir (zararsız). Evren'de kapanan görevin taşıması düşer."""
        conn.execute("UPDATE gov.task SET transfer_to = NULL WHERE transfer_to IS NOT NULL AND state <> 'open' "
                     "AND delivery_status <> 'delivered'")
        rows = conn.execute(
            """SELECT sys_id, number, channel, transfer_to, delivery_status, external_ref, external_number, external_closed,
                      transfer_attempts
                 FROM gov.task
                WHERE state = 'open' AND transfer_to IS NOT NULL AND transfer_attempts < %s
                ORDER BY created_at LIMIT %s""", (self.config.max_attempts, self.config.batch)).fetchall()
        for sys_id, number, source, target, status, ref, ext_number, ext_closed, attempts in rows:
            state = None
            if ref and status == "delivered" and not ext_closed:
                if ch is None:
                    conn.execute("UPDATE gov.task SET transfer_note = %s WHERE sys_id = %s",
                                 ("ServiceNow bağlantısı ayarlı değil; kayıt kapatılamıyor", sys_id))
                    continue
                link = f"{self.config.public_url}/#/gorevler/{sys_id}" if self.config.public_url else None
                note = f"Görev Evren'e taşındı ({number}); karar Evren'de verilir." + (f" {link}" if link else "")
                try:
                    state = ch.transfer(ref, note=note).state
                except HttpError as exc:
                    conn.execute("""UPDATE gov.task SET transfer_attempts = transfer_attempts + 1, transfer_note = %s
                                     WHERE sys_id = %s""", (str(exc)[:300], sys_id))
                    self._event(conn, sys_id, "transfer_failed", {"error": str(exc)[:300], "attempt": attempts + 1})
                    totals["transfer_failed"] = totals.get("transfer_failed", 0) + 1
                    self.failed += 1
                    continue
            with conn.transaction():
                done = conn.execute(
                    """UPDATE gov.task SET channel = transfer_to, transfer_to = NULL, transfer_note = NULL,
                              delivery_status = 'not_needed', delivery_note = NULL,
                              external_closed = (external_ref IS NOT NULL),
                              external_state = coalesce(%s, external_state), last_synced_at = now()
                        WHERE sys_id = %s AND state = 'open' AND transfer_to = %s""", (state, sys_id, target)).rowcount
                if done:
                    self._event(conn, sys_id, "transferred", {"from": source, "to": target, "number": ext_number,
                                                              "state": state})
            totals["transferred"] = totals.get("transferred", 0) + done
            self.processed += done

    # ------------------------------------------------------------------ kampanyalar (U8.5, ADR-0036)
    @property
    def base_metadata(self) -> Metadata:
        """Dağıtılmış metadata (dosyalar)."""
        if self._md is None:
            self._md = load_metadata(REPO_ROOT / "metadata")
        return self._md

    @property
    def metadata(self) -> Metadata:
        """Yürürlükteki metadata: dağıtılmış + yayınlanmış ama dağıtılmamış politika setleri (her turda yenilenir)."""
        return self._live or self.base_metadata

    def refresh_policy(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        """Panelden yayınlanan politika (Z1.3b, ADR-0067): öncelik, maruziyet, sahiplik onayı, uyarı kuralları bu turdan
        geçerli; saklama süreleri veritabanı işlevinin okuduğu tabloya onaylı setten uygulanır. Okunamazsa son değer
        kalır (tur durmaz)."""
        base = self.base_metadata
        if self._layer is None:
            self._layer = PolicyLayer(base)
        try:
            md = self._layer.current(conn)
            totals["retention_applied"] = int(conn.execute(
                "SELECT meta.apply_published_retention(%s)", (sorted(base.applied_changes),)).fetchone()[0] or 0)
        except psycopg.Error as exc:
            log.warning("yürürlükteki politika okunamadı, son değer kullanılıyor (%s)", type(exc).__name__)
            return
        if md is not self.metadata:
            self._live = None if md is base else md
            self.exposure.md = self.metadata
            self.licenses.md = self.metadata
            if self._grc is not None:
                self._grc.md = self.metadata  # GRC'ye giden kontroller (YZ-01, YZ-02) yürürlükteki politikayla
            self._rules = None
            log.info("yürürlükteki politika güncellendi")

    def campaigns(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        """Zamanı gelen etkin kampanyalar ve "şimdi çalıştır" istekleri. Önce emekliye ayrılan CI'ların açık kampanya
        görevleri iptal edilir (C1.10, göç 0093): sorumlunun listesinde kalmaz, GRC sonucunda istisna sayılmaz."""
        with conn.transaction():
            totals["campaign_tasks_cancelled"] += int(conn.execute(
                "SELECT gov.cancel_retired_campaign_tasks(%s)", (max(1, min(self.config.batch, 1000)),)).fetchone()[0])
        due = conn.execute("""SELECT sys_id FROM gov.campaign WHERE state = 'active' AND next_run_at <= now()
                               ORDER BY next_run_at LIMIT 5""").fetchall()
        for (cid,) in due:
            with conn.transaction():
                row = conn.execute("""SELECT schedule, schedule_tz FROM gov.campaign
                                       WHERE sys_id = %s AND state = 'active' AND next_run_at <= now()
                                       FOR UPDATE SKIP LOCKED""", (cid,)).fetchone()
                if row is None:
                    continue
                try:
                    nxt = next_run(row[0], row[1], datetime.now(UTC))
                except ValueError:
                    nxt = None  # geçersiz zamanlama: kampanya bir kez çalışır, API zaten doğrular
                conn.execute("UPDATE gov.campaign SET next_run_at = %s, last_run_at = now() WHERE sys_id = %s",
                             (nxt or datetime.now(UTC) + timedelta(days=36500), cid))  # geçersiz zamanlama: bir kez
                run = conn.execute("INSERT INTO gov.campaign_run (campaign, trigger) VALUES (%s, 'schedule') RETURNING id",
                                   (cid,)).fetchone()[0]
            totals["campaign_tasks"] += self.run_campaign(conn, cid, run)
        requested = conn.execute("""SELECT id, campaign FROM gov.campaign_run WHERE status = 'requested'
                                     ORDER BY id LIMIT 5""").fetchall()
        for run, cid in requested:
            claimed = conn.execute("UPDATE gov.campaign_run SET status = 'running', started_at = now() "
                                   "WHERE id = %s AND status = 'requested' RETURNING id", (run,)).fetchone()
            if claimed:
                conn.execute("UPDATE gov.campaign SET last_run_at = now() WHERE sys_id = %s", (cid,))
                totals["campaign_tasks"] += self.run_campaign(conn, cid, run)

    def run_campaign(self, conn: psycopg.Connection[Any], cid: str, run: int) -> int:
        """Kapsamdaki her CI için sorumlusuna görev; aynı CI için açık görev varsa yenisi açılmaz."""
        c = conn.execute("""SELECT name, kind, title, instructions, scope_class, scope_query, due_days, channel, max_tasks
                              FROM gov.campaign WHERE sys_id = %s""", (cid,)).fetchone()
        name, kind, title, instructions, scope_class, scope_query, due_days, channel, max_tasks = c

        def finish(status: str, note: str | None, **counts: int) -> None:
            conn.execute("""UPDATE gov.campaign_run SET status = %s, note = %s, finished_at = now(), in_scope = %s,
                                   created = %s, already_open = %s, unassigned = %s WHERE id = %s""",
                         (status, note, counts.get("in_scope"), counts.get("created"), counts.get("already_open"),
                          counts.get("unassigned"), run))

        try:
            where, params = campaign_scope(self.metadata, scope_class, scope_query)
        except ValueError as exc:
            finish("failed", str(exc)[:300])
            return 0
        total = conn.execute(f"SELECT count(*) FROM cmdb.cmdb_ci c WHERE {where}", params).fetchone()[0]  # noqa: S608 - koşul sözlükten derlendi, değerler parametre
        if total > max_tasks:
            finish("failed", f"Kapsamda {total} CI var; kampanya sınırı {max_tasks}. Kapsamı daraltın veya sınırı artırın.",
                   in_scope=total)
            return 0
        cis = conn.execute(f"SELECT c.sys_id, c.name, c.owned_by, c.managed_by, c.support_group FROM cmdb.cmdb_ci c "  # noqa: S608 - aynı
                           f"WHERE {where} ORDER BY c.name", params).fetchall()
        items = [{"ci": ci, "owned_by": owned, "managed_by": managed, "support_group": group, "source_ref": cid,
                  "dedup_key": f"campaign:{cid}:{ci}", "title": f"{title} — {ci_name}", "description": instructions}
                 for ci, ci_name, owned, managed, group in cis]
        try:
            res = open_ci_tasks(conn, items, kind=kind, source="campaign", due_days=due_days, channel=channel,
                                actor=CAMPAIGN_ACTOR, event=self._event, event_detail={"campaign": name, "run": run})
        except NoChannel as exc:
            finish("failed", str(exc), in_scope=total)
            return 0
        created, already, unassigned = len(res.created), res.already_open, res.unassigned
        finish("done", None, in_scope=total, created=created, already_open=already, unassigned=unassigned)
        log.info("kampanya %s (%s): kapsam=%d açılan=%d açıkta=%d atanmamış=%d", name, CAMPAIGN_KINDS.get(kind, kind),
                 total, created, already, unassigned)
        return created

    def due_events(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        """Son tarihi yaklaşan göreve bir kez "hatırlatma", geçene bir kez "süresi geçti" olayı."""
        for action, cond in (("reminded", "t.due_at > now() AND t.due_at <= now() + make_interval(days => %s)"),
                             ("overdue", "t.due_at <= now() AND %s::int IS NOT NULL")):
            rows = conn.execute(
                f"""SELECT t.sys_id, t.due_at FROM gov.task t
                     WHERE t.state = 'open' AND {cond}
                       AND NOT EXISTS (SELECT 1 FROM gov.task_event e WHERE e.task = t.sys_id AND e.action = %s)
                     LIMIT %s""", (REMIND_DAYS, action, self.config.batch)).fetchall()  # noqa: S608 - sabit koşullar
            for sys_id, due_at in rows:
                self._event(conn, sys_id, action, {"due_at": due_at.isoformat()})
                totals[action] += 1

    def heartbeat(self, conn: psycopg.Connection[Any], *, stopped: bool = False, failed_now: bool = False) -> None:
        row = conn.execute("""SELECT count(*) FILTER (WHERE delivery_status = 'pending'),
                                     count(*) FILTER (WHERE delivery_status = 'failed'),
                                     count(*) FILTER (WHERE external_closed AND state = 'open')
                                FROM gov.task WHERE state = 'open'""").fetchone()
        details = {"channel": self.channel_mode, "pending": row[0], "failed": row[1],
                   "external_closed": row[2], "role": self.leader.role, "webhooks": self.webhooks.mode, "grc": self.grc.mode,
                   "exposure": self.exposure.last, "licenses": self.licenses.last,
                   "notify": {"email": self.config.email_mode, "teams": self.config.teams_mode,
                              # Teams hedef adları sır değildir (adres sır dosyasında); yönlendirme seçimi için
                              "teams_targets": sorted(self.config.teams_webhooks),
                              **self.notifier.stats(conn)}}
        conn.execute(
            """INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, stopped_at, processed, failed,
                                                   last_error_at, poll_seconds, kind, details)
               VALUES (%(id)s, to_timestamp(%(started)s), now(), CASE WHEN %(stopped)s THEN now() END, %(processed)s,
                       %(failed)s, CASE WHEN %(failed_now)s THEN now() END, %(poll)s, 'governance', %(details)s)
               ON CONFLICT (worker_id) DO UPDATE SET seen_at = now(),
                 stopped_at = CASE WHEN %(stopped)s THEN now() END,
                 processed = EXCLUDED.processed, failed = EXCLUDED.failed,
                 last_error_at = COALESCE(EXCLUDED.last_error_at, ingest.worker_heartbeat.last_error_at),
                 poll_seconds = EXCLUDED.poll_seconds, details = EXCLUDED.details""",
            {"id": self.config.worker_id, "started": self.started_at, "stopped": stopped, "processed": self.processed,
             "failed": self.failed, "failed_now": failed_now, "poll": self.config.poll_seconds,
             "details": Jsonb(details)})

    # ------------------------------------------------------------------ döngü
    def run_once(self) -> dict[str, int]:
        with self.open() as conn:
            totals = self.cycle(conn)
            self.heartbeat(conn, stopped=True)
        return totals

    def serve(self) -> None:
        backoff = 1.0
        while not self.stop.is_set():
            try:
                with self.open() as conn:
                    conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(CHANNEL)))
                    log.info("görev çalışanı hazır: kimlik=%s kanal=%s", self.config.worker_id, self.channel_mode)
                    backoff = 1.0
                    self.cycle(conn)
                    while not self.stop.is_set():
                        notified = any(True for _ in conn.notifies(timeout=1.0, stop_after=1))
                        if notified or time.monotonic() - self._last_cycle >= self.config.poll_seconds:
                            self.cycle(conn)
                    self.heartbeat(conn, stopped=True)
            except psycopg.OperationalError as exc:
                log.warning("veritabanı bağlantısı yok (%s); %.0f sn sonra yeniden denenecek", type(exc).__name__,
                            backoff)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 60.0)
        log.info("görev çalışanı durdu: teslim=%d başarısız=%d", self.processed, self.failed)
