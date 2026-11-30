"""CMDB sağlığından ayrıntıya iniş (S1.7, F1-09, ADR-0055): ``/api/v1/ci?scope=`` mükerrer adayı, kopuk başvuru ve
geçersiz sahiplik onayı; pano ile aynı SQL üreteçleri. Okuma yetkisi olmayan sınıfın CI'ı listede görünmez; bilinmeyen
kapsam 400. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

from .conftest import make_client


def owner():
    return psycopg.connect(autocommit=True)


def _names(client, scope: str, tag: str) -> list[str]:
    r = client.get("/api/v1/ci", params={"scope": scope, "q": tag, "limit": 100})
    assert r.status_code == 200, r.text
    return sorted(i["name"] for i in r.json()["items"])


def test_health_scopes_list_the_same_cis_the_dashboard_counts_and_respect_class_permissions():
    tag = f"hsc{uuid.uuid4().hex[:6]}"
    ghost = uuid.uuid4().hex
    role = f"saglik_okur_{tag}"
    with owner() as o:
        ids = {}
        for key, cls in (("lin-a", "cmdb_ci_linux_server"), ("lin-b", "cmdb_ci_linux_server"),
                         ("win-a", "cmdb_ci_win_server"), ("win-b", "cmdb_ci_win_server")):
            ids[key] = o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for) VALUES (%s, %s, 'Production') "
                                 "RETURNING sys_id", (cls, f"{tag}-{key}")).fetchone()[0]
        for pair, ktype in ((("lin-a", "lin-b"), "serial"), (("win-a", "win-b"), "uuid")):
            for k in pair:
                o.execute("INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family) "
                          "VALUES (%s, 'cmdb_ci_server', 'cmdb_ci_hardware')", (ids[k],))
                o.execute("INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id) "
                          "VALUES (%s, 'cmdb_ci_hardware', %s, %s)", (ktype, f"K{tag}{pair[0]}", ids[k]))
        o.execute("UPDATE cmdb.cmdb_ci SET support_group = %s WHERE sys_id = %s", (ghost, ids["lin-a"]))
        o.execute("UPDATE cmdb.cmdb_ci SET class_attributes = %s WHERE sys_id = %s",
                  (Jsonb({"os": "Windows"}), ids["win-a"]))
        # Windows sunucularını okuyamayan rol (alt sınıfta ret)
        o.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, role))
        o.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect)
                     VALUES (%s, 'cmdb_ci', 'read', 'internal', 'allow'), (%s, 'cmdb_ci_win_server', 'read', 'internal',
                             'deny')""", (role, role))
    with make_client(("evren_reader",), "saglik-okur") as c:
        assert _names(c, "mukerrer-adayi", tag) == [f"{tag}-{k}" for k in ("lin-a", "lin-b", "win-a", "win-b")]
        assert _names(c, "kopuk-referans", tag) == [f"{tag}-lin-a"]
        # Üretimdeki sunucu sahiplik onayı kapsamında; onayı yok → geçersiz
        assert f"{tag}-lin-b" in _names(c, "onay-gecersiz", tag)
        r = c.get("/api/v1/ci", params={"scope": "uydurma"})
        assert r.status_code == 400 and "mukerrer-adayi" in r.json()["error"]["details"][0]["izinli"]
    with make_client((role,), "saglik-kisitli") as c:
        assert _names(c, "mukerrer-adayi", tag) == [f"{tag}-lin-a", f"{tag}-lin-b"]
