"""CMDB'ye alınmayanlar (V1, F1-50, ADR-0103): alma politikasının kuralları ve bugün bekletilen kayıtlar.

Kural başına sayı CMDB okuyan herkese açıktır (Kural merkezi). Kayıt listesi (kaynak, anahtar, ad, neden) kaynak verisidir:
bağlayıcıları gören rollere açılır (Veri sorumlusu, Denetçi). Politika yürürlükteki hâliyle okunur (panelden yayınlanan
değişiklik hemen görünür). Hiçbir şey yazmaz; kuralı değiştirmek Politikalar → CMDB'ye alma'dadır.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.admission import ACTIONS, describe

from ..deps import Ctx, context

router = APIRouter(prefix="/api/v1", tags=["admission"])

_HELD = """FROM ingest.admission_hold h
           JOIN ingest.source_record sr ON sr.data_source = h.data_source AND sr.source_key = h.source_key
          WHERE sr.status IN ('active', 'missing')"""


@router.get("/admission")
def admission(ctx: Ctx = Depends(context), rule: str | None = Query(None, pattern=r"^[a-z0-9][a-z0-9-]{1,59}$"),
              limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    md, pres = ctx.policy_md, ctx.state.presenter
    roles = {r["name"]: r.get("label_tr") or r["name"] for r in md.source_roles}
    counts = {rid: (label, n) for rid, label, n in ctx.conn.execute(
        f"SELECT h.rule_id, max(h.rule_label), count(*) {_HELD} GROUP BY 1").fetchall()}
    out_rules = []
    for r in md.admission_rules:
        fields = md.fields_of(r.cls) if r.cls in md.hierarchy else {}
        out_rules.append({
            "id": r.id, "label": r.label, "enabled": r.enabled, "action": r.action, "action_label": ACTIONS[r.action],
            "wait_hours": r.wait_hours or None, "reason": r.reason, "count": counts.pop(r.id, (None, 0))[1],
            "sentence": describe(r, class_label=pres.class_label(r.cls), role_label=roles.get(r.role or ""),
                                 attribute_label=(fields.get(r.attribute or "") or {}).get("label_tr"))})
    # Kuralı politikadan kaldırılmış ama henüz yeniden değerlendirilmemiş kayıtlar (en geç 10 dakika)
    out_rules += [{"id": rid, "label": label, "removed": True, "count": n} for rid, (label, n) in sorted(counts.items())]
    can_list = ctx.grant("data_source", "connector_read").allowed
    items = None
    if can_list:
        cond, params = (" AND h.rule_id = %s", [rule]) if rule else ("", [])
        rows = ctx.conn.execute(
            f"""SELECT h.data_source, h.source_key, h.class_name, h.rule_id, h.rule_label, h.action, h.reason, h.until,
                       h.first_held, h.last_checked, sr.attributes->>'name', sr.last_seen, sr.status
                  {_HELD}{cond} ORDER BY h.first_held DESC, h.source_key LIMIT %s""",
            [*params, limit]).fetchall()
        items = [{"data_source": ds, "source_key": key, "class": cls, "class_label": pres.class_label(cls),
                  "rule": rid, "rule_label": rl, "action": act, "action_label": ACTIONS.get(act, act), "reason": why,
                  "until": until.isoformat() if until else None, "first_held": held.isoformat(),
                  "last_checked": checked.isoformat(), "name": name or key, "last_seen": seen.isoformat() if seen else None,
                  "missing": status == "missing"}
                 for ds, key, cls, rid, rl, act, why, until, held, checked, name, seen, status in rows]
    return {"rules": out_rules, "total": sum(x["count"] for x in out_rules), "items": items, "can_list": can_list,
            "can_edit": ctx.grant("policy", "policy_draft").allowed}
