"""Süreç kayıtlarında iş süresi (E1.4, F4-06, ADR-0080): olaylar kaydın işlemi içinde, ilerleme okuma anında.

* ``sync``: kayıt açılınca ve her değişiklikte (güncelleme, durum geçişi, onay kararı) çağrılır. Koşulları
  ``evren_core.sla.evaluate`` değerlendirir (betik yok); bu modül ``itsm.task_sla`` satırlarını yazar ve iş notu
  cümlelerini döndürür. Politika yürürlüktekidir (``ctx.policy_md``; panelden değişir, dört göz).
* ``view``: kayıt panelindeki iş süreleri (aşama, geçen ve kalan iş süresi, yüzde, hedef anı, uyarı ve ihlal).
* ``filter_sql``: Kayıtlar listesinde "ihlal" ve "uyarı" süzgeci (saklanan hedef ve uyarı anıyla; görev çalışanı her
  turda yeniler).
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from evren_core.sla import KIND_TR, STAGE_TR, Action, SlaPolicy, SlaRow, duration_text, evaluate, progress

from .deps import Ctx

_COLS = ("sys_id", "sla", "sla_label", "kind", "schedule", "duration_seconds", "stage", "start_time", "end_time",
         "business_elapsed", "resumed_at", "pause_time", "pause_seconds", "planned_end_time", "warn_time",
         "has_breached", "breached_at", "warned_at")


def _rows(ctx: Ctx, task_id: str, *, lock: bool = False) -> list[dict[str, Any]]:
    q = (f"SELECT {', '.join(_COLS)} FROM itsm.task_sla WHERE task = %s ORDER BY start_time, sla_label"  # noqa: S608  # nosec B608 - sütun adları sabit listeden
         + (" FOR UPDATE" if lock else ""))
    return [dict(zip(_COLS, r, strict=True)) for r in ctx.conn.execute(q, (task_id,)).fetchall()]


def _times(pol: SlaPolicy, schedule: str, resumed_at: datetime, elapsed: int, duration: int) -> tuple[datetime, datetime]:
    sch = pol.schedule(schedule)
    return (sch.add(resumed_at, max(0, duration - elapsed)),
            sch.add(resumed_at, max(0, math.ceil(duration * pol.warn_pct / 100) - elapsed)))


def _attach(ctx: Ctx, pol: SlaPolicy, task_id: str, a: Action, me: str, now: datetime) -> str:
    d = a.definition
    start = a.start or now
    sch = pol.schedule(d.schedule)
    cols: dict[str, Any] = {"task": task_id, "sla": d.id, "sla_label": d.label, "kind": d.kind, "schedule": d.schedule,
                            "duration_seconds": d.seconds, "start_time": start, "sys_created_by": me, "sys_updated_by": me}
    if a.paused:   # kayıt duraklatan durumda açıldı: açılıştan bu yana geçen süre birikir, saat durur
        elapsed = sch.seconds_between(start, now)
        cols.update(stage="paused", business_elapsed=elapsed, pause_time=now)
        if elapsed >= d.seconds:
            cols.update(has_breached=True, breached_at=sch.add(start, d.seconds))
    else:
        planned, warn = _times(pol, d.schedule, start, 0, d.seconds)
        cols.update(stage="in_progress", resumed_at=start, planned_end_time=planned, warn_time=warn)
        if planned <= now:   # geriye dönük başlangıç hedefi çoktan geçmiş olabilir (öncelik değişti)
            cols.update(has_breached=True, breached_at=planned)
    ctx.conn.execute(f"INSERT INTO itsm.task_sla ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                     list(cols.values()))
    return f"İş süresi başladı: {d.label} ({duration_text(d.duration_minutes, sch)}, {sch.label})."


def _elapsed_now(pol: SlaPolicy, row: dict[str, Any], now: datetime) -> int:
    if row["stage"] == "in_progress" and row["resumed_at"] is not None:
        return row["business_elapsed"] + pol.schedule(row["schedule"]).seconds_between(row["resumed_at"], now)
    return int(row["business_elapsed"])


def _update(ctx: Ctx, sid: str, me: str, **cols: Any) -> None:
    sets = ", ".join(f"{k} = %s" for k in cols)
    ctx.conn.execute(f"UPDATE itsm.task_sla SET {sets}, sys_updated_on = now(), sys_updated_by = %s WHERE sys_id = %s",  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                     [*cols.values(), me, sid])


def _breach(row: dict[str, Any], elapsed: int, now: datetime) -> dict[str, Any]:
    if row["has_breached"] or elapsed < row["duration_seconds"]:
        return {}
    return {"has_breached": True, "breached_at": row["planned_end_time"] or now}


def _apply(ctx: Ctx, pol: SlaPolicy, row: dict[str, Any], a: Action, me: str, now: datetime, why: str) -> str:
    label = row["sla_label"]
    elapsed = _elapsed_now(pol, row, now)
    paused_for = int((now - row["pause_time"]).total_seconds()) if row["pause_time"] is not None else 0
    if a.kind == "pause":
        _update(ctx, row["sys_id"], me, stage="paused", business_elapsed=elapsed, resumed_at=None, pause_time=now,
                planned_end_time=None, warn_time=None, **_breach(row, elapsed, now))
        return f"İş süresi duraklatıldı: {label} ({why})."
    if a.kind == "resume":
        planned, warn = _times(pol, row["schedule"], now, elapsed, row["duration_seconds"])
        _update(ctx, row["sys_id"], me, stage="in_progress", resumed_at=now, pause_time=None,
                pause_seconds=row["pause_seconds"] + paused_for, planned_end_time=planned, warn_time=warn)
        return f"İş süresi sürüyor: {label}."
    final = {"stage": "completed" if a.kind == "complete" else "cancelled", "end_time": now, "business_elapsed": elapsed,
             "resumed_at": None, "pause_time": None, "pause_seconds": row["pause_seconds"] + paused_for,
             "planned_end_time": None, "warn_time": None, **_breach(row, elapsed, now)}
    _update(ctx, row["sys_id"], me, **final)
    if a.kind == "cancel":
        return f"İş süresi iptal edildi: {label} ({why})."
    late = final.get("has_breached") or row["has_breached"]
    sch = pol.schedule(row["schedule"])
    verdict = f"hedef aşıldı ({sch.text(elapsed - row['duration_seconds'])} geç)" if late else "hedef tuttu"
    return f"İş süresi tamamlandı: {label}, {sch.text(elapsed)} — {verdict}."


def sync(ctx: Ctx, task_id: str, cls: str, state: int | None, priority: int | None, opened_at: datetime, me: str,
         now: datetime) -> list[str]:
    """Kaydın iş sürelerini bugünkü durum ve önceliğe göre günceller; iş notu cümlelerini döndürür."""
    pol = ctx.policy_md.sla_policy
    if cls not in pol.tables:
        return []
    model = ctx.state.metadata.tasks
    rows = _rows(ctx, task_id, lock=True)
    acts = evaluate(pol, cls, state, priority, [SlaRow(r["sys_id"], r["sla"], r["stage"]) for r in rows],
                    initial_state=model.initial_state(cls), opened_at=opened_at, now=now)
    by_id = {r["sys_id"]: r for r in rows}
    state_label = model.choice_label(cls, "state", state) or str(state)
    notes: list[str] = []
    # Önce iptal ve tamamlama (aynı tanımın yenisi sonra bağlanır: işleyen satır tektir)
    for a in sorted(acts, key=lambda x: x.kind == "attach"):
        if a.kind == "attach":
            notes.append(_attach(ctx, pol, task_id, a, me, now))
            continue
        assert a.row is not None
        why = (f"öncelik {priority}" if a.kind == "cancel" and not a.definition.matches(priority)
               else f"kayıt '{state_label}' durumunda")
        notes.append(_apply(ctx, pol, by_id[a.row.sys_id], a, me, now, why))
    return notes


def view(ctx: Ctx, task_id: str, now: datetime) -> list[dict[str, Any]]:
    """Kayıt panelindeki iş süreleri: işleyenler önce, sonra tamamlanan ve iptal edilenler."""
    pol = ctx.policy_md.sla_policy
    out = []
    for r in _rows(ctx, task_id):
        sch = pol.schedule(r["schedule"])
        p = progress(r["stage"], r["business_elapsed"], r["resumed_at"], r["duration_seconds"], sch,
                     warn_pct=pol.warn_pct, now=now)
        breached = p.breached or r["has_breached"]
        state = ("breached" if breached else "warning" if p.warning and r["stage"] in ("in_progress", "paused")
                 else "ok")
        out.append({"sys_id": r["sys_id"], "sla": r["sla"], "label": r["sla_label"], "kind": r["kind"],
                    "kind_label": KIND_TR.get(r["kind"], r["kind"]), "stage": r["stage"],
                    "stage_label": STAGE_TR[r["stage"]], "schedule": sch.label if sch.id == r["schedule"] else "7/24",
                    "duration": sch.text(r["duration_seconds"]), "elapsed": sch.text(p.elapsed),
                    "elapsed_seconds": p.elapsed, "left": sch.text(p.left), "left_seconds": p.left,
                    "pct": p.pct, "state": state, "has_breached": breached,
                    "start_time": r["start_time"].isoformat(),
                    "end_time": r["end_time"].isoformat() if r["end_time"] else None,
                    "planned_end_time": p.planned_end.isoformat() if p.planned_end else None,
                    "breached_at": r["breached_at"].isoformat() if r["breached_at"] else None,
                    "pause_seconds": r["pause_seconds"]})
    rank = {"in_progress": 0, "paused": 1, "completed": 2, "cancelled": 3}
    return sorted(out, key=lambda x: (rank[x["stage"]], x["start_time"]))


#: Kayıtlar listesi süzgeci: kayıtta ihlal edilmiş ya da uyarı eşiğini geçmiş (işleyen ya da duraklatılmış) süre
FILTER_SQL = {
    "breached": """EXISTS (SELECT 1 FROM itsm.task_sla s WHERE s.task = t.sys_id AND s.stage <> 'cancelled'
                       AND (s.has_breached OR (s.stage = 'in_progress' AND s.planned_end_time <= now())))""",
    "warning": """EXISTS (SELECT 1 FROM itsm.task_sla s WHERE s.task = t.sys_id AND NOT s.has_breached
                      AND ((s.stage = 'in_progress' AND s.warn_time <= now() AND s.planned_end_time > now())
                           OR (s.stage = 'paused' AND s.business_elapsed * 100 >= %(warn_pct)s * s.duration_seconds)))""",
}


def list_marks(ctx: Ctx, task_ids: list[str], now: datetime) -> dict[str, str]:
    """Listede kayıt başına en kötü iş süresi durumu: ``breached`` | ``warning`` (işleyen ve duraklatılan süreler)."""
    if not task_ids:
        return {}
    pol = ctx.policy_md.sla_policy
    marks: dict[str, str] = {}
    for task, stage, elapsed, resumed, duration, schedule, breached in ctx.conn.execute(
            """SELECT task, stage, business_elapsed, resumed_at, duration_seconds, schedule, has_breached
                 FROM itsm.task_sla WHERE task = ANY(%s::bpchar[]) AND stage IN ('in_progress', 'paused')""",
            (task_ids,)).fetchall():
        p = progress(stage, elapsed, resumed, duration, pol.schedule(schedule), warn_pct=pol.warn_pct, now=now)
        mark = "breached" if p.breached or breached else "warning" if p.warning else None
        if mark == "breached" or (mark == "warning" and marks.get(task) != "breached"):
            marks[task] = mark
    return marks
