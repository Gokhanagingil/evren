"""Kural merkezi (K1.1, ADR-0047): kural aileleri ve son N günde her kuralın ne yaptığı (yalnızca sayı)."""
from __future__ import annotations

import psycopg

from .conftest import make_client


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
