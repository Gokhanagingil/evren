"""Lisans yönetimi (Z1.6, F3-11, ADR-0071): katalog (politika seti), hak girişi, CMDB'den kullanım (host çekirdeği,
çekirdek, yazılımın sunucusu), uyum durumları, CI listesine iniş, değişiklik geçmişi, emeklilik, CSV ile yükleme, yetki.
Veriler sentetiktir. Test kendi ürünlerini politika setiyle (dört göz) ekler ve sonunda geri alır; sayılar bu ürünlerin
eşleşme metniyle (benzersiz) yalnız bu testin CI'larını kapsar."""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from .conftest import CSRF, make_client
from .test_api_ai_gov import _publish

LM = ("evren_license_manager",)


def _ci(o, cls: str, name: str, attrs: dict) -> str:
    return o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES (%s, %s, %s) "
                     "RETURNING sys_id", (cls, name, Jsonb(attrs))).fetchone()[0]


def _rel(o, parent: str, child: str, kind: str) -> None:
    o.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type "
              "WHERE name = %s", (parent, child, kind))


@pytest.fixture(scope="module")
def world():
    tag = uuid.uuid4().hex[:6]
    t = f"LisansTest{tag}"
    with psycopg.connect(autocommit=True) as o:
        esx = _ci(o, "cmdb_ci_esx_server", f"lt-esx-{tag}", {"cpu_core_count": 32})
        g1 = _ci(o, "cmdb_ci_win_server", f"lt-dc1-{tag}", {"os": f"{t} Server Datacenter", "cpu_core_count": 4})
        g2 = _ci(o, "cmdb_ci_win_server", f"lt-dc2-{tag}", {"os": f"{t} Server Datacenter", "cpu_core_count": 4})
        p1 = _ci(o, "cmdb_ci_win_server", f"lt-dc3-{tag}", {"os": f"{t} Server Datacenter", "cpu_core_count": 16})
        s1 = _ci(o, "cmdb_ci_win_server", f"lt-std1-{tag}", {"os": f"{t} Server Standard", "cpu_core_count": 8})
        _ci(o, "cmdb_ci_win_server", f"lt-std2-{tag}", {"os": f"{t} Server Standard"})  # çekirdek yok
        sql = _ci(o, "cmdb_ci_db_mssql_instance", f"{t} SQL", {})
        _rel(o, g1, esx, "Virtualized by::Virtualizes")
        _rel(o, g2, esx, "Virtualized by::Virtualizes")
        _rel(o, sql, s1, "Runs on::Runs")
    products = [{"id": f"lt-{tag}-dc", "label": f"LT {tag} Datacenter", "kind": "os",
                 "contains": [t, "datacenter"], "metric": "host_core"},
                {"id": f"lt-{tag}-std", "label": f"LT {tag} Standard", "kind": "os",
                 "contains": [t, "standard"], "metric": "core"},
                {"id": f"lt-{tag}-sql", "label": f"LT {tag} SQL", "kind": "software",
                 "classes": ["cmdb_ci_db_mssql_instance"], "contains": [t], "metric": "core"}]
    with make_client(("evren_policy_manager",), "lt-hazirlayan") as prep, \
            make_client(("evren_policy_manager",), "lt-onaylayan") as appr:
        view = prep.get("/api/v1/policies/licensing").json()
        current = next(s for s in view["sections_view"] if s["id"] == "products")["value"]
        change = {"op": "set_policy", "table": "licensing", "element": "products",
                  "payload": {"value": [*current, *products]}}
        sid = _publish(prep, appr, [change], "Lisans testi ürünleri")
        yield {"tag": tag, "esx": esx, "g1": g1, "p1": p1, "sql": sql, "dc": f"lt-{tag}-dc", "std": f"lt-{tag}-std",
               "sqlp": f"lt-{tag}-sql"}
        with psycopg.connect(autocommit=True) as o:  # testin hakları emekliye (silinmez); katalog dışı uyarısı kalmasın
            o.execute("""UPDATE sam.alm_license SET state = 'retired', retired_by = 'api-test', retired_at = now(),
                                retire_reason = 'API testi sonu temizliği' WHERE state = 'active' AND product LIKE %s""",
                      (f"lt-{tag}-%",))
        rv = prep.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": f"lt-rv-{sid[:8]}"},
                       headers=CSRF)
        rid = rv.json()["id"]
        prep.post(f"/api/v1/schema/change-sets/{rid}/submit", headers=CSRF)
        appr.post(f"/api/v1/schema/change-sets/{rid}/approve", json={"note": "Test sonu geri alma"}, headers=CSRF)
        appr.post(f"/api/v1/schema/change-sets/{rid}/publish", headers=CSRF)


def _ent(c, product: str, metric: str, rights: int, **extra) -> dict:
    body = {"display_name": f"Hak {product}", "product": product, "license_metric": metric,
            "purchased_rights": rights, "supplier": "TED-0012", "contract": "SOZ-0034",
            "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}", **extra}
    r = c.post("/api/v1/licenses/entitlements", json=body, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


def _product(doc: dict, pid: str) -> dict:
    return next(p for p in doc["products"] if p["id"] == pid)


def test_usage_and_compliance_from_cmdb(world):
    soon = (date.today() + timedelta(days=30)).isoformat()
    with make_client(LM, "lt-lisans") as c:
        _ent(c, world["dc"], "host_core", 40)
        _ent(c, world["std"], "core", 24, license_type="subscription", end_date=soon)
        _ent(c, world["sqlp"], "core", 16)
        doc = c.get("/api/v1/licenses").json()
    dc = _product(doc, world["dc"])
    # hostlar: ESX (32 çekirdek, iki misafir bir kez) + fiziksel sunucu (16) = 48 > 40
    assert (dc["used"], dc["rights"], dc["delta"], dc["status"], dc["hosts"], dc["cis"]) == (48, 40, -8, "over", 2, 3)
    std = _product(doc, world["std"])
    assert std["status"] == "inconclusive" and std["used"] == 8 and "1 bilgisayarda çekirdek sayısı yok" in std["reasons"][0]
    assert std["expiring"][0]["end_date"] == soon and any(e["end_date"] == soon for e in doc["expiring"])
    sql = _product(doc, world["sqlp"])
    assert sql["used"] == 8 and sql["status"] in ("ok", "inconclusive")  # yazılımın çekirdeği çalıştığı sunucudan
    if sql["status"] == "ok":
        assert sql["delta"] == 8
    assert doc["products"][0]["status"] in ("over", "unlicensed") and doc["counts"]["over"] >= 1
    assert "hak kullanımı karşılamıyor" in doc["summary"]
    m365 = _product(doc, "microsoft-365")
    assert m365["status"] == "not_measurable" and "sayılamaz" in m365["reasons"][0]
    with make_client(("evren_reader",), "lt-okur") as r:
        names = {i["name"] for i in r.get("/api/v1/ci", params={"scope": f"lisans.{world['dc']}"}).json()["items"]}
        assert names == {f"lt-dc1-{world['tag']}", f"lt-dc2-{world['tag']}", f"lt-dc3-{world['tag']}"}
        assert r.get("/api/v1/licenses").status_code == 403  # lisans uyumu okuyucuya açık değil


def test_entitlement_rules_history_and_retire(world):
    with make_client(LM, "lt-lisans2") as c:
        bad = c.post("/api/v1/licenses/entitlements", json={
            "display_name": "Yanlış ölçüt", "product": world["dc"], "license_metric": "installation",
            "purchased_rights": 5, "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}"}, headers=CSRF)
        assert bad.status_code == 422 and "host çekirdeği ölçütüyle" in bad.json()["error"]["details"][0]["hata"]
        nope = c.post("/api/v1/licenses/entitlements", json={
            "display_name": "Katalogda yok", "product": "olmayan-urun", "license_metric": "core", "purchased_rights": 5,
            "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}"}, headers=CSRF)
        assert nope.status_code == 422 and "kataloğunda yok" in nope.json()["error"]["details"][0]["hata"]
        sub = c.post("/api/v1/licenses/entitlements", json={
            "display_name": "Abonelik", "product": world["dc"], "license_metric": "host_core", "purchased_rights": 5,
            "license_type": "subscription", "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}"}, headers=CSRF)
        assert sub.status_code == 422 and "bitiş tarihi gerekli" in sub.json()["error"]["details"][0]["hata"]
        key = f"lt-{uuid.uuid4().hex[:12]}"
        body = {"display_name": "Tekrar", "product": world["dc"], "license_metric": "host_core", "purchased_rights": 8,
                "idempotency_key": key}
        first = c.post("/api/v1/licenses/entitlements", json=body, headers=CSRF).json()
        again = c.post("/api/v1/licenses/entitlements", json=body, headers=CSRF)
        assert again.json()["sys_id"] == first["sys_id"]  # yinelenen istek ikinci hak açmaz
        sid = first["sys_id"]
        assert c.patch(f"/api/v1/licenses/entitlements/{sid}", json={"purchased_rights": 16}, headers=CSRF).status_code == 422
        up = c.patch(f"/api/v1/licenses/entitlements/{sid}", json={"purchased_rights": 16,
                                                                     "change_note": "Ek satın alma faturası"}, headers=CSRF)
        assert up.status_code == 200, up.text
        assert c.post(f"/api/v1/licenses/entitlements/{sid}/retire", json={"reason": "kısa"}, headers=CSRF).status_code == 422
        assert c.post(f"/api/v1/licenses/entitlements/{sid}/retire", json={"reason": "Sözleşme feshedildi, hak iade."},
                      headers=CSRF).status_code == 200
        assert c.patch(f"/api/v1/licenses/entitlements/{sid}", json={"purchased_rights": 1, "change_note": "Emekliye değişiklik"},
                       headers=CSRF).status_code == 409
        detail = c.get(f"/api/v1/licenses/entitlements/{sid}").json()
        assert detail["state"] == "retired" and [h["action"] for h in detail["history"]] == ["create", "update", "retire"]
        assert detail["history"][1]["before"] == {"purchased_rights": 8} and detail["history"][1]["after"] == {
            "purchased_rights": 16}
    with make_client(("evren_reader",), "lt-okur2") as r:
        assert r.post("/api/v1/licenses/entitlements", json=body, headers=CSRF).status_code == 403
    with psycopg.connect() as conn:
        ev = conn.execute("SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id",
                          (f"alm_license:{sid}",)).fetchall()
    assert [e[0] for e in ev] == ["license_create", "license_update", "license_retire"]


def test_csv_import_preview_and_commit(world):
    text = "\n".join([
        "Ad;Ürün;Ölçüt;Adet;Bitiş;Tedarikçi;Gereksiz",
        f"Toplu hak 1;{world['dc']};host_core;8;;TED-0012;x",
        f"Toplu hak 2;{world['dc']};core;4;;;",           # ölçüt uyuşmuyor
        f"=CMD();{world['dc']};host_core;1;;;",            # formül
        f"Toplu hak 3;{world['std']};core;abc;;;",         # adet sayı değil
    ])
    with make_client(LM, "lt-lisans3") as c:
        p = c.post("/api/v1/licenses/entitlements/import/preview", json={"csv": text}, headers=CSRF)
        assert p.status_code == 200, p.text
        p = p.json()
        assert (p["valid"], p["invalid"]) == (1, 3) and p["ignored_columns"] == ["Gereksiz"]
        errors = {r["row"]: " ".join(r["errors"]) for r in p["rows"]}
        assert "host çekirdeği" in errors[2] and "Formül" in errors[3] and "tam sayı" in errors[4], errors
        bad = c.post("/api/v1/licenses/entitlements/import/preview", json={"csv": "Ad;Adet\nx;1"}, headers=CSRF)
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "eksik_sutun"
        ok = c.post("/api/v1/licenses/entitlements/import", json={"csv": text, "file_name": "haklar.csv",
                                                                   "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}"},
                    headers=CSRF)
        assert ok.status_code == 201 and ok.json()["created"] == 1 and ok.json()["skipped"] == 3
        number = ok.json()["numbers"][0]
        doc = c.get("/api/v1/licenses").json()
        ent = next(e for e in doc["entitlements"] if e["number"] == number)
        assert ent["supplier"] == "TED-0012" and ent["product"] == world["dc"] and ent["purchased_rights"] == 8
    with psycopg.connect() as conn:
        hist = conn.execute("SELECT h.note FROM sam.alm_license_history h JOIN sam.alm_license l ON l.sys_id = h.license "
                            "WHERE l.number = %s", (number,)).fetchone()[0]
        detail = conn.execute("SELECT detail FROM audit.security_event WHERE action = 'license_import' ORDER BY id DESC "
                              "LIMIT 1").fetchone()[0]
    assert hist == "Dosyadan yüklendi: haklar.csv" and detail["rows"] == 1 and json.dumps(detail).count(number) == 1


def test_policy_preview_tells_how_compliance_changes(world):
    """Katalog provası: ölçüt değişince ürünün durumu ve kullanımı nasıl değişir; katalogdan çıkan ürün söylenir."""
    with make_client(("evren_policy_manager",), "lt-prova") as c:
        rows = next(s for s in c.get("/api/v1/policies/licensing").json()["sections_view"] if s["id"] == "products")["value"]
        changed = [dict(r, metric="installation") if r["id"] == world["dc"] else r for r in rows
                   if r["id"] != world["sqlp"]]
        r = c.post("/api/v1/schema/policy-preview", json={"changes": [
            {"op": "set_policy", "table": "licensing", "element": "products", "payload": {"value": changed}}]}, headers=CSRF)
        assert r.status_code == 200, r.text
        notes = " ".join(r.json()["dry_run"]["notes"])
    # host çekirdeği hakları kurulum ölçütüne sayılmaz: ürün hakkı yok olur, kullanım 3 kurulum
    assert f"LT {world['tag']} Datacenter: " in notes and "→ hakkı yok; kullanım 48 → 3 kurulum" in notes, notes
    assert f"LT {world['tag']} SQL katalogdan çıkar" in notes


@pytest.fixture
def grc_mirror():
    """GRC Platformu yansıması (görev çalışanının yazdığı; burada sahibin rolüyle, test sonunda eski hâline döner)."""
    with psycopg.connect(autocommit=True) as o:
        before_s = o.execute("SELECT code, name, status, tier FROM sam.grc_supplier").fetchall()
        before_c = o.execute("SELECT code, supplier, title, start_date, end_date, notice_days, status "
                             "FROM sam.grc_contract").fetchall()
        o.execute("DELETE FROM sam.grc_contract")
        o.execute("DELETE FROM sam.grc_supplier")
        o.execute("""INSERT INTO sam.grc_supplier (code, name, status) VALUES ('TED-0012', 'Örnek Yazılım A.Ş.', 'active'),
                     ('TED-0040', 'Örnek Veritabanı A.Ş.', 'suspended')""")
        o.execute("""INSERT INTO sam.grc_contract (code, supplier, title, end_date, status) VALUES
                     ('SOZ-0034', 'TED-0012', 'Kurumsal yazılım anlaşması', '2099-12-31', 'active'),
                     ('SOZ-0062', 'TED-0040', 'Veritabanı lisans ve destek', '2020-01-31', 'expired')""")
        yield
        o.execute("DELETE FROM sam.grc_contract")
        o.execute("DELETE FROM sam.grc_supplier")
        for row in before_s:
            o.execute("INSERT INTO sam.grc_supplier (code, name, status, tier) VALUES (%s, %s, %s, %s)", row)
        for row in before_c:
            o.execute("INSERT INTO sam.grc_contract (code, supplier, title, start_date, end_date, notice_days, status) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s)", row)


def test_supplier_and_contract_codes_are_checked_against_grc(world, grc_mirror):
    def body(**kw):
        return {"display_name": "GRC kodlu hak", "product": world["dc"], "license_metric": "host_core",
                "purchased_rights": 2, "idempotency_key": f"lt-{uuid.uuid4().hex[:12]}", **kw}
    with make_client(LM, "lt-grc") as c:
        r = c.post("/api/v1/licenses/entitlements", json=body(supplier="TED-9999"), headers=CSRF)
        assert r.status_code == 422 and "Tedarikçi kodu GRC Platformu'nda yok" in r.json()["error"]["details"][0]["hata"]
        r = c.post("/api/v1/licenses/entitlements", json=body(supplier="TED-0012", contract="SOZ-0062"), headers=CSRF)
        assert r.status_code == 422 and "başka bir tedarikçiye bağlı" in r.json()["error"]["details"][0]["hata"]
        ok = c.post("/api/v1/licenses/entitlements", json=body(supplier="TED-0012", contract="SOZ-0034"), headers=CSRF)
        assert ok.status_code == 201, ok.text
        old = c.post("/api/v1/licenses/entitlements", json=body(supplier="TED-0040", contract="SOZ-0062"), headers=CSRF)
        assert old.status_code == 201  # uyuşmazlık engellemez, uyarı olarak görünür
        doc = c.get("/api/v1/licenses").json()
        e_ok = next(e for e in doc["entitlements"] if e["sys_id"] == ok.json()["sys_id"])
        e_old = next(e for e in doc["entitlements"] if e["sys_id"] == old.json()["sys_id"])
        assert (e_ok["supplier_name"], e_ok["contract_title"], e_ok["grc_notes"]) == (
            "Örnek Yazılım A.Ş.", "Kurumsal yazılım anlaşması", [])
        assert any("askıda" in n for n in e_old["grc_notes"]) and any("süresi dolmuş" in n for n in e_old["grc_notes"])
        assert "GRC Platformu'ndaki kayıtla uyuşmuyor" in doc["summary"]
        assert [s["code"] for s in doc["supplier_options"]] == ["TED-0012", "TED-0040"]
        assert [x["code"] for x in doc["contract_options"]] == ["SOZ-0034"]  # süresi dolan önerilmez
        # CSV yüklemede de aynı denetim
        p = c.post("/api/v1/licenses/entitlements/import/preview", json={"csv": (
            f"Ad;Ürün;Ölçüt;Adet;Tedarikçi\nX hak;{world['dc']};host_core;1;TED-7777")}, headers=CSRF).json()
        assert "GRC Platformu'nda yok" in p["rows"][0]["errors"][0]
        for sid in (ok.json()["sys_id"], old.json()["sys_id"]):
            c.post(f"/api/v1/licenses/entitlements/{sid}/retire", json={"reason": "GRC testi sonu temizliği"},
                   headers=CSRF)


def test_table_api_serves_alm_license_with_license_permission(world):
    with make_client(LM, "lt-tablo") as c:
        sid = _ent(c, world["dc"], "host_core", 3)["sys_id"]
        r = c.get("/api/now/table/alm_license", params={"sysparm_query": f"product={world['dc']}^state=active",
                                                        "sysparm_fields": "number,purchased_rights,license_metric,supplier"})
        assert r.status_code == 200, r.text
        rows = r.json()["result"]
        assert any(x["purchased_rights"] == "3" and x["license_metric"] == "host_core" and x["supplier"] == "TED-0012"
                   for x in rows)
        one = c.get(f"/api/now/table/alm_license/{sid}").json()["result"]
        assert one["product"] == world["dc"] and one["sys_id"] == sid
    with make_client(("evren_reader",), "lt-tablo-okur") as r:
        assert r.get("/api/now/table/alm_license").status_code == 403
    with make_client(("evren_auditor",), "lt-tablo-denetci") as a:
        assert a.get("/api/now/table/alm_license", params={"sysparm_limit": 1}).status_code == 200


def test_allocation_to_devices_counts_gaps_and_guards_rights(world):
    """C1.5b (ADR-0086): hak cihaza atanır (yazılımda çalıştığı bilgisayar, host ölçütünde sanallaştırma sunucusu);
    çekirdek ölçütünde adet cihazın çekirdeğinden; toplam hakkı aşamaz; aynı cihaza iki kez atanmaz; ürün ayrıntısı
    kullanmayan atamayı ve atamasız kullanımı sayar, CI listesine iner; adet atanandan aşağı inemez; kaldırma gerekçeli
    ve geçmişte; CI ayrıntısında yalnız lisans okuyana görünür."""
    t = world["tag"]
    with psycopg.connect(autocommit=True) as o:
        s1 = o.execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE name = %s", (f"lt-std1-{t}",)).fetchone()[0]

    def alloc(c, ent, ci, **kw):
        return c.post(f"/api/v1/licenses/entitlements/{ent}/allocations",
                      json={"ci": ci, "idempotency_key": f"al-{uuid.uuid4().hex[:12]}", **kw}, headers=CSRF)

    with make_client(LM, "lt-atama") as c:
        ent = _ent(c, world["sqlp"], "core", 16)["sys_id"]
        assert alloc(c, ent, world["sql"]).json()["error"]["code"] == "cihaz_turu"     # yazılım CI'ına değil
        ok = alloc(c, ent, s1)
        assert ok.status_code == 201, ok.text
        assert "8/16" in ok.json()["message"]                                           # çekirdek cihazdan
        assert alloc(c, ent, world["g1"], quantity=4, note="Yedek sunucu").status_code == 201
        assert alloc(c, ent, s1).json()["error"]["code"] == "zaten_atanmis"
        over = alloc(c, ent, world["p1"], quantity=10)
        assert over.status_code == 409 and "12 kadarı atanmış" in over.json()["error"]["message"]
        sqlp = _product(c.get("/api/v1/licenses").json(), world["sqlp"])
        a = sqlp["allocation"]
        assert (a["tracked"], a["allocated"], a["devices"], a["unallocated"], a["not_using"]) == (True, 12, 2, 0, 1)
        assert any("geri alınabilir" in x for x in a["text"])
        ids = lambda scope: {i["sys_id"] for i in c.get("/api/v1/ci", params={"scope": scope}).json()["items"]}  # noqa: E731
        assert ids(f"lisans.{world['sqlp']}.kullanmayan") == {world["g1"]}
        assert ids(f"lisans.{world['sqlp']}.atanmis") == {s1, world["g1"]}
        assert ids(f"lisans.{world['sqlp']}.atamasiz") == set()
        d = c.get(f"/api/v1/licenses/entitlements/{ent}").json()
        assert d["allocated"] == 12 and d["allocatable"] and len(d["allocations"]) == 2
        assert [h["action"] for h in d["history"]] == ["create", "allocate", "allocate"]
        low = c.patch(f"/api/v1/licenses/entitlements/{ent}", json={"purchased_rights": 10, "change_note": "Hak azaldı deneme"},
                      headers=CSRF)
        assert low.status_code == 422 and "12 atanmış" in json.dumps(low.json(), ensure_ascii=False)
        mine = c.get(f"/api/v1/ci/{s1}").json()["licenses"]
        assert [x["quantity"] for x in mine] == [8] and mine[0]["active"]
        g1_alloc = next(x for x in d["allocations"] if x["ci"] == world["g1"])
        rm = c.post(f"/api/v1/licenses/allocations/{g1_alloc['sys_id']}/remove", json={"reason": "Yazılım kurulmadı"},
                    headers=CSRF)
        assert rm.status_code == 200, rm.text
        again = c.post(f"/api/v1/licenses/allocations/{g1_alloc['sys_id']}/remove", json={"reason": "Yazılım kurulmadı"},
                       headers=CSRF)
        assert again.status_code == 409
        a2 = _product(c.get("/api/v1/licenses").json(), world["sqlp"])["allocation"]
        assert (a2["allocated"], a2["not_using"]) == (8, 0)
        # Host ölçütü: misafir sunucuya değil, sanallaştırma sunucusuna; adet host çekirdeği
        dc = _ent(c, world["dc"], "host_core", 64)["sys_id"]
        assert alloc(c, dc, world["g1"]).json()["error"]["code"] == "cihaz_turu"
        assert "32/64" in alloc(c, dc, world["esx"]).json()["message"]
    with make_client(("evren_reader",), "lt-atama-okur") as r:
        assert r.get(f"/api/v1/ci/{s1}").json()["licenses"] is None
        assert alloc(r, ent, world["p1"]).status_code == 403
    with psycopg.connect(autocommit=True) as o:  # kaldırılmış atama değişmez (tetikleyici)
        with pytest.raises(psycopg.errors.CheckViolation):
            o.execute("UPDATE sam.alm_entitlement_asset SET quantity = 2 WHERE sys_id = %s", (g1_alloc["sys_id"],))


def test_retired_ci_neither_uses_nor_consumes_a_right(world):
    """C1.10 (ADR-0092): emekli CI'daki kurulum kullanım sayılmaz; emekli cihaza yapılmış atama hakkı tüketmez (ayrıntıda
    "emekli" olarak görünür, ürün kapsamına inmez); emekli cihaza yeni hak atanamaz. Emekliliğin iki yolu da: yaşam
    döngüsü End of Life ve kurulum durumu Retired."""
    t = world["tag"]

    def alloc(c, ent, ci, **kw):
        return c.post(f"/api/v1/licenses/entitlements/{ent}/allocations",
                      json={"ci": ci, "idempotency_key": f"al-{uuid.uuid4().hex[:12]}", **kw}, headers=CSRF)

    with make_client(LM, "lt-emekli") as c:
        std_before = _product(c.get("/api/v1/licenses").json(), world["std"])["used"]
        with psycopg.connect(autocommit=True) as o:
            gone = _ci(o, "cmdb_ci_win_server", f"lt-std-emk-{t}", {"os": f"{t} Server Standard", "cpu_core_count": 8})
            o.execute("UPDATE cmdb.cmdb_ci SET life_cycle_stage = 'End of Life' WHERE sys_id = %s", (gone,))
            old = _ci(o, "cmdb_ci_win_server", f"lt-kurulum-emk-{t}", {"cpu_core_count": 4})
            o.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (old,))
            live = _ci(o, "cmdb_ci_win_server", f"lt-canli-{t}", {"cpu_core_count": 4})
        assert _product(c.get("/api/v1/licenses").json(), world["std"])["used"] == std_before  # emekli kurulum sayılmaz
        ent = _ent(c, world["sqlp"], "core", 8)["sys_id"]
        assert alloc(c, ent, live).status_code == 201                                     # 4/8
        refused = alloc(c, ent, old)
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "ci_emekli"
        with psycopg.connect(autocommit=True) as o:                                        # atamadan sonra emekliye ayrılır
            o.execute("UPDATE cmdb.cmdb_ci SET life_cycle_stage = 'End of Life' WHERE sys_id = %s", (live,))
        d = c.get(f"/api/v1/licenses/entitlements/{ent}").json()
        assert (d["allocated"], d["stale_allocated"]) == (0, 4)
        assert [(a["ci"], a["retired"]) for a in d["allocations"]] == [(live, True)]
        scope = {i["sys_id"] for i in c.get("/api/v1/ci", params={"scope": f"lisans.{world['sqlp']}.atanmis"}).json()["items"]}
        assert live not in scope
        with psycopg.connect(autocommit=True) as o:
            fresh = _ci(o, "cmdb_ci_win_server", f"lt-yeni-{t}", {"cpu_core_count": 8})
        assert alloc(c, ent, fresh).status_code == 201                                    # emeklideki 4 hakkı tutmaz: 8/8
