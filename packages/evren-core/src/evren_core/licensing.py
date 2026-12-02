"""Lisans yönetimi (Z1.6, F3-11, ADR-0071): lisans kataloğu, CMDB'den kullanım, hak ile kullanımın karşılaştırılması.

* **Katalog** (``metadata/licensing.yaml``, kurum politikası; panelden değişiklik setiyle): lisanslanan ürünü CMDB'de
  nasıl tanıyacağımız ve kullanımın hangi ölçütle sayılacağı. Eşleme düzenli ifade almaz: değerin normalleştirilmiş
  hâlinde (küçük harf, yalnız harf ve rakam) geçmesi gereken metinler (hepsi) ve sınıf. Python ve SQL eşlemesi aynı
  anlamdadır.
* **Hak** (``sam.alm_license``; ServiceNow Software Entitlement deseni): ürün, ölçüt, satın alınan adet, geçerlilik,
  tedarikçi ve sözleşme (GRC Platformu kodları). Lisans yöneticisi girer; her değişiklik geçmişte kalır.
* **Kullanım** okuma anında CMDB'den türetilir, saklanmaz. Ölçütler:

  - ``installation``: eşleşen CI sayısı;
  - ``core``: taşıyan bilgisayarın çekirdekleri (yazılımda "Runs on" ile bağlı sunucu);
  - ``host``: farklı sanallaştırma sunucusu sayısı (fiziksel sunucu kendisi sayılır);
  - ``host_core``: bu hostların çekirdekleri.

  ``user`` ve ``subscription`` CMDB'den ölçülemez.
* **Uyum:** bilinen kullanım hakkı aşıyorsa ``over`` (kesin). Değilse çekirdek bilgisi eksik ya da keşif toplaması tam
  değilse ``inconclusive`` (yanlış güvence verilmez). Değilse ``ok``; artan hak atıldır.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

__all__ = [
    "ALLOCATED_SQL",
    "ALLOC_KEYS",
    "DEVICE_COLUMN",
    "ENT_KEYS",
    "LICENSE_TYPES",
    "MEASURABLE",
    "METRICS",
    "STATUS_TR",
    "Compliance",
    "LicensingPolicy",
    "Product",
    "Usage",
    "allocation_scope_sql",
    "allocation_status",
    "allocation_text",
    "allocations",
    "compliance",
    "entitlements",
    "grc_notes",
    "load_licensing",
    "match_sql",
    "norm",
    "product_compliance",
    "usage",
    "validate_licensing",
]

METRICS = {"installation": "Kurulum", "core": "Çekirdek", "host": "Sanallaştırma sunucusu", "host_core": "Host çekirdeği",
           "user": "Kullanıcı", "subscription": "Abonelik"}
MEASURABLE = ("installation", "core", "host", "host_core")
LICENSE_TYPES = {"perpetual": "Süresiz", "subscription": "Abonelik"}
KINDS = {"os": ("cmdb_ci_computer", "os"), "software": ("cmdb_ci_appl", "name")}
KIND_TR = {"os": "İşletim sistemi", "software": "Yazılım"}
STATUS_TR = {"over": "Aşım", "unlicensed": "Hakkı yok", "inconclusive": "Sonuçsuz", "ok": "Uyumlu",
             "not_measurable": "CMDB'den ölçülemez", "unused": "Kullanım yok"}
MAX_PRODUCTS = 300
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
_NORM = re.compile(r"[^a-z0-9]")
_KEYS = {"version", "expiry_warn_days", "products", "tasks"}
_TASK_KEYS = {"enabled", "group", "due_days"}
STATUS_ORDER = {"over": 0, "unlicensed": 1, "inconclusive": 2, "ok": 3, "not_measurable": 4, "unused": 5}
_PRODUCT_KEYS = {"id", "label", "publisher", "kind", "classes", "contains", "metric", "source"}


def norm(text: Any) -> str:
    """Karşılaştırma biçimi: küçük harf, yalnız a–z ve 0–9 (SQL ``regexp_replace(lower(x), '[^a-z0-9]', '', 'g')``)."""
    return _NORM.sub("", str(text or "").lower())


@dataclass(frozen=True)
class Product:
    id: str
    label: str
    publisher: str
    kind: str
    classes: tuple[str, ...]
    field: str
    contains: tuple[str, ...]     # normalleştirilmiş; hepsi geçmeli
    metric: str

    @property
    def measurable(self) -> bool:
        return self.metric in MEASURABLE

    def matches(self, hierarchy: Any, cls: str, value: Any) -> bool:
        if not any(hierarchy.is_a(cls, c) for c in self.classes):
            return False
        text = norm(value)
        return all(c in text for c in self.contains)


@dataclass(frozen=True)
class LicensingPolicy:
    products: tuple[Product, ...]
    expiry_warn_days: int = 90
    tasks_enabled: bool = False      # aşım ve süresi yaklaşan hak için görev (Z1.6b)
    task_group: str | None = None    # görevin atandığı grup (ref.sys_user_group adı); yoksa atanmamış
    task_due_days: int = 14

    def product(self, pid: str) -> Product | None:
        return next((p for p in self.products if p.id == pid), None)


def _product(d: Mapping[str, Any]) -> Product:
    kind = str(d.get("kind") or "os")
    root, fld = KINDS.get(kind, KINDS["os"])
    classes = tuple(d.get("classes") or [root])
    return Product(str(d["id"]), str(d.get("label") or d["id"]), str(d.get("publisher") or ""), kind, classes, fld,
                   tuple(norm(c) for c in (d.get("contains") or []) if norm(c)), str(d.get("metric") or "installation"))


def load_licensing(doc: Mapping[str, Any] | None) -> LicensingPolicy:
    d = dict(doc or {})
    t = d.get("tasks") if isinstance(d.get("tasks"), Mapping) else {}
    return LicensingPolicy(tuple(_product(p) for p in d.get("products") or [] if isinstance(p, Mapping)),
                           int(d.get("expiry_warn_days") or 90), bool(t.get("enabled", False)),
                           (str(t["group"]).strip() or None) if t.get("group") else None, int(t.get("due_days") or 14))


def validate_licensing(doc: Mapping[str, Any] | None, *, hierarchy: Any = None) -> list[str]:
    if not doc:
        return []
    errs: list[str] = []
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"licensing.yaml: bilinmeyen anahtar {sorted(extra)}")
    wd = doc.get("expiry_warn_days", 90)
    if not isinstance(wd, int) or isinstance(wd, bool) or not 7 <= wd <= 365:
        errs.append("licensing.yaml: expiry_warn_days 7–365 gün olmalı")
    tasks = doc.get("tasks", {})
    if not isinstance(tasks, Mapping) or set(tasks) - _TASK_KEYS:
        errs.append(f"licensing.yaml: tasks yalnız {sorted(_TASK_KEYS)} anahtarlarını alır")
    else:
        if not isinstance(tasks.get("enabled", False), bool):
            errs.append("licensing.yaml: tasks.enabled true ya da false olmalı")
        group = tasks.get("group")
        if group is not None and (not isinstance(group, str) or not 2 <= len(group.strip()) <= 100):
            errs.append("licensing.yaml: tasks.group 2–100 karakterlik grup adı olmalı")
        dd = tasks.get("due_days", 14)
        if not isinstance(dd, int) or isinstance(dd, bool) or not 1 <= dd <= 180:
            errs.append("licensing.yaml: tasks.due_days 1–180 gün olmalı")
    products = doc.get("products") or []
    if not isinstance(products, list) or len(products) > MAX_PRODUCTS:
        return [*errs, f"licensing.yaml: products en çok {MAX_PRODUCTS} satırlık liste olmalı"]
    seen: set[str] = set()
    for i, p in enumerate(products):
        at = f"products[{i}]"
        if not isinstance(p, Mapping):
            errs.append(f"{at}: eşleme olmalı")
            continue
        if set(p) - _PRODUCT_KEYS:
            errs.append(f"{at}: bilinmeyen anahtar {sorted(set(p) - _PRODUCT_KEYS)}")
        pid = str(p.get("id") or "")
        if not _ID.match(pid):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tireden oluşmalı (2–60)")
        elif pid in seen:
            errs.append(f"{at}: {pid} iki kez tanımlı")
        seen.add(pid)
        if not 2 <= len(str(p.get("label") or "")) <= 80:
            errs.append(f"{at}: ad 2–80 karakter olmalı")
        if len(str(p.get("publisher") or "")) > 80:
            errs.append(f"{at}: yayıncı en çok 80 karakter")
        kind = p.get("kind", "os")
        if kind not in KINDS:
            errs.append(f"{at}: tür {sorted(KINDS)} değerlerinden biri olmalı")
            continue
        if p.get("metric", "installation") not in METRICS:
            errs.append(f"{at}: ölçüt {sorted(METRICS)} değerlerinden biri olmalı")
        classes = p.get("classes") or [KINDS[kind][0]]
        if not isinstance(classes, list) or not 1 <= len(classes) <= 10:
            errs.append(f"{at}: classes 1–10 sınıflık liste olmalı")
            continue
        for c in classes:
            if hierarchy is not None and c not in hierarchy:
                errs.append(f"{at}: bilinmeyen sınıf {c}")
            elif hierarchy is not None and not hierarchy.is_a(c, KINDS[kind][0]):
                errs.append(f"{at}: {c} sınıfı {KIND_TR[kind].lower()} türüne uygun değil ({KINDS[kind][0]} altında olmalı)")
        contains = p.get("contains") or []
        if not isinstance(contains, list) or len(contains) > 5 or any(
                not isinstance(c, str) or not 2 <= len(norm(c)) <= 80 for c in contains):
            errs.append(f"{at}: aranan metinler en çok 5 tane, her biri 2–80 harf/rakam olmalı")
        elif not contains and classes == [KINDS[kind][0]]:
            errs.append(f"{at}: genel sınıfta en az bir aranan metin gerekli (ör. \"windows server\", \"datacenter\")")
    return errs


def match_sql(md: Any, product: Product, alias: str = "c") -> tuple[str, list[Any]]:
    """Ürünün CMDB'deki eşleşme koşulu (parametreli; alan sözlükten). ``Product.matches`` ile aynı anlam."""
    from .metadata import metadata_field_resolver

    classes = sorted({d for c in product.classes if c in md.hierarchy for d in md.hierarchy.descendants(c) | {c}})
    expr = metadata_field_resolver(md, product.classes[0], alias)(product.field).sql
    conds = [f"{alias}.sys_class_name = ANY(%s)"]
    params: list[Any] = [classes]
    for c in product.contains:
        conds.append(f"regexp_replace(lower(coalesce({expr}, '')), '[^a-z0-9]', '', 'g') LIKE %s")
        params.append(f"%{c}%")
    return " AND ".join(conds), params


@dataclass
class Usage:
    value: int                       # bilinen kullanım (ölçüt biriminde)
    unknown: int                     # çekirdek bilgisi eksik bilgisayar/host sayısı
    cis: int                         # eşleşen CI
    hosts: int                       # farklı host


def usage(rows: Iterable[tuple[str, str, int | None, str, int | None]], metric: str) -> Usage:
    """``rows``: (ci, taşıyan bilgisayar, bilgisayar çekirdeği, host, host çekirdeği). Saf işlev."""
    rows = list(rows)
    comps: dict[str, int | None] = {}
    hosts: dict[str, int | None] = {}
    for _ci, comp, comp_cores, host, host_cores in rows:
        comps.setdefault(comp, comp_cores)
        hosts.setdefault(host, host_cores)
    if metric == "installation":
        value, unknown = len(rows), 0
    elif metric == "core":
        value, unknown = sum(v for v in comps.values() if v), sum(1 for v in comps.values() if not v)
    elif metric == "host":
        value, unknown = len(hosts), 0
    elif metric == "host_core":
        value, unknown = sum(v for v in hosts.values() if v), sum(1 for v in hosts.values() if not v)
    else:
        value, unknown = 0, 0
    return Usage(int(value), int(unknown), len(rows), len(hosts))


@dataclass
class Compliance:
    status: str
    rights: int
    used: int
    delta: int                       # hak − kullanım (eksi: aşım)
    reasons: list[str] = field(default_factory=list)

    @property
    def status_tr(self) -> str:
        return STATUS_TR[self.status]


def compliance(product: Product, rights: int, use: Usage, *, collection_complete: bool) -> Compliance:
    if not product.measurable:
        return Compliance("not_measurable", rights, 0, 0,
                          [f"{METRICS[product.metric]} ölçütü CMDB'den sayılamaz; kullanım kurumun kaydından girilmeli."])
    delta = rights - use.value
    reasons: list[str] = []
    if use.unknown:
        reasons.append(f"{use.unknown} {'host' if product.metric == 'host_core' else 'bilgisayarda'} çekirdek sayısı yok; "
                       f"kullanım en az {use.value}.")
    if not collection_complete:
        reasons.append("Keşif kaynağının son çalışması sağlıklı değil; CMDB eksik olabilir.")
    if use.value > rights:
        return Compliance("unlicensed" if rights == 0 else "over", rights, use.value, delta, reasons)
    if reasons:
        return Compliance("inconclusive", rights, use.value, delta, reasons)
    if use.value == 0 and rights == 0:
        return Compliance("unused", 0, 0, 0)
    return Compliance("ok", rights, use.value, delta)


def entitlement_active(start: date | None, end: date | None, state: str, today: date) -> bool:
    return state == "active" and (start is None or start <= today) and (end is None or end >= today)


# ---------------------------------------------------------------------------------------------- veritabanından
ENT_KEYS = ("sys_id", "number", "display_name", "product", "license_metric", "license_type", "purchased_rights",
            "start_date", "end_date", "supplier", "contract", "po_number", "note", "state", "created_by", "created_at",
            "updated_by", "updated_at", "retired_by", "retired_at", "retire_reason")


def entitlements(conn: Any) -> list[dict[str, Any]]:
    """Bütün haklar (``sam.alm_license``); okuma hakkı API'de, görev çalışanında ve denetçide."""
    rows = conn.execute(f"SELECT {', '.join(ENT_KEYS)} FROM sam.alm_license "  # noqa: S608  # nosec B608 - sabit sütunlar
                        "ORDER BY state, product, number").fetchall()
    return [dict(zip(ENT_KEYS, r, strict=True)) for r in rows]


def _usage_sql(md: Any, product: Product) -> tuple[str, list[Any]]:
    from .governance import NOT_RETIRED_SQL, not_retired_sql
    from .metadata import metadata_field_resolver

    match, params = match_sql(md, product, "c")
    cores = {a: metadata_field_resolver(md, "cmdb_ci_computer", a)("cpu_core_count").sql for a in ("comp", "hostc")}
    q = f"""
SELECT c.sys_id, comp.sys_id, {cores['comp']}, hostc.sys_id, {cores['hostc']}
  FROM cmdb.cmdb_ci c
  LEFT JOIN LATERAL (SELECT r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                      JOIN cmdb.cmdb_ci x ON x.sys_id = r.child
                      WHERE r.parent = c.sys_id AND t.name = 'Runs on::Runs'
                      ORDER BY {not_retired_sql('x')} DESC, r.child LIMIT 1) ro ON true
  JOIN cmdb.cmdb_ci comp ON comp.sys_id = coalesce(ro.child, c.sys_id)
  LEFT JOIN LATERAL (SELECT r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                      JOIN cmdb.cmdb_ci x ON x.sys_id = r.child
                      WHERE r.parent = comp.sys_id AND t.name = 'Virtualized by::Virtualizes' AND {not_retired_sql('x')}
                      ORDER BY r.child LIMIT 1) vh ON true
  JOIN cmdb.cmdb_ci hostc ON hostc.sys_id = coalesce(vh.child, comp.sys_id)
 WHERE {match} AND {NOT_RETIRED_SQL} AND {not_retired_sql('comp')}"""  # noqa: S608  # nosec B608 - alanlar sözlükten, değerler parametre
    return q, params


def usage_rows(conn: Any, md: Any, product: Product) -> list[tuple[Any, ...]]:
    """Ürünü kullanan canlı CI'lar: (ci, taşıyan bilgisayar, çekirdeği, host, host çekirdeği). Yazılımın bilgisayarı
    "Runs on" ile, misafirin hostu "Virtualized by" ile bulunur; ilişki yoksa CI'ın kendisi. Emekli bilgisayar ve host
    seçilmez (C1.10): canlısı varsa o; yazılımın yalnız emekli bilgisayarı varsa kurulum sayılmaz, misafirin yalnız
    emekli hostu varsa host bilinmiyor sayılır (misafirin kendisi)."""
    q, params = _usage_sql(md, product)
    return conn.execute(q, params).fetchall()


#: Etkin hakka yapılmış etkin atamanın cihazları (``%s``: ürün). Tarih ``entitlement_active`` ile aynı anlam.
ALLOCATED_SQL = ("SELECT a.allocated_to FROM sam.alm_entitlement_asset a JOIN sam.alm_license l ON l.sys_id = a.licensed_by "
                 "WHERE a.state = 'active' AND l.state = 'active' AND l.product = %s "
                 "AND (l.start_date IS NULL OR l.start_date <= current_date) "
                 "AND (l.end_date IS NULL OR l.end_date >= current_date)")


def allocation_scope_sql(md: Any, product: Product, which: str, alias: str = "ci") -> tuple[str, list[Any]]:
    """CI listesine iniş (C1.5b): ``atanmis`` (hakkı atanmış cihaz), ``atamasiz`` (ürünü kullanıp ataması olmayan
    cihaz), ``kullanmayan`` (hakkı atanmış ama ürünü kullanmayan cihaz). Kullanım ``usage_rows`` ile aynı tanım.
    Emekli cihaz hiçbirinde yoktur: ürün sayfasındaki atama sayıları gibi (emekli CI'daki atama hak tüketmez; C1.10)."""
    from .governance import not_retired_sql

    q, params = _usage_sql(md, product)
    col = "comp.sys_id" if DEVICE_COLUMN.get(product.metric, 1) == 1 else "hostc.sys_id"
    devices = "SELECT " + col + q[q.index("\n  FROM"):]
    live = not_retired_sql(alias)
    if which == "atanmis":
        return f"{alias}.sys_id IN ({ALLOCATED_SQL}) AND {live}", [product.id]
    if which == "atamasiz":
        return f"{alias}.sys_id IN ({devices}) AND {alias}.sys_id NOT IN ({ALLOCATED_SQL}) AND {live}", [*params, product.id]
    if which == "kullanmayan":
        return f"{alias}.sys_id IN ({ALLOCATED_SQL}) AND {alias}.sys_id NOT IN ({devices}) AND {live}", [product.id, *params]
    raise ValueError(which)


#: Hakkın atandığı cihaz (C1.5b, ADR-0086): kurulum ve çekirdek ölçütünde yazılımın çalıştığı bilgisayar, host
#: ölçütlerinde sanallaştırma sunucusu. ``usage_rows`` satırındaki sütun.
DEVICE_COLUMN = {"installation": 1, "core": 1, "host": 3, "host_core": 3}
DEVICE_TR = {"installation": "bilgisayar", "core": "bilgisayar", "host": "sanallaştırma sunucusu",
             "host_core": "sanallaştırma sunucusu"}
ALLOC_KEYS = ("sys_id", "licensed_by", "number", "product", "license_metric", "purchased_rights", "allocated_to",
              "ci_name", "ci_class", "ci_retired", "quantity", "note", "created_by", "created_at")


def allocations(conn: Any) -> list[dict[str, Any]]:
    """Etkin atamalar (``sam.alm_entitlement_asset``), hak ve CI bilgisiyle."""
    from .governance import NOT_RETIRED_SQL

    rows = conn.execute(
        "SELECT a.sys_id, a.licensed_by, l.number, l.product, l.license_metric, l.purchased_rights, a.allocated_to, "  # noqa: S608
        f"c.name, c.sys_class_name, NOT {NOT_RETIRED_SQL}, a.quantity, a.note, a.created_by, a.created_at "  # nosec B608
        "FROM sam.alm_entitlement_asset a JOIN sam.alm_license l ON l.sys_id = a.licensed_by "
        "JOIN cmdb.cmdb_ci c ON c.sys_id = a.allocated_to WHERE a.state = 'active' ORDER BY l.number, c.name").fetchall()
    return [dict(zip(ALLOC_KEYS, r, strict=True)) for r in rows]


def allocation_status(product: Product, active: Iterable[Mapping[str, Any]], allocs: Iterable[Mapping[str, Any]],
                      devices_in_use: Iterable[str]) -> dict[str, Any]:
    """Ürünün atama durumu (saf işlev). Atama yapılmamış ürün izlenmez (``tracked`` yanlış): kurum bu ürünü cihaza
    atamıyor olabilir. İzleniyorsa: kullanıp ataması olmayan cihaz, ataması olup ürünü kullanmayan cihaz (geri alınabilir
    hak), etkin olmayan hakka yapılmış atama ve hakkı aşan atama."""
    active = {e["sys_id"]: e for e in active}
    mine = [a for a in allocs if a["product"] == product.id]
    live = [a for a in mine if a["licensed_by"] in active and not a["ci_retired"]]
    stale = [a for a in mine if a["licensed_by"] not in active or a["ci_retired"]]
    allocated = {a["allocated_to"] for a in live}
    using = set(devices_in_use)
    over = []
    for sid, e in active.items():
        total = sum(a["quantity"] for a in live if a["licensed_by"] == sid)
        if total > e["purchased_rights"]:
            over.append({"number": e["number"], "allocated": total, "rights": e["purchased_rights"]})
    tracked = bool(mine)
    return {"tracked": tracked, "allocated": sum(a["quantity"] for a in live), "devices": len(allocated),
            "unallocated": len(using - allocated) if tracked and product.measurable else 0,
            "not_using": len(allocated - using) if product.measurable else 0, "stale": len(stale), "over": over,
            "device_tr": DEVICE_TR.get(product.metric, "cihaz")}


def allocation_text(a: Mapping[str, Any]) -> list[str]:
    """Atama durumunun Türkçe maddeleri (ürün ayrıntısı ve görev)."""
    if not a["tracked"]:
        return []
    out = []
    if a["unallocated"]:
        out.append(f"{a['unallocated']} {a['device_tr']} ürünü kullanıyor ama hak ataması yok.")
    if a["not_using"]:
        out.append(f"{a['not_using']} {a['device_tr']} hakkı atanmış ama ürünü kullanmıyor: hak geri alınabilir.")
    if a["stale"]:
        out.append(f"{a['stale']} atama süresi dolan, emekli hakta ya da emekli CI'da; kaldırılmalı.")
    for o in a["over"]:
        out.append(f"{o['number']}: atanan {o['allocated']}, hak {o['rights']}.")
    return out


def collection_complete(md: Any, metric: str, states: Mapping[str, str]) -> bool:
    """Keşif (host ölçütlerinde sanallaştırma da) rolündeki kaynakların son çalışması sağlıklı mı?"""
    roles = ["Discovery"] + (["Virtualization"] if metric in ("host", "host_core") else [])
    deps = [s.name for r in roles for s in md.sources.sources_in_role(r)]
    return all(states.get(d) == "ok" for d in deps)


def product_compliance(conn: Any, md: Any, ents: list[dict[str, Any]], today: date,
                       states: Mapping[str, str]) -> list[dict[str, Any]]:
    """Katalogdaki her ürün için hak, kullanım ve uyum; en büyük açık önce. Lisanslar sayfası, politika provası, LIS-01
    kontrolü ve lisans görevleri aynı hesabı kullanır."""
    from datetime import timedelta

    pol = md.licensing_policy
    by_product: dict[str, list[dict[str, Any]]] = {}
    for e in ents:
        by_product.setdefault(e["product"], []).append(e)
    warn_until = today + timedelta(days=pol.expiry_warn_days)
    allocs = allocations(conn)
    products = []
    for p in pol.products:
        active = [e for e in by_product.get(p.id, [])
                  if entitlement_active(e["start_date"], e["end_date"], e["state"], today)]
        rights = sum(e["purchased_rights"] for e in active if e["license_metric"] == p.metric)
        mismatched = sum(1 for e in active if e["license_metric"] != p.metric)
        rows = usage_rows(conn, md, p) if p.measurable else []
        use = usage(rows, p.metric)
        alloc = allocation_status(p, active, allocs, (r[DEVICE_COLUMN[p.metric]] for r in rows) if rows else ())
        c = compliance(p, rights, use, collection_complete=collection_complete(md, p.metric, states))
        reasons = list(c.reasons)
        if mismatched:
            reasons.append(f"{mismatched} hak başka ölçütle girilmiş; kataloğun ölçütü {METRICS[p.metric].lower()}.")
        expiring = [{"sys_id": e["sys_id"], "number": e["number"], "display_name": e["display_name"],
                     "end_date": e["end_date"].isoformat()}
                    for e in active if e["end_date"] and e["end_date"] <= warn_until]
        products.append({
            "id": p.id, "label": p.label, "publisher": p.publisher, "kind": p.kind, "kind_tr": KIND_TR[p.kind],
            "metric": p.metric, "metric_tr": METRICS[p.metric], "measurable": p.measurable, "rights": c.rights,
            "used": c.used, "delta": c.delta, "status": c.status, "status_tr": c.status_tr, "reasons": reasons,
            "cis": use.cis, "hosts": use.hosts, "unknown": use.unknown, "entitlements": len(active),
            "allocation": {**alloc, "text": allocation_text(alloc)},
            "expiring": expiring, "scope": f"lisans.{p.id}"})
    products.sort(key=lambda x: (STATUS_ORDER[x["status"]], x["delta"], x["label"].casefold()))
    return products


# ---------------------------------------------------------------------------------------------- GRC köprüsü
SUPPLIER_INACTIVE = {"suspended": "askıda", "offboarding": "çıkış sürecinde", "terminated": "ilişkisi bitmiş"}
CONTRACT_INACTIVE = {"expired": "süresi dolmuş", "terminated": "feshedilmiş", "draft": "taslak"}


def grc_notes(ent: Mapping[str, Any], suppliers: Mapping[str, Mapping[str, Any]],
              contracts: Mapping[str, Mapping[str, Any]], today: date) -> list[str]:
    """Hakkın tedarikçi ve sözleşme kodlarının GRC Platformu'ndaki kayıtla tutarlılığı (Türkçe, saf). Yansıma boşsa
    (GRC bağlı değil ya da hiç eşitlenmedi) denetim yapılmaz: ``[]``."""
    if not suppliers and not contracts:
        return []
    notes: list[str] = []
    sup, con = ent.get("supplier"), ent.get("contract")
    s = suppliers.get(sup) if sup else None
    if sup and s is None:
        notes.append(f"{sup} tedarikçi kodu GRC Platformu'nda yok.")
    elif s and s.get("status") in SUPPLIER_INACTIVE:
        notes.append(f"Tedarikçi GRC Platformu'nda {SUPPLIER_INACTIVE[s['status']]}.")
    c = contracts.get(con) if con else None
    if con and c is None:
        notes.append(f"{con} sözleşme kodu GRC Platformu'nda yok.")
    elif c:
        if sup and c.get("supplier") and c["supplier"] != sup:
            notes.append(f"Sözleşme GRC Platformu'nda başka bir tedarikçiye ({c['supplier']}) bağlı.")
        if c.get("status") in CONTRACT_INACTIVE:
            notes.append(f"Sözleşme GRC Platformu'nda {CONTRACT_INACTIVE[c['status']]}.")
        cend, eend = c.get("end_date"), ent.get("end_date")
        if cend and eend and eend > cend:
            notes.append(f"Hakkın bitişi ({eend.isoformat()}) sözleşmenin bitişinden ({cend.isoformat()}) sonra.")
        elif cend and cend < today and ent.get("state") == "active":
            notes.append(f"Sözleşmenin süresi {cend.isoformat()} tarihinde bitti; hak hâlâ etkin.")
    if not con and sup and s is not None and ent.get("state") == "active":
        notes.append("Sözleşme kodu girilmemiş.")
    return notes
