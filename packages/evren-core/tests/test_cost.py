"""Maliyet (Z1.4b, F3-07, ADR-0069): politika doğrulaması, eşit paylı dağıtım, para birimi, kapsama, panel düzenlemesi."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.cost import allocate, load_cost, validate_cost
from evren_core.metadata import load_metadata
from evren_core.policy_edit import section_items, section_text

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_seed_policy_is_valid(md):
    assert validate_cost(md.cost, hierarchy=md.hierarchy) == []
    pol = md.cost_policy
    assert (pol.currency, pol.period, pol.period_tr) == ("TRY", "monthly", "Aylık")
    assert "cmdb_ci_server" in pol.expected and "cmdb_ci_netgear" not in pol.expected
    exp = pol.expected_classes(md.hierarchy)
    assert {"cmdb_ci_linux_server", "cmdb_ci_vmware_instance", "cmdb_ci_db_mssql_instance"} <= exp
    assert "cmdb_ci_ip_switch" not in exp


@pytest.mark.parametrize(("doc", "fragment"), [
    ({"currency": "tl"}, "ISO 4217"),
    ({"period": "weekly"}, "period"),
    ({"expected": {"cmdb_ci_ip_switch": True}}, "seçilebilen sınıflardan değil"),
    ({"expected": {"cmdb_ci_server": "evet"}}, "evet/hayır"),
    ({"expected": {"cmdb_ci_server": False}}, "en az bir sınıf"),
    ({"rate": 1}, "bilinmeyen anahtar"),
])
def test_validator_rejects_bad_policy(md, doc, fragment):
    errs = validate_cost(doc, hierarchy=md.hierarchy)
    assert any(fragment in e for e in errs), errs


def test_equal_share_currency_and_coverage():
    pol = load_cost({"currency": "TRY", "expected": {"cmdb_ci_server": True}})
    exp = {"cmdb_ci_server"}
    services = ["s1", "s2", "s3"]
    chain = [("s1", "host"), ("s2", "host"), ("s1", "vm1"), ("s2", "vm2"), ("s3", "vm3"), ("s1", "usd"),
             ("s3", "nocost")]
    cis = {
        "host": ("cmdb_ci_server", 900, "TRY"),     # iki hizmete ortak: 450 + 450
        "vm1": ("cmdb_ci_server", 100, None),       # para birimi boş: kurumun para birimi sayılır
        "vm2": ("cmdb_ci_server", 50, "try"),
        "vm3": ("cmdb_ci_server", None, None),      # maliyeti yok: kapsama düşer
        "usd": ("cmdb_ci_server", 70, "USD"),       # başka para birimi: toplama girmez, sayılır
        "nocost": ("cmdb_ci_ip_switch", None, None),  # beklenmeyen sınıf: kapsamaya girmez
        "lone": ("cmdb_ci_server", 30, "TRY"),      # hiçbir zincirde değil: dağıtılmayan
        "s3": ("cmdb_ci_service_auto", 200, "TRY"),  # hizmetin kendi maliyeti kendisinde
    }
    a = allocate(pol, services, chain, cis, exp)
    s1, s2, s3 = (a.services[s] for s in services)
    assert (s1.own, s1.shared, s1.total) == (0, 550, 550)
    assert s2.total == 500 and s3.own == 200 and s3.shared == 0 and s3.total == 200
    assert s1.items[0] == ("host", 450)
    assert a.total == 900 + 100 + 50 + 30 + 200 and a.allocated == 1250 and a.unallocated == 30
    assert a.unallocated_cis == 1 and a.other_currency == {"USD": 1} and a.costed_cis == 5
    assert (s1.expected, s1.costed) == (3, 2)     # host, vm1 maliyetli; usd sayılmaz
    assert s3.coverage == 0.0 and s2.coverage == 1.0
    assert (a.expected, a.expected_costed) == (5, 3)
    assert a.total == pytest.approx(a.allocated + a.unallocated)


def test_service_in_chain_keeps_own_cost_and_empty_input():
    pol = load_cost(None)
    a = allocate(pol, ["biz", "app"], [("biz", "app")], {"app": ("cmdb_ci_service_auto", 40, None)}, set())
    assert a.services["app"].own == 40 and a.services["biz"].total == 0  # hizmet zincirde paylaştırılmaz
    empty = allocate(pol, [], [], {}, set())
    assert empty.total == 0 and empty.coverage is None and empty.services == {}


def test_panel_edit_changes_currency_and_summaries(md):
    out = apply_changes(md, [Change("set_policy", "cost", "currency", {"value": "EUR"})])
    assert out.cost_policy.currency == "EUR"
    assert section_text("cost", "period", "yearly") == "Yıllık maliyet"
    items = section_items("cost", "expected", md.cost["expected"])
    assert items[0] == {"key": "cmdb_ci_server", "label": "Sunucu", "text": "Beklenir"}
    assert any(i["label"] == "Ağ cihazı" and i["text"] == "Beklenmez" for i in items)
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_policy", "cost", "expected", {"value": {"cmdb_ci_server": False}})])
    assert any("en az bir sınıf" in e for e in exc.value.errors)
