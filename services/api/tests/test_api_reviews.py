"""Uygulama sahibinin dönemsel gözden geçirmesi (C1.6, F1-37, ADR-0087): kampanyanın kontrol listesi panelden; kontrol
listeli görev yalnız gözden geçirme ekranından teyit edilir (bütün maddeler, beyan); teyit değiştirilemez bir kanıttır
(kişi, an, maddeler, beyan, kaydın anlık görüntüsü ve özeti, yapılan değişiklikler); değişiklik varsa "düzeltildi";
sahibin teyidi sahiplik onayını da yeniler; beyan kişiseldir; kanıt kampanya sonucuyla GRC'ye gider. Veriler sentetiktir."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.controls import evaluate_campaign

from .conftest import CSRF, make_client
from .scenarios import apply_pending_attestations, apply_pending_edits, make_owned_ci

ADMIN = ("evren_reader", "evren_config_manager")
OWNER = "gg-sahip-" + uuid.uuid4().hex[:6]
ITEMS = ["Sahip ve destek grubu doğru.", "Çalıştığı sunucular ve ilişkiler doğru.", "Sürüm ve tür bilgisi güncel."]


def key() -> str:
    return f"gg-{uuid.uuid4().hex}"


@pytest.fixture(scope="module")
def admin():
    with make_client(ADMIN, "gg-yonetici") as c:
        yield c


@pytest.fixture(scope="module")
def owner():
    with make_client(("evren_reader", "evren_ci_owner"), OWNER) as c:
        yield c


def _campaign(admin, checklist=ITEMS) -> str:
    r = admin.post("/api/v1/campaigns", json={
        "name": f"Gözden geçirme {uuid.uuid4().hex[:6]}", "kind": "attestation", "title": "Uygulamanızı gözden geçirin",
        "scope_class": "cmdb_ci_linux_server", "scope_query": "nameSTARTSWITHonay-", "frequency": "quarterly",
        "checklist": checklist, "idempotency_key": key()}, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()["sys_id"]


def _task(campaign: str, ci: str, user: str, *, minutes_ago: int = 5) -> str:
    with psycopg.connect(autocommit=True) as c:
        return c.execute(
            """INSERT INTO gov.task (kind, title, ci_sys_id, assignee_user, assignee_basis, due_at, source, source_ref,
                                     dedup_key, channel, created_by, created_at, delivery_status)
               VALUES ('attestation', 'Uygulamanızı gözden geçirin', %s, %s, 'owned_by', now() + interval '20 days',
                       'campaign', %s, %s, 'evren', 'test', %s, 'not_needed') RETURNING sys_id""",
            (ci, user, campaign, f"campaign:{campaign}:{ci}", datetime.now(UTC) - timedelta(minutes=minutes_ago))
        ).fetchone()[0]


def test_checklist_is_validated_and_template_offered(admin):
    meta = admin.get("/api/v1/campaigns").json()
    t = next(x for x in meta["templates"] if x["id"] == "uygulama-gozden-gecirme")
    assert t["scope_class"] == "cmdb_ci_business_app" and len(t["checklist"]) == 5
    bad = admin.post("/api/v1/campaigns", json={
        "name": "Bozuk liste", "kind": "attestation", "title": "Gözden geçirin", "scope_class": "cmdb_ci_appl",
        "frequency": "quarterly", "checklist": ["Aynı madde.", "aynı  madde."], "idempotency_key": key()}, headers=CSRF)
    assert bad.status_code == 422 and "tekrar" in json.dumps(bad.json(), ensure_ascii=False)
    cid = _campaign(admin)
    got = admin.get(f"/api/v1/campaigns/{cid}").json()
    assert got["checklist"] == ITEMS and got["reviews"] == 0
    upd = admin.patch(f"/api/v1/campaigns/{cid}", json={"checklist": [*ITEMS, "Erişimler gözden geçirildi."]},
                      headers=CSRF)
    assert upd.status_code == 200 and admin.get(f"/api/v1/campaigns/{cid}").json()["checklist"][-1].startswith("Erişim")


def test_review_records_evidence_closes_task_and_renews_attestation(admin, owner, reader):
    ci, name, user = make_owned_ci(OWNER)
    cid = _campaign(admin)
    tid = _task(cid, ci, user)
    # Düz karar kapalı: teyit yalnız gözden geçirme ekranından
    detail = owner.get(f"/api/v1/tasks/{tid}").json()
    assert detail["review"]["required"] and detail["review"]["can_review"]
    assert {o["id"] for o in detail["outcomes"]} == {"not_applicable", "rejected"}
    plain = owner.post(f"/api/v1/tasks/{tid}/complete", json={"outcome": "confirmed"}, headers=CSRF)
    assert plain.status_code == 409 and plain.json()["error"]["code"] == "gozden_gecirme_gerekli"
    bulk = owner.post("/api/v1/tasks/bulk-complete", json={"ids": [tid]}, headers=CSRF).json()
    assert bulk["done"] == [] and "tek tek" in bulk["skipped"][0]["reason"]
    # Ekran: maddeler, beyan, değişiklik yok
    view = owner.get(f"/api/v1/tasks/{tid}/review").json()
    assert view["checklist"] == ITEMS and name in view["statement"] and view["changes"] == []
    assert view["can_review"] and view["review"] is None
    # Eksik madde ve beyansız teyit reddedilir; yalnız sorumlu teyit eder
    miss = owner.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 2], "acknowledged": True,
                                                           "idempotency_key": key()}, headers=CSRF)
    assert miss.status_code == 422 and "2." in miss.json()["error"]["message"]
    noack = owner.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 1, 2], "idempotency_key": key()},
                       headers=CSRF)
    assert noack.status_code == 422 and noack.json()["error"]["code"] == "beyan_gerekli"
    other = admin.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 1, 2], "acknowledged": True,
                                                            "idempotency_key": key()}, headers=CSRF)
    assert other.status_code == 403 and other.json()["error"]["code"] == "kisisel_beyan"
    assert reader.get(f"/api/v1/tasks/{tid}/review").status_code == 404  # varlığı sızmaz
    ok = owner.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 1, 2], "acknowledged": True,
                                                         "idempotency_key": key()}, headers=CSRF)
    assert ok.status_code == 201, ok.text
    res = ok.json()
    assert res["outcome"] == "confirmed" and res["attestation"] and "Sahiplik onayınız" in res["message"]
    # Kanıt: anlık görüntünün özeti kararlı JSON'un SHA-256'sı; satır değişmez
    with psycopg.connect(autocommit=True) as c:
        row = c.execute("SELECT snapshot, snapshot_sha256, checklist, statement, reviewer_user FROM gov.task_review "
                        "WHERE sys_id = %s", (res["sys_id"],)).fetchone()
        canon = json.dumps(row[0], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        assert hashlib.sha256(canon.encode()).hexdigest() == row[1] == res["snapshot_sha256"]
        assert row[0]["ci"]["sys_id"] == ci and row[0]["fields"]["used_for"] == "Production"
        assert [i["checked"] for i in row[2]] == [True, True, True] and name in row[3] and row[4] == user
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE gov.task_review SET note = 'x' WHERE sys_id = %s", (res["sys_id"],))
        state = c.execute("SELECT state, outcome FROM gov.task WHERE sys_id = %s", (tid,)).fetchone()
        assert state == ("done", "confirmed")
        assert c.execute("SELECT count(*) FROM audit.security_event WHERE action = 'task_review' "
                         "AND resource = %s", (f"task:{tid}",)).fetchone()[0] == 1
    assert apply_pending_attestations() == ["attest_applied"]
    assert reader.get(f"/api/v1/ci/{ci}").json()["attestation"]["state"] == "valid"
    done = owner.get(f"/api/v1/tasks/{tid}/review").json()
    assert done["review"]["outcome"] == "confirmed" and not done["can_review"]
    assert owner.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 1, 2], "acknowledged": True,
                                                           "idempotency_key": key()}, headers=CSRF).status_code == 409


def test_changes_during_review_make_it_corrected_and_reach_grc_evidence(admin, owner):
    ci, _name, user = make_owned_ci(OWNER)
    cid = _campaign(admin)
    tid = _task(cid, ci, user, minutes_ago=30)
    with psycopg.connect(autocommit=True) as c:  # gözden geçirme sırasında elle düzeltme (API'nin yazdığı gibi)
        c.execute("INSERT INTO ingest.manual_edit (ci_sys_id, attributes, note, requested_by) VALUES (%s, %s, %s, %s)",
                  (ci, Jsonb({"short_description": "Bordro uygulaması"}), "Gözden geçirmede düzeltildi", f"dev:{OWNER}"))
        run = c.execute("INSERT INTO gov.campaign_run (campaign, trigger, status, in_scope, created, already_open, "
                        "unassigned, finished_at) VALUES (%s, 'manual', 'done', 1, 1, 0, 0, now()) RETURNING id",
                        (cid,)).fetchone()[0]
        c.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, 'evren:gorev', 'created', %s)",
                  (tid, Jsonb({"run": run})))
    view = owner.get(f"/api/v1/tasks/{tid}/review").json()
    assert [(x["kind"], x["status"], x["labels"]) for x in view["changes"]] == [("edit", "pending", ["Kısa açıklama"])]
    ok = owner.post(f"/api/v1/tasks/{tid}/review", json={"checked": [0, 1, 2], "acknowledged": True,
                                                         "note": "Açıklama düzeltildi.", "idempotency_key": key()},
                    headers=CSRF)
    assert ok.status_code == 201 and ok.json()["outcome"] == "corrected"
    with psycopg.connect(autocommit=True) as c:
        result = evaluate_campaign(c, cid)
    assert result is not None and result.status == "pass" and result.extra["reviews"][0]["ci"] == ci
    rv = result.extra["reviews"][0]
    assert (rv["outcome"], rv["checklist"], rv["changes"]) == ("corrected", "3/3", 1) and len(rv["snapshot_sha256"]) == 64
    assert "kontrol listesiyle gözden geçirilerek" in result.why and result.provenance["counts"]["reviews"] == 1
    from evren_core.grc import snapshot_content
    assert snapshot_content(result, grc_control_id=7, grc_control_label="CMDB-08")["reviews"][0]["review"] == rv["review"]
    # bekleyen elle düzenlemeyi ve sahiplik onayını uzlaştırıcı uygulasın: sonraki sınamalar (ör. test_edit) ve bu
    # dosyanın yeniden çalışması temiz kuyruk bekler
    assert any("uygulandı" in x for x in apply_pending_edits())
    assert "attest_applied" in apply_pending_attestations()
