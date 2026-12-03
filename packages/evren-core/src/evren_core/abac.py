"""Yetkide nitelik koşulları (ABAC; F1-10, S1.6, ADR-0054). Saf mantık, G/Ç yok.

Koşullu izin (``iam.permission.condition``) yalnızca koşulu sağlayan CI'larda geçerlidir. Örnek: CI sahibi yalnızca
destek grubu üyesi olduğu CI'ların yönetişim alanlarını yazar::

    {"field": "support_group", "op": "in", "value": "$user.groups"}

Dil küçüktür ve güvenlidir:

* **Yaprak:** ``{"field": alan, "op": işlem, "value": değer}``. Alan yalnızca sözlükten çözülür
  (``metadata_field_resolver``); SQL'e ham girmez. İşlemler: ``eq``, ``ne``, ``in``, ``not_in``, ``empty``,
  ``not_empty``. Değer sabit (metin, sayı, mantıksal), sabit liste (en çok 50) veya kişinin niteliğidir:
  ``$user.sys_id`` (kişinin kendisi), ``$user.groups`` (grupları), ``$user.department`` (departmanı),
  ``$user.company`` (müşteri personelinin şirketi: müşteri bayraklı kanonik şirket ve takma ad kayıtları; T1.4,
  ADR-0102).
* **Birleşik:** ``{"all": [...]}`` (hepsi) ve ``{"any": [...]}`` (en az biri); en çok 3 düzey, 10 yaprak.
* **Güvenli varsayılan:** kişinin niteliği bilinmiyorsa (ör. Evren'de kişi kaydı yok) yaprak sağlanmaz; koşullu izin
  verilmez. Boş alan "eşittir" ile eşleşmez; ``ne`` ve ``not_in`` boş alanda sağlanır (değer listede değildir).

Üç değerlendirici aynı anlamı taşır ve testle karşılaştırılır: ``compile_sql`` listeleri süzer (satır koşulu,
parametreli SQL), ``evaluate`` tek kaydın değerleriyle karar verir (yazmada değişiklikten önce ve sonra),
``compile_search`` arama dizininin süzgecini üretir (T1.5, ADR-0102). Dizin süzgeci yalnız dizinde anahtar sözcük
olarak tutulan alanlarda kurulur; başka alana bakan koşul dizine inmez (``None``) ve arama eski yola döner.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["OPS", "USER_VARS", "ConditionError", "UserAttributes", "any_match", "compile_search", "compile_sql", "describe",
           "evaluate", "fields_of", "merged", "normalize", "values_from_row"]

OPS = {"eq": "eşittir", "ne": "eşit değildir", "in": "şunlardan biridir", "not_in": "şunlardan biri değildir",
       "empty": "boştur", "not_empty": "doludur"}
USER_VARS = {"$user.sys_id": "kişinin kendisi", "$user.groups": "kişinin gruplarından biri",
             "$user.department": "kişinin departmanı", "$user.company": "kişinin şirketi (müşteri)"}
#: Liste nitelikleri: yalnız ``in``/``not_in`` ile. Şirket listedir: müşterinin kanonik kaydı ve takma ad kayıtları
#: (CI'ın şirketi eski adla girilmiş olabilir; ADR-0099)
_LIST_VARS = {"$user.groups", "$user.company"}
MAX_DEPTH = 3
MAX_LEAVES = 10
MAX_LIST = 50
MAX_TEXT = 255


class ConditionError(ValueError):
    """Koşul geçersiz (ileti Türkçe; değer yansıtılmaz)."""


@dataclass(frozen=True)
class UserAttributes:
    """Koşuldaki ``$user.*`` değerleri. Bilinmeyen nitelik ``None`` (veya boş grup listesi)."""

    sys_id: str | None = None
    groups: tuple[str, ...] = field(default=())
    department: str | None = None
    #: Kişinin müşteri şirketi ve takma ad kayıtları; kişinin şirketi müşteri değilse boş (koşul sağlanmaz)
    company: tuple[str, ...] = field(default=())

    def value(self, var: str) -> Any:
        return {"$user.sys_id": self.sys_id, "$user.groups": self.groups, "$user.department": self.department,
                "$user.company": self.company}[var]


def _scalar(v: Any) -> bool:
    return isinstance(v, str | int | float | bool) and not (isinstance(v, str) and len(v) > MAX_TEXT)


def normalize(doc: Any) -> dict[str, Any]:
    """Koşulu doğrular ve sade biçimde döndürür. Geçersizse ``ConditionError``."""
    leaves = [0]

    def walk(node: Any, depth: int) -> dict[str, Any]:
        if not isinstance(node, Mapping):
            raise ConditionError("Koşul bir nesne olmalı.")
        if depth > MAX_DEPTH:
            raise ConditionError(f"Koşul en çok {MAX_DEPTH} düzey iç içe olabilir.")
        keys = set(node)
        if keys in ({"all"}, {"any"}):
            key = next(iter(keys))
            items = node[key]
            if not isinstance(items, list) or not items:
                raise ConditionError("Birleşik koşul en az bir alt koşul içermeli.")
            return {key: [walk(x, depth + 1) for x in items]}
        if not keys <= {"field", "op", "value"} or "field" not in keys or "op" not in keys:
            raise ConditionError("Koşul alan, işlem ve değerden oluşur (veya all/any ile birleşir).")
        name, op = node["field"], node["op"]
        if not isinstance(name, str) or not name.replace("_", "").isalnum() or len(name) > 80:
            raise ConditionError("Alan adı geçersiz.")
        if op not in OPS:
            raise ConditionError("İşlem geçersiz; izinli: " + ", ".join(OPS) + ".")
        leaves[0] += 1
        if leaves[0] > MAX_LEAVES:
            raise ConditionError(f"Koşul en çok {MAX_LEAVES} karşılaştırma içerebilir.")
        if op in ("empty", "not_empty"):
            if "value" in keys:
                raise ConditionError("Boş/dolu denetiminde değer verilmez.")
            return {"field": name, "op": op}
        if "value" not in keys:
            raise ConditionError("Değer gerekli.")
        value = node["value"]
        if isinstance(value, str) and value.startswith("$"):
            if value not in USER_VARS:
                raise ConditionError("Kişi niteliği geçersiz; izinli: " + ", ".join(USER_VARS) + ".")
            if (value in _LIST_VARS) != (op in ("in", "not_in")):
                raise ConditionError("Kişinin grupları ve şirketi yalnızca 'şunlardan biridir/değildir' ile "
                                     "kullanılır; diğer kişi nitelikleri tek değerdir.")
        elif op in ("in", "not_in"):
            if not isinstance(value, list) or not value or len(value) > MAX_LIST or not all(map(_scalar, value)):
                raise ConditionError(f"Liste 1–{MAX_LIST} sabit değer içermeli.")
        elif not _scalar(value):
            raise ConditionError("Değer sabit bir metin, sayı veya mantıksal değer olmalı.")
        return {"field": name, "op": op, "value": value}

    return walk(doc, 1)


def fields_of(cond: Mapping[str, Any]) -> list[str]:
    """Koşulun kullandığı alanlar (sıralı, tekrarsız)."""
    out: list[str] = []
    for key in ("all", "any"):
        for x in cond.get(key) or []:
            out += fields_of(x)
    if "field" in cond:
        out.append(cond["field"])
    return list(dict.fromkeys(out))


def _coerce(value: Any, ftype: str) -> Any:
    if value is None:
        return None
    if ftype == "integer":
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if ftype == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        return True if text in ("true", "1") else False if text in ("false", "0") else None
    if ftype in ("decimal", "float"):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    return str(value)


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def evaluate(cond: Mapping[str, Any], values: Mapping[str, Any], types: Mapping[str, str], user: UserAttributes) -> bool:
    """Tek kaydın değerleriyle karar. ``values``: alan → değer (CI'ın kolonları ve sınıf öznitelikleri); ``types``:
    alan → sözlük türü."""
    if "all" in cond:
        return all(evaluate(x, values, types, user) for x in cond["all"])
    if "any" in cond:
        return any(evaluate(x, values, types, user) for x in cond["any"])
    name, op = cond["field"], cond["op"]
    ftype = types.get(name, "string")
    current = _coerce(values.get(name), ftype)
    if op == "empty":
        return _empty(current)
    if op == "not_empty":
        return not _empty(current)
    raw = cond["value"]
    if isinstance(raw, str) and raw in USER_VARS:
        raw = user.value(raw)
        if raw is None or (isinstance(raw, tuple) and not raw):
            return False  # nitelik bilinmiyor: güvenli varsayılan
    if op in ("eq", "ne"):
        target = _coerce(raw, ftype)
        hit = current is not None and target is not None and current == target
        return hit if op == "eq" else not hit
    targets = {_coerce(x, ftype) for x in raw} - {None}
    hit = current is not None and current in targets
    return hit if op == "in" else not hit


def compile_sql(cond: Mapping[str, Any], resolve: Any, user: UserAttributes) -> tuple[str, list[Any]]:
    """Satır koşulu: parametreli SQL parçası. ``resolve``: ``metadata_field_resolver`` (alan → ``FieldRef``)."""
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        parts = [compile_sql(x, resolve, user) for x in cond[key]]
        joiner = " AND " if key == "all" else " OR "
        return "(" + joiner.join(p[0] for p in parts) + ")", [v for p in parts for v in p[1]]
    ref = resolve(cond["field"])
    expr, ftype = ref.sql, ref.type if ref.type in ("integer", "boolean", "decimal", "float") else "string"
    op = cond["op"]
    text = f"({expr})::text" if ftype != "string" else expr
    if op == "empty":
        return f"({expr} IS NULL OR {text} = '')", []
    if op == "not_empty":
        return f"({expr} IS NOT NULL AND {text} <> '')", []
    raw = cond["value"]
    if isinstance(raw, str) and raw in USER_VARS:
        raw = user.value(raw)
        if raw is None or (isinstance(raw, tuple) and not raw):
            return "false", []
    if op in ("eq", "ne"):
        target = _coerce(raw, ftype)
        if target is None:
            return ("false", []) if op == "eq" else ("true", [])
        hit = f"({expr} IS NOT NULL AND {expr} = %s)"
        return (hit, [target]) if op == "eq" else (f"NOT {hit}", [target])
    targets = sorted({_coerce(x, ftype) for x in raw} - {None}, key=str)
    if not targets:
        return ("false", []) if op == "in" else ("true", [])
    hit = f"({expr} IS NOT NULL AND {expr} = ANY(%s))"
    return (hit, [targets]) if op == "in" else (f"NOT {hit}", [targets])


_NOTHING: dict[str, Any] = {"bool": {"must_not": [{"match_all": {}}]}}
_EVERYTHING: dict[str, Any] = {"match_all": {}}


def compile_search(cond: Mapping[str, Any], field_type: Any, user: UserAttributes) -> dict[str, Any] | None:
    """Satır koşulunun arama dizini (OpenSearch) süzgeci; ``compile_sql`` ile aynı anlam. ``field_type(alan)``: alan
    dizinde anahtar sözcük olarak süzülebiliyorsa sözlük türü, değilse ``None``. Belgede boş değer (``None``, ``""``)
    tutulmaz: "boştur" alanın olmamasıdır. Dizine inemeyen koşulda (alan dizinde yok, ondalık ya da mantıksal tür)
    ``None`` döner."""
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        parts = [compile_search(x, field_type, user) for x in cond[key]]
        if any(p is None for p in parts):
            return None
        return {"bool": {"filter": parts}} if key == "all" else {"bool": {"should": parts, "minimum_should_match": 1}}
    name, op = cond["field"], cond["op"]
    ftype = field_type(name)
    if ftype is None or ftype in ("boolean", "decimal", "float"):
        return None
    ftype = "integer" if ftype == "integer" else "string"
    if op == "empty":
        return {"bool": {"must_not": [{"exists": {"field": name}}]}}
    if op == "not_empty":
        return {"exists": {"field": name}}
    raw = cond["value"]
    if isinstance(raw, str) and raw in USER_VARS:
        raw = user.value(raw)
        if raw is None or (isinstance(raw, tuple) and not raw):
            return _NOTHING  # nitelik bilinmiyor: güvenli varsayılan
    if op in ("eq", "ne"):
        target = _coerce(raw, ftype)
        if target is None:
            return _NOTHING if op == "eq" else _EVERYTHING
        hit: dict[str, Any] = {"term": {name: str(target)}}
        return hit if op == "eq" else {"bool": {"must_not": [hit]}}
    targets = sorted({str(t) for t in (_coerce(x, ftype) for x in raw) if t is not None})
    if not targets:
        return _NOTHING if op == "in" else _EVERYTHING
    hit = {"terms": {name: targets}}
    return hit if op == "in" else {"bool": {"must_not": [hit]}}


def describe(cond: Mapping[str, Any], labels: Mapping[str, str], value_label: Any = None) -> str:
    """Koşulun Türkçe cümlesi. ``labels``: alan → Türkçe ad; ``value_label(alan, değer)``: seçim/başvuru adı."""
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        parts = [describe(x, labels, value_label) for x in cond[key]]
        return (" ve " if key == "all" else " veya ").join(f"({p})" if " ve " in p or " veya " in p else p for p in parts)
    name, op = cond["field"], cond["op"]
    label = labels.get(name, name)
    if op in ("empty", "not_empty"):
        return f"{label} {OPS[op]}"
    raw = cond["value"]
    if isinstance(raw, str) and raw in USER_VARS:
        shown = USER_VARS[raw]
    elif isinstance(raw, list):
        shown = ", ".join(str(value_label(name, x) if value_label else x) for x in raw)
    else:
        shown = str(value_label(name, raw) if value_label else raw)
    return f"{label} {OPS[op]}: {shown}"


def values_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """``to_jsonb(cmdb_ci)`` satırı → alan → değer (kolonlar ve sınıf öznitelikleri tek sözlükte)."""
    attrs = row.get("class_attributes") or {}
    return {**attrs, **{k: v for k, v in row.items() if k != "class_attributes"}}


def merged(values: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """Değişiklikten sonraki hâl: istekteki değerler üstüne yazılır; kaldırılan elle değer (``None``) bugünkü değeri
    korur (uzlaştırma başka bir kaynağın değerini getirebilir; en kötü durum bugünkü değerdir)."""
    return {**values, **{k: v for k, v in changes.items() if v is not None}}


def any_match(conds: Sequence[Mapping[str, Any]], values: Mapping[str, Any], types: Mapping[str, str],
              user: UserAttributes) -> list[int]:
    """Kaydın sağladığı koşulların sırası."""
    return [i for i, c in enumerate(conds) if evaluate(c, values, types, user)]
