"""Veri akışı (R1.5, ADR-0110): kaynak kaydının akıl katmanından sonra nereye vardığı.

Sayılar CMDB okuyan herkese, kayıt listesi ve iz bağlayıcıları gören role açılır. Her kayıt tek sonuca düşer: CMDB'de,
bekliyor, alınmadı, artık gelmiyor. İz, CMDB'ye yazılan kayıtta hangi değerin kullanıldığını ve hangisinde başka kaynağın
öne geçtiğini söyler. Görülemeyen CI'ın adı ve değerleri gösterilmez. Veriler sentetiktir.
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from .conftest import make_client

CLS = "cmdb_ci_linux_server"
DS = "Zabbix"


@pytest.fixture(scope="module")
def flow():
    tag = uuid.uuid4().hex[:6]
    keys = {k: f"df-{tag}-{k}" for k in ("ci", "queue", "held", "ignored", "pending", "gone", "fixed")}
    ci = uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        for k, key in keys.items():
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                               status, attributes)
                            VALUES (%s, %s, %s, 'x', now(), %s, %s)""",
                         (DS, key, CLS, "missing" if k == "gone" else "active",
                          json.dumps({"name": f"Şube-{tag}-{k}", "os": "Linux", "serial_number": f"SN-{tag}",
                                      "ram": 4096})))
        conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, serial_number, class_attributes)
                        VALUES (%s, %s, %s, %s, '{"os": "Linux"}')""", (ci, CLS, f"sube-{tag}-ci", f"BMC-{tag}"))
        conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, rule_ref, decided_by)
                        VALUES (%s, %s, %s, 'rule', 'öncelik 300: name', 'test')""", (DS, keys["ci"], ci))
        winners = {
            "name": {"source": DS, "role": "Monitoring", "reason": "Uzlaştırma kuralı: Zabbix önceliği 300",
                     "overridden": [], "shadow": [], "unauthorized": []},
            "os": {"source": "BMC", "role": "Discovery", "reason": "Uzlaştırma kuralı: BMC önceliği 100",
                   "overridden": [], "shadow": [], "unauthorized": []},
            "serial_number": {"source": "BMC", "role": "Discovery", "reason": "Uzlaştırma kuralı: BMC önceliği 100",
                              "overridden": [[DS, f"SN-{tag}"]], "shadow": [], "unauthorized": []},
        }
        conn.execute("""INSERT INTO cmdb.ci_reconciliation_state (ci_sys_id, winners, conflicts, input_hash) VALUES (%s, %s, %s, 'x')
                        ON CONFLICT (ci_sys_id) DO UPDATE SET winners = EXCLUDED.winners, conflicts = EXCLUDED.conflicts""",
                     (ci, json.dumps(winners), json.dumps({"serial_number": [[DS, f"SN-{tag}"]]})))
        conn.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, kind, status, reason, candidates)
                        VALUES (%s, %s, 'review', 'open', 'Ad eşleşti, seri çelişiyor', '[]')""", (DS, keys["queue"]))
        conn.execute("""INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action,
                                                            reason)
                        VALUES (%s, %s, %s, 'gecici-sunucu', 'Geçici sunucu adı', 'exclude', 'Deneme amaçlı')""",
                     (DS, keys["held"], CLS))
        conn.execute("""INSERT INTO ingest.rule_exception (kind, data_source, source_key, reason, status, requested_by,
                                                            decided_by, decided_at, valid_until)
                        VALUES ('ignore_record', %s, %s, 'Laboratuvar makinesi', 'active', 'test', 'onaylayan', now(),
                                now() + interval '1 day')""", (DS, keys["ignored"]))
        # Analist "kaynakta düzeltilecek" dedi: kayıt kaynak düzeltene kadar alınmadı sayılır (bekliyor değil; Q1)
        conn.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, kind, status, reason, candidates,
                                                             decision, decided_by, decided_at)
                        VALUES (%s, %s, 'review', 'rejected', 'Ad eşleşti, seri çelişiyor', '[]', 'fix_at_source',
                                'analist', now())""", (DS, keys["fixed"]))
    return {"tag": tag, "ci_id": ci, **keys}


def _outcome_of(c, outcome, key):
    doc = c.get("/api/v1/dataflow/records", params={"data_source": DS, "outcome": outcome, "q": key}).json()
    return [i for i in doc["items"] if i["source_key"] == key]


def test_every_record_falls_into_exactly_one_outcome(flow):
    with make_client(("evren_data_steward",), "df-sorumlu") as c:
        doc = c.get("/api/v1/dataflow").json()
        src = next(s for s in doc["sources"] if s["data_source"] == DS)
        assert set(src["counts"]) == {"cmdb", "waiting", "not_admitted", "gone"}
        assert src["received"] == src["counts"]["cmdb"] + src["counts"]["waiting"] + src["counts"]["not_admitted"]
        assert doc["can_list"] is True and doc["labels"]["not_admitted"] == "Alınmadı"
        expected = {"ci": "cmdb", "queue": "waiting", "pending": "waiting", "held": "not_admitted",
                    "ignored": "not_admitted", "gone": "gone", "fixed": "not_admitted"}
        for k, outcome in expected.items():
            found = _outcome_of(c, outcome, flow[k])
            assert len(found) == 1, (k, outcome)
            for other in {"cmdb", "waiting", "not_admitted", "gone"} - {outcome}:
                assert not _outcome_of(c, other, flow[k]), (k, other)
        reasons = {k: _outcome_of(c, o, flow[k])[0]["reason"] for k, o in expected.items()}
    assert reasons["ci"] == "Kimlik kuralıyla var olan CI'a bağlandı (öncelik 300: name)."
    assert reasons["queue"].startswith("Eşleştirme kararı bekliyor: Ad eşleşti")
    assert "Geçici sunucu adı" in reasons["held"] and "alınmıyor" in reasons["held"]
    assert reasons["ignored"] == "Kayıt istisnası: kayıt yok sayılıyor."
    assert reasons["pending"].startswith("Henüz bir CI'a bağlanmadı")
    assert reasons["fixed"].startswith("Analist kararı: kaynakta düzeltilecek")
    assert reasons["gone"] == "Kaynak son tam çalışmada göndermedi."


def test_search_folds_turkish_letters(flow):
    with make_client(("evren_data_steward",), "df-arama") as c:
        for q in (f"sube-{flow['tag']}-ci", f"ŞUBE-{flow['tag']}-CI", f"Şube-{flow['tag']}"):
            doc = c.get("/api/v1/dataflow/records", params={"data_source": DS, "outcome": "cmdb", "q": q}).json()
            assert [i["source_key"] for i in doc["items"]] == [flow["ci"]], q


def test_trace_shows_which_values_reached_the_cmdb(flow):
    with make_client(("evren_data_steward",), "df-iz") as c:
        doc = c.get("/api/v1/dataflow/record", params={"data_source": DS, "key": flow["ci"]}).json()
    assert doc["outcome"] == "cmdb" and doc["ci"]["sys_id"] == flow["ci_id"]
    rows = {r["attribute"]: r for r in doc["attributes"]}
    assert rows["name"]["status"] == "used"
    assert rows["os"]["status"] == "same" and "BMC" in rows["os"]["note"]
    assert rows["serial_number"]["status"] == "other" and rows["serial_number"]["cmdb_value"] == f"BMC-{flow['tag']}"
    assert rows["serial_number"]["source_value"] == f"SN-{flow['tag']}"
    assert doc["used"] == 2
    assert {"label": "CI'ı aç", "href": f"#/ci/{flow['ci_id']}"} in doc["links"]


def test_trace_of_a_record_not_in_cmdb_explains_why(flow):
    with make_client(("evren_data_steward",), "df-neden") as c:
        doc = c.get("/api/v1/dataflow/record", params={"data_source": DS, "key": flow["held"]}).json()
        assert c.get("/api/v1/dataflow/record", params={"data_source": DS, "key": "yok-" + flow["tag"]}).status_code == 404
    assert doc["outcome"] == "not_admitted" and doc["ci"] is None
    assert any(x["href"] == "#/kurallar/alma" for x in doc["links"])
    assert all(r["status"] is None and r["cmdb_value"] is None for r in doc["attributes"])


def test_readers_see_counts_but_not_records(flow):
    with make_client(("evren_reader",), "df-okur") as c:
        doc = c.get("/api/v1/dataflow").json()
        assert doc["can_list"] is False and any(s["data_source"] == DS for s in doc["sources"])
        assert c.get("/api/v1/dataflow/records", params={"data_source": DS, "outcome": "cmdb"}).status_code == 403
        assert c.get("/api/v1/dataflow/record", params={"data_source": DS, "key": flow["ci"]}).status_code == 403
        assert c.get("/api/v1/dataflow/records", params={"data_source": DS, "outcome": "hepsi"}).status_code == 422


def test_customer_staff_cannot_open_the_data_flow(flow):
    with make_client(("evren_customer_viewer",), "df-musteri") as c:
        assert c.get("/api/v1/dataflow").status_code == 403
