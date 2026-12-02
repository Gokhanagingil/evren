"""Uygulama sahibinin dönemsel gözden geçirmesi (C1.6, F1-37, ADR-0087).

Kontrol listesi olan kampanyanın görevi bu uçlarla teyit edilir:

* ``GET /api/v1/tasks/{id}/review``: gözden geçirme ekranı — görev, kampanyanın yönergesi ve maddeleri, beyan metni,
  görev açıldıktan sonra istenen değişiklikler (alan ve ilişki), yapılmışsa kanıt. Görevin sorumlusu, Konfigürasyon
  yöneticisi ve Denetçi görür; teyidi yalnız sorumlu (kişi ya da grubun üyesi) verir — beyan kişiseldir.
* ``POST /api/v1/tasks/{id}/review``: bütün maddeler işaretli ve beyan onaylı olmalı. Kanıt (``gov.task_review``):
  kişi, an, maddeler, beyan, teyit anındaki kaydın anlık görüntüsü (görülebilen alanlar ve ilişkiler) ve SHA-256
  özeti, gözden geçirme süresince istenen değişiklikler. Görev aynı işlemde kapanır (değişiklik varsa "düzeltildi").
  Kişi CI'ın sahibiyse ve sahiplik onayı kapsamındaysa onay isteği de yazılır (uzlaştırıcı uygular; ADR-0027).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from evren_core.app_review import answers, outcome, snapshot, statement
from evren_core.governance import OUTCOMES
from evren_core.metadata import CORE_COLUMNS

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from .attestation import BLOCKERS, _blocker_code
from .tasks import _load, review_checklist

router = APIRouter(prefix="/api/v1", tags=["gözden geçirme"])

_KEY = r"^[A-Za-z0-9._:-]{8,128}$"
MAX_CHANGES = 200


def _ci_doc(ctx: Ctx, ci: str) -> dict[str, Any]:
    row = ctx.conn.execute("SELECT to_jsonb(c) FROM cmdb.cmdb_ci c WHERE c.sys_id = %s", (ci,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Görevin CI'ı bulunamadı.")
    return row[0]


def _visible_fields(ctx: Ctx, doc: dict[str, Any]) -> dict[str, Any]:
    """Kişinin görebildiği sözlük alanları (anlık görüntüye girer; hassas alan görülmüyorsa girmez)."""
    md = ctx.state.metadata
    cls = doc["sys_class_name"]
    grant = ctx.grant(cls, "read")
    out: dict[str, Any] = {}
    for name, spec in md.fields_of(cls).items():
        value = doc.get(name) if name in CORE_COLUMNS else (doc.get("class_attributes") or {}).get(name)
        if value not in (None, "") and grant.can_see(spec.get("sensitivity", "internal")):
            out[name] = value
    return out


def _relations(ctx: Ctx, ci: str) -> list[dict[str, Any]]:
    rows = ctx.conn.execute(
        """SELECT t.name, CASE WHEN r.parent = %s THEN 'parent' ELSE 'child' END,
                  o.sys_id, o.name, o.sys_class_name
             FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
             JOIN cmdb.cmdb_ci o ON o.sys_id = CASE WHEN r.parent = %s THEN r.child ELSE r.parent END
            WHERE r.parent = %s OR r.child = %s ORDER BY t.name, lower(o.name)""", (ci, ci, ci, ci)).fetchall()
    shown = ctx.readable_cis([r[2] for r in rows])
    return [{"type": t, "direction": d, "target": o, "target_name": n if o in shown else None,
             "target_class": c if o in shown else None} for t, d, o, n, c in rows]


def _changes(ctx: Ctx, ci: str, since: datetime) -> list[dict[str, Any]]:
    """Görev açıldıktan sonra bu CI için istenen elle değişiklikler (alan düzenlemesi, ilişki ekleme/kaldırma)."""
    edits = ctx.conn.execute(
        """SELECT requested_at, requested_by, status, attributes, note FROM ingest.manual_edit
            WHERE ci_sys_id = %s AND requested_at >= %s ORDER BY requested_at LIMIT %s""", (ci, since, MAX_CHANGES)).fetchall()
    rels = ctx.conn.execute(
        """SELECT m.requested_at, m.requested_by, m.status, m.action, m.type, m.direction, m.target_sys_id, o.name
             FROM ingest.manual_relation m JOIN cmdb.cmdb_ci o ON o.sys_id = m.target_sys_id
            WHERE m.ci_sys_id = %s AND m.requested_at >= %s ORDER BY m.requested_at LIMIT %s""",
        (ci, since, MAX_CHANGES)).fetchall()
    shown = ctx.readable_cis([r[6] for r in rels])
    labels = {k: str(v.get("label_tr") or k) for k, v in ctx.state.metadata.fields_of(
        _ci_doc(ctx, ci)["sys_class_name"]).items()}
    out = [{"kind": "edit", "at": at.isoformat(), "by": by, "status": st, "fields": sorted(attrs),
            "labels": [labels.get(f, f) for f in sorted(attrs)], "note": note} for at, by, st, attrs, note in edits]
    out += [{"kind": "relation", "at": at.isoformat(), "by": by, "status": st, "action": act, "type": typ,
             "direction": d, "target": tgt, "target_name": name if tgt in shown else None}
            for at, by, st, act, typ, d, tgt, name in rels]
    return sorted(out, key=lambda c: c["at"])


def _review_row(ctx: Ctx, task: str) -> dict[str, Any] | None:
    row = ctx.conn.execute(
        """SELECT r.sys_id, r.reviewer, u.name, r.reviewed_at, r.outcome, r.checklist, r.statement, r.snapshot_sha256,
                  r.changes, r.note, r.attestation
             FROM gov.task_review r LEFT JOIN ref.sys_user u ON u.sys_id = r.reviewer_user WHERE r.task = %s""",
        (task,)).fetchone()
    if row is None:
        return None
    keys = ("sys_id", "reviewer", "reviewer_name", "reviewed_at", "outcome", "checklist", "statement",
            "snapshot_sha256", "changes", "note", "attestation")
    out = dict(zip(keys, row, strict=True))
    out["reviewed_at"] = out["reviewed_at"].isoformat()
    out["outcome_tr"] = OUTCOMES.get(out["outcome"], out["outcome"])
    return out


def _context(ctx: Ctx, sys_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[str]]:
    item, who = _load(ctx, sys_id)
    with ctx.conn.cursor() as cur:
        items = review_checklist(cur, item["source"], item.get("source_ref"))
    if not items:
        raise ApiError(404, "gozden_gecirme_yok", "Bu görev kontrol listeli bir gözden geçirme değil.")
    if not item.get("ci"):
        raise ApiError(404, "bulunamadi", "Görevin CI'ı yok.")
    return item, who, _ci_doc(ctx, item["ci"]["sys_id"]), items


def _task_created(ctx: Ctx, sys_id: str) -> datetime:
    return ctx.conn.execute("SELECT created_at FROM gov.task WHERE sys_id = %s", (sys_id,)).fetchone()[0]


@router.get("/tasks/{sys_id}/review")
def get_review(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    item, who, doc, items = _context(ctx, sys_id)
    camp = ctx.conn.execute("SELECT sys_id, name, title, instructions FROM gov.campaign WHERE sys_id = %s",
                            (item["source_ref"],)).fetchone()
    ci_name = doc.get("name") or "(adsız)"
    done = _review_row(ctx, sys_id)
    open_ = item["state"] == "open"
    blocker = None
    if not open_ and not done:
        blocker = "Görev gözden geçirme olmadan kapatıldı."
    elif open_ and not who["mine"]:
        blocker = "Teyidi yalnız görevin sorumlusu verir; gözden geçirme kişisel bir beyandır."
    return {
        "task": {"sys_id": sys_id, "number": item["number"], "title": item["title"], "state": item["state"],
                 "due_at": item["due_at"], "outcome": item.get("outcome"), "created_at": _task_created(ctx, sys_id).isoformat()},
        "campaign": {"sys_id": camp[0], "name": camp[1], "title": camp[2], "instructions": camp[3]} if camp else None,
        "ci": {"sys_id": doc["sys_id"], "name": ci_name, "class": doc["sys_class_name"],
               "class_label": ctx.state.presenter.class_label(doc["sys_class_name"])},
        "checklist": items, "statement": statement(ci_name),
        "changes": _changes(ctx, doc["sys_id"], _task_created(ctx, sys_id)),
        "review": done, "can_review": open_ and who["mine"], "blocker": blocker,
    }


class ReviewIn(BaseModel):
    checked: list[int] = Field(default_factory=list, max_length=15)
    acknowledged: bool = False
    note: str = Field(default="", max_length=2000)
    idempotency_key: str = Field(pattern=_KEY)


@router.post("/tasks/{sys_id}/review", dependencies=[Depends(require_csrf)], status_code=201)
def submit_review(sys_id: str, body: ReviewIn, ctx: Ctx = Depends(context)) -> JSONResponse:
    item, who, doc, items = _context(ctx, sys_id)
    if item["state"] != "open":
        raise ApiError(409, "kapali", "Görev zaten kapalı.")
    if not who["mine"]:
        raise ApiError(403, "kisisel_beyan", "Teyidi yalnız görevin sorumlusu verir; gözden geçirme kişisel bir beyandır.")
    rows, missing = answers(items, body.checked)
    if missing:
        raise ApiError(422, "eksik_madde", "Bütün maddeleri işaretleyin: " + ", ".join(f"{m}." for m in missing) + " madde.",
                       [{"madde": m} for m in missing])
    if not body.acknowledged:
        raise ApiError(422, "beyan_gerekli", "Teyit beyanını onaylayın.")
    p = ctx.principal
    user = who["user"]
    ci = doc["sys_id"]
    ci_name = doc.get("name") or "(adsız)"
    text = statement(ci_name)
    note = body.note.strip() or None
    digest = request_hash("task_review", sys_id, sorted(body.checked), note)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        if cur.execute("SELECT 1 FROM gov.task WHERE sys_id = %s AND state = 'open' FOR UPDATE", (sys_id,)).fetchone() is None:
            raise ApiError(409, "kapali", "Görev zaten kapalı.")
        changes = _changes(ctx, ci, _task_created(ctx, sys_id))
        result = outcome(changes)
        snap, sha = snapshot(doc, _visible_fields(ctx, doc), _relations(ctx, ci))
        # Sahiplik onayı (ADR-0027): kişi CI'ın sahibiyse ve kapsamdaysa teyit onayı da yeniler
        attestation = None
        md = ctx.policy_md
        attrs = {**doc, "attested_date": datetime.fromisoformat(doc["attested_date"]) if doc.get("attested_date") else None}
        pending = cur.execute("SELECT 1 FROM ingest.attestation_request WHERE ci_sys_id = %s AND status = 'pending'",
                              (ci,)).fetchone() is not None
        st = md.attestation_policy.state(doc["sys_class_name"], attrs, md.hierarchy, datetime.now(UTC))
        code = _blocker_code(ctx, doc["sys_class_name"], st, pending)
        if code is None and user:
            attestation = cur.execute(
                """INSERT INTO ingest.attestation_request (ci_sys_id, decision, note, attester_user, requested_by)
                   VALUES (%s, 'attested', %s, %s, %s) RETURNING sys_id""",
                (ci, f"Gözden geçirme ({item['number']})", user["sys_id"], p.audit_id)).fetchone()[0]
        rid = cur.execute(
            """INSERT INTO gov.task_review (task, campaign, ci_sys_id, reviewer, reviewer_user, outcome, checklist,
                                            statement, snapshot, snapshot_sha256, changes, note, attestation)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING sys_id, reviewed_at""",
            (sys_id, item["source_ref"], ci, p.audit_id, user["sys_id"] if user else None, result, Jsonb(rows), text,
             Jsonb(snap), sha, Jsonb(changes), note, attestation)).fetchone()
        cur.execute("""UPDATE gov.task SET state = 'done', outcome = %s, outcome_note = %s, closed_by = %s,
                              closed_at = now() WHERE sys_id = %s AND state = 'open'""",
                    (result, note or f"Gözden geçirildi: {len(rows)}/{len(rows)} madde", p.audit_id, sys_id))
        cur.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, 'completed', %s)",
                    (sys_id, p.audit_id, Jsonb({"outcome": result, "review": rid[0], "snapshot_sha256": sha,
                                                "changes": len(changes)})))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'task_review', %s, 'allow', %s)",
                    (p.audit_id, f"task:{sys_id}", Jsonb({"ci": ci, "outcome": result, "review": rid[0],
                                                           "snapshot_sha256": sha, "attestation": attestation})))
        cur.execute("SELECT pg_notify('evren_task', %s)", (sys_id,))
        extra = (" Sahiplik onayınız da yenilendi." if attestation
                 else f" Sahiplik onayı yenilenmedi: {BLOCKERS[code].rstrip('.').lower()}." if code and code != "out_of_scope"
                 else "")
        response = {"sys_id": rid[0], "task": sys_id, "outcome": result, "snapshot_sha256": sha,
                    "reviewed_at": rid[1].isoformat(), "attestation": attestation,
                    "message": f"{item['number']} teyit edildi ({OUTCOMES[result].lower()}); kanıt saklandı.{extra}"}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/tasks/{sys_id}/review", digest, 201, response)
    return JSONResponse(response, status_code=201)
