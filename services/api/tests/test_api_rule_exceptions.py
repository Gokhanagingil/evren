"""Kural istisnaları (K1.3, ADR-0047): API açar ve karar verir (dört göz), uzlaştırıcı uygular; her adım denetim izinde."""
from __future__ import annotations

import uuid

import psycopg

from .conftest import CSRF, make_client
from .scenarios import apply_pending_exceptions, make_review_item, make_wrong_merge

REASON = "Keşif ajanı bu sunucunun belleğini yanlış okuyor; üretici kaydı açıldı"


def _steward(user: str):
    return make_client(("evren_reader", "evren_data_steward"), user)


def _post(c, **body):
    return c.post("/api/v1/rules/exceptions", headers=CSRF,
                  json={"reason": REASON, "days": 30, "idempotency_key": f"t-{uuid.uuid4()}", **body})


def _ram(c, ci: str):
    return next((a["value"] for a in c.get(f"/api/v1/ci/{ci}").json()["attributes"] if a["attribute"] == "ram"), None)


def test_attribute_block_needs_a_second_person_and_the_reconciler_applies_and_lifts_it(client):
    ci, _links, _tag = make_wrong_merge()
    apply_pending_exceptions()  # ortak veritabanı: önceki çalışmalardan kalan işi boşalt
    assert _ram(client, ci) == 16384
    with _steward("istisna-acan") as a, _steward("istisna-onaylayan") as b:
        key = f"t-{uuid.uuid4()}"
        body = {"kind": "attribute_block", "ci_sys_id": ci, "attribute": "ram", "blocked_source": "vCenter",
                "reason": REASON, "days": 30, "idempotency_key": key}
        r = a.post("/api/v1/rules/exceptions", headers=CSRF, json=body)
        assert r.status_code == 201, r.text
        sid = r.json()["sys_id"]
        assert r.json()["status"] == "pending" and "onaya gönderildi" in r.json()["message"]
        assert a.post("/api/v1/rules/exceptions", headers=CSRF, json=body).json()["sys_id"] == sid  # yeniden oynatma
        assert apply_pending_exceptions() == []  # onaysız etki yok
        r = a.post(f"/api/v1/rules/exceptions/{sid}/decide", headers=CSRF, json={"decision": "approve"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "hazirlayan_onaylayamaz"
        mine = next(x for x in a.get("/api/v1/rules/exceptions").json()["items"] if x["sys_id"] == sid)
        assert mine["own"] and not mine["can_decide"]
        r = b.post(f"/api/v1/rules/exceptions/{sid}/decide", headers=CSRF, json={"decision": "approve", "note": "uygun"})
        assert r.status_code == 200 and r.json()["status"] == "active"
        assert b.post(f"/api/v1/rules/exceptions/{sid}/decide", headers=CSRF,
                      json={"decision": "reject", "note": "ikinci karar"}).status_code == 409
        assert apply_pending_exceptions() == ["exception_applied"]
        assert _ram(client, ci) is None  # başka kaynak belleği bildirmiyor: alan temizlendi
        detail = client.get(f"/api/v1/ci/{ci}").json()
        assert [x["status"] for x in detail["exceptions"]] == ["active"] and detail["can_except"] is False
        listed = next(x for x in b.get("/api/v1/rules/exceptions").json()["items"] if x["sys_id"] == sid)
        assert listed["can_revoke"] and listed["applied"] and listed["days_left"] >= 29
        r = b.post(f"/api/v1/rules/exceptions/{sid}/revoke", headers=CSRF, json={"note": "kaynakta düzeltildi"})
        assert r.status_code == 200 and r.json()["status"] == "revoked"
        assert b.post(f"/api/v1/rules/exceptions/{sid}/revoke", headers=CSRF, json={"note": "yeniden geri al"}).status_code == 409
    assert apply_pending_exceptions() == ["exception_lifted"]
    assert _ram(client, ci) == 16384
    closed = client.get("/api/v1/rules/exceptions", params={"status": "closed"}).json()
    assert next(x for x in closed["items"] if x["sys_id"] == sid)["status_label"] == "Geri alındı"
    with psycopg.connect() as conn:
        events = [r[0] for r in conn.execute("SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id",
                                             (f"rule_exception:{sid}",))]
        reasons = {r[0] for r in conn.execute("SELECT reason FROM audit.ci_change WHERE ci_sys_id = %s AND "
                                              "attribute = 'ram'", (ci,))}
    assert events == ["rule_exception_request", "rule_exception_decision", "rule_exception_revoke"]
    assert "exception" in reasons


def test_exception_requests_are_validated_and_need_rules_admin(client, reader):
    ci, _links, tag = make_wrong_merge()
    with _steward("istisna-dogrulayan") as a:
        cases = [
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "ram", "blocked_source": "BMC"}, 422,
             "kaynak_bildirmiyor"),
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "olmayan_alan", "blocked_source": "vCenter"}, 422,
             "alan_yok"),
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "sys_class_name", "blocked_source": "vCenter"},
             422, "alan_yok"),
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "ram", "blocked_source": "Zabbix"}, 422,
             "kaynak_bagli_degil"),
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "ram", "blocked_source": "Yok"}, 422, "kaynak_yok"),
            ({"kind": "attribute_block", "ci_sys_id": ci, "attribute": "ram"}, 422, "gecersiz_hedef"),
            ({"kind": "ignore_record", "data_source": "BMC", "source_key": f"wm-b-{tag}"}, 409, "bagli_kayit"),
            ({"kind": "ignore_record", "data_source": "BMC", "source_key": f"wm-b-{tag}", "ci_sys_id": ci}, 422,
             "gecersiz_hedef"),
            ({"kind": "no_merge", "data_source": "vCenter", "source_key": f"wm-v-{tag}", "ci_sys_id": ci}, 409,
             "once_ayirin"),
            ({"kind": "ignore_record", "data_source": "BMC", "source_key": "boyle-bir-kayit-yok"}, 404, "kayit_yok"),
        ]
        for body, status, code in cases:
            r = _post(a, **body)
            assert (r.status_code, r.json()["error"]["code"]) == (status, code), (body, r.text)
        for bad in ({"days": 0}, {"days": 366}, {"reason": "kısa"}):
            r = a.post("/api/v1/rules/exceptions", headers=CSRF, json={
                "kind": "ignore_record", "data_source": "BMC", "source_key": "x", "reason": REASON, "days": 30,
                "idempotency_key": f"t-{uuid.uuid4()}", **bad})
            assert r.status_code == 422, bad
        ok = _post(a, kind="attribute_block", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")
        assert ok.status_code == 201
        again = _post(a, kind="attribute_block", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")
        assert again.status_code == 409 and again.json()["error"]["code"] == "acik_istisna_var"
        assert a.post("/api/v1/rules/exceptions", json={}).status_code == 403  # CSRF başlığı yok
        r = a.post(f"/api/v1/rules/exceptions/{ok.json()['sys_id']}/decide", headers=CSRF, json={"decision": "reject"})
        assert r.status_code == 422  # ret gerekçesiz olmaz (önce not denetimi)
    r = _post(reader, kind="ignore_record", data_source="BMC", source_key="x")
    assert r.status_code == 403 and r.json()["error"]["code"] == "yetki_yok"
    assert reader.get("/api/v1/rules/exceptions").json()["can"] == {"request": False, "decide": False}


def test_no_merge_blocks_the_queue_decision_and_ignore_closes_the_queue_item(client):
    item, ci_a, zkey = make_review_item()
    apply_pending_exceptions()
    with _steward("kuyruk-istisna-acan") as a, _steward("kuyruk-istisna-onaylayan") as b, \
            make_client(("evren_reader", "evren_match_reviewer"), "kuyruk-analist") as analyst:
        assert analyst.get("/api/v1/match-queue").json()["can_except"] is False
        assert a.get("/api/v1/match-queue").json()["can_except"] is True
        nm = _post(a, kind="no_merge", data_source="Zabbix", source_key=zkey, ci_sys_id=ci_a).json()["sys_id"]
        assert b.post(f"/api/v1/rules/exceptions/{nm}/decide", headers=CSRF,
                      json={"decision": "approve"}).json()["status"] == "active"
        r = analyst.post(f"/api/v1/match-queue/{item}/decision", headers=CSRF, json={
            "decision": "merge", "ci_sys_id": ci_a, "idempotency_key": f"t-{uuid.uuid4()}"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "birlestirme_yasagi"
        ig = _post(a, kind="ignore_record", data_source="Zabbix", source_key=zkey).json()["sys_id"]
        b.post(f"/api/v1/rules/exceptions/{ig}/decide", headers=CSRF, json={"decision": "approve"})
    assert sorted(apply_pending_exceptions()) == ["exception_applied", "exception_applied"]
    with psycopg.connect() as conn:
        status = conn.execute("SELECT status FROM ingest.match_candidate WHERE sys_id = %s", (item,)).fetchone()[0]
    assert status == "expired"  # yok sayılan kaydın kuyruk kaydı kapandı


def test_rule_center_shows_the_exception_family_counts_and_pattern_hint(client):
    with _steward("birikim-acan") as a:
        for _ in range(3):
            ci, _links, _tag = make_wrong_merge()
            assert _post(a, kind="attribute_block", ci_sys_id=ci, attribute="ram",
                         blocked_source="vCenter").status_code == 201
        listing = a.get("/api/v1/rules/exceptions").json()
    hint = next(p for p in listing["patterns"] if p["attribute"] == "ram" and p["role"] == "Virtualization")
    assert hint["count"] >= 3 and "uzlaştırma önceliğini" in hint["message"]
    assert listing["counts"]["pending"] >= 3 and listing["finding_exceptions"]["href"] == "#/saglik/bulgular/istisna"
    fam = next(f for f in client.get("/api/v1/rules").json()["families"] if f["id"] == "exceptions")
    assert fam["tab"] == "istisnalar" and fam["editable"]
    imp = client.get("/api/v1/rules/impact").json()["exceptions"]
    assert imp["pending"] >= 3 and imp["active"] >= 0 and imp["ended"] >= 0
