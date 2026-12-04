"""Yapay zekâ yönetişimi görünümü (Z1.5, F3-05, ADR-0070): kullanımlar ve kapı durumu, etki değerlendirmeleri, onaylı
modeller, öneri istatistikleri, reddedilen istekler, YZ-01/YZ-02 kontrolleri ve ISO/IEC 42001 eşlemesi.

Politika yürürlüktekidir (``ctx.policy_md.ai_policy``; panelden değişir, ADR-0067). Öneri içeriği okunmaz: sayılar
``ai.proposal_stats`` görünümünden. Yazmaz.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from evren_core import controls as ctl
from evren_core.ai_governance import DEPLOYMENTS, LEVEL_TR, SENSITIVITY_TR, USES, iso_status, status_of

from ..deps import Ctx, context
from ..policy_state import ai_policy
from .policies import _need_view

router = APIRouter(prefix="/api/v1", tags=["yapay zekâ"])

WHERE_TR = {"evren": "Evren", "grc": "GRC Platformu", "kurum": "Kurumun süreci"}
STATUS_TR = {"ok": "Kanıt var", "gap": "Eksik", "external": "Evren dışında"}


def _grc_block(ctx: Ctx, pol: Any, uses: list[dict[str, Any]]) -> dict[str, Any]:
    """GRC Platformu'ndaki yapay zekâ kayıtlarının durumu (G1, ADR-0107): kaç kullanım bağlı, yansıma var mı, ne zaman
    okundu, neden okunamadı."""
    row = ctx.conn.execute("SELECT synced_at, items, error, tried_at FROM gov.grc_ai_sync").fetchone()
    linked = [u for u in uses if u.get("grc_system")]
    return {"available": pol.grc is not None, "records": len(pol.grc or {}), "note": pol.grc_note,
            "synced_at": row[0].isoformat() if row and row[0] else None,
            "tried_at": row[3].isoformat() if row and row[3] else None,
            "linked": len(linked), "fallback": sum(1 for u in linked if u["assessment_source"] == "local_fallback")}


@router.get("/ai/governance")
def ai_governance(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _need_view(ctx)
    md = ctx.policy_md
    pol = ai_policy(ctx)
    now = datetime.now(UTC)
    today = now.date()
    stats = {r[0]: {"proposed_30d": int(r[1]), "accepted_30d": int(r[2]), "rejected_30d": int(r[3]),
                    "failed_30d": int(r[4]), "pending": int(r[5]),
                    "oldest_pending_days": (now - r[6]).days if r[6] else None, "models_30d": int(r[7])}
             for r in ctx.conn.execute("""SELECT ai_use, proposed_30d, accepted_30d, rejected_30d, failed_30d, pending,
                                                 oldest_pending, models_30d FROM ai.proposal_stats""").fetchall()}
    denied = dict(ctx.conn.execute(
        """SELECT split_part(resource, ':', 2), count(*) FROM audit.security_event
            WHERE action = 'ai_use_denied' AND at > now() - interval '30 days' GROUP BY 1""").fetchall())
    uses = []
    for u in USES:
        item = status_of(pol, u, today)
        item["proposals"] = stats.get(u)
        item["denied_30d"] = int(denied.get(u, 0))
        uses.append(item)
    models = [{"id": m.id, "label": m.label, "deployment": m.deployment, "deployment_tr": DEPLOYMENTS[m.deployment],
               "max_sensitivity": m.max_sensitivity, "max_sensitivity_tr": SENSITIVITY_TR[m.max_sensitivity],
               "supplier": m.supplier} for m in pol.models]
    iso = [{**i, "where_tr": WHERE_TR[i["where"]], "status_tr": STATUS_TR[i["status"]]} for i in iso_status(pol, today)]
    controls = [ctl.evaluate_builtin(ctx.conn, md, cid).to_dict() for cid in (ctl.AI_ASSESSMENT.id, ctl.AI_OVERSIGHT.id)]
    built = [x for x in uses if x["built"]]
    usable = [x for x in built if x["usable"]]
    blocked = [x for x in built if x["state"] != "disabled" and not x["usable"]]
    proposed = sum((x["proposals"] or {}).get("proposed_30d", 0) for x in uses)
    accepted = sum((x["proposals"] or {}).get("accepted_30d", 0) for x in uses)
    rejected = sum((x["proposals"] or {}).get("rejected_30d", 0) for x in uses)
    evren_items = [i for i in iso if i["where"] == "evren"]
    parts = [f"{len(usable)} yapay zekâ kullanımı açık ve etki değerlendirmesi geçerli"]
    if blocked:
        parts.append(f"{len(blocked)} kullanım kapıda duruyor ({blocked[0]['reasons'][0].rstrip('.').lower()})")
    parts.append(f"{len(uses) - len(built)} yetenek henüz yok (planlı, kapalı)")
    summary = "; ".join(parts) + "."
    if proposed:
        summary += (f" Son 30 günde {proposed} öneri: {accepted} kabul, {rejected} ret"
                    + (f", %{round(100 * accepted / (accepted + rejected))} kabul oranı" if accepted + rejected else "")
                    + ".")
    summary += (f" ISO/IEC 42001 Annex A'nın {len(iso)} maddesinden {len(evren_items)} tanesinde Evren kanıt üretiyor"
                + (f", {sum(1 for i in evren_items if i['status'] == 'gap')} tanesi eksik" if any(
                    i["status"] == "gap" for i in evren_items) else "") + ".")
    return {
        "summary": summary, "today": today.isoformat(), "max_residual": pol.max_residual,
        "max_residual_tr": LEVEL_TR[pol.max_residual], "decision_days": pol.decision_days,
        "uses": uses, "models": models, "iso42001": iso, "controls": controls,
        "denied_30d": int(sum(denied.values())),
        "grc": _grc_block(ctx, pol, uses),
        "can": {"policy": ctx.grant("policy", "policy_draft").allowed},
        "note": "Madde numaraları herkese açık ikincil kaynaklardan; başlıklar Evren'in kendi özetidir, standardın metni "
                "değildir. Kurumun lisanslı ISO/IEC 42001 metni GRC Platformu'nun standart kütüphanesine aktarılınca "
                "maddeler oradaki kontrollere bağlanır.",
    }
