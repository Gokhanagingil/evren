""""Ya şöyle olursa?" (Z1.2, ADR-0066): yayılım, yedekli grup (çoğunluk), kapasite kaybı, döngü, tek hata noktası,
cümle ve politika doğrulaması."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evren_core.metadata import load_metadata
from evren_core.scenario import (
    RedundancyPolicy,
    chain,
    confidence,
    dependency_path,
    method_text,
    propagate,
    recommendations,
    simulate,
    single_points,
    summary_sentence,
    validate_redundancy,
)

REPO = Path(__file__).resolve().parents[3]
MD = load_metadata(REPO / "metadata")
DOC = yaml.safe_load((REPO / "metadata" / "redundancy.yaml").read_text(encoding="utf-8"))

# svc → app → (cluster → n1, n2) ; app → db ; web → app
DEPS = {"svc": {"app"}, "app": {"cluster", "db"}, "cluster": {"n1", "n2"}, "web": {"app"}}
GROUP = {"cluster": 1}
TOTAL = {"cluster": 2}


def test_repository_policy_is_valid_and_expands_subclasses():
    assert validate_redundancy(DOC, hierarchy=MD.hierarchy) == []
    groups = RedundancyPolicy.from_document(DOC).group_classes(MD.hierarchy)
    assert groups["cmdb_ci_win_cluster"] == 1 and groups["cmdb_ci_vcenter_cluster"] == 1
    assert "cmdb_ci_linux_server" not in groups


def test_plain_dependency_failure_takes_everything_above_down():
    st = simulate({"db"}, DEPS, GROUP, TOTAL)
    assert st == {"db": "down", "app": "down", "svc": "down", "web": "down"}


def test_one_cluster_member_down_only_degrades():
    st = simulate({"n1"}, DEPS, GROUP, TOTAL)
    assert st["cluster"] == "degraded" and st["app"] == "degraded" and st["svc"] == "degraded"
    both = simulate({"n1", "n2"}, DEPS, GROUP, TOTAL)
    assert both["cluster"] == "down" and both["svc"] == "down"


def test_quorum_and_members_outside_the_reached_graph_count():
    # Üç üyeli kümede iki üye çalışmalı: biri düşünce kapasite kaybı, ikisi düşünce kesinti
    deps = {"cluster": {"n1", "n2"}}          # n3 yayılımda görülmedi ama sayılır
    assert simulate({"n1"}, deps, {"cluster": 2}, {"cluster": 3})["cluster"] == "degraded"
    assert simulate({"n1", "n2"}, deps, {"cluster": 2}, {"cluster": 3})["cluster"] == "down"


def test_cycles_terminate():
    deps = {"a": {"b"}, "b": {"a", "c"}}
    st = simulate({"c"}, deps, {}, {})
    assert st == {"c": "down", "b": "down", "a": "down"}
    assert simulate({"x"}, deps, {}, {}) == {"x": "down"}


def test_single_points_skip_redundant_members():
    assert single_points("svc", DEPS, GROUP, TOTAL) == ["app", "cluster", "db"]
    no_group = single_points("svc", DEPS, {}, {})
    assert "n1" in no_group and "n2" in no_group       # yedeklilik bilgisi yoksa her üye tek hata noktası


def test_summary_sentence_is_honest_about_gaps():
    s = summary_sentence(failed=3, down=2, degraded=1, production_down=1, top="Online Satış", top_criticality="1 - most critical",
                         hidden=2, unlinked=1, truncated=True)
    assert "2 hizmet kesilir (1 tanesi üretimde)" in s and "1 hizmet kapasite kaybıyla" in s
    assert "En kritik kesilen hizmet: Online Satış (iş kritikliği 1 - most critical)." in s
    assert "1 CI hiçbir hizmete bağlı değil" in s and "2 etkilenen CI görme yetkiniz dışında" in s and "sınıra ulaştı" in s
    assert summary_sentence(failed=1, down=0, degraded=0, production_down=0, top=None, top_criticality=None,
                            hidden=0, unlinked=0, truncated=False) == "Senaryoda 1 CI düşüyor; hiçbir hizmet etkilenmiyor."


@pytest.mark.parametrize(("patch", "fragment"), [
    ({"groups": [{"class": "cmdb_ci_nope", "min_up": 1}]}, "sözlükte yok"),
    ({"groups": [{"class": "cmdb_ci_cluster", "min_up": 0}]}, "min_up"),
    ({"max_nodes": 5}, "max_nodes"),
    ({"surprise": 1}, "bilinmeyen anahtar"),
])
def test_policy_validation_rejects_bad_documents(patch, fragment):
    assert any(fragment in e for e in validate_redundancy({**DOC, **patch}, hierarchy=MD.hierarchy))



# ------------------------------------------------------------------ gerekçe, güvenilirlik, öneri (Z1.2b)
def test_chain_explains_why_service_is_down_or_degraded():
    out = propagate(["db"], DEPS, GROUP, TOTAL)
    assert chain("svc", out, ["db"]) == ["db", "app", "svc"]
    deg = propagate(["n1"], DEPS, GROUP, TOTAL)
    assert chain("svc", deg, ["n1"]) == ["n1", "cluster", "app", "svc"]
    assert deg.groups["cluster"] == (1, 2, 1)  # 2 üyeden 1'i düşüyor, en az 1 gerekir
    both = propagate(["n1", "n2"], DEPS, GROUP, TOTAL)
    assert both.state["cluster"] == "down" and both.groups["cluster"] == (2, 2, 1)
    assert chain("n1", both, ["n1", "n2"]) == ["n1"]  # senaryodaki CI'ın zinciri kendisidir


def test_chain_terminates_on_cycles_and_keeps_states():
    deps = {"a": {"b"}, "b": {"a", "c"}}
    out = propagate(["c"], deps, {}, {})
    assert out.state == {"c": "down", "b": "down", "a": "down"}
    assert chain("a", out, ["c"]) == ["c", "b", "a"]
    assert simulate(["c"], deps, {}, {}) == out.state


def test_dependency_path_from_service_to_single_point():
    assert dependency_path("svc", "n1", DEPS) == ["svc", "app", "cluster", "n1"]
    assert dependency_path("svc", "web", DEPS) == []  # web hizmetin bağımlılığı değil


def test_confidence_reflects_data_quality():
    good = confidence(failed_infra=3, unlinked=0, stale=0, stale_days=30, services=2, services_no_crit=0,
                      redundancy_known=True, services_down=1, truncated=False)
    assert good.level == "high" and good.to_json()["text"].startswith("Güvenilirlik yüksek")
    mostly_unknown = confidence(failed_infra=33, unlinked=24, stale=0, stale_days=30, services=2, services_no_crit=0,
                                redundancy_known=True, services_down=2, truncated=False)
    assert mostly_unknown.level == "low"
    assert "33 CI'dan 24 tanesi hiçbir hizmete bağlı değil" in mostly_unknown.reasons[0]
    mixed = confidence(failed_infra=10, unlinked=2, stale=3, stale_days=30, services=4, services_no_crit=1,
                       redundancy_known=False, services_down=1, truncated=False)
    assert mixed.level == "medium" and len(mixed.reasons) == 4
    assert any("30 günden uzun" in r for r in mixed.reasons) and any("küme kaydı yok" in r for r in mixed.reasons)
    assert confidence(failed_infra=1, unlinked=0, stale=0, stale_days=30, services=0, services_no_crit=0,
                      redundancy_known=False, services_down=0, truncated=True).level == "low"


def test_recommendations_follow_findings():
    recs = recommendations(services_down=2, services_degraded=1, support_groups=3, unlinked=5, services_no_crit=1,
                           redundancy_known=False)
    assert recs[0] == "Kesilecek 2 hizmetin sahiplerine ve destek gruplarına önceden haber verin (3 destek grubu)."
    assert len(recs) == 5 and any("5 CI'ın hizmet ilişkilerini" in r for r in recs)
    assert recommendations(services_down=0, services_degraded=0, support_groups=0, unlinked=0, services_no_crit=0,
                           redundancy_known=True) == ["Bu senaryo hiçbir hizmeti etkilemiyor; ek önlem gerekmiyor."]
    assert "en çok 10 adım" in method_text(10)
