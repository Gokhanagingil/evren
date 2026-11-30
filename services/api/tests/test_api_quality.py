"""Kalite ve uyum kuralları API'si (U8.6, ADR-0037): önizleme (kaç bulgu, kime, neden), kural yaşam döngüsü ve
gerekçe, düzenleme sınırı, şimdi çalıştır; görev çalışanı turu → bulgular, CI ayrıntısında bulgu, görev kararıyla
istisna, Konfigürasyon yöneticisinin istisnası ve geri alması; sağlık panosu; yetki ayrımı. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from .conftest import CSRF, make_client

ADMIN = ("evren_reader", "evren_config_manager")
ORPHAN_DB = {"related_classes": ["cmdb_ci_appl", "cmdb_ci_computer", "cmdb_ci_business_app", "cmdb_ci_service"],
             "exclude_classes": ["cmdb_ci_db_instance"]}


def key() -> str:
    return f"test-{uuid.uuid4().hex}"


def owner_user(name: str) -> str:
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (%s, %s, %s, 'evren') "
                     "ON CONFLICT DO NOTHING", (uuid.uuid4().hex, name, name.replace("-", " ").title()))
        return conn.execute("SELECT sys_id FROM ref.sys_user WHERE user_name = %s", (name,)).fetchone()[0]


def db_ci(name: str, owned_by: str | None = None) -> str:
    with psycopg.connect(autocommit=True) as conn:
        return conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by) VALUES ('cmdb_ci_db_instance', %s, %s) "
                            "RETURNING sys_id", (name, owned_by)).fetchone()[0]


def body(tag: str, **extra):
    return {"name": f"İlişkisiz veritabanı {tag}", "description": "Kimin kullandığı bilinmiyor.",
            "check_kind": "no_relation", "params": ORPHAN_DB, "scope_class": "cmdb_ci_db_instance",
            "scope_query": f"nameSTARTSWITH{tag}", "dimension": "completeness", "severity": "medium",
            "task_title": "Veritabanının ilişkilerini tamamlayın", "task_instructions": "Kullanan uygulamayı ekleyin.",
            "due_days": 14, "channel": "evren", "exception_days": 30, "idempotency_key": key(), **extra}


def worker_cycle() -> None:
    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance import GovernanceConfig, GovernanceWorker

    w = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test",
                                          worker_id=f"api-kural-{uuid.uuid4().hex[:6]}", sync_minutes=1),
                         transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        w.cycle(conn)


@pytest.fixture(scope="module")
def admin():
    with make_client(ADMIN, "konf-yonetici-q") as c:
        yield c


def test_preview_counts_findings_and_rejects_bad_rule(admin):
    tag = f"qp{uuid.uuid4().hex[:6]}"
    sahip = owner_user(f"q-sahip-{tag}")
    db_ci(f"{tag}-a", sahip)
    db_ci(f"{tag}-b")
    used = db_ci(f"{tag}-c", sahip)
    with psycopg.connect(autocommit=True) as conn:
        app = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_appl', %s) RETURNING sys_id",
                           (f"{tag}-uyg",)).fetchone()[0]
        conn.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                        SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = 'Depends on::Used by'""", (app, used))
    r = admin.post("/api/v1/quality/rules/preview", json={"check_kind": "no_relation", "params": ORPHAN_DB,
                                                          "scope_class": "cmdb_ci_db_instance",
                                                          "scope_query": f"nameSTARTSWITH{tag}"}, headers=CSRF)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["valid"] and p["in_scope"] == 3 and p["matched"] == 2 and p["by_basis"]["owned_by"] == 1
    assert p["by_basis"]["unassigned"] == 1 and p["people"] == 1 and p["inconclusive"] is None
    assert all("ilişkisi yok" in s["why"] for s in p["sample"])
    mf = admin.post("/api/v1/quality/rules/preview", json={"check_kind": "missing_fields", "params": {"fields": ["owned_by"]},
                                                           "scope_class": "cmdb_ci_db_instance",
                                                           "scope_query": f"nameSTARTSWITH{tag}"}, headers=CSRF).json()
    assert mf["matched"] == 1 and mf["sample"][0]["why"] == "Boş alan: Sahibi"
    bad = admin.post("/api/v1/quality/rules/preview", json={"check_kind": "missing_fields", "params": {"fields": ["yok"]},
                                                            "scope_class": "cmdb_ci"}, headers=CSRF).json()
    assert bad["valid"] is False and "yok" in bad["problem"]
    role = admin.post("/api/v1/quality/rules/preview", json={"check_kind": "not_seen_by_role", "params": {"role": "Monitoring"},
                                                             "scope_class": "cmdb_ci_server",
                                                             "scope_query": f"nameSTARTSWITH{tag}"}, headers=CSRF).json()
    assert role["valid"] and role["matched"] == 0
    listing = admin.get("/api/v1/quality/rules").json()
    assert {k["id"] for k in listing["kinds"]} >= {"no_relation", "missing_fields", "relation_not_allowed"}
    assert any(t["id"] == "iliskisiz-veritabani" for t in listing["templates"]) and listing["can_admin"] is True
    assert {r["id"] for r in listing["roles"]} >= {"Monitoring", "Discovery"}


def test_rule_lifecycle_findings_exception_and_health(admin):
    tag = f"ql{uuid.uuid4().hex[:6]}"
    sahip_adi = f"q-sorumlu-{tag}"
    sahip = owner_user(sahip_adi)
    a = db_ci(f"{tag}-a", sahip)
    db_ci(f"{tag}-b")
    r = admin.post("/api/v1/quality/rules", json=body(tag), headers=CSRF)
    assert r.status_code == 201, r.text
    rid = r.json()["sys_id"]
    assert r.json()["state"] == "draft"
    again = admin.post("/api/v1/quality/rules", json={**body(tag), "idempotency_key": key()}, headers=CSRF)
    assert again.status_code == 409 and again.json()["error"]["code"] == "ad_var"
    assert admin.patch(f"/api/v1/quality/rules/{rid}", json={"severity": "high"}, headers=CSRF).status_code == 200
    short = admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "kısa"}, headers=CSRF)
    assert short.status_code == 422
    act = admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "İlk uyum taraması başlıyor"},
                      headers=CSRF)
    assert act.status_code == 200 and admin.get(f"/api/v1/quality/rules/{rid}").json()["next_run_at"]
    locked = admin.patch(f"/api/v1/quality/rules/{rid}", json={"severity": "low"}, headers=CSRF)
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "duzenlenemez"
    worker_cycle()
    d = admin.get(f"/api/v1/quality/rules/{rid}").json()
    assert d["open"] == 2 and d["runs"][0]["status"] == "done" and d["runs"][0]["tasks_opened"] == 2
    assert d["severity_tr"] == "Yüksek" and d["last_run"]["matched"] == 2
    fs = admin.get("/api/v1/quality/findings", params={"rule": rid}).json()
    assert fs["counts"]["open"] == 2 and len(fs["items"]) == 2
    fa = next(f for f in fs["items"] if f["ci"]["sys_id"] == a)
    assert fa["task"]["state"] == "open" and fa["text"] == "Uygulama, bilgisayar, iş uygulaması veya servis ile ilişkisi yok"
    # CI ayrıntısında bulgu
    ci_doc = admin.get(f"/api/v1/ci/{a}").json()
    assert [f["rule"]["sys_id"] for f in ci_doc["findings"]] == [rid]
    # Sorumlu "geçerli değil" der → süreli istisna
    with make_client(("evren_reader",), sahip_adi) as me:
        t = me.get(f"/api/v1/tasks/{fa['task']['sys_id']}").json()
        assert t["finding"]["sys_id"] == fa["sys_id"] and {o["id"] for o in t["outcomes"]} == {
            "corrected", "not_applicable", "rejected"}
        ok = me.post(f"/api/v1/tasks/{fa['task']['sys_id']}/complete",
                     json={"outcome": "not_applicable", "note": "Arşiv veritabanı, bilinçli bağımsız"}, headers=CSRF)
        assert ok.status_code == 200, ok.text
        assert me.post(f"/api/v1/quality/findings/{fa['sys_id']}/exception", json={"reason": "Kendi istisnam olsun"},
                       headers=CSRF).status_code == 403
    fd = admin.get(f"/api/v1/quality/findings/{fa['sys_id']}").json()
    assert fd["state"] == "excepted" and fd["exception"]["by"] == f"dev:{sahip_adi}" and fd["can_reopen"] is True
    # Yönetici istisnayı kaldırır; diğer bulguya kendisi istisna verir (açık görevi iptal edilir)
    re_ = admin.post(f"/api/v1/quality/findings/{fa['sys_id']}/reopen", json={"reason": "Arşiv kararı geri alındı"},
                     headers=CSRF)
    assert re_.status_code == 200 and admin.get(f"/api/v1/quality/findings/{fa['sys_id']}").json()["state"] == "open"
    fb = next(f for f in fs["items"] if f["ci"]["sys_id"] != a)
    assert admin.post(f"/api/v1/quality/findings/{fb['sys_id']}/exception", json={"reason": "kısa"},
                      headers=CSRF).status_code == 422
    ex = admin.post(f"/api/v1/quality/findings/{fb['sys_id']}/exception",
                    json={"reason": "Göç bitene kadar bilinçli olarak bağımsız", "days": 60}, headers=CSRF)
    assert ex.status_code == 200 and "istisna" in ex.json()["message"]
    fbd = admin.get(f"/api/v1/quality/findings/{fb['sys_id']}").json()
    assert fbd["tasks"][0]["state"] == "done" and fbd["tasks"][0]["outcome"] == "cancelled"
    assert admin.post(f"/api/v1/quality/findings/{fb['sys_id']}/exception",
                      json={"reason": "İkinci istisna denemesi"}, headers=CSRF).status_code == 409
    # Şimdi çalıştır → yeniden açılan bulguya yeni görev; sağlık panosu ölçümü
    run = admin.post(f"/api/v1/quality/rules/{rid}/run", json={"reason": "İstisna sonrası yeniden tarama"}, headers=CSRF)
    assert run.status_code == 202
    assert admin.post(f"/api/v1/quality/rules/{rid}/run", json={"reason": "İstisna sonrası yeniden tarama"},
                      headers=CSRF).status_code == 409
    worker_cycle()
    tasks_a = admin.get(f"/api/v1/quality/findings/{fa['sys_id']}").json()["tasks"]
    assert len(tasks_a) == 2 and tasks_a[0]["state"] == "open"
    h = admin.get("/api/v1/quality/health").json()
    assert h["measured"] and set(h["dimensions"]) == {"completeness", "correctness", "compliance", "coverage"}
    assert any(m["id"] == f"rule:{rid}" for m in h["dimensions"]["completeness"]["metrics"]) and h["trend"]
    assert h["findings"]["open"] >= 1
    with psycopg.connect(autocommit=True) as conn:
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit.security_event WHERE resource IN (%s, %s, %s) ORDER BY id",
            (f"quality_rule:{rid}", f"finding:{fa['sys_id']}", f"finding:{fb['sys_id']}"))]
    assert actions[:1] == ["quality_rule_create"] and {"finding_exception", "finding_reopen", "quality_rule_run"} <= set(actions)


def test_reader_sees_health_and_findings_but_cannot_manage(admin):
    tag = f"qr{uuid.uuid4().hex[:6]}"
    rid = admin.post("/api/v1/quality/rules", json=body(tag), headers=CSRF).json()["sys_id"]
    with make_client(("evren_reader",), "okuyucu-q") as reader:
        assert reader.get("/api/v1/quality/health").status_code == 200
        listing = reader.get("/api/v1/quality/rules").json()
        assert rid in {i["sys_id"] for i in listing["items"]} and listing["can_admin"] is False
        assert reader.get("/api/v1/quality/findings").status_code == 200
        assert reader.post("/api/v1/quality/rules", json=body(f"{tag}x"), headers=CSRF).status_code == 403
        assert reader.post("/api/v1/quality/rules/preview", json={"check_kind": "no_relation",
                                                                  "scope_class": "cmdb_ci"}, headers=CSRF).status_code == 403
        assert reader.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "Okuyucu denemesi yapıyor"},
                            headers=CSRF).status_code == 403
        assert reader.post(f"/api/v1/quality/rules/{rid}/run", json={"reason": "Okuyucu denemesi yapıyor"},
                           headers=CSRF).status_code == 403
    bad = admin.post("/api/v1/quality/rules", json=body(f"{tag}b", params={"fields": ["owned_by"]}), headers=CSRF)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "kural_gecersiz"
    assert admin.post(f"/api/v1/quality/rules/{rid}/run", json={"reason": "Taslak kural çalışmaz"},
                      headers=CSRF).status_code == 409
    assert admin.get("/api/v1/quality/rules/xyz").status_code == 404
    assert admin.get(f"/api/v1/quality/findings/{uuid.uuid4().hex}").status_code == 404


def test_every_catalog_kind_is_accepted_by_the_api_model():
    """Kural türü kataloğu (evren_core.quality) ile API'nin kabul ettiği türler aynı olmalı (P1.1'de kapsam türü
    önizlemede çalışıp oluşturmada 422 veriyordu)."""
    from typing import get_args

    from evren_api.routers.quality import RuleIn
    from evren_core.quality import CHECK_KINDS

    assert set(get_args(RuleIn.model_fields["check_kind"].annotation)) == set(CHECK_KINDS)


def test_coverage_policy_rule_is_created_activated_and_listed_with_its_criteria(admin):
    from evren_core.quality import TEMPLATES

    t = next(t for t in TEMPLATES if t["id"] == "kapsam-boslugu-uretim")
    tag = f"qk{uuid.uuid4().hex[:6]}"
    body = {k: t[k] for k in ("description", "check_kind", "scope_class", "params", "dimension", "severity",
                              "task_title", "task_instructions")}
    body.update({"name": f"Kapsam politikası {tag}", "scope_query": f"nameSTARTSWITH{tag}", "due_days": 14,
                 "channel": "evren", "exception_days": 30, "idempotency_key": key()})
    r = admin.post("/api/v1/quality/rules", json=body, headers=CSRF)
    assert r.status_code == 201, r.text
    rid = r.json()["sys_id"]
    act = admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "Kapsam politikası başlıyor"},
                      headers=CSRF)
    assert act.status_code == 200, act.text
    doc = admin.get(f"/api/v1/quality/rules/{rid}").json()
    assert doc["check_kind"] == "coverage_gap" and doc["check_kind_tr"].startswith("Kapsam boşluğu")
    assert doc["params"]["roles"] == ["Monitoring", "EndpointSecurity"]
    bad = admin.post("/api/v1/quality/rules", json={**body, "name": f"Bozuk {tag}", "idempotency_key": key(),
                                                     "params": {"roles": ["Monitoring"], "observed_by": ["Monitoring"]}},
                     headers=CSRF)
    assert bad.status_code in (400, 422) and "hem zorunlu hem gözlemci" in bad.text


def test_source_run_trigger_and_closure_evidence_are_shown(admin):
    """P1.3: Zabbix çalışması sağlıklı bitince kural hemen değerlendirilir; değerlendirme "Kaynak çalışması · Zabbix",
    kapanan bulgu kanıtı rol adıyla, görev notu kanıtla döner."""
    tag = f"qe{uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as conn:  # önceki sınamaların kuralları bu tetiği paylaşmasın
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")
        srv = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, owned_by) VALUES "
                           "('cmdb_ci_linux_server', %s, 'Production', %s) RETURNING sys_id",
                           (f"{tag}-srv", owner_user(f"q-sahip-{tag}"))).fetchone()[0]
        conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                        VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', 'x', now() - interval '14 days')""", (tag,))
        conn.execute("INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by) "
                     "VALUES ('Zabbix', %s, %s, 'rule', 'test')", (tag, srv))
        run_sql = ("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed, "
                   "breaker_state) VALUES (gen_random_uuid(), 'Zabbix', 'snapshot', clock_timestamp(), clock_timestamp(), "
                   "true, 'ok') RETURNING run_id")
        conn.execute(run_sql)
    r = admin.post("/api/v1/quality/rules", json=body(tag, name=f"İzlenmeyen sunucu {tag}", check_kind="coverage_gap",
                                                      params={"roles": ["Monitoring"]}, scope_class="cmdb_ci_server",
                                                      dimension="coverage"), headers=CSRF)
    assert r.status_code == 201, r.text
    rid = r.json()["sys_id"]
    assert admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "İzleme kapsamı başlıyor"},
                       headers=CSRF).status_code == 200
    worker_cycle()
    [f] = admin.get("/api/v1/quality/findings", params={"rule": rid}).json()["items"]
    assert f["task"]["state"] == "open"
    with psycopg.connect(autocommit=True) as conn:  # Zabbix sunucuyu yeniden gördü; çalışma sağlıklı bitti
        zbx = str(conn.execute(run_sql).fetchone()[0])
        conn.execute("UPDATE ingest.source_record SET last_seen = now(), last_run = %s "
                     "WHERE data_source = 'Zabbix' AND source_key = %s", (zbx, tag))
    worker_cycle()
    doc = admin.get(f"/api/v1/quality/rules/{rid}").json()
    latest = doc["runs"][0]
    assert (latest["trigger"], latest["trigger_tr"], latest["source_run"]) == (
        "source_run", "Kaynak çalışması · Zabbix", zbx)
    assert doc["last_run"]["trigger_tr"] == "Kaynak çalışması · Zabbix" and latest["resolved"] == 1
    fd = admin.get(f"/api/v1/quality/findings/{f['sys_id']}").json()
    closure = fd["details"]["closure"]
    assert fd["state"] == "resolved" and closure["reason_tr"] == "Giderildi"
    assert closure["seen"][0]["role_tr"] == "İzleme" and closure["seen"][0]["run"] == zbx
    assert fd["tasks"][0]["outcome"] == "resolved"
    assert fd["tasks"][0]["note"].startswith("Bulgu giderildi: İzleme rolünde Zabbix gördü (")
    # Bekleyen istek varken elle istek reddedilir (tek bekleyen istek)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO insight.quality_rule_run (rule, trigger, requested_by, status, source_run, data_source) "
                     "VALUES (%s, 'source_run', 'evren:kural', 'requested', %s, 'Zabbix')", (rid, zbx))
    busy = admin.post(f"/api/v1/quality/rules/{rid}/run", json={"reason": "Elle yeniden tarama"}, headers=CSRF)
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "calisiyor"
    worker_cycle()


def test_priority_from_carried_service_is_shown_on_finding_task_and_attention(admin):
    """P1.4: sunucu → uygulama → "1 - most critical" iş hizmeti; yüksek önemli kural → öncelik 1, süre 3 gün. Bulgu,
    görev ve "Size düşen işler" önceliği söyler; görev listesi önceliğe göre sıralanır."""
    tag = f"qp{uuid.uuid4().hex[:6]}"
    sahip_adi = f"q-oncelik-{tag}"
    sahip = owner_user(sahip_adi)
    with psycopg.connect(autocommit=True) as conn:
        def new_ci(cls: str, name: str, attrs: dict | None = None, owner: str | None = None) -> str:
            return conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, class_attributes) "
                                "VALUES (%s, %s, %s, %s) RETURNING sys_id",
                                (cls, name, owner, Jsonb(attrs or {}))).fetchone()[0]

        def rel(parent: str, child: str, rtype: str) -> None:
            conn.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id "
                         "FROM cmdb.cmdb_rel_type WHERE name = %s", (parent, child, rtype))

        kritik = new_ci("cmdb_ci_linux_server", f"{tag}-a-kritik", owner=sahip)
        new_ci("cmdb_ci_linux_server", f"{tag}-b-sade", owner=sahip)  # hizmet bağı yok
        app = new_ci("cmdb_ci_appl", f"{tag}-uygulama")
        svc = new_ci("cmdb_ci_service_business", f"{tag} Online Satış", {"busines_criticality": "1 - most critical"})
        rel(app, kritik, "Runs on::Runs")
        rel(svc, app, "Depends on::Used by")
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")
    r = admin.post("/api/v1/quality/rules", json=body(tag, name=f"Destek grubu boş {tag}", check_kind="missing_fields",
                                                      params={"fields": ["support_group"]}, scope_class="cmdb_ci_server",
                                                      severity="high", scope_query=f"nameSTARTSWITH{tag}-"),
                   headers=CSRF)
    assert r.status_code == 201, r.text
    rid = r.json()["sys_id"]
    assert admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "Öncelik sınaması başlıyor"},
                       headers=CSRF).status_code == 200
    worker_cycle()
    items = admin.get("/api/v1/quality/findings", params={"rule": rid}).json()["items"]
    assert [f["ci"]["name"] for f in items] == [f"{tag}-a-kritik", f"{tag}-b-sade"]  # önce yüksek öncelik
    fk = items[0]
    assert fk["priority"]["priority"] == 1 and fk["priority"]["service"]["sys_id"] == svc
    assert fk["priority"]["due_days"] == 3 and items[1]["priority"]["priority"] == 3
    with make_client(("evren_reader",), sahip_adi) as me:
        mine = me.get("/api/v1/tasks").json()["items"]
        own = [t for t in mine if t["title"].endswith((f"{tag}-a-kritik", f"{tag}-b-sade"))]
        assert [t["priority"] for t in own] == [1, 3] and own[0]["priority_tr"] == "1 - Kritik"
        detail = me.get(f"/api/v1/tasks/{own[0]['sys_id']}").json()
        assert detail["priority_basis"]["service"]["name"] == f"{tag} Online Satış"
        assert "Online Satış hizmetini taşıyor" in detail["description"]
        work = me.get("/api/v1/admin/attention").json()
        task_item = next(i for i in work["items"] if i["id"] == "tasks")
        assert "kritik veya yüksek öncelikli" in task_item["hint"] and task_item["tone"] == "bad"


def test_coverage_file_summarises_gap_service_priority_and_task(admin):
    """P1.5: kapsam dosyası — tek cümle (eksik rol, taşıdığı hizmet ve öncelik, görev), rol × kaynak × son görülme
    (gölge kaynak sayılmaz), sorumlu; politikanın kapsamadığı CI için "kapsamında değil"."""
    tag = f"qc{uuid.uuid4().hex[:6]}"
    sahip = owner_user(f"q-kapsam-{tag}")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")

        def new_ci(cls: str, name: str, attrs: dict | None = None, owner: str | None = None,
                   used_for: str | None = None) -> str:
            return conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, used_for, class_attributes) "
                                "VALUES (%s, %s, %s, %s, %s) RETURNING sys_id",
                                (cls, name, owner, used_for, Jsonb(attrs or {}))).fetchone()[0]

        def seen(ci_id: str, source: str, interval: str) -> None:
            key = f"{tag}-{source}-{ci_id[:6]}"
            conn.execute("INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen) "
                         "VALUES (%s, %s, 'cmdb_ci_linux_server', 'x', now() - %s::interval)", (source, key, interval))
            conn.execute("INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by) "
                         "VALUES (%s, %s, %s, 'rule', 'test')", (source, key, ci_id))

        srv = new_ci("cmdb_ci_linux_server", f"{tag}-srv", owner=sahip, used_for="Production")
        disarida = new_ci("cmdb_ci_linux_server", f"{tag}-test", used_for="Test")
        app = new_ci("cmdb_ci_appl", f"{tag}-uyg")
        svc = new_ci("cmdb_ci_service_business", f"{tag} Online Satış", {"busines_criticality": "1 - most critical"})
        for parent, child, rtype in ((app, srv, "Runs on::Runs"), (svc, app, "Depends on::Used by")):
            conn.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id "
                         "FROM cmdb.cmdb_rel_type WHERE name = %s", (parent, child, rtype))
        seen(srv, "vCenter", "2 hours")
        seen(srv, "Zabbix", "1 day")
        seen(srv, "Defender", "10 days")
        seen(disarida, "Zabbix", "1 day")
        for (src,) in conn.execute("SELECT name FROM ingest.data_source WHERE role = ANY(%s)",
                                   (["Monitoring", "EndpointSecurity", "Virtualization"],)).fetchall():
            conn.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed, "
                         "breaker_state) VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), "
                         "true, 'ok')", (src,))
    r = admin.post("/api/v1/quality/rules", json=body(
        tag, name=f"Üretim kapsamı {tag}", check_kind="coverage_gap", scope_class="cmdb_ci_server", severity="high",
        dimension="coverage", scope_query=f"nameSTARTSWITH{tag}-^used_for=Production",
        params={"roles": ["Monitoring", "EndpointSecurity"], "observed_by": ["Virtualization"]}), headers=CSRF)
    assert r.status_code == 201, r.text
    rid = r.json()["sys_id"]
    assert admin.patch(f"/api/v1/quality/rules/{rid}", json={"state": "active", "reason": "Kapsam dosyası sınaması"},
                       headers=CSRF).status_code == 200
    worker_cycle()
    doc = admin.get(f"/api/v1/ci/{srv}/coverage").json()
    assert doc["tone"] == "bad" and doc["summary"].startswith(f"{tag}-srv: Uç nokta güvenliği rolü 10 gündür görmüyor; ")
    assert f"{tag} Online Satış hizmetini taşıyor, öncelik 1 - Kritik" in doc["summary"]
    assert "görev EGT" in doc["summary"] and doc["task"]["state"] == "open" and doc["task"]["priority"] == 1
    roles = {x["role"]: x for x in doc["roles"]}
    assert roles["Monitoring"]["state"] == "ok" and roles["Monitoring"]["data_source"] == "Zabbix"
    assert roles["EndpointSecurity"]["state"] == "stale" and roles["EndpointSecurity"]["required"]
    assert roles["Virtualization"]["observer"] and roles["Virtualization"]["state"] == "ok"
    assert doc["policy"]["required"] == ["İzleme", "Uç nokta güvenliği"] and doc["policy"]["rules"][0]["sys_id"] == rid
    assert doc["services"][0]["sys_id"] == svc and doc["responsible"]["owned_by"]["sys_id"] == sahip
    assert doc["finding"]["rule"]["sys_id"] == rid
    out = admin.get(f"/api/v1/ci/{disarida}/coverage").json()
    assert out["tone"] == "neutral" and "hiçbir kapsam politikasının kapsamında değil; görenler: İzleme" in out["summary"]
    assert out["policy"]["required"] == [] and out["finding"] is None and out["priority"] is None
    assert admin.get(f"/api/v1/ci/{'0' * 32}/coverage").status_code == 404


def test_provisioning_rule_preview_and_templates(admin):
    """S1.5b (ADR-0053): talep ile keşif karşılaştırması API'den önizlenir; geçersiz denetim Türkçe nedenle reddedilir;
    şablonlar listede, rollerin türü form için verilir."""
    tag = f"qv{uuid.uuid4().hex[:6]}"
    r = admin.post("/api/v1/quality/rules/preview", json={
        "check_kind": "provisioning_gap", "params": {"check": "orphan_pending", "after_days": 1},
        "scope_class": "cmdb_ci_server", "scope_query": f"nameSTARTSWITH{tag}"}, headers=CSRF)
    assert r.status_code == 200, r.text
    assert r.json()["valid"] and r.json()["matched"] == 0
    bad = admin.post("/api/v1/quality/rules/preview", json={
        "check_kind": "provisioning_gap", "params": {"check": "no_request"}, "scope_class": "cmdb_ci_server"},
        headers=CSRF).json()
    assert bad["valid"] is False and "YYYY-AA-GG" in bad["problem"]
    listing = admin.get("/api/v1/quality/rules").json()
    assert {"hazirlandi-gorulmuyor", "istenen-boyuttan-sapma"} <= {t["id"] for t in listing["templates"]}
    assert next(r for r in listing["roles"] if r["id"] == "Provisioning")["kind"] == "provisioning"
