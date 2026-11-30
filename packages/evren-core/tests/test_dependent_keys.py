"""Bağımlı CI kimliği (F1-07, ADR-0029): yerel anahtar, kural ayrıştırma ve eşleme dosyasındaki ana kayıt."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from evren_core.connectors.mapping import FieldMapping, MappingError
from evren_core.identity import RuleSet, dependent_keys

NOW = datetime(2026, 11, 26, tzinfo=UTC)


@pytest.fixture(scope="module")
def rules(metadata):
    return RuleSet.from_metadata(metadata.identification, metadata.hierarchy)


def test_rules_keep_their_dependency(rules):
    nic = rules.for_class("cmdb_ci_network_adapter")
    assert not nic.independent and nic.parent_reference == "cmdb_ci" and nic.parent_relation is None
    appl = rules.for_class("cmdb_ci_db_mssql_instance")  # uygulamadan kalıtılır
    assert appl.parent_relation == ("Runs on::Runs", "cmdb_ci_hardware") and appl.parent_reference is None
    assert rules.for_class("cmdb_ci_linux_server").independent


def test_keys_are_normalised_and_skip_missing_attributes(rules):
    nic = rules.for_class("cmdb_ci_network_adapter")
    assert dependent_keys(nic, {"mac_address": "00-50-56-AB-CD-EF"}) == [("mac_address", "00:50:56:ab:cd:ef")]
    assert dependent_keys(nic, {"mac_address": "02:00:00:00:00:01"}) == [("mac_address", "02:00:00:00:00:01")]
    assert dependent_keys(nic, {"name": "eth0"}) == []
    appl = rules.for_class("cmdb_ci_appl")
    assert dependent_keys(appl, {"name": " Nginx "}) == [("name", "nginx")]
    assert dependent_keys(appl, {"name": "İçerik Yönetimi"}) == [("name", "icerik yonetimi")]


def test_mapping_parent_is_carried_and_required():
    m = FieldMapping.from_dict({"data_source": "NNMi", "source_key": "_key", "class": "cmdb_ci_network_adapter",
                                "parent": {"source_key": {"from": "_node"}},
                                "attributes": {"mac_address": {"from": "mac"}}})
    rec = m.apply({"_key": "n1/if/1", "_node": "n1", "mac": "AA:BB:CC:00:00:01"}, run_id=uuid.uuid4(), observed_at=NOW)
    assert rec.parent is not None and (rec.parent.source_key, rec.parent.data_source) == ("n1", None)
    with pytest.raises(MappingError, match="ana kayıt"):
        m.apply({"_key": "n1/if/2", "mac": "AA:BB:CC:00:00:02"}, run_id=uuid.uuid4(), observed_at=NOW)


# --- F1-23 (ADR-0050): sınıf başına anahtar, Kubernetes kuralları, eşlemede ad birleştirme -------------------------
def test_kubernetes_rules_are_class_scoped(rules):
    comp = rules.for_class("cmdb_ci_kubernetes_deployment")
    assert comp.applies_to == "cmdb_ci_kubernetes_component" and comp.class_scoped
    assert comp.parent_relation == ("Contains::Contained by", "cmdb_ci_kubernetes_cluster")
    # Kapsam kaydın sınıfıdır: aynı ad alanında aynı adlı Deployment ve Service iki ayrı anahtar kümesinde aranır
    assert comp.scope("cmdb_ci_kubernetes_deployment", "cmdb_ci_kubernetes_component") == "cmdb_ci_kubernetes_deployment"
    assert comp.scope("cmdb_ci_kubernetes_service", "cmdb_ci_kubernetes_component") == "cmdb_ci_kubernetes_service"
    assert dependent_keys(comp, {"namespace": "Odeme", "name": "web"}) == [("namespace+name", "odeme\x1fweb")]
    assert dependent_keys(comp, {"name": "web"}) == []  # ad alanı yoksa anahtar yok (yetersiz kimlik)
    ns = rules.for_class("cmdb_ci_kubernetes_namespace")
    node = rules.for_class("cmdb_ci_kubernetes_node")
    assert ns.applies_to == "cmdb_ci_kubernetes_namespace" and node.applies_to == "cmdb_ci_kubernetes_node"
    assert dependent_keys(ns, {"name": "odeme"}) == [("name", "odeme")] and ns.class_scoped and node.class_scoped
    # Varsayılan kapsam kimlik ailesidir: uygulama ↔ Tomcat aynı yerel anahtarla aynı CI
    appl = rules.for_class("cmdb_ci_app_server_tomcat")
    assert not appl.class_scoped and appl.scope("cmdb_ci_app_server_tomcat", "cmdb_ci_appl") == "cmdb_ci_appl"


def test_class_scoped_is_only_valid_on_dependent_rules(metadata):
    import copy

    from evren_core.metadata import validate

    md = copy.deepcopy(metadata)
    rule = next(r for r in md.identification if r["applies_to"] == "cmdb_ci_kubernetes_cluster")
    rule["class_scoped"] = True
    assert any("class_scoped yalnızca bağımlı" in e for e in validate(md).errors)


def test_mapping_join_builds_a_versionless_name():
    m = FieldMapping.from_dict({"data_source": "BMC", "source_key": "key", "class": "cmdb_ci_appl",
                                "parent": {"source_key": {"from": "host_key[0]"}},
                                "attributes": {"name": {"join": ["type", "instance"], "transform": "strip"},
                                               "short": {"join": ["kind", "type"], "sep": " / ", "fallback": "key"}}})
    rid = uuid.uuid4()
    rec = m.apply({"key": "si1", "type": "Oracle Database Server ", "instance": "ORCLPRD", "host_key": ["h1"]},
                  run_id=rid, observed_at=NOW)
    assert rec.attributes["name"] == "Oracle Database Server ORCLPRD" and rec.parent.source_key == "h1"
    assert rec.attributes["short"] == "Oracle Database Server"
    rec = m.apply({"key": "si2", "type": "Apache Tomcat", "instance": None, "host_key": ["h1"]}, run_id=rid,
                  observed_at=NOW)
    assert rec.attributes["name"] == "Apache Tomcat"
    rec = m.apply({"key": "si3", "host_key": ["h1"]}, run_id=rid, observed_at=NOW)
    assert "name" not in rec.attributes and rec.attributes["short"] == "si3"  # join boşsa yedek yol
    for bad in ({"join": "type"}, {"join": ["type"], "from": "x"}, {"join": [""]}, {"join": ["type"], "const": "x"}):
        with pytest.raises(MappingError, match="join"):
            FieldMapping.from_dict({"data_source": "BMC", "source_key": "key", "class": "cmdb_ci_appl",
                                    "attributes": {"name": bad}})
