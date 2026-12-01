"""Öznitelik güveni (A1.7, ADR-0063): CI ayrıntısında düzey ve gerekçe; Table API'de "yalnız doğrulanmış veri"
süzgeci. Olumsuz senaryolar: çelişen kaynaklar, eski veri, kısmi kaynak çalışması, görme sınırı dışındaki alanın güven
bilgisinin sızmaması. Veriler sentetiktir; kaynak çalışmalarının durumu testte denetlenir."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

import evren_api.trust_view as trust_view

from .conftest import make_client

NOW = datetime.now(UTC)


@pytest.fixture(scope="module")
def ci():
    """Dört kaynaktan beslenen sunucu: ad iki kaynakta aynı (biçim farkıyla), bellek iki yetkili kaynakta farklı,
    işlemci türü tek kaynaktan, konum 40 günlük ITSM kaydından."""
    tag = uuid.uuid4().hex[:6]
    name = f"000-guven-{tag}"
    with psycopg.connect(autocommit=True) as c:
        sid = c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, ip_address, location, class_attributes)
                           VALUES ('cmdb_ci_linux_server', %s, '10.77.0.1', %s, %s) RETURNING sys_id""",
                        (name, uuid.uuid4().hex, Jsonb({"ram": 16384, "cpu_type": "Xeon"}))).fetchone()[0]
        loc = c.execute("SELECT location FROM cmdb.cmdb_ci WHERE sys_id = %s", (sid,)).fetchone()[0]
        recs = {
            "BMC": ({"name": name, "ip_address": "10.77.0.1", "ram": 32768, "cpu_type": "Xeon"}, NOW),
            "vCenter": ({"name": name.upper().replace("-", "_"), "ram": 16384}, NOW),
            "Zabbix": ({"ip_address": "10.77.0.1"}, NOW),
            "ServiceNow": ({"location": loc}, NOW - timedelta(days=40)),
        }
        for ds, (attrs, seen) in recs.items():
            key = f"{ds.lower()}-{tag}"
            c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash,
                                                          last_seen)
                         VALUES (%s, %s, 'cmdb_ci_linux_server', %s, 'x', %s)""", (ds, key, Jsonb(attrs), seen))
            c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                         VALUES (%s, %s, %s, 'rule', 'test')""", (ds, key, sid))

        def w(src, role):
            return {"source": src, "role": role, "basis": "rule", "reason": f"Uzlaştırma kuralı: {src} ({role})",
                    "observed_at": NOW.isoformat(), "overridden": [], "unauthorized": [], "shadow": []}
        winners = {"name": w("BMC", "Discovery"), "ip_address": w("BMC", "Discovery"),
                   "ram": w("vCenter", "Virtualization"), "cpu_type": w("BMC", "Discovery"),
                   "location": w("ServiceNow", "ITSM")}
        c.execute("""INSERT INTO cmdb.ci_reconciliation_state (ci_sys_id, winners, conflicts, input_hash)
                     VALUES (%s, %s, '{}', 'test')""", (sid, Jsonb(winners)))
    yield {"sys_id": sid, "name": name, "tag": tag}


@pytest.fixture
def healthy(monkeypatch):
    monkeypatch.setattr(trust_view, "breaker_states", lambda conn: {})


def levels(doc):
    return {a["attribute"]: (a["trust"] or {}).get("level") for a in doc["attributes"]}


def test_detail_explains_each_value(ci, healthy):
    with make_client(("evren_reader",), "guven-okur") as c:
        doc = c.get(f"/api/v1/ci/{ci['sys_id']}").json()
    lv = levels(doc)
    assert lv["name"] == "verified"         # vCenter aynı adı başka biçimde bildiriyor
    assert lv["ip_address"] == "verified"   # Zabbix doğruluyor
    assert lv["ram"] == "conflict"          # BMC (yetkili) farklı değer bildiriyor
    assert lv["cpu_type"] == "single"
    assert lv["location"] == "weak"         # ITSM kaydı 40 gün önce görüldü (sınır 30)
    t = {a["attribute"]: a["trust"] for a in doc["attributes"]}
    assert t["ram"]["conflicts"] == ["BMC"] and "kazanan vCenter" in t["ram"]["reasons"][0]
    assert "32768" not in " ".join(t["ram"]["reasons"])  # gerekçe değer taşımaz, yalnız kaynak adı
    assert "40 gün önce" in t["location"]["reasons"][0]
    assert doc["trust_summary"]["verified"] == 2 and doc["trust_summary"]["conflict"] == 1


def test_partial_source_run_does_not_corroborate(ci, monkeypatch):
    monkeypatch.setattr(trust_view, "breaker_states", lambda conn: {"vCenter": "open", "Zabbix": "warn"})
    with make_client(("evren_reader",), "guven-okur") as c:
        lv = levels(c.get(f"/api/v1/ci/{ci['sys_id']}").json())
    assert lv["name"] == "single" and lv["ip_address"] == "single"


def test_table_api_masks_values_below_requested_trust(ci, healthy):
    fields = "name,ip_address,location,sys_class_name"
    with make_client(("evren_reader",), "guven-okur") as c:
        base = {"sysparm_query": f"name={ci['name']}", "sysparm_fields": fields}
        plain = c.get("/api/now/table/cmdb_ci_linux_server", params=base)
        verified = c.get("/api/now/table/cmdb_ci_linux_server", params={**base, "sysparm_evren_min_trust": "verified"})
        one = c.get(f"/api/now/table/cmdb_ci_linux_server/{ci['sys_id']}",
                    params={"sysparm_fields": "name,ram,cpu_type", "sysparm_evren_min_trust": "single",
                            "sysparm_display_value": "all"})
        bad = c.get("/api/now/table/cmdb_ci_linux_server", params={**base, "sysparm_evren_min_trust": "weak"})
        ref = c.get("/api/now/table/sys_user", params={"sysparm_evren_min_trust": "verified"})
    assert "X-Evren-Trust-Masked" not in plain.headers
    row = verified.json()["result"][0]
    assert row["name"] == ci["name"] and row["ip_address"] == "10.77.0.1" and row["location"] == ""
    assert row["sys_class_name"] == "cmdb_ci_linux_server" and "sys_id" not in row  # sys_id istenmedi, eklenmedi
    assert verified.headers["X-Evren-Trust-Masked"] == "1"
    rec = one.json()["result"]
    assert rec["cpu_type"]["value"] == "Xeon" and rec["ram"] == "" and one.headers["X-Evren-Trust-Masked"] == "1"
    assert bad.status_code == 400 and ref.status_code == 400


def test_fields_outside_the_readers_sensitivity_get_no_trust(ci, healthy):
    role = f"guven_kisitli_{ci['tag']}"
    with psycopg.connect(autocommit=True) as c:
        c.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
        c.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect)
                     VALUES (%s, 'cmdb_ci', 'read', 'public', 'allow')""", (role,))
    with make_client((role,), "guven-kisitli") as c:
        doc = c.get(f"/api/v1/ci/{ci['sys_id']}").json()
        table = c.get("/api/now/table/cmdb_ci_linux_server",
                      params={"sysparm_query": f"sys_id={ci['sys_id']}", "sysparm_evren_min_trust": "single"})
    assert doc["attributes"] == [] and sum(doc["trust_summary"].values()) == 0  # iç düzeyli alanlar ve güvenleri yok
    assert table.status_code == 200 and table.headers["X-Evren-Trust-Masked"] == "0"
    [row] = table.json()["result"]
    assert set(row) <= {"sys_id", "sys_class_name", "sys_created_on", "sys_updated_on", "sys_created_by",
                        "sys_updated_by", "sys_mod_count"}  # görünmeyen alan süzgeçle de sezdirilmez
