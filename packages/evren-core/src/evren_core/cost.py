"""Hizmet ve birim bazında maliyet (Z1.4b, F3-07, ADR-0069): politika, hizmet zinciri sorgusu, eşit paylı dağıtım.

Maliyet CI'ın ``cost`` alanındadır (ServiceNow ``cmdb_ci.cost``; para birimi ``cost_cc``). Evren'in hiçbir keşif kaynağı
maliyet vermez: değer ServiceNow ilk yüklemesinden, elle düzenlemeden ya da toplu güncelleme dosyasından (CSV) gelir
ve uzlaştırmadan geçer (kural 1). Anlamı (aylık ya da yıllık işletim maliyeti) ve kurumun para birimi
``metadata/cost.yaml``'dadır; panelden değişiklik setiyle düzenlenir (ADR-0067).

Dağıtım (okuma anında, saklanmaz):

* Her hizmetten etki zinciri boyunca aşağı inilir (P1.4'ün ilişki yönleri ve en çok adımı). Başka bir hizmete
  ulaşınca durulur: o hizmetin altyapısı onundur (iş hizmeti → uygulama hizmeti zincirinde maliyet en yakın hizmette
  kalır).
* Maliyeti olan her CI'ın maliyeti, zincirinde bulunduğu hizmetlere **eşit** paylaştırılır (ortak küme, depolama).
* Hizmetin kendi maliyeti kendisinde kalır, paylaştırılmaz.
* Hiçbir hizmetin zincirinde olmayan maliyet "dağıtılmayan" olarak ayrı gösterilir.
* Para birimi boş ya da kurumun para birimi olan değerler sayılır; başka para birimindeki değerler toplamlara
  girmez (çevrim kuru Evren'de yok), sayısı gösterilir.
* Kapsama: hizmetin zincirinde maliyeti beklenen sınıflardaki (politika ``expected``) CI'ların kaçında maliyet var.
  Kapsama düşükse toplam eksiktir; ekran bunu toplamın yanında söyler.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "CURRENCIES",
    "EXPECTED_CANDIDATES",
    "PERIOD_TR",
    "Allocation",
    "CostPolicy",
    "allocate",
    "chain_sql",
    "load_cost",
    "validate_cost",
]

PERIOD_TR = {"monthly": "Aylık", "yearly": "Yıllık"}
#: Panelde seçilebilen para birimleri (doğrulayıcı her üç harfli ISO 4217 kodunu kabul eder)
CURRENCIES = ("TRY", "EUR", "USD", "GBP", "CHF")
#: Maliyeti beklenebilen sınıflar (alt sınıflarıyla) ve Türkçe adları: kapsama oranının paydası
EXPECTED_CANDIDATES = {
    "cmdb_ci_server": "Sunucu", "cmdb_ci_vm_instance": "Sanal makine", "cmdb_ci_storage_device": "Depolama aygıtı",
    "cmdb_ci_db_instance": "Veritabanı örneği", "cmdb_ci_app_server": "Uygulama sunucusu",
    "cmdb_ci_netgear": "Ağ cihazı", "cmdb_ci_kubernetes_cluster": "Kubernetes kümesi", "cmdb_ci_appl": "Uygulama",
}
DEFAULTS: dict[str, Any] = {"currency": "TRY", "period": "monthly",
                            "expected": {"cmdb_ci_server": True, "cmdb_ci_vm_instance": True,
                                         "cmdb_ci_storage_device": True, "cmdb_ci_db_instance": True}}
_KEYS = {"version", "currency", "period", "expected"}
_CURRENCY = re.compile(r"^[A-Z]{3}$")
#: Bir hizmette gösterilen en büyük kalem sayısı
TOP_ITEMS = 5


@dataclass(frozen=True)
class CostPolicy:
    currency: str
    period: str
    expected: tuple[str, ...]          # maliyeti beklenen kök sınıflar

    @property
    def period_tr(self) -> str:
        return PERIOD_TR.get(self.period, self.period)

    def expected_classes(self, hierarchy: Any) -> set[str]:
        return {c for root in self.expected if root in hierarchy for c in hierarchy.descendants(root) | {root}}

    def counts(self, cc: Any) -> bool:
        """Değer toplama girer mi: para birimi boş ya da kurumun para birimi."""
        return cc in (None, "") or str(cc).upper() == self.currency


def load_cost(doc: Mapping[str, Any] | None) -> CostPolicy:
    d = {**DEFAULTS, **(doc or {})}
    expected = d.get("expected") or {}
    return CostPolicy(currency=str(d["currency"]), period=str(d["period"]),
                      expected=tuple(sorted(k for k, v in expected.items() if v is True)))


def validate_cost(doc: Mapping[str, Any] | None, *, hierarchy: Any = None) -> list[str]:
    if not doc:
        return []
    errs: list[str] = []
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"cost.yaml: bilinmeyen anahtar {sorted(extra)}")
    cur = doc.get("currency", DEFAULTS["currency"])
    if not isinstance(cur, str) or not _CURRENCY.match(cur):
        errs.append("cost.yaml: currency üç büyük harfli ISO 4217 kodu olmalı (ör. TRY)")
    if doc.get("period", DEFAULTS["period"]) not in PERIOD_TR:
        errs.append(f"cost.yaml: period {sorted(PERIOD_TR)} değerlerinden biri olmalı")
    expected = doc.get("expected", DEFAULTS["expected"])
    if not isinstance(expected, Mapping):
        errs.append("cost.yaml: expected sınıf → evet/hayır eşlemesi olmalı")
        return errs
    for cls, value in expected.items():
        if cls not in EXPECTED_CANDIDATES:
            errs.append(f"cost.yaml: expected.{cls} seçilebilen sınıflardan değil ({sorted(EXPECTED_CANDIDATES)})")
        elif hierarchy is not None and cls not in hierarchy:
            errs.append(f"cost.yaml: expected.{cls} sözlükte tanımlı değil")
        if not isinstance(value, bool):
            errs.append(f"cost.yaml: expected.{cls} evet/hayır (true/false) olmalı")
    if not any(v is True for v in expected.values()):
        errs.append("cost.yaml: maliyeti beklenen en az bir sınıf seçilmeli (kapsama oranı için)")
    return errs


def chain_sql(md: Any, priority: Any, read_filter: str = "") -> tuple[str, dict[str, Any]]:
    """Hizmetlerin aşağı zinciri: ``(service, ci)``. Hizmetten etki yönünde bağımlılığa inilir, başka hizmete
    ulaşınca durulur. Emekli CI'lar zincire girmez ve zincir onların üzerinden yürümez (C1.10). ``read_filter``
    (``c`` takma adıyla, yetki süzgeci) verilirse yalnız okunabilen CI'lar döner (aradaki görülemeyen CI zinciri
    kesmez)."""
    from .governance import NOT_RETIRED_SQL

    kinds = {name: d for name, d in md.impact_directions.items() if d != "none"}
    services = sorted({c for root in priority.service_classes if root in md.hierarchy
                       for c in md.hierarchy.descendants(root) | {root}})
    flt = f"AND ({read_filter})" if read_filter else ""
    query = f"""
WITH RECURSIVE kinds(type_name, dir) AS (SELECT * FROM unnest(%(types)s::text[], %(dirs)s::text[])),
edges AS (
  SELECT CASE WHEN k.dir = 'parent' THEN r.parent ELSE r.child END AS dependent,
         CASE WHEN k.dir = 'parent' THEN r.child ELSE r.parent END AS dependency
    FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type JOIN kinds k ON k.type_name = t.name),
svc AS (SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%(services)s) AND {NOT_RETIRED_SQL}),
walk(service, ci, depth, stop) AS (
  SELECT s.sys_id, e.dependency, 1, c.sys_class_name = ANY(%(services)s)
    FROM svc s JOIN edges e ON e.dependent = s.sys_id JOIN cmdb.cmdb_ci c ON c.sys_id = e.dependency
   WHERE {NOT_RETIRED_SQL}
  UNION
  SELECT w.service, e.dependency, w.depth + 1, c.sys_class_name = ANY(%(services)s)
    FROM walk w JOIN edges e ON e.dependent = w.ci JOIN cmdb.cmdb_ci c ON c.sys_id = e.dependency
   WHERE w.depth < %(depth)s AND NOT w.stop AND e.dependency <> w.service AND {NOT_RETIRED_SQL})
SELECT DISTINCT w.service, w.ci FROM walk w JOIN cmdb.cmdb_ci c ON c.sys_id = w.ci
 WHERE NOT w.stop AND {NOT_RETIRED_SQL} {flt}"""  # noqa: S608  # nosec B608 - sınıf ve tipler parametre, süzgeç yetki modülünden
    return query, {"types": list(kinds), "dirs": list(kinds.values()), "depth": priority.max_depth,
                   "services": services}


@dataclass
class ServiceCost:
    sys_id: str
    own: float = 0.0
    shared: float = 0.0
    items: list[tuple[str, float]] = field(default_factory=list)   # (ci, pay)
    expected: int = 0          # zincirde maliyeti beklenen CI
    costed: int = 0            # bunlardan maliyeti olan

    @property
    def total(self) -> float:
        return self.own + self.shared

    @property
    def coverage(self) -> float | None:
        return self.costed / self.expected if self.expected else None


@dataclass
class Allocation:
    services: dict[str, ServiceCost]
    total: float                    # sayılan bütün maliyet (hizmetler dahil)
    unallocated: float              # hiçbir hizmetin zincirinde olmayan maliyet
    unallocated_cis: int
    other_currency: dict[str, int]  # para birimi → CI sayısı (toplama girmeyen)
    costed_cis: int                 # sayılan maliyeti olan CI
    expected: int                   # bütün zincirlerde maliyeti beklenen CI (tekil)
    expected_costed: int

    @property
    def allocated(self) -> float:
        return sum(s.total for s in self.services.values())

    @property
    def coverage(self) -> float | None:
        return self.expected_costed / self.expected if self.expected else None


def allocate(policy: CostPolicy, services: Iterable[str], chain: Iterable[tuple[str, str]],
             cis: Mapping[str, tuple[str, Any, Any]], expected_classes: set[str]) -> Allocation:
    """Eşit paylı dağıtım. ``services``: hizmet kimlikleri; ``chain``: ``(hizmet, ci)``; ``cis``: CI → ``(sınıf,
    maliyet, para birimi)`` (zincirdeki ve maliyeti olan bütün CI'lar). Saf işlev: sorgu yapmaz."""
    svc = {s: ServiceCost(s) for s in services}
    holders: dict[str, list[str]] = defaultdict(list)
    for s, ci in chain:
        if s in svc and ci in cis and ci not in svc:
            holders[ci].append(s)
    other: dict[str, int] = defaultdict(int)
    total = unallocated = 0.0
    costed = unalloc_n = 0
    for ci, (_cls, cost, cc) in cis.items():
        if cost is None:
            continue
        if not policy.counts(cc):
            other[str(cc).upper()] += 1
            continue
        amount = float(cost)
        costed += 1
        total += amount
        if ci in svc:
            svc[ci].own += amount
            continue
        owners = holders.get(ci)
        if not owners:
            unallocated += amount
            unalloc_n += 1
            continue
        share = amount / len(owners)
        for s in owners:
            svc[s].shared += share
            svc[s].items.append((ci, share))
    exp_all: set[str] = set()
    exp_costed: set[str] = set()
    for ci, owners in holders.items():
        cls, cost, cc = cis[ci]
        if cls not in expected_classes:
            continue
        has = cost is not None and policy.counts(cc)
        exp_all.add(ci)
        if has:
            exp_costed.add(ci)
        for s in owners:
            svc[s].expected += 1
            svc[s].costed += int(has)
    for s in svc.values():
        s.items.sort(key=lambda x: (-x[1], x[0]))
    return Allocation(services=svc, total=total, unallocated=unallocated, unallocated_cis=unalloc_n,
                      other_currency=dict(other), costed_cis=costed, expected=len(exp_all),
                      expected_costed=len(exp_costed))
