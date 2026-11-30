"""Yedekleme ve felaket kurtarma (A1.1, F2-09, ADR-0057): şifreli yedek biçimi, manifesto, doğrulama, kurtarma ayarı.

Yedeği kurumun DBA aracı da alabilir (pgBackRest, Patroni ekosistemi). Evren'in başvuru aracı (``tools/backup.py``)
yalnızca PostgreSQL'in kendi araçlarını kullanır: ``pg_basebackup`` (temel yedek) + ``archive_command`` (WAL arşivi)
= belirli bir ana geri dönüş (PITR). Hangi araçla alınmış olursa olsun geri yükleme tatbikatı Evren'e özgü
denetimleri yapar (göçler, CI'lar, denetim izi mühür zinciri) ve sonucu ``ops.backup_event``'e yazar.

**Şifreleme (dosya biçimi ``EVRNBK1``):** AES-256-GCM, 4 MiB'lık parçalar (``cryptography``; yeni bağımlılık yok).
Fernet bütün dosyayı bellekte şifrelediği için gigabaytlık yedeğe uymaz; bu yüzden parçalı biçim.

* Başlık: ``EVRNBK1\\n`` + anahtar kimliği (12 onaltılık) + 8 baytlık rastgele nonce öneki.
* Parça: 4 baytlık uzunluk (en üst bit: son parça) + şifreli metin ve etiket. Nonce = önek + parça sırası.
  Ek doğrulanan veri: başlık + sıra + son bayrağı. Parçaların yeri değiştirilemez, sonu kesilemez, eklenemez.
* Anahtar dosyası: satır başına bir anahtar (32 bayt, base64url). İlk satır şifreler, hepsi çözer (anahtar döndürme).
  Anahtar yalnızca dosyadan okunur; iletiler anahtar veya içerik taşımaz.

**Manifesto:** her yedeğin ``manifest.json``'ı en son yazılır (manifestosuz dizin eksik yedektir). Dosya adları,
boyutları, şifreli dosyanın SHA-256 özeti, anahtar kimliği, PostgreSQL sürümü, başlangıç WAL'ı ve yedek anındaki
Evren durumu (CI sayısı, uygulanan göçler, son mühür) tutulur. Veri yoktur.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

__all__ = ["CHUNK", "MAGIC", "POLICY", "BackupError", "BackupPolicy", "Keyring", "build_manifest", "decrypt_file",
           "decrypt_stream", "encrypt_file", "encrypt_stream", "generate_key", "load_keyring", "read_manifest",
           "recovery_settings", "safe_member", "sha256_file", "status_findings", "valid_wal_name", "verify_manifest"]

MAGIC = b"EVRNBK1\n"
CHUNK = 4 * 1024 * 1024
_FINAL = 0x80000000
_HEADER = len(MAGIC) + 12 + 8
_WAL = re.compile(r"^(?:[0-9A-F]{24}(?:\.partial|\.[0-9A-F]{8}\.backup)?|[0-9A-F]{8}\.history)$")
_ID = re.compile(r"^\d{8}T\d{6}Z(?:-[0-9a-f]{6})?$")
MANIFEST = "manifest.json"
FORMAT = 1


class BackupError(RuntimeError):
    """Yedek hatası; ileti anahtar veya yedek içeriği taşımaz."""


# ---------------------------------------------------------------------------------------------- anahtarlar
def generate_key() -> str:
    """Yeni anahtar (32 bayt, base64url; anahtar dosyasına bir satır)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


@dataclass(frozen=True)
class Keyring:
    keys: tuple[bytes, ...]

    @property
    def key_id(self) -> str:
        return self.id_of(self.keys[0])

    @staticmethod
    def id_of(key: bytes) -> str:
        return hashlib.sha256(key).hexdigest()[:12]

    def find(self, key_id: str) -> bytes:
        for k in self.keys:
            if self.id_of(k) == key_id:
                return k
        raise BackupError(f"Yedek bu anahtar dosyasındaki anahtarlarla şifrelenmemiş (anahtar kimliği {key_id})")


def load_keyring(path: str | Path | None) -> Keyring:
    """Anahtar dosyasından anahtar halkası. Dosya yoksa, boşsa veya anahtar geçersizse hata (anahtar yansıtılmaz)."""
    if not path:
        raise BackupError("Yedek anahtar dosyası tanımlı değil (EVREN_BACKUP_KEY_FILE)")
    try:
        lines = [ln.strip() for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        raise BackupError("Yedek anahtar dosyası okunamadı") from None
    keys: list[bytes] = []
    for ln in lines:
        try:
            key = base64.urlsafe_b64decode(ln.encode())
        except (ValueError, TypeError):
            key = b""
        if len(key) != 32:
            raise BackupError("Yedek anahtarı geçersiz (32 baytlık base64url bekleniyor)")
        keys.append(key)
    if not keys:
        raise BackupError("Yedek anahtar dosyası boş")
    return Keyring(tuple(keys))


# ---------------------------------------------------------------------------------------------- şifreleme
def _aad(header: bytes, counter: int, final: bool) -> bytes:
    return header + struct.pack(">IB", counter, 1 if final else 0)


def encrypt_stream(src: BinaryIO, dst: BinaryIO, keyring: Keyring, *, chunk: int = CHUNK) -> tuple[int, str]:
    """``src``'yi parça parça şifreleyip ``dst``'ye yazar. Dönüş: (yazılan bayt, şifreli verinin SHA-256'sı)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    aes = AESGCM(keyring.keys[0])
    prefix = secrets.token_bytes(8)
    header = MAGIC + keyring.key_id.encode() + prefix
    digest = hashlib.sha256(header)
    dst.write(header)
    written = len(header)
    counter = 0
    block = src.read(chunk)
    while True:
        nxt = src.read(chunk) if block else b""
        final = not nxt
        ct = aes.encrypt(prefix + struct.pack(">I", counter), block, _aad(header, counter, final))
        frame = struct.pack(">I", len(ct) | (_FINAL if final else 0)) + ct
        dst.write(frame)
        digest.update(frame)
        written += len(frame)
        if final:
            break
        counter += 1
        if counter >= 2**31:
            raise BackupError("Dosya çok büyük")
        block = nxt
    return written, digest.hexdigest()


def decrypt_stream(src: BinaryIO, dst: BinaryIO | None, keyring: Keyring) -> int:
    """Çözer ve ``dst``'ye yazar (``None``: yalnızca doğrula). Kurcalanmış, kesilmiş, sırası bozulmuş veya başka
    anahtarla şifrelenmiş dosyada ``BackupError``. Dönüş: çözülmüş bayt sayısı."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    header = src.read(_HEADER)
    if len(header) != _HEADER or not header.startswith(MAGIC):
        raise BackupError("Yedek dosyası tanınmadı (biçim başlığı yok)")
    key_id = header[len(MAGIC):len(MAGIC) + 12].decode("ascii", "replace")
    prefix = header[len(MAGIC) + 12:]
    aes = AESGCM(keyring.find(key_id))
    counter, total = 0, 0
    while True:
        raw = src.read(4)
        if not raw:
            raise BackupError("Yedek dosyası eksik (son parça yok; kesilmiş olabilir)")
        if len(raw) != 4:
            raise BackupError("Yedek dosyası bozuk")
        (word,) = struct.unpack(">I", raw)
        final, size = bool(word & _FINAL), word & ~_FINAL
        if size > CHUNK + 64:
            raise BackupError("Yedek dosyası bozuk (parça boyutu)")
        ct = src.read(size)
        if len(ct) != size:
            raise BackupError("Yedek dosyası eksik (parça kesilmiş)")
        try:
            pt = aes.decrypt(prefix + struct.pack(">I", counter), ct, _aad(header, counter, final))
        except InvalidTag:
            raise BackupError("Yedek dosyası doğrulanamadı (bozulmuş veya değiştirilmiş)") from None
        if dst is not None:
            dst.write(pt)
        total += len(pt)
        if final:
            if src.read(1):
                raise BackupError("Yedek dosyası bozuk (son parçadan sonra veri var)")
            return total
        counter += 1


def _atomic(path: Path) -> Path:
    return path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")


def encrypt_file(src: str | Path, dst: str | Path, keyring: Keyring) -> tuple[int, str]:
    """Dosyayı şifreler; hedef atomik yazılır (geçici dosya + yeniden adlandırma), izin 0600."""
    dst = Path(dst)
    tmp = _atomic(dst)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(src, "rb") as fin, os.fdopen(fd, "wb") as fout:
            size, digest = encrypt_stream(fin, fout, keyring)
            fout.flush()
            os.fsync(fout.fileno())
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return size, digest


def decrypt_file(src: str | Path, dst: str | Path, keyring: Keyring) -> int:
    """Dosyayı çözer; hedef yalnızca tamamı doğrulanınca yerine konur (yarım dosya kalmaz)."""
    dst = Path(dst)
    tmp = _atomic(dst)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(src, "rb") as fin, os.fdopen(fd, "wb") as fout:
            n = decrypt_stream(fin, fout, keyring)
            fout.flush()
            os.fsync(fout.fileno())
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return n


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------------------------------------- adlar ve yollar
def valid_wal_name(name: str) -> bool:
    """PostgreSQL WAL dosya adı (parça, .partial, .backup, .history); yol bileşeni içeremez."""
    return bool(_WAL.match(name))


def valid_backup_id(backup_id: str) -> bool:
    return bool(_ID.match(backup_id))


def safe_member(name: str) -> PurePosixPath:
    """Tar üyesinin hedef dizin içinde kalan göreli yolu (yol geçişi ve mutlak yol reddedilir)."""
    p = PurePosixPath(name)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts if part != ".") or name.startswith("/"):
        raise BackupError("Yedek arşivinde güvensiz yol")
    return p


# ---------------------------------------------------------------------------------------------- manifesto
def build_manifest(backup_id: str, *, files: Sequence[Mapping[str, Any]], key_id: str, created_at: datetime,
                   pg_version: str | None, start_wal: str | None, stats: Mapping[str, Any],
                   tool: str = "evren") -> dict[str, Any]:
    return {"format": FORMAT, "id": backup_id, "created_at": created_at.isoformat(), "tool": tool,
            "key_id": key_id, "pg_version": pg_version, "start_wal": start_wal,
            "files": [dict(f) for f in files], "stats": dict(stats)}


def read_manifest(directory: str | Path) -> dict[str, Any]:
    path = Path(directory) / MANIFEST
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BackupError("Yedeğin manifestosu yok (eksik veya yarım kalmış yedek)") from None
    except (OSError, ValueError):
        raise BackupError("Yedeğin manifestosu okunamadı") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("files"), list):
        raise BackupError("Yedeğin manifestosu tanınmadı")
    return doc


def verify_manifest(directory: str | Path, keyring: Keyring | None = None) -> list[str]:
    """Manifestodaki her dosya var mı, boyutu ve özeti tutuyor mu; anahtar halkası verilirse tamamı çözülebiliyor
    mu. Sorunlar (Türkçe) döner; boş liste: yedek sağlam."""
    directory = Path(directory)
    doc = read_manifest(directory)
    problems: list[str] = []
    for f in doc["files"]:
        name = str(f.get("name", ""))
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name):
            problems.append("Manifestoda geçersiz dosya adı")
            continue
        path = directory / name
        if not path.is_file():
            problems.append(f"{name} yok")
            continue
        if path.stat().st_size != f.get("size"):
            problems.append(f"{name} boyutu manifestoyla uyuşmuyor")
            continue
        if sha256_file(path) != f.get("sha256"):
            problems.append(f"{name} özeti manifestoyla uyuşmuyor (dosya bozulmuş veya değiştirilmiş)")
            continue
        if keyring is not None:
            try:
                with open(path, "rb") as src:
                    decrypt_stream(src, None, keyring)
            except BackupError as exc:
                problems.append(f"{name}: {exc}")
    return problems


# ---------------------------------------------------------------------------------------------- kurtarma
def recovery_settings(restore_command: str, *, target_time: datetime | None = None) -> str:
    """Geri yüklenen kümenin ``postgresql.auto.conf`` ekleri: WAL'ı arşivden al, hedef ana kadar ilerle, yükselt.
    ``restore_command`` yalnızca sabit yol ve bağımsız değişken içerir (sır yok)."""
    def q(v: str) -> str:
        return "'" + v.replace("'", "''") + "'"

    lines = ["# Evren geri yükleme (ADR-0057)", f"restore_command = {q(restore_command)}",
             "recovery_target_action = 'promote'", "archive_mode = 'off'"]
    if target_time is not None:
        lines += [f"recovery_target_time = {q(target_time.isoformat())}", "recovery_target_inclusive = 'true'"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------- durum
@dataclass(frozen=True)
class BackupPolicy:
    """Hedefler (docs/12): RPO 15 dk (WAL arşivi), günlük temel yedek, ayda bir geri yükleme tatbikatı, RTO 4 saat."""

    rpo: timedelta = timedelta(minutes=15)
    base_every: timedelta = timedelta(hours=26)       # günlük yedek + pay
    drill_every: timedelta = timedelta(days=35)       # aylık tatbikat + pay
    rto: timedelta = timedelta(hours=4)
    labels: Mapping[str, str] = field(default_factory=lambda: {"rpo": "15 dakika", "rto": "4 saat"})


POLICY = BackupPolicy()


def status_findings(*, now: datetime, last_base_ok: datetime | None, last_base_failed: datetime | None,
                    archive_on: bool, last_wal: datetime | None, wal_failed_after: bool,
                    last_drill: datetime | None, last_drill_ok: bool | None, last_drill_seconds: float | None,
                    policy: BackupPolicy = POLICY) -> tuple[str, list[str]]:
    """Yedekleme durumu: (``off`` | ``ok`` | ``warn`` | ``bad``, Türkçe bulgular). Hiç yedek kaydı ve WAL arşivi
    yoksa ``off`` (kurulmadı); kurulduysa hedeflere göre değerlendirilir."""
    if last_base_ok is None and last_base_failed is None and not archive_on:
        return "off", ["Yedekleme kurulmadı: temel yedek kaydı yok, WAL arşivi kapalı."]
    bad: list[str] = []
    warn: list[str] = []
    if last_base_ok is None:
        bad.append("Başarılı temel yedek yok.")
    elif now - last_base_ok > policy.base_every:
        bad.append(f"Son başarılı temel yedek {int((now - last_base_ok).total_seconds() // 3600)} saat önce.")
    if last_base_failed is not None and (last_base_ok is None or last_base_failed > last_base_ok):
        bad.append("Son temel yedek denemesi başarısız.")
    if not archive_on:
        warn.append("WAL arşivi kapalı: yalnızca temel yedeğin anına dönülebilir (RPO hedefi karşılanmıyor).")
    elif last_wal is None or now - last_wal > policy.rpo:
        age = "hiç arşivlenmedi" if last_wal is None else f"son arşiv {int((now - last_wal).total_seconds() // 60)} dk önce"
        warn.append(f"WAL arşivi gecikiyor ({age}; RPO hedefi {policy.labels['rpo']}).")
    if wal_failed_after:
        bad.append("WAL arşivlemesi son denemede başarısız.")
    if last_drill is None:
        warn.append("Geri yükleme tatbikatı hiç yapılmadı.")
    elif last_drill_ok is False:
        bad.append("Son geri yükleme tatbikatı başarısız.")
    elif now - last_drill > policy.drill_every:
        warn.append(f"Son başarılı tatbikat {(now - last_drill).days} gün önce (hedef ayda bir).")
    if last_drill_ok and last_drill_seconds is not None and last_drill_seconds > policy.rto.total_seconds():
        warn.append(f"Tatbikatta geri yükleme {int(last_drill_seconds // 60)} dk sürdü (RTO hedefi {policy.labels['rto']}).")
    if bad:
        return "bad", bad + warn
    if warn:
        return "warn", warn
    return "ok", []
