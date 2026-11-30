"""Görev önceliği (P1.4, ADR-0046): hizmet kritikliği × kural önemi, süre, politika doğrulaması, hizmet zinciri SQL'i."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.metadata import load_metadata
from evren_core.priority import PriorityPolicy, services_sql, validate_priority

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def svc(name: str, crit: str | None, depth: int = 2) -> dict:
    return {"sys_id": name.ljust(32, "0")[:32], "name": name, "class": "cmdb_ci_service_business",
            "criticality": crit, "depth": depth}


def test_policy_is_loaded_and_valid(md):
    p = md.priority_policy
    assert p.enabled and p.criticality_field == "busines_criticality" and p.max_depth == 6
    assert validate_priority(md.priority, hierarchy=md.hierarchy, fields_of=md.fields_of) == []


def test_most_critical_service_and_high_severity_is_priority_one_with_short_due(md):
    d = md.priority_policy.decide("high", [svc("Online Satış", "1 - most critical"), svc("İK", "3 - less critical", 1)],
                                  rule_due_days=30)
    assert (d["priority"], d["impact"], d["urgency"], d["due_days"]) == (1, 1, 1, 3)
    assert d["service"]["name"] == "Online Satış" and d["priority_tr"] == "1 - Kritik"
    assert d["text"] == ("Öncelik 1 - Kritik: Online Satış hizmetini taşıyor (iş kritikliği 1 - most critical, 2 adım); "
                         "kuralın önemi yüksek.")


def test_matrix_combines_impact_and_urgency(md):
    p = md.priority_policy
    assert p.decide("medium", [svc("A", "2 - somewhat critical")], rule_due_days=30)["priority"] == 3
    assert p.decide("low", [svc("A", "1 - most critical")], rule_due_days=30)["priority"] == 3
    assert p.decide("low", [svc("A", "4 - not critical")], rule_due_days=30)["priority"] == 5
    # Kuralın süresi önceliğin süresinden kısaysa kuralınki geçerli
    assert p.decide("low", [svc("A", "4 - not critical")], rule_due_days=14)["due_days"] == 14


def test_unknown_service_or_missing_criticality_says_so(md):
    p = md.priority_policy
    none = p.decide("high", [], rule_due_days=30)
    assert (none["priority"], none["impact"]) == (3, 3) and "hizmet bağı yok" in none["text"] and "service" not in none
    blank = p.decide("high", [svc("Adsız kritiklik", None), svc("Yanlış değer", "çok önemli")], rule_due_days=30)
    assert blank["impact"] == 3 and "iş kritikliği girilmemiş" in blank["text"] and blank["services"] == 2


def test_tie_goes_to_the_nearest_service(md):
    d = md.priority_policy.decide("high", [svc("Uzak", "1 - most critical", 4), svc("Yakın", "1 - most critical", 1)],
                                  rule_due_days=30)
    assert d["service"]["name"] == "Yakın"


def test_disabled_policy_without_file():
    assert PriorityPolicy.from_document(None).enabled is False


@pytest.mark.parametrize(("change", "needle"), [
    ({"matrix": {1: {1: 1, 2: 2}, 2: {1: 2, 2: 3, 3: 4}, 3: {1: 3, 2: 4, 3: 5}}}, "matrix 3 × 3"),
    ({"matrix": {1: {1: 9, 2: 2, 3: 3}, 2: {1: 2, 2: 3, 3: 4}, 3: {1: 3, 2: 4, 3: 5}}}, "matrix 3 × 3"),
    ({"impact": {"1 - most critical": 7}}, "impact"),
    ({"urgency": {"high": 1}}, "urgency"),
    ({"due_days": {1: 3, 2: 7}}, "due_days"),
    ({"max_depth": 50}, "max_depth"),
    ({"service_classes": ["cmdb_ci_linux_server"]}, "kritiklik alanı"),
    ({"service_classes": ["yok_sinif"]}, "bilinmeyen sınıf"),
    ({"surprise": 1}, "bilinmeyen anahtar"),
])
def test_invalid_policy_is_rejected_in_turkish(md, change, needle):
    errs = validate_priority({**md.priority, **change}, hierarchy=md.hierarchy, fields_of=md.fields_of)
    assert any(needle in e for e in errs), errs


def test_policy_names_no_product(md):
    errs = validate_priority({**md.priority, "impact": {**md.priority["impact"], "Zabbix kritik": 1}},
                             hierarchy=md.hierarchy, fields_of=md.fields_of, products=["Zabbix"])
    assert any("kural 8" in e for e in errs)


def test_services_sql_walks_dependency_direction_with_bounded_depth(md):
    sql, params = services_sql(md, md.priority_policy)
    assert "UNION\n" in sql and "UNION ALL" not in sql  # yol listesi yok: tekrarlar atılır, derinlik sınırlı
    assert "class_attributes->>'busines_criticality'" in sql and "%(starts)s" in sql
    assert {"cmdb_ci_service", "cmdb_ci_service_business", "service_offering"} <= set(params["services"])
    kinds = dict(zip(params["types"], params["dirs"], strict=True))
    assert kinds["Runs on::Runs"] == "parent" and "Connects to::Connected by" not in kinds
    assert params["depth"] == 6
