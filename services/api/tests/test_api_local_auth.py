"""Yerel kullanıcı girişi (C1.2, F2-17, ADR-0083): giriş, ilk girişte parola değişimi, kilit, istek sınırı, oturumun
düşmesi (parola değişimi, sıfırlama, kapatma), yetki yöneticisinin hesap açması ve kendi hesabına dokunamaması."""
from __future__ import annotations

import uuid

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from evren_api import create_app
from evren_api.config import ConfigError, Settings
from evren_core import local_accounts
from evren_core.ratelimit import TokenBucket

from .conftest import CSRF

GOOD = "kırmızı fener sabah yolu 42"
ANY = "0.0.0.0"  # noqa: S104 - yalnız yapılandırma denetimi
NEWER = "kuzey ışığı sabaha karşı 7"


def local_app(**extra: str) -> TestClient:
    env = {"EVREN_AUTH_MODE": "local", "EVREN_SESSION_KEY": Fernet.generate_key().decode(), "EVREN_DB_POOL_SIZE": "2",
           **extra}
    client = TestClient(create_app(Settings.from_env(env)))
    client.app.state.limits["login"] = TokenBucket(6000, 1000)   # testler sınırı ayrıca dener
    return client


def person(roles: tuple[str, ...] = ("evren_reader",), name: str = "Deniz Yerel") -> tuple[str, str, str]:
    """Kişi kaydı + geçici parolalı yerel hesap + roller (sahip bağlantısıyla). Dönüş: (sys_id, kullanıcı, parola)."""
    user = f"yerel.{uuid.uuid4().hex[:8]}"
    with psycopg.connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (meta.new_sys_id(), %s, %s, "
                    "'evren') RETURNING sys_id", (user, name))
        sys_id = cur.fetchone()[0]
        temp = local_accounts.issue_temporary(cur, user, name, "test")
        for role in roles:
            cur.execute("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification, "
                        "expires_at) VALUES ('user', %s, %s, 'test', 'yerel giriş testi', "
                        "CASE WHEN %s THEN now() + interval '30 days' END)", (user, role, role == "evren_iam_admin"))
    return sys_id, user, temp


def login(c: TestClient, user: str, password: str, new: str | None = None):
    body = {"username": user, "password": password, **({"new_password": new} if new else {})}
    return c.post("/auth/local/login", json=body, headers=CSRF)


def events(user: str) -> list[tuple[str, str, str]]:
    with psycopg.connect(autocommit=True) as conn:
        return [(a, d, (r or "")) for a, d, r in conn.execute(
            "SELECT action, decision, detail->>'reason' FROM audit.security_event WHERE principal = %s ORDER BY id",
            (f"local:{user}",)).fetchall()]


def test_config_requires_session_key_and_https_outside_loopback():
    with pytest.raises(ConfigError, match="oturum anahtarı"):
        Settings.from_env({"EVREN_AUTH_MODE": "local"})
    with pytest.raises(ConfigError, match="HTTPS"):
        Settings.from_env({"EVREN_AUTH_MODE": "local", "EVREN_HOST": ANY, "EVREN_SESSION_KEY": Fernet.generate_key().decode()})
    with pytest.raises(ConfigError, match="Entra"):
        Settings.from_env({"EVREN_AUTH_MODE": "local", "EVREN_SESSION_KEY": Fernet.generate_key().decode(),
                           "EVREN_ENTRA_TENANT_ID": "x"})
    s = Settings.from_env({"EVREN_AUTH_MODE": "local", "EVREN_HOST": ANY, "EVREN_COOKIE_SECURE": "1",
                           "EVREN_SESSION_KEY": Fernet.generate_key().decode()})
    assert s.auth_mode == "local" and s.session_cookie == "__Host-evren_session"


def test_first_login_requires_new_password_then_session_works():
    _sid, user, temp = person()
    with local_app() as c:
        assert c.get("/auth/login", follow_redirects=False).headers["location"] == "/giris.html"
        assert c.get("/api/v1/me").status_code == 401
        r = login(c, user, temp)
        assert r.status_code == 409 and r.json()["error"]["code"] == "parola_degisimi_gerekli"
        assert c.get("/api/v1/me").status_code == 401                       # çerez verilmedi
        r = login(c, user, temp, f"{user} ve deniz")                         # kullanıcı adını içeriyor
        assert r.status_code == 422 and "kullanıcı adını" in r.json()["error"]["message"]
        assert login(c, user, temp, temp).status_code == 422                 # eskisiyle aynı
        r = login(c, user.upper(), temp, GOOD)                               # kullanıcı adı büyük/küçük harf duyarsız
        assert r.status_code == 200 and r.json()["name"] == "Deniz Yerel"
        me = c.get("/api/v1/me").json()
        assert me["mode"] == "local" and me["id"] == user and [x["name"] for x in me["roles"]] == ["evren_reader"]
        assert c.get("/api/v1/ci?limit=1").status_code == 200
        assert c.post("/auth/logout", headers=CSRF).status_code == 200
        assert c.get("/api/v1/me").status_code == 401
        assert login(c, user, temp).status_code == 401                       # geçici parola artık geçmez
        assert login(c, user, GOOD).status_code == 200
    acts = events(user)
    assert ("login", "deny", "password_change_required") in acts and ("login", "allow", "") in acts


def test_unknown_wrong_locked_and_inactive_get_one_generic_message():
    _sid, user, temp = person()
    with local_app() as c:
        login(c, user, temp, GOOD)
        msgs = set()
        for _ in range(local_accounts.MAX_FAILED):
            r = login(c, user, "yanlis parola uzun")
            assert r.status_code == 401
            msgs.add(r.json()["error"]["message"])
        r = login(c, user, GOOD)                                             # doğru parola, ama kilitli
        assert r.status_code == 401
        msgs.add(r.json()["error"]["message"])
        msgs.add(login(c, "hic.olmayan.kisi", GOOD).json()["error"]["message"])
        assert msgs == {local_accounts.GENERIC_FAILURE}
    reasons = [r for a, d, r in events(user) if a == "login" and d == "deny"]
    assert reasons.count("bad_password") == local_accounts.MAX_FAILED - 1 and "locked_now" in reasons and "locked" in reasons
    with psycopg.connect(autocommit=True) as conn:
        assert conn.execute("SELECT locked_until > now() + interval '14 minutes', failed_count FROM iam.local_account "
                            "WHERE username = %s", (user,)).fetchone() == (True, 0)


def test_password_change_ends_other_sessions_and_keeps_this_one():
    _sid, user, temp = person()
    with local_app() as a, local_app() as b:
        b.app.state.sessions = a.app.state.sessions                          # aynı oturum anahtarı (iki örnek)
        assert login(a, user, temp, GOOD).status_code == 200
        assert login(b, user, GOOD).status_code == 200
        r = a.post("/auth/local/password", json={"current_password": "yanlis", "new_password": NEWER}, headers=CSRF)
        assert r.status_code == 403
        r = a.post("/auth/local/password", json={"current_password": GOOD, "new_password": "kisa"}, headers=CSRF)
        assert r.status_code == 422
        r = a.post("/auth/local/password", json={"current_password": GOOD, "new_password": NEWER}, headers=CSRF)
        assert r.status_code == 200 and "oturumlarınız kapandı" in r.json()["message"]
        assert a.get("/api/v1/me").status_code == 200                        # bu oturum yeni çerezle sürer
        assert b.get("/api/v1/me").status_code == 401                        # öteki oturum düştü
        assert a.post("/auth/local/password", json={"current_password": NEWER, "new_password": GOOD}).status_code == 403
    assert ("password_change", "deny", "") in events(user) and ("password_change", "allow", "") in events(user)


def test_admin_issues_resets_and_disables_logins_but_not_own():
    admin_sid, admin, admin_temp = person(("evren_reader", "evren_iam_admin"), "Yetki Yöneticisi")
    target_sid, target, _t = person(name="Hedef Kişi")
    with local_app() as adm, local_app() as tgt:
        tgt.app.state.sessions = adm.app.state.sessions
        assert login(adm, admin, admin_temp, GOOD).status_code == 200
        person_view = adm.get(f"/api/v1/iam/people/{target_sid}").json()
        assert person_view["login"]["must_change"] is True and person_view["can_sign_in"] is True
        r = adm.post(f"/api/v1/iam/people/{target_sid}/login", headers=CSRF)
        assert r.status_code == 200 and r.json()["reset"] is True and r.headers["cache-control"] == "no-store"
        temp = r.json()["temporary_password"]
        assert login(tgt, target, temp, NEWER).status_code == 200 and tgt.get("/api/v1/me").status_code == 200
        r = adm.post(f"/api/v1/iam/people/{target_sid}/login/active", json={"active": False, "reason": "kısa"}, headers=CSRF)
        assert r.status_code == 422
        r = adm.post(f"/api/v1/iam/people/{target_sid}/login/active",
                     json={"active": False, "reason": "görev değişikliği TALEP-42"}, headers=CSRF)
        assert r.status_code == 200
        assert tgt.get("/api/v1/me").status_code == 401                      # kapatılan hesabın oturumu düştü
        assert login(tgt, target, NEWER).status_code == 401
        listed = adm.get("/api/v1/iam/people", params={"q": target}).json()["items"][0]
        assert listed["login"]["active"] is False and listed["can_sign_in"] is False
        adm.post(f"/api/v1/iam/people/{target_sid}/login/active",
                 json={"active": True, "reason": "göreve döndü TALEP-43"}, headers=CSRF)
        assert login(tgt, target, NEWER).status_code == 200
        r = adm.post(f"/api/v1/iam/people/{admin_sid}/login", headers=CSRF)
        assert r.status_code == 403 and r.json()["error"]["code"] == "kendi_kaydi"
        assert tgt.post(f"/api/v1/iam/people/{admin_sid}/login", headers=CSRF).status_code == 403   # yetki yok
    with psycopg.connect(autocommit=True) as conn:
        acts = [a for (a,) in conn.execute("SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id",
                                           (f"sys_user:{target_sid}",)).fetchall()]
    assert acts == ["local_account_reset", "local_account_disable", "local_account_enable"]


def test_login_endpoints_are_closed_outside_local_mode_and_rate_limited():
    from .conftest import make_client

    with make_client() as dev:
        assert dev.post("/auth/local/login", json={"username": "x1", "password": "y"}, headers=CSRF).status_code == 404
        assert dev.post(f"/api/v1/iam/people/{'0' * 32}/login", headers=CSRF).status_code in (403, 409)
    with local_app() as c:
        c.app.state.limits["login"] = TokenBucket(10, 3)
        codes = [login(c, "sinir.deneme", "parola-deneme-uzun").status_code for _ in range(4)]
        assert codes[:3] == [401, 401, 401] and codes[3] == 429
        assert login(c, "sinir.deneme", "x").headers.get("retry-after")
        assert c.post("/auth/local/login", json={"username": "x1", "password": "y"}).status_code == 403   # CSRF başlığı
