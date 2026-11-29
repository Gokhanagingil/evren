"""Kural merkezi (K1.1, ADR-0047): görünüm, sade dil cümleleri ve etki sayılarının kurallara eşlenmesi."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.identity.rules import RuleSet
from evren_core.metadata import load_metadata
from evren_core.rule_center import FAMILIES, identification_impact, reconciliation_impact, rules_view, staleness_impact

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _group(md, description: str) -> int:
    return next(i for i, r in enumerate(md.reconciliation["rules"]) if r["description"].startswith(description))


def test_view_lists_every_family_with_a_sentence_and_where_it_is_managed(md):
    view = rules_view(md)
    ids = [f["id"] for f in view["families"]]
    assert ids == ["identification", "reconciliation", "refresh", "staleness", "relations", "quality", "change_control"]
    for f in view["families"]:
        assert f["sentence"].endswith(".") and f["title"] and f["source"]
        assert bool(f.get("tab")) != bool(f.get("href")), f["id"]  # ya bu sayfada sekme ya başka sayfaya bağlantı
    # Bugün panelden değiştirilebilen tek aile kalite ve kapsam kurallarıdır (K1.2 öncesi)
    assert [f["id"] for f in FAMILIES if f["editable"]] == ["quality"]
    assert len(view["reconciliation"]) == len(md.reconciliation["rules"])
    assert all(g["sentence"].startswith(("Önce ", "Yalnızca ")) for g in view["reconciliation"])
    gov = view["reconciliation"][_group(md, "Yönetişim")]
    assert gov["sentence"] == "Önce Elle giriş, sonra ITSM / mevcut CMDB."
    assert view["relations"]["rules"] == len(md.relationship_rules["rules"])
    assert view["change_control"]["watched_attributes"] > 0


def test_identification_entries_carry_the_reconciler_label_and_a_plain_sentence(md):
    view = rules_view(md)
    ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
    for rule in view["identification"]:
        engine_rule = next(r for r in ruleset._rules.values() if r.applies_to == rule["applies_to"])
        assert [e["label"] for e in rule["entries"]] == [e.label for e in engine_rule.entries]
        assert all(e["sentence"].endswith("aynıysa aynı CI sayılır.") for e in rule["entries"])
    server = ruleset.for_class("cmdb_ci_linux_server")
    entry = next(e for e in view["identification"] if e["applies_to"] == server.applies_to)["entries"][0]
    assert " ve " in entry["sentence"] or "+" not in entry["sentence"]


def test_identification_impact_maps_links_and_queue_to_the_rule_of_the_ci_class(md):
    ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
    server = ruleset.for_class("cmdb_ci_linux_server")
    label = server.ordered()[0].label
    out = identification_impact(md, [
        ("cmdb_ci_linux_server", "rule", label, 5),
        ("cmdb_ci_win_server", "rule", label, 2),        # aynı kural kalıtılır
        ("cmdb_ci_linux_server", "rule", "yeni CI", 4),
        ("cmdb_ci_linux_server", "manual", "karar:merge", 1),
        ("cmdb_ci_linux_server", "import", "import", 7),
        ("bilinmeyen_sinif", "rule", label, 3),          # sözlükte olmayan sınıf: kurala düşmez, kaybolmaz
    ], [("cmdb_ci_linux_server", 2), ("bilinmeyen_sinif", 1)])
    slot = out["by_rule"][server.applies_to]
    assert slot["entries"] == {label: 7} and slot["matched"] == 7 and slot["new"] == 4 and slot["queued"] == 2
    assert out["totals"] == {"matched": 7, "new": 4, "queued": 3, "manual": 8, "other": 3}
    # Hiç etkisi olmayan kural da listede (sıfırla) görünür
    assert all(set(v) == {"entries", "matched", "new", "queued"} for v in out["by_rule"].values())


def test_reconciliation_impact_answers_where_each_value_came_from(md):
    names, gov, hw = _group(md, "Ad ve ağ kimliği"), _group(md, "Yönetişim"), _group(md, "Donanım kaynakları")
    netgear = next(i for i, r in enumerate(md.reconciliation["rules"]) if r["applies_to"] == "cmdb_ci_netgear")
    out = reconciliation_impact(md, [
        ("cmdb_ci_linux_server", "name", "Discovery", "rule", None, True, False, 3),
        ("cmdb_ci_linux_server", "name", "ITSM", "rule", None, False, False, 1),
        ("cmdb_ci_ip_switch", "name", "Network", "rule", None, False, False, 2),     # ağ cihazı kuralı ata kuralı ezer
        ("cmdb_ci_linux_server", "owned_by", "ITSM", "rule", None, False, True, 4),  # keşif yazmaya çalıştı, engellendi
        ("cmdb_ci_linux_server", "ram", "Discovery", "refresh", "vCenter", True, False, 1),
        ("cmdb_ci_linux_server", "u_ozel", "Discovery", "none", None, False, False, 6),
    ], [("cmdb_ci_linux_server", "support_group", 2)])
    g = out["groups"]
    assert g[names]["values"] == 4 and g[names]["by_role"] == {"Discovery": 3, "ITSM": 1} and g[names]["conflicts"] == 3
    assert list(g[names]["by_role"]) == ["Discovery", "ITSM"]  # çoktan aza
    assert g[netgear]["values"] == 2 and g[netgear]["by_role"] == {"Network": 2}
    assert g[gov]["blocked"] == 4 + 2 and g[gov]["values"] == 4
    assert g[hw]["values"] == 1 and g[hw]["conflicts"] == 1
    refresh = md.reconciliation["data_refresh"]
    virt = next(i for i, r in enumerate(refresh) if r["applies_to"] == "cmdb_ci_computer" and r["role"] == "Virtualization")
    assert out["refresh"][virt] == {"applied": 1, "by_source": {"vCenter": 1}}
    assert out["no_rule"] == {"values": 6, "attributes": [{"class": "cmdb_ci_linux_server", "class_label": "Linux sunucu",
                                                       "attribute": "u_ozel", "label": "u_ozel", "values": 6}]}
    assert out["totals"] == {"values": 17, "conflicts": 4, "blocked": 6, "refresh": 1, "no_rule": 6}


def test_reconciliation_impact_ignores_unknown_sources_and_classes_without_crashing(md):
    out = reconciliation_impact(md, [("yok_sinif", "name", "Discovery", "rule", None, False, False, 2),
                                     ("cmdb_ci_linux_server", "ram", "Discovery", "refresh", "BilinmeyenUrun", False,
                                      False, 1)], [("yok_sinif", "owned_by", 1)])
    assert out["totals"]["values"] == 3 and out["totals"]["refresh"] == 1 and out["totals"]["blocked"] == 1
    assert all(r["applied"] == 0 for r in out["refresh"])
    assert sum(g["values"] for g in out["groups"]) == 1  # yalnızca tanınan sınıfın satırı gruba düşer


def test_staleness_impact_counts_per_rule_and_keeps_rules_without_cases(md):
    out = staleness_impact(md, [("cmdb_ci_hardware", 3, 5, 1, 1, 0), ("cmdb_ci_vm_instance", 0, 1, 0, 0, 2)])
    assert out["by_rule"]["cmdb_ci_hardware"] == {"opened": 3, "open_now": 5, "retired": 1, "dismissed": 1,
                                                  "recovered": 0}
    assert out["totals"] == {"opened": 3, "open_now": 6, "retired": 1, "dismissed": 1, "recovered": 2}
    assert set(out["by_rule"]) >= {s["applies_to"] for s in md.reconciliation["staleness"]}
