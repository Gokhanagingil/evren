"""Süreç kayıtları (E1.1, F4-02, ADR-0077): ServiceNow task deseninde kayıt açma (alanlar modelden, numara, öncelik, ilk
durum, etkilenen CI'lar, iş notu), liste ve ayrıntı (seçim ve başvurular adıyla), günlük (yalnız eklenir), doğrulama
hataları, yetki (Süreç uzmanı, Denetçi, CMDB okuyucusu) ve görülemeyen CI'ın adının yazılmaması. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client

AGENT = ("evren_itsm_agent",)


@pytest.fixture
def world():
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as o:
        grp = o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                        (uuid.uuid4().hex, f"Sunucu Ekibi {tag}")).fetchone()[0]
        user = o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s) RETURNING sys_id",
                         (uuid.uuid4().hex, f"ayse.{tag}", f"Ayşe {tag}")).fetchone()[0]
        ci = o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_computer', %s) RETURNING sys_id",
                       (f"rec-{tag}-web",)).fetchone()[0]
        other = o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_computer', %s) "
                          "RETURNING sys_id", (f"rec-{tag}-db",)).fetchone()[0]
    return {"tag": tag, "group": grp, "user": user, "ci": ci, "other": other}


def _create(c, cls, values, **extra):
    return c.post("/api/v1/records", json={"class": cls, "values": values, **extra}, headers=CSRF)


def test_open_incident_with_numbering_priority_and_journal(world):
    tag = world["tag"]
    with make_client(AGENT, f"surec-{tag}") as c:
        r = _create(c, "incident", {"short_description": f"Web yavaş {tag}", "impact": 1, "urgency": 2,
                                    "assignment_group": world["group"], "caller_id": world["user"],
                                    "cmdb_ci": world["ci"], "category": "software"},
                    cis=[world["other"]], work_note="İlk inceleme: yük dengeleyici")
        assert r.status_code == 201, r.text
        d = r.json()
        assert d["number"].startswith("INC") and len(d["number"]) == 10
        assert (d["state"], d["state_label"], d["active"]) == (1, "Yeni", True)
        assert (d["priority"], d["priority_label"]) == (2, "Yüksek")  # etki 1 × aciliyet 2
        f = {x["name"]: x for x in d["fields"]}
        assert f["assignment_group"]["display"] == f"Sunucu Ekibi {tag}" and f["caller_id"]["display"] == f"Ayşe {tag}"
        assert f["category"]["display"] == "Yazılım" and f["caller_id"]["inherited"] is False
        assert f["opened_by"]["display"] == f"dev:surec-{tag}"
        assert sorted(x["name"] for x in d["affected_cis"]) == [f"rec-{tag}-db", f"rec-{tag}-web"]
        assert [j["value"] for j in d["journal"]] == ["İlk inceleme: yük dengeleyici"]
        # Yorum eklenir; günlük yeniden eskiye
        j = c.post(f"/api/v1/records/{d['number']}/journal", json={"element": "comments", "value": "Bilgi verildi"},
                   headers=CSRF)
        assert j.status_code == 201 and [x["label"] for x in j.json()["journal"]] == ["Yorum", "İş notu"]
        assert c.post(f"/api/v1/records/{d['number']}/journal", json={"element": "comments", "value": "   "},
                      headers=CSRF).status_code == 422
        # Liste ve sayılar; arama
        listed = c.get("/api/v1/records", params={"class": "incident", "q": tag}).json()
        assert [i["number"] for i in listed["items"]] == [d["number"]]
        assert listed["items"][0]["cmdb_ci"]["name"] == f"rec-{tag}-web" and listed["can_write"] is True
        assert next(x for x in listed["classes"] if x["name"] == "incident")["open"] >= 1
        # Değişiklik talebi: ilk durum Yeni (-5), varsayılan öncelik 3 × 3 → 5
        chg = _create(c, "change_request", {"short_description": f"Yama {tag}", "type": "normal",
                                            "start_date": "2027-01-10T22:00:00+03:00", "parent": d["sys_id"]}).json()
        assert (chg["state"], chg["state_label"], chg["priority"]) == (-5, "Yeni", 5)
        assert chg["number"].startswith("CHG")
        child = c.get(f"/api/v1/records/{d['number']}").json()["children"]
        assert [x["number"] for x in child] == [chg["number"]]
        # Kapalı durumla açılan kayıt etkin değildir
        done = _create(c, "sc_task", {"short_description": f"Kurulum {tag}", "state": 3}).json()
        assert done["active"] is False and done["state_label"] == "Tamamlandı"
        # İlk aramada çözülen olay: çözüm kodu ve notu zorunlu, çözülme anı ve çözen yazılır (E1.2)
        solved = _create(c, "incident", {"short_description": f"VPN {tag}", "state": 6, "close_code": "Solution provided",
                                         "close_notes": "İstemci güncellendi"})
        assert solved.status_code == 201, solved.text
        sf = {x["name"]: x for x in solved.json()["fields"]}
        assert sf["close_notes"]["display"] == "İstemci güncellendi" and sf["close_code"]["display"] == "Çözüm sağlandı"
        assert sf["resolved_at"]["value"] and sf["resolved_by"]["value"] == "dev:surec-" + tag
        assert solved.json()["active"] is True and sf["closed_at"]["value"] is None
        # Kapanış notuyla kapalı açılış (göç 0074: API'nin close_notes INSERT yetkisi)
        closed = _create(c, "sc_task", {"short_description": f"Teslim {tag}", "state": 3, "close_notes": "Teslim edildi"})
        assert closed.status_code == 201, closed.text
        cf = {x["name"]: x for x in closed.json()["fields"]}
        assert cf["close_notes"]["display"] == "Teslim edildi" and cf["closed_at"]["value"] and not closed.json()["active"]


def test_validation_errors_are_listed_and_references_must_exist(world):
    with make_client(AGENT, "surec-hata") as c:
        bad = _create(c, "incident", {"short_description": "x", "parola": 1, "state": 99, "priority": 1,
                                      "work_notes": "x"})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "gecersiz_kayit"
        msgs = [x["hata"] for x in bad.json()["error"]["details"]]
        assert any("parola" in m for m in msgs) and any("priority: salt okunur" in m for m in msgs)
        assert _create(c, "task", {"short_description": "x"}).status_code == 422  # soyut sınıf
        assert _create(c, "incident", {}).json()["error"]["details"] == [{"hata": "short_description: zorunlu (Kısa açıklama)"}]
        missing = _create(c, "incident", {"short_description": "x", "assignment_group": "0" * 32})
        assert missing.status_code == 422 and "sys_user_group" in missing.text
        wrong = _create(c, "incident", {"short_description": "x", "problem_id": "1" * 32})
        assert wrong.status_code == 422 and "problem" in wrong.text
        assert c.post("/api/v1/records", json={"class": "incident", "values": {"short_description": "x"}}).status_code == 403
        assert c.get("/api/v1/records/inc001").status_code == 400
        assert c.get("/api/v1/records/INC9999999").status_code == 404
        assert c.get("/api/v1/records", params={"class": "cmdb_ci"}).status_code == 400


def test_roles_reader_sees_nothing_auditor_reads_only(world):
    with make_client(AGENT, "surec-yetki") as c:
        num = _create(c, "problem", {"short_description": f"Sık kesinti {world['tag']}", "known_error": True}).json()["number"]
    with make_client(("evren_reader",), "salt-okuyucu-kayit") as r:
        assert r.get("/api/v1/records").status_code == 403
        assert r.get(f"/api/v1/records/{num}").status_code == 403
        assert r.get("/api/v1/me").json()["can"]["task"] is False
    with make_client(("evren_auditor",), "denetci-kayit") as a:
        d = a.get(f"/api/v1/records/{num}").json()
        assert d["state_label"] == "Yeni" and d["can_write"] is False
        assert next(f for f in d["fields"] if f["name"] == "known_error")["display"] == "Evet"
        assert _create(a, "incident", {"short_description": "x"}).status_code == 403
        assert a.post(f"/api/v1/records/{num}/journal", json={"element": "work_notes", "value": "x"},
                      headers=CSRF).status_code == 403


def test_hidden_ci_name_is_not_shown(world):
    """CI okuma yetkisi olmayan ama kayıtları okuyabilen rol (sentetik test rolü): görülemeyen CI'ın adı listede ve
    ayrıntıda yazılmaz; kayıt yine görünür."""
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO iam.role (name, label_tr, description) VALUES ('evren_test_task_only', 'Test: yalnız kayıt', "
                  "'Sentetik test rolü') ON CONFLICT (name) DO NOTHING")
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, description)
                     SELECT 'evren_test_task_only', 'task', 'read', 'confidential', 'test'
                      WHERE NOT EXISTS (SELECT 1 FROM iam.permission WHERE role = 'evren_test_task_only'
                                          AND resource = 'task')""")
    with make_client(AGENT, "surec-gizli") as c:
        num = _create(c, "incident", {"short_description": f"Gizli CI {world['tag']}",
                                      "cmdb_ci": world["ci"]}).json()["number"]
    with make_client(("evren_test_task_only",), "yalniz-kayit") as t:
        row = t.get("/api/v1/records", params={"q": world["tag"]}).json()["items"][0]
        assert row["cmdb_ci"] == {"sys_id": None, "name": "Görülemeyen CI"}
        d = t.get(f"/api/v1/records/{num}").json()
        assert d["affected_cis"] == [] and d["affected_hidden"] == 1
        assert next(f for f in d["fields"] if f["name"] == "cmdb_ci")["display"] == "Görülemeyen CI"
        assert f"rec-{world['tag']}" not in str(d)
