"""Süreç tanımının panelden değiştirilmesi (E1.4b, F4-06, ADR-0081): değişiklik setinde ``set_process`` işlemi.

Süreç tanımı şema metadata'sıdır (kural 6; ``metadata/task_model.yaml``). Bu yüzden kurum politikası gibi yayından hemen
yürürlüğe girmez: şema değişiklik setidir (Şema tasarımcısı hazırlar, başkası onaylar), yayında ``metadata/changes/``
dosyası olur ve dağıtımla yürürlüğe girer; geri alma tersi taslaktır (K1.4).

İşlem bir sınıfın bir bölümünü değiştirir (``element``):

* ``form``        form bölümleri: ``[{title, fields}]``
* ``transitions`` izinli geçişler: ``[{from, to, when?, approval?, reopen?}]``
* ``states``      durum kuralları: ``[{value, requires, sla}]`` — yalnız duruma girerken zorunlu alanlar ve durumun iş
  süresine etkisi değişir; durum eklenip kaldırılmaz (durum değeri ServiceNow seçimidir, kayıtlar o değerde durur),
  ad, kapalılık, damga ve onay tanımı korunur.

İçerik yeni değer (``value``) ya da kaldırma (``remove: true``: üst sınıfın tanımına dönüş) taşır. Bölüm sınıfta yoksa
(kalıtılıyorsa) yeni değer sınıfa kendi tanımı olarak yazılır. Değer süreç modelinin doğrulayıcısından geçer: mahsur
kalan durum, formda olmayan zorunlu alan, onay akışını bozan geçiş reddedilir. Açık kayıtlara etkisi (geçişi kalkan,
yeni zorunlu alanı boş, iş süresi değişen kayıtlar) API'de provada hesaplanır.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from .task_model import SLA_ROLE_TR, SLA_ROLES

__all__ = ["SECTIONS", "apply_process", "process_inverse", "process_summary", "validate_process_payload"]

SECTIONS = {"form": "Form", "transitions": "Durum geçişleri", "states": "Durum kuralları"}
_MAX_SECTIONS, _MAX_FIELDS, _MAX_TRANSITIONS = 12, 60, 80


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _names(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and 1 <= len(x) <= 80 for x in v)


def _shape(element: str, value: Any) -> list[str]:
    if element == "form":
        if not isinstance(value, list) or not 1 <= len(value) <= _MAX_SECTIONS:
            return [f"form 1–{_MAX_SECTIONS} bölümden oluşmalı"]
        for sec in value:
            if not isinstance(sec, Mapping) or set(sec) - {"title", "fields"} or not isinstance(sec.get("title"), str) \
                    or not 1 <= len(sec["title"].strip()) <= 60 or not _names(sec.get("fields")) \
                    or not 1 <= len(sec["fields"]) <= _MAX_FIELDS:
                return ["form bölümü başlık (1–60 karakter) ve alan adları listesi taşır"]
        return []
    if element == "transitions":
        if not isinstance(value, list) or not 1 <= len(value) <= _MAX_TRANSITIONS:
            return [f"geçişler 1–{_MAX_TRANSITIONS} kayıt olmalı"]
        for t in value:
            if not isinstance(t, Mapping) or set(t) - {"from", "to", "when", "approval", "reopen"}:
                return ["geçiş yalnız from, to, when, approval ve reopen taşır"]
            if not all(isinstance(t.get(k), list) and t[k] and all(_int(x) for x in t[k]) for k in ("from", "to")):
                return ["geçişin from ve to değerleri boş olmayan tam sayı listesi olmalı"]
            if any(k in t and not isinstance(t[k], bool) for k in ("approval", "reopen")):
                return ["geçişte approval ve reopen evet/hayır olmalı"]
            w = t.get("when")
            if w is not None and (not isinstance(w, Mapping) or not all(
                    isinstance(k, str) and _names(v) and v for k, v in w.items())):
                return ["geçiş koşulu alan → değer listesi olmalı"]
        return []
    if not isinstance(value, list) or not value:
        return ["durum kuralları liste olmalı"]
    for s in value:
        if not isinstance(s, Mapping) or set(s) - {"value", "requires", "sla"} or not _int(s.get("value")) \
                or not _names(s.get("requires") or []) or (s.get("sla") is not None and s.get("sla") not in SLA_ROLES):
            return [f"durum kuralı {{value, requires, sla: {'|'.join(SLA_ROLES)} ya da boş}} olmalı"]
    return []


def validate_process_payload(md: Any, cls: str, element: str | None, payload: Mapping[str, Any]) -> list[str]:
    """Biçim denetimi: sınıf kayıt açılabilen bir süreç kaydı mı, bölüm tanınıyor mu, içerik biçimi doğru mu."""
    tasks = md.tasks
    if cls not in tasks.classes or tasks.classes[cls].abstract:
        return [f"'{cls}' süreç tanımı düzenlenebilen bir kayıt türü değil"]
    if element not in SECTIONS:
        return [f"süreç bölümü {', '.join(SECTIONS)} olmalı"]
    keys = set(payload)
    if keys - {"value", "remove"} or ("value" in keys) == bool(payload.get("remove")):
        return ["içerik ya yeni değer (value) ya da kaldırma (remove: true) olmalı"]
    if payload.get("remove"):
        owner = tasks.owner(cls, element)
        parent = tasks.classes[cls].extends
        if owner != cls:
            return [f"{SECTIONS[element]} bu sınıfta tanımlı değil (zaten üst sınıftan geliyor)"]
        if parent is None or tasks.owner(parent, element) is None:
            return [f"{SECTIONS[element]} kaldırılamaz: üst sınıfta kalıtılacak tanım yok"]
        return []
    return _shape(element, payload["value"])


def _entry(doc: dict[str, Any], cls: str) -> dict[str, Any]:
    return next(c for c in doc.get("classes") or [] if c.get("name") == cls)


def _state_doc(md: Any, cls: str) -> list[dict[str, Any]]:
    """Sınıfın bugünkü (kalıtılan olabilir) durum tanımları, dosyadaki biçimiyle."""
    owner = md.tasks.owner(cls, "states")
    if owner is None:
        return []
    return copy.deepcopy(list(_entry(md.task_model, owner).get("states") or []))


def apply_process(md: Any, cls: str, element: str | None, payload: Mapping[str, Any]) -> None:
    """Bölümü ``md``'de değiştirir (yerinde; ``md`` çağıranın kopyasıdır). Süreç belgesi derin kopyalanır. Hata varsa
    ``ValueError`` (Türkçe iletiler). Anlam denetimi (mahsur durum, formda olmayan zorunlu alan…) metadata
    doğrulamasındadır (``validate_task_model``)."""
    errors = validate_process_payload(md, cls, element, payload)
    if errors:
        raise ValueError(errors)
    doc = copy.deepcopy(md.task_model)
    entry = _entry(doc, cls)
    assert element is not None
    if payload.get("remove"):
        entry.pop(element, None)
    elif element == "states":
        current = _state_doc(md, cls)
        wanted = {int(s["value"]): s for s in payload["value"]}
        have = [int(s["value"]) for s in current]
        if sorted(wanted) != sorted(have):
            raise ValueError(["durum eklenemez ya da kaldırılamaz; yalnız zorunlu alanlar ve iş süresi etkisi değişir "
                              f"(bu süreçte durumlar: {', '.join(map(str, have))})"])
        for s in current:
            w = wanted[int(s["value"])]
            req = [str(x) for x in w.get("requires") or []]
            if req:
                s["requires"] = req
            else:
                s.pop("requires", None)
            if w.get("sla"):
                s["sla"] = str(w["sla"])
            else:
                s.pop("sla", None)
        entry["states"] = current
    elif element == "form":
        entry["form"] = [{"title": str(sec["title"]).strip(), "fields": [str(x) for x in sec["fields"]]}
                         for sec in payload["value"]]
    else:
        out = []
        for t in payload["value"]:
            row: dict[str, Any] = {"from": [int(x) for x in t["from"]], "to": [int(x) for x in t["to"]]}
            if t.get("when"):
                row["when"] = {str(k): [str(x) for x in v] for k, v in t["when"].items()}
            if t.get("approval"):
                row["approval"] = True
            if t.get("reopen"):
                row["reopen"] = True
            out.append(row)
        entry["transitions"] = out
    md.task_model = doc


def _plain_states(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"value": int(s["value"]), "requires": list(s.get("requires") or []), "sla": s.get("sla") or None}
            for s in rows]


def process_inverse(md: Any, cls: str, element: str | None) -> dict[str, Any]:
    """İşlemden hemen önceki ``md``'ye göre ters içerik: sınıfın kendi tanımı ya da (yoksa) kaldırma (kalıtıma dönüş)."""
    entry = _entry(md.task_model, cls)
    if element not in entry or entry.get(element) is None:
        return {"remove": True}
    value = copy.deepcopy(entry[element])
    return {"value": _plain_states(value) if element == "states" else value}


def process_summary(cls: str, element: str | None, payload: Mapping[str, Any]) -> str:
    """İşlemin Türkçe tek cümlesi (değişiklik seti, dosya yorumu, denetim)."""
    section = SECTIONS.get(element or "", element)
    if payload.get("remove"):
        return f"{cls} süreci: {section} üst sınıftan kalıtılır (sınıfa özgü tanım kaldırılır)"
    v = payload.get("value") or []
    if element == "form":
        n = sum(len(s.get("fields") or []) for s in v if isinstance(s, Mapping))
        titles = ", ".join(str(s.get("title")) for s in v if isinstance(s, Mapping))
        text = f"{len(v)} bölüm ({titles}), {n} alan"
    elif element == "transitions":
        parts = []
        for t in v:
            if not isinstance(t, Mapping):
                continue
            tag = " (onayla)" if t.get("approval") else " (yeniden açma)" if t.get("reopen") else \
                " (koşullu)" if t.get("when") else ""
            parts.append(f"{','.join(map(str, t.get('from') or []))} → {','.join(map(str, t.get('to') or []))}{tag}")
        text = "; ".join(parts)
    else:
        parts = []
        for s in v:
            if not isinstance(s, Mapping):
                continue
            req = ", ".join(s.get("requires") or []) or "yok"
            sla = f", {SLA_ROLE_TR[s['sla']]}" if s.get("sla") in SLA_ROLE_TR else ""
            parts.append(f"{s.get('value')}: zorunlu {req}{sla}")
        text = "; ".join(parts)
    text = text if len(text) <= 300 else text[:297] + "…"
    return f"{cls} süreci: {section} → {text}"
