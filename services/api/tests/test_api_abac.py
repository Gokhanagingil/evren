"""Yetkide nitelik koşulları (ABAC; S1.6, F1-10, ADR-0054) — uçtan uca.

* CI sahibi (tohum izni: yalnız destek grubu üyesi olduğu CI'lar, yalnız yönetişim alanları) kendi grubunun CI'ını
  düzenler; başka grubun CI'ını, izin dışındaki alanı ve CI'ı yetkisinin dışına taşıyan değişikliği yapamaz. Kişi
  kaydı olmayan oturum koşullu izin alamaz (güvenli varsayılan). Retler denetim izinde nedeniyle.
* Koşullu okuma: liste, ayrıntı, Table API (tablo, tekil kayıt, ilişkiler), arama ve MCP aynı koşulu uygular; koşul
  dışındaki komşu CI'ın adı ilişkilerde görünmez.
* Panel: koşul cümlesi, düzenleyici verisi, prova (kişiye göre), gerekçe zorunlu, alan sözlükten ve hassasiyet sınırı,
  koşul kaldırılamaz (API ve veritabanı), kendi rolünün koşulu değişmez (görevler ayrılığı), denetim izi ve hemen etki.
* Python kararı ile SQL süzgeci aynı CI'ları seçer (PostgreSQL'de).

Veriler sentetiktir; Entra grupları ve kurumun rol matrisiyle canlı kabul sayılmaz (U10).
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.abac import UserAttributes, compile_sql, evaluate, normalize, values_from_row
from evren_core.metadata import load_metadata, metadata_field_resolver

from .conftest import CSRF, REPO, make_client
from .scenarios import apply_pending_edits
from .test_api_mcp import call, data

RUNS_ON = "Runs on::Runs"
OWN_GROUP = {"field": "support_group", "op": "in", "value": "$user.groups"}


def owner():
    return psycopg.connect(autocommit=True)


def _key() -> str:
    return f"abac-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def world():
    """İki grup, gruba üye bir kişi, dört CI (A grubunda iki, B grubunda bir, grupsuz bir) ve iki ilişki;
    koşullu okuma rolü (yalnızca kendi grubunun CI'ları) ve koşullu yazma rolü (yalnızca üretim dışı)."""
    tag = f"abac{uuid.uuid4().hex[:6]}"
    ids = {k: uuid.uuid4().hex for k in ("ga", "gb", "user", "a", "app", "b", "c")}
    with owner() as o:
        for g in ("ga", "gb"):
            o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (ids[g], f"{tag} {g.upper()}"))
        o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s)",
                  (ids["user"], f"{tag}.sahip", "ABAC Sahip"))
        o.execute("""INSERT INTO ref.sys_user_grmember ("group", "user") VALUES (%s, %s)""", (ids["ga"], ids["user"]))
        rows = [("a", "cmdb_ci_linux_server", "ga", "Production", 8), ("app", "cmdb_ci_appl", "ga", "Test", None),
                ("b", "cmdb_ci_linux_server", "gb", "Test", 4), ("c", "cmdb_ci_win_server", None, None, 16)]
        for key, cls, grp, used, cpu in rows:
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, operational_status, support_group,
                                                   used_for, class_attributes)
                         VALUES (%s, %s, %s, 1, %s, %s, %s)""",
                      (ids[key], cls, f"{tag}-{key}", ids[grp] if grp else None, used,
                       Jsonb({"cpu_count": cpu} if cpu else {})))
        rel = o.execute("SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s", (RUNS_ON,)).fetchone()[0]
        for child in ("a", "b"):
            o.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) VALUES (%s, %s, %s)", (ids["app"], ids[child], rel))
        ids["read_role"], ids["write_role"] = f"abac_okur_{tag}", f"abac_yazar_{tag}"
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s), (%s, %s)",
                  (ids["read_role"], f"ABAC okur {tag}", ids["write_role"], f"ABAC yazar {tag}"))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, condition, description)
                     VALUES (%s, 'cmdb_ci', 'read', 'internal', %s, 'Kendi grubunun CI''ları'),
                            (%s, 'cmdb_rel_ci', 'read', 'internal', NULL, NULL)""",
                  (ids["read_role"], Jsonb(OWN_GROUP), ids["read_role"]))
        ids["write_perm"] = o.execute(
            """INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
               VALUES (%s, 'cmdb_ci_server', 'write', ARRAY['used_for', 'short_description'], 'internal', %s,
                       'Yalnızca üretim dışı') RETURNING sys_id""",
            (ids["write_role"], Jsonb({"field": "used_for", "op": "ne", "value": "Production"}))).fetchone()[0]
        # Yalnızca herkese açık alanları gören koşullu izin: iç kullanım alanına dayanan koşul yan kanal olur
        ids["public_perm"] = o.execute(
            """INSERT INTO iam.permission (role, resource, operation, max_sensitivity, condition)
               VALUES (%s, 'cmdb_ci_appl', 'read', 'public', %s) RETURNING sys_id""",
            (ids["write_role"], Jsonb({"field": "name", "op": "not_empty"}))).fetchone()[0]
        ids["read_perm"] = o.execute("SELECT sys_id FROM iam.permission WHERE role = %s AND resource = 'cmdb_ci'",
                                     (ids["read_role"],)).fetchone()[0]
    ids["tag"] = tag
    return ids


def _events(action: str, resource: str) -> list[tuple[str, dict]]:
    with owner() as o:
        return o.execute("SELECT decision, detail FROM audit.security_event WHERE action = %s AND resource = %s "
                         "ORDER BY id", (action, resource)).fetchall()


def _edit(client, ci: str, attributes: dict) -> object:
    return client.patch(f"/api/v1/ci/{ci}", json={"attributes": attributes, "idempotency_key": _key()}, headers=CSRF)


def test_ci_owner_edits_only_own_group_governance_fields(world):
    with make_client(("evren_ci_owner",), f"{world['tag']}.sahip") as c:
        own = c.get(f"/api/v1/ci/{world['a']}").json()
        assert own["can_edit"] is True
        assert {f["attribute"] for f in own["editable"]} <= {"support_group", "assignment_group", "owned_by", "managed_by",
                                                              "assigned_to", "used_for", "short_description", "comments",
                                                              "life_cycle_stage", "life_cycle_stage_status"}
        assert "used_for" in {f["attribute"] for f in own["editable"]}
        assert c.get(f"/api/v1/ci/{world['b']}").json()["can_edit"] is False
        r = _edit(c, world["a"], {"short_description": "Kendi grubumuzun sunucusu"})
        assert r.status_code == 202, r.text
        assert "1 alan uygulandı" in apply_pending_edits()  # Manual kaynak kaydı olarak uzlaştırmadan geçti
        attrs = {a["attribute"]: a for a in c.get(f"/api/v1/ci/{world['a']}").json()["attributes"]}
        assert attrs["short_description"]["value"] == "Kendi grubumuzun sunucusu"
        # İzinli alanlar dışında alan yazılmaz
        r = _edit(c, world["a"], {"os": "Elle"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "alan_yetkisi_yok"
        # Başka grubun CI'ı: koşul sağlanmıyor
        r = _edit(c, world["b"], {"short_description": "Başka grup"})
        assert r.status_code == 403 and "koşulunu sağlamıyor" in r.json()["error"]["message"]
        # CI'ı kendi yetkisinin dışına taşıyamaz (değişiklikten sonraki hâl de koşulu sağlamalı)
        r = _edit(c, world["a"], {"support_group": world["gb"]})
        assert r.status_code == 403 and "Değişiklikten sonra" in r.json()["error"]["message"]
    reasons = [d.get("reason") for dec, d in _events("write:cmdb_ci_linux_server", f"cmdb_ci:{world['b']}")]
    assert "condition" in reasons
    assert "condition_after" in [d.get("reason") for _, d in _events("write:cmdb_ci_linux_server",
                                                                       f"cmdb_ci:{world['a']}")]
    # Evren'de kişi kaydı olmayan oturum: kişi niteliği bilinmez, koşullu izin verilmez
    with make_client(("evren_ci_owner",), f"{world['tag']}.kayitsiz") as c:
        assert c.get(f"/api/v1/ci/{world['a']}").json()["can_edit"] is False
        assert _edit(c, world["a"], {"short_description": "x"}).status_code == 403


def test_conditional_write_on_subclass_with_constant_condition(world):
    with make_client(("evren_reader", world["write_role"]), "abac-yazar") as c:
        assert c.get(f"/api/v1/ci/{world['b']}").json()["can_edit"] is True  # Test: üretim dışı
        assert c.get(f"/api/v1/ci/{world['a']}").json()["can_edit"] is False  # Production
        assert _edit(c, world["b"], {"used_for": "Production"}).status_code == 403  # üretime taşıyamaz
        assert _edit(c, world["b"], {"short_description": "Test sunucusu"}).status_code == 202
        assert "1 alan uygulandı" in apply_pending_edits()
        assert _edit(c, world["app"], {"short_description": "x"}).status_code == 403  # uygulama sunucu değil


def test_conditional_read_applies_to_list_detail_table_api_search_and_mcp(world):
    tag = world["tag"]
    with make_client((world["read_role"],), f"{tag}.sahip") as c:
        names = sorted(i["name"] for i in c.get("/api/v1/ci", params={"q": tag}).json()["items"])
        assert names == [f"{tag}-a", f"{tag}-app"]
        assert c.get(f"/api/v1/ci/{world['a']}").status_code == 200
        r = c.get(f"/api/v1/ci/{world['b']}")
        assert r.status_code == 403 and "koşulunu sağlamıyor" in r.json()["error"]["message"]
        rels = {r["target"]: r for r in c.get(f"/api/v1/ci/{world['app']}").json()["relations"]}
        assert rels[world["a"]]["target_name"] == f"{tag}-a"
        assert rels[world["b"]]["target_name"] == "(görme yetkiniz olmayan CI)" and rels[world["b"]]["hidden"] is True
        # Table API: tablo, üst sınıf, tekil kayıt ve ilişkiler
        res = c.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{tag}"}).json()["result"]
        assert [x["name"] for x in res] == [f"{tag}-a"]
        res = c.get("/api/now/table/cmdb_ci", params={"sysparm_query": f"nameSTARTSWITH{tag}^ORDERBYname"}).json()
        assert [x["name"] for x in res["result"]] == [f"{tag}-a", f"{tag}-app"]
        assert c.get(f"/api/now/table/cmdb_ci/{world['b']}").status_code == 404
        rel = c.get("/api/now/table/cmdb_rel_ci", params={"sysparm_query": f"parent={world['app']}"}).json()["result"]
        assert [x["child"]["value"] for x in rel] == [world["a"]]
        # Arama (PostgreSQL yedeği)
        found = sorted(i["name"] for i in c.get("/api/v1/search", params={"q": tag}).json()["items"])
        assert found == [f"{tag}-a", f"{tag}-app"]
        # MCP: aynı koşul
        hits = data(call(c, "search_ci", {"query": tag}))
        assert sorted(h["name"] for h in hits["items"]) == [f"{tag}-a", f"{tag}-app"]
        denied = call(c, "get_ci", {"sys_id": world["b"]})
        assert denied["isError"] is True
        assert data(call(c, "get_ci", {"sys_id": world["a"]}))["name"] == f"{tag}-a"
    # Kişi kaydı yoksa hiçbir CI görünmez (403 değil, boş liste: izin var, koşul sağlanmıyor)
    with make_client((world["read_role"],), f"{tag}.kayitsiz") as c:
        assert c.get("/api/v1/ci", params={"q": tag}).json()["items"] == []


def test_python_decision_and_sql_filter_agree(world):
    md = load_metadata(REPO / "metadata")
    user = UserAttributes(world["user"], (world["ga"],), None)
    ids = [world[k] for k in ("a", "app", "b", "c")]
    conditions = [
        OWN_GROUP,
        {"field": "support_group", "op": "not_in", "value": "$user.groups"},
        {"field": "used_for", "op": "ne", "value": "Production"},
        {"field": "used_for", "op": "in", "value": ["Test", "DR"]},
        {"field": "support_group", "op": "empty"},
        {"field": "used_for", "op": "not_empty"},
        {"any": [OWN_GROUP, {"field": "support_group", "op": "empty"}]},
        {"all": [{"field": "used_for", "op": "eq", "value": "Test"}, {"field": "support_group", "op": "not_empty"}]},
    ]
    server_conditions = [{"field": "cpu_count", "op": "eq", "value": 8},
                         {"field": "cpu_count", "op": "in", "value": ["4", "16"]},
                         {"field": "cpu_count", "op": "ne", "value": 4}]
    with owner() as o:
        rows = o.execute("SELECT sys_id, sys_class_name, to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = ANY(%s)",
                         (ids,)).fetchall()
        for base, conds in (("cmdb_ci", conditions), ("cmdb_ci_server", server_conditions)):
            for doc in conds:
                cond = normalize(doc)
                sql, params = compile_sql(cond, metadata_field_resolver(md, base, "ci"), user)
                in_sql = {r[0] for r in o.execute(f"SELECT sys_id FROM cmdb.cmdb_ci ci WHERE sys_id = ANY(%s) AND {sql}",
                                                  (ids, *params)).fetchall()}
                types = {n: str(f.get("type", "string")) for n, f in md.fields_of(base).items()}
                in_py = {sid for sid, cls, row in rows if evaluate(cond, values_from_row(row), types, user)}
                assert in_sql == in_py, doc


def test_panel_shows_edits_previews_and_audits_conditions(world):
    with make_client(("evren_iam_admin",), "abac-yonetici") as admin:
        roles = {r["name"]: r for r in admin.get("/api/v1/iam/roles").json()["roles"]}
        owner_perm = next(p for p in roles["evren_ci_owner"]["permissions"] if p["operation"] == "write")
        assert owner_perm["condition_tr"] == "Destek grubu şunlardan biridir: kişinin gruplarından biri"
        assert owner_perm["condition_editable"] is True and "used_for" in owner_perm["fields"]
        reader_perm = next(p for p in roles["evren_reader"]["permissions"] if p["resource"] == "cmdb_ci")
        assert reader_perm["condition_editable"] is False and reader_perm["condition_tr"] is None
        sid = world["write_perm"]
        ed = admin.get(f"/api/v1/iam/permissions/{sid}/condition").json()
        assert ed["editable"] is True and ed["condition_tr"] == "Kullanım amacı eşit değildir: Üretim"
        names = {f["name"] for f in ed["fields"]}
        assert {"used_for", "support_group", "cpu_count"} <= names and "sys_id" not in names
        assert {o["id"] for o in ed["ops"]} == {"eq", "ne", "in", "not_in", "empty", "not_empty"}
        # Prova: kişiye göre koşulu sağlayan CI sayısı (kaydetmeden)
        pv = admin.post(f"/api/v1/iam/permissions/{world['read_perm']}/condition/preview",
                        json={"condition": OWN_GROUP, "person": world["user"]}, headers=CSRF).json()
        assert pv["matched"] >= 2 and pv["user_known"] is True and pv["person"]["name"] == "ABAC Sahip"
        assert pv["sample"] == []  # Yetki yöneticisi CI okumaz: prova ad göstermez, yalnız sayı (C1.10)
        pv = admin.post(f"/api/v1/iam/permissions/{world['read_perm']}/condition/preview",
                        json={"condition": OWN_GROUP}, headers=CSRF).json()
        assert pv["matched"] == 0 and pv["user_known"] is False

        def put(cond, reason="Talep ABC-1: koşul daraltıldı", perm=sid):
            return admin.put(f"/api/v1/iam/permissions/{perm}/condition",
                             json={"condition": cond, "reason": reason, "idempotency_key": _key()}, headers=CSRF)

        assert put({"field": "used_for", "op": "eq", "value": "Test"}, reason="kısa").json()["error"]["code"] == \
            "gerekce_gerekli"
        assert put({}).json()["error"]["code"] == "kosul_gecersiz"  # koşul kaldırılamaz
        assert put({"field": "uydurma", "op": "empty"}).json()["error"]["code"] == "kosul_alani"
        assert put({"field": "used_for", "op": "eq", "value": "Uydurma"}).json()["error"]["code"] == "kosul_degeri"
        # İznin göremediği hassasiyetteki alana dayanan koşul reddedilir (yan kanal)
        assert put({"field": "used_for", "op": "eq", "value": "Test"}, perm=world["public_perm"]).json()["error"][
            "code"] == "kosul_alani"
        # Makine hesabı rolünün izni panelden değişmez (önizlemede bulundu: sn-sync izninin bağlam koşulu)
        sync_perm = next(p for p in roles["evren_sn_sync"]["permissions"] if p["conditional"])
        assert sync_perm["condition_editable"] is False and "Makine hesabı" in sync_perm["condition_blocked"]
        assert sync_perm["condition_tr"] == "Koşul bu dilde tanımlı değil; izin verilmez."
        r = put(OWN_GROUP, perm=sync_perm["sys_id"])
        assert r.status_code == 422 and r.json()["error"]["code"] == "kosul_degismez"
        unconditional = next(p for p in roles["evren_reader"]["permissions"] if p["resource"] == "cmdb_ci")
        assert put(OWN_GROUP, perm=unconditional["sys_id"]).status_code == 422
        r = put({"any": [{"field": "used_for", "op": "eq", "value": "Test"}, {"field": "used_for", "op": "empty"}]})
        assert r.status_code == 200, r.text
        assert r.json()["condition_tr"] == "Kullanım amacı eşittir: Test veya Kullanım amacı boştur"
        events = admin.get("/api/v1/iam/events").json()["items"]
        assert any(e["action"] == "permission_condition_update" and e["reason"] == "Talep ABC-1: koşul daraltıldı"
                   for e in events)
    (dec, detail), = _events("permission_condition_update", f"permission:{sid}")
    assert dec == "allow" and detail["before"] == {"field": "used_for", "op": "ne", "value": "Production"}
    assert detail["after"]["any"][0] == {"field": "used_for", "op": "eq", "value": "Test"}
    # Yeni koşul hemen geçerli (yeni uygulama örneği; aynı örnekte önbellek boşaltılır)
    with make_client(("evren_reader", world["write_role"]), "abac-yazar") as c:
        assert c.get(f"/api/v1/ci/{world['b']}").json()["can_edit"] is True
        assert c.get(f"/api/v1/ci/{world['c']}").json()["can_edit"] is True  # boş kullanım amacı
    # Görevler ayrılığı: kendi rolünün koşulunu değiştiremez; okuyucu hiç değiştiremez
    with make_client(("evren_iam_admin", world["write_role"]), "abac-yonetici-2") as admin2:
        r = admin2.put(f"/api/v1/iam/permissions/{sid}/condition",
                       json={"condition": OWN_GROUP, "reason": "Kendi rolümü genişletiyorum", "idempotency_key": _key()},
                       headers=CSRF)
        assert r.status_code == 403 and r.json()["error"]["code"] == "gorevler_ayriligi"
        assert admin2.get(f"/api/v1/iam/permissions/{sid}/condition").json()["editable"] is False
    with make_client(("evren_reader",), "abac-okuyucu") as ro:
        assert ro.put(f"/api/v1/iam/permissions/{sid}/condition",
                      json={"condition": OWN_GROUP, "reason": "Yetkisiz deneme 123", "idempotency_key": _key()},
                      headers=CSRF).status_code == 403
    # Veritabanı da koşulun kaldırılmasını ve API rolünün makine rolü iznine dokunmasını reddeder
    with owner() as o, pytest.raises(psycopg.errors.CheckViolation):
        o.execute("UPDATE iam.permission SET condition = NULL WHERE sys_id = %s", (sid,))
    with owner() as o, pytest.raises(psycopg.errors.InsufficientPrivilege):
        o.execute("SET ROLE evren_app_api")
        o.execute("UPDATE iam.permission SET condition = %s WHERE role = 'evren_sn_sync' AND condition IS NOT NULL",
                  (Jsonb(OWN_GROUP),))


def _searching(roles: tuple[str, ...], user: str, hits: list[dict]):
    """Taklit arama istemcisiyle API (T1.5): sorgu gövdesi ``fake.calls``'da."""
    from fastapi.testclient import TestClient

    from evren_api import create_app
    from evren_api.config import Settings

    from .test_search_api import FakeSearch

    fake = FakeSearch(hits)
    env = {"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": ",".join(roles), "EVREN_DEV_USER": user,
           "EVREN_DB_POOL_SIZE": "2"}
    return TestClient(create_app(Settings.from_env(env), search_client=fake)), fake


def test_search_condition_reaches_the_index_or_falls_back(world):
    """T1.5 (ADR-0102): koşul dizindeki bir alana bakıyorsa (destek grubu) dizin süzgecine iner, fazlası istenmez;
    dizinde olmayan bir alana bakıyorsa (ad) fazlası istenir ve kayıt kayıt süzülür. İki yolda da dizinin döndürdüğü
    görülemeyen isabet (dizin geride kalmış olabilir) yanıta girmez."""
    hits = [{"sys_id": world[k], "name": f"{world['tag']}-{k}", "sys_class_name": "cmdb_ci_linux_server", "sources": []}
            for k in ("b", "a")]
    c, fake = _searching((world["read_role"],), f"{world['tag']}.sahip", hits)
    with c:
        items = c.get("/api/v1/search", params={"q": world["tag"]}).json()["items"]
    assert [i["sys_id"] for i in items] == [world["a"]]
    body = fake.calls[0][1]
    assert body["size"] == 20
    pushed = body["query"]["bool"]["filter"][1]
    assert {"terms": {"support_group": [world["ga"]]}} in pushed["bool"]["should"][0]["bool"]["should"]
    named = f"abac_ad_{world['tag']}"
    with owner() as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s) ON CONFLICT DO NOTHING", (named, "ABAC ad"))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, condition)
                     VALUES (%s, 'cmdb_ci', 'read', 'internal', %s)""",
                  (named, Jsonb({"field": "name", "op": "not_empty"})))
    c, fake = _searching((named,), f"{world['tag']}.sahip", hits)
    with c:
        items = c.get("/api/v1/search", params={"q": world["tag"]}).json()["items"]
    body = fake.calls[0][1]
    assert body["size"] == 50 and len(body["query"]["bool"]["filter"]) == 1  # ad dizinde süzgeç değil: fazlası
    assert {i["sys_id"] for i in items} == {world["a"], world["b"]}
    c, fake = _searching(("evren_reader",), f"{world['tag']}.sahip", hits)
    with c:
        c.get("/api/v1/search", params={"q": world["tag"]})
    assert fake.calls[0][1]["size"] == 20 and len(fake.calls[0][1]["query"]["bool"]["filter"]) == 1  # koşulsuz
