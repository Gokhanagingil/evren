"""Süreç kayıtları (E1.1, F4-02, ADR-0077): ServiceNow task deseninde olay, problem, değişiklik ve talep kayıtları.

* ``GET /api/v1/records``: liste (sınıf, açık/hepsi, arama); sınıf başına açık kayıt sayısı.
* ``GET /api/v1/records/{number}``: ayrıntı — modeldeki bütün alanlar (seçim ve başvurular adıyla), günlük (iş notları,
  yorumlar), etkilenen CI'lar, üst ve alt kayıtlar.
* ``POST /api/v1/records``: kayıt açar. Alanlar ``metadata/task_model.yaml``'dan çözülür ve denetlenir (bilinmeyen,
  salt okunur ve günlük alanı reddedilir); numara önekle verilir, öncelik etki × aciliyetten hesaplanır, durum sınıfın ilk
  durumudur. Başvurulan grup, kişi, CI ve kayıt var olmalı; CI'da okuma yetkisi gerekir.
* ``POST /api/v1/records/{number}/journal``: iş notu ya da yorum ekler (yalnız eklenir; değiştirilemez, silinemez).
* ``GET /api/v1/record-forms/{class}``: sınıfın formu (bölümler, alan tanımları, seçimler, durumlar; E1.2).
* ``PATCH /api/v1/records/{number}``: kaydı günceller ve durumunu değiştirir (E1.2, ADR-0078). Okunan sürüm
  (``mod_count``) gönderilir; arada başkası değiştirdiyse 409. Geçişler, duruma girerken zorunlu alanlar, damgalar ve
  yeniden açma ``metadata/task_model.yaml``'dan; onaylı geçiş elle yapılamaz (E1.3), kapalı kayıt yalnız yeniden açılır.
* İş süresi hedefleri (E1.4, ADR-0080): kayıt açılınca, değişince ve onay kararında koşullar değerlendirilir
  (``itsm_sla.sync``; bağlama, duraklatma, sürdürme, tamamlama, iptal yanıtta ``sla_events``). Ayrıntıda ``slas``
  (okuma anında ilerleme), listede ``sla=breached|warning`` süzgeci ve kayıt başına ``sla_mark``. İş notuna yazılmaz:
  insanların notlarını gölgelemesin.
* ``GET /api/v1/records/{number}/history``: değişiklik geçmişi (E1.5, ADR-0082). Satırları veritabanı tetikleyicileri
  ``itsm.sys_audit``'e yazar (kayıt, onay, iş süresi, etkilenen CI, not); ortak denetim izinin ``itsm`` akışıdır ve
  saatlik mühürlenir. Ayrıntıda ``after_approval``: onaydan sonra onaylananın içeriğinde değişenler.

Yetki: ``task`` kaynağı (Süreç uzmanı okur ve yazar, Denetçi okur). CMDB okuyucusu süreç kayıtlarını görmez (kişisel
veri). Kayıt silinmez. Kayıt numarası ServiceNow'daki ``sys_id`` yerine ``number`` ile adreslenir (INC0010001).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.approval import MIN_REJECT_REASON, Line, actor_block, decide
from evren_core.approval import STATE_TR as APPROVAL_TR
from evren_core.change_risk import LEVEL_TR
from evren_core.task_history import AuditRow, Lookup, after_approval, digest, history
from evren_core.task_model import ApprovalRequired, ClosedRecord, TaskField, TaskModel, TaskModelError

from .. import itsm_approval, itsm_sla
from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["surec-kayitlari"])

HIDDEN = "Görülemeyen CI"
JOURNAL_TR = {"work_notes": "İş notu", "comments": "Yorum"}
_COLUMNS = ("short_description", "description", "state", "impact", "urgency", "priority", "assignment_group",
            "assigned_to", "cmdb_ci", "parent", "contact_type", "due_date", "close_notes")
#: Güncellemede yazılabilen sütunlar (göç 0073 UPDATE yetkisiyle aynı; sınıf alanları class_attributes'ta)
_UPDATE_COLUMNS = (*_COLUMNS, "active", "closed_at", "closed_by")
_TASK_TABLES = ("task", "incident", "problem", "change_request", "sc_request", "sc_req_item")


def _model(ctx: Ctx) -> TaskModel:
    return ctx.state.metadata.tasks


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else v


def _number(number: str) -> str:
    if not 4 <= len(number) <= 20 or not number[:2].isalpha() or not number.isalnum() or number.upper() != number:
        raise ApiError(400, "gecersiz_numara", "Kayıt numarası geçersiz (ör. INC0010001).")
    return number


_LIST_SQL = """SELECT t.sys_id, t.number, t.sys_class_name, t.short_description, t.state, t.active, t.priority, g.name,
                     u.name, t.cmdb_ci, c.name, t.opened_at, t.sys_updated_on
                FROM itsm.task t
                LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignment_group
                LEFT JOIN ref.sys_user u ON u.sys_id = t.assigned_to
                LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = t.cmdb_ci
               WHERE (%(cls)s::text IS NULL OR t.sys_class_name = %(cls)s) AND (%(all)s OR t.active)
                 AND (%(q)s = '' OR t.number ILIKE %(like)s OR t.short_description ILIKE %(like)s)"""
_LIST_ORDER = " ORDER BY t.active DESC, t.priority NULLS LAST, t.opened_at DESC LIMIT %(limit)s"


@router.get("/records")
def list_records(ctx: Ctx = Depends(context), cls: str | None = Query(None, alias="class", pattern=r"^[a-z_]{3,40}$"),
                 view: Literal["active", "all"] = "active", q: str = Query("", max_length=100),
                 sla: Literal["breached", "warning"] | None = None,
                 limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    ctx.require("task", "read")
    model = _model(ctx)
    names = [c.name for c in model.concrete()]
    if cls is not None and cls not in names:
        raise ApiError(400, "gecersiz_sinif", "Bilinmeyen kayıt türü.")
    text = q.strip()
    like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    # İş süresi süzgeci sabit sözlükten (kullanıcı girdisi SQL'e girmez; değerler parametre)
    rows = ctx.conn.execute(
        _LIST_SQL + (f" AND {itsm_sla.FILTER_SQL[sla]}" if sla else "") + _LIST_ORDER,
        {"cls": cls, "all": view == "all", "q": text, "like": like, "limit": limit,
         "warn_pct": ctx.policy_md.sla_policy.warn_pct}).fetchall()
    marks = itsm_sla.list_marks(ctx, [r[0] for r in rows], datetime.now(UTC))
    readable = ctx.readable_cis([r[9] for r in rows if r[9]])
    items = []
    for sid, num, c, short, state, active, prio, grp, who, ci, ci_name, opened, updated in rows:
        items.append({"sys_id": sid, "number": num, "class": c, "class_label": model.classes[c].label_tr if c in model.classes
                      else c, "short_description": short, "state": state, "state_label": model.choice_label(c, "state", state),
                      "active": active, "priority": prio, "priority_label": model.choice_label(c, "priority", prio),
                      "assignment_group": grp, "assigned_to": who,
                      "cmdb_ci": None if not ci else {"sys_id": ci if ci in readable else None,
                                                      "name": ci_name if ci in readable else HIDDEN},
                      "opened_at": _iso(opened), "updated_at": _iso(updated), "sla_mark": marks.get(sid)})
    counts = dict(ctx.conn.execute("SELECT sys_class_name, count(*) FROM itsm.task WHERE active GROUP BY 1").fetchall())
    return {"items": items, "view": view, "class": cls, "sla": sla,
            "classes": [{"name": c.name, "label": c.label_tr, "prefix": c.prefix, "open": counts.get(c.name, 0)}
                        for c in model.concrete()],
            "can_write": ctx.grant("task", "write").allowed}


def _refs() -> dict[str, set[str]]:
    return {"sys_user_group": set(), "sys_user": set(), "ci": set(), "task": set()}


def _add_ref(refs: dict[str, set[str]], f: TaskField | None, v: Any) -> None:
    if f is not None and f.type == "reference" and v:
        refs["sys_user_group" if f.reference == "sys_user_group" else "sys_user" if f.reference == "sys_user"
             else "ci" if f.reference in ("cmdb_ci", "cmdb_ci_service") else "task"].add(v)


def _names(ctx: Ctx, refs: dict[str, set[str]]) -> tuple[dict[str, str], set[str]]:
    """Başvuruların adları ve okunabilen CI'lar (görülemeyen CI'ın adı gizli)."""
    readable = ctx.readable_cis(refs["ci"]) if refs["ci"] else set()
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
    return names, readable


_AUDIT_COLS = ("id", "sys_created_on", "tablename", "documentkey", "fieldname", "oldvalue", "newvalue", '"user"', "reason",
               "record_checkpoint", "value_digest")


def _audit_rows(ctx: Ctx, task_id: str, *, since_approval: str | None = None, limit: int = 5000) -> list[AuditRow]:
    """Kaydın geçmiş satırları (yeniden eskiye en çok ``limit``). ``since_approval`` verilirse (sınıf) yalnız son
    onaydan bu yana olanlar (onay satırı dahil)."""
    q = f"SELECT {', '.join(_AUDIT_COLS)} FROM itsm.sys_audit WHERE task = %s"  # noqa: S608  # nosec B608 - sütun adları sabit listeden
    args: list[Any] = [task_id]
    if since_approval is not None:
        q += (" AND id >= coalesce((SELECT max(id) FROM itsm.sys_audit WHERE task = %s AND tablename = %s "
              "AND fieldname = 'approval' AND newvalue = 'approved'), 9223372036854775807)")
        args += [task_id, since_approval]
    rows = ctx.conn.execute(q + " ORDER BY id DESC LIMIT %s", [*args, limit]).fetchall()
    return [AuditRow(*r) for r in rows]


def _after_approval(ctx: Ctx, model: TaskModel, cls: str, task_id: str, approval: Any) -> list[dict[str, Any]]:
    if approval != "approved" or not model.approval_review(cls):
        return []
    return after_approval(model, cls, _audit_rows(ctx, task_id, since_approval=cls), approval)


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
    refs = _refs()
    for f in fields.values():
        _add_ref(refs, f, values.get(f.name))
    cis = ctx.conn.execute("SELECT t.ci_item, c.name, c.sys_class_name FROM itsm.task_ci t JOIN cmdb.cmdb_ci c "
                           "ON c.sys_id = t.ci_item WHERE t.task = %s ORDER BY c.name", (rec["sys_id"],)).fetchall()
    refs["ci"].update(r[0] for r in cis)
    names, readable = _names(ctx, refs)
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
    can_write = ctx.grant("task", "write").allowed
    approved = values.get("approval") in ("approved", "not_required")
    moves = [{"state": m.state.value, "label": m.state.label_tr, "inactive": m.state.inactive,
              "approval": m.approval and not approved,
              "reopen": m.reopen, "requires": [{"name": f.name, "label": f.label_tr} for f in model.required(cls, m.state.value)]}
             for m in model.moves(cls, rec["state"], values)]
    return {"sys_id": rec["sys_id"], "number": rec["number"], "class": cls, "class_label": model.classes[cls].label_tr,
            "short_description": rec["short_description"], "state": rec["state"],
            "state_label": model.choice_label(cls, "state", rec["state"]), "active": rec["active"],
            "priority": rec["priority"], "priority_label": model.choice_label(cls, "priority", rec["priority"]),
            "fields": shown, "journal": journal, "affected_cis": affected,
            "affected_hidden": len(cis) - len(affected), "children": children,
            "updated_at": _iso(rec["sys_updated_on"]), "updated_by": rec["sys_updated_by"],
            "mod_count": rec["sys_mod_count"], "can_write": can_write,
            "form": [{"title": sec.title, "fields": list(sec.fields)} for sec in model.form(cls)],
            "moves": moves if can_write else [],
            "editable": can_write and bool(rec["active"]),
            "approvals": _approvals(ctx, {"sys_id": rec["sys_id"], "opened_by": rec["opened_by"],
                                          "assigned_to": rec["assigned_to"]}),
            "slas": itsm_sla.view(ctx, rec["sys_id"], datetime.now(UTC)),
            "after_approval": _after_approval(ctx, model, cls, rec["sys_id"], values.get("approval"))}


def _spec(model: TaskModel, cls: str, f: TaskField) -> dict[str, Any]:
    if f.name == "state":
        choices = [{"value": s.value, "label": s.label_tr} for s in model.states(cls)]
    elif f.choice:
        choices = [{"value": v, "label": t} for v, t in model.choice_values(cls, f.name)]
    else:
        choices = None
    return {"name": f.name, "label": f.label_tr, "type": f.type, "mandatory": f.mandatory, "read_only": f.read_only,
            "multiline": f.multiline, "max_length": f.max_length, "reference": f.reference, "choices": choices}


@router.get("/record-forms/{cls}")
def record_form(cls: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Sınıfın formu: bölümler ve alan tanımları (seçimler, başvuru tablosu, zorunlu, salt okunur), durumlar ve kayıt
    açılırken seçilebilen durumlar (ilk durum ve oradan elle geçilebilenler)."""
    ctx.require("task", "read")
    model = _model(ctx)
    if cls not in model.classes or model.classes[cls].abstract:
        raise ApiError(404, "bulunamadi", "Kayıt türü bulunamadı.")
    fields = model.fields(cls)
    initial = model.initial_state(cls)
    return {"class": cls, "label": model.classes[cls].label_tr, "prefix": model.classes[cls].prefix,
            "initial_state": initial,
            "create_states": [initial, *(m.state.value for m in model.moves(cls, initial) if not m.approval and not m.reopen)],
            "states": [{"value": s.value, "label": s.label_tr, "inactive": s.inactive,
                        "requires": [{"name": n, "label": fields[n].label_tr} for n in s.requires if n in fields]}
                       for s in model.states(cls)],
            "sections": [{"title": sec.title, "fields": [_spec(model, cls, fields[n]) for n in sec.fields if n in fields]}
                         for sec in model.form(cls)],
            "can_write": ctx.grant("task", "write").allowed}


@router.get("/records/{number}")
def record_detail(number: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "read")
    return _detail(ctx, _number(number))


@router.get("/records/{number}/history")
def record_history(number: str, ctx: Ctx = Depends(context),
                   limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    """Kaydın değişiklik geçmişi (E1.5, ADR-0082): kim, ne zaman, hangi alan, önce → sonra; seçim ve başvurular adıyla.
    Kapalı kayıtta da okunur. Satırları veritabanı yazar (itsm.sys_audit); geçmiş değiştirilemez ve silinemez."""
    ctx.require("task", "read")
    model = _model(ctx)
    row = ctx.conn.execute("SELECT sys_id, sys_class_name, class_attributes ->> 'approval' FROM itsm.task "
                           "WHERE number = %s", (_number(number),)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt bulunamadı.")
    task_id, cls, approval = row
    total = ctx.conn.execute("SELECT count(*) FROM itsm.sys_audit WHERE task = %s", (task_id,)).fetchone()[0]
    rows = _audit_rows(ctx, task_id, limit=limit * 20)
    fields = model.fields(cls)
    refs = _refs()
    for r in rows:
        if r.table == cls:
            _add_ref(refs, fields.get(r.field), r.old)
            _add_ref(refs, fields.get(r.field), r.new)
        elif r.table == "task_ci":
            refs["ci"].update(v for v in (r.old, r.new) if v)
    names, _readable = _names(ctx, refs)
    approvals = dict(ctx.conn.execute(
        """SELECT a.sys_id, g.name FROM itsm.sysapproval_approver a LEFT JOIN ref.sys_user_group g ON g.sys_id = a."group"
            WHERE a.sysapproval = %s AND g.name IS NOT NULL""", (task_id,)).fetchall())
    slas = dict(ctx.conn.execute("SELECT sys_id, sla_label FROM itsm.task_sla WHERE task = %s", (task_id,)).fetchall())
    journal = {sid: digest(v) for sid, v in ctx.conn.execute(
        "SELECT sys_id, value FROM itsm.sys_journal_field WHERE element_id = %s", (task_id,)).fetchall()}
    changes = history(model, cls, rows, Lookup(names, approvals, slas, journal))
    return {"number": number, "class": cls, "changes": changes[:limit], "rows": total,
            "truncated": len(rows) < total or len(changes) > limit,
            "after_approval": after_approval(model, cls, rows, approval) if len(rows) == total
            else _after_approval(ctx, model, cls, task_id, approval)}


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


def _invalid(what: str, errs: list[str]) -> ApiError:
    return ApiError(422, "gecersiz_kayit", f"{what}: " + "; ".join(errs), [{"hata": e} for e in errs])


def _check_refs(ctx: Ctx, model: TaskModel, cls: str, vals: dict[str, Any], cis: list[str], what: str,
                self_id: str | None = None) -> None:
    """Başvurular var olmalı; kayıt başvurusu doğru sınıfta olmalı; CI'larda okuma yetkisi gerekir."""
    fields = model.fields(cls)
    errs: list[str] = []
    if any(len(c) != 32 or any(x not in "0123456789abcdef" for x in c) for c in cis):
        errs.append("cis: sys_id (32 onaltılık karakter) listesi olmalı")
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
    found: dict[str, str] = dict(ctx.conn.execute(
        "SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
        (sorted(ci_ids),)).fetchall()) if ci_ids and not errs else {}
    if ci_ids and not errs and set(found) != ci_ids:
        errs.append("cmdb_ci: bulunamayan CI")
    task_refs = {t: by_table[t] for t in _TASK_TABLES if t in by_table}
    for table, ids in task_refs.items():
        if self_id is not None and self_id in ids:
            errs.append(f"{table}: kayıt kendisini gösteremez")
            continue
        rows = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM itsm.task WHERE sys_id = ANY(%s::bpchar[])",
                                     (sorted(ids),)).fetchall())
        if set(rows) != ids or (table != "task" and any(c != table for c in rows.values())):
            errs.append(f"{table}: bulunamayan ya da başka türde kayıt")
    if errs:
        raise _invalid(what, errs)
    for sid, cls_name in found.items():
        ctx.require_record(cls_name, "read", sid)


@router.post("/records", status_code=201, dependencies=[Depends(require_csrf)])
def create_record(body: CreateBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "write")
    with ctx.conn.transaction():     # kayıt, CI'lar, not ve iş süreleri birlikte yazılır ya da hiç yazılmaz
        return _create_record(body, ctx)


def _create_record(body: CreateBody, ctx: Ctx) -> dict[str, Any]:
    model = _model(ctx)
    me = ctx.principal.audit_id
    now = datetime.now(UTC)
    try:
        vals = model.coerce(body.cls, body.values, creating=True)
        vals["impact"] = vals.get("impact") or 3      # ServiceNow varsayılanı: 3 - Düşük
        vals["urgency"] = vals.get("urgency") or 3
        plan = model.plan_create(body.cls, vals, actor=me, now=now)
    except TaskModelError as exc:
        raise _invalid("Kayıt açılamadı", exc.errors) from None
    cis = list(dict.fromkeys(body.cis))
    _check_refs(ctx, model, body.cls, vals, cis, "Kayıt açılamadı")
    vals.update(plan)
    vals["priority"] = model.priority(vals["impact"], vals["urgency"])
    columns = {k: vals.pop(k) for k in list(vals) if k in _UPDATE_COLUMNS}
    number = model.number(body.cls, int(ctx.conn.execute("SELECT itsm.next_number(%s)",
                                                         (model.classes[body.cls].prefix,)).fetchone()[0]))
    row = {"sys_class_name": body.cls, "number": number, "opened_by": me, "opened_at": now,
           "class_attributes": Jsonb({k: _iso(v) for k, v in vals.items() if v is not None}),
           "sys_created_by": me, "sys_updated_by": me, **{k: v for k, v in columns.items() if v is not None}}
    cols = ", ".join(row)
    sid = ctx.conn.execute(f"INSERT INTO itsm.task ({cols}) VALUES ({', '.join(['%s'] * len(row))}) "  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                           "RETURNING sys_id", list(row.values())).fetchone()[0]
    for ci in dict.fromkeys([*([columns["cmdb_ci"]] if columns.get("cmdb_ci") else []), *cis]):
        ctx.conn.execute("INSERT INTO itsm.task_ci (task, ci_item, sys_created_by) VALUES (%s, %s, %s)", (sid, ci, me))
    if body.work_note and body.work_note.strip():
        ctx.conn.execute("INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
                         "VALUES (%s, 'work_notes', %s, %s, %s)", (body.cls, sid, body.work_note.strip(), me))
    events = itsm_sla.sync(ctx, sid, body.cls, columns.get("state"), columns.get("priority"), now, me, now)
    return {**_detail(ctx, number), "sla_events": events}


class JournalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    element: Literal["work_notes", "comments"]
    value: str = Field(min_length=1, max_length=4000)


@router.post("/records/{number}/journal", status_code=201, dependencies=[Depends(require_csrf)])
def add_journal(number: str, body: JournalBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("task", "write")
    with ctx.conn.transaction():
        return _add_journal(number, body, ctx)


def _add_journal(number: str, body: JournalBody, ctx: Ctx) -> dict[str, Any]:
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


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    mod_count: int = Field(ge=0)
    work_note: str | None = Field(None, max_length=4000)


def _current(model: TaskModel, cls: str, row: dict[str, Any]) -> dict[str, Any]:
    """Kaydın bugünkü değerleri; class_attributes'taki zamanlar karşılaştırma için datetime'a çevrilir."""
    fields = model.fields(cls)
    out = {k: v for k, v in row.items() if k != "class_attributes"}
    for k, v in (row["class_attributes"] or {}).items():
        f = fields.get(k)
        if f is not None and f.type == "glide_date_time" and isinstance(v, str):
            try:
                v = datetime.fromisoformat(v)
            except ValueError:
                pass
        out[k] = v
    return out




_REC_KEYS = ("sys_id", "sys_class_name", "state", "active", "impact", "urgency", "priority", "short_description",
             "description", "assignment_group", "assigned_to", "cmdb_ci", "parent", "contact_type", "due_date",
             "close_notes", "closed_at", "closed_by", "class_attributes", "sys_mod_count", "opened_by", "opened_at")


def _load(ctx: Ctx, number: str) -> dict[str, Any]:
    row = ctx.conn.execute(f"SELECT {', '.join(_REC_KEYS)} FROM itsm.task WHERE number = %s FOR UPDATE",  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                           (_number(number),)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt bulunamadı.")
    return dict(zip(_REC_KEYS, row, strict=True))


def _write(ctx: Ctx, rec: dict[str, Any], out: dict[str, Any], me: str) -> None:
    """Kaydı okunan sürümle yazar (sütunlar ve class_attributes)."""
    columns = {k: v for k, v in out.items() if k in _UPDATE_COLUMNS}
    attrs = dict(rec["class_attributes"] or {})
    for k, v in out.items():
        if k in _UPDATE_COLUMNS:
            continue
        if v is None:
            attrs.pop(k, None)
        else:
            attrs[k] = _iso(v)
    sets = [f"{k} = %s" for k in columns] + ["class_attributes = %s", "sys_updated_on = now()", "sys_updated_by = %s"]
    done = ctx.conn.execute(f"UPDATE itsm.task SET {', '.join(sets)} WHERE sys_id = %s AND sys_mod_count = %s",  # noqa: S608  # nosec B608 - sütun adları sabit listeden
                            [*columns.values(), Jsonb(attrs), me, rec["sys_id"], rec["sys_mod_count"]])
    if done.rowcount != 1:
        raise ApiError(409, "kayit_degisti", "Kayıt bu arada değişti. Yenileyip yeniden deneyin.")
    if columns.get("cmdb_ci"):
        ctx.conn.execute("INSERT INTO itsm.task_ci (task, ci_item, sys_created_by) VALUES (%s, %s, %s) "
                         "ON CONFLICT DO NOTHING", (rec["sys_id"], columns["cmdb_ci"], me))


def _note(ctx: Ctx, rec: dict[str, Any], text: str, me: str) -> None:
    ctx.conn.execute("INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
                     "VALUES (%s, 'work_notes', %s, %s, %s)", (rec["sys_class_name"], rec["sys_id"], text[:4000], me))


def _sla_after(ctx: Ctx, rec: dict[str, Any], current: dict[str, Any], out: dict[str, Any], me: str,
               now: datetime) -> list[str]:
    """Değişiklikten sonra iş süresi olayları (E1.4): durum ve öncelik yazılan değerlerle değerlendirilir."""
    merged = {**current, **out}
    return itsm_sla.sync(ctx, rec["sys_id"], rec["sys_class_name"], merged.get("state"), merged.get("priority"),
                         rec["opened_at"], me, now)


@dataclass
class _Effects:
    move: Any
    notes: list[str]
    request: tuple[tuple[str, ...], str, str] | None = None     # (gruplar, düzey, gerekçe): açılacak onay turu


def _approval_effects(ctx: Ctx, model: TaskModel, rec: dict[str, Any], current: dict[str, Any], out: dict[str, Any],
                      move: Any, me: str, now: datetime) -> _Effects:
    """Durum geçişinin onaya etkisi (E1.3, ADR-0079); ``out`` yerinde güncellenir.

    * Onay durumundan elle çıkış (Yeni'ye dönüş, iptal): bekleyen satırlar iptal, onay "istenmedi".
    * Onay isteyen duruma giriş: politika onay istiyorsa yeni tur açılır ("istendi"); istemiyorsa (standart değişiklik,
      düşük risk) kayıt onaylı geçişle kendiliğinden ilerler ("gerekmiyor")."""
    eff = _Effects(move, [])
    if move is None:
        return eff
    cls = rec["sys_class_name"]
    cur = model.state(cls, rec["state"])
    if cur is not None and cur.approval is not None and not move.approval:
        if itsm_approval.close_pending(ctx, rec["sys_id"], "cancelled", me):
            eff.notes.append("Bekleyen onaylar iptal edildi (kayıt onay durumundan çıktı).")
        out["approval"] = "not requested"
    if move.state.approval is None:
        return eff
    merged = {**current, **out}
    cis = [r[0] for r in ctx.conn.execute("SELECT ci_item FROM itsm.task_ci WHERE task = %s", (rec["sys_id"],)).fetchall()]
    if merged.get("cmdb_ci") and merged["cmdb_ci"] not in cis:
        cis.append(merged["cmdb_ci"])
    level, reason, groups, required = itsm_approval.assess_change(ctx, cis, merged)
    if required:
        out["approval"] = "requested"
        eff.request = (groups, level, reason)
        eff.notes.append(f"Onay istendi. {reason}")
        return eff
    nxt = model.approval_move(cls, move.state.value, merged)
    if nxt is not None:
        out2, _ = model.plan_update(cls, merged, {"state": nxt.state.value}, actor=me, now=now, approved=True)
        out.update(out2)
        eff.move = nxt
    out["approval"] = "not_required"
    eff.notes.append(f"Onay gerekmedi; kayıt '{eff.move.state.label_tr}' durumuna geçti. {reason}")
    return eff


@router.patch("/records/{number}", dependencies=[Depends(require_csrf)])
def update_record(number: str, body: UpdateBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kaydı günceller ve durumunu değiştirir (E1.2, ADR-0078; onay E1.3, ADR-0079). Tek işlemdir: kayıt satırı
    okunurken kilitlenir; alanlar, onay turu, notlar ve iş süreleri birlikte yazılır ya da hiç yazılmaz (E1.5)."""
    ctx.require("task", "write")
    with ctx.conn.transaction():
        return _update_record(number, body, ctx)


def _update_record(number: str, body: UpdateBody, ctx: Ctx) -> dict[str, Any]:
    model = _model(ctx)
    rec = _load(ctx, number)
    cls = rec["sys_class_name"]
    if rec["sys_mod_count"] != body.mod_count:
        who = ctx.conn.execute("SELECT sys_updated_by FROM itsm.task WHERE sys_id = %s", (rec["sys_id"],)).fetchone()[0]
        raise ApiError(409, "kayit_degisti", f"Kayıt siz açtıktan sonra değişti ({who}). Yenileyip yeniden deneyin.",
                       [{"mod_count": rec["sys_mod_count"]}])
    me = ctx.principal.audit_id
    now = datetime.now(UTC)
    current = _current(model, cls, rec)
    try:
        changes = model.coerce(cls, body.values, creating=False)
        out, move = model.plan_update(cls, current, changes, actor=me, now=now,
                                      approved=current.get("approval") in ("approved", "not_required"))
    except ApprovalRequired as exc:
        raise ApiError(409, "onay_gerekli", "; ".join(exc.errors) + ". Onaylayanlar karar verince kayıt kendiliğinden "
                       "ilerler.") from None
    except ClosedRecord as exc:
        raise ApiError(409, "kapali_kayit", "; ".join(exc.errors)) from None
    except TaskModelError as exc:
        if exc.errors == ["değişiklik yok"]:
            raise ApiError(422, "degisiklik_yok", "Değişen alan yok.") from None
        raise _invalid("Kayıt güncellenemedi", exc.errors) from None
    _check_refs(ctx, model, cls, {k: v for k, v in changes.items() if k in out}, [], "Kayıt güncellenemedi",
                self_id=rec["sys_id"])
    eff = _approval_effects(ctx, model, rec, current, out, move, me, now)
    _write(ctx, rec, out, me)
    if eff.request is not None:
        itsm_approval.request(ctx, rec["sys_id"], cls, *eff.request, me)
    if body.work_note and body.work_note.strip():
        _note(ctx, rec, body.work_note.strip(), me)
    for n in eff.notes:
        _note(ctx, rec, n, me)
    events = _sla_after(ctx, rec, current, out, me, now)
    detail = _detail(ctx, number)
    detail["changed"] = sorted(out)
    detail["sla_events"] = events
    detail["transition"] = None if eff.move is None else {"state": eff.move.state.value, "label": eff.move.state.label_tr,
                                                          "reopen": eff.move.reopen}
    return detail


# ---------------------------------------------------------------------------------------------------- onay (E1.3)
class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    comments: str | None = Field(None, max_length=4000)


def _actor(ctx: Ctx) -> tuple[str, str | None, tuple[str, ...]]:
    user = ctx.sys_user()
    return ctx.principal.audit_id, user["sys_id"] if user else None, ctx.user_attributes().groups


def _line_view(row: dict[str, Any], rec: dict[str, Any], actor: tuple[str, str | None, tuple[str, ...]],
               may_decide: bool, latest: int) -> dict[str, Any]:
    block = None
    if row["state"] == "requested":
        block = actor_block(Line(row["sys_id"], row["group"], row["state"], row["requested_by"]), actor=actor[0],
                            actor_user=actor[1], actor_groups=actor[2],
                            record={"opened_by": rec.get("opened_by"), "assigned_to": rec.get("assigned_to")})
        if block is None and not may_decide:
            block = "onay yetkiniz yok (Onaylayıcı rolü)"
    return {"sys_id": row["sys_id"], "group": row["group_name"] or ("Onaylayıcı rolü" if row["group"] is None else
                                                                    "bilinmeyen grup"),
            "state": row["state"], "state_tr": APPROVAL_TR[row["state"]], "iteration": row["iteration"],
            "current": row["iteration"] == latest, "level": row["level"],
            "level_tr": LEVEL_TR.get(row["level"] or "", None), "reason": row["reason"],
            "requested_by": row["requested_by"], "requested_at": _iso(row["requested_at"]),
            "approver": row["approver_name"] or row["acted_by"], "comments": row["comments"],
            "acted_at": _iso(row["acted_at"]), "can_decide": row["state"] == "requested" and block is None,
            "block": block if row["state"] == "requested" else None}


def _approvals(ctx: Ctx, rec: dict[str, Any]) -> list[dict[str, Any]]:
    rows = itsm_approval.lines(ctx, rec["sys_id"])
    if not rows:
        return []
    latest = max(r["iteration"] for r in rows)
    actor = _actor(ctx)
    may = ctx.grant("approval", "write").allowed
    return [_line_view(r, rec, actor, may, latest) for r in rows]


@router.post("/records/{number}/approvals/{line_id}", dependencies=[Depends(require_csrf)])
def decide_approval(number: str, line_id: str, body: DecisionBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Onay satırında karar (E1.3, ADR-0079). Grup satırında grubun üyesi karar verir; kaydı açan, onaya gönderen ve
    kayda atanan kişi karar veremez (dört göz). Ret gerekçesi zorunlu. Hepsi onaylanınca kayıt onaylı geçişle ilerler;
    ret kaydı reddeder, bekleyen öbür satırlar "artık gerekmiyor" olur, kayıt reddedilince döneceği duruma geçer."""
    ctx.require("approval", "write")
    if len(line_id) != 32 or any(x not in "0123456789abcdef" for x in line_id):
        raise ApiError(400, "gecersiz_sys_id", "Onay kimliği geçersiz.")
    with ctx.conn.transaction():     # onay satırı ve kayıt kilitli; karar, ilerleme ve notlar birlikte
        return _decide_approval(number, line_id, body, ctx)


def _decide_approval(number: str, line_id: str, body: DecisionBody, ctx: Ctx) -> dict[str, Any]:
    model = _model(ctx)
    rec = _load(ctx, number)
    cls = rec["sys_class_name"]
    row = ctx.conn.execute("SELECT iteration FROM itsm.sysapproval_approver WHERE sys_id = %s AND sysapproval = %s "
                           "FOR UPDATE", (line_id, rec["sys_id"])).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Onay bulunamadı.")
    rows = itsm_approval.lines(ctx, rec["sys_id"], row[0])
    line = next(r for r in rows if r["sys_id"] == line_id)
    actor = _actor(ctx)
    if line["state"] != "requested":
        raise ApiError(409, "karar_verilmis", "Bu onay karara bağlanmış.")
    if row[0] != itsm_approval.current_iteration(ctx, rec["sys_id"]):
        raise ApiError(409, "eski_tur", "Bu onay eski bir tura ait.")
    block = actor_block(Line(line["sys_id"], line["group"], line["state"], line["requested_by"]), actor=actor[0],
                        actor_user=actor[1], actor_groups=actor[2],
                        record={"opened_by": rec["opened_by"], "assigned_to": rec["assigned_to"]})
    if block is not None:
        ctx.security_event("decide:approval", "deny", "approval", {"number": number, "neden": block})
        raise ApiError(403, "onaylayamaz", f"Bu onayda karar veremezsiniz: {block}.")
    text = (body.comments or "").strip()
    if body.decision == "reject" and len(text) < MIN_REJECT_REASON:
        raise ApiError(422, "gerekce_gerekli", f"Ret gerekçesi en az {MIN_REJECT_REASON} karakter olmalı.")
    me, now = actor[0], datetime.now(UTC)
    changes, result = decide(itsm_approval.as_lines(rows), line_id, body.decision)
    for sid, st in changes.items():
        if sid == line_id:
            ctx.conn.execute(
                """UPDATE itsm.sysapproval_approver SET state = %s, approver = %s, comments = %s, acted_by = %s,
                          acted_at = %s, sys_updated_on = now(), sys_updated_by = %s WHERE sys_id = %s""",
                (st, actor[1], text or None, me, now, me, sid))
        else:
            ctx.conn.execute("UPDATE itsm.sysapproval_approver SET state = %s, sys_updated_on = now(), sys_updated_by = %s "
                             "WHERE sys_id = %s", (st, me, sid))
    who = (ctx.sys_user() or {}).get("name") or me
    group = line["group_name"] or "Onaylayıcı rolü"
    notes = [f"Onay ({group}): {who} {'onayladı' if body.decision == 'approve' else 'reddetti'}"
             + (f" — {text}" if text else ".")]
    current = _current(model, cls, rec)
    spec = (model.state(cls, rec["state"]) or None)
    out: dict[str, Any] = {}
    try:
        if result.state == "approved":
            nxt = model.approval_move(cls, rec["state"], current)
            if nxt is not None:
                out, _ = model.plan_update(cls, current, {"state": nxt.state.value}, actor=me, now=now, approved=True)
                notes.append(f"Bütün onaylar tamam; kayıt '{nxt.state.label_tr}' durumuna geçti.")
            out["approval"] = "approved"
        elif result.state == "rejected" and spec is not None and spec.approval is not None:
            out, back = model.plan_update(cls, current, {"state": spec.approval.on_reject}, actor=me, now=now)
            out["approval"] = "rejected"
            notes.append(f"Onay reddedildi; kayıt '{back.state.label_tr if back else spec.approval.on_reject}' durumuna "
                         "döndü. Düzeltip yeniden onaya gönderebilirsiniz.")
    except TaskModelError as exc:
        raise _invalid("Karar kaydedilemedi", exc.errors) from None
    events: list[str] = []
    if out:
        _write(ctx, rec, out, me)
        events = _sla_after(ctx, rec, current, out, me, now)
    for n in notes:
        _note(ctx, rec, n, me)
    detail = _detail(ctx, number)
    detail["sla_events"] = events
    detail["decision"] = {"line": line_id, "state": changes[line_id], "record_approval": result.state}
    return detail


@router.get("/approvals")
def approval_inbox(ctx: Ctx = Depends(context), view: Literal["mine", "open", "decided"] = "mine",
                   limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    """Onay kutusu (E1.3): ``mine`` karar verebileceğim bekleyen onaylar, ``open`` bütün bekleyenler, ``decided`` son
    kararlar. Süreç kayıtlarını okuyabilen görür; karar için Onaylayıcı rolü ve grup üyeliği gerekir."""
    ctx.require("task", "read")
    model = _model(ctx)
    rows = ctx.conn.execute(
        """SELECT a.sys_id, a."group", g.name, a.approver, coalesce(u.name, u.user_name), a.state, a.iteration, a.level,
                  a.reason, a.requested_by, a.comments, a.acted_by, a.acted_at, a.sys_created_on,
                  t.number, t.sys_class_name, t.short_description, t.state, t.opened_by, t.assigned_to
             FROM itsm.sysapproval_approver a
             JOIN itsm.task t ON t.sys_id = a.sysapproval
             LEFT JOIN ref.sys_user_group g ON g.sys_id = a."group"
             LEFT JOIN ref.sys_user u ON u.sys_id = a.approver
            WHERE CASE WHEN %(view)s = 'decided' THEN a.state IN ('approved', 'rejected') ELSE a.state = 'requested' END
            ORDER BY CASE WHEN %(view)s = 'decided' THEN a.acted_at END DESC NULLS LAST, a.sys_created_on
            LIMIT %(limit)s""", {"view": view, "limit": limit if view == "decided" else 1000}).fetchall()
    keys = ("sys_id", "group", "group_name", "approver", "approver_name", "state", "iteration", "level", "reason",
            "requested_by", "comments", "acted_by", "acted_at", "requested_at")
    actor = _actor(ctx)
    may = ctx.grant("approval", "write").allowed
    items = []
    for r in rows:
        line = dict(zip(keys, r[:14], strict=True))
        num, cls, short, st, opened_by, assigned = r[14:]
        view_line = _line_view(line, {"opened_by": opened_by, "assigned_to": assigned}, actor, may, line["iteration"])
        if view == "mine" and not view_line["can_decide"]:
            continue
        items.append({**view_line, "number": num, "class": cls,
                      "class_label": model.classes[cls].label_tr if cls in model.classes else cls,
                      "short_description": short, "record_state_label": model.choice_label(cls, "state", st)})
    return {"items": items[:limit], "view": view, "can_decide": may,
            "counts": {"mine": sum(1 for i in items if i["can_decide"]) if view == "mine" else None}}
