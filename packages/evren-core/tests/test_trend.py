"""Eğilim anomalileri (Z1.11, F3-12, ADR-0076): sağlıkta ani düşüş ve süregelen kötüleşme, kaynakta süregelen azalma,
politika doğrulaması ve panel düzenlemesi, kurallı ipuçları."""
from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core.anomaly_explain import explain, facts
from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.metadata import load_metadata
from evren_core.policy_edit import POLICIES
from evren_core.trend import Snapshot, TrendPolicy, health_findings, load_trend, snapshot_from_row, source_finding, validate_trend

REPO = Path(__file__).resolve().parents[3]
T0 = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)
P = TrendPolicy()


def snap(hours: float, overall=90.0, coverage=95.0, completeness=90.0, metrics=None):
    scores = {"overall": overall, "completeness": completeness, "correctness": 92.0, "compliance": 88.0,
              "coverage": coverage}
    return Snapshot(T0 + timedelta(hours=hours), scores, metrics or {}, {k: k.split(":")[1] for k in (metrics or {})})


def test_sudden_drop_names_the_dimension_and_the_metric_that_fell():
    before = snap(0, coverage=95, metrics={"coverage:monitoring": 96.0, "coverage:security": 94.0})
    after = snap(25, coverage=82, overall=86, metrics={"coverage:monitoring": 70.0, "coverage:security": 93.0})
    found = health_findings([before, snap(12, coverage=94), after], P)
    assert [(f.subject, f.mode, f.severity) for f in found] == [("coverage", "drop", "high")]  # 13 ≥ 2×5
    f = found[0]
    assert f.text == "Kapsam 95 → 82 (13 puan düşüş, son 24 saatte)."
    assert f.details["movers"][0] == {"id": "coverage:monitoring", "label": "monitoring", "before": 96.0, "after": 70.0,
                                      "drop": 26.0}
    assert f.window == (before.taken_at, after.taken_at)
    # Genel puan da düştü (4 puan; eşik altı) ama boyut yazıldıysa genel puan ayrıca yazılmaz
    big = health_findings([snap(0, overall=90), snap(25, overall=80, coverage=82)], P)
    assert [f.subject for f in big] == ["coverage"]
    only_overall = health_findings([snap(0, overall=90), snap(25, overall=84)], P)
    assert [(f.subject, f.severity) for f in only_overall] == [("overall", "medium")]


def test_sustained_decline_needs_every_day_not_higher_and_enough_total():
    days = [snap(24 * i, completeness=v) for i, v in enumerate([90, 89.5, 89, 88.5, 88, 87.6, 86.9])]
    found = health_findings(days, P)
    assert [(f.subject, f.mode) for f in found] == [("completeness", "sustained")]
    assert "7 gündür hiç yükselmeden düşüyor: 90 → 86,9" in found[0].text
    assert found[0].details["daily"] == [90.0, 89.5, 89.0, 88.5, 88.0, 87.6, 86.9]
    bumpy = [snap(24 * i, completeness=v) for i, v in enumerate([90, 89, 89.5, 88, 87.5, 87, 86])]
    assert health_findings(bumpy, P) == []  # bir gün yükseldi
    small = [snap(24 * i, completeness=v) for i, v in enumerate([90, 89.8, 89.6, 89.4, 89.2, 89.0, 88.8])]
    assert health_findings(small, P) == []  # toplam 1,2 puan < 3
    assert health_findings(days, P, skip={"completeness"}) == []  # açık anomali varken yenisi yok
    assert health_findings(days[:1], P) == [] and health_findings([], P) == []


def test_snapshot_from_row_reads_metrics_from_details():
    s = snapshot_from_row(T0, {"overall": 90, "coverage": None}, {"dimensions": {"coverage": {"metrics": [
        {"id": "monitoring", "label": "İzleme kapsamı", "pct": 91.5}, {"id": "x", "label": "Boş", "pct": None}]}}})
    assert s.scores == {"overall": 90.0, "coverage": None}
    assert s.metrics == {"coverage:monitoring": 91.5, "coverage:x": None}
    assert s.labels["coverage:monitoring"] == "İzleme kapsamı"


def test_source_decline_compares_first_and_last_runs():
    runs = [(T0 + timedelta(days=i), c) for i, c in enumerate([1000, 960, 920, 880, 840, 800, 760, 720])]
    f = source_finding("BMC", "BMC Helix Discovery", runs, P)
    assert f is not None and (f.kind, f.subject, f.severity) == ("source_decline", "BMC", "medium")
    assert f.details["before"] == 960 and f.details["after"] == 760 and f.details["steady"] is True
    assert f.text == "BMC Helix Discovery kayıt sayısı 8 çalışmada 960 → 760 (%21 azalma; her çalışmada biraz daha az)."
    # Devre kesicinin hiç açılmadığı kademeli kayıp: her çalışma bir öncekinden yalnız %4–5 az
    assert all(b / a > 0.94 for (_, a), (_, b) in itertools.pairwise(runs))
    slight = [(T0 + timedelta(days=i), c) for i, c in enumerate([1000, 980, 960, 930, 900, 860, 820, 790])]
    assert source_finding("BMC", "BMC", slight, P) is None  # %16 < %20
    noisy = [(T0 + timedelta(days=i), c) for i, c in enumerate([1000, 1020, 990, 1010, 1000, 995, 1005])]
    assert source_finding("BMC", "BMC", noisy, P) is None
    few = runs[:5]
    assert source_finding("BMC", "BMC", few, P) is None  # en az 6 çalışma
    steep = [(T0 + timedelta(days=i), c) for i, c in enumerate([1000, 1000, 1000, 700, 500, 400, 400])]
    g = source_finding("Zabbix", "Zabbix", steep, P)
    assert g is not None and g.severity == "high" and g.details["pct"] == 60.0 and g.details["steady"] is True
    assert source_finding("X", "X", [(T0, 0)] * 6, P) is None


def test_policy_validation_and_panel_edit():
    md = load_metadata(REPO / "metadata")
    assert validate_trend(md.trend) == [] and md.trend_policy == TrendPolicy()
    assert load_trend(None) == TrendPolicy()
    assert any("drop_points" in e for e in validate_trend({"health": {"drop_points": 0}}))
    assert any("bilinmeyen" in e for e in validate_trend({"health": {"esik": 3}}))
    assert any("iki katı" in e for e in validate_trend({"source": {"min_runs": 4, "edge_runs": 3}}))
    assert POLICIES["trend"].label == "Eğilim anomalileri"
    out = apply_changes(md, [Change("set_policy", "trend", "health", {"value": {
        "window_hours": 12, "drop_points": 3, "sustained_days": 5, "sustained_points": 2}})])
    assert out.trend_policy.drop_points == 3 and out.trend_policy.decline_pct == 20
    with pytest.raises(ChangeError):
        apply_changes(md, [Change("set_policy", "trend", "source", {"value": {
            "window_days": 30, "min_runs": 6, "edge_runs": 3, "decline_pct": 95}})])


def test_hints_for_health_decline_correlate_sources_imports_and_published_sets():
    row = {"kind": "health_decline", "severity": "high", "status": "open", "ci_name": None, "ci_class": None,
           "data_source": None, "detected_at": None, "explanation": "Kapsam 95 → 82 (13 puan düşüş, son 24 saatte).",
           "details": {"dimension": "coverage", "label": "Kapsam", "before": 95.0, "after": 82.0, "drop": 13.0,
                       "movers": [{"label": "İzleme kapsamı", "before": 96.0, "after": 70.0}]}}
    doc = explain(facts(row, {"source_issues": ["Zabbix"], "published_sets": ["Yeni zorunlu alan"],
                              "ci_before": 1000, "ci_after": 1300, "current": 83.0}))
    ids = [h["id"] for h in doc["hypotheses"]]
    assert ids[0] == "kaynak_sorunu" and set(ids) >= {"toplu_ekleme", "olcut_degisti", "veri_bozuluyor"}
    assert "toparlandi" not in ids
    first = doc["hypotheses"][0]
    assert "Zabbix" in first["evidence"][0] and "İzleme kapsamı: %96.0 → %70.0" in first["evidence"][1]
    recovered = explain(facts(row, {"current": 92.0}))
    assert [h["id"] for h in recovered["hypotheses"]] == ["veri_bozuluyor", "toparlandi"]
    assert recovered["paragraph"].startswith("Sağlık puanı düşüşü. Kapsam 95 → 82")


def test_hints_for_source_decline_tell_visibility_from_decommission():
    row = {"kind": "source_decline", "severity": "medium", "status": "open", "ci_name": None, "ci_class": None,
           "data_source": "BMC", "detected_at": None, "explanation": "BMC kayıt sayısı azalıyor.",
           "details": {"before": 1000, "after": 780, "pct": 22.0, "runs": 8, "steady": True, "counts": [1000, 900, 780]}}
    seen = explain(facts(row, {"missing": 220, "missing_seen_elsewhere": 200, "missing_retired": 5}))
    assert [h["id"] for h in seen["hypotheses"]][:2] == ["gorunurluk_daraldi", "kademeli_kayip"]
    assert seen["hypotheses"][0]["confidence"] == "high"
    gone = explain(facts(row, {"missing": 220, "missing_seen_elsewhere": 0, "missing_retired": 210}))
    assert gone["hypotheses"][0]["id"] == "planli_kuculme"
    blank = explain(facts({**row, "details": {**row["details"], "steady": False}}, {}))
    assert [h["id"] for h in blank["hypotheses"]] == ["nedeni_belirsiz"]
