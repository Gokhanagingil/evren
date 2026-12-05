"""Gerçek PostgreSQL üzerinde şema, tetikleyiciler, yetki sınırları ve sorgu derleyicisi.

Çalıştırmak için: migrasyonlar + tohum uygulanmış boş bir veritabanı ve libpq ortam
değişkenleri (PGHOST, PGPORT, PGUSER, PGDATABASE) ile ``EVREN_TEST_PG=1``.
CI'da ``.github/workflows/ci.yml`` bunu PostgreSQL servis konteyneriyle yapar.
"""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from evren_core.encoded_query import compile_sql, parse
from evren_core.metadata import metadata_field_resolver

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not os.environ.get("EVREN_TEST_PG"), reason="EVREN_TEST_PG tanımlı değil"),
]


class SqlError(RuntimeError):
    pass


def psql(sql: str) -> str:
    proc = subprocess.run(
        ["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-c", sql],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if proc.returncode != 0:
        raise SqlError(proc.stderr.strip())
    return proc.stdout.strip()


def literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, dt.datetime):
        return f"'{value.isoformat()}'::timestamptz"
    if isinstance(value, list):
        return "ARRAY[" + ",".join(literal(v) for v in value) + "]" if value else "'{}'"
    return "'" + str(value).replace("'", "''") + "'"


def render(where: str, params: list) -> str:
    out = where
    for p in params:
        out = out.replace("%s", literal(p), 1)
    return out


@pytest.fixture(scope="module", autouse=True)
def sample_data():
    psql("""
    DELETE FROM cmdb.cmdb_ci WHERE sys_id LIKE 'eeee%';
    INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, ip_address, operational_status, class_attributes) VALUES
      ('eeee0000000000000000000000000001', 'cmdb_ci_linux_server', 'abc-1', '10.20.30.41', 1,
       '{"ram": 16384, "virtual": true, "os": "Red Hat Enterprise Linux 9", "cpu_count": 8}'),
      ('eeee0000000000000000000000000002', 'cmdb_ci_win_server', 'abc-2', '10.20.30.42', 1,
       '{"ram": 8192, "virtual": false, "os": "Windows Server 2022"}'),
      ('eeee0000000000000000000000000003', 'cmdb_ci_ip_switch', 'ist-dc1-core-sw01', '10.0.0.1', 1,
       '{"can_route": true, "physical_interface_count": 48}'),
      ('eeee0000000000000000000000000004', 'cmdb_ci_linux_server', 'old-batch-01', '10.20.30.99', 6,
       '{"ram": 4096}');
    """)
    yield
    psql("DELETE FROM cmdb.cmdb_ci WHERE sys_id LIKE 'eeee%';")


def test_class_attributes_validated_by_dictionary():
    with pytest.raises(SqlError, match="sözlükte yok"):
        psql("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES "
             "('cmdb_ci_linux_server', 'x', '{\"no_such_field\": 1}')")
    with pytest.raises(SqlError, match="integer beklenir"):
        psql("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES "
             "('cmdb_ci_linux_server', 'x', '{\"ram\": \"16GB\"}')")
    with pytest.raises(SqlError, match="sözlükte yok"):  # kardeş sınıfın alanı
        psql("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES "
             "('cmdb_ci_linux_server', 'x', '{\"can_route\": true}')")


def test_sys_id_format_is_enforced():
    assert len(psql("SELECT meta.new_sys_id()")) == 32
    with pytest.raises(SqlError):
        psql("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name) VALUES ('NOT-A-SYS-ID', 'cmdb_ci')")


def test_servicenow_named_views_expose_typed_class_fields():
    # Yalnızca bu modülün test kayıtları (eeee… sys_id'leri): veritabanında demo verisi olsa da sonuç aynı
    mine = "sys_id LIKE 'eeee%'"
    rows = psql(f'SELECT name, ram, "virtual" FROM sn.cmdb_ci_server WHERE {mine} ORDER BY name')
    assert rows.splitlines() == ["abc-1|16384|t", "abc-2|8192|f", "old-batch-01|4096|"]
    assert psql(f"SELECT pg_typeof(ram) FROM sn.cmdb_ci_linux_server WHERE {mine} LIMIT 1") == "bigint"
    assert psql(f"SELECT count(*) FROM sn.cmdb_ci_netgear WHERE {mine}") == "1"


def test_update_bumps_versions():
    psql("UPDATE cmdb.cmdb_ci SET comments = 'test' WHERE sys_id = 'eeee0000000000000000000000000002'")
    assert psql("SELECT sys_mod_count, golden_version FROM cmdb.cmdb_ci "
                "WHERE sys_id = 'eeee0000000000000000000000000002'") == "1|2"


def test_encoded_query_compiles_and_runs_against_real_schema(metadata):
    resolve = metadata_field_resolver(metadata, "cmdb_ci_server")
    q = parse("sys_class_nameINSTANCEOFcmdb_ci_server^operational_status=1^ram>=8192^nameSTARTSWITHabc^ORDERBYname")
    where, params, order = compile_sql(q, resolve, metadata.hierarchy.descendants)
    rows = psql(f"SELECT c.name FROM cmdb.cmdb_ci c WHERE {render(where, params)} ORDER BY {order}")
    assert rows.splitlines() == ["abc-1", "abc-2"]

    q2 = parse("virtual=true^NQoperational_status=6")
    w2, p2, _ = compile_sql(q2, resolve, metadata.hierarchy.descendants)
    rows2 = psql(f"SELECT c.name FROM cmdb.cmdb_ci c WHERE c.sys_id LIKE 'eeee%' AND ({render(w2, p2)}) ORDER BY 1")
    assert rows2.splitlines() == ["abc-1", "old-batch-01"]


def test_audit_trail_is_append_only():
    psql("INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, new_value, actor, reason) VALUES "
         "('eeee0000000000000000000000000001', 'cmdb_ci_linux_server', 'ram', '16384', 'test', 'reconciliation')")
    for stmt in ("UPDATE audit.ci_change SET actor = 'x'", "DELETE FROM audit.ci_change", "TRUNCATE audit.ci_change"):
        with pytest.raises(SqlError, match="değiştirilemez"):
            psql(stmt)
    # 0034 (ADR-0039): mühür, doğrulama ve inceleme kanıtı da salt eklemedir (tablo sahibi için bile)
    psql("INSERT INTO audit.review (reviewer, period_start, period_end, events, denied, seals_checked, seals_ok, outcome, "
         "note) VALUES ('test', now() - interval '1 hour', now(), 0, 0, 0, true, 'findings', 'salt ekleme denemesi')")
    stmts = ["TRUNCATE audit.seal, audit.seal_check", "TRUNCATE audit.seal_check", "TRUNCATE audit.review"]
    stmts += ["UPDATE audit.review SET outcome = 'no_findings'", "DELETE FROM audit.review"]
    for stmt in stmts:
        with pytest.raises(SqlError, match="değiştirilemez"):
            psql(stmt)
    # 0056 (ADR-0057): yedek ve tatbikat kaydı da salt eklemedir. Ekleme ile değişiklik aynı işlemde: hata işlemi geri
    # alır, deneme satırı kalmaz.
    row = ("INSERT INTO ops.backup_event (kind, status, started_at, actor) "
           "VALUES ('drill', 'failed', now(), 'test:salt-ekleme'); ")
    for stmt in ("UPDATE ops.backup_event SET status = 'ok'", "DELETE FROM ops.backup_event", "TRUNCATE ops.backup_event"):
        with pytest.raises(SqlError, match="değiştirilemez"):
            psql(row + stmt)
    assert psql("SELECT count(*) FROM ops.backup_event WHERE actor = 'test:salt-ekleme'") == "0"
    # 0057 (ADR-0058): kaldırma ayarı yalnızca katalogdaki geçmiş tablolarında geçer; başka salt ekleme tablosunda
    # (ör. yedek kaydı) işe yaramaz. Arşiv ve kaldırma kayıtları da salt ekleme.
    with pytest.raises(SqlError, match="değiştirilemez"):
        psql("SET evren.history_purge = 'on'; " + row + "DELETE FROM ops.backup_event")
    for stmt in ("UPDATE ops.history_archive SET status = 'ok'", "DELETE FROM ops.history_archive",
                 "TRUNCATE audit.history_purge", "TRUNCATE ops.history_archive CASCADE"):
        with pytest.raises(SqlError, match="değiştirilemez"):
            psql("INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, actor) VALUES "
                 "('verify', 'failed', 'audit.ci_change', now(), now() + interval '1 day', 'test:salt-ekleme'); " + stmt)

def test_api_writes_only_people_it_created():
    """0030 (ADR-0034): API rolü ServiceNow/Entra kaynaklı kişi açamaz, adını/durumunu değiştiremez; yalnızca Entra
    nesne kimliğini bağlar. Rol olayı gerekçe ve geri alma nedeniyle denetim izine düşer."""
    sid = "c0ffee" + "0" * 26
    psql(f"DELETE FROM ref.sys_user WHERE sys_id = '{sid}'")
    with pytest.raises(SqlError, match="kendi açtığı"):
        psql(f"SET ROLE evren_app_api; INSERT INTO ref.sys_user (sys_id, user_name, source) "
             f"VALUES ('{sid}', 'pg.sn.kisi', 'servicenow')")
    psql(f"INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES ('{sid}', 'pg.sn.kisi', 'SN Kişi', 'servicenow')")
    with pytest.raises(SqlError, match="yalnızca Entra nesne kimliği"):
        psql(f"SET ROLE evren_app_api; UPDATE ref.sys_user SET name = 'x' WHERE sys_id = '{sid}'")
    psql(f"SET ROLE evren_app_api; UPDATE ref.sys_user SET entra_oid = '11111111-2222-4333-8444-555555555555' "
         f"WHERE sys_id = '{sid}'")
    psql(f"DELETE FROM ref.sys_user WHERE sys_id = '{sid}'")
    psql("DELETE FROM iam.principal_role WHERE principal_id = 'pg-denetim'")
    psql("BEGIN; SELECT set_config('evren.actor', 'test:yonetici', true); "
         "INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
         "VALUES ('user', 'pg-denetim', 'evren_reader', 'yonetici', 'TALEP-1 okuma'); COMMIT")
    psql("BEGIN; SELECT set_config('evren.actor', 'test:yonetici', true); SELECT set_config('evren.reason', 'Görev bitti', true); "
         "DELETE FROM iam.principal_role WHERE principal_id = 'pg-denetim'; COMMIT")
    rows = psql("SELECT action || '|' || principal || '|' || coalesce(detail->>'justification', '') || '|' || "
                "coalesce(detail->>'reason', '') FROM audit.security_event WHERE resource = 'user:pg-denetim' "
                "ORDER BY id DESC LIMIT 2").splitlines()
    assert rows == ["role_delete|test:yonetici||Görev bitti", "role_insert|test:yonetici|TALEP-1 okuma|"]


def test_segregation_of_duties_enforced():
    psql("DELETE FROM iam.principal_role WHERE principal_id = 'test-user-1'")
    psql("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
         "VALUES ('user', 'test-user-1', 'evren_schema_designer', 'admin-1', 'test')")
    with pytest.raises(SqlError, match="Görevler ayrılığı"):
        psql("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
             "VALUES ('user', 'test-user-1', 'evren_schema_approver', 'admin-1', 'test')")
    with pytest.raises(SqlError):  # kendine yetki veremez
        psql("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
             "VALUES ('user', 'test-user-2', 'evren_reader', 'test-user-2', 'test')")
    with pytest.raises(SqlError):  # hazırlayan onaylayamaz
        psql("INSERT INTO meta.schema_change_set (name, created_by, approved_by, state) "
             "VALUES ('x', 'u1', 'u1', 'approved')")
    assert int(psql("SELECT count(*) FROM audit.security_event WHERE resource = 'user:test-user-1'")) >= 1


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("evren_app_api", "INSERT INTO cmdb.cmdb_ci (sys_class_name) VALUES ('cmdb_ci')"),
        ("evren_app_api", "UPDATE cmdb.cmdb_ci SET name = 'x'"),
        ("evren_readonly", "SELECT * FROM cmdb.ci_security_posture"),
        ("evren_readonly", "SELECT * FROM audit.ci_change"),
        ("evren_app_reconciler", "DELETE FROM cmdb.cmdb_ci WHERE sys_id = 'eeee0000000000000000000000000004'"),
        ("evren_app_ingest", "SELECT * FROM cmdb.cmdb_ci"),
        ("evren_app_mcp", "INSERT INTO ingest.match_candidate (data_source, source_key, reason) VALUES ('X','y','z')"),
        ("evren_auditor_ro", "UPDATE meta.sys_dictionary SET label_tr = 'x'"),
        ("evren_app_api", "UPDATE ingest.data_source SET lifecycle = 'retired' WHERE name = 'BMC'"),
        ("evren_app_ingest", "INSERT INTO meta.source_role (name, label_tr, kind) VALUES ('X', 'x', 'discovery')"),
        # 0006–0007: API kararı/ayırmayı yalnızca istek olarak yazar; bağı ve durumu uzlaştırıcı değiştirir
        ("evren_app_api", "UPDATE ingest.match_candidate SET applied_at = now()"),
        # 0048: API yalnız atama ve karar sütunlarını yazar; adaylar ve kanıtlar uzlaştırıcının
        ("evren_app_api", "UPDATE ingest.match_candidate SET candidates = '[]'::jsonb WHERE false"),
        # 0050: elle değişiklik kaydını yalnız uzlaştırıcı yazar, sn-sync yalnız geri yazma anını; API yazamaz; sn-sync
        # kaynak kaydının değerlerini okuyamaz (yalnız ServiceNow zamanı)
        ("evren_app_api", "INSERT INTO sync.sn_edit (ci_sys_id, sn_sys_id, attribute, outcome) "
                          "VALUES ('eeee0000000000000000000000000004', 'eeee0000000000000000000000000004', 'name', 'accepted')"),
        ("evren_app_sync", "UPDATE sync.sn_edit SET outcome = 'accepted' WHERE false"),
        ("evren_app_sync", "SELECT attributes FROM ingest.source_record LIMIT 1"),
        ("evren_app_sync", "UPDATE ingest.source_record SET context = '{}'::jsonb WHERE false"),  # 0051: yalnız okur
        ("evren_app_sync", "SELECT count(*) FROM ingest.source_run"),
        ("evren_app_api", "UPDATE ingest.split_request SET status = 'applied'"),
        ("evren_app_api", "INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by) "
                          "VALUES ('X', 'y', 'eeee0000000000000000000000000004', 'split', 't')"),
        ("evren_app_ingest", "SELECT count(*) FROM ingest.split_request"),
        ("evren_app_mcp", "SELECT count(*) FROM ingest.split_request"),
        # 0094 (F1-43): birleştirme isteğini API yalnız istek sütunlarıyla yazar; sonucu ve ayrıntıyı uzlaştırıcı yazar
        ("evren_app_api", "UPDATE ingest.merge_request SET status = 'applied' WHERE false"),
        ("evren_app_api", "UPDATE ingest.merge_request SET details = '{}'::jsonb WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, note, requested_by, status) "
                          "SELECT 'merge', a.sys_id, b.sys_id, 'x', 'x', 'applied' FROM cmdb.cmdb_ci a, cmdb.cmdb_ci b "
                          "WHERE false"),
        ("evren_app_api", "DELETE FROM ingest.merge_request WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.merge_request SET requested_by = 'x' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.merge_request SET main_ci = duplicate_ci WHERE false"),
        ("evren_app_reconciler", "INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, note, requested_by) "
                                 "SELECT 'merge', a.sys_id, b.sys_id, 'x', 'x' FROM cmdb.cmdb_ci a, cmdb.cmdb_ci b "
                                 "WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.merge_request WHERE false"),
        ("evren_app_ingest", "SELECT count(*) FROM ingest.merge_request"),
        ("evren_app_mcp", "SELECT count(*) FROM ingest.merge_request"),
        ("evren_app_sync", "SELECT count(*) FROM ingest.merge_request"),
        # Açık süreç kayıtlarını ana CI'a taşıyan işlevi yalnız uzlaştırıcı çağırır; uzlaştırıcı süreç tablolarına
        # doğrudan yazamaz
        ("evren_app_api", "SELECT itsm.merge_move_records('x')"),
        ("evren_app_governance", "SELECT itsm.merge_move_records('x')"),
        ("evren_app_reconciler", "UPDATE itsm.task SET cmdb_ci = cmdb_ci WHERE false"),
        ("evren_app_reconciler", "DELETE FROM itsm.task_ci WHERE false"),
        # 0012 (U2): geçit kaynak kaydına erişemez, çalışmayı kapatamaz, kimlik bilgisini iptal edemez;
        # kimlik bilgisini yalnızca geçit (ve denetçi, özet hariç) görür
        ("evren_app_ingest", "SELECT count(*) FROM ingest.source_record"),
        ("evren_app_ingest", "INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash) "
                             "VALUES ('Zabbix', 'x', 'cmdb_ci', 'x')"),
        ("evren_app_ingest", "UPDATE ingest.source_run SET completed = true, breaker_state = 'ok'"),
        ("evren_app_ingest", "INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed) "
                             "VALUES (gen_random_uuid(), 'Zabbix', 'delta', now(), true)"),
        ("evren_app_ingest", "UPDATE ingest.connector_credential SET revoked_at = now(), revoked_by = 'x'"),
        ("evren_app_ingest", "INSERT INTO ingest.connector_credential (name, data_source, token_sha256, token_hint, "
                             "created_by, expires_at) VALUES ('x1', 'Zabbix', repeat('a', 64), 'abcd', 'x', "
                             "now() + interval '1 day')"),
        ("evren_app_reconciler", "SELECT count(*) FROM ingest.connector_credential"),
        ("evren_app_api", "SELECT count(*) FROM ingest.connector_credential"),
        ("evren_auditor_ro", "SELECT token_sha256 FROM ingest.connector_credential"),
        # 0013 (U3): dizinleyici yalnızca okur; kaynak bağının anahtarını ve kısıtlı tabloyu göremez
        ("evren_app_indexer", "UPDATE cmdb.cmdb_ci SET name = 'x'"),
        ("evren_app_indexer", "SELECT source_key FROM ingest.identity_link"),
        ("evren_app_indexer", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_app_indexer", "INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                              "VALUES ('x', 'x', 'x', '{}')"),
        # 0014 (U4): izinli ilişki kuralları yalnızca metadata tohumuyla yazılır
        ("evren_app_api", "INSERT INTO meta.cmdb_rel_rule (parent_class, rel_type, child_class) "
                          "VALUES ('cmdb_ci', 'Runs on::Runs', 'cmdb_ci')"),
        ("evren_app_reconciler", "DELETE FROM meta.cmdb_rel_rule"),
        ("evren_app_api", "UPDATE meta.sys_choice SET dependent_value = 'x'"),
        # 0018 (U5.3): kimlik görünümü salt okunur; gateway/uzlaştırıcı/arama göremez
        ("evren_app_api", "UPDATE ingest.connector_credential_status SET created_by = 'x'"),
        ("evren_app_ingest", "SELECT count(*) FROM ingest.connector_credential_status"),
        ("evren_app_reconciler", "SELECT count(*) FROM ingest.connector_credential_status"),
        ("evren_app_indexer", "SELECT count(*) FROM ingest.connector_credential_status"),
        # 0019 (U5.3b): API isteği yalnızca elle ve istek sütunlarıyla yazar; durum, köken ve kimlik tablosu yok.
        # Çalıştırıcı CMDB'yi göremez, isteğin içeriğini değiştiremez, kimlik ve kaynak kaydına erişemez.
        ("evren_app_api", "UPDATE ingest.connector_run_request SET status = 'succeeded'"),
        ("evren_app_api", "INSERT INTO ingest.connector_run_request (instance, data_source, origin, scheduled_for, "
                          "requested_by) VALUES ('x', 'Zabbix', 'schedule', now(), 'x')"),
        ("evren_app_api", "INSERT INTO ingest.connector_instance (name, connector, data_source, schedule_tz, "
                          "max_runtime_minutes, runner_id, seen_at) VALUES ('x1', 'zabbix', 'Zabbix', 'UTC', 1, 'r', "
                          "now())"),
        ("evren_app_api", "INSERT INTO ingest.connector_credential (name, data_source, token_sha256, token_hint, "
                          "created_by, expires_at) VALUES ('x1', 'Zabbix', repeat('a', 64), 'abcd', 'x', "
                          "now() + interval '1 day')"),
        ("evren_app_connector", "SELECT count(*) FROM cmdb.cmdb_ci"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.source_record"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.connector_credential"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.connector_credential_status"),
        ("evren_app_connector", "UPDATE ingest.connector_run_request SET requested_by = 'x'"),
        ("evren_app_connector", "UPDATE ingest.connector_run_request SET cancel_requested_at = now()"),
        ("evren_app_connector", "INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                                "VALUES ('x', 'x', 'x', '{}')"),
        ("evren_app_connector", "SELECT ingest.issue_connector_credential('x1', 'Zabbix', repeat('a', 64), 'abcd', "
                                "1, 1, 'x')"),
        ("evren_app_connector", "SELECT ingest.cancel_connector_run_request(gen_random_uuid(), 'x')"),
        ("evren_app_reconciler", "SELECT ingest.issue_connector_credential('x1', 'Zabbix', repeat('a', 64), 'abcd', "
                                 "1, 1, 'x')"),
        ("evren_app_ingest", "SELECT ingest.revoke_connector_credential('x1', 'x')"),
        ("evren_app_indexer", "SELECT count(*) FROM ingest.connector_run_request"),
        # 0020 (ADR-0022): uzlaştırıcı referansı yalnızca izinli sütunlarla yazar; satır kimliği, bağlanmış grup kimliği,
        # silme ve değişiklik kayıtları yok. Kişinin kaynağı ve Entra kimliği dizin alımı içindir (0098, ADR-0101)
        ("evren_app_reconciler", "UPDATE ref.sys_user SET sys_id = sys_id WHERE false"),
        ("evren_app_reconciler", "UPDATE ref.cmn_cost_center SET source = 'evren' WHERE false"),
        ("evren_app_reconciler", "UPDATE ref.sys_user_group SET entra_group_id = NULL WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ref.sys_user_group WHERE false"),
        # 0092 (C1.9d), 0098: uzlaştırıcı üyeliğin satır kimliğini değiştiremez; Evren üyeliği yazamaz (tetikleyici,
        # test_reconciler_removes_only_servicenow_memberships)
        ("evren_app_reconciler", "UPDATE ref.sys_user_grmember SET sys_id = sys_id WHERE false"),
        ("evren_app_api", "DELETE FROM ref.sys_user_grmember WHERE false"),
        # 0021 (ADR-0025): değişiklik kayıtları yalnızca izinli sütunlarla, silme yok; gözlem tablosunu okuyucu ve MCP
        # okumaz (öznitelik geçmişi), API ve denetçi yazamaz, uzlaştırıcı silemez
        ("evren_app_reconciler", "UPDATE ref.sn_change_request SET sys_id = sys_id WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ref.sn_change_request WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ref.sn_task_ci WHERE false"),
        ("evren_app_reconciler", "DELETE FROM insight.config_change WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM insight.config_change"),
        ("evren_app_mcp", "SELECT count(*) FROM insight.config_change"),
        ("evren_app_api", "UPDATE insight.config_change SET verdict = 'authorized' WHERE false"),
        ("evren_app_api", "UPDATE ref.sn_change_request SET state = 'closed' WHERE false"),
        ("evren_auditor_ro", "UPDATE insight.config_change SET verdict = 'authorized' WHERE false"),
        ("evren_app_connector", "SELECT count(*) FROM ref.sn_change_request"),
        # 0022 (ADR-0026): elle oluşturma isteğini API yalnızca istek sütunlarıyla yazar; sonucu uzlaştırıcı yazar
        ("evren_app_api", "UPDATE ingest.manual_create SET status = 'created' WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.manual_create (sys_class_name, attributes, requested_by, status) "
                          "VALUES ('cmdb_ci_server', '{\"name\": \"x\"}', 'x', 'created')"),
        ("evren_app_reconciler", "UPDATE ingest.manual_create SET requested_by = 'x' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.manual_create WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ingest.manual_create"),
        # 0023 (ADR-0026 §5): elle ilişki isteği; sonucu uzlaştırıcı yazar, API ilişki tablosuna doğrudan yazamaz
        ("evren_app_api", "UPDATE ingest.manual_relation SET status = 'applied' WHERE false"),
        ("evren_app_api", "INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT sys_id, sys_id, sys_id "
                          "FROM cmdb.cmdb_ci WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.manual_relation SET action = 'add' WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ingest.manual_relation"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.manual_create"),
        # 0024 (ADR-0026 §6): toplu içe aktarma işini API açar ama değiştiremez; uzlaştırıcı yalnızca okur
        ("evren_app_api", "UPDATE ingest.import_batch SET row_count = 1 WHERE false"),
        ("evren_app_api", "DELETE FROM ingest.import_batch WHERE false"),
        ("evren_app_api", "UPDATE ingest.manual_create SET row_no = 1 WHERE false"),
        ("evren_app_reconciler", "INSERT INTO ingest.import_batch (default_class, row_count, requested_by) "
                                 "VALUES ('cmdb_ci_server', 1, 'x')"),
        ("evren_readonly", "SELECT count(*) FROM ingest.import_batch"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.import_batch"),
        # 0025 (ADR-0027): sahiplik onayı isteği; API sonucu ve onay alanlarını yazamaz, uzlaştırıcı isteği değiştiremez
        ("evren_app_api", "UPDATE ingest.attestation_request SET status = 'applied' WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.attestation_request (ci_sys_id, decision, attester_user, requested_by, "
                          "status) SELECT sys_id, 'attested', sys_id, 'x', 'applied' FROM cmdb.cmdb_ci WHERE false"),
        ("evren_app_api", "UPDATE cmdb.cmdb_ci SET attestation_status = 'Attested' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.attestation_request SET decision = 'attested' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.attestation_request WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ingest.attestation_request"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.attestation_request"),
        ("evren_app_mcp", "SELECT count(*) FROM ingest.attestation_request"),
        # 0026 (ADR-0028): eskime önerisini yalnızca uzlaştırıcı yazar; API karar isteğinin sonucunu yazamaz
        ("evren_app_api", "UPDATE insight.staleness_case SET status = 'retired' WHERE false"),
        ("evren_app_api", "INSERT INTO insight.staleness_case (ci_sys_id, stage, rule_class, last_seen) "
                          "SELECT sys_id, 'candidate', 'x', now() FROM cmdb.cmdb_ci WHERE false"),
        ("evren_app_api", "UPDATE ingest.retirement_request SET status = 'applied' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.retirement_request SET action = 'retire' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM insight.staleness_case WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM insight.staleness_case"),
        ("evren_app_mcp", "SELECT count(*) FROM ingest.retirement_request"),
        ("evren_app_connector", "SELECT count(*) FROM insight.staleness_case"),
        # 0027 (ADR-0029): bağımlı kimlik anahtarlarını yalnızca uzlaştırıcı yazar
        ("evren_app_api", "INSERT INTO ingest.dependent_key (parent_ci_sys_id, family, signature, value, ci_sys_id, "
                          "data_source) SELECT sys_id, 'x', 'x', 'x', sys_id, 'NNMi' FROM cmdb.cmdb_ci WHERE false"),
        ("evren_app_api", "UPDATE ingest.dependent_key SET value = 'x' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.dependent_key WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ingest.dependent_key"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.dependent_key"),
        # 0029 (ADR-0032): API olay içeriğini (payload) okuyamaz, nabız yazamaz; geçit nabzı dışında yazamaz
        ("evren_app_api", "SELECT payload FROM events.outbox LIMIT 1"),
        ("evren_app_api", "INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind) "
                          "VALUES ('x', now(), now(), 30, 'gateway')"),
        ("evren_app_ingest", "SELECT count(*) FROM events.outbox"),
        ("evren_app_ingest", "DELETE FROM ingest.worker_heartbeat WHERE false"),
        ("evren_app_api", "INSERT INTO meta.schema_migration (version, sha256) VALUES ('x', repeat('0', 64))"),
        # 0028 (ADR-0031): ilişki bildirimlerini yalnızca uzlaştırıcı yazar; bağlayıcı ve salt okur göremez
        ("evren_app_api", "INSERT INTO cmdb.cmdb_rel_ci_source (rel_sys_id, data_source, source_key) "
                          "SELECT sys_id, 'Manual', 'x' FROM cmdb.cmdb_rel_ci WHERE false"),
        ("evren_app_api", "DELETE FROM cmdb.cmdb_rel_ci_source WHERE false"),
        ("evren_app_connector", "SELECT count(*) FROM cmdb.cmdb_rel_ci_source"),
        ("evren_readonly", "SELECT count(*) FROM cmdb.cmdb_rel_ci_source"),
        ("evren_app_api", "SELECT last_error FROM sync.sn_ci_map"),
        ("evren_app_api", "UPDATE sync.sn_ci_map SET sn_sys_id = NULL WHERE false"),
        ("evren_app_api", "UPDATE ref.sys_user_group SET name = 'x' WHERE false"),
        # 0031 (ADR-0035): görev çalışanı karar veremez, CMDB'ye ve kanal ayarına yazamaz; API teslim alanlarına yazamaz,
        # görev silemez; görevleri salt okur ve bağlayıcı göremez
        ("evren_app_governance", "UPDATE gov.task SET state = 'done' WHERE false"),
        # 0072 (ADR-0076): görev çalışanı eğilim anomalisini açar ama durumunu değiştiremez (inceleme Veri sorumlusunun)
        ("evren_app_governance", "UPDATE insight.anomaly SET status = 'resolved' WHERE false"),
        # 0073 (ADR-0077): süreç kaydı silinmez, günlük değişmez; uzlaştırıcı ve salt okuyucu süreç kayıtlarına erişmez
        ("evren_app_api", "DELETE FROM itsm.task WHERE false"),
        ("evren_app_api", "UPDATE itsm.sys_journal_field SET value = 'x' WHERE false"),
        ("evren_app_api", "UPDATE itsm.task SET number = 'INC0000001' WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM itsm.task"),
        ("evren_readonly", "SELECT count(*) FROM itsm.sys_journal_field"),
        # 0076 (ADR-0079): onay satırı silinmez; uzlaştırıcı ve salt okuyucu onayları görmez; karar alanları dışı yazılmaz
        ("evren_app_api", "DELETE FROM itsm.sysapproval_approver WHERE false"),
        ("evren_app_api", "UPDATE itsm.sysapproval_approver SET \"group\" = NULL WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM itsm.sysapproval_approver"),
        ("evren_readonly", "SELECT count(*) FROM itsm.sysapproval_approver"),
        # 0077 (ADR-0080): iş süresi silinmez; görev çalışanı aşamayı ve süreyi değiştiremez, satır ekleyemez, kaydı
        # değiştiremez; uzlaştırıcı ve salt okuyucu iş sürelerini görmez; API işaret dışı kimlik alanlarını yazamaz
        ("evren_app_api", "DELETE FROM itsm.task_sla WHERE false"),
        ("evren_app_api", "UPDATE itsm.task_sla SET duration_seconds = 60 WHERE false"),
        ("evren_app_api", "UPDATE itsm.task_sla SET warned_at = now() WHERE false"),
        ("evren_app_governance", "UPDATE itsm.task_sla SET stage = 'completed' WHERE false"),
        ("evren_app_governance", "UPDATE itsm.task_sla SET business_elapsed = 0 WHERE false"),
        ("evren_app_governance", "INSERT INTO itsm.task_sla (task, sla, sla_label, kind, schedule, duration_seconds, "
                                 "start_time, resumed_at, sys_created_by, sys_updated_by) SELECT sys_id, 'x1', 'xx', "
                                 "'response', 'x1', 60, now(), now(), 'x', 'x' FROM itsm.task WHERE false"),
        ("evren_app_governance", "UPDATE itsm.task SET state = 2 WHERE false"),
        ("evren_app_governance", "UPDATE itsm.sysapproval_approver SET state = 'approved' WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM itsm.task_sla"),
        ("evren_readonly", "SELECT count(*) FROM itsm.task_sla"),
        # 0079 (ADR-0082): süreç geçmişini yalnız tetikleyiciler yazar; uygulama rolleri satır ekleyemez, değiştiremez,
        # silemez, yazan işlevi doğrudan çağıramaz; uzlaştırıcı ve salt okuyucu geçmişi görmez
        ("evren_app_api", "INSERT INTO itsm.sys_audit (task, tablename, documentkey, fieldname, \"user\", reason) "
                          "SELECT sys_id, 'incident', sys_id, 'state', 'x', 'update' FROM itsm.task WHERE false"),
        ("evren_app_api", "UPDATE itsm.sys_audit SET newvalue = 'x' WHERE false"),
        ("evren_app_api", "DELETE FROM itsm.sys_audit WHERE false"),
        ("evren_app_governance", "INSERT INTO itsm.sys_audit (task, tablename, documentkey, fieldname, \"user\", reason) "
                                 "SELECT sys_id, 'incident', sys_id, 'state', 'x', 'sla' FROM itsm.task WHERE false"),
        ("evren_app_api", "SELECT itsm.audit_row('x', 'incident', 'x', 'state', NULL, '2', 'x', 'update', 0)"),
        ("evren_app_archive", "DELETE FROM itsm.sys_audit WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM itsm.sys_audit"),
        ("evren_readonly", "SELECT count(*) FROM itsm.sys_audit"),
        ("evren_app_governance", "UPDATE gov.task SET outcome = 'confirmed' WHERE false"),
        ("evren_app_governance", "UPDATE cmdb.cmdb_ci SET name = 'x' WHERE false"),
        ("evren_app_governance", "UPDATE gov.task_channel SET is_default = true WHERE false"),
        # 0038 (ADR-0046): kapsam boşluğu için yalnızca görülme zamanı; kaynak kaydının içeriği görülmez
        ("evren_app_governance", "SELECT attributes FROM ingest.source_record"),
        ("evren_app_governance", "SELECT lookup FROM ingest.source_record"),
        ("evren_app_governance", "UPDATE ingest.source_record SET last_seen = now() WHERE false"),
        # 0039 (ADR-0046): kuyruk kaydının yalnızca kimliği, kaynağı, durumu ve adayları; karar ve gerekçe görülmez
        ("evren_app_governance", "SELECT decision_note FROM ingest.match_candidate"),
        ("evren_app_governance", "SELECT features FROM ingest.match_candidate"),
        ("evren_app_governance", "UPDATE ingest.match_candidate SET status = 'accepted' WHERE false"),
        ("evren_app_api", "UPDATE gov.task SET external_ref = NULL WHERE false"),
        ("evren_app_api", "UPDATE gov.task SET delivery_status = 'delivered' WHERE false"),
        ("evren_app_api", "DELETE FROM gov.task WHERE false"),
        ("evren_app_api", "UPDATE gov.task_event SET actor = 'x' WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM gov.task"),
        ("evren_app_connector", "SELECT count(*) FROM gov.task"),
        ("evren_app_ingest", "SELECT count(*) FROM gov.task"),
        # 0032 (ADR-0036): görev çalışanı kampanya tanımını ve durumunu değiştiremez; API çalışma sonucunu yazamaz,
        # kampanya silemez; kampanyaları salt okur ve bağlayıcı göremez
        ("evren_app_governance", "UPDATE gov.campaign SET state = 'active' WHERE false"),
        ("evren_app_governance", "UPDATE gov.campaign SET scope_query = '' WHERE false"),
        ("evren_app_governance", "DELETE FROM gov.campaign_run WHERE false"),
        ("evren_app_api", "UPDATE gov.campaign_run SET status = 'done' WHERE false"),
        ("evren_app_api", "UPDATE gov.campaign SET created_by = 'x' WHERE false"),
        ("evren_app_api", "DELETE FROM gov.campaign WHERE false"),
        ("evren_app_api", "INSERT INTO gov.campaign_run (campaign, trigger, status, created) "
                          "SELECT sys_id, 'manual', 'done', 5 FROM gov.campaign WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM gov.campaign"),
        ("evren_app_connector", "SELECT count(*) FROM gov.campaign_run"),
        # 0033 (ADR-0037): bulguyu ve sağlık ölçümünü görev çalışanı yazar; API kural tanımlar, istisna verir ama
        # bulgu açamaz/silemez, ölçüm yazamaz; çalışan kural tanımlayamaz, istisna veremez; salt okur bulgu görmez
        ("evren_app_api", "INSERT INTO insight.finding (rule, ci_sys_id) SELECT sys_id, sys_id FROM insight.quality_rule WHERE false"),
        ("evren_app_api", "DELETE FROM insight.finding WHERE false"),
        ("evren_app_api", "UPDATE insight.finding SET details = '{}' WHERE false"),
        ("evren_app_api", "INSERT INTO insight.health_snapshot (overall) VALUES (1)"),
        ("evren_app_api", "UPDATE insight.quality_rule_run SET status = 'done' WHERE false"),
        ("evren_app_api", "DELETE FROM insight.quality_rule WHERE false"),
        ("evren_app_governance", "UPDATE insight.quality_rule SET params = '{}' WHERE false"),
        ("evren_app_governance", "UPDATE insight.finding SET exception_by = 'x' WHERE false"),
        ("evren_app_governance", "DELETE FROM insight.finding WHERE false"),
        ("evren_app_governance", "DELETE FROM insight.health_snapshot WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM insight.finding"),
        ("evren_app_connector", "SELECT count(*) FROM insight.quality_rule"),
        # 0030 (ADR-0034): API kişi kaydında yalnızca izinli sütunlara yazar, silemez; eşleme Entra kimliğine yazamaz
        ("evren_app_api", "UPDATE ref.sys_user SET department = NULL WHERE false"),
        ("evren_app_api", "DELETE FROM ref.sys_user WHERE false"),
        ("evren_app_api", "INSERT INTO ref.sys_user_grmember (\"group\", \"user\") SELECT sys_id, sys_id FROM ref.sys_user WHERE false"),
        ("evren_app_api", "DELETE FROM ref.sys_user_group WHERE false"),
        ("evren_app_reconciler", "UPDATE ref.sys_user_group SET entra_group_id = NULL WHERE false"),
        ("evren_auditor_ro", "INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
                             "VALUES ('user', 'x', 'evren_reader', 'y', 'z')"),
        # 0053 (ADR-0054): API yalnızca koşulu yazar; izni ekleyemez, silemez, etkisini/alanlarını/hassasiyetini değiştiremez
        ("evren_app_api", "UPDATE iam.permission SET effect = 'allow' WHERE false"),
        ("evren_app_api", "UPDATE iam.permission SET fields = NULL WHERE false"),
        ("evren_app_api", "UPDATE iam.permission SET max_sensitivity = 'restricted' WHERE false"),
        ("evren_app_api", "DELETE FROM iam.permission WHERE false"),
        ("evren_app_api", "INSERT INTO iam.permission (role, resource, operation) SELECT role, resource, operation "
                          "FROM iam.permission WHERE false"),
        ("evren_app_mcp", "UPDATE iam.permission SET condition = condition WHERE false"),
        # 0055 (ADR-0055): mükerrer adayı görünümünü yalnızca görev çalışanı, API ve denetçi okur; görev çalışanı kimlik
        # anahtarlarının kendisini okuyamaz
        ("evren_readonly", "SELECT count(*) FROM ingest.duplicate_candidate"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.duplicate_candidate"),
        ("evren_app_ingest", "SELECT count(*) FROM ingest.duplicate_candidate"),
        ("evren_app_governance", "SELECT count(*) FROM ingest.identity_key"),
        # 0034 (ADR-0039): mühürleri yalnızca görev çalışanı ekler; kimse mühür, doğrulama veya inceleme
        # değiştiremez/silemez; API mühür yazamaz; çalışan inceleme göremez; salt okur (kendi rolü) denetim izini göremez
        ("evren_app_api", "INSERT INTO audit.seal (stream, period_start, period_end, row_count, digest, prev_chain, "
                          "chain, sealed_by) SELECT stream, period_start, period_end, 0, digest, prev_chain, chain, "
                          "'x' FROM audit.seal WHERE false"),
        ("evren_app_api", "UPDATE audit.seal SET row_count = 0 WHERE false"),
        ("evren_app_api", "UPDATE audit.review SET outcome = 'no_findings' WHERE false"),
        ("evren_app_api", "DELETE FROM audit.seal_check WHERE false"),
        ("evren_app_api", "INSERT INTO audit.seal_check (seal, checked_by, ok, checked_at) "
                          "SELECT id, 'x', true, now() FROM audit.seal WHERE false"),
        ("evren_app_governance", "UPDATE audit.seal SET chain = chain WHERE false"),
        ("evren_app_governance", "DELETE FROM audit.seal WHERE false"),
        ("evren_app_governance", "SELECT count(*) FROM audit.review"),
        ("evren_app_governance", "INSERT INTO audit.security_event (principal, action, decision) VALUES ('t', 'login', 'allow')"),
        ("evren_app_governance", "UPDATE audit.ci_change SET actor = 'x' WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM audit.trail"),
        ("evren_readonly", "SELECT count(*) FROM audit.seal"),
        ("evren_app_connector", "SELECT count(*) FROM audit.review"),
        ("evren_app_ingest", "SELECT count(*) FROM audit.seal"),
        ("evren_auditor_ro", "INSERT INTO audit.review (reviewer, period_start, period_end, events, denied, seals_checked, "
                             "seals_ok, outcome, note) VALUES ('x', now(), now() + interval '1 hour', 0, 0, 0, true, "
                             "'findings', 'salt okur yazamaz')"),
        # 0035 (ADR-0040): uyarıyı görev çalışanı açar ve çözer, API yalnızca onaylar; bildirimi API silemez ve
        # teslim durumunu yazamaz; salt okur ve bağlayıcı uyarı ve bildirim göremez; denetçi salt okur onaylayamaz
        ("evren_app_api", "UPDATE ops.alert SET state = 'resolved' WHERE false"),
        ("evren_app_api", "DELETE FROM notify.notification WHERE false"),
        ("evren_app_api", "UPDATE notify.delivery SET status = 'sent' WHERE false"),
        ("evren_app_api", "INSERT INTO notify.cursor (stream) VALUES ('sahte_imlec')"),
        ("evren_app_api", "DELETE FROM notify.route WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM notify.notification"),
        ("evren_readonly", "SELECT count(*) FROM ops.alert"),
        ("evren_app_connector", "SELECT count(*) FROM notify.route"),
        ("evren_app_ingest", "SELECT count(*) FROM ops.alert"),
        ("evren_auditor_ro", "UPDATE ops.alert SET ack_note = 'denetçi onaylayamaz' WHERE false"),
        # 0036 (ADR-0042): sn-sync CMDB'ye ve ayara yazamaz, turu onaylayamaz, kaynak kaydı yazamaz; API eşlemeyi yalnızca
        # karar sütunlarıyla yazar, çalışma açamaz, ilişki eşlemesine yazamaz; salt okur ve bağlayıcı replikayı göremez
        ("evren_app_sync", "UPDATE cmdb.cmdb_ci SET name = 'x' WHERE false"),
        ("evren_app_sync", "UPDATE sync.replica_setting SET mode = 'active'"),
        ("evren_app_sync", "UPDATE sync.replica_run SET approved_by = 'x' WHERE false"),
        ("evren_app_sync", "INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash) "
                           "VALUES ('ServiceNow', 'k', 'x', 'x')"),
        ("evren_app_sync", "UPDATE sync.sn_sync_scope SET enabled = false WHERE false"),
        ("evren_app_api", "UPDATE sync.sn_ci_map SET last_pushed_hash = 'x' WHERE false"),
        ("evren_app_api", "INSERT INTO sync.replica_run (mode, status) VALUES ('active', 'running')"),
        ("evren_app_api", "UPDATE sync.sn_rel_map SET state = 'in_sync' WHERE false"),
        ("evren_app_api", "DELETE FROM sync.sn_ci_map WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM sync.replica_run"),
        ("evren_app_connector", "SELECT count(*) FROM sync.sn_ci_map"),
        ("evren_auditor_ro", "UPDATE sync.replica_setting SET mode = 'off'"),
        # 0037 (ADR-0043): öneriyi API ekler ama içeriğini değiştiremez ve silemez; salt okur ve servisler göremez
        ("evren_app_api", "UPDATE ai.proposal SET payload = '{}' WHERE false"),
        ("evren_app_api", "DELETE FROM ai.proposal WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ai.proposal"),
        ("evren_app_connector", "SELECT count(*) FROM ai.proposal"),
        ("evren_app_sync", "SELECT count(*) FROM ai.proposal"),
        ("evren_auditor_ro", "UPDATE ai.proposal SET status = 'accepted' WHERE false"),
        # 0068 (ADR-0070): görev çalışanı öneri içeriğini okuyamaz (yalnız sayı görünümleri); salt okur görünümleri de
        ("evren_app_governance", "SELECT rationale FROM ai.proposal LIMIT 1"),
        ("evren_readonly", "SELECT count(*) FROM ai.proposal_stats"),
        ("evren_app_connector", "SELECT count(*) FROM ai.proposal_waiting"),
        ("evren_app_api", "UPDATE ai.proposal SET ai_use = 'x' WHERE false"),
        # 0069 (ADR-0071): lisans hakkı silinmez, geçmiş değişmez; salt okur ve servisler göremez
        ("evren_app_api", "DELETE FROM sam.alm_license WHERE false"),
        ("evren_app_api", "UPDATE sam.alm_license_history SET note = 'x' WHERE false"),
        ("evren_app_api", "DELETE FROM sam.alm_license_history WHERE false"),
        ("evren_app_api", "UPDATE sam.alm_license SET sys_id = sys_id WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM sam.alm_license"),
        ("evren_app_governance", "SELECT count(*) FROM sam.alm_license_history"),
        ("evren_app_governance", "UPDATE sam.alm_license SET purchased_rights = 1 WHERE false"),
        # 0070 (Z1.6b): GRC yansımasını yalnız görev çalışanı yazar; API ve denetçi okur; okuyucu göremez
        ("evren_app_api", "DELETE FROM sam.grc_supplier WHERE false"),
        ("evren_app_api", "UPDATE sam.grc_sync SET error = 'x'"),
        ("evren_auditor_ro", "INSERT INTO sam.grc_contract (code, title) VALUES ('SOZ-1', 'x')"),
        ("evren_readonly", "SELECT count(*) FROM sam.grc_supplier"),
        ("evren_app_connector", "SELECT count(*) FROM sam.alm_license"),
        ("evren_auditor_ro", "UPDATE sam.alm_license SET purchased_rights = 1 WHERE false"),
        # 0085 (ADR-0087): gözden geçirme kanıtı değişmez ve silinmez; yalnız API ekler; okuyucu göremez
        ("evren_app_api", "UPDATE gov.task_review SET note = 'x' WHERE false"),
        ("evren_app_api", "DELETE FROM gov.task_review WHERE false"),
        ("evren_app_governance", "INSERT INTO gov.task_review (task, ci_sys_id, reviewer, outcome, checklist, statement, "
                                 "snapshot, snapshot_sha256) VALUES (repeat('a', 32), repeat('b', 32), 'x', 'confirmed', "
                                 "'[]', 'yetki sınaması beyanı', '{}', repeat('0', 64))"),
        ("evren_readonly", "SELECT count(*) FROM gov.task_review"),
        # GRC politika istisnası yansıması (C1.7, ADR-0088): yalnız görev çalışanı yazar; API istisnaya kodu yazar
        ("evren_app_api", "INSERT INTO gov.grc_exception (code, title, status) VALUES ('IST-X', 'x', 'approved')"),
        ("evren_app_api", "UPDATE gov.grc_exception_sync SET items = 0"),
        ("evren_app_api", "UPDATE insight.finding SET rule = rule WHERE false"),
        ("evren_app_governance", "UPDATE insight.finding SET grc_exception = 'IST-X' WHERE false"),
        ("evren_app_governance", "UPDATE insight.finding SET exception_requested_at = now() WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM gov.grc_exception"),
        ("evren_app_connector", "SELECT count(*) FROM gov.task_review"),
        ("evren_app_governance", "UPDATE gov.campaign SET checklist = '[]' WHERE false"),
        # 0084 (ADR-0086): atama silinmez, hakkı ve CI'ı değişmez; görev çalışanı ve denetçi yazamaz, okuyucu göremez
        ("evren_app_api", "DELETE FROM sam.alm_entitlement_asset WHERE false"),
        ("evren_app_api", "UPDATE sam.alm_entitlement_asset SET allocated_to = allocated_to WHERE false"),
        ("evren_app_governance", "UPDATE sam.alm_entitlement_asset SET state = 'removed' WHERE false"),
        ("evren_auditor_ro", "INSERT INTO sam.alm_entitlement_asset (licensed_by, allocated_to, created_by) "
                             "VALUES (repeat('a', 32), repeat('b', 32), 'x')"),
        ("evren_readonly", "SELECT count(*) FROM sam.alm_entitlement_asset"),
        ("evren_app_connector", "SELECT count(*) FROM sam.alm_entitlement_asset"),
        # ADR-0023: kısıtlı duruşu yalnızca uzlaştırıcı yazar; API yalnızca okur (hassasiyet denetimi API'de)
        ("evren_app_api", "UPDATE cmdb.ci_security_posture SET risk_score = 'High' WHERE false"),
        ("evren_app_api", "DELETE FROM cmdb.ci_security_posture WHERE false"),
        ("evren_app_ingest", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_app_connector", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_auditor_ro", "UPDATE cmdb.ci_security_posture SET risk_score = 'High' WHERE false"),
        # 0042 (ADR-0047 K1.3): istisnayı API açar ve karar verir ama etki bayrağını yazamaz; uzlaştırıcı istisna açamaz,
        # hedefini değiştiremez; kimse silemez; salt okur ve bağlayıcı göremez
        ("evren_app_api", "UPDATE ingest.rule_exception SET applied = true WHERE false"),
        ("evren_app_api", "UPDATE ingest.rule_exception SET reason = 'x' WHERE false"),
        ("evren_app_api", "DELETE FROM ingest.rule_exception WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.rule_exception (kind, data_source, source_key, reason, valid_until, "
                          "requested_by, status) VALUES ('ignore_record', 'BMC', 'x', 'yetki sınaması', "
                          "now() + interval '1 day', 'x', 'active')"),
        ("evren_app_reconciler", "INSERT INTO ingest.rule_exception (kind, data_source, source_key, reason, "
                                 "valid_until, requested_by) VALUES ('ignore_record', 'BMC', 'x', 'yetki sınaması', "
                                 "now() + interval '1 day', 'x')"),
        ("evren_app_reconciler", "UPDATE ingest.rule_exception SET decided_by = 'x' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.rule_exception WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ingest.rule_exception"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.rule_exception"),
        ("evren_app_mcp", "SELECT count(*) FROM ingest.rule_exception"),
        ("evren_auditor_ro", "UPDATE ingest.rule_exception SET status = 'revoked' WHERE false"),
        # 0091 (C1.9c): API yeniden işlenecek çalışmayı yalnız istek açarken yazar; çalıştırıcı değiştiremez
        ("evren_app_api", "UPDATE ingest.connector_run_request SET from_archive_run = NULL WHERE false"),
        ("evren_app_connector", "UPDATE ingest.connector_run_request SET from_archive_run = NULL WHERE false"),
        # 0090 (C1.9b): görev çalışanı eskime önerisinin aşamasını okur; gözlemleri okuyamaz, öneriyi değiştiremez
        ("evren_app_governance", "SELECT observations FROM insight.staleness_case"),
        ("evren_app_governance", "UPDATE insight.staleness_case SET status = 'retired' WHERE false"),
        # 0089 (ADR-0090): API referans isteği yazar ama sonucunu değiştiremez ve satırı yazamaz; istek silinmez
        ("evren_app_api", "UPDATE ingest.reference_edit SET status = 'applied' WHERE false"),
        ("evren_app_api", "DELETE FROM ingest.reference_edit WHERE false"),
        ("evren_app_api", "INSERT INTO ref.cmn_location (sys_id, name) VALUES (repeat('a', 32), 'yetki sınaması')"),
        ("evren_app_api", "UPDATE ref.sys_user_group SET name = name WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.reference_edit SET values = '{}' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.reference_edit SET reason = 'x' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ingest.reference_edit WHERE false"),
        ("evren_app_reconciler", "DELETE FROM ref.cmn_location WHERE false"),
        ("evren_auditor_ro", "UPDATE ingest.reference_edit SET status = 'rejected' WHERE false"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.reference_edit"),
        ("evren_readonly", "SELECT count(*) FROM ingest.reference_edit"),
        # 0095 (ADR-0098): kararı yalnız işlev verir; API durum ve karar sütunlarını doğrudan yazamaz, uzlaştırıcı kararı
        # değiştiremez, öteki roller karar veremez; uzlaştırıcı konum dışındaki satırın kaynağını değiştiremez
        ("evren_app_api", "UPDATE ingest.reference_edit SET decided_by = 'x', decided_at = now() WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason, requested_by, "
                          "status) SELECT 'cmn_location', repeat('a', 32), 'create', '{}', 'yetki sınaması', 'x', "
                          "'pending' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.reference_edit SET decided_by = 'x' WHERE false"),
        ("evren_app_reconciler", "SELECT ingest.decide_reference_edit(repeat('a', 32), 'x', true, NULL)"),
        ("evren_app_governance", "SELECT ingest.decide_reference_edit(repeat('a', 32), 'x', true, NULL)"),
        ("evren_auditor_ro", "SELECT ingest.decide_reference_edit(repeat('a', 32), 'x', true, NULL)"),
        ("evren_app_reconciler", "UPDATE ref.cmn_department SET source = 'evren' WHERE false"),
        ("evren_app_reconciler", "UPDATE ref.core_company SET source = 'evren' WHERE false"),
        # 0096 (ADR-0099): kanonik eşlemeyi API ve replika yazamaz
        ("evren_app_api", "UPDATE ref.core_company SET canonical = NULL WHERE false"),
        ("evren_app_sync", "UPDATE ref.sys_user_group SET canonical = NULL WHERE false"),
        # 0044 (ADR-0047 K1.5): kural izini ve yeniden uzlaştırma işini yalnız uzlaştırıcı yazar; işin kapsamı değişmez
        ("evren_app_api", "INSERT INTO meta.rule_rollout (classes) VALUES ('{cmdb_ci}')"),
        ("evren_app_api", "UPDATE meta.rule_rollout SET status = 'done' WHERE false"),
        ("evren_app_api", "SELECT count(*) FROM meta.reconcile_fingerprint"),
        ("evren_app_reconciler", "UPDATE meta.rule_rollout SET classes = '{cmdb_ci}' WHERE false"),
        ("evren_app_reconciler", "DELETE FROM meta.rule_rollout WHERE false"),
        ("evren_app_reconciler", "DELETE FROM meta.reconcile_fingerprint WHERE false"),
        ("evren_app_governance", "SELECT count(*) FROM meta.rule_rollout"),
        ("evren_app_connector", "SELECT count(*) FROM meta.applied_change_file"),
        # 0045 (ADR-0046 P1.3): olay tetiği yalnız görev çalışanının; API kaynak çalışması tetiği yazamaz
        ("evren_app_api", "INSERT INTO insight.quality_rule_run (rule, trigger, status, source_run, data_source) "
                          "VALUES (repeat('a', 32), 'source_run', 'requested', gen_random_uuid(), 'Zabbix')"),
        ("evren_app_api", "UPDATE insight.quality_rule_run SET source_run = NULL WHERE false"),
        ("evren_app_governance", "SELECT attributes FROM ingest.source_record"),
        ("evren_app_governance", "SELECT baseline FROM ingest.source_run"),
        # 0046 (ADR-0046 P1.4): öncelik hesaplanır; API ve sorumlu yazamaz, görev çalışanı kararı değiştiremez
        ("evren_app_api", "UPDATE gov.task SET priority = 1 WHERE false"),
        ("evren_app_api", "UPDATE gov.task SET priority_sent = 1 WHERE false"),
        ("evren_app_api", "UPDATE gov.task SET due_at = now() WHERE false"),
        ("evren_app_governance", "UPDATE gov.task SET outcome = 'confirmed' WHERE false"),
        # 0052 (ADR-0053): değişiklik kanıtını yalnız uzlaştırıcı yazar; görev çalışanı talep kaydının ham bağlamını
        # ve değerlerini değil, dar görünümü okur
        ("evren_app_api", "INSERT INTO ref.change_evidence (sys_id, data_source, source_key, kind, number) "
                          "VALUES ('eeee0000000000000000000000000052', 'SelfService', 'x', 'request', 'SAHTE')"),
        ("evren_app_sync", "UPDATE ref.change_evidence SET approval = 'approved' WHERE false"),
        ("evren_app_governance", "SELECT context FROM ingest.source_record LIMIT 1"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.provisioning_record"),
        # 0099 (ADR-0102): kapsam görünümü bağlayıcıya ve replikaya kapalı; görünüm bağlamın kalanını açmaz
        ("evren_app_connector", "SELECT count(*) FROM ingest.customer_scope_record"),
        ("evren_app_sync", "SELECT count(*) FROM ingest.customer_scope_record"),
        # 0103 (ADR-0103): CMDB'ye alınmayan kayıtları yalnız uzlaştırıcı yazar; API ve görev çalışanı yazamaz
        ("evren_app_api", "DELETE FROM ingest.admission_hold WHERE false"),
        ("evren_app_api", "UPDATE ingest.admission_hold SET action = 'exclude' WHERE false"),
        ("evren_app_governance", "SELECT count(*) FROM ingest.admission_hold"),
        ("evren_app_connector", "SELECT count(*) FROM ingest.admission_hold"),
        # 0104 (ADR-0104): tabanın anı, üyeleri ve özeti değişmez; kopyayı yalnız görev çalışanı yazar; silinmez
        ("evren_app_api", "UPDATE gov.baseline SET digest = repeat('0', 64) WHERE false"),
        ("evren_app_api", "UPDATE gov.baseline SET members = '{}' WHERE false"),
        ("evren_app_api", "UPDATE gov.baseline SET snapshot = NULL WHERE false"),
        ("evren_app_api", "DELETE FROM gov.baseline WHERE false"),
        ("evren_app_governance", "UPDATE gov.baseline SET state = 'approved' WHERE false"),
        ("evren_app_governance", "INSERT INTO gov.baseline (name) SELECT 'x' WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM gov.baseline"),
        ("evren_app_connector", "SELECT count(*) FROM gov.baseline"),
        # 0056 (ADR-0057): yedek kaydını yalnızca yedek aracı ekler, kimse değiştiremez; yedek rolü veri okuyamaz
        ("evren_app_api", "INSERT INTO ops.backup_event (kind, status, started_at, actor) "
                          "SELECT 'drill', 'ok', now(), 'sahte' WHERE false"),
        ("evren_app_governance", "INSERT INTO ops.backup_event (kind, status, started_at, actor) "
                                 "SELECT 'base', 'ok', now(), 'sahte' WHERE false"),
        ("evren_app_backup", "UPDATE ops.backup_event SET status = 'ok' WHERE false"),
        ("evren_app_backup", "DELETE FROM ops.backup_event WHERE false"),
        ("evren_app_backup", "SELECT details FROM ops.backup_event LIMIT 1"),
        ("evren_app_backup", "SELECT name FROM cmdb.cmdb_ci LIMIT 1"),
        ("evren_app_backup", "SELECT count(*) FROM audit.ci_change"),
        ("evren_app_backup", "SELECT payload FROM events.outbox LIMIT 1"),
        ("evren_app_backup", "UPDATE events.outbox SET payload = '{}' WHERE false"),
        ("evren_app_backup", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_readonly", "SELECT count(*) FROM ops.backup_event"),
        # 0057 (ADR-0058): saklama ve arşiv — yalnız arşiv rolü arşiv kaydı ekler ve kaldırır; görev çalışanı yalnız
        # bölüm açar ve olay kaydını temizler; arşiv rolü golden record'u ve kısıtlı veriyi okuyamaz
        ("evren_app_api", "INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, actor) "
                          "SELECT 'archive', 'ok', 'audit.ci_change', now(), now() + interval '1 day', 'x' WHERE false"),
        ("evren_app_api", "SELECT audit.history_purge('audit.ci_change', now(), now(), 1)"),
        ("evren_app_api", "SELECT * FROM audit.history_ensure_partitions()"),
        ("evren_app_api", "UPDATE meta.retention_policy SET online_months = 13 WHERE false"),
        ("evren_app_governance", "SELECT audit.history_purge('audit.ci_change', now(), now(), 1)"),
        ("evren_app_governance", "INSERT INTO audit.history_purge (tbl, period_start, period_end, row_count, archive, "
                                 "method) SELECT 'x', now(), now(), 0, 1, 'delete' WHERE false"),
        ("evren_app_archive", "SELECT name FROM cmdb.cmdb_ci LIMIT 1"),
        ("evren_app_archive", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_app_archive", "SELECT count(*) FROM ingest.identity_link"),
        ("evren_app_archive", "SELECT * FROM audit.history_ensure_partitions()"),
        ("evren_app_archive", "DELETE FROM audit.ci_change WHERE false"),
        ("evren_app_archive", "UPDATE meta.retention_policy SET online_months = 1 WHERE false"),
        ("evren_app_reconciler", "SELECT events.outbox_prune()"),
        ("evren_readonly", "SELECT count(*) FROM ops.history_archive"),
        # 0058 (ADR-0059): olay aboneliği — API sırrı yazar ama okuyamaz; görev çalışanı aboneliğin tanımını (adres,
        # rol, sır) değiştiremez, olay içeriğini değiştiremez; salt okur ve öteki servisler abonelikleri göremez
        ("evren_app_api", "SELECT secret_enc FROM events.webhook_subscription LIMIT 1"),
        ("evren_app_api", "SELECT previous_secret_enc FROM events.webhook_subscription LIMIT 1"),  # R1.4
        ("evren_app_api", "UPDATE events.webhook_subscription SET previous_secret_until = now() WHERE false"),
        ("evren_app_governance", "SELECT events.webhook_rotate_secret('x', '\\x00', 'x', 1, 'x')"),
        ("evren_app_api", "UPDATE events.webhook_subscription SET role = 'evren_integration' WHERE false"),
        ("evren_app_api", "UPDATE events.webhook_delivery SET status = 'delivered' WHERE false"),
        ("evren_app_api", "DELETE FROM events.webhook_subscription WHERE false"),
        ("evren_app_api", "SELECT events.webhook_prune(1)"),
        ("evren_app_governance", "UPDATE events.webhook_subscription SET url = 'https://x.test/' WHERE false"),
        ("evren_app_governance", "UPDATE events.webhook_subscription SET secret_enc = '\\x00' WHERE false"),
        ("evren_app_governance", "UPDATE events.webhook_subscription SET role = 'evren_integration' WHERE false"),
        ("evren_app_governance", "UPDATE events.outbox SET payload = '{}' WHERE false"),
        ("evren_app_governance", "DELETE FROM events.webhook_delivery WHERE false"),
        ("evren_app_governance", "INSERT INTO events.webhook_delivery (subscription, kind, requested_by) "
                                 "SELECT 'x', 'ping', 'x' WHERE false"),
        ("evren_auditor_ro", "SELECT secret_enc FROM events.webhook_subscription LIMIT 1"),
        ("evren_readonly", "SELECT count(*) FROM events.webhook_subscription"),
        ("evren_readonly", "SELECT count(*) FROM events.webhook_delivery"),
        ("evren_app_mcp", "SELECT count(*) FROM events.webhook_subscription"),
        ("evren_app_reconciler", "SELECT count(*) FROM events.webhook_subscription"),
        ("evren_app_ingest", "SELECT count(*) FROM events.webhook_delivery"),
        # 0059 (ADR-0060): kanal devri — API yalnız taşımayı ister, kanalı değiştiremez; görev çalışanı kanal
        # yaşam döngüsünü ve kararı değiştiremez
        ("evren_app_api", "UPDATE gov.task SET channel = 'evren' WHERE false"),
        ("evren_app_api", "UPDATE gov.task SET transfer_note = 'x' WHERE false"),
        ("evren_app_governance", "UPDATE gov.task_channel SET lifecycle = 'retired' WHERE false"),
        ("evren_app_governance", "UPDATE gov.task SET state = 'done', outcome = 'confirmed' WHERE false"),
        ("evren_readonly", "UPDATE gov.task SET transfer_to = 'evren' WHERE false"),
        # 0060 (ADR-0061): API GRC'ye göndermez ve kanıt yazmaz (yalnız gölge rapor); görev çalışanı bağı
        # tanımlayamaz ve değiştiremez; teslim silinmez; okuma rolleri GRC aktarımını görmez
        ("evren_app_api", "INSERT INTO gov.grc_delivery (link, control, grc_control_id, trigger, snapshot, sha256, "
                          "status, body) SELECT 'x', 'CMDB-01', 1, 'manual', 'x', 'x', 'pass', '{}' WHERE false"),
        ("evren_app_api", "UPDATE gov.grc_delivery SET state = 'sent' WHERE false"),
        ("evren_app_api", "UPDATE gov.grc_link SET last_sent_at = now() WHERE false"),
        ("evren_app_api", "INSERT INTO gov.grc_control (id, code, name) SELECT 1, 'x', 'x' WHERE false"),
        ("evren_app_governance", "INSERT INTO gov.grc_link (control, grc_control_id, frequency, note, created_by) "
                                 "SELECT 'CMDB-01', 1, 'daily', 'xxxxxxxxxx', 'x' WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_link SET grc_control_id = 2, state = 'paused' WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_delivery SET body = '{}', status = 'pass' WHERE false"),
        ("evren_app_governance", "DELETE FROM gov.grc_delivery WHERE false"),
        ("evren_app_governance", "UPDATE insight.evidence_snapshot SET content = '{}' WHERE false"),
        ("evren_auditor_ro", "UPDATE gov.grc_link SET state = 'paused' WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM gov.grc_delivery"),
        ("evren_app_mcp", "SELECT count(*) FROM gov.grc_link"),
        ("evren_app_reconciler", "SELECT count(*) FROM gov.grc_delivery"),
        # 0061 (ADR-0062): görev çalışanı kısıtlı duruşu okuyamaz, yalnız kademe görünümünü; görevi yalnız işlevle
        # kapatır; okuyucu, MCP, dizinleyici, replika ve bağlayıcı kademe görünümünü de göremez
        ("evren_app_governance", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_app_governance", "UPDATE gov.task SET state = 'done', outcome = 'resolved', closed_by = 'x', "
                                 "closed_at = now() WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM cmdb.ci_exposure_band"),
        ("evren_app_mcp", "SELECT count(*) FROM cmdb.ci_exposure_band"),
        ("evren_app_indexer", "SELECT count(*) FROM cmdb.ci_exposure_band"),
        ("evren_app_sync", "SELECT count(*) FROM cmdb.ci_exposure_band"),
        ("evren_app_connector", "SELECT count(*) FROM cmdb.ci_exposure_band"),
        ("evren_app_api", "SELECT gov.close_exposure_task(repeat('0', 32), 'high', 7)"),
        ("evren_auditor_ro", "SELECT gov.close_exposure_task(repeat('0', 32), 'high', 7)"),
        # 0080 (ADR-0083): yerel hesabı yalnız API yazar; silinemez, kullanıcı adı ve açılış bilgisi değişmez; denetçi
        # hesabı görür ama parola özetini göremez; öteki servisler hiç göremez
        ("evren_app_api", "DELETE FROM iam.local_account WHERE false"),
        ("evren_app_api", "UPDATE iam.local_account SET username = username WHERE false"),
        ("evren_app_api", "UPDATE iam.local_account SET created_by = 'x' WHERE false"),
        ("evren_auditor_ro", "SELECT password_hash FROM iam.local_account LIMIT 1"),
        ("evren_auditor_ro", "UPDATE iam.local_account SET active = false WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM iam.local_account"),
        ("evren_app_mcp", "SELECT count(*) FROM iam.local_account"),
        ("evren_app_governance", "SELECT count(*) FROM iam.local_account"),
        ("evren_app_reconciler", "SELECT count(*) FROM iam.local_account"),
        ("evren_app_sync", "SELECT count(*) FROM iam.local_account"),
        # 0081 (ADR-0084): kayıtlı liste görünümlerini yalnız API yazar; denetçi okur; öteki servisler göremez
        ("evren_auditor_ro", "DELETE FROM ui.list_view WHERE false"),
        ("evren_readonly", "SELECT count(*) FROM ui.list_view"),
        ("evren_app_governance", "SELECT count(*) FROM ui.list_view"),
        ("evren_app_reconciler", "SELECT count(*) FROM ui.list_view"),
        ("evren_app_mcp", "SELECT count(*) FROM ui.list_view"),
        # 0107 (ADR-0108): paylaşım görünümlerini yalnız tüketici rolleri okur; kaydı yalnız sahip rolü (araç) yazar;
        # destek sonu değerlerini yalnız görev çalışanı yazar
        ("evren_readonly", "SELECT count(*) FROM share_v1.ci"),
        ("evren_app_api", "SELECT count(*) FROM share_v1.ci"),
        ("evren_app_mcp", "SELECT count(*) FROM share_v1.ci"),
        ("evren_auditor_ro", "SELECT count(*) FROM share_v1.ci"),
        ("evren_app_api", "UPDATE meta.share_consumer SET enabled = false WHERE false"),
        ("evren_app_governance", "INSERT INTO meta.share_consumer (role_name, name, description, updated_by) "
                                 "VALUES ('evren_share_x', 'x', 'xxx', 'x')"),
        ("evren_app_api", "DELETE FROM gov.ci_support WHERE false"),
        ("evren_app_reconciler", "SELECT count(*) FROM gov.ci_support"),
        ("evren_share_reader", "SELECT count(*) FROM cmdb.cmdb_ci"),
        ("evren_share_reader", "SELECT count(*) FROM meta.share_consumer"),
    ],
)
def test_least_privilege_boundaries(role, statement):
    with pytest.raises(SqlError, match="permission denied"):
        psql(f"SET ROLE {role}; {statement}")


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("evren_readonly", "SELECT count(*) FROM sn.cmdb_ci_server"),
        ("evren_app_api", "SELECT count(*) FROM meta.share_consumer"),
        ("evren_app_governance", "DELETE FROM gov.ci_support WHERE false"),
        ("evren_share_reader", "SELECT count(*) FROM share_v1.ci"),
        ("evren_app_reconciler", "UPDATE cmdb.cmdb_ci SET comments = 'r' WHERE sys_id = 'eeee0000000000000000000000000004'"),
        ("evren_app_api", "SELECT count(*) FROM cmdb.ci_security_posture"),
        ("evren_auditor_ro", "SELECT count(*) FROM audit.ci_change"),
        ("evren_app_api", "SELECT count(*) FROM cmdb.cmdb_ci"),          # evren_readonly'den devralınır
        ("evren_app_mcp", "SELECT count(*) FROM sn.cmdb_ci_netgear"),    # evren_readonly'den devralınır
        ("evren_app_api", "INSERT INTO audit.security_event (principal, action, decision) VALUES ('t', 'login', 'allow')"),
        ("evren_readonly", "SELECT count(*) FROM meta.source_role"),
        ("evren_app_ingest", "SELECT role, lifecycle FROM ingest.data_source"),
        ("evren_app_api", "SELECT count(*) FROM ingest.split_request"),
        ("evren_auditor_ro", "SELECT count(*) FROM ingest.split_request"),
        ("evren_app_api", "SELECT count(*) FROM ingest.merge_request"),
        ("evren_auditor_ro", "SELECT count(*) FROM ingest.merge_request"),
        ("evren_app_reconciler", "UPDATE ingest.merge_request SET status = status, result_note = result_note, "
                                 "details = details, applied_at = applied_at WHERE false"),
        ("evren_app_api", "INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, note, requested_by) "
                          "SELECT 'merge', a.sys_id, b.sys_id, 'x', 'x' FROM cmdb.cmdb_ci a, cmdb.cmdb_ci b WHERE false"),
        ("evren_app_ingest", "SELECT count(*) FROM ingest.connector_credential"),
        ("evren_app_ingest", "UPDATE ingest.source_run SET accepted_count = accepted_count WHERE false"),
        ("evren_auditor_ro", "SELECT name, token_hint, last_used_at FROM ingest.connector_credential"),
        ("evren_auditor_ro", "SELECT username, active, locked_until, last_login_at FROM iam.local_account"),
        ("evren_auditor_ro", "SELECT name, owner, shared, definition FROM ui.list_view"),
        ("evren_app_api", "DELETE FROM ui.list_view WHERE false"),
        ("evren_app_mcp", "SELECT meta.try_inet('10.20.1.1') <<= '10.20.0.0/16'::cidr"),
        ("evren_app_api", "UPDATE iam.local_account SET failed_count = failed_count, session_version = session_version "
                          "WHERE false"),
        ("evren_app_indexer", "SELECT count(*) FROM cmdb.cmdb_ci"),
        ("evren_app_indexer", "SELECT ci_sys_id, data_source FROM ingest.identity_link WHERE active LIMIT 1"),
        ("evren_readonly", "SELECT count(*) FROM meta.cmdb_rel_rule"),
        ("evren_app_api", "SELECT parent_class, rel_type, child_class FROM meta.cmdb_rel_rule LIMIT 1"),
        ("evren_app_mcp", "SELECT value, dependent_value FROM meta.sys_choice LIMIT 1"),
        ("evren_app_api", "SELECT name, data_source, token_hint, state FROM ingest.connector_credential_status"),
        ("evren_auditor_ro", "SELECT name, state FROM ingest.connector_credential_status"),
        ("evren_app_api", "SELECT count(*) FROM ingest.connector_run_request"),
        ("evren_app_api", "SELECT name, schedule, next_run_at FROM ingest.connector_instance"),
        ("evren_app_connector", "SELECT name, lifecycle FROM ingest.data_source"),
        ("evren_app_connector", "UPDATE ingest.connector_run_request SET result_note = result_note WHERE false"),
        ("evren_auditor_ro", "SELECT count(*) FROM ingest.connector_run_request"),
        ("evren_app_api", "SELECT file_name, row_count FROM ingest.import_batch"),
        ("evren_app_reconciler", "SELECT count(*) FROM ingest.import_batch"),
        ("evren_auditor_ro", "SELECT batch_id, row_no FROM ingest.manual_create"),
        ("evren_app_api", "INSERT INTO ingest.attestation_request (ci_sys_id, decision, attester_user, requested_by) "
                          "SELECT sys_id, 'attested', sys_id, 'x' FROM cmdb.cmdb_ci WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.attestation_request SET status = 'applied', applied_at = now() "
                                 "WHERE false"),
        ("evren_auditor_ro", "SELECT decision, reason, attester_user FROM ingest.attestation_request"),
        ("evren_app_api", "SELECT sys_id FROM ref.sys_user WHERE entra_oid IS NULL LIMIT 1"),
        ("evren_app_api", "SELECT stage, observations FROM insight.staleness_case"),
        ("evren_app_api", "INSERT INTO ingest.retirement_request (case_sys_id, ci_sys_id, action, note, requested_by) "
                          "SELECT sys_id, ci_sys_id, 'dismiss', 'x', 'x' FROM insight.staleness_case WHERE false"),
        ("evren_app_reconciler", "UPDATE insight.staleness_case SET status = 'recovered', closed_at = now() WHERE false"),
        ("evren_auditor_ro", "SELECT action, note FROM ingest.retirement_request"),
        ("evren_app_api", "SELECT parent_ci_sys_id, signature, value FROM ingest.dependent_key"),
        ("evren_app_reconciler", "UPDATE ingest.source_record SET parent = NULL WHERE false"),
        ("evren_app_reconciler", "DELETE FROM cmdb.cmdb_rel_ci_source WHERE false"),
        ("evren_app_reconciler", "UPDATE cmdb.cmdb_rel_ci_source SET last_run = NULL WHERE false"),
        ("evren_app_api", "SELECT data_source, source_key, last_reported FROM cmdb.cmdb_rel_ci_source"),
        ("evren_app_api", "SELECT count(*), min(created_at) FROM events.outbox WHERE published_at IS NULL"),
        ("evren_app_api", "SELECT version, sha256 FROM meta.schema_migration"),
        ("evren_app_ingest", "BEGIN; INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, "
                             "kind, details) VALUES ('gw-test', now(), now(), 30, 'gateway', '{}') "
                             "ON CONFLICT (worker_id) DO UPDATE SET seen_at = now(); ROLLBACK"),
        ("evren_auditor_ro", "SELECT data_source, source_key FROM cmdb.cmdb_rel_ci_source"),
        # 0034 (ADR-0039): denetçi salt okur birleşik izi, mühürleri ve incelemeleri okur; API doğrulama ve inceleme
        # kanıtı ekler; görev çalışanı akışları okur
        ("evren_auditor_ro", "SELECT source, actor, client_ip, request_id FROM audit.trail LIMIT 1"),
        ("evren_auditor_ro", "SELECT chain FROM audit.seal LIMIT 1"),
        ("evren_auditor_ro", "SELECT outcome, note FROM audit.review LIMIT 1"),
        ("evren_app_api", "SELECT count(*) FROM audit.trail WHERE at > now() - interval '1 day'"),
        ("evren_app_api", "BEGIN; INSERT INTO audit.seal_check (seal, checked_by, ok) SELECT id, 'x', true FROM audit.seal "
                          "WHERE false; ROLLBACK"),
        ("evren_app_governance", "SELECT count(*) FROM audit.security_event"),
        ("evren_app_governance", "SELECT count(*) FROM audit.ci_change"),
        ("evren_app_governance", "SELECT count(*) FROM audit.seal_check"),
        # 0035 (ADR-0040): sağlık izlemesi ve bildirim
        ("evren_app_governance", "SELECT count(*), min(created_at) FROM events.outbox WHERE published_at IS NULL"),
        ("evren_app_governance", "SELECT name FROM ingest.data_source WHERE lifecycle = 'active'"),
        ("evren_app_api", "SELECT count(*) FROM ops.alert WHERE state = 'firing'"),
        ("evren_auditor_ro", "SELECT count(*) FROM notify.delivery"),
        # 0036 (ADR-0042): sn-sync eşlemeyi ve çalışmayı yazar, nabzını yazar; API ayarı ve kararı yazar
        ("evren_app_sync", "BEGIN; INSERT INTO sync.replica_run (mode, status) VALUES ('shadow', 'running'); ROLLBACK"),
        ("evren_app_sync", "UPDATE sync.sn_ci_map SET attempts = attempts WHERE false"),
        ("evren_app_sync", "SELECT count(*) FROM ingest.identity_link WHERE active"),
        ("evren_app_api", "BEGIN; UPDATE sync.replica_setting SET mode = 'shadow', updated_by = 'x', updated_at = now(), "
                          "note = 'yetki sınaması notu'; ROLLBACK"),
        ("evren_app_api", "UPDATE sync.sn_ci_map SET state = 'excluded', resolved_by = 'x' WHERE false"),
        ("evren_auditor_ro", "SELECT count(*) FROM sync.sn_ci_map"),
        # Replika sayfası kapsamı gösterir ve panelden açıp kapatır (ADR-0042; önceden API kapsamı okuyamıyordu)
        ("evren_app_api", "SELECT count(*) FROM sync.sn_sync_scope"),
        ("evren_app_api", "SELECT state, identified_sn_sys_id, message FROM sync.sn_ci_map LIMIT 1"),
        # 0037 (ADR-0043): API öneri ekler ve karar sütunlarını yazar; denetçi okur
        ("evren_app_api", "BEGIN; INSERT INTO ai.proposal (kind, target, payload, rationale, channel, proposed_by) "
                          "VALUES ('ci_update', repeat('a', 32), '{}', 'yetki sınaması gerekçesi', 'api', 'x'); ROLLBACK"),
        ("evren_app_api", "UPDATE ai.proposal SET status = 'rejected', decided_by = 'y', decided_at = now(), "
                          "decision_note = 'yetki sınaması' WHERE false"),
        ("evren_auditor_ro", "SELECT count(*) FROM ai.proposal"),
        # 0068 (ADR-0070): API kullanım ve model kimliğini yazar; görev çalışanı ve denetçi yalnız sayıları okur
        ("evren_app_api", "BEGIN; INSERT INTO ai.proposal (kind, target, payload, rationale, channel, proposed_by, ai_use, "
                          "model_id) VALUES ('ci_update', repeat('a', 32), '{}', 'yetki sınaması gerekçesi', 'api', 'x', "
                          "'kurum-asistani', 'kurum-llm'); ROLLBACK"),
        ("evren_app_governance", "SELECT ai_use, proposed_30d, pending, oldest_pending FROM ai.proposal_stats"),
        ("evren_app_governance", "SELECT number, kind, ai_use, proposed_at FROM ai.proposal_waiting LIMIT 1"),
        ("evren_auditor_ro", "SELECT count(*) FROM ai.proposal_stats"),
        # 0069 (ADR-0071): API hak ekler ve günceller, geçmişe satır ekler; denetçi okur
        ("evren_app_api", "BEGIN; INSERT INTO sam.alm_license (display_name, product, license_metric, purchased_rights, "
                          "created_by) VALUES ('Yetki sınaması', 'rhel', 'installation', 1, 'x'); ROLLBACK"),
        ("evren_app_api", "UPDATE sam.alm_license SET purchased_rights = 2, updated_by = 'y', updated_at = now() WHERE false"),
        ("evren_auditor_ro", "SELECT number, purchased_rights, supplier, contract FROM sam.alm_license"),
        ("evren_auditor_ro", "SELECT action, before, after FROM sam.alm_license_history"),
        # 0085 (ADR-0087): API kontrol listesini yazar ve kanıt ekler; görev çalışanı (GRC kanıtı) ve denetçi okur
        ("evren_app_api", "UPDATE gov.campaign SET checklist = '[]' WHERE false"),
        ("evren_app_governance", "SELECT task, outcome, checklist, snapshot_sha256 FROM gov.task_review"),
        ("evren_app_api", "UPDATE insight.finding SET grc_exception = NULL, exception_requested_by = NULL, "
                          "exception_requested_at = NULL, exception_request_note = NULL WHERE false"),
        ("evren_app_api", "SELECT code, status, control_id, end_date FROM gov.grc_exception"),
        ("evren_app_governance", "DELETE FROM gov.grc_exception WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_exception_sync SET tried_at = now() WHERE false"),
        ("evren_auditor_ro", "SELECT code, status FROM gov.grc_exception"),
        ("evren_auditor_ro", "SELECT reviewer, reviewed_at, statement, snapshot FROM gov.task_review"),
        # 0084 (ADR-0086): API atar ve kaldırır; görev çalışanı (uyum, LIS-01) ve denetçi okur
        ("evren_app_api", "UPDATE sam.alm_entitlement_asset SET state = 'removed', removed_by = 'x', removed_at = now(), "
                          "remove_reason = 'yetki sınaması' WHERE false"),
        ("evren_app_governance", "SELECT licensed_by, allocated_to, quantity FROM sam.alm_entitlement_asset"),
        ("evren_auditor_ro", "SELECT licensed_by, allocated_to, quantity, state FROM sam.alm_entitlement_asset"),
        # 0092 (C1.9d): uzlaştırıcı ServiceNow'da silinen üyeliği kaldırır (Evren/Entra satırını tetikleyici korur)
        ("evren_app_reconciler", "DELETE FROM ref.sys_user_grmember WHERE false"),
        # 0091 (C1.9c): API arşivden yeniden işleme isteği açar; çalıştırıcı isteğin arşiv kimliğini okur
        ("evren_app_api", "INSERT INTO ingest.connector_run_request (instance, data_source, mode, requested_by, "
                          "from_archive_run) SELECT 'x', 'Zabbix', 'snapshot', 'x', NULL WHERE false"),
        ("evren_app_connector", "SELECT from_archive_run FROM ingest.connector_run_request WHERE false"),
        # 0090 (C1.9b): emekliye ayırma adayı bildirimi için aşama ve zaman
        ("evren_app_governance", "SELECT sys_id, ci_sys_id, status, stage, last_seen, updated_at FROM insight.staleness_case"),
        # 0089 (ADR-0090): API referans isteği yazar; uzlaştırıcı sonucunu işaretler ve satırı Evren kaynağıyla yazar
        ("evren_app_api", "BEGIN; INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason, "
                          "requested_by) VALUES ('cmn_location', repeat('a', 32), 'create', '{\"name\": \"x\"}', "
                          "'yetki sınaması gerekçesi', 'x'); ROLLBACK"),
        ("evren_app_reconciler", "UPDATE ingest.reference_edit SET status = 'applied', result_note = 'x', applied_at = now() "
                                 "WHERE false"),
        ("evren_app_reconciler", "BEGIN; INSERT INTO ref.cmn_location (sys_id, name, source) VALUES (repeat('e', 32), "
                                 "'yetki sınaması', 'evren'); ROLLBACK"),
        ("evren_app_reconciler", "UPDATE ref.cmn_cost_center SET active = false WHERE false"),
        ("evren_auditor_ro", "SELECT action, values, reason, requested_by, status FROM ingest.reference_edit"),
        # 0095 (ADR-0098): API dört gözlü kararı işlevle verir (bilinmeyen istek: no_data_found, yetki hatası değil);
        # uzlaştırıcı ServiceNow'dan gelen konumu devralır; denetçi kararı okur
        ("evren_app_api", "DO $$ BEGIN PERFORM ingest.decide_reference_edit(repeat('a', 32), 'x', true, NULL); "
                          "EXCEPTION WHEN no_data_found THEN NULL; END $$"),
        ("evren_app_reconciler", "UPDATE ref.cmn_location SET source = 'evren' WHERE false"),
        ("evren_auditor_ro", "SELECT decided_by, decided_at, decision_note FROM ingest.reference_edit"),
        # 0070 (Z1.6b): görev çalışanı hakları okur (uyum, LIS-01, görevler) ve GRC yansımasını yazar
        ("evren_app_governance", "SELECT product, license_metric, purchased_rights, end_date FROM sam.alm_license"),
        ("evren_app_governance", "BEGIN; DELETE FROM sam.grc_contract; INSERT INTO sam.grc_supplier (code, name) "
                                 "VALUES ('TED-TEST', 'Yetki sınaması'); ROLLBACK"),
        ("evren_app_api", "SELECT code, name, status FROM sam.grc_supplier"),
        ("evren_auditor_ro", "SELECT synced_at, suppliers, contracts FROM sam.grc_sync"),
        # 0038 (ADR-0046): görev çalışanı kapsam boşluğu için kaynağın CI'ı en son ne zaman gördüğünü okur
        ("evren_app_governance", "SELECT data_source, source_key, last_seen FROM ingest.source_record LIMIT 1"),
        ("evren_app_governance", "SELECT sys_id, data_source, status, candidate_ci, candidates FROM ingest.match_candidate "
                                 "LIMIT 1"),
        # 0042 (ADR-0047 K1.3): API istisna açar ve karar verir; uzlaştırıcı etkisini işaretler; denetçi okur
        ("evren_app_api", "BEGIN; INSERT INTO ingest.rule_exception (kind, data_source, source_key, reason, valid_until, "
                          "requested_by) VALUES ('ignore_record', 'BMC', 'yetki-sinamasi', 'yetki sınaması gerekçesi', "
                          "now() + interval '1 day', 'x'); ROLLBACK"),
        ("evren_app_api", "UPDATE ingest.rule_exception SET status = 'active', decided_by = 'y', decided_at = now(), "
                          "decision_note = 'yetki sınaması' WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.rule_exception SET status = 'expired', ended_at = now(), applied = false, "
                                 "applied_at = now() WHERE false"),
        ("evren_app_reconciler", "UPDATE ingest.match_candidate SET status = 'expired', decided_by = 'x', "
                                 "decided_at = now() WHERE false"),
        ("evren_auditor_ro", "SELECT kind, reason, requested_by, decided_by FROM ingest.rule_exception"),
        ("evren_app_governance", "SELECT kind, status, valid_until, ended_at FROM ingest.rule_exception"),
        # 0044 (ADR-0047 K1.5): uzlaştırıcı izi ve işi yazar; API ve denetçi ilerlemeyi okur
        ("evren_app_reconciler", "UPDATE meta.reconcile_fingerprint SET updated_at = now() WHERE false"),
        ("evren_app_reconciler", "UPDATE meta.rule_rollout SET done = done, status = 'done', finished_at = now() WHERE false"),
        ("evren_app_api", "SELECT status, done, total, change_files FROM meta.rule_rollout"),
        ("evren_auditor_ro", "SELECT name, first_seen_at FROM meta.applied_change_file"),
        # 0045 (ADR-0046 P1.3): görev çalışanı tetikleyen çalışmayı ve kaydı son gören çalışmayı okur
        ("evren_app_governance", "SELECT run_id, data_source, finished_at, completed, breaker_state FROM ingest.source_run "
                                 "LIMIT 1"),
        ("evren_app_governance", "SELECT data_source, source_key, last_seen, last_run FROM ingest.source_record LIMIT 1"),
        ("evren_app_api", "SELECT trigger, source_run, data_source FROM insight.quality_rule_run LIMIT 1"),
        # 0046 (ADR-0046 P1.4): görev çalışanı önceliği yazar ve ServiceNow'a gönderdiğini işaretler; API ve denetçi okur
        ("evren_app_governance", "UPDATE gov.task SET priority = priority, priority_basis = priority_basis, "
                                 "due_at = due_at, priority_sent = priority_sent WHERE false"),
        ("evren_app_api", "SELECT priority, priority_basis, priority_sent FROM gov.task LIMIT 1"),
        ("evren_auditor_ro", "SELECT priority, priority_basis FROM gov.task LIMIT 1"),
        # 0048 (ADR-0049 F1-29): API kuyruk kaydını atar ve toplu karar kimliğini yazar; denetçi okur
        ("evren_app_api", "UPDATE ingest.match_candidate SET assigned_user = NULL, assigned_group = NULL, assigned_by = NULL, "
                          "assigned_at = NULL, decision_batch = NULL WHERE false"),
        ("evren_auditor_ro", "SELECT assigned_user, assigned_group, decision_batch FROM ingest.match_candidate LIMIT 1"),
        # 0050 (ADR-0051 F1-12): uzlaştırıcı ServiceNow'daki elle değişikliği yazar; sn-sync geri yazdığını işaretler ve
        # son çekilen ServiceNow zamanını okur; API ve denetçi okur
        ("evren_app_reconciler", "SELECT count(*) FROM sync.sn_edit"),
        ("evren_app_sync", "UPDATE sync.sn_edit SET repushed_at = now() WHERE false"),
        ("evren_app_sync", "SELECT data_source, source_key, external_ids FROM ingest.source_record LIMIT 1"),
        # 0051 (ADR-0052): son çekilen ServiceNow zamanı artık kaynak kaydının bağlamında
        ("evren_app_sync", "SELECT source_key, context->>'sn_updated_on' FROM ingest.source_record LIMIT 1"),
        # 0052 (ADR-0053): kanıtı uzlaştırıcı yazar, API ve denetçi okur; görev çalışanı talep izdüşümünü okur
        ("evren_app_reconciler", "SELECT count(*) FROM ref.change_evidence"),
        ("evren_app_api", "SELECT number, kind, approval FROM ref.change_evidence LIMIT 1"),
        ("evren_auditor_ro", "SELECT count(*) FROM ref.change_evidence"),
        ("evren_app_governance", "SELECT request_number, requested_cpu, status FROM ingest.provisioning_record LIMIT 1"),
        # 0099 (ADR-0102): görev çalışanı ve API müşteri kapsamının dar görünümünü okur
        ("evren_app_governance", "SELECT customer_scope, scope_key, company FROM ingest.customer_scope_record LIMIT 1"),
        ("evren_app_api", "SELECT count(*) FROM ingest.customer_scope_record"),
        ("evren_app_reconciler", "SELECT context FROM ingest.source_record LIMIT 1"),
        ("evren_app_api", "SELECT attribute, outcome, edited_by FROM sync.sn_edit LIMIT 1"),
        ("evren_auditor_ro", "SELECT attribute, outcome, repushed_at FROM sync.sn_edit LIMIT 1"),
        # 0056 (ADR-0057): yedek aracı kayıt ekler, yedek anındaki sayıları okur, olayları yeniden yayına alır
        ("evren_app_backup", "INSERT INTO ops.backup_event (kind, status, backup_id, started_at, actor, size_bytes, "
                             "details) SELECT 'base', 'ok', 'x', now(), 'tool:test', 0, '{}' WHERE false"),
        ("evren_app_backup", "SELECT count(*) FROM cmdb.cmdb_ci"),
        ("evren_app_backup", "SELECT version FROM meta.schema_migration LIMIT 1"),
        ("evren_app_backup", "SELECT max(period_end) FROM audit.seal"),
        ("evren_app_backup", "UPDATE events.outbox SET published_at = NULL WHERE created_at > now()"),
        ("evren_app_api", "SELECT kind, status, details FROM ops.backup_event LIMIT 1"),
        ("evren_app_governance", "SELECT max(finished_at) FROM ops.backup_event"),
        ("evren_auditor_ro", "SELECT count(*) FROM ops.backup_event"),
        ("evren_app_governance", "SELECT last_archived_time, last_failed_time FROM pg_stat_archiver"),
        # 0057 (ADR-0058)
        ("evren_app_api", "SELECT * FROM audit.history_overview()"),
        ("evren_app_api", "SELECT max(period_end) FROM audit.history_purge WHERE tbl = 'audit.ci_change'"),
        ("evren_app_api", "SELECT tbl, online_months FROM meta.retention_policy"),
        ("evren_auditor_ro", "SELECT count(*) FROM ops.history_archive"),
        ("evren_auditor_ro", "SELECT count(*) FROM audit.history_purge"),
        ("evren_app_governance", "SELECT * FROM audit.history_ensure_partitions()"),
        ("evren_app_governance", "SELECT tbl FROM audit.history_overview()"),
        ("evren_app_archive", "SELECT count(*) FROM audit.ci_change"),
        ("evren_app_archive", "SELECT count(*) FROM gov.task_event"),
        ("evren_app_archive", "SELECT count(*) FROM audit.seal"),
        ("evren_app_archive", "INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, actor) "
                              "SELECT 'verify', 'ok', 'audit.ci_change', now(), now() + interval '1 day', 'x' WHERE false"),
        # 0058 (ADR-0059): API yönetir, görev çalışanı dağıtır ve teslim eder, Denetçi görür
        ("evren_app_api", "INSERT INTO events.webhook_subscription (name, url, event_types, classes, role, secret_enc, "
                          "secret_fingerprint, created_by) SELECT 'x', 'https://x.test/', '{cmdb.ci.changed.v1}', '{}', "
                          "'evren_integration', '\\x00', '0123456789ab', 'x' WHERE false"),
        ("evren_app_api", "UPDATE events.webhook_subscription SET status = 'paused', secret_enc = '\\x00', "
                          "updated_by = 'x', updated_at = now() WHERE false"),
        ("evren_app_api", "SELECT name, url, status, secret_fingerprint FROM events.webhook_subscription LIMIT 1"),
        ("evren_app_api", "INSERT INTO events.webhook_delivery (subscription, kind, requested_by) "
                          "SELECT 'x', 'ping', 'x' WHERE false"),
        ("evren_app_api", "UPDATE events.webhook_delivery SET next_try_at = now() WHERE false"),
        ("evren_app_governance", "SELECT secret_enc, role, url FROM events.webhook_subscription LIMIT 1"),
        ("evren_app_governance", "UPDATE events.webhook_subscription SET status = 'suspended', failures = 1 WHERE false"),
        ("evren_app_governance", "INSERT INTO events.webhook_delivery (subscription, kind, event_ids, event_count) "
                                 "SELECT 'x', 'events', '{1}', 1 WHERE false"),
        ("evren_app_governance", "UPDATE events.webhook_delivery SET status = 'delivered', attempts = 1 WHERE false"),
        ("evren_app_governance", "UPDATE events.outbox SET fanout_at = now() WHERE false"),
        ("evren_app_governance", "SELECT events.webhook_prune(1)"),
        ("evren_app_governance", "SELECT role, resource, operation, max_sensitivity, effect FROM iam.permission LIMIT 1"),
        ("evren_auditor_ro", "SELECT name, url, status FROM events.webhook_subscription LIMIT 1"),
        ("evren_auditor_ro", "SELECT count(*) FROM events.webhook_delivery"),
        # 0059 (ADR-0060)
        ("evren_app_api", "UPDATE gov.task SET transfer_to = 'evren', transfer_attempts = 0 WHERE false"),
        ("evren_app_governance", "UPDATE gov.task SET channel = 'evren', transfer_to = NULL, transfer_attempts = 1, "
                                 "transfer_note = 'x' WHERE false"),
        ("evren_auditor_ro", "SELECT transfer_to, transfer_attempts FROM gov.task LIMIT 1"),
        # 0060 (ADR-0061): API bağ kurar ve şimdi gönder ister; görev çalışanı değerlendirir, kanıtı sabitler, gönderir
        ("evren_app_api", "INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note, "
                          "created_by) SELECT 'CMDB-01', 1, 'x', 'daily', 'xxxxxxxxxx', 'x' WHERE false"),
        ("evren_app_api", "UPDATE gov.grc_link SET grc_control_id = 2, frequency = 'weekly', state = 'paused', "
                          "note = 'xxxxxxxxxx', updated_by = 'x', updated_at = now(), send_requested_at = now(), "
                          "send_requested_by = 'x' WHERE false"),
        ("evren_app_api", "SELECT count(*) FROM gov.grc_delivery d JOIN gov.grc_control c ON c.id = d.grc_control_id"),
        ("evren_app_governance", "INSERT INTO gov.grc_control (id, code, name) SELECT 1, 'x', 'x' WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_control SET present = false WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_link SET last_sent_at = now(), last_period = 'x', "
                                 "send_requested_at = NULL, send_requested_by = NULL WHERE false"),
        ("evren_app_governance", "INSERT INTO gov.grc_delivery (link, control, grc_control_id, period, trigger, "
                                 "requested_by, snapshot, sha256, status, sample_size, exceptions, body) SELECT 'x', "
                                 "'CMDB-01', 1, NULL, 'manual', 'x', 'x', 'x', 'pass', 1, 0, '{}' WHERE false"),
        ("evren_app_governance", "UPDATE gov.grc_delivery SET state = 'sent', attempts = 1, next_attempt_at = now(), "
                                 "last_error = NULL, grc_evidence_id = 1, grc_evidence_sha256 = NULL, "
                                 "grc_execution_id = 1, grc_finding_id = NULL, replayed = false, sent_at = now() "
                                 "WHERE false"),
        ("evren_app_governance", "INSERT INTO insight.evidence_snapshot (kind, generated_by, collection_status, content, "
                                 "content_sha256, note) SELECT 'grc_control', 'x', 'complete', '{}', 'x', NULL WHERE false"),
        ("evren_app_governance", "SELECT count(*) FROM insight.anomaly a JOIN meta.class_closure c "
                                 "ON c.descendant = a.kind WHERE a.status = 'open'"),
        ("evren_auditor_ro", "SELECT count(*) FROM gov.grc_link l JOIN gov.grc_delivery d ON d.link = l.sys_id"),
        # 0061 (ADR-0062): kademe görünümü görev çalışanına ve API'ye; kapatma işlevi yalnız görev çalışanına
        ("evren_app_governance", "SELECT ci_sys_id, band, observed_at FROM cmdb.ci_exposure_band LIMIT 1"),
        ("evren_app_api", "SELECT count(*) FROM cmdb.ci_exposure_band WHERE gov.exposure_rank(band) <= 1"),
        ("evren_app_governance", "SELECT gov.close_exposure_task(repeat('0', 32), 'high', 7)"),
        # 0072 (ADR-0076): eğilim anomalisini görev çalışanı açar; açık anomali ve çalışma sayısını okur
        ("evren_app_governance", "INSERT INTO insight.anomaly (kind, severity, data_source, details, explanation, "
                                 "window_start, window_end) SELECT 'health_decline', 'medium', NULL, '{}', 'x', now(), "
                                 "now() WHERE false"),
        ("evren_app_governance", "SELECT sys_id, kind, status, data_source, details, detected_at FROM insight.anomaly "
                                 "LIMIT 1"),
        ("evren_app_governance", "SELECT record_count, mode FROM ingest.source_run LIMIT 1"),
        # 0073 (ADR-0077): API süreç kaydı açar, iş notu ekler; denetçi okur
        ("evren_app_api", "INSERT INTO itsm.task (sys_class_name, number, short_description, state, active, opened_by, "
                          "sys_created_by, sys_updated_by) SELECT 'incident', 'INC0000001', 'x', 1, true, 'x', 'x', 'x' "
                          "WHERE false"),
        ("evren_app_api", "INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
                          "SELECT 'incident', 'work_notes', sys_id, 'x', 'x' FROM itsm.task WHERE false"),
        ("evren_auditor_ro", "SELECT count(*) FROM itsm.task t JOIN itsm.task_ci c ON c.task = t.sys_id"),
        ("evren_app_api", "UPDATE itsm.sysapproval_approver SET state = 'approved', acted_by = 'x', acted_at = now() "
                          "WHERE false"),
        ("evren_auditor_ro", "SELECT count(*) FROM itsm.sysapproval_approver"),
        # 0077 (ADR-0080): API iş süresini bağlar ve olaylarını yazar; görev çalışanı okur, işaret ve hedef anı yazar
        ("evren_app_api", "INSERT INTO itsm.task_sla (task, sla, sla_label, kind, schedule, duration_seconds, "
                          "start_time, resumed_at, planned_end_time, warn_time, sys_created_by, sys_updated_by) "
                          "SELECT sys_id, 'x1', 'xx', 'response', 'x1', 60, now(), now(), now(), now(), 'x', 'x' "
                          "FROM itsm.task WHERE false"),
        ("evren_app_api", "UPDATE itsm.task_sla SET stage = 'paused', business_elapsed = 10, resumed_at = NULL, "
                          "pause_time = now(), planned_end_time = NULL, warn_time = NULL WHERE false"),
        ("evren_app_governance", "SELECT t.number, s.sla_label FROM itsm.task_sla s JOIN itsm.task t ON t.sys_id = s.task "
                                 "LIMIT 1"),
        ("evren_app_governance", "UPDATE itsm.task_sla SET warned_at = now(), has_breached = true, breached_at = now(), "
                                 "planned_end_time = now(), warn_time = now() WHERE false"),
        ("evren_app_governance", "SELECT sys_created_on, \"group\" FROM itsm.sysapproval_approver LIMIT 1"),
        ("evren_auditor_ro", "SELECT count(*) FROM itsm.task_sla"),
        # 0079 (ADR-0082): geçmişi API (yetki denetimiyle), denetçi, mühürleyen görev çalışanı ve arşiv aracı okur
        ("evren_app_api", "SELECT count(*) FROM itsm.sys_audit"),
        ("evren_auditor_ro", "SELECT count(*) FROM audit.trail WHERE source = 'itsm'"),
        ("evren_app_governance", "SELECT id, sys_created_on, value_digest FROM itsm.sys_audit LIMIT 1"),
        ("evren_app_archive", "SELECT id, sys_created_on FROM itsm.sys_audit LIMIT 1"),
        # 0108 (C2.2): görev çalışanı atama bildirimi için kuyruğun yalnız atama sütunlarını okur
        ("evren_app_governance", "SELECT assigned_user, assigned_group, assigned_at FROM ingest.match_candidate LIMIT 1"),
        # 0110 (C2.5): ServiceNow'da ilişki silme ayarını API değiştirir; sn-sync silineni işaretler
        ("evren_app_api", "UPDATE sync.replica_setting SET delete_relations = delete_relations WHERE false"),
        ("evren_app_sync", "UPDATE sync.sn_rel_map SET state = 'deleted', deleted_at = now() WHERE false"),
    ],
)
def test_allowed_paths_work(role, statement):
    psql(f"SET ROLE {role}; {statement}")


def test_source_roles_seeded_and_rules_reference_roles_not_products():
    """ADR-0009: kurallar role bağlı; ürün değişimi kural tablolarına dokunmaz."""
    assert psql("SELECT role || ':' || lifecycle FROM ingest.data_source WHERE name = 'BMC'") == "Discovery:active"
    assert psql("SELECT kind FROM ingest.data_source WHERE name = 'Zabbix'") == "monitoring"
    assert psql("SELECT count(*) FROM meta.cmdb_reconciliation_definition") != "0"
    assert psql("SELECT count(*) FROM meta.cmdb_reconciliation_definition r "
                "JOIN ingest.data_source d ON d.name = r.role WHERE d.name <> 'Manual'") == "0"
    with pytest.raises(SqlError, match="foreign key"):
        psql("INSERT INTO meta.cmdb_reconciliation_definition (applies_to, role, priority) VALUES ('cmdb_ci', 'BMC', 1)")
    with pytest.raises(SqlError, match="foreign key"):
        psql("INSERT INTO meta.cmdb_datasource_refresh (applies_to, role, effective_duration) "
             "VALUES ('cmdb_ci', 'vCenter', interval '1 day')")


def test_rule_rollback_is_written_only_at_publish_and_links_are_immutable():
    """K1.4 (göç 0043): ters işlemler yalnız yayında yazılır; geri alma bağı değişmez; bir set için tek geri alma."""
    base = ("INSERT INTO meta.schema_change_set (sys_id, name, created_by, approved_by, approved_on, state) VALUES "
            "('{a}', 'Sınama A', 'hazirlayan', 'onaylayan', now(), 'approved');")
    a, b, c = "aa" + "0" * 30, "bb" + "0" * 30, "cc" + "0" * 30
    publish = ("UPDATE meta.schema_change_set SET state = 'published', published_by = 'onaylayan', published_on = now(), "
               "artifact = 'x', artifact_sha256 = repeat('a', 64), rollback = '[]' WHERE sys_id = '{a}';")
    # Yayında yazılır
    psql("BEGIN; " + base.format(a=a) + publish.format(a=a) + " ROLLBACK;")
    # Taslakta ters işlem olamaz; yayından sonra değişmez
    with pytest.raises(SqlError, match="rollback_published"):
        psql("INSERT INTO meta.schema_change_set (name, created_by, rollback) VALUES ('x', 'y', '[]')")
    with pytest.raises(SqlError, match="Ters işlemler yalnızca yayında"):
        psql("BEGIN; " + base.format(a=a) + "UPDATE meta.schema_change_set SET rollback = '[]' "
             f"WHERE sys_id = '{a}'; ROLLBACK;")
    # Geri alma bağı değişmez ve aynı set için ikinci (reddedilmemiş) geri alma açılamaz
    two = (base.format(a=a) + publish.format(a=a)
           + f"INSERT INTO meta.schema_change_set (sys_id, name, created_by, reverts) VALUES ('{b}', 'Geri al A', 'h', '{a}');")
    with pytest.raises(SqlError, match="Geri alma bağı değiştirilemez"):
        psql("BEGIN; " + two + f"UPDATE meta.schema_change_set SET reverts = NULL WHERE sys_id = '{b}'; ROLLBACK;")
    with pytest.raises(SqlError, match="schema_change_set_one_revert"):
        psql("BEGIN; " + two + f"INSERT INTO meta.schema_change_set (sys_id, name, created_by, reverts) "
             f"VALUES ('{c}', 'Geri al A 2', 'h', '{a}'); ROLLBACK;")
    # Reddedilen geri alma taslağından sonra yenisi açılabilir
    psql("BEGIN; " + two + f"UPDATE meta.schema_change_set SET state = 'rejected', rejected_by = 'r', rejected_on = now() "
         f"WHERE sys_id = '{b}'; INSERT INTO meta.schema_change_set (sys_id, name, created_by, reverts) "
         f"VALUES ('{c}', 'Geri al A 2', 'h', '{a}'); ROLLBACK;")


def test_source_run_trigger_needs_run_and_one_request_per_rule():
    """P1.3 (göç 0045): kaynak çalışması tetiği çalışmayı ve kaynağı yazar; bir kural için tek bekleyen istek."""
    rule = ("INSERT INTO insight.quality_rule (sys_id, name, check_kind, scope_class, dimension, task_title, created_by) "
            "VALUES (repeat('e', 32), 'Tetik sınaması', 'missing_fields', 'cmdb_ci_server', 'completeness', "
            "'Sınama görevi', 'x');")
    ok = ("INSERT INTO insight.quality_rule_run (rule, trigger, status, source_run, data_source) "
          "VALUES (repeat('e', 32), 'source_run', 'requested', gen_random_uuid(), 'Zabbix');")
    psql("BEGIN; " + rule + ok + " ROLLBACK;")
    with pytest.raises(SqlError, match="quality_rule_run_source_check"):
        psql("BEGIN; " + rule + "INSERT INTO insight.quality_rule_run (rule, trigger, status) "
             "VALUES (repeat('e', 32), 'source_run', 'requested'); ROLLBACK;")
    with pytest.raises(SqlError, match="quality_rule_run_source_check"):
        psql("BEGIN; " + rule + "INSERT INTO insight.quality_rule_run (rule, trigger, status, source_run, data_source) "
             "VALUES (repeat('e', 32), 'manual', 'requested', gen_random_uuid(), 'Zabbix'); ROLLBACK;")
    with pytest.raises(SqlError, match="quality_rule_run_one_request"):
        psql("BEGIN; " + rule + ok + "INSERT INTO insight.quality_rule_run (rule, trigger, status) "
             "VALUES (repeat('e', 32), 'manual', 'requested'); ROLLBACK;")
    # Zamanlanmış çalışma (doğrudan 'running') bekleyen istekle çakışmaz
    psql("BEGIN; " + rule + ok + "INSERT INTO insight.quality_rule_run (rule, trigger) VALUES (repeat('e', 32), "
         "'schedule'); ROLLBACK;")


def test_product_swap_lifecycle_constraints():
    # Aynı rolde aynı sırayla yazan ikinci ürün reddedilir (uzlaştırma sırası belirsiz kalırdı)
    with pytest.raises(SqlError, match="data_source_role_rank_writer"):
        psql("INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank) "
             "VALUES ('YeniKesif', 'Yeni keşif', 'discovery', 'Discovery', 1)")
    # Gölge modda aynı sıra serbest; rolsüz veya geçersiz yaşam döngüsü reddedilir
    psql("BEGIN; INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle) "
         "VALUES ('YeniKesif', 'Yeni keşif', 'discovery', 'Discovery', 1, 'shadow'); ROLLBACK;")
    with pytest.raises(SqlError, match=r"not-null|null value"):
        psql("INSERT INTO ingest.data_source (name, label_tr, kind) VALUES ('Rolsuz', 'x', 'discovery')")
    with pytest.raises(SqlError, match="check constraint"):
        psql("INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle) "
             "VALUES ('Hatali', 'x', 'discovery', 'Discovery', 5, 'paused')")


def test_data_model_seeded_with_rules_and_dependent_choices(metadata):
    """U4 (ADR-0019): sınıf kütüphanesi, bağımlı yaşam döngüsü değerleri ve izinli ilişki kuralları tohumlanır."""
    assert int(psql("SELECT count(*) FROM meta.sys_db_object WHERE is_cmdb_class")) == len(metadata.classes)
    assert int(psql("SELECT count(*) FROM meta.cmdb_rel_rule")) == len(metadata.relationship_rules["rules"])
    assert psql("SELECT dependent_value FROM meta.sys_choice WHERE name = 'cmdb_ci' "
                "AND element = 'life_cycle_stage_status' AND value = 'In Use'") == "Operational"
    # sn görünümü yeni sınıflarda da ServiceNow adıyla sorgulanır
    assert psql("SELECT count(*) FROM sn.cmdb_ci_kubernetes_pod") == "0"
    with pytest.raises(SqlError, match="foreign key"):  # tanımsız sınıfa kural yazılamaz
        psql("INSERT INTO meta.cmdb_rel_rule (parent_class, rel_type, child_class) "
             "VALUES ('cmdb_ci_yok', 'Runs on::Runs', 'cmdb_ci')")


def test_credential_view_has_no_secret_column():
    """0018: kimlik görünümünde belirteç özeti yoktur (U5.3)."""
    cols = psql("SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns "
                "WHERE table_schema = 'ingest' AND table_name = 'connector_credential_status'")
    assert "token_sha256" not in cols and "token_hint" in cols and cols.endswith("state")
    assert psql("SELECT count(*) FROM iam.permission WHERE resource = 'data_source' AND operation = 'connector_read'") == "2"
    assert psql("SELECT string_agg(role, ',') FROM iam.permission WHERE operation = 'attest'") == "evren_ci_owner"
    assert psql("SELECT string_agg(role, ',') FROM iam.permission WHERE operation = 'retire'") == "evren_data_steward"


INSTANCE = ("INSERT INTO ingest.connector_instance (name, connector, data_source, schedule, schedule_tz, "
            "max_runtime_minutes, runner_id, seen_at) VALUES ('test-zbx', 'zabbix', 'Zabbix', '15 */2 * * *', "
            "'Europe/Istanbul', 60, 'r1', now()) ON CONFLICT (name) DO UPDATE SET seen_at = now()")


@pytest.fixture
def connector_instance():
    psql(INSTANCE)
    yield "test-zbx"
    psql("DELETE FROM ingest.connector_run_request WHERE instance = 'test-zbx'; "
         "DELETE FROM ingest.connector_instance WHERE name = 'test-zbx'")


def api_request(extra: str = "") -> str:
    return psql("SET ROLE evren_app_api; INSERT INTO ingest.connector_run_request (instance, data_source, mode, "
                f"requested_by, note) VALUES ('test-zbx', 'Zabbix', 'snapshot', 'ayse', 'deneme'){extra} RETURNING id"
                ).splitlines()[-1]


def test_api_run_request_is_manual_and_single_active(connector_instance):
    """0019: API'nin isteği 'manual' kökenli ve 'bekliyor' doğar; örnek başına tek etkin istek."""
    rid = api_request()
    assert psql(f"SELECT origin || ':' || status FROM ingest.connector_run_request WHERE id = '{rid}'") == \
        "manual:pending"
    with pytest.raises(SqlError, match="connector_run_request_active"):
        api_request()
    with pytest.raises(SqlError, match="bu veri kaynağına ait değil"):  # örnek başka kaynağın
        psql("SET ROLE evren_app_api; INSERT INTO ingest.connector_run_request (instance, data_source, "
             "requested_by) VALUES ('test-zbx', 'BMC', 'x')")
    with pytest.raises(SqlError, match="check constraint"):  # since yalnızca delta ile
        psql("SET ROLE evren_app_api; INSERT INTO ingest.connector_run_request (instance, data_source, mode, since, "
             "requested_by) VALUES ('test-zbx', 'Zabbix', 'snapshot', now(), 'x')")


def test_run_request_transitions_are_enforced(connector_instance):
    rid = api_request()
    run = "SET ROLE evren_app_connector; UPDATE ingest.connector_run_request SET "
    with pytest.raises(SqlError, match="geçersiz durum geçişi"):
        psql(run + f"status = 'succeeded', finished_at = now() WHERE id = '{rid}'")
    with pytest.raises(SqlError, match="check constraint"):  # yürümeye geçerken çalıştırıcı ve run_id zorunlu
        psql(run + f"status = 'running' WHERE id = '{rid}'")
    psql(run + f"status = 'running', claimed_by = 'r1', started_at = now(), run_id = gen_random_uuid() "
               f"WHERE id = '{rid}'")
    with pytest.raises(SqlError, match="değiştirilemez"):
        psql(run + f"claimed_by = 'r2' WHERE id = '{rid}'")
    psql(run + f"status = 'succeeded', finished_at = now(), exit_code = 0, summary = '{{\"sent\": 5}}' "
               f"WHERE id = '{rid}'")
    with pytest.raises(SqlError, match="sonuçlanmış"):
        psql(run + f"status = 'failed' WHERE id = '{rid}'")
    with pytest.raises(SqlError, match="sonuçlanmış"):  # sahibi bile değiştiremez
        psql(f"UPDATE ingest.connector_run_request SET note = 'x' WHERE id = '{rid}'")


def test_cancel_function_and_schedule_slot(connector_instance):
    rid = api_request()
    assert psql(f"SET ROLE evren_app_api; SELECT ingest.cancel_connector_run_request('{rid}', 'ayse')"
                ).splitlines()[-1] == "cancelled"
    assert psql(f"SELECT status, cancel_requested_by FROM ingest.connector_run_request WHERE id = '{rid}'") == \
        "cancelled|ayse"
    assert psql("SELECT count(*) FROM audit.security_event WHERE action = 'connector_run_cancel' "
                f"AND resource = 'connector_run_request:{rid}'") == "1"
    assert psql(f"SET ROLE evren_app_api; SELECT ingest.cancel_connector_run_request('{rid}', 'ayse')"
                ).splitlines()[-1] == "final"  # sonuçlanmış: değişiklik ve denetim kaydı yok
    # yürüyen istek: yalnızca iptal isteği yazılır, durum çalıştırıcıda
    rid = api_request()
    psql("SET ROLE evren_app_connector; UPDATE ingest.connector_run_request SET status = 'running', "
         f"claimed_by = 'r1', started_at = now(), run_id = gen_random_uuid() WHERE id = '{rid}'")
    assert psql(f"SET ROLE evren_app_api; SELECT ingest.cancel_connector_run_request('{rid}', 'ayse')"
                ).splitlines()[-1] == "running"
    assert psql(f"SELECT cancel_requested_by IS NOT NULL FROM ingest.connector_run_request WHERE id = '{rid}'") == "t"
    psql("SET ROLE evren_app_connector; UPDATE ingest.connector_run_request SET status = 'cancelled', "
         f"finished_at = now() WHERE id = '{rid}'")
    # zamanlanmış dakika bir kez açılır (birden çok çalıştırıcı)
    slot = ("SET ROLE evren_app_connector; INSERT INTO ingest.connector_run_request (instance, data_source, origin, "
            "scheduled_for, requested_by) VALUES ('test-zbx', 'Zabbix', 'schedule', '2026-11-26 10:15+03', "
            "'zamanlayici') ON CONFLICT DO NOTHING RETURNING id")
    assert psql(slot)
    psql("UPDATE ingest.connector_run_request SET status = 'rejected', finished_at = now() "
         "WHERE instance = 'test-zbx' AND status = 'pending'")
    assert psql(slot) == ""
    with pytest.raises(SqlError, match="check constraint"):  # zamanlanmış istek dakikasız olamaz
        psql("SET ROLE evren_app_connector; INSERT INTO ingest.connector_run_request (instance, data_source, origin, "
             "requested_by) VALUES ('test-zbx', 'Zabbix', 'schedule', 'z')")


def test_credential_functions_validate_and_audit():
    """0019: kimlik yalnızca özetle verilir; emekli/tanımsız kaynağa ve bozuk özete kimlik yok; denetim kaydı."""
    cred = f"test-api-{uuid.uuid4().hex[:8]}"  # denetim kaydı silinmez: her çalışmada yeni ad
    issue = ("SET ROLE evren_app_api; SELECT ingest.issue_connector_credential('{n}', '{ds}', {h}, 'abcd', 100, "
             "{d}, 'ayse')")
    try:
        assert psql(issue.format(n=cred, ds="Zabbix", h="repeat('b', 64)", d=30))
        assert psql("SELECT token_sha256 = repeat('b', 64) AND created_by = 'ayse' AND "
                    "expires_at BETWEEN now() + interval '29 days' AND now() + interval '31 days' "
                    f"FROM ingest.connector_credential WHERE name = '{cred}'") == "t"
        for name, ds, digest, days, err in [
                ("test-api-c2", "Zabbix", "'kisa'", 30, "özeti geçersiz"),
                ("test-api-c2", "Yok", "repeat('c', 64)", 30, "tanımsız"),
                ("test-api-c2", "Zabbix", "repeat('c', 64)", 731, "730"),
                (cred, "Zabbix", "repeat('c', 64)", 30, "unique")]:
            with pytest.raises(SqlError, match=err):
                psql(issue.format(n=name, ds=ds, h=digest, d=days))
        psql("UPDATE ingest.data_source SET lifecycle = 'retired' WHERE name = 'ServiceNowChange'")
        with pytest.raises(SqlError, match="emekli"):
            psql(issue.format(n="test-api-c3", ds="ServiceNowChange", h="repeat('d', 64)", d=30))
        rev = f"SET ROLE evren_app_api; SELECT ingest.revoke_connector_credential('{cred}', 'mehmet')"
        assert psql(rev).splitlines()[-1] == "Zabbix"
        assert psql(rev) == ""  # zaten iptal
        assert psql("SELECT string_agg(action || ':' || principal, ',' ORDER BY id) FROM audit.security_event "
                    f"WHERE resource = 'connector_credential:{cred}'") == \
            "connector_credential_issue:ayse,connector_credential_revoke:mehmet"
    finally:
        psql("UPDATE ingest.data_source SET lifecycle = 'active' WHERE name = 'ServiceNowChange'; "
             "DELETE FROM ingest.connector_credential WHERE name LIKE 'test-api-%'")


def test_reconciler_reference_grants_match_reference_tables():
    """0020/0021: uzlaştırıcının ref sütun yetkileri evren_core.reference.ROLE_TABLES (referans ve değişiklik
    tabloları) ile birebir (ADR-0022, ADR-0025). 0089 (ADR-0090): panelden yönetilen tablolarda satırı ``source =
    'evren'`` ile ekler. Kaynağı yalnız yetkili kaynağı Evren olan tabloda (konum) günceller: ServiceNow'dan gelen satırı
    onaylı ilk düzenlemede devralır (0095, ADR-0098)."""
    from evren_core.refdata import TABLES as PANEL_TABLES
    from evren_core.reference import DIRECTORY_TABLES, OWNED_BY_EVREN, ROLE_TABLES

    rows = psql("""SELECT table_name || ':' || privilege_type || ':' || string_agg(column_name, ',' ORDER BY column_name)
                     FROM information_schema.column_privileges
                    WHERE grantee = 'evren_app_reconciler' AND table_schema = 'ref'
                      AND privilege_type IN ('INSERT', 'UPDATE')
                    GROUP BY table_name, privilege_type ORDER BY 1""").splitlines()
    expected = []
    for t in ROLE_TABLES.values():
        cols = set(t.columns) | {"sys_updated_on"}
        if not t.keyed:  # 0052 (ADR-0053): kanıt satırı kaynağını ve çözülen CI'ı da taşır; kaynak değişmez
            cols |= {"ci_sys_id"}
            expected += [f"{t.db_table}:INSERT:{','.join(sorted(cols | {'sys_id', 'data_source', 'source_key'}))}",
                         f"{t.db_table}:UPDATE:{','.join(sorted(cols))}"]
            continue
        insert = cols | {"sys_id"} | ({"source"} if t.name in PANEL_TABLES else set())
        # 0096 (ADR-0099): kanonik eşlemeyi yalnız uzlaştırıcı yazar (panelden yönetilen beş tablo)
        update = cols | ({"source"} if t.name in OWNED_BY_EVREN else set()) | ({"canonical"} if t.name in PANEL_TABLES
                                                                              else set())
        # 0098 (ADR-0101): dizin alımı kişi, grup ve üyeliği bağlar ve kaynağını 'entra' yapar (devralma)
        if t.name in DIRECTORY_TABLES:
            directory = {"source"} | ({"entra_oid"} if t.name == "sys_user" else set())
            insert |= directory | ({"entra_group_id"} if t.name == "sys_user_group" else set())
            update |= directory
        expected += [f"{t.db_table}:INSERT:{','.join(sorted(insert))}",
                     f"{t.db_table}:UPDATE:{','.join(sorted(update))}"]
    assert rows == sorted(expected)


def test_reconciler_removes_only_servicenow_memberships():
    """0092 (C1.9d, ADR-0091), 0098 (ADR-0101): uzlaştırıcı ServiceNow ve dizin üyeliğini kaldırabilir; Evren üyeliğini
    değiştiremez, kaldıramaz ve yazamaz (tetikleyici). Göçten önce var olan üyelik Evren üyeliğidir; yeni satırın varsayılanı ServiceNow."""
    setup = ("INSERT INTO ref.sys_user (sys_id, user_name) VALUES (repeat('7', 32), 'uyelik.sinama'); "
             "INSERT INTO ref.sys_user_group (sys_id, name) VALUES (repeat('8', 32), 'Üyelik sınama'); ")
    assert psql("BEGIN; " + setup + "INSERT INTO ref.sys_user_grmember (sys_id, \"group\", \"user\") VALUES "
                "(repeat('9', 32), repeat('8', 32), repeat('7', 32)); SET LOCAL ROLE evren_app_reconciler; "
                "DELETE FROM ref.sys_user_grmember WHERE sys_id = repeat('9', 32) RETURNING source; ROLLBACK") \
        == "servicenow"
    for statement in ("DELETE FROM ref.sys_user_grmember WHERE sys_id = repeat('9', 32)",
                      "UPDATE ref.sys_user_grmember SET sys_updated_on = now() WHERE sys_id = repeat('9', 32)"):
        with pytest.raises(SqlError, match="Evren üyeliği alımla değiştirilemez"):
            psql("BEGIN; " + setup + "INSERT INTO ref.sys_user_grmember (sys_id, \"group\", \"user\", source) VALUES "
                 "(repeat('9', 32), repeat('8', 32), repeat('7', 32), 'evren'); SET LOCAL ROLE evren_app_reconciler; "
                 + statement + "; ROLLBACK")
    # 0098 (ADR-0101): dizin üyeliği alımla kaldırılır; alım Evren üyeliği yazamaz ve ServiceNow üyeliğini Evren'e çeviremez
    assert psql("BEGIN; " + setup + "INSERT INTO ref.sys_user_grmember (sys_id, \"group\", \"user\", source) VALUES "
                "(repeat('9', 32), repeat('8', 32), repeat('7', 32), 'entra'); SET LOCAL ROLE evren_app_reconciler; "
                "DELETE FROM ref.sys_user_grmember WHERE sys_id = repeat('9', 32) RETURNING source; ROLLBACK") == "entra"
    for statement in ("INSERT INTO ref.sys_user_grmember (sys_id, \"group\", \"user\", source) VALUES "
                      "(repeat('6', 32), repeat('8', 32), repeat('7', 32), 'evren')",
                      "UPDATE ref.sys_user_grmember SET source = 'evren' WHERE sys_id = repeat('9', 32)"):
        with pytest.raises(SqlError, match="Alım Evren üyeliği yazamaz"):
            psql("BEGIN; " + setup + "INSERT INTO ref.sys_user_grmember (sys_id, \"group\", \"user\") VALUES "
                 "(repeat('9', 32), repeat('8', 32), repeat('7', 32)); SET LOCAL ROLE evren_app_reconciler; "
                 + statement + "; ROLLBACK")


def test_api_inserts_only_test_notifications():
    """0035 (ADR-0040): bildirimleri görev çalışanı üretir; API yalnızca kanal sınaması için "test" ekler. Bildirim ve
    okundu bilgisi değiştirilemez."""
    psql("BEGIN; SET LOCAL ROLE evren_app_api; INSERT INTO notify.notification (kind, audience_kind, audience, title, "
         "source, dedup_key) VALUES ('test', 'role', 'evren_operator', 'Sınama', 'test', 'test:pg-izinli'); ROLLBACK")
    with pytest.raises(SqlError, match="yalnızca sınama"):
        psql("SET ROLE evren_app_api; INSERT INTO notify.notification (kind, audience_kind, audience, title, source, "
             "dedup_key) VALUES ('task_assigned', 'role', 'evren_operator', 'Sahte görev', 'x', 'test:pg-sahte')")
    with pytest.raises(SqlError, match="değiştirilemez"):
        psql("BEGIN; INSERT INTO notify.notification (kind, audience_kind, audience, title, source, dedup_key) "
             "VALUES ('test', 'role', 'evren_operator', 'Sınama', 'test', 'test:pg-degisiklik'); "
             "UPDATE notify.notification SET title = 'değişti' WHERE dedup_key = 'test:pg-degisiklik'; ROLLBACK")


def test_webhook_subscription_binds_only_machine_roles():
    """ADR-0059: abonelik kişi rolüne bağlanamaz (görünürlüğü makine rolü belirler; izni panelden değişmez)."""
    with pytest.raises(SqlError, match="makine rolüne"):
        psql("INSERT INTO events.webhook_subscription (name, url, event_types, role, secret_enc, secret_fingerprint, "
             "created_by) VALUES ('kişi rolü', 'https://x.test/', '{cmdb.ci.changed.v1}', 'evren_reader', '\\x00', "
             "'0123456789ab', 'test')")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO events.webhook_subscription (name, url, event_types, role, secret_enc, secret_fingerprint, "
             "created_by) VALUES ('düz http', 'http://x.test/', '{cmdb.ci.changed.v1}', 'evren_integration', "
             "'\\x00', '0123456789ab', 'test')")


def test_policy_role_and_operation_are_seeded():
    """Z1.3 (ADR-0067): Politika yöneticisi okuyucuyu içerir, politika hazırlar ve onaylar; şema izni yoktur.
    Değişiklik setinde set_policy işlemi kabul edilir, tanımsız işlem reddedilir; dört göz kısıtı aynen geçerli."""
    perms = psql("SELECT string_agg(resource || ':' || operation, ',' ORDER BY operation) FROM iam.permission "
                 "WHERE role = 'evren_policy_manager'")
    assert perms == "policy:policy_approve,policy:policy_draft"
    assert psql("SELECT contains FROM iam.role_contains WHERE role = 'evren_policy_manager'") == "evren_reader"
    assert psql("SELECT count(*) FROM iam.permission WHERE role = 'evren_config_manager' AND resource = 'policy'") == "2"
    sid = psql("INSERT INTO meta.schema_change_set (name, created_by) VALUES ('politika', 'p1') RETURNING sys_id")
    psql("INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element, payload) "
         f"VALUES ('{sid}', 1, 'set_policy', 'change_risk', 'stale_days', '{{\"value\": 45}}')")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, payload) "
             f"VALUES ('{sid}', 2, 'drop_policy', 'change_risk', '{{}}')")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO iam.permission (role, resource, operation, max_sensitivity) "
             "VALUES ('evren_reader', 'policy', 'policy_delete', 'internal')")


def test_license_role_and_history_guard():
    """Z1.6 (ADR-0071): Lisans yöneticisi okuyucuyu içerir; lisans okuma ve yazma izni yalnız onda, denetçi ve yapılandırma
    yöneticisi okur. Geçmiş yalnız eklenir; tutarsız hak (abonelikte bitiş yok, bitiş başlangıçtan önce) reddedilir."""
    perms = psql("SELECT string_agg(role || ':' || operation, ',' ORDER BY role, operation) FROM iam.permission "
                 "WHERE resource = 'license'")
    assert perms == ("evren_auditor:read,evren_config_manager:read,evren_license_manager:read,"
                     "evren_license_manager:write")
    assert psql("SELECT contains FROM iam.role_contains WHERE role = 'evren_license_manager'") == "evren_reader"
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO sam.alm_license (display_name, product, license_metric, license_type, purchased_rights, "
             "created_by, updated_by) VALUES ('Abonelik', 'rhel', 'installation', 'subscription', 1, 'x', 'x')")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO sam.alm_license (display_name, product, license_metric, purchased_rights, start_date, end_date, "
             "created_by, updated_by) VALUES ('Tarih', 'rhel', 'installation', 1, '2026-12-01', '2026-01-01', 'x', 'x')")
    lid = psql("INSERT INTO sam.alm_license (display_name, product, license_metric, purchased_rights, created_by, "
               "updated_by) VALUES ('Geçmiş', 'rhel', 'installation', 1, 'x', 'x') RETURNING sys_id")
    hid = psql(f"INSERT INTO sam.alm_license_history (license, action, by, after) VALUES ('{lid}', 'create', 'x', "
               "'{}') RETURNING id")
    with pytest.raises(SqlError, match="değiştirilemez"):
        psql(f"UPDATE sam.alm_license_history SET note = 'x' WHERE id = {hid}")


def _retention_value(**override) -> str:
    """metadata/retention.yaml tabloları; ``override`` tablo → değiştirilecek alanlar (JSON, SQL metni olarak)."""
    import json as _json

    import yaml as _yaml
    doc = _yaml.safe_load((Path(__file__).resolve().parents[3] / "metadata" / "retention.yaml").read_text("utf-8"))
    rows = [{**t, **override.get(t["table"], {})} for t in doc["tables"]]
    return _json.dumps({"value": rows}, ensure_ascii=False).replace("'", "''")


def test_policy_in_force_view_and_retention_apply_only_from_published_set():
    """Z1.3b (göç 0065): servisler yayınlanmış politika işlemlerini dar görünümden okur; saklama işlevi
    değeri onaylı setten okur (çağırandan değil), dağıtılmış setleri atlar ve politika sınırlarını yeniden denetler."""
    sid = "ab" + "0" * 30
    publish = (f"INSERT INTO meta.schema_change_set (sys_id, name, created_by) VALUES "
               f"('{sid}', 'Saklama sınaması', 'hazirlayan');"
               "INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element, payload) "
               f"VALUES ('{sid}', 1, 'set_policy', 'retention', 'tables', '{{payload}}'), "
               f"('{sid}', 2, 'set_policy', 'retention', 'partitions', '{{\"value\": {{\"months_ahead\": 6}}}}');"
               f"UPDATE meta.schema_change_set SET state = 'in_review' WHERE sys_id = '{sid}';"
               "UPDATE meta.schema_change_set SET state = 'approved', approved_by = 'onaylayan', approved_on = now() "
               f"WHERE sys_id = '{sid}';"
               "UPDATE meta.schema_change_set SET state = 'published', published_by = 'onaylayan', published_on = now(), "
               f"artifact_name = '202612010900-ab000000-saklama-sinama.yaml', artifact = 'x', artifact_sha256 = repeat('a', 64) "
               f"WHERE sys_id = '{sid}';")
    read = ("SELECT online_months || '/' || archive_years || '/' || months_ahead FROM meta.retention_policy "
            "WHERE tbl = 'audit.ci_change';")
    ok = publish.replace("{payload}", _retention_value(**{"audit.ci_change": {"online_months": 30}}))
    out = psql("BEGIN; " + ok + "SET ROLE evren_app_governance; "
               "SELECT count(*) FROM meta.policy_in_force WHERE change_set = '" + sid + "';"
               "SELECT meta.apply_published_retention(ARRAY[]::text[]); "
               "SELECT meta.apply_published_retention(ARRAY[]::text[]); RESET ROLE; " + read + " ROLLBACK;")
    # Saklama satırları months_ahead ile değişir (E1.5'te süreç geçmişiyle bir satır arttı); ikinci çağrı değiştirmez
    assert out.splitlines() == ["2", "7", "0", "30/10/6"]
    # Dağıtılmış sayılan set atlanır: dosyadaki değer kalır
    out = psql("BEGIN; " + ok + "SET ROLE evren_app_api; "
               "SELECT meta.apply_published_retention(ARRAY['202612010900-ab000000-saklama-sinama.yaml']); "
               "RESET ROLE; " + read + " ROLLBACK;")
    assert out.splitlines() == ["0", "24/10/3"]
    # Sınır dışı değer (doğrulayıcıyı atlayan bir yazım) işlevde reddedilir
    short = publish.replace("{payload}", _retention_value(**{"audit.ci_change": {"online_months": 6}}))
    with pytest.raises(SqlError, match="sınır dışında"):
        psql("BEGIN; " + short + "SELECT meta.apply_published_retention(ARRAY[]::text[]); ROLLBACK;")
    # Uzlaştırıcı görünümü okur, işlevi çağıramaz; görev çalışanı saklama tablosuna doğrudan yazamaz
    assert psql("SET ROLE evren_app_reconciler; SELECT count(*) >= 0 FROM meta.policy_in_force") == "t"
    with pytest.raises(SqlError, match="permission denied"):
        psql("SET ROLE evren_app_reconciler; SELECT meta.apply_published_retention(ARRAY[]::text[])")
    with pytest.raises(SqlError, match="permission denied"):
        psql("SET ROLE evren_app_governance; UPDATE meta.retention_policy SET online_months = 13")


def test_task_record_and_journal_guards_hold_even_for_owner():
    """0073 (ADR-0077): süreç kaydı silinmez (kapanır), sınıf ve numara değişmez; günlük değiştirilemez."""
    psql("INSERT INTO itsm.task (sys_id, sys_class_name, number, short_description, state, opened_by, sys_created_by, "
         "sys_updated_by) VALUES ('ffff0000000000000000000000000073', 'incident', 'INC7300001', 'koruma', 1, 'x', 'x', 'x') "
         "ON CONFLICT DO NOTHING")
    psql("INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
         "VALUES ('incident', 'work_notes', 'ffff0000000000000000000000000073', 'not', 'x')")
    for statement in ("DELETE FROM itsm.task WHERE number = 'INC7300001'",
                      "UPDATE itsm.task SET sys_class_name = 'problem' WHERE number = 'INC7300001'",
                      "UPDATE itsm.sys_journal_field SET value = 'değişti' "
                      "WHERE element_id = 'ffff0000000000000000000000000073'",
                      "UPDATE itsm.task SET active = false WHERE number = 'INC7300001'"):
        with pytest.raises(SqlError):
            psql(statement)
    psql("UPDATE itsm.task SET short_description = 'koruma 2' WHERE number = 'INC7300001'")
    assert psql("SELECT sys_mod_count > 0 FROM itsm.task WHERE number = 'INC7300001'").strip() == "t"
    # 0079 (ADR-0082): kapalı kaydın alanları sahibi için de değişmez; yeniden açma ve not damgası geçer
    psql("UPDATE itsm.task SET active = false, state = 7, closed_at = now(), closed_by = 'x' WHERE number = 'INC7300001'")
    with pytest.raises(SqlError, match="kapalı kayıt değiştirilemez"):
        psql("UPDATE itsm.task SET short_description = 'kapandıktan sonra' WHERE number = 'INC7300001'")
    with pytest.raises(SqlError, match="kapalı kayıt değiştirilemez"):
        psql("UPDATE itsm.task SET class_attributes = '{\"close_notes\": \"sonradan\"}' WHERE number = 'INC7300001'")
    psql("UPDATE itsm.task SET sys_updated_on = now(), sys_updated_by = 'not' WHERE number = 'INC7300001'")
    psql("UPDATE itsm.task SET active = true, state = 2, closed_at = NULL, closed_by = NULL WHERE number = 'INC7300001'")


def test_approval_lines_cannot_be_deleted_or_changed_after_decision():
    """0076 (ADR-0079): onay satırı silinmez; karara bağlanan satır sahibi için de değişmez; ret gerekçesiz olamaz."""
    import uuid

    task, sid, num = uuid.uuid4().hex, uuid.uuid4().hex, f"CHG{uuid.uuid4().int % 10**7:07d}"
    psql("INSERT INTO itsm.task (sys_id, sys_class_name, number, short_description, state, opened_by, sys_created_by, "
         f"sys_updated_by) VALUES ('{task}', 'change_request', '{num}', 'onay', -3, 'x', 'x', 'x')")
    psql("INSERT INTO itsm.sysapproval_approver (sys_id, sysapproval, source_table, requested_by, sys_created_by, "
         f"sys_updated_by) VALUES ('{sid}', '{task}', 'change_request', 'x', 'x', 'x')")
    line = f"sys_id = '{sid}'"
    for statement in (f"DELETE FROM itsm.sysapproval_approver WHERE {line}",
                      f"UPDATE itsm.sysapproval_approver SET iteration = 2 WHERE {line}",
                      f"UPDATE itsm.sysapproval_approver SET state = 'rejected', acted_by = 'y', acted_at = now(), "
                      f"comments = 'kısa' WHERE {line}",
                      f"UPDATE itsm.sysapproval_approver SET state = 'approved' WHERE {line}"):
        with pytest.raises(SqlError):
            psql(statement)
    psql(f"UPDATE itsm.sysapproval_approver SET state = 'approved', acted_by = 'y', acted_at = now() WHERE {line}")
    with pytest.raises(SqlError):
        psql(f"UPDATE itsm.sysapproval_approver SET comments = 'sonradan' WHERE {line}")


def test_task_sla_cannot_be_deleted_or_changed_after_it_ends():
    """0077 (ADR-0080): iş süresi silinmez; kaydı, tanımı, başlangıcı ve süresi değişmez; ihlal işareti kalkmaz;
    tamamlanan süre sahibi için de değişmez; aşama ile zaman alanları tutarlı olmalı."""
    import uuid

    task, sid, num = uuid.uuid4().hex, uuid.uuid4().hex, f"INC{uuid.uuid4().int % 10**7:07d}"
    psql("INSERT INTO itsm.task (sys_id, sys_class_name, number, short_description, state, opened_by, sys_created_by, "
         f"sys_updated_by) VALUES ('{task}', 'incident', '{num}', 'süre', 1, 'x', 'x', 'x')")
    psql("INSERT INTO itsm.task_sla (sys_id, task, sla, sla_label, kind, schedule, duration_seconds, start_time, "
         f"resumed_at, sys_created_by, sys_updated_by) VALUES ('{sid}', '{task}', 'olay-p1-yanit', 'Olay P1 yanıt', "
         "'response', '7x24', 900, now(), now(), 'x', 'x')")
    row = f"sys_id = '{sid}'"
    for statement in (f"DELETE FROM itsm.task_sla WHERE {row}",
                      f"UPDATE itsm.task_sla SET duration_seconds = 9000 WHERE {row}",
                      f"UPDATE itsm.task_sla SET start_time = now() - interval '1 day' WHERE {row}",
                      f"UPDATE itsm.task_sla SET stage = 'paused' WHERE {row}",            # duraklatma anı yok
                      f"UPDATE itsm.task_sla SET stage = 'completed' WHERE {row}",         # bitiş anı yok
                      f"UPDATE itsm.task_sla SET has_breached = true WHERE {row}"):        # ihlal anı yok
        with pytest.raises(SqlError):
            psql(statement)
    psql(f"UPDATE itsm.task_sla SET has_breached = true, breached_at = now() WHERE {row}")
    with pytest.raises(SqlError):
        psql(f"UPDATE itsm.task_sla SET has_breached = false, breached_at = NULL WHERE {row}")
    psql(f"UPDATE itsm.task_sla SET stage = 'completed', end_time = now(), resumed_at = NULL, planned_end_time = NULL, "
         f"warn_time = NULL WHERE {row}")
    with pytest.raises(SqlError):
        psql(f"UPDATE itsm.task_sla SET business_elapsed = 1 WHERE {row}")


def test_process_history_is_written_by_triggers_and_cannot_be_changed():
    """0079 (ADR-0082): kayıt, onay satırı, iş süresi, etkilenen CI ve günlük değişiklikleri itsm.sys_audit'e
    tetikleyiciyle yazılır (alan başına önce → sonra, kimin, hangi sürümde); günlük metni değil özeti yazılır; boş
    değer ile alanın hiç olmaması aynıdır; satır sahibi için de değiştirilemez ve silinemez; ortak denetim izinde
    'itsm' akışı olarak görünür."""
    import hashlib
    import uuid

    task, line, sla, num = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex, f"CHG{uuid.uuid4().int % 10**7:07d}"
    psql("SELECT set_config('evren.request_id', 'e15e15e15e15e15e15e15e15e15e15e1', false); "
         "INSERT INTO itsm.task (sys_id, sys_class_name, number, short_description, state, opened_by, sys_created_by, "
         f"sys_updated_by, class_attributes) VALUES ('{task}', 'change_request', '{num}', 'geçmiş', -5, 'a', 'a', 'a', "
         "'{\"type\": \"normal\", \"category\": null}')")
    psql(f"SET ROLE evren_app_api; UPDATE itsm.task SET state = -3, class_attributes = '{{\"type\": \"normal\", "
         f"\"start_date\": \"2026-12-05T20:00:00+00:00\"}}', sys_updated_by = 'b' WHERE sys_id = '{task}'")
    psql("INSERT INTO itsm.sysapproval_approver (sys_id, sysapproval, source_table, requested_by, "
         f"sys_created_by, sys_updated_by) VALUES ('{line}', '{task}', 'change_request', 'b', 'b', 'b')")
    psql("SET ROLE evren_app_api; UPDATE itsm.sysapproval_approver SET state = 'approved', acted_by = 'c', "
         f"acted_at = now(), sys_updated_by = 'c' WHERE sys_id = '{line}'")
    psql("INSERT INTO itsm.task_sla (sys_id, task, sla, sla_label, kind, schedule, "
         "duration_seconds, start_time, resumed_at, planned_end_time, warn_time, sys_created_by, sys_updated_by) "
         f"VALUES ('{sla}', '{task}', 'x1', 'Deneme', 'response', '7x24', 60, now(), now(), now(), now(), 'b', 'b')")
    psql("SET ROLE evren_app_governance; UPDATE itsm.task_sla SET has_breached = true, breached_at = now(), "
         f"sys_updated_by = 'evren:is-suresi' WHERE sys_id = '{sla}'")
    psql("SET ROLE evren_app_api; INSERT INTO itsm.sys_journal_field (name, element, element_id, value, sys_created_by) "
         f"VALUES ('change_request', 'work_notes', '{task}', 'Gizli not metni', 'b')")
    rows = psql("SELECT tablename || '|' || fieldname || '|' || coalesce(oldvalue, '-') || '|' || coalesce(newvalue, '-') "
                f"|| '|' || \"user\" || '|' || reason || '|' || record_checkpoint FROM itsm.sys_audit WHERE task = '{task}' "
                "ORDER BY id").splitlines()
    assert "change_request|state|-|-5|a|create|0" in rows and "change_request|type|-|normal|a|create|0" in rows
    assert not any("|category|" in r for r in rows)                     # boş değer yazılmaz
    assert "change_request|state|-5|-3|b|update|1" in rows
    assert "change_request|start_date|-|2026-12-05T20:00:00+00:00|b|update|1" in rows
    assert not any(r.startswith("change_request|type|normal") for r in rows)  # değişmeyen alan yazılmaz
    assert "sysapproval_approver|state|-|requested|b|approval|1" in rows
    assert "sysapproval_approver|state|requested|approved|c|approval|1" in rows
    assert "task_sla|stage|-|in_progress|b|sla|1" in rows and "task_sla|has_breached|false|true|evren:is-suresi|sla|1" in rows
    journal = psql(f"SELECT value_digest || '|' || coalesce(newvalue, '-') FROM itsm.sys_audit WHERE task = '{task}' "
                   "AND reason = 'journal'")
    assert journal == hashlib.sha256(b"Gizli not metni").hexdigest() + "|-"   # metin değil özet
    assert psql(f"SELECT request_id FROM itsm.sys_audit WHERE task = '{task}' ORDER BY id LIMIT 1") == \
        "e15e15e15e15e15e15e15e15e15e15e1"
    # Ortak denetim izi
    assert psql(f"SELECT count(*) FROM audit.trail WHERE source = 'itsm' AND object = 'record:{num}'") == str(len(rows))
    # Sahibi için de değişmez, silinmez, boşaltılamaz
    for statement in (f"UPDATE itsm.sys_audit SET newvalue = 'x' WHERE task = '{task}'",
                      f"DELETE FROM itsm.sys_audit WHERE task = '{task}'",
                      "TRUNCATE itsm.sys_audit"):
        with pytest.raises(SqlError, match=r"Denetim izi değiştirilemez|cannot truncate"):
            psql(statement)
    # Yalnız arşivlenmiş ve mühürlü dönem kaldırılır (doğrudan çağrı arşiv kaydı olmadan reddedilir)
    with pytest.raises(SqlError, match=r"Saklama süresi dolmadı|arşiv|mühür"):
        psql("SET ROLE evren_app_archive; SELECT audit.history_purge('itsm.sys_audit', now() - interval '2 hours', "
             "now() - interval '1 hour', 1)")


def test_local_account_cannot_be_deleted_or_renamed_even_by_owner():
    """0080 (ADR-0083): yerel hesap silinmez (devre dışı bırakılır); kullanıcı adı ve açılış bilgisi değişmez; özet
    biçimi ve kullanıcı adı biçimi denetlenir."""
    import uuid

    name = f"t{uuid.uuid4().hex[:10]}"
    digest = "scrypt$32768$8$1$" + "A" * 22 + "$" + "B" * 43
    psql(f"INSERT INTO iam.local_account (username, display_name, password_hash, created_by, updated_by) "
         f"VALUES ('{name}', 'Deneme', '{digest}', 'test', 'test')")
    with pytest.raises(SqlError, match="yerel hesap silinemez"):
        psql(f"DELETE FROM iam.local_account WHERE username = '{name}'")
    with pytest.raises(SqlError, match="kullanıcı adı ve açılış bilgisi değiştirilemez"):
        psql(f"UPDATE iam.local_account SET username = '{name}x' WHERE username = '{name}'")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO iam.local_account (username, display_name, password_hash, created_by, updated_by) "
             "VALUES ('Büyük', 'x', 'scrypt$1$1$1$a$b', 't', 't')")
    with pytest.raises(SqlError, match="check"):
        psql(f"INSERT INTO iam.local_account (username, display_name, password_hash, created_by, updated_by) "
             f"VALUES ('{name}y', 'x', 'düz-metin-parola', 't', 't')")
    assert psql(f"SET ROLE evren_app_api; UPDATE iam.local_account SET active = false, "
                f"session_version = session_version + 1 WHERE username = '{name}' RETURNING session_version") == "2"


def test_try_inet_never_raises_and_list_view_names_are_unique_per_owner():
    """0081 (ADR-0084): geçersiz IP metni hata değil NULL; kişisel görünüm adı sahibine göre, paylaşılan ad listeye göre
    tekildir; tanım nesne olmalı."""
    import uuid

    assert psql("SELECT meta.try_inet('10.20.1.5') <<= '10.20.0.0/16'::cidr, meta.try_inet('yok') IS NULL, "
                "meta.try_inet('') IS NULL, meta.try_inet(' fd00::1 ') <<= 'fd00::/8'::cidr") == "t|t|t|t"
    owner = f"t{uuid.uuid4().hex[:8]}"
    ins = ("INSERT INTO ui.list_view (list_id, name, owner, shared, definition, created_by, updated_by) "
           "VALUES ('cmdb_ci', '{n}', '{o}', {s}, '{{}}', 't', 't')")
    psql(ins.format(n="Görünüm", o=owner, s="false"))
    psql(ins.format(n="Görünüm", o=owner + "x", s="false"))           # başka sahip aynı adı kullanabilir
    with pytest.raises(SqlError, match="duplicate key"):
        psql(ins.format(n="görünüm", o=owner, s="false"))            # büyük/küçük harf duyarsız
    name = f"Paylaşılan {owner}"
    psql(ins.format(n=name, o=owner, s="true"))
    with pytest.raises(SqlError, match="duplicate key"):
        psql(ins.format(n=name, o=owner + "y", s="true"))
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO ui.list_view (list_id, name, owner, definition, created_by, updated_by) "
             f"VALUES ('task', 'x', '{owner}', '{{}}', 't', 't')")
    with pytest.raises(SqlError, match="check"):
        psql("INSERT INTO ui.list_view (list_id, name, owner, definition, created_by, updated_by) "
             f"VALUES ('cmdb_ci', 'y', '{owner}', '[]', 't', 't')")
