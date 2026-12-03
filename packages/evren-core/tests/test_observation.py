"""Kaynak gözlem katmanı (V2, F1-51, F1-52, ADR-0106): politika, tür, düzleştirme ve dışlama, anahtar, gözlemci,
eşlemeyle karşılaştırma, alan sapması, mesaj biçimi; simülatörle uçtan uca (çalıştırıcı → kuru geçit).

Veriler sentetiktir; gerçek kaynak çıktısıyla kabul U10'da.
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from evren_core.connectors.gateway import DryRunGateway
from evren_core.connectors.http import HttpClient
from evren_core.connectors.runtime import ConnectorRunner, load_mappings
from evren_core.connectors.sources.bmc_discovery import BMCDiscoveryClient, BMCDiscoverySimulator
from evren_core.messaging import (
    MessageError,
    decode_observation,
    encode_observation,
    observation_key,
)
from evren_core.metadata import load_metadata
from evren_core.observation import (
    ObservationError,
    ObservationPolicy,
    Observer,
    drift,
    field_coverage,
    flatten,
    load_observation,
    mapping_paths,
    object_key,
    observation_id,
    observation_type,
    validate_observation,
    values_allowed,
)

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
POLICY = ObservationPolicy()


class Rec:
    def __init__(self, key: str, cls: str) -> None:
        self.source_key, self.class_hint = key, cls


def test_policy_defaults_validation_and_extra_exclusions():
    md = load_metadata(REPO / "metadata")
    pol = md.observation_policy
    assert pol.enabled and pol.retention_days == 60 and pol.drift_drop_points == 30
    assert validate_observation({"retention_days": 3}) == ["observation.retention_days: 7–365 gün olmalı"]
    errs = validate_observation({"drift": {"drop_points": 1, "x": 2}, "extra_exclude": [
        {"kind": "field", "value": "a!", "reason": "kısa"}, {"kind": "role", "value": "Yok", "reason": "Neden yazıldı"},
        {"kind": "zone", "value": "x", "reason": "Neden yazıldı"}]}, roles=["Monitoring"])
    assert any("drift" in e for e in errs)
    assert any("alan deseni" in e for e in errs) and any("en az 5" in e for e in errs)
    assert any("bilinmeyen kaynak rolü" in e for e in errs) and any("field, type ya da role" in e for e in errs)
    with pytest.raises(ObservationError):
        load_observation({"enabled": "evet"})
    pol = load_observation({"extra_exclude": [
        {"kind": "field", "value": "Serial-Key", "reason": "Lisans anahtarı"},
        {"kind": "type", "value": "Process", "reason": "Süreç listesi gereksiz"},
        {"kind": "role", "value": "Monitoring", "reason": "İzleme verisi gerekmiyor"}]})
    assert pol.extra_fields == ("serialkey",) and pol.extra_types == ("Process",) and pol.role_excluded("Monitoring")
    assert pol.field_excluded("license.serial_key") and pol.type_excluded("Process") and pol.type_excluded("sys_user")
    # Politika temel dışlamayı kaldıramaz: yalnız ekler
    assert "password" in pol.excluded_fields and pol.field_excluded("config.adminPassword")


def test_values_are_never_observed_for_posture_or_directory_roles_or_unknown_sources():
    md = load_metadata(REPO / "metadata")
    reg = md.sources
    assert values_allowed(POLICY, reg, "vCenter") and values_allowed(POLICY, reg, "BMC")
    assert not values_allowed(POLICY, reg, "Defender")      # güvenlik duruşu: kısıtlı veri
    assert not values_allowed(POLICY, reg, "EntraID")       # dizin: kişisel veri
    assert not values_allowed(POLICY, reg, "Bilinmeyen")    # tanımsız kaynak: güvenli varsayılan
    assert not values_allowed(ObservationPolicy(enabled=False), reg, "vCenter")
    assert not values_allowed(load_observation({"extra_exclude": [
        {"kind": "role", "value": "Virtualization", "reason": "Kurum kararı"}]}), reg, "vCenter")


def test_type_flatten_secret_and_personal_data_exclusion():
    raw = {"_type": "VirtualMachine", "_moId": "vm-1", "name": "app-01",
           "config": {"hardware": {"numCPU": 4}, "adminPassword": "Gizli123!", "annotation": "x" * 400},
           "guest": {"net": [{"macAddress": "00:50:56:aa:bb:01", "ipAddress": ["10.0.0.5", "10.0.0.6"]},
                             {"macAddress": "00:50:56:aa:bb:02"}]},
           "owner": {"email": "a.b@kurum.example", "phone": "+90"},
           "auth": {"header": "Bearer abcdefghijklmnop"}, "cert": "-----BEGIN PRIVATE KEY-----\nMII", "tags": [],
           # JWT biçimli uydurma değer çalışma anında kurulur (depoda sır tarayıcısına takılan düz metin olmasın)
           "jwt": ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJzaW5hbWEifQ", "x" * 43])}
    assert observation_type(raw) == "VirtualMachine" and observation_type({"_kind": "Host"}) == "Host"
    assert observation_type({"_table": "cmdb_ci_server"}) == "cmdb_ci_server" and observation_type({"x": 1}) == ""
    fields, paths, excluded = flatten(raw, POLICY)
    assert fields["config.hardware.numCPU"] == 4 and fields["name"] == "app-01"
    assert fields["guest.net[*].macAddress"] == ["00:50:56:aa:bb:01", "00:50:56:aa:bb:02"]
    assert fields["guest.net[*].ipAddress[*]"] == ["10.0.0.5", "10.0.0.6"]
    assert fields["config.annotation"].endswith("…") and len(fields["config.annotation"]) == 257
    for gone in ("config.adminPassword", "owner.email", "owner.phone", "auth.header", "cert", "jwt"):
        assert gone not in fields and gone in excluded
    assert "_type" not in fields and "tags[*]" in paths and "tags[*]" not in fields   # boş liste profilde, değer yok
    assert set(excluded) <= set(paths)


def test_keys_ids_and_observer_profile():
    assert object_key({"_moId": "vm-9"}, ["uuid-1"]) == "uuid-1" and object_key({"_moId": "vm-9"}) == "vm-9"
    k1, k2 = object_key({"a": 1}), object_key({"a": 2})
    assert k1.startswith("icerik:") and k1 != k2
    assert observation_id("vCenter", "VirtualMachine", "x") != observation_id("vCenter", "Host", "x")
    obs = Observer(POLICY, "vCenter", uuid4(), values=True)
    d1 = obs.observe({"_type": "VirtualMachine", "name": "a", "secret": "s"}, [Rec("u1", "cmdb_ci_vmware_instance")], NOW)
    d2 = obs.observe({"_type": "VirtualMachine", "name": "b", "cpu": 2}, [], NOW)
    assert d1["mapped"] and d1["source_keys"] == ["u1"] and d1["classes"] == ["cmdb_ci_vmware_instance"]
    assert not d2["mapped"] and d2["key"].startswith("icerik:") and "secret" not in d1["fields"]
    assert decode_observation(encode_observation(d1)) == d1 and observation_key(d1) == f"vCenter:{d1['id']}".encode()
    prof = obs.profile()
    vm = prof["types"]["VirtualMachine"]
    assert prof["values"] and vm["objects"] == 2 and vm["mapped"] == 1
    assert vm["fields"] == {"cpu": 1, "name": 2, "secret": 1} and vm["excluded"] == ["secret"]
    # Değer yazılmayan rolde gözlem yok, profil var
    quiet = Observer(POLICY, "Defender", uuid4(), values=False)
    assert quiet.observe({"name": "x", "exposureLevel": "High"}, [], NOW) is None
    assert quiet.profile()["types"][""]["fields"] == {"exposureLevel": 1, "name": 1} and not quiet.profile()["values"]
    # Dışlanan tür (kişi) değer yazmaz, profilde sayılır
    ppl = Observer(POLICY, "ServiceNow", uuid4(), values=True)
    assert ppl.observe({"_table": "sys_user", "user_name": "a"}, [], NOW) is None
    assert ppl.profile()["types"]["sys_user"]["objects"] == 1


@pytest.mark.parametrize("bad", [b"", b"{", b'{"id": "x"}', b"x" * 900_001])
def test_observation_messages_are_validated(bad):
    with pytest.raises(MessageError):
        decode_observation(bad)


def test_runner_produces_observations_and_profile_and_coverage_compares_with_mappings():
    """BMC simülatörü: konaklar ve çalışan yazılım eşlenir; dosya sisteminin bir kısmı eşleme koşuluna uymaz.
    Profil her nesneyi sayar, kapsam tablosu eşlemenin okuduğu alanları "alınıyor" gösterir."""
    sim = BMCDiscoverySimulator.from_dir(REPO / "connectors" / "bmc_discovery" / "samples")
    http = HttpClient("https://discovery.test", transport=sim, retries=0,
                      auth_header=HttpClient.bearer("bmc-" + secrets.token_hex(12)))
    mappings = load_mappings(REPO / "connectors" / "bmc_discovery", "BMC")
    gw = DryRunGateway()
    run_id = uuid4()
    observer = Observer(POLICY, "BMC", run_id, values=True)
    report = ConnectorRunner(BMCDiscoveryClient(http, page_size=3), mappings, gw, observer=observer).run(run_id=run_id)
    assert report.completed and report.observed == report.fetched == gw.observations > 0
    prof = gw.profile
    assert prof is not None and set(prof["types"]) >= {"Host", "SoftwareInstance"}
    host = prof["types"]["Host"]
    assert host["objects"] >= host["mapped"] > 0 and host["fields"]["name"] == host["objects"]
    rows = field_coverage(host, mapping_paths(mappings, "Host"))
    by = {r["path"]: r for r in rows}
    assert by["name"]["status"] == "used" and "name" in by["name"]["targets"]
    assert by["serial"]["status"] == "used" and by["key"]["status"] == "used"   # kaynak anahtarı
    assert rows[0]["status"] == "unused" or all(r["status"] != "unused" for r in rows)  # alınmayanlar önce
    # Dosya sistemi eşlemesi Host türüne uygulanmaz (koşul _kind)
    assert "mount" not in mapping_paths(mappings, "Host")


def test_drift_finds_fields_whose_fill_rate_dropped():
    pol = ObservationPolicy(drift_drop_points=30, drift_min_objects=10)
    before = {"types": {"Host": {"objects": 100, "fields": {"serial": 95, "ram": 90, "os": 100}},
                        "Tiny": {"objects": 3, "fields": {"a": 3}}}}
    after = {"types": {"Host": {"objects": 100, "fields": {"serial": 40, "ram": 80, "os": 100}},
                       "Tiny": {"objects": 3, "fields": {}}}}
    found = drift(before, after, pol)
    assert [(d["type"], d["path"]) for d in found] == [("Host", "serial")]
    assert found[0]["before_pct"] == 95.0 and found[0]["after_pct"] == 40.0
    # Alanın bütünüyle kaybolması da sapmadır; yeni tür karşılaştırılmaz
    gone = drift(before, {"types": {"Host": {"objects": 50, "fields": {"os": 50}}, "New": {"objects": 50}}}, pol)
    assert {d["path"] for d in gone} == {"serial", "ram"}
