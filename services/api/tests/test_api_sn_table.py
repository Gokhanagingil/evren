"""ServiceNow uyumlu Table API — okuma (U9.3a, ADR-0044).

Biçim (``result``, metin değerler, UTC zaman, referans bağlantısı, ``X-Total-Count``/``Link``), encoded query
(STARTSWITH, IN, INSTANCEOF, ORDERBY), tablo kalıtımı, alan seçimi, tekil kayıt, ilişki ve referans tabloları;
görünen değer (``true``/``all``) ve tek düzey dot-walk (A1.5, ADR-0061); GRC Platformu'nun CMDB senkronunun birebir
istekleriyle sözleşme testi. Olumsuz senaryolar: bilinmeyen tablo, ``javascript:``, CI'a ve iki düzey dot-walk,
desteklenmeyen parametre, sınır aşımı, yetkisiz okuma (403 + denetim olayı), hassasiyet sınırının üstündeki alan
(yanıtta, sorguda ve dot-walk'ta yok), reddedilen alt sınıf (listede, tekil okumada, ilişkilerde ve görünen değerde
yok), Entra taşıyıcı belirteci. Veriler sentetiktir; ServiceNow istemcisiyle ve GRC Platformu'yla canlı kabul
sayılmaz (U10)."""
from __future__ import annotations

import re
import uuid

import psycopg
import pytest

from .conftest import make_client
from .test_api_mcp import access_token, entra_app  # noqa: F401 - fikstür

TIME = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
RUNS_ON = "Runs on::Runs"


def owner():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module")
def world():
    """Kendine ait küçük dünya: iki Linux, bir Windows sunucu, bir uygulama, bir üretici, bir kişi, iki ilişki."""
    tag = f"snt-{uuid.uuid4().hex[:6]}"
    ids = {k: uuid.uuid4().hex for k in ("lin1", "lin2", "win", "app", "company", "user")}
    with owner() as o:
        o.execute("INSERT INTO ref.core_company (sys_id, name, manufacturer) VALUES (%s, %s, true)",
                  (ids["company"], f"{tag} Üretici"))
        o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, email) VALUES (%s, %s, %s, %s)",
                  (ids["user"], f"{tag}.kisi", "Deneme Kişi", f"{tag}@ornek.test"))
        rows = [("lin1", "cmdb_ci_linux_server", "a"), ("lin2", "cmdb_ci_linux_server", "b"),
                ("win", "cmdb_ci_win_server", "c"), ("app", "cmdb_ci_appl", "d")]
        for key, cls, suffix in rows:
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, operational_status, manufacturer,
                                                   owned_by, ip_address)
                         VALUES (%s, %s, %s, 1, %s, %s, %s)""",
                      (ids[key], cls, f"{tag}-{suffix}", ids["company"], ids["user"], f"10.9.0.{ord(suffix)}"))
        rel = o.execute("SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s", (RUNS_ON,)).fetchone()[0]
        ids["rel_type"] = rel
        ids["rel_lin"] = o.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) VALUES (%s, %s, %s) "
                                   "RETURNING sys_id", (ids["app"], ids["lin1"], rel)).fetchone()[0]
        ids["rel_win"] = o.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) VALUES (%s, %s, %s) "
                                   "RETURNING sys_id", (ids["app"], ids["win"], rel)).fetchone()[0]
    ids["tag"] = tag
    return ids


@pytest.fixture(scope="module")
def reader():
    with make_client(("evren_reader",), "sn-okuyucu") as c:
        yield c


def _role(name: str, perms: list[tuple[str, str, str]]) -> str:
    with owner() as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s) ON CONFLICT DO NOTHING", (name, name))
        o.execute("DELETE FROM iam.permission WHERE role = %s", (name,))
        for resource, sensitivity, effect in perms:
            o.execute("INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect) "
                      "VALUES (%s, %s, 'read', %s, %s)", (name, resource, sensitivity, effect))
    return name


def test_list_uses_servicenow_shape_query_inheritance_and_paging_headers(reader, world):
    tag = world["tag"]
    r = reader.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{tag}^ORDERBYDESCname"})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    # Üst sınıf tablosu alt sınıfları da döner (Linux + Windows); uygulama sunucu değildir
    assert [x["name"] for x in result] == [f"{tag}-c", f"{tag}-b", f"{tag}-a"]
    assert r.headers["X-Total-Count"] == "3"
    first = result[0]
    assert first["sys_class_name"] == "cmdb_ci_win_server" and first["operational_status"] == "1"
    assert TIME.match(first["sys_updated_on"]) and first["serial_number"] == ""
    assert first["manufacturer"] == {"link": f"http://testserver/api/now/table/core_company/{world['company']}",
                                     "value": world["company"]}
    # Alan seçimi, sayfa ve Link başlığı
    r = reader.get("/api/now/table/cmdb_ci_server", params={
        "sysparm_query": f"nameSTARTSWITH{tag}^ORDERBYname", "sysparm_fields": "name,sys_id,yok_boyle_alan,name",
        "sysparm_limit": "1", "sysparm_offset": "1"})
    assert r.json()["result"] == [{"name": f"{tag}-b", "sys_id": world["lin2"]}]
    links = r.headers["Link"]
    for rel, off in (("first", 0), ("prev", 0), ("next", 2), ("last", 2)):
        assert re.search(rf'sysparm_limit=1&sysparm_offset={off}>;rel="{rel}"', links), links
    # Referans bağlantısız ve IN koşulu
    r = reader.get("/api/now/table/cmdb_ci", params={
        "sysparm_query": f"nameIN{tag}-a,{tag}-d", "sysparm_fields": "name,owned_by",
        "sysparm_exclude_reference_link": "true"})
    assert sorted(x["name"] for x in r.json()["result"]) == [f"{tag}-a", f"{tag}-d"]
    assert all(x["owned_by"] == world["user"] for x in r.json()["result"])


def test_instanceof_single_record_and_relations(reader, world):
    tag = world["tag"]
    r = reader.get("/api/now/table/cmdb_ci", params={
        "sysparm_query": f"sys_class_nameINSTANCEOFcmdb_ci_linux_server^nameSTARTSWITH{tag}"})
    assert {x["sys_id"] for x in r.json()["result"]} == {world["lin1"], world["lin2"]}
    one = reader.get(f"/api/now/table/cmdb_ci_linux_server/{world['lin1']}")
    assert one.status_code == 200 and one.json()["result"]["name"] == f"{tag}-a"
    # Kayıt bu tablonun soyağacında değilse yok sayılır
    assert reader.get(f"/api/now/table/cmdb_ci_server/{world['app']}").status_code == 404
    missing = reader.get("/api/now/table/cmdb_ci/" + "0" * 32)
    assert missing.status_code == 404
    assert missing.json() == {"error": {"message": "No Record found",
                                        "detail": "Kayıt yok veya erişim kuralı okumayı kısıtlıyor."},
                              "status": "failure"}
    # v2 yolu aynı; sonuçsuz sorgu 404 değil, boş dizi (ServiceNow v2)
    v2 = reader.get(f"/api/now/v2/table/cmdb_ci_linux_server/{world['lin1']}")
    assert v2.status_code == 200 and v2.json()["result"]["sys_id"] == world["lin1"]
    empty = reader.get("/api/now/v2/table/cmdb_ci", params={"sysparm_query": f"name={tag}-yok"})
    assert empty.status_code == 200 and empty.json() == {"result": []} and empty.headers["X-Total-Count"] == "0"
    assert reader.get("/api/now/table/cmdb_ci/kisa").status_code == 404
    rels = reader.get("/api/now/table/cmdb_rel_ci", params={"sysparm_query": f"parent={world['app']}"}).json()["result"]
    assert {x["child"]["value"] for x in rels} == {world["lin1"], world["win"]}
    assert rels[0]["type"]["link"].endswith(f"/api/now/table/cmdb_rel_type/{world['rel_type']}")
    rtype = reader.get(f"/api/now/table/cmdb_rel_type/{world['rel_type']}").json()["result"]
    assert rtype["name"] == RUNS_ON and rtype["parent_descriptor"] == "Runs on"
    company = reader.get(f"/api/now/table/core_company/{world['company']}").json()["result"]
    assert company["name"] == f"{tag} Üretici" and company["manufacturer"] == "true"
    # Kişinin e-postası okuyucuya (iç düzey) gitmez ve süzgeçte kullanılamaz
    user = reader.get(f"/api/now/table/sys_user/{world['user']}").json()["result"]
    assert user["user_name"] == f"{tag}.kisi" and "email" not in user
    assert reader.get("/api/now/table/sys_user", params={"sysparm_query": "emailLIKEornek"}).status_code == 400


@pytest.mark.parametrize(("path", "params", "status"), [
    ("/api/now/table/sys_db_object", {}, 400),                                   # CMDB dışı tablo
    ("/api/now/table/cmdb_ci", {"sysparm_query": "name=javascript:gs.getUserID()"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_query": "duplicate_of.name=x"}, 400),   # CI'a dot-walk yok
    ("/api/now/table/cmdb_ci", {"sysparm_query": "owned_by.department.name=x"}, 400),  # tek düzey
    ("/api/now/table/cmdb_ci", {"sysparm_query": "name.length=3"}, 400),           # referans olmayan alan
    ("/api/now/table/cmdb_ci", {"sysparm_query": "location.yok_sutun=x"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_query": "yok_alan=1"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_query": "sys_class_nameINSTANCEOFyok_sinif"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_display_value": "evet"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_limit": "20000"}, 400),
    ("/api/now/table/cmdb_ci", {"sysparm_limit": "0"}, 400),
    ("/api/now/table/cmdb_ci/" + "0" * 32, {"sysparm_display_value": "hepsi"}, 400),
    ("/api/now/yok/boyle", {}, 404),
])
def test_invalid_requests_fail_in_servicenow_format(reader, path, params, status):
    r = reader.get(path, params=params)
    assert r.status_code == status, r.text
    body = r.json()
    assert body["status"] == "failure" and body["error"]["message"] and "detail" in body["error"]


def test_write_methods_are_not_offered(reader, world):
    r = reader.post("/api/now/table/cmdb_ci", json={"name": "yazilmamali"})
    assert r.status_code == 405 and r.json()["status"] == "failure"
    assert reader.delete(f"/api/now/table/cmdb_ci/{world['lin1']}").status_code == 405


def test_reader_without_permission_is_denied_and_audited():
    with make_client(("evren_iam_admin",), "sn-yetkisiz") as c:
        r = c.get("/api/now/table/cmdb_ci")
        assert r.status_code == 403 and r.json()["error"]["message"] == "User Not Authorized"
        assert c.get("/api/now/table/cmdb_rel_ci").status_code == 403
    with owner() as o:
        row = o.execute("SELECT decision, action, detail->>'api' FROM audit.security_event "
                        "WHERE principal = 'dev:sn-yetkisiz' ORDER BY id DESC LIMIT 1").fetchone()
    assert row == ("deny", "read:cmdb_rel_ci", "sn_table")


def test_fields_above_sensitivity_are_absent_and_not_queryable(world):
    role = _role("test_sn_public", [("cmdb_ci", "public", "allow")])
    with make_client((role,), "sn-kamu") as c:
        r = c.get(f"/api/now/table/cmdb_ci/{world['lin1']}")
        assert r.status_code == 200
        assert set(r.json()["result"]) <= {"sys_id", "sys_class_name", "sys_created_on", "sys_updated_on",
                                           "sys_created_by", "sys_updated_by", "sys_mod_count"}
        # Görünmeyen alan süzgeçte de kullanılamaz: değer sezdirilemez
        q = c.get("/api/now/table/cmdb_ci", params={"sysparm_query": f"name={world['tag']}-a"})
        assert q.status_code == 400 and "görme yetkiniz yok" in q.json()["error"]["detail"]
        assert "name" not in c.get("/api/now/table/cmdb_ci", params={"sysparm_fields": "name,sys_id",
                                                                    "sysparm_limit": "1"}).json()["result"][0]


def test_denied_subclass_is_hidden_from_parent_table_and_relations(world):
    role = _role("test_sn_no_linux", [("cmdb_ci", "internal", "allow"), ("cmdb_rel_ci", "internal", "allow"),
                                      ("cmdb_ci_linux_server", "internal", "deny")])
    with make_client((role,), "sn-linuxsuz") as c:
        r = c.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{world['tag']}"})
        assert [x["sys_id"] for x in r.json()["result"]] == [world["win"]]
        assert r.headers["X-Total-Count"] == "1"
        assert c.get(f"/api/now/table/cmdb_ci/{world['lin1']}").status_code == 404
        assert c.get("/api/now/table/cmdb_ci_linux_server").status_code == 403
        rels = c.get("/api/now/table/cmdb_rel_ci", params={"sysparm_query": f"parent={world['app']}"}).json()["result"]
        assert [x["sys_id"] for x in rels] == [world["rel_win"]]
        assert c.get(f"/api/now/table/cmdb_rel_ci/{world['rel_lin']}").status_code == 404


def test_entra_bearer_token_is_accepted_and_missing_auth_fails_in_servicenow_format(entra_app, world):  # noqa: F811
    r = entra_app.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{world['tag']}"})
    assert r.status_code == 401 and r.json()["status"] == "failure"
    r = entra_app.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{world['tag']}"},
                      headers={"authorization": f"Bearer {access_token()}"})
    assert r.status_code == 200 and r.headers["X-Total-Count"] == "3"
    assert r.json()["result"][0]["manufacturer"]["link"].startswith("https://evren.ornek.test/api/now/table/")
    bad = entra_app.get("/api/now/table/cmdb_ci", headers={"authorization": f"Bearer {access_token(aud='api://baska')}"})
    assert bad.status_code == 401 and bad.json()["error"]["message"]


def test_display_values_true_and_all_follow_servicenow_shape(reader, world):
    tag = world["tag"]
    params = {"sysparm_query": f"nameSTARTSWITH{tag}^ORDERBYname", "sysparm_display_value": "all",
              "sysparm_fields": "name,manufacturer,owned_by,operational_status,sys_class_name,sys_updated_on"}
    r = reader.get("/api/now/table/cmdb_ci_server", params={**params, "sysparm_exclude_reference_link": "true"})
    assert r.status_code == 200, r.text
    first = r.json()["result"][0]
    assert first["name"] == {"display_value": f"{tag}-a", "value": f"{tag}-a"}
    assert first["manufacturer"] == {"display_value": f"{tag} Üretici", "value": world["company"]}
    assert first["owned_by"] == {"display_value": "Deneme Kişi", "value": world["user"]}
    assert first["operational_status"] == {"display_value": "Operational", "value": "1"}
    assert first["sys_class_name"] == {"display_value": "Linux Server", "value": "cmdb_ci_linux_server"}
    assert TIME.match(first["sys_updated_on"]["value"]) and first["sys_updated_on"]["display_value"]
    # Bağlantı istenirse referansta ``link`` da vardır
    linked = reader.get("/api/now/table/cmdb_ci_server", params=params).json()["result"][0]
    assert linked["manufacturer"]["link"].endswith(f"/api/now/table/core_company/{world['company']}")
    # ``true``: yalnız görünen değer; referans {"link", "display_value"}
    only = reader.get(f"/api/now/table/cmdb_ci/{world['lin1']}",
                      params={"sysparm_display_value": "true", "sysparm_fields": "operational_status,owned_by"})
    assert only.json()["result"] == {"operational_status": "Operational", "owned_by": {
        "display_value": "Deneme Kişi", "link": only.json()["result"]["owned_by"]["link"]}}
    plain = reader.get(f"/api/now/table/cmdb_ci/{world['lin1']}",
                       params={"sysparm_display_value": "TRUE", "sysparm_exclude_reference_link": "true",
                               "sysparm_fields": "owned_by"})
    assert plain.json()["result"] == {"owned_by": "Deneme Kişi"}


def test_single_level_dot_walk_in_query_and_fields(reader, world):
    tag = world["tag"]
    r = reader.get("/api/now/table/cmdb_ci_server",
                   params={"sysparm_query": f"manufacturer.name={tag} Üretici^owned_by.user_name={tag}.kisi"
                                            "^ORDERBYowned_by.user_name^ORDERBYname",
                           "sysparm_fields": "name,owned_by.user_name,manufacturer.name"})
    assert r.status_code == 200, r.text
    assert [x["name"] for x in r.json()["result"]] == [f"{tag}-a", f"{tag}-b", f"{tag}-c"]
    assert r.json()["result"][0]["owned_by.user_name"] == f"{tag}.kisi"
    assert r.json()["result"][0]["manufacturer.name"] == f"{tag} Üretici"
    rels = reader.get("/api/now/table/cmdb_rel_ci", params={
        "sysparm_query": f"type.nameINDepends on::Used by,{RUNS_ON}^parent={world['app']}",
        "sysparm_display_value": "all", "sysparm_exclude_reference_link": "true",
        "sysparm_fields": "sys_id,parent,child,type,type.parent_descriptor"}).json()["result"]
    assert len(rels) == 2
    assert {x["type"]["display_value"] for x in rels} == {RUNS_ON}
    assert {x["parent"]["display_value"] for x in rels} == {f"{tag}-d"}
    assert {x["type.parent_descriptor"]["value"] for x in rels} == {"Runs on"}
    none = reader.get("/api/now/table/cmdb_rel_ci",
                      params={"sysparm_query": f"type.name=Hosted on::Hosts^parent={world['app']}"})
    assert none.status_code == 200 and none.json()["result"] == []
    # Çözülemeyen dot-walk alanı sysparm_fields'ta ServiceNow gibi atlanır
    skipped = reader.get(f"/api/now/table/cmdb_ci/{world['lin1']}", params={"sysparm_fields": "name,duplicate_of.name"})
    assert skipped.json()["result"] == {"name": f"{tag}-a"}


def test_dot_walk_and_display_do_not_leak_hidden_data(reader, world):
    tag = world["tag"]
    # Kişi e-postası gizli düzeyde: dot-walk ile de süzgeçte kullanılamaz, alan listesinde atlanır
    q = reader.get("/api/now/table/cmdb_ci", params={"sysparm_query": f"owned_by.email={tag}@ornek.test"})
    assert q.status_code == 400 and "görme yetkiniz yok" in q.json()["error"]["detail"]
    f = reader.get(f"/api/now/table/cmdb_ci/{world['lin1']}", params={"sysparm_fields": "name,owned_by.email"})
    assert f.json()["result"] == {"name": f"{tag}-a"}
    # Okunamayan CI'ın adı görünen değerde de görünmez (Linux reddedilmiş rolde Windows'un mükerrer bağı Linux'a)
    dup = uuid.uuid4().hex
    with owner() as o:
        o.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, duplicate_of) VALUES (%s, %s, %s, %s)",
                  (dup, "cmdb_ci_win_server", f"mukerrer-{tag}", world["lin1"]))
    role = _role("test_sn_no_linux_dv", [("cmdb_ci", "internal", "allow"),
                                         ("cmdb_ci_linux_server", "internal", "deny")])
    with make_client((role,), "sn-linuxsuz-dv") as c:
        rec = c.get(f"/api/now/table/cmdb_ci/{dup}", params={"sysparm_display_value": "all",
                                                            "sysparm_fields": "duplicate_of"}).json()["result"]
        assert rec["duplicate_of"]["display_value"] == "" and rec["duplicate_of"]["value"] == world["lin1"]
    seen = reader.get(f"/api/now/table/cmdb_ci/{dup}", params={"sysparm_display_value": "all",
                                                               "sysparm_fields": "duplicate_of"}).json()["result"]
    assert seen["duplicate_of"]["display_value"] == f"{tag}-a"


# --- GRC Platformu sözleşmesi (tedarik/servicenow.py ve tedarik/modules/cmdb.py) --------------------------------
# GRC'nin CMDB senkronu Evren'i ServiceNow gibi okur; yalnızca adres ve kimlik değişir (ADR-0061). Aşağıdaki
# yardımcılar GRC istemcisinin isteğini ve okuma kurallarını birebir kopyalar.

def _grc_table(client, table, fields, query="", watermark=None, page_size=500):
    parts = [query] if query else []
    if watermark:
        parts.append(f"sys_updated_on>={watermark}")
    parts.append("ORDERBYsys_updated_on")
    offset = 0
    while True:
        r = client.get(f"/api/now/table/{table}", params={
            "sysparm_query": "^".join(parts), "sysparm_fields": ",".join(sorted(set(fields))),
            "sysparm_display_value": "all", "sysparm_exclude_reference_link": "true",
            "sysparm_limit": page_size, "sysparm_offset": offset})
        assert r.status_code == 200, r.text
        rows = r.json()["result"]
        yield from rows
        if len(rows) < page_size:
            return
        offset += page_size


def _grc_value(record, field):
    item = record.get(field)
    if isinstance(item, dict):
        item = item.get("value")
    return item if item not in ("", None) else None


def _grc_display(record, field):
    item = record.get(field)
    if isinstance(item, dict):
        item = item.get("display_value") or item.get("value")
    return item if item not in ("", None) else None


GRC_FIELDS = {"name": "name", "sn_class": "sys_class_name", "company": "company", "environment": "used_for",
              "operational_status": "operational_status", "business_criticality": "busines_criticality",
              "owner": "owned_by", "support_group": "support_group", "os": "os", "vendor": "manufacturer",
              "os_eos_date": "u_os_end_of_support", "ip_address": "ip_address", "fqdn": "fqdn", "location": "location"}


def test_grc_platform_cmdb_sync_reads_evren_like_servicenow(reader, world):
    tag = world["tag"]
    with owner() as o:
        # Filigran: bu dünyanın en eski kaydı (GRC son başarılı senkronun en yeni sys_updated_on'unu kullanır)
        watermark = o.execute("SELECT to_char(least(min(c.sys_updated_on), min(r.sys_updated_on)) AT TIME ZONE 'UTC', "
                              "'YYYY-MM-DD HH24:MI:SS') FROM cmdb.cmdb_ci c, cmdb.cmdb_rel_ci r "
                              "WHERE c.name LIKE %s AND r.parent = %s", (f"{tag}-%", world["app"])).fetchone()[0]
        o.execute("UPDATE cmdb.cmdb_ci SET used_for = 'Production', install_status = 1 WHERE name LIKE %s",
                  (f"{tag}-%",))
    wanted = ["sys_id", "sys_updated_on", *GRC_FIELDS.values()]
    query = f"install_status!=7^nameSTARTSWITH{tag}"  # GRC: install_status!=7 (kurum süzgeci bu testte ada daraltıldı)
    records = list(_grc_table(reader, "cmdb_ci_server", wanted, query, watermark, page_size=2))  # sayfalama
    assert len(records) == 3
    first = next(r for r in records if _grc_value(r, "sys_id") == world["lin1"])
    assert _grc_value(first, "operational_status") == "1"              # GRC eşlemesi: "1" → operational
    assert _grc_value(first, "used_for") == "Production"               # → production
    assert _grc_display(first, "owned_by") == "Deneme Kişi"            # sahip adı görünen değerden
    assert _grc_display(first, "manufacturer") == f"{tag} Üretici"
    assert _grc_value(first, "u_os_end_of_support") is None            # kurumun u_ alanı Evren'de yok: atlanır
    assert all(_grc_value(r, "sys_updated_on") >= watermark for r in records)
    rels = list(_grc_table(reader, "cmdb_rel_ci", ["sys_id", "parent", "child", "type", "sys_updated_on"],
                           "type.nameINDepends on::Used by,Runs on::Runs,Hosted on::Hosts", watermark))
    mine = [r for r in rels if _grc_value(r, "parent") == world["app"]]
    assert {(_grc_value(r, "child"), _grc_display(r, "type")) for r in mine} == {
        (world["lin1"], RUNS_ON), (world["win"], RUNS_ON)}


# GRC'nin Evren için eşlemesi (C1.7, ADR-0088): iş uygulamasının kritikliği doğru yazımlı ServiceNow sütunundan
# (business_criticality), yaşam sonu tarihleri Evren'in hesaplanan sütunlarından (kurumun u_ alanları yerine).
GRC_EVREN_FIELDS = {**GRC_FIELDS, "os_eos_date": "evren_os_end_of_support", "eos_date": "evren_end_of_support"}


def test_grc_mapping_for_evren_reads_criticality_and_end_of_support(reader, world):
    tag = world["tag"]
    with owner() as o:
        o.execute("""UPDATE cmdb.cmdb_ci SET class_attributes = class_attributes || '{"os": "Red Hat Enterprise Linux",
                     "os_version": "8.6"}'::jsonb WHERE sys_id = %s""", (world["lin1"],))
        ba = o.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, install_status, class_attributes)
                          VALUES ('cmdb_ci_business_app', %s, 'Production', 1,
                                  '{"business_criticality": "1 - most critical"}') RETURNING sys_id""",
                       (f"{tag}-is-uygulamasi",)).fetchone()[0]
    wanted = ["sys_id", "sys_updated_on", *GRC_EVREN_FIELDS.values()]
    rows = {_grc_value(r, "sys_id"): r for r in _grc_table(reader, "cmdb_ci_server", wanted,
                                                           f"install_status!=7^nameSTARTSWITH{tag}")}
    lin1 = rows[world["lin1"]]
    assert _grc_value(lin1, "evren_os_end_of_support") == "2029-05-31"     # RHEL 8: katalogdaki bitiş
    assert _grc_display(lin1, "evren_os_end_of_support") == "2029-05-31"
    assert _grc_value(lin1, "evren_end_of_support") is None                # donanım modeli katalogda yok
    assert _grc_value(rows[world["lin2"]], "evren_os_end_of_support") is None  # işletim sistemi girilmemiş
    apps = list(_grc_table(reader, "cmdb_ci_business_app",
                           ["sys_id", "name", "business_criticality", "busines_criticality", "owned_by"],
                           f"nameSTARTSWITH{tag}"))
    assert [(_grc_value(a, "sys_id"), _grc_value(a, "business_criticality")) for a in apps] == [(ba, "1 - most critical")]
    assert "busines_criticality" not in apps[0]       # hizmetteki yazım iş uygulamasında yok: ServiceNow gibi atlanır
    # yalnız hesaplanan sütun istenince sys_id gönderilmez; tek kayıtta da çalışır; sorguda kullanılamaz
    only = reader.get(f"/api/now/table/cmdb_ci_server/{world['lin1']}",
                      params={"sysparm_fields": "evren_os_end_of_support"}).json()["result"]
    assert only == {"evren_os_end_of_support": "2029-05-31"}
    bad = reader.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": "evren_os_end_of_support<2030-01-01"})
    assert bad.status_code == 400
    # CI dışı tabloda sütun yok sayılır (ServiceNow gibi bilinmeyen alan)
    rel = reader.get("/api/now/table/cmdb_rel_ci", params={"sysparm_fields": "sys_id,evren_end_of_support",
                                                           "sysparm_limit": 1}).json()["result"]
    assert all("evren_end_of_support" not in r for r in rel)
