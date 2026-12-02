"""Görev önceliği (P1.4, ADR-0046): CI'ın taşıdığı hizmetin kritikliği × kuralın önemi. Saf mantık, G/Ç yok.

ServiceNow'daki etki × aciliyet desenidir:

* **Etki** CI'ın etki zinciriyle taşıdığı hizmetlerin en yüksek iş kritikliğidir. Zincir, ilişki tiplerinin bağımlılık
  yönüdür (``relationship_types.yaml`` → ``impact``, ADR-0030): sunucu → üzerinde çalışan uygulama → onu kullanan
  hizmet. Hizmet bulunamazsa etki ``unknown_impact``'tir ve bu da metinde söylenir: hizmet bağı olmayan CI'ın önceliği
  tahmindir.
* **Aciliyet** kuralın önemidir (``critical`` … ``low``).
* **Öncelik** matristen gelir (1 Kritik … 5 Planlı). Görev süresi, önceliğin süresi ile kuralın süresinden kısa olanıdır.

Politika ``metadata/priority.yaml``'dadır; ürün adı içermez (kural 8). Hizmet zinciri tek sorguda, başlangıç CI'ları
toplu olarak yürünür (``services_sql``): ``UNION`` ile (CI, derinlik) tekrarları atılır, derinlik sınırlıdır; yoğun
ilişki ağında yol sayısı patlamaz.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["IMPACT_TR", "PRIORITY_TR", "URGENCY_TR", "PriorityPolicy", "services_sql", "validate_priority"]

PRIORITY_TR = {1: "1 - Kritik", 2: "2 - Yüksek", 3: "3 - Orta", 4: "4 - Düşük", 5: "5 - Planlı"}
IMPACT_TR = {1: "Yüksek", 2: "Orta", 3: "Düşük"}
URGENCY_TR = IMPACT_TR
SEVERITIES = ("critical", "high", "medium", "low")
_KEYS = {"version", "criticality_field", "service_classes", "max_depth", "impact", "unknown_impact", "urgency", "matrix",
         "due_days"}
_LEVELS = (1, 2, 3)


def _level(value: Any) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n in _LEVELS else None


@dataclass(frozen=True)
class PriorityPolicy:
    criticality_field: str = "busines_criticality"
    service_classes: tuple[str, ...] = ("cmdb_ci_service",)
    max_depth: int = 6
    impact: Mapping[str, int] = field(default_factory=dict)
    unknown_impact: int = 3
    urgency: Mapping[str, int] = field(default_factory=dict)
    matrix: Mapping[int, Mapping[int, int]] = field(default_factory=dict)
    due_days: Mapping[int, int] = field(default_factory=dict)
    enabled: bool = True

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> PriorityPolicy:
        """Doğrulanmış belgeden (``validate_priority``). Belge yoksa öncelik kapalıdır (görevler eski davranışla)."""
        if not doc:
            return cls(enabled=False)
        return cls(
            criticality_field=str(doc["criticality_field"]),
            service_classes=tuple(doc["service_classes"]),
            max_depth=int(doc.get("max_depth", 6)),
            impact={str(k): int(v) for k, v in doc["impact"].items()},
            unknown_impact=int(doc.get("unknown_impact", 3)),
            urgency={str(k): int(v) for k, v in doc["urgency"].items()},
            matrix={int(i): {int(u): int(p) for u, p in row.items()} for i, row in doc["matrix"].items()},
            due_days={int(p): int(d) for p, d in doc["due_days"].items()},
        )

    def impact_of(self, criticality: str | None) -> int | None:
        return self.impact.get(str(criticality or "").strip()) if criticality else None

    def decide(self, severity: str, services: Sequence[Mapping[str, Any]], *, rule_due_days: int) -> dict[str, Any]:
        """Bulgunun önceliği. ``services``: CI'ın taşıdığı hizmetler ``{sys_id, name, criticality, depth}``.
        Döner: öncelik, etki, aciliyet, belirleyen hizmet, süre (gün) ve tek cümlelik açıklama."""
        rated = [(self.impact_of(s.get("criticality")), s) for s in services]
        rated = [(i, s) for i, s in rated if i is not None]
        if rated:  # en yüksek etki; eşitse en yakın hizmet, sonra ad
            impact, svc = min(rated, key=lambda x: (x[0], int(x[1].get("depth") or 0), str(x[1].get("name") or "")))
        else:
            impact, svc = self.unknown_impact, None
        urgency = self.urgency.get(severity, 2)
        priority = self.matrix[impact][urgency]
        days = min(int(rule_due_days), self.due_days.get(priority, int(rule_due_days)))
        if svc is not None:
            why = (f"{svc.get('name') or 'adsız hizmet'} hizmetini taşıyor (iş kritikliği {svc.get('criticality')}, "
                   f"{svc.get('depth')} adım)")
        elif services:
            why = "taşıdığı hizmetlerin iş kritikliği girilmemiş"
        else:
            why = "taşıdığı hizmet bulunamadı (hizmet bağı yok)"
        out: dict[str, Any] = {
            "priority": priority, "priority_tr": PRIORITY_TR[priority], "impact": impact, "impact_tr": IMPACT_TR[impact],
            "urgency": urgency, "urgency_tr": URGENCY_TR[urgency], "due_days": days,
            "services": len(services),
            "text": f"Öncelik {PRIORITY_TR[priority]}: {why}; kuralın önemi {_SEVERITY_TR.get(severity, severity)}.",
        }
        if svc is not None:
            out["service"] = {"sys_id": svc.get("sys_id"), "name": svc.get("name"), "class": svc.get("class"),
                              "criticality": svc.get("criticality"), "depth": svc.get("depth")}
        return out


_SEVERITY_TR = {"critical": "kritik", "high": "yüksek", "medium": "orta", "low": "düşük"}


def validate_priority(doc: Mapping[str, Any] | None, *, hierarchy: Any, fields_of: Callable[[str], Mapping[str, Any]],
                      products: Iterable[str] = ()) -> list[str]:
    """``metadata/priority.yaml`` doğrulaması. Dosya yoksa hata yok (öncelik kapalı)."""
    if not doc:
        return []
    errs: list[str] = []
    where = "priority.yaml"
    unknown = set(doc) - _KEYS
    if unknown:
        errs.append(f"{where}: bilinmeyen anahtar: {', '.join(sorted(unknown))}")
    classes = doc.get("service_classes")
    fname = doc.get("criticality_field")
    if not isinstance(classes, list) or not classes:
        errs.append(f"{where}: service_classes boş olamaz")
        classes = []
    for c in classes:
        if c not in hierarchy:
            errs.append(f"{where}: bilinmeyen sınıf {c}")
        elif not isinstance(fname, str) or fname not in fields_of(c):
            errs.append(f"{where}: {c} sınıfında kritiklik alanı ({fname}) yok")
    depth = doc.get("max_depth", 6)
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 10:
        errs.append(f"{where}: max_depth 1 ile 10 arasında olmalı")
    impact = doc.get("impact")
    if not isinstance(impact, Mapping) or not impact or any(_level(v) is None for v in impact.values()):
        errs.append(f"{where}: impact her kritiklik değerini 1, 2 veya 3'e eşlemeli")
    if _level(doc.get("unknown_impact", 3)) is None:
        errs.append(f"{where}: unknown_impact 1, 2 veya 3 olmalı")
    urgency = doc.get("urgency")
    if not isinstance(urgency, Mapping) or set(urgency) != set(SEVERITIES) or any(_level(v) is None
                                                                                for v in urgency.values()):
        errs.append(f"{where}: urgency dört önem düzeyini (critical, high, medium, low) 1–3'e eşlemeli")
    matrix = doc.get("matrix")
    ok = isinstance(matrix, Mapping) and {_level(k) for k in matrix} == set(_LEVELS)
    if ok:
        for row in matrix.values():
            if not isinstance(row, Mapping) or {_level(k) for k in row} != set(_LEVELS) or any(
                    isinstance(p, bool) or not isinstance(p, int) or p not in PRIORITY_TR for p in row.values()):
                ok = False
    if not ok:
        errs.append(f"{where}: matrix 3 × 3 olmalı (etki 1–3 × aciliyet 1–3 → öncelik 1–5)")
    due = doc.get("due_days")
    if not isinstance(due, Mapping) or {int(k) for k in due if str(k).isdigit()} != set(PRIORITY_TR) or any(
            isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 365 for d in due.values()):
        errs.append(f"{where}: due_days beş öncelik için 1–365 gün olmalı")
    text = str(doc).casefold()
    for p in products:
        if p and p.casefold() in text:
            errs.append(f"{where}: ürün adı içermemeli ({p}); kural 8")
    return errs


def services_sql(md: Any, policy: PriorityPolicy) -> tuple[str, dict[str, Any]]:
    """Başlangıç CI'larının (``%(starts)s``) etki zinciriyle taşıdığı hizmetler: ``(start, sys_id, name, class,
    criticality, depth)``. Emekli hizmet sayılmaz; zincir emekli CI'ın üzerinden yürümez (C1.10: emekli uygulamanın
    arkasındaki hizmet canlı sunucunun önceliğini yükseltmez; "ya şöyle olursa?" ile aynı). Kritiklik alanı sözlükten
    çözülür (kullanıcı girdisi değil)."""
    from .governance import NOT_RETIRED_SQL, not_retired_sql
    from .metadata import metadata_field_resolver

    kinds = {name: d for name, d in md.impact_directions.items() if d != "none"}
    services = sorted({c for root in policy.service_classes if root in md.hierarchy
                       for c in md.hierarchy.descendants(root) | {root}})
    crit = metadata_field_resolver(md, policy.service_classes[0], "c")(policy.criticality_field).sql
    query = f"""
WITH RECURSIVE kinds(type_name, dir) AS (SELECT * FROM unnest(%(types)s::text[], %(dirs)s::text[])),
edges AS (
  SELECT CASE WHEN k.dir = 'parent' THEN r.parent ELSE r.child END AS dependent,
         CASE WHEN k.dir = 'parent' THEN r.child ELSE r.parent END AS dependency
    FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type JOIN kinds k ON k.type_name = t.name),
walk(start, ci, depth) AS (
  SELECT s.id, e.dependent, 1 FROM unnest(%(starts)s::text[]) AS s(id) JOIN edges e ON e.dependency = s.id
  UNION
  SELECT w.start, e.dependent, w.depth + 1 FROM walk w JOIN edges e ON e.dependency = w.ci
    JOIN cmdb.cmdb_ci x ON x.sys_id = w.ci
   WHERE w.depth < %(depth)s AND e.dependent <> w.start AND {not_retired_sql('x')})
SELECT DISTINCT ON (w.start, w.ci) w.start, w.ci, c.name, c.sys_class_name, {crit}, w.depth
  FROM walk w JOIN cmdb.cmdb_ci c ON c.sys_id = w.ci
 WHERE c.sys_class_name = ANY(%(services)s) AND {NOT_RETIRED_SQL}
 ORDER BY w.start, w.ci, w.depth"""  # noqa: S608 - alan sözlükten, sınıf ve tipler parametre
    return query, {"types": list(kinds), "dirs": list(kinds.values()), "depth": policy.max_depth,
                   "services": services}
