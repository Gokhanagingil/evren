"""Lisans yönetimi (Z1.6, F3-11, ADR-0071): lisans hakları, CMDB'den kullanım ve uyum.

Hak ``sam.alm_license``'tadır (Lisans yöneticisi girer; her değişiklik ``sam.alm_license_history``'de). Katalog
yürürlükteki politikadır (``ctx.policy_md.licensing_policy``; panelden değişir, ADR-0067). Kullanım okuma anında CMDB'den
türetilir: ürünün eşleşme koşulu sözlükten (``evren_core.licensing.match_sql``), taşıyan bilgisayar "Runs on", host
"Virtualized by" ilişkisinden. Uyum kurum düzeyindedir: sayılar bütün CMDB'den hesaplanır, CI listesine iniş okuma
yetkisiyle süzülür.
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.controls import breaker_states
from evren_core.governance import NOT_RETIRED_SQL
from evren_core.licensing import (
    KIND_TR,
    LICENSE_TYPES,
    METRICS,
    STATUS_TR,
    compliance,
    entitlement_active,
    match_sql,
    usage,
)
from evren_core.metadata import metadata_field_resolver
from evren_core.normalize import ascii_fold

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from ..importing import FORMULA_START, _delimiter

router = APIRouter(prefix="/api/v1", tags=["lisanslar"])

ORDER = {"over": 0, "unlicensed": 1, "inconclusive": 2, "ok": 3, "not_measurable": 4, "unused": 5}
MAX_IMPORT_ROWS = 2000
MAX_IMPORT_CHARS = 1_000_000
_CODE = r"^[A-Za-z0-9-]{2,40}$"
_KEY = r"^[A-Za-z0-9._:-]{8,128}$"
COLUMNS = ("display_name", "product", "license_metric", "license_type", "purchased_rights", "start_date", "end_date",
           "supplier", "contract", "po_number", "note")
#: CSV başlıkları: alan adı ya da Türkçe karşılığı (harf ve boşluk önemsiz)
HEADERS = {"display_name": "ad", "product": "urun", "license_metric": "olcut", "license_type": "tur",
           "purchased_rights": "adet", "start_date": "baslangic", "end_date": "bitis", "supplier": "tedarikci",
           "contract": "sozlesme", "po_number": "siparisno", "note": "not"}


def today() -> date:
    return datetime.now(UTC).date()


def _usage_rows(ctx: Ctx, md: Any, product: Any) -> list[tuple[Any, ...]]:
    match, params = match_sql(md, product, "c")
    cores = {a: metadata_field_resolver(md, "cmdb_ci_computer", a)("cpu_core_count").sql for a in ("comp", "hostc")}
    q = f"""
SELECT c.sys_id, comp.sys_id, {cores['comp']}, hostc.sys_id, {cores['hostc']}
  FROM cmdb.cmdb_ci c
  LEFT JOIN LATERAL (SELECT r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                      WHERE r.parent = c.sys_id AND t.name = 'Runs on::Runs' ORDER BY r.child LIMIT 1) ro ON true
  JOIN cmdb.cmdb_ci comp ON comp.sys_id = coalesce(ro.child, c.sys_id)
  LEFT JOIN LATERAL (SELECT r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                      WHERE r.parent = comp.sys_id AND t.name = 'Virtualized by::Virtualizes'
                      ORDER BY r.child LIMIT 1) vh ON true
  JOIN cmdb.cmdb_ci hostc ON hostc.sys_id = coalesce(vh.child, comp.sys_id)
 WHERE {match} AND {NOT_RETIRED_SQL}"""  # noqa: S608  # nosec B608 - alanlar sözlükten, değerler parametre
    return ctx.conn.execute(q, params).fetchall()


def _collection(ctx: Ctx, md: Any, metric: str, states: dict[str, str]) -> bool:
    roles = ["Discovery"] + (["Virtualization"] if metric in ("host", "host_core") else [])
    deps = [s.name for r in roles for s in md.sources.sources_in_role(r)]
    return all(states.get(d) == "ok" for d in deps)


def _entitlements(ctx: Ctx) -> list[dict[str, Any]]:
    rows = ctx.conn.execute(
        """SELECT sys_id, number, display_name, product, license_metric, license_type, purchased_rights, start_date,
                  end_date, supplier, contract, po_number, note, state, created_by, created_at, updated_by, updated_at,
                  retired_by, retired_at, retire_reason
             FROM sam.alm_license ORDER BY state, product, number""").fetchall()
    keys = ("sys_id", "number", "display_name", "product", "license_metric", "license_type", "purchased_rights",
            "start_date", "end_date", "supplier", "contract", "po_number", "note", "state", "created_by", "created_at",
            "updated_by", "updated_at", "retired_by", "retired_at", "retire_reason")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def _require(ctx: Ctx, op: str) -> None:
    ctx.require("license", op)


def product_compliance(ctx: Ctx, md: Any, ents: list[dict[str, Any]], now: date,
                       states: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Katalogdaki her ürün için hak, kullanım ve uyum (sayfa ve politika provası aynı hesabı kullanır)."""
    pol = md.licensing_policy
    states = breaker_states(ctx.conn) if states is None else states
    by_product: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in ents:
        by_product[e["product"]].append(e)
    warn_until = now + timedelta(days=pol.expiry_warn_days)
    products = []
    for p in pol.products:
        own = by_product.get(p.id, [])
        active = [e for e in own if entitlement_active(e["start_date"], e["end_date"], e["state"], now)]
        rights = sum(e["purchased_rights"] for e in active if e["license_metric"] == p.metric)
        mismatched = sum(1 for e in active if e["license_metric"] != p.metric)
        use = usage(_usage_rows(ctx, md, p), p.metric) if p.measurable else usage([], p.metric)
        c = compliance(p, rights, use, collection_complete=_collection(ctx, md, p.metric, states))
        reasons = list(c.reasons)
        if mismatched:
            reasons.append(f"{mismatched} hak başka ölçütle girilmiş; kataloğun ölçütü {METRICS[p.metric].lower()}.")
        expiring = [{"number": e["number"], "display_name": e["display_name"], "end_date": e["end_date"].isoformat()}
                    for e in active if e["end_date"] and e["end_date"] <= warn_until]
        products.append({
            "id": p.id, "label": p.label, "publisher": p.publisher, "kind": p.kind, "kind_tr": KIND_TR[p.kind],
            "metric": p.metric, "metric_tr": METRICS[p.metric], "measurable": p.measurable, "rights": c.rights,
            "used": c.used, "delta": c.delta, "status": c.status, "status_tr": c.status_tr, "reasons": reasons,
            "cis": use.cis, "hosts": use.hosts, "unknown": use.unknown, "entitlements": len(active),
            "expiring": expiring, "scope": f"lisans.{p.id}"})
    products.sort(key=lambda x: (ORDER[x["status"]], x["delta"], x["label"].casefold()))
    return products


@router.get("/licenses")
def licenses(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Uyum: ürün başına hak, kullanım, fark ve durum; haklar ve süresi yaklaşanlar."""
    _require(ctx, "read")
    md = ctx.policy_md
    pol = md.licensing_policy
    now = today()
    ents = _entitlements(ctx)
    products = product_compliance(ctx, md, ents, now)
    catalog = {p.id for p in pol.products}
    counts = dict.fromkeys(ORDER, 0)
    for x in products:
        counts[x["status"]] += 1
    expiring_all = sorted((dict(e, product=x["label"]) for x in products for e in x["expiring"]),
                          key=lambda e: e["end_date"])
    idle = sum(1 for x in products if x["status"] == "ok" and x["delta"] > 0)  # ölçütler farklı: ürün sayısı
    over = counts["over"] + counts["unlicensed"]
    if not pol.products:
        summary = "Lisans kataloğu boş: Politikalar → Lisans kataloğuna ürün ekleyin."
    elif over:
        worst = min((x for x in products if x["status"] in ("over", "unlicensed")), key=lambda x: x["delta"])
        summary = (f"{over} üründe hak kullanımı karşılamıyor (en büyük açık: {worst['label']}, "
                   f"{-worst['delta']} {worst['metric_tr'].lower()} eksik).")
    else:
        summary = "Ölçülebilen bütün ürünlerde hak kullanımı karşılıyor."
    if counts["inconclusive"]:
        summary += f" {counts['inconclusive']} üründe sonuç kesin değil (veri eksik)."
    if expiring_all:
        summary += f" {len(expiring_all)} hakkın süresi {pol.expiry_warn_days} gün içinde bitiyor."
    return {
        "summary": summary, "today": now.isoformat(), "counts": counts, "counts_tr": STATUS_TR, "products": products,
        "entitlements": [dict(e, active=entitlement_active(e["start_date"], e["end_date"], e["state"], now),
                              product_label=next((p.label for p in pol.products if p.id == e["product"]), None),
                              metric_tr=METRICS[e["license_metric"]],
                              license_type_tr=LICENSE_TYPES[e["license_type"]]) for e in ents],
        "uncataloged": sorted({e["product"] for e in ents if e["product"] not in catalog and e["state"] == "active"}),
        "expiring": expiring_all, "idle_products": idle, "expiry_warn_days": pol.expiry_warn_days,
        "metrics": METRICS, "license_types": LICENSE_TYPES,
        "catalog": [{"id": p.id, "label": p.label, "metric": p.metric} for p in pol.products],
        "can": {"write": ctx.grant("license", "write").allowed, "policy": ctx.grant("policy", "policy_draft").allowed},
        "note": "Kullanım CMDB'den okuma anında sayılır. Ölçüt kurumun sözleşmesine göredir (Politikalar → Lisans "
                "kataloğu). Kullanıcı ve abonelik ölçütleri CMDB'den sayılamaz.",
    }


# ---------------------------------------------------------------------------------------------- CI listesine iniş
def scope_sql(ctx: Ctx, scope: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
    """``lisans.<ürün>``: ürünü kullanan CI'lar (katalog eşlemesi)."""
    if not scope.startswith("lisans."):
        return None
    p = ctx.policy_md.licensing_policy.product(scope[7:])
    if p is None:
        return None
    return match_sql(ctx.policy_md, p, alias)


def scope_label(ctx: Ctx, scope: str) -> str | None:
    p = ctx.policy_md.licensing_policy.product(scope[7:]) if scope.startswith("lisans.") else None
    return f"Lisans: {p.label}" if p else None


# ---------------------------------------------------------------------------------------------- hak girişi
class EntitlementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=2, max_length=120)
    product: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,59}$")
    license_metric: Literal["installation", "core", "host", "host_core", "user", "subscription"]
    license_type: Literal["perpetual", "subscription"] = "perpetual"
    purchased_rights: int = Field(ge=0, le=10_000_000)
    start_date: date | None = None
    end_date: date | None = None
    supplier: str | None = Field(default=None, pattern=_CODE)
    contract: str | None = Field(default=None, pattern=_CODE)
    po_number: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=1000)


class EntitlementCreate(EntitlementIn):
    idempotency_key: str = Field(pattern=_KEY)


class EntitlementPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    license_type: Literal["perpetual", "subscription"] | None = None
    purchased_rights: int | None = Field(default=None, ge=0, le=10_000_000)
    start_date: date | None = None
    end_date: date | None = None
    supplier: str | None = Field(default=None, pattern=_CODE)
    contract: str | None = Field(default=None, pattern=_CODE)
    po_number: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=1000)
    change_note: str = Field(min_length=10, max_length=1000)


class RetireIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=1000)


def _check(ctx: Ctx, values: dict[str, Any]) -> list[str]:
    """Kataloğa göre denetim (Türkçe; girdi yansıtılmaz)."""
    errs = []
    p = ctx.policy_md.licensing_policy.product(values["product"])
    if p is None:
        errs.append("Ürün lisans kataloğunda yok (Politikalar → Lisans kataloğu).")
    elif values["license_metric"] != p.metric:
        errs.append(f"Bu ürün kurumun kataloğunda {METRICS[p.metric].lower()} ölçütüyle sayılıyor; hak aynı ölçütle "
                    "girilmeli.")
    if values.get("license_type") == "subscription" and not values.get("end_date"):
        errs.append("Abonelikte bitiş tarihi gerekli.")
    s, e = values.get("start_date"), values.get("end_date")
    if s and e and e < s:
        errs.append("Bitiş tarihi başlangıçtan önce olamaz.")
    return errs


def _json(values: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in values.items()}


def _insert(cur: Any, values: dict[str, Any], who: str, note: str | None) -> tuple[str, str]:
    sys_id, number = cur.execute(
        f"""INSERT INTO sam.alm_license ({', '.join(COLUMNS)}, created_by)
            VALUES ({', '.join(['%s'] * len(COLUMNS))}, %s) RETURNING sys_id, number""",  # noqa: S608  # nosec B608
        [*(values.get(k) for k in COLUMNS), who]).fetchone()
    cur.execute("INSERT INTO sam.alm_license_history (license, by, action, after, note) VALUES (%s, %s, 'create', %s, %s)",
                (sys_id, who, Jsonb(_json({k: values.get(k) for k in COLUMNS})), note))
    return sys_id, number


@router.post("/licenses/entitlements", dependencies=[Depends(require_csrf)], status_code=201)
def create_entitlement(body: EntitlementCreate, ctx: Ctx = Depends(context)) -> JSONResponse:
    _require(ctx, "write")
    values = body.model_dump(exclude={"idempotency_key"})
    errs = _check(ctx, values)
    if errs:
        raise ApiError(422, "gecersiz_hak", "Lisans hakkı kaydedilemedi.", [{"hata": e} for e in errs])
    p = ctx.principal
    digest = request_hash("license", _json(values))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        sys_id, number = _insert(cur, values, p.audit_id, None)
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_create', %s, 'allow', %s)",
                    (p.audit_id, f"alm_license:{sys_id}", Jsonb({"number": number, "product": values["product"],
                                                                  "purchased_rights": values["purchased_rights"]})))
        response = {"sys_id": sys_id, "number": number, "message": f"Lisans hakkı kaydedildi ({number})."}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/licenses/entitlements", digest, 201, response)
    return JSONResponse(response, status_code=201)


def _row(ctx: Ctx, sys_id: str) -> dict[str, Any]:
    row = next((e for e in _entitlements(ctx) if e["sys_id"] == sys_id), None)
    if row is None:
        raise ApiError(404, "bulunamadi", "Lisans hakkı bulunamadı.")
    return row


@router.get("/licenses/entitlements/{sys_id}")
def entitlement_detail(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "read")
    row = _row(ctx, sys_id)
    history = [{"at": a, "by": b, "action": c, "before": d, "after": e, "note": n} for a, b, c, d, e, n in
               ctx.conn.execute("""SELECT at, by, action, before, after, note FROM sam.alm_license_history
                                    WHERE license = %s ORDER BY at, id""", (sys_id,)).fetchall()]
    return {**row, "history": history}


@router.patch("/licenses/entitlements/{sys_id}", dependencies=[Depends(require_csrf)])
def update_entitlement(sys_id: str, body: EntitlementPatch, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "write")
    before = _row(ctx, sys_id)
    if before["state"] != "active":
        raise ApiError(409, "emekli", "Emekliye ayrılmış hak değiştirilemez.")
    changes = {k: v for k, v in body.model_dump(exclude={"change_note"}, exclude_unset=True).items() if v != before[k]}
    if not changes:
        raise ApiError(422, "degisiklik_yok", "Değişen alan yok.")
    after = {k: before[k] for k in COLUMNS} | changes
    errs = _check(ctx, after)
    if errs:
        raise ApiError(422, "gecersiz_hak", "Lisans hakkı kaydedilemedi.", [{"hata": e} for e in errs])
    p = ctx.principal
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        sets = ", ".join(f"{k} = %s" for k in changes)  # alan adları modelden (sabit liste)
        cur.execute(f"UPDATE sam.alm_license SET {sets}, updated_by = %s, updated_at = now() WHERE sys_id = %s",  # noqa: S608  # nosec B608
                    [*changes.values(), p.audit_id, sys_id])
        cur.execute("""INSERT INTO sam.alm_license_history (license, by, action, before, after, note)
                       VALUES (%s, %s, 'update', %s, %s, %s)""",
                    (sys_id, p.audit_id, Jsonb(_json({k: before[k] for k in changes})), Jsonb(_json(changes)),
                     body.change_note))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_update', %s, 'allow', %s)",
                    (p.audit_id, f"alm_license:{sys_id}", Jsonb({"number": before["number"], "fields": sorted(changes)})))
    return {"sys_id": sys_id, "message": f"Lisans hakkı güncellendi ({before['number']})."}


@router.post("/licenses/entitlements/{sys_id}/retire", dependencies=[Depends(require_csrf)])
def retire_entitlement(sys_id: str, body: RetireIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "write")
    before = _row(ctx, sys_id)
    if before["state"] != "active":
        raise ApiError(409, "emekli", "Hak zaten emekliye ayrılmış.")
    p = ctx.principal
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("""UPDATE sam.alm_license SET state = 'retired', retired_by = %s, retired_at = now(), retire_reason = %s
                        WHERE sys_id = %s""", (p.audit_id, body.reason.strip(), sys_id))
        cur.execute("""INSERT INTO sam.alm_license_history (license, by, action, before, after, note)
                       VALUES (%s, %s, 'retire', %s, %s, %s)""",
                    (sys_id, p.audit_id, Jsonb({"state": "active"}), Jsonb({"state": "retired"}), body.reason.strip()))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_retire', %s, 'allow', %s)",
                    (p.audit_id, f"alm_license:{sys_id}", Jsonb({"number": before["number"]})))
    return {"sys_id": sys_id, "message": f"Lisans hakkı emekliye ayrıldı ({before['number']}); geçmişi saklanır."}


# ---------------------------------------------------------------------------------------------- CSV ile yükleme
class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str = Field(min_length=1, max_length=MAX_IMPORT_CHARS)
    file_name: str | None = Field(default=None, max_length=255)
    idempotency_key: str | None = Field(default=None, pattern=_KEY)


def _parse(ctx: Ctx, text: str) -> tuple[list[dict[str, Any]], list[str]]:
    text = text.lstrip("﻿")
    if not text.strip():
        raise ApiError(422, "bos_dosya", "Dosya boş.")
    delim = _delimiter(text.splitlines()[0])
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True))
    except csv.Error:
        raise ApiError(422, "csv_bozuk", "CSV ayrıştırılamadı (tırnak işaretlerini denetleyin).") from None
    header, body = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    if len(body) > MAX_IMPORT_ROWS:
        raise ApiError(422, "cok_satir", f"Tek dosyada en çok {MAX_IMPORT_ROWS} hak yüklenebilir.")
    names = {k: k for k in COLUMNS} | {v: k for k, v in HEADERS.items()}
    cols: dict[int, str] = {}
    ignored = []
    for i, h in enumerate(header):
        key = names.get(h.strip().lower()) or names.get(re.sub(r"[^a-z]", "", ascii_fold(h)))
        if key and key not in cols.values():
            cols[i] = key
        else:
            ignored.append(h.strip()[:60])
    missing = [k for k in ("display_name", "product", "license_metric", "purchased_rights") if k not in cols.values()]
    if missing:
        raise ApiError(422, "eksik_sutun", "Zorunlu sütunlar eksik.", [{"sutun": m} for m in missing])
    out = []
    for n, cells in enumerate(body, start=1):
        raw = {cols[i]: c.strip() for i, c in enumerate(cells) if i in cols and c.strip()}
        errs = []
        if any(v.startswith(FORMULA_START) for v in raw.values()):
            errs.append("Formül olabilecek değer (=, +, @ ile başlıyor) kabul edilmez.")
        else:
            try:
                values = EntitlementIn(**{**raw, "purchased_rights": int(raw.get("purchased_rights", "x"))}).model_dump()
                errs = _check(ctx, values)
            except (ValueError, TypeError) as exc:
                values = {}
                errs = [_pydantic_tr(exc)]
        out.append({"row": n, "values": _json(values) if not errs else {}, "errors": errs,
                    "display_name": raw.get("display_name", "")[:120], "product": raw.get("product", "")[:60]})
    return out, ignored


def _pydantic_tr(exc: Exception) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        fields = sorted({str(e.get("loc", ["?"])[0]) for e in errors()})
        return "Geçersiz alanlar: " + ", ".join(fields)
    return "Adet tam sayı olmalı."


@router.post("/licenses/entitlements/import/preview", dependencies=[Depends(require_csrf)])
def import_preview(body: ImportIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "write")
    rows, ignored = _parse(ctx, body.csv)
    return {"rows": rows, "ignored_columns": ignored, "valid": sum(1 for r in rows if not r["errors"]),
            "invalid": sum(1 for r in rows if r["errors"]), "max_rows": MAX_IMPORT_ROWS}


@router.post("/licenses/entitlements/import", dependencies=[Depends(require_csrf)], status_code=201)
def import_commit(body: ImportIn, ctx: Ctx = Depends(context)) -> JSONResponse:
    _require(ctx, "write")
    if not body.idempotency_key:
        raise ApiError(422, "idempotency_key_yok", "Onay isteği idempotency_key ister.")
    rows, _ignored = _parse(ctx, body.csv)
    valid = [r for r in rows if not r["errors"]]
    if not valid:
        raise ApiError(422, "gecerli_satir_yok", "Yüklenebilecek geçerli satır yok; önizlemedeki hataları düzeltin.")
    p = ctx.principal
    digest = request_hash("license-import", body.csv)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        numbers = []
        for r in valid:
            values = {k: (date.fromisoformat(v) if k in ("start_date", "end_date") and v else v)
                      for k, v in r["values"].items()}
            numbers.append(_insert(cur, values, p.audit_id, f"Dosyadan yüklendi: {body.file_name or 'CSV'}")[1])
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_import', 'alm_license', 'allow', %s)",
                    (p.audit_id, Jsonb({"file_name": body.file_name, "rows": len(valid),
                                        "skipped": len(rows) - len(valid), "numbers": numbers[:200]})))
        response = {"created": len(valid), "skipped": len(rows) - len(valid), "numbers": numbers,
                    "message": f"{len(valid)} lisans hakkı yüklendi."}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/licenses/entitlements/import", digest, 201, response)
    return JSONResponse(response, status_code=201)
