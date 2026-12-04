"""Doğal dille CI sorgulama (Z1.9, F3-02, ADR-0074).

* ``GET /api/v1/query/interpret?text=``: kurallı ayrıştırma (modelsiz). Soru sorgu planına çevrilir; anlaşılan parçalar,
  anlaşılmayan sözcükler, notlar, CI listesinin süzgeçleri (``list``: class, scope, source, q, query) ve eşdeğer
  ServiceNow sorgusu döner. **Plan çalışmaz**: kişi görür, "Listele" deyince CI listesi bu süzgeçlerle istenir (yetki
  süzgeci orada uygulanır).
* ``POST /api/v1/query/interpret/ai``: aynı soru ve dağarcık onaylı modele gider (kapı: "dogal-dil-sorgu"). Yanıt yalnız
  plan biçimindedir ve dağarcıkla doğrulanır (alan, işleç ve değer listeden); SQL yazamaz. Plan yine önce gösterilir.
  İstek denetim izine yazılır (model, istem özeti, planın sorgusu; soru metninin kendisi değil).

Dağarcık: sözlük (sınıf, alan ve seçim değerlerinin Türkçe adları), konumlar (``ref.cmn_location``), veri kaynakları ve
CI listesinin tanıdığı kapsamlar.
"""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from evren_core.ai_governance import gate
from evren_core.llm import ModelError
from evren_core.nl_query import PROMPT_VERSION, Vocabulary, interpret, parse_model_output, prompt, vocabulary_from_metadata

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..policy_state import ai_policy
from .proposals import _audit, ai_gate

router = APIRouter(prefix="/api/v1", tags=["ci"])

USE = "dogal-dil-sorgu"
#: CI listesinin tanıdığı kapsamlar (routers/ci.py, lifecycle.py): ad → Türkçe ad
LIST_SCOPES = {"izlenmeyen": "İzlemede olmayan", "korumasiz": "Uç nokta koruması olmayan",
               "itsm-yok": "ITSM'de (ServiceNow) olmayan", "yetkisiz-degisiklik": "Yetkisiz değişikliği olan",
               "yasam-sonu-bitti": "Desteği bitmiş", "yasam-sonu-bitiyor": "Desteği bitiyor",
               "mukerrer-adayi": "Mükerrer adayı", "kopuk-referans": "Kopuk başvurusu olan",
               "onay-gecersiz": "Sahiplik onayı geçerli olmayan"}


def vocabulary(ctx: Ctx) -> Vocabulary:
    md = ctx.state.metadata
    locs = ctx.conn.execute("SELECT sys_id, name FROM ref.cmn_location WHERE name IS NOT NULL "
                            "ORDER BY name LIMIT 2000").fetchall()
    srcs = [(name, src.label_tr or name) for name, src in md.sources.sources.items()]
    return vocabulary_from_metadata(md, locations=locs, sources=srcs, scopes=LIST_SCOPES)


def _availability(ctx: Ctx) -> dict[str, Any]:
    from datetime import UTC, datetime
    model = ctx.state.ai_model
    if model is None:
        return {"available": False, "reason": "Bu kurulumda dil modeli bağlı değil; kurallı yorum kullanılır."}
    d = gate(ai_policy(ctx), USE, model=model.model_id, today=datetime.now(UTC).date(), with_model=True)
    return {"available": d.allowed, "model": model.model_id,
            "reason": None if d.allowed else f"Yapay zekâ kullanımı şu an açık değil: {d.message}"}


def _text(text: str) -> str:
    text = (text or "").strip()
    if not 2 <= len(text) <= 300:
        raise ApiError(422, "gecersiz_soru", "Soru 2–300 karakter olmalı.")
    return text


@router.get("/query/interpret")
def interpret_question(ctx: Ctx = Depends(context), text: str = Query(..., max_length=300)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    plan = interpret(_text(text), vocabulary(ctx))
    return {**plan.to_dict(), "engine": "kurallı", "ai": _availability(ctx)}


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=2, max_length=300)


@router.post("/query/interpret/ai", dependencies=[Depends(require_csrf)])
def interpret_with_ai(body: AskBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    text = _text(body.text)
    model = ctx.state.ai_model
    if model is None:
        raise ApiError(409, "model_yok", "Bu kurulumda dil modeli bağlı değil.")
    ai_gate(ctx, model=model.model_id, channel="api", use=USE, with_model=True)
    vocab = vocabulary(ctx)
    system, user = prompt(text, vocab)
    digest = hashlib.sha256((system + user).encode()).hexdigest()
    ref = {"model": model.model_id, "prompt_sha256": digest, "prompt_version": PROMPT_VERSION,
           "question_sha256": hashlib.sha256(text.encode()).hexdigest()}
    try:
        out = model.complete(system, user)
    except ModelError as exc:
        _audit(ctx, "ai_model_error", f"ai_use:{USE}", {**ref, "error": str(exc)[:200]})
        raise ApiError(502, "model_hatasi", str(exc)) from None
    try:
        plan, rationale = parse_model_output(out, vocab)
    except ValueError as exc:
        # Model çıktısı denetim izine yazılmaz (istem enjeksiyonu taşıyabilir); yalnız neden ve özet
        _audit(ctx, "ai_output_rejected", f"ai_use:{USE}", {**ref, "reason": str(exc)})
        raise ApiError(502, "model_yaniti_gecersiz", f"Modelin yanıtı kabul edilmedi: {exc}") from None
    doc = plan.to_dict()
    _audit(ctx, "ai_query_plan", f"ai_use:{USE}", {**ref, "plan": doc["list"]})
    return {**doc, "engine": "yapay zekâ", "model_id": model.model_id, "rationale": rationale,
            "message": "Yapay zekânın planı. Çalıştırmadan önce parçaları denetleyin; liste yetkinizle süzülür."}
