"""Süreç uygulaması (E1.2, F4-06, ADR-0078): form metadata'dan, kayıt güncelleme (okunan sürümle eşzamanlılık denetimi),
izinli durum geçişleri (türe göre, onaylı, yeniden açma), duruma girerken zorunlu alanlar, çözülme ve kapanış damgaları,
kapalı kaydın korunması, olumsuz senaryolar ve yetki. Veriler sentetiktir."""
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
                        (uuid.uuid4().hex, f"Ağ Ekibi {tag}")).fetchone()[0]
        ci = o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_computer', %s) RETURNING sys_id",
                       (f"proc-{tag}-app",)).fetchone()[0]
    return {"tag": tag, "group": grp, "ci": ci}


def _create(c, cls, values, **extra):
    r = c.post("/api/v1/records", json={"class": cls, "values": values, **extra}, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


def _patch(c, rec, values, **extra):
    return c.patch(f"/api/v1/records/{rec['number']}", json={"values": values, "mod_count": rec["mod_count"], **extra},
                   headers=CSRF)


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _f(rec):
    return {x["name"]: x for x in rec["fields"]}


def test_form_comes_from_metadata():
    with make_client(AGENT, "surec-form") as c:
        f = c.get("/api/v1/record-forms/incident").json()
        assert [s["title"] for s in f["sections"]] == ["Bildirim", "Açıklama", "Durum ve atama", "İlişkili kayıtlar", "Çözüm"]
        spec = {x["name"]: x for s in f["sections"] for x in s["fields"]}
        assert spec["short_description"]["mandatory"] and spec["resolved_at"]["read_only"]
        assert {"value": "software", "label": "Yazılım"} in spec["category"]["choices"]
        assert spec["caller_id"]["reference"] == "sys_user" and spec["description"]["multiline"]
        assert [s["value"] for s in spec["state"]["choices"]] == [1, 2, 3, 6, 7, 8]
        assert f["initial_state"] == 1 and f["create_states"] == [1, 2, 3, 6, 8]
        resolved = next(s for s in f["states"] if s["value"] == 6)
        assert [x["name"] for x in resolved["requires"]] == ["close_code", "close_notes"]
        chg = c.get("/api/v1/record-forms/change_request").json()
        assert chg["create_states"] == [-5, 4] and chg["sections"][0]["fields"][0]["name"] == "type"
        assert [s["title"] for s in chg["sections"]] == ["Değişiklik", "Durum, risk ve atama", "Planlama", "Zamanlama",
                                                         "Kapanış"]
        assert c.get("/api/v1/record-forms/task").status_code == 404  # soyut sınıf
        assert c.get("/api/v1/record-forms/cmdb_ci").status_code == 404
    with make_client(("evren_reader",), "okuyucu-form") as r:
        assert r.get("/api/v1/record-forms/incident").status_code == 403


def test_incident_lifecycle_resolve_reopen_close(world):
    tag = world["tag"]
    with make_client(AGENT, f"surec-yasam-{tag}") as c:
        rec = _create(c, "incident", {"short_description": f"Yavaşlık {tag}"})
        assert [m["label"] for m in rec["moves"]] == ["Üzerinde çalışılıyor", "Beklemede", "Çözüldü", "İptal edildi"]
        assert rec["editable"] and rec["form"][0]["title"] == "Bildirim"
        # Atama ve etki: öncelik yeniden hesaplanır, sürüm artar, iş notu eklenir
        rec2 = _ok(_patch(c, rec, {"assignment_group": world["group"], "impact": "1", "urgency": "1", "state": 2},
                          work_note="Ekibe atandı"))
        assert (rec2["priority"], rec2["state_label"], rec2["mod_count"]) == (1, "Üzerinde çalışılıyor", rec["mod_count"] + 1)
        assert rec2["changed"] == ["assignment_group", "impact", "priority", "state", "urgency"]
        assert rec2["journal"][0]["value"] == "Ekibe atandı"
        # Eski sürümle yazma: 409, başkasının değişikliği ezilmez
        stale = _patch(c, rec, {"short_description": "ezme"})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "kayit_degisti"
        # Çözüm kodu ve notu olmadan çözülmez; Beklemede için neden gerekir
        bad = _patch(c, rec2, {"state": 6})
        assert bad.status_code == 422 and "close_code" in bad.text and "close_notes" in bad.text
        assert "hold_reason" in _patch(c, rec2, {"state": 3}).text
        res = _ok(_patch(c, rec2, {"state": 6, "close_code": "Workaround provided", "close_notes": "Önbellek temizlendi"}))
        f = _f(res)
        assert f["resolved_at"]["value"] and f["resolved_by"]["value"] == f"dev:surec-yasam-{tag}" and res["active"]
        assert [(m["label"], m["reopen"]) for m in res["moves"]] == [("Üzerinde çalışılıyor", True), ("Kapandı", False)]
        # Yeniden açma: çözülme bilgisi temizlenir, sayaç artar
        back = _ok(_patch(c, res, {"state": 2}))
        f = _f(back)
        assert f["resolved_at"]["value"] is None and f["reopen_count"]["value"] == 1
        assert back["transition"] == {"state": 2, "label": "Üzerinde çalışılıyor", "reopen": True}
        res2 = _ok(_patch(c, back, {"state": 6}))  # kod ve not yeniden açmada korunur
        closed = _ok(_patch(c, res2, {"state": 7}))
        assert not closed["active"] and _f(closed)["closed_at"]["value"] and closed["moves"] == []
        assert not closed["editable"]
        # Kapalı kayıt değişmez; kapanan olay yeniden açılamaz
        locked = _patch(c, closed, {"short_description": "değişmez"})
        assert locked.status_code == 409 and locked.json()["error"]["code"] == "kapali_kayit"
        assert _patch(c, closed, {"state": 2}).status_code == 422
        listed = c.get("/api/v1/records", params={"q": tag, "view": "active"}).json()["items"]
        assert closed["number"] not in [i["number"] for i in listed]


def test_change_follows_type_and_approval_gate(world):
    tag = world["tag"]
    with make_client(AGENT, f"surec-chg-{tag}") as c:
        normal = _create(c, "change_request", {"short_description": f"Normal {tag}", "type": "normal"})
        jump = _patch(c, normal, {"state": -3})
        assert jump.status_code == 422 and "izinli: 'Değerlendirme', 'İptal edildi'" in jump.text
        assess = _ok(_patch(c, normal, {"state": -4}))
        auth = _ok(_patch(c, assess, {"state": -3}))
        gate = _patch(c, auth, {"state": -2})
        assert gate.status_code == 409 and gate.json()["error"]["code"] == "onay_gerekli"
        assert next(m for m in auth["moves"] if m["state"] == -2)["approval"] is True
        back = _ok(_patch(c, auth, {"state": -5}))  # Yeni'ye dönüş
        cancelled = _ok(_patch(c, back, {"state": 4}))
        assert not cancelled["active"] and cancelled["state_label"] == "İptal edildi"
        # Standart değişiklik önceden onaylı: doğrudan Planlandı'da açılabilir; Gözden geçirmede iptal yok
        std = _create(c, "change_request", {"short_description": f"Standart {tag}", "type": "standard", "state": -2,
                                            "cmdb_ci": world["ci"]})
        impl = _ok(_patch(c, std, {"state": -1, "work_start": "2026-12-02T22:00:00+03:00"}))
        review = _ok(_patch(c, impl, {"state": 0, "work_end": "2026-12-02T23:00:00+03:00"}))
        assert _patch(c, review, {"state": 4}).status_code == 422
        assert "close_code" in _patch(c, review, {"state": 3}).text
        done = _ok(_patch(c, review, {"state": 3, "close_code": "successful", "close_notes": "Sorunsuz"}))
        assert _f(done)["close_code"]["display"] == "Başarılı" and not done["active"]
        # Normal değişiklik Planlandı'da açılamaz (onayı atlamak olurdu)
        r = c.post("/api/v1/records", json={"class": "change_request", "values": {"short_description": "x", "type": "normal",
                                                                                 "state": -2}}, headers=CSRF)
        assert r.status_code == 422 and "açılamaz" in r.text


def test_problem_closed_then_reanalysed(world):
    with make_client(AGENT, "surec-prb") as c:
        prb = _create(c, "problem", {"short_description": f"Tekrarlayan kesinti {world['tag']}"})
        assert "resolution_code" in _patch(c, prb, {"state": 107}).text
        dup = _ok(_patch(c, prb, {"state": 107, "resolution_code": "duplicate"}))
        assert not dup["active"]
        again = _ok(_patch(c, dup, {"state": 103}))
        assert again["active"] and _f(again)["closed_at"]["value"] is None and again["transition"]["reopen"]
        fix = _ok(_patch(c, again, {"state": 104, "cause_notes": "Bellek sızıntısı"}))
        solved = _ok(_patch(c, fix, {"state": 106, "resolution_code": "fix_applied"}))
        assert _f(solved)["resolved_at"]["value"] and _f(solved)["resolution_code"]["display"] == "Çözüm uygulandı"


def test_update_validation_references_and_permissions(world):
    tag = world["tag"]
    with make_client(AGENT, f"surec-hata-{tag}") as c:
        rec = _create(c, "sc_task", {"short_description": f"Kurulum {tag}"})
        for values, frag in [({"parola": "x"}, "böyle bir alan yok"), ({"priority": 1}, "salt okunur"),
                             ({"short_description": ""}, "zorunlu"), ({"parent": rec["sys_id"]}, "kendisini gösteremez"),
                             ({"assignment_group": "0" * 32}, "sys_user_group"), ({"state": 99}, "durumlarından")]:
            r = _patch(c, rec, values)
            assert r.status_code == 422 and frag in r.text, (values, r.text)
        same = _patch(c, rec, {"short_description": f"Kurulum {tag}"})
        assert same.status_code == 422 and same.json()["error"]["code"] == "degisiklik_yok"
        assert c.patch(f"/api/v1/records/{rec['number']}", json={"values": {"description": "x"},
                                                                 "mod_count": rec["mod_count"]}).status_code == 403
        assert c.patch("/api/v1/records/SCTASK9999999", json={"values": {"description": "x"}, "mod_count": 0},
                       headers=CSRF).status_code == 404
        assert c.patch(f"/api/v1/records/{rec['number']}", json={"values": {}, "mod_count": -1},
                       headers=CSRF).status_code == 422
        # CI değişince etkilenen CI'lara eklenir
        upd = _ok(_patch(c, rec, {"cmdb_ci": world["ci"], "description": "Ayrıntı"}))
        assert [x["name"] for x in upd["affected_cis"]] == [f"proc-{tag}-app"]
    with make_client(("evren_auditor",), "denetci-guncelleme") as a:
        d = a.get(f"/api/v1/records/{rec['number']}").json()
        assert d["moves"] == [] and d["editable"] is False
        assert a.patch(f"/api/v1/records/{rec['number']}", json={"values": {"description": "y"}, "mod_count": d["mod_count"]},
                       headers=CSRF).status_code == 403
