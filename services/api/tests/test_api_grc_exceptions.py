"""GRC ile sıkı bağ: bulgu istisnası ↔ GRC politika istisnası (C1.7, F2-16, ADR-0088).

GRC kontrolüne bağlı kuralda sorumlunun "geçerli değil" kararı istisna değil istisna talebidir (bulgu açık kalır, yeni
görev açılmaz); Konfigürasyon yöneticisi istisnayı GRC'deki politika istisnasının koduyla verir. Kod GRC yansımasına
karşı denetlenir (yok, onaylı değil, başka kontrol, süresi dolmuş → 422); yansıma hiç eşitlenmemişse yalnız biçim
denetlenir ("doğrulanmadı"). Evren'deki istisna süresi GRC'dekini aşmaz. Bağlı olmayan kuralda eski davranış (doğrudan
süreli istisna) sürer. Veriler sentetiktir; GRC Platformu ile canlı kabul U10."""
from __future__ import annotations

import random
import uuid
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from .conftest import CSRF, make_client
from .scenarios import make_owned_ci

ADMIN = ("evren_reader", "evren_config_manager")
OWNER = "grc-ist-sahip-" + uuid.uuid4().hex[:6]
TAG = uuid.uuid4().hex[:6].upper()


def owner_db():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module")
def admin():
    with make_client(ADMIN, "grc-ist-yonetici") as c:
        yield c


@pytest.fixture(scope="module")
def ci_owner():
    with make_client(("evren_reader", "evren_ci_owner"), OWNER) as c:
        yield c


@pytest.fixture(scope="module")
def world():
    """İki kural: biri GRC kontrolüne bağlı (benzersiz GRC kimliği), biri bağsız. Yansıma durumu test sonunda geri
    yüklenir."""
    grc_id = random.randint(800_000, 899_999)
    with owner_db() as o:
        prior = o.execute("SELECT synced_at, items, error, tried_at FROM gov.grc_exception_sync").fetchone()
        rules = {}
        for key in ("linked", "plain"):
            rid = o.execute("""INSERT INTO insight.quality_rule (name, check_kind, scope_class, dimension, severity,
                                                               task_title, exception_days, created_by)
                               VALUES (%s, 'missing_fields', 'cmdb_ci_linux_server', 'compliance', 'high', 'Eksik', 90,
                                       'test') RETURNING sys_id""", (f"GRC istisna {key} {TAG}",)).fetchone()[0]
            o.execute("""INSERT INTO insight.quality_rule_run (rule, trigger, finished_at, status, in_scope, matched)
                         VALUES (%s, 'manual', now(), 'done', 5, 0)""", (rid,))
            rules[key] = rid
        o.execute("""INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note, created_by)
                     VALUES (%s, %s, %s, 'daily', 'GRC istisna testi bağı', 'test')""",
                  (f"quality:{rules['linked']}", grc_id, f"KTL-{grc_id}"))
    yield {"grc_id": grc_id, **rules}
    with owner_db() as o:
        o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE control = %s", (f"quality:{rules['linked']}",))
        o.execute("DELETE FROM gov.grc_exception WHERE code LIKE %s", (f"IST-T{TAG}-%",))
        o.execute("UPDATE gov.grc_exception_sync SET synced_at = %s, items = %s, error = %s, tried_at = %s", prior)


def finding_with_task(rule: str) -> tuple[str, str]:
    """Sahibi OWNER olan CI'da bulgu ve ona açılmış görev. Döner (bulgu, görev)."""
    ci, _name, user = make_owned_ci(OWNER)
    with owner_db() as o:
        fid = o.execute("INSERT INTO insight.finding (rule, ci_sys_id, details) VALUES (%s, %s, '{\"text\": \"Eksik\"}') "
                        "RETURNING sys_id", (rule, ci)).fetchone()[0]
        tid = o.execute("""INSERT INTO gov.task (kind, title, ci_sys_id, assignee_user, assignee_basis, due_at, source,
                                                 source_ref, dedup_key, channel, created_by, delivery_status)
                           VALUES ('finding', 'Eksik alan', %s, %s, 'owned_by', now() + interval '10 days', 'rule', %s,
                                   %s, 'evren', 'test', 'not_needed') RETURNING sys_id""",
                        (ci, user, fid, f"rule:{rule}:{ci}")).fetchone()[0]
    return fid, tid


def finding_row(fid: str) -> dict:
    with owner_db() as o:
        cur = o.execute("SELECT * FROM insight.finding WHERE sys_id = %s", (fid,))
        return dict(zip([d.name for d in cur.description], cur.fetchone(), strict=True))


def mirror(rows: list[tuple[str, str, int | None, date | None]]) -> None:
    with owner_db() as o:
        for code, status, control, end in rows:
            o.execute("""INSERT INTO gov.grc_exception (code, title, control_id, end_date, status)
                         VALUES (%s, 'Test istisnası', %s, %s, %s)
                         ON CONFLICT (code) DO UPDATE SET status = EXCLUDED.status, control_id = EXCLUDED.control_id,
                                                          end_date = EXCLUDED.end_date""", (code, control, end, status))
        o.execute("UPDATE gov.grc_exception_sync SET synced_at = now(), items = 1, error = NULL")


def test_not_applicable_on_grc_linked_rule_is_a_request_not_an_exception(admin, ci_owner, world):
    fid, tid = finding_with_task(world["linked"])
    task = ci_owner.get(f"/api/v1/tasks/{tid}").json()
    assert task["finding"]["grc"] == f"KTL-{world['grc_id']}"
    assert "istisna talebi" in next(o["label"] for o in task["outcomes"] if o["id"] == "not_applicable")
    r = ci_owner.post(f"/api/v1/tasks/{tid}/complete", json={"outcome": "not_applicable",
                                                             "note": "Bu sunucu göç sonrası kapanacak"}, headers=CSRF)
    assert r.status_code == 200, r.text
    f = finding_row(fid)
    assert f["state"] == "open" and f["exception_requested_by"] and f["exception_request_note"].startswith("Bu sunucu")
    detail = admin.get(f"/api/v1/quality/findings/{fid}").json()
    assert detail["exception_request"]["note"].startswith("Bu sunucu") and detail["grc"]["id"] == world["grc_id"]
    assert detail["can_except"] is True and detail["can_reopen"] is True
    listed = admin.get("/api/v1/quality/findings", params={"state": "open", "requested": "true",
                                                           "rule": world["linked"]}).json()
    assert [i["sys_id"] for i in listed["items"]] == [fid] and listed["counts"]["requested"] >= 1
    # talep reddedilir: bulgu açık kalır, talep temizlenir (kural sorumluya yeniden görev açar)
    rej = admin.post(f"/api/v1/quality/findings/{fid}/reopen", json={"reason": "GRC'de istisna yok; yükseltilmeli"},
                     headers=CSRF)
    assert rej.status_code == 200, rej.text
    assert finding_row(fid)["exception_requested_at"] is None


def test_exception_on_linked_rule_needs_grc_code_checked_against_mirror(admin, world):
    with owner_db() as o:
        o.execute("UPDATE gov.grc_exception_sync SET synced_at = NULL, items = 0")
    fid, _ = finding_with_task(world["linked"])
    url = f"/api/v1/quality/findings/{fid}/exception"
    no_code = admin.post(url, json={"reason": "Bilinçli kabul edilen durum", "days": 90}, headers=CSRF)
    assert no_code.status_code == 422 and no_code.json()["error"]["code"] == "grc_istisna_gerekli"
    bad = admin.post(url, json={"reason": "Bilinçli kabul edilen durum", "grc_exception": "IST 2026"}, headers=CSRF)
    assert bad.status_code == 422  # biçim
    # yansıma hiç eşitlenmedi: kod yalnız biçimce kabul edilir, kanıtta doğrulanmadı
    ok = admin.post(url, json={"reason": "Bilinçli kabul edilen durum", "days": 90,
                               "grc_exception": f"IST-T{TAG}-1"}, headers=CSRF)
    assert ok.status_code == 200 and ok.json()["grc_verified"] is None and "doğrulanamadı" in ok.json()["message"]
    assert finding_row(fid)["grc_exception"] == f"IST-T{TAG}-1"

    end = date.today() + timedelta(days=20)
    mirror([(f"IST-T{TAG}-2", "approved", world["grc_id"], end), (f"IST-T{TAG}-3", "expired", world["grc_id"], end),
            (f"IST-T{TAG}-4", "approved", world["grc_id"] + 1, end),
            (f"IST-T{TAG}-5", "approved", world["grc_id"], date.today() - timedelta(days=1))])
    fid2, _ = finding_with_task(world["linked"])
    url2 = f"/api/v1/quality/findings/{fid2}/exception"
    body = {"reason": "Bilinçli kabul edilen durum", "days": 365}
    for code, err in ((f"IST-T{TAG}-9", "grc_istisna_yok"), (f"IST-T{TAG}-3", "grc_istisna_onayli_degil"),
                      (f"IST-T{TAG}-4", "grc_istisna_baska_kontrol"), (f"IST-T{TAG}-5", "grc_istisna_suresi_doldu")):
        r = admin.post(url2, json={**body, "grc_exception": code}, headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == err, (code, r.text)
    detail = admin.get(f"/api/v1/quality/findings/{fid2}").json()
    assert [e["code"] for e in detail["grc_exceptions"]] == [f"IST-T{TAG}-2"] and detail["grc_sync"]["synced_at"]
    good = admin.post(url2, json={**body, "grc_exception": f"IST-T{TAG}-2"}, headers=CSRF)
    assert good.status_code == 200 and good.json()["grc_verified"] is True
    until = finding_row(fid2)["exception_until"]
    assert until.date() == end and until < datetime.now(UTC) + timedelta(days=365)  # GRC'deki bitişi aşmaz


def test_code_can_be_added_to_an_exception_given_before_the_link(admin, world):
    fid, _ = finding_with_task(world["linked"])
    with owner_db() as o:  # bağ kurulmadan önce verilmiş, kodsuz istisna
        o.execute("""UPDATE insight.finding SET state = 'excepted', exception_until = now() + interval '30 days',
                            exception_by = 'eski-yonetici', exception_note = 'Bağdan önce verildi' WHERE sys_id = %s""",
                  (fid,))
    detail = admin.get(f"/api/v1/quality/findings/{fid}").json()
    assert detail["can_except"] is True and detail["exception"]["grc_exception"] is None
    r = admin.post(f"/api/v1/quality/findings/{fid}/exception",
                   json={"reason": "GRC istisnasına bağlandı", "grc_exception": f"IST-T{TAG}-2"}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert finding_row(fid)["grc_exception"] == f"IST-T{TAG}-2"
    again = admin.post(f"/api/v1/quality/findings/{fid}/exception",
                       json={"reason": "İkinci kez bağlanmaya çalışıldı", "grc_exception": f"IST-T{TAG}-2"},
                       headers=CSRF)
    assert again.status_code == 409  # kodlu istisna yeniden verilmez


def test_unlinked_rule_keeps_direct_time_limited_exception(ci_owner, world):
    fid, tid = finding_with_task(world["plain"])
    task = ci_owner.get(f"/api/v1/tasks/{tid}").json()
    assert task["finding"]["grc"] is None and "süreli istisna" in task["outcomes"][1]["label"]
    r = ci_owner.post(f"/api/v1/tasks/{tid}/complete", json={"outcome": "not_applicable",
                                                             "note": "Test ortamındaki bilinçli durum"}, headers=CSRF)
    assert r.status_code == 200, r.text
    f = finding_row(fid)
    assert f["state"] == "excepted" and f["exception_requested_at"] is None and f["grc_exception"] is None


def test_reader_cannot_grant_exception(world):
    fid, _ = finding_with_task(world["linked"])
    with make_client(("evren_reader",), "grc-ist-okuyucu") as c:
        r = c.post(f"/api/v1/quality/findings/{fid}/exception",
                   json={"reason": "Yetkisiz istisna denemesi", "grc_exception": f"IST-T{TAG}-2"}, headers=CSRF)
    assert r.status_code == 403
    assert finding_row(fid)["state"] == "open"
