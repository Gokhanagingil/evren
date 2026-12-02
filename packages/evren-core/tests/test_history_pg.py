"""Değişim geçmişinin saklanması, bölüm yönetimi ve arşivi uçtan uca (A1.2, ADR-0058) — gerçek PostgreSQL.

Test kendi geçici veritabanını kurar (``tools/migrate.py``): mühür ve saklama denetimleri veritabanının bütün geçmişine
baktığı için paylaşılan test veritabanı kullanılmaz. Saklama süresi testte 1 aya indirilir (yükleyicinin alt sınırı
13 ay; veritabanı işlevi süreyi tablodan okur). Arşiv aracı ayrı bir giriş rolüyle (``evren_app_archive`` üyesi,
parolası test içinde rastgele üretilir) çalışır. Veriler sentetiktir.
"""
from __future__ import annotations

import importlib.util
import os
import secrets
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from evren_core import backup as bk

REPO = Path(__file__).resolve().parents[3]
TOOL = REPO / "tools" / "backup.py"
sys.path.insert(0, str(REPO / "services" / "governance"))
pytestmark = pytest.mark.skipif(not os.environ.get("EVREN_TEST_PG"), reason="EVREN_TEST_PG=1 gerekli")



def _months_back(d: datetime, n: int) -> datetime:
    y, m = d.year, d.month - n
    while m < 1:
        m, y = m + 12, y - 1
    return d.replace(year=y, month=m)


# Aylar bugüne göre (saklama testte 1 ay): SEP süresi dolan ay, OCT dolmamış ay, NOV bu ay. Sabit takvim tarihleri ay
# dönümünde testi bozuyordu (1 Aralık 2026'da Ekim de süresi dolmuş oldu; A1.5'te bulundu).
NOV = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
OCT = _months_back(NOV, 1)
SEP = _months_back(NOV, 2)
SYS = "c" * 32


class Db:
    def __init__(self, name: str, archive_user: str, password: str) -> None:
        self.name, self.archive_user, self.password = name, archive_user, password

    def connect(self, role: str | None = None) -> psycopg.Connection[Any]:
        conn = psycopg.connect(dbname=self.name, autocommit=True)
        conn.execute("SET TimeZone = 'UTC'")
        if role:
            conn.execute(f"SET ROLE {role}")
        return conn

    def sql(self, query: str, params: tuple[Any, ...] | None = None, role: str | None = None) -> list[tuple[Any, ...]]:
        with self.connect(role) as conn:
            cur = conn.execute(query, params)
            return cur.fetchall() if cur.description else []


@pytest.fixture(scope="module")
def db() -> Iterator[Db]:
    name = f"evren_gecmis_{uuid.uuid4().hex[:8]}"
    user = f"evren_arsiv_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(24)
    with psycopg.connect(dbname="postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        env = {**os.environ, "PGDATABASE": name}
        res = subprocess.run([sys.executable, str(REPO / "tools" / "migrate.py")], env=env, capture_output=True,
                             text=True, timeout=600, check=False)
        assert res.returncode == 0, res.stderr[-2000:]
        with psycopg.connect(dbname=name, autocommit=True) as conn:
            conn.execute(psycopg.sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE evren_app_archive").format(
                psycopg.sql.Identifier(user), psycopg.sql.Literal(password)))
        yield Db(name, user, password)
    finally:
        with psycopg.connect(dbname="postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            admin.execute(f'DROP ROLE IF EXISTS "{user}"')


@pytest.fixture(scope="module")
def files(db: Db, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("gecmis-arsivi")
    key, dsn = root / "anahtar", root / "dsn"
    key.write_text(bk.generate_key() + "\n")
    key.chmod(0o600)
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    dsn.write_text(f"host={host} port={port} dbname={db.name} user={db.archive_user} password={db.password}\n")
    dsn.chmod(0o600)
    return {"repo": root / "depo", "key": key, "dsn": dsn}


def tool(files: dict[str, Path], *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}  # yalnızca bağlantı dosyası
    return subprocess.run([sys.executable, str(TOOL), "--repo", str(files["repo"]), "--key-file", str(files["key"]),
                           "--dsn-file", str(files["dsn"]), *args], env=env, capture_output=True, text=True,
                          timeout=300, check=False)


def change(conn: psycopg.Connection[Any], at: datetime, attribute: str = "ram") -> int:
    return conn.execute("""INSERT INTO audit.ci_change (changed_at, ci_sys_id, sys_class_name, attribute, new_value,
                                                         actor, reason)
                           VALUES (%s, %s, 'cmdb_ci_linux_server', %s, '"x"', 'test', 'reconciliation')
                           RETURNING id""", (at, SYS, attribute)).fetchone()[0]


def refused(db: Db, role: str, query: str, params: tuple[Any, ...], needle: str) -> None:
    with pytest.raises(psycopg.Error) as exc:
        db.sql(query, params, role=role)
    assert needle in str(exc.value), str(exc.value)


# ------------------------------------------------------------------------------------------------- bölümler
def test_partitions_open_ahead_and_rows_in_the_default_partition_are_rescued(db: Db):
    with db.connect() as conn:
        lost = change(conn, datetime(2028, 3, 10, 12, tzinfo=UTC))   # bölümü henüz olmayan ay: varsayılana düşer
        assert conn.execute("SELECT tableoid::regclass::text FROM audit.ci_change WHERE id = %s",
                            (lost,)).fetchone()[0] == "audit.ci_change_default"
    assert db.sql("SELECT * FROM audit.history_ensure_partitions()", role="evren_app_governance") == []  # 3 ay açık
    created = db.sql("SELECT partition_name, rescued FROM audit.history_ensure_partitions(24)",
                     role="evren_app_governance")
    names = [c[0] for c in created]
    assert names[0] == "ci_change_202801" and "ci_change_202803" in names
    assert dict(created)["ci_change_202803"] == 1 and sum(c[1] for c in created) == 1
    with db.connect() as conn:
        assert conn.execute("SELECT tableoid::regclass::text FROM audit.ci_change WHERE id = %s",
                            (lost,)).fetchone()[0] == "audit.ci_change_202803"           # aynı kimlikle taşındı
        assert conn.execute("SELECT count(*) FROM audit.ci_change_default").fetchone()[0] == 0
    refused(db, "evren_app_api", "SELECT * FROM audit.history_ensure_partitions()", (), "permission denied")
    refused(db, "evren_app_governance", "SELECT audit.history_purge('audit.ci_change', %s, %s, 1)", (SEP, OCT),
            "permission denied")
    overview = {r[0]: r for r in db.sql("SELECT * FROM audit.history_overview()", role="evren_app_api")}
    assert set(overview) == {"audit.ci_change", "audit.security_event", "gov.task_event", "itsm.sys_audit",
                             "events.outbox"}       # E1.5: süreç kaydı geçmişi (ADR-0082)
    assert overview["audit.ci_change"][4] >= datetime(2028, 12, 1, tzinfo=UTC)


# ------------------------------------------------------------------------------------------------- arşiv ve kaldırma
@pytest.fixture(scope="module")
def sealed_history(db: Db) -> dict[str, Any]:
    """Eylül sonunda iki CI değişikliği ve bir güvenlik olayı, Ekim'de ve bugün birer değişiklik; Eylül ayı kendi
    bölümünde. Mühürler Eylül sonundan bugüne kadar."""
    from evren_governance.audit_seal import seal_streams

    with db.connect() as conn:
        conn.execute("UPDATE meta.retention_policy SET online_months = 1 WHERE tbl <> 'events.outbox'")
        conn.execute(f"CREATE TABLE audit.ci_change_{SEP:%Y%m} PARTITION OF audit.ci_change "
                     f"FOR VALUES FROM ('{SEP:%Y-%m-%d} 00:00+00') TO ('{OCT:%Y-%m-%d} 00:00+00')")
        sep = [change(conn, OCT - timedelta(minutes=110)),
               change(conn, OCT - timedelta(minutes=80), "cpu_count")]
        change(conn, OCT + timedelta(minutes=30))
        change(conn, datetime.now(UTC) - timedelta(hours=2))
        conn.execute("""INSERT INTO audit.security_event (at, principal, action, resource, decision, detail)
                        VALUES (%s, 'test', 'login', NULL, 'allow', '{}')""", (OCT - timedelta(minutes=100),))
        assert seal_streams(conn, now=OCT - timedelta(minutes=30)) == 4   # başlangıç mühürleri (dört akış; E1.5)
        while seal_streams(conn):
            pass
    return {"sep_ids": sep}


def test_purge_is_refused_unless_due_sealed_aligned_oldest_first_and_archived(db: Db, sealed_history):
    q = "SELECT audit.history_purge(%s, %s, %s, %s)"
    role = "evren_app_archive"
    refused(db, role, q, ("audit.ci_change", OCT, NOV, 1), "Saklama süresi dolmadı")
    refused(db, role, q, ("cmdb.cmdb_ci", SEP, OCT, 1), "geçmiş tablosu değil")
    refused(db, role, q, ("audit.ci_change", OCT - timedelta(hours=1), OCT, 1), "Önce daha eski dönem")
    refused(db, role, q, ("audit.ci_change", SEP, OCT - timedelta(minutes=90), 1),
            "mühür dönem sınırını aşıyor")
    refused(db, role, q, ("audit.ci_change", SEP, OCT, 999999), "doğrulanmış arşiv kaydı yok")
    (fake,), = db.sql("""INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, row_count, actor)
                         VALUES ('archive', 'ok', 'audit.ci_change', %s, %s, 5, 'test') RETURNING id""",
                      (SEP, OCT), role=role)
    refused(db, role, q, ("audit.ci_change", SEP, OCT, fake), "kayıt sayısı (5) tablodakiyle (2) tutmuyor")
    # Rol yolu dışında silinemez: arşiv rolünün DELETE yetkisi yok, sahip de tetikleyiciye takılır
    refused(db, role, "DELETE FROM audit.ci_change WHERE changed_at < %s", (OCT,), "permission denied")
    refused(db, None, "DELETE FROM audit.ci_change WHERE changed_at < %s", (OCT,), "değiştirilemez")
    refused(db, role, "UPDATE ops.history_archive SET status = 'ok' WHERE id = %s", (fake,), "permission denied")
    assert db.sql("SELECT count(*) FROM audit.history_purge") == [(0,)]


def test_archive_tool_archives_verifies_and_purges_the_due_month(db: Db, files, sealed_history):
    res = tool(files, "history-archive", "--table", "audit.ci_change", "--table", "audit.security_event", "--purge")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "2 kayıt arşivlendi" in res.stdout and "1 kayıt arşivlendi" in res.stdout
    assert "2 kayıt çevrimiçi tablodan kaldırıldı" in res.stdout
    purges = db.sql("SELECT tbl, period_start, period_end, row_count, method FROM audit.history_purge ORDER BY tbl")
    assert purges == [("audit.ci_change", SEP, OCT, 2, "drop_partition"),
                      ("audit.security_event", SEP, OCT, 1, "delete")]
    assert db.sql(f"SELECT to_regclass('audit.ci_change_{SEP:%Y%m}')") == [(None,)]
    assert db.sql("SELECT count(*) FROM audit.ci_change WHERE id = ANY(%s)", (sealed_history["sep_ids"],)) == [(0,)]
    assert db.sql("SELECT count(*) FROM audit.ci_change WHERE changed_at >= %s AND changed_at < %s",
                  (OCT, NOV + timedelta(days=70)))[0][0] == 2               # geçen ayınki ve bugünkü duruyor
    assert db.sql("SELECT count(*) FROM audit.security_event WHERE action = 'history_purge'") == [(2,)]
    # Arşiv dosyası şifreli; manifesto mühür dönemlerini ve özetleri taşır
    location = db.sql("SELECT location FROM ops.history_archive WHERE kind = 'archive' AND status = 'ok' "
                      "AND tbl = 'audit.ci_change' AND row_count = 2")[0][0]
    data = (files["repo"] / location / "data.evb").read_bytes()
    assert data.startswith(bk.MAGIC) and b"cpu_count" not in data
    # Kaldırmadan sonra ufuk: zaman içinde sorgu ve mühür doğrulaması buna dayanır
    overview = {r[0]: r for r in db.sql("SELECT * FROM audit.history_overview()")}
    assert overview["audit.ci_change"][3] == OCT and overview["audit.security_event"][3] == OCT
    # İkinci çalışma: süresi dolan ay kalmadı
    again = tool(files, "history-archive", "--purge")
    assert again.returncode == 0 and "saklama süresi dolan ay yok" in again.stdout


def test_seal_chain_still_verifies_after_purge(db: Db, sealed_history):
    from evren_core.audit import ARCHIVED_UNTIL_SQL, STREAMS, SealRecord, verify_chain
    from evren_governance.audit_seal import rows_for

    spec = importlib.util.spec_from_file_location("evren_backup_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with db.connect() as conn:
        archived = dict(conn.execute(ARCHIVED_UNTIL_SQL).fetchall())
        assert archived == {"ci": OCT, "security": OCT}
        for stream in STREAMS:
            seals = [SealRecord.from_row(r) for r in conn.execute(
                f"SELECT {SealRecord.SQL_COLUMNS} FROM audit.seal WHERE stream = %s ORDER BY period_start",
                (stream,)).fetchall()]
            assert all(p is None for _, p in verify_chain(seals, None, lambda s: rows_for(conn, s),
                                                          archived.get(stream))), stream
            if stream in archived:  # ufuk olmadan kaldırılmış dönem "silinmiş" görünürdü
                assert any(p for _, p in verify_chain(seals, None, lambda s: rows_for(conn, s)))
        result = {c["id"]: c for c in module.checks(conn, None)}
        assert result["audit_chain"]["ok"], result["audit_chain"]


def test_archive_is_reverified_against_seals_and_tampering_is_caught(db: Db, files, sealed_history):
    ok = tool(files, "history-verify")
    assert ok.returncode == 0 and ok.stdout.count("mühürlerle tutuyor") == 2, ok.stdout
    location = db.sql("SELECT location FROM ops.history_archive WHERE kind = 'archive' AND status = 'ok' "
                      "AND tbl = 'audit.security_event'")[0][0]
    path = files["repo"] / location / "data.evb"
    blob = bytearray(path.read_bytes())
    blob[-5] ^= 0x01
    path.write_bytes(bytes(blob))
    bad = tool(files, "history-verify", "--table", "audit.security_event")
    assert bad.returncode == 2 and "özetle tutmuyor" in bad.stdout
    assert db.sql("SELECT status FROM ops.history_archive WHERE kind = 'verify' ORDER BY id DESC LIMIT 1") == \
        [("failed",)]
    dry = tool(files, "history-prune", "--dry-run")
    assert dry.returncode == 0 and "imha edilen arşiv 0, kalan 2" in dry.stdout     # arşiv süresi (yıllar) dolmadı


def test_outbox_prune_removes_only_old_published_events(db: Db):
    with db.connect() as conn:
        ids = [conn.execute("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload, created_at,
                                                          published_at)
                               VALUES ('cmdb_ci', 'gecmis', 'cmdb.ci.changed.v1', '{}', now() - %s * interval '1 day',
                                       CASE WHEN %s THEN now() END) RETURNING id""", (days, published)).fetchone()[0]
               for days, published in ((40, True), (40, False), (5, True))]
    assert db.sql("SELECT events.outbox_prune()", role="evren_app_governance") == [(1,)]
    assert db.sql("SELECT id FROM events.outbox WHERE id = ANY(%s) ORDER BY id", (ids,)) == [(ids[1],), (ids[2],)]
    refused(db, "evren_app_api", "SELECT events.outbox_prune()", (), "permission denied")
