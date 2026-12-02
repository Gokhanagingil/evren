"""İş süresi hedefleri ve onay hatırlatması (E1.4, F4-06, ADR-0080): görev çalışanı her turda sınar.

* **İşleyen süreler** (``itsm.task_sla``, aşaması Sürüyor): ilerleme okuma anındaki hesapla aynıdır
  (``evren_core.sla.progress``; yürürlükteki takvim ve tatiller). Uyarı eşiği geçilince ``warned_at``, hedef dolunca
  ``has_breached`` ve ``breached_at`` (hedefin dolduğu an) yazılır, bildirim üretilir (bir kez). Takvim, tatil ya da
  uyarı eşiği değişmişse hedef ve uyarı anı yenilenir (Kayıtlar listesinin süzgeci bu anları kullanır).
* **Karar bekleyen onaylar** (``itsm.sysapproval_approver``): politikadaki süreyi (``approval_reminder_hours``) geçen
  satır için onaylayan gruba bir kez hatırlatma (E1.3'te ertelenmişti).

Görev çalışanı satır eklemez ve aşamayı değiştirmez: olaylar (bağlama, duraklatma, tamamlama) kaydın işlemi içinde
API'dedir. Tek etkin örnek kilidiyle bildirim iki kez üretilmez; ayrıca her bildirimin ``dedup_key``'i tektir.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import psycopg

from evren_core.metadata import Metadata
from evren_core.notify import ApprovalWait, SlaInfo, approval_reminder_drafts, sla_drafts
from evren_core.sla import progress

from .notifier import insert_drafts

__all__ = ["watch"]

log = logging.getLogger("evren.governance.sla")
ACTOR = "evren:is-suresi"


def _sla(conn: psycopg.Connection[Any], md: Metadata, now: datetime, batch: int, out: dict[str, int]) -> None:
    pol = md.sla_policy
    rows = conn.execute(
        """SELECT s.sys_id, s.business_elapsed, s.resumed_at, s.duration_seconds, s.schedule, s.sla_label, s.warned_at,
                  s.has_breached, s.planned_end_time, s.warn_time, t.number, t.short_description, t.assigned_to,
                  t.assignment_group
             FROM itsm.task_sla s JOIN itsm.task t ON t.sys_id = s.task
            WHERE s.stage = 'in_progress'
            ORDER BY s.planned_end_time NULLS FIRST LIMIT %s""", (batch,)).fetchall()
    for (sid, elapsed, resumed, duration, schedule, label, warned_at, breached, planned_old, warn_old, number, title,
         user, group) in rows:
        p = progress("in_progress", elapsed, resumed, duration, pol.schedule(schedule), warn_pct=pol.warn_pct, now=now)
        sets: dict[str, Any] = {}
        if p.planned_end != planned_old or p.warn_at != warn_old:
            sets.update(planned_end_time=p.planned_end, warn_time=p.warn_at)
        kind = None
        if p.breached and not breached:
            sets.update(has_breached=True, breached_at=min(p.planned_end or now, now))
            kind = "breached"
        elif p.warning and warned_at is None and not breached:
            sets["warned_at"] = now
            kind = "warning"
        if not sets:
            continue
        with conn.transaction():
            cols = ", ".join(f"{k} = %s" for k in sets)
            done = conn.execute(
                f"UPDATE itsm.task_sla SET {cols}, sys_updated_on = now(), sys_updated_by = %s "  # noqa: S608  # nosec B608 - sütun adları sabit
                "WHERE sys_id = %s AND stage = 'in_progress'", [*sets.values(), ACTOR, sid]).rowcount
            if done != 1:   # bu arada duraklatıldı ya da tamamlandı (API kaydın işleminde)
                continue
            if "planned_end_time" in sets:
                out["sla_refreshed"] += 1
            if kind is not None:
                out[f"sla_{kind}"] += 1
                when = pol.schedule(schedule).text(p.left if kind == "warning" else -p.left)
                out["notifications"] += insert_drafts(conn, sla_drafts(kind, SlaInfo(
                    sid, number, title or "", label, p.pct, when, user, group)), actor=ACTOR)


def _approvals(conn: psycopg.Connection[Any], md: Metadata, batch: int, out: dict[str, int]) -> None:
    hours = md.sla_policy.approval_reminder_hours
    rows = conn.execute(
        """SELECT a.sys_id, a."group", t.number, t.short_description,
                  floor(extract(epoch FROM now() - a.sys_created_on) / 3600)::int
             FROM itsm.sysapproval_approver a JOIN itsm.task t ON t.sys_id = a.sysapproval
            WHERE a.state = 'requested' AND a.sys_created_on <= now() - make_interval(hours => %s)
              AND NOT EXISTS (SELECT 1 FROM notify.notification n WHERE n.dedup_key = 'approval:' || a.sys_id || ':reminder')
            ORDER BY a.sys_created_on LIMIT %s""", (hours, batch)).fetchall()
    for line, group, number, title, waited in rows:
        made = insert_drafts(conn, approval_reminder_drafts(ApprovalWait(line, number, title or "", group, waited)),
                             actor=ACTOR)
        out["approval_reminders"] += made
        out["notifications"] += made


def watch(conn: psycopg.Connection[Any], md: Metadata, *, now: datetime | None = None,
          batch: int = 2000) -> dict[str, int]:
    """Bir sınama turu. Döner: uyarılan, ihlal edilen, hedefi yenilenen süre; onay hatırlatması; bildirim sayıları."""
    out = {"sla_warning": 0, "sla_breached": 0, "sla_refreshed": 0, "approval_reminders": 0, "notifications": 0}
    now = now or datetime.now(UTC)
    _sla(conn, md, now, batch, out)
    _approvals(conn, md, batch, out)
    return out
