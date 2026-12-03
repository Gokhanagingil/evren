"""Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090; M1.1, F1-44, ADR-0098): destek grubu, konum,
departman, maliyet merkezi, şirket.

* Okuma CI okuma iznine bağlıdır; yazma ve karar ``reference/write`` (Konfigürasyon yöneticisi).
* Ana veri Evren'de oluşturulmaz ve değiştirilmez (kural 13): yetkili kaynağı başka olan tabloda yeni kayıt, alan
  düzenlemesi ve CSV 409 ``ana_veri_kaynakta``. Tek istisna konumdur; ServiceNow'dan ilk yüklemeyle gelen konum onaylı
  ilk düzenlemede Evren'e devralınır. ADR-0090 döneminden kalan Evren satırı yalnız pasifleşir ya da yeniden etkinleşir.
* Yazma bir istektir (``ingest.reference_edit``, gerekçe zorunlu) ve "onay bekliyor" durumuyla açılır. İsteği açan
  değil başka bir kişi onaylar (``ingest.decide_reference_edit``; 403 ``dort_goz``); onaylanan isteği uzlaştırıcı yazar.
* Aynı adla ikinci kayıt açılmaz, onay bekleyen istek de sayılır (409 ``ayni_ad``); kayıtta açık istek varken ikincisi
  açılmaz (409 ``acik_istek``).
* Başvurular (üst konum, yönetici, şirket) adla girilir; kişi kullanıcı adıyla. CSV önce önizlenir, sonra uygulanır.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Query, Response
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from evren_core.audit import safe_cell
from evren_core.governance import not_retired_sql
from evren_core.refdata import TABLES, RefTable, clean_values, key_of, parse_csv, plan_csv
from evren_core.reference import REFERENCE_TABLES

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["referans verileri"])

SOURCE_TR = {"servicenow": "ServiceNow", "entra": "Entra ID", "evren": "Evren"}
ACTION_TR = {"create": "Yeni kayıt", "update": "Düzenleme", "deactivate": "Pasifleştirme", "activate": "Yeniden etkinleştirme",
             "alias": "Kanonik kayda eşleme", "unalias": "Eşlemeyi kaldırma"}
STATUS_TR = {"proposed": "Onay bekliyor", "pending": "Onaylandı, uygulanıyor", "applied": "Uygulandı",
             "rejected": "Uygulanamadı", "declined": "Onaylanmadı"}
_SYSID = re.compile(r"^[0-9a-f]{32}\Z")
AWAITING = "İstek onaya gönderildi; başka bir Konfigürasyon yöneticisi onaylayınca uzlaştırıcı yazar."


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
        k = (ref_table, key, key_of(ref_table, value))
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


def _source_owned(spec: RefTable) -> ApiError:
    return ApiError(409, "ana_veri_kaynakta", f"{spec.label_tr} Evren'de oluşturulmaz ve değiştirilmez; yetkili kaynağı "
                                              f"{spec.authority}. Kaydı orada girin, alımla gelir.")


def _display(ctx: Ctx, spec: RefTable, values: list[dict[str, Any]]) -> Any:
    """Değerleri okunur biçime çeviren işlev: başvurular adıyla (sys_id değil), evet/hayır, boş."""
    names: dict[str, dict[str, str]] = {}
    for f in spec.fields:
        if f.type == "ref":
            refs = sorted({str(v[f.name]) for v in values if v.get(f.name)})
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
    return shown


def _usage(ctx: Ctx, spec: RefTable, ids: list[str]) -> dict[str, int]:
    """Kayıt başına ona başvuran emekli olmayan CI sayısı."""
    used: dict[str, int] = {}
    if not ids:
        return used
    live = not_retired_sql("")  # emeklinin tek tanımı (C1.10); sabit metin
    for col in spec.ci_fields:
        for sid, n in ctx.conn.execute(sql.SQL("SELECT {c}, count(*) FROM cmdb.cmdb_ci WHERE {c} = ANY(%s::bpchar[]) "  # noqa: S608
                                               "AND " + live + " GROUP BY 1").format(
                c=sql.Identifier(col)), (ids,)).fetchall():
            used[sid] = used.get(sid, 0) + n
    return used


def _label(spec: RefTable, name: str) -> str:
    f = spec.field(name)
    return f.label_tr if f else name


def _ordered(spec: RefTable, values: dict[str, Any]) -> list[tuple[str, Any]]:
    """Değişen alanlar formdaki sırayla (jsonb anahtarları kendi sırasıyla gelir)."""
    order = {f.name: i for i, f in enumerate(spec.fields)}
    return sorted(values.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))


@router.get("/refdata")
def summary(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Tablo başına sayılar ve yetkili kaynak: toplam, Evren satırı, kaynaktan gelen, pasif, aynı adla iki kaynakta
    olan, onay bekleyen ve uygulanmayı bekleyen istek."""
    ctx.require("cmdb_ci", "read")
    out = []
    for name, spec in TABLES.items():
        t = _t(name)
        active = REFERENCE_TABLES[name].has_active
        live = sql.SQL(" AND active") if active else sql.SQL("")
        row = ctx.conn.execute(sql.SQL(
            "SELECT count(*), count(*) FILTER (WHERE source = 'evren'), count(*) FILTER (WHERE source <> 'evren'), "
            "{inactive}, (SELECT count(*) FROM {t} e WHERE e.source = 'evren' AND EXISTS (SELECT 1 FROM {t} s "
            "WHERE s.source <> 'evren' AND s.name_key = e.name_key AND s.sys_id <> e.sys_id)), "
            "count(*) FILTER (WHERE canonical IS NOT NULL), "
            "(SELECT count(*) FROM (SELECT 1 FROM {t} d WHERE d.canonical IS NULL AND d.name_key <> ''{live} "
            "GROUP BY d.name_key HAVING count(*) > 1) g) FROM {t}").format(
            t=t, live=live, inactive=sql.SQL("count(*) FILTER (WHERE NOT active)") if active else sql.SQL("0"))).fetchone()
        proposed, pending = ctx.conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'proposed'), count(*) FILTER (WHERE status = 'pending') "
            "FROM ingest.reference_edit WHERE table_name = %s AND status IN ('proposed', 'pending')", (name,)).fetchone()
        out.append({"table": name, "label": spec.label_tr, "singular": spec.singular_tr, "total": row[0], "evren": row[1],
                    "servicenow": row[2], "inactive": row[3], "conflicts": row[4], "aliases": row[5],
                    "duplicates": row[6], "proposed": proposed,
                    "pending": pending, "authority": spec.authority, "evren_owned": spec.evren_owned,
                    # ADR-0090 döneminden kalan Evren satırı: yalnız etkinliği değişir
                    "legacy": 0 if spec.evren_owned else row[1],
                    "can_deactivate": spec.can_deactivate,
                    "fields": [{"name": f.name, "label": f.label_tr, "type": f.type, "ref_table": f.ref_table,
                                "ref_key": f.ref_key} for f in spec.fields]})
    mine = ctx.conn.execute("SELECT count(*) FROM ingest.reference_edit WHERE status = 'proposed' AND requested_by <> %s",
                            (ctx.principal.audit_id,)).fetchone()[0] if _can_write(ctx) else 0
    return {"tables": out, "can_write": _can_write(ctx), "awaiting_my_decision": mine,
            "note": "Kişi, grup, şirket, departman ve maliyet merkezi yetkili kaynağından gelir; Evren'de girilmez. "
                    "Konumun yetkili kaynağı Evren'dir: girilir ve başka bir kişi onaylar."}


@router.get("/refdata/requests")
def requests(state: str = Query("proposed", pattern="^(proposed|open|decided)$"),
             limit: int = Query(50, ge=1, le=200), ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Ana veri istekleri: onay bekleyen (öntanımlı), açık (onay bekleyen ve uygulanmayı bekleyen) ya da karar verilmiş.
    Düzenlemede kaydın bugünkü değeri de gelir; onaylayan neyin neye değiştiğini görür."""
    ctx.require("cmdb_ci", "read")
    where = {"proposed": "status = 'proposed'", "open": "status IN ('proposed', 'pending')",
             "decided": "decided_at IS NOT NULL"}[state]  # sabit metin
    data = ctx.conn.execute("SELECT sys_id, table_name, ref_sys_id, action, values, reason, requested_by, requested_at, "  # noqa: S608
                            "status, decided_by, decided_at, decision_note, result_note FROM ingest.reference_edit "
                            "WHERE " + where + " ORDER BY " + ("decided_at DESC" if state == "decided" else "requested_at")
                            + " LIMIT %s", (limit,)).fetchall()
    me, can = ctx.principal.audit_id, _can_write(ctx)
    items = []
    for table in sorted({r[1] for r in data}):
        spec = TABLES[table]
        rows = [r for r in data if r[1] == table]
        cols = [f.name for f in spec.fields]
        current = {r[0]: dict(zip(["source", "canonical", *cols], r[1:], strict=True)) for r in ctx.conn.execute(
            sql.SQL("SELECT sys_id, source, canonical, {} FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(
                sql.SQL(", ").join(map(sql.Identifier, cols)), _t(table)), ([r[2] for r in rows],)).fetchall()}
        shown = _display(ctx, spec, [r[4] for r in rows] + list(current.values()))
        canon_ids = sorted({str(r[4].get("canonical")) for r in rows if r[3] == "alias"}
                           | {c["canonical"] for c in current.values() if c.get("canonical")})
        canon_names = dict(ctx.conn.execute(sql.SQL("SELECT sys_id, name FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(
            _t(table)), (canon_ids,)).fetchall()) if canon_ids else {}
        for (rid, _, ref, action, values, reason, by, at, status, dby, dat, dnote, rnote) in rows:
            now = current.get(ref)
            items.append({
                "id": rid, "table": table, "table_label": spec.label_tr, "ref_sys_id": ref, "action": action,
                "action_label": ACTION_TR[action], "reason": reason, "requested_by": by, "requested_at": at.isoformat(),
                "status": status, "status_label": STATUS_TR[status], "decided_by": dby,
                "decided_at": dat.isoformat() if dat else None, "decision_note": dnote, "result_note": rnote,
                "name": values.get("name") or (now or {}).get("name") or "(kayıt bulunamadı)",
                # ServiceNow'dan gelen konumun ilk düzenlemesi: onaylanınca kayıt Evren'e devralınır
                "adopts": action == "update" and now is not None and now["source"] != "evren",
                "changes": ([{"field": "canonical", "label": "Kanonik kayıt",
                              "value": canon_names.get(str(values.get("canonical")), "(kayıt bulunamadı)"), "before": None}]
                            if action == "alias" else
                            [{"field": "canonical", "label": "Kanonik kayıt", "value": "(eşleme kalkar)",
                              "before": canon_names.get((now or {}).get("canonical") or "", "(yok)")}]
                            if action == "unalias" else
                            [{"field": k, "label": _label(spec, k), "value": shown(k, v),
                              "before": shown(k, now.get(k)) if now is not None and action == "update" else None}
                             for k, v in _ordered(spec, values)]),
                "can_decide": can and status == "proposed" and by != me,
                "own": by == me})
    items.sort(key=lambda i: i["decided_at"] or "" if state == "decided" else i["requested_at"], reverse=state == "decided")
    return {"state": state, "items": items, "can_write": can}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    note: str | None = Field(None, max_length=2000)


@router.post("/refdata/requests/{request_id}/decision", dependencies=[Depends(require_csrf)])
def decide(request_id: str, body: Decision, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Dört göz (ADR-0098): isteği açan kişi karar veremez; ret gerekçe ister. Kural veritabanı işlevindedir, API
    isteğin durumunu doğrudan yazamaz."""
    ctx.require("reference", "write")
    if not _SYSID.match(request_id):
        raise ApiError(404, "bulunamadi", "İstek bulunamadı.")
    try:
        with ctx.conn.transaction():
            status = ctx.conn.execute("SELECT ingest.decide_reference_edit(%s, %s, %s, %s)",
                                      (request_id, ctx.principal.audit_id, body.approve, body.note)).fetchone()[0]
    except psycopg.errors.NoDataFound:
        raise ApiError(404, "bulunamadi", "İstek bulunamadı.") from None
    except psycopg.errors.InsufficientPrivilege:
        raise ApiError(403, "dort_goz", "İsteği açan kişi kendi isteğine karar veremez; başka bir Konfigürasyon "
                                        "yöneticisi onaylar.") from None
    except psycopg.errors.CheckViolation as exc:
        text = (exc.diag.message_primary or "").strip()
        if "gerekçe" in text:
            raise ApiError(422, "gerekce_gerekli", "Ret gerekçesi en az 10 karakter olmalı.") from None
        raise ApiError(409, "karar_verilmis", "İstek onay beklemiyor; karar zaten verilmiş.") from None
    return {"id": request_id, "status": status, "status_label": STATUS_TR[status],
            "message": "Onaylandı; uzlaştırıcı birkaç saniye içinde yazar." if status == "pending"
            else "Onaylanmadı; istek kapandı."}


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
    sel = sql.SQL(", ").join([sql.Identifier(c) for c in ["sys_id", *cols, "source", "sys_updated_on", "canonical"]]
                             + ([sql.Identifier("active")] if rt.has_active else []))
    data = ctx.conn.execute(sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY lower(name), sys_id LIMIT %s OFFSET %s").format(
        sel, t, cond), [*params, limit, offset]).fetchall()
    keys = ["sys_id", *cols, "source", "sys_updated_on", "canonical", *(["active"] if rt.has_active else [])]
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
    used = _usage(ctx, spec, ids)
    clash = {r[0] for r in ctx.conn.execute(sql.SQL(
        "SELECT e.sys_id FROM {t} e JOIN {t} s ON s.name_key = e.name_key AND s.sys_id <> e.sys_id "
        "WHERE e.sys_id = ANY(%s::bpchar[]) AND e.source = 'evren' AND s.source <> 'evren'").format(t=t), (ids,)).fetchall()}
    canon_ids = sorted({i["canonical"] for i in items if i["canonical"]})
    canon_names = dict(ctx.conn.execute(sql.SQL("SELECT sys_id, name FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(t),
                                        (canon_ids,)).fetchall()) if canon_ids else {}
    open_req = dict(ctx.conn.execute(
        "SELECT ref_sys_id, min(status) FROM ingest.reference_edit WHERE table_name = %s AND status IN ('proposed', 'pending') "
        "AND ref_sys_id = ANY(%s::bpchar[]) GROUP BY 1", (table, ids)).fetchall())  # 'pending' < 'proposed'
    for i in items:
        i["source_label"] = SOURCE_TR.get(i["source"], i["source"])
        # Konum: her satır düzenlenir (ServiceNow'dan gelen onaylı ilk düzenlemede devralınır). Öteki tablolar salt okunur;
        # ADR-0090'dan kalan Evren satırının yalnız etkinliği değişir.
        i["editable"] = spec.evren_owned
        i["legacy"] = not spec.evren_owned and i["source"] == "evren"
        i["used_by"] = used.get(i["sys_id"], 0)
        i["conflict"] = i["sys_id"] in clash
        i["alias"] = bool(i["canonical"])
        i["canonical_display"] = canon_names.get(i["canonical"]) if i["canonical"] else None
        i["request"] = open_req.get(i["sys_id"])
        i["pending"] = i["request"] is not None
        i["sys_updated_on"] = i["sys_updated_on"].isoformat() if i["sys_updated_on"] else None
    return {"table": table, "label": spec.label_tr, "total": total, "items": items, "can_write": _can_write(ctx),
            "authority": spec.authority, "evren_owned": spec.evren_owned}


@router.get("/refdata/{table}/{sys_id}/history")
def history(table: str, sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kaydın Evren'deki değişiklik istekleri: kim, ne zaman, neden, ne değişti, kim onayladı, sonuç."""
    ctx.require("cmdb_ci", "read")
    spec = _spec(table)
    data = ctx.conn.execute("""SELECT action, values, reason, requested_by, requested_at, status, result_note,
                                      decided_by, decided_at, decision_note
                                 FROM ingest.reference_edit WHERE table_name = %s AND ref_sys_id = %s
                                ORDER BY requested_at DESC LIMIT 100""", (table, sys_id)).fetchall()
    # Değişen alanlar Türkçe etiket ve okunur değerle (başvuru sys_id'si değil adı)
    shown = _display(ctx, spec, [r[1] for r in data])
    return {"items": [{"action": a, "values": v, "reason": r, "requested_by": by, "requested_at": at.isoformat(),
                       "status": st, "status_label": STATUS_TR[st], "result_note": note, "decided_by": dby,
                       "decided_at": dat.isoformat() if dat else None, "decision_note": dnote,
                       "changes": [{"field": k, "label": _label(spec, k), "value": shown(k, x)} for k, x in _ordered(spec, v)]}
                      for a, v, r, by, at, st, note, dby, dat, dnote in data]}


class RefEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    active: bool | None = None
    reason: str = Field(min_length=10, max_length=2000)


def _name_taken(ctx: Ctx, table: str, name: str, sys_id: str | None) -> dict[str, Any] | None:
    """Aynı adla kayıt ya da aynı adı getirecek açık istek (onay bekleyen yeni kayıt veya ad değişikliği)."""
    key = key_of(table, name)
    row = ctx.conn.execute(sql.SQL("SELECT sys_id, source, name FROM {} WHERE name_key = %s AND sys_id <> %s{} "
                                   "LIMIT 1").format(_t(table), sql.SQL(" AND active") if REFERENCE_TABLES[table].has_active
                                                     else sql.SQL("")), (key, sys_id or "")).fetchone()
    if row:
        return {"sys_id": row[0], "source": SOURCE_TR.get(row[1], row[1]), "name": row[2]}
    req = ctx.conn.execute("""SELECT ref_sys_id FROM ingest.reference_edit WHERE table_name = %s AND status IN ('proposed', 'pending')
                                 AND meta.name_key(values->>'name', %s) = %s AND ref_sys_id <> %s LIMIT 1""",
                           (table, table == "core_company", key, sys_id or "")).fetchone()
    return {"sys_id": req[0], "source": "onay bekleyen istek"} if req else None


def _open_request(ctx: Ctx, table: str, sys_id: str) -> None:
    if ctx.conn.execute("SELECT 1 FROM ingest.reference_edit WHERE table_name = %s AND ref_sys_id = %s "
                        "AND status IN ('proposed', 'pending') LIMIT 1", (table, sys_id)).fetchone():
        raise ApiError(409, "acik_istek", "Bu kayıtta karar ya da uygulama bekleyen bir istek var; önce o sonuçlanmalı.")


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
    if not spec.evren_owned:
        raise _source_owned(spec)
    if body.active is not None:
        raise ApiError(422, "pasiflestirilemez", "Yeni kayıtta etkinlik verilmez.")
    values, errors = clean_values(spec, body.values, creating=True, resolve=_resolver(ctx))
    if errors:
        raise ApiError(422, "gecersiz_alan", "Bazı alanlar doğrulanamadı.", [{"hata": e} for e in errors])
    taken = _name_taken(ctx, table, values["name"], None)
    if taken:
        raise ApiError(409, "ayni_ad", f"Bu adla kayıt var: \"{taken.get('name') or values['name']}\" ({taken['source']}); "
                                       "yazım farkı (büyük/küçük harf, Türkçe harf, ayraç) aynı kayıt sayılır.", [taken])
    sid = uuid.uuid4().hex
    with ctx.conn.transaction():
        rid = _request(ctx, table, sid, "create", values, body.reason)
    return {"sys_id": sid, "request": rid, "status": "proposed", "message": AWAITING}


@router.patch("/refdata/{table}/{sys_id}", status_code=202, dependencies=[Depends(require_csrf)])
def update(table: str, sys_id: str, body: RefEdit, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("reference", "write")
    spec = _spec(table)
    row = ctx.conn.execute(sql.SQL("SELECT source FROM {} WHERE sys_id = %s").format(_t(table)), (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    if body.values and not spec.evren_owned:
        raise _source_owned(spec)
    if body.active is not None and not spec.evren_owned and row[0] != "evren":
        raise ApiError(409, "ana_veri_kaynakta", f"Bu kayıt {SOURCE_TR.get(row[0], row[0])} kaynağından gelir; "
                                                 f"etkinliği de orada değişir.")
    rids: list[str] = []
    if body.values:
        values, errors = clean_values(spec, body.values, creating=False, resolve=_resolver(ctx))
        if errors:
            raise ApiError(422, "gecersiz_alan", "Bazı alanlar doğrulanamadı.", [{"hata": e} for e in errors])
        if values.get("name") and (taken := _name_taken(ctx, table, values["name"], sys_id)):
            raise ApiError(409, "ayni_ad", f"Bu adla kayıt var: \"{taken.get('name') or values['name']}\" "
                                           f"({taken['source']}).", [taken])
    else:
        values = {}
    if body.active is not None and not spec.can_deactivate:
        raise ApiError(422, "pasiflestirilemez", "Bu tabloda kayıt pasifleştirilemez.")
    if not body.values and body.active is None:
        raise ApiError(422, "bos_istek", "Değişecek bir şey yok.")
    _open_request(ctx, table, sys_id)
    with ctx.conn.transaction():
        if body.values:
            rids.append(_request(ctx, table, sys_id, "update", values, body.reason))
        if body.active is not None:
            rids.append(_request(ctx, table, sys_id, "activate" if body.active else "deactivate", {}, body.reason))
    adopt = bool(body.values) and row[0] != "evren"
    return {"sys_id": sys_id, "requests": rids, "status": "proposed", "adopts": adopt,
            "message": AWAITING + (" Kayıt ServiceNow'dan geliyor; onaylanınca Evren'e devralınır, ServiceNow alımı "
                                   "artık ezmez." if adopt else "")}


@router.get("/refdata/{table}/duplicates", response_model=None)
def duplicates(table: str, format: str = Query("json", pattern="^(json|csv)$"),
               ctx: Ctx = Depends(context)) -> dict[str, Any] | Response:
    """Olası mükerrerler (ADR-0099): aynı ad anahtarını taşıyan kanonik satırlar, grup başına önerilen kanonik kayıtla.
    Öneri: konumda Evren satırı; öteki tablolarda kaynaktan gelen, önce kurum dizininin satırı (grupta yetkili kaynak,
    ADR-0101), sonra en çok CI'ın kullandığı satır. ``format=csv``
    kaynak sahibine bildirmek içindir (formül enjeksiyonuna karşı korunmuş hücreler)."""
    ctx.require("cmdb_ci", "read")
    spec = _spec(table)
    t = _t(table)
    live = sql.SQL(" AND active") if REFERENCE_TABLES[table].has_active else sql.SQL("")
    data = ctx.conn.execute(sql.SQL(
        "SELECT sys_id, name, source, name_key FROM {t} WHERE canonical IS NULL{live} AND name_key IN "
        "(SELECT name_key FROM {t} WHERE canonical IS NULL AND name_key <> ''{live} GROUP BY name_key HAVING count(*) > 1) "
        "ORDER BY name_key, name, sys_id LIMIT 2000").format(t=t, live=live)).fetchall()
    ids = [r[0] for r in data]
    used = _usage(ctx, spec, ids)
    aliases = dict(ctx.conn.execute(sql.SQL("SELECT canonical, count(*) FROM {} WHERE canonical = ANY(%s::bpchar[]) "
                                            "GROUP BY 1").format(t), (ids,)).fetchall()) if ids else {}
    busy = {r[0] for r in ctx.conn.execute(
        "SELECT DISTINCT ref_sys_id FROM ingest.reference_edit WHERE table_name = %s AND status IN ('proposed', 'pending') "
        "AND ref_sys_id = ANY(%s::bpchar[])", (table, ids)).fetchall()} if ids else set()
    groups: dict[str, list[dict[str, Any]]] = {}
    for sid, name, source, key in data:
        groups.setdefault(key, []).append({"sys_id": sid, "name": name, "source": source,
                                           "source_label": SOURCE_TR.get(source, source), "used_by": used.get(sid, 0),
                                           "aliases": aliases.get(sid, 0), "pending": sid in busy})

    def rank(r: dict[str, Any]) -> tuple[Any, ...]:
        own = r["source"] == "evren" if spec.evren_owned else r["source"] != "evren"
        return (not own, r["source"] != "entra", -r["used_by"], -r["aliases"], r["name"])

    out = [{"key": k, "rows": sorted(rows, key=rank), "suggested": min(rows, key=rank)["sys_id"]}
           for k, rows in groups.items()]
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Anahtar", "Ad", "Kaynak", "sys_id", "Kullanan CI", "Önerilen kanonik"])
        for g in out:
            for r in g["rows"]:
                w.writerow([safe_cell(g["key"]), safe_cell(r["name"]), safe_cell(r["source_label"]), r["sys_id"],
                            r["used_by"], "evet" if r["sys_id"] == g["suggested"] else ""])
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{table}-mukerrer.csv"'})
    return {"table": table, "label": spec.label_tr, "groups": out, "can_write": _can_write(ctx),
            "note": "Aynı ad anahtarı aynı kayıt demek değildir (ad tek başına kimlik değil). Eşleme kaynak satırını "
                    "değiştirmez; CI'lar kanonik kayda çözülür."}


@router.get("/refdata/{table}/{sys_id}/members")
def members(table: str, sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Grubun üyeleri (M1.3, F1-46): kişi adı, kullanıcı adı, etkinlik ve üyeliğin kaynağı. Salt okunur; üyelik yetkili
    kaynaktan gelir (Entra, bugün ServiceNow). ServiceNow üyeliği rol vermez (C1.9d). Kişisel veri en az: e-posta yok."""
    ctx.require("cmdb_ci", "read")
    if table != "sys_user_group":
        raise ApiError(404, "bulunamadi", "Üyelik yalnız destek gruplarında vardır.")
    if not _SYSID.match(sys_id):
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    if ctx.conn.execute("SELECT 1 FROM ref.sys_user_group WHERE sys_id = %s", (sys_id,)).fetchone() is None:
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    data = ctx.conn.execute("""SELECT u.sys_id, u.name, u.user_name, u.active, m.source
                                 FROM ref.sys_user_grmember m JOIN ref.sys_user u ON u.sys_id = m."user"
                                WHERE m."group" = %s ORDER BY u.active DESC, lower(u.name), u.sys_id LIMIT 1000""",
                            (sys_id,)).fetchall()
    return {"items": [{"sys_id": sid, "name": name, "user_name": user, "active": active, "source": src,
                       "source_label": SOURCE_TR.get(src, src), "grants_roles": src != "servicenow"}
                      for sid, name, user, active, src in data],
            "note": "Üyelik yetkili kaynağından gelir. ServiceNow üyeliği iş yönlendirmesi içindir, rol vermez."}


class AliasBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical: str = Field(pattern=r"^[0-9a-f]{32}$")
    reason: str = Field(min_length=10, max_length=2000)


class ReasonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=2000)


def _ref_row(ctx: Ctx, table: str, sys_id: str) -> tuple[str, str | None]:
    if not _SYSID.match(sys_id):
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    row = ctx.conn.execute(sql.SQL("SELECT name, canonical FROM {} WHERE sys_id = %s").format(_t(table)),
                           (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kayıt yok.")
    return row[0], (row[1].strip() if row[1] else None)


@router.post("/refdata/{table}/{sys_id}/alias", status_code=202, dependencies=[Depends(require_csrf)])
def alias(table: str, sys_id: str, body: AliasBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kaynaktaki mükerrer satırı kanonik kayda eşleme isteği (ADR-0099): dört gözle onaylanır, uzlaştırıcı uygular.
    Kanonik kayıt aynı tablodadır ve kendisi takma ad değildir; takma adı olan kayıt başka kayda eşlenmez (zincir yok)."""
    ctx.require("reference", "write")
    _spec(table)
    name, current = _ref_row(ctx, table, sys_id)
    if body.canonical == sys_id:
        raise ApiError(422, "kendine_esleme", "Kayıt kendine eşlenemez.")
    if current:
        raise ApiError(409, "zaten_esli", "Kayıt zaten bir kanonik kayda eşli; önce eşlemeyi kaldırın.")
    target_name, target_canon = _ref_row(ctx, table, body.canonical)
    if target_canon:
        raise ApiError(409, "kanonik_takma_ad", f"\"{target_name}\" kendisi bir takma ad; kanonik kayıt takma ad olamaz.")
    if ctx.conn.execute(sql.SQL("SELECT 1 FROM {} WHERE canonical = %s LIMIT 1").format(_t(table)), (sys_id,)).fetchone():
        raise ApiError(409, "takma_adlari_var", "Bu kayda eşlenmiş takma adlar var; önce onları yeni kanonik kayda eşleyin.")
    _open_request(ctx, table, sys_id)
    with ctx.conn.transaction():
        rid = _request(ctx, table, sys_id, "alias", {"canonical": body.canonical}, body.reason)
    return {"sys_id": sys_id, "request": rid, "status": "proposed",
            "message": f"\"{name}\" → \"{target_name}\" eşlemesi onaya gönderildi. Onaylanınca CI'lar kanonik kayda "
                       "çözülür; kaynak satırı değişmez."}


@router.post("/refdata/{table}/{sys_id}/unalias", status_code=202, dependencies=[Depends(require_csrf)])
def unalias(table: str, sys_id: str, body: ReasonBody, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("reference", "write")
    _spec(table)
    name, current = _ref_row(ctx, table, sys_id)
    if not current:
        raise ApiError(409, "esli_degil", "Kayıt bir kanonik kayda eşli değil.")
    _open_request(ctx, table, sys_id)
    with ctx.conn.transaction():
        rid = _request(ctx, table, sys_id, "unalias", {}, body.reason)
    return {"sys_id": sys_id, "request": rid, "status": "proposed",
            "message": f"\"{name}\" eşlemesinin kaldırılması onaya gönderildi."}


class RefImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str = Field(min_length=1, max_length=2_000_000)
    reason: str = Field(min_length=10, max_length=2000)
    apply: bool = False


@router.post("/refdata/{table}/import", dependencies=[Depends(require_csrf)])
def import_csv(table: str, body: RefImport, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """CSV ile toplu giriş (yalnız konum): önce önizleme (``apply: false``), sonra uygulama. Yeni kayıt ve değişen kayıt
    onay bekleyen istek olur (ServiceNow'dan gelen konum onaylanınca devralınır); tekrar ve geçersiz satır atlanır."""
    ctx.require("reference", "write")
    spec = _spec(table)
    if not spec.evren_owned:
        raise _source_owned(spec)
    parsed, errors = parse_csv(spec, body.csv)
    if errors:
        raise ApiError(422, "gecersiz_csv", "CSV okunamadı.", [{"hata": e} for e in errors])
    cols = [f.name for f in spec.fields if f.name != "name"]
    existing = {}
    for r in ctx.conn.execute(sql.SQL("SELECT sys_id, name_key, source{} FROM {} WHERE canonical IS NULL").format(
            sql.SQL("").join(sql.SQL(", {}").format(sql.Identifier(c)) for c in cols), _t(table))).fetchall():
        existing[r[1]] = (r[0], r[2], dict(zip(cols, r[3:], strict=True)))
    plan = plan_csv(spec, parsed, existing, _resolver(ctx))
    busy = {r[0] for r in ctx.conn.execute(
        "SELECT DISTINCT ref_sys_id FROM ingest.reference_edit WHERE table_name = %s AND status IN ('proposed', 'pending')",
        (table,)).fetchall()}
    waiting = {key_of(table, r[0]) for r in ctx.conn.execute(
        "SELECT values->>'name' FROM ingest.reference_edit WHERE table_name = %s AND action = 'create' "
        "AND status IN ('proposed', 'pending')", (table,)).fetchall()}
    for p in plan:  # açık isteği olan kayıt ya da onay bekleyen yeni kayıtla aynı ad: ikinci istek açılmaz
        if (p["action"] == "update" and p["sys_id"] in busy) or (p["action"] == "create" and key_of(table, p["name"]) in waiting):
            p.update(action="invalid", errors=["Bu kayıtta karar ya da uygulama bekleyen bir istek var"])
    counts: dict[str, int] = {}
    for p in plan:
        counts[p["action"]] = counts.get(p["action"], 0) + 1
    if body.apply:
        batch = uuid.uuid4().hex
        ids: dict[str, str] = {}
        for p in plan:
            if p["action"] == "create":
                ids[f"pending:{key_of(table, p['name'])}"] = uuid.uuid4().hex
        with ctx.conn.transaction():  # toplu giriş bütün olarak (yarım dosya kalmaz)
            for p in plan:
                if p["action"] not in ("create", "update"):
                    continue
                values = {k: ids.get(v, v) if isinstance(v, str) else v for k, v in p["values"].items()}
                sid = ids[f"pending:{key_of(table, p['name'])}"] if p["action"] == "create" else p["sys_id"]
                _request(ctx, table, sid, p["action"], values, body.reason, batch)
    return {"table": table, "applied": body.apply, "counts": counts, "rows": plan[:500], "total_rows": len(plan),
            "message": (f"{counts.get('create', 0)} yeni, {counts.get('update', 0)} güncelleme isteği onaya gönderildi."
                        if body.apply else "Önizleme: hiçbir şey yazılmadı.")}
