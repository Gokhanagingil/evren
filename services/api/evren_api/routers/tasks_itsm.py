"""Süreç kayıtları (E1.1, F4-02, ADR-0077): ServiceNow task deseninde olay, problem, değişiklik ve talep kayıtları.

* ``GET /api/v1/records``: liste (sınıf, açık/hepsi, arama); sınıf başına açık kayıt sayısı.
* ``GET /api/v1/records/{number}``: ayrıntı — modeldeki bütün alanlar (seçim ve başvurular adıyla), günlük (iş notları,
  yorumlar), etkilenen CI'lar, üst ve alt kayıtlar.
* ``POST /api/v1/records``: kayıt açar. Alanlar ``metadata/task_model.yaml``'dan çözülür ve denetlenir (bilinmeyen,
  salt okunur ve günlük alanı reddedilir); numara önekle verilir, öncelik etki × aciliyetten hesaplanır, durum sınıfın ilk
  durumudur. Başvurulan grup, kişi, CI ve kayıt var olmalı; CI'da okuma yetkisi gerekir.
* ``POST /api/v1/records/{number}/journal``: iş notu ya da yorum ekler (yalnız eklenir; değiştirilemez, silinemez).

Yetki: ``task`` kaynağı (Süreç uzmanı okur ve yazar, Denetçi okur). CMDB okuyucusu süreç kayıtlarını görmez (kişisel
veri). Kayıt silinmez; durum güncelleme, form ve onay E1.2'de. Kayıt numarası ServiceNow'daki ``/records`` yerine
``number`` ile adreslenir (INC0010001).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.task_model import TaskModel, TaskModelError

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["surec-kayitlari"])

HIDDEN = "Görülemeyen CI"
JOURNAL_TR = {"work_notes": "İş notu", "comments": "Yorum"}
_COLUMNS = ("short_description", "description", "state", "impact", "urgency", "priority", "assignment_group",
            "assigned_to", "cmdb_ci", "parent", "contact_type", "due_date", "close_notes")


def _model(ctx: Ctx) -> TaskModel:
    return ctx.state.metadata.tasks


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else v


def _number(number: str) -> str:
    if not 4 <= len(number) <= 20 or not number[:2].isalpha() or not number.isalnum() or number.upper() != number:
        raise ApiError(400, "gecersiz_numara", "Kayıt numarası geçersiz (ör. INC0010001).")
    return number


@router.get("/records")
def list_records(ctx: Ctx = Depends(context), cls: str | None = Query(None, alias="class", pattern=r"^[a-z_]{3,40}$"),
                 view: Literal["active", "all"] = "active", q: str = Query("", max_length=100),
                 limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    ctx.require("task", "read")
    model = _model(ctx)
    names = [c.name for c in model.concrete()]
    if cls is not None and cls not in names:
        raise ApiError(400, "gecersiz_sinif", "Bilinmeyen kayıt türü.")
    text = q.strip()
    like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = ctx.conn.execute(
        """SELECT t.sys_id, t.number, t.sys_class_name, t.short_description, t.state, t.active, t.priority, g.name,
                  u.name, t.cmdb_ci, c.name, t.opened_at, t.sys_updated_on
             FROM itsm.task t
             LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignment_group
             LEFT JOIN ref.sys_user u ON u.sys_id = t.assigned_to
             LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = t.cmdb_ci
            WHERE (%(cls)s::text IS NULL OR t.sys_class_name = %(cls)s) AND (%(all)s OR t.active)
              AND (%(q)s = '' OR t.number ILIKE %(like)s OR t.short_description ILIKE %(like)s)
            ORDER BY t.active DESC, t.priority NULLS LAST, t.opened_at DESC LIMIT %(limit)s""",
        {"cls": cls, "all": view == "all", "q": text, "like": like, "limit": limit}).fetchall()
    readable = ctx.readable_cis([r[9] for r in rows if r[9]])
    items = []
    for sid, num, c, short, state, active, prio, grp, who, ci, ci_name, opened, updated in rows:
        items.append({"sys_id": sid, "number": num, "class": c, "class_label": model.classes[c].label_tr if c in model.classes
                      else c, "short_description": short, "state": state, "state_label": model.choice_label(c, "state", state),
                      "active": active, "priority": prio, "priority_label": model.choice_label(c, "priority", prio),
                      "assignment_group": grp, "assigned_to": who,
                      "cmdb_ci": None if not ci else {"sys_id": ci if ci in readable else None,
                                                      "name": ci_name if ci in readable else HIDDEN},
                      "opened_at": _iso(opened), "updated_at": _iso(updated)})
    counts = dict(ctx.conn.execute("SELECT sys_class_name, count(*) FROM itsm.task WHERE active GROUP BY 1").fetchall())
    return {"items": items, "view": view, "class": cls,
            "classes": [{"name": c.name, "label": c.label_tr, "prefix": c.prefix, "open": counts.get(c.name, 0)}
                        for c in model.concrete()],
            "can_write": ctx.grant("task", "write").allowed}


def _detail(ctx: Ctx, number: str) -> dict[str, Any]:
    model = _model(ctx)
    row = ctx.conn.execute(
        """SELECT sys_id, number, sys_class_name, short_description, description, state, active, impact, urgency, priority,
                  assignment_group, assigned_to, cmdb_ci, parent, contact_type, due_date, opened_by, opened_at, closed_by,
                  closed_at, close_notes, class_attributes, sys_updated_on, sys_updated_by, sys_mod_count
             FROM itsm.task WHERE number = %s""", (number,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt bulunamadı.")
    keys = ("sys_id", "number", "sys_class_name", "short_description", "description", "state", "active", "impact",
            "urgency", "priority", "assignment_group", "assigned_to", "cmdb_ci", "parent", "contact_type", "due_date",
            "opened_by", "opened_at", "closed_by", "closed_at", "close_notes", "class_attributes", "sys_updated_on",
            "sys_updated_by", "sys_mod_count")
    rec = dict(zip(keys, row, strict=True))
    cls = rec["sys_class_name"]
    values = {**{k: rec[k] for k in keys if k not in ("class_attributes",)}, **(rec["class_attributes"] or {})}
    fields = model.fields(cls)
    refs: dict[str, set[str]] = {"sys_user_group": set(), "sys_user": set(), "ci": set(), "task": set()}
    for f in fields.values():
        v = values.get(f.name)
        if f.type == "reference" and v:
            refs["sys_user_group" if f.reference == "sys_user_group" else "sys_user" if f.reference == "sys_user"
                 else "ci" if f.reference in ("cmdb_ci", "cmdb_ci_service") else "task"].add(v)
    cis = ctx.conn.execute("SELECT t.ci_item, c.name, c.sys_class_name FROM itsm.task_ci t JOIN cmdb.cmdb_ci c "
                           "ON c.sys_id = t.ci_item WHERE t.task = %s ORDER BY c.name", (rec["sys_id"],)).fetchall()
    readable = ctx.readable_cis({*refs["ci"], *(r[0] for r in cis)})
    names: dict[str, str] = {}
    if refs["sys_user_group"]:
        names.update(ctx.conn.execute("SELECT sys_id, name FROM ref.sys_user_group WHERE sys_id = ANY(%s::bpchar[])",
                                      (sorted(refs["sys_user_group"]),)).fetchall())
    if refs["sys_user"]:
        names.update(ctx.conn.execute("SELECT sys_id, coalesce(name, user_name) FROM ref.sys_user "
                                      "WHERE sys_id = ANY(%s::bpchar[])", (sorted(refs["sys_user"]),)).fetchall())
    if refs["ci"]:
        names.update((s, n if s in readable else HIDDEN) for s, n in ctx.conn.execute(
            "SELECT sys_id, coalesce(name, '(adsız)') FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
            (sorted(refs["ci"]),)).fetchall())
    if refs["task"]:
        names.update(ctx.conn.execute("SELECT sys_id, number FROM itsm.task WHERE sys_id = ANY(%s::bpchar[])",
                                      (sorted(refs["task"]),)).fetchall())
    shown = []
    for f in fields.values():
        if f.journal:
            continue
        v = values.get(f.name)
        if f.type == "reference":
            display = names.get(v) if v else None
            link = v if v and (f.reference not in ("cmdb_ci", "cmdb_ci_service") or v in readable) else None
        elif f.choice or f.name == "state":
            display, link = model.choice_label(cls, f.name, v) or (None if v is None else str(v)), None
        elif f.type == "boolean":
            display, link = (None if v is None else "Evet" if v else "Hayır"), None
        else:
            display, link = _iso(v), None
        shown.append({"name": f.name, "label": f.label_tr, "value": _iso(v), "display": display, "link": link,
                      "reference": f.reference, "inherited": f.table != cls, "multiline": f.multiline})
    journal = [{"element": e, "label": JOURNAL_TR[e], "value": val, "by": by, "at": _iso(at)}
               for e, val, by, at in ctx.conn.execute(
                   """SELECT element, value, sys_created_by, sys_created_on FROM itsm.sys_journal_field
                       WHERE element_id = %s ORDER BY sys_created_on DESC, sys_id LIMIT 200""",
                   (rec["sys_id"],)).fetchall()]
    children = [{"number": n, "class_label": model.classes[c].label_tr if c in model.classes else c,
                 "short_description": s, "state_label": model.choice_label(c, "state", st)}
                for n, c, s, st in ctx.conn.execute(
                    "SELECT number, sys_class_name, short_description, state FROM itsm.task WHERE parent = %s "
                    "ORDER BY opened_at", (rec["sys_id"],)).fetchall()]
    affected = [{"sys_id": s, "name": n, "class_label": ctx.state.presenter.class_label(c)} for s, n, c in cis
                if s in readable]
    return {"sys_id": rec["sys_id"], "number": rec["number"], "class": cls, "class_label": model.classes[cls].label_tr,
            "short_description": rec["short_description"], "state": rec["state"],
            "state_label": model.choice_label(cls, "state", rec["state"]), "active": rec["active"],
            "priority": rec["priority"], "priority_label": model.choice_label(cls, "priority", rec["priority"]),
            "fields": shown, "journal": journal, "affected_cis": affected,
            "affected_hidden": len(cis) - len(affected), "children": children,
            "updated_at": _iso(rec["sys_updated_on"]), "updated_by": rec["sys_updated_by"],
            "mod_count": rec["sys_mod_count"], "can_write": ctx.grant("task", "write").allowed}


@router.get("/records/{number}")
def record_detail(number: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "read")
    return _detail(ctx, _number(number))


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cls: str = Field(alias="class", pattern=r"^[a-z_]{3,40}$")
    values: dict[str, Any] = Field(default_factory=dict)
    cis: list[str] = Field(default_factory=list, max_length=50)
    work_note: str | None = Field(None, max_length=4000)


def _exists(ctx: Ctx, table: str, ids: set[str]) -> set[str]:
    if not ids:
        return set()
    q = {"sys_user_group": "SELECT sys_id FROM ref.sys_user_group WHERE sys_id = ANY(%s::bpchar[])",
         "sys_user": "SELECT sys_id FROM ref.sys_user WHERE sys_id = ANY(%s::bpchar[])",
         "cmdb_ci": "SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])"}[table]
    return {r[0] for r in ctx.conn.execute(q, (sorted(ids),)).fetchall()}


@router.post("/records", status_code=201, dependencies=[Depends(require_csrf)])
def create_record(body: CreateBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "write")
    model = _model(ctx)
    try:
        vals = model.coerce(body.cls, body.values, creating=True)
    except TaskModelError as exc:
        raise ApiError(422, "gecersiz_kayit", "Kayıt açılamadı: " + "; ".join(exc.errors),
                       [{"hata": e} for e in exc.errors]) from None
    fields = model.fields(body.cls)
    errs: list[str] = []
    cis = list(dict.fromkeys(body.cis))
    if any(len(c) != 32 or any(x not in "0123456789abcdef" for x in c) for c in cis):
        errs.append("cis: sys_id (32 onaltılık karakter) listesi olmalı")
    # Başvurular var olmalı; kayıt başvurusu doğru sınıfta olmalı
    by_table: dict[str, set[str]] = {}
    for name, v in vals.items():
        f = fields[name]
        if f.type == "reference" and v is not None:
            by_table.setdefault(f.reference or "", set()).add(v)
    for table in ("sys_user_group", "sys_user"):
        missing = by_table.get(table, set()) - _exists(ctx, table, by_table.get(table, set()))
        if missing:
            errs.append(f"{table}: bulunamayan kayıt")
    ci_ids = by_table.get("cmdb_ci", set()) | by_table.get("cmdb_ci_service", set()) | set(cis)
    found = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                  (sorted(ci_ids),)).fetchall()) if ci_ids and not errs else {}
    if ci_ids and not errs and set(found) != ci_ids:
        errs.append("cmdb_ci: bulunamayan CI")
    task_refs = {t: by_table[t] for t in ("task", "incident", "problem", "change_request", "sc_request", "sc_req_item")
                 if t in by_table}
    for table, ids in task_refs.items():
        rows = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM itsm.task WHERE sys_id = ANY(%s::bpchar[])",
                                     (sorted(ids),)).fetchall())
        if set(rows) != ids or (table != "task" and any(c != table for c in rows.values())):
            errs.append(f"{table}: bulunamayan ya da başka türde kayıt")
    if errs:
        raise ApiError(422, "gecersiz_kayit", "Kayıt açılamadı: " + "; ".join(errs), [{"hata": e} for e in errs])
    for sid, cls_name in found.items():
        ctx.require_record(cls_name, "read", sid)
    impact = vals.pop("impact", None) or 3
    urgency = vals.pop("urgency", None) or 3
    state = vals.pop("state", None)
    state = model.initial_state(body.cls) if state is None else state
    active = model.is_active(body.cls, state)
    me = ctx.principal.audit_id
    now = datetime.now(UTC)
    columns = {k: vals.pop(k) for k in list(vals) if k in _COLUMNS}
    number = model.number(body.cls, int(ctx.conn.execute("SELECT itsm.next_number(%s)",
                                                         (model.classes[body.cls].prefix,)).fetchone()[0]))
    row = {"sys_class_name": body.cls, "number": number, "state": state, "active": active, "impact": impact,
           "urgency": urgency, "priority": model.priority(impact, urgency), "opened_by": me, "opened_at": now,
           "class_attributes": Jsonb({k: _iso(v) for k, v in vals.items() if v is not None}),
           "sys_created_by": me, "sys_updated_by": me, **{k: v for k, v in columns.items() if v is not None},
           **({} if active else {"closed_at": now, "closed_by": me})}
    cols = ", ".join(row)
    sid = ctx.conn.execute(f"INSERT INTO itsm.task ({cols}) VALUES ({', '.join(['%s'] * len(row))}) "  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                           "RETURNING sys_id", list(row.values())).fetchone()[0]
    for ci in dict.fromkeys([*([columns["cmdb_ci"]] if columns.get("cmdb_ci") else []), *cis]):
        ctx.conn.execute("INSERT INTO itsm.task_ci (task, ci_item, sys_created_by) VALUES (%s, %s, %s)", (sid, ci, me))
    if body.work_note and body.work_note.strip():
        ctx.conn.execute("INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
                         "VALUES (%s, 'work_notes', %s, %s, %s)", (body.cls, sid, body.work_note.strip(), me))
    return _detail(ctx, number)


class JournalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    element: Literal["work_notes", "comments"]
    value: str = Field(min_length=1, max_length=4000)


@router.post("/records/{number}/journal", status_code=201, dependencies=[Depends(require_csrf)])
def add_journal(number: str, body: JournalBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "write")
    row = ctx.conn.execute("SELECT sys_id, sys_class_name FROM itsm.task WHERE number = %s",
                           (_number(number),)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt bulunamadı.")
    text = body.value.strip()
    if not text:
        raise ApiError(422, "bos_not", "Not boş olamaz.")
    me = ctx.principal.audit_id
    ctx.conn.execute("INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
                     "VALUES (%s, %s, %s, %s, %s)", (row[1], body.element, row[0], text, me))
    ctx.conn.execute("UPDATE itsm.task SET sys_updated_on = now(), sys_updated_by = %s WHERE sys_id = %s", (me, row[0]))
    return _detail(ctx, number)
