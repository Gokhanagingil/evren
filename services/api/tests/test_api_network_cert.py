"""Ağ ve sertifika (C1.5, F1-36, ADR-0086): CI ayrıntısında VLAN üyeliği ve IP'yi içeren en dar ağ, sertifika
geçerliliği ve kullandığı sertifikalar; kural meta verisinde kullanım amaçları ve şablonlar; kural önizlemesi.
Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

from .conftest import CSRF, make_client
from .test_api_quality import ADMIN


def _ci(o: psycopg.Connection, cls: str, name: str, *, used_for: str | None = None, ip: str | None = None,
        attrs: dict | None = None) -> str:
    sid = uuid.uuid4().hex
    o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, used_for, ip_address, class_attributes)
                 VALUES (%s, %s, %s, %s, %s, %s)""", (sid, cls, name, used_for, ip, Jsonb(attrs or {})))
    return sid


def _rel(o: psycopg.Connection, parent: str, child: str, rel_type: str) -> None:
    o.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                 SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = %s""", (parent, child, rel_type))


def _world() -> dict[str, str]:
    tag = uuid.uuid4().hex[:6]
    n = int(tag[:2], 16)
    with psycopg.connect(autocommit=True) as o:
        ids = {"vlan": _ci(o, "cmdb_ci_vlan", f"{tag}-VLAN10-TEST", used_for="Test",
                           attrs={"vlan_id": "10", "subnet": f"10.{n}.10.0/24"}),
               "blok": _ci(o, "cmdb_ci_ip_network", f"{tag}-blok", used_for="Production", attrs={"subnet": f"10.{n}.0.0/16"}),
               "srv": _ci(o, "cmdb_ci_linux_server", f"{tag}-app01", used_for="Production", ip=f"10.{n}.10.15"),
               "srv2": _ci(o, "cmdb_ci_linux_server", f"{tag}-app02", used_for="Production", ip=f"10.{n}.99.1"),
               "cert": _ci(o, "cmdb_ci_certificate", f"{tag}-portal", attrs={
                   "subject_common_name": f"{tag}.kurum.test", "issuer_common_name": "Kurum İç CA",
                   "valid_to": "2020-01-01T00:00:00+00:00", "fingerprint": uuid.uuid4().hex}),
               "cert2": _ci(o, "cmdb_ci_certificate", f"{tag}-api", attrs={
                   "subject_common_name": f"api.{tag}.kurum.test", "valid_to": "2099-01-01T00:00:00+00:00"})}
        _rel(o, ids["vlan"], ids["srv2"], "Members::Member of")
        _rel(o, ids["srv"], ids["cert"], "Uses::Used by")
        _rel(o, ids["cert2"], ids["srv"], "Uses::Used by")  # ters yön: yine kullanılan sertifika sayılır
    return ids


def test_ci_detail_shows_network_and_certificates(client):
    ids = _world()
    d = client.get(f"/api/v1/ci/{ids['srv']}").json()
    nets = d["networks"]
    assert [x["sys_id"] for x in nets] == [ids["vlan"]]  # en dar ağ: /16 blok değil, test VLAN'ı
    assert nets[0]["how"] == "subnet" and nets[0]["vlan_id"] == "10" and nets[0]["used_for_label"] == "Test"
    certs = d["certificates"]["used"]
    assert [c["sys_id"] for c in certs] == [ids["cert"], ids["cert2"]]  # önce süresi dolan
    assert certs[0]["state"] == "expired" and certs[1]["state"] == "valid"
    # IP'si VLAN alt ağında olmayan ama VLAN üyesi olan sunucu: üyelik önce, sonra IP'nin ağı (/16 blok)
    d2 = client.get(f"/api/v1/ci/{ids['srv2']}").json()
    assert [(x["sys_id"], x["how"]) for x in d2["networks"]] == [(ids["vlan"], "relation"), (ids["blok"], "subnet")]
    assert d2["certificates"] is None
    c = client.get(f"/api/v1/ci/{ids['cert']}").json()
    assert c["certificates"]["self"]["state"] == "expired" and c["certificates"]["self"]["users"] == 1
    assert c["certificates"]["self"]["issuer"] == "Kurum İç CA" and c["networks"] == []
    assert client.get(f"/api/v1/ci/{ids['vlan']}").json()["networks"] == []  # ağın kendisinde ağ satırı yok


def test_rule_meta_and_preview_for_network_and_certificate_rules():
    ids = _world()
    with psycopg.connect(autocommit=True) as o:
        name = o.execute("SELECT name FROM cmdb.cmdb_ci WHERE sys_id = %s", (ids["srv"],)).fetchone()[0]
    with make_client(ADMIN, "konf-yonetici-ag") as client:
        _meta_and_preview(client, ids, name)


def _meta_and_preview(client, ids: dict[str, str], name: str) -> None:
    meta = client.get("/api/v1/quality/rules").json()
    assert {"network_mismatch", "certificate_expiry"} <= {k["id"] for k in meta["kinds"]}
    assert {"Production", "Test"} <= {u["id"] for u in meta["used_for"]}
    assert {"test-aginda-uretim", "uretim-aginda-test", "sertifika-bitiyor"} <= {t["id"] for t in meta["templates"]}
    r = client.post("/api/v1/quality/rules/preview", json={
        "check_kind": "network_mismatch", "params": {"network_used_for": ["Test"], "ci_used_for": ["Production"]},
        "scope_class": "cmdb_ci_server", "scope_query": f"nameSTARTSWITH{name[:6]}"}, headers=CSRF)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["valid"] and p["summary"] == "Test ağında üretim CI'ı"
    why = {s["sys_id"]: s["why"] for s in p["sample"]}
    assert set(why) == {ids["srv"], ids["srv2"]} and p["matched"] == 2  # IP ile ve üyelikle
    assert "test amaçlı VLAN'da" in why[ids["srv"]] and "IP adresi" in why[ids["srv"]]
    assert "VLAN üyeliği ilişkisiyle bağlı" in why[ids["srv2"]]
    bad = client.post("/api/v1/quality/rules/preview", json={
        "check_kind": "certificate_expiry", "params": {"days": 30}, "scope_class": "cmdb_ci_server", "scope_query": ""},
        headers=CSRF)
    assert bad.status_code == 200 and not bad.json()["valid"] and "Sertifika" in bad.json()["problem"]
