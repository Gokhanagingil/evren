"""Entra ID dizin istemcisi (M1.4, ADR-0101): istemci kimliği akışı, kişi/grup/üyelik, yalnız güvenlik grupları,
sayfalama, yabancı sonraki sayfa bağlantısı, kişisel veri en az. Kaynak ``EntraSimulator`` (sentetik dizin); gerçek
kabul değildir."""
from __future__ import annotations

import secrets

import pytest

from evren_core.connectors.http import HttpClient, HttpError
from evren_core.connectors.sources.entra import USER_SELECT, EntraClient, EntraSimulator

G1, G2, G3 = "2b3c4d5e-0001-4b00-8000-00000000f001", "2b3c4d5e-0002-4b00-8000-00000000f002", "2b3c4d5e-0003-4b00-8000-00000000f003"
U1, U2, U3 = "1a2b3c4d-0001-4a00-8000-00000000e001", "1a2b3c4d-0002-4a00-8000-00000000e002", "1a2b3c4d-0003-4a00-8000-00000000e003"
SECRET = "sim-" + secrets.token_hex(12)  # her çalışmada rastgele istemci sırrı
DATA = {
    "users": [{"id": U1, "userPrincipalName": "ayse@ornek.local", "displayName": "Ayşe", "mail": "a@ornek.local",
               "accountEnabled": True, "companyName": None, "mobilePhone": "555"},
              {"id": U2.upper(), "userPrincipalName": "can@ornek.local", "displayName": "Can", "mail": None,
               "accountEnabled": False},
              {"id": U3, "userPrincipalName": "musteri@m.ornek", "displayName": "Müşteri", "companyName": "Örnek A.Ş."},
              {"id": "gecersiz", "userPrincipalName": "x@y"}],
    "groups": [{"id": G1, "displayName": "Linux Ekibi", "securityEnabled": True},
               {"id": G2, "displayName": "Ağ Ekibi", "securityEnabled": True},
               {"id": G3, "displayName": "Dağıtım listesi", "securityEnabled": False}],
    "members": {G1: [U1, U2], G2: [U2], G3: [U3]},
}


def _client(sim, page_size=999):
    api = HttpClient("https://graph.microsoft.com", transport=sim, retries=0)
    login = HttpClient("https://login.microsoftonline.com", transport=sim, retries=0)
    return EntraClient(api, login, tenant="ornek.onmicrosoft.com", client_id="istemci", client_secret=SECRET,
                       page_size=page_size)


def test_directory_records_are_people_security_groups_and_memberships():
    sim = EntraSimulator(DATA)
    recs = list(_client(sim, page_size=2).fetch())
    users = [r for r in recs if r["_table"] == "sys_user"]
    assert [r["entra_oid"] for r in users] == [U1, U2, U3]                       # bozuk kimlik atlandı, küçük harf
    assert users[1]["active"] is False and users[2]["company_name"] == "Örnek A.Ş."
    assert all("mobilePhone" not in r and "555" not in str(r) for r in recs)    # kişisel veri en az
    assert [r["name"] for r in recs if r["_table"] == "sys_user_group"] == ["Linux Ekibi", "Ağ Ekibi"]  # yalnız güvenlik
    assert sorted(r["key"] for r in recs if r["_table"] == "sys_user_grmember") == sorted(
        [f"{G1}:{U1}", f"{G1}:{U2}", f"{G2}:{U2}"])
    assert any("$skiptoken" not in c for c in sim.calls) and sim.calls[0].endswith("/oauth2/v2.0/token")
    assert "displayName" in USER_SELECT and "mobilePhone" not in USER_SELECT


def test_foreign_next_link_is_not_followed_and_secret_is_not_in_repr():
    class Foreign(EntraSimulator):
        base_url = "https://baska.ornek"

        def __init__(self, data):
            super().__init__(data, base_url="https://baska.ornek")

    client = _client(Foreign(DATA), page_size=1)
    with pytest.raises(HttpError, match="başka bir adrese"):
        list(client.fetch())
    assert SECRET not in repr(client)
    with pytest.raises(HttpError, match="kiracı"):
        EntraClient(HttpClient("https://graph.microsoft.com", transport=EntraSimulator(DATA)),
                    HttpClient("https://login.microsoftonline.com", transport=EntraSimulator(DATA)),
                    tenant="kötü kiracı", client_id="x", client_secret=SECRET)


def test_mapping_turns_directory_into_reference_records_that_pass_validation(tmp_path):
    from pathlib import Path

    from evren_core.connectors.gateway import DryRunGateway
    from evren_core.connectors.runtime import ConnectorRunner, load_mappings
    from evren_core.reference import ReferenceDataError, coerce_directory, directory_sys_id

    repo = Path(__file__).resolve().parents[3]
    sim = EntraSimulator.from_dir(repo / "connectors/entra/samples")
    gw = DryRunGateway(tmp_path / "o.jsonl")
    report = ConnectorRunner(_client(sim, page_size=2), load_mappings(repo / "connectors" / "entra", "EntraID"), gw).run()
    assert report.completed and report.by_class == {"sys_user": 4, "sys_user_group": 2, "sys_user_grmember": 3}
    import json
    recs = [json.loads(line) for line in (tmp_path / "o.jsonl").read_text(encoding="utf-8").splitlines()]
    for r in recs:
        coerce_directory(r["class_hint"], r["attributes"])      # örnek veri tablonun kurallarına uyar
    customer = next(r for r in recs if r["class_hint"] == "sys_user" and r["attributes"].get("company_name"))
    assert customer["attributes"]["company_name"] == "Örnek Müşteri A.Ş." and customer["source_key"] == customer[
        "attributes"]["entra_oid"]
    with pytest.raises(ReferenceDataError, match="GUID"):
        coerce_directory("sys_user", {"entra_oid": "123", "user_name": "a@b"})
    with pytest.raises(ReferenceDataError, match="boş olamaz"):
        coerce_directory("sys_user_group", {"entra_group_id": G1})
    with pytest.raises(ReferenceDataError, match="tabloda olmayan"):
        coerce_directory("sys_user", {"entra_oid": U1, "user_name": "a@b", "mobilePhone": "555"})
    with pytest.raises(ReferenceDataError, match="255"):
        coerce_directory("sys_user", {"entra_oid": U1, "user_name": "a" * 256})
    v = coerce_directory("sys_user", {"entra_oid": U1.upper(), "user_name": " Ayse@Ornek.Local ", "email": "A@B.C"})
    assert (v["entra_oid"], v["user_name"], v["email"], v["active"]) == (U1, "Ayse@Ornek.Local", "a@b.c", True)
    assert directory_sys_id("sys_user", U1) == directory_sys_id("sys_user", U1) != directory_sys_id("sys_user_group", U1)
    assert len(directory_sys_id("sys_user", U1)) == 32


def test_only_directory_role_writes_directory_and_shadow_does_not(metadata):
    import dataclasses

    reg = metadata.sources
    assert reg.writes_directory("EntraID") and reg.is_directory("EntraID")
    assert not any(reg.writes_directory(s) or reg.is_directory(s) for s in ("ServiceNow", "BMC", "Manual"))
    assert not reg.writes_references("EntraID") and not reg.writes_attributes("EntraID")
    shadow = dataclasses.replace(metadata, data_sources=[{**d, "lifecycle": "shadow"} if d["name"] == "EntraID" else d
                                                         for d in metadata.data_sources])
    assert shadow.sources.is_directory("EntraID") and not shadow.sources.writes_directory("EntraID")
