"""Değişim geçmişinin saklanması, bölüm yönetimi ve arşivi (A1.2, F2-10, ADR-0058).

Büyüyen geçmiş tabloları sabit bir katalogdadır (``CATALOG``). Saklama süreleri ``metadata/retention.yaml``'dadır;
yükleyici ``meta.retention_policy``'ye tohumlar ve veritabanı işlevleri (``audit.history_purge``,
``events.outbox_prune``) süreyi oradan okur, çağıranın verdiği değere güvenmez.

* **Çevrimiçi süre** (``online_months``): bu süre dolmadan kayıt silinemez; zaman içinde sorgu bu ufka kadar çalışır.
* **Arşiv süresi** (``archive_years``): süresi dolan ay önce şifreli arşive alınır (A1.1 biçimi, ``EVRNBK1``), arşiv
  mühürlerle doğrulanır, sonra çevrimiçi tablodan kaldırılır. Arşiv süresi dolunca arşiv dosyası imha edilir ve
  imha kaydı tutulur (KVKK: periyodik imha).
* **Türetilmiş veri** (olay kaydı, outbox): arşivlenmez; yayımlanmış satır süresi dolunca silinir. Yayımlanmamış
  satır hiç silinmez.

**Arşivin doğrulanması:** arşiv dosyasının her satırı, mühürde özetlenen satırın ``audit.canonical_line`` biçimidir.
Ay içindeki her mühür dönemi için satırlar ayrılır, sayı ve özet mühürle karşılaştırılır. Mühürsüz satır, sayısı veya
özeti tutmayan dönem ya da ay sınırını aşan mühür arşivi geçersiz kılar; geçersiz arşivle silme yapılmaz. Mühürler
veritabanında kalır: arşivlenmiş dönemin zinciri çevrimiçi doğrulanır (bağ ve özet zinciri), içeriği arşiv
dosyasıyla doğrulanır.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .audit import SealRecord

__all__ = ["CATALOG", "MIN_ONLINE_MONTHS", "RetentionPolicy", "TablePolicy", "TableSpec", "TableStatus", "add_months",
           "archive_problems", "destroy_due", "digest_lines", "due_months", "horizon_text", "load_retention",
           "month_label", "month_start", "status_findings", "validate_retention"]

#: Çevrimiçi tutulacak en kısa süre (yıllık denetim döngüsü + içinde bulunulan ay)
MIN_ONLINE_MONTHS = 13
MAX_ARCHIVE_YEARS = 30


@dataclass(frozen=True)
class TableSpec:
    table: str
    time_column: str
    label: str
    stream: str | None          # mühür akışı (ADR-0039); türetilmiş veride yok
    partitioned: bool           # aylık bölümlü mü (bölümler görev çalışanınca önceden açılır)
    derived: bool = False       # türetilmiş veri: arşivlenmez


CATALOG: dict[str, TableSpec] = {
    "audit.ci_change": TableSpec("audit.ci_change", "changed_at", "CI değişim geçmişi", "ci", True),
    "audit.security_event": TableSpec("audit.security_event", "at", "Güvenlik ve yönetim olayları", "security", False),
    "gov.task_event": TableSpec("gov.task_event", "at", "Görev olayları", "task", False),
    "itsm.sys_audit": TableSpec("itsm.sys_audit", "sys_created_on", "Süreç kaydı geçmişi", "itsm", False),
    "events.outbox": TableSpec("events.outbox", "created_at", "Olay kaydı (outbox)", None, False, derived=True),
    "events.webhook_delivery": TableSpec("events.webhook_delivery", "created_at", "Webhook teslim geçmişi", None, False,
                                         derived=True),
}


@dataclass(frozen=True)
class TablePolicy:
    table: str
    online_months: int = 0
    online_days: int = 0
    archive_years: int = 0
    personal_data: bool = False
    purpose: str = ""
    legal_basis: str = ""

    @property
    def spec(self) -> TableSpec:
        return CATALOG[self.table]


@dataclass(frozen=True)
class RetentionPolicy:
    tables: Mapping[str, TablePolicy]
    months_ahead: int = 3

    def get(self, table: str) -> TablePolicy | None:
        return self.tables.get(table)


_TABLE_KEYS = {"table", "online_months", "online_days", "archive_years", "personal_data", "purpose", "legal_basis"}


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def validate_retention(doc: Mapping[str, Any] | None) -> list[str]:
    """``metadata/retention.yaml`` doğrulaması. Dosya zorunludur: saklama kararı olmadan geçmiş sınırsız büyür."""
    where = "retention.yaml"
    if not doc:
        return [f"{where}: dosya yok veya boş (saklama kararı zorunlu)"]
    errs: list[str] = []
    unknown = set(doc) - {"tables", "partitions"}
    if unknown:
        errs.append(f"{where}: bilinmeyen anahtar: {', '.join(sorted(unknown))}")
    ahead = (doc.get("partitions") or {}).get("months_ahead", 3)
    if _int(ahead) is None or not 1 <= ahead <= 24:
        errs.append(f"{where}: partitions.months_ahead 1 ile 24 arasında olmalı")
    seen: set[str] = set()
    for i, t in enumerate(doc.get("tables") or []):
        name = t.get("table") if isinstance(t, Mapping) else None
        at = f"{where}: tables[{i}]" + (f" ({name})" if name else "")
        if not isinstance(t, Mapping) or name not in CATALOG:
            errs.append(f"{at}: tablo katalogda değil (izinli: {', '.join(CATALOG)})")
            continue
        if name in seen:
            errs.append(f"{at}: tablo iki kez tanımlı")
        seen.add(name)
        bad = set(t) - _TABLE_KEYS
        if bad:
            errs.append(f"{at}: bilinmeyen anahtar: {', '.join(sorted(bad))}")
        spec = CATALOG[name]
        if not str(t.get("purpose") or "").strip() or not str(t.get("legal_basis") or "").strip():
            errs.append(f"{at}: amaç (purpose) ve hukuki dayanak (legal_basis) yazılmalı")
        years = t.get("archive_years", 0)
        if spec.derived:
            days = t.get("online_days")
            if _int(days) is None or not 7 <= days <= 365:
                errs.append(f"{at}: türetilmiş veride online_days 7 ile 365 arasında olmalı")
            if "online_months" in t or years:
                errs.append(f"{at}: türetilmiş veri arşivlenmez (online_months ve archive_years kullanılmaz)")
            continue
        months = t.get("online_months")
        if _int(months) is None or not MIN_ONLINE_MONTHS <= months <= 120:
            errs.append(f"{at}: online_months {MIN_ONLINE_MONTHS} ile 120 arasında olmalı")
        if "online_days" in t:
            errs.append(f"{at}: online_days yalnızca türetilmiş veride kullanılır")
        if _int(years) is None or not 1 <= years <= MAX_ARCHIVE_YEARS:
            errs.append(f"{at}: archive_years 1 ile {MAX_ARCHIVE_YEARS} arasında olmalı")
        elif _int(months) is not None and years * 12 < months:
            errs.append(f"{at}: arşiv süresi çevrimiçi süreden kısa olamaz")
    missing = set(CATALOG) - seen
    if missing:
        errs.append(f"{where}: saklama kararı eksik: {', '.join(sorted(missing))}")
    return errs


def load_retention(doc: Mapping[str, Any] | None) -> RetentionPolicy:
    errs = validate_retention(doc)
    if errs:
        raise ValueError("; ".join(errs))
    assert doc is not None
    tables = {t["table"]: TablePolicy(table=t["table"], online_months=int(t.get("online_months", 0)),
                                      online_days=int(t.get("online_days", 0)),
                                      archive_years=int(t.get("archive_years", 0)),
                                      personal_data=bool(t.get("personal_data", False)),
                                      purpose=str(t["purpose"]).strip(), legal_basis=str(t["legal_basis"]).strip())
              for t in doc["tables"]}
    return RetentionPolicy(tables, int((doc.get("partitions") or {}).get("months_ahead", 3)))


# ---------------------------------------------------------------------------------------------- aylar (UTC)
def month_start(at: datetime) -> datetime:
    at = at.astimezone(UTC)
    return at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def add_months(at: datetime, n: int) -> datetime:
    y, m = divmod(at.month - 1 + n, 12)
    return at.replace(year=at.year + y, month=m + 1)


def month_label(at: datetime) -> str:
    return month_start(at).strftime("%Y%m")


def due_months(policy: TablePolicy, oldest: datetime | None, now: datetime) -> list[tuple[datetime, datetime]]:
    """Çevrimiçi süresi dolmuş ve hâlâ çevrimiçi olan aylar (en eskiden başlayarak; arşivlenip kaldırılmalı)."""
    if oldest is None or policy.spec.derived:
        return []
    cutoff = add_months(month_start(now), -policy.online_months)
    out: list[tuple[datetime, datetime]] = []
    m = month_start(oldest)
    while m < cutoff:
        out.append((m, add_months(m, 1)))
        m = add_months(m, 1)
    return out


def destroy_due(policy: TablePolicy, period_end: datetime, now: datetime) -> bool:
    """Arşiv süresi doldu mu (dönemin bitişinden itibaren ``archive_years``)?"""
    return add_months(period_end, 12 * policy.archive_years) <= now


# ---------------------------------------------------------------------------------------------- arşiv doğrulama
def _row_time(line: bytes) -> datetime:
    row = json.loads(line)
    return datetime.fromisoformat(row[1])


def archive_problems(lines: Iterable[bytes], seals: Sequence[SealRecord], start: datetime,
                     end: datetime) -> tuple[list[str], list[dict[str, Any]]]:
    """Arşiv satırlarını (``canonical_line``, kimlik sırasıyla) ayın mühürleriyle karşılaştırır.

    Dönüş: (sorunlar, dönem özetleri). Sorun yoksa arşiv bu mühürlerle birebir aynıdır."""
    problems: list[str] = []
    inside = sorted((s for s in seals if s.period_end > start and s.period_start < end), key=lambda s: s.period_start)
    for s in inside:
        if s.period_start < start or s.period_end > end:
            problems.append(f"Mühür dönemi ({s.period_start.isoformat()} – {s.period_end.isoformat()}) ay sınırını "
                            "aşıyor; bu ay tek başına arşivlenemez")
    buckets: dict[int, list[bytes]] = {i: [] for i in range(len(inside))}
    orphans = 0
    for line in lines:
        t = _row_time(line)
        if not start <= t < end:
            problems.append("Arşivde ayın dışında kalan kayıt var")
            continue
        idx = next((i for i, s in enumerate(inside) if s.period_start <= t < s.period_end), None)
        if idx is None:
            orphans += 1
        else:
            buckets[idx].append(line)
    if orphans:
        problems.append(f"{orphans} kayıt hiçbir mührün döneminde değil (mühürlenmemiş kayıt arşivlenemez)")
    windows: list[dict[str, Any]] = []
    for i, s in enumerate(inside):
        digest, count = digest_lines(buckets[i])
        windows.append({"start": s.period_start.isoformat(), "end": s.period_end.isoformat(), "rows": count,
                        "digest": digest, "seal": s.id})
        if count != s.row_count:
            problems.append(f"{s.period_start.isoformat()} dönemi: mühürde {s.row_count}, arşivde {count} kayıt")
        elif digest != s.digest:
            problems.append(f"{s.period_start.isoformat()} dönemi: kayıtlar mühürle tutmuyor (değiştirilmiş)")
    return problems, windows


def digest_lines(lines: Iterable[bytes]) -> tuple[str, int]:
    """``audit.digest_of`` ile aynı özet, satırlar zaten ``canonical_line`` biçimindeyken."""
    h = hashlib.sha256()
    n = 0
    for line in lines:
        h.update(line)
        h.update(b"\n")
        n += 1
    return h.hexdigest(), n


# ---------------------------------------------------------------------------------------------- durum
@dataclass(frozen=True)
class TableStatus:
    table: str
    oldest: datetime | None
    rows_estimate: int
    purged_until: datetime | None
    ahead_until: datetime | None = None     # bölümlü tabloda son bölümün bitişi
    default_rows: int = 0                   # bölümlü tabloda varsayılan bölümdeki kayıt (bölüm boşluğu)
    expired_rows: int = 0                   # türetilmiş veride süresi dolmuş ve hâlâ duran satır


def status_findings(statuses: Sequence[TableStatus], policy: RetentionPolicy, now: datetime,
                    *, archive_grace_months: int = 2) -> tuple[str, list[str]]:
    """Sistem durumu: (``ok`` | ``warn`` | ``bad``, Türkçe bulgular).

    * Gelecek ay için bölüm yoksa ``bad`` (yeni kayıtlar varsayılan bölüme düşer, sonra o ayın bölümü açılamaz).
    * Önümüzdeki ``months_ahead`` ay için bölüm eksikse veya varsayılan bölümde kayıt varsa ``warn``.
    * Çevrimiçi süresi dolmuş ay ``archive_grace_months`` aydan uzun süredir arşivlenmediyse ``warn``.
    * Türetilmiş veride süresi dolmuş satır duruyorsa ``warn`` (temizlik çalışmıyor)."""
    bad: list[str] = []
    warn: list[str] = []
    for st in statuses:
        pol = policy.get(st.table)
        spec = CATALOG[st.table]
        if spec.partitioned:
            if st.ahead_until is None or st.ahead_until <= add_months(month_start(now), 1):
                bad.append(f"{spec.label}: gelecek ayın bölümü yok; yeni kayıtlar varsayılan bölüme düşer.")
            elif st.ahead_until < add_months(month_start(now), policy.months_ahead + 1):
                warn.append(f"{spec.label}: önümüzdeki {policy.months_ahead} ayın bölümleri tam açılmamış.")
            if st.default_rows:
                warn.append(f"{spec.label}: varsayılan bölümde {st.default_rows} kayıt var (bölüm boşluğu).")
        if pol is None:
            continue
        if spec.derived:
            if st.expired_rows:
                warn.append(f"{spec.label}: süresi dolmuş {st.expired_rows} yayımlanmış satır duruyor (temizlik "
                            "çalışmıyor).")
            continue
        late = due_months(pol, st.oldest, add_months(now, -archive_grace_months))
        if late:
            warn.append(f"{spec.label}: çevrimiçi süresi ({pol.online_months} ay) dolmuş {len(late)} ay "
                        "arşivlenmeyi bekliyor.")
    if bad:
        return "bad", bad + warn
    if warn:
        return "warn", warn
    return "ok", []


def horizon_text(purged_until: datetime | None) -> str | None:
    """Zaman içinde sorgunun ufku (bu andan önceki geçmiş arşivde)."""
    return None if purged_until is None else purged_until.astimezone(UTC).strftime("%d.%m.%Y")
