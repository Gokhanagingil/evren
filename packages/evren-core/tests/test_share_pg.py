"""Veri paylaşımı ``share_v1`` uçtan uca (P2, ADR-0108) — gerçek PostgreSQL ve gerçek postgres_fdw.

Paylaşılan test veritabanında etiketli sentetik CI'lar ve şirketler açılır; tüketiciler ``evren_core.share.apply`` ile
(sahip rolüyle) kurulur. Roller kümede ortaktır: adlar etiketlidir ve test sonunda kaldırılır. FDW sınaması aynı kümede
ikinci bir veritabanı açar, ``postgres_fdw`` ile Evren'in şemasını içe aktarır ve tüketici gibi okur; tüketici rolünün
parolası yalnız bu sınama için rastgele üretilir (üretimde rol parolasızdır, sertifikayla bağlanır).
"""
from __future__ import annotations

import os
import secrets
import uuid
from datetime import date
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from evren_core import share
from evren_core.metadata import load_metadata

pytestmark = pytest.mark.skipif(not os.environ.get("EVREN_TEST_PG"), reason="EVREN_TEST_PG=1 gerekli")

REPO = Path(__file__).resolve().parents[3]
TAG = uuid.uuid4().hex[:8]
PREFIX = f"sh{TAG}-"
DEPENDS = "a1b8d521e833a8497bb28dd9adca06b8"  # Depends on::Used by (tohum)

#: Sözleşme v1: sütun kaldırılamaz, adı ve tipi değişemez (eklemeye izin var; belgeye ve buraya da eklenir).
FROZEN = {
    "ci": "sys_id:text name:text sys_class_name:text class_label:text short_description:text operational_status:smallint "
          "operational_status_label:text install_status:smallint install_status_label:text life_cycle_stage:text "
          "life_cycle_stage_status:text retired:boolean duplicate_of:text company:text company_name:text customer:text "
          "customer_name:text location:text location_name:text department:text department_name:text owned_by:text "
          "owned_by_name:text owned_by_entra_id:uuid managed_by:text managed_by_name:text managed_by_entra_id:uuid "
          "support_group:text support_group_name:text support_group_entra_id:uuid assignment_group:text "
          "assignment_group_name:text assignment_group_entra_id:uuid manufacturer:text manufacturer_name:text "
          "ip_address:text fqdn:text dns_domain:text serial_number:text asset_tag:text os:text os_version:text "
          "busines_criticality:text business_criticality:text used_for:text category:text subcategory:text "
          "first_discovered:timestamp_with_time_zone last_discovered:timestamp_with_time_zone "
          "sys_created_on:timestamp_with_time_zone sys_updated_on:timestamp_with_time_zone",
    "ci_support": "sys_id:text os:text os_version:text os_name:text os_family:text os_end_of_support:date "
                  "end_of_support:date support_status:text computed_at:timestamp_with_time_zone",
    "ci_redirect": "from_sys_id:text to_sys_id:text hops:integer",
    "ci_relation": "sys_id:text parent:text child:text type:text type_name:text parent_descriptor:text "
                   "child_descriptor:text sys_updated_on:timestamp_with_time_zone",
    "ci_class": "name:text label:text label_tr:text super_class:text is_abstract:boolean",
    "choice": "name:text element:text value:text label:text label_tr:text sequence:integer inactive:boolean "
              "dependent_value:text",
    "consumer": "name:text description:text classes:text[] include_provider:boolean customers:text[] "
                "include_retired:boolean contract_version:text support_computed_at:timestamp_with_time_zone",
    "contract": "view_name:text view_description:text position:integer column_name:text data_type:text description:text",
}


def _sid() -> str:
    return uuid.uuid4().hex


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(autocommit=True) as c:
        yield c


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


@pytest.fixture(scope="module")
def world(conn):
    """Sağlayıcı şirketi, müşteri (kanonik) ve onun eski adı; sunucular, uygulama, emekli ve mükerrer zinciri."""
    w = {k: _sid() for k in ("provider", "cust", "alias", "srv1", "srv2", "srv3", "srv4", "app", "d1", "d2")}
    conn.execute("INSERT INTO ref.core_company (sys_id, name, source) VALUES (%s, %s, 'evren')",
                 (w["provider"], f"Sağlayıcı {TAG}"))
    conn.execute("INSERT INTO ref.core_company (sys_id, name, customer, source) VALUES (%s, %s, true, 'evren')",
                 (w["cust"], f"Müşteri {TAG}"))
    conn.execute("INSERT INTO ref.core_company (sys_id, name, canonical, source) VALUES (%s, %s, %s, 'evren')",
                 (w["alias"], f"Eski Ad {TAG}", w["cust"]))
    rows = [
        ("srv1", "cmdb_ci_win_server", "provider", None, {"os": "Windows Server 2012 R2"}),
        ("srv2", "cmdb_ci_linux_server", "alias", None, {"os": "Red Hat Enterprise Linux", "os_version": "8.6"}),
        ("srv3", "cmdb_ci_win_server", "provider", 7, {"os": "Windows Server 2016"}),          # emekli
        ("srv4", "cmdb_ci_win_server", "provider", None, {"os": "Windows Server 2016"}),
        ("app", "cmdb_ci_appl", "provider", None, {}),
        ("d1", "cmdb_ci_win_server", "provider", 7, {}),
        ("d2", "cmdb_ci_win_server", "provider", 7, {}),
    ]
    for key, cls, company, install, attrs in rows:
        # IP yok: ortak veritabanında başka testin kimlik çözümlemesiyle eşleşmesin (ad etiketli, sonda silinir)
        conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, install_status, operational_status,
                                                 class_attributes)
                        VALUES (%s, %s, %s, %s, %s, 1, %s)""",
                     (w[key], cls, PREFIX + key, w[company], install, psycopg.types.json.Jsonb(attrs)))
    conn.execute("UPDATE cmdb.cmdb_ci SET duplicate_of = %s WHERE sys_id = %s", (w["d2"], w["d1"]))
    conn.execute("UPDATE cmdb.cmdb_ci SET duplicate_of = %s WHERE sys_id = %s", (w["srv1"], w["d2"]))
    for child in ("srv1", "srv2"):
        conn.execute("INSERT INTO cmdb.cmdb_rel_ci (sys_id, parent, child, type) VALUES (%s, %s, %s, %s)",
                     (_sid(), w["app"], w[child], DEPENDS))
    yield w
    # Ortak test veritabanı: sonra koşan testler (ör. uzlaştırıcının bağımlı CI sayımı) bu verileri görmesin
    cis = [w[k] for k in ("srv1", "srv2", "srv3", "srv4", "app", "d1", "d2")]
    with conn.transaction():
        conn.execute("DELETE FROM cmdb.cmdb_rel_ci WHERE parent = ANY(%s::bpchar[]) OR child = ANY(%s::bpchar[])", (cis, cis))
        conn.execute("DELETE FROM gov.ci_support WHERE sys_id = ANY(%s::bpchar[])", (cis,))
        conn.execute("DELETE FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])", (cis,))
        conn.execute("DELETE FROM ref.core_company WHERE sys_id = ANY(%s::bpchar[])",
                     ([w["alias"], w["cust"], w["provider"]],))


@pytest.fixture(scope="module")
def consumers(conn, world):
    """Üç tüketici: her şey; yalnız sağlayıcının sunucuları (emekli hariç); yalnız müşterinin CI'ları (adıyla)."""
    cons = [
        share.Consumer(name=f"all{TAG}", description="Sınama: her şey"),
        share.Consumer(name=f"srv{TAG}", description="Sınama: sunucular", classes=("cmdb_ci_server",),
                       customers=(), include_retired=False),
        share.Consumer(name=f"cus{TAG}", description="Sınama: müşteri", include_provider=False,
                       customers=(f"Müşteri {TAG}",)),
        share.Consumer(name=f"off{TAG}", description="Sınama: kapatılacak"),
    ]
    steps = share.apply(conn, cons, "sinama")
    assert {s.kind for s in steps if s.consumer.endswith(TAG)} == {"create"}
    yield {c.name[:3]: c for c in cons}
    with conn.transaction():
        for c in cons:
            conn.execute("DELETE FROM meta.share_consumer WHERE role_name = %s", (c.role,))
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(c.role)))


def as_role(conn, role: str, query: str, params=()):
    with conn.transaction():
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        return conn.execute(query, params).fetchall()


def names(conn, role: str, view: str = "ci") -> set[str]:
    return {r[0].removeprefix(PREFIX) for r in as_role(conn, role, f"SELECT name FROM share_v1.{view} WHERE name LIKE %s",  # nosec B608 - görünüm adı sabit
                                                      (PREFIX + "%",))}


def test_contract_is_frozen_documented_and_uses_builtin_types(conn):
    rows = conn.execute("SELECT view_name, column_name, data_type, description, view_description "
                        "FROM share_v1.contract ORDER BY view_name, position").fetchall()
    got: dict[str, dict[str, str]] = {}
    for view, col, typ, desc, vdesc in rows:
        got.setdefault(view, {})[col] = typ
        assert desc and vdesc, f"{view}.{col} açıklamasız"
        assert typ in share.ALLOWED_TYPES, f"{view}.{col}: {typ} (tüketicide olmayan tip)"
    assert set(got) == set(share.VIEWS)
    for view, spec in FROZEN.items():
        for item in spec.split():
            col, typ = item.split(":")
            assert got[view].get(col) == typ.replace("_", " "), f"sözleşme kırıldı: {view}.{col}"


def test_consumer_role_reads_only_share_v1_and_cannot_write(conn, consumers):
    role = consumers["all"].role
    leaks = conn.execute(
        """SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'v', 'm', 'p', 'f') AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'share_v1')
              AND has_table_privilege(%s, c.oid, 'SELECT')""", (role,)).fetchall()
    assert leaks == []
    schemas = conn.execute(
        """SELECT nspname FROM pg_namespace WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'share_v1')
              AND nspname NOT LIKE 'pg_%%' AND has_schema_privilege(%s, oid, 'USAGE')""", (role,)).fetchall()
    assert schemas == []
    writable = conn.execute(
        """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'share_v1'
            WHERE has_table_privilege(%s, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')""", (role,)).fetchall()
    assert writable == []
    for stmt in ("DELETE FROM share_v1.ci_class", "INSERT INTO share_v1.choice (name) VALUES ('x')",
                 "SELECT count(*) FROM cmdb.cmdb_ci", "SELECT count(*) FROM cmdb.ci_security_posture",
                 "SELECT count(*) FROM ref.sys_user", "SELECT count(*) FROM gov.ci_support"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_role(conn, role, stmt)
    # birden çok tablodan okuyan görünüm hiç güncellenemez (yetkiden önce bu hata gelir)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        as_role(conn, role, "UPDATE share_v1.ci SET name = name")


def test_rows_follow_the_consumer_scope(conn, consumers, world):
    assert names(conn, consumers["all"].role) == {"srv1", "srv2", "srv3", "srv4", "app", "d1", "d2"}
    assert names(conn, consumers["srv"].role) == {"srv1", "srv4"}     # sunucu, sağlayıcı, emekli değil
    assert names(conn, consumers["cus"].role) == {"srv2"}             # eski adıyla bağlı müşteri CI'ı
    me = as_role(conn, consumers["srv"].role, "SELECT name, classes, include_provider, customers, include_retired, "
                                              "contract_version FROM share_v1.consumer")
    assert me == [(f"srv{TAG}", ["cmdb_ci_server"], True, [], False, share.CONTRACT_VERSION)]


def test_customer_and_retired_columns_match_evren_definitions(conn, consumers, world):
    from evren_core.governance import not_retired_sql

    shared = {r[0]: (r[1], r[2]) for r in as_role(
        conn, consumers["all"].role, "SELECT sys_id, customer, retired FROM share_v1.ci WHERE name LIKE %s",
        (PREFIX + "%",))}
    truth = {r[0].strip(): (r[1], r[2]) for r in conn.execute(
        f"""SELECT c.sys_id, ref.customer_of(c.company::text), NOT {not_retired_sql('c')}
              FROM cmdb.cmdb_ci c WHERE c.name LIKE %s""", (PREFIX + "%",)).fetchall()}  # nosec B608
    assert shared == truth
    assert shared[world["srv2"]][0] == world["cust"]  # eski ad kanonik müşteriye çözülür
    row = as_role(conn, consumers["all"].role,
                  "SELECT customer_name, company_name, class_label, operational_status_label, install_status_label "
                  "FROM share_v1.ci WHERE sys_id = %s", (world["srv2"],))
    assert row[0][0] == f"Müşteri {TAG}" and row[0][1] == f"Eski Ad {TAG}" and row[0][3]


def test_redirect_follows_the_merge_chain_to_the_end(conn, consumers, world):
    rows = set(as_role(conn, consumers["all"].role,
                       "SELECT from_sys_id, to_sys_id, hops FROM share_v1.ci_redirect WHERE from_sys_id = ANY(%s)",
                       ([world["d1"], world["d2"]],)))
    assert rows == {(world["d1"], world["srv1"], 2), (world["d2"], world["srv1"], 1)}
    # Mükerrer birleşince emekli olur; emekli CI'ları görmeyen tüketici de onu birleşmeden önce seçmiş olabilir:
    # yönlendirme sınıf ve müşteri kapsamına bakar, emekliliğe değil. Kapsam dışındaki tüketici görmez.
    def count(role):
        return as_role(conn, role, "SELECT count(*) FROM share_v1.ci_redirect WHERE from_sys_id = ANY(%s)",
                       ([world["d1"], world["d2"]],))[0][0]
    assert count(consumers["srv"].role) == 2
    assert count(consumers["cus"].role) == 0


def test_relation_needs_both_ends_in_scope(conn, consumers, world):
    def rels(role):
        return {r[0] for r in as_role(conn, role, "SELECT child FROM share_v1.ci_relation WHERE parent = %s",
                                      (world["app"],))}
    assert rels(consumers["all"].role) == {world["srv1"], world["srv2"]}
    assert rels(consumers["srv"].role) == set()  # uygulama sunucu kapsamında değil


def test_support_values_follow_the_lifecycle_policy(conn, consumers, world, md):
    n = share.refresh_support(conn, md, today=date(2026, 12, 1))
    assert n >= 3
    got = {r[0]: r[1:] for r in as_role(
        conn, consumers["all"].role,
        "SELECT sys_id, os_name, os_family, os_end_of_support, support_status FROM share_v1.ci_support "
        "WHERE sys_id = ANY(%s)", ([world[k] for k in ("srv1", "srv2", "srv3", "srv4", "app")],))}
    assert got[world["srv1"]] == ("Windows Server 2012 R2", "Windows Server", date(2023, 10, 10), "ended")
    assert got[world["srv4"]][2:] == (date(2027, 1, 12), "ending")  # 12 aylık uyarı süresi içinde
    assert got[world["srv2"]][0].startswith("Red Hat Enterprise Linux 8")
    assert world["app"] not in got
    srv = {r[0] for r in as_role(conn, consumers["srv"].role, "SELECT sys_id FROM share_v1.ci_support WHERE sys_id = ANY(%s)",
                                 ([world[k] for k in ("srv1", "srv2", "srv3", "srv4")],))}
    assert srv == {world["srv1"], world["srv4"]}  # müşteri ve emekli CI'ın değeri sunucu tüketicisine gitmez
    run = as_role(conn, consumers["srv"].role, "SELECT support_computed_at FROM share_v1.consumer")
    assert run[0][0] is not None


def test_governance_role_refreshes_support_values(conn, md):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE evren_app_governance")
        n = share.refresh_support(conn, md, today=date(2026, 12, 1))
    assert n >= 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role(conn, "evren_app_api", "DELETE FROM gov.ci_support")


def test_plan_rejects_privileged_role_unknown_class_and_unknown_customer(conn, consumers):
    bad = f"bad{TAG}"
    conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN IN ROLE evren_readonly").format(sql.Identifier(share.ROLE_PREFIX + bad)))
    try:
        cons = [share.Consumer(name=bad, description="Sınama: servis rolü"),
                share.Consumer(name=f"cls{TAG}", description="Sınama", classes=("cmdb_ci_yok",)),
                share.Consumer(name=f"cuz{TAG}", description="Sınama", customers=("Olmayan Müşteri Ltd",))]
        with conn.transaction():
            _, errs, _ = share.plan(conn, cons)
        joined = " | ".join(errs)
        assert "başka bir role üye (evren_readonly)" in joined
        assert "veritabanında olmayan CI sınıfı: cmdb_ci_yok" in joined
        assert "müşteri bulunamadı ya da müşteri bayraklı değil: Olmayan Müşteri Ltd" in joined
        with pytest.raises(ValueError):
            share.apply(conn, cons, "sinama")
        assert conn.execute("SELECT count(*) FROM meta.share_consumer WHERE name = ANY(%s)",
                            ([c.name for c in cons],)).fetchone() == (0,)  # hiçbir şey uygulanmadı
    finally:
        conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(share.ROLE_PREFIX + bad)))


def test_postgres_fdw_consumer_reads_through_the_contract(conn, consumers, world):
    """Gerçek postgres_fdw: ikinci veritabanı Evren'in şemasını içe aktarır, tüketici gibi okur, yazamaz."""
    role = consumers["all"].role
    password = secrets.token_urlsafe(24)
    db = f"evren_fdw_{TAG}"
    conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    here = conn.execute("SELECT current_database()").fetchone()[0]
    try:
        with psycopg.connect(dbname=db, autocommit=True) as c:
            c.execute("CREATE EXTENSION postgres_fdw")
            c.execute(sql.SQL("CREATE SERVER evren FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host {}, port {}, dbname {})")
                      .format(sql.Literal(host), sql.Literal(port), sql.Literal(here)))
            c.execute(sql.SQL("CREATE USER MAPPING FOR CURRENT_USER SERVER evren OPTIONS (user {}, password {})")
                      .format(sql.Literal(role), sql.Literal(password)))
            c.execute("CREATE SCHEMA evren")
            c.execute("IMPORT FOREIGN SCHEMA share_v1 FROM SERVER evren INTO evren")
            imported = {r[0] for r in c.execute(
                "SELECT foreign_table_name FROM information_schema.foreign_tables WHERE foreign_table_schema = 'evren'")}
            assert imported == set(share.VIEWS)
            rows = dict(c.execute("SELECT name, customer FROM evren.ci WHERE name LIKE %s", (PREFIX + "%",)).fetchall())
            assert set(rows) == {PREFIX + k for k in ("srv1", "srv2", "srv3", "srv4", "app", "d1", "d2")}
            assert rows[PREFIX + "srv2"] == world["cust"]
            # CI seçici: ada göre arama ve sınıf adı (tüketicinin olay formundaki gibi)
            pick = c.execute("""SELECT sys_id, class_label FROM evren.ci WHERE name ILIKE %s AND NOT retired
                                ORDER BY name LIMIT 5""", (PREFIX + "srv%",)).fetchall()
            assert [p[0] for p in pick] == [world["srv1"], world["srv2"], world["srv4"]]
            assert c.execute("SELECT name FROM evren.consumer").fetchone() == (f"all{TAG}",)
            with pytest.raises(psycopg.Error, match="cannot update view"):
                c.execute("UPDATE evren.ci SET name = 'x' WHERE sys_id = %s", (world["srv1"],))
            with pytest.raises(psycopg.Error, match="permission denied"):
                c.execute("DELETE FROM evren.ci_class")
    finally:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
        conn.execute(sql.SQL("ALTER ROLE {} PASSWORD NULL").format(sql.Identifier(role)))


def test_removed_consumer_is_cut_off_and_every_change_is_audited(conn, consumers):
    keep = [consumers[k] for k in ("all", "srv", "cus")]
    off = consumers["off"]
    assert names(conn, off.role) == {"srv1", "srv2", "srv3", "srv4", "app", "d1", "d2"}
    steps = share.apply(conn, keep, "sinama-2")
    mine = {s.consumer: s.kind for s in steps if s.consumer.endswith(TAG)}
    assert mine == {f"all{TAG}": "unchanged", f"srv{TAG}": "unchanged", f"cus{TAG}": "unchanged", f"off{TAG}": "disable"}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role(conn, off.role, "SELECT count(*) FROM share_v1.ci")
    assert conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (off.role,)).fetchone() == (False,)
    # kayıtlı olmayan okuyucu üyesi hiçbir satır görmez
    ghost = f"evren_share_g{TAG}"
    conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN IN ROLE evren_share_reader").format(sql.Identifier(ghost)))
    try:
        assert as_role(conn, ghost, "SELECT count(*) FROM share_v1.ci") == [(0,)]
    finally:
        conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(ghost)))
    events = conn.execute(
        """SELECT action, principal FROM audit.security_event WHERE resource = %s ORDER BY id""",
        (f"share_consumer:off{TAG}",)).fetchall()
    assert events == [("share_consumer_insert", "sinama"), ("share_consumer_update", "sinama-2")]
    view = {r["name"]: r for r in share.consumers_view(conn)}
    assert view[f"off{TAG}"]["enabled"] is False
    assert view[f"cus{TAG}"]["customers"] == [f"Müşteri {TAG}"]
    assert "şu müşterilerin CI'ları: Müşteri" in view[f"cus{TAG}"]["scope"]
