"""ServiceNow referans ve değişiklik tabloları (F0-08, ADR-0022, ADR-0025): tek liste, sütun türleri, değer denetimi.

Bağlayıcının çektiği alanlar (``sysparm_fields``), eşleme dosyasının doğrulaması ve uzlaştırıcının ``ref.*``
tablolarına yazdığı sütunlar buradan gelir. Listede olmayan sütun (``source``, ``entra_oid``…) bu yoldan yazılmaz;
veritabanı sütun yetkisi de aynısını zorlar (göç 0020, 0021).

* ``REFERENCE_TABLES``: grup, kişi, konum… Yalnızca referans kaynağı rolü (ITSM) yazar.
* ``CHANGE_TABLES``: ``change_request`` → ``ref.sn_change_request``, ``task_ci`` → ``ref.sn_task_ci``. Yalnızca
  değişiklik kaynağı rolü yazar. Durum, onay ve tür sütunlarında Evren'in değişiklik sözlüğü durur (``CHANGE_STATES``
  …); ürün kodları eşleme dosyasında çevrilir (kural 8).
* ``EVIDENCE_TABLES``: ``change_evidence`` → ``ref.change_evidence`` (ADR-0053): self-service talebi ve otomasyon işi,
  ServiceNow dışındaki onaylı değişiklik kanıtı. Kaynak anahtarı ürünün kimliğidir; satırın sys_id'si türetilir.

Kişisel veri en azdır: ``sys_user`` yalnızca kullanıcı adı, ad, e-posta, departman ve etkinlik taşır (KVKK).
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

__all__ = [
    "CHANGE_APPROVALS",
    "CHANGE_STATES",
    "CHANGE_TABLES",
    "CHANGE_TYPES",
    "DIRECTORY_TABLES",
    "EVIDENCE_KINDS",
    "EVIDENCE_TABLES",
    "MEMBERSHIP_TABLES",
    "OWNED_BY_EVREN",
    "REFERENCE_TABLES",
    "ROLE_TABLES",
    "ReferenceDataError",
    "ReferenceTable",
    "coerce_directory",
    "coerce_reference",
    "directory_sys_id",
    "evidence_sys_id",
    "is_reference",
    "parse_sn_datetime",
]

ColumnType = Literal["sysid", "text", "bool", "datetime", "choice", "uuid"]
_SYSID = re.compile(r"^[0-9a-f]{32}$")
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_TEXT = 1000

# Evren'in değişiklik sözlüğü (ADR-0025). Ürünün kodu eşleme dosyasında buna çevrilir; tanınmayan değer ``other``.
CHANGE_STATES = ("new", "assess", "authorize", "scheduled", "implement", "review", "closed", "canceled", "other")
CHANGE_APPROVALS = ("not_requested", "requested", "approved", "rejected", "cancelled", "not_required", "skipped",
                    "other")
CHANGE_TYPES = ("standard", "normal", "emergency", "other")
#: Onaylı değişiklik kanıtının türü (ADR-0053): talep (onay burada) ve otomasyon işi (onay bağlı talepten)
EVIDENCE_KINDS = ("request", "automation")


class ReferenceDataError(ValueError):
    """Referans kaydı değeri tabloya uymuyor (ileti değeri içermez)."""


@dataclass(frozen=True)
class ReferenceTable:
    name: str                       # ServiceNow tablo adı (sınıf ipucu)
    columns: dict[str, ColumnType]
    required: tuple[str, ...] = ("name",)   # boş olamayan sütunlar (görünen ad, bağ uçları)
    has_source: bool = False        # ref satırının kaynağı (servicenow/entra/evren); yalnızca servicenow satırı ezilir
    has_active: bool = False        # silinen kayıt pasifleşir
    table: str = ""                 # ``ref`` şemasındaki tablo; boşsa ``name``
    writer: Literal["reference", "change"] = "reference"   # yazan rol yeteneği (reference_source / change_source)
    choices: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    keyed: bool = True              # kaynak anahtarı satırın sys_id'si (ServiceNow); değilse sys_id kaynaktan türetilir
    max_text: Mapping[str, int] = field(default_factory=dict)   # sütun başına metin sınırı (yoksa MAX_TEXT)

    @property
    def fields(self) -> tuple[str, ...]:
        """ServiceNow Table API'den istenecek alanlar."""
        return ("sys_id", *self.columns, "sys_updated_on")

    @property
    def db_table(self) -> str:
        return self.table or self.name


REFERENCE_TABLES: dict[str, ReferenceTable] = {t.name: t for t in (
    # Şirket (M1.4, ADR-0101): müşteri personelinin şirketi (müşteri ayrımı T1); ServiceNow'da sys_user.company
    ReferenceTable("sys_user", {"user_name": "text", "name": "text", "email": "text", "department": "sysid",
                                "company": "sysid", "active": "bool"}, required=("user_name",), has_source=True,
                   has_active=True),
    ReferenceTable("sys_user_group", {"name": "text", "manager": "sysid", "email": "text", "active": "bool"},
                   has_source=True, has_active=True),
    # Konum, şirket, departman: Evren'de elle girilen satırı ServiceNow ezmez (göç 0089, ADR-0090)
    ReferenceTable("cmn_location", {"name": "text", "full_name": "text", "parent": "sysid", "city": "text",
                                    "country": "text"}, has_source=True),
    # Müşteri bayrağı ve üst şirket (M1.3, ADR-0100; ServiceNow alan adları değişmeden): müşteri ayrımının (T1) girdisi
    ReferenceTable("core_company", {"name": "text", "manufacturer": "bool", "vendor": "bool", "customer": "bool",
                                    "parent": "sysid"}, has_source=True),
    ReferenceTable("cmn_department", {"name": "text", "company": "sysid"}, has_source=True),
    ReferenceTable("cmn_cost_center", {"name": "text", "account_number": "text", "manager": "sysid",
                                       "parent": "sysid", "active": "bool"}, has_source=True, has_active=True),
    ReferenceTable("cmdb_model", {"name": "text", "display_name": "text", "manufacturer": "sysid",
                                  "model_number": "text"}),
    # Grup üyeliği (C1.9d, ADR-0091): iş yönlendirmesi ("grubumun görevleri", bildirim) ve ABAC ``$user.groups``.
    # Rol vermez: rol veren üyelik kimlik sağlayıcıdandır (Entra/dizin). Kişi ve gruptan sonra çekilir; sıra dışı
    # gelirse çalışma kapanışında yeniden denenir. ServiceNow'da silinen üyelik tam listede görülmeyince kaldırılır.
    ReferenceTable("sys_user_grmember", {"group": "sysid", "user": "sysid"}, required=("group", "user"),
                   has_source=True),
)}
#: Tam listede görülmeyince satırı kaldırılan (pasifleşemeyen) bağ tabloları (C1.9d)
MEMBERSHIP_TABLES = ("sys_user_grmember",)

#: Yetkili kaynağı Evren olan referans tabloları (kural 13'ün tek istisnası, ADR-0098): Evren'de oluşturulur ve
#: değiştirilir, ServiceNow'dan ilk yüklemeyle gelen satır onaylı ilk düzenlemede Evren'e devralınır. Öteki ana veri
#: (kişi, grup, şirket, departman, maliyet merkezi) yetkili kaynağından gelir; Evren'de oluşturulmaz, değiştirilmez.
#: Göç 0095'in ``reference_edit_master_data`` kısıtı aynı kümeyi zorlar.
OWNED_BY_EVREN = frozenset({"cmn_location"})

#: Kurum dizininin kayıtları (Dizin rolü; M1.4, ADR-0101): kişi, güvenlik grubu, grup üyeliği. Kaynak anahtarı dizin
#: nesne kimliğidir (üyelikte ``grup:kişi``); satırın sys_id'si ServiceNow'dan devralınan satırda korunur, dizinde doğan
#: satırda kimlikten türetilir (``directory_sys_id``). Şirket metin olarak gelir; uzlaştırıcı şirket kaydına çözer.
DIRECTORY_TABLES: dict[str, ReferenceTable] = {t.name: t for t in (
    ReferenceTable("sys_user", {"entra_oid": "uuid", "user_name": "text", "name": "text", "email": "text",
                                "active": "bool", "company_name": "text"}, required=("entra_oid", "user_name"),
                   has_source=True, has_active=True, keyed=False,
                   max_text={"user_name": 255, "name": 255, "email": 255, "company_name": 255}),
    ReferenceTable("sys_user_group", {"entra_group_id": "uuid", "name": "text", "email": "text", "active": "bool"},
                   required=("entra_group_id", "name"), has_source=True, has_active=True, keyed=False,
                   max_text={"name": 255, "email": 255}),
    ReferenceTable("sys_user_grmember", {"entra_group_id": "uuid", "entra_oid": "uuid"},
                   required=("entra_group_id", "entra_oid"), has_source=True, keyed=False),
)}

# Değişiklik kayıtları (ADR-0025): onaylı pencere ve etkilenen CI'lar. Silinen kayıt satır olarak kalır.
CHANGE_TABLES: dict[str, ReferenceTable] = {t.name: t for t in (
    ReferenceTable("change_request", {"number": "text", "short_description": "text", "type": "choice",
                                      "state": "choice", "approval": "choice", "start_date": "datetime",
                                      "end_date": "datetime", "work_start": "datetime", "work_end": "datetime",
                                      "cmdb_ci": "sysid"},
                   required=("number",), table="sn_change_request", writer="change",
                   choices={"type": CHANGE_TYPES, "state": CHANGE_STATES, "approval": CHANGE_APPROVALS}),
    ReferenceTable("task_ci", {"task": "sysid", "ci_item": "sysid"}, required=("task", "ci_item"),
                   table="sn_task_ci", writer="change"),
)}
#: ServiceNow dışındaki onaylı değişiklik kanıtı (ServiceNow istemcisi bunları sorgulamaz)
EVIDENCE_TABLES: dict[str, ReferenceTable] = {t.name: t for t in (
    # Onaylı değişiklik kanıtı (ADR-0053): self-service talebi ve otomasyon işi. Kaynak anahtarı ürünün kimliğidir
    # (talep numarası, iş numarası); satırın sys_id'si veri kaynağı + anahtardan türetilir.
    ReferenceTable("change_evidence", {"kind": "choice", "number": "text", "short_description": "text",
                                       "type": "choice", "state": "choice", "approval": "choice",
                                       "start_date": "datetime", "end_date": "datetime", "work_start": "datetime",
                                       "work_end": "datetime", "target": "text", "request_number": "text"},
                   required=("kind", "number"), table="change_evidence", writer="change", keyed=False,
                   choices={"kind": EVIDENCE_KINDS, "type": CHANGE_TYPES, "state": CHANGE_STATES,
                            "approval": CHANGE_APPROVALS},
                   max_text={"number": 100, "target": 255, "request_number": 100}),
)}
ROLE_TABLES: dict[str, ReferenceTable] = {**REFERENCE_TABLES, **CHANGE_TABLES, **EVIDENCE_TABLES}


def evidence_sys_id(data_source: str, source_key: str) -> str:
    """Kaynak anahtarı sys_id olmayan değişiklik kanıtının satır kimliği: veri kaynağı + anahtardan kararlı 32 hane."""
    import hashlib

    return hashlib.sha256(f"{data_source}\x1f{source_key}".encode()).hexdigest()[:32]


def directory_sys_id(table: str, key: str) -> str:
    """Dizinde doğan satırın sys_id'si: tablo + dizin anahtarından kararlı (aynı nesne her çalışmada aynı satır)."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"evren:directory:{table}:{key}").hex


def coerce_directory(table: str, attributes: dict[str, Any]) -> dict[str, Any]:
    """Dizin kaydının özniteliklerini doğrular (M1.4): nesne kimliği GUID (küçük harf), metin sınırları, zorunlu alanlar.
    Bilinmeyen anahtar ya da bozuk kimlik hata verir (kayıt yazılmaz). Boş etkinlik "etkin" sayılır."""
    spec = DIRECTORY_TABLES.get(table)
    if spec is None:
        raise ReferenceDataError("dizinde tanımsız tablo")
    unknown = set(attributes) - set(spec.columns)
    if unknown:
        raise ReferenceDataError(f"tabloda olmayan sütunlar: {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    for column, kind in spec.columns.items():
        value = attributes.get(column)
        if value is None or value == "":
            out[column] = None
        elif kind == "uuid":
            text = str(value).strip().lower()
            if not _GUID.match(text):
                raise ReferenceDataError(f"{column}: dizin nesne kimliği (GUID) bekleniyor")
            out[column] = text
        elif kind == "bool":
            try:
                out[column] = _bool(value)
            except ReferenceDataError:
                raise ReferenceDataError(f"{column}: mantıksal değer bekleniyor") from None
        else:
            text = str(value).strip()
            limit = spec.max_text.get(column, MAX_TEXT)
            if len(text) > limit:
                raise ReferenceDataError(f"{column}: {limit} karakteri aşıyor")
            out[column] = text or None
    for column in spec.required:
        if not out.get(column):
            raise ReferenceDataError(f"{column} boş olamaz")
    if spec.has_active and out.get("active") is None:
        out["active"] = True
    if out.get("email"):
        out["email"] = out["email"].lower()
    return out


def is_reference(class_hint: str) -> bool:
    """Kayıt CI değil, ``ref.*`` tablosu satırı mı (referans veya değişiklik kaydı)?"""
    return class_hint in ROLE_TABLES


def parse_sn_datetime(value: Any) -> datetime:
    """ServiceNow iç tarih biçimi (``YYYY-MM-DD HH:MM:SS``, UTC) veya saat dilimli ISO 8601 → UTC ``datetime``."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ReferenceDataError("tarih saat dilimi içermeli")
        return value.astimezone(UTC)
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", text):
            return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ReferenceDataError("tarih biçimi tanınmadı") from None
    if parsed.tzinfo is None:
        raise ReferenceDataError("tarih saat dilimi içermeli")
    return parsed.astimezone(UTC)


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    raise ReferenceDataError("mantıksal değer bekleniyor")


def coerce_reference(table: str, sys_id: str, attributes: dict[str, Any]) -> dict[str, Any]:
    """Kaynak kaydının özniteliklerini tablo sütunlarına çevirir. Boş referans/metin → NULL; bilinmeyen anahtar,
    bozuk sys_id, aşırı uzun metin veya eksik görünen ad hata verir (kayıt yazılmaz)."""
    spec = ROLE_TABLES.get(table)
    if spec is None:
        raise ReferenceDataError("tanımsız referans tablosu")
    if spec.keyed and not _SYSID.match(sys_id):
        raise ReferenceDataError("sys_id 32 haneli onaltılık olmalı")
    unknown = set(attributes) - set(spec.columns)
    if unknown:
        raise ReferenceDataError(f"tabloda olmayan sütunlar: {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    for column, kind in spec.columns.items():
        value = attributes.get(column)
        if value is None or value == "":
            if kind != "bool":
                out[column] = None
            # Boş gelen evet/hayır alanı yazılmaz: sütunun öntanımı ya da var olan değer kalır (ör. müşteri bayrağını
            # göndermeyen eski kayıt NOT NULL sütunu boşaltmaya çalışmaz; etkinlik aşağıda ayrıca "etkin" sayılır)
            continue
        if kind == "sysid":
            if not isinstance(value, str) or not _SYSID.match(value):
                raise ReferenceDataError(f"{column}: sys_id bekleniyor")
            out[column] = value
        elif kind == "bool":
            try:
                out[column] = _bool(value)
            except ReferenceDataError:
                raise ReferenceDataError(f"{column}: mantıksal değer bekleniyor") from None
        elif kind == "datetime":
            try:
                out[column] = parse_sn_datetime(value)
            except ReferenceDataError as exc:
                raise ReferenceDataError(f"{column}: {exc}") from None
        elif kind == "choice":
            if str(value) not in spec.choices[column]:
                raise ReferenceDataError(f"{column}: sözlükte olmayan değer")
            out[column] = str(value)
        else:
            text = str(value).strip()
            limit = spec.max_text.get(column, MAX_TEXT)
            if len(text) > limit:
                raise ReferenceDataError(f"{column}: {limit} karakteri aşıyor")
            out[column] = text or None
    for column in spec.required:
        if not out.get(column):
            raise ReferenceDataError(f"{column} boş olamaz")
    if spec.has_active and out.get("active") is None:
        out["active"] = True
    return out
