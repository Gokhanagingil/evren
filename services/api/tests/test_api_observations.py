"""Kaynak verisi gezgini (V2, F1-51, F1-52, ADR-0106) — uçtan uca API.

* Yetki: yalnız ``observation/read`` (Konfigürasyon yöneticisi); okuyucu 403. Her erişim denetim izinde.
* Özet ve alan kapsamı çalışma profilinden (PostgreSQL; değer yok): eşleme dosyasıyla "alınıyor/alınmıyor", önceki tam
  çalışmaya göre sapma, artık gelmeyen alan.
* Kayıtlar gözlem deposundan (taklit OpenSearch): liste ve süzgeç, ayrıntıda CMDB karşılığı (okunabilen CI), neden CI
  değil (alma politikası, eşlenmemiş tür), kaynağın değeri ile golden record. Depo yoksa 503 ve özet bunu söyler.

Veriler sentetiktir; gerçek kaynak çıktısıyla kabul U10'da.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from evren_api import create_app
from evren_api.config import Settings
from evren_core.observation import ObservationPolicy, Observer, observation_id

from .conftest import make_client

DS = "BMC"
# Çalışmaların anı benzersiz ve güncel: aynı veritabanındaki başka sınamaların çalışmalarıyla karışmaz
T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=6, seconds=uuid.uuid4().int % 3000)


def _profile(objects: int, fields: dict[str, int], mapped: int | None = None) -> dict[str, Any]:
    return {"version": 1, "values": True, "types": {"Host": {
        "objects": objects, "mapped": objects if mapped is None else mapped, "fields": fields,
        "excluded": ["admin_password"], "classes": {"cmdb_ci_linux_server": objects}}}}


class FakeSearch:
    """Gözlem dizininin taklidi: terim süzgeçleri ve kimlikle okuma."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs

    def search(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        bool_q = (body.get("query") or {}).get("bool") or {}
        hits = self.docs
        for f in bool_q.get("filter") or []:
            (k, v), = f["term"].items()
            hits = [d for d in hits if d.get(k) == v]
        page = hits[body.get("from", 0):body.get("from", 0) + body.get("size", 10)]
        return {"hits": {"total": {"value": len(hits)}, "hits": [{"_source": d} for d in page]}}

    def get(self, index: str, doc_id: str) -> dict[str, Any] | None:
        return next((d for d in self.docs if d["id"] == doc_id), None)


@pytest.fixture(scope="module")
def world():
    tag = uuid.uuid4().hex[:6]
    runs = [uuid.uuid4(), uuid.uuid4()]
    with psycopg.connect(autocommit=True) as o:
        for rid, at, prof in ((runs[0], T0, _profile(100, {"name": 100, "serial": 95, "key": 100, "tags[*]": 100})),
                              (runs[1], T0 + timedelta(days=1),
                               _profile(100, {"name": 100, "serial": 40, "key": 100, "vendor_extra": 80}, mapped=98))):
            o.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                        observation_profile)
                         VALUES (%s, %s, 'snapshot', %s, %s, true, %s::jsonb)""",
                      (rid, DS, at, at + timedelta(minutes=5), json.dumps(prof)))
        ci = o.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, serial_number, operational_status)
                          VALUES ('cmdb_ci_linux_server', %s, %s, 1) RETURNING sys_id""",
                       (f"gozlem-{tag}", f"SN-{tag}")).fetchone()[0]
        o.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash)
                     VALUES (%s, %s, 'cmdb_ci_linux_server', 'x'), (%s, %s, 'cmdb_ci_linux_server', 'y')""",
                  (DS, f"k-{tag}", DS, f"h-{tag}"))
        o.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                     VALUES (%s, %s, %s, 'rule', 'sinama')""", (DS, f"k-{tag}", ci))
        o.execute("""INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action,
                                                        reason)
                     VALUES (%s, %s, 'cmdb_ci_linux_server', 'sinama-kurali', 'Sınama kuralı', 'exclude',
                             'Sınama için alınmayan kayıt.')""", (DS, f"h-{tag}"))
    obs = Observer(ObservationPolicy(), DS, runs[1], values=True)

    class Rec:
        def __init__(self, key: str) -> None:
            self.source_key, self.class_hint = key, "cmdb_ci_linux_server"
    now = datetime.now(UTC)
    linked = obs.observe({"_kind": "Host", "key": f"k-{tag}", "name": f"gozlem-{tag}", "serial": f"SN-{tag}-YENI",
                          "vendor_extra": "x"}, [Rec(f"k-{tag}")], now)
    held = obs.observe({"_kind": "Host", "key": f"h-{tag}", "name": f"tutulan-{tag}"}, [Rec(f"h-{tag}")], now)
    unmapped = obs.observe({"_kind": "Printer", "key": f"p-{tag}", "name": "yazici"}, [], now)
    docs = [{**d, "first_seen": now.isoformat(), "last_seen": now.isoformat()} for d in (linked, held, unmapped)]
    yield {"tag": tag, "ci": ci, "runs": runs, "docs": docs}
    with psycopg.connect(autocommit=True) as o:
        o.execute("DELETE FROM ingest.admission_hold WHERE data_source = %s AND source_key = %s", (DS, f"h-{tag}"))
        o.execute("DELETE FROM ingest.identity_link WHERE data_source = %s AND source_key = %s", (DS, f"k-{tag}"))
        o.execute("DELETE FROM ingest.source_record WHERE data_source = %s AND source_key = ANY(%s)",
                  (DS, [f"k-{tag}", f"h-{tag}"]))
        o.execute("DELETE FROM ingest.source_run WHERE run_id = ANY(%s)", (runs,))
        o.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))


def manager(search: Any = None) -> TestClient:
    env = {"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_config_manager", "EVREN_DEV_USER": "gozlem-yonetici",
           "EVREN_DB_POOL_SIZE": "2", "EVREN_ENABLE_HANDOVER": "all"}
    return TestClient(create_app(Settings.from_env(env), search_client=search))


def test_only_observation_readers_get_in_and_every_access_is_audited(world):
    with make_client(("evren_reader", "evren_data_steward"), "gozlem-okuyucu") as c:
        assert c.get("/api/v1/observations").status_code == 403
        assert c.get("/api/v1/me").json()["can"]["observation"] is False
    with manager() as c:
        assert c.get("/api/v1/me").json()["can"]["observation"] is True
        assert c.get("/api/v1/observations").status_code == 200
        assert c.get("/api/v1/observations/fields", params={"data_source": DS, "type": "Host"}).status_code == 200
    with psycopg.connect(autocommit=True) as o:
        views = [r[0] for r in o.execute(
            """SELECT detail->>'view' FROM audit.security_event WHERE action = 'observation_read'
                AND principal = 'dev:gozlem-yonetici' ORDER BY at DESC, id DESC LIMIT 2""").fetchall()]
    assert set(views) == {"summary", "fields"}


def test_summary_and_field_coverage_come_from_profiles_with_drift(world):
    with manager() as c:
        s = c.get("/api/v1/observations").json()
        assert s["store"]["available"] is False and "OpenSearch" in s["store"]["note"]
        assert s["policy"]["retention_days"] == 60 and "password" in s["policy"]["base"]["fields"]
        bmc = next(x for x in s["sources"] if x["data_source"] == DS)
        host = next(t for t in bmc["types"] if t["type"] == "Host")
        assert host["objects"] == 100 and host["unmapped"] == 2 and host["drift"] == 2 and bmc["drift"] == 2
        assert bmc["run"]["run_id"] == str(world["runs"][1])
        f = c.get("/api/v1/observations/fields", params={"data_source": DS, "type": "Host"}).json()
        rows = {r["path"]: r for r in f["rows"]}
        assert rows["name"]["status"] == "used" and "name" in rows["name"]["targets"]
        assert rows["vendor_extra"]["status"] == "unused" and rows["vendor_extra"]["before_pct"] == 0.0
        assert rows["serial"]["pct"] == 40.0 and rows["serial"]["before_pct"] == 95.0 and rows["serial"]["drift"]
        assert rows["tags[*]"]["count"] == 0 and rows["tags[*]"]["status_label"] == "Artık gelmiyor"
        assert f["counts"]["unused"] >= 1 and f["drift"] == 2 and f["previous"]["run_id"] == str(world["runs"][0])
        assert c.get("/api/v1/observations/fields", params={"data_source": DS, "type": "Yok"}).status_code == 404
        assert c.get("/api/v1/observations/fields", params={"data_source": "Bilinmeyen", "type": ""}).status_code == 404
        # Gözlem deposu yokken kayıtlar 503 (özet ve alan kapsamı çalışır)
        r = c.get("/api/v1/observations/records", params={"data_source": DS})
        assert r.status_code == 503 and r.json()["error"]["code"] == "gozlem_deposu_yok"


def test_records_and_detail_show_counterpart_reason_and_golden_value(world):
    tag, docs = world["tag"], world["docs"]
    with manager(FakeSearch(docs)) as c:
        listed = c.get("/api/v1/observations/records", params={"data_source": DS, "type": "Host"}).json()
        assert listed["total"] == 2 and {i["key"] for i in listed["items"]} == {f"k-{tag}", f"h-{tag}"}
        unm = c.get("/api/v1/observations/records", params={"data_source": DS, "mapped": "false"}).json()
        assert [i["key"] for i in unm["items"]] == [f"p-{tag}"]
        d = c.get(f"/api/v1/observations/records/{docs[0]['id']}").json()
        assert [x["sys_id"] for x in d["cis"]] == [world["ci"]] and d["why"] == []
        serial = next(x for x in d["fields"] if x["path"] == "serial")
        assert serial["value"] == f"SN-{tag}-YENI" and serial["golden"] == f"SN-{tag}" and serial["attribute"]
        extra = next(x for x in d["fields"] if x["path"] == "vendor_extra")
        assert extra["targets"] == [] and extra["golden"] is None
        held = c.get(f"/api/v1/observations/records/{docs[1]['id']}").json()
        assert held["cis"] == [] and held["why"][0]["kind"] == "admission" and "Sınama kuralı" in held["why"][0]["text"]
        printer = c.get(f"/api/v1/observations/records/{docs[2]['id']}").json()
        assert [w["kind"] for w in printer["why"]] == ["unmapped"]
        assert c.get("/api/v1/observations/records/" + "0" * 32).status_code == 404
        assert c.get("/api/v1/observations/records/kotu-kimlik").status_code == 404
        assert observation_id(DS, "Host", f"k-{tag}") == docs[0]["id"]
