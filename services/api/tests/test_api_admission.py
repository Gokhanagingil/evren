"""CMDB'ye alınmayanlar ve alma politikasının provası (V1, F1-50, ADR-0103).

Kural başına sayı CMDB okuyan herkese, kayıt listesi (kaynak, ad, neden) bağlayıcıları gören role açılır. Politikadan
kaldırılmış kuralın bekleyen kayıtları da görünür (yeniden değerlendirilene dek). Prova yazmaz: kural kapanırsa
bekleyenlerin alınacağını, kural açılırsa CI'ı olup kurala uyan kayıtların CI'ına dokunulmayacağını söyler. Politika
paneli kaynak rolünü seçim listesi olarak verir. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client

CLS = "cmdb_ci_linux_server"


@pytest.fixture(scope="module")
def held():
    tag = uuid.uuid4().hex[:6]
    keys = {"tmp": f"adm-{tag}-tmp", "eski": f"adm-{tag}-eski", "ci": f"adm-{tag}-ci"}
    ci = uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        for k, key in keys.items():
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                               attributes)
                            VALUES ('vCenter', %s, %s, 'x', now(), jsonb_build_object('name', %s::text))""",
                         (key, CLS, f"tmp-{tag}-{k}"))
        conn.execute("""INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action,
                                                            reason)
                        VALUES ('vCenter', %s, %s, 'gecici-sunucu', 'Geçici sunucu adı', 'exclude', 'Deneme amaçlı'),
                               ('vCenter', %s, %s, 'eski-kural', 'Eski kural', 'exclude', 'Kaldırılan kural')""",
                     (keys["tmp"], CLS, keys["eski"], CLS))
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name) VALUES (%s, %s, %s)",
                     (ci, CLS, f"tmp-{tag}-ci"))
        conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                        VALUES ('vCenter', %s, %s, 'rule', 'test')""", (keys["ci"], ci))
    return {"tag": tag, **keys}


def test_counts_for_readers_and_records_for_connector_viewers(held):
    with make_client(("evren_reader",), "adm-okur") as c:
        doc = c.get("/api/v1/admission").json()
    rules = {r["id"]: r for r in doc["rules"]}
    assert rules["gecici-sunucu"]["count"] >= 1 and rules["gecici-sunucu"]["enabled"] is False
    assert rules["gecici-sunucu"]["sentence"].startswith("Sunucu sınıfındaki kayıt, Ad \"tmp-\" ile başlar")
    assert rules["eski-kural"]["removed"] is True and rules["eski-kural"]["count"] >= 1
    assert doc["items"] is None and doc["can_list"] is False  # kaynak verisi okuyucuya kapalı
    with make_client(("evren_data_steward",), "adm-sorumlu") as c:
        doc = c.get("/api/v1/admission", params={"rule": "gecici-sunucu"}).json()
        assert c.get("/api/v1/admission", params={"rule": "Kötü kural"}).status_code == 422
    mine = [i for i in doc["items"] if i["source_key"] == held["tmp"]]
    assert mine and mine[0]["name"] == f"tmp-{held['tag']}-tmp" and mine[0]["action_label"] == "Alınmaz"
    assert all(i["rule"] == "gecici-sunucu" for i in doc["items"])


def test_preview_tells_what_happens_to_held_and_existing_records(held):
    with make_client(("evren_policy_manager",), "adm-prova") as c:
        pol = c.get("/api/v1/policies/admission").json()
        section = next(s for s in pol["sections_view"] if s["id"] == "rules")
        role = next(f for f in section["form"]["add"]["fields"] if f["path"] == ["role"])
        assert role["type"] == "choice" and ["Virtualization", "Sanallaştırma platformu"] in role["options"]
        on = [{**r, "enabled": True} if r["id"] == "gecici-sunucu" else r for r in section["value"]]
        doc = c.post("/api/v1/schema/policy-preview", headers=CSRF, json={"changes": [
            {"op": "set_policy", "table": "admission", "element": "rules", "payload": {"value": on}}]}).json()
        assert doc["ok"] is True, doc
        notes = doc["dry_run"]["notes"]
        assert any("bugün bir CI'a bağlı" in n and "emekliye ayrılmaz" in n for n in notes), notes
        assert any(n.startswith("Bekletilen") for n in notes), notes  # kaldırılmış kuralın kaydı alınır
        bad = c.post("/api/v1/schema/policy-preview", headers=CSRF, json={"changes": [
            {"op": "set_policy", "table": "admission", "element": "rules",
             "payload": {"value": [{**on[0], "class": "cmdb_ci"}]}}]}).json()
        assert bad["ok"] is False and "kök sınıf" in str(bad)
