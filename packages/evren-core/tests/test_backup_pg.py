"""Yedekleme ve geri yükleme tatbikatı uçtan uca (A1.1, ADR-0057) — gerçek PostgreSQL kümesiyle.

Test kendi geçici kümesini kurar (``initdb``; WAL arşivi ``tools/backup.py wal-push`` ile), Evren göçlerini ve tohumu
uygular, CI'lar ve mühürlü denetim izi yazar. Sonra:

* şifreli temel yedek → doğrulama → tatbikat (boş dizine geri yükle, başlat, denetle): arşivin sonuna kadar ve
  belirli bir ana (PITR) dönüş;
* olumsuz senaryolar: yanlış anahtar, bozuk yedek, eksik WAL (hedef zamanlı ve zamansız), dolu hedef dizin, kopuk
  mühür zinciri;
* Kafka kaybı sonrası olayların yeniden yayına alınması ve eski yedeklerin temizliği.

Kök kullanıcıyla çalışılıyorsa küme ``postgres`` kullanıcısıyla çalıştırılır (PostgreSQL kökle çalışmaz). Veriler
sentetiktir; anahtarlar test içinde üretilir ve test sonunda dizinle birlikte silinir.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from evren_core import backup as bk

REPO = Path(__file__).resolve().parents[3]
TOOL = REPO / "tools" / "backup.py"
sys.path.insert(0, str(REPO / "services" / "governance"))


def _bindir() -> Path | None:
    env = os.environ.get("EVREN_PG_BIN")
    if env:
        return Path(env)
    found = shutil.which("initdb")
    if found:
        return Path(found).parent
    dirs = sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
    return next((d for d in dirs if (d / "initdb").exists()), None)


BINDIR = _bindir()
if os.environ.get("EVREN_REQUIRE_PG_TOOLS") and (BINDIR is None or not (BINDIR / "pg_basebackup").exists()):
    raise RuntimeError("EVREN_REQUIRE_PG_TOOLS=1 ama PostgreSQL sunucu araçları bulunamadı (EVREN_PG_BIN verin)")
pytestmark = [
    pytest.mark.skipif(not os.environ.get("EVREN_TEST_PG"), reason="EVREN_TEST_PG=1 gerekli"),
    pytest.mark.skipif(BINDIR is None or not (BINDIR / "pg_basebackup").exists(),
                       reason="PostgreSQL sunucu araçları (initdb, pg_ctl, pg_basebackup) bulunamadı"),
]
RUN_AS = "postgres" if os.geteuid() == 0 else None
OWNER = "evren_owner"


@dataclass
class Cluster:
    root: Path
    port: int

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def sock(self) -> Path:
        return self.root / "sock"

    @property
    def repo(self) -> Path:
        return self.root / "repo"

    @property
    def key(self) -> Path:
        return self.root / "backup.key"

    @property
    def dsn(self) -> Path:
        return self.root / "backup.dsn"

    def pg(self, *cmd: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        full = [str(BINDIR / cmd[0]), *cmd[1:]]
        if RUN_AS:
            full = ["runuser", "-u", RUN_AS, "--", *full]
        res = subprocess.run(full, capture_output=True, text=True, timeout=180, check=False)
        if check and res.returncode:
            raise AssertionError(f"{cmd[0]}: {res.stderr or res.stdout}")
        return res

    def conninfo(self, user: str = OWNER) -> dict[str, Any]:
        return {"host": str(self.sock), "port": self.port, "user": user, "dbname": "evren"}

    def sql(self, query: str, params: tuple[Any, ...] | None = None) -> list[tuple[Any, ...]]:
        import psycopg

        with psycopg.connect(**self.conninfo(), autocommit=True) as conn:
            cur = conn.execute(query, params)
            return cur.fetchall() if cur.description else []

    def tool(self, *args: str, key: Path | None = None) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(TOOL), "--repo", str(self.repo), "--key-file", str(key or self.key),
               "--dsn-file", str(self.dsn), "--pg-bin", str(BINDIR), *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)

    def switch_and_archive(self) -> str:
        """WAL parçasını kapatır ve arşivlenmesini bekler; kapatılan parçanın adı."""
        (name,), = self.sql("SELECT pg_walfile_name(pg_switch_wal())")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            (last,), = self.sql("SELECT last_archived_wal FROM pg_stat_archiver")
            if last and last >= name:
                return name
            time.sleep(0.2)
        raise AssertionError(f"WAL arşivlenmedi: {name}")

    def ci_count(self) -> int:
        return self.sql("SELECT count(*) FROM cmdb.cmdb_ci")[0][0]

    def add_cis(self, prefix: str, n: int) -> None:
        self.sql("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                    SELECT 'cmdb_ci_linux_server', %s || '-' || g, '{}' FROM generate_series(1, %s) g""", (prefix, n))

    def events(self, kind: str) -> list[tuple[str, str | None, dict[str, Any]]]:
        return [(r[0], r[1], r[2]) for r in self.sql(
            "SELECT status, backup_id, details FROM ops.backup_event WHERE kind = %s ORDER BY id", (kind,))]


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def cluster() -> Iterator[Cluster]:
    root = Path(tempfile.mkdtemp(prefix="evren-yedek-test-", dir="/tmp"))
    c = Cluster(root, _free_port())
    for d in (c.sock, c.repo, c.repo / "base", c.repo / "wal"):
        d.mkdir(mode=0o700)  # depo alt dizinleri baştan: arşivleme küme kullanıcısıyla yazar
    c.key.write_text(bk.generate_key() + "\n")
    c.key.chmod(0o600)
    c.dsn.write_text(f"host={c.sock} port={c.port} user=evren_backup dbname=evren\n")
    if RUN_AS:
        subprocess.run(["chown", "-R", RUN_AS, str(root)], check=True)
    try:
        c.pg("initdb", "-D", str(c.data), "-U", OWNER, "--auth=trust", "-E", "UTF8", "--locale=C.UTF-8")
        archive = f"{sys.executable} {TOOL} --repo {c.repo} --key-file {c.key} wal-push %p %f"
        with open(c.data / "postgresql.conf", "a", encoding="utf-8") as f:
            f.write(f"\nport = {c.port}\nunix_socket_directories = '{c.sock}'\nlisten_addresses = ''\n"
                    f"archive_mode = on\narchive_command = '{archive}'\nwal_level = replica\nfsync = off\n")
        c.pg("pg_ctl", "-D", str(c.data), "-l", str(root / "server.log"), "-w", "start")
        env = {**os.environ, "PGHOST": str(c.sock), "PGPORT": str(c.port), "PGUSER": OWNER, "PGDATABASE": "postgres"}
        env.pop("PGPASSWORD", None)
        subprocess.run(["psql", "-X", "-q", "-c", "CREATE DATABASE evren"], env=env, check=True)
        env["PGDATABASE"] = "evren"
        res = subprocess.run([sys.executable, str(REPO / "tools" / "migrate.py")], env=env, capture_output=True,
                             text=True, timeout=600, check=False)
        assert res.returncode == 0, res.stderr[-2000:]
        c.sql("CREATE ROLE evren_backup LOGIN REPLICATION IN ROLE evren_app_backup")
        yield c
    finally:
        if (c.data / "postmaster.pid").exists():
            c.pg("pg_ctl", "-D", str(c.data), "-m", "immediate", "-w", "stop", check=False)
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
def state() -> dict[str, Any]:
    return {}


def seal_now(c: Cluster) -> int:
    import psycopg

    from evren_governance.audit_seal import seal_streams

    with psycopg.connect(**c.conninfo(), autocommit=True) as conn:
        return seal_streams(conn)


def checks_of(c: Cluster) -> dict[str, dict[str, Any]]:
    """Son tatbikat kaydının denetimleri (kimliğe göre)."""
    status, _, details = c.events("drill")[-1]
    return {"_status": {"ok": status == "ok", "detail": details.get("seconds")}} | {
        x["id"]: x for x in details.get("checks", [])}


# ------------------------------------------------------------------------------------------------- başarılı yol
def test_base_backup_drill_and_point_in_time_recovery(cluster, state):
    c = cluster
    c.add_cis("yedek-a", 3)
    c.sql("""INSERT INTO audit.ci_change (ci_sys_id, sys_class_name, attribute, new_value, actor, reason, changed_at)
             SELECT sys_id, sys_class_name, 'name', to_jsonb(name), 'test', 'reconciliation', now() - interval '5 hours'
               FROM cmdb.cmdb_ci WHERE name LIKE 'yedek-a-%'""")
    assert seal_now(c) >= 1
    res = c.tool("base")
    assert res.returncode == 0, res.stderr
    (status, backup_id, details), = c.events("base")
    assert status == "ok" and details["ci_count"] == 3 and details["key_id"] == bk.load_keyring(c.key).key_id
    state["first"] = backup_id
    manifest = bk.read_manifest(c.repo / "base" / backup_id)
    assert {f["source"] for f in manifest["files"]} == {"base.tar", "backup_manifest"}
    assert manifest["stats"]["ci_count"] == 3 and "0056_backup_event" in manifest["stats"]["migrations"]
    raw = (c.repo / "base" / backup_id / "base.tar.evb").read_bytes()
    assert raw.startswith(bk.MAGIC) and b"PG_VERSION" not in raw  # şifreli: tar başlıkları görünmez
    assert c.tool("verify", backup_id).returncode == 0
    assert c.events("verify")[-1][0] == "ok"

    # Yedekten sonra: B yazılır, an alınır, C yazılır; her biri ayrı WAL parçasında arşive gider
    c.add_cis("yedek-b", 2)
    c.switch_and_archive()
    time.sleep(1.1)
    (t1,), = c.sql("SELECT now()")
    time.sleep(1.1)
    c.add_cis("yedek-c", 4)
    state["c_segment"] = c.switch_and_archive()
    c.add_cis("yedek-d", 1)
    c.switch_and_archive()
    assert c.ci_count() == 10

    res = c.tool("drill", *(["--run-as", RUN_AS] if RUN_AS else []), "--timeout", "180")
    assert res.returncode == 0, res.stdout + res.stderr
    chk = checks_of(c)
    assert all(x["ok"] for x in chk.values()), chk
    assert chk["ci"]["detail"].startswith("10 CI (yedek anında 3)")    # arşivin sonuna kadar ilerledi
    assert chk["wal_replay"]["ok"] and chk["audit_chain"]["ok"] and "mühür doğrulandı" in chk["audit_chain"]["detail"]
    assert isinstance(chk["_status"]["detail"], float)                  # süre (RTO ölçümü)

    res = c.tool("drill", "--time", t1.isoformat(), *(["--run-as", RUN_AS] if RUN_AS else []), "--timeout", "180")
    assert res.returncode == 0, res.stdout + res.stderr
    chk = checks_of(c)
    assert chk["ci"]["detail"].startswith("5 CI")                       # A + B: an sonrası C ve D yok
    assert "wal_replay" not in chk                                      # hedef zamanlı dönüşte arşiv sonu aranmaz
    state["t1"] = t1


def test_status_reflects_archive_and_drills(cluster):
    c = cluster
    (base_ok, drill_at, drill_status, archive_on, wal_last, wal_failed), = c.sql(
        """SELECT (SELECT max(finished_at) FROM ops.backup_event WHERE kind = 'base' AND status = 'ok'),
                  d.finished_at, d.status, current_setting('archive_mode') <> 'off', a.last_archived_time,
                  a.last_failed_time
             FROM pg_stat_archiver a,
                  LATERAL (SELECT finished_at, status FROM ops.backup_event WHERE kind = 'drill'
                            ORDER BY id DESC LIMIT 1) d""")
    now = datetime.now(UTC)
    got = bk.status_findings(now=now, last_base_ok=base_ok, last_base_failed=None, archive_on=archive_on,
                             last_wal=wal_last, wal_failed_after=bool(wal_failed and wal_failed > wal_last),
                             last_drill=drill_at, last_drill_ok=drill_status == "ok", last_drill_seconds=10.0)
    assert got == ("ok", [])


# ------------------------------------------------------------------------------------------------- olumsuz senaryolar
def test_wrong_key_fails_and_is_recorded(cluster, tmp_path):
    c = cluster
    other = c.root / "baska.key"
    other.write_text(bk.generate_key() + "\n")
    if RUN_AS:
        subprocess.run(["chown", RUN_AS, str(other)], check=True)
    res = c.tool("drill", *(["--run-as", RUN_AS] if RUN_AS else []), key=other)
    assert res.returncode == 2
    chk = checks_of(c)
    assert not chk["_status"]["ok"] and "anahtarlarla şifrelenmemiş" in chk["restore"]["detail"]
    raw = c.key.read_text().strip()
    assert raw not in res.stdout + res.stderr and raw not in json.dumps(c.events("drill"))  # anahtar hiçbir yerde


def test_corrupt_backup_is_detected_by_verify_and_drill(cluster):
    c = cluster
    src = c.repo / "base" / c.events("base")[0][1]
    bad = c.repo / "base" / "20991231T000000Z-bad0bd"
    shutil.copytree(src, bad)
    try:
        blob = bytearray((bad / "base.tar.evb").read_bytes())
        blob[len(blob) // 2] ^= 0x01
        (bad / "base.tar.evb").write_bytes(bytes(blob))
        res = c.tool("verify", bad.name)
        assert res.returncode == 2 and "özeti manifestoyla uyuşmuyor" in res.stdout
        assert c.events("verify")[-1][0] == "failed"
        res = c.tool("drill", bad.name, *(["--run-as", RUN_AS] if RUN_AS else []))
        assert res.returncode == 2 and "Yedek bütünlüğü bozuk" in checks_of(c)["restore"]["detail"]
        # Özeti de değiştirilirse (manifesto kurcalanırsa) şifre doğrulaması yakalar
        doc = json.loads((bad / bk.MANIFEST).read_text())
        for f in doc["files"]:
            if f["name"] == "base.tar.evb":
                f["sha256"] = bk.sha256_file(bad / "base.tar.evb")
        (bad / bk.MANIFEST).write_text(json.dumps(doc))
        res = c.tool("drill", bad.name, *(["--run-as", RUN_AS] if RUN_AS else []))
        assert res.returncode == 2 and "doğrulanamadı" in checks_of(c)["restore"]["detail"]
    finally:
        shutil.rmtree(bad)


def test_missing_wal_is_not_silently_accepted(cluster, state):
    c = cluster
    gap = c.repo / "wal" / f"{state['c_segment']}.evb"
    side = gap.with_name(gap.name + ".sha256")
    held = c.root / "tutulan"
    held.mkdir(exist_ok=True)
    shutil.move(gap, held / gap.name)
    shutil.move(side, held / side.name)
    try:
        # Zamansız: PostgreSQL boşluğu arşivin sonu sayar ve yükselir; tatbikat eksik ilerlemeyi yakalar
        res = c.tool("drill", *(["--run-as", RUN_AS] if RUN_AS else []), "--timeout", "180")
        assert res.returncode == 2, res.stdout
        chk = checks_of(c)
        assert not chk["wal_replay"]["ok"] and "boşluk" in chk["wal_replay"]["detail"]
        assert chk["ci"]["detail"].startswith("5 CI")
        # Hedef zaman boşluğun ötesinde: küme hedefe ulaşamadan başlamayı reddeder
        future = (state["t1"] + timedelta(seconds=1)).isoformat()
        res = c.tool("drill", "--time", future, *(["--run-as", RUN_AS] if RUN_AS else []), "--timeout", "180")
        assert res.returncode == 2
        detail = checks_of(c)["restore"]["detail"]
        assert ("başlamadı" in detail or "durdu" in detail) and "recovery target" in detail, detail
    finally:
        shutil.move(held / gap.name, gap)
        shutil.move(held / side.name, side)


def test_restore_refuses_non_empty_target_and_unsafe_wal_names(cluster):
    c = cluster
    target = c.root / "dolu"
    target.mkdir()
    (target / "x").write_text("var")
    res = c.tool("restore", c.events("base")[0][1], "--target", str(target))
    assert res.returncode == 2 and "boş değil" in res.stderr
    assert c.tool("wal-fetch", "../../etc/passwd", str(c.root / "x")).returncode == 2
    assert c.tool("wal-fetch", "0000000100000000000000FF", str(c.root / "x")).returncode == 1  # arşivde yok


def test_archive_rejects_a_different_file_under_the_same_name(cluster):
    c = cluster
    name = sorted(p.name[:-4] for p in (c.repo / "wal").glob("*.evb") if len(p.name) == 28)[0]
    fake = c.root / "sahte-wal"
    fake.write_bytes(b"\0" * 1024)
    res = c.tool("wal-push", str(fake), name)
    assert res.returncode == 2 and "farklı WAL" in res.stderr


def test_broken_seal_chain_is_caught_by_the_drill(cluster):
    """Kurcalanmış denetim izi yedeğe de girer: tatbikat geri yüklenen kopyada zinciri doğrular ve başarısız olur."""
    c = cluster
    c.sql("""SET session_replication_role = replica;
             UPDATE audit.ci_change SET new_value = '"kurcalandı"'
              WHERE id = (SELECT min(id) FROM audit.ci_change WHERE actor = 'test')""")
    res = c.tool("base")
    assert res.returncode == 0, res.stderr
    res = c.tool("drill", *(["--run-as", RUN_AS] if RUN_AS else []), "--timeout", "180")
    assert res.returncode == 2
    chk = checks_of(c)
    assert not chk["audit_chain"]["ok"] and "sorun" in chk["audit_chain"]["detail"]
    assert chk["migrations"]["ok"] and chk["ci"]["ok"]


# ------------------------------------------------------------------------------------------------- kurtarma yolları
def test_outbox_replay_marks_events_for_republishing(cluster):
    c = cluster
    c.sql("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload, created_at, published_at)
             VALUES ('cmdb_ci', 'yedek-test', 'cmdb.ci.changed.v1', '{}', now() - interval '10 minutes', now()),
                    ('cmdb_ci', 'yedek-test', 'cmdb.ci.changed.v1', '{}', now() - interval '3 days', now())""")
    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    res = c.tool("outbox-replay", "--since", since)
    assert res.returncode == 0, res.stderr
    rows = c.sql("SELECT published_at IS NULL FROM events.outbox WHERE aggregate_id = 'yedek-test' ORDER BY created_at")
    assert rows == [(False,), (True,)]                                   # yalnızca andan sonrakiler
    (status, _, details), = c.events("replay")
    assert status == "ok" and details["events"] == 1


def test_prune_keeps_newest_backups_and_the_wal_they_need(cluster):
    c = cluster
    first, newest = c.events("base")[0][1], c.events("base")[-1][1]
    start = bk.read_manifest(c.repo / "base" / newest)["start_wal"]
    assert c.tool("prune", "--keep", "1").returncode == 0
    assert not (c.repo / "base" / first).exists() and (c.repo / "base" / newest).exists()
    left = sorted(p.name[:-4] for p in (c.repo / "wal").glob("*.evb") if len(p.name) == 28)
    assert left and left[0][:24] >= start[:24]
    (status, _, details), = c.events("prune")
    assert status == "ok" and details["removed_backups"] == 1 and details["removed_wal"] >= 1
    assert c.tool("drill", *(["--run-as", RUN_AS] if RUN_AS else [])).returncode == 2  # kurcalanmış zincir hâlâ orada
    assert c.tool("prune", "--keep", "0").returncode == 2
