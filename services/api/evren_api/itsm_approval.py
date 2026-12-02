"""Süreç kayıtlarında onay (E1.3, F4-06, ADR-0079): onay isteği, karar ve kaydın ilerlemesi.

Onay isteyen duruma (metadata: durumun ``approval`` tanımı) girişte kimin onaylayacağı politikadan çıkar. Değişiklikte
(``change_risk``) risk Z1.1'in hesabıyla bulunur (etkilenen CI'lar, pencere, tür; ServiceNow'daki etkin değişikliklerle
çakışma) ve Z1.3'ün onay kuralı uygulanır: düzeyde onay gerekli mi, hangi gruplar. Standart (önceden onaylı) değişiklikte
ve onayın gerekmediği düzeyde kayıt onaylı geçişle kendiliğinden ilerler. Evren ServiceNow'a yazmaz (kural 11).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from evren_core.approval import Line
from evren_core.change_risk import LEVEL_TR

from .change_view import Change, active_changes, gather, now_utc, risk, visible, windows
from .deps import Ctx


def assess_change(ctx: Ctx, cis: list[str], values: dict[str, Any]) -> tuple[str, str, tuple[str, ...], bool]:
    """Değişiklik kaydının risk düzeyi, gerekçe cümlesi, onaylayan gruplar ve onayın gerekip gerekmediği."""
    policy = ctx.policy_md.change_risk_policy
    now = now_utc()

    def _t(v: Any) -> datetime | None:
        if isinstance(v, datetime):
            return v
        try:
            return datetime.fromisoformat(v) if v else None
        except ValueError:
            return None
    ch = Change("evren", "(evren)", None, values.get("type"), "authorize", None, _t(values.get("start_date")),
                _t(values.get("end_date")), None, None, list(cis), list(cis))
    actives = active_changes(ctx, policy, now)
    gc = gather(ctx, {c for a in [*actives, ch] for c in a.cis}, policy)
    shown = {a.number for a in actives if visible(a, gc, ctx)}
    a, _cols, _svcs = risk(ch, gc, windows(actives, gc, now), policy, ctx, now, shown)
    if values.get("type") in policy.preapproved_types:
        return a.level, "Önceden onaylı model (standart değişiklik): ayrıca onay aranmaz.", (), False
    rule = policy.approval[a.level]
    if not rule.required:
        return a.level, f"{a.text} {LEVEL_TR[a.level]} riskte onay gerekmiyor.", (), False
    return a.level, f"{a.text} {LEVEL_TR[a.level]} riskte onay gerekir.", rule.groups, True


def lines(ctx: Ctx, task_id: str, iteration: int | None = None) -> list[dict[str, Any]]:
    """Kaydın onay satırları (son tur önce)."""
    rows = ctx.conn.execute(
        """SELECT a.sys_id, a."group", g.name, a.approver, coalesce(u.name, u.user_name), a.state, a.iteration, a.level,
                  a.reason, a.requested_by, a.comments, a.acted_by, a.acted_at, a.sys_created_on
             FROM itsm.sysapproval_approver a
             LEFT JOIN ref.sys_user_group g ON g.sys_id = a."group"
             LEFT JOIN ref.sys_user u ON u.sys_id = a.approver
            WHERE a.sysapproval = %s AND (%s::int IS NULL OR a.iteration = %s::int)
            ORDER BY a.iteration DESC, g.name NULLS LAST, a.sys_created_on""", (task_id, iteration, iteration)).fetchall()
    keys = ("sys_id", "group", "group_name", "approver", "approver_name", "state", "iteration", "level", "reason",
            "requested_by", "comments", "acted_by", "acted_at", "requested_at")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def as_lines(rows: list[dict[str, Any]]) -> list[Line]:
    return [Line(r["sys_id"], r["group"], r["state"], r["requested_by"]) for r in rows]


def current_iteration(ctx: Ctx, task_id: str) -> int:
    row = ctx.conn.execute("SELECT coalesce(max(iteration), 0) FROM itsm.sysapproval_approver WHERE sysapproval = %s",
                           (task_id,)).fetchone()
    return int(row[0]) if row else 0


def request(ctx: Ctx, task_id: str, cls: str, groups: tuple[str, ...], level: str, reason: str, me: str) -> int:
    """Yeni onay turu: grup başına bir satır; grup yoksa Onaylayıcı rolüne açık tek satır. Tur numarasını döner."""
    it = current_iteration(ctx, task_id) + 1
    known = {r[0] for r in ctx.conn.execute("SELECT sys_id FROM ref.sys_user_group WHERE sys_id = ANY(%s::bpchar[])",
                                            (list(groups),)).fetchall()} if groups else set()
    for g in [x for x in groups if x in known] or [None]:
        ctx.conn.execute(
            """INSERT INTO itsm.sysapproval_approver (sysapproval, source_table, "group", state, iteration, level, reason,
                                                     requested_by, sys_created_by, sys_updated_by)
               VALUES (%s, %s, %s, 'requested', %s, %s, %s, %s, %s, %s)""",
            (task_id, cls, g, it, level, reason[:1000], me, me, me))
    return it


def close_pending(ctx: Ctx, task_id: str, state: str, me: str) -> int:
    """Bekleyen satırları kapatır (Yeni'ye dönüşte ve iptalde ``cancelled``; retten sonra ``not_required``)."""
    return ctx.conn.execute(
        """UPDATE itsm.sysapproval_approver SET state = %s, sys_updated_on = now(), sys_updated_by = %s
            WHERE sysapproval = %s AND state = 'requested'""", (state, me, task_id)).rowcount
