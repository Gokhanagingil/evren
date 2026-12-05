"""Yönetim paneli ve teknik belgeler (U8.2, ADR-0033): kişiye düşen işler yalnızca yetkisi olduğu işlerdir; teknik
belgeler oturumla ve yalnızca docs altından, izinli adla verilir. Veriler sentetiktir."""
from __future__ import annotations

import pytest

from .conftest import make_client
from .scenarios import make_stale_case


def ids(c) -> dict[str, dict]:
    r = c.get("/api/v1/admin/attention")
    assert r.status_code == 200, r.text
    return {i["id"]: i for i in r.json()["items"]}


def test_attention_lists_only_work_the_person_may_do():
    with make_client(("evren_reader",), "salt-okuyucu") as reader:
        assert ids(reader) == {}  # okuyucuya düşen karar yok
    with make_client(("evren_reader", "evren_match_reviewer"), "eslestirici") as reviewer:
        got = ids(reviewer)
        # Bekleyen eşleştirme önerisi varsa o da eşleştiricinin işidir (sıra bağımsız: başka sınamalar öneri bırakır)
        assert set(got) <= {"queue", "coverage_identity", "proposals"}
        if "proposals" in got:
            assert got["proposals"]["href"] == "#/oneriler"
        if "queue" in got:  # demo verisinde açık kuyruk kaydı var
            assert got["queue"]["href"] == "#/kuyruk" and got["queue"]["count"] > 0
    with make_client(("evren_operator",), "operator") as operator:
        got = ids(operator)
        assert set(got) <= {"system", "alerts", "alerts_critical"}  # etkin platform uyarısı da operatörün işi
        if "system" in got:
            assert got["system"]["href"] == "#/sistem-durumu" and got["system"]["hint"]


def test_staleness_candidates_reach_the_data_steward():
    make_stale_case("candidate")
    with make_client(("evren_reader", "evren_data_steward"), "veri-sorumlusu") as steward:
        got = ids(steward)
        assert got["staleness"]["count"] >= 1 and got["staleness"]["href"] == "#/eskime"
        tones = [i["tone"] for i in steward.get("/api/v1/admin/attention").json()["items"]]
        assert tones == sorted(tones, key={"bad": 0, "warn": 1, "info": 2}.get)  # önce ciddi olanlar


def test_me_reports_admin_capabilities_for_the_panel():
    with make_client(("evren_reader", "evren_schema_designer", "evren_data_steward"), "tasarimci") as c:
        can = c.get("/api/v1/me").json()["can"]
        assert can["schema_draft"] is True and can["schema_approve"] is False
        assert can["connector_admin"] is True and can["iam_admin"] is False and can["system"] is True
        # C1.8: kural istisnası (Veri sorumlusu), lisans hakkı ve paylaşılan liste görünümü kartları
        assert can["rules_admin"] is True and can["license_write"] is False and can["list_view"] is False
    with make_client(("evren_config_manager",), "konfig-yonetici") as c:
        can = c.get("/api/v1/me").json()["can"]
        assert can["list_view"] is True and can["task_admin"] is True and can["rules_admin"] is False


def test_readiness_shows_company_parent_cycle_without_changing_companies():
    """R1.2: üst şirket zincirindeki döngü (A → B → C → A) teslim denetiminde uyarı olur; şirket kaydına dokunulmaz."""
    import uuid

    import psycopg

    ids = [uuid.uuid4().hex for _ in range(3)]
    with psycopg.connect(autocommit=True) as conn:
        for i, sid in enumerate(ids):
            conn.execute("INSERT INTO ref.core_company (sys_id, name) VALUES (%s, %s)", (sid, f"Döngü {sid[:6]} {i}"))
        for i, sid in enumerate(ids):
            conn.execute("UPDATE ref.core_company SET parent = %s WHERE sys_id = %s", (ids[(i + 1) % 3], sid))
        groups = conn.execute("SELECT count(*) FROM ref.sys_user_group").fetchone()[0]
    try:
        with make_client(("evren_config_manager",), "konfig-dongu") as c:
            ref = next(i for i in c.get("/api/v1/admin/readiness").json()["items"] if i["id"] == "reference")
        if groups:
            assert ref["status"] == "warn" and "3 şirket" in ref["detail"] and "ServiceNow'da" in ref["detail"]
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE ref.core_company SET parent = NULL WHERE sys_id = ANY(%s)", (ids,))
            conn.execute("DELETE FROM ref.core_company WHERE sys_id = ANY(%s)", (ids,))


def test_readiness_counts_what_is_defined_for_admin_roles_only():
    """C1.8 (ADR-0089): teslim denetimi yönetim rollerine açıktır; yalnız sayı ve durum döner, her satır düzeltme
    ekranına ve role yol gösterir."""
    import psycopg

    from evren_core.readiness import CHECKS

    with make_client(("evren_reader",), "okuyucu-teslim") as reader:
        r = reader.get("/api/v1/admin/readiness")
        assert r.status_code == 403 and r.json()["error"]["code"] == "yetki_yok"
    with make_client(("evren_config_manager",), "konfig-teslim") as c:
        body = c.get("/api/v1/admin/readiness").json()
    items = {i["id"]: i for i in body["items"]}
    assert [i["id"] for i in body["items"]] == [ch.id for ch in CHECKS]
    assert all(set(i) == {"id", "group", "title", "status", "detail", "role", "href"} for i in body["items"])
    s = body["summary"]
    assert s["total"] == s["ok"] + s["warn"] + s["todo"] == len(CHECKS) - s["info"]
    with psycopg.connect() as conn:
        groups = conn.execute("SELECT count(*) FROM ref.sys_user_group").fetchone()[0]
        draft_sets = conn.execute("SELECT count(*) FROM meta.schema_change_set WHERE state = 'draft'").fetchone()[0]
    assert items["reference"]["status"] == ("ok" if groups else "todo")
    if items["reference"]["status"] == "ok":
        assert f"{groups} destek grubu" in items["reference"]["detail"]
    assert items["pending_sets"]["status"] in {"ok", "info", "warn"} and (
        draft_sets == 0 or f"{draft_sets} taslak" in items["pending_sets"]["detail"])
    assert items["roles"]["href"] == "#/kullanicilar/roller" and items["roles"]["role"] == "Yetki yöneticisi"
    assert items["identification"]["href"] == "#/kurallar/tanimlama"
    # Entra'da rol belirteçten gelir: son 90 günde oturum açanın rolü kritik rolün sahibi sayılır
    import uuid as _uuid

    from psycopg.types.json import Jsonb

    who = f"entra:teslim-{_uuid.uuid4().hex[:8]}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO audit.security_event (principal, action, decision, detail) VALUES (%s, 'login', "
                     "'allow', %s)", (who, Jsonb({"roles": ["evren_auditor", "evren_policy_manager"]})))
    with make_client(("evren_config_manager",), "konfig-teslim-2") as c:
        roles = next(i for i in c.get("/api/v1/admin/readiness").json()["items"] if i["id"] == "roles")
    assert "Denetçi" not in roles["detail"] and "Politika yöneticisi" not in roles["detail"]
    with make_client(("evren_operator",), "operator-teslim") as op:  # platform okuyucusu da görür
        assert op.get("/api/v1/admin/readiness").status_code == 200


def test_technical_docs_are_listed_and_served_by_name(client):
    lst = client.get("/api/v1/docs").json()
    assert {"name": "06-guvenlik", "title": lst["docs"][5]["title"]} in lst["docs"]
    assert any(d["name"] == "adr/0032-sistem-durumu" for d in lst["adrs"])
    doc = client.get("/api/v1/docs/06-guvenlik").json()
    assert doc["base"] == "" and doc["markdown"].startswith("# ") and "STRIDE" in doc["markdown"]
    adr = client.get("/api/v1/docs/adr/0032-sistem-durumu").json()
    assert adr["base"] == "adr" and adr["title"].startswith("ADR-0032")
    assert client.get("/api/v1/docs/adr/README").status_code == 200


@pytest.mark.parametrize(("name", "code"), [
    ("..%2FCLAUDE", 400), ("adr/..%2F..%2FCLAUDE", 400), ("yok-boyle-bir-belge", 404), ("kilavuz/kilavuz", 400),
    ("06-guvenlik.md", 404), (".gizli", 400)])
def test_doc_names_cannot_escape_docs(client, name, code):
    r = client.get(f"/api/v1/docs/{name}")
    assert r.status_code == code, (name, r.status_code, r.text)


def test_coverage_finding_waiting_for_matching_is_shown_to_match_reviewer_only():
    """P1.2 (ADR-0046): bütün eksik rolleri kimlik boşluğu olan kapsam bulgusu sahibine gitmez; eşleştirme analistinin
    "Size düşen işler" listesinde görünür, okuyucuda görünmez."""
    import uuid

    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(autocommit=True) as c:
        ci = c.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_linux_server', %s) "
                       "RETURNING sys_id", (f"kik-{uuid.uuid4().hex[:6]}",)).fetchone()[0]
        rule = c.execute("""INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, dimension, task_title,
                                                               state, next_run_at, created_by)
                            VALUES (%s, 'coverage_gap', '{"roles": ["Monitoring"]}', 'cmdb_ci_server', 'coverage',
                                    'Kapsamı tamamlayın', 'paused', NULL, 'test') RETURNING sys_id""",
                         (f"Kapsam {uuid.uuid4().hex[:6]}",)).fetchone()[0]
        c.execute("INSERT INTO insight.finding (rule, ci_sys_id, details) VALUES (%s, %s, %s)",
                  (rule, ci, Jsonb({"missing": ["Monitoring"], "identity_only": True, "text": "x"})))
    try:
        with make_client(("evren_reader", "evren_match_reviewer"), "eslestirici-kapsam") as reviewer:
            item = ids(reviewer)["coverage_identity"]
            assert item["count"] >= 1 and item["href"] == "#/saglik/bulgular"
        with make_client(("evren_reader",), "okuyucu-kapsam") as reader:
            assert "coverage_identity" not in ids(reader)
    finally:
        with psycopg.connect(autocommit=True) as c:
            c.execute("UPDATE insight.finding SET state = 'resolved', resolved_at = now() WHERE rule = %s", (rule,))
            c.execute("UPDATE insight.quality_rule SET state = 'retired' WHERE sys_id = %s", (rule,))
