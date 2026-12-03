"""Kurum politikalarının panelden yönetimi (Z1.3, F3-10, ADR-0067): görünüm, yetki ayrımı, etki provası, dört göz,
yayından hemen sonra yürürlük, onay karşılaştırması ve geri alma. Veriler sentetiktir.

Yalıtım: yayınlanan set silinemez; dondurma dönemi uzak geleceğe (2031) konur ve test sonunda geri alma setiyle eski
değere dönülür. Öteki testlerin değişiklikleri (yarın, gelecek hafta) bu dönemden etkilenmez.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from .conftest import CSRF, make_client

FAR_START = datetime(2031, 6, 10, 20, 0, tzinfo=UTC)
FAR_END = datetime(2031, 6, 10, 22, 0, tzinfo=UTC)


def _base_freeze(c) -> list[dict]:
    return c.get("/api/v1/policies/change_risk").json()["raw"]["freeze"]


def _new_freeze(c, name: str) -> list[dict]:
    return [*_base_freeze(c), {"name": name, "start": "2031-06-01T00:00:00+03:00", "end": "2031-06-30T00:00:00+03:00",
                               "level": "high"}]


def _set(changes: list[dict], name: str = "Politika testi") -> dict:
    return {"name": name, "description": "Z1.3 testi", "changes": changes, "idempotency_key": f"pol-{uuid.uuid4().hex}"}


@pytest.fixture(scope="module")
def far_change():
    """Uzak gelecekte, CI'ı olmayan, ServiceNow'da onayı istenmemiş planlı değişiklik (yalnız bu test görür)."""
    tag = uuid.uuid4().hex[:6]
    number = f"CHGPOL{tag}"
    group = uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as o:
        o.execute("""INSERT INTO ref.sn_change_request (sys_id, number, short_description, type, state, approval,
                                                        start_date, end_date, sys_updated_on)
                     VALUES (%s, %s, 'Politika testi', 'normal', 'scheduled', 'not_requested', %s, %s, now())""",
                  (uuid.uuid4().hex, number, FAR_START, FAR_END))
        o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (group, f"DDK {tag}"))
    return {"number": number, "group": group, "group_name": f"DDK {tag}", "tag": tag}


def test_policy_view_shows_values_and_rights(reader):
    doc = reader.get("/api/v1/policies/change_risk").json()
    assert doc["label"] == "Değişiklik politikası" and doc["can"] == {"draft": False, "approve": False}
    assert any(f["name"] == "Yıl sonu dondurması" and f["level_tr"] == "Yüksek" for f in doc["freeze"])
    assert [r["level"] for r in doc["approval"]["levels"]] == ["high", "medium", "low"]
    assert doc["approval"]["preapproved_tr"] == ["Standart"] and doc["thresholds"]["stale_days"] == 30
    assert reader.get("/api/v1/policies/sn_sync").status_code == 404  # panelden düzenlenmeyen politika
    with make_client(("evren_policy_manager",), "pol-gorunum") as c:
        assert c.get("/api/v1/me").json()["can"]["policy_draft"] is True
        assert c.get("/api/v1/policies").json()["can"] == {"draft": True, "approve": True}


def test_policy_rights_are_separate_from_schema_rights(reader):
    change = {"op": "set_policy", "table": "change_risk", "element": "stale_days", "payload": {"value": 45}}
    assert reader.post("/api/v1/schema/policy-preview", json={"changes": [change]}, headers=CSRF).status_code == 403
    with make_client(("evren_schema_designer",), "pol-sema") as c:
        r = c.post("/api/v1/schema/change-sets", json=_set([change]), headers=CSRF)
        assert r.status_code == 403  # şema tasarımcısı politika setini açamaz
    with make_client(("evren_policy_manager",), "pol-ayrim") as c:
        choice = {"op": "add_choice", "table": "cmdb_ci", "element": "used_for",
                  "payload": {"value": "Lab", "label_tr": "Laboratuvar"}}
        r = c.post("/api/v1/schema/change-sets", json=_set([choice]), headers=CSRF)
        assert r.status_code == 403  # politika yöneticisi sınıf/alan değiştiremez
        r = c.post("/api/v1/schema/change-sets", json=_set([change, choice]), headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "karisik_set"


def test_invalid_policy_values_are_explained(far_change):
    with make_client(("evren_policy_manager",), "pol-gecersiz") as c:
        bad = {"op": "set_policy", "table": "change_risk", "element": "freeze",
               "payload": {"value": [{"name": "Ters", "start": "2031-06-30T00:00:00+03:00",
                                      "end": "2031-06-01T00:00:00+03:00"}]}}
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [bad]}, headers=CSRF).json()
        assert doc["ok"] is False and any("bitiş sonra" in e for e in doc["errors"])
        shape = {"op": "set_policy", "table": "change_risk", "element": "stale_days", "payload": {"days": 3}}
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [shape]}, headers=CSRF).json()
        assert doc["ok"] is False and any("value" in e for e in doc["errors"])
        rule = {"op": "set_staleness_rule", "table": "cmdb_ci_server",
                "payload": {"stale_after_days": 10, "absent_candidate_after_days": 20}}
        r = c.post("/api/v1/schema/policy-preview", json={"changes": [rule]}, headers=CSRF)
        assert r.status_code == 422 and "yalnızca politika" in r.json()["error"]["message"]


def test_preview_shows_which_upcoming_changes_move(far_change):
    with make_client(("evren_policy_manager",), "pol-prova") as c:
        change = {"op": "set_policy", "table": "change_risk", "element": "freeze",
                  "payload": {"value": _new_freeze(c, f"Test dondurması {far_change['tag']}")}}
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [change]}, headers=CSRF).json()
    assert doc["ok"] is True, doc
    dry = doc["dry_run"]
    assert {"from": "medium", "to": "high", "count": 1} in dry["transitions"] or any(
        t["from"] == "medium" and t["to"] == "high" for t in dry["transitions"])
    assert any(s["number"] == far_change["number"] and s["to_tr"] == "Yüksek" for s in dry["samples"])
    assert dry["notes"][-1].startswith("Yayınlanınca hemen geçerli olur")
    assert doc["changes"][0].startswith("Değişiklik politikası: Dondurma takvimi →")


def test_publish_takes_effect_immediately_with_four_eyes_and_reverts(reader, far_change):
    name = f"Test dondurması {far_change['tag']}"
    with make_client(("evren_policy_manager",), "pol-hazirlayan") as prep, \
            make_client(("evren_policy_manager",), "pol-onaylayan") as appr:
        before = reader.get(f"/api/v1/changes/{far_change['number']}").json()
        assert before["risk"]["level"] == "medium" and before["approval"]["status"] == "missing"
        changes = [{"op": "set_policy", "table": "change_risk", "element": "freeze",
                    "payload": {"value": _new_freeze(prep, name)}},
                   {"op": "set_policy", "table": "change_risk", "element": "approval",
                    "payload": {"value": {"low": {"required": False}, "medium": {"required": True},
                                          "high": {"required": True, "groups": [far_change["group"]]},
                                          "preapproved_types": ["standard"]}}}]
        r = prep.post("/api/v1/schema/change-sets", json=_set(changes, "Test dondurma dönemi"), headers=CSRF)
        assert r.status_code == 201 and r.json()["family"] == "policy", r.text
        sid = r.json()["id"]
        pending = prep.get("/api/v1/policies/change_risk").json()["open_sets"]
        assert any(s["id"] == sid and s["mine"] and "Dondurma takvimi" in s["sections"] for s in pending)
        assert prep.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF).status_code == 200
        r = prep.post(f"/api/v1/schema/change-sets/{sid}/approve", json={"note": "kendi setim"}, headers=CSRF)
        assert r.status_code == 403 and r.json()["error"]["code"] == "hazirlayan_onaylayamaz"
        attention = appr.get("/api/v1/admin/attention").json()
        assert any(i["id"] == "policy_review" for i in attention["items"]), attention
        detail = appr.get(f"/api/v1/schema/change-sets/{sid}").json()
        assert detail["can_approve"] is True and detail["family"] == "policy"
        assert any("etki provası" in i["change"] for i in detail["impact"])
        assert appr.post(f"/api/v1/schema/change-sets/{sid}/approve", json={"note": "Takvim onaylandı"},
                         headers=CSRF).status_code == 200
        pub = appr.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF).json()
        assert pub["message"].startswith("Yayınlandı ve hemen yürürlükte") and pub["deploy"]["state"] == "in_force"

        # Hemen yürürlükte: aynı API, yeniden başlatma yok
        after = reader.get(f"/api/v1/changes/{far_change['number']}").json()
        assert after["risk"]["level"] == "high" and any(f["key"] == "freeze" for f in after["risk"]["factors"])
        assert after["approval"]["status"] == "missing" and after["approval"]["groups"] == [far_change["group_name"]]
        assert far_change["group_name"] in after["approval"]["text"]
        listing = reader.get("/api/v1/changes", params={"q": far_change["number"]}).json()
        assert listing["counts"]["approval_missing"] == 1 and listing["items"][0]["approval"]["status_tr"] == "Onay eksik"
        view = reader.get("/api/v1/policies/change_risk").json()
        assert any(f["name"] == name for f in view["freeze"]) and view["in_force_undeployed"]
        high = next(lv for lv in view["approval"]["levels"] if lv["level"] == "high")
        assert high["groups"] == [{"sys_id": far_change["group"], "name": far_change["group_name"]}]

        # Geri alma: tersi yeni taslak, yine dört göz; yayınlanınca eski değer
        rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": f"pol-rv-{sid[:8]}"},
                       headers=CSRF)
        assert rv.status_code == 201, rv.text
        rid = rv.json()["id"]
        assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu geri alma"},
                         headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200
    restored = reader.get(f"/api/v1/changes/{far_change['number']}").json()
    assert restored["risk"]["level"] == "medium"
    assert all(f["name"] != name for f in reader.get("/api/v1/policies/change_risk").json()["freeze"])


def test_draft_change_risk_tells_required_approval(client):
    with psycopg.connect() as conn:
        ci = conn.execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_class_name = 'cmdb_ci_linux_server' "
                          "ORDER BY sys_id LIMIT 1").fetchone()[0]
    doc = client.get("/api/v1/change-risk", params={"ci": [ci], "type": "standard"}).json()
    assert doc["approval"]["required"] is False and "Önceden onaylı" in doc["approval"]["text"]
    doc = client.get("/api/v1/change-risk", params={"ci": [ci], "type": "emergency"}).json()
    assert doc["approval"]["required"] is (doc["risk"]["level"] != "low")


# ------------------------------------------------------------------ öteki politikalar (Z1.3b)
def _section(doc: dict, sid: str) -> dict:
    return next(s for s in doc["sections_view"] if s["id"] == sid)


def test_other_policies_are_listed_with_readable_sections(reader):
    listing = reader.get("/api/v1/policies").json()
    ids = [i["id"] for i in listing["items"]]
    assert ids == ["change_risk", "priority", "exposure", "trust", "redundancy", "attestation", "retention", "lifecycle",
                   "normalization", "admission", "observation", "cost", "ai_governance", "licensing", "trend", "sla",
                   "alerts"]
    assert all(i["effect"] for i in listing["items"])
    prio = reader.get("/api/v1/policies/priority").json()
    due = _section(prio, "due_days")
    assert due["editable"] and due["form"]["kind"] == "fields" and due["text"].startswith("Öncelik 1: 3 gün")
    assert not _section(prio, "impact")["editable"]  # sınıf eşlemesi dosyada kalır
    ret = reader.get("/api/v1/policies/retention").json()
    rows = _section(ret, "tables")["items"]
    assert rows[0]["label"] == "CI değişim geçmişi" and "Çevrimiçi 24 ay" in rows[0]["text"]
    red = reader.get("/api/v1/policies/redundancy").json()
    assert all(not r["label"].startswith("cmdb_ci") for r in _section(red, "groups")["items"])  # sınıfın Türkçe adı
    alerts = reader.get("/api/v1/policies/alerts").json()
    assert all("{subject}" not in r["label"] for r in _section(alerts, "rules")["items"])


def _preview(c, changes: list[dict]) -> dict:
    return c.post("/api/v1/schema/policy-preview", json={"changes": changes}, headers=CSRF).json()


def test_preview_explains_other_policy_changes():
    with make_client(("evren_policy_manager",), "pol-oteki-prova") as c:
        prio = c.get("/api/v1/policies/priority").json()
        due = {**_section(prio, "due_days")["value"], "2": 5}
        doc = _preview(c, [{"op": "set_policy", "table": "priority", "element": "due_days", "payload": {"value": due}}])
        assert doc["ok"] is True, doc
        assert {"policy": "Görev önceliği", "section": "Önceliğe göre en uzun süre", "label": "Öncelik 2",
                "before": "7 gün", "after": "5 gün"} in doc["dry_run"]["diff"]
        assert any(n.startswith("Öncelik 2: yeni görevlerin süresi 7 → 5 gün") for n in doc["dry_run"]["notes"])
        assert doc["changes"] == ["Görev önceliği: Önceliğe göre en uzun süre → Öncelik 1: 3 gün; Öncelik 2: 5 gün; "
                                  "Öncelik 3: 14 gün; Öncelik 4: 30 gün (+1)"]

        tables = _section(c.get("/api/v1/policies/retention").json(), "tables")["value"]
        short = [{**t, "online_months": 18} if t["table"] == "audit.ci_change" else t for t in tables]
        doc = _preview(c, [{"op": "set_policy", "table": "retention", "element": "tables", "payload": {"value": short}}])
        assert doc["ok"] is True and doc["dry_run"]["high"] is True
        assert any("CI değişim geçmişi: çevrimiçi süre kısalır (24 → 18 ay)" in n and "Geri alınamaz" in n
                   for n in doc["dry_run"]["notes"])
        too_short = [{**t, "online_months": 6} if t["table"] == "audit.ci_change" else t for t in tables]
        doc = _preview(c, [{"op": "set_policy", "table": "retention", "element": "tables",
                            "payload": {"value": too_short}}])
        assert doc["ok"] is False and any("13 ile 120" in e for e in doc["errors"])

        rules = _section(c.get("/api/v1/policies/alerts").json(), "rules")["value"]
        rules[0] = {**rules[0], "for_minutes": rules[0]["for_minutes"] + 5}
        doc = _preview(c, [{"op": "set_policy", "table": "alerts", "element": "rules", "payload": {"value": rules}}])
        assert doc["ok"] is True and any("açık" in n and "uyarısı var" in n for n in doc["dry_run"]["notes"])

        pols = _section(c.get("/api/v1/policies/attestation").json(), "policies")["value"]
        pols = [{**p, "period_days": 30} for p in pols]
        doc = _preview(c, [{"op": "set_policy", "table": "attestation", "element": "policies", "payload": {"value": pols}}])
        assert doc["ok"] is True and any(n.startswith(("Sahiplik onayı durumları", "Bugünkü onayların"))
                                         for n in doc["dry_run"]["notes"])


def test_published_trust_and_retention_take_effect_and_revert(reader):
    """Güven süresi API'de, saklama süresi veritabanı tablosunda yayından hemen sonra geçerli; geri alma eskiye döner."""
    with make_client(("evren_policy_manager",), "pol-oteki-h") as prep, \
            make_client(("evren_policy_manager",), "pol-oteki-o") as appr:
        trust = prep.get("/api/v1/policies/trust").json()
        old_days = _section(trust, "manual_fresh_days")["value"]
        tables = _section(prep.get("/api/v1/policies/retention").json(), "tables")["value"]
        old_months = next(t["online_months"] for t in tables if t["table"] == "audit.ci_change")
        longer = [{**t, "online_months": old_months + 6} if t["table"] == "audit.ci_change" else t for t in tables]
        changes = [{"op": "set_policy", "table": "trust", "element": "manual_fresh_days", "payload": {"value": old_days + 35}},
                   {"op": "set_policy", "table": "retention", "element": "tables", "payload": {"value": longer}}]
        r = prep.post("/api/v1/schema/change-sets", json=_set(changes, "Güven ve saklama testi"), headers=CSRF)
        assert r.status_code == 201 and r.json()["family"] == "policy", r.text
        sid = r.json()["id"]
        assert prep.get("/api/v1/policies").json()["items"][3]["open_sets"] >= 1
        assert prep.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{sid}/approve", json={"note": "Uygun"}, headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF).status_code == 200

        view = reader.get("/api/v1/policies/trust").json()
        assert _section(view, "manual_fresh_days")["value"] == old_days + 35 and view["in_force_undeployed"]
        with psycopg.connect(autocommit=True) as o:
            assert o.execute("SELECT online_months FROM meta.retention_policy WHERE tbl = 'audit.ci_change'"
                             ).fetchone()[0] == old_months + 6

        rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": f"pol-rv-{sid[:8]}"},
                       headers=CSRF)
        assert rv.status_code == 201, rv.text
        rid = rv.json()["id"]
        assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
        # Geri alma saklamayı kısaltır: yüksek etki, onay gerekçe ister (toplu değişiklik freni)
        r = appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Geri"}, headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "gerekce_gerekli"
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu: eski sürelere dönüş"},
                         headers=CSRF).status_code == 200
        assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200
    assert _section(reader.get("/api/v1/policies/trust").json(), "manual_fresh_days")["value"] == old_days
    with psycopg.connect(autocommit=True) as o:
        assert o.execute("SELECT online_months FROM meta.retention_policy WHERE tbl = 'audit.ci_change'"
                         ).fetchone()[0] == old_months
