"""Tarayıcı testi — yerel giriş (C1.2, ADR-0083): gerçek uvicorn + PostgreSQL, EVREN_AUTH_MODE=local.

Oturumsuz istek giriş sayfasına gider; hatalı parola genel iletiyle reddedilir; ilk girişte parola değişimi istenir;
Enter ile gönderilir; Hesabım panelinden parola değişir ve çıkış yapılır; telefonda yatay taşma yoktur.
Konsol hatası veya CSP ihlali testi başarısız kılar (beklenen 401/409/422 yanıtlarının tarayıcı iletisi hariç).
"""
from __future__ import annotations

import os
import re
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "packages/evren-core/src", REPO / "services/api", REPO / "services/reconciler",
          REPO / "services/governance"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if not os.environ.get("EVREN_TEST_PG"):
    pytest.skip("EVREN_TEST_PG tanımlı değil", allow_module_level=True)
playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
uvicorn = pytest.importorskip("uvicorn")

import psycopg  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

from evren_api import create_app  # noqa: E402
from evren_api.config import Settings  # noqa: E402
from evren_core import local_accounts  # noqa: E402
from evren_core.ratelimit import TokenBucket  # noqa: E402

SHOTS = os.environ.get("EVREN_SHOTS")
EXPECTED = re.compile(r"status of (401|409|422)")


@pytest.fixture(scope="module")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(Settings.from_env({"EVREN_AUTH_MODE": "local", "EVREN_SESSION_KEY": Fernet.generate_key().decode(),
                                        "EVREN_DB_POOL_SIZE": "3"}))
    app.state.limits["login"] = TokenBucket(6000, 1000)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        kwargs = {"args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]}
        if os.environ.get("EVREN_CHROME"):
            kwargs["executable_path"] = os.environ["EVREN_CHROME"]
        b = p.chromium.launch(**kwargs)
        yield b
        b.close()


def account() -> tuple[str, str]:
    user = f"arayuz.{uuid.uuid4().hex[:8]}"
    with psycopg.connect(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (meta.new_sys_id(), %s, "
                    "'Arayüz Yerel', 'evren')", (user,))
        temp = local_accounts.issue_temporary(cur, user, "Arayüz Yerel", "test")
        cur.execute("INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, justification) "
                    "VALUES ('user', %s, 'evren_reader', 'test', 'arayüz yerel giriş testi')", (user,))
    return user, temp


def watch(pg) -> list[str]:
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") and not EXPECTED.search(m.text) else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    return problems


def test_login_flow_password_change_and_sign_out(browser, base_url):
    user, temp = account()
    ctx = browser.new_context(viewport={"width": 1280, "height": 860}, locale="tr-TR")
    pg = ctx.new_page()
    problems = watch(pg)
    pg.goto(base_url + "/#/cmdb")
    pg.wait_for_url("**/giris.html")
    expect(pg.locator("#username")).to_be_focused()
    expect(pg.locator("label[for=username]")).to_have_text("Kullanıcı adı")
    pg.fill("#username", user)
    pg.fill("#password", "yanlis parola uzun")
    pg.keyboard.press("Enter")                                          # klavyeyle gönderim
    expect(pg.locator("#loginError")).to_have_text(local_accounts.GENERIC_FAILURE)
    pg.fill("#password", temp)
    pg.click("#loginSubmit")
    expect(pg.locator("#newPasswordBox")).to_be_visible()
    expect(pg.locator("#newPassword")).to_be_focused()
    expect(pg.locator("#loginError")).to_be_hidden()                    # açıklama tek yerde
    pg.fill("#newPassword", "kırmızı fener sabah yolu 42")
    pg.fill("#newPassword2", "kırmızı fener sabah yolu 43")
    pg.click("#loginSubmit")
    expect(pg.locator("#loginError")).to_have_text("Yeni parolalar aynı değil.")
    pg.fill("#newPassword2", "kırmızı fener sabah yolu 42")
    pg.click("#loginSubmit")
    pg.wait_for_url(re.compile(r".*/(#/genel-bakis)?$"))
    pg.click("#meButton")
    expect(pg.locator(".identity strong")).to_have_text("Arayüz Yerel")
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(SHOTS) / "yerel-giris-hesabim.png"))
    pg.click("#changePassword")
    expect(pg.locator("#pwCurrent")).to_be_focused()
    pg.fill("#pwCurrent", "kırmızı fener sabah yolu 42")
    pg.fill("#pwNew", "kuzey ışığı sabaha karşı 7")
    pg.fill("#pwNew2", "kuzey ışığı sabaha karşı 7")
    pg.click("#pwSave")
    expect(pg.locator("#toast")).to_contain_text("Parolanız değişti")
    pg.click("#meButton")
    pg.click("#signOut")
    pg.wait_for_url("**/giris.html")
    pg.goto(base_url + "/")
    pg.wait_for_url("**/giris.html")                                    # çıkıştan sonra oturum yok
    ctx.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"


def test_login_page_fits_a_phone(browser, base_url):
    ctx = browser.new_context(viewport={"width": 375, "height": 740}, locale="tr-TR")
    pg = ctx.new_page()
    problems = watch(pg)
    pg.goto(base_url + "/giris.html")
    expect(pg.locator("#username")).to_be_visible()
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375
    ctx.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"
