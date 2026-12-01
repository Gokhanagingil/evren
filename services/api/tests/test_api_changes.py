"""Değişiklik zekâsı (Z1.1, F3-06, ADR-0065) — uçtan uca.

* Risk düzeyi ve gerekçesi: en kritik hizmet (uygulama üzerinden), aynı CI'da çakışan değişiklik, yakın geçmişte
  yetkisiz değişiklik, bayat CI, hizmet bağı olmayan CI, dondurma dönemi, standart tür.
* Planlanan ↔ gözlenen: planlı CI'da onaylı gözlem ve planda olmayan komşu CI'da pencere içinde yetkisiz değişiklik.
* Taslak değişikliğin riski (self-service, MCP) ve "ne değişti?".
* Olumsuz: Talep eden rolü yalnız kendi CI'larının değişikliklerini görür; görülemeyen CI'ın, hizmetin ve çakışan
  kaydın adı sızmaz; izinsiz rol 403; geçersiz numara, pencere ve CI 400; olmayan kayıt 404.

Veriler sentetiktir; ServiceNow değişiklik süreciyle canlı kabul sayılmaz (U10).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from .conftest import make_client

NOW = datetime.now(UTC)
TOMORROW = (NOW + timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)


def owner():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module")
def world():
    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("user", "srv1", "srv2", "srv3", "nb", "app", "svc")}
    with owner() as o:
        o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s)",
                  (ids["user"], f"{tag}.sahip", "Değişiklik Sahibi"))
        cis = [("srv1", "cmdb_ci_linux_server", {"owned_by": ids["user"]}, NOW),
               ("srv2", "cmdb_ci_linux_server", {"owned_by": None}, NOW - timedelta(days=60)),
               ("srv3", "cmdb_ci_linux_server", {}, NOW), ("nb", "cmdb_ci_linux_server", {}, NOW),
               ("app", "cmdb_ci_appl", {}, NOW), ("svc", "cmdb_ci_service", {}, NOW)]
        for key, cls, extra, seen in cis:
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, owned_by, used_for, last_discovered,
                                                   class_attributes) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                      (ids[key], cls, f"{tag}-{key}", extra.get("owned_by"), "Production" if key == "svc" else None,
                       seen, json.dumps({"busines_criticality": "1 - most critical"} if key == "svc" else {})))
        for parent, child, rel in (("app", "srv1", "Runs on::Runs"), ("app", "srv3", "Runs on::Runs"),
                                   ("svc", "app", "Depends on::Used by"), ("srv1", "nb", "Depends on::Used by")):
            o.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                         SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = %s""", (ids[parent], ids[child], rel))
        last_week = NOW - timedelta(days=7)
        freeze_day = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
        changes = {
            "A": ("normal", "scheduled", "approved", TOMORROW, TOMORROW + timedelta(hours=2), None, None, "srv1"),
            "B": ("normal", "scheduled", "approved", TOMORROW + timedelta(hours=1), TOMORROW + timedelta(hours=3),
                  None, None, "srv1"),
            "C": ("standard", "scheduled", "not_required", TOMORROW, TOMORROW + timedelta(hours=1), None, None, "srv2"),
            "D": ("normal", "closed", "approved", last_week, last_week + timedelta(hours=2), last_week,
                  last_week + timedelta(hours=2), "srv1"),
            "E": ("normal", "scheduled", "approved", freeze_day, freeze_day + timedelta(hours=1), None, None, "srv2"),
            "G": ("normal", "scheduled", "approved", TOMORROW, TOMORROW + timedelta(hours=1), None, None, "srv3"),
            "H": ("normal", "implement", "approved", NOW - timedelta(hours=2), NOW + timedelta(hours=1),
                  NOW - timedelta(hours=2), None, "srv1"),
        }
        for k, (typ, st, ap, sd, ed, ws, we, ci) in changes.items():
            sid = uuid.uuid4().hex
            ids[f"chg_{k}"] = sid
            o.execute("""INSERT INTO ref.sn_change_request (sys_id, number, short_description, type, state, approval,
                                                            start_date, end_date, work_start, work_end, cmdb_ci,
                                                            sys_updated_on)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())""",
                      (sid, f"CHG{tag}{k}", f"{tag} değişiklik {k}", typ, st, ap, sd, ed, ws, we, ids[ci]))
        # D'de srv1 onaylı değişti; komşu nb'de pencere içinde yetkisiz değişiklik; srv1'de son 90 günde 2 yetkisiz
        for ci, attr, at, verdict, num in (
                ("srv1", "ram", last_week + timedelta(minutes=30), "authorized", f"CHG{tag}D"),
                ("nb", "os_version", last_week + timedelta(minutes=40), "unauthorized", None),
                ("srv1", "cpu_count", NOW - timedelta(hours=5), "unauthorized", None)):
            o.execute("""INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                                                           data_source, observed_at, verdict, change_number)
                         VALUES (%s, 'cmdb_ci_linux_server', %s, '"1"', '"2"', 'BMC', %s, %s, %s)""",
                      (ids[ci], attr, at, verdict, num))
        for days in (10, 20):
            o.execute("""INSERT INTO insight.anomaly (kind, severity, ci_sys_id, detected_at, explanation)
                         VALUES ('unauthorized_change', 'high', %s, %s, 'test')""", (ids["srv1"], NOW - timedelta(days=days)))
    ids["tag"] = tag
    return ids


def items(client, tag, view="upcoming"):
    r = client.get("/api/v1/changes", params={"view": view, "q": tag})
    assert r.status_code == 200, r.text
    return {i["number"].removeprefix(f"CHG{tag}"): i for i in r.json()["items"]}, r.json()


def test_upcoming_changes_carry_a_reasoned_risk_level(world):
    tag = world["tag"]
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        got, body = items(c, tag)
    assert set(got) >= {"A", "B", "C", "E", "G", "H"} and "D" not in got
    assert got["A"]["risk"]["level"] == "high" and got["A"]["collisions"] >= 1
    assert "en kritiği" in got["A"]["risk"]["text"] and f"{tag}-svc" in got["A"]["risk"]["text"]
    assert got["C"]["risk"]["level"] == "medium"          # standart (−1) ama bayat CI tabanı orta
    assert got["E"]["risk"]["level"] == "high" and got["E"]["freeze"] is True
    assert body["policy"]["freeze"][0]["name"] == "Yıl sonu dondurması"


def test_change_detail_lists_factors_services_and_collisions(world):
    tag = world["tag"]
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        d = c.get(f"/api/v1/changes/CHG{tag}A").json()
        c_detail = c.get(f"/api/v1/changes/CHG{tag}C").json()
    keys = [f["key"] for f in d["risk"]["factors"]]
    assert keys[:1] == ["impact"] and "collision" in keys and "history" in keys
    assert [s["name"] for s in d["services"]] == [f"{tag}-svc"] and d["services"][0]["production"] is True
    assert {(x["number"], x["reason"]) for x in d["collisions"]} >= {(f"CHG{tag}B", "ci"), (f"CHG{tag}G", "service")}
    assert d["verification"]["status"] == "not_started"
    ck = [f["key"] for f in c_detail["risk"]["factors"]]
    assert ck == ["impact", "type", "stale"] and "hizmet bağı eksik" in c_detail["risk"]["factors"][0]["text"]


def test_recent_change_verification_finds_unplanned_neighbour_change(world):
    tag = world["tag"]
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        got, body = items(c, tag, "recent")
        d = c.get(f"/api/v1/changes/CHG{tag}D").json()
    assert got["D"]["verification"]["status"] == "unplanned" and body["counts"]["unplanned"] >= 1
    v = d["verification"]
    assert v["planned_observed"] == [f"{tag}-srv1"] and v["unplanned"] == [f"{tag}-nb"]
    assert {(o["ci"]["name"], o["planned"]) for o in d["observations"]} == {(f"{tag}-srv1", True), (f"{tag}-nb", False)}


def test_draft_risk_for_a_change_that_has_no_record_yet(world):
    start = TOMORROW.isoformat()
    end = (TOMORROW + timedelta(hours=1)).isoformat()
    with make_client(("evren_requester",), f"{world['tag']}.sahip") as c:
        ok = c.get("/api/v1/change-risk", params={"ci": world["srv1"], "start": start, "end": end, "type": "emergency"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["risk"]["level"] == "high" and any(f["key"] == "type" for f in ok.json()["risk"]["factors"])
        assert c.get("/api/v1/change-risk", params={"ci": world["srv3"]}).status_code == 403   # sahibi değil
        assert c.get("/api/v1/change-risk").status_code == 400
        assert c.get("/api/v1/change-risk", params={"ci": world["srv1"], "start": start}).status_code == 400
        assert c.get("/api/v1/change-risk", params={"ci": "x"}).status_code == 400
        nowin = c.get("/api/v1/change-risk", params={"ci": world["srv1"], "type": "standard"}).json()
    assert any(f["key"] == "window" for f in nowin["risk"]["factors"])


def test_requester_sees_only_changes_on_own_cis_and_no_hidden_names(world):
    tag = world["tag"]
    with make_client(("evren_requester",), f"{tag}.sahip") as c:
        got, _ = items(c, tag)
        a = c.get(f"/api/v1/changes/CHG{tag}A").json()
        hidden = c.get(f"/api/v1/changes/CHG{tag}C")
        d = c.get(f"/api/v1/changes/CHG{tag}D").json()
    assert set(got) == {"A", "B", "H"}                          # srv2 ve srv3 kişinin değil
    assert hidden.status_code == 404
    assert a["risk"]["level"] == "high"                         # gizli uygulama katmanı riski düşürmez
    blob = json.dumps(a)
    assert f"CHG{tag}G" not in blob and f"{tag}-app" not in blob and f"{tag}-srv3" not in blob
    assert any(x["number"] == "görme yetkiniz dışındaki bir değişiklik" and not x["visible"] for x in a["collisions"])
    assert d["verification"]["unplanned"] == [] and d["verification"]["unplanned_hidden"] == 1
    assert f"{tag}-nb" not in json.dumps(d)


def test_what_changed_around_a_ci(world):
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        r = c.get(f"/api/v1/ci/{world['app']}/recent-changes", params={"hours": 24})
        assert r.status_code == 200, r.text
        bad = c.get(f"/api/v1/ci/{world['app']}/recent-changes", params={"hours": 0})
    body = r.json()
    kinds = {(e["kind"], (e.get("ci") or {}).get("name")) for e in body["events"]}
    assert ("observed", f"{world['tag']}-srv1") in kinds and ("change", f"{world['tag']}-srv1") in kinds
    assert "1 gözlenen değişiklik (1 yetkisiz) ve 1 değişiklik kaydı" in body["summary"]
    assert bad.status_code == 422


def test_what_changed_works_for_a_ci_not_yet_pushed_to_servicenow(world):
    """Önizlemede bulundu: replika eşlemesinde ServiceNow sys_id'si henüz boş olan CI'da "ne değişti?" 500 dönüyordu."""
    with owner() as o:
        o.execute("INSERT INTO sync.sn_ci_map (evren_sys_id, state) VALUES (%s, 'pending_push') ON CONFLICT DO NOTHING",
                  (world["srv3"],))
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        r = c.get(f"/api/v1/ci/{world['srv3']}/recent-changes")
    assert r.status_code == 200, r.text


def test_negative_paths(world):
    role = f"degisiklik_yetkisiz_{world['tag']}"
    with owner() as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
    with make_client((role,), "degisiklik-yetkisiz") as c:
        assert c.get("/api/v1/changes").status_code == 403
    with make_client(("evren_reader",), "degisiklik-okur") as c:
        assert c.get("/api/v1/changes/CHG'1").status_code == 400
        assert c.get("/api/v1/changes/CHG0000000NOPE").status_code == 404
        assert c.get("/api/v1/changes", params={"view": "all"}).status_code == 422
