"""Kapsam dosyası (P1.5, ADR-0046): bir CI'ın kapsam durumu tek ekranda.

``GET /api/v1/ci/{sys_id}/coverage``:
- tek cümlelik özet;
- rol × kaynak × son görülme (zorunlu ve gözlemci roller CI'ı kapsayan etkin kapsam kurallarından);
- taşıdığı hizmetler ve öncelik;
- sorumlu;
- açık kapsam bulgusu ve görevi.

Okuma CI'ın sınıfında okuma izni ister. Yazma yoktur. Görev ve bulgu, CI'ı okuyabilen herkese görünür; görev
kararı yine yalnız sorumludadır (görev ekranı).
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends

from evren_core.coverage_file import CoveragePolicy, observing_roles, role_rows, summarize
from evren_core.quality import compile_rule

from ..deps import Ctx, context
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["ci"])
_SYSID = re.compile(r"^[0-9a-f]{32}$")
_LINKS = """SELECT l.data_source, d.role, d.lifecycle, sr.last_seen, sr.last_run
              FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key)
              JOIN ingest.data_source d ON d.name = l.data_source
             WHERE l.ci_sys_id = %s AND l.active"""


def _person(sys_id: str | None, name: str | None) -> dict[str, Any] | None:
    return {"sys_id": sys_id, "name": name or "(adsız)"} if sys_id else None


@router.get("/ci/{sys_id}/coverage")
def ci_coverage(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    if not _SYSID.fullmatch(sys_id):
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    md = ctx.state.metadata
    with ctx.conn.cursor() as cur:
        cur.execute(
            """SELECT c.name, c.sys_class_name, c.used_for, c.owned_by, coalesce(uo.name, uo.user_name), c.managed_by,
                      coalesce(um.name, um.user_name), c.support_group, g.name
                 FROM cmdb.cmdb_ci c LEFT JOIN ref.sys_user uo ON uo.sys_id = c.owned_by
                 LEFT JOIN ref.sys_user um ON um.sys_id = c.managed_by
                 LEFT JOIN ref.sys_user_group g ON g.sys_id = c.support_group
                WHERE c.sys_id = %s""", (sys_id,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        name, cls, used_for, owner, owner_name, manager, manager_name, group, group_name = row
        ctx.require(cls, "read")
        cur.execute(_LINKS, (sys_id,))
        links = [{"data_source": ds, "role": role, "lifecycle": lc, "last_seen": seen, "run": run}
                 for ds, role, lc, seen, run in cur.fetchall()]
        # CI'ı kapsayan etkin kapsam kuralları (kapsam koşulu sözlükten derlenir; değerler parametre)
        cur.execute("""SELECT sys_id, name, severity, params, scope_class, scope_query FROM insight.quality_rule
                        WHERE state = 'active' AND check_kind = 'coverage_gap' ORDER BY name""")
        rules = []
        for rid, rname, severity, params, scope_class, scope_query in cur.fetchall():
            try:
                plan = compile_rule(md, scope_class, scope_query, "coverage_gap", params)
            except ValueError:
                continue
            cur.execute(f"SELECT 1 FROM cmdb.cmdb_ci c WHERE c.sys_id = %s AND ({plan.scope_sql})",  # noqa: S608 - sözlükten
                        [sys_id, *plan.scope_params])
            if cur.fetchone():
                rules.append({"sys_id": rid, "name": rname, "severity": severity, "params": params})
        services: list[dict[str, Any]] = []
        prio_policy = ctx.policy_md.priority_policy
        if prio_policy.enabled:
            from evren_core.priority import services_sql

            query, params_ = services_sql(md, prio_policy)
            cur.execute(query, {**params_, "starts": [sys_id]})
            services = [{"sys_id": s, "name": n, "class": c, "criticality": crit, "depth": d}
                        for _start, s, n, c, crit, d in cur.fetchall()]
        cur.execute(
            """SELECT f.sys_id, f.state, f.details, q.sys_id, q.name, t.sys_id, t.number, t.state, t.due_at, t.priority,
                      coalesce(u.name, u.user_name, gg.name)
                 FROM insight.finding f JOIN insight.quality_rule q ON q.sys_id = f.rule
                 LEFT JOIN LATERAL (SELECT * FROM gov.task t WHERE t.source = 'rule' AND t.source_ref = f.sys_id
                                     ORDER BY t.created_at DESC LIMIT 1) t ON true
                 LEFT JOIN ref.sys_user u ON u.sys_id = t.assignee_user
                 LEFT JOIN ref.sys_user_group gg ON gg.sys_id = t.assignee_group
                WHERE f.ci_sys_id = %s AND q.check_kind = 'coverage_gap' AND f.state <> 'resolved'
                ORDER BY f.first_seen_at LIMIT 1""", (sys_id,))
        frow = cur.fetchone()
    policy = CoveragePolicy.combine(rules)
    roles = md.sources.roles
    rows = role_rows(observing_roles(md), {k: v.label_tr for k, v in roles.items()}, links, policy)
    finding = task = None
    details: dict[str, Any] = {}
    if frow:
        fid, fstate, details, rule_id, rule_name, tid, tnum, tstate, tdue, tprio, tname = frow
        details = details or {}
        finding = {"sys_id": fid, "state": fstate, "rule": {"sys_id": rule_id, "name": rule_name},
                   "text": details.get("text") or "", "identity_only": bool(details.get("identity_only"))}
        if tid:
            task = {"sys_id": tid, "number": tnum, "state": tstate, "due_at": tdue.isoformat() if tdue else None,
                    "priority": tprio, "assignee": tname}
    priority = details.get("priority") if isinstance(details.get("priority"), dict) else None
    if priority is None and prio_policy.enabled and policy.required:
        severity = min((r["severity"] for r in rules), key=["critical", "high", "medium", "low"].index)
        priority = prio_policy.decide(severity, services, rule_due_days=30)
    text, tone = summarize(name or "(adsız)", rows, policy, priority=priority,
                           task=task if task and task["state"] == "open" else None,
                           identity_only=bool(finding and finding["identity_only"]))
    impact_order = dict(prio_policy.impact) if prio_policy.enabled else {}
    services.sort(key=lambda s: (impact_order.get(str(s.get("criticality") or ""), 9), s["depth"], s["name"] or ""))
    readable = {c: ctx.grant(c, "read").allowed for c in {s["class"] for s in services}}
    hidden = sum(1 for s in services if not readable[s["class"]])
    services = [s for s in services if readable[s["class"]]]  # okunamayan sınıftaki hizmet listelenmez (etki analizi gibi)
    return {
        "ci": {"sys_id": sys_id, "name": name, "class": cls, "class_label": ctx.state.presenter.class_label(cls),
               "used_for": used_for},
        "summary": text, "tone": tone,
        "policy": {"rules": list(policy.rules), "required": [roles[r].label_tr for r in policy.required if r in roles],
                   "observers": [roles[r].label_tr for r in policy.observers if r in roles],
                   "fresh_days": policy.fresh_days, "within_hours": policy.within_hours},
        "roles": rows, "services": services[:20], "services_hidden": hidden, "priority": priority,
        "responsible": {"owned_by": _person(owner, owner_name), "managed_by": _person(manager, manager_name),
                        "support_group": _person(group, group_name)},
        "finding": finding, "task": task,
    }
