"""Yerel kullanıcı girişi (C1.2, F2-17, ADR-0083): Entra öncesi kurulumlar (test sunucusu, ilk kurulum).

* Hesap ``iam.local_account``'tadır; kişi kaydına (``ref.sys_user``) kullanıcı adıyla bağlanır, roller her zamanki gibi
  ``iam.principal_role``'dedir. Parola yalnız scrypt özetiyle tutulur (``evren_core.passwords``).
* **Giriş:** IP başına istek sınırı (kova); art arda ``MAX_FAILED`` hatalı denemede hesap ``LOCK_MINUTES`` dakika
  kilitlenir. Bilinmeyen kullanıcı, yanlış parola, kilitli ya da kapalı hesap aynı genel iletiyi alır ve aynı
  maliyette doğrulanır (hesabın varlığı sızmaz). İlk girişte ve sıfırlamadan sonra parola değişimi zorunludur.
* **Yönetim:** yetki yöneticisi kişi için giriş hesabı açar, parolayı sıfırlar, girişi kapatır; geçici parola yalnız
  o yanıtta bir kez görünür. Kurulum komutu (``tools/local_account.py``) aynı işlevleri kullanır.

Bu modül SQL'i parametreyle çalıştırır; bağlantının hangi rolle açıldığı çağırana aittir (API: evren_app_api,
kurulum komutu: yönetici bağlantısı). API ve ``tools/local_account.py`` aynı işlevleri kullanır.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evren_core.passwords import hash_password, temporary_password

__all__ = ["GENERIC_FAILURE", "LOCK_MINUTES", "MAX_FAILED", "Account", "change_password", "issue_temporary", "load_account",
           "local_username", "set_active"]

MAX_FAILED = 5
LOCK_MINUTES = 15
GENERIC_FAILURE = "Kullanıcı adı veya parola hatalı ya da hesap geçici olarak kilitli."


@dataclass(frozen=True)
class Account:
    username: str
    display_name: str
    password_hash: str
    must_change: bool
    active: bool
    failed_count: int
    locked_until: datetime | None
    last_login_at: datetime | None
    session_version: int


_COLS = ("username", "display_name", "password_hash", "must_change", "active", "failed_count", "locked_until",
         "last_login_at", "session_version")


def local_username(user_name: str) -> str:
    """Kişi kaydının kullanıcı adından giriş adı (küçük harf; ``ref.sys_user`` eşlemesi büyük/küçük harf duyarsız)."""
    return user_name.strip().lower()


def load_account(cur: Any, username: str, *, lock: bool = False) -> Account | None:
    # Sütun listesi sabittir (_COLS); kullanıcı girdisi yalnız parametreyle gider
    cur.execute(f"SELECT {', '.join(_COLS)} FROM iam.local_account WHERE username = %s"  # noqa: S608  # nosec B608
                + (" FOR UPDATE" if lock else ""), (username,))
    row = cur.fetchone()
    return Account(*row) if row else None


def issue_temporary(cur: Any, username: str, display_name: str, by: str) -> str:
    """Hesabı açar ya da parolasını sıfırlar: geçici parola, ilk girişte değişim zorunlu, kilit ve sayaç temizlenir,
    hesap etkinleşir. Geçici parolayı döndürür (yalnız bir kez gösterilir; saklanmaz)."""
    temp = temporary_password()
    digest = hash_password(temp)
    cur.execute(
        """INSERT INTO iam.local_account (username, display_name, password_hash, must_change, created_by, updated_by)
           VALUES (%s, %s, %s, true, %s, %s)
           ON CONFLICT (username) DO UPDATE
              SET password_hash = EXCLUDED.password_hash, must_change = true, active = true, failed_count = 0,
                  locked_until = NULL, password_changed_at = now(), display_name = EXCLUDED.display_name,
                  session_version = iam.local_account.session_version + 1,
                  updated_at = now(), updated_by = EXCLUDED.updated_by""",
        (username, display_name, digest, by, by))
    return temp


def change_password(cur: Any, username: str, password: str, by: str) -> int:
    """Kişinin kendi parola değişimi: değişim zorunluluğu kalkar, öteki oturumlar düşer. Yeni oturum sürümünü
    döndürür (bu oturumun çerezi bununla yenilenir)."""
    cur.execute("""UPDATE iam.local_account SET password_hash = %s, must_change = false, password_changed_at = now(),
                          session_version = session_version + 1, updated_at = now(), updated_by = %s
                    WHERE username = %s RETURNING session_version""", (hash_password(password), by, username))
    return int(cur.fetchone()[0])


def set_active(cur: Any, username: str, active: bool, by: str) -> bool:
    cur.execute("""UPDATE iam.local_account SET active = %s, failed_count = 0, locked_until = NULL, updated_at = now(),
                          session_version = session_version + 1, updated_by = %s WHERE username = %s""",
                (active, by, username))
    return bool(cur.rowcount)
