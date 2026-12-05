"""Self-service'in Evren'den okuması (A1.8, F2-14, ADR-0064) — uçtan uca.

* Talep eden rolü (kişi adına okuma): yalnız sorumlu olduğu CI'lar (sahip, destek grubu); seçim listeleri (hizmet,
  maliyet merkezi); kişi listesi yok; başkasının CI'ı listede, tekil okumada ve etkide yok.
* Değişiklik öncesi etki: gizli ara katmandan geçse de okunabilen hizmet ve en yüksek iş kritikliği; tek cümle.
* Ad/IP çakışma denetimi: kimlik motorunun normalleştirmesi, durumlar (kullanımda, ayrılmış, kuyrukta, emekli, boş),
  görülemeyen CI'ın sızmaması, geçersiz girdi, dar istek sınırı ve aşımın denetim izine bir kez yazılması.
* Entra taşıyıcı belirteci: /api/v1 okunur, yazılamaz; belirteçli istemciye istek sınırı (429, Retry-After; Table
  API'de ServiceNow biçimi); Evren.Requester → Talep eden.

Veriler sentetiktir; kurumun self-service uygulaması ve Entra "on-behalf-of" akışıyla canlı kabul sayılmaz (U10).
"""
from __future__ import annotations

import json
import random
import uuid

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from evren_api import create_app
from evren_api.config import Settings
from evren_api.entra import Entra

from .conftest import CSRF, make_client
from .test_api_mcp import access_token, consumers_file
from .test_entra import CLIENT, CONFIG, TENANT, FakeJwks

REQUESTER = ("evren_requester",)


def owner():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module")
def world():
    """Talep eden kişi ve grubu; kendi sunucusu (sahip), grubunun sunucusu, başkasının sunucusu, emekli ve kurulum
    bekleyen CI; sunucuda çalışan uygulama ve onu kullanan kritik hizmet; kuyrukta bekleyen kaynak kaydı; maliyet
    merkezi. Kimlik dizini uzlaştırıcının yazacağı biçimde elle kurulur."""
    tag = f"ss{uuid.uuid4().hex[:6]}"
    net = f"10.{random.randint(100, 250)}.{random.randint(0, 250)}"  # noqa: S311 - test verisi
    ids = {k: uuid.uuid4().hex for k in ("user", "other_user", "grp", "own", "grp_ci", "other", "old", "new", "app",
                                         "svc", "cc")}
    with owner() as o:
        o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (ids["grp"], f"{tag} Grup"))
        o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s), (%s, %s, %s)",
                  (ids["user"], f"{tag}.talep", "Talep Eden", ids["other_user"], f"{tag}.diger", "Diğer Kişi"))
        o.execute("""INSERT INTO ref.sys_user_grmember ("group", "user") VALUES (%s, %s)""", (ids["grp"], ids["user"]))
        o.execute("INSERT INTO ref.cmn_cost_center (sys_id, name, active) VALUES (%s, %s, true)",
                  (ids["cc"], f"{tag} Maliyet"))
        cis = [("own", "cmdb_ci_linux_server", f"{tag}-own", {"owned_by": ids["user"]}, 1),
               ("grp_ci", "cmdb_ci_win_server", f"{tag}-grup", {"support_group": ids["grp"]}, 1),
               ("other", "cmdb_ci_linux_server", f"{tag}-diger", {"owned_by": ids["other_user"]}, 1),
               ("old", "cmdb_ci_linux_server", f"{tag}-eski", {"owned_by": ids["other_user"]}, 7),
               ("new", "cmdb_ci_linux_server", f"{tag}-yeni", {"owned_by": ids["other_user"]}, 4),
               ("app", "cmdb_ci_appl", f"{tag}-uygulama", {"owned_by": ids["other_user"]}, 1),
               ("svc", "cmdb_ci_service", f"{tag} Ödeme Hizmeti", {}, 1)]
        for key, cls, name, own, status in cis:
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, install_status, owned_by, support_group,
                                                   used_for, class_attributes)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                      (ids[key], cls, name, status, own.get("owned_by"), own.get("support_group"),
                       "Production" if key == "svc" else None,
                       json.dumps({"busines_criticality": "1 - most critical"} if key == "svc" else {})))
        keys = {"own": [("name", f"{tag}-own"), ("fqdn", f"{tag}-own.corp.local"), ("ip", f"{net}.1")],
                "other": [("name", f"{tag}-diger"), ("ip", f"{net}.2")],
                "old": [("name", f"{tag}-eski")], "new": [("name", f"{tag}-yeni")]}
        for key, pairs in keys.items():
            o.execute("INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family) VALUES (%s, %s, 'computer')",
                      (ids[key], "cmdb_ci_linux_server"))
            for t, v in pairs:
                o.execute("INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id) "
                          "VALUES (%s, 'computer', %s, %s)", (t, v, ids[key]))
        for parent, child, rel in (("app", "own", "Runs on::Runs"), ("svc", "app", "Depends on::Used by")):
            o.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                         SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = %s""", (ids[parent], ids[child], rel))
        src = f"ss-kuyruk-{tag}"
        o.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash)
                     VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', %s, 'x')""",
                  (src, json.dumps({"name": f"{tag.upper()}_KUYRUK", "ip_address": f"{net}.9"})))
        o.execute("INSERT INTO ingest.match_candidate (data_source, source_key, reason) VALUES ('Zabbix', %s, 'insufficient')",
                  (src,))
        ids["zabbix_role"] = o.execute("""SELECT r.label_tr FROM ingest.data_source d JOIN meta.source_role r
                                           ON r.name = d.role WHERE d.name = 'Zabbix'""").fetchone()[0]
    ids["tag"], ids["net"] = tag, net
    return ids


def requester(world):
    return make_client(REQUESTER, f"{world['tag']}.talep")


def check(client, names=(), ips=()):
    return client.get("/api/v1/identity/check", params=[("name", n) for n in names] + [("ip", i) for i in ips])


# ------------------------------------------------------------------------------------------ Talep eden rolü
def test_requester_reads_only_own_cis_and_form_pick_lists(world):
    tag = world["tag"]
    with requester(world) as c:
        servers = c.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{tag}",
                                                                  "sysparm_fields": "name,sys_id"})
        assert servers.status_code == 200, servers.text
        assert {r["name"] for r in servers.json()["result"]} == {f"{tag}-own", f"{tag}-grup"}
        svc = c.get("/api/now/table/cmdb_ci_service", params={"sysparm_query": f"nameSTARTSWITH{tag}",
                                                               "sysparm_fields": "name,busines_criticality"})
        assert svc.json()["result"] == [{"name": f"{tag} Ödeme Hizmeti", "busines_criticality": "1 - most critical"}]
        cc = c.get("/api/now/table/cmn_cost_center", params={"sysparm_query": f"nameSTARTSWITH{tag}^active=true"})
        assert [r["name"] for r in cc.json()["result"]] == [f"{tag} Maliyet"]
        assert c.get("/api/now/table/sys_user").status_code == 403           # kişi listesi verilmez
        assert c.get(f"/api/now/table/cmdb_ci/{world['other']}").status_code == 404
        assert c.get(f"/api/v1/ci/{world['other']}").status_code in (403, 404)
        assert c.get(f"/api/v1/ci/{world['other']}/impact").status_code == 403
        listed = c.get("/api/now/table/cmdb_ci", params={"sysparm_query": f"nameSTARTSWITH{tag}"}).json()["result"]
        assert world["other"] not in json.dumps(listed) and world["app"] not in json.dumps(listed)


def test_requester_reads_history_of_own_ci_only(world):
    """Koşullu okuma zaman çizelgesinde de geçerli (C2): kişi sorumlu olduğu CI'ın geçmişini ve geçmiş bir andaki
    hâlini görür; koşulu sağlamayan CI reddedilir (yalnız koşulsuz okuyan görürdü)."""
    from datetime import UTC, datetime

    now = datetime.now(UTC).isoformat()
    with requester(world) as c:
        own = c.get(f"/api/v1/ci/{world['own']}/timeline")
        assert own.status_code == 200, own.text
        as_of = c.get(f"/api/v1/ci/{world['own']}/as-of", params={"at": now})
        assert as_of.status_code == 200 and as_of.json()["name"] == f"{world['tag']}-own"
        for path in (f"/api/v1/ci/{world['other']}/timeline", f"/api/v1/ci/{world['other']}/as-of?at={now}"):
            r = c.get(path.replace("+", "%2B"))
            assert r.status_code == 403 and "koşulunu" in r.json()["error"]["message"], path


def test_requester_without_person_record_sees_no_cis(world):
    with make_client(REQUESTER, f"{world['tag']}.kayitsiz") as c:
        r = c.get("/api/now/table/cmdb_ci_server", params={"sysparm_query": f"nameSTARTSWITH{world['tag']}"})
        assert r.status_code == 200 and r.json()["result"] == []           # koşul sağlanmaz: güvenli varsayılan


def test_impact_before_change_names_the_most_critical_service_through_a_hidden_layer(world):
    with requester(world) as c:
        doc = c.get(f"/api/v1/ci/{world['own']}/impact").json()
    s = doc["summary"]
    assert s["affected_services"] == 1 and s["affected_production_services"] == 1
    assert s["highest_criticality"]["value"] == "1 - most critical" and s["highest_criticality"]["impact"] == 1
    assert s["highest_criticality"]["service"]["sys_id"] == world["svc"]
    assert doc["upstream"]["hidden"] == 1                                    # uygulama başkasının: adı yok
    assert f"{world['tag']}-uygulama" not in json.dumps(doc)
    assert "en kritik" in s["text"] and "1 CI yetkiniz dışında" in s["text"]
    with make_client(("evren_reader",), "ss-okur") as r:
        full = r.get(f"/api/v1/ci/{world['own']}/impact").json()
    assert full["upstream"]["hidden"] == 0 and full["summary"]["text"].startswith("Bu CI düşerse 1 hizmet")


# ------------------------------------------------------------------------------------------ Ad/IP çakışma denetimi
def test_name_check_states_follow_identity_normalization_without_leaking(world):
    tag, net = world["tag"], world["net"]
    with requester(world) as c:
        r = check(c, names=[f"{tag}-own.Corp.Local", f"CORP\\{tag.upper()}_DIGER", f"{tag}-yeni", f"{tag}-eski",
                            f"{tag}-kuyruk"], ips=[f"{net}.2", f"{net}.77"])
        assert r.status_code == 200, r.text
        body = r.json()
        res = body["results"]
        assert [x["status"] for x in res] == ["in_use", "in_use", "reserved", "retired", "seen", "in_use", "free"]
        assert body["conflict"] is True
        assert res[0]["matches"][0]["sys_id"] == world["own"] and res[0]["matches"][0]["match"] == "fqdn"
        assert res[1]["matches"] == [] and res[1]["hidden"] == 1 and "görme yetkiniz yok" in res[1]["text"]
        assert res[4]["seen_by"] == [world["zabbix_role"]]
        assert "IP adres yönetimi değildir" in res[6]["text"]
        blob = json.dumps(body)  # başkasının CI'larının kimliği, sınıfı ve adı yanıtta yok
        assert world["other"] not in blob and world["new"] not in blob and world["old"] not in blob
        bos = check(c, names=[f"{tag}-bos"]).json()["results"][0]
        assert bos["status"] == "free" and bos["conflict"] is False
    with make_client(("evren_reader",), "ss-okur-2") as reader:
        res = check(reader, names=[f"{tag}-diger"]).json()["results"][0]
    assert res["hidden"] == 0 and res["matches"][0]["sys_id"] == world["other"]


def test_name_check_sees_queue_records_with_turkish_and_accented_names(world):
    """R1.1: kuyruktaki ham ad Türkçe ya da aksanlı harf taşısa da ön süzgeç kaydı kaçırmaz ("ŞUBE-…" ↔ "sube-…").
    Ön süzgeç kimlik motorunun katlamasıyla aynı harf tablosunu kullanır (meta.name_key)."""
    tag = world["tag"]
    with owner() as o:
        for key, name in (("tr", f"ŞUBE-{tag.upper()}"), ("aksan", f"Café-{tag}")):
            src = f"ss-kuyruk-{key}-{tag}"
            o.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash)
                         VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', %s, 'x')""", (src, json.dumps({"name": name})))
            o.execute("INSERT INTO ingest.match_candidate (data_source, source_key, reason) "
                      "VALUES ('Zabbix', %s, 'insufficient')", (src,))
    with requester(world) as c:
        res = check(c, names=[f"sube-{tag}", f"cafe-{tag}", f"Şube-{tag}"]).json()["results"]
    assert [x["status"] for x in res] == ["seen", "seen", "seen"]
    assert all(x["seen_by"] == [world["zabbix_role"]] for x in res)


def test_name_check_finds_ips_on_network_adapters(world):
    """C1.9e: adaptör bağımlı CI'dır, adresi kimlik dizinine girmez; IP adaptörde de aranır ve bağlı olduğu CI olarak
    döner. Emekli adaptörün adresi boştur; başkasının CI'ındaki adaptör yalnız sayıyla."""
    net = world["net"]
    with owner() as o:
        for key, ip, status in (("own", f"{net}.40", 1), ("own", f"{net}.41", 7), ("other", f"{net}.42", 1)):
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, ip_address, install_status,
                                                   class_attributes) VALUES (%s, 'cmdb_ci_network_adapter', 'eth1',
                                                   %s, %s, %s)""",
                      (uuid.uuid4().hex, ip, status, json.dumps({"cmdb_ci": world[key]})))
    with requester(world) as c:
        res = check(c, ips=[f"{net}.40", f"{net}.41", f"{net}.42"]).json()["results"]
    assert [x["status"] for x in res] == ["in_use", "free", "in_use"]
    assert [m["sys_id"] for m in res[0]["matches"]] == [world["own"]] and res[0]["matches"][0]["match"] == "ip"
    assert res[2]["matches"] == [] and res[2]["hidden"] == 1


@pytest.mark.parametrize(("names", "ips"), [((), ()), (("localhost",), ()), ((), ("127.0.0.1",)),
                                            (tuple(f"x{i}" for i in range(6)), ())])
def test_name_check_rejects_bad_input_without_echoing_it(world, names, ips):
    with requester(world) as c:
        r = check(c, names=names, ips=ips)
    assert r.status_code == 400 and "localhost" not in r.text and "127.0.0.1" not in r.text


def test_name_check_needs_some_ci_read_permission(world):
    role = f"ss_yetkisiz_{world['tag']}"
    with owner() as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
    with make_client((role,), "ss-yetkisiz") as c:
        assert check(c, names=[f"{world['tag']}-own"]).status_code == 403


def _settings(**env):
    return Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_reader", "EVREN_DB_POOL_SIZE": "2",
                              **env})


def test_name_check_has_its_own_narrow_limit_and_logs_each_excess_once(world):
    user = f"{world['tag']}.tarayici"
    settings = _settings(EVREN_DEV_USER=user, EVREN_NAME_CHECK_PER_MINUTE="6", EVREN_NAME_CHECK_BURST="2")
    with TestClient(create_app(settings)) as c:
        codes = [check(c, names=[f"{world['tag']}-tara-{i}"]).status_code for i in range(4)]
        assert codes == [200, 200, 429, 429]
        last = check(c, names=["x1"])
        assert last.status_code == 429 and int(last.headers["Retry-After"]) >= 1
        assert last.json()["error"]["code"] == "cok_fazla_istek"
        assert c.get("/api/v1/me").status_code == 200                    # oturumlu okuma bu kovadan etkilenmez
    # Sınır denetlenen değeri sayar: beş IP'lik tek istek kovayı (2) aşar; yeni kimlikle de geçmez
    with TestClient(create_app(_settings(EVREN_DEV_USER=f"{user}.tarama", EVREN_NAME_CHECK_PER_MINUTE="6",
                                         EVREN_NAME_CHECK_BURST="4"))) as scan:
        net = world["net"]
        assert check(scan, ips=[f"{net}.{i}" for i in range(100, 104)]).status_code == 200   # 4 değer = 4 jeton
        assert check(scan, ips=[f"{net}.200"]).status_code == 429
    with owner() as o:
        n = o.execute("SELECT count(*) FROM audit.security_event WHERE principal = %s AND action = 'rate_limited'",
                      (f"dev:{user}",)).fetchone()[0]
    assert n == 1


# ------------------------------------------------------------------------------------------ Entra taşıyıcı belirteci
@pytest.fixture(scope="module")
def entra_limited(tmp_path_factory):
    env = {"EVREN_AUTH_MODE": "entra", "EVREN_COOKIE_SECURE": "1", "EVREN_SESSION_KEY": Fernet.generate_key().decode(),
           "EVREN_ENTRA_TENANT_ID": TENANT, "EVREN_ENTRA_CLIENT_ID": CLIENT, "EVREN_ENTRA_AUTH_CONTEXT": "c1",
           "EVREN_ENTRA_REDIRECT_URI": CONFIG.redirect, "EVREN_ENTRA_CLIENT_SECRET": "x" * 32, "EVREN_DB_POOL_SIZE": "2",
           "EVREN_RATE_LIMIT_PER_MINUTE": "6", "EVREN_RATE_LIMIT_BURST": "4",
           "EVREN_INTEGRATION_CONSUMERS_FILE": consumers_file(tmp_path_factory)}
    settings = Settings.from_env(env)
    with TestClient(create_app(settings, entra=Entra(settings.entra, jwks=FakeJwks())),
                    base_url="https://evren.ornek.test") as c:
        yield c


def test_bearer_token_reads_rest_but_cannot_write(entra_limited):
    c = entra_limited
    assert c.get("/api/v1/me").status_code == 401                            # belirteçsiz, oturumsuz
    auth = {"authorization": f"Bearer {access_token(oid=str(uuid.uuid4()))}"}
    me = c.get("/api/v1/me", headers=auth)
    assert me.status_code == 200 and [r["name"] for r in me.json()["roles"]] == ["evren_reader"]
    w = c.post("/api/v1/proposals", json={"kind": "ci_update"}, headers={**auth, **CSRF})
    assert w.status_code == 403 and w.json()["error"]["code"] == "belirtecle_yazma_yok"
    bad = c.get("/api/v1/me", headers={"authorization": f"Bearer {access_token(aud='api://baska')}"})
    assert bad.status_code == 401
    req = {"authorization": f"Bearer {access_token(oid=str(uuid.uuid4()), roles=['Evren.Requester'])}"}
    assert [r["name"] for r in c.get("/api/v1/me", headers=req).json()["roles"]] == ["evren_requester"]
    assert c.get("/api/now/table/sys_user", headers=req).status_code == 403


def test_bearer_clients_are_rate_limited_in_both_api_shapes(entra_limited):
    c = entra_limited
    auth = {"authorization": f"Bearer {access_token(oid=str(uuid.uuid4()))}"}
    codes = [c.get("/api/v1/me", headers=auth).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 200]
    over = c.get("/api/v1/me", headers=auth)
    assert over.status_code == 429 and int(over.headers["Retry-After"]) >= 1
    sn = c.get("/api/now/table/cmdb_ci", headers=auth)
    assert sn.status_code == 429 and sn.json()["status"] == "failure" and "Retry-After" in sn.headers
    other = {"authorization": f"Bearer {access_token(oid=str(uuid.uuid4()))}"}
    assert c.get("/api/v1/me", headers=other).status_code == 200            # kova kimlik başına
