"""Eşleştirme kuyruğu: liste, ayrıntı, karar, toplu karar ve atama (``idempotency_key`` ile tekrar güvenli).

API kimlik bağına ve golden record'a yazmaz: kararı ``ingest.match_candidate``'e ve ``events.outbox``'a yazar,
uzlaştırıcı uygular (``ReconcilerStore.apply_decisions``). Veritabanı yetkisi de buna izin vermez (göç 0006, 0048).

Toplu karar (F1-29, ADR-0049) tek kararın kurallarını kayıt başına uygular ve daha sıkıdır: birleştirme yalnızca
inceleme kaydında, en iyi aday güçlüyse (olasılık ≥ %50) ve ikinci adaydan açıkça ayrılıyorsa (fark ≥ 0,2); birleştirme
yasağı ve sınıf uyumsuzluğu kaydı atlar. Önizleme yazmaz; uygulama aynı denetimi kilitli satırlarda yeniden yapar,
atlananları nedeniyle döner. Gerekçe zorunludur ve her kayda yazılır; kayıtlar aynı toplu karar kimliğini taşır.

Birleştirme, hedef CI'ı bugün bildiren öteki kaynakların seri ya da UUID'siyle hiç kesişmeyen kayıtta reddedilir: bunlar
iki ayrı nesnedir (Q2, ADR-0111; mükerrer gidermeyle aynı kural, ``evren_core.dedup.link_blockers``). Uzlaştırıcı aynı
denetimi uygularken yineler.
"""
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.dedup import LINKED_RECORDS_SQL, Blocker, link_blockers, strong_keys_of

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from .rule_exceptions import no_merge_targets

router = APIRouter(prefix="/api/v1", tags=["eşleştirme"])

KINDS = ("review", "insufficient", "unmatched_shadow", "unmatched_retiring")


def strong_conflicts(cur: Any, data_source: str, source_key: str, target: str) -> list[Blocker]:
    """Kaydın ``target``'a bağlanmasını engelleyen seri/UUID çelişkileri (boş: engel yok)."""
    with cur.connection.cursor(row_factory=dict_row) as dcur:
        dcur.execute("""SELECT data_source, source_key, class_hint, attributes, lookup, external_ids
                          FROM ingest.source_record WHERE data_source = %s AND source_key = %s""",
                     (data_source, source_key))
        record = dcur.fetchone()
        if record is None:
            return []
        dcur.execute(LINKED_RECORDS_SQL, (target, data_source, source_key))
        others = [(r["data_source"], strong_keys_of(r)) for r in dcur.fetchall()]
    return link_blockers(strong_keys_of(record), others)
STATUS_FOR = {"merge": "accepted", "new_ci": "created_new", "fix_at_source": "rejected", "defer": "open"}
LABELS = {"merge": "Birleştirildi", "new_ci": "Yeni CI olarak açıldı", "fix_at_source": "Kaynakta düzeltilecek",
          "defer": "Ertelendi"}
COMPARE = ("name", "fqdn", "serial_number", "ip_address", "used_for")
#: Toplu kararın sınırları (F1-29): istek başına kayıt; birleştirmede en iyi adayın olasılığı ve ikinciyle farkı
BULK_LIMIT = 200
BULK_MIN_PROBABILITY = 0.5
BULK_MIN_MARGIN = 0.2
ASSIGNED = ("me", "none")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["merge", "new_ci", "defer", "fix_at_source"]
    ci_sys_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    note: str | None = Field(default=None, max_length=2000)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class BulkPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1, max_length=BULK_LIMIT)
    decision: Literal["merge", "new_ci", "defer", "fix_at_source"]


class BulkDecision(BulkPreview):
    note: str = Field(min_length=10, max_length=2000)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class Assign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1, max_length=BULK_LIMIT)
    user: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    group: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    me: bool = False
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


def _ids(raw: list[str]) -> list[str]:
    ids = sorted({i for i in raw})
    if any(len(i) != 32 or any(ch not in "0123456789abcdef" for ch in i) for i in ids):
        raise ApiError(422, "gecersiz_kayit", "Kuyruk kaydı kimliği geçersiz.")
    return ids


def _items(ctx: Ctx, where: sql.Composable, params: list[Any], limit: int) -> list[dict[str, Any]]:
    pres = ctx.state.presenter
    reg = ctx.state.metadata.sources
    with ctx.conn.cursor() as cur:
        cur.execute(sql.SQL(
            """SELECT mc.sys_id, mc.kind, mc.status, mc.data_source, mc.source_key, mc.reason, mc.probability,
                       mc.features, mc.candidates, mc.priority, mc.created_at, mc.decision, mc.decision_ci,
                       mc.decided_by, mc.decided_at, mc.decision_note, mc.applied_at, mc.apply_error,
                       sr.class_hint, sr.attributes, sr.lookup, sr.last_seen,
                       mc.assigned_user, coalesce(u.name, u.user_name), mc.assigned_group, g.name, mc.assigned_by,
                       mc.assigned_at, mc.decision_batch
                  FROM ingest.match_candidate mc
                  JOIN ingest.source_record sr USING (data_source, source_key)
                  LEFT JOIN ref.sys_user u ON u.sys_id = mc.assigned_user
                  LEFT JOIN ref.sys_user_group g ON g.sys_id = mc.assigned_group
                 WHERE {} ORDER BY mc.priority, mc.created_at, mc.sys_id LIMIT %s""").format(where),
            (*params, limit))
        rows = cur.fetchall()
        cand_ids = sorted({c["sys_id"] for r in rows for c in r[8]})
        cands: dict[str, dict[str, Any]] = {}
        if cand_ids:
            cur.execute(
                """SELECT ci.sys_id, ci.name, ci.sys_class_name, to_jsonb(ci),
                          ARRAY(SELECT DISTINCT l.data_source FROM ingest.identity_link l
                                 WHERE l.ci_sys_id = ci.sys_id AND l.active ORDER BY 1)
                     FROM cmdb.cmdb_ci ci WHERE ci.sys_id = ANY(%s)""", (cand_ids,))
            for sid, name, cls, doc, srcs in cur.fetchall():
                if not ctx.grant(cls, "read").allowed:
                    continue
                attrs = {k: doc.get(k) or doc["class_attributes"].get(k) for k in COMPARE}
                attrs["os"] = doc["class_attributes"].get("os")
                attrs["bios_uuid"] = doc["class_attributes"].get("bios_uuid")
                cands[sid] = {"name": name or "(adsız)", "class_label": pres.class_label(cls), "sources": srcs,
                              "attributes": {k: v for k, v in attrs.items() if v is not None}}
    out = []
    for (sid, kind, status, ds, key, reason, _prob, features, candidates, prio, created, decision, dci, by, at, note,
         applied, apply_error, cls, attrs, lookup, seen, a_user, a_user_name, a_group, a_group_name, a_by, a_at,
         batch) in rows:
        out.append({
            "id": sid, "code": f"EQ-{sid[:6].upper()}", "kind": kind, "status": status, "data_source": ds,
            "role": reg.role_of(ds) if ds in reg.sources else None, "source_key": key,
            "class_label": pres.class_label(cls), "observed_at": seen.isoformat(), "created_at": created.isoformat(),
            "summary": reason.split(";")[0], "rule": None,
            # Benzer kayıt: aynı tür, kaynak, sınıf ve aynı neden (toplu karar için "benzerlerini seç")
            "group_key": f"{kind}|{ds}|{cls}|{reason.split(';')[0].strip()}",
            "assigned": None if not (a_user or a_group) else {
                "user": {"sys_id": a_user, "name": a_user_name or "(adsız)"} if a_user else None,
                "group": {"sys_id": a_group, "name": a_group_name or "(adsız)"} if a_group else None,
                "by": a_by, "at": a_at.isoformat() if a_at else None}, "reasons": [p.strip() for p in reason.split(";")[1:] if p.strip()],
            "record": {k: str(v) for k, v in attrs.items()}, "priority": prio,
            "lookup": {"ip": lookup.get("ip_addresses", []), "mac": lookup.get("mac_addresses", [])},
            "features": features,
            "candidates": [{"sys_id": c["sys_id"], "probability": c["probability"], **cands[c["sys_id"]]}
                           for c in candidates if c["sys_id"] in cands],
            "decision": None if decision is None else {"decision": decision, "label": LABELS[decision], "ci_sys_id": dci,
                                                       "by": by, "at": at.isoformat() if at else None, "note": note,
                                                       "applied": applied is not None and apply_error is None,
                                                       "error": apply_error, "batch": str(batch) if batch else None},
        })
    return out


@router.get("/match-queue")
def queue(ctx: Ctx = Depends(context), kind: str | None = Query(None), status: str = Query("open"),
          assigned: str | None = Query(None), limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    where: list[sql.Composable] = [sql.SQL("true")]
    params: list[Any] = []
    me_user, me_groups = _me(ctx)
    if assigned:
        if assigned not in ASSIGNED:
            raise ApiError(400, "gecersiz_atama", "Atama süzgeci tanımsız.", [{"izinli": list(ASSIGNED)}])
        if assigned == "none":
            where.append(sql.SQL("mc.assigned_user IS NULL AND mc.assigned_group IS NULL"))
        else:
            where.append(sql.SQL("(mc.assigned_user = %s OR mc.assigned_group = ANY(%s::bpchar[]))"))
            params += [me_user, me_groups]
    if kind:
        if kind not in KINDS:
            raise ApiError(400, "gecersiz_tur", "Kuyruk türü tanımsız.", [{"izinli": list(KINDS)}])
        where.append(sql.SQL("mc.kind = %s"))
        params.append(kind)
    if status == "decided":
        where.append(sql.SQL("mc.decided_at IS NOT NULL AND mc.status <> 'expired'"))
    elif status in ("open", "accepted", "rejected", "created_new", "expired"):
        where.append(sql.SQL("mc.status = %s"))
        params.append(status)
    else:
        raise ApiError(400, "gecersiz_durum", "Durum filtresi tanımsız.")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT kind, count(*) FROM ingest.match_candidate WHERE status = 'open' GROUP BY 1")
        counts = dict(cur.fetchall())
        cur.execute("""SELECT count(*) FROM ingest.match_candidate WHERE status = 'open'
                          AND (assigned_user = %s OR assigned_group = ANY(%s::bpchar[]))""", (me_user, me_groups))
        mine = cur.fetchone()[0]  # type: ignore[index]
    return {"items": _items(ctx, sql.SQL(" AND ").join(where), params, limit), "open_counts": counts,
            "assigned_to_me": mine, "me": {"user": me_user is not None},
            "can_decide": ctx.grant("match_queue", "review_match").allowed,
            "can_except": ctx.grant("rules", "rules_admin").allowed, "bulk_limit": BULK_LIMIT}


def _me(ctx: Ctx) -> tuple[str | None, list[str]]:
    """Oturumdaki kişinin ``ref.sys_user`` kaydı ve grupları ("bana atananlar"). Eşlenemezse boş."""
    user = ctx.sys_user()
    if not user:
        return None, []
    groups = [r[0] for r in ctx.conn.execute('SELECT "group" FROM ref.sys_user_grmember WHERE "user" = %s',
                                             (user["sys_id"],)).fetchall()]
    return user["sys_id"], groups


@router.get("/match-queue/{item_id}")
def queue_item(item_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    items = _items(ctx, sql.SQL("mc.sys_id = %s"), [item_id], 1)
    if not items:
        raise ApiError(404, "bulunamadi", "Kuyruk kaydı bulunamadı.")
    return items[0]


@router.post("/match-queue/{item_id}/decision", dependencies=[Depends(require_csrf)])
def decide(item_id: str, body: Decision, ctx: Ctx = Depends(context)) -> JSONResponse:
    ctx.require("match_queue", "review_match")
    p = ctx.principal
    digest = request_hash(item_id, body.model_dump(exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        cur.execute("""SELECT mc.status, mc.candidate_ci, mc.candidates, sr.class_hint, mc.data_source, mc.source_key,
                              mc.kind
                         FROM ingest.match_candidate mc JOIN ingest.source_record sr USING (data_source, source_key)
                        WHERE mc.sys_id = %s FOR UPDATE OF mc""", (item_id,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Kuyruk kaydı bulunamadı.")
        status, candidate_ci, candidates, class_hint, data_source, source_key, kind = row
        if status != "open":
            raise ApiError(409, "karar_verilmis", "Bu kayıt için karar zaten verilmiş.", [{"status": status}])
        if body.decision == "new_ci" and kind in ("unmatched_shadow", "unmatched_retiring"):
            # ADR-0009: gölgedeki ya da devredilen kaynak yeni CI açamaz; insan kararı da açamaz (Q1)
            raise ApiError(422, "yeni_ci_acamaz", "Bu kaynak gölgede ya da devrediliyor; yeni CI açamaz. Kaydı var olan "
                                                  "bir CI'a bağlayın ya da kaynakta düzeltilecek olarak işaretleyin.")
        target = None
        if body.decision == "merge":
            target = body.ci_sys_id or candidate_ci
            if not target:
                raise ApiError(422, "hedef_gerekli", "Birleştirme için hedef CI seçin.")
            cur.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (target,))
            trow = cur.fetchone()
            if trow is None:
                raise ApiError(422, "hedef_yok", "Hedef CI bulunamadı.")
            if target in no_merge_targets(cur, data_source, source_key):
                raise ApiError(422, "birlestirme_yasagi", "Bu kayıt için bu CI'a birleştirme yasağı istisnası var. "
                                                          "Başka bir CI seçin veya yeni CI açın.")
            h = ctx.state.metadata.hierarchy
            if class_hint in h and trow[0] in h and not h.compatible(class_hint, trow[0]):
                raise ApiError(422, "sinif_uyumsuz", "Kaynak kaydının sınıfı hedef CI ile uyumsuz.",
                               [{"kayit": class_hint, "hedef": trow[0]}])
            if blockers := strong_conflicts(cur, data_source, source_key, target):
                raise ApiError(422, blockers[0].code, " ".join(b.message for b in blockers), [b.as_json() for b in blockers])
        new_status = STATUS_FOR[body.decision]
        cur.execute(
            """UPDATE ingest.match_candidate SET status = %s, decision = %s, decision_ci = %s, decided_by = %s,
                      decided_at = now(), decision_note = %s
                WHERE sys_id = %s""",
            (new_status, body.decision, target, p.audit_id, body.note, item_id))
        cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                    "VALUES ('match_candidate', %s, 'evren.match.decided.v1', %s)",
                    (item_id, Jsonb({"id": item_id, "decision": body.decision, "ci_sys_id": target,
                                     "by": p.audit_id, "known_candidates": [c["sys_id"] for c in candidates]})))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'match_decision', %s, 'allow', %s)",
                    (p.audit_id, f"match_candidate:{item_id}", Jsonb({"decision": body.decision, "ci_sys_id": target})))
        response = {"id": item_id, "status": new_status, "decision": body.decision, "label": LABELS[body.decision],
                    "ci_sys_id": target, "replayed": False,
                    "message": "Karar kaydedildi; uzlaştırıcı uyguladığında kimlik bağı ve CI güncellenir."}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/match-queue/{item_id}/decision", digest, 200,
                 response)
    return JSONResponse(response)


# ------------------------------------------------------------------------------------------------ toplu karar (F1-29)
def _plan(ctx: Ctx, cur: Any, ids: list[str], decision: str, *, lock: bool) -> list[dict[str, Any]]:
    """Kayıt başına ne olacağı: ``{id, code, name, ok, target, reason}``. ``lock``: satırlar FOR UPDATE ile kilitlenir
    (uygulama). Tek kararın kurallarına ek olarak birleştirmede zayıf ve birbirine yakın adaylar atlanır."""
    cur.execute(sql.SQL("""SELECT mc.sys_id, mc.kind, mc.status, mc.candidates, sr.class_hint, mc.data_source,
                                  mc.source_key, sr.attributes->>'name'
                             FROM ingest.match_candidate mc JOIN ingest.source_record sr USING (data_source, source_key)
                            WHERE mc.sys_id = ANY(%s::bpchar[]) ORDER BY mc.priority, mc.created_at, mc.sys_id {}""").format(
        sql.SQL("FOR UPDATE OF mc") if lock else sql.SQL("")), (ids,))
    rows = cur.fetchall()
    found = {r[0] for r in rows}
    h = ctx.state.metadata.hierarchy
    targets = sorted({(r[3] or [{}])[0].get("sys_id") for r in rows if r[3]} - {None})
    tclass: dict[str, str] = {}
    tname: dict[str, str] = {}
    if targets:
        cur.execute("SELECT sys_id, sys_class_name, name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])", (targets,))
        for sid, cls, name in cur.fetchall():
            tclass[sid], tname[sid] = cls, name or "(adsız)"
    out: list[dict[str, Any]] = []
    for sid, kind, status, candidates, class_hint, ds, key, name in rows:
        item: dict[str, Any] = {"id": sid, "code": f"EQ-{sid[:6].upper()}", "name": name or key, "ok": False,
                                "target": None, "reason": None}
        cands = sorted(candidates or [], key=lambda c: -float(c.get("probability") or 0))
        if status != "open":
            item["reason"] = "Karar zaten verilmiş."
        elif decision in ("new_ci", "defer") and kind != "review":
            item["reason"] = "Bu karar yalnızca inceleme kayıtlarında verilir."
        elif decision == "fix_at_source" and kind == "review":
            item["reason"] = "İnceleme kaydı kaynakta düzeltilmez; birleştirin, yeni CI açın veya erteleyin."
        elif decision == "merge":
            best = cands[0] if cands else None
            p1 = float(best.get("probability") or 0) if best else 0.0
            p2 = float(cands[1].get("probability") or 0) if len(cands) > 1 else 0.0
            target = best.get("sys_id") if best else None
            if kind != "review":
                item["reason"] = "Kimliği yetersiz veya eşleşmeyen kayıt tek tek bağlanır."
            elif not target or target not in tclass:
                item["reason"] = "Aday CI yok."
            elif p1 < BULK_MIN_PROBABILITY:
                item["reason"] = f"En iyi aday zayıf (%{round(p1 * 100)}); tek tek karar verin."
            elif len(cands) > 1 and p1 - p2 < BULK_MIN_MARGIN:
                item["reason"] = "Adaylar birbirine çok yakın; hangisiyle birleşeceğine tek tek karar verin."
            elif target in no_merge_targets(cur, ds, key):
                item["reason"] = "Bu CI ile birleştirme yasağı istisnası var."
            elif class_hint in h and tclass[target] in h and not h.compatible(class_hint, tclass[target]):
                item["reason"] = "Kaynak kaydının sınıfı aday CI ile uyumsuz."
            elif blockers := strong_conflicts(cur, ds, key, target):
                item["reason"] = blockers[0].message
            else:
                item.update(ok=True, target={"sys_id": target, "name": tname[target], "probability": round(p1, 3)})
        else:
            item["ok"] = True
        out.append(item)
    out += [{"id": i, "code": f"EQ-{i[:6].upper()}", "name": None, "ok": False, "target": None,
             "reason": "Kuyruk kaydı bulunamadı."} for i in ids if i not in found]
    return out


@router.post("/match-queue/bulk-preview", dependencies=[Depends(require_csrf)])
def bulk_preview(body: BulkPreview, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Toplu kararın önizlemesi: yazmaz. Kayıt başına uygulanacak mı, hedef CI, atlanıyorsa nedeni."""
    ctx.require("match_queue", "review_match")
    with ctx.conn.cursor() as cur:
        plan = _plan(ctx, cur, _ids(body.ids), body.decision, lock=False)
    ok = sum(1 for p in plan if p["ok"])
    return {"decision": body.decision, "label": LABELS[body.decision], "items": plan, "ok_count": ok,
            "skipped_count": len(plan) - ok}


@router.post("/match-queue/bulk-decision", dependencies=[Depends(require_csrf)])
def bulk_decide(body: BulkDecision, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Toplu karar: önizlemenin denetimi kilitli satırlarda yeniden yapılır; uygun kayıtlara karar yazılır, atlananlar
    nedeniyle döner. Hiçbir kayıt uygun değilse 422 (boş toplu karar kaydedilmez)."""
    ctx.require("match_queue", "review_match")
    p = ctx.principal
    ids = _ids(body.ids)
    digest = request_hash("match-bulk", body.model_dump(exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        plan = _plan(ctx, cur, ids, body.decision, lock=True)
        apply = [x for x in plan if x["ok"]]
        if not apply:
            raise ApiError(422, "uygun_kayit_yok", "Seçilen kayıtların hiçbirine bu karar uygulanamaz.",
                           [{"kayit": x["code"], "neden": x["reason"]} for x in plan[:20]])
        batch = uuid.uuid4()
        status = STATUS_FOR[body.decision]
        note = body.note.strip()
        for x in apply:
            target = x["target"]["sys_id"] if x["target"] else None
            cur.execute("""UPDATE ingest.match_candidate SET status = %s, decision = %s, decision_ci = %s, decided_by = %s,
                                  decided_at = now(), decision_note = %s, decision_batch = %s
                            WHERE sys_id = %s""", (status, body.decision, target, p.audit_id, note, batch, x["id"]))
            cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                        "VALUES ('match_candidate', %s, 'evren.match.decided.v1', %s)",
                        (x["id"], Jsonb({"id": x["id"], "decision": body.decision, "ci_sys_id": target, "by": p.audit_id,
                                         "batch": str(batch)})))
            cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                        "VALUES (%s, 'match_decision', %s, 'allow', %s)",
                        (p.audit_id, f"match_candidate:{x['id']}",
                         Jsonb({"decision": body.decision, "ci_sys_id": target, "batch": str(batch)})))
        skipped = [{"id": x["id"], "code": x["code"], "reason": x["reason"]} for x in plan if not x["ok"]]
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'match_bulk_decision', %s, 'allow', %s)",
                    (p.audit_id, f"match_batch:{batch}",
                     Jsonb({"decision": body.decision, "applied": len(apply), "skipped": len(skipped)})))
        response = {"batch": str(batch), "decision": body.decision, "label": LABELS[body.decision],
                    "applied": len(apply), "skipped": skipped, "replayed": False,
                    "message": f"{len(apply)} kayıt için karar kaydedildi"
                               + (f", {len(skipped)} kayıt atlandı" if skipped else "")
                               + "; uzlaştırıcı uyguladığında kimlik bağları ve CI'lar güncellenir."}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/match-queue/bulk-decision", digest, 200, response)
    return JSONResponse(response)


@router.post("/match-queue/assign", dependencies=[Depends(require_csrf)])
def assign(body: Assign, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Kuyruk kaydını kişiye ve/veya gruba atar (``me``: kendine); ikisi de boşsa atama kaldırılır. Yalnızca açık
    kayıtlar. Atanan kişi ve grup etkin olmalı."""
    ctx.require("match_queue", "review_match")
    p = ctx.principal
    ids = _ids(body.ids)
    user = body.user
    if body.me:
        me = ctx.sys_user()
        if me is None:
            raise ApiError(422, "kisi_eslenemedi", "Oturumunuz bir kişi kaydıyla eşlenemedi; kendinize atayamazsınız.")
        if user and user != me["sys_id"]:
            raise ApiError(422, "gecersiz_atama", "Kendinize atarken başka kişi seçilemez.")
        user = me["sys_id"]
    digest = request_hash("match-assign", body.model_dump(exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        names: dict[str, str | None] = {"user": None, "group": None}
        if user:
            row = cur.execute("SELECT coalesce(name, user_name) FROM ref.sys_user WHERE sys_id = %s AND active",
                              (user,)).fetchone()
            if row is None:
                raise ApiError(422, "kisi_yok", "Kişi bulunamadı veya etkin değil.")
            names["user"] = row[0]
        if body.group:
            row = cur.execute("SELECT name FROM ref.sys_user_group WHERE sys_id = %s AND active", (body.group,)).fetchone()
            if row is None:
                raise ApiError(422, "grup_yok", "Grup bulunamadı veya etkin değil.")
            names["group"] = row[0]
        cur.execute("""UPDATE ingest.match_candidate SET assigned_user = %s, assigned_group = %s,
                              assigned_by = %s, assigned_at = CASE WHEN %s::text IS NULL AND %s::text IS NULL
                                                                   THEN NULL ELSE now() END
                        WHERE sys_id = ANY(%s::bpchar[]) AND status = 'open' RETURNING sys_id""",
                    (user, body.group, p.audit_id if (user or body.group) else None, user, body.group, ids))
        done = [r[0] for r in cur.fetchall()]
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'match_assign', %s, 'allow', %s)",
                    (p.audit_id, "match_queue", Jsonb({"items": done, "user": user, "group": body.group})))
        who = " · ".join(n for n in (names["user"], names["group"]) if n) or None
        response = {"assigned": len(done), "skipped": len(ids) - len(done), "user": names["user"],
                    "group": names["group"], "replayed": False,
                    "message": (f"{len(done)} kayıt {who} için atandı" if who else f"{len(done)} kaydın ataması kaldırıldı")
                               + (f"; {len(ids) - len(done)} kayıt kapalı veya yok, atlandı." if len(done) < len(ids)
                                  else ".")}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/match-queue/assign", digest, 200, response)
    return JSONResponse(response)
