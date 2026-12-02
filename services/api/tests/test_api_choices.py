"""Seçim listelerinin panelden yönetimi (C1.8b, F1-41, ADR-0090): liste dışı değerler, etki provası, değişiklik setiyle
yayın ve kullanımdan kaldırılan değerin elle seçilememesi. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client


def _ci(conn, name, category, subcategory):
    return conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, category, subcategory)
                           VALUES ('cmdb_ci_linux_server', %s, %s, %s) RETURNING sys_id""",
                        (name, category, subcategory)).fetchone()[0]


@pytest.fixture
def unlisted_cis():
    tag = uuid.uuid4().hex[:6]
    raw = f"Sunucu-{tag}"
    with psycopg.connect(autocommit=True) as conn:
        ids = [_ci(conn, f"sec-{tag}-1", "Hardware", raw), _ci(conn, f"sec-{tag}-2", "Hardware", raw),
               _ci(conn, f"sec-{tag}-3", "Hardware", "computer")]
    yield raw, ids
    with psycopg.connect(autocommit=True) as conn:  # emekli: sonraki sayımlara girmez (CI silinmez)
        conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = ANY(%s::bpchar[])", (ids,))


def test_unlisted_values_are_counted_with_parent_and_suggestion(unlisted_cis):
    raw, _ids = unlisted_cis
    with make_client(("evren_reader",), "secim-okuyucu") as reader:
        body = reader.get("/api/v1/choices/cmdb_ci/subcategory/unlisted").json()
    assert body["depends_on"] == "category" and body["label"] == "Alt kategori"
    row = next(v for v in body["values"] if v["value"] == raw)
    assert row["count"] == 2 and row["parent"] == "Hardware" and row["suggestion"] is None
    lower = next(v for v in body["values"] if v["value"] == "computer")
    assert lower["suggestion"] == "Computer" and lower["suggestion_label"] == "Bilgisayar"  # yazım farkı önerilir
    assert all(v["value"] != "Computer" for v in body["values"])  # listedeki değer liste dışı sayılmaz
    with make_client(("evren_reader",), "secim-okuyucu") as reader:
        assert reader.get("/api/v1/choices/cmdb_ci/name/unlisted").status_code == 404
        assert reader.get("/api/v1/choices/cmdb_ci_yok/category/unlisted").status_code == 404


def test_choice_changes_preview_counts_and_publish_through_four_eyes(unlisted_cis):
    raw, _ids = unlisted_cis
    changes = [{"op": "modify_choice", "table": "cmdb_ci", "element": "subcategory",
                "payload": {"value": "Computer", "aliases": [raw]}},
               {"op": "modify_choice", "table": "cmdb_ci", "element": "used_for",
                "payload": {"value": "Training", "label_tr": "Eğitim ortamı", "inactive": True}},
               {"op": "add_choice", "table": "cmdb_ci", "element": "subcategory",
                "payload": {"value": f"Rack-{raw[-6:]}", "label_tr": "Kabin", "dependent_value": "Hardware"}}]
    with make_client(("evren_reader", "evren_schema_designer"), "secim-tasarimci") as designer, \
            make_client(("evren_reader", "evren_schema_approver"), "secim-onaylayan") as approver:
        res = designer.post("/api/v1/schema/change-sets/validate", headers=CSRF, json={"changes": changes}).json()
        assert res["ok"], res
        alias, retire, add = res["impact"]
        assert alias["mapped_ci_count"] == 2 and any("\"Computer\" olur" in n for n in alias["notes"])
        assert any("kayıtlarda kalır, yeni seçimde sunulmaz" in n for n in retire["notes"])
        assert any("kod (ServiceNow'da saklanan değer) aynı kalır" in n for n in retire["notes"])
        assert add["ci_count"] == 0 and "Yeni değer" in add["notes"][0]
        bad = designer.post("/api/v1/schema/change-sets/validate", headers=CSRF, json={"changes": [
            {"op": "modify_choice", "table": "cmdb_ci", "element": "used_for",
             "payload": {"value": "Training", "new_value": "Egitim"}}]}).json()
        assert bad["ok"] is False and any("kod ve üst değer değiştirilemez" in e for e in bad["errors"])
        r = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Alt kategori eşlemesi", "changes": changes, "idempotency_key": f"t-{uuid.uuid4()}"})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        assert designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={}).status_code == 200
        assert designer.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF,
                             json={}).status_code == 403  # hazırlayan onaylayamaz
        assert approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF, json={}).status_code == 200
        pub = approver.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF, json={})
        assert pub.status_code == 200, pub.text
        art = approver.get(f"/api/v1/schema/change-sets/{sid}/artifact").text
        assert "modify_choice" in art and raw in art and "inactive: true" in art
        ops = [o["op"] for o in designer.get("/api/v1/schema/catalog").json()["operations"]]
        assert "add_choice" in ops and "modify_choice" not in ops  # değer düzenleme Veri modeli'nden


def test_deactivated_value_is_offered_only_as_current_and_cannot_be_chosen():
    from evren_api.config import REPO_ROOT
    from evren_api.editing import EditPolicy
    from evren_core.changeset import Change, apply_changes
    from evren_core.metadata import load_metadata

    md = apply_changes(load_metadata(REPO_ROOT / "metadata"),
                       [Change("modify_choice", "cmdb_ci", "used_for", {"value": "Training", "inactive": True})])
    policy = EditPolicy(md)
    spec = policy._all("cmdb_ci_linux_server")["used_for"]
    opts = {o["value"]: o for o in spec.as_json()["choices"]}
    assert opts["Training"].get("inactive") is True and "inactive" not in opts["Production"]
    with pytest.raises(ValueError, match="Kullanımdan kaldırılmış değer"):
        policy._coerce(None, spec, "Training")
    assert policy._coerce(None, spec, "Production") == "Production"


def test_published_choice_change_can_be_reverted_through_four_eyes():
    """Seçim değerinin değişikliği geri alınır (K1.4 deseni): tersi yayında saklanır, geri alma yine dört gözdür."""
    change = {"op": "modify_choice", "table": "cmdb_ci", "element": "used_for",
              "payload": {"value": "Demonstration", "label_tr": f"Gösterim {uuid.uuid4().hex[:4]}", "sequence": 1}}
    with make_client(("evren_reader", "evren_schema_designer"), "secim-tasarimci") as designer, \
            make_client(("evren_reader", "evren_schema_approver"), "secim-onaylayan") as approver:
        def publish(sid):
            assert designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={}).status_code == 200
            assert approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF, json={}).status_code == 200
            assert approver.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF, json={}).status_code == 200

        r = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": "Gösterim etiketi", "changes": [change], "idempotency_key": f"t-{uuid.uuid4()}"})
        sid = r.json()["id"]
        publish(sid)
        rv = designer.post(f"/api/v1/schema/change-sets/{sid}/revert", headers=CSRF,
                           json={"idempotency_key": f"rv-{uuid.uuid4().hex[:12]}"})
        assert rv.status_code == 201, rv.text
        back = designer.get(f"/api/v1/schema/change-sets/{rv.json()['id']}").json()
        payload = back["changes"][0]["payload"]
        assert back["changes"][0]["op"] == "modify_choice" and payload["value"] == "Demonstration"
        assert payload["label_tr"] != change["payload"]["label_tr"] and payload["sequence"] != 1
        publish(rv.json()["id"])  # sınamanın etkisi kalmaz
