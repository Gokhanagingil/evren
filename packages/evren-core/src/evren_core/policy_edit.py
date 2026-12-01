"""Kurum politikalarının panelden değiştirilmesi (Z1.3, F3-10, ADR-0067): değişiklik setinde ``set_policy`` işlemi.

Politika belgeleri (``metadata/<politika>.yaml``) bölüm bölüm değişir: işlem bir bölümün yeni değerini (``value``) ya
da kaldırılmasını (``remove: true``, varsayılana dönüş) taşır. Değer politikanın kendi doğrulayıcısından geçer; set yine
taslak → onay → yayın akışındadır, hazırlayan onaylayamaz. Tersi (geri alma) bölümün önceki değeridir.

Panelden düzenlenebilen politikalar ``POLICIES`` kataloğundadır; ilk sürümde değişiklik riski (dondurma takvimi, risk
eşikleri, onay kuralları). Öteki politika dosyaları tüketen servisler yayından hemen etkilenecek biçimde hazırlanınca
kataloğa eklenir (Z1.3b).
"""
from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .change_risk import LEVEL_TR, validate_change_risk

__all__ = ["MAX_VALUE_BYTES", "POLICIES", "PolicySpec", "apply_policy", "policy_inverse", "policy_summary",
           "validate_policy_payload"]

#: Bir bölüm değerinin en büyük JSON boyutu (dondurma takvimi 50 dönem ≈ 8 KB)
MAX_VALUE_BYTES = 32_000
_TYPE_TR = {"standard": "standart", "normal": "normal", "emergency": "acil"}


@dataclass(frozen=True)
class PolicySpec:
    attribute: str                       # Metadata alanı (ve dosya adı: metadata/<attribute>.yaml)
    label: str
    sections: Mapping[str, str]          # bölüm → Türkçe ad
    validate: Callable[[Mapping[str, Any]], list[str]]


POLICIES: dict[str, PolicySpec] = {
    "change_risk": PolicySpec(
        "change_risk", "Değişiklik politikası",
        {"freeze": "Dondurma takvimi", "approval": "Onay kuralları", "base": "Temel düzey (etki → düzey)",
         "unknown": "Etki bilinmiyorsa düzey", "no_window": "Planlı pencere yoksa en az düzey",
         "type_shift": "Değişiklik türünün etkisi", "collision": "Çakışan değişiklik", "history": "Yakın geçmiş",
         "stale_days": "Bayat CI verisi (gün)"},
        validate_change_risk),
}


def validate_payload_shape(payload: Mapping[str, Any]) -> str | None:
    keys = set(payload)
    if keys - {"value", "remove"} or ("value" in keys) == bool(payload.get("remove")):
        return "içerik ya yeni değer (value) ya da kaldırma (remove: true) olmalı"
    if "value" in keys:
        try:
            size = len(json.dumps(payload["value"], ensure_ascii=False, default=str).encode())
        except (TypeError, ValueError):
            return "değer JSON olarak yazılamıyor"
        if size > MAX_VALUE_BYTES:
            return f"değer en çok {MAX_VALUE_BYTES // 1000} KB olabilir"
    return None


def validate_policy_payload(table: str, element: str | None, payload: Mapping[str, Any]) -> list[str]:
    """Biçim denetimi (politika ve bölüm katalogda mı, içerik biçimi doğru mu). Değerin anlamı ``apply_policy``'de."""
    spec = POLICIES.get(table)
    if spec is None:
        return ["panelden düzenlenebilen bir politika değil"]
    if element not in spec.sections:
        return [f"{spec.label}: böyle bir bölüm yok"]
    shape = validate_payload_shape(payload)
    return [shape] if shape else []


def apply_policy(md: Any, table: str, element: str | None, payload: Mapping[str, Any]) -> None:
    """Bölümü ``md``'de değiştirir (yerinde; ``md`` çağıranın kopyasıdır). Politika belgesi derin kopyalanır:
    girdi metadata'sı paylaşılan sözlüğü değiştirmez. Hata varsa ``ValueError`` (Türkçe iletiler)."""
    errors = validate_policy_payload(table, element, payload)
    if errors:
        raise ValueError(errors)
    spec = POLICIES[table]
    doc = copy.deepcopy(getattr(md, spec.attribute) or {}) or {"version": 1}
    if payload.get("remove"):
        doc.pop(element, None)
    else:
        doc[element] = copy.deepcopy(payload["value"])
    errs = spec.validate(doc)
    if errs:
        raise ValueError(errs)
    setattr(md, spec.attribute, doc)


def policy_inverse(md: Any, table: str, element: str | None) -> dict[str, Any]:
    """İşlemden hemen önceki ``md``'ye göre ters içerik: bölümün önceki değeri ya da (yoksa) kaldırma."""
    doc = getattr(md, POLICIES[table].attribute) or {}
    if element in doc:
        return {"value": copy.deepcopy(doc[element])}
    return {"remove": True}


def _level(v: Any) -> str:
    return LEVEL_TR.get(str(v), str(v))


def policy_summary(table: str, element: str | None, payload: Mapping[str, Any]) -> str:
    """İşlemin Türkçe tek cümlesi (değişiklik seti, dosya yorumu, denetim)."""
    spec = POLICIES.get(table)
    label = spec.label if spec else table
    section = spec.sections.get(element or "", element) if spec else element
    if payload.get("remove"):
        return f"{label}: {section} varsayılana döner"
    v = payload.get("value")
    text: str
    if element == "freeze" and isinstance(v, list):
        names = [str(f.get("name")) for f in v if isinstance(f, Mapping)]
        text = f"{len(names)} dönem" + (f" ({', '.join(names[:4])}{'…' if len(names) > 4 else ''})" if names else "")
    elif element == "approval" and isinstance(v, Mapping):
        parts = []
        for lv in ("high", "medium", "low"):
            r = v.get(lv)
            if isinstance(r, Mapping):
                g = len(r.get("groups") or [])
                parts.append(f"{_level(lv)} {'onay gerekir' if r.get('required') else 'onay gerekmez'}"
                             + (f" ({g} grup)" if g else ""))
        pre = v.get("preapproved_types")
        if isinstance(pre, list):
            parts.append("önceden onaylı: " + (", ".join(_TYPE_TR.get(t, t) for t in pre) or "yok"))
        text = "; ".join(parts)
    elif element in ("unknown", "no_window"):
        text = _level(v)
    elif element == "base" and isinstance(v, Mapping):
        text = ", ".join(f"etki {k} → {_level(x)}" for k, x in sorted(v.items(), key=lambda kv: str(kv[0])))
    elif element == "type_shift" and isinstance(v, Mapping):
        text = ", ".join(f"{_TYPE_TR.get(k, k)} {x:+d}" if isinstance(x, int) else f"{k} {x}" for k, x in v.items())
    elif element == "history" and isinstance(v, Mapping):
        text = f"{v.get('days')} günde {v.get('unauthorized')} yetkisiz değişiklik → {v.get('shift', 1)} düzey yukarı"
    elif element == "collision" and isinstance(v, Mapping):
        text = f"pay {v.get('tolerance_minutes')} dk, {v.get('shift', 1)} düzey yukarı"
    else:
        text = str(v)
    return f"{label}: {section} → {text}"
