"""Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090): destek grubu, konum, departman, maliyet merkezi, şirket.

* Okuma CI okuma iznine bağlıdır; yazma ``reference/write`` (Konfigürasyon yöneticisi).
* Yazma bir istektir (``ingest.reference_edit``, gerekçe zorunlu); satırı uzlaştırıcı ``source = 'evren'`` ile yazar.
* ServiceNow'dan gelen satır değişmez (409 ``servicenow_kaydi``); aynı adla ikinci kayıt açılmaz (409 ``ayni_ad``).
* Başvurular (üst konum, yönetici, şirket) adla girilir; kişi kullanıcı adıyla. CSV önce önizlenir, sonra uygulanır.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from evren_core.governance import not_retired_sql
from evren_core.refdata import TABLES, RefTable, clean_values, fold_name, parse_csv, plan_csv
from evren_core.reference import REFERENCE_TABLES

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["referans verileri"])

SOURCE_TR = {"servicenow": "ServiceNow", "entra": "Entra ID", "evren": "Evren"}


def _spec(table: str) -> RefTable:
    spec = TABLES.get(table)
    if spec is None:
        raise ApiError(404, "bulunamadi", "Bu referans tablosu panelden yönetilmez.")
    return spec


def _t(table: str) -> sql.Composable:
    return sql.Identifier("ref", REFERENCE_TABLES[table].db_table)


def _resolver(ctx: Ctx):
    cache: dict[tuple[str, str, str], str | None] = {}

    def resolve(ref_table: str, key: str, value: str) -> str | None:
        k = (ref_table, key, fold_name(value))
        if k not in cache:
            active = REFERENCE_TABLES[ref_table].has_active
            rows = ctx.conn.execute(sql.SQL("SELECT sys_id FROM {} WHERE lower({}) = lower(%s){} LIMIT 2").format(
                _t(ref_table), sql.Identifier(key), sql.SQL(" AND active") if active else sql.SQL("")),
                (value.strip(),)).fetchall()
            cache[k] = rows[0][0] if len(rows) == 1 else None
        return cache[k]
    return resolve


def _can_write(ctx: Ctx) -> bool:
    return ctx.grant("reference", "write").allowed


@router.get("/refdata")
def summary(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Tablo başına sayılar: toplam, Evren'de girilen, ServiceNow'dan gelen, pasif, aynı adla iki kaynakta olan."""
    ctx.require("cmdb_ci", "read")
    out = []
    for name, spec in TABLES.items():
        t = _t(name)
        active = REFERENCE_TABLES[name].has_active
        row = ctx.conn.execute(sql.SQL(
            "SELECT count(*), count(*) FILTER (WHERE source = 'evren'), count(*) FILTER (WHERE source <> 'evren'), "
            "{inactive}, (SELECT count(*) FROM {t} e WHERE e.source = 'evren' AND EXISTS (SELECT 1 FROM {t} s "
            "WHERE s.source <> 'evren' AND lower(s.name) = lower(e.name) AND s.sys_id <> e.sys_id)) FROM {t}").format(
            t=t, inactive=sql.SQL("count(*) FILTER (WHERE NOT active)") if active else sql.SQL("0"))).fetchone()
        pending = ctx.conn.execute("SELECT count(*) FROM ingest.reference_edit WHERE table_name = %s AND status = 'pending'",
                                   (name,)).fetchone()[0]
        out.append({"table": name, "label": spec.label_tr, "singular": spec.singular_tr, "total": row[0], "evren": row[1],
                    "servicenow": row[2], "inactive": row[3], "conflicts": row[4], "pending": pending,
                    "can_deactivate": spec.can_deactivate,
                    "fields": [{"name": f.name, "label": f.label_tr, "type": f.type, "ref_table": f.ref_table,
                                "ref_key": f.ref_key} for f in spec.fields]})
    return {"tables": out, "can_write": _can_write(ctx),
            "note": "ServiceNow'dan gelen kayıtlar orada değişir; Evren'de yalnız ServiceNow'da olmayanlar girilir."}


@router.get("/refdata/{table}")
def rows(table: str, q: str | None = Query(None, max_length=100), source: str | None = Query(None, pattern="^(evren|servicenow)$"),
         limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000),
         ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    spec = _spec(table)
    t = _t(table)
    rt = REFERENCE_TABLES[table]
    cols = [f.name for f in spec.fields]
    where, params = [sql.SQL("true")], []
    if q:
        where.append(sql.SQL("lower(name) LIKE %s"))
        params.append(f"%{q.strip().lower()}%")
    if source == "evren":
        where.append(sql.SQL("source = 'evren'"))
    elif source == "servicenow":
        where.append(sql.SQL("source <> 'evren'"))
    cond = sql.SQL(" AND ").join(where)
    total = ctx.conn.execute(sql.SQL("SELECT count(*) FROM {} WHERE {}").format(t, cond), params).fetchone()[0]
    sel = sql.SQL(", ").join([sql.Identifier(c) for c in ["sys_id", *cols, "source", "sys_updated_on"]]
                             + ([sql.Identifier("active")] if rt.has_active else []))
    data = ctx.conn.execute(sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY lower(name), sys_id LIMIT %s OFFSET %s").format(
        sel, t, cond), [*params, limit, offset]).fetchall()
    keys = ["sys_id", *cols, "source", "sys_updated_on", *(["active"] if rt.has_active else [])]
    items = [dict(zip(keys, r, strict=True)) for r in data]
    ids = [i["sys_id"] for i in items]
    # Başvuruların görünen adı (üst konum, yönetici, şirket)
    for f in spec.fields:
        if f.type != "ref":
            continue
        refs = sorted({i[f.name] for i in items if i[f.name]})
        names = dict(ctx.conn.execute(sql.SQL("SELECT sys_id, {} FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(
            sql.Identifier(f.ref_key), _t(str(f.ref_table))), (refs,)).fetchall()) if refs else {}
        for i in items:
            i[f"{f.name}_display"] = names.get(i[f.name]) if i[f.name] else None
    # Kullanım: bu kayda başvuran CI'lar (emekliler hariç)
    used: dict[str, int] = {}
    for col in spec.ci_fields:
        live = not_retired_sql("")  # emeklinin tek tanımı (C1.10); sabit metin
        for sid, n in ctx.conn.execute(sql.SQL("SELECT {c}, count(*) FROM cmdb.cmdb_ci WHERE {c} = ANY(%s::bpchar[]) "  # noqa: S608
                                               "AND " + live + " GROUP BY 1").format(
                c=sql.Identifier(col)), (ids,)).fetchall():
            used[sid] = used.get(sid, 0) + n
    clash = {r[0] for r in ctx.conn.execute(sql.SQL(
        "SELECT e.sys_id FROM {t} e JOIN {t} s ON lower(s.name) = lower(e.name) AND s.sys_id <> e.sys_id "
        "WHERE e.sys_id = ANY(%s::bpchar[]) AND e.source = 'evren' AND s.source <> 'evren'").format(t=t), (ids,)).fetchall()}
    pending = {r[0] for r in ctx.conn.execute(
        "SELECT DISTINCT ref_sys_id FROM ingest.reference_edit WHERE table_name = %s AND status = 'pending' "
        "AND ref_sys_id = ANY(%s::bpchar[])", (table, ids)).fetchall()}
    for i in items:
        i["source_label"] = SOURCE_TR.get(i["source"], i["source"])
        i["editable"] = i["source"] == "evren"
        i["used_by"] = used.get(i["sys_id"], 0)
        i["conflict"] = i["sys_id"] in clash
        i["pending"] = i["sys_id"] in pending
        i["sys_updated_on"] = i["sys_updated_on"].isoformat() if i["sys_updated_on"] else None
    return {"table": table, "label": spec.label_tr, "total": total, "items": items, "can_write": _can_write(ctx)}


@router.get("/refdata/{table}/{sys_id}/history")
def history(table: str, sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kaydın Evren'deki değişiklik istekleri: kim, ne zaman, neden, ne değişti, sonuç."""
    ctx.require("cmdb_ci", "read")
    spec = _spec(table)
    data = ctx.conn.execute("""SELECT action, values, reason, requested_by, requested_at, status, result_note
                                 FROM ingest.reference_edit WHERE table_name = %s AND ref_sys_id = %s
                                ORDER BY requested_at DESC LIMIT 100""", (table, sys_id)).fetchall()
    # Değişen alanlar Türkçe etiket ve okunur değerle (başvuru sys_id'si değil adı)
    names: dict[str, dict[str, str]] = {}
    for f in spec.fields:
        if f.type == "ref":
            refs = sorted({str(r[1][f.name]) for r in data if r[1].get(f.name)})
            names[f.name] = dict(ctx.conn.execute(sql.SQL("SELECT sys_id, {} FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(
                sql.Identifier(f.ref_key), _t(str(f.ref_table))), (refs,)).fetchall()) if refs else {}

    def shown(name: str, value: Any) -> str:
        f = spec.field(name)
        if value is None or value == "":
            return "(boş)"
        if f is not None and f.type == "bool":
            return "Evet" if value else "Hayır"
        if f is not None and f.type == "ref":
            return names.get(name, {}).get(str(value), "(kayıt bulunamadı)")
        return str(value)

    return {"items": [{"action": a, "values": v, "reason": r, "requested_by": by, "requested_at": at.isoformat(),
                       "status": st, "result_note": note,
                       "changes": [{"field": k, "label": (spec.field(k).label_tr if spec.field(k) else k),
                                    "value": shown(k, x)} for k, x in v.items()]}
                      for a, v, r, by, at, st, note in data]}


class RefEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    active: bool | None = None
    reason: str = Field(min_length=10, max_length=2000)


def _name_taken(ctx: Ctx, table: str, name: str, sys_id: str | None) -> dict[str, Any] | None:
    row = ctx.conn.execute(sql.SQL("SELECT sys_id, source FROM {} WHERE lower(name) = lower(%s) AND sys_id <> %s{} "
                                   "LIMIT 1").format(_t(table), sql.SQL(" AND active") if REFERENCE_TABLES[table].has_active
                                                     else sql.SQL("")), (name, sys_id or "")).fetchone()
    return {"sys_id": row[0], "source": SOURCE_TR.get(row[1], row[1])} if row else None


def _request(ctx: Ctx, table: str, sys_id: str, action: str, values: dict[str, Any], reason: str,
             batch: str | None = None) -> str:
    return ctx.conn.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason, batch_id,
                                                                 requested_by)
                               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                            (table, sys_id, action, _json(values), reason.strip(), batch,
                             ctx.principal.audit_id)).fetchone()[0]


def _json(values: dict[str, Any]) -> Any:
    from psycopg.types.json import Jsonb
    return Jsonb(values)


@router.post("/refdata/{table}", status_code=202, dependencies=[Depends(require_csrf)])
def create(table: str, body: RefEdit, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("reference", "write")
    spec = _spec(table)
    values, errors = clean_values(spec, body.values, creating=True, resolve=_resolver(ctx))
    if errors:
        raise ApiError(422, "gecersiz_alan", "Bazı alanlar doğrulanamadı.", [{"hata": e} for e in errors])
    taken = _name_taken(ctx, table, values["name"], None)
    if taken:
        raise ApiError(409, "ayni_ad", f"Bu adla kayıt var ({taken['source']}); yenisi açılmaz.", [taken])
    sid = uuid.uuid4().hex
    with ctx.conn.transaction():
        rid = _request(ctx, table, sid, "create", values, body.reason)
    return {"sys_id": sid, "request": rid, "message": f"{spec.singular_tr} isteği alındı; uzlaştırıcı birkaç saniye "
                                                       "içinde yazar."}


@router.patch("/refdata/{table}/{sys_id}", status_code=202, dependencies=[Depends(require_csrf)])
def update(table: str, sys_id: str, body: RefEdit, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("reference", "write")
    spec = _spec(table)
    row = ctx.conn.execute(sql.SQL("SELECT source FROM {} WHERE sys_id = %s").format(_t(table)), (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    if row[0] != "evren":
        raise ApiError(409, "servicenow_kaydi", "ServiceNow'dan gelen kayıt Evren'de değişmez; ServiceNow'da değiştirin.")
    rids: list[str] = []
    if body.values:
        values, errors = clean_values(spec, body.values, creating=False, resolve=_resolver(ctx))
        if errors:
            raise ApiError(422, "gecersiz_alan", "Bazı alanlar doğrulanamadı.", [{"hata": e} for e in errors])
        if values.get("name") and (taken := _name_taken(ctx, table, values["name"], sys_id)):
            raise ApiError(409, "ayni_ad", f"Bu adla kayıt var ({taken['source']}).", [taken])
    else:
        values = {}
    if body.active is not None and not spec.can_deactivate:
        raise ApiError(422, "pasiflestirilemez", "Bu tabloda kayıt pasifleştirilemez.")
    if not body.values and body.active is None:
        raise ApiError(422, "bos_istek", "Değişecek bir şey yok.")
    with ctx.conn.transaction():
        if body.values:
            rids.append(_request(ctx, table, sys_id, "update", values, body.reason))
        if body.active is not None:
            rids.append(_request(ctx, table, sys_id, "activate" if body.active else "deactivate", {}, body.reason))
    return {"sys_id": sys_id, "requests": rids, "message": "İstek alındı; uzlaştırıcı birkaç saniye içinde yazar."}


class RefImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str = Field(min_length=1, max_length=2_000_000)
    reason: str = Field(min_length=10, max_length=2000)
    apply: bool = False


@router.post("/refdata/{table}/import", dependencies=[Depends(require_csrf)])
def import_csv(table: str, body: RefImport, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """CSV ile toplu giriş: önce önizleme (``apply: false``), sonra uygulama. Yeni kayıt ve Evren kaydının güncellemesi
    istek olur; ServiceNow kaydı, tekrar ve geçersiz satır atlanır (nedeniyle)."""
    ctx.require("reference", "write")
    spec = _spec(table)
    parsed, errors = parse_csv(spec, body.csv)
    if errors:
        raise ApiError(422, "gecersiz_csv", "CSV okunamadı.", [{"hata": e} for e in errors])
    cols = [f.name for f in spec.fields if f.name != "name"]
    existing = {}
    for r in ctx.conn.execute(sql.SQL("SELECT sys_id, name, source{} FROM {}").format(
            sql.SQL("").join(sql.SQL(", {}").format(sql.Identifier(c)) for c in cols), _t(table))).fetchall():
        existing[fold_name(r[1])] = (r[0], r[2], dict(zip(cols, r[3:], strict=True)))
    plan = plan_csv(spec, parsed, existing, _resolver(ctx))
    counts: dict[str, int] = {}
    for p in plan:
        counts[p["action"]] = counts.get(p["action"], 0) + 1
    if body.apply:
        batch = uuid.uuid4().hex
        ids: dict[str, str] = {}
        for p in plan:
            if p["action"] == "create":
                ids[f"pending:{fold_name(p['name'])}"] = uuid.uuid4().hex
        with ctx.conn.transaction():  # toplu giriş bütün olarak (yarım dosya kalmaz)
            for p in plan:
                if p["action"] not in ("create", "update"):
                    continue
                values = {k: ids.get(v, v) if isinstance(v, str) else v for k, v in p["values"].items()}
                sid = ids[f"pending:{fold_name(p['name'])}"] if p["action"] == "create" else p["sys_id"]
                _request(ctx, table, sid, p["action"], values, body.reason, batch)
    return {"table": table, "applied": body.apply, "counts": counts, "rows": plan[:500], "total_rows": len(plan),
            "message": (f"{counts.get('create', 0)} yeni, {counts.get('update', 0)} güncelleme isteği alındı."
                        if body.apply else "Önizleme: hiçbir şey yazılmadı.")}
