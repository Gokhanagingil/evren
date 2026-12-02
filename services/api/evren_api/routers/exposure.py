"""Maruziyet listesi (A1.6, F2-12, ADR-0062): zafiyet × CI kritikliği × etkilediği iş hizmeti.

``GET /api/v1/exposure`` yalnız kısıtlı veri okuyucularına (Güvenlik okuyucu, Denetçi; ``restricted`` hassasiyet)
açıktır; yetkisiz isteğe 403 ve denetim izine ``restricted_read`` / ``deny``, her gösterime ``allow`` yazılır. Satırlar
CI okuma süzgecinden (sınıf ve ABAC koşulları, ADR-0054) geçer. Liste kademeye, sonra P1.4 önceliğine göre sıralanır:
taşıdığı hizmetin iş kritikliği × kademe. Yazma yoktur; görev görev çalışanınındır.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from psycopg import sql

from evren_core.controls import breaker_states
from evren_core.exposure import BAND_TR, BANDS, SEVERITY_OF_BAND
from evren_core.governance import not_retired_sql
from evren_core.priority import services_sql

from ..deps import Ctx, context
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["exposure"])
_LIMIT = 500


def _person(sys_id: str | None, name: str | None) -> dict[str, Any] | None:
    return {"sys_id": sys_id, "name": name or "(adsız)"} if sys_id else None


@router.get("/exposure")
def exposure(ctx: Ctx = Depends(context), band: str = Query("medium", max_length=10),
             q: str | None = Query(None, max_length=200), limit: int = Query(200, ge=1, le=_LIMIT)) -> dict[str, Any]:
    if band not in BANDS:
        raise ApiError(400, "gecersiz_kademe", "Kademe tanımsız.", [{"izinli": list(BANDS)}])
    grant, row_filter = ctx.listing_grant("cmdb_ci", "ci")
    if not grant.can_see("restricted"):
        ctx.security_event("restricted_read", "deny", "exposure", {"table": "cmdb.ci_security_posture"})
        raise ApiError(403, "yetki_yok", "Maruziyet listesi yalnız güvenlik okuyucularına açıktır.")
    md = ctx.policy_md
    pol = md.exposure_policy
    now = datetime.now(UTC)
    fresh_after = now - timedelta(days=pol.max_age_days)
    where: list[sql.Composable] = [sql.SQL(not_retired_sql("ci"))]  # emeklinin tek tanımı (CMDB-07 ve görevle aynı)
    params: list[Any] = []
    if row_filter is not None:
        where.append(sql.SQL(row_filter[0]))
        params += row_filter[1]
    with ctx.conn.cursor() as cur:
        # Sayımlar süzgeçten geçen bütün CI'lar için (kademe ve tazelik); liste seçilen kademe ve üstü
        cur.execute(sql.SQL(
            """SELECT CASE WHEN b.band IS NULL THEN 'unknown' WHEN b.observed_at <= %s THEN 'stale' ELSE b.band END,
                      count(*)
                 FROM cmdb.ci_exposure_band b JOIN cmdb.cmdb_ci ci ON ci.sys_id = b.ci_sys_id
                WHERE {} GROUP BY 1""").format(sql.SQL(" AND ").join(where)), [fresh_after, *params])
        counts = {k: 0 for k in (*BANDS, "unknown", "stale")}
        counts.update({k: int(n) for k, n in cur.fetchall()})
        listed = [*where, sql.SQL("b.band IS NOT NULL AND b.observed_at > %s"),
                  sql.SQL("gov.exposure_rank(b.band) <= gov.exposure_rank(%s)")]
        list_params = [*params, fresh_after, band]
        if q:
            listed.append(sql.SQL("(lower(coalesce(ci.name, '')) LIKE %s OR lower(coalesce(ci.fqdn, '')) LIKE %s)"))
            like = "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            list_params += [like, like]
        cur.execute(sql.SQL(
            """SELECT ci.sys_id, ci.name, ci.sys_class_name, ci.used_for, b.band, p.data_source, p.exposure_level,
                      p.risk_score, p.vulnerabilities_critical, p.vulnerabilities_high, p.observed_at,
                      ci.owned_by, coalesce(uo.name, uo.user_name), ci.support_group, g.name,
                      t.sys_id, t.number, t.state, t.due_at, t.priority, coalesce(ua.name, ua.user_name, ga.name)
                 FROM cmdb.ci_exposure_band b JOIN cmdb.cmdb_ci ci ON ci.sys_id = b.ci_sys_id
                 JOIN cmdb.ci_security_posture p ON p.ci_sys_id = b.ci_sys_id
                 LEFT JOIN ref.sys_user uo ON uo.sys_id = ci.owned_by
                 LEFT JOIN ref.sys_user_group g ON g.sys_id = ci.support_group
                 LEFT JOIN LATERAL (SELECT * FROM gov.task t WHERE t.source = 'exposure' AND t.ci_sys_id = ci.sys_id
                                     ORDER BY (t.state = 'open') DESC, t.created_at DESC LIMIT 1) t ON true
                 LEFT JOIN ref.sys_user ua ON ua.sys_id = t.assignee_user
                 LEFT JOIN ref.sys_user_group ga ON ga.sys_id = t.assignee_group
                WHERE {}
                ORDER BY gov.exposure_rank(b.band), lower(coalesce(ci.name, '')), ci.sys_id
                LIMIT %s""").format(sql.SQL(" AND ").join(listed)), [*list_params, limit + 1])
        rows = cur.fetchall()
        services: dict[str, list[dict[str, Any]]] = {}
        prio_policy = md.priority_policy
        if prio_policy.enabled and rows:
            query, qp = services_sql(md, prio_policy)
            cur.execute(query, {**qp, "starts": [r[0] for r in rows[:limit]]})
            for start, sid, sname, cls, crit, depth in cur.fetchall():
                services.setdefault(start, []).append({"sys_id": sid, "name": sname, "class": cls,
                                                       "criticality": crit, "depth": depth})
    states = breaker_states(ctx.conn)
    reg = md.sources
    deps = [s.name for s in reg.sources_in_role(pol.posture_role) if reg.writes_posture(s.name)]
    healthy = bool(deps) and all(states.get(d) == "ok" for d in deps)
    pres = ctx.state.presenter
    readable: dict[str, bool] = {}
    items = []
    for (sid, name, cls, used_for, bnd, ds, level, risk, crit, high, observed, owner, owner_name, group, group_name,
         tid, tnum, tstate, tdue, tprio, tassignee) in rows[:limit]:
        svc = services.get(sid, [])
        prio = prio_policy.decide(SEVERITY_OF_BAND[bnd], svc, rule_due_days=pol.due_for(bnd)) \
            if prio_policy.enabled and bnd in SEVERITY_OF_BAND else None
        top = prio.get("service") if prio else None
        if top and not readable.setdefault(top["class"], ctx.grant(top["class"], "read").allowed):
            top = None  # okunamayan sınıftaki hizmet adı gösterilmez (etki analizi gibi)
        items.append({
            "sys_id": sid, "name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls),
            "used_for": used_for, "band": bnd, "band_label": BAND_TR[bnd],
            "posture": {"data_source": ds, "exposure_level": level, "risk_score": risk,
                        "vulnerabilities_critical": crit, "vulnerabilities_high": high,
                        "observed_at": observed.isoformat()},
            "priority": ({"priority": prio["priority"], "priority_tr": prio["priority_tr"],
                          "text": prio["text"].replace("kuralın önemi", "maruziyet kademesi"),
                          "due_days": prio["due_days"]} if prio else None),
            "service": ({"sys_id": top["sys_id"], "name": top["name"], "criticality": top["criticality"]}
                        if top else None),
            "services": len(svc),
            "owned_by": _person(owner, owner_name), "support_group": _person(group, group_name),
            "task": ({"sys_id": tid, "number": tnum, "state": tstate, "due_at": tdue.isoformat() if tdue else None,
                      "overdue": bool(tstate == "open" and tdue and tdue < now), "priority": tprio,
                      "assignee": tassignee} if tid else None),
        })
    items.sort(key=lambda i: (BANDS.index(i["band"]), (i["priority"] or {}).get("priority", 9), i["name"].lower()))
    ctx.security_event("restricted_read", "allow", "exposure",
                       {"table": "cmdb.ci_security_posture", "items": len(items), "band": band})
    return {
        "policy": {"enabled": pol.enabled, "posture_role": pol.posture_role,
                   "posture_role_label": reg.roles[pol.posture_role].label_tr if pol.posture_role in reg.roles else None,
                   "task_band": pol.task_band, "task_band_label": BAND_TR[pol.task_band],
                   "max_age_days": pol.max_age_days, "due_days": dict(pol.due_days)},
        "health": {"state": "ok" if healthy else "kesin değil", "depends_on": deps,
                   "sources": [{"name": d, "breaker": states.get(d, "yok")} for d in deps]},
        "counts": counts, "band": band, "items": items, "truncated": len(rows) > limit,
        "bands": [{"value": b, "label": BAND_TR[b]} for b in BANDS],
    }
