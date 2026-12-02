"""Bağımlı tanımlama kuralının panelden değişmesi (C1.8, F1-38, ADR-0089): değişiklik seti, prova ve iz.

Bağımlı kuralda yalnız girdiler değişir; üst bağlam ve kapsam sabittir, öznitelik sınıfın alanı olmalıdır, kural
kaldırılamaz. Prova var olan bağımlı CI'ların yeni yerel anahtarını kurar; aynı ana CI içinde ayırt edilemeyenleri ve
alanı eksik olanları sayar. Uzlaştırıcı izi değişen kuralın sınıflarında anahtarları yeniden yazar.
"""
from __future__ import annotations

import pytest

from evren_core import rule_center
from evren_core.changeset import Change, ChangeError, apply_changes, describe, inverse_changes

NIC = "cmdb_ci_network_adapter"


def _set(table, entries, **extra):
    return Change("set_identification_rule", table, None, {"entries": entries, **extra})


def _rule(md, table):
    return next(r for r in md.identification if r["applies_to"] == table)


def test_dependent_entries_change_and_the_parent_context_stays(metadata):
    before = _rule(metadata, NIC)
    new = apply_changes(metadata, [_set(NIC, [{"priority": 100, "attributes": ["mac_address"]},
                                              {"priority": 200, "attributes": ["name"]}])])
    after = _rule(new, NIC)
    assert [e["attributes"] for e in after["entries"]] == [["mac_address"], ["name"]]
    assert after["independent"] is False and after["parent_reference"] == before["parent_reference"] == "cmdb_ci"
    assert after["entries"][1].get("evren_extension") is True  # panelden eklenen girdi Evren uzantısı
    assert after["entries"][0].get("evren_extension") is None  # var olan girdinin kökeni korunur
    k8s = apply_changes(metadata, [_set("cmdb_ci_kubernetes_component",
                                        [{"priority": 100, "attributes": ["namespace", "name", "correlation_id"]}])])
    comp = _rule(k8s, "cmdb_ci_kubernetes_component")
    assert comp["class_scoped"] is True and comp["parent_relation"]["parent_class"] == "cmdb_ci_kubernetes_cluster"
    assert describe(_set(NIC, [{"priority": 100, "attributes": ["name"]}])).endswith("100: name")


def test_dependent_rule_cannot_be_removed_or_use_a_field_the_class_lacks(metadata):
    with pytest.raises(ChangeError, match="bağımlı kural kaldırılamaz"):
        apply_changes(metadata, [Change("set_identification_rule", NIC, None, {"remove": True})])
    # namespace bağlam anahtarıdır ama ağ adaptörünün alanı değil: yerel anahtar kurulamaz
    with pytest.raises(ChangeError, match="tanımlı olmayan alan: namespace"):
        apply_changes(metadata, [_set(NIC, [{"priority": 100, "attributes": ["namespace"]}])])
    with pytest.raises(ChangeError, match="desteklenmeyen öznitelik"):
        apply_changes(metadata, [_set(NIC, [{"priority": 100, "attributes": ["speed"]}])])
    with pytest.raises(ChangeError, match="kimlik anahtarı"):
        apply_changes(metadata, [_set(NIC, [{"priority": 100, "attributes": ["serial_number_type"]}])])


def test_inverse_restores_the_dependent_entries(metadata):
    change = _set(NIC, [{"priority": 100, "attributes": ["name"]}])
    (back,) = inverse_changes(metadata, [change])
    assert back.payload == {"entries": [{"priority": 100, "attributes": ["mac_address"]}]}
    restored = apply_changes(apply_changes(metadata, [change]), [back])

    def plain(md):  # köken etiketi (ServiceNow IRE / Evren uzantısı) geri almada korunmaz; bilinen sınır (DURUM)
        return [(e["priority"], e["attributes"]) for e in _rule(md, NIC)["entries"]]

    assert plain(restored) == plain(metadata)
    assert _rule(restored, NIC)["parent_reference"] == "cmdb_ci"


def test_rules_view_offers_only_class_fields_and_shows_the_context(metadata):
    view = {r["applies_to"]: r for r in rule_center.rules_view(metadata)["identification"]}
    nic, fs = view[NIC], view["cmdb_ci_file_system"]
    assert {"mac_address", "name"} <= {a["name"] for a in nic["attribute_options"]}
    assert "namespace" not in {a["name"] for a in nic["attribute_options"]}
    assert "mount_point" in {a["name"] for a in fs["attribute_options"]}
    assert nic["context"]["kind"] == "reference" and "Bağlı olduğu CI" in nic["context"]["text"]
    k8s = view["cmdb_ci_kubernetes_component"]["context"]
    assert k8s["kind"] == "relation" and k8s["class_scoped"] is True and "kendi sınıfında" in k8s["scope_text"]
    assert view["cmdb_ci_hardware"]["context"] is None  # bağımsız kural


def test_fingerprint_changes_only_for_the_edited_dependent_rule_and_reaches_subclasses(metadata):
    old = rule_center.reconcile_fingerprints(metadata)
    assert f"ident:{NIC}" in old and "ident:cmdb_ci_hardware" not in old  # bağımsız kuralın yerel anahtarı yok
    new_md = apply_changes(metadata, [_set("cmdb_ci_appl", [{"priority": 100, "attributes": ["name"]},
                                                            {"priority": 200, "attributes": ["correlation_id"]}])])
    new = rule_center.reconcile_fingerprints(new_md)
    changed = {k for k in new if old.get(k) != new[k]}
    assert changed == {"ident:cmdb_ci_appl"}  # uzlaştırma izi değişmez: yeniden uzlaştırma işi açılmaz
    scope = rule_center.rekey_scope(new_md, old, new)
    assert "cmdb_ci_appl" in scope and "cmdb_ci_app_server_tomcat" in scope and "cmdb_ci_db_mssql_instance" in scope
    assert NIC not in scope and "cmdb_ci_database" not in scope  # veritabanının kendi bağımlı kuralı var
    assert rule_center.rekey_scope(new_md, {}, new) == []  # ilk çalıştırma: yalnız temel çizgi
    assert rule_center.rollout_scope(old, new) == ([], [])


def test_dependent_dry_run_counts_rekeyed_missing_and_indistinguishable(metadata):
    new_md = apply_changes(metadata, [_set(NIC, [{"priority": 100, "attributes": ["name"]}])])
    cases = [
        ("a1", "eth0", NIC, "sw1", [{"mac_address": "00:50:56:00:00:01", "name": "eth0"}]),
        ("a2", "mgmt", NIC, "sw1", [{"mac_address": "00:50:56:00:00:02", "name": "mgmt"}]),
        ("a3", "mgmt", NIC, "sw1", [{"mac_address": "00:50:56:00:00:03", "name": "MGMT "}]),  # aynı ad: ayırt edilemez
        ("a4", "mgmt", NIC, "sw2", [{"mac_address": "00:50:56:00:00:04", "name": "mgmt"}]),  # başka ana CI: sorun yok
        ("a5", "", NIC, "sw1", [{"mac_address": "00:50:56:00:00:05"}]),  # adı yok: yeni kuralla bulunamaz
    ]
    out = rule_center.dependent_dry_run(metadata, new_md, cases)
    assert (out["cis"], out["rekeyed"], out["missing"]) == (5, 4, 1)
    assert out["collisions"] == 1 and out["collided_cis"] == 2 and out["unchanged"] == 0
    risks = {s["risk"] for s in out["samples"]}
    assert risks == {"missing", "collision"}
    clash = next(s for s in out["samples"] if s["risk"] == "collision")
    assert clash["signature"] == "name" and clash["others"] == ["mgmt"] and "value" not in clash
    assert out["high"] is False
    notes = rule_center.dry_run_notes({"dependent": out}, {})
    assert any("4 CI'ın yerel anahtarı" in n and "1 CI'ın kaynak kayıtlarında" in n and "2 CI aynı ana CI" in n
               for n in notes)
    assert any("eski anahtarlar silinmez" in n for n in notes)
    same = rule_center.dependent_dry_run(metadata, metadata, cases[:2])
    assert same["unchanged"] == 2 and same["collisions"] == 0
