"""Emekliliğin tek tanımı (C1.10, ADR-0092): CI kurulum durumu Retired (7) ya da yaşam döngüsü End of Life ise emeklidir.
Emekli CI gösterilir ama zinciri taşımaz ve sayılara girmez; sayının bağlantısı aynı koşulla açılır. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg

from evren_core.governance import NOT_RETIRED_QUERY

from .scenarios import make_service_chain


def _retire(sys_id: str, *, eol: bool) -> None:
    with psycopg.connect(autocommit=True) as o:
        if eol:
            o.execute("UPDATE cmdb.cmdb_ci SET life_cycle_stage = 'End of Life' WHERE sys_id = %s", (sys_id,))
        else:
            o.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (sys_id,))


def test_retired_service_is_shown_but_does_not_carry_the_impact_chain(reader):
    """Uygulama hizmeti yaşam döngüsünden emekli (kurulum durumu hâlâ etkin): sunucu düşerse hizmet soluk görünür, iş
    uygulaması ve iş hizmeti ona bağlı olduğu hâlde etkilenmez; özet sıfır sayar."""
    ids = make_service_chain()
    _retire(ids["app_service"], eol=True)
    doc = reader.get(f"/api/v1/ci/{ids['server']}/impact").json()
    up = {n["sys_id"]: n for n in doc["upstream"]["nodes"]}
    assert set(up) == {ids["app_service"]} and up[ids["app_service"]]["retired"] is True
    s = doc["summary"]
    assert (s["affected_services"], s["affected_production_services"], s["affected"]) == (0, 0, 0)
    # Aşağı yön: iş uygulamasının bağımlılığı emekli hizmet; sunucuya onun üzerinden inilmez
    down = {n["sys_id"]: n for n in reader.get(f"/api/v1/ci/{ids['business_app']}/impact").json()["downstream"]["nodes"]}
    assert set(down) == {ids["app_service"]}


def test_retired_by_install_status_stops_the_chain_too(reader):
    ids = make_service_chain()
    _retire(ids["app_service"], eol=False)
    up = reader.get(f"/api/v1/ci/{ids['server']}/impact").json()["upstream"]["nodes"]
    assert [(n["sys_id"], n["retired"]) for n in up] == [(ids["app_service"], True)]


def test_unowned_count_skips_both_kinds_of_retired_and_matches_its_list(client):
    """Karşılama sayfasındaki sahipsiz sayısı ile sayının bağlantısından açılan liste aynı koşul: emekliyi iki yoldan da
    dışlar. Sahipsiz ama emekli CI sayıyı artırmaz, canlı olanı bir artırır."""
    query = "owned_byISEMPTY^" + NOT_RETIRED_QUERY
    before = client.get("/api/v1/cmdb/overview").json()["unowned"]
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as o:
        ins = "INSERT INTO cmdb.cmdb_ci (sys_class_name, name, install_status, life_cycle_stage) VALUES " \
              "('cmdb_ci_linux_server', %s, %s, %s) RETURNING sys_id"
        live = o.execute(ins, (f"emk-canli-{tag}", 1, "Operational")).fetchone()[0]
        eol = o.execute(ins, (f"emk-yasam-{tag}", 1, "End of Life")).fetchone()[0]
        old = o.execute(ins, (f"emk-kurulum-{tag}", 7, None)).fetchone()[0]
    ov = client.get("/api/v1/cmdb/overview").json()
    assert ov["unowned"] == before + 1
    listed = client.get("/api/v1/ci", params={"query": query, "limit": 1}).json()["count"]
    assert listed == ov["unowned"]
    names = {i["sys_id"] for i in client.get("/api/v1/ci", params={"query": f"{query}^nameSTARTSWITHemk-",
                                                                   "limit": 50}).json()["items"]}
    assert live in names and eol not in names and old not in names
