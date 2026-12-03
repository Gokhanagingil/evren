"""Değişiklikler (Z1.1, F3-06, ADR-0065; O1: liste, ayrıntı ve risk ucu değişiklik yönetimiyle ITSM'e devredildi,
donmuşken 410 — "bir CI'da ne değişti?" açık kalır, ADR-0096): risk düzeyi ve gerekçesi, çakışan değişiklik, planlanan ↔ gözlenen,
taslak değişikliğin riski ve bir CI'da "ne değişti?".

Yalnız okur; ServiceNow'a yazmaz (kural 11: risk ServiceNow alanına taşınmaz, Evren'de ve API'de görünür). Değişiklik
listede ancak CI'larından biri okunabiliyorsa görünür; görme yetkisi dışındaki CI'ın, hizmetin ve çakışan kaydın adı
yanıta girmez. Risk bütün etkilenen hizmetlerden hesaplanır (görülemeyen kritik hizmet riski düşürmez).
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from evren_core.change_control import TYPE_TR, VERDICT_TR, fmt_local
from evren_core.change_risk import APPROVAL_STATUS_TR, LEVEL_TR, LEVELS, SN_APPROVAL_TR, VERIFY_TR, approval_check, recent_summary

from ..change_view import (
    MAX_CHANGES,
    RECENT,
    UPCOMING,
    Change,
    active_changes,
    gather,
    head,
    load,
    now_utc,
    resolve_cis,
    risk,
    verifications,
    visible,
    window_json,
    windows,
)
from ..deps import Ctx, context, field_visible, module_gate
from ..errors import ApiError
from ..policy_view import approval_groups
from .impact import _walk

router = APIRouter(prefix="/api/v1", tags=["degisiklikler"])

REASON_TR = {"ci": "aynı CI", "service": "aynı hizmet"}
MAX_DRAFT_CIS = 20


def _need_read(ctx: Ctx) -> None:
    g = ctx.grant("cmdb_ci", "read")
    if not (g.allowed or g.conditional):
        ctx.require("cmdb_ci", "read")  # reddi denetim izine yazar


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _analyze(ctx: Ctx, changes: list[Change], now: datetime) -> tuple[Any, Any, Any, set[str], list[Change]]:
    # Yürürlükteki politika: panelden yayınlanan dondurma takvimi, eşik ve onay kuralları hemen geçerli (Z1.3)
    policy = ctx.policy_md.change_risk_policy
    actives = active_changes(ctx, policy, now)
    gc = gather(ctx, {c for ch in [*changes, *actives] for c in ch.cis}, policy)
    shown = {a.number for a in [*actives, *changes] if visible(a, gc, ctx)}
    return policy, gc, windows(actives, gc, now), shown, [c for c in changes if visible(c, gc, ctx)]


def _policy_json(policy: Any) -> dict[str, Any]:
    return {"history_days": policy.history_days, "history_unauthorized": policy.history_unauthorized,
            "stale_days": policy.stale_days,
            "freeze": [{"name": f.name, "text": f"{fmt_local(f.start)} – {fmt_local(f.end)}",
                        "level_tr": LEVEL_TR[f.level]} for f in policy.freeze]}


def _approval(ch: Change, level: str, policy: Any, groups: dict[str, list[str]]) -> dict[str, Any]:
    """Evren'in onay kuralı ↔ ServiceNow'daki onay (Z1.3, ADR-0067)."""
    chk = approval_check(level, ch.type, ch.state, ch.approval, policy, group_names=groups.get(level, []))
    return {**chk.to_json(), "groups": groups.get(level, []) if chk.required else [],
            "sn_approval": ch.approval, "sn_approval_tr": SN_APPROVAL_TR.get(ch.approval or "", "bilinmiyor")}


@router.get("/changes", dependencies=[Depends(module_gate("change"))])
def list_changes(ctx: Ctx = Depends(context), view: Literal["upcoming", "recent"] = "upcoming",
                 q: str = Query("", max_length=100)) -> dict[str, Any]:
    """Yaklaşan ve süren (``upcoming``) ya da son 30 günde kapanan (``recent``) değişiklikler, risk düzeyiyle; kapanan
    değişiklikte planlanan ↔ gözlenen özeti."""
    _need_read(ctx)
    now = now_utc()
    if view == "upcoming":
        where = ("cr.state = ANY(%(states)s) AND (coalesce(cr.work_end, cr.end_date) IS NULL "
                 "OR coalesce(cr.work_end, cr.end_date) >= %(since)s)")
        params: dict[str, Any] = {"states": list(UPCOMING), "since": now - timedelta(days=1)}
        order = "coalesce(cr.start_date, cr.work_start) NULLS LAST, cr.number"
    else:
        where = "cr.state = ANY(%(states)s) AND coalesce(cr.work_end, cr.end_date, cr.sys_updated_on) >= %(since)s"
        params = {"states": list(RECENT), "since": now - timedelta(days=30)}
        order = "coalesce(cr.work_end, cr.end_date, cr.sys_updated_on) DESC, cr.number"
    if q.strip():
        where += " AND (cr.number ILIKE %(q)s OR cr.short_description ILIKE %(q)s)"
        params["q"] = _like(q.strip())
    changes = load(ctx, where, params, order=order, limit=MAX_CHANGES + 1)
    truncated = len(changes) > MAX_CHANGES
    changes = changes[:MAX_CHANGES]
    resolve_cis(ctx, changes)
    policy, gc, aw, shown, vis = _analyze(ctx, changes, now)
    ver = verifications(ctx, vis, now, policy.tolerance) if view == "recent" else {}
    groups = approval_groups(ctx, policy)
    items = []
    for ch in vis:
        a, cols, svcs = risk(ch, gc, aw, policy, ctx, now, shown)
        item = {**head(ch, now), "risk": {"level": a.level, "level_tr": a.level_tr, "text": a.text},
                "collisions": len(cols), "services": len(svcs), "freeze": any(f.key == "freeze" for f in a.factors),
                "approval": _approval(ch, a.level, policy, groups)}
        if ch.sys_id in ver:
            v = ver[ch.sys_id][0]
            item["verification"] = {"status": v["status"], "status_tr": v["status_tr"], "text": v["text"]}
        items.append(item)
    levels = Counter(i["risk"]["level"] for i in items)
    counts = {**{lv: levels.get(lv, 0) for lv in LEVELS}, "collisions": sum(1 for i in items if i["collisions"]),
              "freeze": sum(1 for i in items if i["freeze"]),
              "approval_missing": sum(1 for i in items if i["approval"]["status"] == "missing")}
    if view == "recent":
        counts.update(Counter(i["verification"]["status"] for i in items if "verification" in i))
    return {"view": view, "items": items, "counts": counts, "truncated": truncated, "policy": _policy_json(policy),
            "verify_labels": VERIFY_TR, "approval_labels": APPROVAL_STATUS_TR}


def _names(ctx: Ctx, ids: set[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    pres = ctx.state.presenter
    return {sid: {"sys_id": sid, "name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls)}
            for sid, name, cls in ctx.conn.execute(
                "SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                (sorted(ids),)).fetchall()}


def _detail(ctx: Ctx, ch: Change, now: datetime, *, draft: bool = False) -> dict[str, Any]:
    policy, gc, aw, shown, vis = _analyze(ctx, [ch], now)
    if not vis and not draft:
        raise ApiError(404, "bulunamadi", "Değişiklik bulunamadı.")
    a, cols, svcs = risk(ch, gc, aw, policy, ctx, now, shown)
    prio = ctx.policy_md.priority_policy
    readable_cis = [c for c in ch.cis if c in gc.readable]
    names = _names(ctx, set(readable_cis) | {s for s in svcs if s in gc.readable})
    ci_rows = [{**names[c], "stale": c in gc.stale, "unauthorized_recent": gc.unauthorized.get(c, 0),
                "services": len(gc.services.get(c, {}))} for c in readable_cis if c in names]
    svc_rows = sorted(
        ({**names[sid], "criticality": s["criticality"], "depth": s["depth"],
          "impact": prio.impact_of(s["criticality"]),
          "production": (gc.service_info.get(sid) or {}).get("used_for") == "Production"}
         for sid, s in svcs.items() if sid in names),
        key=lambda x: (x["impact"] or 9, x["depth"], x["name"].casefold()))
    out = {**head(ch, now), "risk": a.to_json(),
           "cis": ci_rows, "cis_hidden": len(ch.cis) - len(ci_rows),
           "services": svc_rows[:50], "services_hidden": len(svcs) - len(svc_rows),
           "collisions": [{"number": c.number, "visible": c.number in shown, "reason": c.reason,
                           "reason_tr": REASON_TR[c.reason], "shared": c.shared,
                           "window": window_json((c.start, c.end)) if c.start and c.end else None} for c in cols],
           "policy": _policy_json(policy)}
    groups = approval_groups(ctx, policy)
    if draft:
        # Taslak: ServiceNow'da kayıt yok; bu riskte onay gerekip gerekmediği ve kimin onaylayacağı
        rule = policy.approval[a.level]
        pre = ch.type in policy.preapproved_types
        out["approval"] = {"required": rule.required and not pre, "groups": groups[a.level] if rule.required else [],
                           "text": "Önceden onaylı model: ayrıca onay aranmaz." if pre else
                           (f"{LEVEL_TR[a.level]} riskte onay gerekir" + (f": {', '.join(groups[a.level])}."
                                                                          if groups[a.level] else ".")
                            if rule.required else f"{LEVEL_TR[a.level]} riskte onay gerekmiyor.")}
        return out
    out["approval"] = _approval(ch, a.level, policy, groups)
    ver, obs = verifications(ctx, [ch], now, policy.tolerance)[ch.sys_id]
    obs_readable = ctx.readable_cis({o.ci for o in obs})
    obs_names = _names(ctx, obs_readable)
    fields = ctx.state.presenter
    out["verification"] = {
        "status": ver["status"], "status_tr": ver["status_tr"], "text": ver["text"],
        "planned_observed": [names[c]["name"] for c in ver["planned_observed"] if c in names],
        "planned_silent": [names[c]["name"] for c in ver["planned_silent"] if c in names],
        "unplanned": [obs_names[c]["name"] for c in ver["unplanned"] if c in obs_names],
        "unplanned_hidden": sum(1 for c in ver["unplanned"] if c not in obs_names),
        "window": window_json(ch.actual_window(now)),
    }
    out["observations"] = [
        {"ci": obs_names[o.ci], "attribute": o.attribute, "label": fields.field_label(o.attribute),
         "observed_at": o.observed_at.isoformat(), "verdict": o.verdict, "verdict_label": VERDICT_TR.get(o.verdict, o.verdict),
         "change_number": o.change_number if o.change_number in shown else None, "planned": o.ci in ch.cis}
        for o in obs if o.ci in obs_names and field_visible(ctx, obs_names[o.ci]["class"], o.attribute)][:100]
    return out


@router.get("/changes/{number}", dependencies=[Depends(module_gate("change"))])
def change_detail(number: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Değişikliğin riski (gerekçeleriyle), etkilenen hizmetler, CI'lar, çakışan değişiklikler ve planlanan ↔ gözlenen."""
    _need_read(ctx)
    if not 1 <= len(number) <= 40 or not all(ch.isalnum() or ch in "-_" for ch in number):
        raise ApiError(400, "gecersiz_numara", "Değişiklik numarası geçersiz.")
    now = now_utc()
    rows = load(ctx, "cr.number = %(n)s", {"n": number}, order="cr.sys_updated_on DESC", limit=1)
    if not rows:
        raise ApiError(404, "bulunamadi", "Değişiklik bulunamadı.")
    resolve_cis(ctx, rows)
    return _detail(ctx, rows[0], now)


@router.get("/change-risk", dependencies=[Depends(module_gate("change"))])
def draft_risk(ctx: Ctx = Depends(context), ci: list[str] = Query([], max_length=MAX_DRAFT_CIS),
               start: datetime | None = None, end: datetime | None = None,
               type: Literal["standard", "normal", "emergency"] = "normal") -> dict[str, Any]:
    """Henüz kaydı olmayan (taslak) değişikliğin riski: self-service ve kurum MCP uygulaması değişiklik açmadan önce
    sorar. Her CI'da okuma yetkisi gerekir."""
    if not ci:
        raise ApiError(400, "ci_gerekli", "En az bir CI verin.")
    if any(len(c) != 32 or any(x not in "0123456789abcdef" for x in c) for c in ci):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    if (start is None) != (end is None) or (start and end and (end <= start or not start.tzinfo or not end.tzinfo)):
        raise ApiError(400, "gecersiz_pencere", "Başlangıç ve bitiş birlikte, saat dilimiyle ve bitiş sonra verilmeli.")
    rows = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                 (sorted(set(ci)),)).fetchall())
    for c in dict.fromkeys(ci):
        if c not in rows:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        ctx.require_record(rows[c], "read", c)
    ch = Change("taslak", "(taslak)", None, type, "assess", None, start, end, None, None, list(dict.fromkeys(ci)),
                list(dict.fromkeys(ci)))
    out = _detail(ctx, ch, now_utc(), draft=True)
    out["type_label"] = TYPE_TR[type]
    return out


@router.get("/ci/{sys_id}/recent-changes")
def recent_changes(sys_id: str, ctx: Ctx = Depends(context), hours: int = Query(72, ge=1, le=720)) -> dict[str, Any]:
    """"Ne değişti?": CI'da ve bağımlı olduğu CI'larda (3 düzey) son saatlerdeki gözlenen değişiklikler ve değişiklik
    kayıtları. Olay incelemesinin ilk sorusu; değişiklik–olay bağına hazırlık (ADR-0065)."""
    if len(sys_id) != 32 or any(x not in "0123456789abcdef" for x in sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    row = ctx.conn.execute("SELECT sys_class_name, name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    ctx.require_record(row[0], "read", sys_id)
    down = _walk(ctx, sys_id, row[1] or "(adsız)", "down", 3)
    pres = ctx.state.presenter
    cis = {sys_id: {"sys_id": sys_id, "name": row[1] or "(adsız)", "class": row[0], "class_label": pres.class_label(row[0]),
                    "depth": 0}}
    for n in down["nodes"]:
        cis[n["sys_id"]] = {"sys_id": n["sys_id"], "name": n["name"], "class": n["class"], "class_label": n["class_label"],
                            "depth": n["depth"]}
    since = now_utc() - timedelta(hours=hours)
    ids = sorted(cis)
    observed = [
        {"kind": "observed", "at": t.isoformat(), "ci": cis[c], "attribute": a, "label": pres.field_label(a),
         "source": ds, "verdict": v, "verdict_label": VERDICT_TR.get(v, v), "change_number": num}
        for c, a, t, ds, v, num in ctx.conn.execute(
            """SELECT ci_sys_id, attribute, observed_at, data_source, verdict, change_number FROM insight.config_change
                WHERE ci_sys_id = ANY(%s::bpchar[]) AND observed_at >= %s ORDER BY observed_at DESC LIMIT 200""",
            (ids, since)).fetchall()
        if field_visible(ctx, cis[c]["class"], a)]
    # ServiceNow'a henüz itilmemiş CI'ın eşleme satırında sn_sys_id boştur (önizlemede bulundu: None anahtarı sıralamayı
    # bozuyordu)
    sn = dict(ctx.conn.execute("""SELECT sn_sys_id, evren_sys_id FROM sync.sn_ci_map
                                   WHERE evren_sys_id = ANY(%s::bpchar[]) AND sn_sys_id IS NOT NULL""",
                               (ids,)).fetchall())
    lookup = {**{c: c for c in ids}, **sn}
    changes_rows = ctx.conn.execute(_RECENT_CHANGES, {"ids": sorted(lookup), "since": since}).fetchall()
    changes = []
    for num, desc, typ, state, ws, we, sd, ed, ci_ref in changes_rows:
        target = cis.get(lookup.get(ci_ref, ""))
        start = ws or sd
        changes.append({"kind": "change", "at": (start or since).isoformat(), "number": num, "short_description": desc,
                        "type_label": TYPE_TR.get(typ or "", "—"), "state": state, "ci": target,
                        "window": window_json((start, we or ed)) if start and (we or ed) else None})
    events = sorted([*observed, *changes], key=lambda e: e["at"], reverse=True)
    return {"sys_id": sys_id, "hours": hours, "events": events[:200], "dependencies": len(down["nodes"]),
            "hidden": down["hidden"], "summary": recent_summary(hours, observed, changes, down["hidden"])}


# Değişiklik kaydının CI'ı (cmdb_ci) veya etkilenen CI listesi (task_ci); pencere son saatlerle örtüşüyor
_RECENT_CHANGES = """
SELECT DISTINCT ON (cr.sys_id) cr.number, cr.short_description, cr.type, cr.state, cr.work_start, cr.work_end,
       cr.start_date, cr.end_date, coalesce(t.ci_item, cr.cmdb_ci)
  FROM ref.sn_change_request cr
  LEFT JOIN ref.sn_task_ci t ON t.task = cr.sys_id AND t.ci_item = ANY(%(ids)s::bpchar[])
 WHERE (cr.cmdb_ci = ANY(%(ids)s::bpchar[]) OR t.ci_item IS NOT NULL)
   AND cr.state NOT IN ('canceled', 'new')
   AND coalesce(cr.work_start, cr.start_date) <= now()
   AND coalesce(cr.work_end, cr.end_date, now()) >= %(since)s
 ORDER BY cr.sys_id
 LIMIT 100"""
