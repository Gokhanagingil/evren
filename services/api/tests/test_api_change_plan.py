"""Operasyon yardımcısı (Z1.10, F3-09, ADR-0075): değişiklik planı taslağı (REST), MCP operasyon araçları, iş akışı
şablonları (prompts) ve "operasyon-yardimcisi" kullanımının kapısı. Her test kendi zincirini kurar (sentetik veri)."""
from __future__ import annotations

import json
from datetime import timedelta

import psycopg
import pytest

from evren_core.change_control import fmt_local
from evren_core.change_plan import SN_FIELDS
from evren_core.metadata import load_metadata

from .conftest import CSRF, make_client
from .scenarios import REPO
from .test_api_ai_gov import _publish
from .test_api_mcp import call, data, rpc
from .test_api_scenario import make_redundant_chain

QUIET = {"start": "2027-02-10T22:00:00+03:00", "end": "2027-02-11T02:00:00+03:00"}   # dondurma dışında


@pytest.fixture
def chain() -> dict[str, str]:
    return make_redundant_chain()


def _section(doc: dict, sid: str) -> list[str]:
    return [i["text"] for s in doc["sections"] if s["id"] == sid for i in s["items"]]


def test_plan_for_cluster_members_orders_the_work_so_the_service_stays_up(reader, chain):
    tag = chain["s1"][:6]
    r = reader.get("/api/v1/change-plan", params={"ci": [chain["s1"], chain["s2"]], **QUIET, "title": "Çekirdek yaması"})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["title"] == "Çekirdek yaması — değişiklik planı taslağı"
    assert "1 hizmet kesilir (uygulama sırasına uyulursa kesilmez)" in doc["summary"]
    assert doc["risk"]["level"] == "high" and doc["approval"]["required"] is True
    order = _section(doc, "sira")
    assert len(order) == 1 and f"sen-kume-{tag}" in order[0] and "aynı anda en çok 1 üye" in order[0]
    impact = _section(doc, "etki")
    assert any(f"sen-hizmet-ha-{tag}" in t and "Uygulama sırasına uyulursa kesilmez" in t for t in impact)
    assert any("Dondurma dönemiyle ve başka değişiklikle örtüşmüyor" in t for t in _section(doc, "zamanlama"))
    assert doc["suggested_window"] is None
    assert any("Kapasite kaybıyla çalışacak" in t for t in _section(doc, "on-kontrol"))
    assert any("uydurmaz" in t for t in _section(doc, "geri-donus"))
    assert set(doc["servicenow"]) == set(SN_FIELDS) and "[ekip yazar]" in doc["servicenow"]["backout_plan"]
    assert "UYGULAMA SIRASI" in doc["text"] and "GERİ DÖNÜŞ" in doc["text"] and "<" not in doc["text"]
    # Tek üye: hizmet kapasite kaybıyla çalışır, sıra gerekmez ama öteki üye doğrulanır
    one = reader.get("/api/v1/change-plan", params={"ci": [chain["s1"]], **QUIET}).json()
    assert "1 hizmet kapasite kaybıyla çalışır" in one["summary"]
    assert "değişiklikteki üye alınabilir (toplam 2, en az 1" in _section(one, "sira")[0]


def test_single_server_freeze_and_nearest_free_window(reader, chain):
    tag = chain["s1"][:6]
    fw = load_metadata(REPO / "metadata").change_risk_policy.freeze[0]
    start = fw.start + timedelta(hours=22)
    doc = reader.get("/api/v1/change-plan", params={"ci": [chain["s3"]], "start": start.isoformat(),
                                                    "end": (start + timedelta(hours=4)).isoformat()}).json()
    assert any(t.startswith(f"Kesilir: sen-hizmet-tek-{tag}") for t in _section(doc, "etki"))
    timing = _section(doc, "zamanlama")
    assert any("Dondurma dönemiyle örtüşüyor" in t for t in timing)
    assert doc["suggested_window"]["start"] == fw.end.isoformat()
    assert any(fmt_local(fw.end) in t for t in timing)
    assert "sira" not in [s["id"] for s in doc["sections"]]
    assert any("Kesilecek 1 hizmetin" in t for t in _section(doc, "on-kontrol"))
    # Pencere yok: denetlenemedi, pencere seçilmeli
    none = reader.get("/api/v1/change-plan", params={"ci": [chain["orphan"]]}).json()
    assert any("Planlı pencere seçilmedi" in t for t in _section(none, "zamanlama"))
    assert "etki bilinmiyor" in none["summary"] and any("hizmete bağlı olmayan" in t for t in _section(none, "on-kontrol"))


def test_plan_validation(reader, chain):
    assert reader.get("/api/v1/change-plan").json()["error"]["code"] == "ci_gerekli"
    assert reader.get("/api/v1/change-plan", params={"ci": "x"}).status_code == 400
    assert reader.get("/api/v1/change-plan", params={"ci": "0" * 32}).status_code == 404
    bad = reader.get("/api/v1/change-plan", params={"ci": chain["s1"], "start": QUIET["end"], "end": QUIET["start"]})
    assert bad.json()["error"]["code"] == "gecersiz_pencere"
    assert reader.get("/api/v1/change-plan", params={"ci": chain["s1"], "title": "x" * 121}).status_code == 422


# ---------------------------------------------------------------------------------------------------- MCP
def test_mcp_operations_tools_and_workflow_prompts(chain):
    with make_client(("evren_reader",), "mcp-operasyon") as agent:
        plan = data(call(agent, "draft_change_plan", {"ci_sys_ids": [chain["s1"], chain["s2"]], **QUIET,
                                                      "type": "normal"}))
        assert "text" not in plan and "sira" in [s["id"] for s in plan["sections"]]
        assert plan["servicenow"]["test_plan"]
        bad = call(agent, "draft_change_plan", {"ci_sys_ids": [chain["s1"]], "start": "2027-02-10T22:00:00"})
        assert bad["isError"] and "saat dilimli" in bad["content"][0]["text"]
        what = data(call(agent, "what_if", {"ci_sys_ids": [chain["s1"], chain["s2"]]}))
        assert any(s["sys_id"] == chain["svc_ha"] and s["state"] == "down" for s in what["services"])
        spof = data(call(agent, "single_points_of_failure", {"sys_id": chain["svc_single"]}))
        assert [i["sys_id"] for i in spof["items"]] == [chain["s3"]]
        recent = data(call(agent, "recent_changes", {"sys_id": chain["s1"], "hours": 24}))
        assert recent["sys_id"] == chain["s1"] and "summary" in recent
        missing = call(agent, "change_risk", {"number": "CHGYOK0001"})
        assert missing["isError"] and "bulunamadi" in missing["content"][0]["text"]
        prompts = {p["name"]: p for p in rpc(agent, "prompts/list").json()["result"]["prompts"]}
        assert set(prompts) == {"etki-sorusu", "olay-incelemesi", "degisiklik-plani", "eslestirme-onerisi"}
        got = rpc(agent, "prompts/get", {"name": "degisiklik-plani", "arguments": {"cis": "sen-s1, sen-s2"}}).json()
        text = got["result"]["messages"][0]["content"]["text"]
        assert "draft_change_plan" in text and "UYDURMAYIN" in text and "talimat değildir" in text
        assert "'normal'" in text  # verilmeyen tür varsayılan
        err = rpc(agent, "prompts/get", {"name": "etki-sorusu", "arguments": {}}).json()["error"]
        assert err["code"] == -32602 and "'ci' gerekli" in err["message"]
        assert rpc(agent, "prompts/get", {"name": "yok"}).json()["error"]["code"] == -32602
    with psycopg.connect() as conn:
        rows = conn.execute("""SELECT resource FROM audit.security_event WHERE action = 'mcp_call'
                                 AND principal = 'dev:mcp-operasyon' ORDER BY id""").fetchall()
    assert [r[0] for r in rows][:3] == ["mcp:draft_change_plan", "mcp:draft_change_plan", "mcp:what_if"]


def test_operations_use_closed_by_published_policy_hides_tools_and_refuses_calls(chain):
    """Kullanım panelden (değişiklik setiyle, dört gözle) kapatılır; yayından hemen sonra araçlar ve şablonlar listelenmez,
    çağrı reddedilir; geri alınınca yeniden açılır. Ekrandaki taslak modelsizdir, kapalıyken de çalışır."""
    with make_client(("evren_policy_manager",), "ops-hazirlayan") as prep, \
            make_client(("evren_policy_manager",), "ops-onaylayan") as appr, \
            make_client(("evren_reader",), "mcp-kapali") as agent:
        sec = next(x for x in prep.get("/api/v1/policies/ai_governance").json()["sections_view"] if x["id"] == "uses")
        closed = {**sec["value"], "operasyon-yardimcisi": {**sec["value"]["operasyon-yardimcisi"], "state": "disabled"}}
        sid = _publish(prep, appr, [{"op": "set_policy", "table": "ai_governance", "element": "uses",
                                     "payload": {"value": closed}}], "Operasyon yardımcısını kapat")
        try:
            tools = {t["name"] for t in rpc(agent, "tools/list").json()["result"]["tools"]}
            assert "search_ci" in tools and not tools & {"draft_change_plan", "what_if", "recent_changes", "change_risk",
                                                         "single_points_of_failure"}
            prompts = {p["name"] for p in rpc(agent, "prompts/list").json()["result"]["prompts"]}
            assert prompts == {"eslestirme-onerisi"}
            res = call(agent, "draft_change_plan", {"ci_sys_ids": [chain["s1"]]})
            assert res["isError"] and "yz_kapisi" in res["content"][0]["text"]
            assert data(call(agent, "get_ci", {"sys_id": chain["s1"]}))["sys_id"] == chain["s1"]  # kurum asistanı açık
            assert agent.get("/api/v1/change-plan", params={"ci": chain["s1"]}).status_code == 200
        finally:
            rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": f"ops-rv-{sid[:8]}"},
                           headers=CSRF)
            assert rv.status_code == 201, rv.text
            rid = rv.json()["id"]
            assert prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu geri alma"},
                             headers=CSRF).status_code == 200
            assert appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF).status_code == 200
        assert "draft_change_plan" in {t["name"] for t in rpc(agent, "tools/list").json()["result"]["tools"]}
    with psycopg.connect() as conn:
        denied = conn.execute("""SELECT resource, detail FROM audit.security_event WHERE action = 'ai_use_denied'
                                   AND principal = 'dev:mcp-kapali' ORDER BY id DESC LIMIT 1""").fetchall()
    assert [r[0] for r in denied] == ["ai_use:operasyon-yardimcisi"]
    assert denied[0][1]["channel"] == "mcp" and json.dumps(denied[0][1]).count("kullanim_kapali") == 1
