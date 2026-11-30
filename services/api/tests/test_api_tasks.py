"""Yönetişim görevleri API'si (U8.4, ADR-0035): görevi CI'ın sorumlusu görür ve karar verir, başkası görmez;
atanmamış görev ve dikkat listeleri; yalnızca Konfigürasyon yöneticisi açar ve iptal eder; kanal ayarı doğrulanır;
varsayılan kanal Evren olunca görev ServiceNow'a gitmez. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client
from .scenarios import make_owned_ci

ADMIN = ("evren_reader", "evren_config_manager")


def key() -> str:
    return f"test-{uuid.uuid4().hex}"


def open_task(c, **body):
    r = c.post("/api/v1/tasks", json={"title": "Uygulama verilerini teyit edin",
                                      "description": "Sahip, destek grubu ve ortam doğru mu?",
                                      "idempotency_key": key(), **body}, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture(scope="module")
def admin():
    with make_client(ADMIN, "konf-yonetici") as c:
        yield c


def test_owner_sees_and_decides_task_others_cannot(admin):
    owner = f"gorev-sahip-{uuid.uuid4().hex[:6]}"
    ci, name, user = make_owned_ci(owner)
    t = open_task(admin, ci_sys_id=ci)
    assert t["basis"] == "owned_by" and t["channel"] == "servicenow" and t["number"].startswith("EGT")
    detail = admin.get(f"/api/v1/tasks/{t['sys_id']}").json()
    assert detail["assignee"]["user"] == user and detail["ci"]["name"] == name
    assert detail["delivery_status"] == "pending" and detail["can_cancel"] is True
    assert [e["action"] for e in detail["events"]] == ["created"]
    with make_client(("evren_reader",), owner) as me:
        mine = me.get("/api/v1/tasks").json()
        assert t["sys_id"] in {i["sys_id"] for i in mine["items"]} and mine["counts"]["mine"] >= 1
        assert "all" not in mine["counts"] and mine["can_admin"] is False
        att = {i["id"]: i for i in me.get("/api/v1/admin/attention").json()["items"]}
        assert att["tasks"]["href"] == "#/gorevler" and att["tasks"]["count"] >= 1
        assert me.get(f"/api/v1/tasks/{t['sys_id']}").json()["can_complete"] is True
        short = me.post(f"/api/v1/tasks/{t['sys_id']}/complete", json={"outcome": "corrected", "note": "kısa"},
                        headers=CSRF)
        assert short.status_code == 422 and short.json()["error"]["code"] == "aciklama_gerekli"
        ok = me.post(f"/api/v1/tasks/{t['sys_id']}/complete",
                     json={"outcome": "corrected", "note": "Destek grubu güncellendi"}, headers=CSRF)
        assert ok.status_code == 200 and "Düzeltildi" in ok.json()["message"], ok.text
        again = me.post(f"/api/v1/tasks/{t['sys_id']}/complete", json={"outcome": "confirmed"}, headers=CSRF)
        assert again.status_code == 409
        assert me.get("/api/v1/tasks", params={"view": "all"}).status_code == 403
    with make_client(("evren_reader",), "baska-biri") as other:
        assert other.get(f"/api/v1/tasks/{t['sys_id']}").status_code == 404  # varlığı sızmaz
        assert other.post(f"/api/v1/tasks/{t['sys_id']}/complete", json={"outcome": "confirmed"},
                          headers=CSRF).status_code == 404
    done = admin.get(f"/api/v1/tasks/{t['sys_id']}").json()
    assert done["state"] == "done" and done["outcome"] == "corrected" and done["closed_by"] == f"dev:{owner}"
    assert next(e["action"] for e in done["events"]) == "completed"


def test_unassigned_and_group_tasks(admin):
    ci, _, _ = make_owned_ci(None)
    t = open_task(admin, ci_sys_id=ci)
    assert t["basis"] == "unassigned" and "atanmamış" in t["message"]
    un = admin.get("/api/v1/tasks", params={"view": "unassigned"}).json()
    assert t["sys_id"] in {i["sys_id"] for i in un["items"]}
    att = {i["id"]: i for i in admin.get("/api/v1/admin/attention").json()["items"]}
    assert att["task_unassigned"]["href"] == "#/gorevler/atanmamis"
    # Gruba atanan görevi grubun üyesi kapatır
    tag = uuid.uuid4().hex[:6]
    gsys, usys = uuid.uuid4().hex, uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, source) VALUES (%s, %s, 'servicenow')",
                     (gsys, f"Gorev Grubu {tag}"))
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (%s, %s, %s, 'servicenow')",
                     (usys, f"uye-{tag}", f"Üye {tag}"))
        conn.execute('INSERT INTO ref.sys_user_grmember ("group", "user") VALUES (%s, %s)', (gsys, usys))
    g = open_task(admin, assignee={"mode": "group", "sys_id": gsys}, title="Grup görevi")
    assert g["basis"] == "assigned"
    with make_client(("evren_reader",), f"uye-{tag}") as member:
        assert g["sys_id"] in {i["sys_id"] for i in member.get("/api/v1/tasks").json()["items"]}
        r = member.post(f"/api/v1/tasks/{g['sys_id']}/complete", json={"outcome": "confirmed"}, headers=CSRF)
        assert r.status_code == 200, r.text
    bad = admin.post("/api/v1/tasks", json={"title": "Sorumlusuz", "idempotency_key": key()}, headers=CSRF)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "ci_gerekli"


def test_only_config_manager_opens_and_cancels_auditor_reads(admin):
    with make_client(("evren_reader", "evren_data_steward"), "veri-sorumlusu-g") as steward:
        r = steward.post("/api/v1/tasks", json={"title": "Deneme görevi", "assignee": {"mode": "user", "sys_id": "0" * 32},
                                                "idempotency_key": key()}, headers=CSRF)
        assert r.status_code == 403
        assert steward.get("/api/v1/task-channels").status_code == 403
    ci, _, _ = make_owned_ci(f"iptal-{uuid.uuid4().hex[:6]}")
    t = open_task(admin, ci_sys_id=ci)
    with make_client(("evren_auditor",), "denetci-g") as auditor:
        assert t["sys_id"] in {i["sys_id"] for i in auditor.get("/api/v1/tasks", params={"view": "all"}).json()["items"]}
        assert auditor.post(f"/api/v1/tasks/{t['sys_id']}/cancel", json={"reason": "Denetçi iptal denemesi"},
                            headers=CSRF).status_code == 403
    assert admin.post(f"/api/v1/tasks/{t['sys_id']}/cancel", json={"reason": "kısa"}, headers=CSRF).status_code == 422
    r = admin.post(f"/api/v1/tasks/{t['sys_id']}/cancel", json={"reason": "Yanlışlıkla açıldı, TALEP-3"}, headers=CSRF)
    assert r.status_code == 200 and admin.get(f"/api/v1/tasks/{t['sys_id']}").json()["outcome"] == "cancelled"


def test_channel_settings_are_validated_and_default_channel_routes_new_tasks(admin):
    ch = {c["name"]: c for c in admin.get("/api/v1/task-channels").json()["channels"]}
    assert ch["servicenow"]["is_default"] and ch["servicenow"]["settings"]["table"] == "sc_task"
    bad = admin.patch("/api/v1/task-channels/servicenow", json={"settings": {"table": "sys_user"},
                                                               "reason": "Tablo değişikliği denemesi"}, headers=CSRF)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "ayar_gecersiz"
    assert admin.patch("/api/v1/task-channels/servicenow", json={"is_default": False, "reason": "Varsayılanı kaldır"},
                       headers=CSRF).json()["error"]["code"] == "varsayilan_gerekli"
    try:
        r = admin.patch("/api/v1/task-channels/evren", json={"is_default": True, "reason": "ServiceNow hesabı gelene dek"},
                        headers=CSRF)
        assert r.status_code == 200, r.text
        ci, _, _ = make_owned_ci(f"evren-kanal-{uuid.uuid4().hex[:6]}")
        t = open_task(admin, ci_sys_id=ci)
        d = admin.get(f"/api/v1/tasks/{t['sys_id']}").json()
        assert t["channel"] == "evren" and d["delivery_status"] == "not_needed"
    finally:
        r = admin.patch("/api/v1/task-channels/servicenow", json={"is_default": True, "reason": "Varsayılana dönüş"},
                        headers=CSRF)
        assert r.status_code == 200, r.text
    chans = {c["name"]: c for c in admin.get("/api/v1/task-channels").json()["channels"]}
    assert chans["servicenow"]["is_default"] and not chans["evren"]["is_default"]


def test_task_creation_is_idempotent_and_validated(admin):
    ci, _, _ = make_owned_ci(f"tekrar-{uuid.uuid4().hex[:6]}")
    body = {"title": "Tekrar görevi", "ci_sys_id": ci, "idempotency_key": key()}
    a = admin.post("/api/v1/tasks", json=body, headers=CSRF)
    b = admin.post("/api/v1/tasks", json=body, headers=CSRF)
    assert a.status_code == b.status_code == 201 and b.json()["replayed"] is True
    assert a.json()["sys_id"] == b.json()["sys_id"]
    assert admin.post("/api/v1/tasks", json={**body, "idempotency_key": key(), "ci_sys_id": "f" * 32},
                      headers=CSRF).json()["error"]["code"] == "ci_yok"
    assert admin.post("/api/v1/tasks", json={**body, "idempotency_key": key(), "due_days": 0},
                      headers=CSRF).status_code == 422
    assert admin.get("/api/v1/tasks/xyz").status_code == 404


# ---------------------------------------------------------------------------------------------- kanal devri (A1.4)
def test_channel_handover_steps_guards_and_permissions(admin):
    """Devir (ADR-0060) teste özel bir ServiceNow kanalında: hazırlık ölçümü → yeni görevleri Evren'e aç (Evren
    varsayılan, kanal devrediliyor) → devredilen kanala görev açılmaz → açık görev varken emekliye ayrılmaz → taşıma
    isteği (tekrarı zararsız; sürerken geri alınamaz) → çalışan taşıyınca emekliye ayrılır. Yetkisiz kullanıcı ve kısa
    gerekçe reddedilir; her adım güvenlik olayıdır. Sonunda varsayılan kanal geri yüklenir."""
    name = f"sn-devir-{uuid.uuid4().hex[:6]}"
    owner_name = f"devir-sahip-{uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as c:
        c.execute("INSERT INTO gov.task_channel (name, kind, label_tr, settings) VALUES (%s, 'servicenow', %s, %s)",
                  (name, "ServiceNow (devir testi)", psycopg.types.json.Jsonb({"table": "sc_task"})))
        default = c.execute("SELECT name FROM gov.task_channel WHERE is_default").fetchone()[0]
    try:
        ci, _, _ = make_owned_ci(owner_name)
        t1 = open_task(admin, ci_sys_id=ci, channel=name)
        t2 = open_task(admin, ci_sys_id=ci, channel=name, title="Erişimleri gözden geçirin")
        card = next(ch for ch in admin.get("/api/v1/task-channels").json()["channels"] if ch["name"] == name)
        h = card["handover"]
        assert h["step"] == "start" and h["stats"]["open_tasks"] == 2 and card["lifecycle_tr"] == "Etkin"
        assert h["stats"]["no_email"] == 2 and any("e-posta gidemez" in f for f in h["findings"])
        with make_client(("evren_reader",), "devir-okur") as reader:
            assert reader.post(f"/api/v1/task-channels/{name}/handover", json={"reason": "Yetkisiz deneme kaydı"},
                               headers=CSRF).status_code == 403
            assert reader.post(f"/api/v1/task-channels/{name}/transfer", json={"reason": "Yetkisiz deneme kaydı"},
                               headers=CSRF).status_code == 403
        short = admin.post(f"/api/v1/task-channels/{name}/handover", json={"reason": "kısa"}, headers=CSRF)
        assert short.status_code == 422 and short.json()["error"]["code"] == "gerekce_gerekli"
        early = admin.post(f"/api/v1/task-channels/{name}/transfer", json={"reason": "Süreç sahibi kararı DK-7"},
                           headers=CSRF)
        assert early.status_code == 409 and early.json()["error"]["code"] == "devir_baslamadi"
        assert admin.post("/api/v1/task-channels/evren/handover", json={"reason": "Süreç sahibi kararı DK-7"},
                          headers=CSRF).status_code == 422
        ok = admin.post(f"/api/v1/task-channels/{name}/handover", json={"reason": "Süreç sahibi kararı DK-7"},
                        headers=CSRF)
        assert ok.status_code == 200, ok.text
        chans = {ch["name"]: ch for ch in admin.get("/api/v1/task-channels").json()["channels"]}
        assert chans["evren"]["is_default"] and chans[name]["lifecycle"] == "retiring"
        assert chans[name]["handover"]["step"] == "move"
        # Devredilen kanala görev açılmaz; varsayılanla açılan görev Evren'de
        bad = admin.post("/api/v1/tasks", json={"title": "Devredilen kanala görev", "ci_sys_id": ci, "channel": name,
                                                "idempotency_key": key()}, headers=CSRF)
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "kanal_yok"
        assert open_task(admin, ci_sys_id=ci, title="Yeni görev Evren'de")["channel"] == "evren"
        blocked = admin.patch(f"/api/v1/task-channels/{name}", json={"lifecycle": "retired",
                                                                     "reason": "Devir tamamlandı sanıldı"}, headers=CSRF)
        assert blocked.status_code == 409 and "2 açık görev" in blocked.json()["error"]["message"]
        moved = admin.post(f"/api/v1/task-channels/{name}/transfer", json={"reason": "Açık görevler Evren'e taşınsın"},
                           headers=CSRF)
        assert moved.json()["requested"] == 2
        again = admin.post(f"/api/v1/task-channels/{name}/transfer", json={"reason": "Açık görevler Evren'e taşınsın"},
                           headers=CSRF)
        assert again.json()["requested"] == 0
        undo = admin.patch(f"/api/v1/task-channels/{name}", json={"lifecycle": "active", "reason": "Vazgeçildi, geri al"},
                           headers=CSRF)
        assert undo.status_code == 409 and "taşınması sürüyor" in undo.json()["error"]["message"]
        card = next(ch for ch in admin.get("/api/v1/task-channels").json()["channels"] if ch["name"] == name)
        assert card["handover"]["step"] == "moving" and card["transfer_pending"] == 2
        detail = admin.get(f"/api/v1/tasks/{t1['sys_id']}").json()
        assert [e["action"] for e in detail["events"]][0] == "transfer_requested"
        with psycopg.connect(autocommit=True) as c:   # görev çalışanının taşıması (ayrıntısı görev çalışanı testinde)
            c.execute("UPDATE gov.task SET channel = transfer_to, transfer_to = NULL WHERE channel = %s", (name,))
        card = next(ch for ch in admin.get("/api/v1/task-channels").json()["channels"] if ch["name"] == name)
        assert card["handover"]["step"] == "retire"
        done = admin.patch(f"/api/v1/task-channels/{name}", json={"lifecycle": "retired", "reason": "Devir tamamlandı"},
                           headers=CSRF)
        assert done.status_code == 200, done.text
        assert next(ch for ch in admin.get("/api/v1/task-channels").json()["channels"]
                    if ch["name"] == name)["handover"]["step"] == "done"
        assert admin.get(f"/api/v1/tasks/{t2['sys_id']}").json()["channel"] == "evren"
        with psycopg.connect() as c:
            acts = [r[0] for r in c.execute("SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id",
                                            (f"task_channel:{name}",)).fetchall()]
        assert acts == ["task_channel_handover", "task_transfer_request", "task_transfer_request",
                        "task_channel_update"]
    finally:
        with psycopg.connect(autocommit=True) as c:
            c.execute("UPDATE gov.task SET transfer_to = NULL WHERE channel = %s", (name,))
            c.execute("UPDATE gov.task_channel SET is_default = false WHERE is_default")
            c.execute("UPDATE gov.task_channel SET is_default = true WHERE name = %s", (default,))


def test_bulk_decision_closes_only_own_open_non_finding_tasks(admin):
    """Toplu karar: yalnız "Doğrulandı / yapıldı"; başkasının görevi "bulunamadı", kapalı ve bulgu görevi nedeniyle
    atlanır; olay her görev için ayrı yazılır. Konfigürasyon yöneticisi herkesin görevini kapatabilir."""
    me_name = f"toplu-{uuid.uuid4().hex[:6]}"
    ci, _, _ = make_owned_ci(me_name)
    other_ci, _, _ = make_owned_ci(f"toplu-diger-{uuid.uuid4().hex[:6]}")
    mine = [open_task(admin, ci_sys_id=ci, title=f"Teyit {i}")["sys_id"] for i in range(3)]
    other = open_task(admin, ci_sys_id=other_ci)["sys_id"]
    with psycopg.connect(autocommit=True) as c:
        finding = c.execute(
            """INSERT INTO gov.task (kind, title, ci_sys_id, assignee_user, assignee_basis, due_at, source, channel,
                                     delivery_status, created_by)
               SELECT 'finding', 'Bulgu görevi', %s, assignee_user, 'owned_by', now() + interval '7 days', 'rule',
                      'evren', 'not_needed', 'test' FROM gov.task WHERE sys_id = %s RETURNING sys_id""",
            (ci, mine[0])).fetchone()[0]
    with make_client(("evren_reader",), me_name) as me:
        me.post(f"/api/v1/tasks/{mine[2]}/complete", json={"outcome": "confirmed"}, headers=CSRF)
        r = me.post("/api/v1/tasks/bulk-complete", json={"ids": [*mine, other, finding], "note": "Kayıtlar güncel"},
                    headers=CSRF)
        assert r.status_code == 200, r.text
        doc = r.json()
        assert sorted(doc["done"]) == sorted(mine[:2])
        reasons = {s["id"]: s["reason"] for s in doc["skipped"]}
        assert reasons == {mine[2]: "Görev zaten kapalı.", other: "Görev bulunamadı.",
                           finding: "Bulgu görevi tek tek karara bağlanır."}
        assert "2 görev kapatıldı" in doc["message"] and "3 görev atlandı" in doc["message"]
        assert me.post("/api/v1/tasks/bulk-complete", json={"ids": []}, headers=CSRF).status_code == 422
        assert me.post("/api/v1/tasks/bulk-complete", json={"ids": [other]}).status_code == 403   # CSRF
    d = admin.get(f"/api/v1/tasks/{mine[0]}").json()
    assert (d["state"], d["outcome"], d["outcome_note"]) == ("done", "confirmed", "Kayıtlar güncel")
    assert d["events"][0]["detail"] == {"outcome": "confirmed", "bulk": True}
    assert admin.post("/api/v1/tasks/bulk-complete", json={"ids": [other]}, headers=CSRF).json()["done"] == [other]
