"""Anomaliler: liste, açıklama ve kök neden ipuçları, yapay zekâdan görüş (Z1.8, F3-04, ADR-0073).

* ``GET /api/v1/anomalies``: bütün anomali türleri (yetkisiz değişiklik, kaynak hacmi sapması, emekli CI'ın yeniden
  görülmesi, reddedilen sahiplik onayı …), durum ve türe göre; sayılar. Kişinin okuyamadığı CI'ın adı gösterilmez.
* ``GET /api/v1/anomalies/{id}/explain``: kurallı açıklama ve sıralı kök neden ipuçları (modelsiz; her zaman). Bağlam
  burada toplanır: aynı dönemde aynı değişikliği gösteren öteki CI'lar, CI'da tekrar, gidip gelen değer, aynı anda sapan
  öteki kaynaklar, kaynağın yakın geçmişi, emeklilik kararı.
* ``POST /api/v1/anomalies/{id}/second-opinion``: aynı olgular modele gider (kapı: "anomali-aciklama"). Yanıt yalnız
  ipuçlarından birini seçebilir; seçerse öneri kaydı olur (``anomaly_review``: "incelendi; olası neden …"; öneren
  ``yz:anomali-aciklama``). Yanlış alarm önerilemez. Kararı Veri sorumlusu verir (değişmez kural 10).
"""
from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from psycopg.types.json import Jsonb

from evren_core.ai_governance import gate
from evren_core.anomaly_explain import KIND_TR, PROMPT_VERSION, SEVERITY_TR, explain, facts, hypotheses, parse_model_output, prompt
from evren_core.change_control import ANOMALY_STATUS_TR
from evren_core.llm import ModelError

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..policy_state import ai_policy
from .proposals import _audit, ai_gate, create_proposal

router = APIRouter(prefix="/api/v1", tags=["insight"])

USE = "anomali-aciklama"
PROPOSER = f"yz:{USE}"
HIDDEN = "Görülemeyen CI"
VIEWS = {"open": ("open",), "reviewed": ("acknowledged", "false_positive", "resolved"),
         "all": ("open", "acknowledged", "false_positive", "resolved")}
PATTERN_WINDOW = timedelta(hours=6)
SOURCE_WINDOW = timedelta(hours=2)


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


def _sysid(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    return value


def _row(ctx: Ctx, sys_id: str) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    r = ctx.conn.execute(
        """SELECT a.sys_id, a.kind, a.severity, a.status, a.detected_at, a.window_start, a.window_end, a.ci_sys_id,
                  c.name, c.sys_class_name, a.data_source, a.details, coalesce(a.explanation, ''), a.reviewed_by,
                  a.reviewed_at, a.review_note
             FROM insight.anomaly a LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = a.ci_sys_id
            WHERE a.sys_id = %s""", (_sysid(sys_id),)).fetchone()
    if r is None:
        raise ApiError(404, "bulunamadi", "Anomali bulunamadı.")
    keys = ("sys_id", "kind", "severity", "status", "detected_at", "window_start", "window_end", "ci_sys_id", "ci_name",
            "ci_class", "data_source", "details", "explanation", "reviewed_by", "reviewed_at", "review_note")
    row = dict(zip(keys, r, strict=True))
    if row["ci_sys_id"] and row["ci_sys_id"] not in ctx.readable_cis([row["ci_sys_id"]]):
        # Koşullu okuyan kişi koşul dışındaki CI'ın anomalisini görmez (varlığı da söylenmez)
        raise ApiError(404, "bulunamadi", "Anomali bulunamadı.")
    if row["ci_class"]:
        row["ci_class"] = ctx.state.presenter.class_label(row["ci_class"])
    return row


def _context(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """Kök neden ipuçları için ilişkili kayıtlar (yalnız okuma; kişinin göremediği CI adı yazılmaz)."""
    out: dict[str, Any] = {}
    kind, at, details = row["kind"], row["detected_at"], row["details"] or {}
    if kind == "unauthorized_change" and row["ci_sys_id"]:
        attrs = details.get("attributes") or []
        if attrs:
            a = attrs[0]
            rows = ctx.conn.execute(
                """SELECT DISTINCT ON (c.ci_sys_id) c.ci_sys_id, ci.name
                     FROM insight.config_change c JOIN cmdb.cmdb_ci ci ON ci.sys_id = c.ci_sys_id
                    WHERE c.attribute = %s AND c.new_value = %s AND c.ci_sys_id <> %s AND c.verdict = 'unauthorized'
                      AND c.observed_at BETWEEN %s AND %s
                    ORDER BY c.ci_sys_id LIMIT 200""",
                (a.get("attribute"), Jsonb(a.get("new")), row["ci_sys_id"], at - PATTERN_WINDOW,
                 at + PATTERN_WINDOW)).fetchall()
            readable = ctx.readable_cis([r[0] for r in rows])
            out["same_pattern"] = [{"ci_name": n if sid in readable else HIDDEN} for sid, n in rows]
            out["repeat_on_ci"] = ctx.conn.execute(
                """SELECT count(DISTINCT anomaly_sys_id) FROM insight.config_change
                    WHERE ci_sys_id = %s AND attribute = %s AND verdict = 'unauthorized'
                      AND anomaly_sys_id IS DISTINCT FROM %s AND observed_at BETWEEN %s AND %s""",
                (row["ci_sys_id"], a.get("attribute"), row["sys_id"], at - timedelta(days=30), at)).fetchone()[0]
            out["flapping"] = bool(ctx.conn.execute(
                """SELECT 1 FROM insight.config_change WHERE ci_sys_id = %s AND attribute = %s AND new_value = %s
                      AND observed_at BETWEEN %s AND %s LIMIT 1""",
                (row["ci_sys_id"], a.get("attribute"), Jsonb(a.get("old")), at - timedelta(days=7),
                 at + timedelta(days=1))).fetchone())
    elif kind == "source_volume" and row["data_source"]:
        out["other_sources"] = [r[0] for r in ctx.conn.execute(
            """SELECT DISTINCT data_source FROM insight.anomaly
                WHERE kind = 'source_volume' AND data_source IS NOT NULL AND data_source <> %s
                  AND detected_at BETWEEN %s AND %s ORDER BY 1 LIMIT 20""",
            (row["data_source"], at - SOURCE_WINDOW, at + SOURCE_WINDOW)).fetchall()]
        out["same_source_recent"] = ctx.conn.execute(
            """SELECT count(*) FROM insight.anomaly WHERE kind = 'source_volume' AND data_source = %s
                  AND sys_id <> %s AND detected_at BETWEEN %s AND %s""",
            (row["data_source"], row["sys_id"], at - timedelta(days=7), at)).fetchone()[0]
    elif kind == "health_decline":
        out.update(_health_context(ctx, row))
    elif kind == "source_decline" and row["data_source"]:
        out.update(_source_decline_context(ctx, row))
    elif kind == "retired_ci_seen":
        obs = details.get("observations") or []
        out["seen_by"] = sorted({str(o.get("data_source")) for o in obs if isinstance(o, dict)
                                 and o.get("data_source") and o.get("status") != "missing"})
        case = details.get("case")
        if isinstance(case, str) and re.fullmatch(r"[0-9a-f]{32}", case):
            r = ctx.conn.execute("SELECT closed_at FROM insight.staleness_case WHERE sys_id = %s", (case,)).fetchone()
            if r and r[0]:
                out["retirement"] = {"closed_at": r[0].astimezone(UTC).strftime("%d.%m.%Y")}
    return out


# Eğilim anomalileri (Z1.11, ADR-0076): sağlık boyutunun sütunu (sabit eşleme; kullanıcı girdisi değil)
_HEALTH_COLUMN = {"overall": "overall", "completeness": "completeness", "correctness": "correctness",
                  "compliance": "compliance", "coverage": "coverage"}


def _health_context(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """Sağlık düşüşü penceresinde olan biten: devre kesicisi açılan kaynaklar, hacmi azalan kaynaklar, yayımlanan
    değişiklik setleri, CI sayısının değişimi ve boyutun şu anki değeri."""
    start = row["window_start"] or row["detected_at"] - timedelta(days=1)
    end = row["window_end"] or row["detected_at"]
    out: dict[str, Any] = {
        "source_issues": [r[0] for r in ctx.conn.execute(
            """SELECT DISTINCT data_source FROM ingest.source_run WHERE started_at BETWEEN %s AND %s
                  AND breaker_state NOT IN ('ok', 'warn') ORDER BY 1 LIMIT 20""", (start, end)).fetchall()],
        "source_declines": [r[0] for r in ctx.conn.execute(
            """SELECT DISTINCT data_source FROM insight.anomaly WHERE kind = 'source_decline'
                  AND status IN ('open', 'acknowledged') AND data_source IS NOT NULL ORDER BY 1 LIMIT 20""").fetchall()],
        "published_sets": [r[0] for r in ctx.conn.execute(
            """SELECT name FROM meta.schema_change_set WHERE state = 'published' AND published_on BETWEEN %s AND %s
                ORDER BY published_on LIMIT 20""", (start - timedelta(hours=1), end)).fetchall()],
    }
    total = """SELECT (details->>'total_ci')::bigint FROM insight.health_snapshot WHERE taken_at <= %s
                ORDER BY taken_at DESC LIMIT 1"""
    for key, at in (("ci_before", start), ("ci_after", end)):
        r = ctx.conn.execute(total, (at,)).fetchone()
        out[key] = int(r[0]) if r and r[0] is not None else None
    col = _HEALTH_COLUMN.get(str((row["details"] or {}).get("dimension") or ""))
    if col:
        r = ctx.conn.execute(f"SELECT {col} FROM insight.health_snapshot ORDER BY taken_at DESC LIMIT 1"  # noqa: S608  # nosec B608 - sabit eşleme
                             ).fetchone()
        out["current"] = float(r[0]) if r and r[0] is not None else None
    return out


def _source_decline_context(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """Kaynakta artık görülmeyen kayıtlar nereye gitti: CI'ı başka bir kaynakta görülüyor mu (görünürlük daraldı),
    emekli ya da eskime incelemesinde mi (planlı küçülme)? Yalnız sayılar."""
    src = row["data_source"]
    r = ctx.conn.execute(
        """WITH gone AS (
             SELECT l.ci_sys_id FROM ingest.source_record s
               JOIN ingest.identity_link l ON l.data_source = s.data_source AND l.source_key = s.source_key AND l.active
              WHERE s.data_source = %(src)s AND s.status = 'missing')
           SELECT (SELECT count(*) FROM ingest.source_record WHERE data_source = %(src)s AND status = 'missing'),
                  (SELECT count(DISTINCT g.ci_sys_id) FROM gone g
                     JOIN ingest.identity_link o ON o.ci_sys_id = g.ci_sys_id AND o.active AND o.data_source <> %(src)s
                     JOIN ingest.source_record so ON so.data_source = o.data_source AND so.source_key = o.source_key
                    WHERE so.status = 'active' AND so.last_seen >= now() - interval '7 days'),
                  (SELECT count(DISTINCT g.ci_sys_id) FROM gone g JOIN cmdb.cmdb_ci c ON c.sys_id = g.ci_sys_id
                    WHERE coalesce(c.install_status, 0) = 7 OR coalesce(c.life_cycle_stage, '') = 'End of Life'
                       OR EXISTS (SELECT 1 FROM insight.staleness_case k WHERE k.ci_sys_id = c.sys_id
                                     AND k.status = 'open'))""", {"src": src}).fetchone()
    life = ctx.conn.execute("SELECT lifecycle FROM ingest.data_source WHERE name = %s", (src,)).fetchone()
    return {"missing": int(r[0] or 0), "missing_seen_elsewhere": int(r[1] or 0), "missing_retired": int(r[2] or 0),
            "lifecycle": life[0] if life else None}


def _pending(ctx: Ctx, sys_id: str) -> dict[str, Any] | None:
    row = ctx.conn.execute(
        """SELECT sys_id, number, payload, rationale, model_id, proposed_at FROM ai.proposal
            WHERE kind = 'anomaly_review' AND target = %s AND ai_use = %s AND status = 'pending'
            ORDER BY proposed_at DESC LIMIT 1""", (sys_id, USE)).fetchone()
    if row is None:
        return None
    p = row[2] or {}
    return {"sys_id": row[0], "number": row[1], "hypothesis": p.get("hypothesis"), "label": p.get("label"),
            "rationale": row[3], "model_id": row[4], "proposed_at": _iso(row[5])}


def _availability(ctx: Ctx) -> dict[str, Any]:
    model = ctx.state.ai_model
    if model is None:
        return {"available": False, "reason": "Bu kurulumda dil modeli bağlı değil; kurallı ipuçları yeterli."}
    d = gate(ai_policy(ctx), USE, model=model.model_id, today=datetime.now(UTC).date(), with_model=True)
    return {"available": d.allowed, "model": model.model_id,
            "reason": None if d.allowed else f"Yapay zekâ kullanımı şu an açık değil: {d.message}"}


def _subject(kind: str, ci_name: str | None, data_source: str | None, label: str | None) -> str | None:
    """Anomalinin konusu: CI, kaynak ya da (sağlık düşüşünde) boyut."""
    if kind == "health_decline":
        return f"CMDB sağlığı · {label}" if label else "CMDB sağlığı"
    return ci_name or data_source


@router.get("/anomalies")
def list_anomalies(ctx: Ctx = Depends(context), view: Literal["open", "reviewed", "all"] = Query("open"),
                   kind: str | None = Query(None, pattern=r"^[a-z_]{3,40}$"),
                   limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    statuses = list(VIEWS[view])
    rows = ctx.conn.execute(
        """SELECT a.sys_id, a.kind, a.severity, a.status, a.detected_at, a.ci_sys_id, c.name, a.data_source,
                  left(coalesce(a.explanation, ''), 300), a.reviewed_at, a.details->>'label'
             FROM insight.anomaly a LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = a.ci_sys_id
            WHERE a.status = ANY(%s) AND (%s::text IS NULL OR a.kind = %s)
            ORDER BY CASE a.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                     a.detected_at DESC LIMIT %s""", (statuses, kind, kind, limit)).fetchall()
    readable = ctx.readable_cis([r[5] for r in rows if r[5]])
    items = []
    for sid, k, sev, st, at, ci, name, ds, why, rat, dim in rows:
        if ci and ci not in readable:
            continue  # koşul dışındaki CI'ın anomalisi listelenmez (sayıya da girmez)
        items.append({"sys_id": sid, "kind": k, "kind_label": KIND_TR.get(k, k), "severity": sev,
                      "severity_label": SEVERITY_TR.get(sev, sev), "status": st,
                      "status_label": ANOMALY_STATUS_TR.get(st, st), "detected_at": _iso(at), "ci_sys_id": ci,
                      "ci_name": name, "data_source": ds, "subject": _subject(k, name, ds, dim), "summary": why,
                      "reviewed_at": _iso(rat)})
    if ctx.read_filter("cmdb_ci", "ci") is None:
        counts = dict(ctx.conn.execute(
            "SELECT kind, count(*) FROM insight.anomaly WHERE status = 'open' GROUP BY 1").fetchall())
    else:  # koşullu okuyan kişi: yalnız görebildiği CI'ların (ve CI'sız) anomalileri sayılır
        pairs = ctx.conn.execute("SELECT kind, ci_sys_id FROM insight.anomaly WHERE status = 'open' "
                                 "LIMIT 20000").fetchall()
        seen = ctx.readable_cis([c for _k, c in pairs if c])
        counts = {}
        for k, c in pairs:
            if not c or c in seen:
                counts[k] = counts.get(k, 0) + 1
    return {"items": items, "view": view, "kind": kind,
            "open_by_kind": [{"kind": k, "label": KIND_TR.get(k, k), "count": n}
                             for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))],
            "open_total": sum(counts.values()), "can_review": ctx.grant("anomaly", "anomaly_review").allowed}


@router.get("/anomalies/{sys_id}/explain")
def explain_anomaly(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    row = _row(ctx, sys_id)
    out = explain(facts(row, _context(ctx, row)))
    can = ctx.grant("anomaly", "anomaly_review").allowed
    return {**out, "sys_id": row["sys_id"], "kind": row["kind"], "severity": row["severity"], "status": row["status"],
            "status_label": ANOMALY_STATUS_TR.get(row["status"], row["status"]), "detected_at": _iso(row["detected_at"]),
            "ci_sys_id": row["ci_sys_id"], "ci_name": row["ci_name"], "ci_class": row["ci_class"],
            "data_source": row["data_source"], "explanation": row["explanation"],
            "subject": _subject(row["kind"], row["ci_name"], row["data_source"], (row["details"] or {}).get("label")),
            "reviewed_by": row["reviewed_by"], "reviewed_at": _iso(row["reviewed_at"]), "review_note": row["review_note"],
            "can_review": can,
            "ai": {**_availability(ctx), "can_request": can and row["status"] == "open", "pending": _pending(ctx, sys_id)}}


@router.post("/anomalies/{sys_id}/second-opinion", dependencies=[Depends(require_csrf)])
def second_opinion(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("anomaly", "anomaly_review")
    row = _row(ctx, sys_id)
    if row["status"] != "open":
        raise ApiError(409, "durum_uygun_degil", "Yapay zekâ görüşü yalnız açık anomali için istenebilir.")
    if (prior := _pending(ctx, sys_id)) is not None:
        return {"proposal": prior, "replayed": True,
                "message": f"Bu anomali için karar bekleyen yapay zekâ önerisi var ({prior['number']})."}
    model = ctx.state.ai_model
    if model is None:
        raise ApiError(409, "model_yok", "Bu kurulumda dil modeli bağlı değil.")
    ai_gate(ctx, kind="anomaly_review", model=model.model_id, channel="api", use=USE)
    f = facts(row, _context(ctx, row))
    hs = hypotheses(f)
    if not hs:
        raise ApiError(409, "ipucu_yok", "Bu anomali için kurallı ipucu yok; modele sorulacak bir seçenek yok.")
    system, user = prompt(f)
    digest = hashlib.sha256((system + user).encode()).hexdigest()
    ref = {"anomaly": sys_id, "kind": row["kind"], "model": model.model_id}
    try:
        text = model.complete(system, user)
    except ModelError as exc:
        _audit(ctx, "ai_model_error", f"ai_use:{USE}", {**ref, "error": str(exc)[:200]})
        raise ApiError(502, "model_hatasi", str(exc)) from None
    try:
        out = parse_model_output(text, [h.id for h in hs])
    except ValueError as exc:
        # Model çıktısı denetim izine yazılmaz (istem enjeksiyonu taşıyabilir); yalnız neden ve istem özeti
        _audit(ctx, "ai_output_rejected", f"ai_use:{USE}", {**ref, "reason": str(exc), "prompt_sha256": digest})
        raise ApiError(502, "model_yaniti_gecersiz", f"Modelin yanıtı kabul edilmedi: {exc}") from None
    if out["hypothesis"] == "unsure":
        _audit(ctx, "ai_anomaly_opinion", f"ai_use:{USE}", {**ref, "hypothesis": "unsure"})
        return {"proposal": None, "hypothesis": "unsure", "rationale": out["rationale"], "model_id": model.model_id,
                "message": "Model bir ipucu seçmedi; kurallı ipuçlarına ve kanıta bakarak karar verin."}
    chosen = next(h for h in hs if h.id == out["hypothesis"])
    summary = {"requested_by": ctx.principal.audit_id, "anomaly_kind": row["kind"], "prompt_sha256": digest,
               "hypotheses": [h.id for h in hs], "rule_top": hs[0].id}
    request_id = f"an-{sys_id[:12]}-{digest[:24]}"  # aynı olgularla tekrar istek aynı öneriyi döndürür
    res = create_proposal(ctx, kind="anomaly_review", target=sys_id,
                          payload={"status": "acknowledged", "hypothesis": chosen.id, "label": chosen.label},
                          rationale=out["rationale"], model=model.model_id, prompt_version=PROMPT_VERSION,
                          channel="api", input_summary=summary, use=USE, proposer=PROPOSER,
                          idempotency_key=request_id)
    return {"proposal": _pending(ctx, sys_id), "replayed": res.get("replayed", False),
            "message": f"Yapay zekâ önerisi kaydedildi ({res['number']}). Kabul edilirse anomali \"incelendi\" olur ve "
                       "olası neden notuna yazılır; ret ederseniz anomali açık kalır."}
