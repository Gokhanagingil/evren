"""Kurum politikaları (Z1.3, F3-10, ADR-0067): panelde görüntüleme. Değişiklik ``/api/v1/schema`` değişiklik seti
akışıyla yapılır (``set_policy`` işlemi; prova ``/schema/policy-preview``). Bu modül yalnız okur.

Görülen değer yürürlükteki değerdir: dağıtılmış metadata + yayınlanmış ama henüz dağıtılmamış politika setleri
(``policy_state``). Bekleyen (taslak, onayda, onaylı) politika setleri de listelenir: aynı bölüme iki taslak açılırsa
ikincisi yayında güncel değerle doğrulanır.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from evren_core.changeset import POLICY_OPERATIONS
from evren_core.policy_edit import POLICIES

from ..deps import Ctx, context
from ..errors import ApiError
from ..policy_state import current_metadata, pending_policy_sets
from ..policy_view import change_risk_view
from .schema import STATE_TR

router = APIRouter(prefix="/api/v1", tags=["politikalar"])


def _need_view(ctx: Ctx) -> None:
    if ctx.grant("policy", "policy_draft").allowed or ctx.grant("policy", "policy_approve").allowed:
        return
    g = ctx.grant("cmdb_ci", "read")
    if not (g.allowed or g.conditional):
        ctx.require("cmdb_ci", "read")


def _open_sets(ctx: Ctx, policy: str) -> list[dict[str, Any]]:
    me = ctx.principal.audit_id
    rows = ctx.conn.execute(
        """SELECT s.sys_id, s.name, s.state, s.created_by, s.created_on,
                  array_agg(DISTINCT c.target_element ORDER BY c.target_element)
             FROM meta.schema_change_set s JOIN meta.schema_change c ON c.change_set = s.sys_id
            WHERE s.state IN ('draft', 'in_review', 'approved') AND c.operation = ANY(%s) AND c.target_table = %s
            GROUP BY s.sys_id ORDER BY s.created_on DESC LIMIT 20""", (list(POLICY_OPERATIONS), policy)).fetchall()
    sections = POLICIES[policy].sections
    return [{"id": sid, "name": name, "state": st, "state_label": STATE_TR[st], "mine": by == me,
             "created_on": on.isoformat(), "sections": [sections.get(e, e) for e in elems or []]}
            for sid, name, st, by, on, elems in rows]


@router.get("/policies")
def list_policies(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Panelden düzenlenebilen politikalar ve yetkiler."""
    _need_view(ctx)
    return {"items": [{"id": k, "label": spec.label, "sections": dict(spec.sections)} for k, spec in POLICIES.items()],
            "can": {"draft": ctx.grant("policy", "policy_draft").allowed,
                    "approve": ctx.grant("policy", "policy_approve").allowed}}


@router.get("/policies/{policy}")
def get_policy(policy: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Politikanın yürürlükteki değeri, bekleyen değişiklik setleri ve son yayın."""
    _need_view(ctx)
    if policy not in POLICIES:
        raise ApiError(404, "bulunamadi", "Politika bulunamadı.")
    md = current_metadata(ctx)
    spec = POLICIES[policy]
    in_force = [{"artifact_name": name, "published_on": at.isoformat()} for _sid, name, at in pending_policy_sets(ctx)]
    view = change_risk_view(ctx, md) if policy == "change_risk" else {}
    return {"id": policy, "label": spec.label, "sections": dict(spec.sections), **view,
            "open_sets": _open_sets(ctx, policy), "in_force_undeployed": in_force,
            "can": {"draft": ctx.grant("policy", "policy_draft").allowed,
                    "approve": ctx.grant("policy", "policy_approve").allowed}}
