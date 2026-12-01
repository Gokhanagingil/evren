""""Ya şöyle olursa?" (Z1.2, ADR-0066): yayılım, yedekli grup (çoğunluk), kapasite kaybı, döngü, tek hata noktası,
cümle ve politika doğrulaması."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evren_core.metadata import load_metadata
from evren_core.scenario import RedundancyPolicy, simulate, single_points, summary_sentence, validate_redundancy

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
