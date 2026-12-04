"""Olaydan CI'a bağlama (C2.3, F4-01): GET /api/v1/identity/resolve.

Kimlik dizini uzlaştırıcının yazdığı biçimde (``PostgresCandidateIndex.upsert``) kurulur; karar uzlaştırıcının kimlik
motoruyla verilir. Uç hiçbir şey yazmaz, görülemeyen CI'ı sezdirmez.
"""
from __future__ import annotations

import json
import random
import uuid

import psycopg
import pytest

from evren_core.identity import CandidateProfile, SourceRecord, extract_keys
from evren_reconciler.pg_identity import PostgresCandidateIndex

from .conftest import make_client


def owner():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module")
def world():
    """Sunucu (seri, FQDN, IP), aynı adlı emekli ve canlı iki CI, IP'si yalnız ağ adaptöründe olan anahtar ve iki
    müşteride aynı adlı iki sunucu."""
    tag = f"ev{uuid.uuid4().hex[:6]}"
    net = f"10.{random.randint(100, 250)}.{random.randint(0, 250)}"  # noqa: S311 - test verisi
    ids = {k: uuid.uuid4().hex for k in ("web", "old", "new", "sw", "nic", "ca", "cb", "comp_a", "comp_b")}
    cis = [("web", "cmdb_ci_linux_server", f"{tag}-web01", 1, None,
            {"serial_number": f"SN{tag.upper()}WEB", "fqdn": f"{tag}-web01.corp.local", "ip_address": f"{net}.10"}),
           ("old", "cmdb_ci_linux_server", f"{tag}-app", 7, None, {"serial_number": f"SN{tag.upper()}OLD"}),
           ("new", "cmdb_ci_linux_server", f"{tag}-app", 1, None, {"serial_number": f"SN{tag.upper()}NEW"}),
           ("sw", "cmdb_ci_netgear", f"{tag}-sw", 1, None, {}),
           ("ca", "cmdb_ci_linux_server", f"{tag}-ortak", 1, "comp_a", {}),
           ("cb", "cmdb_ci_linux_server", f"{tag}-ortak", 1, "comp_b", {})]
    with owner() as o:
        o.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                  (ids["comp_a"], f"{tag} Müşteri A", ids["comp_b"], f"{tag} Müşteri B"))
        with o.cursor() as cur:
            index = PostgresCandidateIndex(cur)
            for key, cls, name, status, company, attrs in cis:
                cur.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, install_status, company,
                                                         serial_number, ip_address)
                               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                            (ids[key], cls, name, status, ids[company] if company else None,
                             attrs.get("serial_number"), attrs.get("ip_address")))
                keys = extract_keys(SourceRecord("Test", key, cls, {"name": name, **attrs}))
                index.upsert(CandidateProfile(ids[key], cls, "cmdb_ci_hardware", keys))
        o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, ip_address, install_status, class_attributes)
                     VALUES (%s, 'cmdb_ci_network_adapter', 'ge-0/0/1', %s, 1, %s)""",
                  (ids["nic"], f"{net}.20", json.dumps({"cmdb_ci": ids["sw"]})))
    ids["tag"], ids["net"] = tag, net
    return ids


def resolve(client, **params):
    return client.get("/api/v1/identity/resolve", params={("class" if k == "cls" else k): v for k, v in params.items()})


@pytest.fixture(scope="module")
def reader():
    with make_client(("evren_reader",), "olay-okur") as c:
        yield c


def test_serial_finds_ci_with_high_confidence_and_name(world, reader):
    r = resolve(reader, serial=f"sn{world['tag']}web", name="baska-ad")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "matched" and body["status_tr"] == "Bulundu"
    assert body["ci"]["sys_id"] == world["web"] and body["ci"]["name"] == f"{world['tag']}-web01"
    assert body["confidence"] == "high" and "seri" in body["matched_on"] and body["hidden"] == 0


def test_short_name_matches_with_medium_confidence_fqdn_with_high(world, reader):
    tag = world["tag"]
    short = resolve(reader, name=f"{tag.upper()}_WEB01").json()
    assert short["status"] == "matched" and short["ci"]["sys_id"] == world["web"] and short["confidence"] == "medium"
    full = resolve(reader, name=f"{tag}-web01.Corp.Local").json()
    assert full["ci"]["sys_id"] == world["web"] and full["confidence"] == "high"


def test_retired_namesake_is_skipped(world, reader):
    body = resolve(reader, name=f"{world['tag']}-app").json()
    assert body["status"] == "matched" and body["ci"]["sys_id"] == world["new"] and body["ci"]["state"] == "in_use"
    assert any("emekli" in r for r in body["reasons"])


def test_ip_on_network_adapter_is_probable(world, reader):
    body = resolve(reader, ip=f"{world['net']}.20").json()
    assert body["status"] == "probable" and body["confidence"] == "low"
    assert body["ci"]["sys_id"] == world["sw"] and body["matched_on"] == ["IP"]


def test_same_name_in_two_customers_needs_customer(world, reader):
    tag = world["tag"]
    body = resolve(reader, name=f"{tag}-ortak").json()
    assert body["status"] == "ambiguous" and body["ci"] is None
    assert {c["sys_id"] for c in body["candidates"]} == {world["ca"], world["cb"]}
    scoped = resolve(reader, name=f"{tag}-ortak", customer=world["comp_b"]).json()
    assert scoped["status"] == "matched" and scoped["ci"]["sys_id"] == world["cb"]
    provider = resolve(reader, name=f"{tag}-ortak", customer="saglayici").json()
    assert provider["status"] == "not_found"


def test_unknown_event_is_not_found_and_nothing_is_written(world, reader):
    with owner() as o:
        before = o.execute("SELECT (SELECT count(*) FROM ingest.identity_link), "
                           "(SELECT count(*) FROM ingest.match_candidate), (SELECT count(*) FROM ingest.identity_key)"
                           ).fetchone()
    body = resolve(reader, name=f"{world['tag']}-yok", serial=f"YOK{world['tag'].upper()}999").json()
    assert body["status"] == "not_found" and body["ci"] is None and body["candidates"] == []
    resolve(reader, serial=f"sn{world['tag']}web")
    with owner() as o:
        after = o.execute("SELECT (SELECT count(*) FROM ingest.identity_link), "
                          "(SELECT count(*) FROM ingest.match_candidate), (SELECT count(*) FROM ingest.identity_key)"
                          ).fetchone()
    assert after == before


def test_hidden_ci_is_not_leaked(world):
    """Kişi kaydı olmayan talep eden hiçbir CI'ı okuyamaz: durum söylenir, CI'ın kimliği ve adı söylenmez."""
    with make_client(("evren_requester",), f"{world['tag']}.kimse") as c:
        r = resolve(c, serial=f"SN{world['tag'].upper()}WEB")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "matched" and body["ci"] is None and body["hidden"] == 1
    assert world["web"] not in r.text and f"{world['tag']}-web01" not in r.text


@pytest.mark.parametrize("params", [{}, {"name": "localhost"}, {"cls": "cmdb_ci_yok"}, {"ip": "127.0.0.1"},
                                    {"customer": "kimse"}])
def test_bad_input_is_rejected_without_echo(world, reader, params):
    r = resolve(reader, **params)
    assert r.status_code in (400, 422) and "localhost" not in r.text and "127.0.0.1" not in r.text


def test_needs_ci_read_permission(world):
    role = f"ev_yetkisiz_{world['tag']}"
    with owner() as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
    try:
        with make_client((role,), "olay-yetkisiz") as c:
            assert resolve(c, name=f"{world['tag']}-web01").status_code == 403
    finally:
        with owner() as o:
            o.execute("DELETE FROM iam.role WHERE name = %s", (role,))
