"""Ağ ve sertifika (C1.5, F1-36, ADR-0086): CI ayrıntısında VLAN üyeliği ve IP'yi içeren en dar ağ, sertifika
geçerliliği ve kullandığı sertifikalar; kural meta verisinde kullanım amaçları ve şablonlar; kural önizlemesi. Ağ
adaptörlerinin adresleri (C1.9e, ADR-0091): CI'ın ağlarında görünür, kuralda sayılır (ağ cihazınınki ve emekli adaptör
hariç). Veriler sentetiktir."""
from __future__ import annotations

import secrets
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



def free_octet(c: psycopg.Connection) -> int:
    """Veritabanında hiçbir ağın ya da IP'nin kullanmadığı 10.X ikinci okteti. Testler aynı veritabanını paylaşır;
    etiketten türetilen oktet (256 olasılık) başka testin ağıyla çakışınca 'en dar ağ' öteki teste düşüyordu."""
    used = {int(r[0]) for r in c.execute(
        """SELECT split_part(v, '.', 2) FROM (SELECT class_attributes->>'subnet' AS v FROM cmdb.cmdb_ci
                                           UNION ALL SELECT ip_address::text FROM cmdb.cmdb_ci) x
            WHERE v LIKE '10.%'""") if r[0].isdigit()}
    return secrets.choice([n for n in range(1, 255) if n not in used])


def _world() -> dict[str, str]:
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as o:
        n = free_octet(o)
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
        ids["srv3"] = _ci(o, "cmdb_ci_linux_server", f"{tag}-app03", used_for="Production", ip=f"10.{n}.99.3")
        ids["sw"] = _ci(o, "cmdb_ci_ip_switch", f"{tag}-sw01", used_for="Production", ip=f"10.{n}.99.2")
        for parent, name, ip, status in (("srv3", "eth1", f"10.{n}.10.77", 1), ("sw", "Vlan10", f"10.{n}.10.1", 1),
                                         ("srv2", "eth9", f"10.{n}.10.99", 7), ("srv3", "eth2", f"10.{n}.99.3", 1)):
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, ip_address, install_status,
                                                   class_attributes) VALUES (%s, 'cmdb_ci_network_adapter', %s, %s, %s, %s)""",
                      (uuid.uuid4().hex, name, ip, status, Jsonb({"cmdb_ci": ids[parent]})))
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
    # C1.9e: adaptör adresi de ağ verir; CI'ın kendi adresiyle aynı adres (eth2) ikinci kez yazılmaz; emekli adaptör yok
    d3 = client.get(f"/api/v1/ci/{ids['srv3']}").json()["networks"]
    assert [(x["sys_id"], x["how"], x["adapter"]) for x in d3] == [(ids["blok"], "subnet", None),
                                                                    (ids["vlan"], "adapter", "eth1")]
    assert d3[1]["ip"].startswith("10.") and d3[1]["ip"].endswith(".10.77")
    assert [x["how"] for x in d2["networks"]] == ["relation", "subnet"]  # srv2'nin emekli adaptörü sayılmadı
    sw = client.get(f"/api/v1/ci/{ids['sw']}").json()["networks"]
    assert [(x["sys_id"], x["how"]) for x in sw] == [(ids["blok"], "subnet"), (ids["vlan"], "adapter")]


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
    assert set(why) == {ids["srv"], ids["srv2"], ids["srv3"]} and p["matched"] == 3  # IP, üyelik ve adaptörle
    assert "test amaçlı VLAN'da" in why[ids["srv"]] and "IP adresi" in why[ids["srv"]]
    assert "VLAN üyeliği ilişkisiyle bağlı" in why[ids["srv2"]]
    assert "ağ adaptörü eth1" in why[ids["srv3"]] and ".10.77)" in why[ids["srv3"]]
    # Ağ cihazının adaptörleri sayılmaz: switch test VLAN'ında arayüzüyle bulunur, ama ağlar arasında yönlendirmek işi
    r = client.post("/api/v1/quality/rules/preview", json={
        "check_kind": "network_mismatch", "params": {"network_used_for": ["Test"], "ci_used_for": ["Production"]},
        "scope_class": "cmdb_ci", "scope_query": f"nameSTARTSWITH{name[:6]}"}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert {s["sys_id"] for s in r.json()["sample"]} == {ids["srv"], ids["srv2"], ids["srv3"]}
    bad = client.post("/api/v1/quality/rules/preview", json={
        "check_kind": "certificate_expiry", "params": {"days": 30}, "scope_class": "cmdb_ci_server", "scope_query": ""},
        headers=CSRF)
    assert bad.status_code == 200 and not bad.json()["valid"] and "Sertifika" in bad.json()["problem"]
