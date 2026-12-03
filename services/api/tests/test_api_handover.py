"""Devredilen modüller öntanımlı olarak kapalıdır (O1, ADR-0095, ADR-0096).

Uçlar 410 ``devredildi`` döner; politika, şema işlemi, MCP aracı ve şablonu ile GRC kontrolü görünmez ve kullanılamaz.
CMDB tarafı ("ne değişti?", yetkisiz değişiklik, lisans) açık kalır.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client
from .test_api_mcp import rpc

EVERYTHING = ("evren_reader", "evren_itsm_agent", "evren_approver", "evren_policy_manager", "evren_schema_designer",
              "evren_security_reader", "evren_operator", "evren_data_steward")


@pytest.fixture(scope="module")
def frozen():
    with make_client(EVERYTHING, "devir-sinama", handover="") as c:
        yield c


@pytest.fixture(scope="module")
def opened():
    with make_client(EVERYTHING, "devir-acik", handover="all") as c:
        yield c


def a_ci() -> str:
    with psycopg.connect(autocommit=True) as o:
        return o.execute("SELECT sys_id FROM cmdb.cmdb_ci ORDER BY sys_id LIMIT 1").fetchone()[0]


@pytest.mark.parametrize(("method", "path", "to"), [
    ("get", "/api/v1/records", "ITSM"),
    ("get", "/api/v1/records/INC0000001", "ITSM"),
    ("get", "/api/v1/record-forms/incident", "ITSM"),
    ("post", "/api/v1/records", "ITSM"),
    ("get", "/api/v1/approvals", "ITSM"),
    ("get", "/api/v1/processes", "ITSM"),
    ("get", "/api/v1/changes", "ITSM"),
    ("get", "/api/v1/change-risk", "ITSM"),
    ("get", "/api/v1/change-plan", "ITSM"),
    ("get", "/api/v1/exposure", "GRC"),
    ("get", "/api/v1/cost", "PPM ya da finans"),
    ("get", "/api/v1/cost/template", "PPM ya da finans"),
])
def test_frozen_endpoints_answer_410(frozen, method, path, to):
    kw = {"headers": CSRF, "json": {}} if method == "post" else {}
    r = getattr(frozen, method)(path, **kw)
    assert r.status_code == 410, r.text
    err = r.json()["error"]
    assert err["code"] == "devredildi" and f"{to} uygulamasına devredildi" in err["message"]


def test_cmdb_side_stays_open(frozen):
    """'Ne değişti?' ve yetkisiz değişiklik CMDB'nin işi: açık kalır (ADR-0095)."""
    assert frozen.get(f"/api/v1/ci/{a_ci()}/recent-changes").status_code == 200
    # lisans ve yapay zekâ yönetişimi G1'e kadar Evren'de: dondurulmaz (yetki ayrı konu)
    assert frozen.get("/api/v1/licenses").status_code != 410
    assert frozen.get("/api/v1/ai/governance").status_code != 410


def test_me_lists_frozen_modules_and_turns_capabilities_off(frozen, opened):
    me = frozen.get("/api/v1/me").json()
    assert [m["id"] for m in me["frozen"]] == ["itsm", "change", "exposure", "cost"]
    assert all(m["routes"] and m["to"] and m["reason"] for m in me["frozen"])
    for cap in ("task", "approve", "process", "exposure", "changes", "cost"):
        assert me["can"][cap] is False, cap
    me = opened.get("/api/v1/me").json()
    assert me["frozen"] == []
    assert me["can"]["changes"] and me["can"]["cost"] and me["can"]["task"] and me["can"]["exposure"]


def test_frozen_policies_are_hidden_and_refused(frozen, opened):
    ids = {p["id"] for p in frozen.get("/api/v1/policies").json()["items"]}
    assert not ids & {"sla", "change_risk", "exposure", "cost"}
    assert {"lifecycle", "licensing", "ai_governance"} <= ids  # G1'e kadar Evren'de
    for pid in ("sla", "change_risk", "exposure", "cost"):
        r = frozen.get(f"/api/v1/policies/{pid}")
        assert r.status_code == 410 and r.json()["error"]["code"] == "devredildi"
    assert {"sla", "change_risk", "exposure", "cost"} <= {p["id"] for p in opened.get("/api/v1/policies").json()["items"]}


def test_frozen_schema_operations_are_refused(frozen):
    proc = {"op": "set_process", "table": "incident", "element": "transitions", "payload": {"value": []}}
    pol = {"op": "set_policy", "table": "cost", "element": "currency", "payload": {"value": "EUR"}}
    for change in (proc, pol):
        r = frozen.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Devir sınaması", "description": "O1", "changes": [change],
            "idempotency_key": f"devir-{uuid.uuid4().hex}"})
        assert r.status_code == 410, r.text
        assert r.json()["error"]["code"] == "devredildi"
    assert frozen.post("/api/v1/schema/policy-preview", headers=CSRF, json={"changes": [pol]}).status_code == 410
    assert frozen.post("/api/v1/schema/process-preview", headers=CSRF, json={"changes": [proc]}).status_code == 410


def test_mcp_hides_and_refuses_frozen_tools_and_prompts(frozen, opened):
    names = {t["name"] for t in rpc(frozen, "tools/list").json()["result"]["tools"]}
    assert not names & {"change_risk", "draft_change_plan"}
    assert "recent_changes" in names or "search_cis" in names
    r = rpc(frozen, "tools/call", {"name": "change_risk", "arguments": {}}).json()
    assert r["result"]["isError"] is True and "(devredildi)" in r["result"]["content"][0]["text"]
    prompts = {p["name"] for p in rpc(frozen, "prompts/list").json()["result"]["prompts"]}
    assert "degisiklik-plani" not in prompts
    assert "error" in rpc(frozen, "prompts/get", {"name": "degisiklik-plani", "arguments": {}}).json()
    opened_names = {t["name"] for t in rpc(opened, "tools/list").json()["result"]["tools"]}
    # açıkken kullanım kapısı (operasyon yardımcısı) gizleyebilir; dondurma gizlemez
    assert names <= opened_names


def test_exposure_control_is_not_offered_or_linked(frozen):
    ids = [c["id"] for c in frozen.get("/api/v1/controls").json()]
    assert "CMDB-07" not in ids and "CMDB-05" in ids and "LIS-01" in ids
    offered = {c["key"] for c in frozen.get("/api/v1/grc").json()["catalog"]}
    assert "CMDB-07" not in offered and "CMDB-05" in offered
    r = frozen.post("/api/v1/grc/links", headers=CSRF, json={"control": "CMDB-07", "grc_control_id": 107,
                                                             "reason": "Devredilen kontrol bağlanamaz"})
    assert r.status_code == 410 and r.json()["error"]["code"] == "devredildi"
