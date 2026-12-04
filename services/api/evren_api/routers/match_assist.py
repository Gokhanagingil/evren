"""Eşleşme açıklama ve öneri asistanı (Z1.7, F3-03, ADR-0072).

* ``GET /api/v1/match-queue/{id}/explain``: kurallı açıklama ve önerilen karar (modelsiz; her zaman). Yapay zekâdan
  ikinci görüşün kullanılabilir olup olmadığı ve bu kayıt için bekleyen yapay zekâ önerisi de döner.
* ``POST /api/v1/match-queue/{id}/second-opinion``: aynı olgular dil modeline gider (kapı: "eslesme-aciklama"
  kullanımı açık, değerlendirmesi geçerli, model onaylı). Yanıt yalnız adaylardan birini seçebilir; dışındaysa
  reddedilir ve denetim izine yazılır. Karar önerirse öneri kaydı olur (öneren ``yz:eslesme-aciklama``; isteyen kişi
  denetim izinde ve girdi özetinde), kuyruğa bakan kişi kabul ya da ret eder. "Emin değilim" önerisi kayıt açmaz.

Modele yalnız karşılaştırma olguları gider: kişinin okuyabildiği adaylar ve kimlik alanları (iç veri).
"""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends
from psycopg import sql

from evren_core.ai_governance import gate
from evren_core.llm import ModelError
from evren_core.match_explain import DECISIONS, PROMPT_VERSION, explain, facts, parse_model_output, prompt

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..policy_state import ai_policy
from .proposals import _audit, create_proposal
from .queue import _items

router = APIRouter(prefix="/api/v1", tags=["eşleştirme kuyruğu"])

USE = "eslesme-aciklama"
PROPOSER = f"yz:{USE}"


def _item(ctx: Ctx, item_id: str) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    items = _items(ctx, sql.SQL("mc.sys_id = %s"), [item_id], 1)
    if not items:
        raise ApiError(404, "bulunamadi", "Kuyruk kaydı bulunamadı.")
    return items[0]


def _pending(ctx: Ctx, item_id: str) -> dict[str, Any] | None:
    row = ctx.conn.execute(
        """SELECT sys_id, number, payload, rationale, model_id, proposed_at FROM ai.proposal
            WHERE kind = 'match_decision' AND target = %s AND ai_use = %s AND status = 'pending'
            ORDER BY proposed_at DESC LIMIT 1""", (item_id, USE)).fetchone()
    if row is None:
        return None
    payload = row[2] or {}
    return {"sys_id": row[0], "number": row[1], "decision": payload.get("decision"),
            "label": DECISIONS.get(payload.get("decision"), payload.get("decision")), "ci_sys_id": payload.get("ci_sys_id"),
            "rationale": row[3], "model_id": row[4], "proposed_at": row[5].isoformat()}


def _availability(ctx: Ctx) -> dict[str, Any]:
    model = ctx.state.ai_model
    if model is None:
        return {"available": False, "reason": "Bu kurulumda dil modeli bağlı değil; kurallı açıklama yeterli."}
    from datetime import UTC, datetime
    d = gate(ai_policy(ctx), USE, model=model.model_id, today=datetime.now(UTC).date(), with_model=True)
    return {"available": d.allowed, "model": model.model_id,
            "reason": None if d.allowed else f"Yapay zekâ kullanımı şu an açık değil: {d.message}"}


@router.get("/match-queue/{item_id}/explain")
def explain_item(item_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    item = _item(ctx, item_id)
    out = explain(facts(item))
    can = ctx.grant("match_queue", "review_match").allowed
    return {**out, "code": item["code"], "status": item["status"],
            "ai": {**_availability(ctx), "can_request": can and item["status"] == "open",
                   "pending": _pending(ctx, item_id)}}


@router.post("/match-queue/{item_id}/second-opinion", dependencies=[Depends(require_csrf)])
def second_opinion(item_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("match_queue", "review_match")
    item = _item(ctx, item_id)
    if item["status"] != "open":
        raise ApiError(409, "karar_verilmis", "Bu kuyruk kaydına zaten karar verilmiş.")
    if (prior := _pending(ctx, item_id)) is not None:
        return {"proposal": prior, "replayed": True,
                "message": f"Bu kayıt için karar bekleyen yapay zekâ önerisi var ({prior['number']})."}
    model = ctx.state.ai_model
    if model is None:
        raise ApiError(409, "model_yok", "Bu kurulumda dil modeli bağlı değil.")
    from .proposals import ai_gate
    ai_gate(ctx, kind="match_decision", model=model.model_id, channel="api", use=USE)
    f = facts(item)
    system, user = prompt(f)
    digest = hashlib.sha256((system + user).encode()).hexdigest()
    summary = {"requested_by": ctx.principal.audit_id, "queue_item": item["code"], "prompt_sha256": digest,
               "candidates": [c.sys_id for c in f.candidates], "rule_suggestion": explain(f)["suggestion"]["decision"]}
    try:
        text = model.complete(system, user)
    except ModelError as exc:
        _audit(ctx, "ai_model_error", f"ai_use:{USE}", {"queue_item": item["code"], "model": model.model_id,
                                                         "error": str(exc)[:200]})
        raise ApiError(502, "model_hatasi", str(exc)) from None
    try:
        out = parse_model_output(text, [c.sys_id for c in f.candidates])
    except ValueError as exc:
        # Model çıktısı denetim izine yazılmaz (istem enjeksiyonu taşıyabilir); yalnız neden ve özet
        _audit(ctx, "ai_output_rejected", f"ai_use:{USE}", {"queue_item": item["code"], "model": model.model_id,
                                                             "reason": str(exc), "prompt_sha256": digest})
        raise ApiError(502, "model_yaniti_gecersiz", f"Modelin yanıtı kabul edilmedi: {exc}") from None
    if out["decision"] == "unsure":
        _audit(ctx, "ai_match_opinion", f"ai_use:{USE}", {"queue_item": item["code"], "model": model.model_id,
                                                           "decision": "unsure"})
        return {"proposal": None, "decision": "unsure", "label": DECISIONS["unsure"], "rationale": out["rationale"],
                "model_id": model.model_id,
                "message": "Model karar önermedi; kurallı açıklamaya ve kanıtlara bakarak karar verin."}
    payload = {"decision": out["decision"], **({"ci_sys_id": out["ci_sys_id"]} if out["ci_sys_id"] else {})}
    res = create_proposal(ctx, kind="match_decision", target=item_id, payload=payload, rationale=out["rationale"],
                          model=model.model_id, prompt_version=PROMPT_VERSION, channel="api",
                          idempotency_key=f"eq-{item_id[:12]}-{digest[:24]}", input_summary=summary, use=USE,
                          proposer=PROPOSER)
    return {"proposal": _pending(ctx, item_id), "replayed": res.get("replayed", False),
            "message": f"Yapay zekâ önerisi kaydedildi ({res['number']}). Kuyruk kaydında ya da Öneriler'de kabul "
                       "veya ret edebilirsiniz; Evren'e henüz bir şey yazılmadı."}
