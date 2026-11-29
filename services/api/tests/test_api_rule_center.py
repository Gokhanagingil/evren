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
                                                     "Monitoring": 500, "ITSM": 600, "Manual": 900}}}


# Ad ve ağ kimliğinde ITSM'yi öne almak: demo verisinde onlarca CI'da kaynak değişir (yüksek etki)
NAMES_ITSM = {"op": "set_reconciliation_rule", "table": "cmdb_ci_computer",
              "payload": {"attributes": ["name", "fqdn", "dns_domain", "ip_address", "mac_address", "host_name"],
                          "priorities": {"ITSM": 50, "Discovery": 100, "Virtualization": 150, "EndpointSecurity": 200,
                                         "Monitoring": 300, "Manual": 900}}}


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
        dep = designer.post("/api/v1/schema/rule-preview", headers=CSRF, json={"changes": [
            {"op": "set_identification_rule", "table": "cmdb_ci_appl",
             "payload": {"entries": [{"priority": 100, "attributes": ["name"]}]}}]}).json()
        assert dep["ok"] is False and any("bağımlı kural" in e for e in dep["errors"])
    with psycopg.connect() as conn:  # prova hiçbir şey yazmaz
        after = conn.execute("SELECT (SELECT count(*) FROM ingest.identity_link), (SELECT count(*) FROM ingest.identity_key), "
                             "(SELECT count(*) FROM ingest.match_candidate)").fetchone()
    assert before == after
    rules = client.get("/api/v1/rules").json()["identification"]
    hw = next(r for r in rules if r["applies_to"] == "cmdb_ci_hardware")
    assert {"serial_number", "name", "ip_address"} <= {a["name"] for a in hw["attribute_options"]}
    assert next(r for r in rules if r["applies_to"] == "cmdb_ci_appl")["attribute_options"] == []
