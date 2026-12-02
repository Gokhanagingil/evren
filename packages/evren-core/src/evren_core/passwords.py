"""Yerel hesap parolaları (C1.2, F2-17, ADR-0083): scrypt özeti, parola kuralı, geçici parola. Saf modüldür.

Yerel giriş, kurumsal kimlik (Entra) bağlanmadan önceki kurulumlar içindir (test sunucusu, ilk kurulum). Parola düz
metin olarak hiçbir yerde tutulmaz; yalnızca tuzlu scrypt özeti saklanır (standart kütüphane, yeni bağımlılık yok).

* **Özet biçimi:** ``scrypt$<N>$<r>$<p>$<tuz>$<özet>`` (tuz ve özet URL güvenli base64). Parametreler kayıtla
  saklanır; ileride artırılırsa ``needs_rehash`` eski özeti girişte yeniler.
* **Doğrulama:** sabit süreli karşılaştırma; bozuk ya da aşırı parametreli kayıt reddedilir (bellek tüketme
  saldırısına karşı üst sınır). Kullanıcı bulunamadığında da aynı maliyetle ``DUMMY_HASH`` doğrulanır; yanıt süresi
  hesabın varlığını sızdırmaz.
* **Kural (OWASP ASVS 2.1):** en az 12, en çok 128 karakter; kullanıcı adını içermez; tek karakterin tekrarı
  ya da yaygın parolalar reddedilir. Bileşim kuralı (büyük harf, rakam zorunluluğu) bilerek yoktur.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

__all__ = ["DUMMY_HASH", "MAX_LENGTH", "MIN_LENGTH", "hash_password", "needs_rehash", "password_problems",
           "temporary_password", "verify_password"]

N, R, P = 2**15, 8, 1
DKLEN = 32
MAXMEM = 64 * 1024 * 1024
MIN_LENGTH = 12
MAX_LENGTH = 128
_MAX_N = 2**20
_COMMON = frozenset({
    "123456789012", "1234567890123", "qwertyuiopas", "parola123456", "sifre1234567", "password1234", "passw0rd1234",
    "evren1234567", "evrencmdb123", "admin1234567", "yonetici1234", "000000000000", "111111111111", "abcdefghijkl",
    "123412341234", "qwerty123456", "asdfghjklzxc", "welcome12345", "letmein12345",
})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=MAXMEM, dklen=DKLEN)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(_derive(password, salt, N, R, P))}"


def _parse(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    parts = stored.split("$") if isinstance(stored, str) else []
    if len(parts) != 6 or parts[0] != "scrypt":
        return None
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt, digest = _unb64(parts[4]), _unb64(parts[5])
    except ValueError:
        return None
    if not (2 <= n <= _MAX_N and n & (n - 1) == 0 and 1 <= r <= 16 and 1 <= p <= 4 and len(salt) >= 16
            and len(digest) == DKLEN):
        return None
    return n, r, p, salt, digest


def verify_password(password: str, stored: str) -> bool:
    parsed = _parse(stored)
    if parsed is None or not isinstance(password, str) or len(password) > MAX_LENGTH:
        return False
    n, r, p, salt, digest = parsed
    return hmac.compare_digest(_derive(password, salt, n, r, p), digest)


def needs_rehash(stored: str) -> bool:
    parsed = _parse(stored)
    return parsed is None or parsed[:3] != (N, R, P)


#: Bilinmeyen kullanıcıda da aynı maliyette doğrulama yapılır (zamanlama yan kanalına karşı)
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))


def password_problems(password: str, username: str = "", display_name: str = "") -> list[str]:
    """Kuralı karşılamayan noktalar (Türkçe); boş liste parolanın kabul edildiğini söyler."""
    if not isinstance(password, str):
        return ["parola metin olmalı"]
    out: list[str] = []
    if len(password) < MIN_LENGTH:
        out.append(f"parola en az {MIN_LENGTH} karakter olmalı")
    if len(password) > MAX_LENGTH:
        out.append(f"parola en çok {MAX_LENGTH} karakter olabilir")
    folded = password.casefold()
    for word in (username, *display_name.split()):
        word = (word or "").casefold()
        if len(word) >= 3 and word in folded:
            out.append("parola kullanıcı adını ya da adınızı içeremez")
            break
    if len(set(password)) < 4:
        out.append("parola en az 4 farklı karakter içermeli")
    if folded in _COMMON:
        out.append("bu parola çok yaygın; başka bir parola seçin")
    return out


def temporary_password() -> str:
    """İlk giriş ve sıfırlama için geçici parola (kurala uyar; ilk girişte değiştirilir)."""
    while True:
        candidate = secrets.token_urlsafe(15)
        if not password_problems(candidate):
            return candidate
