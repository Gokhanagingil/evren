"""Mükerrer CI giderme (D1.2b, F1-43, ADR-0094): olası mükerrerler, birleştirme önizlemesi, birleştirme ve geri alma.

API golden record'a yazmaz (CLAUDE.md kural 1): istek ``ingest.merge_request``'e yazılır (göç 0094), uzlaştırıcı uygular
ve engelleri uygulama anında yeniden denetler. Önizleme, istek ve uzlaştırıcı aynı kuralları kullanır
(``evren_core.dedup``). ServiceNow deseni: Duplicate CI Remediator — ana CI seçilir, ilişkiler ve kaynak kayıtları ana CI'a
taşınır, mükerrer ``duplicate_of`` ile işaretlenip emekliye ayrılır; Evren'de birleştirme geri alınabilir.
"""
from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.dedup import SIDE_SQL, Blocker, MergeSide, blockers, manual_carry, manual_kept, recommend_main, side_from_row
from evren_core.governance import not_retired_sql

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash

router = APIRouter(prefix="/api/v1", tags=["merge"])

_SYSID = r"^[0-9a-f]{32}$"
_KEY = r"^[A-Za-z0-9._:-]{8,128}$"
#: Mükerrer adayı görünümünün güçlü anahtarları (ingest.duplicate_candidate, göç 0063) ve kuyruktaki çoklu aday
DUP_KEYS = ("serial", "uuid", "fqdn", "mac", "ext")
REASON_TR = {"serial": "Aynı seri numarası", "uuid": "Aynı UUID", "fqdn": "Aynı FQDN", "mac": "Aynı MAC adresi",
             "ext": "Aynı dış kimlik", "review_queue": "Eşleştirme kuyruğunda aynı kaydın iki adayı"}
STATUS_TR = {"pending": "Uygulanmayı bekliyor", "applied": "Uygulandı", "rejected": "Reddedildi"}
ACTION_TR = {"merge": "Birleştirme", "unmerge": "Birleştirmenin geri alınması"}
MIN_NOTE = 10

_PARTNERS_SQL = f"""
SELECT c.sys_id, c.name, c.sys_class_name, array_agg(DISTINCT p.reason ORDER BY p.reason)
  FROM (SELECT o.ci_sys_id AS ci, k.key_type AS reason
          FROM ingest.identity_key k
          JOIN ingest.identity_key o ON o.key_type = k.key_type AND o.family = k.family AND o.value = k.value
                                    AND o.ci_sys_id <> k.ci_sys_id
         WHERE k.ci_sys_id = %(ci)s AND k.key_type = ANY(%(keys)s)
        UNION
        SELECT (e->>'sys_id')::bpchar, 'review_queue'
          FROM ingest.match_candidate m CROSS JOIN LATERAL jsonb_array_elements(m.candidates) e
         WHERE m.status = 'open' AND jsonb_typeof(m.candidates) = 'array' AND jsonb_array_length(m.candidates) >= 2
           AND m.candidates @> jsonb_build_array(jsonb_build_object('sys_id', %(ci)s::text))
           AND e->>'sys_id' <> %(ci)s::text) p
  JOIN cmdb.cmdb_ci c ON c.sys_id = p.ci
 WHERE c.duplicate_of IS NULL AND {not_retired_sql('c')}
 GROUP BY 1, 2, 3 ORDER BY lower(coalesce(c.name, '')), c.sys_id LIMIT 20"""  # noqa: S608  # nosec B608 - sabit koşul


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duplicate_ci: str = Field(pattern=_SYSID)
    note: str = Field(max_length=2000)
    idempotency_key: str = Field(pattern=_KEY)


class UndoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(max_length=2000)
    idempotency_key: str = Field(pattern=_KEY)


def _valid(sys_id: str) -> None:
    if len(sys_id) != 32 or not all(c in "0123456789abcdef" for c in sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")


def _note(note: str) -> str:
    text = note.strip()
    if len(text) < MIN_NOTE:
        raise ApiError(422, "gerekce_kisa", f"Gerekçe en az {MIN_NOTE} karakter olmalı; denetim izine yazılır.")
    return text


# ---------------------------------------------------------------------------------------------- CI ayrıntısı için

def ci_duplicates(ctx: Ctx, sys_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    """CI'ın olası mükerrerleri (mükerrer adayı görünümüyle aynı ölçüt): aynı güçlü anahtarı taşıyan ya da açık
    eşleştirme kaydında birlikte aday olan, emekli olmayan ve birleştirilmemiş CI'lar. Yalnız okunabilenler."""
    if doc.get("duplicate_of"):
        return []
    with ctx.conn.cursor() as cur:
        cur.execute(_PARTNERS_SQL, {"ci": sys_id, "keys": list(DUP_KEYS)})
        rows = cur.fetchall()
    visible = ctx.readable_cis([r[0] for r in rows])
    pres = ctx.state.presenter
    return [{"sys_id": sid, "name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls),
             "reasons": [REASON_TR.get(r, r) for r in reasons]}
            for sid, name, cls, reasons in rows if sid in visible]


def ci_merges(ctx: Ctx, sys_id: str, cls: str, doc: dict[str, Any]) -> dict[str, Any]:
    """CI ayrıntısının mükerrer giderme bölümü: mükerrerse ana CI'ı, olası mükerrerler, birleştirme geçmişi."""
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT r.sys_id, r.action, r.status, r.main_ci, r.duplicate_ci, r.undo_of, r.note, r.requested_by,
                      r.requested_at, r.result_note, r.applied_at,
                      EXISTS (SELECT 1 FROM ingest.merge_request u WHERE u.undo_of = r.sys_id AND u.status = 'applied')
                        AS undone,
                      EXISTS (SELECT 1 FROM ingest.merge_request u WHERE u.undo_of = r.sys_id AND u.status = 'pending')
                        AS undo_pending
                 FROM ingest.merge_request r WHERE r.main_ci = %s OR r.duplicate_ci = %s
                ORDER BY r.requested_at DESC, r.sys_id LIMIT 20""", (sys_id, sys_id))
        rows = cur.fetchall()
        others = {r["duplicate_ci"] if r["main_ci"] == sys_id else r["main_ci"] for r in rows}
        if doc.get("duplicate_of"):
            others.add(doc["duplicate_of"])
        cur.execute("SELECT sys_id, name, sys_class_name, duplicate_of FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                    (sorted(others),))
        info = {r["sys_id"]: r for r in cur.fetchall()}
    visible = ctx.readable_cis(list(info))
    can_merge = ctx.record_grant(cls, "merge", sys_id).allowed

    def label(ci: str) -> str:
        return (info[ci]["name"] or "(adsız)") if ci in visible and ci in info else "(görme yetkiniz olmayan CI)"

    history = []
    for r in rows:
        other = r["duplicate_ci"] if r["main_ci"] == sys_id else r["main_ci"]
        o = info.get(other)
        undoable = (r["action"] == "merge" and r["status"] == "applied" and not r["undone"] and not r["undo_pending"])
        if undoable:  # mükerrer hâlâ bu ana CI'ı gösteriyor ve ana CI başka CI'a birleştirilmemiş
            dup_of = doc.get("duplicate_of") if r["duplicate_ci"] == sys_id else (o or {}).get("duplicate_of")
            main_of = doc.get("duplicate_of") if r["main_ci"] == sys_id else (o or {}).get("duplicate_of")
            undoable = dup_of == r["main_ci"] and not main_of
        history.append({
            "id": r["sys_id"], "action": r["action"], "action_label": ACTION_TR[r["action"]], "status": r["status"],
            "status_label": STATUS_TR[r["status"]], "side": "main" if r["main_ci"] == sys_id else "duplicate",
            "main_ci": r["main_ci"], "duplicate_ci": r["duplicate_ci"], "other": other, "other_name": label(other),
            "other_hidden": other not in visible, "note": r["note"], "requested_by": r["requested_by"],
            "requested_at": r["requested_at"].isoformat(), "result_note": r["result_note"],
            "applied_at": r["applied_at"].isoformat() if r["applied_at"] else None, "undo_of": r["undo_of"],
            "undone": r["undone"], "undo_pending": r["undo_pending"],
            "can_undo": undoable and can_merge and other in visible and o is not None
                        and ctx.record_grant(o["sys_class_name"], "merge", other).allowed})
    dup_of = doc.get("duplicate_of")
    return {
        "duplicate_of": {"sys_id": dup_of, "name": label(dup_of), "hidden": dup_of not in visible} if dup_of else None,
        "candidates": ci_duplicates(ctx, sys_id, doc), "history": history, "can_merge": can_merge,
        "pending": any(h["status"] == "pending" for h in history)}


# ---------------------------------------------------------------------------------------------- önizleme

def _sides(ctx: Ctx, ids: list[str]) -> dict[str, MergeSide]:
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        cur.execute(SIDE_SQL, (ids,))
        return {r["sys_id"]: side_from_row(r) for r in cur.fetchall()}


def _links(ctx: Ctx, ids: list[str]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {i: [] for i in ids}
    rows = ctx.conn.execute(
        """SELECT ci_sys_id, data_source, source_key, method FROM ingest.identity_link
            WHERE ci_sys_id = ANY(%s::bpchar[]) AND active AND data_source <> 'Manual'
            ORDER BY data_source, source_key""", (ids,)).fetchall()
    for ci, ds, key, method in rows:
        out[ci].append({"data_source": ds, "source_key": key, "method": method})
    return out


def _extra_blockers(ctx: Ctx, main: str, dup: str, dup_links: list[dict[str, str]]) -> list[Blocker]:
    """Çekirdek engellerine ek olarak: bekleyen istek ve birleştirme yasağı istisnası (uzlaştırıcı da denetler)."""
    out = []
    if ctx.conn.execute("""SELECT 1 FROM ingest.merge_request WHERE status = 'pending'
                             AND (main_ci = ANY(%s::bpchar[]) OR duplicate_ci = ANY(%s::bpchar[])) LIMIT 1""",
                        ([main, dup], [main, dup])).fetchone():
        out.append(Blocker("bekleyen_istek", "Bu CI'lardan biri için uygulanmayı bekleyen bir birleştirme isteği var; "
                                             "önce o uygulanmalı."))
    if dup_links:
        row = ctx.conn.execute(
            """SELECT data_source, source_key FROM ingest.rule_exception
                WHERE kind = 'no_merge' AND status = 'active' AND valid_until > now() AND ci_sys_id = %s
                  AND (data_source, source_key) IN (SELECT * FROM unnest(%s::text[], %s::text[])) LIMIT 1""",
            (main, [x["data_source"] for x in dup_links], [x["source_key"] for x in dup_links])).fetchone()
        if row:
            out.append(Blocker("birlestirme_yasagi", f"Birleştirme yasağı istisnası var: {row[0]} kaydı ({row[1]}) bu "
                                                     "ana CI'a bağlanamaz. Önce istisnayı kural merkezinden kaldırın."))
    return out


def _side_json(ctx: Ctx, s: MergeSide, links: list[dict[str, str]]) -> dict[str, Any]:
    return {"sys_id": s.sys_id, "name": s.name or "(adsız)", "class": s.sys_class_name,
            "class_label": ctx.state.presenter.class_label(s.sys_class_name),
            "sources": sorted({x["data_source"] for x in links}), "relations": s.relations,
            "in_servicenow": s.in_servicenow, "created": s.created.isoformat() if s.created else None,
            "retired": s.retired}


def _manual_effect(ctx: Ctx, main: MergeSide, dup: MergeSide) -> tuple[list[str], list[str]]:
    """Aktarılacak ve ana CI'da kalacak elle girilmiş alanların adları (değer gösterilmez)."""
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT attributes FROM ingest.source_record WHERE data_source = 'Manual' AND source_key = %s",
                    (dup.sys_id,))
        row = cur.fetchone()
        dup_manual = row[0] if row else {}
        cur.execute("SELECT to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = %s", (main.sys_id,))
        doc = cur.fetchone()[0]  # type: ignore[index]
    main_values = {**{k: v for k, v in doc.items() if k != "class_attributes"}, **(doc.get("class_attributes") or {})}
    fields = {**ctx.state.metadata.fields_of(dup.sys_class_name), **ctx.state.metadata.fields_of(main.sys_class_name)}

    def lab(name: str) -> str:
        return str(fields.get(name, {}).get("label_tr", name))
    return ([lab(k) for k in manual_carry(dup_manual, main_values)], [lab(k) for k in manual_kept(dup_manual, main_values)])


@router.get("/ci/{sys_id}/merge-preview")
def merge_preview(sys_id: str, other: str = Query(pattern=_SYSID), main: str | None = Query(None, pattern=_SYSID),
                  ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """İki CI'ın birleştirilmesinin önizlemesi: önerilen ana CI ve gerekçesi, engeller, taşınacaklar. Yazmaz."""
    _valid(sys_id)
    if other == sys_id:
        raise ApiError(422, "ayni_ci", "Bir CI kendisiyle birleştirilemez.")
    sides = _sides(ctx, [sys_id, other])
    if len(sides) != 2:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    for s in sides.values():
        ctx.require_record(s.sys_class_name, "read", s.sys_id)
    rec, criterion, reason = recommend_main(sides[sys_id], sides[other])
    if main is not None and main not in sides:
        raise ApiError(422, "ana_ci_gecersiz", "Ana CI, birleştirilen iki CI'dan biri olmalı.")
    m = sides[main or rec.sys_id]
    d = sides[other if m.sys_id == sys_id else sys_id]
    links = _links(ctx, [m.sys_id, d.sys_id])
    found = blockers(m, d) + _extra_blockers(ctx, m.sys_id, d.sys_id, links[d.sys_id])
    carried, kept = _manual_effect(ctx, m, d)
    rel = ctx.conn.execute(
        """SELECT count(*) FILTER (WHERE NOT (parent = ANY(%(p)s::bpchar[]) AND child = ANY(%(p)s::bpchar[]))),
                  count(*) FILTER (WHERE parent = ANY(%(p)s::bpchar[]) AND child = ANY(%(p)s::bpchar[]))
             FROM cmdb.cmdb_rel_ci WHERE parent = %(d)s OR child = %(d)s""",
        {"p": [m.sys_id, d.sys_id], "d": d.sys_id}).fetchone()
    deps = ctx.conn.execute("SELECT count(DISTINCT ci_sys_id) FROM ingest.dependent_key WHERE parent_ci_sys_id = %s",
                            (d.sys_id,)).fetchone()[0]  # type: ignore[index]
    # Açık süreç kayıtları (CI alanı ya da etkilenen CI'lar mükerreri gösteren) ana CI'a taşınır; yalnız sayı döner
    records = ctx.conn.execute(
        """SELECT count(*) FROM itsm.task t
            WHERE t.active AND (t.cmdb_ci = %(d)s
                  OR EXISTS (SELECT 1 FROM itsm.task_ci x WHERE x.task = t.sys_id AND x.ci_item = %(d)s))""",
        {"d": d.sys_id}).fetchone()[0]  # type: ignore[index]
    can_merge = all(ctx.record_grant(s.sys_class_name, "merge", s.sys_id).allowed for s in (m, d))
    warnings = []
    if d.in_servicenow:
        warnings.append("Mükerrer ServiceNow'da da kayıtlı: replika onu ServiceNow'da emekliye ayırır. Ona bağlı olay, "
                        "değişiklik ve talep kayıtları ServiceNow'da kalır; gerekirse orada ana CI'a taşınmalıdır.")
    if kept:
        warnings.append("Mükerrerde elle girilmiş ama ana CI'da başka değeri olan alanlarda ana CI'ın değeri kalır: "
                        + ", ".join(kept) + ".")
    return {
        "main": m.sys_id, "duplicate": d.sys_id,
        "sides": [_side_json(ctx, sides[sys_id], links[sys_id]), _side_json(ctx, sides[other], links[other])],
        "recommended": {"sys_id": rec.sys_id, "criterion": criterion, "reason": reason},
        "blockers": [b.as_json() for b in found], "warnings": warnings,
        "moves": {"links": links[d.sys_id], "relations": rel[0], "between": rel[1],  # type: ignore[index]
                  "dependents": deps, "records": records, "carried": carried, "kept": kept},
        "can_merge": can_merge, "allowed": can_merge and not found,
    }


# ---------------------------------------------------------------------------------------------- istekler

def _record(ctx: Ctx, cur: psycopg.Cursor[Any], action: str, main: str, dup: str, undo_of: str | None, note: str,
            path: str, key: str, digest: str, audit_action: str) -> dict[str, Any]:
    p = ctx.principal
    try:
        with ctx.conn.transaction():
            cur.execute("""INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, undo_of, note, requested_by)
                           VALUES (%s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                        (action, main, dup, undo_of, note, p.audit_id))
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "bekleyen_istek", "Bu CI için uygulanmayı bekleyen bir istek var ya da bu birleştirme "
                                              "zaten geri alındı.") from None
    req_id = cur.fetchone()[0]  # type: ignore[index]
    payload = {"id": req_id, "action": action, "main_ci": main, "duplicate_ci": dup, "undo_of": undo_of,
               "by": p.audit_id}
    cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                "VALUES ('cmdb_ci', %s, %s, %s)", (dup, f"evren.ci.{action}.requested.v1", Jsonb(payload)))
    cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                "VALUES (%s, %s, %s, 'allow', %s)", (p.audit_id, audit_action, f"cmdb_ci:{dup}", Jsonb(payload)))
    response = {"id": req_id, "action": action, "status": "pending", "status_label": STATUS_TR["pending"],
                "main_ci": main, "duplicate_ci": dup, "replayed": False,
                "message": ("Birleştirme isteği kaydedildi; uzlaştırıcı uyguladığında mükerrerin kaynak kayıtları, "
                            "ilişkileri ve bağımlıları ana CI'a taşınır, mükerrer emekliye ayrılır.")
                if action == "merge" else
                ("Geri alma isteği kaydedildi; uzlaştırıcı uyguladığında taşınan kayıtlar mükerrere döner ve "
                 "mükerrer yeniden etkin olur.")}
    remember(cur, p.audit_id, key, path, digest, 202, response)
    return response


@router.post("/ci/{sys_id}/merge", dependencies=[Depends(require_csrf)], status_code=202)
def merge_ci(sys_id: str, body: MergeBody, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Mükerrer CI'ı bu CI'a (ana CI) birleştirme isteği (202: uzlaştırıcı uygular)."""
    _valid(sys_id)
    note = _note(body.note)
    if body.duplicate_ci == sys_id:
        raise ApiError(422, "ayni_ci", "Bir CI kendisiyle birleştirilemez.")
    digest = request_hash(sys_id, body.model_dump(exclude={"idempotency_key"}))
    # Yetki denetimleri işlem dışında: ret kaydı işlemle birlikte geri alınmasın.
    rows = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                 ([sys_id, body.duplicate_ci],)).fetchall())
    if sys_id not in rows:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    if body.duplicate_ci not in rows:
        raise ApiError(422, "mukerrer_yok", "Mükerrer CI bulunamadı.")
    for ci in (sys_id, body.duplicate_ci):
        ctx.require_record(rows[ci], "merge", ci)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, ctx.principal.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        sides = _sides(ctx, [sys_id, body.duplicate_ci])
        dup_links = _links(ctx, [body.duplicate_ci])[body.duplicate_ci]
        found = blockers(sides[sys_id], sides[body.duplicate_ci]) + _extra_blockers(ctx, sys_id, body.duplicate_ci,
                                                                                    dup_links)
        if found:
            raise ApiError(409, found[0].code, found[0].message, [b.as_json() for b in found])
        response = _record(ctx, cur, "merge", sys_id, body.duplicate_ci, None, note, f"/api/v1/ci/{sys_id}/merge",
                           body.idempotency_key, digest, "ci_merge")
    return JSONResponse(response, status_code=202)


@router.post("/merges/{merge_id}/undo", dependencies=[Depends(require_csrf)], status_code=202)
def undo_merge(merge_id: str, body: UndoBody, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Uygulanmış birleştirmeyi geri alma isteği (202: uzlaştırıcı taşınanları ``details``'e göre geri taşır)."""
    _valid(merge_id)
    note = _note(body.note)
    digest = request_hash(merge_id, body.model_dump(exclude={"idempotency_key"}))
    row = ctx.conn.execute(
        """SELECT r.action, r.status, r.main_ci, r.duplicate_ci, m.sys_class_name, d.sys_class_name, d.duplicate_of,
                  m.duplicate_of
             FROM ingest.merge_request r
             JOIN cmdb.cmdb_ci m ON m.sys_id = r.main_ci JOIN cmdb.cmdb_ci d ON d.sys_id = r.duplicate_ci
            WHERE r.sys_id = %s""", (merge_id,)).fetchone()
    if row is None or row[0] != "merge":
        raise ApiError(404, "bulunamadi", "Birleştirme isteği bulunamadı.")
    _, status, main, dup, cls_main, cls_dup, dup_of, main_of = row
    for cls, ci in ((cls_main, main), (cls_dup, dup)):
        ctx.require_record(cls, "merge", ci)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, ctx.principal.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        if status != "applied":
            raise ApiError(409, "uygulanmamis", "Yalnız uygulanmış bir birleştirme geri alınabilir.")
        if dup_of != main:
            raise ApiError(409, "birlestirme_degisti", "Mükerrer artık bu ana CI'a birleştirilmiş görünmüyor.")
        if main_of:
            raise ApiError(409, "ana_ci_mukerrer", "Ana CI da sonradan başka bir CI ile birleştirilmiş; önce o "
                                                   "birleştirmeyi geri alın.")
        response = _record(ctx, cur, "unmerge", main, dup, merge_id, note, f"/api/v1/merges/{merge_id}/undo",
                           body.idempotency_key, digest, "ci_unmerge")
    return JSONResponse(response, status_code=202)
