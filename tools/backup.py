#!/usr/bin/env python3
"""Evren yedekleme ve kurtarma aracı (A1.1, F2-09, ADR-0057) — yalnızca PostgreSQL'in kendi araçlarıyla.

Yedeği kurumun DBA aracı da alabilir (pgBackRest vb.); o durumda ``drill --restored-dsn-file`` yerine kurumun geri
yüklediği kopyada ``check`` çalıştırılır. Bu araç, kurumda standart araç yoksa ve testlerde kullanılan başvurudur.

    python tools/backup.py keygen --out /etc/evren/backup.key            # yeni anahtar (dosyaya, 0600)
    python tools/backup.py base                                          # şifreli temel yedek (pg_basebackup)
    python tools/backup.py wal-push %p %f                                # archive_command (sunucu çağırır)
    python tools/backup.py wal-fetch %f %p                               # restore_command (kurtarma çağırır)
    python tools/backup.py list | verify [KİMLİK]                       # yedekler; bütünlük ve çözülebilirlik
    python tools/backup.py restore KİMLİK --target DİZİN [--time ZAMAN]  # geri yükle (başlatmaz)
    python tools/backup.py drill [KİMLİK] [--time ZAMAN] [--run-as postgres]   # geri yükleme tatbikatı
    python tools/backup.py check --restored-dsn-file DOSYA               # başka araçla geri yüklenmiş kopyayı denetle
    python tools/backup.py outbox-replay --since ZAMAN                   # Kafka kaybından sonra olayları yeniden yayımla
    python tools/backup.py prune --keep 7                                # eski yedekleri ve WAL'ları sil
    python tools/backup.py history-archive [--purge]                     # süresi dolan geçmiş: arşivle, doğrula, kaldır
    python tools/backup.py history-verify | history-prune [--dry-run]    # arşivi mühürlerle doğrula; süresi dolanı imha et

Ortam: ``EVREN_BACKUP_DIR`` (yedek deposu), ``EVREN_BACKUP_KEY_FILE`` (anahtar dosyası), ``EVREN_BACKUP_DSN_FILE``
(libpq bağlantı dizgesi dosyası; pg_basebackup için REPLICATION özniteliği ve ``evren_app_backup`` üyeliği). Sırlar
yalnızca dosyadan okunur; parola alt sürece ortamla geçer, komut satırında görünmez. Sonuçlar ``ops.backup_event``'e
yazılır (sistem durumu ve uyarılar buradan okur).
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "packages/evren-core/src"), str(REPO / "services/governance")]

from evren_core import backup as bk  # noqa: E402

TOOL = Path(__file__).resolve()


# ---------------------------------------------------------------------------------------------- yardımcılar
def _say(msg: str) -> None:
    print(msg, flush=True)


def _now() -> datetime:
    return datetime.now(UTC)


def _conninfo(path: str | None) -> dict[str, str]:
    if not path:
        raise bk.BackupError("Veritabanı bağlantı dosyası tanımlı değil (EVREN_BACKUP_DSN_FILE)")
    from psycopg.conninfo import conninfo_to_dict

    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise bk.BackupError("Veritabanı bağlantı dosyası okunamadı") from None
    try:
        return {k: str(v) for k, v in conninfo_to_dict(text).items() if v is not None}
    except Exception:
        raise bk.BackupError("Veritabanı bağlantı dizgesi geçersiz") from None


def _connect(info: dict[str, str]) -> Any:
    import psycopg

    return psycopg.connect(**info, autocommit=True, connect_timeout=10)


def _pg_bin(name: str, bindir: str | None) -> str:
    """PostgreSQL aracı: ``--pg-bin``, PATH veya Debian/Ubuntu düzeni (/usr/lib/postgresql/<sürüm>/bin)."""
    if bindir:
        return str(Path(bindir) / name)
    found = shutil.which(name)
    if found:
        return found
    for d in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True):
        if (d / name).exists():
            return str(d / name)
    raise bk.BackupError(f"{name} bulunamadı (--pg-bin ile PostgreSQL araç dizinini verin)")


def _run(cmd: list[str], *, env: dict[str, str] | None = None, run_as: str | None = None,
         timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    if run_as:
        cmd = ["runuser", "-u", run_as, "--", *cmd]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    if res.returncode != 0:
        tail = (res.stderr or res.stdout).strip().splitlines()[-3:]
        raise bk.BackupError(f"{Path(cmd[0] if not run_as else cmd[4]).name} başarısız: " + " | ".join(tail))
    return res


def _record(info: dict[str, str] | None, kind: str, status: str, *, backup_id: str | None, started: datetime,
            details: dict[str, Any], size: int | None = None) -> None:
    """Sonucu ``ops.backup_event``'e yazar; veritabanına ulaşılamazsa uyarır (yedeğin kendisi bundan etkilenmez)."""
    if info is None:
        return
    from psycopg.types.json import Jsonb

    try:
        with _connect(info) as conn:
            conn.execute("""INSERT INTO ops.backup_event (kind, status, backup_id, started_at, finished_at, actor,
                                                          size_bytes, details)
                            VALUES (%s, %s, %s, %s, now(), %s, %s, %s)""",
                         (kind, status, backup_id, started, f"tool:{socket.gethostname()}"[:120], size, Jsonb(details)))
    except Exception as exc:
        _say(f"uyarı: sonuç veritabanına yazılamadı ({type(exc).__name__})")


def _repo(args: argparse.Namespace) -> Path:
    if not args.repo:
        raise bk.BackupError("Yedek deposu tanımlı değil (EVREN_BACKUP_DIR veya --repo)")
    repo = Path(args.repo)
    for sub in ("base", "wal"):
        (repo / sub).mkdir(parents=True, exist_ok=True, mode=0o700)
    return repo


def _backups(repo: Path) -> list[str]:
    return sorted(p.name for p in (repo / "base").iterdir()
                  if p.is_dir() and bk.valid_backup_id(p.name) and (p / bk.MANIFEST).exists())


def _resolve(repo: Path, backup_id: str | None) -> str:
    ids = _backups(repo)
    if not ids:
        raise bk.BackupError("Depoda tamamlanmış yedek yok")
    if backup_id in (None, "latest"):
        return ids[-1]
    if backup_id not in ids:
        raise bk.BackupError("Yedek bulunamadı")
    return backup_id


def _stats(conn: Any) -> dict[str, Any]:
    """Yedek anındaki Evren durumu (tatbikatın karşılaştırması için; veri yok)."""
    ci = conn.execute("SELECT count(*) FROM cmdb.cmdb_ci").fetchone()[0]
    migrations = [r[0] for r in conn.execute("SELECT version FROM meta.schema_migration ORDER BY version").fetchall()]
    seal = conn.execute("SELECT max(period_end) FROM audit.seal").fetchone()[0]
    return {"ci_count": ci, "migrations": migrations, "seal_last_end": seal.isoformat() if seal else None}


def _start_wal(tar_path: Path) -> str | None:
    with tarfile.open(tar_path) as tar:
        try:
            member = tar.getmember("backup_label")
        except KeyError:
            return None
        f = tar.extractfile(member)
        text = f.read().decode("utf-8", "replace") if f else ""
    for line in text.splitlines():
        if line.startswith("START WAL LOCATION:") and "(file " in line:
            return line.rsplit("(file ", 1)[1].rstrip(")").strip()
    return None


# ---------------------------------------------------------------------------------------------- komutlar
def cmd_keygen(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists():
        raise bk.BackupError("Anahtar dosyası zaten var; döndürmek için yeni anahtarı dosyanın başına elle ekleyin")
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(bk.generate_key() + "\n")
    _say(f"anahtar yazıldı: {out} (kimlik {bk.load_keyring(out).key_id}); anahtarı yedekten ayrı saklayın")
    return 0


def cmd_base(args: argparse.Namespace) -> int:
    repo, keyring, info = _repo(args), bk.load_keyring(args.key_file), _conninfo(args.dsn_file)
    started = _now()
    backup_id = started.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    work = Path(tempfile.mkdtemp(prefix="evren-base-"))
    target = repo / "base" / backup_id
    try:
        with _connect(info) as conn:
            stats = _stats(conn)
            pg_version = conn.execute("SHOW server_version").fetchone()[0]
        env = dict(os.environ)
        if "password" in info:
            env["PGPASSWORD"] = info["password"]
        from psycopg.conninfo import make_conninfo

        dsn = make_conninfo(**{k: v for k, v in info.items() if k != "password"})
        _run([_pg_bin("pg_basebackup", args.pg_bin), "-d", dsn, "-D", str(work / "out"), "-Ft", "-X", "fetch",
              "-c", "fast", "-l", f"evren {backup_id}", "--manifest-checksums=SHA256"], env=env)
        target.mkdir(mode=0o700)
        files = []
        start_wal = None
        for src in sorted((work / "out").iterdir()):
            if src.name == "base.tar":
                start_wal = _start_wal(src)
            name = src.name + ".evb"
            size, digest = bk.encrypt_file(src, target / name, keyring)
            files.append({"name": name, "source": src.name, "size": size, "sha256": digest})
        manifest = bk.build_manifest(backup_id, files=files, key_id=keyring.key_id, created_at=started,
                                     pg_version=pg_version, start_wal=start_wal, stats=stats)
        tmp = target / f".{bk.MANIFEST}.tmp"
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, target / bk.MANIFEST)  # manifesto en son: manifestosuz dizin eksik yedektir
        total = sum(f["size"] for f in files)
        _record(info, "base", "ok", backup_id=backup_id, started=started, size=total,
                details={"files": len(files), "start_wal": start_wal, "ci_count": stats["ci_count"],
                         "key_id": keyring.key_id})
        _say(f"temel yedek hazır: {backup_id} ({total} bayt, {len(files)} dosya, başlangıç WAL {start_wal})")
        return 0
    except bk.BackupError as exc:
        shutil.rmtree(target, ignore_errors=True)
        _record(info, "base", "failed", backup_id=backup_id, started=started, details={"error": str(exc)})
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_wal_push(args: argparse.Namespace) -> int:
    """``archive_command``: aynı ad aynı içerikle yeniden gelirse başarı, farklı içerikle gelirse hata (PostgreSQL
    belgesindeki kural; arşivdeki dosya üzerine yazılmaz)."""
    if not bk.valid_wal_name(args.name):
        raise bk.BackupError("Geçersiz WAL adı")
    repo, keyring = _repo(args), bk.load_keyring(args.key_file)
    dst = repo / "wal" / f"{args.name}.evb"
    plain = bk.sha256_file(args.path)
    side = dst.with_name(dst.name + ".sha256")
    if dst.exists():
        if side.exists():
            stored = side.read_text().strip()
        else:  # önceki deneme özet dosyasını yazmadan kesilmiş: arşivdeki dosyayı çözüp karşılaştır
            work = Path(tempfile.mkdtemp(prefix="evren-wal-"))
            try:
                bk.decrypt_file(dst, work / "wal", keyring)
                stored = bk.sha256_file(work / "wal")
            finally:
                shutil.rmtree(work, ignore_errors=True)
        if stored == plain:
            side.write_text(plain + "\n")
            return 0
        raise bk.BackupError("Arşivde aynı adlı farklı WAL dosyası var")
    tmp = side.with_name(f".{side.name}.tmp")
    tmp.write_text(plain + "\n")
    os.replace(tmp, side)  # önce özet, sonra şifreli dosya (atomik)
    bk.encrypt_file(args.path, dst, keyring)
    return 0


def cmd_wal_fetch(args: argparse.Namespace) -> int:
    """``restore_command``: dosya yoksa 1 döner (PostgreSQL bunu arşivin sonu sayar), varsa çözüp yerine koyar."""
    if not bk.valid_wal_name(args.name):
        raise bk.BackupError("Geçersiz WAL adı")
    repo, keyring = _repo(args), bk.load_keyring(args.key_file)
    src = repo / "wal" / f"{args.name}.evb"
    if not src.exists():
        return 1
    bk.decrypt_file(src, args.path, keyring)
    side = src.with_name(src.name + ".sha256")
    if side.exists() and bk.sha256_file(args.path) != side.read_text().strip():
        Path(args.path).unlink(missing_ok=True)
        raise bk.BackupError("WAL dosyası özeti tutmuyor")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    repo = _repo(args)
    for bid in _backups(repo):
        m = bk.read_manifest(repo / "base" / bid)
        _say(f"{bid}  {sum(f['size'] for f in m['files'])} bayt  WAL {m.get('start_wal')}  "
             f"CI {m['stats'].get('ci_count')}  anahtar {m['key_id']}")
    wal = sorted(p.name for p in (repo / "wal").glob("*.evb"))
    _say(f"WAL arşivi: {len(wal)} dosya" + (f", son {wal[-1][:-4]}" if wal else ""))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo, keyring = _repo(args), bk.load_keyring(args.key_file)
    info = _conninfo(args.dsn_file) if args.dsn_file else None
    backup_id = _resolve(repo, args.backup)
    started = _now()
    problems = bk.verify_manifest(repo / "base" / backup_id, keyring)
    _record(info, "verify", "failed" if problems else "ok", backup_id=backup_id, started=started,
            details={"problems": problems[:20]})
    if problems:
        for p in problems:
            _say(f"SORUN: {p}")
        return 2
    _say(f"yedek sağlam: {backup_id}")
    return 0


def _extract(repo: Path, backup_id: str, keyring: bk.Keyring, target: Path, work: Path) -> dict[str, Any]:
    directory = repo / "base" / backup_id
    problems = bk.verify_manifest(directory)
    if problems:
        raise bk.BackupError("Yedek bütünlüğü bozuk: " + "; ".join(problems[:3]))
    manifest = bk.read_manifest(directory)
    if target.exists() and any(target.iterdir()):
        raise bk.BackupError("Hedef dizin boş değil")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for f in manifest["files"]:
        if f.get("source") != "base.tar":
            continue  # backup_manifest kanıttır; tablo alanı arşivleri desteklenmez (ADR-0057)
        plain = work / "base.tar"
        bk.decrypt_file(directory / f["name"], plain, keyring)
        with tarfile.open(plain) as tar:
            members = tar.getmembers()
            for m in members:
                bk.safe_member(m.name)
            tar.extractall(target, members=members, filter="data")
        plain.unlink()
    target.chmod(0o700)
    return manifest


def _restore_command(args: argparse.Namespace) -> str:
    """PostgreSQL bu komutu kabukla çalıştırır: yollar tırnaklanır; ``%`` PostgreSQL'in yer tutucusu olduğundan yolda
    kabul edilmez."""
    parts = [sys.executable, str(TOOL), "--repo", str(Path(args.repo).resolve()), "--key-file",
             str(Path(args.key_file).resolve())]
    if any("%" in x for x in parts):
        raise bk.BackupError("Yedek deposu veya anahtar yolunda % kullanılamaz")
    return " ".join(shlex.quote(x) for x in parts) + " wal-fetch %f %p"


def _prepare_recovery(target: Path, args: argparse.Namespace, target_time: datetime | None) -> None:
    (target / "recovery.signal").write_text("")
    with open(target / "postgresql.auto.conf", "a", encoding="utf-8") as f:
        f.write("\n" + bk.recovery_settings(_restore_command(args), target_time=target_time))


def cmd_restore(args: argparse.Namespace) -> int:
    repo, keyring = _repo(args), bk.load_keyring(args.key_file)
    backup_id = _resolve(repo, args.backup)
    target = Path(args.target)
    work = Path(tempfile.mkdtemp(prefix="evren-restore-"))
    try:
        _extract(repo, backup_id, keyring, target, work)
        _prepare_recovery(target, args, _parse_time(args.time))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _say(f"geri yüklendi: {backup_id} → {target}; kümeyi başlatın (kurtarma WAL arşivinden ilerler, sonra yükselir)")
    return 0


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        raise bk.BackupError("Zaman ISO 8601 biçiminde olmalı (ör. 2026-11-30T14:00:00+03:00)") from None
    if t.tzinfo is None:
        raise bk.BackupError("Zaman saat dilimiyle verilmeli")
    return t


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _last_archived_segment(repo: Path) -> str | None:
    """Arşivdeki en ileri WAL parçasının parça numarası (zaman çizelgesi hariç 16 onaltılık)."""
    names = [p.name[:-4] for p in (repo / "wal").glob("*.evb")]
    segs = [n[8:24] for n in names if len(n) == 24 and bk.valid_wal_name(n)]
    return max(segs) if segs else None


def _replayed_segment(conn: Any) -> str | None:
    """Kurtarmanın uyguladığı son WAL konumunun parça numarası (yükseltmeden sonra da sabit kalır)."""
    lsn, seg_size = conn.execute(
        """SELECT (pg_last_wal_replay_lsn() - '0/0'::pg_lsn)::bigint,
                  (SELECT setting::bigint FROM pg_settings WHERE name = 'wal_segment_size')""").fetchone()
    if lsn is None:
        return None
    segno, per_id = lsn // seg_size, 0x100000000 // seg_size
    return f"{segno // per_id:08X}{segno % per_id:08X}"


def checks(conn: Any, manifest: dict[str, Any] | None, *, archived_last: str | None = None) -> list[dict[str, Any]]:
    """Geri yüklenmiş kopyada Evren denetimleri (hangi araçla geri yüklenmiş olursa olsun). ``archived_last``
    verilirse (hedef zaman yokken) kurtarmanın arşivin sonuna kadar ilerlediği de denetlenir: arşivde boşluk veya
    ``restore_command``'ın okuyamadığı dosya, PostgreSQL için "arşivin sonu"dur ve sessizce eksik geri yükleme olur."""
    from evren_core.audit import ARCHIVED_UNTIL_SQL, STREAMS, SealRecord, verify_chain
    from evren_governance.audit_seal import rows_for

    out: list[dict[str, Any]] = []

    def add(cid: str, label: str, ok: bool, detail: str) -> None:
        out.append({"id": cid, "label": label, "ok": ok, "detail": detail})

    in_recovery = conn.execute("SELECT pg_is_in_recovery()").fetchone()[0]
    add("recovery", "Kurtarma tamamlandı", not in_recovery,
        "Küme okuma-yazma kipinde" if not in_recovery else "Küme hâlâ kurtarma kipinde")
    applied = [r[0] for r in conn.execute("SELECT version FROM meta.schema_migration ORDER BY version").fetchall()]
    repo_versions = sorted(p.stem for p in (REPO / "db" / "migrations").glob("*.sql"))
    expected = (manifest or {}).get("stats", {}).get("migrations")
    if expected is not None:
        missing = sorted(set(expected) - set(applied))
        add("migrations", "Yedekteki göçlerin hepsi var", not missing,
            f"{len(applied)} göç" + (f"; eksik: {', '.join(missing[:3])}" if missing else ""))
    pending = sorted(set(repo_versions) - set(applied))
    unknown = sorted(set(applied) - set(repo_versions))
    if not applied:
        detail = "göç defteri boş (veritabanı göç aracıyla kurulmamış; sürüm denetlenemedi)"
    elif unknown:
        detail = f"bu sürümde olmayan göç: {', '.join(unknown[:3])} (yedek daha yeni bir sürümden)"
    else:
        detail = f"geri yüklendikten sonra uygulanacak {len(pending)} göç" if pending else "eksik göç yok"
    add("migrations_code", "Göçler bu sürümle uyumlu", not unknown, detail)
    if archived_last is not None:
        replayed = _replayed_segment(conn)
        reached = replayed is not None and replayed >= archived_last
        add("wal_replay", "WAL arşivinin sonuna kadar ilerlendi", reached,
            f"uygulanan son parça {replayed or '—'}, arşivdeki son parça {archived_last}"
            + ("" if reached else "; arşivde boşluk veya okunamayan WAL var (RPO hedefi tutmaz)"))
    ci = conn.execute("SELECT count(*) FROM cmdb.cmdb_ci").fetchone()[0]
    want = (manifest or {}).get("stats", {}).get("ci_count")
    add("ci", "CI'lar okunuyor", ci > 0 or not want,
        f"{ci} CI" + (f" (yedek anında {want})" if want is not None else ""))
    last = conn.execute("SELECT max(changed_at) FROM audit.ci_change").fetchone()[0]
    add("restore_point", "Geri dönülen an", True,
        f"son değişiklik {last.isoformat()}" if last else "değişim geçmişi boş")
    problems, total = [], 0
    archived = dict(conn.execute(ARCHIVED_UNTIL_SQL).fetchall()) if conn.execute(
        "SELECT to_regclass('audit.history_purge') IS NOT NULL").fetchone()[0] else {}
    for stream in STREAMS:
        seals = [SealRecord.from_row(r) for r in conn.execute(
            f"SELECT {SealRecord.SQL_COLUMNS} FROM audit.seal WHERE stream = %s ORDER BY period_start",  # noqa: S608  # nosec B608 (sabit sütun listesi)
            (stream,)).fetchall()]
        for seal, problem in verify_chain(seals, None, lambda s: rows_for(conn, s), archived.get(stream)):
            total += 1
            if problem:
                problems.append(f"{stream} {seal.period_start.isoformat()}: {problem}")
    add("audit_chain", "Denetim izi mühür zinciri sağlam", not problems,
        f"{total} mühür doğrulandı" if not problems else f"{len(problems)} sorun: {problems[0]}")
    return out


def _candidate_users(info: dict[str, str] | None, run_as: str | None) -> list[str]:
    import getpass

    names = [(info or {}).get("user"), os.environ.get("PGUSER"), run_as, getpass.getuser(), "postgres"]
    return list(dict.fromkeys(n for n in names if n))


def _fatal_line(log: Path) -> str:
    """Geçici kümenin günlüğündeki son FATAL/ERROR iletisi (neden başlamadığı veya durduğu)."""
    lines = [ln for ln in (log.read_text(errors="replace").splitlines() if log.exists() else [])
             if "FATAL" in ln or "ERROR" in ln]
    return lines[-1].split(":  ", 1)[-1] if lines else ""


def _wait_and_check(sock: Path, port: int, dbname: str, users: list[str], timeout: int,
                    manifest: dict[str, Any], archived_last: str | None, data: Path, log: Path) -> list[dict[str, Any]]:
    """Kurtarma bitene kadar bekler; denetimleri kümenin kurucu süper kullanıcısıyla (OID 10) yapar. Bağlantı yalnızca
    tatbikatın özel soketinden ve ``trust`` ile; ağ dinlenmez. Küme kurtarma sırasında durursa (ör. hedef zamana
    ulaşılamadı) beklemeden günlükteki nedenle hata verir."""
    import psycopg

    deadline = time.monotonic() + timeout
    while True:
        if not (data / "postmaster.pid").exists():
            reason = _fatal_line(log)
            raise bk.BackupError("Geri yüklenen küme kurtarma sırasında durdu" + (f": {reason}" if reason else ""))
        for user in users:
            try:
                with psycopg.connect(host=str(sock), port=port, user=user, dbname=dbname, autocommit=True,
                                     connect_timeout=5) as conn:
                    owner = conn.execute("SELECT rolname FROM pg_roles WHERE oid = 10").fetchone()[0]
                    recovering = conn.execute("SELECT pg_is_in_recovery()").fetchone()[0]
                if recovering and time.monotonic() <= deadline:
                    break  # sonraki turda yeniden dene
                with psycopg.connect(host=str(sock), port=port, user=owner, dbname=dbname, autocommit=True,
                                     connect_timeout=5) as conn:
                    return checks(conn, manifest, archived_last=archived_last)
            except psycopg.OperationalError:
                continue
        if time.monotonic() > deadline:
            raise bk.BackupError("Geri yüklenen kümeye bağlanılamadı veya kurtarma süre içinde bitmedi")
        time.sleep(0.5)


def cmd_drill(args: argparse.Namespace) -> int:
    """Geri yükleme tatbikatı: boş bir dizine geri yükle, geçici kümeyi başlat, kurtarmayı bekle, Evren denetimlerini
    yap, durdur ve sil. Süre (RTO ölçümü) ve sonuç kaynak veritabanına yazılır."""
    repo, keyring = _repo(args), bk.load_keyring(args.key_file)
    info = _conninfo(args.dsn_file) if args.dsn_file else None
    if os.geteuid() == 0 and not args.run_as:
        raise bk.BackupError("PostgreSQL kök kullanıcıyla çalışmaz; --run-as postgres verin")
    started, t0 = _now(), time.monotonic()
    target_time = _parse_time(args.time)
    backup_id = None
    work = Path(tempfile.mkdtemp(prefix="evren-drill-"))
    data, sock, port = work / "data", work / "sock", _free_port()
    pg_ctl = _pg_bin("pg_ctl", args.pg_bin)
    result: list[dict[str, Any]] = []
    started_cluster = False
    try:
        backup_id = _resolve(repo, args.backup)
        manifest = _extract(repo, backup_id, keyring, data, work)
        _prepare_recovery(data, args, target_time)
        sock.mkdir(mode=0o700)
        hba = work / "pg_hba.conf"
        hba.write_text("local all all trust\n")  # yalnızca özel soket dizini; ağ dinlenmez
        ident = work / "pg_ident.conf"
        ident.write_text("")
        if not (data / "postgresql.conf").exists():
            # Ayar dosyası veri dizini dışında (ör. Debian/Ubuntu düzeni /etc/postgresql): yedeğe girmez; tatbikat
            # varsayılanlarla ve aşağıdaki komut satırı ayarlarıyla başlar
            (data / "postgresql.conf").write_text("# Evren tatbikatı: kaynak kümenin ayar dosyası veri dizini dışında\n")
        if args.run_as:
            _run(["chown", "-R", args.run_as, str(work)])
            for p in (Path(args.repo) / "wal", Path(args.key_file)):
                try:  # restore_command küme kullanıcısıyla çalışır: okuyamazsa kurtarma sessizce erken biter
                    _run(["test", "-r", str(p)], run_as=args.run_as)
                except bk.BackupError:
                    raise bk.BackupError(f"{args.run_as} kullanıcısı yedek deposunu veya anahtarı okuyamıyor") from None
        opts = (f"-p {port} -k {sock} -c listen_addresses='' -c hba_file={hba} -c ident_file={ident} "
                "-c archive_mode=off -c shared_preload_libraries='' -c logging_collector=off -c ssl=off")
        try:
            _run([pg_ctl, "-D", str(data), "-l", str(work / "drill.log"), "-o", opts, "-w", "-t", str(args.timeout),
                  "start"], run_as=args.run_as, timeout=args.timeout + 30)
        except bk.BackupError:
            reason = _fatal_line(work / "drill.log")
            raise bk.BackupError("Geri yüklenen küme başlamadı" + (f": {reason}" if reason else "")) from None
        started_cluster = True
        dbname = (info or {}).get("dbname") or os.environ.get("PGDATABASE") or "evren"
        result = _wait_and_check(sock, port, dbname, _candidate_users(info, args.run_as), args.timeout, manifest,
                                 None if target_time else _last_archived_segment(repo), data, work / "drill.log")
    except bk.BackupError as exc:
        result.append({"id": "restore", "label": "Geri yükleme", "ok": False, "detail": str(exc)})
    except Exception as exc:
        log = (work / "drill.log")
        tail = log.read_text(errors="replace").strip().splitlines()[-2:] if log.exists() else []
        result.append({"id": "restore", "label": "Geri yükleme", "ok": False,
                       "detail": f"{type(exc).__name__}" + (f": {' | '.join(tail)}" if tail else "")})
    finally:
        if started_cluster:
            try:
                _run([pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"], run_as=args.run_as, timeout=120)
            except bk.BackupError as exc:
                _say(f"uyarı: geçici küme durdurulamadı ({exc})")
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    seconds = round(time.monotonic() - t0, 1)
    ok = bool(result) and all(c["ok"] for c in result)
    _record(info, "drill", "ok" if ok else "failed", backup_id=backup_id, started=started,
            details={"checks": result, "seconds": seconds, "target_time": target_time.isoformat() if target_time
                     else None})
    for c in result:
        _say(f"{'✓' if c['ok'] else '✗'} {c['label']}: {c['detail']}")
    _say(f"tatbikat {'başarılı' if ok else 'BAŞARISIZ'}: {backup_id or '—'} · {seconds} sn")
    return 0 if ok else 2


def cmd_check(args: argparse.Namespace) -> int:
    """Başka bir araçla (ör. pgBackRest) geri yüklenmiş kopyada aynı denetimler; sonuç kaynak veritabanına."""
    restored = _conninfo(args.restored_dsn_file)
    info = _conninfo(args.dsn_file) if args.dsn_file else None
    started = _now()
    with _connect(restored) as conn:
        result = checks(conn, None)
    ok = all(c["ok"] for c in result)
    _record(info, "drill", "ok" if ok else "failed", backup_id=args.label, started=started,
            details={"checks": result, "external": True, "seconds": args.seconds})
    for c in result:
        _say(f"{'✓' if c['ok'] else '✗'} {c['label']}: {c['detail']}")
    return 0 if ok else 2


def cmd_outbox_replay(args: argparse.Namespace) -> int:
    """Kafka kaybı: belirtilen andan sonraki olaylar yeniden yayımlanmak üzere işaretlenir (outbox satırları silinmez;
    tüketiciler sys_id ile özdeşlik korur — dizinleyici üzerine yazar)."""
    info = _conninfo(args.dsn_file)
    since = _parse_time(args.since)
    started = _now()
    with _connect(info) as conn:
        n = conn.execute("UPDATE events.outbox SET published_at = NULL WHERE created_at >= %s AND published_at IS NOT NULL",
                         (since,)).rowcount
    _record(info, "replay", "ok", backup_id=None, started=started, details={"since": since.isoformat(), "events": n})
    _say(f"{n} olay yeniden yayımlanacak (uzlaştırıcının olay yayıncısı sırayla gönderir)")
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    """En yeni ``--keep`` yedek kalır; daha eskiler ve en eski kalan yedeğin başlangıcından önceki WAL'lar silinir
    (zaman çizelgesi geçmiş dosyaları kalır)."""
    repo = _repo(args)
    info = _conninfo(args.dsn_file) if args.dsn_file else None
    if args.keep < 1:
        raise bk.BackupError("En az bir yedek kalmalı")
    started = _now()
    ids = _backups(repo)
    drop, keep = ids[:-args.keep], ids[-args.keep:]
    for bid in drop:
        shutil.rmtree(repo / "base" / bid)
    removed_wal = 0
    oldest = bk.read_manifest(repo / "base" / keep[0]).get("start_wal") if keep else None
    if oldest:
        for p in (repo / "wal").glob("*.evb"):
            name = p.name[:-4]
            if len(name) >= 24 and not name.endswith(".history") and name[:24] < oldest[:24]:
                p.unlink()
                p.with_name(p.name + ".sha256").unlink(missing_ok=True)
                removed_wal += 1
    _record(info, "prune", "ok", backup_id=None, started=started,
            details={"removed_backups": len(drop), "removed_wal": removed_wal, "kept": keep})
    _say(f"silinen yedek {len(drop)}, silinen WAL {removed_wal}; kalan {len(keep)} yedek")
    return 0


# ---------------------------------------------------------------------------------------------- değişim geçmişi arşivi
HISTORY_FORMAT = 1


def _history_policy(conn: Any) -> dict[str, Any]:
    from evren_core.retention import TablePolicy

    rows = conn.execute("SELECT tbl, online_months, online_days, archive_years, personal_data, purpose, legal_basis "
                        "FROM meta.retention_policy").fetchall()
    return {r[0]: TablePolicy(*r) for r in rows}


def _history_seals(conn: Any, stream: str, start: datetime, end: datetime) -> list[Any]:
    from evren_core.audit import SealRecord

    return [SealRecord.from_row(r) for r in conn.execute(
        f"SELECT {SealRecord.SQL_COLUMNS} FROM audit.seal WHERE stream = %s AND period_end > %s "  # noqa: S608  # nosec B608
        "AND period_start < %s ORDER BY period_start", (stream, start, end)).fetchall()]


def _history_record(conn: Any, kind: str, status: str, tbl: str, start: datetime, end: datetime, *,
                    rows: int | None = None, location: str | None = None, sha: str | None = None,
                    key_id: str | None = None, details: dict[str, Any] | None = None) -> int:
    from psycopg.types.json import Jsonb

    return int(conn.execute(
        """INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, row_count, location, sha256,
                                            key_id, actor, details)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (kind, status, tbl, start, end, rows, location, sha, key_id, f"tool:{socket.gethostname()}"[:120],
         Jsonb(details or {}))).fetchone()[0])


def _export_month(conn: Any, stream: str, start: datetime, end: datetime, out: Path) -> int:
    """Dönemin kayıtlarını mühürdeki biçimle (``canonical_line``, kimlik sırasıyla) düz dosyaya yazar."""
    from evren_core.audit import SEAL_SQL, canonical_line

    n = 0
    with open(out, "wb") as f, conn.cursor() as cur:
        for row in cur.stream(SEAL_SQL[stream], (start, end)):
            f.write(canonical_line(row) + b"\n")
            n += 1
    return n


def _lines(path: Path) -> Any:
    with open(path, "rb") as f:
        for line in f:
            yield line.rstrip(b"\n")


def cmd_history_archive(args: argparse.Namespace) -> int:
    """Çevrimiçi süresi dolmuş ayları en eskiden başlayarak şifreli arşive alır, mühürlerle doğrular; ``--purge``
    ile doğrulanmış ayı çevrimiçi tablodan kaldırır (``audit.history_purge``: süre, mühür ve arşiv denetimi)."""
    from evren_core.retention import CATALOG, due_months, month_label

    repo, keyring, info = _repo(args), bk.load_keyring(args.key_file), _conninfo(args.dsn_file)
    tables = args.table or [t for t, s in CATALOG.items() if not s.derived]
    worst = 0
    with _connect(info) as conn:
        policy = _history_policy(conn)
        now = conn.execute("SELECT now()").fetchone()[0]
        for tbl in tables:
            spec, pol = CATALOG.get(tbl), policy.get(tbl)
            if spec is None or spec.derived or pol is None or spec.stream is None:
                _say(f"{tbl}: arşivlenen bir geçmiş tablosu değil veya politikası yok")
                worst = 2
                continue
            oldest = conn.execute(f"SELECT min({spec.time_column}) FROM {spec.table}").fetchone()[0]  # noqa: S608  # nosec B608
            months = due_months(pol, oldest, now)[:args.max_months]
            if not months:
                _say(f"{spec.label}: saklama süresi dolan ay yok")
            for start, end in months:
                ok, archive_id = _archive_month(conn, repo, keyring, spec, start, end, month_label(start))
                if not ok:
                    worst = 2
                    break  # en eskiden başlanır: bozuk ay geçilmez
                if args.purge:
                    try:
                        n = conn.execute("SELECT audit.history_purge(%s, %s, %s, %s)",
                                         (tbl, start, end, archive_id)).fetchone()[0]
                    except Exception as exc:
                        _say(f"✗ {spec.label} {month_label(start)}: kaldırılamadı ({_db_message(exc)})")
                        worst = 2
                        break
                    _say(f"✓ {spec.label} {month_label(start)}: {n} kayıt çevrimiçi tablodan kaldırıldı")
    return worst


def _db_message(exc: Exception) -> str:
    diag = getattr(exc, "diag", None)
    return (getattr(diag, "message_primary", None) or type(exc).__name__)[:300]


def _archive_month(conn: Any, repo: Path, keyring: bk.Keyring, spec: Any, start: datetime, end: datetime,
                   label: str) -> tuple[bool, int | None]:
    from evren_core.retention import archive_problems

    count = conn.execute(f"SELECT count(*) FROM {spec.table} WHERE {spec.time_column} >= %s "  # noqa: S608  # nosec B608
                         f"AND {spec.time_column} < %s", (start, end)).fetchone()[0]
    prior = conn.execute("""SELECT id, location FROM ops.history_archive WHERE kind = 'archive' AND status = 'ok'
                             AND tbl = %s AND period_start = %s AND period_end = %s AND row_count = %s
                           ORDER BY id DESC LIMIT 1""", (spec.table, start, end, count)).fetchone()
    if prior and (repo / prior[1] / "data.evb").exists():
        _say(f"= {spec.label} {label}: önceki doğrulanmış arşiv kullanılıyor ({prior[1]})")
        return True, int(prior[0])
    location = f"history/{spec.table}/{label}-{uuid.uuid4().hex[:6]}"
    target = repo / location
    work = Path(tempfile.mkdtemp(prefix="evren-history-"))
    try:
        plain = work / "rows"
        rows = _export_month(conn, spec.stream, start, end, plain)
        seals = _history_seals(conn, spec.stream, start, end)
        problems, windows = archive_problems(_lines(plain), seals, start, end)
        if rows != count:
            problems.append(f"Dışa aktarımda {rows} kayıt, tabloda {count} kayıt (dışa aktarım sırasında değişti)")
        target.mkdir(parents=True, mode=0o700)
        size, sha = bk.encrypt_file(plain, target / "data.evb", keyring)
        manifest = {"format": HISTORY_FORMAT, "table": spec.table, "stream": spec.stream,
                    "period_start": start.isoformat(), "period_end": end.isoformat(), "rows": rows,
                    "file": "data.evb", "size": size, "sha256": sha, "key_id": keyring.key_id,
                    "created_at": _now().isoformat(), "windows": windows, "problems": problems}
        tmp = target / f".{bk.MANIFEST}.tmp"
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, target / bk.MANIFEST)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    status = "failed" if problems else "ok"
    archive_id = _history_record(conn, "archive", status, spec.table, start, end, rows=rows, location=location,
                                 sha=sha, key_id=keyring.key_id,
                                 details={"windows": len(windows), "problems": problems[:10]})
    if problems:
        for p in problems[:10]:
            _say(f"✗ {spec.label} {label}: {p}")
        return False, archive_id
    _say(f"✓ {spec.label} {label}: {rows} kayıt arşivlendi ve {len(windows)} mühür dönemiyle doğrulandı ({location})")
    return True, archive_id


def _read_history(repo: Path, location: str, keyring: bk.Keyring, work: Path) -> tuple[dict[str, Any], Path]:
    directory = repo / location
    manifest = json.loads((directory / bk.MANIFEST).read_text(encoding="utf-8"))
    if manifest.get("format") != HISTORY_FORMAT:
        raise bk.BackupError("Arşiv manifestosu tanınmadı")
    data = directory / str(manifest.get("file", "data.evb"))
    if bk.sha256_file(data) != manifest.get("sha256"):
        raise bk.BackupError("Arşiv dosyası manifestodaki özetle tutmuyor (bozulmuş veya değiştirilmiş)")
    plain = work / "rows"
    bk.decrypt_file(data, plain, keyring)
    return manifest, plain


def cmd_history_verify(args: argparse.Namespace) -> int:
    """Arşiv dosyalarını çözer ve veritabanındaki mühürlerle yeniden karşılaştırır (mühürler kalıcıdır)."""
    from evren_core.retention import CATALOG, archive_problems

    repo, keyring, info = _repo(args), bk.load_keyring(args.key_file), _conninfo(args.dsn_file)
    worst = 0
    with _connect(info) as conn:
        rows = conn.execute("""SELECT DISTINCT ON (location) tbl, period_start, period_end, row_count, location
                                 FROM ops.history_archive
                                WHERE kind = 'archive' AND status = 'ok' AND location IS NOT NULL
                                  AND (%s::text IS NULL OR tbl = %s)
                                  AND location NOT IN (SELECT location FROM ops.history_archive
                                                        WHERE kind = 'destroy' AND location IS NOT NULL)
                                ORDER BY location, id DESC""", (args.table, args.table)).fetchall()
        for tbl, start, end, count, location in rows:
            spec = CATALOG[tbl]
            work = Path(tempfile.mkdtemp(prefix="evren-history-"))
            try:
                manifest, plain = _read_history(repo, location, keyring, work)
                problems, windows = archive_problems(_lines(plain), _history_seals(conn, spec.stream, start, end),
                                                     start, end)
                total = sum(w["rows"] for w in windows)
                if total != count:
                    problems.append(f"Arşivde {total} kayıt, arşiv kaydında {count}")
            except (bk.BackupError, OSError, ValueError) as exc:
                problems, manifest = [str(exc) if isinstance(exc, bk.BackupError) else type(exc).__name__], {}
            finally:
                shutil.rmtree(work, ignore_errors=True)
            _history_record(conn, "verify", "failed" if problems else "ok", tbl, start, end, rows=count,
                            location=location, sha=manifest.get("sha256"), key_id=manifest.get("key_id"),
                            details={"problems": problems[:10]})
            if problems:
                worst = 2
                for p in problems[:5]:
                    _say(f"✗ {spec.label} {location}: {p}")
            else:
                _say(f"✓ {spec.label} {location}: {count} kayıt mühürlerle tutuyor")
    if not rows:
        _say("doğrulanacak arşiv yok")
    return worst


def cmd_history_prune(args: argparse.Namespace) -> int:
    """Arşiv süresi dolan (ve çevrimiçi tablodan kaldırılmış) dönemlerin arşivini imha eder; imha kaydı tutulur."""
    from evren_core.retention import CATALOG, destroy_due

    repo, info = _repo(args), _conninfo(args.dsn_file)
    with _connect(info) as conn:
        policy = _history_policy(conn)
        now = conn.execute("SELECT now()").fetchone()[0]
        rows = conn.execute("""SELECT DISTINCT ON (a.location) a.tbl, a.period_start, a.period_end, a.location,
                                      EXISTS (SELECT 1 FROM audit.history_purge h WHERE h.tbl = a.tbl
                                               AND h.period_start = a.period_start AND h.period_end = a.period_end)
                                 FROM ops.history_archive a
                                WHERE a.kind = 'archive' AND a.status = 'ok' AND a.location IS NOT NULL
                                  AND a.location NOT IN (SELECT location FROM ops.history_archive
                                                          WHERE kind = 'destroy' AND location IS NOT NULL)
                                ORDER BY a.location, a.id DESC""").fetchall()
        destroyed = kept = 0
        for tbl, start, end, location, purged in rows:
            pol = policy.get(tbl)
            if pol is None or not destroy_due(pol, end, now):
                kept += 1
                continue
            if not purged:
                _say(f"! {CATALOG[tbl].label} {location}: arşiv süresi doldu ama dönem hâlâ çevrimiçi; önce kaldırın")
                kept += 1
                continue
            if args.dry_run:
                _say(f"(prova) imha edilecek: {location}")
                continue
            shutil.rmtree(repo / location, ignore_errors=True)
            _history_record(conn, "destroy", "ok", tbl, start, end, location=location,
                            details={"archive_years": pol.archive_years})
            destroyed += 1
            _say(f"✓ imha edildi: {location}")
    _say(f"imha edilen arşiv {destroyed}, kalan {kept}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.environ.get("EVREN_BACKUP_DIR"))
    ap.add_argument("--key-file", default=os.environ.get("EVREN_BACKUP_KEY_FILE"))
    ap.add_argument("--dsn-file", default=os.environ.get("EVREN_BACKUP_DSN_FILE"))
    ap.add_argument("--pg-bin", default=os.environ.get("EVREN_PG_BIN"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("keygen")
    p.add_argument("--out", required=True)
    sub.add_parser("base")
    p = sub.add_parser("wal-push")
    p.add_argument("path")
    p.add_argument("name")
    p = sub.add_parser("wal-fetch")
    p.add_argument("name")
    p.add_argument("path")
    sub.add_parser("list")
    p = sub.add_parser("verify")
    p.add_argument("backup", nargs="?")
    p = sub.add_parser("restore")
    p.add_argument("backup")
    p.add_argument("--target", required=True)
    p.add_argument("--time")
    p = sub.add_parser("drill")
    p.add_argument("backup", nargs="?")
    p.add_argument("--time")
    p.add_argument("--run-as")
    p.add_argument("--keep", action="store_true", help="geçici dizini silme (inceleme için)")
    p.add_argument("--timeout", type=int, default=600)
    p = sub.add_parser("check")
    p.add_argument("--restored-dsn-file", required=True)
    p.add_argument("--label", help="kurumun yedek kimliği")
    p.add_argument("--seconds", type=float, help="kurumun ölçtüğü geri yükleme süresi (RTO)")
    p = sub.add_parser("outbox-replay")
    p.add_argument("--since", required=True)
    p = sub.add_parser("prune")
    p.add_argument("--keep", type=int, default=7)
    p = sub.add_parser("history-archive", help="süresi dolan geçmişi arşivle (ve --purge ile kaldır)")
    p.add_argument("--table", action="append", help="yalnızca bu tablo (tekrarlanabilir)")
    p.add_argument("--purge", action="store_true", help="doğrulanan ayı çevrimiçi tablodan kaldır")
    p.add_argument("--max-months", type=int, default=12, help="bir çalışmada en çok kaç ay")
    p = sub.add_parser("history-verify", help="arşivleri mühürlerle yeniden doğrula")
    p.add_argument("--table")
    p = sub.add_parser("history-prune", help="arşiv süresi dolan arşivleri imha et")
    p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    handlers = {"keygen": cmd_keygen, "base": cmd_base, "wal-push": cmd_wal_push, "wal-fetch": cmd_wal_fetch,
                "list": cmd_list, "verify": cmd_verify, "restore": cmd_restore, "drill": cmd_drill,
                "check": cmd_check, "outbox-replay": cmd_outbox_replay, "prune": cmd_prune,
                "history-archive": cmd_history_archive, "history-verify": cmd_history_verify,
                "history-prune": cmd_history_prune}
    try:
        return handlers[args.cmd](args)
    except bk.BackupError as exc:
        print(f"hata: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
