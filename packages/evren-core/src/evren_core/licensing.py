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
    "LICENSE_TYPES",
    "MEASURABLE",
    "METRICS",
    "STATUS_TR",
    "Compliance",
    "LicensingPolicy",
    "Product",
    "Usage",
    "compliance",
    "load_licensing",
    "match_sql",
    "norm",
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
_KEYS = {"version", "expiry_warn_days", "products"}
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
    return LicensingPolicy(tuple(_product(p) for p in d.get("products") or [] if isinstance(p, Mapping)),
                           int(d.get("expiry_warn_days") or 90))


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
