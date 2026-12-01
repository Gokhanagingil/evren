"""Yaşam sonu radarı (Z1.4, F3-07, ADR-0068): radar sayıları ve hizmetler, CI ayrıntısı, CI listesinde ayrıntıya iniş,
katalog değişikliğinin provası (kurumun ek sözleşmesi), kalite kuralı önizlemesi. Veriler sentetiktir; her test kendi
CI'larını kurar (benzersiz adlarla) ve sayıları en az bu kadar diye denetler (veritabanı başka testlerle paylaşılır)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from evren_core.envelope import IngestRecord, RelationRef
from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

from .conftest import CSRF, make_client
from .scenarios import REPO


@pytest.fixture(scope="module")
def fleet() -> dict[str, str]:
    """Desteği bitmiş (2012 R2), bitmek üzere (2016) ve destekte (RHEL 9) sunucular; en kritik hizmet 2012 R2'ye,
    düşük kritik hizmet 2016'ya bağımlı; bir 2012 R2 sunucusu hiçbir hizmete bağlı değil."""
    md = load_metadata(REPO / "metadata")
    ids = {k: uuid.uuid4().hex for k in ("old", "old2", "soon", "ok", "svc1", "svc3")}
    tag = ids["old"][:6]
    rel = lambda target: [RelationRef(type="Depends on::Used by", direction="parent",  # noqa: E731
                                      target_source_key=ids[target])]
    spec = [
        ("old", "cmdb_ci_win_server", {"name": f"ys-eski-{tag}", "serial_number": f"YS1{tag}",
                                       "os": "Microsoft Windows Server 2012 R2 Standard"}, []),
        ("old2", "cmdb_ci_win_server", {"name": f"ys-eski2-{tag}", "serial_number": f"YS2{tag}",
                                        "os": "WindowsServer2012R2"}, []),
        ("soon", "cmdb_ci_win_server", {"name": f"ys-yakin-{tag}", "serial_number": f"YS3{tag}",
                                        "os": "Windows Server 2016 Datacenter"}, []),
        ("ok", "cmdb_ci_linux_server", {"name": f"ys-guncel-{tag}", "serial_number": f"YS4{tag}",
                                        "os": "Red Hat Enterprise Linux 9.4"}, []),
        ("svc1", "cmdb_ci_service_auto", {"name": f"ys-odeme-{tag}", "used_for": "Production",
                                          "busines_criticality": "1 - most critical"}, rel("old")),
        ("svc3", "cmdb_ci_service_auto", {"name": f"ys-rapor-{tag}", "used_for": "Production",
                                          "busines_criticality": "3 - less critical"}, rel("soon")),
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
    return {**ids, "tag": tag}


def _product(doc: dict, pid: str) -> dict:
    return next(p for p in doc["products"] if p["id"] == pid)


def test_radar_counts_products_and_services_at_risk(reader, fleet):
    r = reader.get("/api/v1/lifecycle")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["counts"]["ended"] >= 2 and doc["counts"]["ending"] >= 1 and doc["counts"]["supported"] >= 1
    old = _product(doc, "windows-server-2012-r2")
    assert old["state"] == "ended" and old["state_tr"] == "Desteği bitti" and old["cis"] >= 2
    assert old["scope"] == "yasam-sonu.windows-server-2012-r2"
    assert _product(doc, "windows-server-2016")["state"] == "ending"
    assert [p["state"] for p in doc["products"]][:1] == ["ended"]  # en riskli önce
    svc = next(s for s in doc["services"] if s["sys_id"] == fleet["svc1"])
    assert svc["impact"] == 1 and svc["worst"] == "ended" and svc["products"] == ["Windows Server 2012 R2"]
    assert svc["end"] == "2023-10-10" and svc["cis"] == 1
    low = next(s for s in doc["services"] if s["sys_id"] == fleet["svc3"])
    assert low["worst"] == "ending" and doc["services"].index(svc) < doc["services"].index(low)
    assert doc["risky_unlinked"] >= 1  # hizmete bağlı olmayan 2012 R2 sunucusu
    assert "desteği bitti" in doc["summary"] and "hizmet bunlara dayanıyor" in doc["summary"]
    kinds = {u["kind"] for u in doc["unmatched"]}
    assert kinds <= {"os", "software", "class"}


def test_ci_detail_and_drill_down_scopes(reader, fleet):
    old = reader.get(f"/api/v1/ci/{fleet['old']}").json()["lifecycle"]
    assert old["id"] == "windows-server-2012-r2" and old["state"] == "ended" and old["end"] == "2023-10-10"
    assert reader.get(f"/api/v1/ci/{fleet['ok']}").json()["lifecycle"]["state"] == "supported"
    assert reader.get(f"/api/v1/ci/{fleet['svc1']}").json()["lifecycle"] is None  # hizmet katalog sınıfı değil
    names = lambda r: {i["name"] for i in r.json()["items"]}  # noqa: E731
    tag = fleet["tag"]
    ended = reader.get("/api/v1/ci", params={"scope": "yasam-sonu-bitti", "q": "ys-"})
    assert ended.status_code == 200, ended.text
    assert {f"ys-eski-{tag}", f"ys-eski2-{tag}"} <= names(ended) and f"ys-yakin-{tag}" not in names(ended)
    soon = reader.get("/api/v1/ci", params={"scope": "yasam-sonu-bitiyor", "q": f"ys-yakin-{tag}"})
    assert names(soon) == {f"ys-yakin-{tag}"}
    prod = reader.get("/api/v1/ci", params={"scope": "yasam-sonu.windows-server-2012-r2", "q": tag})
    assert names(prod) == {f"ys-eski-{tag}", f"ys-eski2-{tag}"}
    bad = reader.get("/api/v1/ci", params={"scope": "yasam-sonu.olmayan-urun"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "gecersiz_kapsam"


def test_contract_extension_preview_and_catalog_view(fleet):
    """Kurum 2012 R2 için ek sözleşme alırsa: prova durum sayılarının değişeceğini söyler, yazmaz."""
    with make_client(("evren_policy_manager",), "ys-politika") as c:
        view = c.get("/api/v1/policies/lifecycle").json()
        sec = next(s for s in view["sections_view"] if s["id"] == "products")
        assert sec["form"]["per_row"] and sec["form"]["removable"] and sec["form"]["add"]["key_from"] == "label"
        cls_field = next(f for f in sec["form"]["add"]["fields"] if f["path"] == ["classes", "0"])
        assert cls_field["type"] == "choice" and any(o[0] == "cmdb_ci_db_mssql_instance" for o in cls_field["options"])
        rows = [dict(r) for r in sec["value"]]
        for r in rows:
            if r["id"] == "windows-server-2012-r2":
                r["extended_until"] = "2029-12-31"
        change = {"op": "set_policy", "table": "lifecycle", "element": "products", "payload": {"value": rows}}
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [change]}, headers=CSRF).json()
        assert doc["ok"] is True, doc
        assert {"policy": "Yaşam sonu kataloğu", "section": "Ürünler", "label": "Windows Server 2012 R2",
                "before": next(i["text"] for i in sec["items"] if i["key"] == "windows-server-2012-r2"),
                "after": next(d["after"] for d in doc["dry_run"]["diff"])} in doc["dry_run"]["diff"]
        assert "Kurumun ek sözleşmesiyle bitiş 31.12.2029" in doc["dry_run"]["diff"][0]["after"]
        assert any(n.startswith("CI sayıları:") and "desteği bitti" in n for n in doc["dry_run"]["notes"])
        # Yeni ürün: eşleme metni ve sürüm öneki olmadan reddedilir; gölgeleyen satır reddedilir
        bad = [*sec["value"], {"id": "windows-server", "label": "Windows Server", "kind": "os", "match": [{}],
                               "support_end": "2030-01-01"}]
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [
            {"op": "set_policy", "table": "lifecycle", "element": "products", "payload": {"value": bad}}]},
            headers=CSRF).json()
        assert doc["ok"] is False and any("aranan metin ya da sürüm öneki" in e for e in doc["errors"])
        shadow = [{"id": "windows-server", "label": "Windows Server", "kind": "os",
                   "match": [{"contains": "windows server"}], "support_end": "2030-01-01"}, *sec["value"]]
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [
            {"op": "set_policy", "table": "lifecycle", "element": "products", "payload": {"value": shadow}}]},
            headers=CSRF).json()
        assert doc["ok"] is False and any("gölgeliyor" in e for e in doc["errors"])
    # Yazılmadı: radar hâlâ "bitti" diyor
    with make_client(("evren_reader",), "ys-okur") as r:
        assert _product(r.get("/api/v1/lifecycle").json(), "windows-server-2012-r2")["state"] == "ended"


def test_quality_rule_preview_names_product_and_end(fleet):
    with make_client(("evren_reader", "evren_config_manager"), "ys-kural") as c:
        r = c.post("/api/v1/quality/rules/preview", json={
            "check_kind": "lifecycle_risk", "params": {"states": ["ended", "ending"]}, "scope_class": "cmdb_ci",
            "scope_query": "nameSTARTSWITHys-"}, headers=CSRF)
        assert r.status_code == 200, r.text
        p = r.json()
        assert p["valid"] and p["matched"] >= 3 and p["summary"] == "Yaşam sonu: desteği bitti veya desteği bitiyor"
        whys = {s["why"] for s in p["sample"]}
        assert "Windows Server 2012 R2: desteği bitti (10.10.2023)" in whys or \
            "Windows Server 2016: desteği bitiyor (12.01.2027)" in whys
        bad = c.post("/api/v1/quality/rules/preview", json={
            "check_kind": "lifecycle_risk", "params": {"states": ["supported"]}, "scope_class": "cmdb_ci",
            "scope_query": ""}, headers=CSRF).json()
        assert bad["valid"] is False and "Durumlar" in bad["problem"]
