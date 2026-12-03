"""Role göre başlangıç (X1, F1-53, ADR-0105): CI listesinde "sorumlu olduğum CI'lar" kapsamı (``scope=benim``).

* Sorumlu alanları sahiplik onayıyla aynıdır (varsayılan sahibi ya da yöneteni); destek grubu üyeliği sayılmaz.
* Kurum dizininde eşlenmemiş oturum boş liste alır (başkasının CI'ı görünmez).
* Kapsam okuma yetkisinin üstüne eklenir: koşullu okuma yetkisi daraltır, genişletmez. Dışa aktarma aynı süzgeç.

Veriler sentetiktir.
"""
from __future__ import annotations

import csv
import io
import uuid

import psycopg
import pytest

from .conftest import make_client


@pytest.fixture(scope="module")
def world():
    tag = f"x1{uuid.uuid4().hex[:6]}"
    ids = {k: uuid.uuid4().hex for k in ("me", "other", "group", "owned", "managed", "foreign", "group_ci")}
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (ids["group"], f"{tag} ekip"))
        for key in ("me", "other"):
            o.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s)",
                      (ids[key], f"{tag}.{key}", f"X1 {key}"))
        o.execute("""INSERT INTO ref.sys_user_grmember ("group", "user") VALUES (%s, %s)""", (ids["group"], ids["me"]))
        rows = [("owned", ids["me"], None, None), ("managed", None, ids["me"], None),
                ("foreign", ids["other"], None, None), ("group_ci", None, None, ids["group"])]
        for key, owned_by, managed_by, group in rows:
            o.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, owned_by, managed_by, support_group,
                                                   operational_status)
                         VALUES (%s, 'cmdb_ci_linux_server', %s, %s, %s, %s, 1)""",
                      (ids[key], f"{tag}-{key}", owned_by, managed_by, group))
    yield tag, ids
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = ANY(%s)",
                  ([ids[k] for k in ("owned", "managed", "foreign", "group_ci")],))


def _names(res) -> set[str]:
    return {i["name"] for i in res.json()["items"]}


def test_my_cis_are_owned_or_managed_by_the_session_user(world):
    tag, _ids = world
    with make_client(("evren_reader",), f"{tag}.me") as c:
        res = c.get("/api/v1/ci", params={"scope": "benim", "q": tag, "limit": 50})
        assert res.status_code == 200
        # Destek grubu üyeliği sorumluluk sayılmaz; başkasının CI'ı gelmez
        assert _names(res) == {f"{tag}-owned", f"{tag}-managed"}
        assert res.json()["count"] == 2
        # Kapsamsız listede dördü de görünür: kapsam yalnız daraltır
        assert len(_names(c.get("/api/v1/ci", params={"q": tag, "limit": 50}))) == 4
        # Dışa aktarma aynı süzgeç
        export = c.get("/api/v1/ci/export", params={"scope": "benim", "q": tag})
        assert export.status_code == 200
        rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig")), delimiter=";"))
        assert len(rows) == 3
        assert {f"{tag}-managed", f"{tag}-owned"} <= {cell for r in rows[1:] for cell in r}
    with make_client(("evren_reader",), f"{tag}.other") as c:
        assert _names(c.get("/api/v1/ci", params={"scope": "benim", "q": tag})) == {f"{tag}-foreign"}


def test_unmapped_session_gets_an_empty_list_and_unknown_scope_names_the_new_one(world):
    tag, _ids = world
    with make_client(("evren_reader",), f"{tag}.yok") as c:
        res = c.get("/api/v1/ci", params={"scope": "benim", "q": tag})
        assert res.status_code == 200 and res.json()["items"] == [] and res.json()["count"] == 0
        bad = c.get("/api/v1/ci", params={"scope": "bilinmeyen-kapsam"})
        assert bad.status_code == 400
        assert "benim" in bad.json()["error"]["details"][0]["izinli"]
