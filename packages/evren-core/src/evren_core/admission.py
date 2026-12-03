"""CMDB'ye alma politikası (V1, F1-50, ADR-0103): kaynak kaydının CI olup olmayacağına karar veren kurallar.

Bağlayıcının eşleme dosyası kaynak alanını anlamlandırır; **almaya politika karar verir**. Kural sınıfa (alt sınıfları
dahil), isteğe bağlı olarak kaynak rolüne (kural 8: ürüne değil role) ve kaydın bir özniteliğine bakar. İki eylem:

* ``exclude`` — **alınmaz**: kayıt saklanır, CI açılmaz; nedeni "CMDB'ye alınmayanlar" listesinde görünür (ör. test
  ortamı, yönetilmeyen uç cihaz).
* ``wait`` — **görülmeye devam ederse alınır**: kayıt ilk görüldüğünden ``wait_hours`` saat sonra hâlâ geliyorsa CI
  açılır; daha önce kaybolan kayıt CMDB'yi kirletmez (ör. kısa ömürlü konteyner ve VM).

Sınırlar (kural 3 ve 4):

* Politika yalnız **yeni CI açılmasını** engeller. Var olan bir CI'a kimlikle bağlanan kayıt yine bağlanır (zenginleştirme);
  kuralla eşleşen ama zaten CI'ı olan kayıtların CI'ı emekliye ayrılmaz, silinmez. Etki provası onları yalnız sayar.
* Kurallar sırayla denenir; ilk eşleşen karar verir. Kapalı (``enabled: false``) kural uygulanmaz.

Koşul alanı sözlükten doğrulanır (sınıfın alanı); karşılaştırma büyük/küçük harf ve Türkçe karakterden bağımsızdır
(``ascii_fold``). Politika kurumundur: panelden değişiklik setiyle, dört gözle ve etki provasıyla düzenlenir (ADR-0067).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .normalize import ascii_fold

__all__ = ["ACTIONS", "OPS", "AdmissionRule", "Decision", "decide", "describe", "load_admission", "rule_matches",
           "validate_admission"]

ACTIONS = {"exclude": "Alınmaz", "wait": "Görülmeye devam ederse alınır"}
OPS = {"equals": "eşittir", "starts_with": "ile başlar", "contains": "içerir", "empty": "boştur",
       "not_empty": "doludur"}
_NO_VALUE = {"empty", "not_empty"}
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
MAX_RULES = 50
MAX_WAIT_HOURS = 720


@dataclass(frozen=True)
class AdmissionRule:
    id: str
    label: str
    cls: str
    action: str
    reason: str
    role: str | None = None
    attribute: str | None = None
    op: str | None = None
    value: str | None = None
    wait_hours: int = 0
    enabled: bool = True


@dataclass(frozen=True)
class Decision:
    """Kayıt için kararın sonucu: ``held`` ise CI açılmaz (``until`` varsa o andan sonra yeniden denenir)."""
    rule: AdmissionRule
    held: bool
    until: datetime | None
    text: str


def load_admission(doc: Mapping[str, Any] | None) -> list[AdmissionRule]:
    """Doğrulanmış politika belgesinden kurallar (sırasıyla)."""
    out: list[AdmissionRule] = []
    for r in (doc or {}).get("rules") or []:
        out.append(AdmissionRule(
            id=str(r["id"]), label=str(r["label"]), cls=str(r["class"]), action=str(r["action"]),
            reason=str(r["reason"]), role=r.get("role") or None, attribute=r.get("attribute") or None,
            op=r.get("op") or None, value=None if r.get("value") in (None, "") else str(r["value"]),
            wait_hours=int(r.get("wait_hours") or 0), enabled=bool(r.get("enabled", True))))
    return out


def _fold(value: Any) -> str:
    return ascii_fold(str(value)).strip()


def _condition(rule: AdmissionRule, attributes: Mapping[str, Any]) -> bool:
    if rule.attribute is None:
        return True
    raw = attributes.get(rule.attribute)
    present = raw not in (None, "") and str(raw).strip() != ""
    if rule.op == "empty":
        return not present
    if rule.op == "not_empty":
        return present
    if not present or rule.value is None:
        return False
    have, want = _fold(raw), _fold(rule.value)
    if rule.op == "equals":
        return have == want
    if rule.op == "starts_with":
        return have.startswith(want)
    return want in have  # contains


def rule_matches(rule: AdmissionRule, *, cls: str, role: str | None, attributes: Mapping[str, Any],
                 hierarchy: Any) -> bool:
    """Kural bu kayda uyuyor mu (sınıf ve alt sınıfları, rol, koşul)? Kapalı kural uymaz."""
    if not rule.enabled:
        return False
    if cls != rule.cls and not (rule.cls in hierarchy and cls in hierarchy.descendants(rule.cls)):
        return False
    if rule.role and role != rule.role:
        return False
    return _condition(rule, attributes)


def decide(rules: Sequence[AdmissionRule], *, cls: str, role: str | None, attributes: Mapping[str, Any],
           first_seen: datetime, now: datetime, hierarchy: Any) -> Decision | None:
    """Yeni CI açılacak kayıt için karar: ``None`` alınır; ``Decision`` ise ilk uyan kuralın kararı. Bekleme süresi
    dolmuş ``wait`` kuralı kaydı alır (``None``)."""
    for rule in rules:
        if not rule_matches(rule, cls=cls, role=role, attributes=attributes, hierarchy=hierarchy):
            continue
        if rule.action == "exclude":
            return Decision(rule, True, None, f"CMDB'ye alınmaz ({rule.label}): {rule.reason}")
        until = first_seen + timedelta(hours=rule.wait_hours)
        if now >= until:
            return None
        return Decision(rule, True, until, f"{rule.wait_hours} saat görülmeye devam ederse alınır ({rule.label}): "
                                           f"{rule.reason}")
    return None


def describe(rule: AdmissionRule, *, class_label: str | None = None, role_label: str | None = None,
             attribute_label: str | None = None) -> str:
    """Kuralın Türkçe cümlesi (panel ve etki provası)."""
    who = f"{class_label or rule.cls} sınıfındaki"
    if rule.role:
        who += f" {role_label or rule.role} rolündeki kaynaktan gelen"
    cond = ""
    if rule.attribute:
        field_ = attribute_label or rule.attribute
        cond = (f", {field_} {OPS[rule.op or 'equals']}" if rule.op in _NO_VALUE
                else f", {field_} \"{rule.value}\" {OPS[rule.op or 'equals']}")
    act = ("CMDB'ye alınmaz" if rule.action == "exclude"
           else f"{rule.wait_hours} saat görülmeye devam ederse CMDB'ye alınır")
    return f"{who} kayıt{cond}: {act}." + ("" if rule.enabled else " (Kapalı)")


def validate_admission(doc: Mapping[str, Any] | None, *, hierarchy: Any, fields_of: Callable[[str], Mapping[str, Any]],
                       roles: Iterable[str], products: Iterable[str] = ()) -> list[str]:
    """Politika belgesinin doğrulaması; Türkçe hata iletileri. Kural ürüne değil role yazılır (kural 8)."""
    if not doc:
        return []
    errors: list[str] = []
    p = "admission"
    if set(doc) - {"version", "rules"}:
        errors.append(f"{p}: bilinmeyen anahtar(lar): {', '.join(sorted(set(doc) - {'version', 'rules'}))}")
    rules = doc.get("rules") or []
    if not isinstance(rules, list):
        return [f"{p}.rules: liste olmalı"]
    if len(rules) > MAX_RULES:
        errors.append(f"{p}.rules: en çok {MAX_RULES} kural")
    role_set = set(roles)
    words = [w for w in products if len(w) >= 3]
    seen: set[str] = set()
    allowed = {"id", "label", "class", "role", "attribute", "op", "value", "action", "wait_hours", "reason", "enabled"}
    for i, r in enumerate(rules):
        q = f"{p}.rules[{i}]"
        if not isinstance(r, dict):
            errors.append(f"{q}: nesne olmalı")
            continue
        if set(r) - allowed:
            errors.append(f"{q}: bilinmeyen anahtar(lar): {', '.join(sorted(set(r) - allowed))}")
        rid = str(r.get("id") or "")
        if not _ID.match(rid):
            errors.append(f"{q}.id: küçük harf, rakam ve tire (2–60)")
        elif rid in seen:
            errors.append(f"{q}.id: '{rid}' iki kez")
        seen.add(rid)
        label, reason = str(r.get("label") or ""), str(r.get("reason") or "")
        if not 3 <= len(label) <= 80:
            errors.append(f"{q}.label: 3–80 karakter")
        if not 5 <= len(reason) <= 300:
            errors.append(f"{q}.reason: 5–300 karakter (neden alınmadığı listede görünür)")
        for text, key in ((label, "label"), (reason, "reason")):
            hit = next((w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.IGNORECASE)), None)
            if hit:
                errors.append(f"{q}.{key}: ürün adı ('{hit}') içeremez; kural kaynak rolüne yazılır (kural 8)")
        cls = str(r.get("class") or "")
        if cls not in hierarchy:
            errors.append(f"{q}.class: sınıf sözlükte yok: '{cls}'")
        elif cls == "cmdb_ci":
            errors.append(f"{q}.class: kök sınıf (cmdb_ci) bütün CI'ları kapsar; daha dar bir sınıf seçin")
        if r.get("role") not in (None, "") and r.get("role") not in role_set:
            errors.append(f"{q}.role: kaynak rolü yok: '{r.get('role')}' ({', '.join(sorted(role_set))})")
        attr, op = r.get("attribute") or None, r.get("op") or None
        if attr is None and (op or r.get("value") not in (None, "")):
            errors.append(f"{q}: koşul işlemi ya da değeri var ama alan yok")
        if attr is not None:
            if cls in hierarchy and attr not in fields_of(cls):
                errors.append(f"{q}.attribute: '{cls}' sınıfında '{attr}' alanı yok")
            if op not in OPS:
                errors.append(f"{q}.op: {', '.join(OPS)} olmalı")
            elif op not in _NO_VALUE and not 1 <= len(str(r.get("value") or "")) <= 120:
                errors.append(f"{q}.value: 1–120 karakter")
            elif op in _NO_VALUE and r.get("value") not in (None, ""):
                errors.append(f"{q}.value: '{OPS[op]}' koşulunda değer verilmez")
        action = r.get("action")
        if action not in ACTIONS:
            errors.append(f"{q}.action: {', '.join(ACTIONS)} olmalı")
        wait = r.get("wait_hours")
        if action == "wait":
            if not isinstance(wait, int) or isinstance(wait, bool) or not 1 <= wait <= MAX_WAIT_HOURS:
                errors.append(f"{q}.wait_hours: 1–{MAX_WAIT_HOURS} saat")
        elif wait not in (None, 0):
            errors.append(f"{q}.wait_hours: yalnız 'görülmeye devam ederse alınır' eyleminde")
        if not isinstance(r.get("enabled", True), bool):
            errors.append(f"{q}.enabled: true/false")
    return errors
