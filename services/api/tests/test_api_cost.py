"""Hizmet ve birim bazında maliyet (Z1.4b, F3-07, ADR-0069): eşit paylı dağıtım, birim ve maliyet merkezi toplamları,
kapsama, ayrıntıya iniş, eksik maliyet dosyası ve toplu güncelleme (önizleme → onay → uzlaştırma). Veriler sentetiktir;
her test kendi CI'larını kurar (benzersiz adlarla), toplamları en az bu kadar diye denetler (veritabanı paylaşılır)."""
from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from evren_core.envelope import IngestRecord, RelationRef
from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

from .conftest import CSRF, make_client
from .scenarios import REPO, apply_pending_edits


@pytest.fixture(scope="module")
def world() -> dict[str, str]:
    """Ödeme hizmeti (birim: Finans) iki sunucuya, rapor hizmeti ortak sunucuya ve maliyeti eksik sunucuya dayanır.
    Ortak sunucu 900 TRY (iki hizmete 450'şer), ödeme sunucusu 100 TRY, bağlı olmayan sunucu 30 TRY, ABD doları
    girilmiş sunucu toplamlara girmez."""
    md = load_metadata(REPO / "metadata")
    ids = {k: uuid.uuid4().hex for k in ("pay", "shared", "missing", "lone", "usd", "svc_pay", "svc_rep", "dept", "cc")}
    tag = ids["pay"][:6]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.cmn_department (sys_id, name) VALUES (%s, %s)", (ids["dept"], f"Finans {tag}"))
        conn.execute("INSERT INTO ref.cmn_cost_center (sys_id, name) VALUES (%s, %s)", (ids["cc"], f"MM-{tag}"))
        conn.execute("SET ROLE evren_app_reconciler")
        rel = lambda *targets: [RelationRef(type="Depends on::Used by", direction="parent",  # noqa: E731
                                            target_source_key=ids[t]) for t in targets]
        spec = [
            ("pay", "cmdb_ci_linux_server", {"name": f"mt-odeme-{tag}", "serial_number": f"MT1{tag}", "cost": 100,
                                             "cost_cc": "TRY", "cost_center": ids["cc"]}, []),
            ("shared", "cmdb_ci_linux_server", {"name": f"mt-ortak-{tag}", "serial_number": f"MT2{tag}", "cost": 900,
                                                "cost_center": ids["cc"]}, []),
            ("missing", "cmdb_ci_linux_server", {"name": f"mt-eksik-{tag}", "serial_number": f"MT3{tag}"}, []),
            ("lone", "cmdb_ci_linux_server", {"name": f"mt-yalniz-{tag}", "serial_number": f"MT4{tag}", "cost": 30,
                                              "cost_cc": "TRY"}, []),
            ("usd", "cmdb_ci_linux_server", {"name": f"mt-dolar-{tag}", "serial_number": f"MT5{tag}", "cost": 70,
                                             "cost_cc": "USD"}, []),
            ("svc_pay", "cmdb_ci_service_auto", {"name": f"mt-odeme-hizmeti-{tag}", "used_for": "Production",
                                                 "busines_criticality": "1 - most critical", "department": ids["dept"]},
             rel("pay", "shared")),
            ("svc_rep", "cmdb_ci_service_auto", {"name": f"mt-rapor-hizmeti-{tag}", "used_for": "Production",
                                                 "busines_criticality": "3 - less critical"}, rel("shared", "missing")),
        ]
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "ServiceNow")
        now = datetime.now(UTC)
        out = {}
        for key, cls, attrs, rels in spec:
            res = store.apply(IngestRecord(data_source="ServiceNow", run_id=run, source_key=ids[key], class_hint=cls,
                                           observed_at=now, attributes=attrs, relations=rels))
            out[key] = res.ci_sys_id
        store.finish_run(run)
    return {**out, "tag": tag, "dept": ids["dept"], "cc": ids["cc"]}


def _svc(doc: dict, sys_id: str) -> dict:
    return next(s for s in doc["services"] if s["sys_id"] == sys_id)


def test_equal_share_units_cost_centers_and_coverage(reader, world):
    r = reader.get("/api/v1/cost")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["currency"] == "TRY" and doc["period_tr"] == "Aylık"
    pay, rep = _svc(doc, world["svc_pay"]), _svc(doc, world["svc_rep"])
    assert (pay["shared"], pay["own"], pay["total"]) == (550, 0, 550)
    assert rep["total"] == 450 and rep["missing"] == 1 and rep["coverage"] == 50  # ortak var, eksik sunucuda yok
    assert pay["coverage"] == 100 and pay["impact"] == 1 and pay["department_name"] == f"Finans {world['tag']}"
    assert pay["top"][0] == {"sys_id": world["shared"], "name": f"mt-ortak-{world['tag']}", "amount": 450}
    dept = next(d for d in doc["departments"] if d["id"] == world["dept"])
    assert dept == {"id": world["dept"], "name": f"Finans {world['tag']}", "amount": 550, "services": 1}
    cc = next(c for c in doc["cost_centers"] if c["id"] == world["cc"])
    assert cc["amount"] == 1000 and cc["cis"] == 2
    t = doc["totals"]
    assert t["unallocated"] >= 30 and t["total"] >= 1030 and t["total"] == pytest.approx(
        t["allocated"] + t["unallocated"] + t["hidden"], abs=0.05)
    assert any(o["currency"] == "USD" and o["cis"] >= 1 for o in doc["other_currency"])
    assert doc["summary"].startswith("Aylık toplam ") and " TRY dağıtıldı; " in doc["summary"]
    assert doc["coverage"]["missing"] >= 1


def test_drill_down_scopes_and_template(reader, world):
    tag = world["tag"]
    names = lambda r: {i["name"] for i in r.json()["items"]}  # noqa: E731
    miss = reader.get("/api/v1/ci", params={"scope": f"maliyet-eksik.{world['svc_rep']}"})
    assert miss.status_code == 200, miss.text
    assert names(miss) == {f"mt-eksik-{tag}"}
    lone = reader.get("/api/v1/ci", params={"scope": "maliyet-dagitilmayan", "q": tag})
    assert f"mt-yalniz-{tag}" in names(lone) and f"mt-dolar-{tag}" not in names(lone)  # başka para birimi sayılmaz
    assert reader.get("/api/v1/ci", params={"scope": "maliyet-olmayan"}).status_code == 400
    r = reader.get("/api/v1/cost/template", params={"scope": f"maliyet-eksik.{world['svc_rep']}"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿")), delimiter=";"))
    assert rows[0] == ["sys_id", "Ad (bilgi)", "Sınıf (bilgi)", "cost", "cost_cc"]
    assert rows[1][:2] == [world["missing"], f"mt-eksik-{tag}"] and rows[1][3:] == ["", "TRY"]
    assert reader.get("/api/v1/cost/template", params={"scope": "yok"}).status_code == 400


def test_bulk_update_preview_commit_and_reconcile(world, reader):
    tag = world["tag"]
    text = "\n".join([
        "sys_id;Ad (bilgi);cost;cost_cc",
        f"{world['missing']};mt-eksik-{tag};1250,50;try",       # Türkçe ondalık, küçük harfli para birimi
        f"{world['pay']};mt-odeme-{tag};100;TRY",               # değişiklik yok
        f"{world['lone']};x;-5;TRY",                            # negatif
        f"{world['usd']};x;=1+1;USD",                           # formül
        f"{world['missing']};tekrar;1;TRY",                     # aynı CI ikinci kez
        f"{'0' * 32};yok;1;TRY",                                # CI yok
        f"{world['shared']};x;950;TL",                          # para birimi kodu değil
    ])
    with make_client(("evren_reader", "evren_cmdb_editor"), "mt-duzenleyen") as c:
        p = c.post("/api/v1/bulk-edits/preview", json={"csv": text, "file_name": "maliyet.csv"}, headers=CSRF)
        assert p.status_code == 200, p.text
        doc = p.json()
        rows = {r["row"]: r for r in doc["rows"]}
        assert rows[1]["state"] == "change" and rows[1]["changes"] == [
            {"field": "cost", "label": "Maliyet", "before": "boş", "after": "1250.5"},
            {"field": "cost_cc", "label": "Maliyet para birimi", "before": "boş", "after": "TRY"}]
        assert rows[2]["state"] == "same"
        assert "En az 0" in " ".join(rows[3]["errors"]) and "formül" in " ".join(rows[4]["errors"])
        assert "ikinci kez" in rows[5]["errors"][0] and rows[6]["errors"] == ["CI bulunamadı"]
        assert "para birimi kodu" in " ".join(rows[7]["errors"])
        assert doc["counts"]["change"] == 1 and doc["counts"]["error"] == 5
        assert any(col["header"] == "Ad (bilgi)" and col["status"] == "unknown" for col in doc["columns"])
        bad = c.post("/api/v1/bulk-edits", json={"csv": text}, headers=CSRF)
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "idempotency_key_yok"
        key = f"mt-{tag}-toplu"
        ok = c.post("/api/v1/bulk-edits", json={"csv": text, "file_name": "maliyet.csv", "idempotency_key": key},
                    headers=CSRF)
        assert ok.status_code == 202, ok.text
        assert ok.json()["requests"] == 1 and ok.json()["fields"] == ["cost", "cost_cc"]
        again = c.post("/api/v1/bulk-edits", json={"csv": text, "file_name": "maliyet.csv", "idempotency_key": key},
                       headers=CSRF)
        assert again.status_code == 202 and again.json()["requests"] == 1  # yeniden oynatma: ikinci istek yazılmaz
        nothing = c.post("/api/v1/bulk-edits", json={"csv": f"sys_id;cost\n{world['pay']};100",
                                                     "idempotency_key": f"{key}-2"}, headers=CSRF)
        assert nothing.status_code == 422 and nothing.json()["error"]["code"] == "degisiklik_yok"
    with psycopg.connect() as conn:
        n = conn.execute("SELECT count(*) FROM ingest.manual_edit WHERE ci_sys_id = %s", (world["missing"],)).fetchone()[0]
        ev = conn.execute("SELECT detail FROM audit.security_event WHERE action = 'ci_bulk_edit' AND "
                          "detail->>'file_name' = 'maliyet.csv' ORDER BY id DESC LIMIT 1").fetchone()
    assert n == 1 and ev and ev[0]["rows"] == 1 and ev[0]["skipped"] == 6
    apply_pending_edits()
    rep = _svc(reader.get("/api/v1/cost").json(), world["svc_rep"])
    assert rep["total"] == pytest.approx(450 + 1250.5) and rep["coverage"] == 100 and rep["missing"] == 0
    attrs = {a["attribute"]: a for a in reader.get(f"/api/v1/ci/{world['missing']}").json()["attributes"]}
    assert float(attrs["cost"]["value"]) == 1250.5 and attrs["cost_cc"]["value"] == "TRY"
    assert attrs["cost"]["source"] == "Manual"  # elle değer: uzlaştırmadan geçti (kural 1)


def test_bulk_update_needs_write_permission_and_sys_id(world, reader):
    r = reader.post("/api/v1/bulk-edits/preview", json={"csv": f"sys_id;cost\n{world['pay']};1"}, headers=CSRF)
    assert r.status_code == 403
    with make_client(("evren_reader", "evren_cmdb_editor"), "mt-duzenleyen2") as c:
        r = c.post("/api/v1/bulk-edits/preview", json={"csv": "name;cost\nx;1"}, headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "sys_id_sutunu_yok"
        r = c.post("/api/v1/bulk-edits/preview", json={"csv": f"sys_id;sys_class_name\n{world['pay']};cmdb_ci_win_server"},
                   headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "alan_sutunu_yok"  # sınıf değişmez


def test_policy_currency_change_preview(world):
    with make_client(("evren_policy_manager",), "mt-politika") as c:
        view = c.get("/api/v1/policies/cost").json()
        sec = next(s for s in view["sections_view"] if s["id"] == "currency")
        assert sec["form"]["field"]["type"] == "choice" and sec["value"] == "TRY"
        doc = c.post("/api/v1/schema/policy-preview", json={"changes": [
            {"op": "set_policy", "table": "cost", "element": "currency", "payload": {"value": "USD"}}]},
            headers=CSRF).json()
        assert doc["ok"] is True, doc
        assert any(n.startswith("Para birimi TRY → USD") for n in doc["dry_run"]["notes"])
        bad = c.post("/api/v1/schema/policy-preview", json={"changes": [
            {"op": "set_policy", "table": "cost", "element": "currency", "payload": {"value": "lira"}}]},
            headers=CSRF).json()
        assert bad["ok"] is False and any("ISO 4217" in e for e in bad["errors"])
