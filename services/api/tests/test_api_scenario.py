""""Ya şöyle olursa?" (Z1.2, F3-08, ADR-0066): kesinti senaryosu, yedekli grup, konum, tek hata noktaları, görme yetkisi.
Veriler sentetiktir; her test kendi zincirini kurar."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from evren_core.envelope import IngestRecord, RelationRef
from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

from .conftest import make_client
from .scenarios import REPO


def make_redundant_chain() -> dict[str, str]:
    """İki sunuculu küme üzerinde çalışan hizmet (yedekli) ve tek sunucuda çalışan hizmet (yedeksiz); kümenin iki üyesi
    aynı konumda. Kenarlar ServiceNow kayıtları gibi: sunucu —Cluster of→ küme, hizmet —Depends on→ küme/sunucu."""
    md = load_metadata(REPO / "metadata")
    ids = {k: uuid.uuid4().hex for k in ("loc", "s1", "s2", "s3", "cluster", "svc_ha", "svc_single", "orphan")}
    tag = ids["s1"][:6]
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s)", (ids["loc"], f"senaryo-dc-{tag}"))
    rel = lambda t, target: RelationRef(type=t, direction="parent", target_source_key=ids[target])  # noqa: E731
    srv = lambda n, loc=None: {"name": f"sen-{n}-{tag}", "serial_number": f"SEN{n}{tag}",  # noqa: E731
                               **({"location": ids["loc"]} if loc else {})}
    spec = [
        ("s1", "cmdb_ci_linux_server", srv("s1", True), [rel("Cluster of::Cluster", "cluster")]),
        ("s2", "cmdb_ci_linux_server", srv("s2", True), [rel("Cluster of::Cluster", "cluster")]),
        ("s3", "cmdb_ci_linux_server", srv("s3"), []),
        ("orphan", "cmdb_ci_linux_server", srv("yalniz"), []),
        ("cluster", "cmdb_ci_cluster", {"name": f"sen-kume-{tag}"}, []),
        ("svc_ha", "cmdb_ci_service_auto", {"name": f"sen-hizmet-ha-{tag}", "used_for": "Production",
                                            "busines_criticality": "1 - most critical"},
         [rel("Depends on::Used by", "cluster")]),
        ("svc_single", "cmdb_ci_service_auto", {"name": f"sen-hizmet-tek-{tag}", "used_for": "Production",
                                                "busines_criticality": "2 - somewhat critical"},
         [rel("Depends on::Used by", "s3")]),
    ]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "ServiceNow")
        now = datetime.now(UTC)
        for key, cls, attrs, rels in spec:
            store.apply(IngestRecord(data_source="ServiceNow", run_id=run, source_key=ids[key], class_hint=cls,
                                     observed_at=now, attributes=attrs, relations=rels))
        store.finish_run(run)
    return ids


@pytest.fixture
def chain() -> dict[str, str]:
    return make_redundant_chain()


def _svc(doc: dict, sys_id: str) -> dict | None:
    return next((s for s in doc["services"] if s["sys_id"] == sys_id), None)


def test_one_cluster_member_down_degrades_service(reader, chain):
    r = reader.get("/api/v1/scenario", params={"ci": [chain["s1"]]})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert _svc(doc, chain["svc_ha"])["state"] == "degraded"
    assert _svc(doc, chain["svc_ha"])["state_tr"] == "Kapasite kaybıyla çalışır"
    assert _svc(doc, chain["svc_single"]) is None
    grp = next(g for g in doc["groups"] if g["sys_id"] == chain["cluster"])
    assert (grp["state"], grp["members_down"], grp["members_total"], grp["min_up"]) == ("degraded", 1, 2, 1)
    assert doc["counts"]["services_down"] == 0 and doc["counts"]["services_degraded"] == 1
    assert doc["redundancy_known"] is True
    assert "1 hizmet kapasite kaybıyla çalışır" in doc["summary"]
    assert "Kullanıcı sayısı" in doc["note"]


def test_both_members_down_takes_service_down(reader, chain):
    doc = reader.get("/api/v1/scenario", params={"ci": [chain["s1"], chain["s2"]]}).json()
    assert _svc(doc, chain["svc_ha"])["state"] == "down"
    assert _svc(doc, chain["svc_ha"])["production"] is True
    assert "1 hizmet kesilir (1 tanesi üretimde)" in doc["summary"]
    assert f"En kritik kesilen hizmet: sen-hizmet-ha-{chain['s1'][:6]}" in doc["summary"]


def test_location_scenario_takes_every_ci_in_location(reader, chain):
    doc = reader.get("/api/v1/scenario", params={"location": chain["loc"]}).json()
    assert doc["scenario"]["cis"] == 2 and doc["scenario"]["location"]["name"].startswith("senaryo-dc-")
    assert _svc(doc, chain["svc_ha"])["state"] == "down"
    # konum ve CI birlikte: tek sunuculu hizmet de kesilir
    both = reader.get("/api/v1/scenario", params={"location": chain["loc"], "ci": [chain["s3"]]}).json()
    assert {s["sys_id"] for s in both["services"] if s["state"] == "down"} >= {chain["svc_ha"], chain["svc_single"]}
    assert both["services"][0]["state"] == "down"


def test_ci_without_service_is_reported_as_unlinked(reader, chain):
    doc = reader.get("/api/v1/scenario", params={"ci": [chain["orphan"]]}).json()
    assert doc["services"] == [] and doc["counts"]["unlinked"] == 1
    assert "hiçbir hizmet etkilenmiyor" in doc["summary"] and "1 CI hiçbir hizmete bağlı değil" in doc["summary"]


def test_validation(reader, chain):
    assert reader.get("/api/v1/scenario").status_code == 400
    assert reader.get("/api/v1/scenario", params={"ci": ["kisa"]}).status_code == 400
    assert reader.get("/api/v1/scenario", params={"ci": ["0" * 32]}).status_code == 404
    assert reader.get("/api/v1/scenario", params={"location": "0" * 32}).status_code == 404
    assert reader.get("/api/v1/scenario", params={"ci": [chain["s1"]] * 51}).status_code == 422


def test_too_large_scenario_is_refused(chain):
    with make_client(("evren_reader",), "senaryo-sinir") as c:
        md = c.app.state.metadata
        c.app.state.metadata = dataclasses.replace(md, redundancy={**md.redundancy, "max_scenario_cis": 1})
        try:
            r = c.get("/api/v1/scenario", params={"location": chain["loc"]})
        finally:
            c.app.state.metadata = md
    assert r.status_code == 400 and r.json()["error"]["code"] == "senaryo_buyuk"


def test_hidden_services_are_counted_not_named(chain):
    """Yalnız Linux sunucu okuyan rol: hizmet ve küme adları yazılmaz, sayıları söylenir; sonuç yine bütün graftan."""
    role = f"senaryo_linux_{uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity)
                     VALUES (%s, 'cmdb_ci_linux_server', 'read', 'internal')""", (role,))
    with make_client((role,), "senaryo-linux") as c:
        r = c.get("/api/v1/scenario", params={"ci": [chain["s1"], chain["s2"]]})
        spof = c.get(f"/api/v1/ci/{chain['svc_ha']}/spof")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["services"] == [] and doc["services_hidden"] == 1 and doc["groups"] == []
    assert doc["counts"]["services_down"] == 1 and doc["counts"]["hidden"] == 2
    assert "görme yetkiniz dışındaki bir hizmet" in doc["summary"] and "sen-hizmet" not in r.text
    assert "sen-kume" not in r.text
    assert spof.status_code == 403  # hizmeti okuyamayan tek hata noktalarını da göremez


def test_single_points_with_and_without_redundancy(reader, chain):
    ha = reader.get(f"/api/v1/ci/{chain['svc_ha']}/spof").json()
    assert ha["applicable"] is True and ha["redundancy_known"] is True
    assert [i["sys_id"] for i in ha["items"]] == [chain["cluster"]]  # üyelerden biri tek başına kesmez
    assert ha["items"][0]["group"] is True and ha["dependencies"] == 3
    single = reader.get(f"/api/v1/ci/{chain['svc_single']}/spof").json()
    assert [i["sys_id"] for i in single["items"]] == [chain["s3"]]
    assert single["redundancy_known"] is False and "yedeklilik CMDB'de modellenmemiş olabilir" in single["text"]
    server = reader.get(f"/api/v1/ci/{chain['s3']}/spof").json()
    assert server["applicable"] is False and server["items"] == []


def test_spof_validation(reader):
    assert reader.get("/api/v1/ci/kisa/spof").status_code == 400
    assert reader.get(f"/api/v1/ci/{'0' * 32}/spof").status_code == 404


def test_requester_role_sees_only_counts_outside_its_scope(chain):
    """Talep eden (koşullu okuma): koşulu sağlamayan CI'ı adıyla senaryoya ekleyemez; konum senaryosu çalışır. Hizmet
    listesini koşulsuz okuduğu için (0062) kesilen hizmeti görür; kapsamı dışındaki sunucu ve kümenin adı yazılmaz."""
    with make_client(("evren_requester",), "senaryo-talep") as c:
        named = c.get("/api/v1/scenario", params={"ci": [chain["s3"]]})
        loc = c.get("/api/v1/scenario", params={"location": chain["loc"]})
    assert named.status_code == 403 and "koşulunu" in named.json()["error"]["message"]
    assert loc.status_code == 200, loc.text
    doc = loc.json()
    assert [x["sys_id"] for x in doc["services"]] == [chain["svc_ha"]] and doc["services_hidden"] == 0
    assert doc["scenario"]["named"] == [] and doc["groups"] == [] and doc["counts"]["hidden"] == 3
    assert "sen-kume" not in loc.text and "sen-s1" not in loc.text



# ------------------------------------------------------------------ gerekçe, güvenilirlik, kapsam (Z1.2b)
def test_each_service_explains_why_with_a_chain(reader, chain):
    tag = chain["s1"][:6]
    doc = reader.get("/api/v1/scenario", params={"ci": [chain["s1"]]}).json()
    ha = _svc(doc, chain["svc_ha"])
    assert [x["name"] for x in ha["path"]] == [f"sen-s1-{tag}", f"sen-kume-{tag}", f"sen-hizmet-ha-{tag}"]
    assert ha["path"][0]["state_tr"] == "Senaryoda düşüyor" and ha["path"][1]["note"] == "2 üyeden 1 tanesi düşüyor; en az 1 üye gerekir"
    assert "kesilmiyor, kapasitesi azalıyor" in ha["reason"]
    both = reader.get("/api/v1/scenario", params={"ci": [chain["s3"]]}).json()
    single = _svc(both, chain["svc_single"])
    assert single["reason"] == f"sen-s3-{tag} düşüyor ve hizmet ona doğrudan bağlı; zincirde yedekli grup yok."
    down = reader.get("/api/v1/scenario", params={"ci": [chain["s1"], chain["s2"]]}).json()
    assert "kalan üye yetmiyor" in _svc(down, chain["svc_ha"])["reason"]


def test_scope_confidence_and_recommendations(reader, chain):
    doc = reader.get("/api/v1/scenario", params={"ci": [chain["s3"], chain["orphan"]]}).json()
    sc = doc["scenario"]
    assert sc["by_class"] == [{"class_label": sc["by_class"][0]["class_label"], "count": 2}]
    assert "yukarı doğru izlendi" in sc["method"]
    conf = doc["confidence"]
    assert conf["level"] == "low" and "2 CI'dan 1 tanesi hiçbir hizmete bağlı değil" in conf["text"]
    assert any("küme kaydı yok" in r for r in conf["reasons"])
    assert [c["name"] for c in doc["unlinked_cis"]] == [f"sen-yalniz-{chain['s1'][:6]}"]
    recs = doc["recommendations"]
    assert recs[0].startswith("Kesilecek 1 hizmetin sahiplerine") and any("hizmet ilişkilerini tamamlayın" in r for r in recs)
    good = reader.get("/api/v1/scenario", params={"ci": [chain["s1"]]}).json()["confidence"]
    assert good["level"] == "high", good


def test_hidden_links_in_chain_are_not_named(chain):
    role = f"senaryo_zincir_{uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
        for res in ("cmdb_ci_linux_server", "cmdb_ci_service"):
            o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity)
                         VALUES (%s, %s, 'read', 'internal')""", (role, res))
    with make_client((role,), "senaryo-zincir") as c:
        doc = c.get("/api/v1/scenario", params={"ci": [chain["s1"]]}).json()
    ha = _svc(doc, chain["svc_ha"])
    assert ha["path"][1] == {"state": "degraded", "state_tr": "Kapasite kaybıyla çalışır", "sys_id": None,
                             "name": "görme yetkiniz dışındaki bir CI", "class_label": None,
                             "note": "2 üyeden 1 tanesi düşüyor; en az 1 üye gerekir"}
    assert "sen-kume" not in str(doc)


def test_single_points_show_the_way_from_service(reader, chain):
    ha = reader.get(f"/api/v1/ci/{chain['svc_ha']}/spof").json()
    assert ha["items"][0]["via"] == []  # küme hizmete doğrudan bağlı
    single = reader.get(f"/api/v1/ci/{chain['svc_single']}/spof").json()
    assert single["items"][0]["via"] == []
