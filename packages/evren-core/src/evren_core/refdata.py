"""Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090; M1.1, F1-44, ADR-0098): destek grubu, konum,
departman, maliyet merkezi, şirket. Saf mantık; veritabanına dokunmaz.

* ``TABLES``: yönetilen tablolar, Türkçe adları ve elle girilebilen alanlar. Sütunlar ServiceNow adlarıyladır ve
  ``reference.REFERENCE_TABLES``'taki sütunların alt kümesidir (alım ile elle giriş aynı sütunları yazar).
* Başvuru alanları (üst konum, yönetici, şirket…) panelde ve CSV'de adla girilir; API sys_id'ye çözer.
* ``clean_values``: girdiyi alan türüne göre doğrular (metin uzunluğu, e-posta, evet/hayır).
* ``plan_csv``: CSV satırlarını işleme çevirir — yeni, güncelleme (yalnız Evren satırı), ServiceNow'da var (dokunulmaz),
  aynı dosyada tekrar, geçersiz. Ad karşılaştırması ASCII'ye katlanmış küçük harf.

Kural 13 (ADR-0098): ana veri Evren'de oluşturulmaz ve değiştirilmez; her tablonun yetkili kaynağı ``authority``
alanındadır. Tek istisna konumdur (``reference.OWNED_BY_EVREN``): konum Evren'de girilir ve dört gözle onaylanır;
ServiceNow'dan ilk yüklemeyle gelen konum onaylı ilk düzenlemede Evren'e devralınır. Öteki tablolarda ADR-0090
döneminden kalan Evren satırı yalnız pasifleşir ya da yeniden etkinleşir. Evren satırını ServiceNow ezemez. Aynı adla
ikinci kayıt açılmaz.
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .master_key import COMPANY_TABLES, name_key
from .normalize import ascii_fold
from .reference import OWNED_BY_EVREN, REFERENCE_TABLES

__all__ = ["MAX_CSV_ROWS", "TABLES", "RefField", "RefTable", "clean_values", "fold_name", "key_of", "parse_csv",
           "plan_csv"]

FieldType = Literal["text", "email", "bool", "ref"]
MAX_CSV_ROWS = 2000
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")
_YES = {"evet", "e", "true", "1", "yes", "x"}
_NO = {"hayir", "h", "false", "0", "no", ""}


@dataclass(frozen=True)
class RefField:
    name: str
    label_tr: str
    type: FieldType = "text"
    ref_table: str | None = None     # başvuru hedefi (ref.<tablo>)
    ref_key: str = "name"            # panelde ve CSV'de hangi sütunla girilir (kişi: kullanıcı adı)
    max_length: int = 255


@dataclass(frozen=True)
class RefTable:
    name: str
    label_tr: str                    # çoğul (ekran başlığı)
    singular_tr: str
    fields: tuple[RefField, ...]
    can_deactivate: bool = False     # etkinlik sütunu var: pasifleşir (silinmez)
    ci_fields: tuple[str, ...] = field(default_factory=tuple)  # bu tabloya başvuran CI alanları (kullanım sayısı)
    authority: str = "Evren"         # yetkili kaynak (ekranda): kayıt nerede oluşturulur ve değişir

    def field(self, name: str) -> RefField | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def evren_owned(self) -> bool:
        """Kayıt Evren'de oluşturulur ve değişir (yalnız konum; kural 13'ün istisnası)."""
        return self.name in OWNED_BY_EVREN


TABLES: dict[str, RefTable] = {t.name: t for t in (
    RefTable("sys_user_group", "Destek grupları", "Destek grubu",
             (RefField("name", "Ad", max_length=100), RefField("email", "E-posta", "email"),
              RefField("manager", "Yönetici", "ref", "sys_user", "user_name")),
             can_deactivate=True, ci_fields=("support_group", "assignment_group"),
             authority="Kurum dizini (Entra ID; bağlanana kadar ServiceNow'dan)"),
    RefTable("cmn_location", "Konumlar", "Konum",
             (RefField("name", "Ad", max_length=100), RefField("full_name", "Tam ad"),
              RefField("parent", "Üst konum", "ref", "cmn_location"), RefField("city", "Şehir", max_length=100),
              RefField("country", "Ülke", max_length=100)),
             ci_fields=("location",), authority="Evren"),
    RefTable("cmn_department", "Departmanlar", "Departman",
             (RefField("name", "Ad", max_length=100), RefField("company", "Şirket", "ref", "core_company")),
             ci_fields=("department",), authority="Kurumun yetkili sistemi (bugün ServiceNow'dan)"),
    RefTable("cmn_cost_center", "Maliyet merkezleri", "Maliyet merkezi",
             (RefField("name", "Ad", max_length=100), RefField("account_number", "Hesap numarası", max_length=40),
              RefField("manager", "Yönetici", "ref", "sys_user", "user_name"),
              RefField("parent", "Üst maliyet merkezi", "ref", "cmn_cost_center")),
             can_deactivate=True, ci_fields=("cost_center",),
             authority="Kurumun yetkili sistemi (bugün ServiceNow'dan)"),
    RefTable("core_company", "Şirketler", "Şirket",
             (RefField("name", "Ad", max_length=100), RefField("customer", "Müşteri", "bool"),
              RefField("parent", "Üst şirket", "ref", "core_company"), RefField("manufacturer", "Üretici", "bool"),
              RefField("vendor", "Tedarikçi", "bool")),
             ci_fields=("company", "manufacturer"), authority="ServiceNow (ileride CRM)"),
)}

# Elle girilebilen her sütun alımın da yazdığı sütundur (iki yol aynı sütun kümesi)
assert all(f.name in REFERENCE_TABLES[t.name].columns for t in TABLES.values() for f in t.fields)  # nosec B101
# Yetkili kaynağı Evren olan tablo yalnız konum; ekrandaki etiket aynı kümeyi söyler
assert {t.name for t in TABLES.values() if t.authority == "Evren"} == set(OWNED_BY_EVREN)  # nosec B101


def key_of(table: RefTable | str, name: Any) -> str:
    """Kaydın tek ad anahtarı (ADR-0099): şirkette tür ekleri atılır; veritabanındaki ``name_key`` ile aynı."""
    t = table if isinstance(table, str) else table.name
    return name_key(name, company=t in COMPANY_TABLES)


def fold_name(name: Any) -> str:
    return ascii_fold(str(name or "")).strip().lower()


def _bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    text = fold_name(raw)
    if text in _YES:
        return True
    if text in _NO:
        return False
    raise ValueError("evet ya da hayır bekleniyor")


def clean_values(table: RefTable, values: Mapping[str, Any], *, creating: bool,
                 resolve: Callable[[str, str, str], str | None]) -> tuple[dict[str, Any], list[str]]:
    """Alan değerlerini doğrular ve yazılacak biçime çevirir: başvurular ``resolve(tablo, sütun, değer)`` ile sys_id'ye
    çözülür (bulunamazsa hata). Boş değer alanı temizler (``None``); adı boş olamaz. Dönüş: (değerler, hatalar)."""
    out: dict[str, Any] = {}
    errors: list[str] = []
    unknown = sorted(set(values) - {f.name for f in table.fields})
    if unknown:
        errors.append(f"Tanımsız alan: {', '.join(unknown)}")
    for f in table.fields:
        if f.name not in values:
            continue
        raw = values[f.name]
        text = "" if raw is None else str(raw).strip()
        try:
            if f.type == "bool":
                out[f.name] = _bool(raw)
            elif not text:
                if f.name == "name":
                    raise ValueError("boş olamaz")
                out[f.name] = None
            elif len(text) > f.max_length:
                raise ValueError(f"en çok {f.max_length} karakter")
            elif f.type == "email":
                if not _EMAIL.match(text):
                    raise ValueError("geçerli bir e-posta değil")
                out[f.name] = text.lower()
            elif f.type == "ref":
                sid = resolve(str(f.ref_table), f.ref_key, text)
                if sid is None:
                    raise ValueError(f"\"{text}\" bulunamadı")
                out[f.name] = sid
            else:
                out[f.name] = text
        except ValueError as exc:
            errors.append(f"{f.label_tr}: {exc}")
    if creating and not str(values.get("name") or "").strip():
        errors.append("Ad: zorunlu")
    return out, errors


def parse_csv(table: RefTable, text: str) -> tuple[list[dict[str, str]], list[str]]:
    """CSV (virgül ya da noktalı virgül) → satırlar. Başlıklar alan adı (``name``) ya da Türkçe etiketi (``Ad``)."""
    if not text.strip():
        return [], ["Dosya boş"]
    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=delimiter)
    header = next(reader, [])
    by_key = {**{fold_name(f.name): f.name for f in table.fields}, **{fold_name(f.label_tr): f.name for f in table.fields}}
    cols = [by_key.get(fold_name(h)) for h in header]
    errors = [f"Tanınmayan sütun: {h}" for h, c in zip(header, cols, strict=True) if c is None and h.strip()]
    if "name" not in cols:
        errors.append("Ad (name) sütunu zorunlu")
    rows: list[dict[str, str]] = []
    for line in reader:
        if not any(cell.strip() for cell in line):
            continue
        if len(rows) >= MAX_CSV_ROWS:
            errors.append(f"En çok {MAX_CSV_ROWS} satır")
            break
        rows.append({c: (line[i] if i < len(line) else "") for i, c in enumerate(cols) if c})
    return rows, errors


def plan_csv(table: RefTable, rows: list[dict[str, str]], existing: Mapping[str, tuple[str, str, dict[str, Any]]],
             resolve: Callable[[str, str, str], str | None]) -> list[dict[str, Any]]:
    """Satırları işleme çevirir. ``existing``: ad anahtarı (``key_of``) → (sys_id, kaynak, bugünkü değerler).

    ``create`` yeni kayıt; ``update`` var olan kayıtta değişen alanlar; ``unchanged`` değişiklik yok; ``servicenow``
    aynı ad yetkili kaynağı başka olan bir kayıtta (dokunulmaz); ``duplicate`` aynı dosyada ikinci kez; ``invalid``
    doğrulanamadı. Satır numarası başlıktan sonra 1'den başlar.

    Yetkili kaynağı Evren olan tabloda (konum) ServiceNow'dan gelmiş satır da güncellenir: onaylanınca Evren'e
    devralınır (``adopt``). Bu dosya yalnız konum için çağrılır; öteki tablolarda CSV ile giriş kapalıdır (API)."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    # Aynı dosyada önce gelen yeni kayıt sonrakinin üst kaydı olabilir (ör. önce "İstanbul", sonra "İstanbul / DC1")
    pending: dict[str, str] = {}

    def resolve_in_file(ref_table: str, key: str, value: str) -> str | None:
        if ref_table == table.name and key == "name" and key_of(table, value) in pending:
            return pending[key_of(table, value)]
        return resolve(ref_table, key, value)

    for i, raw in enumerate(rows, 1):
        key = key_of(table, raw.get("name"))
        item: dict[str, Any] = {"row": i, "name": (raw.get("name") or "").strip()}
        if key in seen:
            out.append({**item, "action": "duplicate", "errors": ["Aynı ad dosyada daha önce geçiyor"]})
            continue
        seen.add(key)
        prev = existing.get(key)
        values, errors = clean_values(table, raw, creating=prev is None, resolve=resolve_in_file)
        if errors:
            out.append({**item, "action": "invalid", "errors": errors})
            continue
        if prev is None:
            sid = f"pending:{key}"
            pending[key] = sid
            out.append({**item, "action": "create", "values": values, "errors": []})
            continue
        sys_id, source, current = prev
        if source != "evren" and not table.evren_owned:
            out.append({**item, "action": "servicenow", "sys_id": sys_id,
                        "errors": [f"Kaydın yetkili kaynağı {table.authority}; değişikliği orada yapın"]})
            continue
        changed = {k: v for k, v in values.items() if k != "name" and current.get(k) != v}
        out.append({**item, "action": "update" if changed else "unchanged", "sys_id": sys_id, "values": changed,
                    "adopt": source != "evren" and bool(changed), "errors": []})
    return out
