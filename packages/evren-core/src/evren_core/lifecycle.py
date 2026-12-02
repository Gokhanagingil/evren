"""Yaşam sonu radarı (Z1.4, F3-07, ADR-0068): ürün kataloğu, CI ile eşleme, destek durumu.

Katalog ``metadata/lifecycle.yaml``'dadır ve kurum politikasıdır: üreticinin ilan ettiği destek bitişi kurumun
sözleşmesiyle değişebilir (uzatılmış güvenlik güncellemesi, uzatılmış yaşam döngüsü desteği). Panelden değişiklik
setiyle düzenlenir (ADR-0067); yayınlanan değer API'de ve görev çalışanında hemen geçerlidir.

Eşleme kullanıcıdan düzenli ifade almaz. Ürün satırı, alan değerinin normalleştirilmiş hâlinde geçen bir metin
(``contains``: küçük harf, yalnız harf ve rakam; "Microsoft Windows Server 2012 R2 Standard" ile "WindowsServer2012R2"
aynı) ve isteğe bağlı sürüm öneki (``version_prefix``: "13" → "13", "13.0.6300"; "130" değil) ile tanımlanır. Python
eşlemesi (CI ayrıntısı) ile SQL eşlemesi (radar, kalite kuralı) aynı anlamdadır ve testlidir. Satırlar sırayla
denenir; ilk eşleşen kazanır ("2012 R2" satırı "2012" satırından önce gelmeli; doğrulayıcı uyarır).

Durumlar (bugüne göre): ``ended`` (desteği bitti), ``ending`` (``warn_months`` içinde bitiyor), ``extended`` (ana
destek bitti, güvenlik desteği sürüyor), ``supported`` (destekte). Kurum ek sözleşme aldıysa ``extended_until``
geçerli bitiştir; üreticinin tarihi yine gösterilir.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

__all__ = [
    "KIND_TR",
    "STATES",
    "STATE_TR",
    "SUPPORT_END_FIELDS",
    "LifecyclePolicy",
    "Product",
    "load_lifecycle",
    "norm",
    "support_end_sql",
    "validate_lifecycle",
]

KINDS = ("os", "software", "hardware")
KIND_TR = {"os": "İşletim sistemi", "software": "Yazılım", "hardware": "Donanım modeli"}
#: Tür başına varsayılan sınıf, aranan alan ve sürüm alanı
DEFAULTS = {"os": ("cmdb_ci_computer", "os", "os_version"), "software": ("cmdb_ci_appl", "name", "version"),
            "hardware": ("cmdb_ci_hardware", "model", None)}
STATES = ("ended", "ending", "extended", "supported")
STATE_TR = {"ended": "Desteği bitti", "ending": "Desteği bitiyor", "extended": "Yalnız güvenlik desteği",
            "supported": "Destekte", "unknown": "Kataloğa eşlenmedi"}
MAX_PRODUCTS = 300
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
_PREFIX = re.compile(r"^[0-9A-Za-z]+(\.[0-9A-Za-z]+)*$")
_NORM = re.compile(r"[^a-z0-9]")
#: Model alanı CI'da başvurudur: adı model tablosundan okunur (sözlük alanı değil, sabit ifade)
MODEL_SQL = "(SELECT coalesce(m.display_name, m.name) FROM ref.cmdb_model m WHERE m.sys_id = {a}.model_id)"


def norm(text: Any) -> str:
    """Karşılaştırma biçimi: küçük harf, yalnız a–z ve 0–9 (SQL'deki ``regexp_replace(lower(x), '[^a-z0-9]', '')``
    ile aynı)."""
    return _NORM.sub("", str(text or "").lower())


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class Match:
    field: str
    contains: str              # normalleştirilmiş
    version_field: str | None
    version_prefix: str | None

    def accepts(self, value: Any, version: Any) -> bool:
        if self.contains and self.contains not in norm(value):
            return False
        if self.version_prefix:
            v = str(version or "").strip()
            return v == self.version_prefix or v.startswith(self.version_prefix + ".")
        return True


@dataclass(frozen=True)
class Product:
    id: str
    label: str
    kind: str
    classes: tuple[str, ...]
    matches: tuple[Match, ...]
    support_end: date
    mainstream_end: date | None = None
    extended_until: date | None = None
    source: str = ""

    @property
    def end(self) -> date:
        """Kurum için geçerli destek bitişi (ek sözleşme varsa o)."""
        return self.extended_until or self.support_end

    def state(self, today: date, warn_months: int) -> str:
        end = self.end
        if end < today:
            return "ended"
        if _months_between(today, end) < warn_months:
            return "ending"
        if self.mainstream_end and self.mainstream_end < today:
            return "extended"
        return "supported"

    def to_json(self, today: date, warn_months: int) -> dict[str, Any]:
        st = self.state(today, warn_months)
        return {"id": self.id, "label": self.label, "kind": self.kind, "kind_tr": KIND_TR[self.kind],
                "support_end": self.support_end.isoformat(),
                "mainstream_end": self.mainstream_end.isoformat() if self.mainstream_end else None,
                "extended_until": self.extended_until.isoformat() if self.extended_until else None,
                "end": self.end.isoformat(), "state": st, "state_tr": STATE_TR[st], "source": self.source}


def _months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


@dataclass(frozen=True)
class LifecyclePolicy:
    products: tuple[Product, ...] = ()
    warn_months: int = 12

    @property
    def enabled(self) -> bool:
        return bool(self.products)

    def classify(self, hierarchy: Any, class_name: str, attrs: Mapping[str, Any],
                 model_name: str | None = None) -> Product | None:
        """CI'ın ürünü (ilk eşleşen satır). ``attrs``: CI alanları; model adı ayrıca verilir."""
        for p in self.products:
            if not any(class_name == c or hierarchy.is_a(class_name, c) for c in p.classes):
                continue
            for m in p.matches:
                value = model_name if m.field == "model" else attrs.get(m.field)
                version = attrs.get(m.version_field) if m.version_field else None
                if m.accepts(value, version):
                    return p
        return None

    def state_of(self, product: Product | None, today: date) -> str:
        return product.state(today, self.warn_months) if product else "unknown"

    def in_states(self, states: Iterable[str], today: date) -> list[Product]:
        wanted = set(states)
        return [p for p in self.products if p.state(today, self.warn_months) in wanted]

    def classes(self) -> list[str]:
        return sorted({c for p in self.products for c in p.classes})


def load_lifecycle(doc: Mapping[str, Any] | None) -> LifecyclePolicy:
    if not doc:
        return LifecyclePolicy()
    products = []
    for row in doc.get("products") or []:
        kind = row["kind"]
        cls, field, vfield = DEFAULTS[kind]
        matches = tuple(Match(field=m.get("field") or field, contains=norm(m.get("contains")),
                              version_field=(m.get("version_field") or vfield) if m.get("version_prefix") else None,
                              version_prefix=str(m["version_prefix"]) if m.get("version_prefix") else None)
                        for m in row.get("match") or [{}])
        products.append(Product(id=row["id"], label=str(row["label"]), kind=kind,
                                classes=tuple(row.get("classes") or [cls]), matches=matches,
                                support_end=_date(row["support_end"]),  # type: ignore[arg-type]
                                mainstream_end=_date(row.get("mainstream_end")),
                                extended_until=_date(row.get("extended_until")), source=str(row.get("source") or "")))
    return LifecyclePolicy(products=tuple(products), warn_months=int(doc.get("warn_months", 12)))


def validate_lifecycle(doc: Mapping[str, Any] | None, *, hierarchy: Any = None,
                       fields_of: Any = None) -> list[str]:
    """``metadata/lifecycle.yaml`` doğrulaması (Türkçe iletiler). Dosya isteğe bağlıdır: yoksa radar boş."""
    where = "lifecycle.yaml"
    if not doc:
        return []
    errs: list[str] = []
    unknown = set(doc) - {"version", "warn_months", "products"}
    if unknown:
        errs.append(f"{where}: bilinmeyen anahtar: {', '.join(sorted(unknown))}")
    warn = doc.get("warn_months", 12)
    if isinstance(warn, bool) or not isinstance(warn, int) or not 1 <= warn <= 60:
        errs.append(f"{where}: warn_months 1 ile 60 arasında olmalı")
    rows = doc.get("products") or []
    if not isinstance(rows, list):
        return [*errs, f"{where}: products bir liste olmalı"]
    if len(rows) > MAX_PRODUCTS:
        errs.append(f"{where}: en çok {MAX_PRODUCTS} ürün tanımlanabilir")
    seen: set[str] = set()
    keys: list[tuple[str, str, str, str, int, bool]] = []
    for i, row in enumerate(rows):
        at = f"{where}: products[{i}]"
        if not isinstance(row, Mapping):
            errs.append(f"{at}: nesne olmalı")
            continue
        pid = row.get("id")
        at += f" ({pid})" if pid else ""
        bad = set(row) - {"id", "label", "kind", "classes", "match", "support_end", "mainstream_end", "extended_until",
                          "source"}
        if bad:
            errs.append(f"{at}: bilinmeyen anahtar: {', '.join(sorted(bad))}")
        if not isinstance(pid, str) or not _ID.match(pid):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tire olmalı (2–60)")
        elif pid in seen:
            errs.append(f"{at}: kimlik iki kez kullanılmış")
        else:
            seen.add(pid)
        label = row.get("label")
        if not isinstance(label, str) or not 2 <= len(label.strip()) <= 80:
            errs.append(f"{at}: ad 2–80 karakter olmalı")
        kind = row.get("kind")
        if kind not in KINDS:
            errs.append(f"{at}: tür os, software veya hardware olmalı")
            continue
        classes = row.get("classes") or [DEFAULTS[kind][0]]
        if not isinstance(classes, list) or not all(isinstance(c, str) for c in classes) or len(classes) > 10:
            errs.append(f"{at}: classes en çok 10 sınıf adından oluşan liste olmalı")
            classes = []
        elif hierarchy is not None:
            for c in classes:
                if c not in hierarchy:
                    errs.append(f"{at}: bilinmeyen sınıf: {c}")
        matches = row.get("match") or [{}]
        if not isinstance(matches, list) or not 1 <= len(matches) <= 5:
            errs.append(f"{at}: match 1–5 koşuldan oluşan liste olmalı")
            matches = []
        for j, m in enumerate(matches):
            mat = f"{at}: match[{j}]"
            if not isinstance(m, Mapping) or set(m) - {"field", "contains", "version_field", "version_prefix"}:
                errs.append(f"{mat}: yalnız field, contains, version_field, version_prefix")
                continue
            contains = m.get("contains")
            prefix = m.get("version_prefix")
            if contains is not None and (not isinstance(contains, str) or not 2 <= len(norm(contains)) <= 80):
                errs.append(f"{mat}: aranan metin 2–80 harf veya rakam içermeli")
            if prefix is not None and (not isinstance(prefix, str) or len(prefix) > 20 or not _PREFIX.match(prefix)):
                errs.append(f"{mat}: sürüm öneki rakam ve harflerden, noktayla ayrılmış olmalı (ör. 13 ya da 8.5)")
            if not contains and not prefix:
                errs.append(f"{mat}: aranan metin ya da sürüm öneki gerekli")
            field = m.get("field") or DEFAULTS[kind][1]
            vfield = m.get("version_field") or DEFAULTS[kind][2]
            if fields_of is not None and classes:
                known = fields_of(classes[0])
                if field != "model" and field != "name" and field not in known:
                    errs.append(f"{mat}: {classes[0]} sınıfında {field} alanı yok")
                if prefix and (not vfield or vfield not in known):
                    errs.append(f"{mat}: sürüm alanı ({vfield}) bu sınıfta yok")
            keys.append((kind, ",".join(classes), str(field), norm(contains), i, bool(prefix)))
        se, me, ex = _date(row.get("support_end")), row.get("mainstream_end"), row.get("extended_until")
        if se is None:
            errs.append(f"{at}: destek bitişi (support_end) YYYY-AA-GG biçiminde olmalı")
        for name, value in (("mainstream_end", me), ("extended_until", ex)):
            if value is not None and _date(value) is None:
                errs.append(f"{at}: {name} YYYY-AA-GG biçiminde olmalı")
        if se and _date(me) and _date(me) > se:  # type: ignore[operator]
            errs.append(f"{at}: ana destek bitişi destek bitişinden sonra olamaz")
        if se and _date(ex) and _date(ex) < se:  # type: ignore[operator]
            errs.append(f"{at}: ek sözleşme bitişi üreticinin destek bitişinden önce olamaz")
        src = row.get("source")
        if src is not None and (not isinstance(src, str) or len(src) > 200):
            errs.append(f"{at}: kaynak en çok 200 karakter")
    # Gölgelenen satır: önceki daha genel satır sonrakini hiç eşletmez ("2012" satırı "2012 R2"den önce)
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            ka, kb = keys[a], keys[b]
            if ka[:3] == kb[:3] and not ka[5] and ka[3] and kb[3] and ka[3] in kb[3] and ka[4] != kb[4]:
                errs.append(f"{where}: products[{ka[4]}] products[{kb[4]}] satırını gölgeliyor; daha özel satırı "
                            "öne alın")
    return errs


# ------------------------------------------------------------------ SQL (radar ve kalite kuralı)
#: Table API'de Evren'in hesapladığı, salt okunur yaşam sonu sütunları (C1.7, ADR-0088; ServiceNow'da yoktur). GRC
#: Platformu'nun yaşam sonu kuralları bunları okur: işletim sisteminin ve CI'ın kendi ürününün (yazılım ya da donanım
#: modeli) kurum için geçerli destek bitişi (ek sözleşme varsa o). Ürün eşlemesi radar ve kalite kuralıyla aynıdır.
SUPPORT_END_FIELDS = {"evren_os_end_of_support": ("os",), "evren_end_of_support": ("software", "hardware")}


def support_end_sql(md: Any, policy: LifecyclePolicy, field: str, alias: str = "c") -> tuple[str, list[Any]]:
    """``SUPPORT_END_FIELDS`` sütununun SQL ifadesi: eşleşen ürünün geçerli bitişi (``YYYY-MM-DD``) ya da NULL."""
    kinds = SUPPORT_END_FIELDS[field]
    return classify_sql(md, [p for p in policy.products if p.kind in kinds], alias,
                        value=lambda p: p.end.isoformat())


def match_sql(md: Any, product: Product, alias: str = "c") -> tuple[str, list[Any]]:
    """Ürünün eşleme koşulu (Python ``classify`` ile aynı anlam). Alanlar sözlükten çözülür; değerler parametre."""
    from .metadata import metadata_field_resolver

    resolve = metadata_field_resolver(md, product.classes[0], alias)
    classes = sorted({d for c in product.classes for d in md.hierarchy.descendants(c) | {c}})
    ors, params = [], []
    for m in product.matches:
        parts = []
        if m.contains:
            expr = MODEL_SQL.format(a=alias) if m.field == "model" else (
                f"{alias}.name" if m.field == "name" else resolve(m.field).sql)
            parts.append(f"regexp_replace(lower(coalesce({expr}, '')), '[^a-z0-9]', '', 'g') LIKE %s")
            params.append("%" + m.contains + "%")
        if m.version_prefix and m.version_field:
            v = resolve(m.version_field).sql
            parts.append(f"(btrim({v}) = %s OR btrim({v}) LIKE %s)")
            params += [m.version_prefix, m.version_prefix + ".%"]  # önek yalnız harf, rakam ve nokta
        ors.append("(" + " AND ".join(parts) + ")")
    return f"({alias}.sys_class_name = ANY(%s) AND ({' OR '.join(ors)}))", [classes, *params]


def classify_sql(md: Any, products: Iterable[Product], alias: str = "c", *,
                 value: Callable[[Product], Any] | None = None, cast: str = "text") -> tuple[str, list[Any]]:
    """CI'ın ürünü (ilk eşleşen; yoksa NULL): ``CASE WHEN … THEN <değer> … END``. Değer varsayılan olarak ürün
    kimliğidir; ``value`` ile başka bir değer (ör. kalite bulgusu ayrıntısı, ``cast="jsonb"``)."""
    if cast not in ("text", "jsonb"):
        raise ValueError("cast: text ya da jsonb")
    whens, params = [], []
    for p in products:
        cond, cp = match_sql(md, p, alias)
        whens.append(f"WHEN {cond} THEN %s::{cast}")
        params += [*cp, value(p) if value else p.id]
    if not whens:
        return f"NULL::{cast}", []
    return "(CASE " + " ".join(whens) + " END)", params
