"""Yapay zekâ yönetişimi (Z1.5, F3-05, ADR-0070): yönetişim görünümü, öneri ve MCP kapısı (onaylı model, model
zorunluluğu, kapalı kullanım), denetim izi, YZ-02 (öneri içeriği görülmeden) ve yayınlanan politikanın kapıyı hemen
değiştirmesi. Veriler sentetiktir; kurumun yapay zekâ uygulamasıyla kabul sayılmaz."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from evren_core import controls as ctl
from evren_core.metadata import load_metadata

from .conftest import CSRF, make_client
from .scenarios import REPO
from .test_api_mcp import AGENT, a_ci, call, rpc


def _proposal(ci: str, **extra) -> dict:
    return {"kind": "ci_update", "target": ci, "payload": {"changes": {"short_description": "YZ kapısı testi"}},
            "rationale": "Kapı testi için öneri gerekçesi.", "idempotency_key": f"yz-{uuid.uuid4().hex[:12]}", **extra}


def test_governance_view_lists_uses_models_iso_and_controls(reader):
    r = reader.get("/api/v1/ai/governance")
    assert r.status_code == 200, r.text
    doc = r.json()
    uses = {u["id"]: u for u in doc["uses"]}
    assistant = uses["kurum-asistani"]
    assert assistant["usable"] and assistant["state_tr"] == "Açık" and assistant["assessment"]["residual_tr"] == "Düşük"
    match = uses["eslesme-aciklama"]  # Z1.7: yapıldı, pilot; şablon simülatörüyle de kapıdan geçer
    assert match["built"] and match["state_tr"] == "Pilot" and match["usable"]
    for key in ("anomali-aciklama", "dogal-dil-sorgu", "operasyon-yardimcisi"):  # Z1.8–Z1.10: yapıldı, pilot
        assert uses[key]["built"] and uses[key]["state_tr"] == "Pilot" and uses[key]["usable"]
    assert all(u["built"] for u in uses.values()) and uses["operasyon-yardimcisi"]["mcp"] is True
    assert doc["models"][0]["id"] == "kurum-llm" and doc["models"][0]["deployment_tr"] == "Şirket içi"
    iso = {i["control"]: i for i in doc["iso42001"]}
    assert iso["A.5.2"]["status_tr"] == "Kanıt var" and iso["A.2.2"]["where_tr"] == "Kurumun süreci"
    assert [c["id"] for c in doc["controls"]] == ["YZ-01", "YZ-02"] and doc["controls"][0]["status"] == "pass"
    assert doc["summary"].startswith("5 yapay zekâ kullanımı açık") and "42001" in doc["summary"]
    assert "lisanslı" in doc["note"]


def test_rest_gate_requires_approved_model_and_records_use():
    ci = a_ci("yz")
    with make_client(AGENT, "yz-ajan") as c:
        bad = c.post("/api/v1/proposals", json=_proposal(ci, model="baska-model-1"), headers=CSRF)
        assert bad.status_code == 403 and bad.json()["error"]["code"] == "yz_kapisi"
        assert "onaylı modeller" in bad.json()["error"]["message"]
        assert bad.json()["error"]["details"][0]["neden"] == ["model_onayli_degil"]
        none = c.post("/api/v1/proposals", json=_proposal(ci), headers=CSRF)
        assert none.status_code == 403 and none.json()["error"]["details"][0]["neden"] == ["model_yok"]
        ok = c.post("/api/v1/proposals", json=_proposal(ci, model="Kurum-LLM 2026-11"), headers=CSRF)
        assert ok.status_code == 201, ok.text
    with psycopg.connect() as conn:
        row = conn.execute("SELECT ai_use, model_id, model FROM ai.proposal WHERE sys_id = %s",
                           (ok.json()["sys_id"],)).fetchone()
        denied = conn.execute("""SELECT detail FROM audit.security_event WHERE action = 'ai_use_denied'
                                   AND principal LIKE '%%yz-ajan%%' ORDER BY id DESC LIMIT 2""").fetchall()
    assert row == ("kurum-asistani", "kurum-llm", "Kurum-LLM 2026-11")
    assert [d[0]["codes"] for d in denied] == [["model_yok"], ["model_onayli_degil"]]


def test_yz02_counts_overdue_proposals_without_content():
    ci = a_ci("yz-eski")
    number = None
    with psycopg.connect(autocommit=True) as o:
        number = o.execute("""INSERT INTO ai.proposal (kind, target, payload, rationale, model, channel, proposed_by,
                                                       ai_use, model_id, proposed_at)
                              VALUES ('ci_update', %s, '{"changes": {"short_description": "GİZLİ-İÇERİK"}}',
                                      'Eski bekleyen öneri gerekçesi', 'kurum-llm', 'api', 'yz-eski-ajan',
                                      'kurum-asistani', 'kurum-llm', now() - interval '10 days')
                              RETURNING number""", (ci,)).fetchone()[0]
        md = load_metadata(REPO / "metadata")
        o.execute("SET ROLE evren_app_governance")  # görev çalışanının yetkisiyle (öneri tablosunu okuyamaz)
        r = ctl.evaluate_builtin(o, md, "YZ-02")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            o.execute("SELECT rationale FROM ai.proposal LIMIT 1")
    assert r.status == "fail" and r.exceptions >= 1 and r.extra["decision_days"] == 7
    ev = next(e for e in r.evidence if e["sys_id"] == number)
    assert ev["age_days"] >= 9 and ev["ai_use"] == "kurum-asistani"
    assert "GİZLİ" not in str(r.to_dict())
    with make_client(("evren_reader",), "yz-okur") as c:
        ctl_doc = next(x for x in c.get("/api/v1/controls").json() if x["id"] == "YZ-02")
        assert ctl_doc["status"] == "fail" and any(e["sys_id"] == number for e in ctl_doc["evidence"])
    with make_client(("evren_cmdb_editor", "evren_reader"), "yz-karar") as e:  # kapat: öteki testler etkilenmesin
        pid = next(i["sys_id"] for i in e.get("/api/v1/proposals").json()["items"] if i["number"] == number)
        assert e.post(f"/api/v1/proposals/{pid}/decide", json={"decision": "reject", "note": "Test sonu: eski öneri."},
                      headers=CSRF).status_code == 200


def _publish(prep, appr, changes: list[dict], note: str) -> str:
    r = prep.post("/api/v1/schema/change-sets", json={"name": note, "description": "Z1.5 testi", "changes": changes,
                                                      "idempotency_key": f"yz-{uuid.uuid4().hex}"}, headers=CSRF)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert prep.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF).status_code == 200
    assert appr.post(f"/api/v1/schema/change-sets/{sid}/approve", json={"note": note}, headers=CSRF).status_code == 200
    assert appr.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF).status_code == 200
    return sid


def test_published_policy_closes_and_reopens_the_gate_immediately():
    ci = a_ci("yz-politika")
    with make_client(("evren_policy_manager",), "yz-hazirlayan") as prep, \
            make_client(("evren_policy_manager",), "yz-onaylayan") as appr, make_client(AGENT, "yz-ajan2") as agent:
        uses = prep.get("/api/v1/policies/ai_governance").json()
        sec = next(s for s in uses["sections_view"] if s["id"] == "uses")
        assert sec["form"]["fields"][0]["path"] == ["kurum-asistani", "state"]
        closed = {**sec["value"], "kurum-asistani": {**sec["value"]["kurum-asistani"], "state": "disabled"}}
        change = {"op": "set_policy", "table": "ai_governance", "element": "uses", "payload": {"value": closed}}
        dry = prep.post("/api/v1/schema/policy-preview", json={"changes": [change]}, headers=CSRF).json()
        assert dry["ok"] and any("kapıdan geçemeyecek" in n for n in dry["dry_run"]["notes"]), dry
        sid = _publish(prep, appr, [change], "Yapay zekâ asistanını kapat")
        try:
            res = call(agent, "search_ci", {"query": "yz"})
            assert res["isError"] is True and "yz_kapisi" in res["content"][0]["text"]
            assert "Kullanım kapalı" in res["content"][0]["text"]
            r = agent.post("/api/v1/proposals", json=_proposal(ci, model="kurum-llm"), headers=CSRF)
            assert r.status_code == 403 and "kullanim_kapali" in r.json()["error"]["details"][0]["neden"]
            view = agent.get("/api/v1/ai/governance").json()
            assert not next(u for u in view["uses"] if u["id"] == "kurum-asistani")["usable"]
            assert view["controls"][0]["status"] == "pass"  # açık kalan eşleşme açıklamanın değerlendirmesi geçerli
        finally:
            rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert",
                           json={"idempotency_key": f"yz-rv-{sid[:8]}"}, headers=CSRF)
            assert rv.status_code == 201, rv.text
            rid = rv.json()["id"]
            assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu geri alma"},
                             headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200
        assert rpc(agent, "tools/call", {"name": "search_ci", "arguments": {"query": "yz"}}).json()[
            "result"]["isError"] is False


def test_linked_use_follows_grc_record_everywhere_and_falls_back_when_unread():
    """G1 (ADR-0107): kullanım GRC'deki yapay zekâ sistemi kaydına bağlanınca (panelden, dört gözle) değerlendirmeyi o
    kayıt verir. Yansıma yoksa yerel değerlendirmeye düşülür ve sayfa bunu söyler; GRC'de yasaklı sınıftaki sistemin
    önerisi ve MCP çağrısı reddedilir, sınıf düzelince açılır. Öneri ucu, MCP ve Yapay zekâ sayfası aynı kararı verir."""
    ci = a_ci("yz-grc")
    with psycopg.connect(autocommit=True) as o:
        o.execute("DELETE FROM gov.grc_ai_system")
        o.execute("""UPDATE gov.grc_ai_sync SET synced_at = NULL, items = 0, tried_at = now(),
                            error = 'GRC Platformu makine anahtarına yapay zekâ sistemleri envanterini açmıyor (403).'""")
    with make_client(("evren_policy_manager",), "yz-grc-hazirlayan") as prep, \
            make_client(("evren_policy_manager",), "yz-grc-onaylayan") as appr, \
            make_client(AGENT, "yz-grc-ajan") as agent:
        sec = next(s for s in prep.get("/api/v1/policies/ai_governance").json()["sections_view"] if s["id"] == "uses")
        assert ["kurum-asistani", "grc_system"] in [f["path"] for f in sec["form"]["fields"]]
        linked = {**sec["value"], "kurum-asistani": {**sec["value"]["kurum-asistani"], "grc_system": "YZS-0003"}}
        sid = _publish(prep, appr, [{"op": "set_policy", "table": "ai_governance", "element": "uses",
                                     "payload": {"value": linked}}], "Kurum asistanı GRC kaydına bağlansın")
        try:
            view = agent.get("/api/v1/ai/governance").json()
            assistant = next(u for u in view["uses"] if u["id"] == "kurum-asistani")
            assert assistant["usable"] and assistant["assessment_source"] == "local_fallback"
            assert view["grc"]["linked"] == 1 and view["grc"]["fallback"] == 1 and not view["grc"]["available"]
            assert "403" in view["grc"]["note"]
            with psycopg.connect(autocommit=True) as o:   # GRC açtı; kayıt yasaklı sınıfta
                o.execute("""INSERT INTO gov.grc_ai_system (code, name, lifecycle, risk_class, review_date, human_oversight)
                             VALUES ('YZS-0003', 'Evren kurum asistanı', 'production', 'prohibited', '2099-01-01', true)""")
                o.execute("UPDATE gov.grc_ai_sync SET synced_at = now(), items = 1, error = NULL")
            r = agent.post("/api/v1/proposals", json=_proposal(ci, model="kurum-llm"), headers=CSRF)
            assert r.status_code == 403 and "grc_yasakli" in r.json()["error"]["details"][0]["neden"], r.text
            res = call(agent, "search_ci", {"query": "yz"})
            assert res["isError"] is True and "yz_kapisi" in res["content"][0]["text"]
            view = agent.get("/api/v1/ai/governance").json()
            assistant = next(u for u in view["uses"] if u["id"] == "kurum-asistani")
            assert not assistant["usable"] and assistant["grc_record"]["risk_class_tr"] == "yasaklı"
            assert view["controls"][0]["id"] == "YZ-01" and view["controls"][0]["status"] == "fail"
            with psycopg.connect(autocommit=True) as o:   # GRC'de sınıflandırma düzeltildi
                o.execute("UPDATE gov.grc_ai_system SET risk_class = 'limited' WHERE code = 'YZS-0003'")
            ok = agent.post("/api/v1/proposals", json=_proposal(ci, model="kurum-llm"), headers=CSRF)
            assert ok.status_code == 201, ok.text
            view = agent.get("/api/v1/ai/governance").json()
            assistant = next(u for u in view["uses"] if u["id"] == "kurum-asistani")
            assert assistant["usable"] and assistant["assessment_source"] == "grc" and view["grc"]["available"]
        finally:
            rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert",
                           json={"idempotency_key": f"yz-grc-rv-{sid[:8]}"}, headers=CSRF)
            assert rv.status_code == 201, rv.text
            rid = rv.json()["id"]
            assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu geri alma"},
                             headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200
            with psycopg.connect(autocommit=True) as o:
                o.execute("DELETE FROM gov.grc_ai_system")
                o.execute("UPDATE gov.grc_ai_sync SET synced_at = NULL, items = 0, error = NULL, tried_at = NULL")
