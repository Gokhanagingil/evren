"""CMDB sağlık puanlaması (F1-09) — saf hesap: ölçüm oranlarından boyut ve genel puan; ölçüm SQL'leri.

Ölçümleri görev çalışanı toplar (``services/governance``); burada kurallar (metadata/health_rules.yaml), puan formülü
ve ölçümlerin ortak SQL ifadeleri vardır. Pano ile ayrıntıdaki CI listesi (``/api/v1/ci?scope=``) aynı ifadeyi
kullanır: sayı ile liste ayrışmaz (S1.7, ADR-0055).

* **Mükerrer adayı:** aynı sınıf ailesinde güçlü kimlik anahtarını (seri, UUID, FQDN, MAC, kaynak kimliği) başka bir
  CI ile paylaşan ya da açık eşleştirme kaydında birden çok adayı olan CI (görünüm ``ingest.duplicate_candidate``).
  Ad ve IP tek başına kimlik değildir (kural 7): sayılmaz.
* **Kopuk referans:** başvuru alanındaki değerin hedef tabloda olmaması (destek grubu, sahip, konum, üretici, CI
  başvuruları…). Alanlar sözlükten; hedef tablo boşsa o alan ölçülmez (referans verisi henüz gelmemiş).
* **Sahiplik onayı:** onay politikası kapsamındaki CI'ın onayı geçerli mi (süresi içinde, onaylayan bugün sorumlu).

Puanlar 0–100, bir ondalık. Ölçülemeyen ölçüm (paydası 0) puana katılmaz; tümü ölçülemezse boyut ``None``.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["DIMENSIONS", "STRONG_KEY_TYPES", "Ratio", "ReferenceCheck", "attestation_invalid_sql", "completeness_ratio",
           "dangling_sql", "dimension_score", "duplicate_sql", "grade", "overall_score", "reference_checks"]

#: Mükerrer adayında sayılan güçlü kimlik anahtarları (ad, kısa ad ve IP tek başına kimlik değildir; kural 7)
STRONG_KEY_TYPES = ("serial", "uuid", "fqdn", "mac", "ext")
_ALIAS = re.compile(r"^[a-z][a-z0-9_]{0,15}\Z")

DIMENSIONS = ("completeness", "correctness", "compliance", "coverage")
DIMENSION_TR = {"completeness": "Tamlık", "correctness": "Doğruluk", "compliance": "Uyum", "coverage": "Kapsam"}
DEFAULT_WEIGHTS = {"completeness": 30, "correctness": 30, "compliance": 20, "coverage": 20}
RECOMMENDED_WEIGHT = 0.5


@dataclass(frozen=True)
class Ratio:
    """``good`` / ``total``: iyi durumdaki sayı / ölçülen sayı (ör. dolu alan / beklenen alan)."""

    good: int
    total: int

    @property
    def pct(self) -> float | None:
        return round(100 * self.good / self.total, 1) if self.total else None

    @classmethod
    def from_bad(cls, bad: int, total: int) -> Ratio:
        """Sorun sayısından (ör. eskimiş CI) iyi oranı."""
        return cls(max(total - bad, 0), total)


def completeness_ratio(ci_count: int, required: Mapping[str, int], recommended: Mapping[str, int]) -> Ratio:
    """Zorunlu alanlar tam, önerilen alanlar yarım ağırlıkla. ``required``/``recommended``: alan → dolu CI sayısı.

    Ağırlıklı oran tamsayıya çevrilirken 2 ile çarpılır (önerilen alan = 1, zorunlu = 2 birim).
    """
    good = 2 * sum(required.values()) + sum(recommended.values())
    total = ci_count * (2 * len(required) + len(recommended))
    return Ratio(good, total)


def dimension_score(ratios: Sequence[Ratio]) -> float | None:
    """Boyut puanı: ölçülebilen oranların eşit ağırlıklı ortalaması."""
    pcts = [r.pct for r in ratios if r.pct is not None]
    return round(sum(pcts) / len(pcts), 1) if pcts else None


def overall_score(scores: Mapping[str, float | None], weights: Mapping[str, int] | None = None) -> float | None:
    """Genel puan: ölçülebilen boyutların ağırlıklı ortalaması (ağırlıklar ölçülebilenlere yeniden dağıtılır)."""
    w = dict(weights or DEFAULT_WEIGHTS)
    known = {d: s for d, s in scores.items() if s is not None and w.get(d)}
    total_w = sum(w[d] for d in known)
    return round(sum(s * w[d] for d, s in known.items()) / total_w, 1) if total_w else None


def grade(score: float | None, thresholds: Mapping[str, Any] | None = None) -> str:
    """``good`` / ``warn`` / ``bad`` / ``unknown`` (arayüz rengi ve uyarı için)."""
    if score is None:
        return "unknown"
    t = thresholds or {"good": 85, "warn": 70}
    return "good" if score >= t["good"] else "warn" if score >= t["warn"] else "bad"


# ---------------------------------------------------------------------------------------------- ölçüm SQL'leri
def _alias(alias: str) -> str:
    if not _ALIAS.match(alias):
        raise ValueError("geçersiz takma ad")
    return alias


def duplicate_sql(alias: str = "c") -> str:
    """CI mükerrer adayı mı (görünüm ``ingest.duplicate_candidate``; göç 0055).

    Bağıntısız alt sorgu (``OFFSET 0`` çiti): görünüm bir kez hesaplanır. Bağıntılı ``EXISTS`` biçiminde planlayıcı
    istatistik eskiyken görünümün aday dizisini açan kolunu her CI için yeniden çalıştıran plan seçebiliyordu; CI listesi
    5 sn ifade sınırına takılıyordu (A1.5–A1.7'de GitHub CI'da ve bir kez yerelde görülen kararsız test)."""
    a = _alias(alias)
    return f"{a}.sys_id IN (SELECT d.ci_sys_id FROM ingest.duplicate_candidate d OFFSET 0)"  # noqa: S608 - sabit


@dataclass(frozen=True)
class ReferenceCheck:
    """Bir başvuru alanının kopukluk denetimi. ``classes``: sınıfa özgü alanda alanı taşıyan sınıflar (kök sınıf
    sütununda ``None``)."""

    field: str
    label: str
    target: str                 # ServiceNow tablo adı (sys_user, cmdb_ci…)
    table: str                  # Evren tablosu (ref.sys_user, cmdb.cmdb_ci)
    expr: str                   # alanın SQL ifadesi (sözlükten)
    alias: str = "c"
    classes: tuple[str, ...] | None = None

    def bad_sql(self) -> tuple[str, list[Any]]:
        """Değer dolu ve hedef tabloda yok (parametreli; tablo adı sabit listeden, ifade sözlükten)."""
        cond = (f"({self.expr} IS NOT NULL AND {self.expr}::text <> '' AND NOT EXISTS "  # noqa: S608 - sözlükten
                f"(SELECT 1 FROM {self.table} t WHERE t.sys_id::text = {self.expr}::text))")
        if self.classes is None:
            return cond, []
        return f"({self.alias}.sys_class_name = ANY(%s) AND {cond})", [list(self.classes)]


def reference_checks(md: Any, alias: str = "c") -> list[ReferenceCheck]:
    """Sözlükteki başvuru alanları: hedefi Evren'in referans tablolarından biri (``ref.*``) veya CI olanlar.
    ``duplicate_of`` yabancı anahtarla korunur (kopamaz), ölçülmez."""
    from .metadata import metadata_field_resolver
    from .reference import REFERENCE_TABLES

    a = _alias(alias)
    h = md.hierarchy
    found: dict[str, ReferenceCheck] = {}
    for cls in sorted(h.descendants("cmdb_ci") | {"cmdb_ci"}):
        for name, f in md.fields_of(cls).items():
            if f.get("type") != "reference" or name in found or name == "duplicate_of" or f.get("deprecated"):
                continue
            target = str(f.get("reference") or "")
            if target in REFERENCE_TABLES:
                table = f"ref.{REFERENCE_TABLES[target].db_table}"
            elif target in h and (target == "cmdb_ci" or "cmdb_ci" in h.ancestors(target)):
                table = "cmdb.cmdb_ci"
            else:
                continue
            owner = str(f.get("_table") or cls)
            expr = metadata_field_resolver(md, owner, a)(name).sql
            column = f.get("storage", "jsonb") == "column"
            classes = None if column else tuple(sorted(h.descendants(owner) | {owner}))
            found[name] = ReferenceCheck(name, str(f.get("label_tr") or name), target, table, expr, a, classes)
    return sorted(found.values(), key=lambda c: c.field)


def dangling_sql(checks: Sequence[ReferenceCheck]) -> tuple[str, list[Any]]:
    """CI'da en az bir kopuk başvuru var mı; denetim yoksa ``false``."""
    parts = [c.bad_sql() for c in checks]
    if not parts:
        return "false", []
    return "(" + " OR ".join(p[0] for p in parts) + ")", [v for p in parts for v in p[1]]


def attestation_invalid_sql(policy: Any, hierarchy: Any, alias: str = "c") -> tuple[str, list[Any]]:
    """Onay politikası kapsamında ve onayı geçerli değil (onaylanmamış, reddedilmiş, süresi dolmuş veya onaylayan
    artık sorumlu değil). ``attestation.AttestationPolicy.state`` ile aynı kural; politika yoksa ``false``."""
    a = _alias(alias)
    if not policy.enabled:
        return "false", []
    period, params = policy.period_sql(hierarchy, a)
    owners = policy.owners_sql(a)
    valid = (f"({a}.attestation_status = 'Attested' AND {a}.attested_date IS NOT NULL "
             f"AND {a}.attested_date + make_interval(days => {period}) > now() "
             f"AND COALESCE({a}.attested_by::text = ANY({owners}), false))")
    return f"({period} IS NOT NULL AND NOT {valid})", [*params, *params]
