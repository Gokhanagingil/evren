"""CMDB karşılama sayfası özeti (C1.3b, F1-40): sayımlar listeyle aynı süzgeçten geçer, aileler çekirdekten."""
from __future__ import annotations

from evren_core.governance import NOT_RETIRED_QUERY

from .conftest import make_client
from .test_api_abac import world  # noqa: F401 - koşullu okuma rolü ve dört CI'lık dünya


def test_overview_counts_match_the_list_and_families_sum_up(client):
    ov = client.get("/api/v1/cmdb/overview").json()
    assert ov["total"] == sum(f["count"] for f in ov["families"]) > 0
    for f in ov["families"]:
        assert f["count"] == sum(c["count"] for c in f["classes"])
    ids = [f["id"] for f in ov["families"]]
    assert ids[0] != "diger" and ("diger" not in ids or ids[-1] == "diger")
    servers = next(f for f in ov["families"] if f["id"] == "sunucu")
    q = "^OR".join(f"sys_class_nameINSTANCEOF{r}" for r in servers["roots"])
    listed = client.get("/api/v1/ci", params={"query": q, "limit": 1}).json()["count"]
    assert listed == servers["count"]
    used = {u["value"]: u for u in ov["used_for"]}
    assert used["Production"]["label"] == "Üretim"
    assert sum(u["count"] for u in ov["used_for"]) == ov["total"]
    unowned = client.get("/api/v1/ci", params={"query": "owned_byISEMPTY^" + NOT_RETIRED_QUERY, "limit": 1}).json()["count"]
    assert unowned == ov["unowned"]
    assert ov["sources"] and all(s["count"] <= ov["total"] for s in ov["sources"])
    assert "queue_open" in ov                                   # bütün CI'ları okuyan kuyruğu görür


def test_overview_respects_row_conditions_and_hides_queue_without_permission(world):  # noqa: F811
    """Koşullu okumada (ABAC) yalnız görülebilen CI'lar sayılır (kendi grubunun iki CI'ı); süzülmeyen kuyruk
    sayısı koşullu okuyucuya gelmez."""
    with make_client((world["read_role"],), f"{world['tag']}.sahip") as c:
        ov = c.get("/api/v1/cmdb/overview").json()
        assert "queue_open" not in ov
        assert ov["total"] == 2 == c.get("/api/v1/ci", params={"limit": 10}).json()["count"]
        assert {c_["name"] for f in ov["families"] for c_ in f["classes"]} == {"cmdb_ci_linux_server", "cmdb_ci_appl"}
        assert {u["value"]: u["count"] for u in ov["used_for"]} == {"Production": 1, "Test": 1}
