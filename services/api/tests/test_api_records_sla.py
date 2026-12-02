"""İş süresi hedefleri (E1.4, F4-06, ADR-0080): kayıt açılınca bağlanan yanıt ve çözüm süreleri, durum geçişleriyle
duraklatma, sürdürme, tamamlama ve iptal, öncelik değişince yeni tanımın geriye dönük başlaması, okuma anında ilerleme,
ihlal ve uyarı süzgeci, onay kararından sonra değerlendirme, olumsuz senaryolar ve yetki. Zaman yolculuğu yalnız
``resumed_at`` ve hedef anlarını geriye çekerek yapılır (başlangıç ve süre değiştirilemez). Veriler sentetiktir."""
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
                        (uuid.uuid4().hex, f"Hizmet Masası {tag}")).fetchone()[0]
    return {"tag": tag, "group": grp}


def _create(c, cls, values):
    r = c.post("/api/v1/records", json={"class": cls, "values": values}, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


def _patch(c, rec, values):
    r = c.patch(f"/api/v1/records/{rec['number']}", json={"values": values, "mod_count": rec["mod_count"]},
                headers=CSRF)
    assert r.status_code == 200, r.text
    return r.json()


def _slas(rec):
    return {s["sla"]: s for s in rec["slas"]}


def _shift(number, sla, *, hours_ago, planned_in_hours=None, warn_in_hours=None):
    """İşleyen sürenin son sürdürülme anını geriye çeker (görev çalışanının hedef anı yenilemesinin yerine)."""
    with psycopg.connect(autocommit=True) as o:
        o.execute("""UPDATE itsm.task_sla s SET resumed_at = now() - make_interval(secs => %s),
                            planned_end_time = now() + make_interval(secs => %s),
                            warn_time = now() + make_interval(secs => %s)
                       FROM itsm.task t WHERE t.sys_id = s.task AND t.number = %s AND s.sla = %s
                        AND s.stage = 'in_progress'""",
                  (hours_ago * 3600, (planned_in_hours or 0) * 3600, (warn_in_hours or 0) * 3600, number, sla))


def test_incident_lifecycle_drives_response_and_resolution(world):
    tag = world["tag"]
    with make_client(AGENT, f"sla-yasam-{tag}") as c:
        rec = _create(c, "incident", {"short_description": f"Ödeme yavaş {tag}", "impact": "1", "urgency": "2"})
        assert rec["priority"] == 2
        s = _slas(rec)
        assert set(s) == {"olay-p2-yanit", "olay-p2-cozum"}
        assert s["olay-p2-yanit"]["stage"] == "in_progress" and s["olay-p2-yanit"]["duration"] == "30 dk"
        assert s["olay-p2-cozum"]["schedule"] == "7/24" and s["olay-p2-cozum"]["state"] == "ok"
        assert rec["sla_events"] == ["İş süresi başladı: Olay P2 yanıt (30 dk, 7/24).",
                                     "İş süresi başladı: Olay P2 çözüm (8 sa, 7/24)."]
        assert rec["journal"] == []   # iş notuna yazılmaz
        # İlk yanıt: atama ve Üzerinde çalışılıyor → yanıt hedefi tuttu
        rec = _patch(c, rec, {"assignment_group": world["group"], "state": 2})
        assert any("Olay P2 yanıt" in e and "hedef tuttu" in e for e in rec["sla_events"])
        assert _slas(rec)["olay-p2-yanit"]["stage"] == "completed"
        # Beklemede saati durdurur, dönünce sürer
        rec = _patch(c, rec, {"state": 3, "hold_reason": "4"})
        res = _slas(rec)["olay-p2-cozum"]
        assert res["stage"] == "paused" and res["stage_label"] == "Duraklatıldı" and res["planned_end_time"] is None
        assert rec["sla_events"] == ["İş süresi duraklatıldı: Olay P2 çözüm (kayıt 'Beklemede' durumunda)."]
        rec = _patch(c, rec, {"state": 2})
        assert _slas(rec)["olay-p2-cozum"]["stage"] == "in_progress" and rec["sla_events"] == [
            "İş süresi sürüyor: Olay P2 çözüm."]
        # Öncelik 1'e çıkınca P2 çözümü iptal, P1 çözümü açılış anından başlar (yanıt verildiği için P1 yanıtı yok)
        rec = _patch(c, rec, {"urgency": "1"})
        assert rec["priority"] == 1
        s = _slas(rec)
        assert s["olay-p1-cozum"]["stage"] == "in_progress" and s["olay-p2-cozum"]["stage"] == "cancelled"
        assert "olay-p1-yanit" not in s
        assert s["olay-p1-cozum"]["start_time"] == next(x for x in rec["slas"] if x["sla"] == "olay-p2-yanit")["start_time"]
        # Çözüldü saati durdurur; yeniden açılınca kaldığı yerden; Kapandı tamamlar
        rec = _patch(c, rec, {"state": 6, "close_code": "Solution provided", "close_notes": "Önbellek temizlendi"})
        assert _slas(rec)["olay-p1-cozum"]["stage"] == "paused"
        rec = _patch(c, rec, {"state": 2})
        assert _slas(rec)["olay-p1-cozum"]["stage"] == "in_progress"
        rec = _patch(c, rec, {"state": 6, "close_code": "Solution provided", "close_notes": "Yeniden çözüldü"})
        rec = _patch(c, rec, {"state": 7})
        done = _slas(rec)["olay-p1-cozum"]
        assert done["stage"] == "completed" and not done["has_breached"] and done["end_time"]
        assert any("hedef tuttu" in e for e in rec["sla_events"])
        # Sıralama: işleyen yok; tamamlananlar iptalden önce
        assert [x["stage"] for x in rec["slas"]] == ["completed", "completed", "cancelled"]


def test_breach_and_warning_are_visible_and_filterable(world):
    tag = world["tag"]
    with make_client(AGENT, f"sla-ihlal-{tag}") as c:
        late = _create(c, "incident", {"short_description": f"Geç kalan {tag}", "impact": "1", "urgency": "2"})
        near = _create(c, "incident", {"short_description": f"Yaklaşan {tag}", "impact": "1", "urgency": "2"})
        calm = _create(c, "incident", {"short_description": f"Rahat {tag}", "impact": "1", "urgency": "2"})
        _shift(late["number"], "olay-p2-cozum", hours_ago=9, planned_in_hours=-1, warn_in_hours=-3)
        _shift(near["number"], "olay-p2-cozum", hours_ago=6.5, planned_in_hours=1.5, warn_in_hours=-0.5)
        s = _slas(c.get(f"/api/v1/records/{late['number']}").json())["olay-p2-cozum"]
        assert s["state"] == "breached" and s["pct"] >= 112 and s["left_seconds"] < 0
        s = _slas(c.get(f"/api/v1/records/{near['number']}").json())["olay-p2-cozum"]
        assert s["state"] == "warning" and 80 <= s["pct"] < 100
        # Liste süzgeci ve kayıt başına işaret
        def numbers(flt):
            items = c.get("/api/v1/records", params={"q": tag, "sla": flt}).json()["items"]
            return {i["number"] for i in items}
        assert numbers("breached") == {late["number"]}
        assert numbers("warning") == {near["number"]}
        marks = {i["number"]: i["sla_mark"] for i in c.get("/api/v1/records", params={"q": tag}).json()["items"]}
        assert marks == {late["number"]: "breached", near["number"]: "warning", calm["number"]: None}
        assert c.get("/api/v1/records", params={"sla": "x"}).status_code == 422
        # Geç kalan Beklemede'ye alınınca ihlal işareti yazılır ve kalır; kapanınca "hedef aşıldı"
        late = c.get(f"/api/v1/records/{late['number']}").json()
        late = _patch(c, late, {"state": 3, "hold_reason": "1"})
        with psycopg.connect() as o:
            flag = o.execute("SELECT has_breached, breached_at IS NOT NULL FROM itsm.task_sla s JOIN itsm.task t "
                             "ON t.sys_id = s.task WHERE t.number = %s AND s.sla = 'olay-p2-cozum'",
                             (late["number"],)).fetchone()
        assert flag == (True, True)
        late = _patch(c, late, {"state": 8})
        assert _slas(late)["olay-p2-cozum"]["stage"] == "cancelled" and _slas(late)["olay-p2-cozum"]["has_breached"]


def test_request_item_uses_business_hours_and_change_gets_none(world):
    tag = world["tag"]
    with make_client(AGENT, f"sla-talep-{tag}") as c:
        ritm = _create(c, "sc_req_item", {"short_description": f"Dizüstü talebi {tag}"})
        s = _slas(ritm)["talep-teslim"]
        assert s["schedule"] == "Mesai saatleri" and s["kind_label"] == "Çözüm" and s["duration"] == "5 iş günü"
        assert s["planned_end_time"] is not None
        chg = _create(c, "change_request", {"short_description": f"Yama {tag}", "type": "normal"})
        assert chg["slas"] == [] and chg["sla_events"] == []
        # Kapanmamış (Closed Incomplete) talep kalemi iptal sayılır
        ritm = _patch(c, ritm, {"state": 4, "close_notes": "Talep geri çekildi"})
        assert _slas(ritm)["talep-teslim"]["stage"] == "cancelled"


def test_reader_cannot_see_records_or_slas():
    with make_client(("evren_reader",), "sla-okuyucu") as r:
        assert r.get("/api/v1/records", params={"sla": "breached"}).status_code == 403
