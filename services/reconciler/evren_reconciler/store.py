"""Uzlaştırıcı deposu — golden record'un TEK yazarı (F0-10, CLAUDE.md kural 1).

Her kaynak kaydı kendi veritabanı işleminde işlenir:

1. **Değişim süzgeci:** normalleştirilmiş içerik özeti aynıysa yalnızca ``last_seen`` güncellenir.
2. **Kimlik:** ``IdentityResolver`` + PostgreSQL aday dizini (``ingest.identity_key``).
3. **Karar:** bağ (``identity_link``), yeni CI (yalnızca ``may_create_ci``), eşleştirme kuyruğu
   (inceleme, yetersiz kimlik, eşleşmeyen gölge kaynak).
4. **Uzlaştırma:** CI'ın tüm bağlı kaynak kayıtları ``Reconciler``'dan geçer; değişen öznitelikler
   ``cmdb_ci``, ``ci_reconciliation_state``, ``audit.ci_change`` ve ``events.outbox``'a aynı işlemde yazılır.

Çalışma sonunda devre kesici değerlendirilir; yalnızca ``OK`` ise görülmeyen kayıtlar ``missing`` olur.
CI hiçbir zaman silinmez; eskime ayrı bir kural adımıdır (F1-06).

Yetkisiz değişiklik (ADR-0025): gözlemci rolündeki kaynağın kendi kaydında izlenen öznitelik değişip golden record'u
değiştirdiğinde ``insight.config_change``'e gözlem yazılır; ``evaluate_config_changes`` bekleme süresinden sonra onaylı
değişiklik penceresine göre karar verir ve gerekirse ``unauthorized_change`` anomalisi açar.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from evren_core.admission import AdmissionRule, Decision, decide
from evren_core.attestation import ATTESTED, NOT_REVIEWED, REASONS_TR, REJECTED
from evren_core.change_control import LOCAL_TZ, ChangeRecord, evaluate
from evren_core.circuit_breaker import BreakerState, BreakerVerdict, evaluate_run
from evren_core.dedup import (
    LINKED_RECORDS_SQL,
    SIDE_SQL,
    blockers,
    link_blockers,
    manual_carry,
    manual_kept,
    prior_lifecycle,
    restore_lifecycle,
    side_from_row,
    strong_keys_of,
    summary_tr,
)
from evren_core.envelope import IngestRecord, RelationRef
from evren_core.governance import not_retired_sql
from evren_core.identity import IdentityResolver, Outcome, Resolution, RuleSet, dependent_keys, extract_keys
from evren_core.identity.adapters import source_record_from_ingest
from evren_core.identity.index import CandidateProfile
from evren_core.identity.model import IdentityKeys
from evren_core.identity.rules import IdentificationRule
from evren_core.master_key import COMPANY_TABLES, name_key
from evren_core.metadata import CORE_COLUMNS, Metadata
from evren_core.normalization import company_key, resolve_company
from evren_core.normalize import ascii_fold
from evren_core.policy_layer import PolicyLayer
from evren_core.reconcile import Reconciler, SourceValues
from evren_core.reference import (
    DIRECTORY_TABLES,
    MEMBERSHIP_TABLES,
    OWNED_BY_EVREN,
    REFERENCE_TABLES,
    ROLE_TABLES,
    ReferenceDataError,
    coerce_directory,
    coerce_reference,
    directory_sys_id,
    evidence_sys_id,
    is_reference,
)
from evren_core.replica import ALWAYS_EXCLUDED, REPLICA_FIELDS_SQL, edited_fields, same_value
from evren_core.rule_center import alias_scope, reconcile_fingerprints, rekey_scope, rollout_scope
from evren_core.staleness import RETIRED_VALUES
from evren_core.staleness import Observation as Sighting
from evren_core.staleness import Verdict as StaleVerdict

from .pg_identity import PostgresCandidateIndex, PostgresLinkStore, keys_from_json

log = logging.getLogger("evren.reconciler")

#: Askıya alınan bağın nedeni ve kuyruk satırının başına eklenen not (Q2, ADR-0111)
CONFLICT_TR = {"serial_conflict": "seri numarası", "uuid_conflict": "UUID", "fqdn_conflict": "FQDN",
               "os_conflict": "işletim sistemi", "class_key_conflict": "sınıf anahtarı",
               "name_digit_conflict": "ad numarası"}
SUSPENDED_NOTE = ("Bağ askıya alındı: kaynağın yeni değerleri ve ilişkileri bu CI'a yazılmıyor, son doğru hâli "
                  "korunuyor. Aynı CI'a yeniden bağlayın, yeni CI açın ya da kaynakta düzeltilecek olarak işaretleyin")

__all__ = ["ApplyResult", "ReconcilerStore"]

_SYSID = re.compile(r"^[0-9a-f]{32}$")
#: Bekletilen referans kaydının içerik özeti yerine yazılan işaret (aynı içerik yeniden gelince işlenir)
DEFERRED_HASH = "deferred"
#: Kaynağın ad olarak yazabildiği başvuru alanları (C1.4, ADR-0085): metin normalleştirme kataloğuyla şirket kaydına çözülür
NAME_RESOLVED = frozenset({"manufacturer"})
#: Kanonik eşleme taşıyan referans tabloları (göç 0096, ADR-0099); CI başvurusu takma addan kanonik kayda çözülür
CANONICAL_TABLES = ("sys_user_group", "cmn_location", "cmn_department", "cmn_cost_center", "core_company")
REFERENCE_COLUMNS = frozenset({
    "manufacturer", "model_id", "location", "company", "department", "support_group", "assignment_group",
    "change_control", "managed_by", "owned_by", "assigned_to", "cost_center", "attested_by",
})
SMALLINT_COLUMNS = frozenset({"operational_status", "install_status"})
BOOLEAN_COLUMNS = frozenset({"attested"})
#: Sayısal sütunlar (ölçek): Decimal olarak yerleşir ve sayıyla karşılaştırılır. Metin olarak yerleştirilince
#: veritabanından okunan Decimal'la hiç eşit olmuyor, her uzlaştırma "değişti" sayılıyor ve denetim kaydı yazılamadığı
#: için uzlaştırma düşüyordu (C1.8'de bulundu; Z1.4b maliyet).
NUMERIC_COLUMNS = {"cost": Decimal("0.01")}
#: Kaynak tarafından yazılamaz; uzlaştırıcı türetir veya özel işlemle değişir.
SYSTEM_MANAGED = frozenset({"discovery_source", "first_discovered", "last_discovered", "duplicate_of"})
DISCOVERY_ROLES = frozenset({"Discovery", "Virtualization", "Network"})
_JSON_TYPES: dict[str, Callable[[Any], Any]] = {
    "integer": int, "decimal": float, "boolean": bool, "string": str, "reference": str,
    "glide_date_time": str, "glide_date": str,
}


@dataclass
class ApplyResult:
    """Bir kaynak kaydının işlenme sonucu (servis logu, metrik ve testler için)."""

    outcome: str  # unchanged | linked | rule_match | score_match | new | review | insufficient | unmatched_shadow …
    ci_sys_id: str | None = None
    changes: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""


@dataclass(frozen=True)
class Observation:
    """Kaynağın kendi kaydında gördüğü öznitelik değişimi (ADR-0025): eski değeri son ve yeni değeri ilk gördüğü an."""

    data_source: str
    observed_from: datetime | None
    observed_at: datetime
    attributes: frozenset[str]


@dataclass(frozen=True)
class RunClosure:
    """Alım geçidinden açılan bir çalışmanın kapanışı: ``completed`` | ``timed_out`` | ``abandoned``."""

    run_id: UUID
    data_source: str
    reason: str
    processed: int
    reported: int | None
    verdict: BreakerVerdict


class ExceptionBlocked(Exception):
    """İstisna (K1.3) isteğin uygulanmasını engelliyor: istek anlaşılır bir notla reddedilir."""


#: Kaydın değerleri CI'a işlenmediği sonuçlar (kuyruk, bekletme, istisna)
_NOT_APPLIED = frozenset({"review", "insufficient", "deferred", "ignored", "unmatched_shadow", "unmatched_retiring",
                          "not_admitted", "deleted"})


def _parse_sn_time(value: Any) -> datetime | None:
    """ServiceNow zamanı (``YYYY-MM-DD hh:mm:ss``, UTC) veya ISO 8601; okunamazsa ``None``."""
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace(" ", "T"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _clip(value: Any, n: int = 1000) -> str | None:
    if value is None or value == "":
        return None
    return (json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else str(value))[:n]


def _record_from_row(row: dict[str, Any]) -> IngestRecord:
    """``ingest.source_record`` satırından (sözlük) kaynak kaydını yeniden kurar."""
    return IngestRecord(
        data_source=row["data_source"], run_id=row["last_run"] or UUID(int=0), source_key=row["source_key"],
        class_hint=row["class_hint"], attributes=row["attributes"], lookup=row["lookup"],
        external_ids=row["external_ids"], context=row.get("context") or {}, relations=row["relations"],
        observed_at=row["last_seen"], parent=row.get("parent"))


def _manual_outcome(name: str, value: Any, winners: dict[str, Any], conflicts: dict[str, Any]) -> dict[str, Any]:
    """Elle girilen değerin uzlaştırmadaki sonucu (arayüzde alan başına gösterilir)."""
    if value is None:
        w = winners.get(name)
        return {"status": "cleared", "source": w.get("source") if w else None}
    if name in (conflicts.get("_dropped") or {}):
        return {"status": "invalid", "source": None}
    if any(src == "Manual" for src, _ in conflicts.get(name, [])):
        return {"status": "unauthorized", "source": None}
    w = winners.get(name) or {}
    if w.get("source") == "Manual":
        return {"status": "applied", "source": "Manual"}
    return {"status": "overridden", "source": w.get("source")}


def _manual_note(outcome: dict[str, dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for o in outcome.values():
        counts[o["status"]] = counts.get(o["status"], 0) + 1
    parts = [f"{n} alan {label}" for key, label in (
        ("applied", "uygulandı"), ("cleared", "için elle değer kaldırıldı"),
        ("overridden", "daha öncelikli kaynakta; elle değer yedek olarak saklandı"),
        ("unauthorized", "elle yazılamaz"), ("invalid", "geçersiz")) if (n := counts.get(key))]
    return "; ".join(parts) or "Değişiklik yok"


def identity_lock_names(keys: IdentityKeys, family: str | None) -> list[str]:
    """Kimlik çözümleme kilitlerinin adları (``ReconcilerStore._lock_identity``). IP hariç: paylaşılır ve yeniden
    kullanılır, tek başına kimlik değildir; kilitlemek yalnız gereksiz bekleme yaratır."""
    return sorted({f"evren:kimlik:{family or ''}:{t}:{v}" for t, values in keys.by_type().items() if t != "ip"
                   for v in values if v})


def _advisory_locks(cur: psycopg.Cursor[Any], names: list[str]) -> None:
    """Adlardan işlem kilitleri, tek sorguda ve sıralı (PostgreSQL seçim listesindeki işlevi ORDER BY'dan sonra
    değerlendirir; iki işlem aynı kilitleri hep aynı sırayla ister)."""
    if names:
        cur.execute("""SELECT pg_advisory_xact_lock(h)
                         FROM (SELECT DISTINCT hashtextextended(x, 0) AS h FROM unnest(%s::text[]) AS x) q
                        ORDER BY h""", (names,))


def content_hash(record: IngestRecord) -> str:
    doc = record.model_dump(mode="json", include={"class_hint", "attributes", "lookup", "external_ids", "relations",
                                                  "deleted"})
    if record.parent is not None:  # ana kaydı olmayan kayıtların özeti değişmez (ADR-0029)
        doc["parent"] = record.parent.model_dump(mode="json")
    if record.posture is not None:  # duruşu olmayan kayıtların özeti değişmez (ADR-0023)
        doc["posture"] = record.posture.model_dump(mode="json")
    if record.context:  # bağlamı olmayan kayıtların özeti değişmez (ADR-0052)
        doc["context"] = dict(record.context)
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _jsonable(value: Any) -> Any:
    """Denetim izine yazılacak eski değer: tarih ISO metni; sayısal sütun (``cost``, numeric) Decimal okunur, JSON'a
    sayı olarak yazılır (C1.8'de bulunan hata: maliyeti değişen CI'ın uzlaştırması düşüyordu)."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _record_count(records: Mapping[str, Any]) -> int:
    """Taşınan süreç kaydı sayısı: CI alanı ya da etkilenen CI satırı değişen ayrı kayıtlar."""
    tasks = set(records.get("tasks") or [])
    for x in records.get("task_ci") or []:
        tasks.add(x["task"] if isinstance(x, Mapping) else x)
    return len(tasks)


class ReconcilerStore:
    def __init__(self, conn: psycopg.Connection[Any], metadata: Metadata, *, actor: str = "evren_reconciler",
                 clock: Callable[[], datetime] | None = None) -> None:
        self.conn = conn
        self.md = metadata
        self.registry = metadata.sources
        self.hierarchy = metadata.hierarchy
        self.rules = RuleSet.from_metadata(metadata.identification, metadata.hierarchy)
        # Seçim listesinin eşlenen eski değerleri (C1.8b, ADR-0090): liste dışı kaynak değeri liste değerine çevrilir
        self.choice_aliases = metadata.choice_aliases()
        self.choice_listed = {(c["table"], c["element"]): {str(v["value"]) for v in c["values"]} for c in metadata.choices}
        self.reconciler = Reconciler.from_metadata(metadata.hierarchy, metadata.reconciliation, self.registry)
        self.actor = actor
        self.clock = clock or (lambda: datetime.now(UTC))
        self.policy = metadata.change_policy
        # Replikadan geri okuma (F1-12, ADR-0051): hangi kaynak replikayı okur, Evren'in ServiceNow kullanıcısı kim
        sn_sync = metadata.sn_sync or {}
        self.replica_source: str | None = sn_sync.get("replica_data_source")
        self.integration_user: str | None = sn_sync.get("integration_user")
        self._replica_excluded = set(sn_sync.get("exclude_fields") or []) | set(ALWAYS_EXCLUDED)
        self._replica_fields: dict[str, set[str]] = {}
        self.attestation = metadata.attestation_policy
        self.staleness = metadata.staleness_policy
        self.relation_rules = metadata.relations
        self._retired_cis: set[str] = set()  # son eskime taramasında yaşam döngüsü zaten emekli olan CI'lar
        self.normalization = metadata.normalization_policy
        self._company_index: dict[str, list[tuple[str, bool]]] | None = None  # bu deponun ömrü boyunca (bir tur)
        self._canonical: dict[str, dict[str, str]] | None = None  # tablo → takma ad → kanonik (ADR-0099; bir tur)

    # ------------------------------------------------------------------ çalışma yaşam döngüsü
    def start_run(self, run_id: UUID, data_source: str, *, mode: str = "snapshot",
                  started_at: datetime | None = None) -> UUID:
        self.registry.source(data_source)  # tanımsız kaynak açık hata verir
        started = started_at or self.clock()
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at) VALUES (%s, %s, %s, %s)",
                        (run_id, data_source, mode, started))
        return run_id

    def run_counts(self, cur: psycopg.Cursor[Any], run_id: UUID, data_source: str) -> tuple[int, int, int]:
        """(işlenen, yeni, değişen) — kaynak kayıtlarından; aynı kaydın yeniden teslimi iki kez sayılmaz (ADR-0017)."""
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE first_run = %(r)s),
                              count(*) FILTER (WHERE changed_run = %(r)s AND first_run IS DISTINCT FROM %(r)s)
                         FROM ingest.source_record WHERE data_source = %(ds)s AND last_run = %(r)s""",
                    {"r": run_id, "ds": data_source})
        return cur.fetchone()  # type: ignore[return-value]

    def finish_run(self, run_id: UUID, *, completed: bool = True, error_count: int = 0,
                   finished_at: datetime | None = None, note: str | None = None) -> BreakerVerdict:
        """Çalışmayı kapatır: sayaçlar veritabanından, devre kesici kararı, ilişkiler, görülmeyenlerin işaretlenmesi.
        Önce ana kaydı çalışmada sonradan gelen bağımlı kayıtlar çözülür (ADR-0029)."""
        self.resolve_deferred_dependents(run_id)
        self.retry_deferred_references(run_id)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT data_source, mode, finished_at FROM ingest.source_run WHERE run_id = %s FOR UPDATE",
                        (run_id,))
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"Çalışma bulunamadı: {run_id}")
            data_source, mode, already = row
            if already is not None:
                raise ValueError(f"Çalışma zaten kapatılmış: {run_id}")
            records, new, changed = self.run_counts(cur, run_id, data_source)
            cur.execute(
                """SELECT record_count FROM ingest.source_run
                    WHERE data_source = %s AND run_id <> %s AND completed AND breaker_state IN ('ok', 'warn')
                      AND mode = 'snapshot'
                    ORDER BY started_at DESC LIMIT 10""", (data_source, run_id))
            baseline = [r[0] for r in cur.fetchall()]
            if self.registry.roles[self.registry.role_of(data_source)].kind in ("manual", "platform"):
                # Elle giriş ve platform kuralları toplu toplama değildir; devre kesici uygulanmaz.
                verdict = BreakerVerdict(BreakerState.OK, ("Elle giriş/platform: devre kesici uygulanmaz",), None)
            else:
                verdict = evaluate_run(records, baseline, changed_count=changed, error_count=error_count,
                                       completed=completed, mode=mode)
            self._resolve_relations(cur, run_id, data_source)
            # Bildirilmeyen ilişkinin kaldırılması yıkıcı işlemdir: yalnızca tam çalışma ve devre kesici OK (kural 4)
            ended = (self._end_unreported_relations(cur, run_id, data_source)
                     if verdict.allows_destructive and mode == "snapshot" else 0)
            retired: dict[str, int] = {}
            if verdict.allows_destructive and mode == "snapshot":
                # Görülmeyen kayıtlar yalnızca işaretlenir; değerleri eskime kuralı karar verene kadar korunur.
                cur.execute(
                    """UPDATE ingest.source_record SET status = 'missing'
                        WHERE data_source = %s AND status = 'active' AND last_run IS DISTINCT FROM %s""",
                    (data_source, run_id))
                # Referans satırı CI değildir; eskime beklemez: ServiceNow'da silinen grup, kişi, maliyet merkezi
                # pasifleşir, üyelik kalkar (C1.9d)
                retired = {**self._retire_unseen_references(cur, run_id, data_source),
                           **self._retire_unseen_directory(cur, run_id, data_source)}
            notes = "; ".join(n for n in (f"yeni kayıt: {new}" if new else None,
                                          f"biten ilişki: {ended}" if ended else None,
                                          f"görülmeyen referans: {sum(retired.values())}" if retired else None,
                                          note) if n) or None
            cur.execute(
                """UPDATE ingest.source_run SET finished_at = %s, completed = %s, record_count = %s, changed_count = %s,
                          new_count = %s, error_count = %s, breaker_state = %s, breaker_reasons = %s, baseline = %s,
                          notes = %s
                    WHERE run_id = %s""",
                (finished_at or self.clock(), completed, records, changed, new, error_count, verdict.state.value,
                 list(verdict.reasons), verdict.baseline, notes, run_id))
            if not verdict.allows_destructive:
                cur.execute(
                    """INSERT INTO insight.anomaly (kind, severity, data_source, details, explanation)
                       VALUES ('source_volume', %s, %s, %s, %s)""",
                    ("high" if verdict.state.value == "open" else "medium", data_source,
                     Jsonb({"run_id": str(run_id), "state": verdict.state.value, "reasons": list(verdict.reasons),
                            "records": records, "new": new, "changed": changed,
                            "baseline": verdict.baseline}),
                     "Devre kesici: " + "; ".join(verdict.reasons)))
        return verdict

    def finalize_ready_runs(self, *, grace: timedelta = timedelta(minutes=15),
                            abandon_after: timedelta = timedelta(hours=24), limit: int = 50) -> list[RunClosure]:
        """Alım geçidinden açılan çalışmaları kapatır (ADR-0017).

        * Kapanış istendi ve bildirilen sayıda kayıt işlendi → bildirilen tamamlanma durumuyla kapanır.
        * Kapanış istendi ama ``grace`` içinde kayıtlar gelmedi → eksik (``completed=false``): devre kesici açılır,
          yıkıcı işlem yapılmaz.
        * Kapanış hiç istenmedi ve çalışma ``abandon_after``'dan eski → terk edilmiş, eksik kapanır.
        Birden çok çalışan güvenle çalışır (``FOR UPDATE SKIP LOCKED``).
        """
        now = self.clock()
        closed: list[RunClosure] = []
        with self.conn.cursor() as cur:
            cur.execute("""SELECT run_id FROM ingest.source_run
                            WHERE finished_at IS NULL AND opened_by IS NOT NULL
                              AND (close_requested_at IS NOT NULL OR started_at < %s)
                            ORDER BY coalesce(close_requested_at, started_at) LIMIT %s""",
                        (now - abandon_after, limit))
            candidates = [r[0] for r in cur.fetchall()]
        for run_id in candidates:
            with self.conn.transaction(), self.conn.cursor() as cur:
                cur.execute("""SELECT data_source, started_at, close_requested_at, reported_count, reported_completed,
                                      reported_error_count
                                 FROM ingest.source_run WHERE run_id = %s AND finished_at IS NULL
                                  FOR UPDATE SKIP LOCKED""", (run_id,))
                row = cur.fetchone()
                if row is None:
                    continue
                ds, started, close_at, reported, reported_ok, errors = row
                processed = self.run_counts(cur, run_id, ds)[0]
                if close_at is not None and processed >= (reported or 0):
                    verdict = self.finish_run(run_id, completed=bool(reported_ok), error_count=errors or 0)
                    closed.append(RunClosure(run_id, ds, "completed", processed, reported, verdict))
                elif close_at is not None and now - close_at > grace:
                    note = f"Bildirilen {reported} kaydın {processed} tanesi işlendi; bekleme süresi doldu"
                    verdict = self.finish_run(run_id, completed=False, error_count=errors or 0, note=note)
                    closed.append(RunClosure(run_id, ds, "timed_out", processed, reported, verdict))
                elif close_at is None and started < now - abandon_after:
                    note = "Bağlayıcı çalışmayı kapatmadı (terk edildi)"
                    verdict = self.finish_run(run_id, completed=False, note=note)
                    closed.append(RunClosure(run_id, ds, "abandoned", processed, None, verdict))
        for c in closed:
            log.info("Çalışma kapatıldı: %s %s %s (%s/%s) devre kesici=%s", c.data_source, c.run_id, c.reason,
                     c.processed, c.reported, c.verdict.state.value)
        return closed

    # ------------------------------------------------------------------ kayıt işleme
    def apply(self, record: IngestRecord) -> ApplyResult:
        """Kaynak kaydını kimlik çözümlemesi ve uzlaştırmadan geçirir (tek işlem).

        Kaynak anahtarı ServiceNow sys_id'si olan kaynakta (``sys_id_key``) bağı olmayan kayıt kimlik çözümlemesine
        girmez; hedef CI sys_id ile belirlenir (ADR-0004, docs/05):

        * ``sync.sn_ci_map``'te bu SN sys_id'si varsa kayıt, Evren'de doğup replikaya IRE ile giden CI'dır
          (ServiceNow yeni sys_id verdi); eşlemedeki Evren CI'ına bağlanır.
        * Yoksa CI aynı sys_id ile açılır (ilk yükleme) ya da o sys_id'li CI zaten varsa ona bağlanır.

        Böylece ServiceNow task'larındaki CI referansları dönüşümsüz çözülür ve replikadan geri gelen kayıt mükerrer
        CI açmaz. Gölge veya devredilen kaynak CI açamayacağı için bu yola girmez.

        Referans tablosu kaydı (``class_hint`` = ``sys_user_group`` gibi; ADR-0022) kimlik çözümlemesine girmez:
        ``apply_reference``."""
        if is_reference(record.class_hint):
            return self.apply_reference(record)
        if self.replica_source and record.data_source == self.replica_source and not record.deleted:
            return self._apply_replica_pull(record)
        return self._apply_ci(record)

    def _apply_ci(self, record: IngestRecord) -> ApplyResult:
        src = self.registry.source(record.data_source)
        if src.sys_id_key and _SYSID.match(record.source_key) and self.registry.may_create_ci(src.name):
            with self.conn.cursor() as cur:
                linked = PostgresLinkStore(cur).get(record.data_source, record.source_key)
                target = record.source_key
                if not linked:
                    cur.execute("SELECT evren_sys_id FROM sync.sn_ci_map WHERE sn_sys_id = %s", (record.source_key,))
                    row = cur.fetchone()
                    target = row[0] if row else record.source_key
            if not linked:
                return self.import_record(record, target)
        return self._process(record, attach_to=None, method=None)

    # ------------------------------------------------------------------ replikadan geri okuma (F1-12, ADR-0051)
    def _apply_replica_pull(self, record: IngestRecord) -> ApplyResult:
        """Replikayı okuyan kaynağın (ServiceNow CMDB) kaydı. Geçiş döneminde ServiceNow'da elle değişiklik olabilir;
        Evren de replikaya yazar. İkisi kaydın son güncelleyeninden ayrılır:

        * **Yankı:** son güncelleyen Evren'in entegrasyon kullanıcısı → değerler Evren'in kendi yazdığıdır. Kaynak
          kaydının önceki değerleri korunur (replika Evren'i beslemez), yalnızca görüldüğü işlenir (çalışma sayacı).
        * **İnsan değişikliği** (CI replikaya en az bir kez itildiyse): kayıt her zamanki yoldan uzlaştırılır; insanın
          değiştirdiği replika alanları (``edited_fields``) uzlaştırmanın sonucuna göre ``sync.sn_edit``'e yazılır:
          ServiceNow kazandıysa ``accepted`` (Evren'e alındı), başka kaynak kazandıysa ``reverted`` (Evren değeri
          replikaya yeniden yazılacak; sn-sync içerik özeti aynı olsa da iter).

        Replikaya hiç itilmemiş CI'da (ilk yükleme, gölge) ServiceNow sıradan ITSM kaynağıdır."""
        who = record.context.get("sn_updated_by")
        with self.conn.cursor() as cur:
            linked = PostgresLinkStore(cur).get(record.data_source, record.source_key)
            pushed = None
            if linked:
                cur.execute("SELECT last_pushed_at FROM sync.sn_ci_map WHERE evren_sys_id = %s AND sn_sys_id = %s "
                            "AND last_pushed_at IS NOT NULL", (linked, record.source_key))
                pushed = cur.fetchone()
        if linked and who and who == self.integration_user:
            with self.conn.transaction(), self.conn.cursor() as cur:
                cur.execute("""UPDATE ingest.source_record SET last_seen = GREATEST(last_seen, %s), last_run = %s,
                                      status = 'active'
                                WHERE data_source = %s AND source_key = %s""",
                            (record.observed_at, record.run_id, record.data_source, record.source_key))
                if cur.rowcount:
                    return ApplyResult("unchanged", linked, [], "Replikadan yankı: Evren'in yazdığı değer alınmadı")
        if not (linked and pushed and who):
            return self._apply_ci(record)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT attributes FROM ingest.source_record WHERE data_source = %s AND source_key = %s",
                        (record.data_source, record.source_key))
            prev_row = cur.fetchone()
            previous = (prev_row[0] if prev_row else None) or {}
            cls, before = self._golden_values(cur, linked)
            res = self._apply_ci(record)
            if res.ci_sys_id != linked or res.outcome in _NOT_APPLIED:
                return res  # kuyruğa düşen (ör. kimlik çelişkisi, kural 7) insan kararını bekler
            fields = self._replica_field_names(cur, cls)
            edited = edited_fields(fields & (set(record.attributes) | set(previous)),
                                   record.model_dump(mode="json")["attributes"], previous, before)
            if edited:
                _cls, after = self._golden_values(cur, linked)
                cur.execute("SELECT winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", (linked,))
                wrow = cur.fetchone()
                winners = (wrow[0] if wrow else None) or {}
                new_values = record.model_dump(mode="json")["attributes"]
                edited_on = _parse_sn_time(record.context.get("sn_updated_on"))
                for f in edited:
                    accepted = same_value(after.get(f), new_values.get(f))
                    win = (winners.get(f) or {}).get("source") if isinstance(winners.get(f), dict) else None
                    cur.execute(
                        """INSERT INTO sync.sn_edit (ci_sys_id, sn_sys_id, attribute, sn_value, evren_value, edited_by,
                                                     edited_on, outcome, winner, run_id)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (linked, record.source_key, f, _clip(new_values.get(f)), _clip(after.get(f)), who[:100],
                         edited_on, "accepted" if accepted else "reverted", win, record.run_id))
        return res

    def _golden_values(self, cur: psycopg.Cursor[Any], ci: str) -> tuple[str, dict[str, Any]]:
        """CI'ın bugünkü değerleri (kolonlar + sınıf öznitelikleri), JSON biçiminde."""
        cur.execute("SELECT sys_class_name, to_jsonb(ci) - 'class_attributes', class_attributes "
                    "FROM cmdb.cmdb_ci ci WHERE sys_id = %s", (ci,))
        cls, cols, attrs = cur.fetchone()  # type: ignore[misc]
        return cls, {**(cols or {}), **(attrs or {})}

    def _replica_field_names(self, cur: psycopg.Cursor[Any], cls: str) -> set[str]:
        if cls not in self._replica_fields:
            cur.execute(REPLICA_FIELDS_SQL, (cls,))
            self._replica_fields[cls] = {r[0] for r in cur.fetchall()} - self._replica_excluded
        return self._replica_fields[cls]

    def apply_reference(self, record: IngestRecord) -> ApplyResult:
        """ServiceNow referans veya değişiklik kaydı → ``ref.<tablo>`` (ADR-0022, ADR-0025). Kaynak kaydı ve çalışma
        sayaçları CI kaydıyla aynı.

        * Referans tablolarını yalnızca referans kaynağı rolü, değişiklik tablolarını (``change_request``,
          ``task_ci``) yalnızca değişiklik kaynağı rolü yazar; kaynak etkin veya devrediliyor olmalı. Gölge kaynağın
          ve yetkisiz rolün kaydı sayılır, yazılmaz.
        * Sütunlar ``ROLE_TABLES``'tan; değer türü uymayan kayıt yazılmaz (``reference_invalid``).
        * Entra/Evren kaynaklı satır ezilmez (``reference_protected``); kullanıcı adı çakışması ``reference_conflict``.
        * Silinen kayıt ``active`` sütunu olan tabloda pasifleşir; satır silinmez. Grup üyeliğinde (C1.9d) satır
          kaldırılır (etkinlik sütunu yok).
        * Tam listede görülmeyip pasifleşen (ya da kaldırılan) satırın kaydı yeniden gelince aynı içerikle de yazılır.
        * Grup üyeliğinin grubu ya da kişisi henüz yazılmadıysa kayıt bekletilir (``reference_deferred``); çalışma
          kapanırken ve sonraki gelişinde yeniden denenir."""
        if self.registry.is_directory(record.data_source):
            return self._apply_directory(record)
        spec = ROLE_TABLES[record.class_hint]
        digest = content_hash(record)
        table = sql.Identifier("ref", spec.db_table)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"{record.data_source}:{record.source_key}",))
            cur.execute("""SELECT content_hash, status FROM ingest.source_record
                            WHERE data_source = %s AND source_key = %s""", (record.data_source, record.source_key))
            row = cur.fetchone()
            if row and row[0] == digest and (row[1] == "active" or record.deleted):
                cur.execute("""UPDATE ingest.source_record SET last_seen = %s, last_run = %s, status = 'active'
                                WHERE data_source = %s AND source_key = %s""",
                            (record.observed_at, record.run_id, record.data_source, record.source_key))
                return ApplyResult("unchanged")
            self._upsert_source_record(cur, record, digest)
            if not self.registry.writes_role_table(record.data_source, spec.writer):
                what = "değişiklik kaydı" if spec.writer == "change" else "referans verisi"
                return ApplyResult("reference_skipped", summary=f"{record.data_source} {what} yazmaz "
                                                               "(rol veya yaşam döngüsü)")
            try:
                values = coerce_reference(spec.name, record.source_key, record.attributes)
            except ReferenceDataError as exc:
                log.warning("Referans kaydı yazılmadı: %s %s (%s)", spec.name, record.source_key, exc)
                return ApplyResult("reference_invalid", summary=f"Referans kaydı yazılmadı: {exc}")
            if not spec.keyed:
                return self._write_evidence(cur, record, values)
            guard = sql.SQL(" AND source = 'servicenow'") if spec.has_source else sql.SQL("")
            if record.deleted:
                if spec.name in MEMBERSHIP_TABLES:  # üyelik ServiceNow'da silinince kalkar (yalnız ServiceNow satırı)
                    cur.execute(sql.SQL("DELETE FROM {} WHERE sys_id = %s{}").format(table, guard),
                                (record.source_key,))
                    return ApplyResult("reference_deactivated" if cur.rowcount else "reference_protected",
                                       summary="Üyelik kaldırıldı" if cur.rowcount else "")
                if not spec.has_active:
                    return ApplyResult("reference_kept", summary="Tabloda etkinlik sütunu yok; satır korunur")
                cur.execute(sql.SQL("UPDATE {} SET active = false, sys_updated_on = now() WHERE sys_id = %s{}").format(
                    table, guard), (record.source_key,))
                return ApplyResult("reference_deactivated" if cur.rowcount else "reference_protected")
            cols = list(values)
            update = sql.SQL(", ").join(sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in cols)
            where = sql.SQL(" WHERE {t}.source = 'servicenow'").format(t=sql.Identifier(spec.db_table)) \
                if spec.has_source else sql.SQL("")
            query = sql.SQL("INSERT INTO {t} (sys_id, {cols}, sys_updated_on) VALUES (%s, {vals}, now()) "
                            "ON CONFLICT (sys_id) DO UPDATE SET {upd}, sys_updated_on = now(){where}").format(
                t=table, cols=sql.SQL(", ").join(map(sql.Identifier, cols)),
                vals=sql.SQL(", ").join([sql.Placeholder()] * len(cols)), upd=update, where=where)
            try:
                with self.conn.transaction():
                    cur.execute(query, (record.source_key, *values.values()))
            except psycopg.errors.UniqueViolation:
                log.warning("Referans kaydı yazılmadı (benzersizlik çakışması): %s %s", spec.name, record.source_key)
                if spec.name in MEMBERSHIP_TABLES:  # aynı üyelik Evren ya da kimlik sağlayıcıdan zaten kayıtlı
                    return ApplyResult("reference_protected", summary="Bu üyelik başka kaynaktan zaten kayıtlı")
                return ApplyResult("reference_conflict", summary="Aynı kullanıcı adıyla başka bir satır var")
            except psycopg.errors.ForeignKeyViolation:
                # Grup ya da kişi henüz yazılmadı (kayıtlar sıra dışı gelebilir): içerik özeti boşaltılır; çalışma
                # kapanışında ve sonraki gelişte yeniden denenir (retry_deferred_references).
                cur.execute("""UPDATE ingest.source_record SET content_hash = %s
                                WHERE data_source = %s AND source_key = %s""",
                            (DEFERRED_HASH, record.data_source, record.source_key))
                return ApplyResult("reference_deferred", summary="Grubu ya da kişisi henüz gelmedi; yeniden denenecek")
            return ApplyResult("reference" if cur.rowcount else "reference_protected")

    def retry_deferred_references(self, run_id: UUID) -> int:
        """Çalışmada grubu ya da kişisi gelmeden işlenen üyelikleri yeniden dener (C1.9d). Döner: yazılan sayı."""
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT * FROM ingest.source_record
                            WHERE last_run = %s AND content_hash = %s AND status = 'active'
                            ORDER BY source_key""", (run_id, DEFERRED_HASH))
            rows = cur.fetchall()
        written = 0
        for row in rows:
            record = _record_from_row(row).model_copy(update={"run_id": run_id})
            written += self.apply_reference(record).outcome == "reference"
        return written

    def _retire_unseen_references(self, cur: psycopg.Cursor[Any], run_id: UUID, data_source: str) -> dict[str, int]:
        """Tam listede görülmeyen ServiceNow referans satırları (C1.9d): etkinlik sütunu olan tabloda pasifleşir,
        grup üyeliğinde satır kaldırılır. Yalnızca bu çalışmada en az bir kaydı gelen tablolar (tablo hiç
        çekilmediyse dokunulmaz) ve yalnızca ``source = 'servicenow'`` satırları. Çağıran: tam çalışma, devre kesici OK
        (kural 4). Kaynak kaydı ``missing`` olarak kalır; geri gelince satır yeniden yazılır."""
        if not self.registry.writes_role_table(data_source, "reference"):
            return {}
        tables = [t for t in REFERENCE_TABLES.values() if t.keyed and (t.has_active or t.name in MEMBERSHIP_TABLES)]
        cur.execute("""SELECT DISTINCT class_hint FROM ingest.source_record
                        WHERE data_source = %s AND last_run = %s AND class_hint = ANY(%s)""",
                    (data_source, run_id, [t.name for t in tables]))
        present = {r[0] for r in cur.fetchall()}
        out: dict[str, int] = {}
        for t in tables:
            if t.name not in present:
                continue
            cur.execute("""SELECT source_key FROM ingest.source_record
                            WHERE data_source = %s AND class_hint = %s AND status = 'missing'""", (data_source, t.name))
            keys = [r[0] for r in cur.fetchall()]
            if not keys:
                continue
            target = sql.Identifier("ref", t.db_table)
            if t.name in MEMBERSHIP_TABLES:
                cur.execute(sql.SQL("DELETE FROM {} WHERE sys_id = ANY(%s) AND source = 'servicenow'").format(target),
                            (keys,))
            else:
                cur.execute(sql.SQL("UPDATE {} SET active = false, sys_updated_on = now() WHERE sys_id = ANY(%s) "
                                    "AND source = 'servicenow' AND active").format(target), (keys,))
            if cur.rowcount:
                out[t.name] = cur.rowcount
        return out

    # ------------------------------------------------------------------ kurum dizini (M1.4, ADR-0101)
    def _apply_directory(self, record: IngestRecord) -> ApplyResult:
        """Kurum dizininin kaydı → kişi, grup, üyelik (Dizin rolü; kural 13: kişi, grup ve üyeliğin yetkili kaynağı).

        * Kişi Entra nesne kimliğiyle, yoksa kullanıcı adıyla mevcut satıra bağlanır; ServiceNow'dan (ya da Evren'den)
          gelmiş satır devralınır, sys_id'si korunur. Kullanıcı adı başka bir dizin kimliğine bağlıysa yazılmaz
          (``reference_conflict``). Şirket adı tek ad anahtarıyla şirket kaydına çözülür; çözülemezse boş kalır ve
          kayıt sonraki çalışmada yeniden denenir.
        * Grup yalnız dizin grup kimliğiyle eşlenir (ad tek başına kimlik değildir, kural 7); eşleşmeyen grup yeni
          satırdır. Aynı adlı ServiceNow grubu "Olası mükerrerler"de insan kararıyla kanonik kayda eşlenir.
        * Üyelik dizin grubu ve kişisiyle çözülür; ikisinden biri henüz yazılmadıysa bekletilir. Aynı üyeliğin
          ServiceNow satırı devralınır; Evren'de verilmiş üyelik korunur.
        * Satırın kaynağı ``entra`` olur; ServiceNow alımı onu artık ezmez. Gölgedeki dizin yazmaz."""
        digest = content_hash(record)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"{record.data_source}:{record.source_key}",))
            cur.execute("""SELECT content_hash, status FROM ingest.source_record
                            WHERE data_source = %s AND source_key = %s""", (record.data_source, record.source_key))
            row = cur.fetchone()
            if row and row[0] == digest and (row[1] == "active" or record.deleted):
                cur.execute("""UPDATE ingest.source_record SET last_seen = %s, last_run = %s, status = 'active'
                                WHERE data_source = %s AND source_key = %s""",
                            (record.observed_at, record.run_id, record.data_source, record.source_key))
                return ApplyResult("unchanged")
            self._upsert_source_record(cur, record, digest)
            if record.class_hint not in DIRECTORY_TABLES:
                return ApplyResult("reference_skipped", summary="Dizin yalnız kişi, grup ve grup üyeliği yazar")
            if not self.registry.writes_directory(record.data_source):
                return ApplyResult("reference_skipped", summary=f"{record.data_source} dizin verisi yazmaz "
                                                               "(rol veya yaşam döngüsü)")
            try:
                values = coerce_directory(record.class_hint, record.attributes)
            except ReferenceDataError as exc:
                log.warning("Dizin kaydı yazılmadı: %s %s (%s)", record.class_hint, record.source_key, exc)
                return ApplyResult("reference_invalid", summary=f"Dizin kaydı yazılmadı: {exc}")
            if record.deleted:
                n = self._directory_retire(cur, record.class_hint, values)
                return ApplyResult("reference_deactivated" if n else "reference_kept")
            if record.class_hint == "sys_user":
                result = self._directory_user(cur, values)
            elif record.class_hint == "sys_user_group":
                result = self._directory_group(cur, values)
            else:
                result = self._directory_member(cur, values, record.source_key)
            if result.outcome == "reference_deferred" or result.summary.startswith("Şirket çözülemedi"):
                # Sonraki gelişte (ve çalışma kapanışında) yeniden denenir: içerik aynı olsa da yeniden işlenir
                cur.execute("""UPDATE ingest.source_record SET content_hash = %s
                                WHERE data_source = %s AND source_key = %s""",
                            (DEFERRED_HASH, record.data_source, record.source_key))
            return result

    @staticmethod
    def _directory_company(cur: psycopg.Cursor[Any], name: str | None) -> tuple[str | None, bool]:
        """Dizindeki şirket adı → şirket kaydı (tek ad anahtarı, kanonik kayıtlar). Döner: (sys_id, çözülemedi_mi)."""
        if not name:
            return None, False
        cur.execute("""SELECT sys_id FROM ref.core_company
                        WHERE name_key = meta.name_key(%s, true) AND canonical IS NULL LIMIT 2""", (name,))
        rows = cur.fetchall()
        return (rows[0][0], False) if len(rows) == 1 else (None, True)

    def _directory_user(self, cur: psycopg.Cursor[Any], v: dict[str, Any]) -> ApplyResult:
        company, unresolved = self._directory_company(cur, v["company_name"])
        cur.execute("SELECT sys_id, source, entra_oid::text FROM ref.sys_user WHERE entra_oid = %s::uuid",
                    (v["entra_oid"],))
        row = cur.fetchone()
        if row is None:
            cur.execute("SELECT sys_id, source, entra_oid::text FROM ref.sys_user WHERE lower(user_name) = lower(%s)",
                        (v["user_name"],))
            row = cur.fetchone()
            if row and row[2] and row[2] != v["entra_oid"]:
                return ApplyResult("reference_conflict", summary="Kullanıcı adı başka bir dizin kimliğine bağlı; "
                                                                 "Kullanıcılar ekranında incelenmeli")
        vals = (v["user_name"], v["name"], v["email"], v["active"], company, v["entra_oid"])
        try:
            with self.conn.transaction():
                if row is None:
                    cur.execute("""INSERT INTO ref.sys_user (sys_id, user_name, name, email, active, company, entra_oid,
                                                             source, sys_updated_on)
                                   VALUES (%s, %s, %s, %s, %s, %s, %s::uuid, 'entra', now())""",
                                (directory_sys_id("sys_user", v["entra_oid"]), *vals))
                    note = "Dizinden yeni kişi"
                else:
                    cur.execute("""UPDATE ref.sys_user SET user_name = %s, name = %s, email = %s, active = %s,
                                          company = %s, entra_oid = %s::uuid, source = 'entra', sys_updated_on = now()
                                    WHERE sys_id = %s
                                      AND (user_name, name, email, active, company::text, entra_oid::text, source)
                                          IS DISTINCT FROM (%s::text, %s::text, %s::text, %s::boolean, %s::text,
                                                            %s::text, 'entra')""", (*vals, row[0], *vals))
                    note = ("Kişi dizine devralındı (sys_id korundu)" if row[1] != "entra"
                            else "Kişi güncellendi" if cur.rowcount else "")
        except psycopg.errors.UniqueViolation:
            log.warning("Dizin kişisi yazılmadı (kullanıcı adı çakışması): %s", v["entra_oid"])
            return ApplyResult("reference_conflict", summary="Aynı kullanıcı adıyla başka bir kişi var")
        if unresolved:
            note = "Şirket çözülemedi (şirket kaydı yok ya da birden çok); şirket boş" + (f"; {note}" if note else "")
        return ApplyResult("reference", summary=note)

    def _directory_group(self, cur: psycopg.Cursor[Any], v: dict[str, Any]) -> ApplyResult:
        cur.execute("SELECT sys_id, source FROM ref.sys_user_group WHERE entra_group_id = %s::uuid",
                    (v["entra_group_id"],))
        row = cur.fetchone()
        try:
            with self.conn.transaction():
                if row is None:
                    cur.execute("""INSERT INTO ref.sys_user_group (sys_id, name, email, active, entra_group_id, source,
                                                                   sys_updated_on)
                                   VALUES (%s, %s, %s, %s, %s::uuid, 'entra', now())""",
                                (directory_sys_id("sys_user_group", v["entra_group_id"]), v["name"], v["email"],
                                 v["active"], v["entra_group_id"]))
                    return ApplyResult("reference", summary="Dizinden yeni grup")
                vals = (v["name"], v["email"], v["active"])
                cur.execute("""UPDATE ref.sys_user_group SET name = %s, email = %s, active = %s, source = 'entra',
                                      sys_updated_on = now()
                                WHERE sys_id = %s AND (name, email, active, source)
                                      IS DISTINCT FROM (%s::text, %s::text, %s::boolean, 'entra')""",
                            (*vals, row[0], *vals))
        except psycopg.errors.UniqueViolation:
            return ApplyResult("reference_conflict", summary="Grubun satır kimliği başka bir grupta kullanılıyor")
        return ApplyResult("reference", summary="Grup dizine devralındı (sys_id korundu)" if row[1] != "entra"
                           else "Grup güncellendi" if cur.rowcount else "")

    def _directory_member(self, cur: psycopg.Cursor[Any], v: dict[str, Any], key: str) -> ApplyResult:
        cur.execute("""SELECT (SELECT sys_id FROM ref.sys_user_group WHERE entra_group_id = %s::uuid),
                              (SELECT sys_id FROM ref.sys_user WHERE entra_oid = %s::uuid)""",
                    (v["entra_group_id"], v["entra_oid"]))
        group, user = cur.fetchone()  # type: ignore[misc]
        if not group or not user:
            return ApplyResult("reference_deferred", summary="Grubu ya da kişisi henüz gelmedi; yeniden denenecek")
        cur.execute('SELECT sys_id, source FROM ref.sys_user_grmember WHERE "group" = %s AND "user" = %s',
                    (group, user))
        row = cur.fetchone()
        if row is None:
            cur.execute("""INSERT INTO ref.sys_user_grmember (sys_id, "group", "user", source, sys_updated_on)
                           VALUES (%s, %s, %s, 'entra', now())""",
                        (directory_sys_id("sys_user_grmember", key), group, user))
            return ApplyResult("reference", summary="Dizinden yeni üyelik")
        if row[1] == "evren":
            return ApplyResult("reference_protected", summary="Evren'de verilmiş üyelik korunur")
        if row[1] == "servicenow":
            cur.execute("UPDATE ref.sys_user_grmember SET source = 'entra', sys_updated_on = now() WHERE sys_id = %s",
                        (row[0],))
            return ApplyResult("reference", summary="Üyelik dizine devralındı")
        return ApplyResult("reference")

    @staticmethod
    def _directory_retire(cur: psycopg.Cursor[Any], table: str, v: dict[str, Any]) -> int:
        """Dizinde silinen tek kayıt: kişi ve grup pasifleşir, üyelik kalkar (yalnız dizin satırı)."""
        if table == "sys_user":
            cur.execute("""UPDATE ref.sys_user SET active = false, sys_updated_on = now()
                            WHERE entra_oid = %s::uuid AND source = 'entra' AND active""", (v["entra_oid"],))
        elif table == "sys_user_group":
            cur.execute("""UPDATE ref.sys_user_group SET active = false, sys_updated_on = now()
                            WHERE entra_group_id = %s::uuid AND source = 'entra' AND active""", (v["entra_group_id"],))
        else:
            cur.execute("""DELETE FROM ref.sys_user_grmember m USING ref.sys_user_group g, ref.sys_user u
                            WHERE g.entra_group_id = %s::uuid AND u.entra_oid = %s::uuid
                              AND m."group" = g.sys_id AND m."user" = u.sys_id AND m.source = 'entra'""",
                        (v["entra_group_id"], v["entra_oid"]))
        return cur.rowcount

    def _retire_unseen_directory(self, cur: psycopg.Cursor[Any], run_id: UUID, data_source: str) -> dict[str, int]:
        """Dizinin tam listesinde görülmeyen kişi ve grup pasifleşir, üyelik kalkar (M1.4). Yalnız bu çalışmada en az
        bir kaydı gelen tablolar ve yalnız ``source = 'entra'`` satırları; çağıran tam çalışma ve devre kesici OK
        (kural 4). Kaynak kaydı ``missing`` kalır; geri gelince satır yeniden etkinleşir."""
        if not self.registry.writes_directory(data_source):
            return {}
        cur.execute("""SELECT DISTINCT class_hint FROM ingest.source_record
                        WHERE data_source = %s AND last_run = %s AND class_hint = ANY(%s)""",
                    (data_source, run_id, list(DIRECTORY_TABLES)))
        present = {r[0] for r in cur.fetchall()}
        statements = {
            "sys_user": """UPDATE ref.sys_user u SET active = false, sys_updated_on = now() FROM ingest.source_record s
                            WHERE s.data_source = %s AND s.class_hint = 'sys_user' AND s.status = 'missing'
                              AND u.entra_oid::text = s.source_key AND u.source = 'entra' AND u.active""",
            "sys_user_group": """UPDATE ref.sys_user_group g SET active = false, sys_updated_on = now()
                                   FROM ingest.source_record s
                                  WHERE s.data_source = %s AND s.class_hint = 'sys_user_group' AND s.status = 'missing'
                                    AND g.entra_group_id::text = s.source_key AND g.source = 'entra' AND g.active""",
            "sys_user_grmember": """DELETE FROM ref.sys_user_grmember m
                                     USING ingest.source_record s, ref.sys_user_group g, ref.sys_user u
                                     WHERE s.data_source = %s AND s.class_hint = 'sys_user_grmember'
                                       AND s.status = 'missing'
                                       AND g.entra_group_id::text = s.attributes->>'entra_group_id'
                                       AND u.entra_oid::text = s.attributes->>'entra_oid'
                                       AND m."group" = g.sys_id AND m."user" = u.sys_id AND m.source = 'entra'""",
        }
        out: dict[str, int] = {}
        for table, stmt in statements.items():
            if table in present:
                cur.execute(stmt, (data_source,))
                if cur.rowcount:
                    out[table] = cur.rowcount
        return out

    @staticmethod
    def _write_evidence(cur: psycopg.Cursor[Any], record: IngestRecord, values: dict[str, Any]) -> ApplyResult:
        """Onaylı değişiklik kanıtı → ``ref.change_evidence`` (ADR-0053): self-service talebi veya otomasyon işi.

        * Satırın sys_id'si veri kaynağı + kaynak anahtarından türetilir; aynı kayıt güncellenir.
        * Hedef FQDN küçük harfle saklanır. CI yalnızca FQDN tek bir emekli olmayan CI'a uyuyorsa bağlanır; ad tek
          başına kimlik değildir (kural 7). Bağlanamayan kanıt değerlendirmede yine FQDN ile aranır.
        * Kaynağın sildiği kanıt korunur (geçmişte verilmiş onay geçerliliğini yitirmez)."""
        if record.deleted:
            return ApplyResult("reference_kept", summary="Değişiklik kanıtı silinmez; satır korunur")
        target = (values.get("target") or "").strip().lower() or None
        ci = None
        if target:
            cur.execute(f"""SELECT sys_id FROM cmdb.cmdb_ci WHERE lower(fqdn) = %s AND fqdn IS NOT NULL
                              AND {not_retired_sql('')} LIMIT 2""", (target,))  # noqa: S608  # nosec B608 - sabit
            rows = cur.fetchall()
            ci = rows[0][0] if len(rows) == 1 else None
        values = {**values, "target": target, "ci_sys_id": ci}
        cols = list(values)
        query = sql.SQL(
            "INSERT INTO ref.change_evidence (sys_id, data_source, source_key, {cols}, sys_updated_on) "
            "VALUES (%s, %s, %s, {vals}, now()) ON CONFLICT (data_source, source_key) DO UPDATE SET {upd}, "
            "sys_updated_on = now()").format(
            cols=sql.SQL(", ").join(map(sql.Identifier, cols)),
            vals=sql.SQL(", ").join([sql.Placeholder()] * len(cols)),
            upd=sql.SQL(", ").join(sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in cols))
        cur.execute(query, (evidence_sys_id(record.data_source, record.source_key), record.data_source,
                            record.source_key, *values.values()))
        return ApplyResult("reference", ci, summary="Değişiklik kanıtı" + ("" if ci else " (CI bulunamadı; FQDN ile "
                                                                                       "aranacak)"))

    @staticmethod
    def _lock_identity(cur: psycopg.Cursor[Any], keys: IdentityKeys, family: str | None) -> None:
        """Paralel tüketiciler (ADR-0017: bölüm başına bir örnek) aynı nesneyi anlatan iki farklı kaynak kaydını aynı
        anda çözerse ikisi de "yeni" kararı verip mükerrer CI açabilir; kaynak anahtarı kilidi bunu önlemez. Bağı olmayan
        kaydın kimlik anahtarları üzerinde işlem kilidi alınır: anahtarları kesişen ikinci kayıt, ilkinin işlemi bitince
        çözülür ve onun anahtarlarını görür (READ COMMITTED: her sorgu yeni anlık görüntü). Kilitler tek sorguda, sıralı
        alınır; iki toplu işlem arasında kilitlenme olursa tüketici geçici hata olarak geri alır ve kayıt başına yeniden
        dener. Bağlı kayıtta (günlük tekrarların çoğu) kilit alınmaz."""
        _advisory_locks(cur, identity_lock_names(keys, family))

    def import_record(self, record: IngestRecord, ci_sys_id: str) -> ApplyResult:
        """İlk yükleme: CI verilen sys_id ile açılır (ServiceNow sys_id'si korunur), kimlik çözümlemesi yapılmaz."""
        return self._process(record, attach_to=ci_sys_id, method="import")

    def attach_manual(self, record: IngestRecord, ci_sys_id: str) -> ApplyResult:
        """Elle giriş: Manual kaynak kaydı belirtilen CI'a bağlanır ve uzlaştırmadan geçer (CLAUDE.md kural 1)."""
        if self.registry.role_of(record.data_source) != "Manual":
            raise ValueError("Yalnızca Manual rolündeki kaynak kayıtları elle bağlanabilir")
        return self._process(record, attach_to=ci_sys_id, method="manual")

    def _process(self, record: IngestRecord, *, attach_to: str | None, method: str | None,
                 change_reason: str | None = None) -> ApplyResult:
        src = self.registry.source(record.data_source)
        digest = content_hash(record)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"{record.data_source}:{record.source_key}",))
            cur.execute("""SELECT content_hash, attributes, last_seen, status FROM ingest.source_record
                            WHERE data_source = %s AND source_key = %s""", (record.data_source, record.source_key))
            row = cur.fetchone()
            links = PostgresLinkStore(cur)
            linked = links.get(record.data_source, record.source_key)
            dep_rule = self.rules.for_class(record.class_hint) if attach_to is None else None
            dependent = dep_rule is not None and not dep_rule.independent
            # Ana kaydı bekleyen bağımlı kayıt içerik değişmese de yeniden denenir (ADR-0029)
            # CMDB'ye alınmayan ya da bekletilen kayıt (V1) içerik değişmese de yeniden değerlendirilir
            if row and row[0] == digest and (linked or attach_to is None) and not (dependent and not linked) \
                    and (linked or not self._held(cur, record)):
                cur.execute("""UPDATE ingest.source_record SET last_seen = %s, last_run = %s, status = 'active'
                                WHERE data_source = %s AND source_key = %s""",
                            (record.observed_at, record.run_id, record.data_source, record.source_key))
                if linked:
                    self._touch_discovered(cur, linked, src.name, record.observed_at)
                    self._write_posture(cur, record, linked)  # kuyruk kararından sonra ilk çalışmada da yazılır
                return ApplyResult("unchanged", linked)
            if dependent:
                assert dep_rule is not None
                return self._process_dependent(cur, record, dep_rule, digest, links, linked, row)
            self._upsert_source_record(cur, record, digest)
            if record.deleted and not linked and method != "manual":
                # Kaynağın sildiğini bildirdiği ve hiçbir CI'a bağlı olmayan nesne CI açmaz, kuyruğa da düşmez; açık
                # adayı varsa kapanır (Q1). Bağlı kaydın silinmesi uzlaştırmayla değerini bırakır (aşağıda).
                self._close_open_candidates(cur, record, "Kaynak nesneyi sildi")
                return ApplyResult("deleted", None, [], "Kaynak nesneyi sildi; bağlı CI yok, CI açılmadı")
            if attach_to is None and not linked and self._ignored(cur, record.data_source, record.source_key):
                # İstisna (K1.3): kayıt saklanır ama çözümlenmez, CI açmaz, bağlanmaz
                return ApplyResult("ignored", None, [], "İstisna: kayıt yok sayılıyor")
            index = PostgresCandidateIndex(cur)
            resolver = IdentityResolver(self.rules, index, links)
            sr = source_record_from_ingest(record)
            # Elle giriş sabit bir CI'a bağlıdır; yazım hatası kimlik dizinini kirletmesin diye anahtar eklemez.
            keys = keys_from_json({}) if method == "manual" else extract_keys(sr)

            if not linked and method != "manual":
                self._lock_identity(cur, keys, resolver.family(record.class_hint))

            if attach_to is not None and method == "import":
                # İlk yükleme mükerrer olarak birleştirilmiş bir CI'ın sys_id'siyle yeniden gelirse kayıt ana CI'a bağlanır
                # (birleştirme geri alınmadıkça mükerrere dönmez; ADR-0094)
                attach_to = self._merged_into(cur, attach_to)
                cur.execute("SELECT 1 FROM cmdb.cmdb_ci WHERE sys_id = %s", (attach_to,))
                held = None if cur.fetchone() else self._admission(cur, record)  # ilk yükleme de politikadan geçer
                if held:
                    return ApplyResult("not_admitted", None, [], held.text)
            if attach_to is not None:
                created = self._ensure_ci(cur, attach_to, record) if method == "import" else False
                self._attach(cur, index, resolver, record, keys, attach_to, method=method, rule="import" if created
                             else method, resolution=None)
                manual = method == "manual"
                self._write_posture(cur, record, attach_to)
                changes = self._reconcile(cur, attach_to, record.run_id, released="Manual" if manual else None,
                                          reason=change_reason or ("manual" if manual else "reconciliation"))
                return ApplyResult("linked", attach_to, changes, "İlk yükleme" if created else "Elle bağlandı")

            sr = replace(sr, customer_scope=self._record_scope(cur, record))  # kimlik müşteri kapsamında (T1.3)
            res = resolver.resolve(sr, keys)
            if res.outcome in (Outcome.RULE_MATCH, Outcome.SCORE_MATCH) and res.ci_sys_id in self._no_merge(
                    cur, record.data_source, record.source_key):
                # İstisna (K1.3): bu kayıt bu CI'a otomatik bağlanmaz; insan karar verir
                res = Resolution(Outcome.REVIEW, None, res.probability, res.rule, res.features,
                                 tuple(c for c in res.candidates if c[0] != res.ci_sys_id),
                                 ("İstisna: bu kayıt eşleşen CI ile birleştirilmez (birleştirme yasağı)",))
            if res.outcome in (Outcome.LINKED, Outcome.RULE_MATCH, Outcome.SCORE_MATCH):
                ci = res.ci_sys_id
                assert ci is not None
                if res.outcome is not Outcome.LINKED:
                    self._attach(cur, index, resolver, record, keys, ci,
                                 method="rule" if res.outcome is Outcome.RULE_MATCH else "score", rule=res.rule,
                                 resolution=res)
                else:
                    # Aile profilin sınıfından: kaydın sınıf ipucu CI'ın sınıfından farklı olabilir (Q1)
                    cls = self._profile_class(index, ci, record.class_hint)
                    index.upsert(CandidateProfile(ci, cls, resolver.family(cls), keys))
                self._close_open_candidates(cur, record, "Kimlik otomatik çözüldü")
                self._write_posture(cur, record, ci)
                observed = self._observation(record, row) if res.outcome is Outcome.LINKED else None
                return ApplyResult(res.outcome.value, ci, self._reconcile(cur, ci, record.run_id, observed=observed),
                                   res.summary_tr)

            if res.outcome is Outcome.NEW:
                if not self.registry.may_create_ci(record.data_source):
                    kind = "unmatched_shadow" if src.lifecycle == "shadow" else "unmatched_retiring"
                    self._enqueue(cur, record, res, kind, priority=5,
                                  note=f"{record.data_source} ({src.lifecycle}) yeni CI açamaz; eşleşmeyen kayıt kapsam "
                                       "farkı olarak raporlanır")
                    return ApplyResult(kind, None, [], res.summary_tr)
                held = self._admission(cur, record)  # CMDB'ye alma politikası (V1, ADR-0103)
                if held:
                    return ApplyResult("not_admitted", None, [], held.text)
                ci = self._create_ci(cur, record)
                self._attach(cur, index, resolver, record, keys, ci, method="rule", rule="yeni CI", resolution=res)
                self._close_open_candidates(cur, record, "Yeni CI açıldı")
                self._write_posture(cur, record, ci)
                return ApplyResult("new", ci, self._reconcile(cur, ci, record.run_id), res.summary_tr)

            if linked and res.outcome is Outcome.REVIEW:
                # Bağlı kayıt bağlı olduğu CI ile çelişiyor: bağ askıya alınır, insan karar verir (Q2, ADR-0111)
                changes = self._suspend_link(cur, record, linked, res)
                self._enqueue(cur, record, res, "review", priority=2, note=SUSPENDED_NOTE)
                return ApplyResult("review", linked, changes, res.summary_tr)
            kind = "review" if res.outcome is Outcome.REVIEW else "insufficient"
            # Kimliği yetersiz kayıt kuyruğa ancak CMDB'ye alınacaksa düşer (alınmayan kayıt analisti meşgul etmez);
            # adayı olan (REVIEW) kayıt var olan bir CI'a bağlanabileceği için her zaman kuyruğa gider
            held = self._admission(cur, record) if kind == "insufficient" and self.registry.may_create_ci(
                record.data_source) else None
            if held:
                return ApplyResult("not_admitted", None, [], held.text)
            self._enqueue(cur, record, res, kind, priority=2 if kind == "review" else 4, note=None)
            return ApplyResult(kind, res.ci_sys_id, [], res.summary_tr)

    # ------------------------------------------------------------------ bağımlı CI kimliği (ADR-0029)
    def _parent_link(self, record: IngestRecord, rule: IdentificationRule) -> tuple[RelationRef | None, str | None]:
        """Bağımlı kaydın ana CI ile ilişkisi: ``parent_relation`` kuralında ilişki (yönü ilişki kurallarından; ör.
        uygulama 'Runs on' sunucu → bu kayıt ebeveyn, vCenter 'Contains' veri merkezi → bu kayıt çocuk) veya
        ``parent_reference`` kuralında başvuru alanının adı."""
        if record.parent is None:
            return None, None
        if rule.parent_relation is not None:
            rel_type, parent_class = rule.parent_relation
            verdict = self.relation_rules.check(record.class_hint, rel_type, parent_class)
            direction = "child" if verdict.outcome == "reversed" else "parent"
            return RelationRef(type=rel_type, direction=direction, target_source_key=record.parent.source_key,
                               target_data_source=record.parent.data_source, target_class_hint=parent_class), None
        return None, rule.parent_reference

    def _process_dependent(self, cur: psycopg.Cursor[Any], record: IngestRecord, rule: IdentificationRule,
                           digest: str, links: PostgresLinkStore, linked: str | None,
                           row: tuple[Any, ...] | None, *, split_ref: str | None = None,
                           move_kind: str = "split") -> ApplyResult:
        """Bağımlı sınıfın kaydı (ADR-0029): ana CI bulunur, yerel anahtar ana CI bağlamında aranır; eşleşme yoksa CI
        açılır. Ana kayıt henüz bağlı değilse kayıt saklanır ve çalışma sonunda yeniden denenir (``deferred``).
        Anahtarlar küresel kimlik dizinine girmez; ana CI ile ilişki veya başvuru alanı kaynak kaydına eklenir.

        ``split_ref``: ana kaydı ayrıldığı için yeniden çözülen kayıt (ADR-0050): bağ ``split`` yöntemiyle, uzlaştırma
        girdi özeti değişmese de (başvuru alanı yeni ana CI) zorla ve ``split`` nedeniyle yapılır. ``move_kind``
        ``merge`` ise (ana CI mükerrer olarak birleştirildi, ADR-0094) bağ ``merge`` yöntemiyle, neden ``merge``."""
        src = self.registry.source(record.data_source)
        if record.parent is None:
            self._upsert_source_record(cur, record, digest)
            note = "Bağımlı sınıfın kaydı ana kaydını bildirmedi; bağlayıcı eşlemesine parent eklenmeli"
            self._enqueue(cur, record, Resolution(Outcome.INSUFFICIENT, reasons=(note,)), "insufficient", priority=4,
                          note=None)
            return ApplyResult("insufficient", None, [], note)
        parent_ci = links.get(record.parent.data_source or record.data_source, record.parent.source_key)
        if parent_ci is None:
            self._upsert_source_record(cur, record, digest)
            return ApplyResult("deferred", None, [], "Ana kayıt henüz bağlı değil; çalışma sonunda yeniden denenir")
        relation, reference = self._parent_link(record, rule)
        attrs = dict(record.attributes)
        if reference:
            attrs[reference] = parent_ci
        rels = list(record.relations)
        if relation is not None and not any(r.type == relation.type and r.target_source_key == relation.target_source_key
                                            for r in rels):
            rels.append(relation)
        stored = record.model_copy(update={"attributes": attrs, "relations": rels})
        self._upsert_source_record(cur, stored, digest)
        # Anahtar kapsamı: kimlik ailesi (uygulama ↔ Tomcat aynı CI) ya da sınıf başına kuralda kaydın sınıfı (aynı ad
        # alanında "web" adlı Deployment ve Service ayrı CI; ADR-0050)
        family = rule.scope(record.class_hint, self.hierarchy.family(record.class_hint))
        keys = dependent_keys(rule, attrs)
        empty = keys_from_json({})
        index = PostgresCandidateIndex(cur)
        resolver = IdentityResolver(self.rules, index, links)
        ci = linked
        how = "bağlı kayıt"
        if ci is None:
            # Paralel tüketicide aynı bağımlı CI'ı iki kaynak aynı anda açmasın (_lock_identity ile aynı gerekçe)
            _advisory_locks(cur, sorted({f"evren:bagimli:{parent_ci}:{family}:{sig}:{val}" for sig, val in keys}))
            for signature, value in keys:
                cur.execute("""SELECT ci_sys_id FROM ingest.dependent_key WHERE parent_ci_sys_id = %s AND family = %s
                                  AND signature = %s AND value = %s""", (parent_ci, family, signature, value))
                hit = cur.fetchone()
                if hit:
                    ci, how = hit[0], f"bağımlı: {signature}"
                    break
        if ci is None and not keys:
            note = "Bağımlı CI'ın kimlik öznitelikleri eksik (" + ", ".join(
                "+".join(e.attributes) for e in rule.ordered()) + ")"
            self._enqueue(cur, record, Resolution(Outcome.INSUFFICIENT, reasons=(note,)), "insufficient", priority=4,
                          note=None)
            return ApplyResult("insufficient", None, [], note)
        outcome = "linked" if linked else "rule_match"
        if ci is None:
            if not self.registry.may_create_ci(record.data_source):
                kind = "unmatched_shadow" if src.lifecycle == "shadow" else "unmatched_retiring"
                note = f"{record.data_source} ({src.lifecycle}) yeni bağımlı CI açamaz"
                self._enqueue(cur, record, Resolution(Outcome.NEW, reasons=(note,)), kind, priority=5, note=None)
                return ApplyResult(kind, None, [], note)
            held = self._admission(cur, stored)  # CMDB'ye alma politikası (V1): bağımlı sınıflar da
            if held:
                return ApplyResult("not_admitted", None, [], held.text)
            ci, how, outcome = self._create_ci(cur, stored), "yeni bağımlı CI", "new"
        if not linked:
            moved_how = "ana CI birleştirildi" if move_kind == "merge" else "ana CI ayrıldı"
            self._attach(cur, index, resolver, stored, empty, ci, method=move_kind if split_ref else "rule",
                         rule=f"{moved_how}:{split_ref}" if split_ref else how, resolution=None)
        for signature, value in keys:
            cur.execute("""INSERT INTO ingest.dependent_key (parent_ci_sys_id, family, signature, value, ci_sys_id,
                                                             data_source)
                           VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                        (parent_ci, family, signature, value, ci, record.data_source))
        self._close_open_candidates(cur, record, "Bağımlı kimlik çözüldü")
        changes = (self._reconcile(cur, ci, None, force=True, reason=move_kind) if split_ref
                   else self._reconcile(cur, ci, record.run_id))
        return ApplyResult(outcome, ci, changes, f"Bağımlı CI: ana CI bağlamında {how}")

    def _move_dependents(self, cur: psycopg.Cursor[Any], data_source: str, source_key: str, old_parent: str,
                         new_parent: str, ref: str, *, depth: int = 0,
                         move_kind: str = "split") -> tuple[int, list[dict[str, Any]]]:
        """Ana kayıt başka bir CI'a ayrılınca (split) onu ana kaydı olarak bildiren bağımlı kayıtları yeni ana CI'a
        taşır (F1-23, ADR-0050). Ayrılan kayıt başka bir makineyi anlatıyorsa onun yazılımı ve dosya sistemleri de o
        makineye aittir.

        * Bağımlı CI'ı yalnızca bu kayıtlar destekliyorsa CI **bütün olarak taşınır**: sys_id korunur, yerel anahtarları
          yeni ana CI'a geçer, başvuru alanı (ör. dosya sisteminin ``computer`` alanı) yeniden uzlaştırılır, ilişki
          (ör. "Runs on") yeni ana CI'a yazılır.
        * Bağımlı CI'ı başka kayıtlar da destekliyorsa (ör. aynı uygulamayı asıl sunucuda başka kaynak da görüyor) CI
          asıl ana CI'da kalır; yalnızca bu kayıtlar yeni ana CI bağlamında yeniden çözülür (var olan bağımlıya bağlanır
          veya yeni bağımlı CI açılır). Yeni ana CI'da aynı yerel anahtarlı bağımlı zaten varsa da böyle yapılır;
          kaynağı kalmayan eski bağımlı CI silinmez (kural 3), eskime kuralıyla emekliye önerilir.
        * Yeniden çözülen kaydın kendi bağımlıları (ör. veritabanı örneği → veritabanı) aynı yolla izler.

        Eski ana CI'daki ilişki satırı silinmez; kaynağın sonraki tam çalışmasında bildirilmediği için biter (ADR-0031).
        Mükerrer birleştirmede (``move_kind="merge"``, ADR-0094) aynı yol ana CI'a taşır; geri alma ``split`` ile döner.
        Dönen değer: taşınan bağımlı kayıt sayısı ve CI değişiklikleri."""
        if depth > 3:  # veritabanı → örnek → sunucu zincirinden derini beklenmez
            return 0, []
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute(
                """SELECT sr.data_source, sr.source_key, sr.class_hint, sr.attributes, sr.lookup, sr.external_ids,
                          sr.context, sr.relations, sr.last_seen, sr.last_run, sr.parent, sr.content_hash, l.ci_sys_id
                     FROM ingest.source_record sr
                     JOIN ingest.identity_link l ON l.active AND l.data_source = sr.data_source
                                                AND l.source_key = sr.source_key
                    WHERE sr.parent IS NOT NULL AND sr.parent->>'source_key' = %s
                      AND coalesce(sr.parent->>'data_source', sr.data_source) = %s AND sr.status <> 'deleted'
                    ORDER BY sr.data_source, sr.source_key""", (source_key, data_source))
            rows = dcur.fetchall()
        by_ci: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_ci.setdefault(r["ci_sys_id"], []).append(r)
        links = PostgresLinkStore(cur)
        moved, changes = 0, []
        for dep_ci, recs in by_ci.items():
            cur.execute("SELECT count(*) FROM ingest.identity_link WHERE ci_sys_id = %s AND active", (dep_ci,))
            whole = cur.fetchone()[0] == len(recs)  # type: ignore[index]
            if whole:
                # Yeni ana CI'da aynı yerel anahtarlı başka bir bağımlı varsa ikisi aynı nesnedir: kayıtlar ona bağlanır
                cur.execute("""SELECT 1 FROM ingest.dependent_key k
                                 JOIN ingest.dependent_key n ON n.parent_ci_sys_id = %s AND n.family = k.family
                                  AND n.signature = k.signature AND n.value = k.value AND n.ci_sys_id <> k.ci_sys_id
                                WHERE k.ci_sys_id = %s AND k.parent_ci_sys_id = %s LIMIT 1""",
                            (new_parent, dep_ci, old_parent))
                whole = cur.fetchone() is None
            if whole:
                cur.execute("""UPDATE ingest.dependent_key SET parent_ci_sys_id = %s
                                WHERE ci_sys_id = %s AND parent_ci_sys_id = %s""", (new_parent, dep_ci, old_parent))
            for r in recs:
                record = _record_from_row(r)
                rule = self.rules.for_class(record.class_hint)
                if rule is None or rule.independent:
                    continue  # ana kaydı olan bağımsız sınıf: kimliği ana CI'a bağlı değildir
                if not whole:
                    cur.execute("""UPDATE ingest.identity_link SET active = false, ended_at = now(), end_reason = %s
                                    WHERE data_source = %s AND source_key = %s AND active""",
                                (f"{'ana CI birleştirildi' if move_kind == 'merge' else 'ana CI ayrıldı'}: {ref}"[:500],
                                 record.data_source, record.source_key))
                res = self._process_dependent(cur, record, rule, r["content_hash"], links, dep_ci if whole else None,
                                              None, split_ref=ref, move_kind=move_kind)
                moved += 1
                changes += res.changes
                self._resolve_relations_of(cur, record.data_source, record.source_key)
                if not whole and res.ci_sys_id and res.ci_sys_id != dep_ci:
                    m, c = self._move_dependents(cur, record.data_source, record.source_key, dep_ci, res.ci_sys_id,
                                                 ref, depth=depth + 1, move_kind=move_kind)
                    moved, changes = moved + m, changes + c
            if not whole:
                cur.execute("SELECT 1 FROM ingest.identity_link WHERE ci_sys_id = %s AND active LIMIT 1", (dep_ci,))
                if cur.fetchone():  # kaynağı kalmayan bağımlı CI son değerleriyle kalır (eskime kuralına bırakılır)
                    changes += self._reconcile(cur, dep_ci, None, released=recs[0]["data_source"])
        return moved, changes

    def resolve_deferred_dependents(self, run_id: UUID, *, passes: int = 3) -> dict[str, int]:
        """Çalışmada ana kaydı henüz bağlı olmadığı için bekletilen bağımlı kayıtları yeniden dener (zincir için
        birkaç tur: veritabanı → örnek → sunucu). Hâlâ bağlanamayan kayıt beklemede kalır; sonraki çalışmada denenir."""
        counts = {"resolved": 0, "orphaned": 0}
        for _ in range(passes):
            with self.conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""SELECT sr.* FROM ingest.source_record sr
                                WHERE sr.last_run = %s AND sr.parent IS NOT NULL AND sr.status <> 'deleted'
                                  AND NOT EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.active
                                                     AND l.data_source = sr.data_source AND l.source_key = sr.source_key)
                                  AND NOT EXISTS (SELECT 1 FROM ingest.match_candidate m WHERE m.status = 'open'
                                                     AND m.data_source = sr.data_source AND m.source_key = sr.source_key)
                                ORDER BY sr.source_key""", (run_id,))
                rows = cur.fetchall()
            progress = waiting = 0
            for row in rows:
                record = _record_from_row(row).model_copy(update={"run_id": run_id})
                res = self._process(record, attach_to=None, method=None)
                progress += bool(res.ci_sys_id)
                waiting += res.outcome == "deferred"
            counts["resolved"] += progress
            counts["orphaned"] = waiting
            if not progress:
                break
        return counts

    # ------------------------------------------------------------------ yetkisiz değişiklik (ADR-0025)
    def _observation(self, record: IngestRecord, row: tuple[Any, ...] | None) -> Observation | None:
        """Kaynağın kendi kaydında boş olmayan bir değerden başka bir değere değişen öznitelikler. Yalnızca gözlemci
        rolündeki kaynak; önceki kayıt silinmiş veya kayıt eski tarihliyse (sıra dışı) gözlem yok."""
        if row is None or not self.policy.enabled or row[3] == "deleted":
            return None
        if self.registry.role_of(record.data_source) not in self.policy.observer_roles:
            return None
        prior_seen: datetime | None = row[2]
        if prior_seen is not None and prior_seen > record.observed_at:
            return None
        old = row[1] or {}
        new = record.model_dump(mode="json")["attributes"]
        changed = frozenset(k for k, v in new.items()
                            if v not in (None, "") and old.get(k) not in (None, "") and old.get(k) != v)
        return Observation(record.data_source, prior_seen, record.observed_at, changed) if changed else None

    def _record_observations(self, cur: psycopg.Cursor[Any], ci: str, cls: str, run_id: UUID | None,
                             observed: Observation, changes: list[dict[str, Any]]) -> int:
        """Gözlemi yapan kaynağın kazandığı, izlenen ve önceden dolu özniteliklerdeki değişimleri yazar."""
        watched = self.policy.watched_for(cls, self.hierarchy)
        written = 0
        for ch in changes:
            if (ch["reason"] != "reconciliation" or ch["source"] != observed.data_source or ch["old"] is None
                    or ch["attribute"] not in observed.attributes or ch["attribute"] not in watched):
                continue
            cur.execute(
                """INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                                                      data_source, run_id, observed_from, observed_at, recorded_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (ci, cls, ch["attribute"], Jsonb(ch["old"]), Jsonb(_jsonable(ch["new"])), observed.data_source,
                 run_id, observed.observed_from, observed.observed_at, self.clock()))
            written += 1
        return written

    def _change_candidates(self, cur: psycopg.Cursor[Any], ci: str, lo: datetime, hi: datetime,
                           now: datetime) -> list[ChangeRecord]:
        """CI'a (``cmdb_ci`` veya ``task_ci``) bağlı, penceresi aralığa değen değişiklik kayıtları. CI Evren'de doğup
        replikaya gittiyse ServiceNow'daki sys_id'si de aranır (``sync.sn_ci_map``)."""
        cur = self.conn.cursor()  # çağıranın imleci sözlük satırı döndürebilir
        cur.execute("SELECT sn_sys_id FROM sync.sn_ci_map WHERE evren_sys_id = %s AND sn_sys_id IS NOT NULL", (ci,))
        ids = [ci, *(r[0] for r in cur.fetchall())]
        cur.execute("SELECT lower(fqdn) FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
        fqdn = (cur.fetchone() or (None,))[0]
        tol = self.policy.tolerance
        # ServiceNow değişiklik kayıtları ve hazırlama kanıtı (ADR-0053). Otomasyon işinin onayı ve türü, aynı makine
        # için açılmış bağlı talepten gelir; talebi olmayan iş "onay istenmedi" sayılır (tek başına yetki vermez).
        cur.execute(
            """SELECT cr.sys_id, cr.number, cr.type, cr.state, cr.approval, cr.start_date, cr.end_date,
                      cr.work_start, cr.work_end, 'servicenow' AS kind
                 FROM ref.sn_change_request cr
                WHERE (cr.cmdb_ci = ANY(%(ids)s::bpchar[])
                       OR EXISTS (SELECT 1 FROM ref.sn_task_ci t
                                   WHERE t.task = cr.sys_id AND t.ci_item = ANY(%(ids)s::bpchar[])))
                  AND ((cr.start_date <= %(hi)s AND cr.end_date >= %(lo)s)
                       OR (cr.work_start <= %(hi)s AND COALESCE(cr.work_end, %(now)s) >= %(lo)s))
               UNION ALL
               SELECT e.sys_id,
                      e.number || CASE WHEN e.kind = 'automation' AND e.request_number IS NOT NULL
                                       THEN ' (' || e.request_number || ')' ELSE '' END,
                      CASE WHEN e.kind = 'automation' THEN coalesce(r.type, e.type) ELSE e.type END, e.state,
                      CASE WHEN e.kind = 'automation' THEN coalesce(r.approval, 'not_requested') ELSE e.approval END,
                      e.start_date, e.end_date, e.work_start, e.work_end, e.kind
                 FROM ref.change_evidence e
                 LEFT JOIN LATERAL (SELECT q.type, q.approval FROM ref.change_evidence q
                                     WHERE e.kind = 'automation' AND q.kind = 'request'
                                       AND q.number = e.request_number AND q.target = e.target
                                     ORDER BY q.sys_updated_on DESC LIMIT 1) r ON true
                WHERE (e.ci_sys_id = ANY(%(ids)s::bpchar[]) OR (e.target IS NOT NULL AND e.target = %(fqdn)s))
                  AND ((e.start_date <= %(hi)s AND e.end_date >= %(lo)s)
                       OR (e.work_start <= %(hi)s AND COALESCE(e.work_end, %(now)s) >= %(lo)s))
                ORDER BY 2 LIMIT 100""",
            {"ids": ids, "fqdn": fqdn, "lo": lo - tol, "hi": hi + tol, "now": now})
        cols = ("sys_id", "number", "type", "state", "approval", "start_date", "end_date", "work_start", "work_end",
                "kind")
        rows = cur.fetchall()
        cur.close()
        return [ChangeRecord.from_row(dict(zip(cols, r, strict=True))) for r in rows]

    def _describe(self, cur: psycopg.Cursor[Any], ci: str, cls: str, rows: list[dict[str, Any]]
                  ) -> tuple[str, dict[str, Any]]:
        """Anomali için CI adı ve öznitelik özeti (Türkçe) ile önem kuralının okuduğu CI alanları."""
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute("SELECT * FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
            current = dcur.fetchone() or {}
        values = {**(current.get("class_attributes") or {}), **{k: v for k, v in current.items()
                                                                 if k != "class_attributes"}}
        fields = self.md.fields_of(cls) if cls in self.hierarchy else {}
        parts = [f"{fields.get(r['attribute'], {}).get('label_tr', r['attribute'])} "
                 f"{r['old_value']} → {r['new_value']}" for r in rows]
        return f"{current.get('name') or ci}: " + "; ".join(parts), values

    def evaluate_config_changes(self, *, limit: int = 200) -> dict[str, int]:
        """Bekleme süresi dolan gözlemleri onaylı değişiklik penceresine göre değerlendirir; açık yetkisiz değişiklik
        anomalilerini sonradan gelen kayda karşı yeniden dener (ADR-0025 §5–6).

        * Çalışma kapanmadıysa gözlem bekler; devre kesici çalışmayı açtıysa ``suppressed`` (anomali yok).
        * CI, kaynak ve gözlem anı başına tek anomali; önem kuralı CI alanlarından.
        * İnsanın ``false_positive``/``resolved`` dediği anomaliye dokunulmaz."""
        counts = {"authorized": 0, "unauthorized": 0, "suppressed": 0, "late_authorized": 0}
        if not self.policy.enabled:
            return counts
        now = self.clock()
        with self.conn.transaction(), self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT c.sys_id, c.ci_sys_id, c.sys_class_name, c.attribute, c.old_value, c.new_value,
                          c.data_source, c.run_id, c.observed_from, c.observed_at,
                          r.run_id IS NOT NULL AS has_run, r.finished_at, r.breaker_state
                     FROM insight.config_change c LEFT JOIN ingest.source_run r ON r.run_id = c.run_id
                    WHERE c.verdict = 'pending' AND GREATEST(c.recorded_at, c.observed_at) <= %s
                    ORDER BY c.recorded_at, c.sys_id LIMIT %s
                      FOR UPDATE OF c SKIP LOCKED""", (now - self.policy.grace, limit))
            groups: dict[tuple[str, str, datetime], list[dict[str, Any]]] = {}
            for r in cur.fetchall():
                if r["has_run"] and r["finished_at"] is None:
                    continue  # çalışma kapanmadan karar verilmez
                groups.setdefault((r["ci_sys_id"], r["data_source"], r["observed_at"]), []).append(r)
            for (ci, ds, observed_at), rows in groups.items():
                ids = [r["sys_id"] for r in rows]
                if rows[0]["breaker_state"] == BreakerState.OPEN.value:
                    cur.execute(
                        """UPDATE insight.config_change SET verdict = 'suppressed', evaluated_at = %s, detail = %s
                            WHERE sys_id = ANY(%s::bpchar[])""",
                        (now, Jsonb({"explanation": "Devre kesici çalışmayı açtı; çalışma güvenilir değil, yetkisiz "
                                                    "değişiklik kararı verilmedi."}), ids))
                    counts["suppressed"] += len(rows)
                    continue
                observed_from = rows[0]["observed_from"]
                candidates = self._change_candidates(cur, ci, observed_from or observed_at, observed_at, now)
                verdict = evaluate(observed_from, observed_at, candidates, self.policy, now)
                text = verdict.explanation(observed_from, observed_at)
                detail = {"explanation": text, "considered": list(verdict.considered), "window": verdict.window}
                if verdict.authorized and verdict.change:
                    cur.execute(
                        """UPDATE insight.config_change SET verdict = 'authorized', evaluated_at = %s,
                                  change_sys_id = %s, change_number = %s, change_kind = %s, detail = %s
                            WHERE sys_id = ANY(%s::bpchar[])""",
                        (now, verdict.change.sys_id, verdict.change.number, verdict.change.kind, Jsonb(detail), ids))
                    counts["authorized"] += len(rows)
                    continue
                summary, values = self._describe(cur, ci, rows[0]["sys_class_name"], rows)
                cur.execute(
                    """INSERT INTO insight.anomaly (kind, severity, ci_sys_id, data_source, detected_at, window_start,
                                                    window_end, details, explanation)
                       VALUES ('unauthorized_change', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                    (self.policy.severity_for(values), ci, ds, now, observed_from, observed_at,
                     Jsonb({"observations": ids, "attributes": [
                         {"attribute": r["attribute"], "old": r["old_value"], "new": r["new_value"]} for r in rows],
                         "run_id": str(rows[0]["run_id"]) if rows[0]["run_id"] else None,
                         "considered": list(verdict.considered)}),
                     f"{summary}. Kaynak: {ds}. {text}"))
                anomaly = cur.fetchone()["sys_id"]  # type: ignore[index]
                cur.execute(
                    """UPDATE insight.config_change SET verdict = 'unauthorized', evaluated_at = %s, anomaly_sys_id = %s,
                              detail = %s WHERE sys_id = ANY(%s::bpchar[])""", (now, anomaly, Jsonb(detail), ids))
                counts["unauthorized"] += len(rows)
            counts["late_authorized"] = self._recheck_unauthorized(cur, now, limit)
        return counts

    def _recheck_unauthorized(self, cur: psycopg.Cursor[Any], now: datetime, limit: int) -> int:
        """Açık yetkisiz değişiklik anomalisini sonradan kaydedilen onaylı değişikliğe karşı yeniden dener (10 dakikada
        bir, ``recheck_days`` boyunca). Kapsanırsa gözlem ``authorized`` olur, anomali ``resolved``; kanıt kalır."""
        cur.execute(
            """SELECT a.sys_id AS anomaly, c.ci_sys_id, c.observed_from, c.observed_at,
                      array_agg(c.sys_id::text ORDER BY c.sys_id) AS ids
                 FROM insight.config_change c JOIN insight.anomaly a ON a.sys_id = c.anomaly_sys_id
                WHERE c.verdict = 'unauthorized' AND a.status IN ('open', 'acknowledged')
                  AND c.observed_at >= %s AND c.evaluated_at <= %s
                GROUP BY 1, 2, 3, 4 ORDER BY 4 LIMIT %s""",
            (now - self.policy.recheck, now - timedelta(minutes=10), limit))
        late = 0
        for g in cur.fetchall():
            ids = list(g["ids"])
            candidates = self._change_candidates(cur, g["ci_sys_id"], g["observed_from"] or g["observed_at"],
                                                 g["observed_at"], now)
            verdict = evaluate(g["observed_from"], g["observed_at"], candidates, self.policy, now)
            if not (verdict.authorized and verdict.change):
                cur.execute("UPDATE insight.config_change SET evaluated_at = %s WHERE sys_id = ANY(%s::bpchar[])",
                            (now, ids))
                continue
            note = (f"Sonradan kaydedilen değişiklik kaydı kapsıyor: {verdict.change.number} "
                    f"({verdict.window} pencere).")
            cur.execute(
                """UPDATE insight.config_change SET verdict = 'authorized', evaluated_at = %s, change_sys_id = %s,
                          change_number = %s, change_kind = %s, detail = detail || %s WHERE sys_id = ANY(%s::bpchar[])""",
                (now, verdict.change.sys_id, verdict.change.number, verdict.change.kind,
                 Jsonb({"late": True, "explanation": note, "window": verdict.window}), ids))
            cur.execute(
                """UPDATE insight.anomaly SET status = 'resolved', related_change = %s,
                          explanation = explanation || ' ' || %s,
                          details = details || %s
                    WHERE sys_id = %s AND status IN ('open', 'acknowledged')""",
                (verdict.change.number, note, Jsonb({"resolution": "late_change_record",
                                                     "resolved_at": now.isoformat()}), g["anomaly"]))
            late += len(ids)
        return late

    # ------------------------------------------------------------------ kısıtlı güvenlik duruşu (ADR-0023)
    def _write_posture(self, cur: psycopg.Cursor[Any], record: IngestRecord, ci: str) -> bool:
        """Bağlı CI'ın duruşunu ``cmdb.ci_security_posture``'a yazar. Yalnızca duruş kaynağı rolündeki etkin/devredilen
        kaynak yazar; aynı CI'ın daha öncelikli (rol içi sırası küçük) kaynağının satırı ezilmez."""
        p = record.posture
        if p is None:
            return False
        ds = record.data_source
        if not self.registry.writes_posture(ds):
            if not self.registry.is_shadow(ds):
                log.warning("Duruş verisi yok sayıldı: %s duruş kaynağı rolünde değil", ds)
            return False
        cur.execute("SELECT data_source FROM cmdb.ci_security_posture WHERE ci_sys_id = %s FOR UPDATE", (ci,))
        row = cur.fetchone()
        if row and row[0] != ds and row[0] in self.registry.sources and self.registry.writes_posture(row[0]) \
                and self.registry.rank_of(row[0]) < self.registry.rank_of(ds):
            return False
        cur.execute(
            """INSERT INTO cmdb.ci_security_posture (ci_sys_id, data_source, protection_status, health_status,
                                                    exposure_level, risk_score, vulnerabilities_critical,
                                                    vulnerabilities_high, last_seen, observed_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (ci_sys_id) DO UPDATE SET data_source = EXCLUDED.data_source,
                 protection_status = EXCLUDED.protection_status, health_status = EXCLUDED.health_status,
                 exposure_level = EXCLUDED.exposure_level, risk_score = EXCLUDED.risk_score,
                 vulnerabilities_critical = EXCLUDED.vulnerabilities_critical,
                 vulnerabilities_high = EXCLUDED.vulnerabilities_high, last_seen = EXCLUDED.last_seen,
                 observed_at = EXCLUDED.observed_at""",
            (ci, ds, p.protection_status, p.health_status, p.exposure_level, p.risk_score, p.vulnerabilities_critical,
             p.vulnerabilities_high, p.last_seen, record.observed_at))
        return True

    # ------------------------------------------------------------------ yardımcılar: kaynak kaydı, bağ, kuyruk
    def _upsert_source_record(self, cur: psycopg.Cursor[Any], record: IngestRecord, digest: str) -> None:
        dumped = record.model_dump(mode="json")
        cur.execute(
            """INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, lookup, external_ids,
                                                 context, relations, content_hash, raw_ref, status, first_seen,
                                                 last_seen, last_changed, last_run, first_run, changed_run, parent)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), %s, %s, %s, %s)
               ON CONFLICT (data_source, source_key) DO UPDATE SET class_hint = EXCLUDED.class_hint,
                 attributes = EXCLUDED.attributes, lookup = EXCLUDED.lookup, external_ids = EXCLUDED.external_ids,
                 context = EXCLUDED.context, relations = EXCLUDED.relations, content_hash = EXCLUDED.content_hash,
                 raw_ref = EXCLUDED.raw_ref,
                 parent = EXCLUDED.parent,
                 status = EXCLUDED.status, last_seen = EXCLUDED.last_seen, last_changed = now(),
                 last_run = EXCLUDED.last_run, changed_run = EXCLUDED.changed_run""",
            (record.data_source, record.source_key, record.class_hint, Jsonb(dumped["attributes"]),
             Jsonb(dumped["lookup"]), Jsonb(dumped["external_ids"]), Jsonb(dumped["context"]),
             Jsonb(dumped["relations"]), digest,
             record.raw_ref, "deleted" if record.deleted else "active", record.observed_at, record.observed_at,
             record.run_id, record.run_id, record.run_id, Jsonb(dumped["parent"]) if dumped.get("parent") else None))

    def _profile_class(self, index: PostgresCandidateIndex, ci: str, class_hint: str) -> str:
        try:
            current = index.profile(ci).class_name
        except KeyError:
            return class_hint
        h = self.hierarchy
        if class_hint in h and current in h and h.compatible(class_hint, current):
            return h.more_specific(class_hint, current)
        return current

    def _attach(self, cur: psycopg.Cursor[Any], index: PostgresCandidateIndex, resolver: IdentityResolver,
                record: IngestRecord, keys: Any, ci: str, *, method: str | None, rule: str | None,
                resolution: Resolution | None) -> None:
        cls = self._profile_class(index, ci, record.class_hint)
        index.upsert(CandidateProfile(ci, cls, resolver.family(cls), keys))
        cur.execute(
            """UPDATE ingest.identity_link SET active = false, ended_at = now(), end_reason = 'yeniden bağlandı'
                WHERE data_source = %s AND source_key = %s AND active AND ci_sys_id <> %s""",
            (record.data_source, record.source_key, ci))
        features = [{"code": f.code, "weight": f.weight, "detail": f.detail}
                    for f in (resolution.features if resolution else ())]
        cur.execute(
            """INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, rule_ref, probability,
                                                features, decided_by)
               SELECT %s, %s, %s, %s, %s, %s, %s, %s
                WHERE NOT EXISTS (SELECT 1 FROM ingest.identity_link
                                   WHERE data_source = %s AND source_key = %s AND active)""",
            (record.data_source, record.source_key, ci, method, rule,
             resolution.probability if resolution else None, Jsonb(features), self.actor,
             record.data_source, record.source_key))
        # Yeniden bağlanan kaydın askıdaki bağı geçmiş olarak kalır, askı işareti kalkar (Q2, ADR-0111)
        cur.execute("""UPDATE ingest.identity_link SET suspended = false
                        WHERE data_source = %s AND source_key = %s AND suspended""",
                    (record.data_source, record.source_key))
        self._clear_hold(cur, record)  # CI'a bağlanan kayıt artık "alınmadı" değildir (Q1)

    @staticmethod
    def _link_blockers(cur: psycopg.Cursor[Any], row: Mapping[str, Any], ci: str) -> list[Any]:
        """Kuyruktaki kaydın ``ci``'a bağlanmasını engelleyen seri/UUID çelişkileri (API ile aynı kural, dedup)."""
        with cur.connection.cursor(row_factory=dict_row) as dcur:
            dcur.execute(LINKED_RECORDS_SQL, (ci, row["data_source"], row["source_key"]))
            others = [(r["data_source"], strong_keys_of(r)) for r in dcur.fetchall()]
        return link_blockers(strong_keys_of(row), others)

    def _suspend_link(self, cur: psycopg.Cursor[Any], record: IngestRecord, ci: str,
                      res: Resolution) -> list[dict[str, Any]]:
        """Bağlı CI'ıyla kimlik çelişkisi veren kaydın bağını askıya alır (Q2, ADR-0111).

        Askıdaki bağ etkin değildir: kaynağın yeni değerleri ve ilişkileri CI'a yazılmaz, keşif tarihi ilerlemez.
        CI'ın bugünkü değerleri ve bu kaynağın bildirdiği ilişkiler son doğru hâlinde kalır (yıkıcı değildir; değer
        boşaltılmaz, ilişki bitirilmez); başka kaynak bildiriyorsa onunki kazanır. CI'ın kimlik profili değişmez: kayıt
        düzelmiş veriyle yeniden gelirse kimlik kuralı onu aynı CI'a bağlar ve askı kalkar (``_attach``)."""
        what = sorted({CONFLICT_TR.get(f.code, f.code) for f in res.features if f.code.endswith("_conflict")})
        cur.execute(
            """UPDATE ingest.identity_link SET active = false, suspended = true, ended_at = now(), end_reason = %s
                WHERE data_source = %s AND source_key = %s AND active""",
            (f"askıya alındı: {', '.join(what) or 'kimlik'} çelişkisi"[:500], record.data_source, record.source_key))
        return self._reconcile(cur, ci, record.run_id, reason="suspension")

    @staticmethod
    def _clear_hold(cur: psycopg.Cursor[Any], record: IngestRecord) -> None:
        """CMDB'ye alma bekletmesi yalnız CI açılmayı bekleyen kayıt içindir: CI'a bağlanan ya da insan kararı bekleyen
        kaydın bekletme satırı kalkar (alınmayanlar ekranı ve Veri akışı onu "alınmadı" saymaz; yeniden değerlendirme
        onu boşuna işlemez)."""
        cur.execute("DELETE FROM ingest.admission_hold WHERE data_source = %s AND source_key = %s",
                    (record.data_source, record.source_key))

    def _enqueue(self, cur: psycopg.Cursor[Any], record: IngestRecord, res: Resolution, kind: str, *, priority: int,
                 note: str | None) -> None:
        reason = res.summary_tr if note is None else f"{note}. {res.summary_tr}"
        cur.execute(
            """INSERT INTO ingest.match_candidate (data_source, source_key, reason, candidate_ci, probability, features,
                                                  candidates, priority, kind)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (data_source, source_key) WHERE status = 'open' DO UPDATE SET reason = EXCLUDED.reason,
                 candidate_ci = EXCLUDED.candidate_ci, probability = EXCLUDED.probability, features = EXCLUDED.features,
                 candidates = EXCLUDED.candidates, priority = EXCLUDED.priority, kind = EXCLUDED.kind""",
            (record.data_source, record.source_key, reason[:2000], res.ci_sys_id, res.probability,
             Jsonb([{"code": f.code, "weight": f.weight, "detail": f.detail} for f in res.features]),
             Jsonb([{"sys_id": c, "probability": round(p, 5)} for c, p in res.candidates]), priority, kind))
        self._clear_hold(cur, record)  # kuyruktaki kayıt "bekliyor"dur, "alınmadı" değil (Q1)

    def _close_open_candidates(self, cur: psycopg.Cursor[Any], record: IngestRecord, note: str) -> None:
        cur.execute(
            """UPDATE ingest.match_candidate SET status = 'expired', decided_by = %s, decided_at = now(),
                      decision_note = %s
                WHERE data_source = %s AND source_key = %s AND status = 'open'""",
            (self.actor, note, record.data_source, record.source_key))

    # ------------------------------------------------------------------ golden record
    def _create_ci(self, cur: psycopg.Cursor[Any], record: IngestRecord) -> str:
        cur.execute(
            """INSERT INTO cmdb.cmdb_ci (sys_class_name, discovery_source, first_discovered, sys_created_by,
                                         sys_updated_by)
               VALUES (%s, %s, %s, %s, %s) RETURNING sys_id""",
            (record.class_hint, record.data_source, record.observed_at, self.actor, self.actor))
        sys_id = cur.fetchone()[0]  # type: ignore[index]
        self._outbox(cur, sys_id, "cmdb.ci.created.v1", {"sys_id": sys_id, "class": record.class_hint,
                                                         "data_source": record.data_source})
        return sys_id

    # ------------------------------------------------------------------ CMDB'ye alma (V1, F1-50, ADR-0103)
    def _admission_rules(self) -> list[AdmissionRule]:
        """Yürürlükteki alma kuralları: panelden yayınlanan politika dağıtım beklemeden geçerli (politika katmanı, 30 sn
        önbellek; alım tüketicisinin uzun ömürlü deposu da güncel kuralı görür). Okunamazsa dağıtılmış değer."""
        now = time.monotonic()
        cached = self.__dict__.get("_adm_cache")
        if cached and now - cached[0] < 30:
            return cached[1]
        layer = self.__dict__.setdefault("_adm_layer", PolicyLayer(self.md))
        try:
            with self.conn.transaction():  # kaydın işleminde: hata yalnız bu adımı geri alır
                rules = layer.current(self.conn).admission_rules
        except psycopg.Error as exc:
            log.warning("yürürlükteki alma politikası okunamadı, dağıtılmış değer kullanılıyor (%s)", type(exc).__name__)
            rules = self.md.admission_rules
        self._adm_cache = (now, rules)
        return rules

    def _held(self, cur: psycopg.Cursor[Any], record: IngestRecord) -> bool:
        cur.execute("SELECT 1 FROM ingest.admission_hold WHERE data_source = %s AND source_key = %s",
                    (record.data_source, record.source_key))
        return cur.fetchone() is not None

    def _admission(self, cur: psycopg.Cursor[Any], record: IngestRecord) -> Decision | None:
        """Yeni CI açılacak kayıt için alma kararı (V1, ADR-0103). Alınmayan ya da bekletilen kayıt saklanır ve nedeni
        ``ingest.admission_hold``'a yazılır; açık kuyruk kaydı varsa kapanır (alınmayan kayıt analisti meşgul etmez).
        Alınan kaydın bekletme satırı silinir."""
        rules = self._admission_rules()
        decision = None
        if any(r.enabled for r in rules):
            cur.execute("SELECT first_seen FROM ingest.source_record WHERE data_source = %s AND source_key = %s",
                        (record.data_source, record.source_key))
            row = cur.fetchone()
            decision = decide(rules, cls=record.class_hint, role=self.registry.role_of(record.data_source),
                              attributes=record.attributes, first_seen=(row[0] if row and row[0] else record.observed_at),
                              now=self.clock(), hierarchy=self.hierarchy)
        if decision is None:
            self._clear_hold(cur, record)
            return None
        rule = decision.rule
        cur.execute(
            """INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action, reason,
                                                  until)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (data_source, source_key) DO UPDATE
                 SET class_name = EXCLUDED.class_name, rule_id = EXCLUDED.rule_id, rule_label = EXCLUDED.rule_label,
                     action = EXCLUDED.action, reason = EXCLUDED.reason, until = EXCLUDED.until, last_checked = now()""",
            (record.data_source, record.source_key, record.class_hint, rule.id, rule.label, rule.action, rule.reason,
             decision.until))
        self._close_open_candidates(cur, record, f"CMDB'ye alma politikası: {rule.label}")
        return decision

    def recheck_admission(self, *, limit: int = 500, due_only: bool = False) -> dict[str, int]:
        """Bekletilen kayıtların yeniden değerlendirilmesi (V1): bekleme süresi dolan ya da kuralı değişen (kapanan,
        kaldırılan) kayıt, kaynak onu yeniden göndermeden de alınır; yalnız değişenleri gönderen kaynakta kayıt bir daha
        gelmeyebilir. En uzun süredir bakılmayan kayıtlardan başlanır; kayıt her zamanki yoldan (kimlik çözümlemesi,
        politika) geçer."""
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT sr.* FROM ingest.admission_hold h
                             JOIN ingest.source_record sr USING (data_source, source_key)
                            WHERE sr.status IN ('active', 'missing')
                              AND (NOT %s OR (h.until IS NOT NULL AND h.until <= %s))
                            ORDER BY h.last_checked LIMIT %s""", (due_only, self.clock(), limit))
            rows = cur.fetchall()
        out = {"checked": 0, "admitted": 0}
        for row in rows:
            res = self.apply(_record_from_row(row))
            out["checked"] += 1
            if res.outcome == "not_admitted" or not res.ci_sys_id:
                continue  # hâlâ bekletilen ya da kuyruğa düşen kayıt "alındı" sayılmaz (Q1)
            out["admitted"] += 1
            self._admitted_relations(row["data_source"], row["source_key"])
        return out

    def _admitted_relations(self, data_source: str, source_key: str) -> None:
        """Bekletmeden alınan kaydın ilişkileri: ilişkiler kaynak çalışması kapanınca yazılır, ama yeniden
        değerlendirmeyle alınan kayıt bir çalışmada değildir. Kaydın bildirdiği ilişkiler ve aynı kaynakta ona işaret
        eden kayıtların ilişkileri hemen yazılır (iki uç da CI'a bağlıysa; başka kaynağın işaret ettikleri o kaynağın
        bir sonraki çalışmasında)."""
        with self.conn.transaction(), self.conn.cursor() as cur:
            self._resolve_relations_of(cur, data_source, source_key)
            self._write_relations(cur, data_source, sql.SQL("sr.relations @> %s::jsonb"),
                                  json.dumps([{"target_source_key": source_key}]))

    def _ensure_ci(self, cur: psycopg.Cursor[Any], sys_id: str, record: IngestRecord) -> bool:
        if not _SYSID.match(sys_id):
            raise ValueError("sys_id 32 haneli küçük harf onaltılık olmalı")
        cur.execute(
            """INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, discovery_source, first_discovered, sys_created_by,
                                         sys_updated_by)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sys_id) DO NOTHING RETURNING sys_id""",
            (sys_id, record.class_hint, record.data_source, record.observed_at, self.actor, self.actor))
        created = cur.fetchone() is not None
        if created:
            self._outbox(cur, sys_id, "cmdb.ci.created.v1", {"sys_id": sys_id, "class": record.class_hint,
                                                             "data_source": record.data_source, "import": True})
        return created

    def _discovers(self, data_source: str) -> bool:
        """Keşif tarihini yalnız etkin ya da devredilen keşif kaynağı yazar: gölgedeki ve emekli ürün golden record'a
        dokunmaz (ADR-0009; Q1)."""
        return (self.registry.role_of(data_source) in DISCOVERY_ROLES
                and self.registry.source(data_source).lifecycle in ("active", "retiring"))

    def _touch_discovered(self, cur: psycopg.Cursor[Any], ci: str, data_source: str, observed: datetime) -> None:
        if self._discovers(data_source):
            cur.execute("""UPDATE cmdb.cmdb_ci SET last_discovered = %s
                            WHERE sys_id = %s AND (last_discovered IS NULL OR last_discovered < %s)""",
                        (observed, ci, observed))

    def _coerce(self, attribute: str, value: Any, fdef: dict[str, Any] | None) -> tuple[str, Any] | None:
        """Kararı fiziksel kolona veya sözlükteki JSONB alanına yerleştirir; yerleşemiyorsa ``None``."""
        if attribute in SYSTEM_MANAGED:
            return None
        if attribute in CORE_COLUMNS:
            if attribute in REFERENCE_COLUMNS:
                return ("column", value) if isinstance(value, str) and _SYSID.match(value) else None
            if attribute in SMALLINT_COLUMNS:
                try:
                    return "column", int(value)
                except (TypeError, ValueError):
                    return None
            if attribute in NUMERIC_COLUMNS:
                try:
                    number = Decimal(str(value).strip())
                except (ArithmeticError, ValueError):
                    return None
                if not number.is_finite() or number < 0:
                    return None
                return "column", number.quantize(NUMERIC_COLUMNS[attribute], rounding=ROUND_HALF_UP)
            if attribute in BOOLEAN_COLUMNS:
                if isinstance(value, bool):
                    return "column", value
                text = str(value).strip().lower()
                return ("column", text in ("true", "1", "yes", "evet")) if text in (
                    "true", "false", "1", "0", "yes", "no", "evet", "hayır") else None
            return "column", value if isinstance(value, str) else str(value)
        if fdef is None or fdef.get("storage", "jsonb") != "jsonb":
            return None
        cast = _JSON_TYPES.get(fdef.get("type", "string"), str)
        try:
            return "jsonb", cast(value)
        except (TypeError, ValueError):
            return None

    def _companies(self) -> dict[str, list[tuple[str, bool]]]:
        """Şirket kayıtları, karşılaştırma anahtarına göre (ilk gereken anda bir kez okunur)."""
        if self._company_index is None:
            index: dict[str, list[tuple[str, bool]]] = {}
            with self.conn.cursor() as cur:
                # Takma ad satırı dışarıda: anahtar kanonik kayda tek başına uyar (ADR-0099)
                cur.execute("SELECT sys_id, name, manufacturer FROM ref.core_company WHERE canonical IS NULL")
                for sid, name, maker in cur.fetchall():
                    index.setdefault(company_key(name), []).append((sid, bool(maker)))
            self._company_index = index
        return self._company_index

    def _resolve_name(self, attribute: str, value: Any) -> tuple[Any, str | None]:
        """Ad olarak gelen başvuru değerini kayda çözer (C1.4): ``(sys_id, None)`` ya da ``(None, neden)``. sys_id
        olarak gelen ya da ad çözümü olmayan alanın değeri olduğu gibi döner."""
        if attribute not in NAME_RESOLVED or not isinstance(value, str) or _SYSID.match(value) or not value.strip():
            return value, None
        sid, why = resolve_company(value, self.normalization, self._companies())
        return sid, (why or None)

    def _canonical_map(self) -> dict[str, dict[str, str]]:
        """Kanonik eşlemeler (M1.2, ADR-0099): tablo → takma ad sys_id → kanonik sys_id (bir turda bir kez okunur)."""
        if self._canonical is None:
            out: dict[str, dict[str, str]] = {}
            with self.conn.cursor() as cur:
                for t in CANONICAL_TABLES:
                    cur.execute(sql.SQL("SELECT sys_id, canonical FROM {} WHERE canonical IS NOT NULL").format(
                        sql.Identifier("ref", REFERENCE_TABLES[t].db_table)))
                    out[t] = {a.strip(): c.strip() for a, c in cur.fetchall()}
            self._canonical = out
        return self._canonical

    def _resolve_canonical(self, fdef: Mapping[str, Any] | None, value: Any) -> Any:
        """Başvurusu takma ada (kaynaktaki mükerrer) düşen değer kanonik kayıtla yazılır (ADR-0099). Kaynağın yazdığı
        değer "bu değer nereden geldi?" sorusunda ``normalized_from`` olarak kalır."""
        target = (fdef or {}).get("reference")
        if target not in CANONICAL_TABLES or not isinstance(value, str) or not _SYSID.match(value):
            return value
        return self._canonical_map()[target].get(value, value)

    def _platform_source(self) -> str | None:
        """Platform rolündeki etkin veri kaynağı (eskime, yaşam döngüsü ve müşteri kapsamı değerlerini taşır)."""
        if not hasattr(self, "_platform_name"):
            self._platform_name = next(
                (d["name"] for d in self.md.data_sources
                 if self.registry.roles[d["role"]].kind == "platform" and d.get("lifecycle", "active") == "active"), None)
        return self._platform_name

    def _customer_scope_input(self, cur: psycopg.Cursor[Any], rows: Sequence[Any]) -> SourceValues | None:
        """Bağlı kaynak kayıtlarının bildirdiği müşteri kapsamı (T1, ADR-0102) → ``company`` adayı. Yalnız tek bir kapsam
        varsa ve müşteri bayraklı tek bir şirkete çözülüyorsa; elle, ITSM ve hazırlama kaynağı her zaman kazanır."""
        scopes = {r[5] for r in rows if len(r) > 5 and r[5]}
        self._scope_names = self.__dict__.get("_scope_names") or {}
        platform = self._platform_source()
        if len(scopes) != 1 or platform is None:
            return None
        scope = next(iter(scopes))
        company = self._customer_company(cur, scope)
        if company is None:
            return None
        observed = max((r[2] for r in rows if len(r) > 5 and r[5]), default=self.clock())
        self._scope_names[company] = scope
        return SourceValues(platform, {"company": company}, observed)

    def _parent_company_input(self, cur: psycopg.Cursor[Any], ci: str) -> SourceValues | None:
        """Bağımlı CI'ın şirketi (T1.6, ADR-0102): ana CI'ın şirketi Platform rolüyle en düşük öncelikte ``company``
        adayıdır. Ağ adaptörü, disk ya da arayüz ana CI'ın parçasıdır; kimin olduğu ana CI'dan bellidir. Şirketi boş
        kalırsa müşteri personeli kendi sunucusunun bağımlılarını göremez. Yalnız tek ana CI'ı olan ve ana CI'ın şirketi
        dolu olan bağımlıda; elle, ITSM ve hazırlama kaynağının şirketi her zaman kazanır (Platform türetmesi, kural 5)."""
        platform = self._platform_source()
        if platform is None:
            return None
        cur.execute("""SELECT DISTINCT c.sys_id, c.company, coalesce(c.name, '(adsız)'), c.sys_updated_on
                         FROM ingest.dependent_key k JOIN cmdb.cmdb_ci c ON c.sys_id = k.parent_ci_sys_id
                        WHERE k.ci_sys_id = %s""", (ci,))
        parents = cur.fetchall()
        if len(parents) != 1 or not parents[0][1]:
            return None
        _, company, name, updated = parents[0]
        self._parent_names = {**self.__dict__.get("_parent_names", {}), company: name}
        return SourceValues(platform, {"company": company}, updated or self.clock())

    def _record_scope(self, cur: psycopg.Cursor[Any], record: IngestRecord) -> str | None:
        """Kaydın müşteri kapsamı (T1.3, ADR-0102): kimlik bu kapsamda aranır.

        1. Bağlayıcı örneğinin bildirdiği kapsam (``context.customer_scope``) → müşteri bayraklı kanonik şirket;
           çözülmezse ``?<anahtar>`` belirteci (hiçbir CI'ın müşterisine eşit değildir: adla eşleşmez, küresel kimlik
           başka müşteriye uyarsa kuyruk).
        2. Yoksa kaydın kendi şirketi, kaynağın rolü bu sınıfta şirket yazmaya yetkiliyse (elle, ITSM, hazırlama):
           müşteri şirketiyse onun kanonik kaydı, değilse kapsamsız.
        3. Yoksa kapsamsız (sağlayıcının ya da bilinmeyen)."""
        scope = (record.context or {}).get("customer_scope")
        if isinstance(scope, str) and scope.strip():
            return self._customer_company(cur, scope) or "?" + ascii_fold(scope).strip().lower()
        company = (record.attributes or {}).get("company")
        if not isinstance(company, str) or not company.strip():
            return None
        auth = self.reconciler.authorized(record.class_hint, "company") or {}
        if self.registry.role_of(record.data_source) not in auth:
            return None
        if re.fullmatch(r"[0-9a-f]{32}", company):
            cur.execute("SELECT ref.customer_of(%s)", (company,))
            row = cur.fetchone()
            return row[0] if row else None
        return self._customer_company(cur, company)

    def _customer_company(self, cur: psycopg.Cursor[Any], name: str) -> str | None:
        """Kapsamdaki müşteri adı → müşteri bayraklı kanonik şirket (tek ad anahtarı); bulunamaz ya da birden çoksa yok."""
        cache = self.__dict__.setdefault("_customer_cache", {})
        if name not in cache:
            cur.execute("""SELECT sys_id FROM ref.core_company
                            WHERE name_key = meta.name_key(%s, true) AND canonical IS NULL AND customer LIMIT 2""",
                        (name,))
            found = cur.fetchall()
            cache[name] = found[0][0] if len(found) == 1 else None
        return cache[name]

    def _resolve_choice(self, fdef: Mapping[str, Any] | None, attribute: str, value: Any) -> Any:
        """Seçim alanında liste dışı değer eşlenen eski değerse liste değerine çevrilir (C1.8b, ADR-0090). Listedeki ya
        da eşlemesi olmayan değer olduğu gibi kalır (ServiceNow da seçim alanında serbest metni saklar)."""
        if not fdef or not fdef.get("choice") or not isinstance(value, str):
            return value
        key = (fdef.get("_table", "cmdb_ci"), attribute)
        aliases = self.choice_aliases.get(key)
        if not aliases or value in self.choice_listed.get(key, ()):
            return value
        return aliases.get(ascii_fold(value).strip().lower(), value)

    def _reconcile(self, cur: psycopg.Cursor[Any], ci: str, run_id: UUID | None, *,
                   released: str | Iterable[str] | None = None, reason: str = "reconciliation",
                   force: bool = False, observed: Observation | None = None) -> list[dict[str, Any]]:
        """CI'ın etkin bağlı kaynak kayıtlarını uzlaştırır.

        ``released``: CI'dan değer çekilen veri kaynağı (veya kaynakları) — ayırmada ayrılan kaynak, elle düzenlemede
        değeri kaldırılan Manual, birleştirmenin geri alınmasında mükerrere dönen kaynaklar. Önceki kazananı bu kaynak
        olan ve artık hiçbir kaynağın bildirmediği öznitelikler temizlenir; denetimde neden ayırmada ``split``, elle
        düzenlemede ``manual``.

        ``observed``: kaydı yeni işlenen kaynağın kendi kaydında değişen öznitelikler (ADR-0025). Bu kaynağın kazandığı
        ve izlenen özniteliklerdeki golden record değişimi ``insight.config_change``'e gözlem olarak yazılır.
        """
        cur.execute(
            """SELECT sr.data_source, sr.attributes, sr.last_seen, sr.content_hash, sr.first_seen,
                      sr.context->>'customer_scope'
                 FROM ingest.identity_link l
                 JOIN ingest.source_record sr USING (data_source, source_key)
                WHERE l.ci_sys_id = %s AND l.active AND sr.status IN ('active', 'missing')
                ORDER BY sr.data_source, sr.source_key""", (ci,))
        rows = cur.fetchall()
        scope_input = self._customer_scope_input(cur, rows)
        # Bağımlı CI ana CI'ın şirketini taşır (T1.6); kaynak örneğinin bildirdiği kapsam varsa o kullanılır
        parent_input = self._parent_company_input(cur, ci) if scope_input is None else None
        blocks = self._attribute_blocks(cur, ci)
        digest_input: list[Any] = [[r[0], r[3], r[2].isoformat()] for r in rows]
        if blocks:  # istisna yoksa özet eskisiyle aynı kalır (gereksiz yeniden uzlaştırma yok)
            digest_input.append(["istisna", sorted(blocks)])
        if scope_input is not None:  # kapsamın çözüldüğü şirket değişince yeniden uzlaştırılır (ADR-0102)
            digest_input.append(["kapsam", sorted(scope_input.values.items())])
        if parent_input is not None:  # ana CI'ın şirketi değişince bağımlı yeniden uzlaştırılır (T1.6)
            digest_input.append(["ana", sorted(parent_input.values.items())])
        input_hash = hashlib.sha256(json.dumps(digest_input).encode()).hexdigest()
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute("SELECT * FROM cmdb.cmdb_ci WHERE sys_id = %s FOR UPDATE", (ci,))
            current = dcur.fetchone()
            dcur.execute("SELECT input_hash, winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", (ci,))
            state = dcur.fetchone()
        if current is None:
            raise LookupError(f"CI yok: {ci}")
        if state and state["input_hash"] == input_hash and not force:
            return []
        cur.execute("SELECT class_name FROM ingest.identity_profile WHERE ci_sys_id = %s", (ci,))
        prof = cur.fetchone()
        cls = current["sys_class_name"]
        changes: list[dict[str, Any]] = []
        if prof and prof[0] != cls and self.hierarchy.compatible(prof[0], cls):
            new_cls = self.hierarchy.more_specific(prof[0], cls)
            if new_cls != cls:
                changes.append({"attribute": "sys_class_name", "old": cls, "new": new_cls, "source": None,
                                "reason": "reclassification"})
                cls = new_cls

        # İstisna (K1.3): engellenen (alan, kaynak) değeri uzlaştırmaya girmez; sıradaki yetkili kaynak kazanır
        inputs = [SourceValues(r[0], {k: v for k, v in (r[1] or {}).items() if (k, r[0]) not in blocks}
                               if blocks else r[1], r[2]) for r in rows]
        if scope_input is not None:  # müşteri kapsamı (ADR-0102): Platform rolüyle en düşük öncelik
            inputs.append(scope_input)
        if parent_input is not None:  # bağımlının şirketi ana CI'dan (T1.6): Platform rolüyle en düşük öncelik
            inputs.append(parent_input)
        report = self.reconciler.reconcile_report(cls, inputs, self.clock())
        fields = self.md.fields_of(cls)
        columns: dict[str, Any] = {}
        attrs = dict(current["class_attributes"] or {})
        winners: dict[str, Any] = {}
        dropped: dict[str, Any] = {}
        for name, d in report.decisions.items():
            resolved, why = self._resolve_name(name, d.value)
            resolved = self._resolve_canonical(fields.get(name), resolved)
            resolved = self._resolve_choice(fields.get(name), name, resolved)
            placed = self._coerce(name, resolved, fields.get(name)) if resolved is not None else None
            if placed is None:
                dropped[name] = {"value": _jsonable(d.value), "source": d.data_source,
                                 "reason": why or "Sözlükte bu sınıf için alan yok veya tip/biçim uyumsuz"}
                continue
            where, value = placed
            winners[name] = {"source": d.data_source, "role": d.role, "reason": d.reason, "basis": d.basis,
                             "observed_at": d.observed_at.isoformat(), "overridden": [list(o) for o in d.overridden],
                             "unauthorized": list(d.unauthorized), "shadow": [list(s) for s in d.shadow]}
            if scope_input is not None and name == "company" and d.data_source == scope_input.data_source:
                # Müşteri kapsamı (ADR-0102): değerin nereden geldiği açık yazılır
                winners[name]["reason"] = (f"Müşteri kapsamı: kaynak örneği müşteriyi bildirdi "
                                           f"({self._scope_names.get(d.value, '?')}); elle, ITSM ve talep önce gelir")
            if parent_input is not None and name == "company" and d.data_source == parent_input.data_source:
                winners[name]["reason"] = (f"Ana CI'dan: bağımlı CI ana CI'ın şirketini taşır "
                                           f"({self._parent_names.get(d.value, '?')}); elle, ITSM ve talep önce gelir")
            if resolved is not d.value:  # kaynağın yazdığı ad (ör. "HPE"): "bu değer nereden geldi?" sorusunda görünür
                winners[name]["normalized_from"] = d.value
            excepted = sorted(src for attr, src in blocks if attr == name)
            if excepted:
                winners[name]["excepted"] = excepted
            old = current[name] if where == "column" else attrs.get(name)
            if old != value:
                changes.append({"attribute": name, "old": _jsonable(old), "new": _jsonable(value), "source": d.data_source,
                                "reason": reason})
                if where == "column":
                    columns[name] = value
                else:
                    attrs[name] = value
        released_set = {released} if isinstance(released, str) else set(released or ())
        if released_set and state:
            for name, prev in (state["winners"] or {}).items():
                if prev.get("source") not in released_set or name in report.decisions:
                    continue
                in_column = name in CORE_COLUMNS
                old = current.get(name) if in_column else attrs.get(name)
                if old is None:
                    continue
                if in_column:
                    columns[name] = None
                else:
                    attrs.pop(name, None)
                changes.append({"attribute": name, "old": _jsonable(old), "new": None, "source": prev.get("source"),
                                "reason": "split" if reason == "reconciliation" else reason})
        if cls != current["sys_class_name"]:
            columns["sys_class_name"] = cls
        discovered = [r[2] for r in rows if self._discovers(r[0])]
        if discovered and (current["last_discovered"] is None or max(discovered) > current["last_discovered"]):
            columns["last_discovered"] = max(discovered)
        writers = [r[4] for r in rows if self.registry.source(r[0]).lifecycle in ("active", "retiring")]
        if current["first_discovered"] is None and writers:
            columns["first_discovered"] = min(writers)
        if attrs != (current["class_attributes"] or {}):
            columns["class_attributes"] = Jsonb(attrs)
        if columns:
            columns["sys_updated_by"] = self.actor
            # Kolon adları sabit kümelerden (CORE_COLUMNS ve sistem alanları) gelir; yine de tanımlayıcı olarak kaçışlanır.
            query = sql.SQL("UPDATE cmdb.cmdb_ci SET {} WHERE sys_id = %s").format(
                sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in columns))
            cur.execute(query, (*columns.values(), ci))
        for ch in changes:
            cur.execute(
                """INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, old_value, new_value, data_source,
                                               actor, reason, correlation)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (ci, cls, ch["attribute"], Jsonb(ch["old"]), Jsonb(ch["new"]), ch["source"], self.actor, ch["reason"],
                 Jsonb({"run_id": str(run_id) if run_id else None})))
        if observed is not None:
            self._record_observations(cur, ci, cls, run_id, observed, changes)
        conflicts = {name: [list(a) for a in attempts] for name, attempts in report.rejected.items()}
        if dropped:
            conflicts["_dropped"] = dropped
        cur.execute(
            """INSERT INTO cmdb.ci_reconciliation_state (ci_sys_id, winners, conflicts, input_hash, computed_at)
               VALUES (%s, %s, %s, %s, now())
               ON CONFLICT (ci_sys_id) DO UPDATE SET winners = EXCLUDED.winners, conflicts = EXCLUDED.conflicts,
                 input_hash = EXCLUDED.input_hash, computed_at = now()""",
            (ci, Jsonb(winners), Jsonb(conflicts), input_hash))
        if changes:
            self._outbox(cur, ci, "cmdb.ci.changed.v1", {
                "sys_id": ci, "class": cls, "run_id": str(run_id) if run_id else None,
                "changes": [{k: ch[k] for k in ("attribute", "old", "new", "source")} for ch in changes]})
        if any(ch["attribute"] == "company" for ch in changes):
            self._cascade_company(cur, ci, run_id)
        return changes

    def _cascade_company(self, cur: psycopg.Cursor[Any], ci: str, run_id: UUID | None) -> None:
        """Ana CI'ın şirketi değişti: bağımlıları yeniden uzlaştırılır (T1.6; girdi özetlerinde ana CI'ın şirketi var,
        değişmeyen bağımlı yazılmaz). Bağımlının bağımlısı da aynı yoldan; derinlik sınırlıdır."""
        depth = self.__dict__.get("_cascade_depth", 0)
        if depth >= 3:
            return
        cur.execute("SELECT DISTINCT ci_sys_id FROM ingest.dependent_key WHERE parent_ci_sys_id = %s AND ci_sys_id <> %s",
                    (ci, ci))
        dependents = [r[0] for r in cur.fetchall()]
        self._cascade_depth = depth + 1
        try:
            for dep in dependents:
                self._reconcile(cur, dep, run_id)
        finally:
            self._cascade_depth = depth

    def _outbox(self, cur: psycopg.Cursor[Any], ci: str, event_type: str, payload: dict[str, Any]) -> None:
        cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                    "VALUES ('cmdb_ci', %s, %s, %s)", (ci, event_type, Jsonb(payload)))

    # ------------------------------------------------------------------ ilişkiler
    def _resolve_relations(self, cur: psycopg.Cursor[Any], run_id: UUID, data_source: str) -> None:
        """Çalışmadaki kayıtların ilişkilerini, iki uç da CI'a bağlıysa ``cmdb_rel_ci``'a yazar."""
        self._write_relations(cur, data_source, sql.SQL("sr.last_run = %s"), run_id)

    def _resolve_relations_of(self, cur: psycopg.Cursor[Any], data_source: str, source_key: str) -> None:
        """Tek kaynak kaydının ilişkileri (ayırmadan sonra yeni CI'a). Asıl CI'da kalan eski ilişki satırları
        silinmez; yıkıcı işlem olduğu için eskime kuralına bırakılır (CLAUDE.md kural 4)."""
        self._write_relations(cur, data_source, sql.SQL("sr.source_key = %s"), source_key)

    def _write_relations(self, cur: psycopg.Cursor[Any], data_source: str, where: sql.Composable, value: Any) -> None:
        """Kaynak kayıtlarının ilişkilerini yazar ve her ilişkiye bildireni işler (ADR-0031).

        Küme tabanlıdır (F1-33, ADR-0056): ilişki hedefleri tek sorguda çözülür; ilişkiler, bildirenler ve yeni
        ilişkilerin değişim kaydı ile olayı dizi parametreli birkaç sorguda yazılır (ilişki başına sorgu yok).
        Değişmeyen ilişki ve bildiren satırı güncellenmez. Sonuç ilişki başına yazımla aynıdır: yeni açılan ilişki
        iki ucun değişim geçmişine ``relation`` kaydı olarak düşer (zaman içinde sorgu, F1-19) ve CI olayı üretir.
        Gölgedeki ve emekli kaynak ilişki yazmaz: ilişki golden record'dur (ADR-0009; Q1)."""
        if self.registry.source(data_source).lifecycle not in ("active", "retiring"):
            return
        cur.execute(sql.SQL(
            """SELECT sr.source_key, sr.last_seen, sr.last_run, t.sys_id, t.name,
                      CASE WHEN x.e->>'direction' = 'parent' THEN l.ci_sys_id ELSE tl.ci_sys_id END,
                      CASE WHEN x.e->>'direction' = 'parent' THEN tl.ci_sys_id ELSE l.ci_sys_id END
                 FROM ingest.source_record sr
                 JOIN ingest.identity_link l ON l.data_source = sr.data_source AND l.source_key = sr.source_key AND l.active
                CROSS JOIN LATERAL jsonb_array_elements(sr.relations) AS x(e)
                 JOIN ingest.identity_link tl ON tl.data_source = coalesce(x.e->>'target_data_source', sr.data_source)
                                              AND tl.source_key = x.e->>'target_source_key' AND tl.active
                 JOIN cmdb.cmdb_rel_type t ON t.name = x.e->>'type'
                WHERE sr.data_source = %s AND {} AND jsonb_typeof(sr.relations) = 'array'
                  AND jsonb_array_length(sr.relations) > 0 AND tl.ci_sys_id <> l.ci_sys_id""").format(where),
            (data_source, value))
        rows = cur.fetchall()
        if rows and self.relation_rules.enforcement == "enforce":
            # Zorla kipi (C2.4): izinsiz ya da yönü ters ilişki yazılmaz. Bildirilmediği için var olan izinsiz kaynak
            # ilişkisi ilişki yaşam döngüsüyle (tam ve sağlıklı çalışmada, ADR-0031) kalkar; elle girilen kalır.
            cur.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                        (sorted({r[5] for r in rows} | {r[6] for r in rows}),))
            classes = dict(cur.fetchall())
            kept = [r for r in rows if r[5] in classes and r[6] in classes
                    and self.relation_rules.check(classes[r[5]], r[4], classes[r[6]]).allowed]
            if len(kept) < len(rows):
                log.info("İzinsiz ilişki yazılmadı (zorla kipi): %s kaynağından %d ilişki bildirimi", data_source,
                         len(rows) - len(kept))
            rows = kept
        if not rows:
            return
        # İlişki başına ilk ve son görülme; kayıt başına bildiren (aynı ilişkiyi iki kez listeleyen kayıt tek satır)
        triples: dict[tuple[str, str, str], list[Any]] = {}
        reports: dict[tuple[str, str, str, str], list[Any]] = {}
        for key, seen, run, type_id, type_name, parent, child in rows:
            t = triples.setdefault((parent, child, type_id), [seen, seen, type_name])
            if seen is not None:
                t[0] = seen if t[0] is None else min(t[0], seen)
                t[1] = seen if t[1] is None else max(t[1], seen)
            r = reports.setdefault((key, parent, child, type_id), [seen, run])
            if seen is not None and (r[0] is None or seen > r[0]):
                r[0] = seen
        names = {k: v[2] for k, v in triples.items()}
        keys = list(triples)
        # Yeni ilişki eklenir; var olanın son görülmesi yalnızca ilerlediğinde güncellenir (gereksiz yazım yok).
        # xmax = 0: satır bu komutla eklendi
        cur.execute(
            """INSERT INTO cmdb.cmdb_rel_ci (parent, child, type, discovery_source, first_discovered, last_discovered)
               SELECT u.parent, u.child, u.type, %s, u.first_seen, u.last_seen
                 FROM unnest(%s::text[], %s::text[], %s::text[], %s::timestamptz[], %s::timestamptz[])
                      AS u(parent, child, type, first_seen, last_seen)
               ON CONFLICT (parent, child, type) DO UPDATE
                 SET last_discovered = GREATEST(cmdb_rel_ci.last_discovered, EXCLUDED.last_discovered)
                WHERE EXCLUDED.last_discovered > cmdb_rel_ci.last_discovered
                   OR (cmdb_rel_ci.last_discovered IS NULL AND EXCLUDED.last_discovered IS NOT NULL)
               RETURNING parent, child, type, (xmax = 0)""",
            (data_source, [k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys],
             [triples[k][0] for k in keys], [triples[k][1] for k in keys]))
        added = [(names[(p_, c_, t_)], p_, c_) for p_, c_, t_, inserted in cur.fetchall() if inserted]
        rk = list(reports)
        cur.execute(
            """INSERT INTO cmdb.cmdb_rel_ci_source (rel_sys_id, data_source, source_key, first_reported, last_reported,
                                                   last_run)
               SELECT r.sys_id, %s, u.source_key, u.seen, u.seen, u.run
                 FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::timestamptz[], %s::uuid[])
                      AS u(source_key, parent, child, type, seen, run)
                 JOIN cmdb.cmdb_rel_ci r ON r.parent = u.parent AND r.child = u.child AND r.type = u.type
               ON CONFLICT (rel_sys_id, data_source, source_key) DO UPDATE
                 SET last_reported = GREATEST(cmdb_rel_ci_source.last_reported, EXCLUDED.last_reported),
                     last_run = EXCLUDED.last_run
                WHERE cmdb_rel_ci_source.last_run IS DISTINCT FROM EXCLUDED.last_run
                   OR EXCLUDED.last_reported > cmdb_rel_ci_source.last_reported""",
            (data_source, [k[0] for k in rk], [k[1] for k in rk], [k[2] for k in rk], [k[3] for k in rk],
             [reports[k][0] for k in rk], [reports[k][1] for k in rk]))
        if added:
            run = next((r for _, _, r, *_ in rows if r is not None), None)
            self._relation_events(cur, added, data_source, added=True,
                                  correlation={"run_id": str(run) if run else None})

    def _relation_events(self, cur: psycopg.Cursor[Any], relations: Sequence[tuple[str, str, str]],
                         data_source: str | None, *, added: bool, correlation: dict[str, Any],
                         reason: str = "reconciliation") -> None:
        """İlişkilerin açılması veya kalkması, toplu: her ilişkinin iki ucuna ``relation`` değişim kaydı ve CI olayı
        (ilişki başına yazımla aynı satırlar; tek sorguda uçların sınıfı, iki toplu ekleme)."""
        if not relations:
            return
        ends = sorted({e for _, p_, c_ in relations for e in (p_, c_)})
        cur.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])", (ends,))
        classes = dict(cur.fetchall())
        cis, clss, olds, news, payloads = [], [], [], [], []
        for rel_type, parent, child in relations:
            value = {"type": rel_type, "parent": parent, "child": child}
            old, new = (None, value) if added else (value, None)
            for end in (parent, child):
                cls = classes.get(end)
                if cls is None:
                    continue
                cis.append(end)
                clss.append(cls)
                olds.append(Jsonb(old))
                news.append(Jsonb(new))
                payloads.append(Jsonb({"sys_id": end, "class": cls, "run_id": correlation.get("run_id"),
                                       "changes": [{"attribute": "relation", "old": old, "new": new,
                                                    "source": data_source}]}))
        if not cis:
            return
        cur.execute(
            """INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, old_value, new_value, data_source, actor,
                                           reason, correlation)
               SELECT u.ci, u.cls, 'relation', u.old, u.new, %s, %s, %s, %s
                 FROM unnest(%s::text[], %s::text[], %s::jsonb[], %s::jsonb[]) WITH ORDINALITY AS u(ci, cls, old, new, n)
                ORDER BY u.n""",
            (data_source, self.actor, reason, Jsonb(correlation), cis, clss, olds, news))
        cur.execute(
            """INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload)
               SELECT 'cmdb_ci', u.ci, 'cmdb.ci.changed.v1', u.payload
                 FROM unnest(%s::text[], %s::jsonb[]) WITH ORDINALITY AS u(ci, payload, n) ORDER BY u.n""",
            (cis, payloads))

    def _end_unreported_relations(self, cur: psycopg.Cursor[Any], run_id: UUID, data_source: str) -> int:
        """Kaynağın artık bildirmediği ilişkileri bitirir (ADR-0031). Yalnızca tam ve sağlıklı çalışmada çağrılır.

        Bildirim yalnızca kaynak kaydı bu çalışmada geldiği hâlde ilişkiyi listelemiyorsa düşer: görülmeyen kaydın
        ilişkileri, CI'ın eskime kararı gibi, kayıt dönene veya CI emekliye ayrılana kadar korunur. Başka bir kaynağın
        ya da elle girişin bildirdiği ilişki kalır. Göç öncesi bildirimsiz ilişkilere dokunulmaz. Bağı askıdaki kaydın
        ilişkileri de karar verilene kadar korunur (Q2, ADR-0111)."""
        cur.execute(
            """DELETE FROM cmdb.cmdb_rel_ci_source p
                USING ingest.source_record sr
                WHERE p.data_source = %(ds)s AND sr.data_source = p.data_source AND sr.source_key = p.source_key
                  AND sr.last_run = %(run)s AND p.last_run IS DISTINCT FROM %(run)s
                  AND NOT EXISTS (SELECT 1 FROM ingest.identity_link s
                                   WHERE s.data_source = sr.data_source AND s.source_key = sr.source_key
                                     AND s.suspended)
            RETURNING p.rel_sys_id""", {"ds": data_source, "run": run_id})
        dropped = sorted({r[0] for r in cur.fetchall()})
        if not dropped:
            return 0
        cur.execute(
            """DELETE FROM cmdb.cmdb_rel_ci r USING cmdb.cmdb_rel_type t
                WHERE t.sys_id = r.type AND r.sys_id = ANY(%s::bpchar[])
                  AND NOT EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci_source p WHERE p.rel_sys_id = r.sys_id)
            RETURNING t.name, r.parent, r.child""", (dropped,))
        ended = cur.fetchall()
        self._relation_events(cur, [(t, p_, c_) for t, p_, c_ in ended], data_source, added=False,
                              correlation={"run_id": str(run_id), "ended": "not_reported"})
        return len(ended)

    # ------------------------------------------------------------------ insan istekleri: ortak döngü
    def _drain(self, kind: str, fetch_sql: str, handle: Callable[[dict[str, Any]], ApplyResult],
               fail: Callable[[psycopg.Cursor[Any], dict[str, Any], str], None], limit: int) -> list[ApplyResult]:
        """Bekleyen istekleri birer birer, her biri kendi işleminde uygular.

        Birden fazla uzlaştırıcı aynı anda çalışabilir (``FOR UPDATE SKIP LOCKED``). Bir isteğin uygulanması
        beklenmeyen bir hatayla düşerse yalnızca o isteğin değişiklikleri geri alınır (kayıt noktası); istek hata
        kimliğiyle reddedilir ve kuyruk kilitlenmez. Bağlantı/kilitlenme gibi geçici hatalar (``OperationalError``)
        yukarı iletilir: istek beklemede kalır, çalışan yeniden dener.
        """
        results: list[ApplyResult] = []
        for _ in range(limit):
            with self.conn.transaction(), self.conn.cursor(row_factory=dict_row) as dcur:
                dcur.execute(fetch_sql)
                req = dcur.fetchone()
                if req is None:
                    break
                try:
                    with self.conn.transaction():
                        results.append(handle(req))
                except psycopg.OperationalError:
                    raise
                except ExceptionBlocked as blocked:
                    note = f"Uygulanamadı: {blocked}"
                    fail(dcur, req, note)
                    results.append(ApplyResult(f"{kind}_blocked", req.get("ci_sys_id"), [], note))
                except Exception:
                    error_id = uuid4().hex[:12]
                    log.exception("istek uygulanamadı: tür=%s istek=%s hata_kimliği=%s", kind, req["sys_id"], error_id)
                    note = f"Uygulanamadı: beklenmeyen hata (hata kimliği {error_id}); yöneticiye bildirin"
                    fail(dcur, req, note)
                    results.append(ApplyResult(f"{kind}_failed", req.get("ci_sys_id"), [], note))
        return results

    # ------------------------------------------------------------------ insan kararları (eşleştirme kuyruğu)
    def apply_decisions(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği kuyruk kararlarını uygular (kimlik bağı veya yeni CI) ve uzlaştırır.

        Karar veren kişi bağın ``decided_by`` alanına yazılır; yöntem ``manual`` olur.
        """
        def handle(row: dict[str, Any]) -> ApplyResult:
            with self.conn.cursor() as cur:
                record = _record_from_row(row)
                result = ApplyResult("decision_rejected", None, [], "Kaynakta düzeltilecek")
                if row["status"] == "accepted" and row["decision_ci"] in self._no_merge(
                        cur, row["data_source"], row["source_key"]):
                    raise ExceptionBlocked("Birleştirme yasağı istisnası bu CI'a bağlamayı engelliyor")
                if row["status"] == "created_new" and not self.registry.may_create_ci(row["data_source"]):
                    # Gölgedeki ya da devredilen kaynak yeni CI açamaz; insan kararı da bunu aşmaz (ADR-0009, Q1)
                    raise ExceptionBlocked("Kaynak gölgede ya da devrediliyor; yeni CI açamaz. Var olan bir CI'a bağlayın")
                if row["status"] in ("accepted", "created_new"):
                    # Seçilen CI karardan sonra mükerrer olarak birleştirildiyse kayıt ana CI'a bağlanır (ADR-0094)
                    ci = (self._merged_into(cur, row["decision_ci"]) if row["status"] == "accepted"
                          else self._create_ci(cur, record))
                    if row["status"] == "accepted" and (found := self._link_blockers(cur, row, ci)):
                        # API karar anında denetler; uygulamaya kadar öteki kaynak değişmiş olabilir (Q2, ADR-0111)
                        raise ExceptionBlocked(" ".join(b.message for b in found))
                    index = PostgresCandidateIndex(cur)
                    resolver = IdentityResolver(self.rules, index, PostgresLinkStore(cur))
                    keys = extract_keys(source_record_from_ingest(record))
                    actor = self.actor
                    self.actor = row["decided_by"] or actor  # bağın karar vereni insan
                    try:
                        self._attach(cur, index, resolver, record, keys, ci, method="manual",
                                     rule=f"karar:{row['decision']}", resolution=None)
                    finally:
                        self.actor = actor
                    result = ApplyResult("decision_" + ("merged" if row["status"] == "accepted" else "new_ci"),
                                         ci, self._reconcile(cur, ci, None), "İnsan kararı uygulandı")
                cur.execute("UPDATE ingest.match_candidate SET applied_at = now() WHERE sys_id = %s",
                            (row["sys_id"],))
            return result

        def fail(cur: psycopg.Cursor[Any], row: dict[str, Any], note: str) -> None:
            cur.execute("UPDATE ingest.match_candidate SET applied_at = now(), apply_error = %s WHERE sys_id = %s",
                        (note, row["sys_id"]))

        return self._drain("decision", """
            SELECT mc.sys_id, mc.data_source, mc.source_key, mc.status, mc.decision, mc.decision_ci,
                   mc.decided_by, sr.class_hint, sr.attributes, sr.lookup, sr.external_ids, sr.context, sr.relations,
                   sr.last_seen, sr.last_run
              FROM ingest.match_candidate mc
              JOIN ingest.source_record sr USING (data_source, source_key)
             WHERE mc.applied_at IS NULL AND mc.status IN ('accepted', 'created_new', 'rejected')
             ORDER BY mc.decided_at, mc.sys_id
             LIMIT 1 FOR UPDATE OF mc SKIP LOCKED""", handle, fail, limit)

    # ------------------------------------------------------------------ elle düzenleme (Manual kaynak kaydı)
    def apply_manual_edits(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği elle düzenleme isteklerini uygular (CLAUDE.md kural 1).

        CI başına tek bir ``Manual`` kaynak kaydı vardır (``source_key`` = CI sys_id). İstekteki değerler bu kayda
        eklenir (``null``: o alandaki elle değer kaldırılır) ve kayıt uzlaştırmadan geçer. Rol önceliği geçerlidir:
        keşif sahipli alanda Manual yalnızca yedektir. Sonuç alan başına isteğe yazılır.
        """
        def handle(req: dict[str, Any]) -> ApplyResult:
            ci = req["ci_sys_id"]
            with self.conn.cursor(row_factory=dict_row) as dcur:
                dcur.execute("SELECT attributes, relations FROM ingest.source_record WHERE data_source = 'Manual' "
                             "AND source_key = %s", (ci,))
                prev = dcur.fetchone()
                merged = dict(prev["attributes"]) if prev else {}
                relations = list(prev["relations"] or []) if prev else []  # elle ilişkiler korunur (ADR-0026)
                for name, value in req["attributes"].items():
                    if value is None:
                        merged.pop(name, None)
                    else:
                        merged[name] = value
                record = IngestRecord(data_source="Manual", run_id=uuid4(), source_key=ci,
                                      class_hint=req["sys_class_name"], attributes=merged, relations=relations,
                                      observed_at=self.clock())
                actor = self.actor
                self.actor = req["requested_by"]  # bağın ve değişimin sahibi insan
                try:
                    applied = self._process(record, attach_to=ci, method="manual")
                finally:
                    self.actor = actor
                dcur.execute("SELECT winners, conflicts FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                             (ci,))
                st = dcur.fetchone() or {"winners": {}, "conflicts": {}}
                outcome = {name: _manual_outcome(name, value, st["winners"] or {}, st["conflicts"] or {})
                           for name, value in req["attributes"].items()}
                note = _manual_note(outcome)
                dcur.execute(
                    """UPDATE ingest.manual_edit SET status = 'applied', result = %s, result_note = %s,
                              applied_at = now()
                        WHERE sys_id = %s""", (Jsonb(outcome), note, req["sys_id"]))
            return ApplyResult("manual", ci, applied.changes, note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            cur.execute("""UPDATE ingest.manual_edit SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (note, req["sys_id"]))

        return self._drain("manual", """
            SELECT e.sys_id, e.ci_sys_id, e.attributes, e.requested_by, ci.sys_class_name
              FROM ingest.manual_edit e JOIN cmdb.cmdb_ci ci ON ci.sys_id = e.ci_sys_id
             WHERE e.status = 'pending' ORDER BY e.requested_at, e.sys_id
             LIMIT 1 FOR UPDATE OF e SKIP LOCKED""", handle, fail, limit)

    # ------------------------------------------------------------------ elle CI oluşturma (ADR-0026)
    def apply_manual_creates(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği elle CI oluşturma isteklerini kimlik çözümlemesinden geçirip uygular (ADR-0026).

        * Eşleşme yok veya kimlik anahtarı yok: CI açılır; CI başına tek ``Manual`` kaynak kaydı (``source_key`` = CI
          sys_id) kimlik anahtarlarıyla dizine girer (keşif aynı CI'ı sonradan tanır) ve uzlaşır (neden ``manual``).
        * Kesin eşleşme (tanımlama kuralı): açılmaz, ``duplicate``; var olan CI sonuçta. Zorlama yok (kural 7).
        * Belirsiz eşleşme (skor, inceleme) veya kimlik anahtarı olmadan aynı ailede aynı ad: açılmaz,
          ``needs_decision``; adaylar sonuçta. Gerekçeli ``force_new`` ile yeniden istenirse açılır.
        Bağın, değişimin ve CI'ı açanın sahibi isteği yapan kişidir."""
        def handle(req: dict[str, Any]) -> ApplyResult:
            cls = req["sys_class_name"]
            with self.conn.cursor() as cur:
                if cls not in self.hierarchy or cls == "cmdb_ci" or not self.registry.may_create_ci("Manual"):
                    note = "Bu sınıfta elle CI açılamaz (kök sınıf, tanımsız sınıf veya elle giriş kaynağı CI açamıyor)"
                    self._finish_create(cur, req, "rejected", None, {}, note)
                    return ApplyResult("create_rejected", None, [], note)
                probe = IngestRecord(data_source="Manual", run_id=uuid4(), source_key=req["sys_id"], class_hint=cls,
                                     attributes=req["attributes"], observed_at=self.clock())
                index = PostgresCandidateIndex(cur)
                resolver = IdentityResolver(self.rules, index, PostgresLinkStore(cur))
                sr = source_record_from_ingest(probe)
                sr = replace(sr, customer_scope=self._record_scope(cur, probe))  # elle girilen şirketin kapsamında
                keys = extract_keys(sr)
                res = resolver.resolve(sr, keys)
                if res.outcome in (Outcome.RULE_MATCH, Outcome.LINKED) and res.ci_sys_id:
                    name = self._ci_name(cur, res.ci_sys_id)
                    note = f"Bu kimlik zaten '{name}' CI'ında var ({res.summary_tr}); yeni CI açılmadı. Var olan CI'ı düzenleyin."
                    self._finish_create(cur, req, "duplicate", res.ci_sys_id,
                                        {"outcome": res.outcome.value, "rule": res.rule,
                                         "reasons": list(res.reasons)}, note)
                    return ApplyResult("create_duplicate", res.ci_sys_id, [], note)
                candidates = self._create_candidates(cur, res, cls, str(req["attributes"].get("name") or ""))
                if candidates and not req["force_new"]:
                    note = ("Benzer CI'lar var; yeni CI açılmadı. Adayları inceleyin; yine de açılacaksa 'Yeni CI…' "
                            "penceresinden gerekçeyle açın." if req.get("batch_id") else
                            "Benzer CI'lar var; yeni CI açılmadı. Adayları inceleyin; yine de açmak için gerekçe yazıp "
                            "'yeni CI aç' deyin.")
                    self._finish_create(cur, req, "needs_decision", None,
                                        {"outcome": res.outcome.value, "candidates": candidates,
                                         "reasons": list(res.reasons)}, note)
                    return ApplyResult("create_needs_decision", None, [], note)
                actor = self.actor
                self.actor = req["requested_by"]  # CI'ı açan, bağın ve değişimin sahibi insan
                try:
                    ci = self._create_ci(cur, probe)
                    record = probe.model_copy(update={"source_key": ci})
                    self._upsert_source_record(cur, record, content_hash(record))
                    self._attach(cur, index, resolver, record, keys, ci, method="manual",
                                 rule="elle oluşturma" + (" (gerekçeli)" if req["force_new"] else ""), resolution=res)
                    changes = self._reconcile(cur, ci, record.run_id, reason="manual")
                finally:
                    self.actor = actor
                warn = "" if keys.has_strong() else (" Kimlik anahtarı (seri, FQDN, IP, MAC) yok: keşif bu CI'ı "
                                                     "tanıyamayabilir; bilinen bir anahtar eklemeniz önerilir.")
                note = f"CI açıldı ({len(changes)} öznitelik).{warn}"
                self._finish_create(cur, req, "created", ci,
                                    {"outcome": res.outcome.value, "forced": bool(req["force_new"] and candidates),
                                     "candidates": candidates, "identity_keys": keys.has_strong()}, note)
                return ApplyResult("created", ci, changes, note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            self._finish_create(cur, req, "rejected", None, {}, note)

        return self._drain("create", """
            SELECT sys_id, sys_class_name, attributes, force_new, requested_by, batch_id FROM ingest.manual_create
             WHERE status = 'pending' ORDER BY requested_at, batch_id NULLS FIRST, row_no, sys_id
             LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    @staticmethod
    def _finish_create(cur: psycopg.Cursor[Any], req: dict[str, Any], status: str, ci: str | None,
                       result: dict[str, Any], note: str) -> None:
        cur.execute("""UPDATE ingest.manual_create SET status = %s, result_ci = %s, result = %s, result_note = %s,
                              applied_at = now() WHERE sys_id = %s""", (status, ci, Jsonb(result), note, req["sys_id"]))

    @staticmethod
    def _ci_name(cur: psycopg.Cursor[Any], ci: str) -> str:
        cur.execute("SELECT name FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
        row = cur.fetchone()
        name = (row["name"] if isinstance(row, dict) else row[0]) if row else None  # imleç dict_row olabilir
        return name or ci

    def _create_candidates(self, cur: psycopg.Cursor[Any], res: Resolution, cls: str,
                           name: str) -> list[dict[str, Any]]:
        """Belirsiz eşleşmenin adayları; kimlik anahtarı yoksa aynı sınıf ailesinde aynı adı taşıyan CI'lar (ad tek
        başına kimlik değildir; yalnızca insana gösterilir)."""
        found: dict[str, float | None] = {}
        if res.outcome in (Outcome.SCORE_MATCH, Outcome.REVIEW):
            if res.ci_sys_id:
                found[res.ci_sys_id] = res.probability
            for ci, prob in res.candidates:
                found.setdefault(ci, prob)
        if name.strip():
            cur.execute("""SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci
                            WHERE lower(name) = lower(%s) ORDER BY sys_id LIMIT 20""", (name.strip(),))
            for ci, other in cur.fetchall():
                if other in self.hierarchy and self.hierarchy.compatible(cls, other):
                    found.setdefault(ci, None)
        if not found:
            return []
        cur.execute("SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                    (list(found),))
        rows = {r[0]: r for r in cur.fetchall()}
        out = [{"sys_id": ci, "name": rows[ci][1], "class": rows[ci][2],
                "probability": round(float(prob), 3) if prob is not None else None}
               for ci, prob in found.items() if ci in rows]
        return sorted(out, key=lambda c: (-(c["probability"] or 0), c["name"] or ""))[:10]

    # ------------------------------------------------------------------ elle ilişki (ADR-0026 §5)
    def apply_manual_relations(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği elle ilişki ekleme/kaldırma isteklerini uygular (ADR-0026 §5).

        * İlişki CI'ın ``Manual`` kaynak kaydının ilişki listesinde durur (hedef CI sys_id'siyle); ``cmdb_rel_ci``'a
          ``Manual`` kaynağıyla yazılır. İzinli ilişki kuralı (ADR-0019) elle girişte zorunludur: ters yön veya kuralsız
          ilişki reddedilir.
        * Elle giriş ilişkinin ``Manual`` bildirimidir (ADR-0031). Kaldırma yalnızca elle girilmiş ilişkiye uygulanır:
          ``Manual`` bildirimi kalkar, başka bir kaynak bildirmiyorsa satır da silinir (keşfin bildirdiği ilişki
          kaynağından kalkar).
        * İki uçta da değişim geçmişine ``relation`` kaydı (neden ``manual``, kişi isteyen) ve CI olayı yazılır."""
        def handle(req: dict[str, Any]) -> ApplyResult:
            ci, target, rel_type, direction = req["ci_sys_id"], req["target_sys_id"], req["type"], req["direction"]
            parent, child = (ci, target) if direction == "parent" else (target, ci)
            with self.conn.cursor() as cur:
                cur.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                            ([parent, child],))
                classes = dict(cur.fetchall())
                cur.execute("SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s", (rel_type,))
                type_row = cur.fetchone()
                if len(classes) != 2 or type_row is None:
                    note = "CI veya ilişki tipi bulunamadı"
                    self._finish_relation(cur, req, "rejected", note)
                    return ApplyResult("relation_rejected", ci, [], note)
                ref = {"type": rel_type, "direction": direction, "target_source_key": target,
                       "target_data_source": "Manual", "target_class_hint": classes[target]}
                # Elle ilişki hangi uçtan eklendiyse o CI'ın Manual kaydında durur; iki uçtan da bulunur.
                holder, attrs, relations, same = ci, {}, [], []
                for end, end_dir, other in ((ci, direction, target),
                                            (target, "child" if direction == "parent" else "parent", ci)):
                    end_attrs, end_rels = self._manual_record(cur, end)
                    found = [r for r in end_rels if (r.get("type"), r.get("direction"), r.get("target_source_key"))
                             == (rel_type, end_dir, other)]
                    if end == ci:
                        attrs, relations = end_attrs, end_rels
                    if found:
                        holder, attrs, relations, same = end, end_attrs, end_rels, found
                        break
                if req["action"] == "add":
                    verdict = self.md.relations.check(classes[parent], rel_type, classes[child])
                    if not verdict.allowed:
                        note = verdict.message(classes[parent], rel_type, classes[child])
                        self._finish_relation(cur, req, "rejected", note)
                        return ApplyResult("relation_rejected", ci, [], note)
                    if not same:
                        relations.append(ref)
                    cur.execute(
                        """INSERT INTO cmdb.cmdb_rel_ci (parent, child, type, discovery_source, first_discovered,
                                                        last_discovered)
                           VALUES (%s, %s, %s, 'Manual', %s, %s) ON CONFLICT (parent, child, type) DO NOTHING
                           RETURNING sys_id""",
                        (parent, child, type_row[0], self.clock(), self.clock()))
                    row = cur.fetchone()
                    changed = row is not None
                    if row is None:
                        cur.execute("SELECT sys_id FROM cmdb.cmdb_rel_ci WHERE parent = %s AND child = %s AND type = %s",
                                    (parent, child, type_row[0]))
                        row = cur.fetchone()
                    # Elle giriş de bir bildirimdir (ADR-0031): keşif bu ilişkiyi bırakınca ilişki kalkmaz
                    cur.execute(
                        """INSERT INTO cmdb.cmdb_rel_ci_source (rel_sys_id, data_source, source_key, first_reported,
                                                               last_reported)
                           VALUES (%s, 'Manual', %s, %s, %s) ON CONFLICT (rel_sys_id, data_source, source_key)
                           DO UPDATE SET last_reported = EXCLUDED.last_reported""",
                        (row[0], holder, self.clock(), self.clock()))
                    note = ("İlişki eklendi." if changed else
                            "İlişki zaten vardı (başka bir kaynaktan); elle kayıt da eklendi.")
                    old, new = None, {"type": rel_type, "parent": parent, "child": child}
                else:
                    if not same:
                        note = "Bu ilişki elle girilmemiş; keşfin bildirdiği ilişki elle kaldırılamaz"
                        self._finish_relation(cur, req, "rejected", note)
                        return ApplyResult("relation_rejected", ci, [], note)
                    relations = [r for r in relations if r not in same]
                    changed = False
                    cur.execute("SELECT sys_id FROM cmdb.cmdb_rel_ci WHERE parent = %s AND child = %s AND type = %s",
                                (parent, child, type_row[0]))
                    row = cur.fetchone()
                    if row is not None:
                        cur.execute("DELETE FROM cmdb.cmdb_rel_ci_source WHERE rel_sys_id = %s AND data_source = 'Manual'",
                                    (row[0],))
                        # Başka bir kaynak hâlâ bildiriyorsa satır kalır
                        cur.execute("""DELETE FROM cmdb.cmdb_rel_ci r WHERE r.sys_id = %s AND NOT EXISTS
                                         (SELECT 1 FROM cmdb.cmdb_rel_ci_source p WHERE p.rel_sys_id = r.sys_id)""",
                                    (row[0],))
                        changed = bool(cur.rowcount)
                    note = ("İlişki kaldırıldı." if changed else
                            "Elle kayıt kaldırıldı; ilişkiyi başka bir kaynak da bildirdiği için satır kalır.")
                    old, new = {"type": rel_type, "parent": parent, "child": child}, None
                actor = self.actor
                self.actor = req["requested_by"]
                try:
                    record = IngestRecord(data_source="Manual", run_id=uuid4(), source_key=holder,
                                          class_hint=classes[holder], attributes=attrs, relations=relations,
                                          observed_at=self.clock())
                    self._process(record, attach_to=holder, method="manual")
                    for end in (ci, target):
                        cur.execute(
                            """INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                                                           data_source, actor, reason, correlation)
                               VALUES (%s, %s, 'relation', %s, %s, 'Manual', %s, 'manual', %s)""",
                            (end, classes[end], Jsonb(old), Jsonb(new), self.actor,
                             # effect none: satır değişmedi (başka kaynak da bildiriyor); zaman içinde sorgu atlar
                             Jsonb({"request": req["sys_id"], **({} if changed else {"effect": "none"})})))
                        self._outbox(cur, end, "cmdb.ci.changed.v1", {
                            "sys_id": end, "class": classes[end], "run_id": None,
                            "changes": [{"attribute": "relation", "old": old, "new": new, "source": "Manual"}]})
                finally:
                    self.actor = actor
                self._finish_relation(cur, req, "applied", note)
                return ApplyResult("relation", ci, [], note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            self._finish_relation(cur, req, "rejected", note)

        return self._drain("relation", """
            SELECT sys_id, ci_sys_id, target_sys_id, type, direction, action, requested_by FROM ingest.manual_relation
             WHERE status = 'pending' ORDER BY requested_at, sys_id
             LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    @staticmethod
    def _manual_record(cur: psycopg.Cursor[Any], ci: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """CI'ın Manual kaynak kaydının öznitelikleri ve ilişki listesi (yoksa boş)."""
        cur.execute("""SELECT attributes, relations FROM ingest.source_record
                        WHERE data_source = 'Manual' AND source_key = %s""", (ci,))
        row = cur.fetchone()
        return (dict(row[0] or {}), list(row[1] or [])) if row else ({}, [])

    @staticmethod
    def _finish_relation(cur: psycopg.Cursor[Any], req: dict[str, Any], status: str, note: str) -> None:
        cur.execute("""UPDATE ingest.manual_relation SET status = %s, result_note = %s, applied_at = now()
                        WHERE sys_id = %s""", (status, note, req["sys_id"]))

    # ------------------------------------------------------------------ birleştirmeyi ayırma (split)
    def apply_splits(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği ayırma isteklerini uygular (CLAUDE.md kural 3: birleştirme geri alınabilir).

        1. Bağ sonlandırılır (``active = false``, ``end_reason``); geçmiş kalır.
        2. Kaynak kaydı yeni CI'a (veya istenen CI'a) ``split`` yöntemiyle, isteyen kişinin adıyla bağlanır.
           Bağ kalıcı olduğu için sonraki çalışmalarda kayıt asıl CI'a otomatik geri birleşmez.
        3. Asıl CI'ın kimlik profili kalan kaynak kayıtlarından yeniden kurulur (ayrılan kaydın seri, UUID, IP…
           anahtarları artık bu CI'a aday üretmez).
        4. İki CI yeniden uzlaştırılır; asıl CI'da yalnızca ayrılan kaynaktan gelen değerler temizlenir.

        İstek güvenle reddedilir: bağ istekten sonra değiştiyse, kayıt CI'ın ilk yükleme kaydıysa (sys_id o
        kayıttan gelir), elle giriş kaydıysa, CI'ın tek kaynak kaydıysa veya kaynak yeni CI açamıyorsa (gölge/devir)
        ve hedef yoksa.
        """
        def handle(req: dict[str, Any]) -> ApplyResult:
            ds, key, ci = req["data_source"], req["source_key"], req["ci_sys_id"]
            with self.conn.cursor() as cur, self.conn.cursor(row_factory=dict_row) as dcur:
                # _process ile aynı kilit: aynı kaynak kaydı aynı anda alımdan da geçmesin.
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{ds}:{key}",))
                reason = self._split_blocker(cur, req)
                if reason:
                    cur.execute(
                        """UPDATE ingest.split_request SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (reason, req["sys_id"]))
                    return ApplyResult("split_rejected", ci, [], reason)
                dcur.execute(
                    """SELECT data_source, source_key, class_hint, attributes, lookup, external_ids, context, relations,
                              last_seen, last_run
                         FROM ingest.source_record WHERE data_source = %s AND source_key = %s""", (ds, key))
                record = _record_from_row(dcur.fetchone())
                by = req["requested_by"]
                cur.execute(
                    """UPDATE ingest.identity_link SET active = false, ended_at = now(), end_reason = %s
                        WHERE sys_id = %s""", (f"ayrıldı: {by}"[:500], req["link_sys_id"]))
                target = req["target_ci"] or self._create_ci(cur, record)
                index = PostgresCandidateIndex(cur)
                resolver = IdentityResolver(self.rules, index, PostgresLinkStore(cur))
                keys = extract_keys(source_record_from_ingest(record))
                actor = self.actor
                self.actor = by  # bağın ve CI değişiminin karar vereni insan
                try:
                    self._attach(cur, index, resolver, record, keys, target, method="split",
                                 rule=f"ayırma:{req['sys_id']}", resolution=None)
                finally:
                    self.actor = actor
                self._rebuild_profile(cur, index, resolver, ci)
                changes = self._reconcile(cur, ci, None, released=ds) + self._reconcile(cur, target, None)
                self._resolve_relations_of(cur, ds, key)
                # Ayrılan kaydın bağımlıları (yazılım, dosya sistemi…) da yeni ana CI'a (F1-23, ADR-0050)
                self.actor = by
                try:
                    moved, dep_changes = self._move_dependents(cur, ds, key, ci, target, str(req["sys_id"]))
                finally:
                    self.actor = actor
                changes += dep_changes
                self._outbox(cur, ci, "evren.ci.split.v1", {
                    "sys_id": ci, "new_ci": target, "created": req["target_ci"] is None, "data_source": ds,
                    "source_key": key, "by": by, "request": req["sys_id"], "dependents_moved": moved})
                note = "Yeni CI açıldı" if req["target_ci"] is None else "Seçilen CI'a bağlandı"
                if moved:
                    note += f"; {moved} bağımlı kayıt (yazılım, dosya sistemi vb.) yeni ana CI'a taşındı"
                cur.execute(
                    """UPDATE ingest.split_request SET status = 'applied', result_ci = %s, applied_at = now(),
                              result_note = %s
                        WHERE sys_id = %s""", (target, note, req["sys_id"]))
            return ApplyResult("split", target, changes, "Ayırma uygulandı")

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            cur.execute("""UPDATE ingest.split_request SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (note, req["sys_id"]))

        return self._drain("split", """
            SELECT sys_id, link_sys_id, ci_sys_id, data_source, source_key, target_ci, requested_by, note
              FROM ingest.split_request WHERE status = 'pending'
             ORDER BY requested_at, sys_id LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    # ------------------------------------------------------------------ mükerrer birleştirme (D1.2b, F1-43, ADR-0094)
    def apply_merges(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği mükerrer birleştirme ve geri alma isteklerini uygular (CLAUDE.md kural 1 ve 3).

        Birleştirme (ServiceNow'daki Remediate Duplicate Task deseni; ana CI insanın seçimidir):

        1. Engeller uygulama anında yeniden denetlenir (``evren_core.dedup.blockers``; birleştirme yasağı istisnası).
        2. İlişkiler bildirenleriyle birlikte ana CI'a taşınır; iki CI arasındaki ilişki kalkar.
        3. Mükerrerin kaynak kayıtları ana CI'a ``merge`` yöntemiyle, isteyenin adıyla bağlanır; mükerrerin kimlik
           profili boşalır (yeni kayıt artık ona eşleşmez); bağımlı CI'lar (yazılım, dosya sistemi…) ana CI'a geçer.
        4. Yalnız mükerrerde elle girilmiş ve ana CI'da boş olan değerler ana CI'ın Manual kaydına aktarılır; elle
           ilişkiler ana CI'a geçer, başka CI'ların mükerrere elle ilişkisi ana CI'ı gösterir.
        5. Mükerrer emekliye ayrılır (Manual kaydına yaşam döngüsü), ``duplicate_of`` ana CI'ı gösterir. Silinmez.

        Ne yapıldıysa ``details``'e yazılır; geri alma (``unmerge``) buna göre tersini yapar. Birleştirmeden sonra
        değişen bağlara dokunulmaz (sonuç notunda sayısı yazar)."""
        def handle(req: dict[str, Any]) -> ApplyResult:
            return self._merge(req) if req["action"] == "merge" else self._unmerge(req)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            self._finish_merge(cur, req["sys_id"], "rejected", note)

        return self._drain("merge", """
            SELECT sys_id, action, main_ci, duplicate_ci, undo_of, note, requested_by FROM ingest.merge_request
             WHERE status = 'pending' ORDER BY requested_at, sys_id LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    @staticmethod
    def _finish_merge(cur: psycopg.Cursor[Any], sys_id: str, status: str, note: str,
                      details: dict[str, Any] | None = None) -> None:
        cur.execute("""UPDATE ingest.merge_request SET status = %s, result_note = %s, applied_at = now(),
                              details = coalesce(%s, details)
                        WHERE sys_id = %s""",
                    (status, note[:2000], Jsonb(details) if details is not None else None, sys_id))

    def _merge_rejected(self, cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> ApplyResult:
        self._finish_merge(cur, req["sys_id"], "rejected", note)
        return ApplyResult(f"{req['action']}_rejected", req["duplicate_ci"], [], note)

    @staticmethod
    def _merged_into(cur: psycopg.Cursor[Any], ci: str) -> str:
        """Mükerrer olarak birleştirilmiş CI'ın ana CI'ı (zincir izlenir); birleştirilmemişse kendisi."""
        seen = {ci}
        for _ in range(8):
            cur.execute("SELECT duplicate_of FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
            row = cur.fetchone()
            if not row or not row[0] or row[0] in seen:
                return ci
            ci = row[0]
            seen.add(ci)
        return ci

    @staticmethod
    def _lock_merge(cur: psycopg.Cursor[Any], records: Iterable[tuple[str, str]], cis: Iterable[str]) -> None:
        """Önce kaynak kayıtları (alımla aynı danışma kilidi, sıralı), sonra iki CI satırı (sys_id sırasıyla)."""
        _advisory_locks(cur, sorted({f"{ds}:{key}" for ds, key in records}))
        cur.execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[]) ORDER BY sys_id FOR UPDATE",
                    (sorted(set(cis)),))

    def _active_links(self, ci: str) -> list[dict[str, Any]]:
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute("""SELECT sys_id, data_source, source_key, method, rule_ref FROM ingest.identity_link
                             WHERE ci_sys_id = %s AND active AND data_source <> 'Manual'
                             ORDER BY data_source, source_key""", (ci,))
            return dcur.fetchall()

    def _source_record(self, data_source: str, source_key: str) -> IngestRecord:
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute(
                """SELECT data_source, source_key, class_hint, attributes, lookup, external_ids, context, relations,
                          last_seen, last_run
                     FROM ingest.source_record WHERE data_source = %s AND source_key = %s""", (data_source, source_key))
            return _record_from_row(dcur.fetchone())  # type: ignore[arg-type]

    def _relink(self, cur: psycopg.Cursor[Any], index: PostgresCandidateIndex, resolver: IdentityResolver,
                link: Mapping[str, Any], target: str, *, method: str, rule: str, end_reason: str) -> str:
        """Etkin bağı sonlandırıp kaynak kaydını ``target``'a bağlar; yeni bağın sys_id'si."""
        record = self._source_record(link["data_source"], link["source_key"])
        cur.execute("""UPDATE ingest.identity_link SET active = false, ended_at = now(), end_reason = %s
                        WHERE sys_id = %s""", (end_reason[:500], link["sys_id"]))
        self._attach(cur, index, resolver, record, extract_keys(source_record_from_ingest(record)), target,
                     method=method, rule=rule, resolution=None)
        cur.execute("SELECT sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s AND active",
                    (link["data_source"], link["source_key"]))
        return cur.fetchone()[0]  # type: ignore[index]

    def _set_duplicate_of(self, cur: psycopg.Cursor[Any], ci: str, cls: str, old: str | None, new: str | None,
                          reason: str, ref: str) -> dict[str, Any]:
        cur.execute("UPDATE cmdb.cmdb_ci SET duplicate_of = %s, sys_updated_by = %s WHERE sys_id = %s",
                    (new, self.actor, ci))
        change = {"attribute": "duplicate_of", "old": old, "new": new, "source": None, "reason": reason}
        cur.execute("""INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, old_value, new_value, data_source,
                                                   actor, reason, correlation)
                       VALUES (%s, %s, 'duplicate_of', %s, %s, NULL, %s, %s, %s)""",
                    (ci, cls, Jsonb(old), Jsonb(new), self.actor, reason, Jsonb({"merge_request": ref})))
        self._outbox(cur, ci, "cmdb.ci.changed.v1", {"sys_id": ci, "class": cls, "run_id": None,
                                                     "changes": [{k: change[k] for k in ("attribute", "old", "new",
                                                                                         "source")}]})
        return change

    def _repoint_relations(self, cur: psycopg.Cursor[Any], old: str, new: str, ref: str) -> list[dict[str, Any]]:
        """Mükerrerin ilişkilerini bildirenleriyle birlikte ana CI'a taşır. Bu, kaynağın bir sonraki çalışmasının
        türeteceği sonuçla aynıdır: bildiren kayıt ana CI'a bağlıdır ya da hedefi ana CI'a bağlı kayıttır. Mükerrerin
        elle ilişki bildirimi (Manual, mükerrer) ana CI'ın Manual bildirimi olur (ilişki listesi oraya taşınır). İki CI
        arasındaki ilişki kendine ilişki olacağından kalkar. Her ilişki için eski satır, bildirenler ve sonuç döner."""
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute(
                """SELECT r.sys_id, r.parent, r.child, r.type, t.name AS type_name, r.discovery_source,
                          r.first_discovered, r.last_discovered,
                          coalesce((SELECT jsonb_agg(jsonb_build_object(
                                        'data_source', s.data_source, 'source_key', s.source_key,
                                        'first_reported', s.first_reported, 'last_reported', s.last_reported,
                                        'last_run', s.last_run) ORDER BY s.data_source, s.source_key)
                                      FROM cmdb.cmdb_rel_ci_source s WHERE s.rel_sys_id = r.sys_id), '[]'::jsonb)
                            AS reporters
                     FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                    WHERE r.parent = %s OR r.child = %s ORDER BY r.sys_id FOR UPDATE OF r""", (old, old))
            rels = dcur.fetchall()
        out: list[dict[str, Any]] = []
        ended: list[tuple[str, str, str]] = []
        added: list[tuple[str, str, str]] = []
        for r in rels:
            entry = {"sys_id": r["sys_id"], "parent": r["parent"], "child": r["child"], "type": r["type"],
                     "type_name": r["type_name"], "discovery_source": r["discovery_source"],
                     "first_discovered": _jsonable(r["first_discovered"]),
                     "last_discovered": _jsonable(r["last_discovered"]), "reporters": r["reporters"]}
            cur.execute("DELETE FROM cmdb.cmdb_rel_ci_source WHERE rel_sys_id = %s", (r["sys_id"],))
            cur.execute("DELETE FROM cmdb.cmdb_rel_ci WHERE sys_id = %s", (r["sys_id"],))
            ended.append((r["type_name"], r["parent"], r["child"]))
            parent = new if r["parent"] == old else r["parent"]
            child = new if r["child"] == old else r["child"]
            if parent == child:
                entry["dropped"] = True
                out.append(entry)
                continue
            cur.execute(
                """INSERT INTO cmdb.cmdb_rel_ci (parent, child, type, discovery_source, first_discovered, last_discovered)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (parent, child, type) DO NOTHING RETURNING sys_id""",
                (parent, child, r["type"], r["discovery_source"], r["first_discovered"], r["last_discovered"]))
            row = cur.fetchone()
            created = row is not None
            if row is None:
                cur.execute("SELECT sys_id FROM cmdb.cmdb_rel_ci WHERE parent = %s AND child = %s AND type = %s",
                            (parent, child, r["type"]))
                row = cur.fetchone()
            reporters = [{**x, "source_key": new if (x["data_source"], x["source_key"]) == ("Manual", old)
                          else x["source_key"]} for x in r["reporters"]]
            cur.execute(
                """INSERT INTO cmdb.cmdb_rel_ci_source (rel_sys_id, data_source, source_key, first_reported, last_reported,
                                                       last_run)
                   SELECT %s, x.data_source, x.source_key, x.first_reported, x.last_reported, x.last_run
                     FROM jsonb_to_recordset(%s) AS x(data_source text, source_key text, first_reported timestamptz,
                                                     last_reported timestamptz, last_run uuid)
                   ON CONFLICT (rel_sys_id, data_source, source_key) DO NOTHING
                RETURNING data_source, source_key""", (row[0], Jsonb(reporters)))  # type: ignore[index]
            entry.update(new=row[0], created=created, copied=[list(c) for c in cur.fetchall()])  # type: ignore[index]
            if created:
                added.append((r["type_name"], parent, child))
            out.append(entry)
        correlation = {"merge_request": ref}
        self._relation_events(cur, ended, None, added=False, correlation=correlation, reason="merge")
        self._relation_events(cur, added, None, added=True, correlation=correlation, reason="merge")
        return out

    def _restore_relations(self, cur: psycopg.Cursor[Any], entries: list[dict[str, Any]], ref: str) -> int:
        """``_repoint_relations``'ın tersi: eski ilişki satırı kendi sys_id'siyle ve bildirenleriyle geri gelir;
        birleştirmenin ana CI'a kopyaladığı bildirimler kalkar, ana CI'da yalnız birleştirmenin açtığı ve başka
        bildireni kalmayan ilişki biter. Birleştirmeden sonra başka kaynağın bildirdiği ilişkiye dokunulmaz."""
        ended: list[tuple[str, str, str]] = []
        added: list[tuple[str, str, str]] = []
        for e in reversed(entries):
            cur.execute(
                """INSERT INTO cmdb.cmdb_rel_ci (sys_id, parent, child, type, discovery_source, first_discovered,
                                                last_discovered)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING sys_id""",
                (e["sys_id"], e["parent"], e["child"], e["type"], e["discovery_source"], e["first_discovered"],
                 e["last_discovered"]))
            row = cur.fetchone()
            if row is None:
                cur.execute("SELECT sys_id FROM cmdb.cmdb_rel_ci WHERE parent = %s AND child = %s AND type = %s",
                            (e["parent"], e["child"], e["type"]))
                row = cur.fetchone()
                if row is None:  # pragma: no cover - sys_id başka ilişkide (beklenmez)
                    continue
            else:
                added.append((e["type_name"], e["parent"], e["child"]))
            cur.execute(
                """INSERT INTO cmdb.cmdb_rel_ci_source (rel_sys_id, data_source, source_key, first_reported, last_reported,
                                                       last_run)
                   SELECT %s, x.data_source, x.source_key, x.first_reported, x.last_reported, x.last_run
                     FROM jsonb_to_recordset(%s) AS x(data_source text, source_key text, first_reported timestamptz,
                                                     last_reported timestamptz, last_run uuid)
                   ON CONFLICT (rel_sys_id, data_source, source_key) DO NOTHING""", (row[0], Jsonb(e["reporters"])))
            if e.get("dropped") or not e.get("new"):
                continue
            copied = e.get("copied") or []
            if copied:
                cur.execute("""DELETE FROM cmdb.cmdb_rel_ci_source
                                WHERE rel_sys_id = %s AND (data_source, source_key) IN (
                                      SELECT * FROM unnest(%s::text[], %s::text[]))""",
                            (e["new"], [c[0] for c in copied], [c[1] for c in copied]))
            if e.get("created"):
                cur.execute(
                    """DELETE FROM cmdb.cmdb_rel_ci r USING cmdb.cmdb_rel_type t
                        WHERE t.sys_id = r.type AND r.sys_id = %s
                          AND NOT EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci_source s WHERE s.rel_sys_id = r.sys_id)
                    RETURNING t.name, r.parent, r.child""", (e["new"],))
                ended += [(x[0], x[1], x[2]) for x in cur.fetchall()]
        correlation = {"merge_request": ref, "undo": True}
        self._relation_events(cur, ended, None, added=False, correlation=correlation, reason="split")
        self._relation_events(cur, added, None, added=True, correlation=correlation, reason="split")
        return len(added)

    def _merge(self, req: dict[str, Any]) -> ApplyResult:
        main, dup, by, ref = req["main_ci"], req["duplicate_ci"], req["requested_by"], str(req["sys_id"])
        links = self._active_links(dup)
        with self.conn.cursor() as cur, self.conn.cursor(row_factory=dict_row) as dcur:
            self._lock_merge(cur, [(ln["data_source"], ln["source_key"]) for ln in links]
                             + [("Manual", main), ("Manual", dup)], [main, dup])
            links = self._active_links(dup)  # kilitten sonra yeniden (arada bağlanan kayıt da taşınır)
            dcur.execute(SIDE_SQL, ([main, dup],))
            sides = {r["sys_id"]: side_from_row(r) for r in dcur.fetchall()}
            if len(sides) != 2:
                return self._merge_rejected(cur, req, "CI bulunamadı; birleştirme uygulanmadı")
            found = blockers(sides[main], sides[dup])
            if found:
                return self._merge_rejected(cur, req, "Birleştirilemez: " + " ".join(b.message for b in found))
            for ln in links:
                if main in self._no_merge(cur, ln["data_source"], ln["source_key"]):
                    return self._merge_rejected(
                        cur, req, f"Birleştirme yasağı istisnası var: {ln['data_source']} kaydı "
                                  f"({ln['source_key']}) ana CI'a bağlanamaz. Önce istisnayı kaldırın.")
            cls_main, cls_dup = sides[main].sys_class_name, sides[dup].sys_class_name
            main_name, dup_name = sides[main].name or main, sides[dup].name or dup
            dcur.execute("SELECT * FROM cmdb.cmdb_ci WHERE sys_id = %s", (main,))
            mrow = dcur.fetchone() or {}
            main_values = {**{k: v for k, v in mrow.items() if k != "class_attributes"},
                           **(mrow.get("class_attributes") or {})}
            dup_attrs, dup_rels = self._manual_record(cur, dup)
            main_attrs, main_rels = self._manual_record(cur, main)
            carried = manual_carry(dup_attrs, main_values)
            actor = self.actor
            self.actor = by  # bağların, ilişkilerin ve CI değişiminin karar vereni insan
            moved: list[dict[str, Any]] = []
            changes: list[dict[str, Any]] = []
            dependents = 0
            try:
                relations = self._repoint_relations(cur, dup, main, ref)
                index = PostgresCandidateIndex(cur)
                resolver = IdentityResolver(self.rules, index, PostgresLinkStore(cur))
                for ln in links:
                    new_link = self._relink(cur, index, resolver, ln, main, method="merge", rule=f"birleştirme:{ref}",
                                            end_reason=f"mükerrer birleştirildi: {by}")
                    moved.append({"data_source": ln["data_source"], "source_key": ln["source_key"],
                                  "old_link": ln["sys_id"], "new_link": new_link, "method": ln["method"],
                                  "rule": ln["rule_ref"]})
                # Mükerrer artık kimlik adayı değildir: profili boşalır (elle kaydının adı da aday üretmez)
                index.replace(CandidateProfile(dup, cls_dup, resolver.family(cls_dup), keys_from_json({})))
                for m in moved:
                    n, dep_changes = self._move_dependents(cur, m["data_source"], m["source_key"], dup, main, ref,
                                                           move_kind="merge")
                    dependents += n
                    changes += dep_changes
                changes += self._reconcile(cur, main, None, reason="merge", force=True)

                # Elle ilişkiler: mükerrerinkiler ana CI'a; ana CI'ın mükerrere ilişkisi kendine ilişki olur, kalkar
                moved_rels = [r for r in dup_rels if r.get("target_source_key") != main and r not in main_rels]
                main_dropped = [r for r in main_rels if r.get("target_source_key") == dup]
                new_main_rels = [r for r in main_rels if r not in main_dropped] + moved_rels
                if carried or moved_rels or main_dropped:
                    changes += self._set_manual(main, cls_main, {**main_attrs, **carried}, new_main_rels, by, "merge")
                others = self._retarget_manual_relations(dup, main, cls_main, by)
                changes += self._set_manual(dup, cls_dup, {**dup_attrs, **RETIRED_VALUES}, [], by, "merge")
                changes.append(self._set_duplicate_of(cur, dup, cls_dup, None, main, "merge", ref))
                records = self._move_task_records(cur, ref)
            finally:
                self.actor = actor
            note = summary_tr(main=main_name, duplicate=dup_name, links=len(moved),
                              relations=sum(1 for r in relations if not r.get("dropped")), dependents=dependents,
                              carried=len(carried), records=_record_count(records))
            details = {"links": moved, "relations": relations, "carried": carried, "dependents": dependents,
                       "records": records,
                       "prior_lifecycle": prior_lifecycle(dup_attrs),
                       "manual": {"dup_relations": dup_rels, "moved_to_main": moved_rels, "main_dropped": main_dropped,
                                  "others": others},
                       "kept": manual_kept(dup_attrs, main_values), "main_name": main_name, "dup_name": dup_name}
            self._outbox(cur, dup, "evren.ci.merged.v1", {
                "sys_id": dup, "main_ci": main, "by": by, "request": ref, "links": len(moved),
                "relations": len(relations), "dependents_moved": dependents, "carried": sorted(carried)})
            self._finish_merge(cur, ref, "applied", note, details)
        return ApplyResult("merge", main, changes, note)

    @staticmethod
    def _move_task_records(cur: psycopg.Cursor[Any], ref: str) -> dict[str, Any]:
        """Açık süreç kayıtlarının CI'ını taşır (birleştirmede mükerrerden ana CI'a, geri almada geri). Uzlaştırıcının süreç
        tablolarına yazma yetkisi yoktur; işlev kaynağı, hedefi ve kişiyi bekleyen istekten okur (göç 0094)."""
        cur.execute("SELECT itsm.merge_move_records(%s)", (ref,))
        return dict(cur.fetchone()[0] or {})  # type: ignore[index]

    def _retarget_manual_relations(self, old: str, new: str, new_cls: str, actor: str) -> list[dict[str, Any]]:
        """Başka CI'ların mükerrere elle ilişkisi ana CI'ı gösterir (aynısı zaten varsa yinelenmez); geri alma için
        her CI'ın değişen kayıtları (önceki, sonraki; yinelenen için sonraki yok) döner."""
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute(
                """SELECT sr.source_key, sr.attributes, sr.relations, c.sys_class_name
                     FROM ingest.source_record sr JOIN cmdb.cmdb_ci c ON c.sys_id = sr.source_key
                    WHERE sr.data_source = 'Manual' AND sr.source_key <> ALL(%s::text[])
                      AND jsonb_typeof(sr.relations) = 'array' AND sr.relations @> %s
                    ORDER BY sr.source_key""", ([old, new], Jsonb([{"target_source_key": old}])))
            rows = dcur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            rels = list(row["relations"] or [])
            pairs: list[list[Any]] = []
            result: list[Any] = []
            for r in rels:
                if r.get("target_source_key") != old:
                    result.append(r)
                    continue
                after = {**r, "target_source_key": new, "target_class_hint": new_cls}
                if after in rels or after in result:
                    pairs.append([r, None])
                else:
                    pairs.append([r, after])
                    result.append(after)
            self._set_manual(row["source_key"], row["sys_class_name"], dict(row["attributes"] or {}), result, actor,
                             "merge")
            out.append({"ci": row["source_key"], "pairs": pairs})
        return out

    def _unmerge(self, req: dict[str, Any]) -> ApplyResult:
        main, dup, by, ref = req["main_ci"], req["duplicate_ci"], req["requested_by"], str(req["sys_id"])
        with self.conn.cursor() as cur, self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute("""SELECT sys_id, action, status, main_ci, duplicate_ci, details FROM ingest.merge_request
                             WHERE sys_id = %s""", (req["undo_of"],))
            orig = dcur.fetchone()
            if (orig is None or orig["action"] != "merge" or orig["status"] != "applied"
                    or (orig["main_ci"], orig["duplicate_ci"]) != (main, dup)):
                return self._merge_rejected(cur, req, "Geri alınacak uygulanmış birleştirme bulunamadı")
            details = orig["details"] or {}
            moved = details.get("links") or []
            self._lock_merge(cur, [(m["data_source"], m["source_key"]) for m in moved]
                             + [("Manual", main), ("Manual", dup)], [main, dup])
            dcur.execute(SIDE_SQL, ([main, dup],))
            sides = {r["sys_id"]: side_from_row(r) for r in dcur.fetchall()}
            if len(sides) != 2 or sides[dup].duplicate_of != main:
                return self._merge_rejected(cur, req, "Mükerrer artık bu ana CI'a birleştirilmiş görünmüyor; geri alma "
                                                      "uygulanmadı")
            if sides[main].duplicate_of:
                return self._merge_rejected(cur, req, "Ana CI da sonradan başka bir CI ile birleştirilmiş; önce o "
                                                      "birleştirmeyi geri alın")
            cls_main, cls_dup = sides[main].sys_class_name, sides[dup].sys_class_name
            index = PostgresCandidateIndex(cur)
            resolver = IdentityResolver(self.rules, index, PostgresLinkStore(cur))
            actor = self.actor
            self.actor = by
            back: list[dict[str, Any]] = []
            changes: list[dict[str, Any]] = []
            dependents = 0
            try:
                for m in moved:
                    dcur.execute("""SELECT sys_id, data_source, source_key FROM ingest.identity_link
                                     WHERE data_source = %s AND source_key = %s AND active""",
                                 (m["data_source"], m["source_key"]))
                    link = dcur.fetchone()
                    if link is None or link["sys_id"] != m["new_link"]:
                        continue  # birleştirmeden sonra bağ değişti (ayrıldı, başka karar): dokunulmaz
                    self._relink(cur, index, resolver, link, dup, method=m.get("method") or "merge",
                                 rule=m.get("rule") or f"birleştirme geri:{ref}",
                                 end_reason=f"birleştirme geri alındı: {by}")
                    back.append(m)
                self._rebuild_profile(cur, index, resolver, main)
                # Ana CI'da yalnız dönen kaynakların verdiği değerler temizlenir (ayırmadaki gibi)
                changes += self._reconcile(cur, main, None, released={m["data_source"] for m in back},
                                           reason="split", force=True)
                self._restore_relations(cur, details.get("relations") or [], ref)
                for m in back:
                    n, dep_changes = self._move_dependents(cur, m["data_source"], m["source_key"], main, dup, ref)
                    dependents += n
                    changes += dep_changes
                    self._resolve_relations_of(cur, m["data_source"], m["source_key"])
                # Elle değerler ve elle ilişkiler: birleştirmenin yaptığı geri alınır (sonradan değişene dokunulmaz)
                manual = details.get("manual") or {}
                main_attrs, main_rels = self._manual_record(cur, main)
                carried = details.get("carried") or {}
                restored_attrs = {k: v for k, v in main_attrs.items() if not (k in carried and carried[k] == v)}
                moved_rels = manual.get("moved_to_main") or []
                restored_rels = [r for r in main_rels if r not in moved_rels]
                restored_rels += [r for r in manual.get("main_dropped") or [] if r not in restored_rels]
                if restored_attrs != main_attrs or restored_rels != main_rels:
                    changes += self._set_manual(main, cls_main, restored_attrs, restored_rels, by, "split")
                for other in manual.get("others") or []:
                    self._restore_manual_relations(other, by)
                dup_attrs, dup_rels = self._manual_record(cur, dup)
                dup_rels += [r for r in manual.get("dup_relations") or [] if r not in dup_rels]
                changes += self._set_manual(dup, cls_dup, restore_lifecycle(dup_attrs, details.get("prior_lifecycle")
                                                                            or {}), dup_rels, by, "split")
                changes.append(self._set_duplicate_of(cur, dup, cls_dup, main, None, "split", ref))
                changes += self._reconcile(cur, dup, None, reason="split", force=True)
                records = self._move_task_records(cur, ref)
            finally:
                self.actor = actor
            skipped = len(moved) - len(back)
            dup_name = details.get("dup_name") or dup
            note = (f"Birleştirme geri alındı: {len(back)} kaynak kaydı {dup_name} CI'ına döndü, ilişkiler ve elle "
                    "değerler eski yerine kondu; CI yeniden etkin")
            if dependents:
                note += f"; {dependents} bağımlı kayıt geri taşındı"
            returned = _record_count(records)
            if returned:
                note += f"; {returned} açık süreç kaydı yeniden {dup_name} CI'ını gösteriyor"
            if skipped:
                note += f". {skipped} kaynak kaydının bağı birleştirmeden sonra değiştiği için olduğu yerde bırakıldı"
            self._outbox(cur, dup, "evren.ci.unmerged.v1", {
                "sys_id": dup, "main_ci": main, "by": by, "request": ref, "undo_of": str(req["undo_of"]),
                "links": len(back), "skipped": skipped})
            self._finish_merge(cur, ref, "applied", note, {"links": back, "skipped": skipped,
                                                            "dependents": dependents, "records": records})
        return ApplyResult("unmerge", dup, changes, note)

    def _restore_manual_relations(self, other: Mapping[str, Any], actor: str) -> None:
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute("""SELECT sr.attributes, sr.relations, c.sys_class_name FROM ingest.source_record sr
                              JOIN cmdb.cmdb_ci c ON c.sys_id = sr.source_key
                             WHERE sr.data_source = 'Manual' AND sr.source_key = %s""", (other["ci"],))
            row = dcur.fetchone()
        if row is None:
            return
        rels = list(row["relations"] or [])
        result = list(rels)
        for before, after in other.get("pairs") or []:
            if after is not None and after in result:
                result.remove(after)
            if before not in result:
                result.append(before)
        if result != rels:
            self._set_manual(other["ci"], row["sys_class_name"], dict(row["attributes"] or {}), result, actor, "split")

    def rereconcile_source(self, data_source: str, *, batch: int = 500) -> dict[str, int]:
        """Veri kaynağının yaşam döngüsü veya rol sırası değişince (ADR-0009) bağlı CI'ları yeniden uzlaştırır.

        Depo, değişikliği içeren metadata ile kurulmuş olmalıdır. Girdi kayıtları değişmediği için özet denetimi
        atlanır (``force``). Emekli kaynağın tek başına verdiği öznitelikler silinmez (yıkıcı işlem yok, kural 4);
        değer kalır ama kazanan kaynağı olmaz — sayısı ``orphaned`` olarak döner, emeklilik önizlemesi bunu
        önceden gösterir (tools/build_drill.py).
        """
        self.registry.source(data_source)  # tanımsız kaynak açık hata
        with self.conn.cursor() as cur:
            cur.execute("SELECT DISTINCT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND active "
                        "ORDER BY 1", (data_source,))
            cis = [r[0] for r in cur.fetchall()]
        totals = {"cis": len(cis), "changes": 0, "orphaned": 0}
        for start in range(0, len(cis), batch):
            with self.conn.transaction(), self.conn.cursor() as cur:
                for ci in cis[start:start + batch]:
                    before = self._winner_keys(cur, ci)
                    totals["changes"] += len(self._reconcile(cur, ci, None, force=True))
                    totals["orphaned"] += len(before - self._winner_keys(cur, ci))
        return totals

    @staticmethod
    def _winner_keys(cur: psycopg.Cursor[Any], ci: str) -> set[str]:
        cur.execute("SELECT winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", (ci,))
        row = cur.fetchone()
        return set(row[0]) if row and row[0] else set()

    # ------------------------------------------------------------------ dağıtım sonrası uygulama (K1.5, ADR-0047)
    def register_rule_rollout(self) -> dict[str, Any] | None:
        """Çalışan başlarken: uzlaştırma kurallarının izini kayıtlı izle karşılaştırır; izi değişen sınıflar ve kaynaklar
        için yeniden uzlaştırma işi açar. İlk çalıştırmada yalnız temel çizgi kaydedilir (iş açılmaz). Aynı anda başlayan
        çalışanlar danışma kilidiyle tek iş açar; iz işle aynı işlemde yazılır (yarım kalmaz)."""
        prints = reconcile_fingerprints(self.md)
        files = list(self.md.applied_changes)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('evren:rule_rollout', 0))")
            cur.execute("SELECT scope, fingerprint FROM meta.reconcile_fingerprint")
            old = dict(cur.fetchall())
            cur.execute("SELECT name FROM meta.applied_change_file")
            known = {r[0] for r in cur.fetchall()}
            new_files = [f for f in files if f not in known]
            for f in new_files:
                cur.execute("INSERT INTO meta.applied_change_file (name) VALUES (%s) ON CONFLICT DO NOTHING", (f,))
            for scope, fp in prints.items():
                if old.get(scope) != fp:
                    cur.execute("""INSERT INTO meta.reconcile_fingerprint (scope, fingerprint) VALUES (%s, %s)
                                   ON CONFLICT (scope) DO UPDATE SET fingerprint = EXCLUDED.fingerprint,
                                                                     updated_at = now()""", (scope, fp))
            classes, sources = rollout_scope(old, prints)
            # Bağımlı tanımlama kuralı değişti (C1.8, ADR-0089): yerel anahtarlar yeni girdilerle yazılacak
            rekey = rekey_scope(self.md, old, prints)
            # Seçim listesinde eşlenen eski değer değişti (C1.8b, ADR-0090): o değeri taşıyan CI'lar yeniden uzlaşır
            aliases = alias_scope(self.md, old, prints)
            if not old or not (classes or sources or rekey or aliases):
                return None
            out: dict[str, Any] = {"classes": classes, "sources": sources, "change_files": new_files, "total": 0,
                                   "rekey_classes": rekey, "rekey_total": 0}
            if classes or sources:
                cur.execute("""SELECT count(*) FROM cmdb.cmdb_ci c
                                WHERE EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.ci_sys_id = c.sys_id AND l.active
                                                AND (c.sys_class_name = ANY(%s) OR l.data_source = ANY(%s)))""",
                            (classes, sources))
                out["total"] = cur.fetchone()[0]
                cur.execute("""INSERT INTO meta.rule_rollout (classes, sources, change_files, total)
                               VALUES (%s, %s, %s, %s) RETURNING sys_id""", (classes, sources, new_files, out["total"]))
                out["sys_id"] = cur.fetchone()[0]
            if rekey:
                cur.execute("""SELECT count(DISTINCT k.ci_sys_id) FROM ingest.dependent_key k
                                 JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id WHERE c.sys_class_name = ANY(%s)""", (rekey,))
                out["rekey_total"] = cur.fetchone()[0]
                cur.execute("""INSERT INTO meta.rule_rollout (rekey_classes, change_files, total) VALUES (%s, %s, %s)
                               RETURNING sys_id""", (rekey, new_files, out["rekey_total"]))
                out["rekey_id"] = cur.fetchone()[0]
            for match in aliases:
                col, vals = match["field"], [v.lower() for v in match["values"]]
                if match["storage"] == "column" and col in CORE_COLUMNS:
                    cur.execute(sql.SQL("SELECT count(*) FROM cmdb.cmdb_ci WHERE lower(trim({})) = ANY(%s)").format(
                        sql.Identifier(col)), (vals,))
                else:
                    cur.execute("SELECT count(*) FROM cmdb.cmdb_ci WHERE lower(trim(class_attributes->>%s)) = ANY(%s)",
                                (col, vals))
                n = cur.fetchone()[0]
                if n:
                    cur.execute("""INSERT INTO meta.rule_rollout (value_match, change_files, total) VALUES (%s, %s, %s)
                                   RETURNING sys_id""", (Jsonb({**match, "values": vals}), new_files, n))
                    out.setdefault("alias_ids", []).append(cur.fetchone()[0])
                    out["alias_total"] = out.get("alias_total", 0) + n
        log.info("kural değişikliği dağıtıldı: %d sınıf, %d kaynak, %d CI yeniden uzlaştırılacak; bağımlı kimlik: %d "
                 "sınıf, %d CI'ın anahtarı yazılacak", len(classes), len(sources), out["total"], len(rekey),
                 out["rekey_total"])
        return out

    def register_normalization_rollout(self) -> dict[str, Any] | None:
        """Normalleştirme (C1.4, ADR-0085): üretici takma adları ya da şirket kayıtları değişince üreticisi çözülemeyen
        CI'lar için yeniden uzlaştırma işi açar (yalnız onlar; kaynak verisi değişmeden de yeni eşleme yansır). İz
        ``norm:manufacturer``: takma adlar + şirket kaydı sayısı ve son güncellemesi. İz aynıysa iş açılmaz."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*), max(sys_updated_on) FROM ref.core_company")
            n, last = cur.fetchone()  # type: ignore[misc]
        doc = json.dumps([sorted(self.normalization.manufacturers.items()), n, last.isoformat() if last else None])
        fp = hashlib.sha256(doc.encode()).hexdigest()[:32]
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('evren:rule_rollout', 0))")
            cur.execute("SELECT fingerprint FROM meta.reconcile_fingerprint WHERE scope = 'norm:manufacturer'")
            row = cur.fetchone()
            if row and row[0] == fp:
                return None
            cur.execute("""INSERT INTO meta.reconcile_fingerprint (scope, fingerprint) VALUES ('norm:manufacturer', %s)
                           ON CONFLICT (scope) DO UPDATE SET fingerprint = EXCLUDED.fingerprint, updated_at = now()""",
                        (fp,))
            cur.execute("SELECT count(*) FROM cmdb.ci_reconciliation_state WHERE conflicts -> '_dropped' ? 'manufacturer'")
            total = cur.fetchone()[0]  # type: ignore[index]
            if not total:
                return None
            cur.execute("""INSERT INTO meta.rule_rollout (dropped_attr, total) VALUES ('manufacturer', %s)
                           RETURNING sys_id""", (total,))
            rid = cur.fetchone()[0]  # type: ignore[index]
        log.info("normalleştirme değişti: üreticisi çözülemeyen %d CI yeniden uzlaştırılacak", total)
        return {"sys_id": rid, "dropped_attr": "manufacturer", "total": total}

    def apply_rule_rollouts(self, *, max_batches: int = 25, batch: int = 200) -> dict[str, Any]:
        """Açık yeniden uzlaştırma işlerinden en çok ``max_batches`` parti işler (her parti kendi işleminde, kaldığı
        CI'dan devam eder; birden fazla çalışan ``SKIP LOCKED`` ile paylaşır). Girdi değişmediği için özet denetimi
        atlanır (``force``); denetimde neden ``schema``. Kaynağı olmayan CI'a dokunulmaz; kazananı kalmayan değer
        silinmez (kural 4). Dönüş: ``{"batches", "cis", "changed", "failed", "running"}``."""
        out = {"batches": 0, "cis": 0, "changed": 0, "failed": 0, "running": False}
        for _ in range(max_batches):
            with self.conn.transaction(), self.conn.cursor(row_factory=dict_row) as dcur:
                dcur.execute("""SELECT sys_id, classes, sources, last_ci, dropped_attr, rekey_classes, value_match
                                  FROM meta.rule_rollout
                                 WHERE status = 'running' ORDER BY created_at, sys_id LIMIT 1 FOR UPDATE SKIP LOCKED""")
                ro = dcur.fetchone()
                if ro is None:
                    break
                with self.conn.cursor() as cur:
                    if ro["rekey_classes"]:  # bağımlı kimlik (C1.8): yerel anahtarı olan bağımlı CI'lar
                        cis, changed, failed, conflicts = self._rekey_batch(cur, ro, batch)
                        finished = len(cis) < batch
                        cur.execute("""UPDATE meta.rule_rollout SET done = done + %s, changed = changed + %s,
                                              failed = failed + %s, conflicts = conflicts + %s,
                                              last_ci = coalesce(%s, last_ci),
                                              status = CASE WHEN %s THEN 'done' ELSE status END,
                                              finished_at = CASE WHEN %s THEN now() END
                                        WHERE sys_id = %s""",
                                    (len(cis), changed, failed, conflicts, cis[-1] if cis else None, finished, finished,
                                     ro["sys_id"]))
                        out["batches"] += 1
                        out["cis"] += len(cis)
                        out["changed"] += changed
                        out["failed"] += failed
                        continue
                    vm = ro["value_match"]
                    if vm and vm.get("storage") == "column" and vm.get("field") in CORE_COLUMNS:  # eşlenen eski değer
                        cur.execute(sql.SQL("""SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id > %s
                                                  AND lower(trim({})) = ANY(%s) ORDER BY sys_id LIMIT %s""").format(
                            sql.Identifier(vm["field"])), (ro["last_ci"] or "", vm["values"], batch))
                    elif vm:
                        cur.execute("""SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id > %s
                                          AND lower(trim(class_attributes->>%s)) = ANY(%s) ORDER BY sys_id LIMIT %s""",
                                    (ro["last_ci"] or "", vm["field"], vm["values"], batch))
                    elif ro["dropped_attr"]:  # normalleştirme (C1.4): yalnız bu alanı düşürülmüş CI'lar
                        cur.execute("""SELECT s.ci_sys_id FROM cmdb.ci_reconciliation_state s
                                        WHERE s.ci_sys_id > %s AND s.conflicts -> '_dropped' ? %s
                                        ORDER BY s.ci_sys_id LIMIT %s""", (ro["last_ci"] or "", ro["dropped_attr"], batch))
                    else:
                        cur.execute("""SELECT c.sys_id FROM cmdb.cmdb_ci c
                                        WHERE c.sys_id > %s
                                          AND EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.ci_sys_id = c.sys_id
                                                        AND l.active AND (c.sys_class_name = ANY(%s)
                                                                          OR l.data_source = ANY(%s)))
                                        ORDER BY c.sys_id LIMIT %s""",
                                    (ro["last_ci"] or "", ro["classes"], ro["sources"], batch))
                    cis = [r[0] for r in cur.fetchall()]
                    changed = failed = 0
                    for ci in cis:
                        try:
                            with self.conn.transaction():
                                if self._reconcile(cur, ci, None, force=True, reason="schema"):
                                    changed += 1
                        except psycopg.OperationalError:
                            raise
                        except Exception:
                            failed += 1
                            log.exception("yeniden uzlaştırılamadı: iş=%s ci=%s", ro["sys_id"], ci)
                    finished = len(cis) < batch
                    cur.execute("""UPDATE meta.rule_rollout SET done = done + %s, changed = changed + %s,
                                          failed = failed + %s, last_ci = coalesce(%s, last_ci),
                                          status = CASE WHEN %s THEN 'done' ELSE status END,
                                          finished_at = CASE WHEN %s THEN now() END
                                    WHERE sys_id = %s""",
                                (len(cis), changed, failed, cis[-1] if cis else None, finished, finished, ro["sys_id"]))
            out["batches"] += 1
            out["cis"] += len(cis)
            out["changed"] += changed
            out["failed"] += failed
        with self.conn.cursor() as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM meta.rule_rollout WHERE status = 'running')")
            out["running"] = bool(cur.fetchone()[0])
        return out

    def _rekey_batch(self, cur: psycopg.Cursor[Any], ro: Mapping[str, Any], batch: int
                     ) -> tuple[list[str], int, int, int]:
        """Bağımlı tanımlama kuralı değişen sınıflarda bir parti CI'ın yerel anahtarını yazar (C1.8, ADR-0089).
        Dönüş: (CI'lar, yeni anahtar yazılan, hata, çakışma)."""
        cur.execute("""SELECT DISTINCT k.ci_sys_id FROM ingest.dependent_key k JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
                        WHERE c.sys_class_name = ANY(%s) AND k.ci_sys_id > %s ORDER BY 1 LIMIT %s""",
                    (ro["rekey_classes"], ro["last_ci"] or "", batch))
        cis = [r[0] for r in cur.fetchall()]
        changed = failed = conflicts = 0
        for ci in cis:
            try:
                with self.conn.transaction():
                    wrote, clash = self._rekey_dependent(cur, ci)
                changed += wrote
                conflicts += clash
            except psycopg.OperationalError:
                raise
            except Exception:
                failed += 1
                log.exception("bağımlı anahtar yazılamadı: iş=%s ci=%s", ro["sys_id"], ci)
        return cis, changed, failed, conflicts

    def _rekey_dependent(self, cur: psycopg.Cursor[Any], ci: str) -> tuple[bool, bool]:
        """Bağımlı CI'ın yerel anahtarlarını güncel kuralın girdileriyle, bağlı kaynak kayıtlarından yazar (alımdaki
        anahtarla aynı hesap: ``dependent_keys``). Ana CI var olan anahtarlardan alınır (ayırmada taşınmış olabilir).
        Eski anahtarlar silinmez (kural 3). Anahtar aynı ana CI içinde başka CI'da varsa yazılmaz, çakışma sayılır.
        Dönüş: (yeni anahtar yazıldı mı, çakışma var mı)."""
        cur.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
        row = cur.fetchone()
        rule = self.rules.for_class(row[0]) if row else None
        if row is None or rule is None or rule.independent:
            return False, False
        family = rule.scope(row[0], self.hierarchy.family(row[0]))
        cur.execute("SELECT DISTINCT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s", (ci,))
        parents = [r[0] for r in cur.fetchall()]
        cur.execute("""SELECT sr.data_source, sr.attributes FROM ingest.identity_link l
                         JOIN ingest.source_record sr USING (data_source, source_key)
                        WHERE l.active AND l.ci_sys_id = %s AND sr.status IN ('active', 'missing')
                        ORDER BY sr.data_source, sr.source_key""", (ci,))
        wrote = clash = False
        for ds, attrs in cur.fetchall():
            for signature, value in dependent_keys(rule, attrs or {}):
                for parent in parents:
                    cur.execute("""INSERT INTO ingest.dependent_key (parent_ci_sys_id, family, signature, value, ci_sys_id,
                                                                     data_source)
                                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING 1""",
                                (parent, family, signature, value, ci, ds))
                    if cur.fetchone():
                        wrote = True
                        continue
                    cur.execute("""SELECT ci_sys_id FROM ingest.dependent_key WHERE parent_ci_sys_id = %s AND family = %s
                                      AND signature = %s AND value = %s""", (parent, family, signature, value))
                    other = cur.fetchone()
                    clash = clash or (other is not None and other[0] != ci)
        return wrote, clash

    # ------------------------------------------------------------------ istisnalar (K1.3, ADR-0047)

    def _attribute_blocks(self, cur: psycopg.Cursor[Any], ci: str) -> set[tuple[str, str]]:
        cur.execute("""SELECT attribute, blocked_source FROM ingest.rule_exception
                        WHERE kind = 'attribute_block' AND ci_sys_id = %s AND status = 'active'
                          AND valid_until > now()""", (ci,))
        return {(a, b) for a, b in cur.fetchall()}

    def _ignored(self, cur: psycopg.Cursor[Any], data_source: str, source_key: str) -> bool:
        cur.execute("""SELECT 1 FROM ingest.rule_exception WHERE kind = 'ignore_record' AND data_source = %s
                          AND source_key = %s AND status = 'active' AND valid_until > now()""",
                    (data_source, source_key))
        return cur.fetchone() is not None

    def _no_merge(self, cur: psycopg.Cursor[Any], data_source: str, source_key: str) -> set[str]:
        cur.execute("""SELECT ci_sys_id FROM ingest.rule_exception WHERE kind = 'no_merge' AND data_source = %s
                          AND source_key = %s AND status = 'active' AND valid_until > now()""",
                    (data_source, source_key))
        return {str(r[0]) for r in cur.fetchall()}

    def apply_exceptions(self, limit: int = 100) -> list[ApplyResult]:
        """Onaylanan, geri alınan veya süresi dolan istisnanın etkisini uygular (K1.3).

        Süresi dolan etkin istisna "expired" olur. Etkisi değişen öznitelik engelinde CI yeniden uzlaştırılır (engel
        kalkınca kaynağın değeri geri gelir; engellenen kaynaktan başka değer yoksa alan temizlenir). Yok sayılan
        kaydın açık kuyruk kaydı kapanır; yok sayma kalkınca kayıt hemen yeniden çözümlenir. Birleştirme yasağının
        uygulanacak bir etkisi yoktur (yalnızca sonraki eşleşmelerde ve kuyruk kararlarında denetlenir).
        """
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("""UPDATE ingest.rule_exception SET status = 'expired', ended_at = valid_until
                            WHERE status = 'active' AND valid_until <= now()""")

        def handle(row: dict[str, Any]) -> ApplyResult:
            want = bool(row["want"])
            changes: list[dict[str, Any]] = []
            ci = row.get("ci_sys_id")
            with self.conn.cursor() as cur:
                if row["kind"] == "attribute_block":
                    changes = self._reconcile(cur, row["ci_sys_id"], None, force=True, reason="exception",
                                              released=row["blocked_source"] if want else None)
                elif row["kind"] == "ignore_record" and want:
                    cur.execute("""UPDATE ingest.match_candidate SET status = 'expired', decided_by = %s,
                                          decided_at = now(), decision_note = 'İstisna: kayıt yok sayılıyor',
                                          applied_at = now()
                                    WHERE data_source = %s AND source_key = %s AND status = 'open'""",
                                (self.actor, row["data_source"], row["source_key"]))
                elif row["kind"] == "ignore_record":
                    # Yok sayma kalktı: kayıt içeriği değişmemiş olsa da hemen yeniden çözümlenir
                    with self.conn.cursor(row_factory=dict_row) as scur:
                        scur.execute("""SELECT * FROM ingest.source_record WHERE data_source = %s AND source_key = %s
                                           AND status = 'active'""", (row["data_source"], row["source_key"]))
                        src = scur.fetchone()
                    if src is not None and not PostgresLinkStore(cur).get(src["data_source"], src["source_key"]):
                        cur.execute("""UPDATE ingest.source_record SET content_hash = ''
                                        WHERE data_source = %s AND source_key = %s""",
                                    (src["data_source"], src["source_key"]))
                        res = self._process(_record_from_row(src), attach_to=None, method=None)
                        changes, ci = res.changes, res.ci_sys_id
                cur.execute("""UPDATE ingest.rule_exception SET applied = %s, applied_at = now(), apply_error = NULL,
                                      apply_failed_at = NULL WHERE sys_id = %s""", (want, row["sys_id"]))
            return ApplyResult("exception_" + ("applied" if want else "lifted"), ci, changes,
                               "İstisna uygulandı" if want else "İstisnanın etkisi kaldırıldı")

        def fail(cur: psycopg.Cursor[Any], row: dict[str, Any], note: str) -> None:
            # Etki bayrağı değişmez; bir saat sonra (veya durum değişince, tetikleyici sıfırlar) yeniden denenir
            cur.execute("""UPDATE ingest.rule_exception SET apply_error = %s, apply_failed_at = now()
                            WHERE sys_id = %s""", (note[:500], row["sys_id"]))

        return self._drain("exception", """
            SELECT sys_id, kind, data_source, source_key, ci_sys_id, blocked_source,
                   (status = 'active' AND valid_until > now()) AS want
              FROM ingest.rule_exception
             WHERE status IN ('active', 'revoked', 'expired') AND applied <> (status = 'active' AND valid_until > now())
               AND (apply_failed_at IS NULL OR apply_failed_at < now() - interval '1 hour')
             ORDER BY requested_at, sys_id
             LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    def apply_reference_edits(self, limit: int = 100) -> list[ApplyResult]:
        """Referans verisinin elle girişi (C1.8b, ADR-0090; M1.1, ADR-0098). Yalnız onaylanmış (``pending``) istek
        uygulanır; onay dört gözle API'de verilir (``ingest.decide_reference_edit``).

        * Ana veri Evren'de oluşturulmaz ve değiştirilmez (kural 13): yalnız yetkili kaynağı Evren olan tabloda
          (``OWNED_BY_EVREN``: konum) yeni kayıt ve alan düzenlemesi uygulanır. Öteki tablolarda ADR-0090'dan kalan Evren
          satırı yalnız pasifleşir ya da yeniden etkinleşir; eski dönemden kalmış bir oluşturma ya da düzenleme
          isteği gerekçeyle reddedilir (göç 0095 kısıtının savunma derinliği).
        * Satır ``source = 'evren'`` ile yazılır; ServiceNow alımı bu satırı ezmez (``apply_reference`` koruması).
          ServiceNow'dan ilk yüklemeyle gelen konum onaylı ilk düzenlemede devralınır (kaynağı ``evren`` olur).
        * Aynı ad anahtarıyla (``master_key.name_key``: Türkçe katlama, şirkette tür ekleri; ADR-0099) ikinci satır
          açılmaz; ad değişikliği de aynı denetimden geçer.
        * Kanonik eşleme (``alias``/``unalias``, ADR-0099): kaynaktaki mükerrer satır aynı tablodaki kanonik satıra
          eşlenir; kaynak satırı değişmez. Kanonik satır kendisi takma ad olamaz, takma ada eşlenmiş başka satır varsa
          önce o taşınır (zincir yok). Eşleme değişince o alanda ilgili değeri taşıyan CI'lar yeniden uzlaştırılır.
        * Sütunlar ve türler alımla aynı (``coerce_reference``); satır silinmez, etkinlik sütunu olan tabloda pasifleşir.
        """
        def handle(req: dict[str, Any]) -> ApplyResult:
            spec = REFERENCE_TABLES[req["table_name"]]
            table = sql.Identifier("ref", spec.db_table)
            sid, action, values = req["ref_sys_id"], req["action"], dict(req["values"] or {})
            with self.conn.cursor(row_factory=dict_row) as dcur:
                dcur.execute(sql.SQL("SELECT * FROM {} WHERE sys_id = %s").format(table), (sid,))
                row = dcur.fetchone()
                owned = spec.name in OWNED_BY_EVREN
                if action in ("create", "update") and not owned:
                    raise ExceptionBlocked("ana veri yetkili kaynağından gelir; Evren'de oluşturulmaz ve değiştirilmez")
                if action == "create" and row is not None:
                    raise ExceptionBlocked("bu kimlikle kayıt zaten var")
                if action != "create" and row is None:
                    raise ExceptionBlocked("kayıt bulunamadı")
                if action in ("alias", "unalias"):
                    note = self._apply_alias(dcur, spec.name, table, row, action, values)
                elif action in ("deactivate", "activate"):
                    if row.get("source", "servicenow") != "evren" and not owned:
                        raise ExceptionBlocked("kaynaktan gelen kayıt Evren'de değişmez; yetkili kaynağında değiştirin")
                    if not spec.has_active:
                        raise ExceptionBlocked("bu tabloda kayıt pasifleştirilemez")
                    dcur.execute(sql.SQL("UPDATE {} SET active = %s, sys_updated_on = now() WHERE sys_id = %s").format(
                        table), (action == "activate", sid))
                    note = "Kayıt pasifleştirildi" if action == "deactivate" else "Kayıt yeniden etkin"
                else:
                    try:
                        typed = coerce_reference(spec.name, sid, {**({"name": row["name"]} if row else {}), **values})
                    except ReferenceDataError as exc:
                        raise ExceptionBlocked(str(exc)) from None
                    cols = [c for c in typed if c in values]
                    name = typed.get("name")
                    if "name" in values:
                        dcur.execute(sql.SQL("SELECT name FROM {} WHERE name_key = %s AND sys_id <> %s{} LIMIT 1").format(
                            table, sql.SQL(" AND active") if spec.has_active else sql.SQL("")),
                            (name_key(name, company=spec.name in COMPANY_TABLES), sid))
                        same = dcur.fetchone()
                        if same:
                            raise ExceptionBlocked(f"\"{name}\" adıyla kayıt zaten var (\"{same['name']}\")")
                    if action == "create":
                        dcur.execute(sql.SQL("INSERT INTO {t} (sys_id, {cols}, source, sys_updated_on) "
                                             "VALUES (%s, {vals}, 'evren', now())").format(
                            t=table, cols=sql.SQL(", ").join(map(sql.Identifier, cols)),
                            vals=sql.SQL(", ").join([sql.Placeholder()] * len(cols))), (sid, *(typed[c] for c in cols)))
                        note = f"{name} eklendi"
                    else:
                        if not cols:
                            raise ExceptionBlocked("değişecek alan yok")
                        # Konum Evren'indir: ServiceNow'dan gelen satır bu onaylı düzenlemeyle devralınır, alım artık ezmez
                        adopt = row["source"] != "evren"
                        dcur.execute(sql.SQL("UPDATE {t} SET {upd}, source = 'evren', sys_updated_on = now() "
                                             "WHERE sys_id = %s").format(
                            t=table, upd=sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in cols)),
                            (*(typed[c] for c in cols), sid))
                        note = f"{name or row['name']} güncellendi ({', '.join(cols)})" + (
                            "; kayıt ServiceNow'dan Evren'e devralındı" if adopt else "")
                dcur.execute("""UPDATE ingest.reference_edit SET status = 'applied', result_note = %s, applied_at = now()
                                 WHERE sys_id = %s""", (note, req["sys_id"]))
            return ApplyResult("reference_edit", None, [], note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            cur.execute("""UPDATE ingest.reference_edit SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (note, req["sys_id"]))

        return self._drain("reference", """
            SELECT sys_id, table_name, ref_sys_id, action, values, requested_by FROM ingest.reference_edit
             WHERE status = 'pending' ORDER BY requested_at, sys_id
             LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    def _ci_reference_fields(self, table: str) -> list[str]:
        """Bu referans tablosuna başvuran CI kök alanları (sütun): metadata'dan (ör. grup → destek, atama, onay grubu)."""
        return sorted(n for n, f in self.md.fields_of("cmdb_ci").items()
                      if f.get("reference") == table and n in CORE_COLUMNS)

    def _apply_alias(self, dcur: psycopg.Cursor[Any], table_name: str, table: sql.Composable, row: dict[str, Any],
                     action: str, values: dict[str, Any]) -> str:
        """Kanonik eşlemeyi uygular (ADR-0099) ve etkilenen CI'lar için yeniden uzlaştırma işi açar. Döner: sonuç notu."""
        sid = row["sys_id"].strip()
        if action == "alias":
            target = str(values.get("canonical") or "")
            if target == sid:
                raise ExceptionBlocked("kayıt kendine eşlenemez")
            if row.get("canonical"):
                raise ExceptionBlocked("kayıt zaten bir kanonik kayda eşli; önce eşlemeyi kaldırın")
            dcur.execute(sql.SQL("SELECT name, canonical FROM {} WHERE sys_id = %s").format(table), (target,))
            canon = dcur.fetchone()
            if canon is None:
                raise ExceptionBlocked("kanonik kayıt bulunamadı")
            if canon["canonical"]:
                raise ExceptionBlocked(f"\"{canon['name']}\" kendisi bir takma ad; kanonik kayıt takma ad olamaz")
            dcur.execute(sql.SQL("SELECT count(*) AS n FROM {} WHERE canonical = %s").format(table), (sid,))
            if dcur.fetchone()["n"]:
                raise ExceptionBlocked("bu kayda eşlenmiş takma adlar var; önce onları yeni kanonik kayda eşleyin")
            dcur.execute(sql.SQL("UPDATE {} SET canonical = %s WHERE sys_id = %s").format(table), (target, sid))
            moved = [sid]
            note = f"{row['name']} → {canon['name']} kanonik kaydına eşlendi"
        else:
            if not row.get("canonical"):
                raise ExceptionBlocked("kayıt bir kanonik kayda eşli değil")
            moved = [row["canonical"].strip()]
            dcur.execute(sql.SQL("UPDATE {} SET canonical = NULL WHERE sys_id = %s").format(table), (sid,))
            note = f"{row['name']} eşlemesi kaldırıldı"
        self._canonical = None
        if table_name == "core_company":
            self._company_index = None
        total = 0
        for col in self._ci_reference_fields(table_name):
            dcur.execute(sql.SQL("SELECT count(*) AS n FROM cmdb.cmdb_ci WHERE {} = ANY(%s::bpchar[])").format(
                sql.Identifier(col)), (moved,))
            n = dcur.fetchone()["n"]
            if n:
                match = {"field": col, "storage": "column", "values": moved, "reason": "canonical"}
                dcur.execute("""INSERT INTO meta.rule_rollout (value_match, total) VALUES (%s, %s)""", (Jsonb(match), n))
                total += n
        if table_name == "core_company":
            # Mükerrer şirket yüzünden üreticisi çözülemeyip düşmüş CI'lar: eşlemeyle anahtar tek kayda uyar (C1.4)
            dcur.execute("SELECT count(*) AS n FROM cmdb.ci_reconciliation_state "
                         "WHERE conflicts -> '_dropped' ? 'manufacturer'")
            n = dcur.fetchone()["n"]
            if n:
                dcur.execute("INSERT INTO meta.rule_rollout (dropped_attr, total) VALUES ('manufacturer', %s)", (n,))
                total += n
        return note + (f"; {total} CI yeniden uzlaştırılacak" if total else "")

    def apply_requests(self, limit: int = 100) -> dict[str, list[ApplyResult]]:
        """Tüm insan isteklerini bir tur uygular: elle oluşturma, elle düzenleme, elle ilişki, sahiplik onayı, eskime
        kararı, kuyruk kararı, ayırma, mükerrer birleştirme (bu sırayla)."""
        return {"create": self.apply_manual_creates(limit), "manual": self.apply_manual_edits(limit),
                "relation": self.apply_manual_relations(limit), "attest": self.apply_attestations(limit),
                "retire": self.apply_retirements(limit), "decision": self.apply_decisions(limit),
                "split": self.apply_splits(limit), "merge": self.apply_merges(limit),
                "exception": self.apply_exceptions(limit),
                "reference": self.apply_reference_edits(limit)}

    # ------------------------------------------------------------------ eskime işletimi (ADR-0028)
    def _observer_sources(self) -> list[str]:
        reg = self.registry
        return sorted(n for n in reg.sources if reg.counts_for_staleness(n))

    def _source_health(self, cur: psycopg.Cursor[Any]) -> dict[str, bool]:
        """Kaynak başına son çalışma tamamlandı ve devre kesici OK mi (yürüyen çalışma sağlıklı sayılmaz)."""
        cur.execute("""SELECT DISTINCT ON (data_source) data_source, completed IS TRUE AND breaker_state = 'ok'
                         FROM ingest.source_run ORDER BY data_source, started_at DESC""")
        return dict(cur.fetchall())

    def staleness_verdicts(self, ci_ids: list[str] | None = None) -> dict[str, tuple[str, StaleVerdict]]:
        """CI başına eskime kararı (ADR-0028). ``ci_ids`` verilmezse en az bir gözlemci kaydı ``missing`` olan CI'lar
        ile açık veya emekli önerisi olan CI'lar değerlendirilir. Döner: CI → (sınıf, karar)."""
        observers = self._observer_sources()
        now = self.clock()
        with self.conn.cursor() as cur:
            health = self._source_health(cur)
            scope = sql.SQL("l.ci_sys_id = ANY(%s::bpchar[])") if ci_ids is not None else sql.SQL(
                """l.ci_sys_id IN (SELECT l2.ci_sys_id FROM ingest.identity_link l2
                                     JOIN ingest.source_record s2 USING (data_source, source_key)
                                    WHERE l2.active AND s2.status = 'missing' AND l2.data_source = ANY(%s)
                                   UNION SELECT ci_sys_id FROM insight.staleness_case
                                    WHERE status = 'open' OR status = 'retired' AND reappeared_at IS NULL)""")
            cur.execute(sql.SQL("""SELECT ci.sys_id, ci.sys_class_name, sr.data_source, sr.last_seen, sr.status,
                                          COALESCE(ci.life_cycle_stage = 'End of Life' OR ci.install_status = 7, false)
                                     FROM cmdb.cmdb_ci ci
                                     LEFT JOIN ingest.identity_link l ON l.ci_sys_id = ci.sys_id AND l.active
                                                                     AND l.data_source = ANY(%s)
                                     LEFT JOIN ingest.source_record sr USING (data_source, source_key)
                                    WHERE ci.sys_id IN (SELECT l.ci_sys_id FROM ingest.identity_link l WHERE {scope})
                                       OR ci.sys_id = ANY(%s::bpchar[])""").format(scope=scope),
                        [observers, ci_ids if ci_ids is not None else observers, ci_ids or []])
            rows = cur.fetchall()
        by_ci: dict[str, tuple[str, list[Sighting]]] = {}
        self._retired_cis = set()
        for ci, cls, ds, seen, status, retired in rows:
            entry = by_ci.setdefault(ci, (cls, []))
            if retired:
                self._retired_cis.add(ci)
            if ds is not None and status in ("active", "missing"):
                entry[1].append(Sighting(ds, seen, status, health.get(ds, False)))
        return {ci: (cls, self.staleness.evaluate(cls, obs, self.hierarchy, now)) for ci, (cls, obs) in by_ci.items()}

    def evaluate_staleness(self) -> dict[str, int]:
        """Eskime önerilerini açar, ilerletir ve kapatır (ADR-0028). Golden record'a yazmaz.

        * eskimiş / aday: CI başına tek açık öneri (aşama ilerler, son görülme güncellenir); aynı son görülme için
          "korunan" öneri yeniden açılmaz,
        * görülüyor: açık öneri ``recovered`` olur; emekli CI yeniden görüldüyse ``retired_ci_seen`` anomalisi,
        * bastırılan (kaynak sağlıksız): öneriye dokunulmaz (kural 4)."""
        counts = {"opened": 0, "advanced": 0, "recovered": 0, "suppressed": 0, "reappeared": 0}
        verdicts = self.staleness_verdicts()
        if not verdicts:
            return counts
        now = self.clock()
        with self.conn.transaction(), self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT DISTINCT ON (ci_sys_id) sys_id, ci_sys_id, stage, status, last_seen, closed_at,
                                  reappeared_at
                             FROM insight.staleness_case WHERE ci_sys_id = ANY(%s::bpchar[])
                            ORDER BY ci_sys_id, opened_at DESC""", (list(verdicts),))
            latest = {r["ci_sys_id"]: r for r in cur.fetchall()}
            for ci, (_cls, v) in sorted(verdicts.items()):
                case = latest.get(ci)
                obs = Jsonb([o.as_json() for o in v.observations])
                if v.outcome == "suppressed":
                    counts["suppressed"] += 1
                elif v.outcome == "seen":
                    if case and case["status"] == "open":
                        cur.execute("""UPDATE insight.staleness_case SET status = 'recovered', closed_at = %s,
                                              updated_at = %s, observations = %s WHERE sys_id = %s""",
                                    (now, now, obs, case["sys_id"]))
                        counts["recovered"] += 1
                    elif (case and case["status"] == "retired" and case["reappeared_at"] is None
                          and v.last_seen and v.last_seen > case["closed_at"]):
                        cur.execute("UPDATE insight.staleness_case SET reappeared_at = %s, updated_at = %s "
                                    "WHERE sys_id = %s", (v.last_seen, now, case["sys_id"]))
                        name = self._ci_name(cur, ci)
                        cur.execute(
                            """INSERT INTO insight.anomaly (kind, severity, ci_sys_id, detected_at, details, explanation)
                               VALUES ('retired_ci_seen', 'medium', %s, %s, %s, %s)""",
                            (ci, now, Jsonb({"case": case["sys_id"], "observations": obs.obj}),
                             f"Emekliye ayrılan '{name}' yeniden görüldü; CI kendiliğinden canlandırılmadı. "
                             "Yaşam döngüsünü düzenle penceresinden düzeltin veya kaynağı denetleyin."))
                        counts["reappeared"] += 1
                elif v.stage:
                    if case and case["status"] == "open":
                        if case["stage"] != v.stage or case["last_seen"] != v.last_seen:
                            cur.execute("""UPDATE insight.staleness_case SET stage = %s, last_seen = %s,
                                                  observations = %s, updated_at = %s WHERE sys_id = %s""",
                                        (v.stage, v.last_seen, obs, now, case["sys_id"]))
                            counts["advanced"] += case["stage"] != v.stage
                    elif ci not in self._retired_cis and not (case and case["status"] in ("dismissed", "retired")
                                                              and case["last_seen"] == v.last_seen):
                        assert v.rule is not None
                        cur.execute("""INSERT INTO insight.staleness_case (ci_sys_id, stage, rule_class, last_seen,
                                                                         observations, opened_at, updated_at)
                                       VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                                    (ci, v.stage, v.rule.applies_to, v.last_seen, obs, now, now))
                        counts["opened"] += 1
        return counts

    def apply_retirements(self, limit: int = 100) -> list[ApplyResult]:
        """Eskime önerisine verilen insan kararlarını uygular (ADR-0028 §4).

        Uygulama anında yeniden denetlenir: öneri hâlâ açık mı, emekliye ayırmada aşama aday mı ve karar şimdi de
        "aday" mı (CI yeniden görülmemiş, gözlemci kaynaklar sağlıklı; kural 4). Emekliye ayırma yaşam döngüsü
        alanlarını Manual kaydına yazar (neden ``staleness``); koruma öneriyi kapatır. CI silinmez."""
        def reject(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> ApplyResult:
            cur.execute("""UPDATE ingest.retirement_request SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (note, req["sys_id"]))
            return ApplyResult("retire_rejected", req["ci_sys_id"], [], note)

        def handle(req: dict[str, Any]) -> ApplyResult:
            ci = req["ci_sys_id"]
            now = self.clock()
            with self.conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""SELECT c.sys_id, c.stage, c.status, ci.sys_class_name FROM insight.staleness_case c
                                 JOIN cmdb.cmdb_ci ci ON ci.sys_id = c.ci_sys_id
                                WHERE c.sys_id = %s FOR UPDATE OF c""", (req["case_sys_id"],))
                case = cur.fetchone()
                if case is None or case["status"] != "open":
                    return reject(cur, req, "Öneri artık açık değil; karar uygulanmadı")
                changes: list[Any] = []
                if req["action"] == "retire":
                    cls, verdict = self.staleness_verdicts([ci]).get(ci, (case["sys_class_name"], None))
                    if verdict is None or verdict.outcome == "seen":
                        return reject(cur, req, "CI yeniden görüldü; emekliye ayrılmadı")
                    if verdict.outcome == "suppressed":
                        return reject(cur, req, "Gözlemci kaynaklardan birinin son çalışması sağlıklı değil (devre "
                                                "kesici); emekliye ayırma bekletildi")
                    if verdict.outcome != "candidate":
                        return reject(cur, req, "CI henüz emekliye ayırma adayı değil; emekliye ayrılmadı")
                    changes = self._write_manual_values(ci, cls, dict(RETIRED_VALUES), req["requested_by"], "staleness")
                    status, note = "retired", "Emekliye ayrıldı (yaşam döngüsü: End of Life / Retired); CI silinmedi"
                else:
                    status, note = "dismissed", "Korundu; CI yeniden görülüp kaybolmadıkça öneri açılmaz"
                cur.execute("""UPDATE insight.staleness_case SET status = %s, closed_at = %s, updated_at = %s,
                                      decided_by = %s, decision_note = %s WHERE sys_id = %s""",
                            (status, now, now, req["requested_by"], req["note"], case["sys_id"]))
                cur.execute("""UPDATE ingest.retirement_request SET status = 'applied', result_note = %s,
                                      applied_at = now() WHERE sys_id = %s""", (note, req["sys_id"]))
            return ApplyResult(f"retire_{status}", ci, changes, note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            cur.execute("""UPDATE ingest.retirement_request SET status = 'rejected', result_note = %s, applied_at = now()
                            WHERE sys_id = %s""", (note, req["sys_id"]))

        return self._drain("retire", """
            SELECT sys_id, case_sys_id, ci_sys_id, action, note, requested_by FROM ingest.retirement_request
             WHERE status = 'pending' ORDER BY requested_at, sys_id LIMIT 1 FOR UPDATE SKIP LOCKED""",
                           handle, fail, limit)

    # ------------------------------------------------------------------ sahiplik onayı (ADR-0027)
    def _write_manual_values(self, ci: str, cls: str, values: dict[str, Any], actor: str, reason: str) -> list[Any]:
        """Sistem akışının (sahiplik onayı, eskime kararı) değerlerini CI'ın Manual kaynak kaydına yazar ve uzlaştırır;
        değişim nedeni ``reason``. Diğer elle değerler ve elle ilişkiler korunur."""
        with self.conn.cursor() as tcur:  # çağıranın imleci dict_row olabilir
            attrs, rels = self._manual_record(tcur, ci)
        return self._set_manual(ci, cls, {**attrs, **values}, rels, actor, reason)

    def _set_manual(self, ci: str, cls: str, attributes: dict[str, Any], relations: list[Any], actor: str,
                    reason: str) -> list[Any]:
        """CI'ın Manual kaynak kaydını verilen değerler ve elle ilişkilerle yeniden yazar ve uzlaştırır (karar veren
        ``actor``, değişim nedeni ``reason``)."""
        record = IngestRecord(data_source="Manual", run_id=uuid4(), source_key=ci, class_hint=cls,
                              attributes=attributes, relations=relations, observed_at=self.clock())
        saved = self.actor
        self.actor = actor
        try:
            return self._process(record, attach_to=ci, method="manual", change_reason=reason).changes
        finally:
            self.actor = saved

    def apply_attestations(self, limit: int = 100) -> list[ApplyResult]:
        """API'nin kaydettiği sahiplik onayı isteklerini uygular (ADR-0027).

        Uygulama anında yeniden denetlenir: CI kapsamda mı (politika), onay veren hâlâ sorumlu mu (``owner_fields``).
        Geçerse ``attestation_status``, ``attested``, ``attested_by``, ``attested_date`` Manual kaydına yazılır.
        Ret ``attestation_rejected`` anomalisi açar (CI başına tek açık); sonraki onay onu kapatır, kanıt kalır."""
        policy = self.attestation

        def handle(req: dict[str, Any]) -> ApplyResult:
            ci = req["ci_sys_id"]
            now = self.clock()
            with self.conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT to_jsonb(ci) AS doc FROM cmdb.cmdb_ci ci WHERE sys_id = %s FOR UPDATE", (ci,))
                doc = cur.fetchone()["doc"]  # type: ignore[index]
                cls = doc["sys_class_name"]
                pol = policy.policy_for(cls, doc, self.hierarchy)
                note = None
                if pol is None:
                    note = "CI sahiplik onayı kapsamında değil; onay uygulanmadı"
                elif req["attester_user"] not in policy.owners(doc):
                    note = "Onay veren artık bu CI'ın sorumlusu değil; onay uygulanmadı"
                if note:
                    cur.execute("""UPDATE ingest.attestation_request SET status = 'rejected', result_note = %s,
                                          applied_at = now() WHERE sys_id = %s""", (note, req["sys_id"]))
                    return ApplyResult("attest_rejected", ci, [], note)
                attested = req["decision"] == "attested"
                values = {"attestation_status": ATTESTED if attested else REJECTED, "attested": attested,
                          "attested_by": req["attester_user"], "attested_date": now.isoformat()}
                changes = self._write_manual_values(ci, cls, values, req["requested_by"], "attestation")
                assert pol is not None
                if attested:
                    until = (now + pol.period).astimezone(LOCAL_TZ).strftime("%d.%m.%Y")
                    note = f"Onaylandı; {pol.label_tr} politikasıyla {until} tarihine kadar geçerli"
                    cur.execute(
                        """UPDATE insight.anomaly SET status = 'resolved',
                                  explanation = explanation || ' Sorumlu kaydı sonradan onayladı.',
                                  details = details || %s
                            WHERE ci_sys_id = %s AND kind = 'attestation_rejected' AND status IN ('open', 'acknowledged')""",
                        (Jsonb({"resolution": "attested", "resolved_at": now.isoformat(),
                                "request": req["sys_id"]}), ci))
                else:
                    reason = REASONS_TR[req["reason"]]
                    note = f"Reddedildi ({reason}); Veri sorumlusuna anomali açıldı"
                    cur.execute("""SELECT 1 FROM insight.anomaly WHERE ci_sys_id = %s AND kind = 'attestation_rejected'
                                      AND status IN ('open', 'acknowledged')""", (ci,))
                    if cur.fetchone() is None:
                        cur.execute(
                            """INSERT INTO insight.anomaly (kind, severity, ci_sys_id, data_source, detected_at, details,
                                                            explanation)
                               VALUES ('attestation_rejected', 'medium', %s, 'Manual', %s, %s, %s)""",
                            (ci, now, Jsonb({"reason": req["reason"], "note": req["note"], "by": req["attester_user"],
                                             "request": req["sys_id"], "policy": pol.name}),
                             f"Sorumlu sahiplik onayını reddetti: {reason}. Gerekçe: {req['note']}"))
                    else:
                        note = f"Reddedildi ({reason}); açık anomali zaten var"
                cur.execute("""UPDATE ingest.attestation_request SET status = 'applied', result_note = %s,
                                      applied_at = now() WHERE sys_id = %s""", (note, req["sys_id"]))
            return ApplyResult("attest_applied", ci, changes, note)

        def fail(cur: psycopg.Cursor[Any], req: dict[str, Any], note: str) -> None:
            cur.execute("""UPDATE ingest.attestation_request SET status = 'rejected', result_note = %s,
                                  applied_at = now() WHERE sys_id = %s""", (note, req["sys_id"]))

        return self._drain("attest", """
            SELECT sys_id, ci_sys_id, decision, reason, note, attester_user, requested_by
              FROM ingest.attestation_request WHERE status = 'pending' ORDER BY requested_at, sys_id
             LIMIT 1 FOR UPDATE SKIP LOCKED""", handle, fail, limit)

    def expire_attestations(self, limit: int = 500) -> dict[str, int]:
        """Süresi dolan veya onaylayanı artık sorumlu olmayan onayı geçersiz kılar (ADR-0027 §5): kapsamdaki CI
        ``Not Yet Reviewed`` olur, ``attested`` false; ``attested_by``/``attested_date`` son onayın kanıtı olarak kalır.
        Sahip değişikliği reddi de sıfırlar (yeni sorumlu yeniden inceler). Yıkıcı değildir."""
        policy = self.attestation
        if not policy.enabled:
            return {"expired": 0, "owner_changed": 0}
        period, params = policy.period_sql(self.hierarchy)
        owners = policy.owners_sql()
        now = self.clock()
        counts = {"expired": 0, "owner_changed": 0}
        with self.conn.cursor() as cur:
            # Politika ifadesi yalnızca doğrulanmış tanımlayıcılardan kurulur; değerler parametredir.
            cur.execute(sql.SQL(
                """SELECT sys_id, sys_class_name, owner_changed FROM (
                        SELECT ci.sys_id, ci.sys_class_name, ci.attestation_status, ci.attested_date,
                               {period} AS period_days,
                               COALESCE(NOT (ci.attested_by::text = ANY({owners})), true) AS owner_changed
                          FROM cmdb.cmdb_ci ci
                         WHERE ci.attestation_status IN ('Attested', 'Rejected')) x
                     WHERE period_days IS NOT NULL
                       AND (owner_changed
                            OR attestation_status = 'Attested'
                               AND (attested_date IS NULL OR attested_date + make_interval(days => period_days) <= %s))
                     ORDER BY sys_id LIMIT %s""").format(period=sql.SQL(period), owners=sql.SQL(owners)),
                [*params, now, limit])
            due = cur.fetchall()
        for ci, cls, owner_changed in due:
            with self.conn.transaction():
                self._write_manual_values(ci, cls, {"attestation_status": NOT_REVIEWED, "attested": False}, self.actor,
                                          "attestation")
            counts["owner_changed" if owner_changed else "expired"] += 1
        return counts

    def _split_blocker(self, cur: psycopg.Cursor[Any], req: dict[str, Any]) -> str | None:
        cur.execute("SELECT active, ci_sys_id, method FROM ingest.identity_link WHERE sys_id = %s FOR UPDATE",
                    (req["link_sys_id"],))
        link = cur.fetchone()
        if link is None or not link[0] or link[1] != req["ci_sys_id"]:
            return "Bağ istekten sonra değişti; ayırma uygulanmadı"
        if req["data_source"] == "Manual":
            return "Elle giriş kaydı ayrılmaz; elle girilen değerler düzenleme ile kaldırılır"
        if link[2] == "import":
            return "Bu CI'ın sys_id'si bu kaynak kaydından geliyor (ilk yükleme); diğer kayıtları ayırın"
        cur.execute("SELECT count(*) FROM ingest.identity_link WHERE ci_sys_id = %s AND active AND sys_id <> %s "
                    "AND data_source <> 'Manual'", (req["ci_sys_id"], req["link_sys_id"]))
        if cur.fetchone()[0] == 0:  # type: ignore[index]
            return "CI'ın tek kaynak kaydı ayrılamaz"
        if req["target_ci"] is None and not self.registry.may_create_ci(req["data_source"]):
            return "Bu kaynak yeni CI açamaz (gölge/devir); hedef CI seçin"
        return None

    def _rebuild_profile(self, cur: psycopg.Cursor[Any], index: PostgresCandidateIndex, resolver: IdentityResolver,
                         ci: str) -> None:
        """Kimlik profilini CI'ın kalan etkin kaynak kayıtlarından sıfırdan kurar."""
        with self.conn.cursor(row_factory=dict_row) as dcur:
            dcur.execute(
                """SELECT sr.data_source, sr.source_key, sr.class_hint, sr.attributes, sr.lookup, sr.external_ids,
                          sr.context, sr.relations, sr.last_seen, sr.last_run
                     FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key)
                    WHERE l.ci_sys_id = %s AND l.active ORDER BY sr.data_source, sr.source_key""", (ci,))
            rows = dcur.fetchall()
        cur.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
        cls = cur.fetchone()[0]  # type: ignore[index]
        keys = None
        for row in rows:
            k = extract_keys(source_record_from_ingest(_record_from_row(row)))
            keys = k if keys is None else keys.merged(k)
        if keys is None:  # _split_blocker en az bir kalan bağ olmasını sağlar; yine de boş profil güvenlidir
            keys = keys_from_json({})
        index.replace(CandidateProfile(ci, cls, resolver.family(cls), keys))

    # ------------------------------------------------------------------ toplu yardımcı
    def apply_all(self, records: Iterable[IngestRecord]) -> list[ApplyResult]:
        return [self.apply(r) for r in records]
