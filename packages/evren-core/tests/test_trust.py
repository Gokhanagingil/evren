"""Öznitelik güveni (A1.7, ADR-0063): düzey ve gerekçe; olumsuz senaryolar (çelişen kaynaklar, eski veri, kısmi
kaynak çalışması, yetkisiz kaynağın çelişki saymaması, istisnalı kaynak), normalleştirilmiş karşılaştırma, uzlaştırıcının
karar türü ve politika doğrulaması."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core.metadata import load_metadata
from evren_core.reconcile import SourceValues
from evren_core.trust import (
    LEVEL_TR,
    Observation,
    TrustPolicy,
    assess,
    basis_of,
    comparable,
    meets,
    summarize,
    validate_trust,
)

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
POL = TrustPolicy()
REFRESH = {"Discovery": 7, "Virtualization": 3}


def fresh_days(role):
    return REFRESH.get(role)


def obs(ds, role, value, days=0, **kw):
    return Observation(ds, role, value, NOW - timedelta(days=days), **kw)


def win(src="BMC", role="Discovery", basis="rule", **kw):
    return {"source": src, "role": role, "basis": basis, "reason": "Uzlaştırma kuralı: …",
            "observed_at": (NOW - timedelta(days=1)).isoformat(), **kw}


def run(attribute, value, winner, observations, attested=False, policy=POL):
    return assess(attribute, value, winner, observations, now=NOW, policy=policy, fresh_days=fresh_days,
                  attested=attested)


def test_corroborated_value_is_verified_and_name_formats_are_normalized():
    a = run("name", "ank-dc-02", win(), [obs("BMC", "Discovery", "ank-dc-02"),
                                         obs("Zabbix", "Monitoring", "ANK_DC_02", 1),
                                         obs("vCenter", "Virtualization", "ank-dc-02.corp.local", 1)])
    assert a.level == "verified" and a.agreed == ["Zabbix", "vCenter"] and a.label == LEVEL_TR["verified"]
    assert "Zabbix, vCenter de bildiriyor" in a.reasons[0]


def test_single_source_is_not_verified():
    a = run("cpu_type", "Xeon", win(), [obs("BMC", "Discovery", "Xeon")])
    assert a.level == "single" and "Yalnız BMC" in a.reasons[0] and not meets(a.level, "verified")
    assert meets(a.level, "single")


def test_authorized_fresh_source_with_different_value_is_a_conflict():
    a = run("ram", 16384, win("vCenter", "Virtualization"),
            [obs("vCenter", "Virtualization", 16384), obs("BMC", "Discovery", "32768", 1)])
    assert a.level == "conflict" and a.conflicts == ["BMC"] and "kazanan vCenter" in a.reasons[0]
    assert not meets("conflict", "single")


def test_unauthorized_or_stale_disagreement_is_not_a_conflict():
    unauthorized = run("support_group", "g1", win("ServiceNow", "ITSM"),
                       [obs("ServiceNow", "ITSM", "g1"), obs("Zabbix", "Monitoring", "g2", authorized=False)])
    assert unauthorized.level == "single" and not unauthorized.conflicts
    stale = run("ram", 16384, win("vCenter", "Virtualization"),
                [obs("vCenter", "Virtualization", 16384), obs("BMC", "Discovery", 32768, days=20)])
    assert stale.level == "single" and not stale.conflicts


def test_stale_winner_is_weak_even_when_another_source_agrees():
    a = run("ip_address", "10.0.0.1", win(), [obs("BMC", "Discovery", "10.0.0.1", days=12),
                                              obs("Zabbix", "Monitoring", "10.0.0.1")])
    assert a.level == "weak" and "12 gün önce" in a.reasons[0] and "sınır 7 gün" in a.reasons[0]


def test_no_rule_and_refresh_fallback_are_weak_and_reason_text_is_understood_for_old_rows():
    latest = run("comments", "x", win("ServiceNow", "ITSM", basis="latest"), [obs("ServiceNow", "ITSM", "x")])
    assert latest.level == "weak" and "kuralı yok" in latest.reasons[0]
    old = {"source": "BMC", "role": "Discovery", "reason": "Veri tazeleme kuralı: vCenter verisi 5 gün eski; BMC"}
    assert basis_of(old) == "refresh" and basis_of({"reason": "Kural yok: en güncel gözlem"}) == "latest"
    assert basis_of({"reason": "Uzlaştırma kuralı: BMC (Discovery) önceliği 100"}) == "rule"
    assert run("ram", 1, old, [obs("BMC", "Discovery", 1)]).level == "weak"


def test_partial_source_run_cannot_verify_and_does_not_corroborate():
    winner_unhealthy = run("name", "srv-1", win(), [obs("BMC", "Discovery", "srv-1", healthy=False),
                                                    obs("Zabbix", "Monitoring", "srv-1")])
    assert winner_unhealthy.level == "single" and any("yeniden doğrulanamadı" in r for r in winner_unhealthy.reasons)
    other_unhealthy = run("name", "srv-1", win(), [obs("BMC", "Discovery", "srv-1"),
                                                   obs("Zabbix", "Monitoring", "srv-1", healthy=False)])
    assert other_unhealthy.level == "single" and not other_unhealthy.agreed


def test_missing_record_is_weak_and_excepted_source_is_ignored():
    missing = run("name", "srv-1", win(), [obs("BMC", "Discovery", "srv-1", status="missing")])
    assert missing.level == "weak" and "görülmedi" in missing.reasons[0]
    excepted = run("ram", 16, win("vCenter", "Virtualization", excepted=["BMC"]),
                   [obs("vCenter", "Virtualization", 16), obs("BMC", "Discovery", 32)])
    assert excepted.level == "single" and not excepted.conflicts


def test_manual_value_ages_but_attestation_renews_governance_fields():
    manual = win("Manual", "Manual")
    old = run("support_group", "g1", manual, [obs("Manual", "Manual", "g1", days=400)])
    assert old.level == "weak" and "Elle girilen değer 400 gündür" in old.reasons[0]
    attested = run("support_group", "g1", manual, [obs("Manual", "Manual", "g1", days=400)], attested=True)
    assert attested.level == "verified" and "sahibi kaydı onayladı" in attested.reasons[-1]
    # onay yalnız yönetişim alanlarını doğrular
    assert run("cpu_type", "x", win(), [obs("BMC", "Discovery", "x")], attested=True).level == "single"


def test_unknown_without_provenance_and_summary():
    a = run("name", "x", None, [])
    assert a.level == "unknown" and not meets("unknown", "single")
    assert summarize(["verified", "single", "single", "weak"]) == {"verified": 1, "single": 2, "weak": 1,
                                                                    "conflict": 0, "unknown": 0}
    assert a.to_json()["label"] == "Bilinmiyor"


@pytest.mark.parametrize(("attribute", "a", "b", "same"), [
    ("os", "Microsoft Windows Server 2022 (64-bit)", "WindowsServer2022", True),
    ("os", "Red Hat Enterprise Linux 8 (64-bit)", "RHEL 8.6", True),
    ("os", "Windows Server 2019", "Windows Server 2022", False),
    ("ram", "65536", 65536, True),
    ("ip_address", "10.0.0.1", " 10.0.0.1 ", True),
    ("mac_address", "00-50-56-9A-11-11", "00:50:56:9a:11:11", True),
    ("fqdn", "ANK-DC-02.corp.local.", "ank-dc-02.corp.local", True),
    ("location", "İstanbul  DC-1", "istanbul dc 1", False),
    ("short_description", "Ödeme  sunucusu", "ödeme sunucusu", True),
])
def test_comparable(attribute, a, b, same):
    assert (comparable(attribute, a) == comparable(attribute, b)) is same


def test_reconciler_records_decision_basis():
    md = load_metadata(REPO / "metadata")
    from evren_core.reconcile import Reconciler

    rec = Reconciler.from_metadata(md.hierarchy, md.reconciliation, md.sources)
    now = NOW
    inputs = [SourceValues("BMC", {"ram": 1, "kernel_release": "a"}, now - timedelta(days=10)),
              SourceValues("vCenter", {"ram": 2}, now - timedelta(days=1)),
              SourceValues("ServiceNow", {"location": "L"}, now)]
    d = rec.reconcile_report("cmdb_ci_linux_server", inputs, now).decisions
    assert d["location"].basis == "rule" and d["kernel_release"].basis == "latest"
    stale = rec.reconcile_report("cmdb_ci_linux_server",
                                 [SourceValues("vCenter", {"ram": 2}, now - timedelta(days=5)),
                                  SourceValues("BMC", {"ram": 1}, now)], now).decisions
    assert stale["ram"].basis == "refresh" and stale["ram"].data_source == "BMC"


def test_policy_validation():
    fields = {"owned_by", "support_group"}
    assert validate_trust(None, fields=fields) == []
    good = {"version": 1, "default_fresh_days": 30, "manual_fresh_days": 365, "corroboration": 1,
            "attested_fields": ["owned_by"]}
    assert validate_trust(good, fields=fields) == []
    for change, word in (({"version": 2}, "version"), ({"default_fresh_days": 0}, "default_fresh_days"),
                         ({"manual_fresh_days": True}, "manual_fresh_days"), ({"corroboration": 9}, "corroboration"),
                         ({"attested_fields": ["yok"]}, "sözlükte olmayan"), ({"x": 1}, "bilinmeyen")):
        assert any(word in e for e in validate_trust({**good, **change}, fields=fields)), change
    assert TrustPolicy.from_document(good).attested_fields == ("owned_by",)
    md = load_metadata(REPO / "metadata")
    assert md.trust_policy.corroboration == 1 and "support_group" in md.trust_policy.attested_fields
