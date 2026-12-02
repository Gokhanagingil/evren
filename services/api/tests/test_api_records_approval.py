"""Onay akışı (E1.3, F4-06, ADR-0079): değişiklik Yetkilendirme'ye girince risk düzeyine göre onay istenir (Z1.3 onay
kuralı), onaylayan grup başına satır; grubun üyesi karar verir; dört göz (kaydı açan, onaya gönderen, atanan); ret
gerekçesi zorunlu, kayıt Yeni'ye döner; hepsi onaylanınca Planlandı; Yeni'ye dönüşte bekleyen onaylar iptal; onay
gerekmeyince kayıt kendiliğinden ilerler; onay kutusu; yetki. Veriler sentetiktir."""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import psycopg

from .conftest import CSRF, make_client

AGENT = ("evren_itsm_agent",)
APPROVER = ("evren_approver",)


def _create(c, values):
    r = c.post("/api/v1/records", json={"class": "change_request", "values": values}, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


def _patch(c, rec, values):
    r = c.patch(f"/api/v1/records/{rec['number']}", json={"values": values, "mod_count": rec["mod_count"]}, headers=CSRF)
    assert r.status_code == 200, r.text
    return r.json()


def _to_authorize(c, short):
    rec = _create(c, {"short_description": short, "type": "normal"})
    return _patch(c, _patch(c, rec, {"state": -4}), {"state": -3})


def _decide(c, rec, line, decision, comments=None):
    return c.post(f"/api/v1/records/{rec['number']}/approvals/{line}", json={"decision": decision, "comments": comments},
                  headers=CSRF)


def _publish(changes, note):
    with make_client(("evren_policy_manager",), f"onay-pol-h-{uuid.uuid4().hex[:4]}") as prep, \
            make_client(("evren_policy_manager",), f"onay-pol-o-{uuid.uuid4().hex[:4]}") as appr:
        r = prep.post("/api/v1/schema/change-sets", json={"name": note, "description": "E1.3 testi", "changes": changes,
                                                          "idempotency_key": f"onay-{uuid.uuid4().hex}"}, headers=CSRF)
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        assert prep.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{sid}/approve", json={"note": note}, headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF).status_code == 200
        return sid


def _revert(sid):
    with make_client(("evren_policy_manager",), f"onay-pol-rh-{uuid.uuid4().hex[:4]}") as prep, \
            make_client(("evren_policy_manager",), f"onay-pol-ro-{uuid.uuid4().hex[:4]}") as appr:
        rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": f"onay-rv-{sid[:8]}"},
                       headers=CSRF)
        assert rv.status_code == 201, rv.text
        rid = rv.json()["id"]
        assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu"},
                         headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200


@contextmanager
def _approval_policy(medium):
    sid = _publish([{"op": "set_policy", "table": "change_risk", "element": "approval",
                     "payload": {"value": {"low": {"required": False}, "medium": medium, "high": {"required": True},
                                           "preapproved_types": ["standard"]}}}], "E1.3 onay kuralı")
    try:
        yield
    finally:
        _revert(sid)


def _people(tag):
    """İki onay grubu, birer üye; ayrıca grup 1'e üye bir süreç uzmanı (kaydı açan)."""
    with psycopg.connect(autocommit=True) as o:
        def group(name):
            return o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                             (uuid.uuid4().hex, name)).fetchone()[0]

        def user(name, *groups):
            sid = o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s) RETURNING sys_id",
                            (uuid.uuid4().hex, name, name)).fetchone()[0]
            for g in groups:
                o.execute('INSERT INTO ref.sys_user_grmember ("group", "user") VALUES (%s, %s)', (g, sid))
            return sid
        g1, g2 = group(f"CAB {tag}"), group(f"Güvenlik {tag}")
        return {"g1": g1, "g2": g2, "a1": user(f"onay1-{tag}", g1), "a2": user(f"onay2-{tag}", g2),
                "agent": user(f"acan-{tag}", g1)}


def test_role_based_approval_moves_change_to_scheduled():
    """Politikada grup yokken satır Onaylayıcı rolüne açıktır; onay gelince kayıt Planlandı'ya geçer."""
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"surec-onay-{tag}") as c, make_client(APPROVER, f"onaylayici-{tag}") as a:
        rec = _to_authorize(c, f"Yama {tag}")
        assert rec["state_label"] == "Yetkilendirme" and len(rec["approvals"]) == 1
        line = rec["approvals"][0]
        assert (line["group"], line["state"], line["state_tr"], line["level"]) == ("Onaylayıcı rolü", "requested",
                                                                                  "Bekliyor", "medium")
        assert "onay gerekir" in line["reason"] and line["can_decide"] is False  # süreç uzmanının onay yetkisi yok
        assert next(m for m in rec["moves"] if m["state"] == -2)["approval"] is True
        assert rec["journal"][0]["value"].startswith("Onay istendi.")
        assert _decide(c, rec, line["sys_id"], "approve").status_code == 403
        assert c.patch(f"/api/v1/records/{rec['number']}", json={"values": {"state": -2}, "mod_count": rec["mod_count"]},
                       headers=CSRF).json()["error"]["code"] == "onay_gerekli"
        inbox = a.get("/api/v1/approvals").json()
        assert rec["number"] in [i["number"] for i in inbox["items"]] and inbox["can_decide"] is True
        seen = a.get(f"/api/v1/records/{rec['number']}").json()
        assert seen["approvals"][0]["can_decide"] is True
        r = _decide(a, rec, line["sys_id"], "approve", "Bakım penceresi uygun")
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["state_label"] == "Planlandı" and done["decision"]["record_approval"] == "approved"
        f = {x["name"]: x for x in done["fields"]}
        assert f["approval"]["display"] == "Onaylandı"
        assert done["approvals"][0]["state"] == "approved" and done["approvals"][0]["comments"] == "Bakım penceresi uygun"
        assert done["approvals"][0]["approver"] == f"dev:onaylayici-{tag}"
        assert any("Bütün onaylar tamam" in j["value"] for j in done["journal"])
        again = _decide(a, done, line["sys_id"], "approve")
        assert again.status_code == 409 and again.json()["error"]["code"] == "karar_verilmis"
        assert rec["number"] not in [i["number"] for i in a.get("/api/v1/approvals").json()["items"]]
        assert rec["number"] in [i["number"] for i in a.get("/api/v1/approvals", params={"view": "decided"}).json()["items"]]


def test_group_approval_four_eyes_rejection_resubmit_and_revert():
    tag = uuid.uuid4().hex[:6]
    p = _people(tag)
    with _approval_policy({"required": True, "groups": [p["g1"], p["g2"]]}), \
            make_client((*AGENT, *APPROVER), f"acan-{tag}") as c, \
            make_client(APPROVER, f"onay1-{tag}") as a1, make_client(APPROVER, f"onay2-{tag}") as a2:
        rec = _to_authorize(c, f"Güvenlik duvarı kuralı {tag}")
        lines = {x["group"]: x for x in rec["approvals"]}
        assert sorted(lines) == [f"CAB {tag}", f"Güvenlik {tag}"] and all(x["iteration"] == 1 for x in lines.values())
        cab, sec = lines[f"CAB {tag}"], lines[f"Güvenlik {tag}"]
        # Dört göz: kaydı açan, CAB üyesi ve Onaylayıcı olsa da karar veremez
        assert "kaydı açan" in cab["block"]
        r = _decide(c, rec, cab["sys_id"], "approve")
        assert r.status_code == 403 and "dört göz" in r.json()["error"]["message"]
        # Grup üyesi olmayan karar veremez
        r = _decide(a2, rec, cab["sys_id"], "approve")
        assert r.status_code == 403 and "üyesi değilsiniz" in r.json()["error"]["message"]
        # CAB onaylar; güvenlik bekliyor: kayıt Yetkilendirme'de
        part = _decide(a1, rec, cab["sys_id"], "approve").json()
        assert part["state_label"] == "Yetkilendirme" and part["decision"]["record_approval"] == "requested"
        # Ret gerekçesi zorunlu; gerekçeli ret kaydı Yeni'ye döndürür
        short = _decide(a2, rec, sec["sys_id"], "reject", "hayır")
        assert short.status_code == 422 and short.json()["error"]["code"] == "gerekce_gerekli"
        rej = _decide(a2, rec, sec["sys_id"], "reject", "Geri dönüş planı eksik").json()
        assert rej["state_label"] == "Yeni" and {x["name"]: x for x in rej["fields"]}["approval"]["display"] == "Reddedildi"
        states = {x["group"]: x["state"] for x in rej["approvals"]}
        assert states == {f"CAB {tag}": "approved", f"Güvenlik {tag}": "rejected"}
        assert any("Geri dönüş planı eksik" in j["value"] for j in rej["journal"])
        # Yeniden gönderim: ikinci tur, yeni satırlar
        again = _patch(c, _patch(c, rej, {"backout_plan": "Önceki kurala dön", "state": -4}), {"state": -3})
        current = [x for x in again["approvals"] if x["current"]]
        assert {x["iteration"] for x in current} == {2} and all(x["state"] == "requested" for x in current)
        mine = a1.get("/api/v1/approvals").json()["items"]
        assert [i["number"] for i in mine if i["number"] == rec["number"]] == [rec["number"]]
        assert a2.get("/api/v1/approvals").json()["items"][0]["group"] == f"Güvenlik {tag}"
        # Yeni'ye elle dönüş: bekleyen onaylar iptal, onay "istenmedi"
        back = _patch(c, again, {"state": -5})
        assert {x["state"] for x in back["approvals"] if x["current"]} == {"cancelled"}
        assert {x["name"]: x for x in back["fields"]}["approval"]["display"] == "İstenmedi"
        stale = _decide(a1, back, current[0]["sys_id"], "approve")
        assert stale.status_code == 409
        # Onay gerekmeyen düzeyde kayıt kendiliğinden ilerler
    with _approval_policy({"required": False}), make_client(AGENT, f"surec-gerekmez-{tag}") as c2:
        rec2 = _to_authorize(c2, f"Düşük etkili {tag}")
        assert rec2["state_label"] == "Planlandı" and rec2["approvals"] == []
        assert {x["name"]: x for x in rec2["fields"]}["approval"]["display"] == "Gerekmiyor"
        assert rec2["transition"]["label"] == "Planlandı"
        assert any(j["value"].startswith("Onay gerekmedi") for j in rec2["journal"])


def test_approval_permissions_and_inputs():
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"surec-yetki-{tag}") as c:
        rec = _to_authorize(c, f"Yetki {tag}")
        line = rec["approvals"][0]["sys_id"]
    with make_client(APPROVER, f"onaylayici-y-{tag}") as a:
        assert a.post(f"/api/v1/records/{rec['number']}/approvals/{line}", json={"decision": "approve"}).status_code == 403
        assert _decide(a, rec, "0" * 32, "approve").status_code == 404
        assert _decide(a, rec, "xyz", "approve").status_code == 400
        assert a.post(f"/api/v1/records/{rec['number']}/approvals/{line}", json={"decision": "belki"},
                      headers=CSRF).status_code == 422
        assert a.patch(f"/api/v1/records/{rec['number']}", json={"values": {"description": "x"},
                                                                  "mod_count": rec["mod_count"]},
                       headers=CSRF).status_code == 403  # Onaylayıcı kaydı değiştiremez
    with make_client(("evren_auditor",), "denetci-onay") as d:
        seen = d.get(f"/api/v1/records/{rec['number']}").json()
        assert seen["approvals"][0]["can_decide"] is False and "yetkiniz yok" in seen["approvals"][0]["block"]
        assert _decide(d, rec, line, "approve").status_code == 403
        assert d.get("/api/v1/approvals", params={"view": "open"}).status_code == 200
    with make_client(("evren_reader",), "okuyucu-onay") as r:
        assert r.get("/api/v1/approvals").status_code == 403
