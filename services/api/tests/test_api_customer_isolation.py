"""Müşteri yalıtımı (T1.4, F1-47, ADR-0102): Müşteri görüntüleyici rolü.

Müşteri A'nın personeli yalnız şirketi A (ya da A'nın takma adı) olan CI'ları görür. Müşteri B'nin ve sağlayıcının
CI'ları hiçbir yolda görünmez: liste, ayrıntı, dışa aktarma, müşteri listesi, arama, Table API, MCP; adı, kimliği ve
şirketi yanıtta geçmez. Bütün GET uçları taranır: yeni bir uç eklendiğinde test onu kendiliğinden kapsar. Kişinin
şirketi müşteri değilse hiç CI görmez. Müşteri rolü kurum personeli rolüyle birleşemez (görevler ayrılığı) ve izni
panelden değiştirilemez. Veriler sentetiktir.
"""
from __future__ import annotations

import json
import re
import uuid

import psycopg
import pytest
from fastapi.routing import APIRoute

from .conftest import CSRF, make_client
from .test_api_mcp import call, data

ROLE = "evren_customer_viewer"
CLS = "cmdb_ci_linux_server"


@pytest.fixture(scope="module")
def world():
    tag = f"iz{uuid.uuid4().hex[:6]}"
    ids = {k: uuid.uuid4().hex for k in ("a", "a_alias", "b", "vendor", "pa", "pb", "pv", "ci_a1", "ci_a2", "ci_b",
                                         "ci_p")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ref.core_company (sys_id, name, customer) VALUES
                        (%s, %s, true), (%s, %s, true), (%s, %s, false)""",
                     (ids["a"], f"Anadolu {tag}", ids["b"], f"Bora {tag}", ids["vendor"], f"Tedarik {tag}"))
        conn.execute("INSERT INTO ref.core_company (sys_id, name, canonical) VALUES (%s, %s, %s)",
                     (ids["a_alias"], f"Anadolu eski {tag}", ids["a"]))
        for key, company in (("pa", ids["a"]), ("pb", ids["b"]), ("pv", ids["vendor"])):
            conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, company, source) "
                         "VALUES (%s, %s, %s, %s, 'evren')", (ids[key], f"{tag}.{key}", f"Kişi {key}", company))
        for key, company in (("ci_a1", ids["a"]), ("ci_a2", ids["a_alias"]), ("ci_b", ids["b"]), ("ci_p", None)):
            conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, ip_address, owned_by)
                            VALUES (%s, %s, %s, %s, '10.250.250.7', %s)""",
                         (ids[key], CLS, f"{tag}-{key.replace('_', '-')}", company,
                          ids["pa"] if key == "ci_a1" else None))
            conn.execute("INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family) VALUES (%s, %s, 'computer')",
                         (ids[key], CLS))
            conn.execute("INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id) "
                         "VALUES ('name', 'computer', %s, %s)", (f"{tag}-ortak", ids[key]))
        # A'nın CI'ı B'nin CI'ına bağlı (ilişkide komşunun adı gizlenmeli)
        conn.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                        SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = 'Runs on::Runs'""",
                     (ids["ci_a1"], ids["ci_b"]))
    ids["tag"] = tag
    return ids


def customer(world, key="pa"):
    return make_client((ROLE,), f"{world['tag']}.{key}")


def forbidden(world) -> list[str]:
    """A'nın personelinin hiçbir yanıtta görmemesi gerekenler: B'nin ve sağlayıcının CI'ı ve B'nin şirketi."""
    return [world["ci_b"], f"{world['tag']}-ci-b", world["ci_p"], f"{world['tag']}-ci-p", f"Bora {world['tag']}",
            world["b"]]


def test_customer_sees_only_own_company_including_alias(world):
    tag = world["tag"]
    own = {f"{tag}-ci-a1", f"{tag}-ci-a2"}
    with customer(world) as c:
        assert {i["name"] for i in c.get("/api/v1/ci", params={"q": tag}).json()["items"]} == own
        assert c.get(f"/api/v1/ci/{world['ci_a1']}").status_code == 200
        assert c.get(f"/api/v1/ci/{world['ci_b']}").status_code in (403, 404)
        assert c.get(f"/api/v1/ci/{world['ci_p']}").status_code in (403, 404)
        rels = c.get(f"/api/v1/ci/{world['ci_a1']}").json()["relations"]
        assert all(r.get("hidden") for r in rels if r["target"] == world["ci_b"])
        assert c.get("/api/v1/ci/customers").json() == {
            "customers": [{"sys_id": world["a"], "name": f"Anadolu {tag}", "count": 2}], "provider": 0}
        export = c.get("/api/v1/ci/export", params={"q": tag})
        assert export.status_code == 200 and set(re.findall(rf"{tag}-ci-\w+", export.text)) == own
        res = c.get("/api/now/table/cmdb_ci", params={"sysparm_query": f"nameSTARTSWITH{tag}"}).json()["result"]
        assert {x["name"] for x in res} == own
        assert c.get(f"/api/now/table/cmdb_ci/{world['ci_b']}").status_code == 404
        assert {i["name"] for i in c.get("/api/v1/search", params={"q": tag}).json()["items"]} == own
        assert {h["name"] for h in data(call(c, "search_ci", {"query": tag}))["items"]} == own
        assert call(c, "get_ci", {"sys_id": world["ci_b"]})["isError"] is True


def test_customer_of_a_non_customer_company_sees_nothing(world):
    with customer(world, "pv") as c:
        assert c.get("/api/v1/ci", params={"q": world["tag"]}).json()["items"] == []
        assert c.get("/api/v1/ci/customers").json() == {"customers": [], "provider": 0}


def _get_routes(app) -> list[str]:
    out: list[str] = []

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                if "GET" in r.methods:
                    out.append(r.path)
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes)
    walk(app.routes)
    return sorted(set(out))


def _fill(path: str, world) -> str | None:
    """Yol değişkenlerini doldurur: CI kimliği yerine B'nin CI'ı (erişememeli), tablo yerine cmdb_ci. Başka değişkenli
    uç (ör. numara, ad) bu taramada atlanır; kendi testleri vardır."""
    values = {"sys_id": world["ci_b"], "ci": world["ci_b"], "id": world["ci_b"], "ci_id": world["ci_b"],
              "table": "cmdb_ci", "sys_id_or_number": world["ci_b"]}

    def sub(m: re.Match[str]) -> str:
        name = m.group(1).split(":")[0]
        if name not in values:
            raise KeyError(name)
        return values[name]
    try:
        return re.sub(r"\{([^}]+)\}", sub, path)
    except KeyError:
        return None


def test_every_get_route_hides_other_customers_and_provider(world):
    """Bütün GET uçları: yanıtta B'nin ya da sağlayıcının CI'ı, adı, kimliği ve B'nin şirketi geçmez (sayı olarak da:
    ad ve kimlik geçmediği gibi müşteri listesi ve sayımlar yalnız görülebilen CI'lardan). Yol değişkeni olarak B'nin CI
    kimliği verilen uçta kimliğin yanıtta yinelenmesi sızıntı değildir (çağıran onu zaten verdi); adı ve şirketi geçmez."""
    tag = world["tag"]
    leaks: list[str] = []
    with customer(world) as c:
        for path in _get_routes(c.app):
            if path.startswith(("/auth", "/{path")) or path in ("/healthz", "/readyz", "/metrics"):
                continue
            url = _fill(path, world)
            if url is None:
                continue
            r = c.get(url, params={"q": tag, "query": tag})
            body = r.text
            hidden = forbidden(world)
            if "{" in path:  # çağıranın verdiği kimliğin yinelenmesi sızıntı sayılmaz
                hidden = [h for h in hidden if h != world["ci_b"]]
            for needle in hidden:
                if needle in body:
                    leaks.append(f"{path} ({r.status_code}): {needle[:20]}")
    assert leaks == [], leaks


def test_customer_role_cannot_be_combined_with_staff_roles(world):
    with make_client((ROLE, "evren_reader"), f"{world['tag']}.pa") as c:
        r = c.get("/api/v1/ci", params={"q": world["tag"]})
        assert r.status_code == 403 and r.json()["error"]["code"] == "gorevler_ayriligi"
        assert any("Müşteri rolü" in d["kural"] for d in r.json()["error"]["details"]), r.json()
    # Rol verirken de: personel rolü olan kişiye müşteri rolü verilemez
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
                     "VALUES ('user', %s, 'evren_reader', 'test', 'sınama')", (f"{world['tag']}.pb",))
    with make_client(("evren_iam_admin", "evren_reader"), f"{world['tag']}.yonetici") as admin:
        r = admin.post("/api/v1/iam/grants", headers=CSRF, json={
            "principal_type": "user", "target": world["pb"], "role": ROLE,
            "justification": "Müşteri personeli olarak eklendi", "idempotency_key": f"t14-{uuid.uuid4().hex}"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "gorevler_ayriligi", r.text


def test_customer_role_permission_is_not_editable_from_the_panel(world):
    with make_client(("evren_iam_admin", "evren_reader"), f"{world['tag']}.yonetici2") as admin:
        roles = admin.get("/api/v1/iam/roles").json()
        role = next(r for r in roles["roles"] if r["name"] == ROLE)
        assert role["customer"] is True
        perm = next(p for p in role["permissions"] if p["resource"] == "cmdb_ci" and p["operation"] == "read")
        assert perm["condition_editable"] is False and "müşteri rolünün" in perm["condition_blocked"]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_api")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE iam.permission SET condition = %s WHERE role = %s",
                         (json.dumps({"field": "company", "op": "not_empty"}), ROLE))


def test_customer_reaches_only_the_allowlisted_endpoints(world):
    """İzin listesi: müşteri rolü kurum içi uçlara (belgeler, politikalar, kaynaklar, kuyruk, yönetim, denetim, öteki
    tablolar) erişemez; yeni eklenen uç da kendiliğinden kapalıdır. Kurum içi paylaşılan liste görünümü görünmez."""
    with make_client(("evren_reader", "evren_config_manager"), f"{world['tag']}.personel") as staff:
        r = staff.post("/api/v1/list-views", headers=CSRF, json={
            "name": f"İç görünüm {world['tag']}", "shared": True, "definition": {"query": f"nameSTARTSWITH{world['tag']}"}})
        assert r.status_code == 201, r.text
    with customer(world) as c:
        for url in ("/api/v1/docs", "/api/v1/policies", "/api/v1/sources", "/api/v1/match-queue", "/api/v1/audit/events",
                    "/api/v1/admin/readiness", "/api/v1/ai/governance", "/api/v1/lifecycle", "/api/v1/tasks",
                    f"/api/v1/ci/{world['ci_a1']}/impact", f"/api/v1/ci/{world['ci_a1']}/timeline"):
            r = c.get(url)
            assert r.status_code == 403 and r.json()["error"]["code"] == "musteri_kapsami_disi", (url, r.text)
        for table in ("sys_user", "core_company", "cmdb_rel_ci"):
            assert c.get(f"/api/now/table/{table}").status_code in (403, 404), table
        assert c.post("/api/v1/ci", headers=CSRF, json={}).status_code == 403
        assert all(not v["shared"] for v in c.get("/api/v1/list-views").json()["items"])
        mine = c.post("/api/v1/list-views", headers=CSRF, json={"name": f"Benim {world['tag']}", "definition": {}})
        assert mine.status_code == 201 and mine.json()["mine"] is True
