"""Kaynak gözlem katmanı (V2, F1-51, F1-52, ADR-0106).

Üç katman vardır: ham yük arşivi (şifreli, olduğu gibi, ADR-0024) → **kaynak gözlemleri** (bu modül) → golden record.
Gözlem, bir kaynağın bir nesne için gönderdiği her şeyin düzleştirilmiş hâlidir; eşleme dosyasının almadığı sınıf ve
alanlar da dahildir. Amaç yalnız CMDB'ye hizmet etmektir:

* **Kaynak verisi gezgini:** bir kaydın CMDB'deki karşılığı, neden CI olmadığı, kaynağın değeri ile golden record'un
  değeri yan yana. Yalnız Konfigürasyon yöneticisi görür; her erişim denetim izine yazılır.
* **Profil:** her çalışmada, her tür için hangi alanın kaç nesnede geldiği (değer yok, yalnız sayı). Buradan "kaynak
  gönderiyor, Evren almıyor" tablosu ve **alan sapması** (doluluğu birden düşen alan) hesaplanır.

İki ayrı depo ve iki ayrı kural:

* Gözlem **değerleri** Kafka'daki gözlem konusundan OpenSearch'e gider, nesne başına son hâli tutulur ve saklama
  süresi dolunca silinir. Kafka taşır, depo değildir; PostgreSQL'e değer yazılmaz.
* Profil değersizdir; çalışma kaydının yanında PostgreSQL'de tutulur.

Dışlama (kod içinde, politikayla gevşetilemez):

* **Kısıtlı veri** (kural: maruziyet ve zafiyet yalnız ``cmdb.ci_security_posture``'da): uç nokta güvenliği rolündeki
  kaynakların değerleri gözleme hiç girmez.
* **Kişisel veri:** kurum dizini rolündeki kaynakların ve kişi tablolarının değerleri gözleme girmez.
* **Sırlar:** adı sır izlenimi veren alan (parola, belirteç, anahtar…) ve değeri sır biçiminde olan alan (PEM, JWT,
  "Bearer …") düşer. Politika yalnız **ek** desen, tür ve rol ekleyebilir.

Profil bu rollerde de üretilir: alan adı ve sayısı değer taşımaz.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

__all__ = [
    "BASE_EXCLUDED_FIELDS",
    "BASE_EXCLUDED_TYPES",
    "INDEX",
    "TYPE_KEYS",
    "ObservationError",
    "ObservationPolicy",
    "Observer",
    "drift",
    "field_coverage",
    "flatten",
    "index_document",
    "load_observation",
    "mapping_paths",
    "mapping_types",
    "object_key",
    "observation_id",
    "observation_type",
    "refilter",
    "validate_observation",
    "values_allowed",
]

#: OpenSearch'teki gözlem dizini. Kaynak değerleri aranmaz, yalnız saklanır (``fields`` dizinlenmez: kaynağın binlerce
#: alanı eşleme patlaması yaratmasın); serbest arama ``text`` alanında (anahtar ve metin değerleri).
INDEX = "evren-observations"
INDEX_BODY: dict[str, Any] = {
    "settings": {"index": {"number_of_shards": 1, "number_of_replicas": 0}},   # CI dizini gibi; küme büyüyünce artırılır
    "mappings": {"dynamic": "strict", "properties": {
        "id": {"type": "keyword"}, "data_source": {"type": "keyword"}, "type": {"type": "keyword"},
        "key": {"type": "keyword"}, "source_keys": {"type": "keyword"}, "classes": {"type": "keyword"},
        "mapped": {"type": "boolean"}, "run_id": {"type": "keyword"}, "observed_at": {"type": "date"},
        "first_seen": {"type": "date"}, "last_seen": {"type": "date"},
        "fields": {"type": "object", "enabled": False}, "excluded": {"type": "keyword"},
        "text": {"type": "text"}}},
}
MAX_TEXT = 4000

#: Nesne türünü taşıyan alanlar (bağlayıcılar ekler: vCenter ve ağ yönetimi ``_type``, keşif ``_kind``, ServiceNow ve
#: dizin ``_table``). Ürün adı değil, ham nesnenin sözleşmesi; yoksa tür boştur (kaynak tek tür gönderiyordur).
TYPE_KEYS = ("_type", "_kind", "_table")
#: Eşlemesi olmayan nesnenin kaynak içi kimliği için bakılan alanlar (sırayla)
KEY_HINTS = ("_moId", "key", "sys_id", "id", "uuid", "hostid", "nodeid", "machineId")

#: Değeri gözleme hiç girmeyen kaynak rolleri rol adıyla değil rolün yeteneğiyle belirlenir (kural 8): güvenlik duruşu
#: yazan rol (``posture_source``: kısıtlı veri) ve dizin rolü (``directory_source``: kişisel veri). Bkz. ``values_allowed``.
#: Değeri gözleme girmeyen nesne türleri: kişi ve grup üyeliği (kişisel veri; hangi kaynaktan gelirse gelsin)
BASE_EXCLUDED_TYPES = frozenset({"sys_user", "sys_user_grmember"})
#: Adında geçince alanı düşüren parçalar (küçük harf, harf ve rakam dışı karakterler atılarak karşılaştırılır):
#: sırlar, kişisel iletişim bilgisi, kısıtlı güvenlik verisi
BASE_EXCLUDED_FIELDS = (
    "password", "passwd", "passphrase", "secret", "token", "credential", "privatekey", "apikey", "cookie", "sessionid",
    "authorization", "email", "phone", "mobile", "vulnerab", "exposure", "cve", "exploit", "riskscore",
)
_SECRET_VALUE = re.compile(r"-----BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)|^(Bearer|Basic) \S{8,}|"
                           r"^eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")
_NORM = re.compile(r"[^a-z0-9]+")
_INDEX = re.compile(r"\[\d+\]")
_PATTERN_OK = re.compile(r"^[a-z0-9]{3,40}$")

MAX_FIELDS = 300            # nesne başına alan (fazlası profilde sayılır, gözleme yazılmaz)
MAX_VALUE = 256             # metin değeri (fazlası kesilir)
MAX_LIST = 20               # liste başına öğe
MAX_PROFILE_FIELDS = 2000   # tür başına profil alanı


class ObservationError(ValueError):
    pass


def _norm(text: str) -> str:
    return _NORM.sub("", text.lower())


@dataclass(frozen=True)
class ObservationPolicy:
    enabled: bool = True
    retention_days: int = 60
    drift_drop_points: int = 30
    drift_min_objects: int = 20
    extra_fields: tuple[str, ...] = ()
    extra_types: tuple[str, ...] = ()
    extra_roles: tuple[str, ...] = ()

    @property
    def excluded_fields(self) -> tuple[str, ...]:
        return BASE_EXCLUDED_FIELDS + self.extra_fields

    def role_excluded(self, role: str | None) -> bool:
        """Politikayla eklenen rol (temel dışlama rol yeteneğindedir: ``values_allowed``)."""
        return role in self.extra_roles

    def type_excluded(self, type_: str) -> bool:
        return type_ in BASE_EXCLUDED_TYPES or type_ in self.extra_types

    def field_excluded(self, path: str) -> bool:
        """Yolun herhangi bir parçası dışlanan bir desen içeriyorsa (``auth.client_secret``, ``apiKey``)."""
        parts = [_norm(p) for p in _INDEX.sub("", path).replace("[*]", "").split(".")]
        return any(pat in part for part in parts for pat in self.excluded_fields)

    def as_json(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "retention_days": self.retention_days,
                "drift": {"drop_points": self.drift_drop_points, "min_objects": self.drift_min_objects},
                "base": {"fields": list(BASE_EXCLUDED_FIELDS), "types": sorted(BASE_EXCLUDED_TYPES),
                         "roles": ["Güvenlik duruşu yazan rol (kısıtlı veri)", "Kurum dizini rolü (kişisel veri)"]},
                "extra": {"fields": list(self.extra_fields), "types": list(self.extra_types),
                          "roles": list(self.extra_roles)}}


def validate_observation(doc: Mapping[str, Any] | None, *, roles: Iterable[str] = ()) -> list[str]:
    """``metadata/observation.yaml`` doğrulaması (yükleyici, panel ve değişiklik seti aynı kuralı kullanır)."""
    doc = doc or {}
    errors: list[str] = []
    unknown = set(doc) - {"version", "enabled", "retention_days", "drift", "extra_exclude"}
    if unknown:
        errors.append(f"observation: bilinmeyen anahtarlar {sorted(unknown)}")
    if "enabled" in doc and not isinstance(doc["enabled"], bool):
        errors.append("observation.enabled: evet/hayır olmalı")
    rd = doc.get("retention_days", 60)
    if not isinstance(rd, int) or isinstance(rd, bool) or not 7 <= rd <= 365:
        errors.append("observation.retention_days: 7–365 gün olmalı")
    drift_doc = doc.get("drift") or {}
    if not isinstance(drift_doc, Mapping) or set(drift_doc) - {"drop_points", "min_objects"}:
        errors.append("observation.drift: yalnız drop_points ve min_objects")
    else:
        dp, mo = drift_doc.get("drop_points", 30), drift_doc.get("min_objects", 20)
        if not isinstance(dp, int) or isinstance(dp, bool) or not 5 <= dp <= 100:
            errors.append("observation.drift.drop_points: 5–100 yüzde puanı olmalı")
        if not isinstance(mo, int) or isinstance(mo, bool) or not 1 <= mo <= 100_000:
            errors.append("observation.drift.min_objects: 1–100000 olmalı")
    extra = doc.get("extra_exclude") or []
    if not isinstance(extra, list):
        errors.append("observation.extra_exclude: liste olmalı")
        extra = []
    known_roles = set(roles)
    for i, row in enumerate(extra):
        where = f"observation.extra_exclude[{i}]"
        if not isinstance(row, Mapping) or set(row) - {"kind", "value", "reason"}:
            errors.append(f"{where}: kind, value ve reason olmalı")
            continue
        kind, value = row.get("kind"), row.get("value")
        if kind not in ("field", "type", "role"):
            errors.append(f"{where}.kind: field, type ya da role olmalı")
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{where}.value: boş olamaz")
        elif kind == "field" and not _PATTERN_OK.match(_norm(value)):
            errors.append(f"{where}.value: alan deseni 3–40 harf ya da rakam olmalı")
        elif kind == "role" and known_roles and value not in known_roles:
            errors.append(f"{where}.value: bilinmeyen kaynak rolü {value!r}")
        if not isinstance(row.get("reason"), str) or len(row["reason"].strip()) < 5:
            errors.append(f"{where}.reason: en az 5 karakter gerekçe")
    return errors


def load_observation(doc: Mapping[str, Any] | None) -> ObservationPolicy:
    doc = doc or {}
    errors = validate_observation(doc)
    if errors:
        raise ObservationError("; ".join(errors))
    extra = doc.get("extra_exclude") or []
    pick = lambda kind: tuple(r["value"].strip() if kind != "field" else _norm(r["value"])  # noqa: E731
                              for r in extra if r["kind"] == kind)
    drift_doc = doc.get("drift") or {}
    return ObservationPolicy(enabled=bool(doc.get("enabled", True)), retention_days=int(doc.get("retention_days", 60)),
                             drift_drop_points=int(drift_doc.get("drop_points", 30)),
                             drift_min_objects=int(drift_doc.get("min_objects", 20)),
                             extra_fields=pick("field"), extra_types=pick("type"), extra_roles=pick("role"))


def values_allowed(policy: ObservationPolicy, registry: Any, data_source: str) -> bool:
    """Bu kaynağın değerleri gözleme yazılabilir mi: politika açık, rolü güvenlik duruşu ya da dizin rolü değil ve
    politika rolü ayrıca dışlamamış. Tanımsız kaynak yazılmaz (güvenli varsayılan)."""
    if not policy.enabled or data_source not in registry.sources:
        return False
    role = registry.roles[registry.source(data_source).role]
    if role.posture_source or role.directory_source:
        return False
    return not policy.role_excluded(registry.source(data_source).role)


def observation_type(raw: Mapping[str, Any]) -> str:
    for k in TYPE_KEYS:
        v = raw.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:80]
    return ""


def _scalar(v: Any) -> Any:
    if isinstance(v, bool | int | float) or v is None:
        return v
    text = v if isinstance(v, str) else str(v)
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"


def flatten(raw: Mapping[str, Any], policy: ObservationPolicy) -> tuple[dict[str, Any], list[str], list[str]]:
    """Ham nesne → ``{yol: değer}``. Liste dizinleri ``[*]`` olur (eşleme dosyasının yol diliyle aynı); bir yolun
    birden çok değeri listede toplanır (en çok ``MAX_LIST``). Döner: (alanlar, profil yolları, dışlanan yollar).
    Profil yolları dışlananları da içerir (değer değil yalnız ad); gözleme yalnız ``alanlar`` yazılır."""
    values: dict[str, list[Any]] = {}

    def walk(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                if k in TYPE_KEYS and not path:
                    continue
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(node, list):
            if not node:
                values.setdefault(f"{path}[*]", [])
            for item in node[:200]:
                walk(item, f"{path}[*]")
        else:
            values.setdefault(path, []).append(node)

    walk(raw, "")
    fields: dict[str, Any] = {}
    excluded: list[str] = []
    for path in sorted(values):
        if policy.field_excluded(path):
            excluded.append(path)
            continue
        vals = [v for v in values[path] if v not in (None, "")]
        if any(isinstance(v, str) and _SECRET_VALUE.search(v.strip()) for v in vals):
            excluded.append(path)
            continue
        if not vals or len(fields) >= MAX_FIELDS:
            continue
        vals = [_scalar(v) for v in vals[:MAX_LIST]]
        fields[path] = vals if "[*]" in path or len(vals) > 1 else vals[0]
    return fields, sorted(values), excluded


def object_key(raw: Mapping[str, Any], source_keys: Sequence[str] = ()) -> str:
    """Nesnenin kaynak içi kimliği: eşlemenin ürettiği ilk kaynak anahtarı; yoksa bilinen kimlik alanı; o da yoksa
    içeriğin özeti (içerik değişirse yeni gözlem olur; saklama süresinde eskisi silinir)."""
    if source_keys:
        return str(source_keys[0])
    for k in KEY_HINTS:
        v = raw.get(k)
        if isinstance(v, str | int) and str(v).strip():
            return str(v).strip()
    canon = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str)
    return "icerik:" + hashlib.sha256(canon.encode()).hexdigest()[:24]


def observation_id(data_source: str, type_: str, key: str) -> str:
    return hashlib.sha256(f"{data_source}\x1f{type_}\x1f{key}".encode()).hexdigest()[:32]


@dataclass
class _TypeProfile:
    objects: int = 0
    mapped: int = 0
    fields: dict[str, int] = field(default_factory=dict)
    excluded: set[str] = field(default_factory=set)
    classes: dict[str, int] = field(default_factory=dict)


class Observer:
    """Bir bağlayıcı çalışmasının gözlemcisi. Çalıştırıcı her ham nesne için ``observe`` çağırır; dönen belge (ya da
    değer dışlanan rolde ``None``) gözlem konusuna gider. Çalışma sonunda ``profile()`` çalışma kaydına yazılır."""

    def __init__(self, policy: ObservationPolicy, data_source: str, run_id: Any, *, values: bool) -> None:
        """``values``: ``values_allowed`` sonucu (çağıran kaynak kaydından hesaplar)."""
        self.policy, self.data_source, self.run_id = policy, data_source, str(run_id)
        self.values_allowed = bool(values) and policy.enabled
        self._types: dict[str, _TypeProfile] = {}

    def observe(self, raw: Mapping[str, Any], records: Sequence[Any], observed_at: datetime) -> dict[str, Any] | None:
        type_ = observation_type(raw)
        fields, paths, excluded = flatten(raw, self.policy)
        prof = self._types.setdefault(type_, _TypeProfile())
        prof.objects += 1
        prof.mapped += 1 if records else 0
        for p in paths:
            if p in prof.fields or len(prof.fields) < MAX_PROFILE_FIELDS:
                prof.fields[p] = prof.fields.get(p, 0) + 1
        prof.excluded.update(excluded)
        for r in records:
            prof.classes[r.class_hint] = prof.classes.get(r.class_hint, 0) + 1
        if not self.values_allowed or self.policy.type_excluded(type_):
            return None
        keys = [r.source_key for r in records]
        key = object_key(raw, keys)
        return {
            "id": observation_id(self.data_source, type_, key), "data_source": self.data_source, "type": type_,
            "key": key, "source_keys": keys, "classes": sorted({r.class_hint for r in records}),
            "mapped": bool(records), "run_id": self.run_id, "observed_at": observed_at.isoformat(),
            "fields": fields, "excluded": excluded,
        }

    def profile(self) -> dict[str, Any]:
        types = {}
        for t, p in sorted(self._types.items()):
            types[t] = {"objects": p.objects, "mapped": p.mapped, "fields": dict(sorted(p.fields.items())),
                        "excluded": sorted(p.excluded), "classes": dict(sorted(p.classes.items()))}
        return {"version": 1, "values": self.values_allowed, "types": types}


# --- Eşleme dosyasıyla karşılaştırma ----------------------------------------------------------------------------------

def _norm_path(path: str) -> str:
    return _INDEX.sub("[*]", path)


def mapping_types(mapping: Any) -> list[re.Pattern[str]] | None:
    """Eşlemenin uygulandığı nesne türleri: ``require`` ya da ``include_when`` koşulu tür alanına bakıyorsa o desenler;
    bakmıyorsa ``None`` (her tür)."""
    pats = [p for path, p in [*mapping.require, *mapping.include_when] if path in TYPE_KEYS]
    return pats or None


def mapping_paths(mappings: Iterable[Any], type_: str) -> dict[str, list[str]]:
    """Bu türe uygulanan eşlemelerin okuduğu yollar → Evren'deki karşılıkları (öznitelik adı ya da rolü)."""
    out: dict[str, list[str]] = {}

    def add(path: str | None, label: str) -> None:
        if path:
            out.setdefault(_norm_path(path), [])
            if label not in out[_norm_path(path)]:
                out[_norm_path(path)].append(label)

    def spec(s: Any, label: str) -> None:
        if s is None:
            return
        add(s.source, label)
        for p in (*s.fallback, *s.join):
            add(p, label)

    for m in mappings:
        pats = mapping_types(m)
        if pats is not None and not any(p.search(type_) for p in pats):
            continue
        spec(m.source_key, "kaynak anahtarı")
        for name, s in m.attributes.items():
            spec(s, name)
        for name, s in m.lookup.items():
            spec(s, f"kimlik: {name}")
        for name, s in m.external_ids.items():
            spec(s, f"harici kimlik: {name}")
        for name, s in m.context.items():
            spec(s, f"bağlam: {name}")
        for name, s in m.posture.items():
            spec(s, f"güvenlik duruşu: {name}")
        spec(m.parent, "ana kayıt")
        spec(m.relations_from, "ilişkiler")
        for rel in m.relations:
            target = rel.get("target")
            add(target if isinstance(target, str) else (target or {}).get("from"), f"ilişki: {rel.get('type', '')}")
        for path, _p in (*m.require, *m.include_when):
            add(path, "koşul")
        for rule in m.class_rules:
            add(rule.path, "sınıf kuralı")
    return out


def field_coverage(entry: Mapping[str, Any], used: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    """Profilin bir türü için alan tablosu: kaç nesnede geldiği, oranı ve Evren'in alıp almadığı. Bir yolun atası
    eşlemede kullanılıyorsa (ör. ilişki listesi bütünüyle) alt yolları da alınmış sayılır."""
    objects = max(int(entry.get("objects") or 0), 1)
    excluded = set(entry.get("excluded") or [])
    rows = []
    for path, count in (entry.get("fields") or {}).items():
        norm = _norm_path(path)
        targets = used.get(norm)
        if targets is None:
            for anc, labels in used.items():
                if norm.startswith(anc + ".") or norm.startswith(anc + "[*]"):
                    targets = labels
                    break
        status = "excluded" if path in excluded else "used" if targets else "unused"
        rows.append({"path": path, "count": int(count), "pct": round(100 * int(count) / objects, 1), "status": status,
                     "targets": targets or []})
    order = {"unused": 0, "used": 1, "excluded": 2}
    rows.sort(key=lambda r: (order[r["status"]], -r["count"], r["path"]))
    return rows


def drift(before: Mapping[str, Any], after: Mapping[str, Any], policy: ObservationPolicy) -> list[dict[str, Any]]:
    """İki tam çalışmanın profili arasında doluluğu ``drift_drop_points`` yüzde puanından çok düşen alanlar (alan sapması,
    F1-52). Az nesneli tür (``drift_min_objects``'ten az) değerlendirilmez: birkaç nesnede oran gürültüdür."""
    out = []
    for t, cur in (after.get("types") or {}).items():
        prev = (before.get("types") or {}).get(t)
        if not prev:
            continue
        n0, n1 = int(prev.get("objects") or 0), int(cur.get("objects") or 0)
        if min(n0, n1) < policy.drift_min_objects:
            continue
        for path, c0 in (prev.get("fields") or {}).items():
            p0 = 100 * int(c0) / n0
            p1 = 100 * int((cur.get("fields") or {}).get(path, 0)) / n1
            if p0 - p1 >= policy.drift_drop_points:
                out.append({"type": t, "path": path, "before_pct": round(p0, 1), "after_pct": round(p1, 1),
                            "before_objects": n0, "after_objects": n1})
    out.sort(key=lambda d: (d["after_pct"] - d["before_pct"], d["type"], d["path"]))
    return out


# --- Dizinleyici -----------------------------------------------------------------------------------------------------

def refilter(doc: Mapping[str, Any], policy: ObservationPolicy, allowed: bool) -> dict[str, Any] | None:
    """Dizinleyicide yürürlükteki politikayla yeniden süzme (bağlayıcı dağıtılmış politikayla süzmüştür; panelden yeni
    eklenen dışlama hemen geçerli olsun). Değer yazılmayacaksa ``None``."""
    if not allowed or policy.type_excluded(str(doc.get("type", ""))):
        return None
    fields, excluded = {}, list(doc.get("excluded") or [])
    for path, value in (doc.get("fields") or {}).items():
        if policy.field_excluded(path):
            excluded.append(path)
        else:
            fields[path] = value
    return {**doc, "fields": fields, "excluded": sorted(set(excluded))}


def index_document(doc: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Dizine yazılan belge: gözlem + son görülme + serbest arama metni (anahtar ve metin değerleri)."""
    words = [str(doc.get("key", "")), *(str(k) for k in doc.get("source_keys") or [])]
    for v in (doc.get("fields") or {}).values():
        for x in v if isinstance(v, list) else [v]:
            if isinstance(x, str):
                words.append(x)
    text = " ".join(w for w in words if w)[:MAX_TEXT]
    return {**doc, "last_seen": now.isoformat(), "text": text}

