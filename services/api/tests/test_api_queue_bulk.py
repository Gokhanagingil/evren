"""Eşleştirme kuyruğunda toplu karar ve atama (F1-29, ADR-0049).

Toplu karar tek kararın kurallarını kayıt başına uygular ve daha sıkıdır: zayıf veya birbirine yakın adaylarla
birleştirme atlanır. Önizleme yazmaz; uygulama gerekçe ister, tekrar güvenlidir, kayıtlar aynı toplu karar kimliğini
taşır ve uzlaştırıcı kararı her zamanki yoldan uygular. Atama kişiye ve/veya gruba yapılır, "bana atananlar" süzülür.
"""
from __future__ import annotations

import json
import uuid

import psycopg

from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

from .conftest import CSRF, REPO, make_client
from .scenarios import make_review_item


def _strong(item: str, target: str, probability: float = 0.9) -> None:
    """İnceleme kaydını tek güçlü adaylı yap (puanlamayla REVIEW'a düşmüş, ikinci adayı olmayan kayıt gibi)."""
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE ingest.match_candidate SET candidates = %s::jsonb, candidate_ci = %s WHERE sys_id = %s",
                     (json.dumps([{"sys_id": target, "probability": probability}]), target, item))


def _status(item: str) -> tuple[str, str | None, object]:
    with psycopg.connect(autocommit=True) as conn:
        return conn.execute("SELECT status, decision_ci, decision_batch FROM ingest.match_candidate WHERE sys_id = %s",
                            (item,)).fetchone()


def test_bulk_preview_then_decision_applies_only_safe_items(client, reader):
    strong, target, strong_key = make_review_item()
    _strong(strong, target)
    weak, wtarget, _ = make_review_item()
    _strong(weak, wtarget, 0.3)
    close, _, _ = make_review_item()  # iki eşit aday: hangisi olduğu belirsiz
    ids = [strong, weak, close]

    assert reader.post("/api/v1/match-queue/bulk-preview", json={"ids": ids, "decision": "merge"},
                       headers=CSRF).status_code == 403
    pv = client.post("/api/v1/match-queue/bulk-preview", json={"ids": ids, "decision": "merge"}, headers=CSRF)
    assert pv.status_code == 200
    doc = pv.json()
    by = {x["id"]: x for x in doc["items"]}
    assert doc["ok_count"] == 1 and doc["skipped_count"] == 2
    assert by[strong]["ok"] and by[strong]["target"]["sys_id"] == target
    assert "zayıf" in by[weak]["reason"] and "çok yakın" in by[close]["reason"]
    assert _status(strong)[0] == "open"  # önizleme yazmaz

    body = {"ids": ids, "decision": "merge", "idempotency_key": f"t-{uuid.uuid4().hex}"}
    short = client.post("/api/v1/match-queue/bulk-decision", json={**body, "note": "kısa"}, headers=CSRF)
    assert short.status_code == 422 and _status(strong)[0] == "open"
    note = "Aynı keşif çalışması, seri numarası doğrulandı"
    ok = client.post("/api/v1/match-queue/bulk-decision", json={**body, "note": note}, headers=CSRF)
    assert ok.status_code == 200
    res = ok.json()
    assert res["applied"] == 1 and {s["id"] for s in res["skipped"]} == {weak, close} and res["replayed"] is False
    status, ci, batch = _status(strong)
    assert (status, ci, str(batch)) == ("accepted", target, res["batch"])
    assert _status(close)[0] == "open" and _status(weak)[0] == "open"
    again = client.post("/api/v1/match-queue/bulk-decision", json={**body, "note": note}, headers=CSRF).json()
    assert again["replayed"] is True and again["batch"] == res["batch"]

    # Hiçbiri uygun değilse boş toplu karar kaydedilmez
    none = client.post("/api/v1/match-queue/bulk-decision", headers=CSRF,
                       json={"ids": [close], "decision": "merge", "note": note, "idempotency_key": f"t-{uuid.uuid4().hex}"})
    assert none.status_code == 422 and none.json()["error"]["code"] == "uygun_kayit_yok"
    # Belirsiz kayıt için "yeni CI" toplu kararı uygundur
    new = client.post("/api/v1/match-queue/bulk-decision", headers=CSRF,
                      json={"ids": [close, strong], "decision": "new_ci", "note": "Farklı sunucular; ad tesadüfi",
                            "idempotency_key": f"t-{uuid.uuid4().hex}"}).json()
    assert new["applied"] == 1 and new["skipped"][0]["reason"] == "Karar zaten verilmiş."
    assert _status(close)[0] == "created_new"

    with psycopg.connect(autocommit=True) as conn:
        events = conn.execute("""SELECT action, detail->>'batch', detail->>'applied' FROM audit.security_event
                                  WHERE resource IN (%s, %s) ORDER BY id""",
                              (f"match_candidate:{strong}", f"match_batch:{res['batch']}")).fetchall()
        assert ("match_decision", res["batch"], None) in events and ("match_bulk_decision", None, "1") in events
        # Uzlaştırıcı toplu kararı tek karar gibi uygular
        conn.execute("SET ROLE evren_app_reconciler")
        ReconcilerStore(conn, load_metadata(REPO / "metadata")).apply_decisions()
        link = conn.execute("SELECT ci_sys_id, method FROM ingest.identity_link WHERE data_source = 'Zabbix' "
                            "AND source_key = %s AND active", (strong_key,)).fetchone()
    assert link == (target, "manual")


def test_bulk_rules_follow_single_decision_kinds(client):
    item, _, _ = make_review_item()
    pv = client.post("/api/v1/match-queue/bulk-preview", json={"ids": [item, uuid.uuid4().hex],
                                                                 "decision": "fix_at_source"}, headers=CSRF).json()
    reasons = {x["id"]: x["reason"] for x in pv["items"]}
    assert "kaynakta düzeltilmez" in reasons[item] and "bulunamadı" in next(r for r in reasons.values() if r != reasons[item])
    too_many = client.post("/api/v1/match-queue/bulk-preview", headers=CSRF,
                           json={"ids": [uuid.uuid4().hex for _ in range(201)], "decision": "defer"})
    assert too_many.status_code == 422
    bad = client.post("/api/v1/match-queue/bulk-preview", json={"ids": ["X" * 32], "decision": "defer"}, headers=CSRF)
    assert bad.status_code == 422 and "X" * 32 not in bad.text


def test_assign_to_me_group_and_clear(reader):
    item, _, _ = make_review_item()
    login = f"atama-{uuid.uuid4().hex[:8]}"  # kendi kişisi: başka testlerin oturum kullanıcısını eşlemez
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (%s, %s, 'Atama Testi', 'evren')",
                     (uuid.uuid4().hex, login))
        group = conn.execute("SELECT sys_id, name FROM ref.sys_user_group WHERE active ORDER BY name LIMIT 1").fetchone()
    key = lambda: f"t-{uuid.uuid4().hex}"  # noqa: E731

    assert reader.post("/api/v1/match-queue/assign", json={"ids": [item], "me": True, "idempotency_key": key()},
                       headers=CSRF).status_code == 403
    with make_client(("evren_reader", "evren_match_reviewer"), login) as client:
        r = client.post("/api/v1/match-queue/assign", json={"ids": [item], "me": True, "idempotency_key": key()},
                        headers=CSRF)
        assert r.status_code == 200 and r.json()["assigned"] == 1 and r.json()["user"] == "Atama Testi"
        mine = client.get("/api/v1/match-queue?assigned=me").json()
        assert item in {q["id"] for q in mine["items"]} and mine["assigned_to_me"] >= 1
        detail = client.get(f"/api/v1/match-queue/{item}").json()
        assert detail["assigned"]["user"]["name"] == "Atama Testi" and detail["assigned"]["by"] == f"dev:{login}"
        assert item not in {q["id"] for q in client.get("/api/v1/match-queue?assigned=none").json()["items"]}
        attention = client.get("/api/v1/admin/attention").json()["items"]
        assert any(i["id"] == "queue_assigned" and i["count"] >= 1 for i in attention)

        if group:
            g = client.post("/api/v1/match-queue/assign", headers=CSRF,
                            json={"ids": [item], "group": group[0], "idempotency_key": key()}).json()
            assert g["group"] == group[1] and client.get(f"/api/v1/match-queue/{item}").json()["assigned"]["user"] is None
        missing = client.post("/api/v1/match-queue/assign", headers=CSRF,
                              json={"ids": [item], "user": uuid.uuid4().hex, "idempotency_key": key()})
        assert missing.status_code == 422 and missing.json()["error"]["code"] == "kisi_yok"
        cleared = client.post("/api/v1/match-queue/assign", json={"ids": [item], "idempotency_key": key()},
                              headers=CSRF).json()
        assert cleared["assigned"] == 1 and "kaldırıldı" in cleared["message"]
        assert client.get(f"/api/v1/match-queue/{item}").json()["assigned"] is None
        assert item in {q["id"] for q in client.get("/api/v1/match-queue?assigned=none").json()["items"]}
        assert client.get("/api/v1/match-queue?assigned=herkes").status_code == 400
    # Kişi kaydı olmayan oturum kendine atayamaz
    with make_client(("evren_reader", "evren_match_reviewer"), f"kayitsiz-{uuid.uuid4().hex[:6]}") as nobody:
        r = nobody.post("/api/v1/match-queue/assign", json={"ids": [item], "me": True, "idempotency_key": key()},
                        headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "kisi_eslenemedi"


def test_api_role_can_update_only_assignment_and_decision_columns():
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_api")
        conn.execute("UPDATE ingest.match_candidate SET assigned_at = assigned_at, decision_batch = decision_batch WHERE false")
        for stmt in ("UPDATE ingest.match_candidate SET candidates = '[]' WHERE false",
                     "UPDATE ingest.match_candidate SET applied_at = now() WHERE false"):
            try:
                conn.execute(stmt)
            except psycopg.errors.InsufficientPrivilege:
                continue
            raise AssertionError(f"API rolü yazabilmemeli: {stmt}")


def test_schema_role_without_reviewer_cannot_bulk_decide():
    with make_client(("evren_reader", "evren_schema_designer"), "tasarimci-kuyruk") as c:
        r = c.post("/api/v1/match-queue/bulk-preview", json={"ids": [uuid.uuid4().hex], "decision": "defer"}, headers=CSRF)
    assert r.status_code == 403
