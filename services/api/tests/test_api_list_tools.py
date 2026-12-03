"""Liste araçları (C1.3, F1-34, ADR-0084): sütun kataloğu, ek sütunlar, sunucuda sıralama, ağ bloğu süzgeci, CSV ile
dışa aktarma ve kayıtlı görünümler (kişisel, paylaşılan; yetki ve denetim izi)."""
from __future__ import annotations

import csv
import io
import uuid

import psycopg

from .conftest import CSRF, make_client

CLS = "cmdb_ci_linux_server"


def test_columns_catalog_lists_visible_fields_with_turkish_choice_labels(client):
    r = client.get("/api/v1/ci/columns", params={"class": CLS})
    assert r.status_code == 200
    doc = r.json()
    fields = {f["name"]: f for f in doc["fields"]}
    assert doc["default"][:2] == ["name", "sys_class_name"] and doc["max_fields"] == 20
    assert "sys_id" not in fields and "class_attributes" not in fields
    used = {c["value"]: c["label"] for c in fields["used_for"]["choices"]}
    assert used["Production"] == "Üretim"
    assert fields["support_group"]["type"] == "reference" and fields["support_group"]["reference"] == "sys_user_group"
    assert client.get("/api/v1/ci/columns", params={"class": "yok_boyle"}).status_code == 400


def test_extra_fields_sort_and_cursor(client):
    r = client.get("/api/v1/ci", params={"class": CLS, "fields": "used_for,support_group,yok_alan,sys_id",
                                         "sort": "-ip_address", "limit": 5, "query": "ip_addressISNOTEMPTY"})
    assert r.status_code == 200
    doc = r.json()
    assert doc["fields"] == ["used_for", "support_group"] and set(doc["skipped_fields"]) == {"yok_alan", "sys_id"}
    ips = [i["ip_address"] for i in doc["items"]]
    import ipaddress
    keys = [ipaddress.ip_address(x) for x in ips]
    assert keys == sorted(keys, reverse=True)                   # adres sırası, metin sırası değil
    first = doc["items"][0]["values"]
    assert set(first) == {"used_for", "support_group"} and "display_value" in first["used_for"]
    assert doc["next_cursor"] == "o:5"
    nxt = client.get("/api/v1/ci", params={"class": CLS, "sort": "-ip_address", "limit": 5, "query": "ip_addressISNOTEMPTY",
                                           "cursor": "o:5"}).json()
    assert ipaddress.ip_address(nxt["items"][0]["ip_address"]) <= keys[-1]
    assert not {i["sys_id"] for i in nxt["items"]} & {i["sys_id"] for i in doc["items"]}
    assert client.get("/api/v1/ci", params={"sort": "-yok_alan"}).json()["error"]["code"] == "gecersiz_siralama"
    assert client.get("/api/v1/ci", params={"sort": "name", "cursor": "o:5"}).status_code == 400  # ad sırası: imleç
    assert client.get("/api/v1/ci", params={"sort": "-name", "cursor": "o:99999"}).status_code == 400


def test_subnet_filter_matches_the_owner_example(client):
    """Proje sahibinin örneği: kullanım amacı üretim olmayan, 10.20 bloğunda olmayan Linux sunucular."""
    q = "used_for!=Production^ip_addressNOTINSUBNET10.20^ip_addressISNOTEMPTY"
    items = client.get("/api/v1/ci", params={"class": CLS, "query": q, "limit": 1000}).json()["items"]
    assert items
    import ipaddress
    block = ipaddress.ip_network("10.20.0.0/16")
    for i in items:
        assert i["used_for"] != "Production"
        assert ipaddress.ip_address(i["ip_address"]) not in block
    inside = client.get("/api/v1/ci", params={"class": CLS, "query": "ip_addressINSUBNET10.20", "limit": 1000}).json()
    assert inside["items"] and all(ipaddress.ip_address(i["ip_address"]) in block for i in inside["items"])
    bad = client.get("/api/v1/ci", params={"query": "ip_addressINSUBNETağ"})
    assert bad.status_code == 400 and "ağ bloğu" in bad.json()["error"]["message"]
    # ServiceNow uyumlu Table API aynı işleci tanır (Evren eki)
    t = client.get(f"/api/now/table/{CLS}", params={"sysparm_query": "ip_addressINSUBNET10.20", "sysparm_fields": "ip_address",
                                                    "sysparm_limit": 1000})
    assert t.status_code == 200 and len(t.json()["result"]) == len(inside["items"])


def test_export_csv_is_safe_follows_the_view_and_is_audited():
    with make_client(("evren_reader",), "disa-aktaran") as c:
        r = c.get("/api/v1/ci/export", params={"class": CLS, "fields": "ip_address,used_for", "sort": "-ip_address",
                                               "query": "ip_addressINSUBNET10.20"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert r.headers["cache-control"] == "no-store" and r.headers["x-evren-truncated"] == "0"
        rows = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))
        assert rows[0] == ["sys_id", "Ad", "IP adresi", "Kullanım amacı"]
        assert len(rows) > 1 and all(row[3] in ("", "Üretim", "Test", "Geliştirme", "Ön üretim", "Kalite güvence",
                                                "Felaket kurtarma", "Demo", "Eğitim") for row in rows[1:])
    with psycopg.connect(autocommit=True) as conn:
        ev = conn.execute("SELECT detail FROM audit.security_event WHERE principal = 'dev:disa-aktaran' AND action = "
                          "'ci_export' ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert ev["rows"] == len(rows) - 1 and ev["query"] == "ip_addressINSUBNET10.20" and ev["class"] == CLS


def test_export_neutralizes_formula_cells():
    name = f"=HYPERLINK(\"x\")-{uuid.uuid4().hex[:6]}"
    sid = uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, ip_address, sys_created_by, sys_updated_by) "
                     "VALUES (%s, %s, %s, '10.250.1.1', 't', 't')", (sid, CLS, name))
    with make_client(("evren_reader",)) as c:
        r = c.get("/api/v1/ci/export", params={"class": CLS, "query": "ip_addressINSUBNET10.250.1.1"})
    line = next(row for row in csv.reader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";") if row[0] == sid)
    assert line[1] == "'" + name


def test_views_personal_and_shared_with_permissions():
    body = {"name": f"Görünüm {uuid.uuid4().hex[:6]}", "definition": {
        "columns": ["name", "ip_address", "used_for"], "class_name": CLS, "sort": "-ip_address",
        "query": "used_for!=Production^ip_addressNOTINSUBNET10.20"}}
    with psycopg.connect(autocommit=True) as conn:
        start = conn.execute("SELECT coalesce(max(id), 0) FROM audit.security_event").fetchone()[0]
    with make_client(("evren_reader",), "gorunum-a") as a, make_client(("evren_reader",), "gorunum-b") as b, \
            make_client(("evren_reader", "evren_config_manager"), "gorunum-yonetici") as m:
        r = a.post("/api/v1/list-views", json=body, headers=CSRF)
        assert r.status_code == 201 and r.json()["mine"] and r.json()["can_edit"] and not r.json()["shared"]
        vid = r.json()["sys_id"]
        assert a.post("/api/v1/list-views", json=body, headers=CSRF).json()["error"]["code"] == "ad_var"
        assert a.post("/api/v1/list-views", json={**body, "shared": True}, headers=CSRF).status_code == 403
        assert vid not in {v["sys_id"] for v in b.get("/api/v1/list-views").json()["items"]}   # kişisel: yalnız sahibi
        assert b.patch(f"/api/v1/list-views/{vid}", json={"name": "x"}, headers=CSRF).status_code == 404
        assert b.delete(f"/api/v1/list-views/{vid}", headers=CSRF).status_code == 404
        bad = {**body, "name": "bozuk", "definition": {**body["definition"], "query": "used_for!=x^ORbozukkosul"}}
        r = a.post("/api/v1/list-views", json=bad, headers=CSRF)
        assert r.status_code == 422 and r.json()["error"]["code"] == "gecersiz_sorgu"
        assert a.post("/api/v1/list-views", json={**body, "name": "sınıfsız",
                                                  "definition": {"class_name": "yok_boyle"}}, headers=CSRF).status_code == 422
        assert a.post("/api/v1/list-views", json={**body, "definition": {"columns": ["ad; DROP"]}}, headers=CSRF).status_code == 422
        s = m.post("/api/v1/list-views", json={**body, "shared": True}, headers=CSRF)
        assert s.status_code == 201 and "herkes görür" in s.json()["message"]
        sid = s.json()["sys_id"]
        seen = {v["sys_id"]: v for v in b.get("/api/v1/list-views").json()["items"]}
        assert seen[sid]["shared"] and not seen[sid]["can_edit"] and seen[sid]["definition"]["sort"] == "-ip_address"
        assert b.delete(f"/api/v1/list-views/{sid}", headers=CSRF).status_code == 403
        assert m.get("/api/v1/list-views").json()["can_share"] is True
        assert m.patch(f"/api/v1/list-views/{sid}", json={"definition": {"columns": ["name"]}}, headers=CSRF).status_code == 200
        assert m.delete(f"/api/v1/list-views/{sid}", headers=CSRF).status_code == 200
        assert a.delete(f"/api/v1/list-views/{vid}", headers=CSRF).status_code == 200
        assert a.post("/api/v1/list-views", json=body).status_code == 403                    # CSRF başlığı
    with psycopg.connect(autocommit=True) as conn:
        acts = [x for (x,) in conn.execute("SELECT action FROM audit.security_event WHERE principal = "
                                           "'dev:gorunum-yonetici' AND action LIKE 'list_view%%' AND id > %s ORDER BY id",
                                           (start,)).fetchall()]
    assert acts == ["list_view_share", "list_view_share", "list_view_unshare"]


def test_customer_filter_lists_visible_customers_and_follows_aliases():
    """T1.2 (ADR-0102): müşteri süzgeci CI'ın şirketini kanonik müşteriye çözer (takma ad dahil); ``saglayici`` şirketi
    boş ya da müşteri olmayan CI'lardır (paylaşılan altyapı). Müşteri listesi emekli CI'ı saymaz."""
    tag = uuid.uuid4().hex[:6]
    cust, alias, vendor = (uuid.uuid4().hex for _ in range(3))
    cis = {k: uuid.uuid4().hex for k in ("a", "b", "vendor", "shared", "retired")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, false)",
                     (cust, f"Anadolu {tag}", vendor, f"Tedarikçi {tag}"))
        conn.execute("INSERT INTO ref.core_company (sys_id, name, canonical) VALUES (%s, %s, %s)",
                     (alias, f"Ana {tag}", cust))
        conn.execute("SET ROLE evren_app_reconciler")
        for key, company, status in (("a", cust, 1), ("b", alias, 1), ("vendor", vendor, 1),
                                     ("shared", None, 1), ("retired", cust, 7)):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, install_status, "
                         "sys_created_by, sys_updated_by) VALUES (%s, %s, %s, %s, %s, 't', 't')",
                         (cis[key], CLS, f"mus-{tag}-{key}", company, status))
    with make_client(("evren_reader",), "musteri-suzgeci") as c:
        doc = c.get("/api/v1/ci/customers").json()
        mine = next(x for x in doc["customers"] if x["sys_id"] == cust)
        assert mine == {"sys_id": cust, "name": f"Anadolu {tag}", "count": 2}  # takma ad dahil, emekli hariç
        assert all(x["sys_id"] not in (alias, vendor) for x in doc["customers"]) and doc["provider"] >= 2
        names = {x["name"] for x in c.get("/api/v1/ci", params={"customer": cust, "q": f"mus-{tag}"}).json()["items"]}
        assert names == {f"mus-{tag}-a", f"mus-{tag}-b", f"mus-{tag}-retired"}
        names = {x["name"] for x in c.get("/api/v1/ci", params={"customer": "saglayici", "q": f"mus-{tag}"}).json()["items"]}
        assert names == {f"mus-{tag}-vendor", f"mus-{tag}-shared"}
        bad = c.get("/api/v1/ci", params={"customer": "Anadolu"})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "gecersiz_musteri"
        r = c.get("/api/v1/ci/export", params={"customer": cust, "q": f"mus-{tag}"})
        assert r.status_code == 200 and len(r.text.strip().splitlines()) == 4
        view = {"name": f"Müşteri {tag}", "definition": {"customer": cust, "columns": ["name", "company"]}}
        assert c.post("/api/v1/list-views", json=view, headers=CSRF).status_code == 201
        assert c.post("/api/v1/list-views", json={**view, "name": "bozuk", "definition": {"customer": "x"}},
                      headers=CSRF).status_code == 422
