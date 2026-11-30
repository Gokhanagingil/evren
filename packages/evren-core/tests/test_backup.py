"""Yedekleme ve kurtarma (A1.1, ADR-0057): şifreli parçalı biçim (kurcalama, kesme, sıra, yanlış anahtar, anahtar
döndürme), anahtar dosyası, WAL adı ve tar yolu denetimi, manifesto doğrulaması, kurtarma ayarı, durum bulguları ve
uyarı sinyalleri. Veriler sentetiktir; anahtarlar test içinde üretilir."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core import backup as bk
from evren_core.metadata import load_metadata
from evren_core.ops import AlertRule, OpsSnapshot, evaluate, load_rules

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SMALL = 1000  # çok parçalı dosyayı küçük veriyle sınamak için parça boyutu


def ring(*keys: str) -> bk.Keyring:
    return bk.Keyring(tuple(base64.urlsafe_b64decode(k) for k in keys))


@pytest.fixture
def keys() -> tuple[str, str]:
    return bk.generate_key(), bk.generate_key()


def encrypt(data: bytes, keyring: bk.Keyring, chunk: int = SMALL) -> bytes:
    out = io.BytesIO()
    bk.encrypt_stream(io.BytesIO(data), out, keyring, chunk=chunk)
    return out.getvalue()


def decrypt(blob: bytes, keyring: bk.Keyring) -> bytes:
    out = io.BytesIO()
    bk.decrypt_stream(io.BytesIO(blob), out, keyring)
    return out.getvalue()


def frames(blob: bytes) -> list[tuple[int, int]]:
    """(başlangıç, bitiş) çiftleri: başlıktan sonraki her parçanın yeri."""
    pos, out = len(bk.MAGIC) + 20, []
    while pos < len(blob):
        (word,) = struct.unpack(">I", blob[pos:pos + 4])
        end = pos + 4 + (word & 0x7FFFFFFF)
        out.append((pos, end))
        pos = end
    return out


# ------------------------------------------------------------------------------------------------- şifreleme
@pytest.mark.parametrize("size", [0, 1, SMALL - 1, SMALL, SMALL + 1, 5 * SMALL + 17])
def test_roundtrip_any_size_and_digest_matches(keys, size):
    kr = ring(keys[0])
    data = bytes(range(256)) * (size // 256) + bytes(size % 256)
    out = io.BytesIO()
    written, digest = bk.encrypt_stream(io.BytesIO(data), out, kr, chunk=SMALL)
    blob = out.getvalue()
    assert written == len(blob) and digest == hashlib.sha256(blob).hexdigest()
    assert blob.startswith(bk.MAGIC)
    if size >= 64:
        assert data[:64] not in blob  # açık metin görünmez
    assert decrypt(blob, kr) == data
    assert len(frames(blob)) == max(1, -(-size // SMALL))


def test_same_plaintext_encrypts_differently(keys):
    kr = ring(keys[0])
    assert encrypt(b"evren" * 500, kr) != encrypt(b"evren" * 500, kr)  # rastgele nonce öneki


@pytest.mark.parametrize(("damage", "needle"), [
    ("flip", "doğrulanamadı"),
    ("swap", "doğrulanamadı"),
    ("drop_last", "son parça yok"),
    ("cut_mid", "parça kesilmiş"),
    ("cut_len", "bozuk"),
    ("trailing", "son parçadan sonra"),
    ("final_flag", "doğrulanamadı"),
    ("header", "tanınmadı"),
    ("huge", "parça boyutu"),
])
def test_tampered_truncated_or_reordered_file_is_rejected(keys, damage, needle):
    kr = ring(keys[0])
    blob = bytearray(encrypt(bytes(range(256)) * 20, kr))  # 5120 bayt → 6 parça
    fr = frames(bytes(blob))
    if damage == "flip":
        blob[fr[2][0] + 10] ^= 0x01
    elif damage == "swap":
        a, b = fr[1], fr[2]
        blob = blob[:a[0]] + blob[b[0]:b[1]] + blob[a[0]:a[1]] + blob[b[1]:]
    elif damage == "drop_last":
        blob = blob[:fr[-1][0]]
    elif damage == "cut_mid":
        blob = blob[:fr[3][0] + 40]
    elif damage == "cut_len":
        blob = blob[:fr[3][0] + 2]
    elif damage == "trailing":
        blob += b"x"
    elif damage == "final_flag":  # ara parçayı "son" diye işaretle: dosyayı kısaltma girişimi
        start = fr[2][0]
        (word,) = struct.unpack(">I", blob[start:start + 4])
        blob[start:start + 4] = struct.pack(">I", word | 0x80000000)
        blob = blob[:fr[2][1]]
    elif damage == "header":
        blob[0:3] = b"XYZ"
    elif damage == "huge":
        blob[fr[0][0]:fr[0][0] + 4] = struct.pack(">I", bk.CHUNK + 1000)
    with pytest.raises(bk.BackupError, match=needle):
        decrypt(bytes(blob), kr)


def test_wrong_key_is_rejected_and_rotation_keeps_old_backups_readable(keys):
    old, new = keys
    blob = encrypt(b"eski yedek", ring(old))
    with pytest.raises(bk.BackupError, match="şifrelenmemiş") as exc:
        decrypt(blob, ring(new))
    assert old not in str(exc.value) and new not in str(exc.value)
    rotated = ring(new, old)                     # yeni anahtar şifreler, eski anahtar hâlâ çözer
    assert decrypt(blob, rotated) == b"eski yedek"
    fresh = encrypt(b"yeni yedek", rotated)
    assert fresh[len(bk.MAGIC):len(bk.MAGIC) + 12].decode() == rotated.key_id == bk.Keyring.id_of(ring(new).keys[0])
    with pytest.raises(bk.BackupError):
        decrypt(fresh, ring(old))


def test_file_helpers_are_atomic_and_private(tmp_path, keys):
    kr = ring(keys[0])
    src = tmp_path / "veri.bin"
    src.write_bytes(b"\x00" * 3000)
    size, digest = bk.encrypt_file(src, tmp_path / "veri.evb", kr)
    assert (tmp_path / "veri.evb").stat().st_mode & 0o777 == 0o600
    assert bk.sha256_file(tmp_path / "veri.evb") == digest and size == (tmp_path / "veri.evb").stat().st_size
    assert bk.decrypt_file(tmp_path / "veri.evb", tmp_path / "geri.bin", kr) == 3000
    # Bozuk dosya çözülürken hedef oluşmaz, geçici dosya kalmaz
    bad = bytearray((tmp_path / "veri.evb").read_bytes())
    bad[-5] ^= 0xFF
    (tmp_path / "bozuk.evb").write_bytes(bytes(bad))
    with pytest.raises(bk.BackupError):
        bk.decrypt_file(tmp_path / "bozuk.evb", tmp_path / "olmamali.bin", kr)
    assert not (tmp_path / "olmamali.bin").exists()
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


# ------------------------------------------------------------------------------------------------- anahtar dosyası
def test_keyring_file_rules(tmp_path, keys):
    f = tmp_path / "anahtar"
    f.write_text(f"{keys[0]}\n\n{keys[1]}\n")
    kr = bk.load_keyring(f)
    assert len(kr.keys) == 2 and kr.key_id == bk.Keyring.id_of(kr.keys[0])
    for content, needle in (("", "boş"), ("kısa\n", "geçersiz"), (keys[0][:-4] + "\n", "geçersiz"),
                            ("!!!!\n", "geçersiz")):
        f.write_text(content)
        with pytest.raises(bk.BackupError, match=needle) as exc:
            bk.load_keyring(f)
        assert keys[0] not in str(exc.value)
    with pytest.raises(bk.BackupError, match="okunamadı"):
        bk.load_keyring(tmp_path / "yok")
    with pytest.raises(bk.BackupError, match="tanımlı değil"):
        bk.load_keyring(None)


# ------------------------------------------------------------------------------------------------- adlar ve yollar
@pytest.mark.parametrize(("name", "ok"), [
    ("000000010000000000000003", True), ("000000010000000000000003.partial", True),
    ("000000010000000000000002.00000028.backup", True), ("00000002.history", True),
    ("000000010000000000000003/../x", False), ("../000000010000000000000003", False),
    ("00000001000000000000000g", False), ("000000010000000000000003; rm -rf /", False), ("", False),
])
def test_wal_names(name, ok):
    assert bk.valid_wal_name(name) is ok


@pytest.mark.parametrize("name", ["/etc/passwd", "../x", "base/../../x", "a/../../b", ".."])
def test_unsafe_tar_members_are_rejected(name):
    with pytest.raises(bk.BackupError, match="güvensiz"):
        bk.safe_member(name)


def test_safe_tar_members():
    assert str(bk.safe_member("base/1/1259")) == "base/1/1259"
    assert str(bk.safe_member("./PG_VERSION")) == "PG_VERSION"


def test_backup_ids():
    assert bk.valid_backup_id("20261130T120000Z") and bk.valid_backup_id("20261130T120000Z-a1b2c3")
    assert not bk.valid_backup_id("../20261130T120000Z") and not bk.valid_backup_id("son")


# ------------------------------------------------------------------------------------------------- manifesto
def make_backup(tmp_path: Path, kr: bk.Keyring) -> Path:
    d = tmp_path / "20261130T120000Z"
    d.mkdir()
    files = []
    for name, data in (("base.tar.evb", b"a" * 2500), ("backup_manifest.evb", b"{}")):
        raw = tmp_path / f"{name}.raw"
        raw.write_bytes(data)
        size, digest = bk.encrypt_file(raw, d / name, kr)
        files.append({"name": name, "size": size, "sha256": digest})
    doc = bk.build_manifest(d.name, files=files, key_id=kr.key_id, created_at=NOW, pg_version="16.4",
                            start_wal="000000010000000000000004", stats={"ci_count": 3, "migrations": ["0001_core"]})
    (d / bk.MANIFEST).write_text(json.dumps(doc))
    return d


def test_manifest_detects_missing_resized_changed_and_undecryptable_files(tmp_path, keys):
    kr = ring(keys[0])
    d = make_backup(tmp_path, kr)
    assert bk.verify_manifest(d, kr) == []
    assert bk.read_manifest(d)["stats"]["ci_count"] == 3
    assert "anahtarlarla şifrelenmemiş" in " ".join(bk.verify_manifest(d, ring(keys[1])))  # özet tutar, anahtar yanlış
    blob = bytearray((d / "base.tar.evb").read_bytes())
    blob[100] ^= 0x01
    (d / "base.tar.evb").write_bytes(bytes(blob))
    assert bk.verify_manifest(d) == ["base.tar.evb özeti manifestoyla uyuşmuyor (dosya bozulmuş veya değiştirilmiş)"]
    (d / "base.tar.evb").write_bytes(bytes(blob[:-1]))
    assert bk.verify_manifest(d) == ["base.tar.evb boyutu manifestoyla uyuşmuyor"]
    (d / "backup_manifest.evb").unlink()
    assert "backup_manifest.evb yok" in bk.verify_manifest(d)


def test_manifest_rejects_path_names_and_missing_or_foreign_manifest(tmp_path, keys):
    d = make_backup(tmp_path, ring(keys[0]))
    doc = json.loads((d / bk.MANIFEST).read_text())
    doc["files"][0]["name"] = "../../etc/passwd"
    (d / bk.MANIFEST).write_text(json.dumps(doc))
    assert bk.verify_manifest(d) == ["Manifestoda geçersiz dosya adı"]
    (d / bk.MANIFEST).write_text(json.dumps({"format": 99, "files": []}))
    with pytest.raises(bk.BackupError, match="tanınmadı"):
        bk.read_manifest(d)
    (d / bk.MANIFEST).write_text("{bozuk")
    with pytest.raises(bk.BackupError, match="okunamadı"):
        bk.read_manifest(d)
    (d / bk.MANIFEST).unlink()
    with pytest.raises(bk.BackupError, match="manifestosu yok"):
        bk.read_manifest(d)


# ------------------------------------------------------------------------------------------------- kurtarma ayarı
def test_recovery_settings_quote_values_and_target_time():
    text = bk.recovery_settings("python3 /opt/evren/tools/backup.py wal-fetch %f %p --repo '/yedek'")
    assert "restore_command = 'python3 /opt/evren/tools/backup.py wal-fetch %f %p --repo ''/yedek'''" in text
    assert "recovery_target_action = 'promote'" in text and "archive_mode = 'off'" in text
    assert "recovery_target_time" not in text
    timed = bk.recovery_settings("x", target_time=NOW)
    assert "recovery_target_time = '2026-11-30T12:00:00+00:00'" in timed and "recovery_target_inclusive" in timed


# ------------------------------------------------------------------------------------------------- durum
def findings(**kw):
    base = {"now": NOW, "last_base_ok": NOW - timedelta(hours=3), "last_base_failed": None, "archive_on": True,
            "last_wal": NOW - timedelta(minutes=2), "wal_failed_after": False, "last_drill": NOW - timedelta(days=3),
            "last_drill_ok": True, "last_drill_seconds": 600.0}
    return bk.status_findings(**{**base, **kw})


def test_status_off_when_nothing_is_configured():
    state, msgs = findings(last_base_ok=None, archive_on=False, last_wal=None, last_drill=None, last_drill_ok=None)
    assert state == "off" and "kurulmadı" in msgs[0]


def test_status_ok_when_targets_are_met():
    assert findings() == ("ok", [])


@pytest.mark.parametrize(("kw", "state", "needle"), [
    ({"last_base_ok": NOW - timedelta(hours=30)}, "bad", "30 saat önce"),
    ({"last_base_ok": None, "last_base_failed": NOW}, "bad", "Başarılı temel yedek yok"),
    ({"last_base_failed": NOW - timedelta(hours=1)}, "bad", "denemesi başarısız"),
    ({"last_base_failed": NOW - timedelta(hours=5)}, "ok", None),           # sonra başarılı yedek alındı
    ({"archive_on": False}, "warn", "WAL arşivi kapalı"),
    ({"last_wal": NOW - timedelta(minutes=40)}, "warn", "40 dk önce"),
    ({"last_wal": None}, "warn", "hiç arşivlenmedi"),
    ({"wal_failed_after": True}, "bad", "son denemede başarısız"),
    ({"last_drill": None, "last_drill_ok": None}, "warn", "hiç yapılmadı"),
    ({"last_drill_ok": False}, "bad", "tatbikatı başarısız"),
    ({"last_drill": NOW - timedelta(days=40)}, "warn", "40 gün önce"),
    ({"last_drill_seconds": 5 * 3600.0}, "warn", "RTO hedefi 4 saat"),
])
def test_status_findings(kw, state, needle):
    got, msgs = findings(**kw)
    assert got == state, msgs
    if needle:
        assert any(needle in m for m in msgs), msgs


# ------------------------------------------------------------------------------------------------- uyarı sinyalleri
def rule(signal: str, threshold: float = 0) -> AlertRule:
    return AlertRule(id=f"k_{signal}", signal=signal, title="{value}", severity="critical", for_minutes=0,
                     audience=("evren_operator",), threshold=threshold)


RULES = [rule("backup_stale", 26), rule("wal_archive_lag", 15), rule("restore_drill_overdue", 35),
         rule("restore_drill_failed")]


def fired(**kw) -> dict[str, str]:
    return {c.rule.signal: c.detail for c in evaluate(OpsSnapshot(now=NOW, **kw), RULES)}


def test_backup_signals_stay_silent_until_backups_are_configured():
    assert fired() == {}


def test_backup_signals_fire_on_stale_backup_lagging_archive_and_drills():
    healthy = {"backup_configured": True, "backup_last_ok": NOW - timedelta(hours=2), "archive_on": True,
               "wal_last": NOW - timedelta(minutes=1), "drill_last_ok_at": NOW - timedelta(days=2)}
    assert fired(**healthy) == {}
    assert "30 saat" in fired(**{**healthy, "backup_last_ok": NOW - timedelta(hours=30)})["backup_stale"]
    assert "hiç alınmadı" in fired(**{**healthy, "backup_last_ok": None})["backup_stale"]
    assert "20 dakika" in fired(**{**healthy, "wal_last": NOW - timedelta(minutes=20)})["wal_archive_lag"]
    assert "başarısız" in fired(**{**healthy, "wal_failed": True})["wal_archive_lag"]
    assert "hiç dosya" in fired(**{**healthy, "wal_last": None})["wal_archive_lag"]
    assert "wal_archive_lag" not in fired(**{**healthy, "archive_on": False, "wal_last": None})
    assert "40 gün" in fired(**{**healthy, "drill_last_ok_at": NOW - timedelta(days=40)})["restore_drill_overdue"]
    assert "hiç yapılmadı" in fired(**{**healthy, "drill_last_ok_at": None})["restore_drill_overdue"]
    assert set(fired(**{**healthy, "drill_last_failed": True})) == {"restore_drill_failed"}


def test_repository_alert_rules_cover_backup_targets():
    rules = {r.signal: r for r in load_rules(load_metadata(REPO / "metadata").alerts)}
    assert rules["backup_stale"].threshold == bk.POLICY.base_every.total_seconds() / 3600
    assert rules["wal_archive_lag"].threshold == bk.POLICY.rpo.total_seconds() / 60
    assert rules["restore_drill_overdue"].threshold == bk.POLICY.drill_every.days
    assert rules["restore_drill_failed"].severity == "critical"
