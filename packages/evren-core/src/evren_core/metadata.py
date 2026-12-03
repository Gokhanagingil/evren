"""Metadata sözlüğü: yükleme, doğrulama ve veritabanı tohum SQL'i üretimi.

``metadata/*.yaml`` dosyaları tek doğruluk kaynağıdır. Bu modül:

* dosyaları yükler ve tutarlılığını doğrular (``validate``),
* ``meta.*`` (sözlük, seçim listeleri, izinli ilişki kuralları), ``cmdb.cmdb_rel_type``, ``ingest.data_source``
  için idempotent tohum SQL'i,
* ServiceNow tablo adlarıyla sorgulanabilen ``sn.<sınıf>`` görünümlerini,
* sık sorgulanan JSONB alanları için ifade indekslerini üretir (``generate_seed_sql``).
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .admission import AdmissionRule, load_admission, validate_admission
from .ai_governance import AiPolicy, load_ai_governance, validate_ai_governance
from .attestation import AttestationPolicy, validate_attestation
from .change_control import ChangePolicy, validate_change_control
from .change_risk import ChangeRiskPolicy, validate_change_risk
from .classes import ClassHierarchy
from .cost import CostPolicy, load_cost, validate_cost
from .exposure import ExposurePolicy, validate_exposure
from .identity.rules import ATTRIBUTE_KEY_TYPES
from .licensing import LicensingPolicy, load_licensing, validate_licensing
from .lifecycle import LifecyclePolicy, load_lifecycle, validate_lifecycle
from .normalization import Normalization, load_normalization, validate_normalization
from .normalize import ascii_fold
from .observation import ObservationPolicy, load_observation, validate_observation
from .ops import validate_alerts
from .priority import PriorityPolicy, validate_priority
from .relations import ENFORCEMENT_MODES, RelationRules
from .replica import validate_sn_sync
from .retention import RetentionPolicy, load_retention, validate_retention
from .scenario import RedundancyPolicy, validate_redundancy
from .schedule import CronError, CronSchedule
from .sla import SlaPolicy, load_sla, validate_sla
from .sources import SourceRegistry, SourceRegistryError
from .staleness import StalenessPolicy, validate_staleness
from .task_model import TaskModel, load_task_model, validate_task_model
from .trend import TrendPolicy, load_trend, validate_trend
from .trust import TrustPolicy, validate_trust

__all__ = [
    "CORE_COLUMNS",
    "Metadata",
    "ValidationReport",
    "generate_seed_sql",
    "jsonb_expression",
    "load_metadata",
    "metadata_field_resolver",
    "sys_id_for",
    "validate",
    "validate_verification",
    "verification_backlog",
]

#: cmdb.cmdb_ci fiziksel kolonları (0001 + sonraki göçlerdeki ADD COLUMN, sırasıyla; testler doğrular).
CORE_COLUMNS: tuple[str, ...] = (
    "name", "short_description", "serial_number", "asset_tag", "ip_address", "mac_address", "fqdn", "dns_domain",
    "operational_status", "install_status", "used_for", "discovery_source", "first_discovered", "last_discovered",
    "manufacturer", "model_id", "location", "company", "department", "support_group", "assignment_group",
    "change_control", "managed_by", "owned_by", "assigned_to", "duplicate_of", "correlation_id", "object_id",
    "category", "subcategory", "install_date", "warranty_expiration", "life_cycle_stage",
    "life_cycle_stage_status", "comments",
    # 0016 (U4.3): sahiplik ve yönetişim
    "cost_center", "attested", "attested_by", "attested_date",
    # 0017 (F0-07): ServiceNow'daki asıl onay durumu
    "attestation_status",
    # 0067 (Z1.4b): maliyet ve para birimi
    "cost", "cost_cc",
)
SYSTEM_COLUMNS = ("sys_created_on", "sys_created_by", "sys_updated_on", "sys_updated_by", "sys_mod_count")
#: Bir seçim değerine eşlenebilecek en çok eski değer (C1.8b, ADR-0090)
MAX_CHOICE_ALIASES = 100
FIELD_FORMATS = frozenset({"currency"})  # metin biçimi: ISO 4217 para birimi kodu (Z1.4b)
VALID_TYPES = {"string", "integer", "decimal", "boolean", "glide_date_time", "glide_date", "reference"}
VALID_SENSITIVITY = {"public", "internal", "confidential", "restricted"}
# \Z: "$" sondaki satır sonunu da kabul ederdi; bu adlar SQL tanımlayıcısına girer (D1.3)
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,79}\Z")
_ELEMENT = re.compile(r"^[a-z][a-z0-9_]{0,79}\Z")

_CASTS = {
    "integer": "::bigint",
    "decimal": "::numeric",
    "boolean": "::boolean",
    "glide_date_time": "::timestamptz",
    "glide_date": "::date",
}


def sys_id_for(*parts: str) -> str:
    """Tohum kayıtları için deterministik sys_id (yeniden yüklemede aynı kalır)."""
    return hashlib.sha256(("evren:" + ":".join(parts)).encode("utf-8")).hexdigest()[:32]


def jsonb_expression(element: str, internal_type: str, alias: str = "c") -> str:
    """Görünüm ve ifade indeksinde aynı olmalı ki planlayıcı indeksi kullansın."""
    base = f"({alias}.class_attributes->>'{element}')" if alias else f"(class_attributes->>'{element}')"
    cast = _CASTS.get(internal_type)
    return f"({base}{cast})" if cast else base


@dataclass
class Metadata:
    classes: list[dict[str, Any]]
    reference_tables: list[dict[str, Any]]
    relationship_types: list[dict[str, Any]]
    choices: list[dict[str, Any]]
    data_sources: list[dict[str, Any]]
    identification: list[dict[str, Any]]
    reconciliation: dict[str, Any]
    source_roles: list[dict[str, Any]] = field(default_factory=list)
    health: dict[str, Any] = field(default_factory=dict)
    #: İzinli ilişki kuralları (ADR-0019): ``{"enforcement": ..., "rules": [...]}``
    relationship_rules: dict[str, Any] = field(default_factory=dict)
    #: ServiceNow uyum doğrulaması kanıt defteri (F0-07): ``{"checked_on", "sources", "items"}``
    verification: dict[str, Any] = field(default_factory=dict)
    #: Yetkisiz değişiklik tespiti kuralları (ADR-0025): ``metadata/change_control.yaml``
    change_control: dict[str, Any] = field(default_factory=dict)
    #: Sahiplik onayı politikası (ADR-0027): ``metadata/attestation.yaml``
    attestation: dict[str, Any] = field(default_factory=dict)
    #: Platform uyarı kuralları (ADR-0040): ``metadata/alerts.yaml``
    alerts: dict[str, Any] = field(default_factory=dict)
    #: ServiceNow replikası kapsamı (ADR-0042): ``metadata/sn_sync.yaml``
    sn_sync: dict[str, Any] = field(default_factory=dict)
    #: Görev önceliği (P1.4, ADR-0046): ``metadata/priority.yaml``
    priority: dict[str, Any] = field(default_factory=dict)
    #: Değişim geçmişinin saklanması ve arşivi (A1.2, ADR-0058): ``metadata/retention.yaml``
    retention: dict[str, Any] = field(default_factory=dict)
    #: Maruziyet yönetimi (A1.6, ADR-0062): ``metadata/exposure.yaml``
    exposure: dict[str, Any] = field(default_factory=dict)
    #: Öznitelik güveni (A1.7, ADR-0063): ``metadata/trust.yaml``
    trust: dict[str, Any] = field(default_factory=dict)
    #: Değişiklik riski (Z1.1, ADR-0065): ``metadata/change_risk.yaml``
    change_risk: dict[str, Any] = field(default_factory=dict)
    #: Yedeklilik (Z1.2, ADR-0066): ``metadata/redundancy.yaml``
    redundancy: dict[str, Any] = field(default_factory=dict)
    #: Yaşam sonu kataloğu (Z1.4, ADR-0068): ``metadata/lifecycle.yaml``
    lifecycle: dict[str, Any] = field(default_factory=dict)
    #: Maliyet politikası (Z1.4b, ADR-0069): ``metadata/cost.yaml``
    cost: dict[str, Any] = field(default_factory=dict)
    #: Eğilim anomalileri (Z1.11, ADR-0076): ``metadata/trend.yaml``
    trend: dict[str, Any] = field(default_factory=dict)
    #: CMDB'ye alma politikası (V1, F1-50, ADR-0103): ``metadata/admission.yaml``
    admission: dict[str, Any] = field(default_factory=dict)
    #: Kaynak gözlem katmanı (V2, F1-51, ADR-0106): ``metadata/observation.yaml``
    observation: dict[str, Any] = field(default_factory=dict)
    #: Süreç kayıtlarının veri modeli (E1.1, ADR-0077): ``metadata/task_model.yaml``
    task_model: dict[str, Any] = field(default_factory=dict)
    #: İş süresi hedefleri (E1.4, ADR-0080): ``metadata/sla.yaml``
    sla: dict[str, Any] = field(default_factory=dict)
    #: Yapay zekâ yönetişimi (Z1.5, ADR-0070): ``metadata/ai_governance.yaml``
    ai_governance: dict[str, Any] = field(default_factory=dict)
    #: Lisans kataloğu (Z1.6, ADR-0071): ``metadata/licensing.yaml``
    licensing: dict[str, Any] = field(default_factory=dict)
    #: Normalleştirme: işletim sistemi kataloğu ve üretici adları (C1.4, ADR-0085): ``metadata/normalization.yaml``
    normalization: dict[str, Any] = field(default_factory=dict)
    #: ``load_metadata`` ile uygulanan değişiklik dosyaları (ad sırasıyla; K1.5 dağıtım sonrası uygulama)
    applied_changes: tuple[str, ...] = ()
    hierarchy: ClassHierarchy = field(init=False)

    def __post_init__(self) -> None:
        self.hierarchy = ClassHierarchy.from_metadata(self.classes)

    @property
    def sources(self) -> SourceRegistry:
        """Kaynak rolleri ve veri kaynakları (ADR-0009)."""
        return SourceRegistry.from_metadata({"source_roles": self.source_roles, "data_sources": self.data_sources})

    @property
    def change_policy(self) -> ChangePolicy:
        """Yetkisiz değişiklik kuralları (ADR-0025); dosya yoksa tespit kapalı."""
        return ChangePolicy.from_document(self.change_control or None)

    @property
    def attestation_policy(self) -> AttestationPolicy:
        """Sahiplik onayı politikası (ADR-0027); dosya yoksa onay kapalı."""
        return AttestationPolicy.from_document(self.attestation or None)

    @property
    def retention_policy(self) -> RetentionPolicy:
        """Saklama ve arşiv (A1.2, ADR-0058); dosya zorunludur (doğrulama eksikliği hata sayar)."""
        return load_retention(self.retention)

    @property
    def priority_policy(self) -> PriorityPolicy:
        """Görev önceliği (P1.4): hizmet kritikliği × kural önemi; dosya yoksa kapalı."""
        return PriorityPolicy.from_document(self.priority or None)

    @property
    def exposure_policy(self) -> ExposurePolicy:
        """Maruziyet yönetimi (A1.6): görev kademesi, gözlem tazeliği, süreler; dosya yoksa görevler kapalı."""
        return ExposurePolicy.from_document(self.exposure or None)

    @property
    def trust_policy(self) -> TrustPolicy:
        """Öznitelik güveni (A1.7): tazelik sınırları, doğrulama için kaynak sayısı, onayla doğrulanan alanlar."""
        return TrustPolicy.from_document(self.trust or None)

    @property
    def change_risk_policy(self) -> ChangeRiskPolicy:
        """Değişiklik riski (Z1.1): temel düzey eşlemesi, kaydırmalar, dondurma takvimi; dosya yoksa varsayılanlar."""
        return ChangeRiskPolicy.from_document(self.change_risk or None)

    @property
    def redundancy_policy(self) -> RedundancyPolicy:
        """Yedeklilik (Z1.2): yedekli grup sınıfları ve en az çalışan üye; senaryo sınırları."""
        return RedundancyPolicy.from_document(self.redundancy or None)

    @property
    def lifecycle_policy(self) -> LifecyclePolicy:
        """Yaşam sonu kataloğu (Z1.4): ürünler, eşleme ve destek bitişleri; dosya yoksa boş."""
        return load_lifecycle(self.lifecycle or None)

    @property
    def tasks(self) -> TaskModel:
        """Süreç kayıtlarının modeli (E1.1): task soyağacı, alanlar, durumlar, seçimler; dosya yoksa boş."""
        return load_task_model(self.task_model or None)

    @property
    def sla_policy(self) -> SlaPolicy:
        """İş süresi hedefleri (E1.4): takvimler, tatiller, tanımlar, uyarı eşiği; dosya yoksa hiçbir kayda süre bağlanmaz."""
        return load_sla(self.sla or None, self.tasks)

    @property
    def observation_policy(self) -> ObservationPolicy:
        """Kaynak gözlem politikası (V2, ADR-0106); dosya yoksa öntanımlılar (açık, 60 gün)."""
        return load_observation(self.observation or None)

    @property
    def admission_rules(self) -> list[AdmissionRule]:
        """CMDB'ye alma kuralları (V1, ADR-0103); dosya yoksa kural yok (her kayıt alınır)."""
        return load_admission(self.admission or None)

    @property
    def trend_policy(self) -> TrendPolicy:
        """Eğilim anomalilerinin eşikleri (Z1.11); dosya yoksa varsayılanlar."""
        return load_trend(self.trend or None)

    @property
    def cost_policy(self) -> CostPolicy:
        """Maliyet politikası (Z1.4b): para birimi, anlamı, maliyeti beklenen sınıflar; dosya yoksa varsayılan."""
        return load_cost(self.cost or None)

    @property
    def ai_policy(self) -> AiPolicy:
        """Yapay zekâ yönetişimi (Z1.5): kullanım durumları, onaylı modeller, etki değerlendirmeleri; dosya yoksa her
        kullanım kapalı."""
        return load_ai_governance(self.ai_governance or None)

    @property
    def licensing_policy(self) -> LicensingPolicy:
        """Lisans kataloğu (Z1.6): ürünler, eşleme, ölçüt; dosya yoksa boş."""
        return load_licensing(self.licensing or None)

    @property
    def normalization_policy(self) -> Normalization:
        """Normalleştirme (C1.4): işletim sistemi kataloğu, sürüm türleri, üretici takma adları; dosya yoksa boş."""
        return load_normalization(self.normalization or None)

    @property
    def impact_directions(self) -> dict[str, str]:
        """İlişki tipi → bağımlı uç (ADR-0030): ``parent`` ebeveyn çocuğa bağımlı, ``child`` tersi, ``none`` yok."""
        return {str(t["name"]): str(t.get("impact") or "none") for t in self.relationship_types}

    @property
    def staleness_policy(self) -> StalenessPolicy:
        """Eskime kuralları (ADR-0028): ``reconciliation_rules.yaml`` → ``staleness``."""
        return StalenessPolicy.from_rules((self.reconciliation or {}).get("staleness", []))

    @property
    def relations(self) -> RelationRules:
        """İzinli ilişki kuralları; sınıf hiyerarşisiyle kalıtılır (ADR-0019)."""
        return RelationRules.from_metadata(self.relationship_rules or {}, self.hierarchy)

    def choice_list(self, table: str, element: str) -> dict[str, Any] | None:
        for ch in self.choices:
            if ch["table"] == table and ch["element"] == element:
                return ch
        return None

    def choice_aliases(self) -> dict[tuple[str, str], dict[str, str]]:
        """Eşlenen eski değerler (C1.8b, ADR-0090): (tablo, alan) → katlanmış eski değer → liste değeri. Liste dışı bir
        kaynak değeri burada varsa uzlaştırıcı liste değerine çevirir; listedeki değer kendisiyle eşlenir."""
        out: dict[tuple[str, str], dict[str, str]] = {}
        for ch in self.choices:
            m = {ascii_fold(a).strip().lower(): str(v["value"]) for v in ch["values"] for a in v.get("aliases") or []}
            if m:
                out[(ch["table"], ch["element"])] = m
        return out

    @property
    def class_map(self) -> dict[str, dict[str, Any]]:
        return {c["name"]: c for c in self.classes}

    def fields_of(self, class_name: str, *, inherited: bool = True) -> dict[str, dict[str, Any]]:
        chain = self.hierarchy.ancestors(class_name) if inherited else [class_name]
        out: dict[str, dict[str, Any]] = {}
        cmap = self.class_map
        for name in reversed(chain):
            for f in cmap[name].get("fields") or []:
                out[f["name"]] = {**f, "_table": name}
        return out


def _read(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_metadata(directory: str | Path, *, apply_change_files: bool = True) -> Metadata:
    """Temel YAML dosyalarını yükler; ardından ``changes/`` altındaki yayınlanmış değişiklik setlerini ad sırasıyla
    uygular (ADR-0015). ``apply_change_files=False``: yalnız temel dosyalar (değişiklik setinin etki analizi için)."""
    d = Path(directory)
    md = _load_base(d)
    if apply_change_files:
        from .changeset import ChangeError, apply_changes, load_change_files

        applied = []
        for name, changes in load_change_files(d / "changes"):
            try:
                md = apply_changes(md, changes)
            except ChangeError as exc:
                raise ChangeError([f"{name}: {e}" for e in exc.errors]) from None
            applied.append(name)
        md.applied_changes = tuple(applied)
    return md


def _lifecycle_os_ids(md: Metadata) -> list[str]:
    """İşletim sistemi kataloğunun bağlanabileceği yaşam sonu ürünleri (türü işletim sistemi olanlar)."""
    return [p.get("id") for p in (md.lifecycle or {}).get("products") or [] if isinstance(p, dict) and p.get("kind") == "os"]


def _load_base(d: Path) -> Metadata:
    classes = _read(d / "classes.yaml")
    sources = _read(d / "data_sources.yaml")
    return Metadata(
        classes=classes.get("classes", []),
        reference_tables=classes.get("reference_tables", []),
        relationship_types=_read(d / "relationship_types.yaml").get("relationship_types", []),
        choices=_read(d / "choices.yaml").get("choices", []),
        data_sources=sources.get("data_sources", []),
        source_roles=sources.get("source_roles", []),
        identification=_read(d / "identification_rules.yaml").get("rules", []),
        reconciliation=_read(d / "reconciliation_rules.yaml"),
        health=_read(d / "health_rules.yaml") if (d / "health_rules.yaml").exists() else {},
        relationship_rules=_read(d / "relationship_rules.yaml") if (d / "relationship_rules.yaml").exists() else {},
        verification=_read(d / "verification.yaml") if (d / "verification.yaml").exists() else {},
        change_control=_read(d / "change_control.yaml") if (d / "change_control.yaml").exists() else {},
        attestation=_read(d / "attestation.yaml") if (d / "attestation.yaml").exists() else {},
        alerts=_read(d / "alerts.yaml") if (d / "alerts.yaml").exists() else {},
        sn_sync=_read(d / "sn_sync.yaml") if (d / "sn_sync.yaml").exists() else {},
        priority=_read(d / "priority.yaml") if (d / "priority.yaml").exists() else {},
        retention=_read(d / "retention.yaml") if (d / "retention.yaml").exists() else {},
        exposure=_read(d / "exposure.yaml") if (d / "exposure.yaml").exists() else {},
        trust=_read(d / "trust.yaml") if (d / "trust.yaml").exists() else {},
        change_risk=_read(d / "change_risk.yaml") if (d / "change_risk.yaml").exists() else {},
        redundancy=_read(d / "redundancy.yaml") if (d / "redundancy.yaml").exists() else {},
        lifecycle=_read(d / "lifecycle.yaml") if (d / "lifecycle.yaml").exists() else {},
        cost=_read(d / "cost.yaml") if (d / "cost.yaml").exists() else {},
        trend=_read(d / "trend.yaml") if (d / "trend.yaml").exists() else {},
        admission=_read(d / "admission.yaml") if (d / "admission.yaml").exists() else {},
        observation=_read(d / "observation.yaml") if (d / "observation.yaml").exists() else {},
        task_model=_read(d / "task_model.yaml") if (d / "task_model.yaml").exists() else {},
        sla=_read(d / "sla.yaml") if (d / "sla.yaml").exists() else {},
        ai_governance=_read(d / "ai_governance.yaml") if (d / "ai_governance.yaml").exists() else {},
        licensing=_read(d / "licensing.yaml") if (d / "licensing.yaml").exists() else {},
        normalization=_read(d / "normalization.yaml") if (d / "normalization.yaml").exists() else {},
    )


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(md: Metadata) -> ValidationReport:
    r = ValidationReport()
    names = [c["name"] for c in md.classes]
    ref_names = {t["name"] for t in md.reference_tables}
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        r.errors.append(f"Tekrarlanan sınıf adları: {sorted(dupes)}")
    known = set(names)
    roots = [c["name"] for c in md.classes if not c.get("extends")]
    if roots != ["cmdb_ci"]:
        r.errors.append(f"Tek kök sınıf cmdb_ci olmalı; bulunan: {roots}")
    for c in md.classes:
        if not _NAME.match(c["name"]):
            r.errors.append(f"Geçersiz sınıf adı: {c['name']}")
        if c.get("extends") and c["extends"] not in known:
            r.errors.append(f"{c['name']}: üst sınıf tanımsız: {c['extends']}")
        if not c.get("label_tr"):
            r.errors.append(f"{c['name']}: label_tr zorunlu (Türkçe arayüz)")
    try:
        for n in names:
            md.hierarchy.ancestors(n)
    except ValueError as exc:
        r.errors.append(str(exc))
        return r

    for c in md.classes:
        ancestor_fields: set[str] = set()
        for a in md.hierarchy.ancestors(c["name"], include_self=False):
            ancestor_fields |= {f["name"] for f in md.class_map[a].get("fields") or []}
        seen: set[str] = set()
        for f in c.get("fields") or []:
            where = f"{c['name']}.{f.get('name')}"
            if not _ELEMENT.match(str(f.get("name", ""))):
                r.errors.append(f"{where}: geçersiz alan adı")
            if f["name"] in seen:
                r.errors.append(f"{where}: aynı sınıfta tekrar")
            seen.add(f["name"])
            if f["name"] in ancestor_fields:
                r.errors.append(f"{where}: üst sınıftaki alanı yeniden tanımlıyor")
            if f["name"] in SYSTEM_COLUMNS or f["name"] in ("sys_id", "sys_class_name", "class_attributes"):
                r.errors.append(f"{where}: sistem alanı adı kullanılamaz")
            if f.get("sensitivity", "internal") not in VALID_SENSITIVITY:
                r.errors.append(f"{where}: geçersiz hassasiyet {f.get('sensitivity')}")
            if f.get("type") not in VALID_TYPES:
                r.errors.append(f"{where}: geçersiz tip {f.get('type')}")
            if f.get("indexed") and f.get("type") in ("glide_date_time", "glide_date") \
                    and f.get("storage", "jsonb") == "jsonb":
                r.errors.append(f"{where}: tarih alanı ifade dizinine konamaz (metinden tarihe dönüşüm PostgreSQL'de "
                                "IMMUTABLE değil); kapsam sınıfla daraltılır")
            if f.get("type") == "reference" and f.get("reference") not in known | ref_names:
                r.errors.append(f"{where}: referans hedefi tanımsız: {f.get('reference')}")
            if not f.get("label_tr"):
                r.errors.append(f"{where}: label_tr zorunlu")
            if f.get("format") is not None and (f.get("format") not in FIELD_FORMATS or f.get("type") != "string"):
                r.errors.append(f"{where}: format yalnızca metin alanında ve {sorted(FIELD_FORMATS)} olabilir")
            if f.get("min") is not None and (f.get("type") not in ("integer", "decimal")
                                             or not isinstance(f.get("min"), int | float)):
                r.errors.append(f"{where}: min yalnızca sayı alanında ve sayı olabilir")
            storage = f.get("storage", "jsonb")
            if storage == "column" and c["name"] != "cmdb_ci":
                r.errors.append(f"{where}: fiziksel kolon yalnızca cmdb_ci alanları için")
            if c["name"] == "cmdb_ci" and storage != "column":
                r.errors.append(f"{where}: cmdb_ci alanları fiziksel kolon olmalı (storage: column)")
    core = [f["name"] for f in md.class_map.get("cmdb_ci", {}).get("fields") or []]
    if tuple(core) != CORE_COLUMNS:
        missing = sorted(set(CORE_COLUMNS) - set(core))
        extra = sorted(set(core) - set(CORE_COLUMNS))
        r.errors.append(f"cmdb_ci alanları DDL ile uyumsuz (eksik: {missing}, fazla: {extra}, sıra farkı olabilir)")

    # Seçim listeleri
    choice_keys = set()
    for ch in md.choices:
        key = (ch["table"], ch["element"])
        choice_keys.add(key)
        fdef = md.fields_of(ch["table"], inherited=False).get(ch["element"]) if ch["table"] in known else None
        if fdef is None:
            r.errors.append(f"Seçim listesi tanımsız alana ait: {key}")
            continue
        if not fdef.get("choice"):
            r.errors.append(f"{key}: alan choice: true değil")
        values = [str(v["value"]) for v in ch["values"]]
        if len(values) != len(set(values)):
            r.errors.append(f"{key}: tekrarlanan seçim değeri")
        if fdef.get("type") == "integer" and not all(v.lstrip("-").isdigit() for v in values):
            r.errors.append(f"{key}: integer alan için sayısal olmayan seçim değeri")
    for ch in md.choices:
        key = (ch["table"], ch["element"])
        dep = ch.get("depends_on")
        if dep:
            parent = md.choice_list(ch["table"], dep)
            if parent is None:
                r.errors.append(f"{key}: bağımlı olduğu alanın seçim listesi yok: {dep}")
                continue
            allowed = {str(v["value"]) for v in parent["values"]}
            for v in ch["values"]:
                if str(v.get("dependent_value", "")) not in allowed:
                    r.errors.append(f"{key}={v['value']}: dependent_value {dep} listesinde değil: "
                                    f"{v.get('dependent_value')}")
        elif any("dependent_value" in v for v in ch["values"]):
            r.errors.append(f"{key}: dependent_value kullanılıyor ama depends_on tanımsız")
        # Kullanımdan kaldırma ve eşlenen eski değerler (C1.8b, ADR-0090): kod değişmez; eski değer bir liste değerine
        # eşlenir, iki değere eşlenemez ve bir liste değeriyle aynı olamaz (karşılaştırma ASCII'ye katlanmış küçük harf)
        seen_alias: dict[str, str] = {}
        own = {ascii_fold(str(v["value"])).strip().lower(): str(v["value"]) for v in ch["values"]}
        for v in ch["values"]:
            if "inactive" in v and not isinstance(v["inactive"], bool):
                r.errors.append(f"{key}={v['value']}: inactive true/false olmalı")
            if "sequence" in v and not (isinstance(v["sequence"], int) and not isinstance(v["sequence"], bool)
                                        and 0 <= v["sequence"] <= 100000):
                r.errors.append(f"{key}={v['value']}: sequence 0–100000 arası tam sayı olmalı")
            aliases = v.get("aliases")
            if aliases is None:
                continue
            if not (isinstance(aliases, list) and len(aliases) <= MAX_CHOICE_ALIASES
                    and all(isinstance(a, str) and 1 <= len(a.strip()) <= 255 for a in aliases)):
                r.errors.append(f"{key}={v['value']}: aliases en çok {MAX_CHOICE_ALIASES} metin (1–255 karakter) olmalı")
                continue
            for a in aliases:
                k = ascii_fold(a).strip().lower()
                if own.get(k, str(v["value"])) != str(v["value"]):
                    r.errors.append(f"{key}={v['value']}: eski değer '{a}' listedeki başka bir değerle aynı")
                elif seen_alias.setdefault(k, str(v["value"])) != str(v["value"]):
                    r.errors.append(f"{key}: eski değer '{a}' iki ayrı değere eşlenmiş")
        for v in ch["values"]:
            for element, legacy in (v.get("legacy") or {}).items():
                target = md.choice_list(ch["table"], element)
                if target is None:
                    r.errors.append(f"{key}={v['value']}: eski alan eşlemesi seçim listesi olmayan alana: {element}")
                elif str(legacy) not in {str(x["value"]) for x in target["values"]}:
                    r.errors.append(f"{key}={v['value']}: {element} için tanımsız değer: {legacy}")
    for c in md.classes:
        for f in c.get("fields") or []:
            if f.get("choice") and (c["name"], f["name"]) not in choice_keys:
                r.warnings.append(f"{c['name']}.{f['name']}: choice alanı için seçim listesi yok")

    # İlişki tipleri
    rel_names = [t["name"] for t in md.relationship_types]
    if len(rel_names) != len(set(rel_names)):
        r.errors.append("Tekrarlanan ilişki tipi")
    for t in rel_names:
        if not re.fullmatch(r"[^:]+::[^:]+", t):
            r.errors.append(f"İlişki tipi 'ebeveyn::çocuk' biçiminde olmalı: {t}")
    for t in md.relationship_types:
        if t.get("impact") not in IMPACT_DIRECTIONS:
            r.errors.append(f"{t['name']}: impact parent, child veya none olmalı (ADR-0030)")

    # İzinli ilişki kuralları (ADR-0019)
    rr = md.relationship_rules or {}
    if rr.get("enforcement", "warn") not in ENFORCEMENT_MODES:
        r.errors.append(f"ilişki kuralları: geçersiz zorlama kipi {rr.get('enforcement')} "
                        f"(izinli: {', '.join(ENFORCEMENT_MODES)})")
    seen_rules: set[tuple[str, str, str]] = set()
    for rule in rr.get("rules") or []:
        triple = (str(rule.get("parent")), str(rule.get("type")), str(rule.get("child")))
        where = f"ilişki kuralı[{triple[0]} --{triple[1]}--> {triple[2]}]"
        if triple in seen_rules:
            r.errors.append(f"{where}: tekrarlanan kural")
        seen_rules.add(triple)
        for side in (triple[0], triple[2]):
            if side not in known:
                r.errors.append(f"{where}: sınıf tanımsız: {side}")
        if triple[1] not in rel_names:
            r.errors.append(f"{where}: ilişki tipi tanımsız")

    # Kaynak rolleri ve veri kaynakları (ADR-0009)
    sources = [s["name"] for s in md.data_sources]
    role_names = [r["name"] for r in md.source_roles]
    if len(sources) != len(set(sources)):
        r.errors.append("Tekrarlanan veri kaynağı")
    if len(role_names) != len(set(role_names)):
        r.errors.append("Tekrarlanan kaynak rolü")
    if set(sources) & set(role_names) - {"Manual"}:
        r.errors.append(f"Veri kaynağı ve rol adı çakışıyor: {sorted(set(sources) & set(role_names) - {'Manual'})}")
    for s in md.data_sources:
        if s.get("role") not in role_names:
            r.errors.append(f"{s['name']}: tanımsız kaynak rolü {s.get('role')}")
        if "kind" in s:
            r.errors.append(f"{s['name']}: kind veri kaynağında değil rolde tanımlanır")
        if s.get("schedule") is not None:  # ADR-0021 §4: çalıştırıcı zamanlaması
            try:
                CronSchedule.parse(s["schedule"])
            except CronError as exc:
                r.errors.append(f"{s['name']}: zamanlama geçersiz: {exc}")
            if not s.get("connector"):
                r.errors.append(f"{s['name']}: bağlayıcısı olmayan kaynağa zamanlama verilemez")
    try:
        r.errors.extend(md.sources.validate())
    except SourceRegistryError as exc:
        r.errors.append(str(exc))
    role_set = set(role_names)

    # Sağlık kuralları (F1-09)
    health = md.health or {}
    weights = health.get("weights") or {}
    if weights and (set(weights) != {"completeness", "correctness", "compliance", "coverage"}
                    or sum(weights.values()) != 100):
        r.errors.append("sağlık: ağırlıklar dört boyut için tanımlı olmalı ve toplamı 100 olmalı")
    for rule in health.get("completeness", []):
        cls = rule.get("applies_to")
        if cls not in known:
            r.errors.append(f"sağlık[{cls}]: sınıf tanımsız")
            continue
        fields_ = md.fields_of(cls)
        for name in [*rule.get("required", []), *rule.get("recommended", [])]:
            if name not in fields_:
                r.errors.append(f"sağlık[{cls}]: alan tanımsız: {name}")
            elif fields_[name].get("deprecated"):
                r.warnings.append(f"sağlık[{cls}]: kullanımdan kaldırılmış alan: {name}")
    for name in (health.get("compliance") or {}).get("governance_fields", []):
        if name not in md.fields_of("cmdb_ci"):
            r.errors.append(f"sağlık: yönetişim alanı tanımsız: {name}")
    cov = (health.get("coverage") or {}).get("applies_to")
    if cov and cov not in known:
        r.errors.append(f"sağlık: kapsam sınıfı tanımsız: {cov}")

    # Tanımlama kuralları
    applies = [i["applies_to"] for i in md.identification]
    if len(applies) != len(set(applies)):
        r.errors.append("Bir sınıf için birden fazla tanımlama kuralı")
    for rule in md.identification:
        where = f"tanımlama[{rule['applies_to']}]"
        if rule["applies_to"] not in known:
            r.errors.append(f"{where}: sınıf tanımsız")
        prios = [e["priority"] for e in rule["entries"]]
        if len(prios) != len(set(prios)):
            r.errors.append(f"{where}: tekrarlanan öncelik")
        if any(type(p) is not int or not 1 <= p <= 9999 for p in prios):
            r.errors.append(f"{where}: öncelik 1–9999 arasında tamsayı olmalı")
        cls_fields = md.fields_of(rule["applies_to"]) if rule["applies_to"] in known else {}
        for e in rule["entries"]:
            for a in e["attributes"]:
                if a not in ATTRIBUTE_KEY_TYPES:
                    r.errors.append(f"{where}: desteklenmeyen öznitelik {a}")
                elif str(ATTRIBUTE_KEY_TYPES[a] or "").startswith("attr:") and a not in cls_fields:
                    r.errors.append(f"{where}: sınıf anahtarı '{a}' bu sınıfta veya atalarında tanımlı değil")
        if not rule.get("independent", True) and not (rule.get("parent_relation") or rule.get("parent_reference")):
            r.errors.append(f"{where}: bağımlı kural üst bağlam ister (parent_relation veya parent_reference)")
        if rule.get("class_scoped") and rule.get("independent", True):
            r.errors.append(f"{where}: class_scoped yalnızca bağımlı kuralda anlamlıdır")
        rel = (rule.get("parent_relation") or {}).get("type")
        if rel and rel not in rel_names:
            r.errors.append(f"{where}: ilişki tipi tanımsız {rel}")
        parent_cls = (rule.get("parent_relation") or {}).get("parent_class")
        if parent_cls and parent_cls not in known:
            r.errors.append(f"{where}: üst sınıf tanımsız {parent_cls}")
        ref = rule.get("parent_reference")
        if ref and (cls_fields.get(ref) or {}).get("type") != "reference":
            r.errors.append(f"{where}: parent_reference '{ref}' bu sınıfta referans alanı değil")

    # Uzlaştırma
    rec = md.reconciliation
    role_kind = {x["name"]: x.get("kind") for x in md.source_roles}
    role_writes = {x["name"]: bool(x.get("ci_attribute_source", True)) for x in md.source_roles}
    governance = set(rec.get("governance_attributes") or [])
    root_fields = set(md.fields_of("cmdb_ci")) if "cmdb_ci" in known else set()
    for a in sorted(governance - root_fields):
        r.errors.append(f"uzlaştırma: yönetişim alanı cmdb_ci'da tanımsız: {a}")
    for idx, rule in enumerate(rec.get("rules", [])):
        cls = rule.get("applies_to")
        where = f"uzlaştırma[{idx}:{cls}]"
        if cls not in known:
            r.errors.append(f"{where}: sınıf tanımsız")
            continue
        attrs = rule.get("attributes", "*")
        if attrs == "*":
            if cls != "cmdb_ci":
                r.errors.append(f"{where}: '*' kök dışı sınıfta yönetişim kurallarını gölgeler; alanları listeleyin")
        else:
            available = set(md.fields_of(cls))
            for a in attrs:
                if a not in available:
                    r.errors.append(f"{where}: '{a}' bu sınıfta veya atalarında yok")
        for role, prio in (rule.get("priorities") or {}).items():
            if role not in role_set:
                hint = " (ürün/veri kaynağı adı değil, kaynak rolü yazılır)" if role in sources else ""
                r.errors.append(f"{where}: kaynak rolü tanımsız {role}{hint}")
            elif not role_writes.get(role, True):
                r.errors.append(f"{where}: {role} rolü CI özniteliği yazmaz; uzlaştırma kuralında yer alamaz")
            if not isinstance(prio, int) or isinstance(prio, bool) or prio <= 0:
                r.errors.append(f"{where}: öncelik pozitif tam sayı olmalı ({role})")
        # Kural 5: keşif araçları yönetişim alanlarını ezemez (hiçbir sınıfta)
        covered = set(governance) if attrs == "*" else governance & set(attrs)
        intruders = sorted(role for role in (rule.get("priorities") or {})
                           if role_kind.get(role) not in GOVERNANCE_WRITER_KINDS and role in role_set)
        if covered and intruders:
            r.errors.append(f"{where}: {', '.join(intruders)} yönetişim alanlarını yazamaz ({', '.join(sorted(covered))}); "
                            "kural 5")
    for d in rec.get("data_refresh", []):
        if d["applies_to"] not in known or d.get("role") not in role_set:
            r.errors.append(f"Veri tazeleme kuralı geçersiz: {d}")
        if float(d["effective_days"]) <= 0:
            r.errors.append(f"Veri tazeleme süresi pozitif olmalı: {d}")
    r.errors.extend(validate_staleness(rec.get("staleness", []), md.hierarchy))
    r.errors.extend(validate_change_control(
        md.change_control, roles=role_set, hierarchy=md.hierarchy, fields_of=md.fields_of,
        products=sorted(_product_words(md))))

    r.errors.extend(validate_attestation(md.attestation, hierarchy=md.hierarchy, fields_of=md.fields_of,
                                         choice_values=_choice_values_of(md), products=sorted(_product_words(md))))
    r.errors.extend(validate_alerts(md.alerts, products=sorted(_product_words(md))))
    r.errors.extend(validate_retention(md.retention))
    r.errors.extend(validate_priority(md.priority, hierarchy=md.hierarchy, fields_of=md.fields_of,
                                      products=sorted(_product_words(md))))
    _reg = md.sources
    r.errors.extend(validate_exposure(md.exposure, roles=_reg.roles, products=sorted(_product_words(md)),
                                      posture_roles=lambda name: _reg.roles[name].posture_source))
    r.errors.extend(validate_trust(md.trust, fields={f["name"] for c in md.classes for f in c.get("fields") or []}))
    r.errors.extend(validate_change_risk(md.change_risk))
    r.errors.extend(validate_redundancy(md.redundancy, hierarchy=md.hierarchy))
    r.errors.extend(validate_lifecycle(md.lifecycle, hierarchy=md.hierarchy, fields_of=md.fields_of))
    r.errors.extend(validate_normalization(md.normalization, lifecycle_ids=_lifecycle_os_ids(md)))
    r.errors.extend(validate_cost(md.cost, hierarchy=md.hierarchy))
    r.errors.extend(validate_trend(md.trend))
    r.errors.extend(validate_admission(md.admission, hierarchy=md.hierarchy, fields_of=md.fields_of,
                                       roles=[x["name"] for x in md.source_roles], products=sorted(_product_words(md))))
    r.errors.extend(validate_observation(md.observation, roles=[x["name"] for x in md.source_roles]))
    r.errors.extend(validate_task_model(md.task_model))
    if not any(e.startswith("task_model") for e in r.errors):
        r.errors.extend(validate_sla(md.sla, md.tasks))
    r.errors.extend(validate_ai_governance(md.ai_governance))
    r.errors.extend(validate_licensing(md.licensing, hierarchy=md.hierarchy))
    r.errors.extend(validate_sn_sync(md.sn_sync, classes=set(md.class_map),
                                     fields={f["name"] for c in md.classes for f in c.get("fields") or []},
                                     data_sources={d["name"]: d.get("role") for d in md.data_sources}))
    if not r.errors:
        r.errors.extend(validate_verification(md))
    return r


def _choice_values_of(md: Metadata) -> Callable[[str], list[str] | None]:
    """cmdb_ci seçim listesinin değerleri (sahiplik onayı koşulu doğrulaması; panelden politika düzenlemesi de kullanır)."""
    def values(element: str) -> list[str] | None:
        ch = md.choice_list("cmdb_ci", element)
        return [str(v["value"]) for v in ch["values"]] if ch else None
    return values


def _product_words(md: Metadata) -> set[str]:
    """Kurallarda geçmemesi gereken ürün ve veri kaynağı adları (kural 8). Elle giriş ve platform kaynakları hariç."""
    kinds = {r["name"]: r.get("kind") for r in md.source_roles}
    out: set[str] = set()
    for s in md.data_sources:
        if kinds.get(s.get("role")) in ("manual", "platform"):
            continue
        out.add(str(s["name"]))
        vendor = (s.get("product") or {}).get("vendor")
        if vendor:
            out.add(str(vendor))
    return out


#: Kural 5: yönetişim alanlarını (``governance_attributes``) yazabilen rol türleri. Keşif, izleme ve güvenlik yazamaz.
#: Hazırlama (talep ve otomasyon) yazar: sahip, maliyet merkezi, ortam ve kurulum durumu talepte doğar (ADR-0052).
GOVERNANCE_WRITER_KINDS = frozenset({"manual", "itsm", "provisioning", "platform"})

#: Etki yönleri (ADR-0030): ilişkide hangi uç diğerine bağımlıdır
IMPACT_DIRECTIONS = ("parent", "child", "none")

VERIFICATION_KINDS = ("classes", "fields", "choices", "relationship_types", "relationship_rules", "identification")
VERDICTS = {"confirmed": "Belgeyle doğrulandı", "corrected": "Belgeye göre düzeltildi",
            "removed": "Belgede yok; modelden çıkarıldı", "partial": "Kısmen doğrulandı",
            "not_found": "Belgede bulunamadı", "evren": "Evren tanımı"}
#: Bu sonuçlarda öğe artık ServiceNow'dan doğrulanacak sayılmaz (verify işareti kalkar).
SETTLED_VERDICTS = frozenset({"confirmed", "corrected", "removed", "evren"})
SOURCE_KINDS = {"resmi": "ServiceNow belgesi", "topluluk": "ServiceNow topluluğu", "ucuncu": "Üçüncü taraf"}


def _verification_keys(md: Metadata) -> dict[str, set[str]]:
    """Doğrulanabilir her öğenin anahtarı, türüne göre (verify işaretli olsun olmasın)."""
    return {
        "classes": {c["name"] for c in md.classes},
        "fields": {f"{c['name']}.{f['name']}" for c in md.classes for f in c.get("fields") or []},
        "choices": {f"{ch['table']}.{ch['element']}" for ch in md.choices},
        "relationship_types": {t["name"] for t in md.relationship_types},
        "relationship_rules": {f"{r['parent']} --{r['type']}--> {r['child']}"
                               for r in (md.relationship_rules or {}).get("rules") or []},
        "identification": {i["applies_to"] for i in md.identification},
    }


def validate_verification(md: Metadata) -> list[str]:
    """Kanıt defteri ile verify işaretleri tutarlı mı? Belgeyle sonuçlanan öğede işaret kalmaz; kısmi veya
    bulunamayan öğede işaret durur; her kayıt var olan bir öğeye ve tanımlı bir kaynağa bağlıdır."""
    doc = md.verification or {}
    if not doc:
        return []
    errors: list[str] = []
    sources = doc.get("sources") or {}
    for sid, src in sources.items():
        if not str(src.get("url", "")).startswith("https://"):
            errors.append(f"doğrulama kaynağı {sid}: https adresi zorunlu")
        if src.get("kind") not in SOURCE_KINDS:
            errors.append(f"doğrulama kaynağı {sid}: tür {', '.join(SOURCE_KINDS)} olmalı")
    keys = _verification_keys(md)
    flagged = {k: set(v) for k, v in verification_backlog(md).items()}
    seen: set[tuple[str, str]] = set()
    for item in doc.get("items") or []:
        kind, key, verdict = item.get("kind"), str(item.get("key")), item.get("verdict")
        where = f"doğrulama[{kind}:{key}]"
        if kind not in VERIFICATION_KINDS:
            errors.append(f"{where}: geçersiz tür")
            continue
        if (kind, key) in seen:
            errors.append(f"{where}: tekrarlanan kayıt")
        seen.add((kind, key))
        if verdict == "removed":
            if key in keys[kind]:
                errors.append(f"{where}: kaldırıldı deniyor ama metadata'da duruyor")
            if not item.get("sources"):
                errors.append(f"{where}: kaynak zorunlu")
            continue
        if key not in keys[kind]:
            errors.append(f"{where}: metadata'da böyle bir öğe yok")
            continue
        if verdict not in VERDICTS:
            errors.append(f"{where}: geçersiz sonuç {verdict}")
            continue
        refs = item.get("sources") or []
        if verdict != "evren" and verdict != "not_found" and not refs:
            errors.append(f"{where}: kaynak zorunlu")
        for ref in refs:
            if ref not in sources:
                errors.append(f"{where}: tanımsız kaynak {ref}")
        if verdict in SETTLED_VERDICTS and key in flagged[kind]:
            errors.append(f"{where}: belgeyle sonuçlandı ama hâlâ verify: true")
        if verdict not in SETTLED_VERDICTS and key not in flagged[kind]:
            errors.append(f"{where}: {VERDICTS[verdict].lower()}; verify: true kalmalı")
    for kind, flagged_keys in flagged.items():
        for key in sorted(flagged_keys - {k for t, k in seen if t == kind}):
            errors.append(f"doğrulama[{kind}:{key}]: verify: true ama kanıt defterinde kaydı yok")
    return errors


def verification_backlog(md: Metadata) -> dict[str, list[str]]:
    """ServiceNow örneğinden doğrulanacak öğeler (``verify: true``), türe göre (F0-07).

    Kurum örneği salt okunur dışa aktarıldığında (``tools/sn_metadata_export.py``) bu liste kapanır.
    """
    out: dict[str, list[str]] = {"classes": [], "fields": [], "choices": [], "relationship_types": [],
                                 "relationship_rules": [], "identification": []}
    for c in md.classes:
        if c.get("verify"):
            out["classes"].append(c["name"])
        out["fields"] += [f"{c['name']}.{f['name']}" for f in c.get("fields") or [] if f.get("verify")]
    out["choices"] = [f"{ch['table']}.{ch['element']}" for ch in md.choices if ch.get("verify")]
    out["relationship_types"] = [t["name"] for t in md.relationship_types if t.get("verify")]
    out["relationship_rules"] = [f"{r['parent']} --{r['type']}--> {r['child']}"
                                 for r in (md.relationship_rules or {}).get("rules") or [] if r.get("verify")]
    out["identification"] = [i["applies_to"] for i in md.identification if i.get("verify")]
    return out


# ---------------------------------------------------------------------------
# SQL üretimi
# ---------------------------------------------------------------------------


def _q(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _arr(values: Iterable[str] | None) -> str:
    if values is None:
        return "NULL"
    return "ARRAY[" + ", ".join(_q(v) for v in values) + "]::text[]"


def _partition_name(source: str) -> str:
    return "source_record_" + re.sub(r"[^a-z0-9]+", "_", source.lower()).strip("_")


def generate_seed_sql(md: Metadata) -> str:
    report = validate(md)
    if not report.ok:
        raise ValueError("Metadata doğrulaması başarısız:\n- " + "\n- ".join(report.errors))
    # Literaller _q ile tek tırnak çiftlenerek yazılır; bu yalnız standard_conforming_strings açıkken doğrudur.
    # Sunucu ayarına bırakılmaz (D1.3, ADR-0097).
    out: list[str] = ["-- Bu dosya tools/load_metadata.py tarafından üretilir. Elle düzenlemeyin.", "BEGIN;",
                      "SET LOCAL standard_conforming_strings = on;",
                      "SET LOCAL client_min_messages = warning;", "SET CONSTRAINTS ALL DEFERRED;"]

    out.append("\n-- Kaynak rolleri (ADR-0009)")
    roles = {r["name"]: r for r in md.source_roles}
    for role in md.source_roles:
        out.append(
            "INSERT INTO meta.source_role (name, label_tr, kind, ci_attribute_source, description) VALUES "
            f"({_q(role['name'])}, {_q(role['label_tr'])}, {_q(role['kind'])}, "
            f"{_q(bool(role.get('ci_attribute_source', True)))}, {_q(role.get('description_tr'))}) "
            "ON CONFLICT (name) DO UPDATE SET label_tr = EXCLUDED.label_tr, kind = EXCLUDED.kind, "
            "ci_attribute_source = EXCLUDED.ci_attribute_source, description = EXCLUDED.description;"
        )

    out.append("\n-- Veri kaynakları ve kaynak kaydı bölümleri")
    for s in md.data_sources:
        role = roles[s["role"]]
        product = json.dumps(s.get("product") or {}, ensure_ascii=False, sort_keys=True)
        out.append(
            "INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle, product, connector, "
            "schedule, ci_attribute_source, notes) VALUES "
            f"({_q(s['name'])}, {_q(s['label_tr'])}, {_q(role['kind'])}, {_q(s['role'])}, {int(s.get('role_rank', 1))}, "
            f"{_q(s.get('lifecycle', 'active'))}, {_q(product)}::jsonb, {_q(s.get('connector'))}, {_q(s.get('schedule'))}, "
            f"{_q(bool(role.get('ci_attribute_source', True)))}, {_q(s.get('open_question'))}) "
            "ON CONFLICT (name) DO UPDATE SET label_tr = EXCLUDED.label_tr, kind = EXCLUDED.kind, role = EXCLUDED.role, "
            "role_rank = EXCLUDED.role_rank, lifecycle = EXCLUDED.lifecycle, product = EXCLUDED.product, "
            "connector = EXCLUDED.connector, schedule = EXCLUDED.schedule, "
            "ci_attribute_source = EXCLUDED.ci_attribute_source, notes = EXCLUDED.notes;"
        )
        out.append(f"CREATE TABLE IF NOT EXISTS ingest.{_partition_name(s['name'])} PARTITION OF ingest.source_record "
                   f"FOR VALUES IN ({_q(s['name'])});")

    out.append("\n-- Sınıflar ve referans tabloları (sys_db_object)")
    for c in md.classes:
        out.append(
            "INSERT INTO meta.sys_db_object (sys_id, name, label, label_tr, super_class, is_cmdb_class, verify_against_sn) "
            f"VALUES ({_q(sys_id_for('sys_db_object', c['name']))}, {_q(c['name'])}, {_q(c['label'])}, {_q(c['label_tr'])}, "
            f"{_q(c.get('extends'))}, true, {_q(bool(c.get('verify')))}) "
            "ON CONFLICT (name) DO UPDATE SET label = EXCLUDED.label, label_tr = EXCLUDED.label_tr, "
            "super_class = EXCLUDED.super_class, verify_against_sn = EXCLUDED.verify_against_sn;"
        )
    for t in md.reference_tables:
        out.append(
            "INSERT INTO meta.sys_db_object (sys_id, name, label, label_tr, is_cmdb_class) "
            f"VALUES ({_q(sys_id_for('sys_db_object', t['name']))}, {_q(t['name'])}, {_q(t['name'])}, {_q(t['label_tr'])}, false) "
            "ON CONFLICT (name) DO UPDATE SET label_tr = EXCLUDED.label_tr;"
        )

    out.append("\n-- Kalıtım kapanışı")
    out.append("DELETE FROM meta.class_closure;")
    pairs = []
    for c in md.classes:
        for depth, ancestor in enumerate(md.hierarchy.ancestors(c["name"])):
            pairs.append(f"({_q(ancestor)}, {_q(c['name'])}, {depth})")
    out.append("INSERT INTO meta.class_closure (ancestor, descendant, depth) VALUES\n  " + ",\n  ".join(pairs) + ";")

    out.append("\n-- Alan sözlüğü (sys_dictionary)")
    for c in md.classes:
        for f in c.get("fields") or []:
            out.append(
                "INSERT INTO meta.sys_dictionary (sys_id, name, element, column_label, label_tr, internal_type, max_length, "
                "reference, is_choice, storage, indexed, sensitivity, verify_against_sn) VALUES ("
                f"{_q(sys_id_for('sys_dictionary', c['name'], f['name']))}, {_q(c['name'])}, {_q(f['name'])}, "
                f"{_q(f.get('label', f['label_tr']))}, {_q(f['label_tr'])}, {_q(f['type'])}, {_q(f.get('max_length'))}, "
                f"{_q(f.get('reference'))}, {_q(bool(f.get('choice')))}, {_q(f.get('storage', 'jsonb'))}, "
                f"{_q(bool(f.get('indexed')))}, {_q(f.get('sensitivity', 'internal'))}, {_q(bool(f.get('verify')))}) "
                "ON CONFLICT (name, element) DO UPDATE SET label_tr = EXCLUDED.label_tr, internal_type = EXCLUDED.internal_type, "
                "max_length = EXCLUDED.max_length, reference = EXCLUDED.reference, is_choice = EXCLUDED.is_choice, "
                "storage = EXCLUDED.storage, indexed = EXCLUDED.indexed, sensitivity = EXCLUDED.sensitivity, "
                "verify_against_sn = EXCLUDED.verify_against_sn;"
            )

    out.append("\n-- Seçim listeleri (sys_choice)")
    for ch in md.choices:
        for seq, v in enumerate(ch["values"]):
            dep = v.get("dependent_value")
            out.append(
                "INSERT INTO meta.sys_choice (sys_id, name, element, value, label, label_tr, sequence, dependent_value, "
                "inactive) "
                f"VALUES ({_q(sys_id_for('sys_choice', ch['table'], ch['element'], str(v['value'])))}, "
                f"{_q(ch['table'])}, {_q(ch['element'])}, {_q(str(v['value']))}, {_q(v['label'])}, "
                f"{_q(v['label_tr'])}, {int(v.get('sequence', (seq + 1) * 10))}, {_q(None if dep is None else str(dep))}, "
                f"{_q(bool(v.get('inactive')))}) "
                "ON CONFLICT (name, element, value) DO UPDATE SET label = EXCLUDED.label, label_tr = EXCLUDED.label_tr, "
                "sequence = EXCLUDED.sequence, dependent_value = EXCLUDED.dependent_value, inactive = EXCLUDED.inactive;"
            )

    out.append("\n-- İlişki tipleri")
    for t in md.relationship_types:
        parent, child = t["name"].split("::", 1)
        out.append(
            "INSERT INTO cmdb.cmdb_rel_type (sys_id, name, parent_descriptor, child_descriptor, label_tr) VALUES ("
            f"{_q(sys_id_for('cmdb_rel_type', t['name']))}, {_q(t['name'])}, {_q(parent)}, {_q(child)}, {_q(t.get('label_tr'))}) "
            "ON CONFLICT (name) DO UPDATE SET label_tr = EXCLUDED.label_tr;"
        )

    out.append("\n-- İzinli ilişki kuralları (ADR-0019)")
    out.append("DELETE FROM meta.cmdb_rel_rule;")
    for rule in (md.relationship_rules or {}).get("rules") or []:
        out.append(
            "INSERT INTO meta.cmdb_rel_rule (sys_id, parent_class, rel_type, child_class, description, "
            "verify_against_sn) VALUES ("
            f"{_q(sys_id_for('cmdb_rel_rule', rule['parent'], rule['type'], rule['child']))}, {_q(rule['parent'])}, "
            f"{_q(rule['type'])}, {_q(rule['child'])}, {_q(rule.get('description'))}, {_q(bool(rule.get('verify')))});"
        )

    out.append("\n-- Tanımlama kuralları")
    for rule in md.identification:
        ident = sys_id_for("cmdb_identifier", rule["applies_to"])
        dependency = rule.get("parent_relation") or ({"parent_reference": rule["parent_reference"]}
                                                     if rule.get("parent_reference") else None)
        if dependency is not None and rule.get("class_scoped"):
            dependency = {**dependency, "class_scoped": True}
        dep_sql = "NULL" if dependency is None else f"{_q(_json(dependency))}::jsonb"
        out.append(
            "INSERT INTO meta.cmdb_identifier (sys_id, applies_to, independent, description, dependency) VALUES ("
            f"{_q(ident)}, {_q(rule['applies_to'])}, {_q(bool(rule.get('independent', True)))}, "
            f"{_q(rule.get('description'))}, {dep_sql}) "
            "ON CONFLICT (applies_to) DO UPDATE SET independent = EXCLUDED.independent, "
            "description = EXCLUDED.description, dependency = EXCLUDED.dependency;"
        )
        out.append(f"DELETE FROM meta.cmdb_identifier_entry WHERE identifier = {_q(ident)};")
        for e in rule["entries"]:
            out.append(
                "INSERT INTO meta.cmdb_identifier_entry (sys_id, identifier, priority, search_table, attributes, evren_extension) "
                f"VALUES ({_q(sys_id_for('cmdb_identifier_entry', rule['applies_to'], str(e['priority'])))}, {_q(ident)}, "
                f"{int(e['priority'])}, {_q(e.get('search_table'))}, {_arr(e['attributes'])}, {_q(bool(e.get('evren_extension')))});"
            )

    out.append("\n-- Uzlaştırma, veri tazeleme ve eskime kuralları")
    out.append("DELETE FROM meta.cmdb_reconciliation_definition;")
    rec = md.reconciliation
    for idx, rule in enumerate(rec.get("rules", [])):
        attrs = None if rule.get("attributes", "*") == "*" else list(rule["attributes"])
        for role, prio in rule["priorities"].items():
            out.append(
                "INSERT INTO meta.cmdb_reconciliation_definition (sys_id, applies_to, role, priority, attributes, description) "
                f"VALUES ({_q(sys_id_for('recon', str(idx), rule['applies_to'], role))}, {_q(rule['applies_to'])}, {_q(role)}, "
                f"{prio}, {_arr(attrs)}, {_q(rule.get('description'))});"
            )
    out.append("DELETE FROM meta.cmdb_datasource_refresh;")
    for d in rec.get("data_refresh", []):
        out.append(
            "INSERT INTO meta.cmdb_datasource_refresh (applies_to, role, effective_duration) VALUES ("
            f"{_q(d['applies_to'])}, {_q(d['role'])}, interval {_q(str(d['effective_days']) + ' days')});"
        )
    out.append("\n-- ServiceNow replikası kapsamı (ADR-0042): yalnızca ilk kez eklenir; panelden açma/kapama korunur")
    for sc in (md.sn_sync or {}).get("classes", []):
        out.append(
            "INSERT INTO sync.sn_sync_scope (sys_class_name, enabled, include_descendants, notes) VALUES ("
            f"{_q(sc['name'])}, {_q(bool(sc.get('enabled', True)))}, {_q(bool(sc.get('include_descendants', True)))}, "
            f"{_q(sc.get('notes'))}) ON CONFLICT (sys_class_name) DO NOTHING;")
    out.append("DELETE FROM meta.cmdb_staleness_rule;")
    for s in rec.get("staleness", []):
        out.append(
            "INSERT INTO meta.cmdb_staleness_rule (applies_to, stale_after, absent_candidate_after, require_all_sources_absent) "
            f"VALUES ({_q(s['applies_to'])}, interval {_q(str(s['stale_after_days']) + ' days')}, "
            f"interval {_q(str(s['absent_candidate_after_days']) + ' days')}, {_q(bool(s.get('require_all_sources_absent', True)))});"
        )

    out.append("\n-- JSONB ifade indeksleri (indexed: true)")
    for c in md.classes:
        for f in c.get("fields") or []:
            if f.get("indexed") and f.get("storage", "jsonb") == "jsonb":
                expr = jsonb_expression(f["name"], f["type"], alias="")
                out.append(f"CREATE INDEX IF NOT EXISTS cmdb_ci_attr_{f['name']} ON cmdb.cmdb_ci ({expr}) "
                           f"WHERE class_attributes ? {_q(f['name'])};")

    out.append("\n-- ServiceNow tablo adlarıyla sınıf görünümleri (sn şeması)")
    for c in md.classes:
        name = c["name"]
        classes = sorted(md.hierarchy.descendants(name))
        columns = ["c.sys_id", "c.sys_class_name"] + [f'c."{col}"' for col in CORE_COLUMNS]
        for element, fdef in md.fields_of(name).items():
            if fdef.get("storage", "jsonb") == "jsonb":
                columns.append(f'{jsonb_expression(element, fdef["type"])} AS "{element}"')
        columns += [f"c.{col}" for col in SYSTEM_COLUMNS]
        out.append(f'DROP VIEW IF EXISTS sn."{name}" CASCADE;')
        out.append(
            f'CREATE VIEW sn."{name}" AS SELECT {", ".join(columns)} FROM cmdb.cmdb_ci c '
            f"WHERE c.sys_class_name = ANY ({_arr(classes)});"
        )
        out.append(f'COMMENT ON VIEW sn."{name}" IS {_q(c["label_tr"] + " — " + c["label"])};')

    out.append("\n-- Saklama ve arşiv politikası (A1.2, ADR-0058; göç 0057 uygulanmışsa)")
    pol = md.retention_policy
    rows = []
    for t in pol.tables.values():
        rows.append(f"INSERT INTO meta.retention_policy (tbl, online_months, online_days, archive_years, personal_data, "
                    f"purpose, legal_basis, months_ahead) VALUES ({_q(t.table)}, {t.online_months}, {t.online_days}, "
                    f"{t.archive_years}, {_q(t.personal_data)}, {_q(t.purpose)}, {_q(t.legal_basis)}, {pol.months_ahead}) "
                    "ON CONFLICT (tbl) DO UPDATE SET online_months = EXCLUDED.online_months, online_days = "
                    "EXCLUDED.online_days, archive_years = EXCLUDED.archive_years, personal_data = EXCLUDED.personal_data, "
                    "purpose = EXCLUDED.purpose, legal_basis = EXCLUDED.legal_basis, months_ahead = EXCLUDED.months_ahead, "
                    "updated_at = now();")
    out.append("DO $$ BEGIN IF to_regclass('meta.retention_policy') IS NOT NULL THEN\n" + "\n".join(rows)
               + "\nEND IF; END $$;")

    out.append("\n-- Yeni görünümlere okuma yetkisi (0003_security.sql rolleri varsa)")
    out.append("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'evren_readonly') THEN "
               "GRANT SELECT ON ALL TABLES IN SCHEMA sn TO evren_readonly, evren_auditor_ro; END IF; END $$;")
    out.append("COMMIT;")
    return "\n".join(out) + "\n"


_CORE_TYPES = {
    "operational_status": "integer", "install_status": "integer", "first_discovered": "glide_date_time",
    "last_discovered": "glide_date_time", "install_date": "glide_date_time", "warranty_expiration": "glide_date",
    "attested": "boolean", "attested_date": "glide_date_time",
}


def metadata_field_resolver(md: Metadata, class_name: str, alias: str = "c"):
    """Encoded query derleyicisi için sözlük tabanlı alan çözümleyici.

    Yalnızca sınıfın (ve atalarının) sözlükte tanımlı alanları ile sistem alanları
    sorgulanabilir; bilinmeyen alan ``QueryError`` üretir (alan adı SQL'e asla ham girmez).
    """
    from .encoded_query import FieldRef, QueryError

    fields = md.fields_of(class_name)

    def resolve(name: str) -> FieldRef:
        if name == "sys_class_name":
            return FieldRef(f"{alias}.sys_class_name", "sys_class_name")
        if name == "sys_id":
            return FieldRef(f"{alias}.sys_id", "string")
        if name in ("sys_created_on", "sys_updated_on"):
            return FieldRef(f"{alias}.{name}", "glide_date_time")
        if name in ("sys_created_by", "sys_updated_by"):
            return FieldRef(f"{alias}.{name}", "string")
        if name == "sys_mod_count":
            return FieldRef(f"{alias}.sys_mod_count", "integer")
        fdef = fields.get(name)
        if fdef is None:
            raise QueryError(f"{class_name} sınıfında '{name}' alanı yok")
        if fdef.get("storage", "jsonb") == "column":
            return FieldRef(f'{alias}."{name}"', _CORE_TYPES.get(name, fdef["type"]))
        return FieldRef(jsonb_expression(name, fdef["type"], alias), fdef["type"])

    return resolve


def _json(value: Mapping[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)
