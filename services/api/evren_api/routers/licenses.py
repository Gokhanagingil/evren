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
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.controls import breaker_states
from evren_core.governance import NOT_RETIRED_SQL, not_retired_sql
from evren_core.licensing import (
    DEVICE_TR,
    LICENSE_TYPES,
    METRICS,
    STATUS_ORDER,
    STATUS_TR,
    allocation_scope_sql,
    entitlement_active,
    entitlements,
    grc_notes,
    match_sql,
)
from evren_core.licensing import product_compliance as core_compliance
from evren_core.normalize import ascii_fold

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from ..importing import FORMULA_START, _delimiter

router = APIRouter(prefix="/api/v1", tags=["lisanslar"])

ORDER = STATUS_ORDER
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


def _entitlements(ctx: Ctx) -> list[dict[str, Any]]:
    return entitlements(ctx.conn)


Mirror = tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]


def _grc_mirror(ctx: Ctx) -> Mirror:
    """GRC Platformu'ndaki tedarikçi ve sözleşme kodlarının yansıması (görev çalışanı eşitler; boşsa GRC bağlı değil)."""
    sup = {c: {"name": n, "status": st} for c, n, st in
           ctx.conn.execute("SELECT code, name, status FROM sam.grc_supplier").fetchall()}
    con = {c: {"supplier": sp, "title": t, "end_date": e, "status": st} for c, sp, t, e, st in
           ctx.conn.execute("SELECT code, supplier, title, end_date, status FROM sam.grc_contract").fetchall()}
    return sup, con


def _require(ctx: Ctx, op: str) -> None:
    ctx.require("license", op)


def product_compliance(ctx: Ctx, md: Any, ents: list[dict[str, Any]], now: date,
                       states: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Çekirdekteki hesap (sayfa ve politika provası)."""
    return core_compliance(ctx.conn, md, ents, now, breaker_states(ctx.conn) if states is None else states)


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
    sup, con = _grc_mirror(ctx)
    sync = ctx.conn.execute("SELECT synced_at, suppliers, contracts, error, tried_at FROM sam.grc_sync").fetchone()
    tasks = {ref: {"sys_id": sid, "number": num, "due_at": due.isoformat(), "assigned": grp is not None}
             for sid, num, ref, due, grp in ctx.conn.execute(
                 "SELECT sys_id, number, source_ref, due_at, assignee_group FROM gov.task "
                 "WHERE source = 'license' AND state = 'open'").fetchall()}
    for x in products:
        x["task"] = tasks.get(f"product:{x['id']}")
    rows = []
    for e in ents:
        s_, c_ = sup.get(e["supplier"] or ""), con.get(e["contract"] or "")
        rows.append(dict(e, active=entitlement_active(e["start_date"], e["end_date"], e["state"], now),
                         product_label=next((p.label for p in pol.products if p.id == e["product"]), None),
                         metric_tr=METRICS[e["license_metric"]], license_type_tr=LICENSE_TYPES[e["license_type"]],
                         supplier_name=s_["name"] if s_ else None, contract_title=c_["title"] if c_ else None,
                         contract_end=c_["end_date"].isoformat() if c_ and c_["end_date"] else None,
                         grc_notes=grc_notes(e, sup, con, now) if e["state"] == "active" else [],
                         task=tasks.get(f"expiring:{e['sys_id']}")))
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
    noted = sum(1 for e in rows if e["grc_notes"])
    if noted:
        summary += f" {noted} hakta tedarikçi ya da sözleşme GRC Platformu'ndaki kayıtla uyuşmuyor."
    return {
        "summary": summary, "today": now.isoformat(), "counts": counts, "counts_tr": STATUS_TR, "products": products,
        "entitlements": rows,
        "grc": {"synced_at": sync[0].isoformat() if sync and sync[0] else None, "suppliers": sync[1] if sync else 0,
                "contracts": sync[2] if sync else 0, "error": sync[3] if sync else None,
                "tried_at": sync[4].isoformat() if sync and sync[4] else None},
        "supplier_options": sorted(({"code": k, "name": v["name"]} for k, v in sup.items()
                                    if v["status"] not in ("terminated",)), key=lambda x: x["code"])[:500],
        "contract_options": sorted(({"code": k, "title": v["title"], "supplier": v["supplier"]} for k, v in con.items()
                                    if v["status"] not in ("terminated", "expired")), key=lambda x: x["code"])[:500],
        "tasks": {"open": len(tasks), "enabled": pol.tasks_enabled, "group": pol.task_group},
        "uncataloged": sorted({e["product"] for e in ents if e["product"] not in catalog and e["state"] == "active"}),
        "expiring": expiring_all, "idle_products": idle, "expiry_warn_days": pol.expiry_warn_days,
        "metrics": METRICS, "license_types": LICENSE_TYPES,
        "catalog": [{"id": p.id, "label": p.label, "metric": p.metric} for p in pol.products],
        "can": {"write": ctx.grant("license", "write").allowed, "policy": ctx.grant("policy", "policy_draft").allowed},
        "note": "Kullanım CMDB'den okuma anında sayılır. Ölçüt kurumun sözleşmesine göredir (Politikalar → Lisans "
                "kataloğu). Kullanıcı ve abonelik ölçütleri CMDB'den sayılamaz.",
    }


# ---------------------------------------------------------------------------------------------- CI listesine iniş
#: Atama kapsamları (C1.5b, ADR-0086): ``lisans.<ürün>.<tür>``
ALLOC_SCOPES = {"atanmis": "hakkı atanmış", "atamasiz": "kullanıyor, ataması yok", "kullanmayan": "atanmış, kullanmıyor"}


def _split_scope(ctx: Ctx, scope: str) -> tuple[Any, str | None] | None:
    if not scope.startswith("lisans."):
        return None
    rest = scope[7:]
    which = None
    head, _, tail = rest.rpartition(".")
    if head and tail in ALLOC_SCOPES:
        rest, which = head, tail
    p = ctx.policy_md.licensing_policy.product(rest)
    return (p, which) if p else None


def scope_sql(ctx: Ctx, scope: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
    """``lisans.<ürün>``: ürünü kullanan CI'lar (katalog eşlemesi); ``lisans.<ürün>.atanmis|atamasiz|kullanmayan``:
    hakkı atanmış, ürünü kullanıp ataması olmayan, hakkı atanıp ürünü kullanmayan cihazlar."""
    found = _split_scope(ctx, scope)
    if found is None:
        return None
    p, which = found
    if which is None:
        # Kullanan CI'lar: ürün sayfasındaki kullanım sayısı gibi emekliyi saymaz (C1.10)
        where, params = match_sql(ctx.policy_md, p, alias)
        return f"({where}) AND {not_retired_sql(alias)}", params
    return allocation_scope_sql(ctx.policy_md, p, which, alias)


def scope_label(ctx: Ctx, scope: str) -> str | None:
    found = _split_scope(ctx, scope)
    if found is None:
        return None
    p, which = found
    return f"Lisans: {p.label}" + (f" · {ALLOC_SCOPES[which]}" if which else "")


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


def _check(ctx: Ctx, values: dict[str, Any], grc: Mirror | None = None) -> list[str]:
    """Kataloğa ve (bağlıysa) GRC Platformu'ndaki tedarikçi ve sözleşme kayıtlarına göre denetim (Türkçe; girdi
    yansıtılmaz). Yansıma boşsa GRC denetimi yapılmaz."""
    errs = []
    sup, con = grc if grc is not None else _grc_mirror(ctx)
    if sup or con:
        sc, cc = values.get("supplier"), values.get("contract")
        if sc and sc not in sup:
            errs.append("Tedarikçi kodu GRC Platformu'nda yok; GRC'deki tedarikçi kodunu girin.")
        c = con.get(cc) if cc else None
        if cc and c is None:
            errs.append("Sözleşme kodu GRC Platformu'nda yok; GRC'deki sözleşme kodunu girin.")
        elif c and sc and c["supplier"] and c["supplier"] != sc:
            errs.append("Sözleşme GRC Platformu'nda başka bir tedarikçiye bağlı.")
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
    allocs = []
    rows = ctx.conn.execute(
        f"""SELECT a.sys_id, a.allocated_to, c.name, c.sys_class_name, a.quantity, a.note, a.created_by, a.created_at,
                   NOT {NOT_RETIRED_SQL}
              FROM sam.alm_entitlement_asset a JOIN cmdb.cmdb_ci c ON c.sys_id = a.allocated_to
             WHERE a.licensed_by = %s AND a.state = 'active' ORDER BY lower(c.name)""",  # noqa: S608  # nosec B608
        (sys_id,)).fetchall()
    shown = ctx.readable_cis([r[1] for r in rows])
    pres = ctx.state.presenter
    for aid, ci, name, cls, qty, note, by, at, retired in rows:
        allocs.append({"sys_id": aid, "ci": ci, "ci_name": (name or "(adsız)") if ci in shown else "(görme yetkiniz olmayan CI)",
                       "hidden": ci not in shown, "class_label": pres.class_label(cls), "quantity": qty, "note": note,
                       "created_by": by, "created_at": at.isoformat(), "retired": bool(retired)})
    # Emekli CI'daki atama hakkı tüketmez (ürün sayfasındaki "hakkı aşan" ve atama sınırıyla aynı; C1.10); kaldırılmalı
    total = sum(a["quantity"] for a in allocs if not a["retired"])
    stale = sum(a["quantity"] for a in allocs if a["retired"])
    metric = row["license_metric"]
    return {**row, "history": history, "allocations": allocs, "allocated": total, "stale_allocated": stale,
            "allocatable": row["state"] == "active" and metric in DEVICE_COLUMN_METRICS,
            "device_tr": DEVICE_TR.get(metric, "cihaz")}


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
    if "purchased_rights" in changes:
        used = _allocated(ctx, sys_id)
        if changes["purchased_rights"] < used:
            errs.append(f"Bu haktan {used} atanmış; adet bundan az olamaz. Önce atamaları kaldırın.")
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


# ---------------------------------------------------------------------------------------------- atama (C1.5b)
#: Cihaza atanabilen ölçütler: kullanıcı ve abonelik ölçütü cihaza bağlanmaz
DEVICE_COLUMN_METRICS = ("installation", "core", "host", "host_core")
_HOSTS = ("cmdb_ci_esx_server",)


class AllocationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ci: str = Field(pattern=r"^[0-9a-f]{32}$")
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    note: str | None = Field(default=None, max_length=500)
    idempotency_key: str = Field(pattern=_KEY)


def _allocated(ctx: Ctx, license_id: str) -> int:
    """Hakkın canlı CI'lara atanmış toplamı (emekli CI'daki atama sayılmaz; ``allocation_status`` ile aynı)."""
    row = ctx.conn.execute(f"SELECT coalesce(sum(a.quantity), 0) FROM sam.alm_entitlement_asset a "  # noqa: S608  # nosec B608
                           f"JOIN cmdb.cmdb_ci c ON c.sys_id = a.allocated_to "
                           f"WHERE a.licensed_by = %s AND a.state = 'active' AND {NOT_RETIRED_SQL}", (license_id,)).fetchone()
    return int(row[0]) if row else 0


@router.post("/licenses/entitlements/{sys_id}/allocations", dependencies=[Depends(require_csrf)], status_code=201)
def allocate(sys_id: str, body: AllocationIn, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Hakkı bir cihaza ata (ServiceNow Device Allocation deseni). Kurulum ve çekirdek ölçütünde bilgisayar, host
    ölçütlerinde sanallaştırma sunucusu; çekirdek ölçütünde adet verilmezse cihazın çekirdek sayısı alınır. Toplam atama
    hakkı aşamaz (hak satırı kilitlenir: eşzamanlı iki atama birlikte aşamaz)."""
    _require(ctx, "write")
    digest = request_hash("license_allocate", sys_id, body.model_dump(exclude={"idempotency_key"}))
    md = ctx.state.metadata
    p = ctx.principal
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        lic = cur.execute("SELECT number, display_name, license_metric, purchased_rights, state, start_date, end_date "
                          "FROM sam.alm_license WHERE sys_id = %s FOR UPDATE", (sys_id,)).fetchone()
        if lic is None:
            raise ApiError(404, "bulunamadi", "Lisans hakkı bulunamadı.")
        number, _name, metric, rights, state, start, end = lic
        if not entitlement_active(start, end, state, today()):
            raise ApiError(409, "hak_etkin_degil", "Etkin olmayan (emekli, başlamamış ya da süresi dolmuş) hak atanamaz.")
        if metric not in DEVICE_COLUMN_METRICS:
            raise ApiError(422, "atanamaz", f"{METRICS[metric]} ölçütündeki hak cihaza atanmaz.")
        ci = cur.execute(f"SELECT c.name, c.sys_class_name, CASE WHEN {NOT_RETIRED_SQL} THEN 0 ELSE 7 END, "  # noqa: S608  # nosec B608
                         "c.class_attributes->>'cpu_core_count' FROM cmdb.cmdb_ci c WHERE c.sys_id = %s", (body.ci,)).fetchone()
        if ci is None or body.ci not in ctx.readable_cis([body.ci]):
            raise ApiError(404, "ci_yok", "CI bulunamadı.")
        ci_name, cls, status, cores = ci
        if status == 7:
            raise ApiError(409, "ci_emekli", "Emekli CI'a hak atanamaz.")
        family = {*md.hierarchy.ancestors(cls), cls} if cls in md.hierarchy else {cls}
        if metric in ("host", "host_core"):
            if not family & set(_HOSTS):
                raise ApiError(422, "cihaz_turu", "Host ölçütündeki hak sanallaştırma sunucusuna atanır.")
        elif "cmdb_ci_computer" not in family:
            raise ApiError(422, "cihaz_turu", "Hak bilgisayara (sunucu, iş istasyonu) atanır; yazılım CI'ına değil.")
        if cur.execute("SELECT 1 FROM sam.alm_entitlement_asset WHERE licensed_by = %s AND allocated_to = %s "
                       "AND state = 'active'", (sys_id, body.ci)).fetchone():
            raise ApiError(409, "zaten_atanmis", f"{ci_name} bu hakka zaten atanmış.")
        qty = body.quantity
        if qty is None:
            qty = int(cores) if metric in ("core", "host_core") and str(cores or "").isdigit() and int(cores) > 0 else 1
            if metric in ("core", "host_core") and not str(cores or "").isdigit():
                raise ApiError(422, "adet_gerekli", "Cihazın çekirdek sayısı bilinmiyor; atanacak çekirdek adedini girin.")
        used = _allocated(ctx, sys_id)
        if used + qty > rights:
            raise ApiError(409, "hak_yetersiz", f"Hak yetmiyor: {rights} hakkın {used} kadarı atanmış, {qty} daha istendi.")
        aid = cur.execute("""INSERT INTO sam.alm_entitlement_asset (licensed_by, allocated_to, quantity, note, created_by)
                             VALUES (%s, %s, %s, %s, %s) RETURNING sys_id""",
                          (sys_id, body.ci, qty, body.note, p.audit_id)).fetchone()[0]
        cur.execute("""INSERT INTO sam.alm_license_history (license, by, action, after, note)
                       VALUES (%s, %s, 'allocate', %s, %s)""",
                    (sys_id, p.audit_id, Jsonb({"ci": body.ci, "ci_name": ci_name, "quantity": qty}), body.note))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_allocate', %s, 'allow', %s)",
                    (p.audit_id, f"alm_license:{sys_id}", Jsonb({"number": number, "ci": body.ci, "quantity": qty})))
        out = {"sys_id": aid, "message": f"{number} hakkından {qty} {METRICS[metric].lower()} {ci_name} CI'ına atandı "
                                         f"({used + qty}/{rights})."}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/licenses/entitlements/{sys_id}/allocations", digest,
                 201, out)
    return JSONResponse(out, status_code=201)


@router.post("/licenses/allocations/{sys_id}/remove", dependencies=[Depends(require_csrf)])
def remove_allocation(sys_id: str, body: RetireIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Atamayı kaldır (silinmez; gerekçe ve kim, ne zaman saklanır)."""
    _require(ctx, "write")
    p = ctx.principal
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        row = cur.execute("""SELECT a.licensed_by, l.number, a.allocated_to, c.name, a.quantity, a.state
                               FROM sam.alm_entitlement_asset a JOIN sam.alm_license l ON l.sys_id = a.licensed_by
                               JOIN cmdb.cmdb_ci c ON c.sys_id = a.allocated_to WHERE a.sys_id = %s FOR UPDATE OF a""",
                          (sys_id,)).fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Atama bulunamadı.")
        lic, number, ci, ci_name, qty, state = row
        if state != "active":
            raise ApiError(409, "kaldirilmis", "Atama zaten kaldırılmış.")
        cur.execute("""UPDATE sam.alm_entitlement_asset SET state = 'removed', removed_by = %s, removed_at = now(),
                              remove_reason = %s WHERE sys_id = %s""", (p.audit_id, body.reason.strip(), sys_id))
        cur.execute("""INSERT INTO sam.alm_license_history (license, by, action, before, after, note)
                       VALUES (%s, %s, 'deallocate', %s, %s, %s)""",
                    (lic, p.audit_id, Jsonb({"ci": ci, "ci_name": ci_name, "quantity": qty}), Jsonb({"state": "removed"}),
                     body.reason.strip()))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'license_deallocate', %s, 'allow', %s)",
                    (p.audit_id, f"alm_license:{lic}", Jsonb({"number": number, "ci": ci})))
    return {"sys_id": sys_id, "license": lic, "message": f"{ci_name} CI'ının {number} ataması kaldırıldı; geçmişi saklanır."}


def ci_allocations(ctx: Ctx, sys_id: str) -> list[dict[str, Any]] | None:
    """CI ayrıntısında bu cihaza atanmış haklar (lisans okuma yetkisi varsa; yoksa ``None``)."""
    if not ctx.grant("license", "read").allowed:
        return None
    pol = ctx.policy_md.licensing_policy
    rows = ctx.conn.execute(
        """SELECT l.sys_id, l.number, l.display_name, l.product, l.license_metric, a.quantity, l.state, l.start_date,
                  l.end_date FROM sam.alm_entitlement_asset a JOIN sam.alm_license l ON l.sys_id = a.licensed_by
            WHERE a.allocated_to = %s AND a.state = 'active' ORDER BY l.number""", (sys_id,)).fetchall()
    now = today()
    return [{"license": lid, "number": num, "display_name": dn,
             "product_label": next((x.label for x in pol.products if x.id == prod), prod), "metric_tr": METRICS[m],
             "quantity": q, "active": entitlement_active(start, end, st, now)}
            for lid, num, dn, prod, m, q, st, start, end in rows]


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
    grc = _grc_mirror(ctx)
    for n, cells in enumerate(body, start=1):
        raw = {cols[i]: c.strip() for i, c in enumerate(cells) if i in cols and c.strip()}
        errs = []
        if any(v.startswith(FORMULA_START) for v in raw.values()):
            errs.append("Formül olabilecek değer (=, +, @ ile başlıyor) kabul edilmez.")
        else:
            try:
                values = EntitlementIn(**{**raw, "purchased_rights": int(raw.get("purchased_rights", "x"))}).model_dump()
                errs = _check(ctx, values, grc)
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
