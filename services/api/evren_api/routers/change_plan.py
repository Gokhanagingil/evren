"""Değişiklik planı taslağı (Z1.10, F3-09, ADR-0075).

``GET /api/v1/change-plan?ci=…&ci=…&start=…&end=…&type=normal&title=…``: henüz açılmamış bir değişiklik için kurallı
plan taslağı. Mantık ``evren_core.change_plan``'dadır; bu modül olguları toplar:

* risk, onay ve çakışma: taslak değişiklik riskiyle aynı hesap (``/change-risk``, ADR-0065, ADR-0067);
* etki: "ya şöyle olursa?" senaryosuyla (değişiklik sırasında CI'lar erişilemez varsayımı; yedekli gruplar, ADR-0066);
* CI başına: destek grubu, sahip, açık anomali, gözleyen kaynaklar (yalnız gözlemci roller).

Yalnız okur; hiçbir kayıt değişmez, ServiceNow'a yazılmaz (kural 11). Her CI'da okuma yetkisi gerekir; görülemeyen hizmet
ve CI'ın adı yazılmaz. Kurum asistanı aynı taslağı MCP ``draft_change_plan`` aracıyla alır.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from evren_core.change_plan import SN_FIELDS, Group, PlanInput, Service, Target, draft

from ..deps import Ctx, context, field_visible
from .changes import MAX_DRAFT_CIS, draft_risk
from .scenario import _edges, _service_classes, scenario

router = APIRouter(prefix="/api/v1", tags=["degisiklikler"])

_FACTS = """
SELECT c.sys_id, c.sys_class_name, g.name, u.name,
       (SELECT count(*) FROM insight.anomaly a WHERE a.ci_sys_id = c.sys_id AND a.status = 'open'),
       ARRAY(SELECT DISTINCT l.data_source FROM ingest.identity_link l WHERE l.ci_sys_id = c.sys_id AND l.active
              ORDER BY 1)
  FROM cmdb.cmdb_ci c
  LEFT JOIN ref.sys_user_group g ON g.sys_id = c.support_group
  LEFT JOIN ref.sys_user u ON u.sys_id = c.owned_by
 WHERE c.sys_id = ANY(%s::bpchar[])"""


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _avoidable(ctx: Ctx, ids: list[str], scen: dict[str, Any]) -> set[str]:
    """Yedekli grubun üyeleri sırayla alınırsa kesilmeyen hizmetler. Grupta aynı anda en çok (toplam − en az) üye bakımda
    olabilir; fazlası senaryodan çıkarılıp senaryo yeniden hesaplanır (üyeler grup sayımında eşdeğerdir)."""
    groups = {g["sys_id"]: g for g in scen["groups"] if g["members_down"]}
    if not groups:
        return set()
    members: dict[str, list[str]] = {}
    for dependent, dependency in _edges(ctx, ids, up=True):
        if dependent in groups:
            members.setdefault(dependent, []).append(dependency)
    drop: set[str] = set()
    for gid, g in groups.items():
        spare = g["members_total"] - g["min_up"]
        inside = sorted(set(members.get(gid, [])))
        if spare >= 1 and len(inside) > spare:
            drop |= set(inside[spare:])
    rest = [i for i in ids if i not in drop]
    if not drop or not rest:
        return set()
    still = {s["sys_id"] for s in scenario(ctx, ci=rest, location=None)["services"] if s["state"] == "down"}
    return {s["sys_id"] for s in scen["services"] if s["state"] == "down" and s["sys_id"] not in still}


@router.get("/change-plan")
def change_plan(ctx: Ctx = Depends(context), ci: list[str] = Query([], max_length=MAX_DRAFT_CIS),
                start: datetime | None = None, end: datetime | None = None,
                type: Literal["standard", "normal", "emergency"] = "normal",
                title: str = Query("", max_length=120)) -> dict[str, Any]:
    """Değişiklik planı taslağı: etki, risk, onay, zamanlama, uygulama sırası, ön kontroller, bildirim, doğrulama, geri
    dönüş ve Evren'in bilmedikleri; ServiceNow planlama alanlarına kopyalanacak metin."""
    base = draft_risk(ctx, ci=ci, start=start, end=end, type=type)   # doğrulama ve her CI'da okuma yetkisi
    ids = list(dict.fromkeys(ci))
    scen = scenario(ctx, ci=ids, location=None)
    md = ctx.state.metadata
    reg = md.sources
    policy = ctx.policy_md.change_risk_policy
    facts = {sid: (cls, grp, own, anomalies, srcs)
             for sid, cls, grp, own, anomalies, srcs in ctx.conn.execute(_FACTS, ([c["sys_id"] for c in base["cis"]],))}

    def label(src: str) -> str:
        return reg.sources[src].label_tr or src if src in reg.sources else src

    svc_classes = _service_classes(ctx)
    targets = []
    for c in base["cis"]:
        cls, grp, own, anomalies, srcs = facts.get(c["sys_id"], (c["class"], None, None, 0, []))
        observers = [s for s in srcs if s in reg.sources and reg.counts_for_staleness(s)]
        targets.append(Target(
            c["sys_id"], c["name"], c["class_label"],
            support_group=grp if field_visible(ctx, cls, "support_group") else None,
            owner=own if field_visible(ctx, cls, "owned_by") else None,
            stale=c["stale"], unauthorized_recent=c["unauthorized_recent"], open_anomalies=int(anomalies or 0),
            sources=tuple(label(s) for s in observers), services=c["services"], is_service=cls in svc_classes))
    avoidable = _avoidable(ctx, ids, scen)
    services = [Service(s["sys_id"], s["name"], s["state"], s["criticality"], s["production"], s["owner"],
                        s["support_group"], avoidable=s["sys_id"] in avoidable) for s in scen["services"]]
    groups = [Group(g["sys_id"], g["name"], g["members_total"], g["members_down"], g["min_up"]) for g in scen["groups"]
              if g["members_down"]]
    collisions = [(c["number"], c["reason_tr"], (_when(c["window"]["start"]), _when(c["window"]["end"]))
                   if c["window"] else None) for c in base["collisions"]]
    window = (start, end) if start and end else None
    plan = draft(PlanInput(
        change_type=type, window=window, targets=targets, title=title.strip() or None,
        risk_level=base["risk"]["level"], risk_level_tr=base["risk"]["level_tr"],
        risk_factors=[(f["key"], f["text"]) for f in base["risk"]["factors"]],
        approval_required=base["approval"]["required"], approval_groups=base["approval"]["groups"],
        approval_text=base["approval"]["text"], targets_hidden=base["cis_hidden"], services=services,
        services_hidden=scen["services_hidden"], services_no_criticality=scen["counts"]["services_no_criticality"],
        # Hizmete ulaşmayan CI: değişiklik zekâsının etki yürüyüşünden (senaryo, değişiklikteki hizmeti saymaz)
        groups=groups, unlinked=[t.name for t in targets if not t.services and not t.is_service], collisions=collisions,
        freeze=[(f.name, f.start, f.end) for f in policy.freeze], stale_days=policy.stale_days,
        history_days=policy.history_days, truncated=scen["truncated"],
        confidence_text=None if any(t.is_service for t in targets) else scen["confidence"]["text"]))
    return {**plan.to_json(), "type": type, "type_label": base["type_label"], "window": base["window"],
            "risk": base["risk"], "approval": base["approval"], "collisions": base["collisions"],
            "targets": [{"sys_id": t.sys_id, "name": t.name, "class_label": t.class_label} for t in targets],
            "scenario_summary": scen["summary"], "servicenow_fields": SN_FIELDS,
            "message": "Taslak hiçbir kaydı değiştirmez ve ServiceNow'a yazılmaz. Uygulama adımlarını ve geri dönüşü "
                       "değişikliği yapan ekip tamamlar."}
