"""Değişim geçmişinin saklanması ve arşivi (A1.2, ADR-0058): politika doğrulaması, ay hesapları, arşivin mühürlerle
doğrulanması (eksik, fazla, değişmiş, mühürsüz kayıt, ay sınırını aşan mühür), arşivlenmiş dönemde zincir
doğrulaması, durum bulguları ve uyarı sinyali. Veriler sentetiktir."""
from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from evren_core.audit import GENESIS, SealRecord, canonical_line, chain_of, digest_of, verify_chain
from evren_core.metadata import load_metadata
from evren_core.ops import AlertRule, OpsSnapshot, evaluate
from evren_core.retention import (
    CATALOG,
    TablePolicy,
    TableStatus,
    add_months,
    archive_problems,
    destroy_due,
    digest_lines,
    due_months,
    load_retention,
    month_start,
    status_findings,
    validate_retention,
)

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
DOC = yaml.safe_load((REPO / "metadata" / "retention.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------- politika
def test_repository_policy_is_valid_and_covers_the_catalog():
    assert validate_retention(DOC) == []
    pol = load_retention(DOC)
    assert set(pol.tables) == set(CATALOG)
    ci = pol.get("audit.ci_change")
    assert ci.online_months >= 13 and ci.archive_years * 12 >= ci.online_months and ci.personal_data
    assert pol.get("events.outbox").online_days == 30 and pol.get("events.outbox").archive_years == 0
    assert all(t.purpose and t.legal_basis for t in pol.tables.values())
    assert load_metadata(REPO / "metadata").retention_policy.months_ahead == pol.months_ahead


def _with(change):
    doc = copy.deepcopy(DOC)
    change(doc)
    return validate_retention(doc)


def _table(doc, name):
    return next(t for t in doc["tables"] if t["table"] == name)


@pytest.mark.parametrize(("change", "needle"), [
    (lambda d: _table(d, "audit.ci_change").update(online_months=6), "online_months 13"),
    (lambda d: _table(d, "audit.ci_change").update(archive_years=0), "archive_years 1"),
    (lambda d: _table(d, "audit.ci_change").update(online_months=48, archive_years=2), "çevrimiçi süreden kısa"),
    (lambda d: _table(d, "audit.ci_change").update(legal_basis=""), "hukuki dayanak"),
    (lambda d: _table(d, "events.outbox").update(archive_years=3), "türetilmiş veri arşivlenmez"),
    (lambda d: _table(d, "events.outbox").update(online_days=2), "online_days 7"),
    (lambda d: d["tables"].append({"table": "cmdb.cmdb_ci", "online_months": 24}), "katalogda değil"),
    (lambda d: d["tables"].pop(0), "saklama kararı eksik"),
    (lambda d: d["tables"].append(copy.deepcopy(d["tables"][0])), "iki kez"),
    (lambda d: d.update(partitions={"months_ahead": 0}), "months_ahead"),
    (lambda d: _table(d, "gov.task_event").update(online_days=30), "yalnızca türetilmiş"),
])
def test_invalid_policies_are_rejected(change, needle):
    errs = _with(change)
    assert any(needle in e for e in errs), errs


def test_missing_policy_file_is_an_error():
    assert validate_retention(None) and validate_retention({})


# ------------------------------------------------------------------------------------------------- aylar
def test_month_arithmetic_is_utc_and_wraps_years():
    assert month_start(datetime(2026, 11, 30, 23, 30, tzinfo=UTC)) == datetime(2026, 11, 1, tzinfo=UTC)
    assert add_months(datetime(2026, 11, 1, tzinfo=UTC), 2) == datetime(2027, 1, 1, tzinfo=UTC)
    assert add_months(datetime(2026, 1, 1, tzinfo=UTC), -13) == datetime(2024, 12, 1, tzinfo=UTC)


def test_due_months_start_from_oldest_and_stop_at_the_online_horizon():
    pol = TablePolicy("audit.ci_change", online_months=24, archive_years=10)
    assert due_months(pol, None, NOW) == []
    assert due_months(pol, datetime(2025, 1, 15, tzinfo=UTC), NOW) == []          # 24 ay dolmadı
    due = due_months(pol, datetime(2024, 9, 20, tzinfo=UTC), NOW)
    assert [d[0].strftime("%Y%m") for d in due] == ["202409", "202410"]              # Kasım 2024 hâlâ çevrimiçi
    assert due[-1][1] == datetime(2024, 11, 1, tzinfo=UTC)
    assert due_months(TablePolicy("events.outbox", online_days=30), datetime(2020, 1, 1, tzinfo=UTC), NOW) == []


def test_archive_is_destroyed_only_after_archive_years():
    pol = TablePolicy("audit.ci_change", online_months=24, archive_years=10)
    assert destroy_due(pol, datetime(2016, 11, 1, tzinfo=UTC), NOW)          # 2026-11-01'de doldu
    assert not destroy_due(pol, datetime(2016, 12, 1, tzinfo=UTC), NOW)      # 2026-12-01'de dolacak


# ------------------------------------------------------------------------------------------------- arşiv doğrulama
START = datetime(2024, 9, 1, tzinfo=UTC)
END = datetime(2024, 10, 1, tzinfo=UTC)


def row(i: int, at: datetime) -> tuple:
    return (i, at, "a" * 32, "cmdb_ci_linux_server", "ram", {"v": i}, {"v": i + 1}, "Zabbix", "test", "reconciliation",
            {})


def sealed(rows_by_window: list[tuple[datetime, datetime, list[tuple]]]) -> list[SealRecord]:
    seals, prev = [], GENESIS
    for i, (s, e, rows) in enumerate(rows_by_window):
        digest, n = digest_of(rows)
        chain = chain_of(prev, digest)
        seals.append(SealRecord("ci", s, e, n, digest, prev, chain, id=i + 1))
        prev = chain
    return seals


def month_case():
    w1 = (START + timedelta(hours=5), START + timedelta(hours=6))
    w2 = (START + timedelta(hours=6), END)
    r1 = [row(1, w1[0] + timedelta(minutes=5)), row(3, w1[0] + timedelta(minutes=50))]
    r2 = [row(2, w2[0] + timedelta(days=3)), row(4, w2[0] + timedelta(days=20))]
    seals = sealed([(*w1, r1), (*w2, r2)])
    lines = [canonical_line(r) for r in sorted(r1 + r2, key=lambda r: r[0])]
    return seals, lines


def test_archive_matching_its_seals_has_no_problems():
    seals, lines = month_case()
    problems, windows = archive_problems(lines, seals, START, END)
    assert problems == []
    assert [w["rows"] for w in windows] == [2, 2] and [w["digest"] for w in windows] == [s.digest for s in seals]
    assert digest_lines([]) == digest_of([])


@pytest.mark.parametrize(("damage", "needle"), [
    ("drop", "mühürde 2, arşivde 1"),
    ("change", "değiştirilmiş"),
    ("extra", "hiçbir mührün döneminde değil"),
    ("outside", "ayın dışında"),
    ("straddle", "ay sınırını aşıyor"),
])
def test_archive_problems_are_found(damage, needle):
    seals, lines = month_case()
    if damage == "drop":
        lines = lines[1:]
    elif damage == "change":
        lines = [lines[0].replace(b'"ram"', b'"cpu"'), *lines[1:]]
    elif damage == "extra":
        lines = [*lines, canonical_line(row(9, START + timedelta(hours=1)))]  # mühürsüz saat
    elif damage == "outside":
        lines = [*lines, canonical_line(row(9, END + timedelta(hours=1)))]
    elif damage == "straddle":
        seals = [*seals, SealRecord("ci", END - timedelta(minutes=30), END + timedelta(hours=1), 0, "x", "y", "z")]
    problems, _ = archive_problems(lines, seals, START, END)
    assert any(needle in p for p in problems), problems


# ------------------------------------------------------------------------------------------------- zincir
def test_archived_periods_verify_the_chain_without_rows():
    seals, _ = month_case()
    # Arşivlenmiş dönemde kayıt yok (çevrimiçi tablodan kaldırıldı): ufuk verilmezse "silinmiş" görünür
    results = verify_chain(seals, None, lambda s: [])
    assert any(p and "silinmiş" in p for _, p in results)
    assert all(p is None for _, p in verify_chain(seals, None, lambda s: [], archived_until=END))
    # Ufuk zinciri kırmaz: mühür kaydı değiştirilmişse arşivde de yakalanır
    forged = [seals[0], SealRecord("ci", seals[1].period_start, seals[1].period_end, 9, seals[1].digest,
                                   seals[1].prev_chain, "f" * 64)]
    assert verify_chain(forged, None, lambda s: [], archived_until=END)[1][1] is not None


# ------------------------------------------------------------------------------------------------- durum
POLICY = load_retention(DOC)


def status(**kw) -> TableStatus:
    base = {"table": "audit.ci_change", "oldest": NOW - timedelta(days=40), "rows_estimate": 1000,
            "purged_until": None, "ahead_until": datetime(2027, 4, 1, tzinfo=UTC), "default_rows": 0}
    return TableStatus(**{**base, **kw})


def test_status_ok_with_partitions_ahead_and_nothing_due():
    assert status_findings([status()], POLICY, NOW) == ("ok", [])


@pytest.mark.parametrize(("kw", "state", "needle"), [
    ({"ahead_until": datetime(2026, 12, 1, tzinfo=UTC)}, "bad", "gelecek ayın bölümü yok"),
    ({"ahead_until": None}, "bad", "gelecek ayın bölümü yok"),
    ({"ahead_until": datetime(2027, 2, 1, tzinfo=UTC)}, "warn", "tam açılmamış"),
    ({"default_rows": 12}, "warn", "varsayılan bölümde 12"),
    ({"oldest": datetime(2024, 3, 1, tzinfo=UTC)}, "warn", "arşivlenmeyi bekliyor"),
])
def test_status_findings(kw, state, needle):
    got, msgs = status_findings([status(**kw)], POLICY, NOW)
    assert got == state and any(needle in m for m in msgs), msgs


def test_status_warns_when_outbox_cleanup_stops():
    st = TableStatus("events.outbox", NOW - timedelta(days=90), 500, None, expired_rows=40)
    got, msgs = status_findings([st], POLICY, NOW)
    assert got == "warn" and "temizlik çalışmıyor" in msgs[0]


def test_partition_alert_signal():
    rule = AlertRule(id="k", signal="history_partition_missing", title="{value}", severity="critical",
                     for_minutes=0, audience=("evren_operator",), threshold=1)
    assert evaluate(OpsSnapshot(now=NOW), [rule]) == []                                   # bilgi yoksa sessiz
    assert evaluate(OpsSnapshot(now=NOW, history_ahead_until=datetime(2027, 3, 1, tzinfo=UTC)), [rule]) == []
    fired = evaluate(OpsSnapshot(now=NOW, history_ahead_until=datetime(2026, 12, 1, tzinfo=UTC)), [rule])
    assert len(fired) == 1 and "varsayılan bölüme" in fired[0].detail
