"""Süreç tanımı (E1.4b, F4-06, ADR-0081): görünüm (durumlar ve açık kayıt sayısı, geçişler, form, kalıtım), açık
kayıtlara etki provası (geçişi kalkan, yeni zorunlu alanı boş, iş süresi değişen, formdan çıkan alanda değeri olan),
doğrulamanın tehlikeli değişikliği reddetmesi, şema değişiklik seti akışı (taslak → onay → yayın; hazırlayan
onaylayamaz), dağıtım bekleyen yayın ve geri alma taslağı; yetki. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client

AGENT = ("evren_itsm_agent",)
DESIGNER = ("evren_schema_designer",)
APPROVER = ("evren_schema_approver",)


@pytest.fixture
def records():
    """Beklemede ve Üzerinde çalışılıyor durumunda, grubu boş ve alt kategorisi dolu iki açık olay."""
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"surec-tanim-{tag}") as c:
        out = []
        for state, extra in ((3, {"hold_reason": "4"}), (2, {})):
            r = c.post("/api/v1/records", headers=CSRF, json={"class": "incident", "values": {
                "short_description": f"Süreç provası {tag}", "impact": "1", "urgency": "2", "subcategory": "posta",
                "state": state, **extra}})
            assert r.status_code == 201, r.text
            out.append(r.json()["number"])
    return out


def _preview(c, element, value, cls="incident"):
    return c.post("/api/v1/schema/process-preview", headers=CSRF, json={"changes": [
        {"op": "set_process", "table": cls, "element": element, "payload": {"value": value}}]})


def test_view_shows_states_transitions_form_and_inheritance(records):
    with make_client(AGENT, "surec-gorunum") as c:
        d = c.get("/api/v1/processes").json()
        assert d["class"] == "incident" and d["can"] == {"draft": False, "approve": False}
        names = [x["name"] for x in d["classes"]]
        assert names[:2] == ["incident", "problem"] and "task" not in names
        df = d["definition"]
        st = {s["label"]: s for s in df["states"]}
        assert st["Yeni"]["initial"] and st["Kapandı"]["inactive"] and st["Beklemede"]["open"] >= 1
        assert st["Beklemede"]["sla_label"] == "saat durur" and st["Kapandı"]["sla_label"] == "süre tamamlanır"
        assert [r["label"] for r in st["Çözüldü"]["requires"]] == ["Çözüm kodu", "Kapanış notu"]
        assert [x["label"] for x in st["Çözüldü"]["plain"]] == ["Kapandı"]
        assert st["Çözüldü"]["special"][0]["kind"] == "reopen"
        assert df["own"] == {"form": True, "transitions": True, "states": True}
        assert df["raw"]["states"][2] == {"value": 3, "requires": ["hold_reason"], "sla": "pause"}
        chg = c.get("/api/v1/processes?class=change_request").json()["definition"]
        auth = next(s for s in chg["states"] if s["label"] == "Yetkilendirme")
        assert auth["approval"] and {x["kind"] for x in auth["special"]} == {"approval"}
        assert any(x["kind"] == "when" and "Normal" in x["text"] for x in chg["states"][0]["special"])
        ritm = c.get("/api/v1/processes?class=sc_req_item").json()["definition"]
        assert ritm["own"]["states"] is False and ritm["inherits"]["states"] == "Görev kaydı"
        assert c.get("/api/v1/processes?class=task").status_code == 400
        assert c.get("/api/v1/processes?class=Incident").status_code == 422
    with make_client(DESIGNER, "surec-tasarimci") as c:
        assert c.get("/api/v1/processes").json()["can"]["draft"] is True
    with make_client(("evren_reader",), "surec-okuyucu") as r:
        assert r.get("/api/v1/processes").status_code == 403
        assert r.get("/api/v1/me").json()["can"]["process"] is False


def test_preview_counts_open_records_affected(records):
    on_hold, working = records
    with make_client(DESIGNER, "surec-prova") as c:
        d = c.get("/api/v1/processes").json()["definition"]
        # Beklemede → Çözüldü geçişi kalkar
        tr = [t for t in d["raw"]["transitions"]]
        tr = [{**t, "to": [x for x in t["to"] if x != 6]} if t["from"] == [3] else t for t in tr]
        r = _preview(c, "transitions", tr).json()
        assert r["ok"], r
        item = r["dry_run"]["classes"][0]
        lost = next(x for x in item["transitions"] if x["state"] == "Beklemede")
        assert lost["lost"] == ["Çözüldü"] and lost["open"] >= 1 and (on_hold in lost["samples"] or lost["open"] > 3)
        assert any("'Beklemede' durumundan artık 'Çözüldü'" in n for n in r["dry_run"]["notes"])
        # Üzerinde çalışılıyor: atama grubu zorunlu; Beklemede: iş süresi işlesin
        st = d["raw"]["states"]
        st[1]["requires"] = ["assignment_group"]
        st[2]["sla"] = None
        r = _preview(c, "states", st).json()
        item = r["dry_run"]["classes"][0]
        req = next(x for x in item["requires"] if x["field"] == "Atama grubu")
        assert req["missing"] >= 1 and (working in req["samples"] or req["missing"] > 3)
        sla = next(x for x in item["sla"] if x["state"] == "Beklemede")
        assert (sla["from"], sla["to"]) == ("saat durur", "saat işler") and sla["running"] >= 1
        assert r["dry_run"]["affected"] >= 2
        # Formdan alt kategori çıkar: değeri olan açık kayıt sayılır
        form = [{**s, "fields": [f for f in s["fields"] if f != "subcategory"]} for s in d["raw"]["form"]]
        r = _preview(c, "form", form).json()
        removed = r["dry_run"]["classes"][0]["form_removed"]
        assert removed[0]["field"] == "Alt kategori" and removed[0]["with_value"] >= 2
        # Tehlikeli: Üzerinde çalışılıyor'dan hiçbir geçiş kalmaz → reddedilir
        stuck = [t for t in d["raw"]["transitions"] if t["from"] != [2]]
        r = _preview(c, "transitions", stuck).json()
        assert r["ok"] is False and any("mahsur kalır" in e for e in r["errors"])
        # Yalnız süreç işlemi; yetkisiz
        r = c.post("/api/v1/schema/process-preview", headers=CSRF, json={"changes": [
            {"op": "set_policy", "table": "sla", "element": "warn_pct", "payload": {"value": 80}}]})
        assert r.status_code == 422
    with make_client(AGENT, "surec-prova-uzman") as c:
        assert _preview(c, "form", [{"title": "A", "fields": ["state"]}]).status_code == 403


def test_change_set_flow_publish_undeployed_and_revert(records):
    with make_client(DESIGNER, "surec-hazirlayan") as designer, make_client(APPROVER, "surec-onaylayan") as approver:
        d = designer.get("/api/v1/processes").json()["definition"]
        tr = [*d["raw"]["transitions"], {"from": [2], "to": [1]}]   # Üzerinde çalışılıyor → Yeni (geri gönder)
        change = {"op": "set_process", "table": "incident", "element": "transitions", "payload": {"value": tr}}
        r = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Olay: geri gönderme geçişi", "changes": [change], "idempotency_key": f"t-{uuid.uuid4()}"})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        pending = designer.get("/api/v1/processes").json()["pending"]
        assert any(p["id"] == sid and p["sections"] == ["Durum geçişleri"] for p in pending)
        assert designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={}).status_code == 200
        detail = designer.get(f"/api/v1/schema/change-sets/{sid}").json()
        prova = next(i for i in detail["impact"] if i.get("process_dry_run"))
        assert any("'Üzerinde çalışılıyor' durumundan 'Yeni' durumuna geçilebilir" in n for n in prova["notes"])
        # Hazırlayan onaylayamaz (Şema tasarımcısının onay izni de yok); politika yöneticisi şema setini onaylayamaz
        assert designer.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF, json={"note": "x"}).status_code == 403
        assert approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF,
                             json={"note": "Sınama: süreç geçişi"}).status_code == 200
        r = approver.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF, json={})
        assert r.status_code == 200, r.text
        art = approver.get(f"/api/v1/schema/change-sets/{sid}/artifact")
        assert art.status_code == 200 and "set_process" in art.text and "incident süreci: Durum geçişleri" in art.text
        # Yayın dağıtımla yürürlüğe girer: çalışan süreç değişmedi, sayfa "dağıtım bekliyor" der
        view = designer.get("/api/v1/processes").json()
        assert any(u["id"] == sid for u in view["undeployed"])
        st = {s["label"]: s for s in view["definition"]["states"]}
        assert "Yeni" not in [x["label"] for x in st["Üzerinde çalışılıyor"]["plain"]]
        # Geri alma: tersi taslak (yine dört göz)
        r = designer.post(f"/api/v1/schema/change-sets/{sid}/revert", headers=CSRF,
                          json={"idempotency_key": f"t-{uuid.uuid4()}"})
        assert r.status_code == 201, r.text
        back = r.json()["id"]
        bd = designer.get(f"/api/v1/schema/change-sets/{back}").json()
        assert bd["changes"][0]["payload"]["value"] == d["raw"]["transitions"]
        designer.post(f"/api/v1/schema/change-sets/{back}/submit", headers=CSRF, json={})
        assert approver.post(f"/api/v1/schema/change-sets/{back}/approve", headers=CSRF,
                             json={"note": "Sınama: geri alma"}).status_code == 200
        assert approver.post(f"/api/v1/schema/change-sets/{back}/publish", headers=CSRF, json={}).status_code == 200
        # Set ve onu geri alan set birbirini götürür: "dağıtım bekliyor" listesinde ikisi de yok
        waiting = {u["id"] for u in designer.get("/api/v1/processes").json()["undeployed"]}
        assert sid not in waiting and back not in waiting
    with psycopg.connect() as conn:
        ops = conn.execute("SELECT operation FROM meta.schema_change WHERE change_set = %s", (sid,)).fetchall()
    assert ops == [("set_process",)]
