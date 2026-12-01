"""Etki analizi (U7.3, ADR-0030): yukarı (etkilenenler) ve aşağı (bağımlılıklar) yürüyüş, ilişki tipinin etki yönü,
döngü, hizmet özeti, doğrulama. Veriler sentetiktir."""
from __future__ import annotations

from .scenarios import make_service_chain


def test_server_outage_reaches_application_and_business_services(reader):
    ids = make_service_chain()
    doc = reader.get(f"/api/v1/ci/{ids['server']}/impact").json()
    up = {n["sys_id"]: n for n in doc["upstream"]["nodes"]}
    assert up[ids["app_service"]]["depth"] == 1 and up[ids["app_service"]]["phrase"] == "Bağımlı"
    assert up[ids["business_app"]]["depth"] == 2 and up[ids["business_app"]]["phrase"] == "Tüketir"
    assert up[ids["business_app"]]["via"] == ids["app_service"] and up[ids["business_app"]]["via_name"].startswith(
        "etki-hizmet-")
    assert up[ids["business_service"]]["depth"] == 2 and ids["server"] not in up  # döngü başlangıca dönmez
    # aşağı: sunucu → iş uygulaması → uygulama hizmeti; hizmet yeniden sunucuya döner, döngü kesilir
    assert doc["summary"] == {"affected_services": 3, "affected_production_services": 1, "affected": 3,
                              "dependencies": 2, "highest_criticality": None,  # zincirde kritiklik girilmemiş (A1.8)
                              "text": "Bu CI düşerse 3 hizmet veya iş uygulaması etkilenir (1 tanesi üretimde); "
                                      "etkilenen hizmetlerin iş kritikliği girilmemiş."}
    assert [n["service"] for n in doc["upstream"]["nodes"]] == [True, True, True]


def test_business_application_depends_on_service_and_server(reader):
    ids = make_service_chain()
    down = {n["sys_id"]: n["depth"] for n in
            reader.get(f"/api/v1/ci/{ids['business_app']}/impact").json()["downstream"]["nodes"]}
    assert down == {ids["app_service"]: 1, ids["server"]: 2}
    limited = reader.get(f"/api/v1/ci/{ids['business_app']}/impact", params={"depth": 1}).json()
    assert [n["sys_id"] for n in limited["downstream"]["nodes"]] == [ids["app_service"]]


def test_validation(reader):
    assert reader.get("/api/v1/ci/kisa/impact").status_code == 400
    assert reader.get(f"/api/v1/ci/{'0' * 32}/impact").status_code == 404
    assert reader.get(f"/api/v1/ci/{'0' * 32}/impact", params={"depth": 11}).status_code == 422


def test_role_reading_only_a_subclass_still_sees_impact_of_its_cis():
    """A1.8 gerilemesi: okunabilirlik artık koşullu okumayı da uygular; kök sınıfta izni olmayan, yalnız alt sınıf okuyan
    rol yine sınıf iznine göre görür (403 almaz). Hizmetler gizli kalır ve yalnız sayıyla söylenir."""
    import uuid

    import psycopg

    from .conftest import make_client

    ids = make_service_chain()
    role = f"etki_linux_{uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity)
                     VALUES (%s, 'cmdb_ci_linux_server', 'read', 'internal')""", (role,))
    with make_client((role,), "etki-linux") as c:
        r = c.get(f"/api/v1/ci/{ids['server']}/impact")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["upstream"]["nodes"] == [] and doc["upstream"]["hidden"] == 3
    assert doc["summary"]["highest_criticality"] is None and "3 CI yetkiniz dışında" in doc["summary"]["text"]
