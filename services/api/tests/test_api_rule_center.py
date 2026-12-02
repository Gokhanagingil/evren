"""Kural merkezi (K1.1, ADR-0047): kural aileleri ve son N günde her kuralın ne yaptığı (yalnızca sayı)."""
from __future__ import annotations

import psycopg

from .conftest import CSRF, make_client


def test_rules_view_lists_families_and_plain_sentences(client):
    view = client.get("/api/v1/rules").json()
    assert [f["id"] for f in view["families"]][:2] == ["identification", "reconciliation"]
    assert all(g["sentence"] for g in view["reconciliation"])
    assert all(e["label"].startswith("öncelik ") and e["sentence"] for r in view["identification"] for e in r["entries"])


def test_impact_counts_match_the_database_and_land_on_rules(client):
    out = client.get("/api/v1/rules/impact").json()
    assert out["days"] == 7 and out["since"] < out["generated_at"]
    with psycopg.connect() as conn:
        links = conn.execute("SELECT count(*) FROM ingest.identity_link WHERE decided_at >= %s",
                             (out["since"],)).fetchone()[0]
        values = conn.execute("SELECT coalesce(sum((SELECT count(*) FROM jsonb_each(winners))), 0) "
                              "FROM cmdb.ci_reconciliation_state").fetchone()[0]
        queued = conn.execute("SELECT count(*) FROM ingest.match_candidate WHERE created_at >= %s",
                              (out["since"],)).fetchone()[0]
    ident = out["identification"]
    t = ident["totals"]
    # Her kimlik bağı bir yere düşer: kural girdisi, yeni CI, insan kararı/içe aktarma veya eşlenemeyen
    assert t["matched"] + t["new"] + t["manual"] + t["other"] == links
    assert t["queued"] == queued
    assert t["matched"] > 0 and t["matched"] == sum(r["matched"] for r in ident["by_rule"].values())
    assert all(sum(r["entries"].values()) == r["matched"] for r in ident["by_rule"].values())
    rec = out["reconciliation"]
    assert rec["totals"]["values"] == values > 0
    assert sum(g["values"] for g in rec["groups"]) + rec["totals"]["no_rule"] <= values
    names = next(i for i, g in enumerate(client.get("/api/v1/rules").json()["reconciliation"])
                 if g["applies_to"] == "cmdb_ci_computer" and "name" in [a["name"] for a in g["attributes"]])
    assert rec["groups"][names]["values"] > 0  # sunucu adları bu kuralla belirlendi
    assert all(v >= 0 for v in out["quality"].values())
    assert out["relations"]["enforcement"] in ("warn", "enforce") and out["relations"]["rules"] > 0
    assert out["change_control"]["observed"] >= out["change_control"]["unauthorized"] >= 0


def test_impact_window_is_bounded_and_needs_ci_read(client):
    assert client.get("/api/v1/rules/impact", params={"days": 30}).json()["days"] == 30
    for bad in (0, 91, "x"):
        r = client.get("/api/v1/rules/impact", params={"days": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "gecersiz_istek", bad
    with make_client(("evren_iam_admin",), "kural-merkezi-yetkisiz") as c:
        r = c.get("/api/v1/rules/impact")
        assert r.status_code == 403 and r.json()["error"]["code"] == "yetki_yok"


# ---------------------------------------------------------------------------------------------------------------- K1.2
HW = ["cpu_count", "cpu_core_count", "cpu_speed", "cpu_type", "ram", "disk_space", "virtual"]
SWAP = {"op": "set_reconciliation_rule", "table": "cmdb_ci_computer",
        "payload": {"attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 200, "EndpointSecurity": 400,
                                                     "Monitoring": 500, "ITSM": 600, "Manual": 900,
                                                     "Provisioning": 950}}}


# Ad ve ağ kimliğinde ITSM'yi öne almak: demo verisinde onlarca CI'da kaynak değişir (yüksek etki)
NAMES_ITSM = {"op": "set_reconciliation_rule", "table": "cmdb_ci_computer",
              "payload": {"attributes": ["name", "fqdn", "dns_domain", "ip_address", "mac_address", "host_name"],
                          "priorities": {"ITSM": 50, "Discovery": 100, "Virtualization": 150, "EndpointSecurity": 200,
                                         "Monitoring": 300, "Manual": 900, "Provisioning": 950}}}


def _client(roles, user):
    return make_client(("evren_reader", *roles), user)


def test_rule_preview_runs_the_reconciler_dry_without_values_and_needs_schema_draft(client):
    with _client(("evren_schema_designer",), "kural-tasarimci") as designer:
        r = designer.post("/api/v1/schema/rule-preview", json={"changes": [SWAP]}, headers=CSRF)
        assert r.status_code == 200, r.text
        body = r.json()
        dry = body["dry_run"]["reconcile"]
        assert body["ok"] and dry["cis"] > 0 and dry["changed"] > 0 and dry["shifts"][0]["to_role"] == "Discovery"
        assert body["dry_run"]["notes"][0].startswith("Etki provası:")
        sample = dry["samples"][0]
        assert set(sample) == {"sys_id", "name", "attribute", "from_source", "to_source", "value_changes"}  # değer yok
        bad = {**SWAP, "table": "cmdb_ci_linux_server",
               "payload": {"attributes": ["support_group"], "priorities": {"Monitoring": 100}, "description": "Kapı"}}
        r = designer.post("/api/v1/schema/rule-preview", json={"changes": [bad]}, headers=CSRF).json()
        assert r["ok"] is False and any("kural 5" in e for e in r["errors"])
        r = designer.post("/api/v1/schema/rule-preview", headers=CSRF, json={"changes": [
            {"op": "add_choice", "table": "cmdb_ci", "element": "used_for", "payload": {"value": "X", "label_tr": "X"}}]})
        assert r.status_code == 422  # önizleme yalnızca kural işlemleri içindir
        assert designer.post("/api/v1/schema/rule-preview", json={"changes": [SWAP]}).status_code == 403  # CSRF yok
    assert client.post("/api/v1/schema/rule-preview", json={"changes": [SWAP]}, headers=CSRF).status_code == 403
    cat = client.get("/api/v1/schema/catalog")
    if cat.status_code == 200:  # kural işlemleri gelişmiş formda yok
        assert not any(o["op"].startswith("set_") and o["op"] != "set_source_lifecycle" for o in cat.json()["operations"])


def test_rule_change_set_carries_dry_run_and_high_impact_needs_a_reason(client):
    import uuid

    with _client(("evren_schema_designer",), "kural-hazirlayan") as designer, \
            _client(("evren_schema_approver",), "kural-onaylayan") as approver:
        r = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Adda ITSM önce", "changes": [NAMES_ITSM], "idempotency_key": f"t-{uuid.uuid4()}"})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        r = designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={})
        assert r.status_code == 200, r.text
        impact = r.json()["impact"]
        prova = next(i for i in impact if i["change"] == "Kural değişikliğinin etki provası")
        assert prova["dry_run"]["reconcile"]["changed"] >= 50 and prova["high"] is True
        assert any("Yüksek etki" in n for n in prova["notes"])
        r = approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF, json={"note": "tamam"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "gerekce_gerekli"
        r = approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF,
                          json={"note": "Keşif ajanı donanımı daha doğru okuyor; tatbikatla doğrulandı"})
        assert r.status_code == 200 and r.json()["state"] == "approved"
        # Bu deneme yayımlanmaz: yüksek etkili set sonraki testlerin doğrulamasını değiştirmesin
        assert approver.post(f"/api/v1/schema/change-sets/{sid}/reject", headers=CSRF,
                             json={"note": "test sonu"}).status_code == 200
        # Etkisi olmayan küçük set yayımlanır ve değişiklik dosyası kural işlemini taşır
        same = {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery",
                "payload": {"effective_days": 7}}
        sid2 = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Keşif tazelik süresi aynı", "changes": [same], "idempotency_key": f"t-{uuid.uuid4()}"}).json()["id"]
        sub = designer.post(f"/api/v1/schema/change-sets/{sid2}/submit", headers=CSRF, json={}).json()
        assert next(i for i in sub["impact"] if i.get("dry_run"))["high"] is False
        assert approver.post(f"/api/v1/schema/change-sets/{sid2}/approve", headers=CSRF, json={}).status_code == 200
        pub = approver.post(f"/api/v1/schema/change-sets/{sid2}/publish", headers=CSRF, json={})
        assert pub.status_code == 200, pub.text
        art = approver.get(f"/api/v1/schema/change-sets/{sid2}/artifact")
        assert "set_refresh_rule" in art.text and "verisi 7 günden eskiyse" in art.text


# --------------------------------------------------------------------------------------------------------------- K1.2b
NAME_FIRST = {"op": "set_identification_rule", "table": "cmdb_ci_hardware", "payload": {"entries": [
    {"priority": 50, "attributes": ["name"]}, {"priority": 100, "attributes": ["serial_number", "serial_number_type"]},
    {"priority": 150, "attributes": ["bios_uuid"]}]}}


def test_identification_preview_resolves_recent_records_as_if_fresh_without_writing(client):
    import psycopg

    with psycopg.connect() as conn:
        before = conn.execute("SELECT (SELECT count(*) FROM ingest.identity_link), (SELECT count(*) FROM ingest.identity_key), "
                              "(SELECT count(*) FROM ingest.match_candidate)").fetchone()
    with _client(("evren_schema_designer",), "kimlik-tasarimci") as designer:
        body = designer.post("/api/v1/schema/rule-preview", json={"changes": [NAME_FIRST]}, headers=CSRF).json()
        assert body["ok"], body
        ide = body["dry_run"]["identify"]
        assert ide["records"] > 0 and ide["changed"] >= 1 and ide["to_review"] >= 1  # aynı adlı CI'lar kuyruğa
        assert any("Var olan bağlar değişmez" in n for n in body["dry_run"]["notes"])
        smp = ide["samples"][0]
        assert {"data_source", "source_key", "from", "to", "risk"} <= set(smp) and "attributes" not in smp
        # Bağımlı kural (C1.8): girdiler değişir; prova var olan bağımlı CI'ların yeni yerel anahtarını kurar
        dep = designer.post("/api/v1/schema/rule-preview", headers=CSRF, json={"changes": [
            {"op": "set_identification_rule", "table": "cmdb_ci_appl",
             "payload": {"entries": [{"priority": 100, "attributes": ["name"]},
                                     {"priority": 200, "attributes": ["correlation_id"]}]}}]}).json()
        assert dep["ok"], dep
        d = dep["dry_run"]["dependent"]
        assert d["cis"] >= 1 and d["rekeyed"] + d["missing"] == d["cis"] and dep["dry_run"]["identify"] is None
        assert any("Bağımlı kimlik provası" in n for n in dep["dry_run"]["notes"])
        assert all("value" not in smp for smp in d["samples"])  # değer yok, yalnız CI ve risk
        bad = designer.post("/api/v1/schema/rule-preview", headers=CSRF, json={"changes": [
            {"op": "set_identification_rule", "table": "cmdb_ci_appl", "payload": {"remove": True}}]}).json()
        assert bad["ok"] is False and any("bağımlı kural kaldırılamaz" in e for e in bad["errors"])
    with psycopg.connect() as conn:  # prova hiçbir şey yazmaz
        after = conn.execute("SELECT (SELECT count(*) FROM ingest.identity_link), (SELECT count(*) FROM ingest.identity_key), "
                             "(SELECT count(*) FROM ingest.match_candidate)").fetchone()
    assert before == after
    rules = client.get("/api/v1/rules").json()["identification"]
    hw = next(r for r in rules if r["applies_to"] == "cmdb_ci_hardware")
    assert {"serial_number", "name", "ip_address"} <= {a["name"] for a in hw["attribute_options"]}
    appl = next(r for r in rules if r["applies_to"] == "cmdb_ci_appl")
    assert "name" in {a["name"] for a in appl["attribute_options"]} and "namespace" not in {
        a["name"] for a in appl["attribute_options"]}
    assert appl["context"]["kind"] == "relation" and hw["context"] is None


# ---------------------------------------------------------------------------------------------------------------- K1.4
def _publish(designer, approver, name, changes):
    import uuid

    r = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
        "name": name, "changes": changes, "idempotency_key": f"t-{uuid.uuid4()}"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={}).status_code == 200
    assert approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF,
                         json={"note": "Sınama: geri alma senaryosu"}).status_code == 200
    r = approver.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF, json={})
    assert r.status_code == 200, r.text
    return sid


def _revert(client, sid):
    import uuid

    return client.post(f"/api/v1/schema/change-sets/{sid}/revert", headers=CSRF,
                       json={"idempotency_key": f"t-{uuid.uuid4()}"})


def test_published_rule_set_can_be_reverted_through_a_new_draft_newest_first(client):
    refresh = {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery"}
    with _client(("evren_schema_designer",), "geri-alma-tasarimci") as designer, \
            _client(("evren_schema_approver",), "geri-alma-onaylayan") as approver:
        current = next(r for r in designer.get("/api/v1/rules").json()["refresh"]
                       if r["applies_to"] == "cmdb_ci_computer" and r["role"] == "Discovery")["effective_days"]
        a = _publish(designer, approver, "Keşif tazelik süresi uzar", [{**refresh, "payload": {"effective_days": 40}}])
        d = designer.get(f"/api/v1/schema/change-sets/{a}").json()
        assert d["revert"]["available"] and d["revert"]["can"] and d["revert"]["reverted_by"] is None
        assert "gün" in d["revert"]["changes"][0]["description"]
        assert approver.get(f"/api/v1/schema/change-sets/{a}").json()["revert"]["can"] is False  # taslak yetkisi yok
        b = _publish(designer, approver, "Keşif tazelik süresi daha da uzar", [{**refresh, "payload": {"effective_days": 50}}])
        # Aynı kurala sonra dokunan B varken A geri alınamaz: en yeniden eskiye
        r = _revert(designer, a)
        assert r.status_code == 409 and r.json()["error"]["code"] == "sonraki_degisiklik"
        r = _revert(designer, b)
        assert r.status_code == 201, r.text
        b_back = r.json()["id"]
        again = _revert(designer, b)
        assert again.status_code == 409 and again.json()["error"]["code"] == "zaten_geri_aliniyor"
        bd = designer.get(f"/api/v1/schema/change-sets/{b_back}").json()
        assert bd["state"] == "draft" and bd["revert"]["reverts"]["id"] == b
        assert bd["changes"][0]["payload"] == {"effective_days": 40}  # B'den önceki hâl
        # Geri alma taslağı her set gibi: hazırlayan onaylayamaz, prova yine yapılır
        assert designer.post(f"/api/v1/schema/change-sets/{b_back}/submit", headers=CSRF, json={}).status_code == 200
        r = designer.post(f"/api/v1/schema/change-sets/{b_back}/approve", headers=CSRF, json={"note": "kendim"})
        assert r.status_code == 403
        sub = designer.get(f"/api/v1/schema/change-sets/{b_back}").json()
        assert any(i.get("dry_run") for i in sub["impact"])
        assert approver.post(f"/api/v1/schema/change-sets/{b_back}/approve", headers=CSRF,
                             json={"note": "Sınama: geri alma onayı"}).status_code == 200
        assert approver.post(f"/api/v1/schema/change-sets/{b_back}/publish", headers=CSRF, json={}).status_code == 200
        # B ve B'nin geri alması birbirini götürür: artık A geri alınabilir ve kural ilk hâline döner
        r = _revert(designer, a)
        assert r.status_code == 201, r.text
        a_back = r.json()["id"]
        assert designer.get(f"/api/v1/schema/change-sets/{a_back}").json()["changes"][0]["payload"] == \
            {"effective_days": current}
        designer.post(f"/api/v1/schema/change-sets/{a_back}/submit", headers=CSRF, json={})
        approver.post(f"/api/v1/schema/change-sets/{a_back}/approve", headers=CSRF, json={"note": "Sınama: geri alma onayı"})
        assert approver.post(f"/api/v1/schema/change-sets/{a_back}/publish", headers=CSRF, json={}).status_code == 200
        listed = {i["id"]: i for i in designer.get("/api/v1/schema/change-sets").json()["items"]}
        assert listed[a]["reverted_by"] == a_back and listed[a_back]["reverts"] == a and listed[a]["rule_set"]
    with psycopg.connect() as conn:
        events = conn.execute("SELECT detail->>'reverts' FROM audit.security_event WHERE action = 'schema_draft' "
                              "AND resource = %s", (f"schema_change_set:{a_back}",)).fetchall()
    assert events == [(a,)]


def test_only_rule_sets_can_be_reverted_and_revert_needs_schema_draft(client):
    import uuid

    with _client(("evren_schema_designer",), "geri-alma-sema") as designer, \
            _client(("evren_schema_approver",), "geri-alma-sema-onay") as approver:
        value = f"GA{uuid.uuid4().hex[:6].upper()}"
        sid = _publish(designer, approver, "Kullanım amacına değer", [
            {"op": "add_choice", "table": "cmdb_ci", "element": "used_for", "payload": {"value": value, "label_tr": value}}])
        d = designer.get(f"/api/v1/schema/change-sets/{sid}").json()
        assert d["revert"]["available"] is False and d["revert"]["can"] is False
        r = _revert(designer, sid)
        assert r.status_code == 409 and r.json()["error"]["code"] == "geri_alinamaz"
        draft = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Taslak", "idempotency_key": f"t-{uuid.uuid4()}", "changes": [
                {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery",
                 "payload": {"effective_days": 7}}]}).json()["id"]
        r = _revert(designer, draft)
        assert r.status_code == 409 and r.json()["error"]["code"] == "durum_uygun_degil"
        assert _revert(approver, sid).status_code == 403
    assert client.post(f"/api/v1/schema/change-sets/{sid}/revert", json={"idempotency_key": "t-12345678"}).status_code == 403


# ---------------------------------------------------------------------------------------------------------------- K1.5
def test_published_set_shows_deployment_and_rereconciliation_progress(client):
    change = {"op": "set_refresh_rule", "table": "cmdb_ci_netgear", "element": "Network", "payload": {"effective_days": 6}}
    with _client(("evren_schema_designer",), "dagitim-tasarimci") as designer, \
            _client(("evren_schema_approver",), "dagitim-onaylayan") as approver:
        sid = _publish(designer, approver, "Ağ tazelik dağıtım sınaması", [change])
        d = designer.get(f"/api/v1/schema/change-sets/{sid}").json()
        assert d["deploy"]["state"] == "pending" and "dağıtım bekleniyor" in d["deploy"]["label"]
        name = d["artifact_name"]
        # Dağıtım: uzlaştırıcı dosyayı uygular ve yeniden uzlaştırma işi açar (burada uzlaştırıcının yazacağı satırlar)
        with psycopg.connect() as conn:
            conn.execute("INSERT INTO meta.applied_change_file (name) VALUES (%s)", (name,))
            rid = conn.execute("""INSERT INTO meta.rule_rollout (classes, change_files, total, done)
                                  VALUES ('{cmdb_ci_netgear}', %s, 40, 15) RETURNING sys_id""", ([name],)).fetchone()[0]
        d = designer.get(f"/api/v1/schema/change-sets/{sid}").json()
        assert d["deploy"]["state"] == "running" and "15/40 CI" in d["deploy"]["label"] and d["deploy"]["deployed_at"]
        listed = next(i for i in designer.get("/api/v1/schema/change-sets").json()["items"] if i["id"] == sid)
        assert listed["deploy"]["state"] == "running"
        impact = designer.get("/api/v1/rules/impact").json()["rollouts"]
        assert any(r["status"] == "running" and name in r["change_files"] for r in impact)
        with psycopg.connect() as conn:
            conn.execute("""UPDATE meta.rule_rollout SET done = 40, changed = 3, status = 'done', finished_at = now()
                             WHERE sys_id = %s""", (rid,))
        d = designer.get(f"/api/v1/schema/change-sets/{sid}").json()
        assert d["deploy"]["state"] == "done" and "40 CI yeniden uzlaştırıldı, 3 CI'da değer değişti" in d["deploy"]["label"]
        # Geri alma: bu deneme setinin etkisi kaldırılır (ortak veritabanı)
        back = _revert(designer, sid).json()["id"]
        designer.post(f"/api/v1/schema/change-sets/{back}/submit", headers=CSRF, json={})
        approver.post(f"/api/v1/schema/change-sets/{back}/approve", headers=CSRF, json={"note": "Sınama: geri alma onayı"})
        assert approver.post(f"/api/v1/schema/change-sets/{back}/publish", headers=CSRF, json={}).status_code == 200
