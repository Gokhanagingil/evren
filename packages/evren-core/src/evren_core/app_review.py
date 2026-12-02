"""Uygulama sahibinin dönemsel gözden geçirmesi (C1.6, F1-37, ADR-0087).

Kampanyanın kontrol listesi (``gov.campaign.checklist``) doluysa görev, sorumlunun gözden geçirme ekranında teyit
edilir: maddeler tek tek işaretlenir, beyan onaylanır. Teyit bir kanıttır (``gov.task_review``):

* kim (oturum kimliği ve ``sys_user``), ne zaman, hangi maddeler, beyanın tam metni;
* teyit anındaki kaydın anlık görüntüsü (görülebilen alanlar ve ilişkiler) ve onun SHA-256 özeti;
* gözden geçirme süresince (görev açıldıktan sonra) istenen değişiklikler: alan düzenlemeleri ve ilişki ekleme/kaldırma.

Değişiklik varsa sonuç "düzeltildi ve teyit edildi" (``corrected``), yoksa "teyit edildi" (``confirmed``). Kanıt
kampanya sonucuyla GRC Platformu'na gider (``controls.evaluate_campaign``). Saf işlevler; veritabanına dokunmaz.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

__all__ = ["APPLICATION_REVIEW_CHECKLIST", "MAX_ITEMS", "answers", "canonical", "outcome", "review_summary",
           "snapshot", "statement", "validate_checklist"]

MAX_ITEMS = 15
ITEM_MIN, ITEM_MAX = 5, 300

#: "Uygulama sahibi gözden geçirmesi" şablonunun maddeleri (panelde değiştirilebilir; ürün adı yok)
APPLICATION_REVIEW_CHECKLIST: tuple[str, ...] = (
    "Uygulamanın sahibi, yöneteni ve destek grubu doğru.",
    "Uygulamanın çalıştığı sunucular, bağlı olduğu veritabanları ve öteki ilişkileri eksiksiz ve doğru.",
    "Sürüm, tür ve kullanım amacı gibi teknik bilgiler güncel.",
    "Uygulamanın kritikliği ve hizmet verdiği iş hizmetleri doğru.",
    "Artık kullanılmayan bileşen ya da ilişki kalmadı.",
)


def validate_checklist(items: Any) -> list[str]:
    """Kontrol listesi: metin dizisi, en çok 15 madde, her biri 5–300 karakter, tekrarsız. Döner: hata metinleri."""
    if not isinstance(items, list):
        return ["Kontrol listesi madde listesi olmalı."]
    errors: list[str] = []
    if len(items) > MAX_ITEMS:
        errors.append(f"Kontrol listesinde en çok {MAX_ITEMS} madde olabilir.")
    seen: set[str] = set()
    for i, item in enumerate(items, 1):
        if not isinstance(item, str) or not ITEM_MIN <= len(item.strip()) <= ITEM_MAX:
            errors.append(f"{i}. madde {ITEM_MIN}–{ITEM_MAX} karakter olmalı.")
            continue
        key = " ".join(item.split()).casefold()
        if key in seen:
            errors.append(f"{i}. madde tekrar ediyor.")
        seen.add(key)
    return errors


def statement(ci_name: str) -> str:
    """Teyit beyanı (kanıta tam metniyle girer)."""
    return (f"Yukarıdaki konuları kontrol ettim; {ci_name} kaydının bilgilerinin ve ilişkilerinin güncel olduğunu "
            "teyit ediyorum.")


def answers(items: Sequence[str], checked: Iterable[int]) -> tuple[list[dict[str, Any]], list[int]]:
    """Maddeler ve işaretler → kanıt satırları; döner (satırlar, işaretlenmeyen madde numaraları — 1'den)."""
    marks = set(checked)
    rows = [{"item": item, "checked": i in marks} for i, item in enumerate(items)]
    return rows, [i + 1 for i, r in enumerate(rows) if not r["checked"]]


def outcome(changes: Sequence[Mapping[str, Any]]) -> str:
    """Gözden geçirme süresince değişiklik istendiyse ``corrected``, istenmediyse ``confirmed``."""
    return "corrected" if changes else "confirmed"


def canonical(value: Any) -> str:
    """Kararlı JSON (anahtarlar sıralı, boşluksuz): özet her yerde aynı çıkar."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def snapshot(ci: Mapping[str, Any], fields: Mapping[str, Any],
             relations: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any], str]:
    """Teyit anındaki kayıt: CI kimliği, görülebilen alanların değeri ve ilişkiler (sıralı). Döner (görüntü, SHA-256)."""
    rels = sorted(({"type": r["type"], "direction": r["direction"], "target": r["target"],
                    "target_name": r.get("target_name"), "target_class": r.get("target_class")} for r in relations),
                  key=lambda r: (r["type"], r["direction"], r["target"]))
    doc = {"ci": {"sys_id": ci["sys_id"], "name": ci.get("name"), "class": ci.get("sys_class_name")},
           "fields": {k: fields[k] for k in sorted(fields)}, "relations": rels}
    return doc, hashlib.sha256(canonical(doc).encode("utf-8")).hexdigest()


def review_summary(r: Mapping[str, Any]) -> dict[str, Any]:
    """GRC kanıt dosyasındaki tek gözden geçirme satırı (içerik değil, kanıtın özü)."""
    items = r.get("checklist") or []
    return {"review": r["sys_id"], "ci": r["ci_sys_id"], "name": r.get("ci_name"), "reviewer": r["reviewer"],
            "reviewer_name": r.get("reviewer_name"), "reviewed_at": r["reviewed_at"], "outcome": r["outcome"],
            "checklist": f"{sum(1 for i in items if i.get('checked'))}/{len(items)}",
            "changes": len(r.get("changes") or []), "snapshot_sha256": r["snapshot_sha256"]}
