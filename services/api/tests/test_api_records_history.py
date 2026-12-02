"""Süreç kayıtlarının değişiklik geçmişi ve ortak denetim izi (E1.5, F4-04, ADR-0082): kayıt açma, alan değişikliği
(önce → sonra; seçim ve başvurular adıyla), durum geçişi, not (metin değil özet), onay isteği ve kararı; kapalı kayıtta
da okunur; onaydan sonra onaylananın içeriği değişince ayrıntıda "onaydan sonra değişti"; denetim izinde 'itsm' akışı
(süzgeç, bağlantı, değerlerin yalnız süreç kaydı okuyana görünmesi), saatlik mühür ve doğrulama; yetki. Veriler
sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from evren_governance.audit_seal import seal_streams

from .conftest import CSRF, make_client

AGENT = ("evren_itsm_agent",)
APPROVER = ("evren_approver",)
AUDIT_ONLY = "evren_test_denetim_yalniz"


@pytest.fixture(scope="module")
def group():
    with psycopg.connect(autocommit=True) as o:
        return o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                         (uuid.uuid4().hex, f"Hizmet Masası {uuid.uuid4().hex[:4]}")).fetchone()[0]


def _ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def _patch(c, rec, values, note=None):
    body = {"values": values, "mod_count": rec["mod_count"], **({"work_note": note} if note else {})}
    return _ok(c.patch(f"/api/v1/records/{rec['number']}", json=body, headers=CSRF))


def test_history_shows_who_when_which_field_before_and_after_with_names(group):
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"gecmis-{tag}") as c:
        rec = _ok(c.post("/api/v1/records", headers=CSRF, json={"class": "incident", "values": {
            "short_description": f"VPN bağlantısı kopuyor {tag}", "impact": "2", "urgency": "3", "subcategory": "vpn"}}),
            201)
        rec = _patch(c, rec, {"state": 2, "urgency": "1", "assignment_group": group,
                              "description": "Kullanıcılar sabah 9'dan beri bağlanamıyor."}, note="İnceleniyor")
        _ok(c.post(f"/api/v1/records/{rec['number']}/journal", headers=CSRF,
                   json={"element": "comments", "value": "Kullanıcıya bilgi verildi."}), 201)
        rec = _ok(c.get(f"/api/v1/records/{rec['number']}"))
        rec = _patch(c, rec, {"state": 6, "close_code": "Workaround provided", "close_notes": "İstemci güncellendi"})
        rec = _patch(c, rec, {"state": 7})
        assert rec["active"] is False and rec["after_approval"] == []
        hist = _ok(c.get(f"/api/v1/records/{rec['number']}/history"))   # kapalı kayıtta da okunur
    changes = hist["changes"]
    assert changes[-1]["title"] == "Kayıt açıldı" and changes[-1]["user"] == f"dev:gecmis-{tag}"
    opened = {ln["field"]: ln for ln in changes[-1]["lines"]}
    assert opened["state"]["new_display"] == "Yeni" and opened["subcategory"]["new_display"] == "vpn"
    assert opened["impact"]["new_display"] == "Orta" and "active" not in opened
    work = next(ch for ch in changes if ch["title"] == "Durum: Yeni → Üzerinde çalışılıyor")
    lines = {ln["field"]: ln for ln in work["lines"]}
    assert (lines["urgency"]["old_display"], lines["urgency"]["new_display"]) == ("Düşük", "Yüksek")
    assert lines["priority"]["old"] is not None and lines["priority"]["new_display"]
    assert lines["assignment_group"]["new_display"].startswith("Hizmet Masası")
    assert lines["description"]["type"] == "multiline" and lines["description"]["old"] is None
    assert lines["work_notes"]["kind"] == "journal" and lines["work_notes"]["integrity"] == "uyuşuyor"
    assert "İnceleniyor" not in str(work)            # not metni geçmişte tekrarlanmaz
    comment = next(ch for ch in changes if ch["title"] == "Not eklendi")
    assert comment["lines"][0]["label"] == "Yorum"
    closed = changes[0]
    assert closed["title"] == "Durum: Çözüldü → Kapandı"
    assert {ln["field"] for ln in closed["lines"]} >= {"state", "active", "closed_at", "closed_by"}
    resolved = {ln["field"]: ln for ln in changes[1]["lines"]}
    assert resolved["close_code"]["new_display"] and resolved["resolved_by"]["new"] == f"dev:gecmis-{tag}"
    # Kayıt sürümleri artar; satır sayısı ekrana gelenle tutar
    assert changes[0]["checkpoint"] > changes[-1]["checkpoint"] == 0 and hist["truncated"] is False
    assert hist["rows"] == sum(len(ch["lines"]) for ch in changes) + 1     # açılıştaki "etkin" satırı gösterilmez
    with make_client(AGENT, f"gecmis-sinir-{tag}") as c:
        short = _ok(c.get(f"/api/v1/records/{rec['number']}/history", params={"limit": 1}))
    assert len(short["changes"]) == 1 and short["truncated"] is True and short["changes"][0] == changes[0]
    # İş süreleri de geçmişte (olay P2 yanıt ve çözüm süreleri bağlandı, çözümde tamamlandı)
    assert any(ln["kind"] == "sla" for ch in changes for ln in ch["lines"])
    with make_client(("evren_auditor",), f"denetci-{tag}") as a:
        assert a.get(f"/api/v1/records/{rec['number']}/history").status_code == 200
    with make_client(("evren_reader",), f"okuyucu-{tag}") as r:
        assert r.get(f"/api/v1/records/{rec['number']}/history").status_code == 403
    with make_client(AGENT, f"gecmis-yok-{tag}") as c:
        assert c.get("/api/v1/records/INC9999999/history").status_code == 404
        assert c.get("/api/v1/records/inc1/history").status_code == 400


def test_change_after_approval_is_flagged_and_approval_is_in_history():
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"degisiklik-{tag}") as c, make_client(APPROVER, f"kurul-{tag}") as a:
        rec = _ok(c.post("/api/v1/records", headers=CSRF, json={"class": "change_request", "values": {
            "short_description": f"Çekirdek anahtar yazılımı {tag}", "type": "normal",
            "start_date": "2027-01-09T20:00:00+00:00", "end_date": "2027-01-09T22:00:00+00:00"}}), 201)
        rec = _patch(c, _patch(c, rec, {"state": -4}), {"state": -3})
        assert rec["approvals"] and rec["after_approval"] == []
        line = rec["approvals"][0]["sys_id"]
        rec = _ok(a.post(f"/api/v1/records/{rec['number']}/approvals/{line}", headers=CSRF,
                         json={"decision": "approve", "comments": "Pencere uygun"}))
        assert rec["state_label"] == "Planlandı" and rec["after_approval"] == []
        # Onaydan sonra pencere kaydırıldı ve atama değişti: yalnız onaylananın içeriği uyarı verir
        rec = _patch(c, rec, {"start_date": "2027-01-10T02:00:00+00:00", "end_date": "2027-01-10T04:00:00+00:00"})
        flagged = [(x["field"], x["label"]) for x in rec["after_approval"]]
        assert flagged == [("start_date", "Planlanan başlangıç"), ("end_date", "Planlanan bitiş")]
        assert rec["after_approval"][0]["by"] == f"dev:degisiklik-{tag}"
        hist = _ok(c.get(f"/api/v1/records/{rec['number']}/history"))
    titles = [ch["title"] for ch in hist["changes"]]
    assert titles[:2] == ["Güncellendi", "Onay kararı: onaylandı"]
    decided = hist["changes"][1]
    assert decided["user"] == f"dev:kurul-{tag}"
    approval = next(ln for ln in decided["lines"] if ln["kind"] == "approval")
    assert (approval["label"], approval["old_display"], approval["new_display"]) == ("Onay (Onaylayıcı rolü)", "Bekliyor",
                                                                                       "Onaylandı")
    rec_lines = {ln["field"]: ln for ln in decided["lines"] if ln["kind"] == "field"}
    assert rec_lines["approval"]["new_display"] == "Onaylandı" and rec_lines["state"]["new_display"] == "Planlandı"
    asked = next(ch for ch in hist["changes"] if ch["title"] == "Durum: Değerlendirme → Yetkilendirme")
    assert any(ln["kind"] == "approval" and ln["new"] == "requested" for ln in asked["lines"])
    window = {ln["field"]: ln for ln in hist["changes"][0]["lines"]}
    assert window["start_date"]["type"] == "datetime" and window["start_date"]["old"].startswith("2027-01-09T20:00")
    assert hist["after_approval"] == rec["after_approval"]


def test_process_history_is_the_itsm_stream_of_the_audit_trail_with_masked_values():
    tag = uuid.uuid4().hex[:6]
    with make_client(AGENT, f"iz-{tag}") as c:
        rec = _ok(c.post("/api/v1/records", headers=CSRF, json={"class": "incident", "values": {
            "short_description": f"Yazıcı arızası {tag}"}}), 201)
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES (%s, 'Denetim izi (sınama)', "
                  "'Yalnız denetim izi okur', false, false) ON CONFLICT (name) DO NOTHING", (AUDIT_ONLY,))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
                     SELECT %s, '*', 'audit_read', NULL, 'restricted', NULL, 'Sınama: süreç kaydı okumaz'
                      WHERE NOT EXISTS (SELECT 1 FROM iam.permission WHERE role = %s)""", (AUDIT_ONLY, AUDIT_ONLY))
    params = {"source": "itsm", "object": f"record:{rec['number']}"}
    with make_client(("evren_auditor",), f"denetci-iz-{tag}") as a:
        items = _ok(a.get("/api/v1/audit/events", params=params))["items"]
        assert items and {i["category"] for i in items} == {"process"}
        short = next(i for i in items if i["detail"]["field"] == "short_description")
        assert short["action_label"] == "Süreç kaydı açıldı" and short["detail"]["new"] == f"Yazıcı arızası {tag}"
        assert short["object_link"] == f"#/kayitlar/{rec['number']}" and short["masked"] is False
        assert short["source_label"] == "Süreç kayıtları" and short["actor"] == f"dev:iz-{tag}"
        assert short["request_id"] and len(short["request_id"]) == 32   # aynı istekteki güvenlik olaylarına bağ
        one = _ok(a.get(f"/api/v1/audit/events/itsm/{short['id']}"))
        assert one["detail"]["class"] == "incident"
        by_cat = _ok(a.get("/api/v1/audit/events", params={"category": "process", "object": f"record:{rec['number']}"}))
        assert len(by_cat["items"]) == len(items)
        cat = _ok(a.get("/api/v1/audit/catalog"))
        assert {"value": "itsm", "label": "Süreç kayıtları"} in cat["streams"]
    with make_client((AUDIT_ONLY,), f"yalniz-iz-{tag}") as x:
        hidden = _ok(x.get("/api/v1/audit/events", params=params))["items"]
        short = next(i for i in hidden if i["detail"]["field"] == "short_description")
        assert short["masked"] is True and short["detail"]["new"] is None and short["actor"] == f"dev:iz-{tag}"
        assert x.get(f"/api/v1/records/{rec['number']}/history").status_code == 403


def test_itsm_stream_is_sealed_hourly_and_verifies():
    """Mühürleme başlamamışsa geçmişe bir satır eklenir (sahibi ekleyebilir, değiştiremez); görev çalışanı mühürler."""
    with make_client(AGENT, "muhur-surec") as c:
        rec = _ok(c.post("/api/v1/records", headers=CSRF, json={"class": "incident", "values": {
            "short_description": "Mühür sınaması"}}), 201)
    with psycopg.connect(autocommit=True) as conn:
        if conn.execute("SELECT count(*) FROM audit.seal WHERE stream = 'itsm'").fetchone()[0] == 0:
            conn.execute("""INSERT INTO itsm.sys_audit (task, tablename, documentkey, fieldname, newvalue, "user", reason,
                                                        sys_created_on)
                            VALUES (%s, 'incident', %s, 'urgency', '2', 'test:muhur-oncesi', 'update',
                                    now() - interval '3 hours')""", (rec["sys_id"], rec["sys_id"]))
        conn.execute("SET ROLE evren_app_governance")
        seal_streams(conn)
        conn.execute("RESET ROLE")
        start, end = conn.execute("SELECT period_start, period_end FROM audit.seal WHERE stream = 'itsm' "
                                  "ORDER BY period_start DESC LIMIT 1").fetchone()
    with make_client(("evren_auditor",), "denetci-muhur-surec") as a:
        st = {s["stream"]: s for s in _ok(a.get("/api/v1/audit/integrity"))["streams"]}
        assert st["itsm"]["seals"] >= 1 and st["itsm"]["label"] == "Süreç kayıtları"
        out = _ok(a.post("/api/v1/audit/seals/verify", headers=CSRF,
                         json={"since": start.isoformat(), "until": end.isoformat(), "stream": "itsm"}))
        assert out["ok"] is True and out["checked"] >= 1
        checked = _ok(a.get("/api/v1/audit/seals", params={"stream": "itsm", "limit": 5}))["items"]
        assert checked and {x["stream"] for x in checked} == {"itsm"} and checked[0]["stream_label"] == "Süreç kayıtları"
