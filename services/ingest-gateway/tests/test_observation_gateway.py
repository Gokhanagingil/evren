"""Kaynak gözlemleri alım geçidinde (V2, F1-51, ADR-0106): gözlem ucu (Kafka gözlem konusu) ve profil ucu (çalışma
kaydı; değer yok). Bağlayıcı çalıştırıcıdan geçide uçtan uca (Zabbix simülatörü, gerçek geçit, taklit Kafka).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from conftest import db, issue, run_env
from test_connector_e2e import connector

from evren_core.messaging import TOPIC_OBSERVATION, TOPIC_RECORD, decode_observation
from evren_core.observation import ObservationPolicy, Observer


def open_run(client, headers, ds="Zabbix"):
    rid = uuid.uuid4()
    assert client.post("/ingest/v1/runs", json=run_env(ds, rid), headers=headers).status_code == 201
    return rid


def doc(ds: str, rid, key: str = "h-1", **kw):
    obs = Observer(ObservationPolicy(), ds, rid, values=True)
    d = obs.observe({"_type": "Host", "hostid": key, "name": key, "password": "x"}, [], datetime.now(UTC))
    return {**d, **kw}


def test_observations_are_published_with_object_key_and_secrets_never_arrive(gateway):
    client, pub = gateway
    _name, headers = issue("Zabbix")
    rid = open_run(client, headers)
    pub.sent.clear()
    r = client.post(f"/ingest/v1/runs/{rid}/observations", json={"observations": [doc("Zabbix", rid)]}, headers=headers)
    assert r.status_code == 202 and r.json()["accepted"] == 1
    (topic, key, value, _h), = pub.sent
    got = decode_observation(value)
    assert topic == TOPIC_OBSERVATION and key == f"Zabbix:{got['id']}".encode()
    assert got["fields"] == {"name": "h-1", "hostid": "h-1"} and "password" in got["excluded"]
    # Gözlem PostgreSQL'e yazılmaz; kayıt sayacı değişmez
    assert db("SELECT accepted_count FROM ingest.source_run WHERE run_id = %s", rid) == [(0,)]


@pytest.mark.parametrize(("mutate", "kind"), [
    (lambda d, rid: d.update(data_source="vCenter"), "kaynak_uyumsuz"),
    (lambda d, rid: d.update(run_id=str(uuid.uuid4())), "calisma_uyumsuz"),
    (lambda d, rid: d.update(id="kotu"), "gozlem_gecersiz"),
    (lambda d, rid: d.update(extra="x"), "gozlem_gecersiz"),
])
def test_observation_batch_is_all_or_nothing(gateway, mutate, kind):
    client, pub = gateway
    _name, headers = issue("Zabbix")
    rid = open_run(client, headers)
    pub.sent.clear()
    bad = doc("Zabbix", rid, "h-2")
    mutate(bad, rid)
    r = client.post(f"/ingest/v1/runs/{rid}/observations", json={"observations": [doc("Zabbix", rid), bad]},
                    headers=headers)
    assert r.status_code == 400 and r.json()["error"]["details"][0]["type"] == kind
    assert pub.sent == []


def test_observation_limits_closed_run_and_kafka_failure(gateway):
    client, pub = gateway
    _name, headers = issue("Zabbix")
    rid = open_run(client, headers)
    many = {"observations": [doc("Zabbix", rid, f"h-{i}") for i in range(6)]}  # sınama geçidinde en çok 5
    assert client.post(f"/ingest/v1/runs/{rid}/observations", json=many, headers=headers).status_code == 413
    pub.fail = True
    r = client.post(f"/ingest/v1/runs/{rid}/observations", json={"observations": [doc("Zabbix", rid)]}, headers=headers)
    assert r.status_code == 503 and r.headers["Retry-After"] == "5"
    pub.fail = False
    with psycopg.connect(autocommit=True) as c:
        c.execute("UPDATE ingest.source_run SET close_requested_at = now() WHERE run_id = %s", (rid,))
    r = client.post(f"/ingest/v1/runs/{rid}/observations", json={"observations": [doc("Zabbix", rid)]}, headers=headers)
    assert r.status_code == 409
    # Başka kaynağın kimliği bu çalışmayı göremez
    _o, other = issue("vCenter")
    r = client.post(f"/ingest/v1/runs/{rid}/observations", json={"observations": [doc("vCenter", rid)]}, headers=other)
    assert r.status_code == 404


def test_profile_is_written_once_and_must_not_carry_values(gateway):
    client, _pub = gateway
    _name, headers = issue("Zabbix")
    rid = open_run(client, headers)
    good = {"version": 1, "values": True, "types": {"Host": {"objects": 2, "mapped": 1, "fields": {"name": 2},
                                                             "excluded": [], "classes": {"cmdb_ci_linux_server": 1}}}}
    with_value = {**good, "types": {"Host": {**good["types"]["Host"], "fields": {"name": "app-01"}}}}
    assert client.post(f"/ingest/v1/runs/{rid}/profile", json={"profile": with_value}, headers=headers).status_code == 400
    assert client.post(f"/ingest/v1/runs/{rid}/profile", json={"profile": {"x": 1}}, headers=headers).status_code == 400
    assert client.post(f"/ingest/v1/runs/{rid}/profile", json={"profile": good}, headers=headers).status_code == 202
    again = client.post(f"/ingest/v1/runs/{rid}/profile", json={"profile": good}, headers=headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "profil_var"
    assert db("SELECT observation_profile FROM ingest.source_run WHERE run_id = %s", rid) == [(good,)]
    # Veritabanı da bir kez yazmayı zorlar (sahip rolüyle bile)
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(autocommit=True) as c:
        c.execute("UPDATE ingest.source_run SET observation_profile = '{\"version\": 1, \"types\": {}}' "
                  "WHERE run_id = %s", (rid,))


def test_connector_run_sends_observations_and_profile_end_to_end(gateway):
    client, pub = gateway
    _name, headers = issue("Zabbix")
    runner = connector(client, headers)
    run_id = uuid.uuid4()
    runner.observer = Observer(ObservationPolicy(), "Zabbix", run_id, values=True)
    report = runner.run(run_id=run_id)
    assert report.completed and report.observed == report.fetched == 5, report.as_json()
    obs = [decode_observation(v) for t, _k, v, _h in pub.sent if t == TOPIC_OBSERVATION]
    records = [json.loads(v) for t, _k, v, _h in pub.sent if t == TOPIC_RECORD]
    assert len(obs) == 5 and {o["key"] for o in obs} == {r["data"]["source_key"] for r in records}
    assert all(o["mapped"] and o["classes"] for o in obs)
    (profile,), = db("SELECT observation_profile FROM ingest.source_run WHERE run_id = %s", report.run_id)
    entry = profile["types"][""]
    assert entry["objects"] == 5 and entry["mapped"] == 5 and entry["fields"]["host"] == 5
