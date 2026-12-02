"""Normalleştirme (C1.4, F1-35, ADR-0085): işletim sistemi kataloğu ve üretici adları.

ServiceNow işletim sistemini bilgisayar kaydında serbest metin olarak tutar (``cmdb_ci_computer.os``,
``os_version``); kaynaklar aynı sürümü farklı yazar ("Microsoft Windows Server 2019 Datacenter", "WindowsServer2019",
"Red Hat Enterprise Linux" + "8.6"). Evren kaynağın yazdığını değiştirmez (golden record'daki alan ServiceNow ile aynı
kalır); üstüne bir katalog koyar: yayıncı, aile, sürüm, tür ve destek bitişi (yaşam sonu kataloğundaki ürünle bağ).
CI ile katalog satırı arasındaki bağ okuma anında kurulur: katalog değişince hemen bütün CI'lara yansır, golden
record'a yazılmaz. Python eşlemesi (CI ayrıntısı, sayım) ile SQL eşlemesi (CI listesinde ayrıntıya iniş) aynı anlamdadır.

Eşleme üç kademelidir (her kademede katalog sırası; ilk eşleşen kazanır):

1. **Adda sürüm:** satırın sürümü olan ve sürüm öneki istemeyen koşulları ("windows server 2019"). Ad, sürüm alanıyla
   çelişse de kazanır; çelişki ayrıca işaretlenir.
2. **Sürüm alanı:** adda sürüm yoksa sürüm öneki olan koşullar ("red hat enterprise linux" + ``os_version`` 8.x).
3. **Yalnız aile:** sürümü olmayan satırlar ("Red Hat Enterprise Linux, sürüm belirsiz").

Sürüm türü (edition) aileye göre tanımlanır ("Windows Server" → Datacenter, Standard, Essentials) ve adda geçen ilk
türdür; lisans ve maliyet için ayrı sayılır.

Üretici adları: keşif kaynakları üreticiyi metin olarak gönderir ("HPE", "VMware, Inc.", "Dell Inc."); ServiceNow'da
``manufacturer`` şirket tablosuna (``core_company``) başvurudur. Uzlaştırıcı metni şirket kaydına çözer: önce takma ad
kataloğu ("HPE" → "Hewlett Packard Enterprise"), sonra şirket adlarının karşılaştırma anahtarı (küçük harf, yalnız
harf ve rakam, sondaki şirket türü eki atılır: "Dell Inc." = "Dell"). Üretici işaretli şirket önce gelir; birden çok
kayda uyan ad çözülmez (yanlış bağ kurmaktansa boş bırakılır).

Katalog kurum politikasıdır (``metadata/normalization.yaml``): panelden değişiklik setiyle düzenlenir, yayınlanınca
hemen geçerlidir (ADR-0067).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .lifecycle import Match, norm
from .normalize import ascii_fold

__all__ = [
    "OS_CLASS",
    "OS_TYPES",
    "Normalization",
    "OsEntry",
    "company_key",
    "load_normalization",
    "os_classify_sql",
    "resolve_company",
    "summarize_os",
    "validate_normalization",
]

#: İşletim sistemi alanlarının sınıfı (ServiceNow: ``cmdb_ci_computer``; sunucular ve iş istasyonları altındadır)
OS_CLASS = "cmdb_ci_computer"
OS_FIELD = "os"
OS_VERSION_FIELD = "os_version"
OS_TYPES = {"server": "Sunucu", "client": "İstemci", "hypervisor": "Sanallaştırma"}
MAX_OS = 300
MAX_ALIASES = 1000
MAX_EDITIONS = 12
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
_PREFIX = re.compile(r"^[0-9A-Za-z]+(\.[0-9A-Za-z]+)*$")
#: Şirket adının sonundaki tür ekleri (karşılaştırmada atılır): "Dell Inc." = "Dell", "Lenovo Ltd." = "Lenovo"
_LEGAL = frozenset({"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc", "gmbh",
                    "ag", "sa", "plc", "bv", "nv", "srl", "spa", "kk", "sti", "as"})
_WORD = re.compile(r"[a-z0-9]+")


def company_key(text: Any) -> str:
    """Şirket adının karşılaştırma anahtarı: ASCII küçük harf, yalnız harf ve rakam, sondaki tür ekleri atılır
    ("VMware, Inc." → "vmware", "Türk Telekom A.Ş." → "turktelekom")."""
    words = _WORD.findall(ascii_fold(str(text or "")))
    while len(words) > 1:
        if words[-1] in _LEGAL:
            words.pop()
        elif words[-2:] == ["a", "s"]:  # "A.Ş." → a, s
            del words[-2:]
        else:
            break
    return "".join(words)


@dataclass(frozen=True)
class OsEntry:
    id: str
    label: str
    publisher: str
    family: str
    version: str | None
    type: str
    matches: tuple[Match, ...]
    lifecycle: str | None = None

    @property
    def classes(self) -> tuple[str, ...]:
        return (OS_CLASS,)

    def tier_of(self, m: Match) -> int:
        if self.version is None:
            return 3
        return 2 if m.version_prefix else 1

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "publisher": self.publisher, "family": self.family,
                "version": self.version, "type": self.type, "type_tr": OS_TYPES[self.type],
                "lifecycle": self.lifecycle}


@dataclass(frozen=True)
class Normalization:
    operating_systems: tuple[OsEntry, ...] = ()
    editions: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: takma adın anahtarı → şirketin adı
    manufacturers: Mapping[str, str] = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return bool(self.operating_systems)

    def entry(self, entry_id: str | None) -> OsEntry | None:
        return next((e for e in self.operating_systems if e.id == entry_id), None)

    def _first(self, os_name: Any, version: Any, tiers: Iterable[int]) -> OsEntry | None:
        for tier in tiers:
            for e in self.operating_systems:
                if any(e.tier_of(m) == tier and m.accepts(os_name, version) for m in e.matches):
                    return e
        return None

    def classify_os(self, os_name: Any, version: Any = None) -> OsEntry | None:
        """Katalog satırı (üç kademe); eşleşmezse ``None``."""
        if not str(os_name or "").strip() and not str(version or "").strip():
            return None
        return self._first(os_name, version, (1, 2, 3))

    def version_conflict(self, os_name: Any, version: Any) -> OsEntry | None:
        """Ad bir sürümü, sürüm alanı başka bir sürümü gösteriyorsa sürüm alanının gösterdiği satır."""
        by_name = self._first(os_name, version, (1,))
        by_version = self._first(os_name, version, (2,))
        return by_version if by_name and by_version and by_name.id != by_version.id else None

    def edition_of(self, entry: OsEntry | None, os_name: Any) -> str | None:
        """Sürüm türü: ailenin türlerinden adda ilk geçen (ör. Datacenter)."""
        if entry is None:
            return None
        text = norm(os_name)
        return next((ed for ed in self.editions.get(entry.family, ()) if norm(ed) in text), None)

    def manufacturer_name(self, text: Any) -> str:
        """Takma adın karşılığı (yoksa metnin kendisi)."""
        return self.manufacturers.get(company_key(text), str(text or "").strip())


def load_normalization(doc: Mapping[str, Any] | None) -> Normalization:
    if not doc:
        return Normalization()
    entries = []
    for row in doc.get("operating_systems") or []:
        matches = tuple(Match(field=OS_FIELD, contains=norm(m.get("contains")),
                              version_field=OS_VERSION_FIELD if m.get("version_prefix") else None,
                              version_prefix=str(m["version_prefix"]) if m.get("version_prefix") else None)
                        for m in row.get("match") or [])
        version = row.get("version")
        entries.append(OsEntry(id=row["id"], label=str(row["label"]), publisher=str(row.get("publisher") or ""),
                               family=str(row["family"]), version=str(version) if version not in (None, "") else None,
                               type=row.get("type") or "server", matches=matches, lifecycle=row.get("lifecycle") or None))
    editions = {str(k): tuple(str(x) for x in v or []) for k, v in (doc.get("editions") or {}).items()}
    aliases = {company_key(r["alias"]): str(r["name"]).strip() for r in doc.get("manufacturers") or []}
    return Normalization(operating_systems=tuple(entries), editions=editions, manufacturers=aliases)


def validate_normalization(doc: Mapping[str, Any] | None, *, lifecycle_ids: Iterable[str] | None = None) -> list[str]:
    """``metadata/normalization.yaml`` doğrulaması (Türkçe iletiler). Dosya isteğe bağlıdır."""
    where = "normalization.yaml"
    if not doc:
        return []
    errs: list[str] = []
    unknown = set(doc) - {"version", "operating_systems", "editions", "manufacturers"}
    if unknown:
        errs.append(f"{where}: bilinmeyen anahtar: {', '.join(sorted(unknown))}")
    life = set(lifecycle_ids) if lifecycle_ids is not None else None
    rows = doc.get("operating_systems") or []
    if not isinstance(rows, list):
        return [*errs, f"{where}: operating_systems bir liste olmalı"]
    if len(rows) > MAX_OS:
        errs.append(f"{where}: en çok {MAX_OS} işletim sistemi tanımlanabilir")
    seen: set[str] = set()
    families: set[str] = set()
    names: list[tuple[str, int]] = []   # 1. kademe koşulları (gölgeleme denetimi)
    for i, row in enumerate(rows):
        at = f"{where}: operating_systems[{i}]"
        if not isinstance(row, Mapping):
            errs.append(f"{at}: nesne olmalı")
            continue
        oid = row.get("id")
        at += f" ({oid})" if oid else ""
        bad = set(row) - {"id", "label", "publisher", "family", "version", "type", "match", "lifecycle"}
        if bad:
            errs.append(f"{at}: bilinmeyen anahtar: {', '.join(sorted(bad))}")
        if not isinstance(oid, str) or not _ID.match(oid):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tire olmalı (2–60)")
        elif oid in seen:
            errs.append(f"{at}: kimlik iki kez kullanılmış")
        else:
            seen.add(oid)
        for key, lo, hi in (("label", 2, 80), ("family", 2, 60), ("publisher", 2, 80)):
            v = row.get(key)
            if not isinstance(v, str) or not lo <= len(v.strip()) <= hi:
                errs.append(f"{at}: {key} {lo}–{hi} karakter olmalı")
        if isinstance(row.get("family"), str):
            families.add(row["family"])
        version = row.get("version")
        if version is not None and (not isinstance(version, str | int | float) or not 1 <= len(str(version)) <= 30):
            errs.append(f"{at}: sürüm 1–30 karakter olmalı (aile satırında boş)")
        if row.get("type", "server") not in OS_TYPES:
            errs.append(f"{at}: tür {', '.join(OS_TYPES)} olmalı")
        lc = row.get("lifecycle")
        if lc is not None and (not isinstance(lc, str) or (life is not None and lc not in life)):
            errs.append(f"{at}: yaşam sonu kataloğunda böyle bir ürün yok: {lc}")
        matches = row.get("match")
        if not isinstance(matches, list) or not 1 <= len(matches) <= 5:
            errs.append(f"{at}: match 1–5 koşuldan oluşan liste olmalı")
            continue
        for j, m in enumerate(matches):
            mat = f"{at}: match[{j}]"
            if not isinstance(m, Mapping) or set(m) - {"contains", "version_prefix"}:
                errs.append(f"{mat}: yalnız contains ve version_prefix")
                continue
            contains, prefix = m.get("contains"), m.get("version_prefix")
            if not isinstance(contains, str) or not 2 <= len(norm(contains)) <= 80:
                errs.append(f"{mat}: aranan metin 2–80 harf veya rakam içermeli")
                continue
            if prefix is not None and (not isinstance(prefix, str) or len(prefix) > 20 or not _PREFIX.match(prefix)):
                errs.append(f"{mat}: sürüm öneki rakam ve harflerden, noktayla ayrılmış olmalı (ör. 8 ya da 22.04)")
            if prefix and version is None:
                errs.append(f"{mat}: aile satırında (sürümsüz) sürüm öneki kullanılmaz")
            if version is not None and not prefix:
                names.append((norm(contains), i))
    # Gölgelenen satır: genel ad koşulu sonraki daha özel adı hiç eşletmez ("2012" satırı "2012 R2"den önce)
    for a in range(len(names)):
        for b in range(a + 1, len(names)):
            (ca, ia), (cb, ib) = names[a], names[b]
            if ia != ib and ca in cb and ca != cb:
                errs.append(f"{where}: operating_systems[{ia}] operating_systems[{ib}] satırını gölgeliyor; daha özel "
                            "satırı öne alın")
    eds = doc.get("editions") or {}
    if not isinstance(eds, Mapping):
        errs.append(f"{where}: editions aile → tür listesi olmalı")
    else:
        for fam, lst in eds.items():
            if fam not in families:
                errs.append(f"{where}: editions: katalogda böyle bir aile yok: {fam}")
            if not isinstance(lst, list) or not 1 <= len(lst) <= MAX_EDITIONS or not all(
                    isinstance(x, str) and 2 <= len(norm(x)) <= 30 for x in lst):
                errs.append(f"{where}: editions[{fam}] 1–{MAX_EDITIONS} tür adından oluşmalı")
    mans = doc.get("manufacturers") or []
    if not isinstance(mans, list):
        return [*errs, f"{where}: manufacturers bir liste olmalı"]
    if len(mans) > MAX_ALIASES:
        errs.append(f"{where}: en çok {MAX_ALIASES} üretici takma adı tanımlanabilir")
    keys: set[str] = set()
    for i, r in enumerate(mans):
        at = f"{where}: manufacturers[{i}]"
        if not isinstance(r, Mapping) or set(r) - {"alias", "name"}:
            errs.append(f"{at}: yalnız alias (kaynağın yazdığı) ve name (şirket kaydının adı)")
            continue
        alias, name = r.get("alias"), r.get("name")
        if not isinstance(alias, str) or not 1 <= len(alias.strip()) <= 100 or not company_key(alias):
            errs.append(f"{at}: takma ad 1–100 karakter olmalı ve harf ya da rakam içermeli")
            continue
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 100 or not company_key(name):
            errs.append(f"{at}: şirket adı 2–100 karakter olmalı")
            continue
        k = company_key(alias)
        if k in keys:
            errs.append(f"{at}: \"{alias}\" takma adı iki kez tanımlanmış")
        keys.add(k)
        if k == company_key(name):
            errs.append(f"{at}: takma ad şirketin adıyla aynı; gerek yok (ad zaten eşleşir)")
    return errs


# ------------------------------------------------------------------ SQL (CI listesinde ayrıntıya iniş)
def os_classify_sql(md: Any, pol: Normalization, alias: str = "c", tiers: Iterable[int] = (1, 2, 3)) -> tuple[str, list[Any]]:
    """CI'ın katalog satırı (``classify_os`` ile aynı anlam; yoksa NULL): ``CASE WHEN … THEN <kimlik> … END``.
    Alanlar sözlükten çözülür; değerler parametre."""
    from .metadata import metadata_field_resolver

    tiers = tuple(tiers)
    if not pol.operating_systems:
        return "NULL::text", []
    resolve = metadata_field_resolver(md, OS_CLASS, alias)
    os_sql, v_sql = resolve(OS_FIELD).sql, resolve(OS_VERSION_FIELD).sql
    text = f"regexp_replace(lower(coalesce({os_sql}, '')), '[^a-z0-9]', '', 'g')"
    classes = sorted(md.hierarchy.descendants(OS_CLASS) | {OS_CLASS})
    whens, params = [], []
    for tier in tiers:
        for e in pol.operating_systems:
            for m in e.matches:
                if e.tier_of(m) != tier:
                    continue
                cond = [f"{text} LIKE %s"]
                params.append("%" + m.contains + "%")
                if m.version_prefix:
                    cond.append(f"(btrim({v_sql}) = %s OR btrim({v_sql}) LIKE %s)")
                    params += [m.version_prefix, m.version_prefix + ".%"]  # önek yalnız harf, rakam ve nokta
                whens.append(f"WHEN {' AND '.join(cond)} THEN %s::text")
                params.append(e.id)
    if not whens:
        return "NULL::text", []
    return (f"(CASE WHEN NOT ({alias}.sys_class_name = ANY(%s)) THEN NULL::text {' '.join(whens)} END)",
            [classes, *params])


# ------------------------------------------------------------------ üretici adı → şirket kaydı
def resolve_company(text: Any, pol: Normalization, companies: Mapping[str, list[tuple[str, bool]]]
                    ) -> tuple[str | None, str]:
    """Üretici metnini şirket kaydına çözer. ``companies``: anahtar → [(sys_id, üretici mi)]. Döner: (sys_id, neden);
    çözülemezse sys_id ``None`` ve Türkçe neden."""
    key = company_key(pol.manufacturer_name(text))
    found = companies.get(key) or []
    makers = [s for s, is_maker in found if is_maker]
    pick = makers if makers else [s for s, _ in found]
    if len(pick) == 1:
        return pick[0], ""
    if not pick:
        return None, "Üretici adı şirket kaydına çözülemedi; Politikalar → Normalleştirme'de takma ad ekleyin"
    return None, "Üretici adı birden çok şirket kaydına uyuyor; takma adla hangisi olduğunu belirtin"


# ------------------------------------------------------------------ özet (İşletim sistemleri sekmesi; API ve demo ortak)
SUPPORT_ORDER = {"ended": 0, "ending": 1, "extended": 2, "supported": 3, "unknown": 4}


def summarize_os(rows: Iterable[tuple[Any, Any, int]], pol: Normalization,
                 support_of: Callable[[OsEntry], dict[str, Any]], *, max_values: int = 30) -> dict[str, Any]:
    """``(os, os_version, sayı)`` satırlarından sekme özeti: aile → sürüm (makine sayısı, sürüm türü, destek, yazım
    sayısı), eşlenmeyen yazımlar, girilmemiş, yalnız aile, çelişen. ``support_of(satır)``: ``{"state", ...}``."""
    per: Counter[str] = Counter()
    editions: dict[str, Counter[str]] = defaultdict(Counter)
    spellings: dict[str, set[str]] = defaultdict(set)
    unmatched: list[dict[str, Any]] = []
    total = empty = conflicts = 0
    for raw, ver, n in rows:
        total += n
        if not str(raw or "").strip() and not str(ver or "").strip():
            empty += n
            continue
        e = pol.classify_os(raw, ver)
        if e is None:
            unmatched.append({"os": raw, "os_version": ver, "count": n})
            continue
        per[e.id] += n
        spellings[e.id].add(str(raw or ""))
        ed = pol.edition_of(e, raw)
        if ed:
            editions[e.id][ed] += n
        if pol.version_conflict(raw, ver):
            conflicts += n
    support = dict.fromkeys(SUPPORT_ORDER, 0)
    families: dict[str, dict[str, Any]] = {}
    for e in pol.operating_systems:
        n = per.get(e.id, 0)
        sup = support_of(e)
        if n:
            support[sup["state"]] += n
        fam = families.setdefault(e.family, {"family": e.family, "publisher": e.publisher, "type": e.type,
                                             "type_tr": OS_TYPES[e.type], "count": 0, "entries": []})
        fam["count"] += n
        fam["entries"].append({**e.to_json(), "count": n, "support": sup, "scope": f"isletim-sistemi.{e.id}",
                               "spellings": len(spellings.get(e.id, ())),
                               "editions": [{"edition": k, "count": v} for k, v in editions[e.id].most_common()],
                               "family_only": e.version is None})
    fam_list = sorted(families.values(), key=lambda x: (-x["count"], x["family"]))
    for fam in fam_list:
        fam["entries"].sort(key=lambda x: (x["count"] == 0, x["family_only"], SUPPORT_ORDER[x["support"]["state"]],
                                           -x["count"]))
    unmatched.sort(key=lambda x: (-x["count"], str(x["os"] or "")))
    matched = sum(per.values())
    risky = support["ended"] + support["ending"]
    if not pol.enabled:
        summary = "İşletim sistemi kataloğu boş: Politikalar → Normalleştirme'ye işletim sistemi ekleyin."
    elif total == 0:
        summary = "Görebildiğiniz bilgisayar ya da sunucu yok."
    else:
        pct = round(100 * matched / total)
        summary = (f"{total} makinenin %{pct}'i kataloğa eşlendi: {sum(1 for x in fam_list if x['count'])} aile, "
                   f"{sum(1 for v in per.values() if v)} sürüm. "
                   + (f"{risky} makinenin işletim sisteminin desteği bitti ya da bitiyor." if risky
                      else "Desteği biten ya da bitmek üzere olan işletim sistemi yok."))
    return {"summary": summary,
            "counts": {"total": total, "matched": matched, "unmatched": sum(x["count"] for x in unmatched),
                       "empty": empty, "family_only": sum(per[e.id] for e in pol.operating_systems if e.version is None),
                       "conflicts": conflicts},
            "support": support, "families": fam_list, "unmatched": unmatched[:max_values],
            "unmatched_more": max(0, len(unmatched) - max_values)}
