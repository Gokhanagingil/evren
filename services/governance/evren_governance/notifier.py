"""Bildirim üreticisi ve teslimcisi (U8.9, ADR-0040).

Tur sırası:

1. **Görev olayları** (``gov.task_event``, kaldığı yerden): atama, hatırlatma, süre aşımı → atanana; süre aşımında
   tırmanma (grubun yöneticisi, yoksa Konfigürasyon yöneticisi). Aynı olay için ikinci bildirim üretilmez.
2. **Uyarı geçişleri** (ateşlendi, çözüldü) → kuralın rollerine.
3. **Teslim planı:** yeni bildirimlerin dış kanal hedefleri (kişinin/grubun e-postası, rol ve grup yönlendirmeleri).
4. **Gönderim:** zamanı gelen teslimler; hata olursa artan aralıkla yeniden denenir, ``max_attempts`` sonra başarısız.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

import psycopg

from evren_core.notify import (
    EXCEPTION_NOTICE_DAYS,
    Draft,
    ExceptionInfo,
    Recipient,
    Route,
    StaleCandidate,
    TaskInfo,
    alert_drafts,
    delivery_targets,
    email_message,
    exception_drafts,
    match_assignment_drafts,
    retirement_digest_drafts,
    retirement_group_drafts,
    retirement_owner_drafts,
    task_drafts,
    teams_card,
)
from evren_core.rule_center import EXCEPTION_KINDS

from .delivery import DeliveryError, EmailChannel, TeamsChannel
from .ops_watch import Transition

__all__ = ["Notifier"]

log = logging.getLogger("evren.governance.notify")
TASK_ACTIONS = ("created", "reassigned", "transferred", "reminded", "overdue")


#: Şirketi müşteri olan kişiye başka müşterinin (ya da sağlayıcının) CI'ı hakkında bildirim gitmez (T1.5, ADR-0102):
#: CI'ın sahibi ya da görevin sorumlusu veri hatasıyla başka müşterinin personeli olabilir; ad ve görev metni sızmaz.
_CROSS_CUSTOMER = """SELECT ref.customer_of(u.company::text) IS NOT NULL
                            AND ref.customer_of(u.company::text) IS DISTINCT FROM ref.customer_of(c.company::text)
                       FROM ref.sys_user u, cmdb.cmdb_ci c WHERE u.sys_id = %s AND c.sys_id = %s"""


def insert_drafts(conn: psycopg.Connection[Any], drafts: Iterable[Draft], actor: str = "evren:bildirim") -> int:
    n = 0
    for d in drafts:
        if d.audience_kind == "user" and d.ci:
            cross = conn.execute(_CROSS_CUSTOMER, (d.audience, d.ci)).fetchone()
            if cross and cross[0]:
                log.warning("Bildirim üretilmedi: alıcı başka bir müşterinin personeli (%s, CI %s)", d.kind, d.ci)
                continue
        row = conn.execute(
            """INSERT INTO notify.notification (kind, severity, audience_kind, audience, title, body, link, source,
                                                dedup_key, created_by, ci)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (dedup_key) DO NOTHING RETURNING seq""",
            (d.kind, d.severity, d.audience_kind, d.audience, d.title, d.body, d.link, d.source, d.dedup_key,
             actor, d.ci)).fetchone()
        n += row is not None
    return n


class Notifier:
    def __init__(self, *, email: EmailChannel | None, teams: TeamsChannel | None, base_url: str | None,
                 batch: int = 100, max_attempts: int = 6) -> None:
        self.email, self.teams, self.base_url = email, teams, base_url
        self.batch, self.max_attempts = batch, max_attempts

    # ------------------------------------------------------------------ üretim
    def from_tasks(self, conn: psycopg.Connection[Any]) -> int:
        made = 0
        with conn.transaction():
            conn.execute("INSERT INTO notify.cursor (stream, last_id) VALUES ('task_event', 0) ON CONFLICT DO NOTHING")
            last = conn.execute("SELECT last_id FROM notify.cursor WHERE stream = 'task_event' FOR UPDATE").fetchone()[0]
            rows = conn.execute(
                """SELECT e.id, e.action, t.sys_id, t.number, t.title, t.due_at, t.assignee_user, t.assignee_group,
                          g.manager, c.name, c.sys_id, to_char(t.due_at AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY')
                     FROM gov.task_event e JOIN gov.task t ON t.sys_id = e.task
                     LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignee_group
                     LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = t.ci_sys_id
                    WHERE e.id > %s ORDER BY e.id LIMIT %s""", (last, self.batch)).fetchall()
            for eid, action, *task, due_text in rows:
                if action in TASK_ACTIONS:
                    info = TaskInfo(*task)
                    made += insert_drafts(conn, task_drafts(eid, action, info, due_text=due_text or ""))
            if rows:
                conn.execute("UPDATE notify.cursor SET last_id = %s, updated_at = now() WHERE stream = 'task_event'",
                             (rows[-1][0],))
        return made

    def from_exceptions(self, conn: psycopg.Connection[Any]) -> int:
        """Kural istisnaları (K1.3): onay bekleyen, süresi yaklaşan ve son bir haftada süresi dolan. Tekrar üretilmez
        (``dedup_key``); tablo küçüktür ve her tur taranır."""
        rows = conn.execute(
            """SELECT e.sys_id, e.kind, e.status, e.requested_by, extract(day FROM e.valid_until - now())::int,
                      coalesce(c.name, '(adsız)'), e.attribute, e.blocked_source, e.data_source, e.source_key
                 FROM ingest.rule_exception e LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = e.ci_sys_id
                WHERE e.status = 'pending'
                   OR (e.status = 'active' AND e.valid_until <= now() + make_interval(days => %s))
                   OR (e.status = 'expired' AND e.ended_at >= now() - interval '7 days')
                ORDER BY e.requested_at LIMIT %s""", (EXCEPTION_NOTICE_DAYS, self.batch)).fetchall()
        made = 0
        for sid, kind, status, by, days, ci, attr, blocked, ds, key in rows:
            target = {"attribute_block": f"{ci} · {attr} alanı · {blocked}", "ignore_record": f"{ds} · {key}",
                      "no_merge": f"{ds} · {key} ↛ {ci}"}[kind]
            made += insert_drafts(conn, exception_drafts(ExceptionInfo(sid, EXCEPTION_KINDS[kind], target, status, by,
                                                                       days)))
        return made

    def from_staleness(self, conn: psycopg.Connection[Any]) -> int:
        """Emekliye ayırma adayları (C1.9b): son bir günde aday olanlar varsa Veri sorumlusu rolüne günlük özet; adayın
        etkin sahibi varsa sahibine bir kez bilgi. Aday aşamasına geçiş ``updated_at``'tadır (aşama yalnız değişince
        güncellenir). Görev çalışanı öneriyi yalnız okur; karar Eskime sayfasındadır."""
        new, open_total, day = self.candidate_counts(conn)
        made = insert_drafts(conn, retirement_digest_drafts(day, new, open_total))
        rows = conn.execute(
            """SELECT s.sys_id, c.sys_id, coalesce(c.name, '(adsız)'), coalesce(d.label_tr, c.sys_class_name),
                      greatest(0, extract(day FROM now() - s.last_seen))::int, u.sys_id
                 FROM insight.staleness_case s
                 JOIN cmdb.cmdb_ci c ON c.sys_id = s.ci_sys_id
                 JOIN ref.sys_user u ON u.sys_id = c.owned_by AND u.active
                 LEFT JOIN meta.sys_db_object d ON d.name = c.sys_class_name
                WHERE s.status = 'open' AND s.stage = 'candidate'
                  AND NOT EXISTS (SELECT 1 FROM notify.notification n WHERE n.dedup_key = 'staleness_case:' || s.sys_id
                                                                                     || ':owner')
                ORDER BY s.updated_at LIMIT %s""", (self.batch,)).fetchall()
        for case_id, ci, name, label, days, owner in rows:
            made += insert_drafts(conn, retirement_owner_drafts(StaleCandidate(case_id, ci, name, label, days, owner)))
        groups = conn.execute(  # destek grubuna da bir kez (C2.2)
            """SELECT s.sys_id, c.sys_id, coalesce(c.name, '(adsız)'), coalesce(d.label_tr, c.sys_class_name),
                      greatest(0, extract(day FROM now() - s.last_seen))::int, g.sys_id
                 FROM insight.staleness_case s
                 JOIN cmdb.cmdb_ci c ON c.sys_id = s.ci_sys_id
                 JOIN ref.sys_user_group g ON g.sys_id = c.support_group AND g.active
                 LEFT JOIN meta.sys_db_object d ON d.name = c.sys_class_name
                WHERE s.status = 'open' AND s.stage = 'candidate'
                  AND NOT EXISTS (SELECT 1 FROM notify.notification n WHERE n.dedup_key = 'staleness_case:' || s.sys_id
                                                                                     || ':group')
                ORDER BY s.updated_at LIMIT %s""", (self.batch,)).fetchall()
        for case_id, ci, name, label, days, group in groups:
            made += insert_drafts(conn, retirement_group_drafts(StaleCandidate(case_id, ci, name, label, days, ""), group))
        return made

    def from_queue(self, conn: psycopg.Connection[Any]) -> int:
        """Eşleştirme kuyruğunda atama (C2.2): son yedi günde ataması yapılmış açık kayıtlar için atanan kişiye (kişi
        yoksa gruba) tek bildirim; sayısı atananın bütün açık kayıtları. Yeni atama yeni bildirim üretir (son atama anı
        tekrar anahtarında). Görev çalışanı kuyruktan yalnız atama sütunlarını okur (göç 0108)."""
        rows = conn.execute(
            """WITH a AS (
                 SELECT CASE WHEN m.assigned_user IS NOT NULL THEN 'user' ELSE 'group' END AS kind,
                        coalesce(m.assigned_user, m.assigned_group)::text AS aud,
                        max(m.assigned_at) FILTER (WHERE m.assigned_at > now() - interval '7 days') AS latest,
                        count(*) AS n
                   FROM ingest.match_candidate m
                  WHERE m.status = 'open' AND (m.assigned_user IS NOT NULL OR m.assigned_group IS NOT NULL)
                  GROUP BY 1, 2)
               SELECT a.kind, a.aud, a.n, extract(epoch FROM a.latest)::bigint
                 FROM a
                 LEFT JOIN ref.sys_user u ON a.kind = 'user' AND u.sys_id::text = a.aud
                 LEFT JOIN ref.sys_user_group g ON a.kind = 'group' AND g.sys_id::text = a.aud
                WHERE a.latest IS NOT NULL AND coalesce(u.active, g.active, false)
                  AND NOT EXISTS (SELECT 1 FROM notify.notification n
                                   WHERE n.dedup_key = 'match_assign:' || a.kind || ':' || a.aud || ':'
                                                       || extract(epoch FROM a.latest)::bigint)
                LIMIT %s""", (self.batch,)).fetchall()
        made = 0
        for kind, aud, n, latest in rows:
            made += insert_drafts(conn, match_assignment_drafts(kind, aud.strip(), int(n), int(latest)))
        return made

    @staticmethod
    def candidate_counts(conn: psycopg.Connection[Any]) -> tuple[int, int, str]:
        """Açık emekliye ayırma adayları: son bir günde aday olan, toplam ve özetin günü (İstanbul saatiyle)."""
        new, open_total, day = conn.execute(
            """SELECT count(*) FILTER (WHERE updated_at >= now() - interval '1 day'), count(*),
                      to_char(now() AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD')
                 FROM insight.staleness_case WHERE status = 'open' AND stage = 'candidate'""").fetchone()
        return int(new), int(open_total), str(day)

    def from_alerts(self, conn: psycopg.Connection[Any], transitions: Iterable[Transition]) -> int:
        made = 0
        for t in transitions:
            made += insert_drafts(conn, alert_drafts(t.alert_id, t.action, title=t.title, detail=t.detail,
                                                     advice=t.rule.advice, severity=t.rule.severity,
                                                     audience=t.rule.audience))
        return made

    # ------------------------------------------------------------------ teslim
    @property
    def email_on(self) -> bool:
        return self.email is not None

    def _teams_targets(self, routes: Iterable[Route]) -> set[str]:
        if self.teams is None:
            return set()
        known = self.teams.targets
        wanted = {r.target for r in routes if r.channel == "teams"}
        return wanted if known is None else wanted & set(known)

    def plan(self, conn: psycopg.Connection[Any]) -> int:
        planned = 0
        with conn.transaction():
            conn.execute("INSERT INTO notify.cursor (stream, last_id) VALUES ('delivery_plan', 0) ON CONFLICT DO NOTHING")
            last = conn.execute("SELECT last_id FROM notify.cursor WHERE stream = 'delivery_plan' FOR UPDATE"
                                ).fetchone()[0]
            rows = conn.execute(
                """SELECT n.seq, n.sys_id, n.kind, n.severity, n.audience_kind, n.audience, n.source,
                          u.email, g.email,
                          t.channel IS DISTINCT FROM 'evren' AND t.external_ref IS NOT NULL
                     FROM notify.notification n
                     LEFT JOIN ref.sys_user u ON n.audience_kind = 'user' AND u.sys_id = n.audience
                     LEFT JOIN ref.sys_user_group g ON n.audience_kind = 'group' AND g.sys_id = n.audience
                     LEFT JOIN gov.task t ON n.source = 'task:' || t.sys_id
                    WHERE n.seq > %s ORDER BY n.seq LIMIT %s""", (last, self.batch)).fetchall()
            for seq, nid, kind, severity, aud_kind, aud, _source, user_email, group_email, external in rows:
                routes = [Route(c, t, m) for c, t, m in conn.execute(
                    """SELECT channel, target, min_severity FROM notify.route
                        WHERE active AND audience_kind = %s AND audience = %s""", (aud_kind, aud)).fetchall()]
                rcpt = Recipient(user_email=user_email, group_email=group_email, routes=routes,
                                 external_task=bool(external) and kind != "test")
                for channel, target in delivery_targets(aud_kind, severity, rcpt, email_on=self.email_on,
                                                        teams_targets=self._teams_targets(routes)):
                    conn.execute("""INSERT INTO notify.delivery (notification, channel, target) VALUES (%s, %s, %s)
                                    ON CONFLICT DO NOTHING""", (nid, channel, target))
                    planned += 1
                last = seq
            if rows:
                conn.execute("UPDATE notify.cursor SET last_id = %s, updated_at = now() WHERE stream = 'delivery_plan'",
                             (last,))
        return planned

    def send_due(self, conn: psycopg.Connection[Any]) -> tuple[int, int]:
        """Zamanı gelen teslimleri gönderir: (gönderilen, başarısız sayılan)."""
        sent = failed = 0
        rows = conn.execute(
            """SELECT d.id, d.channel, d.target, d.attempts, n.title, n.body, n.link, n.severity
                 FROM notify.delivery d JOIN notify.notification n ON n.sys_id = d.notification
                WHERE d.status = 'pending' AND d.next_try_at <= now() ORDER BY d.id LIMIT %s""",
            (self.batch,)).fetchall()
        for did, channel, target, attempts, title, body, link, severity in rows:
            n = {"title": title, "body": body, "link": link, "severity": severity}
            try:
                if channel == "email":
                    if self.email is None:
                        raise DeliveryError("E-posta kanalı kapalı")
                    subject, text = email_message(n, self.base_url)
                    self.email.send(target, subject, text)
                else:
                    if self.teams is None:
                        raise DeliveryError("Teams kanalı kapalı")
                    self.teams.send(target, teams_card(n, self.base_url))
            except DeliveryError as exc:
                attempts += 1
                final = attempts >= self.max_attempts
                conn.execute(
                    """UPDATE notify.delivery SET attempts = %s, last_error = %s, next_try_at = now() + %s,
                              status = CASE WHEN %s THEN 'failed' ELSE 'pending' END WHERE id = %s""",
                    (attempts, str(exc)[:300], timedelta(minutes=2 ** min(attempts, 8)), final, did))
                failed += final
                log.warning("bildirim teslim edilemedi (%s, deneme %d): %s", channel, attempts, exc)
                continue
            conn.execute("UPDATE notify.delivery SET status = 'sent', sent_at = now(), attempts = %s, last_error = NULL "
                         "WHERE id = %s", (attempts + 1, did))
            sent += 1
        return sent, failed

    @staticmethod
    def stats(conn: psycopg.Connection[Any]) -> dict[str, int]:
        pending, failed = conn.execute(
            """SELECT count(*) FILTER (WHERE status = 'pending'),
                      count(*) FILTER (WHERE status = 'failed' AND created_at > now() - interval '1 day')
                 FROM notify.delivery""").fetchone()
        firing = conn.execute("SELECT count(*) FROM ops.alert WHERE state = 'firing'").fetchone()[0]
        return {"pending": pending, "failed_24h": failed, "alerts_firing": firing}
