"""İşletim sistemleri ve üretici adları (C1.4, F1-35, ADR-0085): katalog özeti, CI listesinde ayrıntıya iniş, CI
ayrıntısındaki işletim sistemi satırı, çözülemeyen üretici adları, koşullu okuma ve politika paneli."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

from .conftest import make_client
from .test_api_abac import world  # noqa: F401 - koşullu okuma rolü ve dört CI'lık dünya


def _servers() -> dict[str, str]:
    """Kendi sunucuları: adı ile sürümü çelişen, katalogda olmayan, işletim sistemi girilmemiş, emekli."""
    tag = uuid.uuid4().hex[:6]
    rows = {"celisen": ({"os": "Red Hat Enterprise Linux 8.6", "os_version": "9.2"}, 1),
            "rocky": ({"os": "Rocky Linux 9.3", "os_version": "9.3"}, 1),
            "bos": ({}, 1),
            "emekli": ({"os": "Red Hat Enterprise Linux 8.6"}, 7)}
    ids = {}
    with psycopg.connect(autocommit=True) as o:
        for key, (attrs, status) in rows.items():
            ids[key] = uuid.uuid4().hex
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, install_status, class_attributes)
                         VALUES (%s, 'cmdb_ci_linux_server', %s, %s, %s)""",
                      (ids[key], f"os-{tag}-{key}", status, Jsonb(attrs)))
    return ids


def _ids(client, scope: str) -> set[str]:
    r = client.get("/api/v1/ci", params={"scope": scope, "limit": 1000})
    assert r.status_code == 200, r.text
    return {i["sys_id"] for i in r.json()["items"]}


def test_catalog_summary_scopes_and_detail(client):
    before = client.get("/api/v1/operating-systems").json()
    ids = _servers()
    d = client.get("/api/v1/operating-systems").json()
    c, b = d["counts"], before["counts"]
    assert c["total"] == b["total"] + 3                                   # emekli sayılmaz
    assert (c["conflicts"], c["unmatched"], c["empty"]) == (b["conflicts"] + 1, b["unmatched"] + 1, b["empty"] + 1)
    assert any(u["os"] == "Rocky Linux 9.3" for u in d["unmatched"])
    rhel = next(f for f in d["families"] if f["family"] == "Red Hat Enterprise Linux")
    r8 = next(e for e in rhel["entries"] if e["id"] == "rhel-8")
    assert r8["count"] >= 1 and r8["support"]["product"] == "rhel-8" and r8["support"]["state"] in ("extended", "supported")
    assert r8["scope"] == "isletim-sistemi.rhel-8" and rhel["publisher"] == "Red Hat"
    win = next(f for f in d["families"] if f["family"] == "Windows Server")
    assert any(ed["edition"] == "Standard" for e in win["entries"] for ed in e["editions"])
    assert d["summary"].startswith(f"{c['total']} makinenin")
    # Ayrıntıya iniş: sekmedeki sayılarla aynı küme (emekli hariç)
    assert ids["celisen"] in _ids(client, "isletim-sistemi.rhel-8") and ids["emekli"] not in _ids(client, "isletim-sistemi.rhel-8")
    assert ids["celisen"] in _ids(client, "isletim-sistemi-celiskili")
    assert ids["rocky"] in _ids(client, "isletim-sistemi-eslenmemis")
    assert ids["bos"] in _ids(client, "isletim-sistemi-bos")
    assert len(_ids(client, "isletim-sistemi-celiskili")) == c["conflicts"]
    assert client.get("/api/v1/ci", params={"scope": "isletim-sistemi.yok-boyle"}).status_code == 400
    # CI ayrıntısı: katalog satırı, çelişki, eşlenmeyen; bilgisayar olmayan CI'da satır yok
    o = client.get(f"/api/v1/ci/{ids['celisen']}").json()["os_catalog"]
    assert o["state"] == "matched" and o["entry"]["id"] == "rhel-8" and o["conflict"]["id"] == "rhel-9"
    assert o["raw"] == "Red Hat Enterprise Linux 8.6" and o["support"]["product"] == "rhel-8"
    assert client.get(f"/api/v1/ci/{ids['rocky']}").json()["os_catalog"] == {"state": "unmatched", "raw": "Rocky Linux 9.3",
                                                                              "version": "9.3"}
    assert client.get(f"/api/v1/ci/{ids['bos']}").json()["os_catalog"]["state"] == "empty"


def test_unresolved_manufacturers_are_listed_with_a_suggestion(client):
    m = client.get("/api/v1/operating-systems").json()["manufacturers"]
    hp = next(u for u in m["unresolved"] if u["value"] == "Hewlett-Packard")   # demo: Ankara'daki eski sunucular
    assert hp["suggestion"] == "Hewlett Packard Enterprise" and "Normalleştirme" in hp["reason"]
    assert {r["name"] for r in m["resolved"]} >= {"Hewlett Packard Enterprise", "VMware, Inc."}
    assert len(_ids(client, "uretici-cozulemedi")) == m["unresolved_total"] and m["aliases"] >= 1


def test_conditional_reader_counts_only_visible_machines(world):  # noqa: F811
    """Koşullu okumada (ABAC) yalnız görülebilen makineler sayılır: kendi grubunun tek sunucusu, işletim sistemi yok."""
    with make_client((world["read_role"],), f"{world['tag']}.sahip") as c:
        d = c.get("/api/v1/operating-systems").json()
        assert d["counts"]["total"] == 1 == d["counts"]["empty"] and d["unmatched"] == []
        assert d["can"]["policy"] is False


def test_policy_panel_offers_the_catalog_with_lifecycle_choices():
    with make_client(("evren_reader", "evren_policy_manager"), "politika-os") as c:
        pols = {p["id"]: p for p in c.get("/api/v1/policies").json()["items"]}
        assert pols["normalization"]["editable_sections"] == 2
        doc = c.get("/api/v1/policies/normalization").json()
        secs = {s["id"]: s for s in doc["sections_view"]}
        assert secs["operating_systems"]["editable"] and secs["manufacturers"]["editable"]
        assert not secs["editions"]["editable"]
        life = next(f for f in secs["operating_systems"]["form"]["fields"] if f["path"] == ["lifecycle"])
        assert life["type"] == "choice" and ["rhel-8", "Red Hat Enterprise Linux 8"] in life["options"]
        assert any(i["label"] == "HPE" for i in secs["manufacturers"]["items"])
        assert c.get("/api/v1/operating-systems").json()["can"]["policy"] is True
