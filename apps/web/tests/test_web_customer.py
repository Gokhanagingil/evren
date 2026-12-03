"""Tarayıcı testi — müşteri personeli (T1.6, F1-47, ADR-0102): gerçek uvicorn + FastAPI + PostgreSQL, dev oturumu.

Müşteri görüntüleyici rolüyle giren kişi yalnız CMDB başlangıcını, kendi CI'larını ve ilişki haritasını görür. Kabuk
kapalı uçları hiç çağırmaz: konsoldaki her hata (403 dahil) sınamayı düşürür. CI paneli sadedir: öznitelikler,
ilişkiler (paylaşılan altyapı yalnız adı, sınıfı ve durumuyla, bağlantısız), etki; kaynak kayıtları ve kimlik kararları
yoktur. Kapalı bir ekran doğrudan açılırsa "size açık değil" notu çıkar. Klavyeyle kullanılır, telefonda yatay taşma
yoktur. Veriler sentetiktir.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "packages/evren-core/src", REPO / "services/api", REPO / "services/reconciler"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if not os.environ.get("EVREN_TEST_PG"):
    pytest.skip("EVREN_TEST_PG tanımlı değil", allow_module_level=True)
playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
uvicorn = pytest.importorskip("uvicorn")
psycopg = pytest.importorskip("psycopg")

from evren_api import create_app  # noqa: E402
from evren_api.config import Settings  # noqa: E402

TAG = f"mw{uuid.uuid4().hex[:6]}"
SHOTS = os.environ.get("EVREN_SHOTS")


def shot(pg, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=False, timeout=20000)
CLS = "cmdb_ci_linux_server"


@pytest.fixture(scope="module")
def world():
    """Müşteri A (personeli pa), müşteri B, sağlayıcı; A'nın CI'ı B'nin CI'ına ve paylaşılan altyapıya bağlı."""
    ids = {k: uuid.uuid4().hex for k in ("a", "b", "vendor", "pa", "ci_a", "ci_b", "ci_s")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ref.core_company (sys_id, name, customer) VALUES
                        (%s, %s, true), (%s, %s, true), (%s, %s, false)""",
                     (ids["a"], f"Anadolu {TAG}", ids["b"], f"Bora {TAG}", ids["vendor"], f"Tedarik {TAG}"))
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, company, source) VALUES (%s, %s, %s, %s, 'evren')",
                     (ids["pa"], f"{TAG}.pa", "Müşteri Personeli", ids["a"]))
        for key, company in (("ci_a", ids["a"]), ("ci_b", ids["b"]), ("ci_s", ids["vendor"])):
            conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, company, operational_status)
                            VALUES (%s, %s, %s, %s, 1)""", (ids[key], CLS, f"{TAG}-{key.replace('_', '-')}", company))
        for child in ("ci_b", "ci_s"):
            conn.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                            SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = 'Runs on::Runs'""",
                         (ids["ci_a"], ids[child]))
    return ids


@pytest.fixture(scope="module")
def base_url(world):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_customer_viewer",
                                  "EVREN_DEV_USER": f"{TAG}.pa", "EVREN_DEV_NAME": "Müşteri Personeli",
                                  "EVREN_DB_POOL_SIZE": "4"})
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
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


def _page(browser, **ctx):
    context = browser.new_context(locale="tr-TR", **(ctx or {"viewport": {"width": 1440, "height": 900}}))
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    return context, pg, problems


@pytest.fixture
def page(browser):
    context, pg, problems = _page(browser)
    yield pg
    context.close()
    assert not problems, f"Konsol hatası (kapalı uç çağrısı ya da CSP ihlali): {problems}"


def test_customer_shell_shows_only_own_cis_and_calls_no_closed_endpoint(page, base_url, world):
    page.goto(base_url + "/")
    page.wait_for_selector("body[data-mode=api]")
    expect(page).to_have_url(f"{base_url}/#/cmdb")
    expect(page.locator("#nav a.hub")).to_have_count(1)  # yalnız CMDB
    expect(page.locator("#subnav a.subtab")).to_have_text(["Başlangıç", "Öğeler", "İlişki haritası"])
    expect(page.locator(".demo-flag")).to_be_hidden()
    page.goto(f"{base_url}/#/ci/ara={TAG}")
    expect(page.locator("#ciCount")).to_have_text("1 kayıt")
    expect(page.locator("#ciAsk")).to_have_count(0)  # doğal dil sorgusu kurum içi
    row = page.locator("#view tbody tr").first
    row.focus()
    page.keyboard.press("Enter")
    detail = page.locator("#detailContent")
    expect(detail).to_contain_text("Öznitelikler")
    rels = page.locator("#ciRelations")
    expect(rels).to_contain_text(f"{TAG}-ci-s")
    expect(rels).to_contain_text("Paylaşılan altyapı")
    expect(rels).to_contain_text("(görme yetkiniz olmayan CI)")
    expect(rels.locator("a")).to_have_count(0)  # paylaşılan ve gizli komşuya bağlantı yok
    expect(page.locator("#ciImpact")).to_contain_text(f"{TAG}-ci-s")
    page.wait_for_selector("#detail.open")
    page.wait_for_timeout(400)  # panelin açılma geçişi (yalnız ekran görüntüsü için)
    shot(page, "web_customer_ci")
    for internal in ("Kaynak kayıtları", "Zaman çizelgesi", "Ne değişti", "Kalite bulguları"):
        expect(detail).not_to_contain_text(internal)
    assert f"{TAG}-ci-b" not in page.locator("body").inner_text()
    page.keyboard.press("Escape")
    # Kapalı ekran doğrudan açılırsa not; sayfa yüklenmez, uç çağrılmaz
    page.goto(f"{base_url}/#/kuyruk")
    expect(page.locator("#customerNotice")).to_contain_text("size açık değil")
    shot(page, "web_customer_closed")
    page.locator("#customerBack").click()
    expect(page.locator("#ciCount")).to_be_visible()


def test_customer_relation_map_shows_shared_infrastructure_without_links(page, base_url, world):
    page.goto(f"{base_url}/#/iliski-haritasi/{world['ci_a']}")
    node = page.locator(f'.gnode.shared[data-id="{world["ci_s"]}"]')
    expect(node).to_have_count(1)
    expect(page.locator(f'.gnode[data-id="{world["ci_b"]}"]')).to_have_count(0)
    expect(page.locator("#graphAt")).to_have_count(0)  # geçmiş an kurum içidir
    node.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#graphDetail")).to_contain_text("Paylaşılan altyapı")
    expect(page.locator("#graphDetail")).to_contain_text("ayrıntısı size açık değil")
    expect(page.locator("#graphRecenter")).to_have_count(0)
    shot(page, "web_customer_graph")


def test_customer_list_has_no_horizontal_overflow_on_phone(browser, base_url, world):
    context, pg, problems = _page(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        pg.goto(f"{base_url}/#/ci/ara={TAG}")
        expect(pg.locator("#ciCount")).to_have_text("1 kayıt")
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    finally:
        context.close()
    assert not problems, problems
