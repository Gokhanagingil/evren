"""CMDB taban çizgisi (B1, F1-49, ADR-0104): adlı ve kapsamlı taban, değişim geçmişinden yeniden kurulur.

Taban bir **kapsamın** (sınıf ve alt sınıfları, bir hizmetin aşağı zinciri ya da ServiceNow sorgusu) belli bir andaki
konfigürasyonudur. Az yer kaplar: yalnız an, kapsam, üyeler (sys_id listesi) ve içeriğin SHA-256 özeti saklanır. İçerik
(üyelerin öznitelikleri ve dokundukları ilişkiler) gerektiğinde bugünkü hâlden ``audit.ci_change`` geri sarılarak kurulur
(``evren_core.timeline``); yeniden kurulan içeriğin özeti saklanan özetle aynı değilse geçmiş eksik ya da bozuktur ve bu
açıkça söylenir. Değişim geçmişinin çevrimiçi saklama sınırına yaklaşan tabanın sıkıştırılmış kopyası alınır (görev
çalışanı); kopya da özetle doğrulanır.

İçerik yalnız **konfigürasyon** özniteliklerini kapsar: türetilen zaman damgaları (ilk/son keşif), keşif kaynağı ve
sahiplik onayı alanları her gözlemde ya da gözden geçirmede değiştiği için sapma sayılmaz ve geçmişte izlenmez.

Saf mantıktır: üyeleri bulmak (kapsamın SQL'i) ve okumak API'dedir.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .timeline import Change, RelationKey, RelationRow, attributes_at, relations_at

__all__ = ["EXCLUDED", "MAX_CHANGES", "MAX_MEMBERS", "SCOPE_KINDS", "Content", "Diff", "HistoryTooLarge", "Scope",
           "compress", "content_digest", "current_item", "decompress", "diff", "load_current", "reconstruct", "rewind",
           "scope_text", "validate_scope"]

SCOPE_KINDS = {"class": "Sınıf", "service": "Hizmet", "query": "Sorgu"}
#: Bir tabanın en çok üyesi: daha geniş kapsam daha dar parçalara bölünmelidir (amaçsız tam fotoğraf alınmaz)
MAX_MEMBERS = 10_000
#: İçeriğe girmeyen alanlar: türetilen zaman damgaları, keşif kaynağı ve sahiplik onayı (geçmişte izlenmez ya da her
#: gözden geçirmede değişir; konfigürasyon değildir)
EXCLUDED = frozenset({"first_discovered", "last_discovered", "discovery_source", "attested", "attested_by",
                      "attested_date", "attestation_status"})
_SYSID = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class Scope:
    kind: str          # class | service | query
    value: str         # sınıf adı | hizmetin sys_id'si | encoded query
    cls: str | None = None   # sorguda temel sınıf (boşsa cmdb_ci)

    def as_dict(self) -> dict[str, Any]:
        out = {"kind": self.kind, "value": self.value}
        if self.cls:
            out["class"] = self.cls
        return out


def validate_scope(doc: Mapping[str, Any] | None, *, hierarchy: Any) -> Scope:
    """Kapsam belgesinin doğrulaması; hata Türkçe ``ValueError``. Kök sınıfın tamamı kapsam olamaz (tam fotoğraf)."""
    if not isinstance(doc, Mapping):
        raise ValueError("Kapsam verilmeli: tür (sınıf, hizmet, sorgu) ve değer.")
    kind, value = str(doc.get("kind") or ""), str(doc.get("value") or "").strip()
    if kind not in SCOPE_KINDS:
        raise ValueError(f"Kapsam türü {', '.join(SCOPE_KINDS)} olmalı.")
    if not value:
        raise ValueError("Kapsamın değeri boş olamaz.")
    if kind == "class":
        if value not in hierarchy:
            raise ValueError(f"Sınıf sözlükte yok: {value}")
        if value == "cmdb_ci":
            raise ValueError("Bütün CMDB taban olamaz; bir sınıf, hizmet ya da sorgu seçin.")
        return Scope("class", value)
    if kind == "service":
        if len(value) != 32 or not set(value) <= _SYSID:
            raise ValueError("Hizmet sys_id'si 32 haneli küçük harf onaltılık olmalı.")
        return Scope("service", value)
    if len(value) > 2000:
        raise ValueError("Sorgu en çok 2000 karakter olabilir.")
    cls = str(doc.get("class") or "") or None
    if cls is not None and cls not in hierarchy:
        raise ValueError(f"Sınıf sözlükte yok: {cls}")
    return Scope("query", value, cls)


def scope_text(scope: Scope, *, class_label: Callable[[str], str] = str, service_name: str | None = None) -> str:
    """Kapsamın Türkçe cümlesi."""
    if scope.kind == "class":
        return f"{class_label(scope.value)} sınıfı ve alt sınıfları"
    if scope.kind == "service":
        return f"{service_name or 'hizmet'} hizmeti ve aşağı zinciri"
    base = f"{class_label(scope.cls)} sınıfında " if scope.cls else ""
    return f"{base}sorgu: {scope.value}"


@dataclass
class Content:
    """Tabanın içeriği: üye → öznitelikler (değeri olmayan yer almaz) ve üyelere dokunan ilişkiler."""

    items: dict[str, dict[str, Any]]
    relations: set[RelationKey] = field(default_factory=set)

    def to_doc(self) -> dict[str, Any]:
        return {"items": {k: dict(sorted(v.items())) for k, v in sorted(self.items.items())},
                "relations": sorted([list(r) for r in self.relations])}

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> Content:
        return cls({k: dict(v) for k, v in doc["items"].items()},
                   {(str(t), str(p), str(c)) for t, p, c in doc["relations"]})


def _canonical(content: Content) -> bytes:
    return json.dumps(content.to_doc(), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      default=str).encode("utf-8")


def content_digest(content: Content) -> str:
    """İçeriğin kanonik SHA-256 özeti (anahtar sırası ve boşluktan bağımsız)."""
    return hashlib.sha256(_canonical(content)).hexdigest()


def current_item(values: Mapping[str, Any], allowed: Iterable[str]) -> dict[str, Any]:
    """Bugünkü değerlerden içerik satırı: izin verilen alanlar, ``EXCLUDED`` dışı, değeri olanlar."""
    keep = set(allowed) - EXCLUDED
    return {k: v for k, v in values.items() if k in keep and v is not None}


def rewind(current: Content, changes: Mapping[str, Iterable[Change]], relation_rows: Iterable[RelationRow],
           relation_changes: Iterable[Change], at: datetime, allowed: Callable[[str], Iterable[str]]) -> Content:
    """Bugünkü içerikten ``at`` anındaki içerik: öznitelikler CI başına değişiklikler geri sarılarak, ilişkiler üyelere
    dokunan ilişki olayları geri sarılarak. ``allowed(sınıf)`` o sınıfın sözlük alanları (o andaki sınıfa göre)."""
    items: dict[str, dict[str, Any]] = {}
    for sid, values in current.items.items():
        then = attributes_at(values, [c for c in changes.get(sid, ()) if c.attribute not in EXCLUDED], at)
        cls = str(then.get("sys_class_name") or values.get("sys_class_name") or "")
        keep = set(allowed(cls)) | {"sys_class_name"}
        items[sid] = current_item(then, keep)
    members = set(items)
    rels = relations_at(relation_rows, relation_changes, at)
    return Content(items, {r for r in rels if r[1] in members or r[2] in members})


@dataclass
class Diff:
    """İki içerik arasındaki fark (önce → sonra)."""

    added: list[str]
    removed: list[str]
    changed: dict[str, list[tuple[str, Any, Any]]]
    relations_added: list[RelationKey]
    relations_removed: list[RelationKey]

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.changed or self.relations_added or self.relations_removed)

    @property
    def counts(self) -> dict[str, int]:
        return {"added": len(self.added), "removed": len(self.removed), "changed": len(self.changed),
                "attributes": sum(len(v) for v in self.changed.values()),
                "relations_added": len(self.relations_added), "relations_removed": len(self.relations_removed)}


def diff(before: Content, after: Content) -> Diff:
    """Fark: eklenen ve çıkan üyeler, iki tarafta da olan üyelerde değişen öznitelikler, eklenen ve kalkan ilişkiler."""
    b, a = set(before.items), set(after.items)
    changed: dict[str, list[tuple[str, Any, Any]]] = {}
    for sid in sorted(b & a):
        old, new = before.items[sid], after.items[sid]
        rows = [(k, old.get(k), new.get(k)) for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
        if rows:
            changed[sid] = rows
    return Diff(sorted(a - b), sorted(b - a), changed, sorted(after.relations - before.relations),
                sorted(before.relations - after.relations))


def compress(content: Content) -> bytes:
    """Saklama sınırına yaklaşan tabanın kopyası (gzip; zaman damgası sabit, aynı içerik aynı bayt)."""
    return gzip.compress(_canonical(content), compresslevel=9, mtime=0)


def decompress(data: bytes) -> Content:
    return Content.from_doc(json.loads(gzip.decompress(data).decode("utf-8")))


# --- Veritabanından okuma (API ve görev çalışanı ortak; sorgular sabit metin, değerler parametre) -----------------
#: Bir yeniden kurmada okunacak en çok değişiklik (çok eski taban ya da çok hareketli kapsam açıkça bildirilir)
MAX_CHANGES = 500_000

_CURRENT_SQL = "SELECT sys_id, sys_class_name, to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = ANY(%s::bpchar[])"
_RELATIONS_SQL = """SELECT t.name, r.parent, r.child, r.sys_created_on FROM cmdb.cmdb_rel_ci r
                      JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                     WHERE r.parent = ANY(%(ids)s::bpchar[]) OR r.child = ANY(%(ids)s::bpchar[])"""
_CHANGES_SQL = """SELECT ci_sys_id, changed_at, id, attribute, old_value, new_value, data_source, actor, reason, correlation
                    FROM audit.ci_change WHERE ci_sys_id = ANY(%s::bpchar[]) AND changed_at > %s
                   ORDER BY changed_at DESC, id DESC LIMIT %s"""


class HistoryTooLarge(ValueError):
    """Geri sarılacak değişiklik çok fazla."""


def _allowed(md: Any) -> Callable[[str], Iterable[str]]:
    return lambda cls: md.fields_of(cls).keys() if cls in md.class_map else ()


def _values(md: Any, cls: str, doc: Mapping[str, Any]) -> dict[str, Any]:
    from .metadata import CORE_COLUMNS

    values: dict[str, Any] = {"sys_class_name": cls}
    attrs = doc.get("class_attributes") or {}
    for name in _allowed(md)(cls):
        v = doc.get(name) if name in CORE_COLUMNS else attrs.get(name)
        if v is not None:
            values[name] = v
    return values


def load_current(conn: Any, md: Any, members: Iterable[str]) -> tuple[Content, list[RelationRow]]:
    """Üyelerin bugünkü içeriği ve onlara dokunan bugünkü ilişki satırları (açıldıkları anla)."""
    ids = sorted(set(members))
    items: dict[str, dict[str, Any]] = {}
    for sid, cls, doc in conn.execute(_CURRENT_SQL, (ids,)).fetchall():
        items[str(sid)] = current_item(_values(md, cls, doc), {*_allowed(md)(cls), "sys_class_name"})
    rows = [RelationRow(t, str(p), str(c), created) for t, p, c, created in
            conn.execute(_RELATIONS_SQL, {"ids": ids}).fetchall()]
    return Content(items, {r.key for r in rows}), rows


def reconstruct(conn: Any, md: Any, members: Iterable[str], at: datetime) -> Content:
    """Üyelerin ``at`` anındaki içeriği: bugünkü hâlden değişim geçmişi geri sarılarak (``audit.ci_change``)."""
    ids = sorted(set(members))
    current, rows = load_current(conn, md, ids)
    found = conn.execute(_CHANGES_SQL, (ids, at, MAX_CHANGES + 1)).fetchall()
    if len(found) > MAX_CHANGES:
        raise HistoryTooLarge("Bu taban için geri sarılacak değişiklik çok fazla; kapsamı daraltın.")
    by_ci: dict[str, list[Change]] = {}
    relation_changes: list[Change] = []
    for ci, changed_at, seq, attribute, old, new, source, actor, reason, corr in found:
        c = Change(at=changed_at, seq=seq, attribute=attribute, old=old, new=new, source=source, actor=actor,
                   reason=reason, correlation=corr or {})
        (relation_changes if attribute == "relation" else by_ci.setdefault(str(ci), [])).append(c)
    return rewind(current, by_ci, rows, relation_changes, at, _allowed(md))
