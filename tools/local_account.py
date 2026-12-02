#!/usr/bin/env python3
"""Yerel giriş hesapları (C1.2, F2-17, ADR-0083): Entra bağlanmadan önceki kurulumlar (test sunucusu, ilk kurulum).

    python tools/local_account.py bootstrap --username yonetici --name "Kurulum Yöneticisi" --password-stdin
    python tools/local_account.py reset --username ayse.demir --by yonetici
    python tools/local_account.py disable --username ayse.demir --by yonetici --reason "işten ayrıldı (BT-1234)"
    python tools/local_account.py enable --username ayse.demir --by yonetici --reason "geri döndü (BT-1240)"
    python tools/local_account.py list

* **bootstrap:** ilk yönetici. Kişi kaydını (``ref.sys_user``, kaynak ``evren``) açar, giriş hesabını oluşturur ve
  kurulum rollerini verir: yükseltilmiş olmayan geniş rol kümesi + süreli Yetki yöneticisi (90 gün). Yetki yöneticisi
  sonra öteki kişileri panelden (Yönetim → Kullanıcılar ve roller) ekler. Hesap zaten varsa rollerine dokunmaz,
  yalnız parolayı yeniler (``--password-stdin`` ile).
* **Parola:** ``--password-stdin`` verilirse standart girdiden okunur (dağıtım iş akışı sır kasasından iletir);
  verilmezse geçici parola üretilip YALNIZCA bir kez ekrana yazılır. Her iki durumda ilk girişte değiştirmek zorunludur.
  Parola komut satırına, ortama ya da günlüğe yazılmaz.
* Her işlem ``audit.security_event``'e yazılır. Bağlantı yönetici rolüyledir (``EVREN_DATABASE_URL_FILE`` / libpq).
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from _bootstrap import database_url
from evren_core.passwords import hash_password, password_problems

#: İlk yöneticinin rolleri: yükseltilmiş olmayan geniş küme (görevler ayrılığıyla çatışmaz; denetçi bilerek yok)
BOOTSTRAP_ROLES = ("evren_reader", "evren_cmdb_editor", "evren_config_manager", "evren_data_steward",
                   "evren_match_reviewer", "evren_schema_designer", "evren_security_reader", "evren_operator",
                   "evren_policy_manager", "evren_license_manager")
#: Süreli yükseltilmiş rol: öteki kişileri ve rollerini panelden yönetmek için
BOOTSTRAP_ELEVATED = "evren_iam_admin"
ELEVATED_DAYS = 90
BY = "kurulum"


def _username(value: str) -> str:
    from evren_core.local_accounts import local_username

    name = local_username(value)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._@'-]{1,119}", name):
        raise SystemExit("Kullanıcı adı küçük harf, rakam ve . _ @ ' - karakterlerinden oluşmalı (2–120 karakter).")
    return name


def _audit(cur: psycopg.Cursor, by: str, action: str, username: str, detail: dict) -> None:
    cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                "VALUES (%s, %s, %s, 'allow', %s)", (by, action, f"local_account:{username}", Jsonb(detail)))


def _read_password(username: str, name: str) -> str:
    raw = sys.stdin.readline()
    password = raw.rstrip("\r\n")
    problems = password_problems(password, username, name)
    if problems:
        raise SystemExit("Parola kabul edilmedi: " + "; ".join(problems) + ".")
    return password


def bootstrap(conn: psycopg.Connection, username: str, name: str, password: str | None) -> tuple[str | None, bool]:
    """(gösterilecek geçici parola ya da None, yeni hesap mı)."""
    from evren_core.local_accounts import issue_temporary, load_account

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT sys_id, coalesce(name, user_name), active FROM ref.sys_user WHERE lower(user_name) = %s",
                    (username,))
        row = cur.fetchone()
        if row is None:
            cur.execute("""INSERT INTO ref.sys_user (sys_id, user_name, name, active, source)
                           VALUES (meta.new_sys_id(), %s, %s, true, 'evren') RETURNING sys_id""", (username, name))
            sys_id = cur.fetchone()[0]  # type: ignore[index]
            _audit(cur, BY, "user_create", username, {"subject": name, "user_name": username, "sys_id": sys_id})
        elif not row[2]:
            raise SystemExit(f"{username} pasif bir kişi; önce kişiyi etkinleştirin.")
        existed = load_account(cur, username) is not None
        shown: str | None = None
        if password is None:
            shown = issue_temporary(cur, username, name, BY)
        else:
            issue_temporary(cur, username, name, BY)
            cur.execute("UPDATE iam.local_account SET password_hash = %s, must_change = true WHERE username = %s",
                        (hash_password(password), username))
        _audit(cur, BY, "local_account_reset" if existed else "local_account_create", username,
               {"subject": name, "username": username, "bootstrap": True})
        if not existed:
            expires = datetime.now(UTC) + timedelta(days=ELEVATED_DAYS)
            for role in (*BOOTSTRAP_ROLES, BOOTSTRAP_ELEVATED):
                cur.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                               justification)
                               VALUES ('user', %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                            (username, role, BY, expires if role == BOOTSTRAP_ELEVATED else None,
                             "İlk kurulum yöneticisi (tools/local_account.py bootstrap, ADR-0083)"))
    return shown, not existed


def reset(conn: psycopg.Connection, username: str, by: str) -> str:
    from evren_core.local_accounts import issue_temporary, load_account

    with conn.transaction(), conn.cursor() as cur:
        acc = load_account(cur, username)
        if acc is None:
            raise SystemExit(f"{username} için giriş hesabı yok; önce bootstrap ya da panelden hesap açın.")
        temp = issue_temporary(cur, username, acc.display_name, by)
        _audit(cur, by, "local_account_reset", username, {"username": username})
    return temp


def set_active(conn: psycopg.Connection, username: str, active: bool, by: str, reason: str) -> None:
    from evren_core.local_accounts import set_active as _set

    if len(reason.strip()) < 10:
        raise SystemExit("Gerekçe en az 10 karakter olmalı.")
    with conn.transaction(), conn.cursor() as cur:
        if not _set(cur, username, active, by):
            raise SystemExit(f"{username} için giriş hesabı yok.")
        _audit(cur, by, "local_account_enable" if active else "local_account_disable", username,
               {"username": username, "reason": reason.strip()})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_boot = sub.add_parser("bootstrap", help="ilk yönetici hesabı (kişi kaydı, giriş hesabı, kurulum rolleri)")
    p_boot.add_argument("--username", required=True)
    p_boot.add_argument("--name", required=True, help="görünen ad")
    p_boot.add_argument("--password-stdin", action="store_true", help="ilk parolayı standart girdiden oku")
    p_reset = sub.add_parser("reset", help="parolayı sıfırla (geçici parola bir kez gösterilir)")
    p_reset.add_argument("--username", required=True)
    p_reset.add_argument("--by", required=True, help="işlemi yapan (denetim izi)")
    for cmd, text in (("disable", "girişi kapat"), ("enable", "girişi yeniden aç")):
        p = sub.add_parser(cmd, help=text)
        p.add_argument("--username", required=True)
        p.add_argument("--by", required=True)
        p.add_argument("--reason", required=True, help="gerekçe (en az 10 karakter)")
    sub.add_parser("list", help="hesapları listele (parola özeti gösterilmez)")
    args = ap.parse_args(argv)
    try:
        with psycopg.connect(database_url(), autocommit=True) as conn:
            if args.cmd == "bootstrap":
                username = _username(args.username)
                name = args.name.strip()
                if not 1 <= len(name) <= 120:
                    raise SystemExit("Görünen ad 1–120 karakter olmalı.")
                password = _read_password(username, name) if args.password_stdin else None
                shown, created = bootstrap(conn, username, name, password)
                print(f"{'Hesap açıldı' if created else 'Parola yenilendi'}: {username}. İlk girişte parola değişimi "
                      "zorunludur.")
                if created:
                    print(f"Roller: {', '.join(BOOTSTRAP_ROLES)}; {BOOTSTRAP_ELEVATED} {ELEVATED_DAYS} gün süreli.")
                if shown:
                    print("Geçici parola (yalnızca şimdi gösterilir):")
                    print(shown)
                return 0
            if args.cmd == "reset":
                temp = reset(conn, _username(args.username), args.by)
                print(f"Parola sıfırlandı: {args.username}. Geçici parola (yalnızca şimdi gösterilir):")
                print(temp)
                return 0
            if args.cmd in ("disable", "enable"):
                set_active(conn, _username(args.username), args.cmd == "enable", args.by, args.reason)
                print(f"Giriş {'açıldı' if args.cmd == 'enable' else 'kapatıldı'}: {args.username}")
                return 0
            rows = conn.execute("""SELECT username, display_name, CASE WHEN NOT active THEN 'kapalı'
                                          WHEN locked_until > now() THEN 'kilitli'
                                          WHEN must_change THEN 'parola değişimi bekliyor' ELSE 'etkin' END,
                                          coalesce(to_char(last_login_at, 'YYYY-MM-DD HH24:MI'), '-')
                                     FROM iam.local_account ORDER BY username""").fetchall()
            for r in rows:
                print("  ".join(str(v) for v in r))
            if not rows:
                print("Yerel hesap yok.")
            return 0
    except psycopg.Error as exc:
        print(f"Veritabanı hatası: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
