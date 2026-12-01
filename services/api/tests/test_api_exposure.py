"""Maruziyet listesi (A1.6, ADR-0062): yalnız kısıtlı okuyuculara; her okuma denetim izinde; kademe, öncelik ve hizmet;
kısıtlı alanların Table API'ye, CI listesine, GRC kontrolüne ve görev metnine sızmaması. Veriler sentetiktir."""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from .conftest import make_client


@pytest.fixture(scope="module")
def exposed():
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as c:
        def ci(name, cls="cmdb_ci_linux_server", attrs=None):
            return c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, install_status, class_attributes)
                                VALUES (%s, %s, 1, %s) RETURNING sys_id""",
                             (cls, f"000-exp-{tag}-{name}", Jsonb(attrs or {}))).fetchone()[0]
        hot, med, low, stale = ci("sicak"), ci("orta"), ci("dusuk"), ci("bayat")
        svc = ci("odeme", "cmdb_ci_service_business", {"busines_criticality": "1 - most critical"})
        app = ci("uyg", "cmdb_ci_appl")
        for parent, child, rel in ((app, hot, "Runs on::Runs"), (svc, app, "Depends on::Used by")):
            c.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                         SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = %s""", (parent, child, rel))
        for sid, level, risk, crit, high, age in ((hot, "High", "High", 31, 43, 0), (med, "Medium", "Low", 0, 2, 0),
                                                  (low, "Low", "Low", 0, 0, 0), (stale, "High", None, 5, 0, 30)):
            c.execute("""INSERT INTO cmdb.ci_security_posture (ci_sys_id, data_source, exposure_level, risk_score,
                                                              vulnerabilities_critical, vulnerabilities_high, observed_at)
                         VALUES (%s, 'Defender', %s, %s, %s, %s, now() - make_interval(days => %s))""",
                      (sid, level, risk, crit, high, age))
    yield {"tag": tag, "hot": hot, "med": med, "low": low, "stale": stale, "svc": svc, "app": app}
    with psycopg.connect(autocommit=True) as c:
        ids = [hot, med, low, stale, svc, app]
        c.execute("DELETE FROM cmdb.ci_security_posture WHERE ci_sys_id = ANY(%s)", (ids,))
        c.execute("DELETE FROM cmdb.cmdb_rel_ci WHERE parent = ANY(%s) OR child = ANY(%s)", (ids, ids))


def events(principal: str, decision: str) -> list[dict]:
    with psycopg.connect(autocommit=True) as c:
        return [r[0] for r in c.execute("""SELECT detail FROM audit.security_event WHERE action = 'restricted_read'
                                            AND principal = %s AND resource = 'exposure' AND decision = %s""",
                                        (principal, decision)).fetchall()]


def test_unauthorized_reader_gets_403_and_denial_is_audited(exposed):
    user = f"okur-{uuid.uuid4().hex[:6]}"
    with make_client(("evren_reader", "evren_platform_operator"), user) as c:
        r = c.get("/api/v1/exposure")
        assert r.status_code == 403 and "High" not in r.text
        assert c.get("/api/v1/me").json()["can"]["exposure"] is False
    assert len(events(f"dev:{user}", "deny")) == 1 and not events(f"dev:{user}", "allow")


@pytest.mark.parametrize("role", ["evren_security_reader", "evren_auditor"])
def test_restricted_reader_sees_prioritized_list_and_read_is_audited(exposed, role):
    user = f"guv-{uuid.uuid4().hex[:6]}"
    with make_client(("evren_reader", role), user) as c:
        assert c.get("/api/v1/me").json()["can"]["exposure"] is True
        doc = c.get("/api/v1/exposure", params={"q": f"000-exp-{exposed['tag']}"}).json()
        assert c.get("/api/v1/exposure", params={"band": "felaket"}).status_code == 400
        everything = c.get("/api/v1/exposure", params={"q": f"000-exp-{exposed['tag']}", "band": "none"}).json()
    names = [i["name"].rsplit("-", 1)[-1] for i in doc["items"]]
    assert names == ["sicak", "orta"]  # varsayılan: orta ve üstü; bayat gözlem listede yok
    assert [i["name"].rsplit("-", 1)[-1] for i in everything["items"]] == ["sicak", "orta", "dusuk"]
    hot = doc["items"][0]
    assert hot["band"] == "critical" and hot["band_label"] == "Kritik"
    assert hot["posture"]["vulnerabilities_critical"] == 31 and hot["posture"]["exposure_level"] == "High"
    assert hot["service"]["name"].endswith("-odeme") and hot["priority"]["priority"] == 1
    assert "maruziyet kademesi kritik" in hot["priority"]["text"] and "kuralın önemi" not in hot["priority"]["text"]
    assert doc["counts"]["stale"] >= 1 and doc["policy"]["task_band"] == "high"
    assert doc["health"]["depends_on"] == ["Defender"]
    assert len(events(f"dev:{user}", "allow")) == 2  # geçersiz kademe (400) okuma sayılmaz


def test_restricted_data_does_not_leak_to_table_api_ci_list_or_controls(exposed):
    with make_client(("evren_reader", "evren_platform_operator"), "sizinti-okur") as c:
        for table in ("ci_security_posture", "ci_exposure_band"):
            assert c.get(f"/api/now/table/{table}").status_code in (400, 403, 404)
        rec = c.get(f"/api/now/table/cmdb_ci_linux_server/{exposed['hot']}",
                    params={"sysparm_display_value": "all"}).json()
        ci_doc = c.get(f"/api/v1/ci/{exposed['hot']}").json()
        listing = c.get("/api/v1/ci", params={"q": f"000-exp-{exposed['tag']}"}).json()
        controls = c.get("/api/v1/controls").json()
        bad = c.get("/api/now/table/cmdb_ci_linux_server",
                    params={"sysparm_query": "exposure_level=High"})
    text = json.dumps([rec, ci_doc, listing], ensure_ascii=False)
    for leak in ("exposure_level", "risk_score", "vulnerabilities_critical", "\"band\"", "security_posture"):
        assert leak not in text, leak
    assert bad.status_code == 400  # kısıtlı alan sorguda da kullanılamaz (sözlükte yok)
    ctl = next(x for x in controls if x["id"] == "CMDB-07")
    assert ctl["evidence"] == [] and ctl["provenance"]["restricted"] is True
    assert exposed["tag"] not in json.dumps(ctl, ensure_ascii=False)


def test_mcp_and_search_cannot_reach_posture(exposed):
    """MCP sunucusu ve dizinleyici veritabanında kısıtlı tabloyu ve kademe görünümünü göremez."""
    with psycopg.connect(autocommit=True) as c:
        for role in ("evren_app_mcp", "evren_app_indexer", "evren_readonly", "evren_app_sync", "evren_app_ingest"):
            for table in ("cmdb.ci_security_posture", "cmdb.ci_exposure_band"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
                    c.execute(f"SET LOCAL ROLE {role}")
                    c.execute(f"SELECT count(*) FROM {table}")
