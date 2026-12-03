"""Müşteri kapsamı (T1.2, F1-47, ADR-0102): kalite kuralının API üzerinden ön izlemesi (API rolü dar görünümü okur) ve
kural kataloğunda yeni tür ile şablon."""
from __future__ import annotations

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
