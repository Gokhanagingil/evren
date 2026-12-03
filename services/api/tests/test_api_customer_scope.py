"""Müşteri kapsamı (T1.2, F1-47, ADR-0102): kalite kuralının API üzerinden ön izlemesi (API rolü dar görünümü okur) ve
kural kataloğunda yeni tür ile şablon."""
from __future__ import annotations

import json
import uuid

import psycopg

from .conftest import CSRF, make_client

CLS = "cmdb_ci_linux_server"


def test_customer_scope_rule_preview_explains_each_finding():
    tag = uuid.uuid4().hex[:6]
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    ci = {k: uuid.uuid4().hex for k in ("ok", "differs")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                     (a, f"Anadolu {tag}", b, f"Bora {tag}"))
        for key, company in (("ok", a), ("differs", b)):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company) VALUES (%s, %s, %s, %s)",
                         (ci[key], CLS, f"kps-{tag}-{key}", company))
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                               context)
                            VALUES ('vCenter', %s, %s, 'x', now(), jsonb_build_object('customer_scope', %s::text))""",
                         (f"kps-{tag}-{key}", CLS, f"Anadolu {tag}"))
            conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                            VALUES ('vCenter', %s, %s, 'rule', 'test')""", (f"kps-{tag}-{key}", ci[key]))
    with make_client(("evren_reader", "evren_config_manager"), "kapsam-kurali") as c:
        meta = c.get("/api/v1/quality/rules").json()
        assert "customer_scope_conflict" in {k["id"] for k in meta["kinds"]}
        assert "musteri-kapsami" in {t["id"] for t in meta["templates"]}
        r = c.post("/api/v1/quality/rules/preview", json={
            "check_kind": "customer_scope_conflict", "params": {}, "scope_class": "cmdb_ci",
            "scope_query": f"nameSTARTSWITHkps-{tag}"}, headers=CSRF)
        assert r.status_code == 200, r.text
        p = r.json()
        assert p["valid"] and p["matched"] == 1 and p["in_scope"] == 2
        (sample,) = p["sample"]
        assert sample["sys_id"] == ci["differs"]
        assert sample["why"] == f"CI'ın şirketi Bora {tag}, ama vCenter onu Anadolu {tag} müşterisinin kapsamında görüyor."
        bad = c.post("/api/v1/quality/rules/preview", json={
            "check_kind": "customer_scope_conflict", "params": {"x": 1}, "scope_class": "cmdb_ci", "scope_query": ""},
            headers=CSRF)
        assert bad.status_code == 200 and not bad.json()["valid"]


def test_name_check_counts_only_the_chosen_customer():
    """T1.3 (ADR-0102): ad ve IP müşteri içinde benzersizdir; ``customer`` verilince başka müşterideki aynı ad çakışma
    değildir. Parametresiz denetim (bugünkü tüketiciler) bütün kapsamlara bakar."""
    tag = uuid.uuid4().hex[:6]
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    ci = {k: uuid.uuid4().hex for k in ("a", "b")}
    name = f"nc-{tag}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                     (a, f"Anadolu {tag}", b, f"Bora {tag}"))
        for key, company in (("a", a), ("b", b)):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company) VALUES (%s, %s, %s, %s)",
                         (ci[key], CLS, name, company))
            conn.execute("INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family) VALUES (%s, %s, 'computer')",
                         (ci[key], CLS))
            conn.execute("INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id) "
                         "VALUES ('name', 'computer', %s, %s)", (name, ci[key]))
    with make_client(("evren_reader",), "ad-denetimi") as c:
        def check(**extra):
            r = c.get("/api/v1/identity/check", params={"name": name, **extra})
            assert r.status_code == 200, r.text
            return r.json()

        everywhere = check()["results"][0]
        assert everywhere["status"] == "in_use" and {m["sys_id"] for m in everywhere["matches"]} == set(ci.values())
        only_a = check(customer=a)
        assert {m["sys_id"] for m in only_a["results"][0]["matches"]} == {ci["a"]} and only_a["customer"] == a
        assert "müşteri içinde benzersizdir" in only_a["note"]
        assert check(customer="saglayici")["results"][0]["status"] == "free"
        assert c.get("/api/v1/identity/check", params={"name": name, "customer": "Anadolu"}).status_code == 422


def test_ci_detail_network_comes_from_own_customer_or_provider():
    """T1.3 (ADR-0102): CI ayrıntısındaki ağ, aynı adresli başka müşterinin ağı değildir."""
    tag = uuid.uuid4().hex[:6]
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    o2 = 200 + int(tag[:2], 16) % 50
    ids = {k: uuid.uuid4().hex for k in ("net_a", "net_b", "srv")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                     (a, f"Anadolu {tag}", b, f"Bora {tag}"))
        for key, company, name in (("net_a", a, f"{tag}-A-NET"), ("net_b", b, f"{tag}-B-NET")):
            conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, used_for, class_attributes)
                            VALUES (%s, 'cmdb_ci_ip_network', %s, %s, 'Production', %s)""",
                         (ids[key], name, company, json.dumps({"subnet": f"10.{o2}.{int(tag[2:4], 16)}.0/24"})))
        conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, ip_address)
                        VALUES (%s, %s, %s, %s, %s)""",
                     (ids["srv"], CLS, f"{tag}-srv", b, f"10.{o2}.{int(tag[2:4], 16)}.7"))
    with make_client(("evren_reader",), "ag-kapsami") as c:
        doc = c.get(f"/api/v1/ci/{ids['srv']}").json()
    assert [n["name"] for n in doc["networks"]] == [f"{tag}-B-NET"], doc["networks"]
