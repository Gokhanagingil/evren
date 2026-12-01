"""Değişiklik zekâsı (Z1.1, ADR-0065): gerekçeli risk düzeyi, çakışma, planlanan ↔ gözlenen, "ne değişti?" cümlesi,
politika doğrulaması. Olumsuz senaryolar: bilinmeyen etki, pencere yok, bayat CI, gizli hizmetin adının sızmaması,
izlenmeyen değişikliğin başarısızlık sayılmaması."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from evren_core.change_risk import (
    ChangeRiskPolicy,
    ChangeWindow,
    Collision,
    Observation,
    RiskInput,
    assess,
    collisions,
    recent_summary,
    validate_change_risk,
    verify,
)

REPO = Path(__file__).resolve().parents[3]
DOC = yaml.safe_load((REPO / "metadata" / "change_risk.yaml").read_text(encoding="utf-8"))
POLICY = ChangeRiskPolicy.from_document(DOC)
T0 = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)
WIN = (T0, T0 + timedelta(hours=2))


def keys(a):
    return [f.key for f in a.factors]


def test_repository_policy_is_valid_and_has_a_freeze_window():
    assert validate_change_risk(DOC) == [] and POLICY.freeze and POLICY.freeze[0].level == "high"


def test_base_level_follows_the_most_critical_service():
    hi = assess(RiskInput("normal", WIN, 2, impact=1, services=3, production=2, top_service="Ödeme",
                          top_criticality="1 - most critical"), POLICY)
    assert hi.level == "high" and keys(hi) == ["impact"]
    assert "en kritiği Ödeme (iş kritikliği 1 - most critical)" in hi.text and "2 tanesi üretimde" in hi.text
    assert assess(RiskInput("normal", WIN, 1, impact=3, services=1), POLICY).level == "low"


def test_type_shifts_and_clamping():
    assert assess(RiskInput("emergency", WIN, 1, impact=2, services=1), POLICY).level == "high"
    assert assess(RiskInput("standard", WIN, 1, impact=2, services=1), POLICY).level == "low"
    assert assess(RiskInput("emergency", WIN, 1, impact=1, services=1), POLICY).level == "high"  # üst sınır
    assert assess(RiskInput("standard", WIN, 1, impact=3, services=1), POLICY).level == "low"    # alt sınır


def test_unknown_impact_is_medium_and_says_why():
    no_link = assess(RiskInput("normal", WIN, 2), POLICY)
    assert no_link.level == "medium" and "hizmet bağı eksik" in no_link.text
    no_crit = assess(RiskInput("normal", WIN, 1, services=2), POLICY)
    assert no_crit.level == "medium" and "iş kritikliği girilmemiş" in no_crit.text
    assert "bağlı CI yok" in assess(RiskInput("normal", WIN, 0), POLICY).text


def test_collision_and_history_raise_one_level_each():
    cols = [Collision("CHG2", "ci", 1), Collision("CHG3", "service", 2)]
    a = assess(RiskInput("normal", WIN, 1, impact=3, services=1, collisions=cols, unauthorized_recent=2), POLICY)
    assert a.level == "high" and keys(a) == ["impact", "collision", "history"]
    text = " ".join(f.text for f in a.factors)
    assert "aynı CI'da CHG2" in text and "aynı hizmette CHG3" in text and "son 90 günde 2 yetkisiz" in text
    assert assess(RiskInput("normal", WIN, 1, impact=3, services=1, unauthorized_recent=1), POLICY).level == "low"


def test_floors_freeze_missing_window_and_stale_data():
    freeze = POLICY.freeze[0]
    inside = (freeze.start + timedelta(days=1), freeze.start + timedelta(days=1, hours=2))
    a = assess(RiskInput("standard", inside, 1, impact=3, services=1), POLICY)
    assert a.level == "high" and "Yıl sonu dondurması" in a.text
    nowin = assess(RiskInput("standard", None, 1, impact=3, services=1), POLICY)
    assert nowin.level == "medium" and "pencere yok" in nowin.text.lower()
    stale = assess(RiskInput("normal", WIN, 3, impact=3, services=1, stale_cis=2), POLICY)
    assert stale.level == "medium" and "2 CI 30 günden uzun" in stale.text


def test_hidden_service_still_drives_the_level_but_is_not_named():
    a = assess(RiskInput("normal", WIN, 1, impact=1, services=2, top_service=None, top_criticality=None), POLICY)
    assert a.level == "high" and "görme yetkiniz dışındaki bir hizmet" in a.text
    assert "most critical" not in a.text


def test_collisions_need_overlap_state_and_shared_ci_or_service():
    tgt = ChangeWindow("t", "CHG1", "scheduled", WIN[0], WIN[1], frozenset({"a", "b"}), frozenset({"s1"}))
    others = [
        ChangeWindow("o1", "CHG2", "scheduled", WIN[0] + timedelta(hours=1), WIN[1] + timedelta(hours=3), frozenset({"b"})),
        ChangeWindow("o2", "CHG3", "implement", WIN[0], WIN[1], frozenset({"x"}), frozenset({"s1"})),
        ChangeWindow("o3", "CHG4", "canceled", WIN[0], WIN[1], frozenset({"a"})),                       # durum sayılmaz
        ChangeWindow("o4", "CHG5", "scheduled", WIN[1] + timedelta(hours=3), WIN[1] + timedelta(hours=4),
                     frozenset({"a"})),                                                                 # örtüşmüyor
        ChangeWindow("o5", "CHG6", "scheduled", WIN[1] + timedelta(minutes=30), WIN[1] + timedelta(hours=1),
                     frozenset({"a"})),                                                                 # tolerans içinde
        ChangeWindow("o6", "CHG7", "scheduled", WIN[0], WIN[1], frozenset({"y"}), frozenset({"s9"})),  # ortak yok
        ChangeWindow("t", "CHG1", "scheduled", WIN[0], WIN[1], frozenset({"a"})),                       # kendisi
    ]
    got = collisions(tgt, others, POLICY)
    assert [(c.number, c.reason) for c in got] == [("CHG2", "ci"), ("CHG6", "ci"), ("CHG3", "service")]
    assert collisions(ChangeWindow("u", "CHG9", "scheduled", None, None, frozenset({"a"})), others, POLICY) == []


def test_verification_states():
    obs = [Observation("a", "ram", T0 + timedelta(minutes=30), "authorized", "CHG1")]
    ok = verify("CHG1", "closed", {"a", "b"}, WIN, obs, [])
    assert ok["status"] == "as_planned" and ok["planned_observed"] == ["a"] and ok["planned_silent"] == ["b"]
    assert "1 planlı CI'da izlenen öznitelik değişmedi" in ok["text"]
    rel = [Observation("n", "os", T0 + timedelta(minutes=20), "unauthorized")]
    bad = verify("CHG1", "review", {"a"}, WIN, obs, rel)
    assert bad["status"] == "unplanned" and bad["unplanned"] == ["n"]
    quiet = verify("CHG1", "closed", {"a"}, WIN, [], [])
    assert quiet["status"] == "not_observed" and "başarısızlık işareti değildir" in quiet["text"]
    assert verify("CHG1", "scheduled", {"a"}, WIN, obs, rel)["status"] == "not_started"
    assert verify("CHG1", "closed", {"a"}, None, obs, rel)["status"] == "no_window"
    running = verify("CHG1", "implement", {"a"}, WIN, [], [])
    assert running["status"] == "in_progress" and running["text"].startswith("Ara sonuç")


def test_recent_summary_sentence():
    assert recent_summary(72, [], [], 0) == "Son 72 saatte bu CI'da ve bağımlılıklarında değişiklik görülmedi."
    s = recent_summary(24, [{"verdict": "unauthorized"}, {"verdict": "authorized"}], [{"number": "CHG1"}], 2)
    assert "2 gözlenen değişiklik (1 yetkisiz) ve 1 değişiklik kaydı" in s and "2 bağımlılık yetkiniz dışında" in s


@pytest.mark.parametrize(("patch", "fragment"), [
    ({"base": {1: "high", 2: "medium"}}, "base 1, 2 ve 3"),
    ({"base": {1: "very", 2: "medium", 3: "low"}}, "base düzeyi"),
    ({"unknown": "x"}, "unknown"),
    ({"type_shift": {"urgent": 1}}, "type_shift.urgent"),
    ({"collision": {"states": ["approved"]}}, "collision.states"),
    ({"history": {"days": 0}}, "history.days"),
    ({"freeze": [{"name": "X", "start": "2026-12-24", "end": "2027-01-01"}]}, "saat dilimli"),
    ({"freeze": [{"name": "", "start": "2026-12-24T00:00:00+03:00", "end": "2026-12-20T00:00:00+03:00"}]}, "adı yok"),
    ({"surprise": 1}, "bilinmeyen anahtar"),
])
def test_policy_validation_rejects_bad_documents(patch, fragment):
    doc = {**DOC, **patch}
    assert any(fragment in e for e in validate_change_risk(doc)), validate_change_risk(doc)
