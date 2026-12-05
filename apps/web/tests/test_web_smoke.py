"""Tarayıcı duman testi: kabuk ve tüm ekranlar.

Gerçek Chromium ile, üretimle aynı güvenlik başlıklarını uygulayan yerel sunucu üzerinde çalışır.
Konsol hatası veya CSP ihlali testi başarısız kılar.

Çalıştırma:  python -m pytest apps/web/tests
Ekran görüntüsü: EVREN_SHOTS=build/shots python -m pytest apps/web/tests
Chromium yolu: EVREN_CHROME=/usr/bin/google-chrome (yoksa Playwright'ın kendi Chromium'u)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "packages" / "evren-core" / "src"))

playwright = pytest.importorskip("playwright.sync_api")

from dev_server import make_server  # noqa: E402

SHOTS = os.environ.get("EVREN_SHOTS")
DEMO = json.loads((REPO / "apps/web/content/demo.json").read_text(encoding="utf-8"))
DRILL = json.loads((REPO / "apps/web/content/drill.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def base_url():
    server = make_server(0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        kwargs = {"args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]}
        if os.environ.get("EVREN_CHROME"):
            kwargs["executable_path"] = os.environ["EVREN_CHROME"]
        b = p.chromium.launch(**kwargs)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.problems = problems  # type: ignore[attr-defined]
    yield pg
    context.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"


def shot(pg, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=False, timeout=20000)


def detail_open(pg) -> bool:
    return "open" in (pg.get_attribute("#detail", "class") or "")


def test_security_headers_and_static_scope(base_url):
    with urllib.request.urlopen(base_url + "/") as res:  # noqa: S310 - yerel test sunucusu
        csp = res.headers["Content-Security-Policy"]
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["X-Content-Type-Options"] == "nosniff"
    for path in ("/content/architecture.yaml", "/../README.md", "/%2e%2e/README.md", "/tests/test_web_smoke.py", "/assets/"):
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base_url + path)  # noqa: S310
        assert err.value.code == 404, path


def test_overview_and_shell(page, base_url):
    page.goto(base_url + "/")
    page.wait_for_selector("#overviewStats")
    assert page.title() == "Genel Bakış · Evren CMDB"
    assert page.locator("#nav a[aria-current=page]").inner_text().strip() == "Ana sayfa"
    pending = DEMO["summary"]["queue_review"] + DEMO["summary"]["queue_insufficient"]
    page.wait_for_selector("#nav .nav-count")
    assert page.locator("#nav a[data-hub=islerim] .nav-count").inner_text() == str(pending)
    assert page.locator(".domain").count() >= 2
    # Ana sayfanın sekmesi yok; ayrıntılı demo bandı yinelenmez (üst çubuktaki işaret yeter)
    assert page.locator("#subnav").is_hidden()
    shot(page, "web_overview")

    # Yardım: ? tuşu, Esc kapatır
    page.locator("body").press("?")
    page.wait_for_selector(".dialog")
    assert "yardım" in page.locator("#dialogTitle").inner_text()
    page.keyboard.press("Escape")
    assert page.locator(".dialog").count() == 0

    # Kart filtreyle CI listesini açar
    page.click("text=İzlenmeyen sunucu")
    page.wait_for_selector("#ciCount")
    assert page.input_value("#ciScope") == "izlenmeyen"
    assert page.locator("#ciCount").inner_text() == f"{DEMO['summary']['unmonitored']} kayıt"


def test_search_palette(page, base_url):
    page.goto(base_url + "/#/genel-bakis")
    page.wait_for_selector("#overviewStats")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#paletteInput")
    page.fill("#paletteInput", "ist-db-01")
    page.wait_for_selector(".pal-list [role=option]")
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash.startsWith('#/ci/')")
    page.wait_for_selector("#detail.open")
    assert page.locator("#detailTitle").inner_text().lower() == "ist-db-01"


def test_ci_360_provenance(page, base_url):
    page.goto(base_url + "/#/ci")
    page.wait_for_selector("#ciCount")
    assert page.locator("#ciCount").inner_text() == f"{len(DEMO['cis'])} kayıt"
    page.fill("#ciSearch", "ist-muh-03")
    page.locator("tbody tr").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail.open")
    assert page.evaluate("document.activeElement.id") == "detailTitle"
    body = page.locator("#detailContent")
    assert "Yetkisiz kaynak denemesi" in body.inner_text()
    first = page.locator("#detailContent details.attr").first
    first.locator("summary").click()
    assert "Gerekçe" in first.inner_text()
    shot(page, "web_ci_detail")
    page.keyboard.press("Escape")
    assert not detail_open(page)
    assert page.evaluate("location.hash") == "#/ci"
    assert page.evaluate("document.activeElement.tagName") == "TR"


def test_change_control_section_and_scope(page, base_url):
    """ADR-0025: onaysız değişiklik kapsam süzgeci, CI ayrıntısında değişiklik denetimi ve GRC kontrolü CMDB-05."""
    flagged = [c for c in DEMO["cis"] if c["unauthorized_changes"]]
    assert flagged, "demo verisinde onaysız değişiklik örneği olmalı"
    page.goto(base_url + "/#/ci/kapsam=yetkisiz-degisiklik")
    page.wait_for_selector("#ciCount")
    page.wait_for_function(f"document.querySelector('#ciCount').textContent === '{len(flagged)} kayıt'")
    page.locator("tbody tr").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#ciObservations")
    body = page.locator("#detailContent").inner_text()
    assert "Değişiklik denetimi" in body and "Onaysız değişiklik." in body and "Yetkisiz değişiklik" in body
    assert "CHG0040002" in body and "onay: bekliyor" in body and "kapsayan onaylı değişiklik kaydı yok" in body
    shot(page, "web_ci_change_control")
    page.keyboard.press("Escape")
    assert not detail_open(page)
    authorized = next(c for c in DEMO["cis"] if c["change_control"]["observations"] and not c["unauthorized_changes"])
    page.goto(base_url + f"/#/ci/{authorized['sys_id']}")
    page.wait_for_selector("#ciObservations")
    text = page.locator("#ciObservations").inner_text()
    assert "Onaylı değişiklik" in text and "CHG0040001" in text
    page.goto(base_url + "/#/kontroller/CMDB-05")
    page.wait_for_selector("#detail.open")
    assert flagged[0]["name"] in page.locator("#detailContent").inner_text()


def test_queue_review_and_decision(page, base_url):
    review = next(q for q in DEMO["queue"] if q["kind"] == "review" and len(q["candidates"]) > 1)
    page.goto(base_url + f"/#/kuyruk/{review['id']}")
    page.wait_for_selector("#detail.open")
    assert page.locator("#detailKicker").inner_text().endswith(review["id"])
    assert page.locator("table.compare td.diff").count() >= 1 or page.locator("table.compare td.same").count() >= 1
    assert page.locator("input[name=cand]").count() == len(review["candidates"])
    shot(page, "web_queue_detail")
    page.click("#mergeBtn")
    assert not detail_open(page)
    page.wait_for_selector("#toast.show")
    page.click("#tab-decided")
    assert page.locator("#view tbody tr").count() == 1


def test_sources_breaker_and_roles(page, base_url):
    page.goto(base_url + "/#/kaynaklar")
    page.wait_for_selector("tbody tr")
    assert page.locator("#view tbody tr").count() >= len(DEMO["sources"])
    page.goto(base_url + "/#/kaynaklar/NNMi")
    page.wait_for_selector("#detail.open")
    text = page.locator("#detailContent").inner_text()
    assert "karantinada" in text and "Ağ keşfi" in text
    assert page.locator("svg.runs rect").count() >= 5
    shot(page, "web_source_detail")


def test_product_swap_drill_panel(page, base_url):
    """Ürün değişimi tatbikatı (F1-13): 4 aşama, tüm denetimler geçti, bulgu görünür; atlama düğmesi rotayı bozmaz."""
    page.goto(base_url + "/#/kaynaklar")
    page.wait_for_selector("#sourcesRef")
    assert not page.locator("#drillPanel").is_visible()  # başvuru içeriği kapalı gelir (Q1)
    page.click("#sourcesRef > summary")
    page.wait_for_selector("#drillPanel")
    assert page.locator(".drill-phase").count() == len(DRILL["phases"]) == 4
    assert page.locator("#drillChecks li.ok").count() == len(DRILL["checks"]) and DRILL["passed"]
    assert "Keşif-B" in page.locator("#drillPanel").inner_text()
    assert "üretmiyor" in page.locator("#drillFinding").inner_text()
    page.click("#drillJump")
    playwright.expect(page.locator("#drillPanel")).to_be_focused()  # CSP: metin ifadesiyle bekleme yok
    assert page.url.endswith("#/kaynaklar")  # sayfa içi geçiş hash yönlendiricisini bozmaz
    shot(page, "web_drill_panel")


def test_rules_grid_uses_roles_not_products(page, base_url):
    page.goto(base_url + "/#/kurallar/uzlastirma")
    page.wait_for_selector("#ruleGrid")
    headers = page.locator("#ruleGrid th.role").all_text_contents()
    assert any(h.startswith("Keşif") and "BMC" in h for h in headers)
    page.click("#tab-tanimlama")
    assert page.locator("text=Evren uzantısı").count() >= 1
    assert page.locator("text=aynıysa aynı CI sayılır.").count() >= 1  # her girdi sade dille
    # Kurallar şimdilik salt okunurdur ve bunu ilk bakışta söyler; panelden tanımlanabilen kalite/kapsam kurallarına yol gösterir
    note = page.locator("#rulesReadOnly")
    assert note.get_attribute("role") == "note" and "salt okunur" in note.inner_text()
    assert page.locator("#rulesQualityLink").get_attribute("href") == "#/saglik/kurallar"


def test_rule_center_overview_shows_every_family_and_opens_tabs_by_keyboard(page, base_url):
    """K1.1 (ADR-0047): Kural merkezi özetle açılır; sekiz aile (K1.3 istisnalar dahil), tek cümlelik görev, nerede
    yönetildiği. Demo modunda etki sayısı ve istisna kaydı yoktur ve bunu söyler; kart düğmesi ilgili sekmeyi açar,
    bağlantılar ilgili sayfaya gider."""
    page.goto(base_url + "/#/kurallar")
    page.wait_for_selector("#ruleFamilies")
    assert page.locator("#pageTitle").inner_text() == "Kural merkezi"
    cards = page.locator("#ruleFamilies .family-card")
    assert cards.count() == 8
    page.locator("#family-exceptions-go").click()
    page.wait_for_selector("#exceptionsDemo")
    assert "eşleştirme kuyruğunda" in page.locator("#exceptionsDemo").inner_text()
    assert page.evaluate("location.hash") == "#/kurallar/istisnalar"
    page.goto(base_url + "/#/kurallar")
    page.wait_for_selector("#ruleFamilies")
    assert "Demo modu" in page.locator("#rulesScope").inner_text()
    assert "gerçek kurulumda" in page.locator("#family-identification-impact").inner_text()
    assert page.locator("#family-quality").get_by_text("Panelden düzenlenir").count() == 1
    assert page.locator("#family-relations-go").get_attribute("href") == "#/veri-modeli/iliskiler"
    page.locator("#family-reconciliation-go").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#ruleGrid")
    assert page.evaluate("location.hash") == "#/kurallar/uzlastirma"
    assert page.locator("#tab-uzlastirma").get_attribute("aria-selected") == "true"
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base_url + "/#/kurallar")
    page.wait_for_selector("#ruleFamilies")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_data_model_tree_detail_and_tabs(page, base_url):
    """U4.4: sınıf ağacı, arama (Türkçe), ayrıntı paneli (kalıtılan alanlar, kimlik kuralı, ilişkiler), sekmeler."""
    model = json.loads((REPO / "apps/web/content/model.json").read_text(encoding="utf-8"))
    page.goto(base_url + "/#/veri-modeli")
    page.wait_for_selector("#modelStats")
    assert page.locator("#view tbody tr").count() == model["stats"]["classes"]
    assert page.locator("#nav a[data-hub=cmdb]").get_attribute("aria-current") == "page"
    assert page.locator("#subnav a[data-route='veri-modeli']").get_attribute("aria-current") == "page"
    # Türkçe arama: büyük İ ile yazılsa da bulur; bağlam için üst sınıflar da görünür
    page.fill("#modelSearch", "KUBERNETES POD")
    page.wait_for_function("document.querySelector('#modelCount').textContent.startsWith('1 sınıf')")
    names = page.locator("#view tbody tr .cell-sub.mono").all_text_contents()
    assert names[0] == "cmdb_ci" and names[-1] == "cmdb_ci_kubernetes_pod"
    page.fill("#modelSearch", "İş uygulaması")
    page.wait_for_function("document.querySelector('#modelCount').textContent.includes('eşleşti')")
    assert "cmdb_ci_business_app" in page.locator("#view tbody").inner_text()
    page.fill("#modelSearch", "")
    # Klavyeyle ayrıntı: Enter açar, Esc kapatır
    row = page.locator("#view tbody tr[data-id='cmdb_ci_linux_server']")
    row.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail.open")
    detail = page.locator("#detailContent").inner_text()
    assert "sn.cmdb_ci_linux_server" in detail and "Kalıtılan alanlar" in detail
    assert "Donanım sınıfından kalıtılan" in detail or "Donanım" in detail
    assert "Bu sınıf" in detail and "Üzerinde çalışır" in detail  # uygulama → bilgisayar kuralı (kalıtılan)
    assert page.evaluate("location.hash") == "#/veri-modeli/cmdb_ci_linux_server"
    assert page.locator("#modelAddField").count() == 0  # demo modunda değişiklik seti yok
    page.keyboard.press("Escape")
    page.wait_for_function("!document.querySelector('#detail').classList.contains('open')")
    assert page.evaluate("location.hash") == "#/veri-modeli"
    # Derin bağlantı: bağımlı sınıfın kimlik kuralı ve bağlamı
    page.goto(base_url + "/#/veri-modeli/cmdb_ci_file_system")
    page.wait_for_selector("#detail.open")
    assert "Bağımlı" in page.locator("#detailContent").inner_text()
    page.keyboard.press("Escape")
    # Sekmeler: ilişki kuralları; doğrulanacaklar. Yaşam döngüsü bağımlı değerler ve eski alanlar Ana veriler → Seçim
    # listeleri'nde (X1)
    page.goto(base_url + "/#/ana-veriler/secim-listeleri")
    page.wait_for_selector("#choices-cmdb_ci-life_cycle_stage_status")
    values = page.locator("#view").inner_text()
    assert "Kullanımda" in values and "Operasyonel: Çalışıyor" in values
    page.goto(base_url + "/#/veri-modeli")
    page.wait_for_selector("#modelStats")
    page.click("#tab-iliskiler")
    assert page.locator("table[aria-label='İzinli ilişki kuralları'] tbody tr").count() == \
        model["stats"]["relationship_rules"]
    assert "Uygulama kipi: Uyar" in page.locator("#view").inner_text()
    page.click("#tab-dogrulama")
    assert f"{model['stats']['to_verify']} öğe" in page.locator("#view .notice.warn").inner_text()
    assert page.evaluate("location.hash") == "#/veri-modeli/dogrulama"
    shot(page, "web_data_model")


def test_controls_inconclusive_principle(page, base_url):
    page.goto(base_url + "/#/kontroller")
    page.wait_for_selector("tbody tr")
    assert page.locator("#view tbody tr").count() == len(DEMO["controls"])
    page.goto(base_url + "/#/kontroller/CMDB-01")
    page.wait_for_selector("#detail.open")
    assert "collection_status" in page.locator("#detailContent").inner_text()


def test_big_picture(page, base_url):
    page.goto(base_url + "/#/buyuk-resim")
    page.wait_for_selector(".bp-frame svg")
    assert page.locator(".bp-frame svg text", has_text="Kaynaklar").count() >= 1
    assert page.get_attribute("#bpExport", "download") == "Evren_Buyuk_Resim_A3.svg"
    # Her kutuda yüzde var; bileşen tablosu kanıt, eksik ve plan bağını gösterir (components.json)
    assert page.locator(".bp-frame svg text", has_text="%").count() >= 50
    page.wait_for_selector("#compGroups .comp-table")
    assert page.locator("#compTitle").inner_text().startswith("Bileşen durumu · genel %")
    model = page.locator("#comp-data_model")
    assert "F0-07" in model.inner_text() and "CSDM" in model.inner_text()
    assert "Metadata YAML" in model.locator(".comp-tech").inner_text()  # teknoloji sütunu
    assert model.locator(".comp-purpose").inner_text().endswith(".")  # tek cümlelik görev
    total = page.locator("#compGroups tbody tr").count()
    page.check("#compOnlyGaps")
    assert 0 < page.locator("#compGroups tbody tr").count() < total   # %100 olanlar gizlenir
    assert page.locator("#comp-outbox").count() == 0
    shot(page, "web_big_picture")


def test_architecture_map_interactions(page, base_url):
    page.goto(base_url + "/#/mimari")
    page.wait_for_selector("#architectureMap")
    assert page.locator(".chapter-nav button").count() == 6
    assert page.locator("#architectureMap .node").count() >= 50
    width_fit = int(page.get_attribute("#architectureMap", "width"))
    page.click("#mapZoomIn")
    assert int(page.get_attribute("#architectureMap", "width")) > width_fit
    page.click("#mapFit")
    assert int(page.get_attribute("#architectureMap", "width")) == width_fit
    assert page.get_attribute("#mapExport", "download") == "Evren_Mimari_Harita.svg"

    page.click('[data-node="identity"]')
    panel = page.locator("#mapDetail")
    assert "Kimlik çözümleme" in panel.inner_text()
    assert "F0-02" in panel.inner_text()
    assert page.evaluate("location.hash") == "#/mimari/identity"
    shot(page, "web_architecture_detail")

    page.keyboard.press("Escape")
    assert page.locator("#mapDetail h2").count() == 0

    page.fill("#mapSearch", "kafka")
    assert "hit" in page.get_attribute('[data-node="kafka"]', "class")
    assert "dim" in page.get_attribute('[data-node="entra"]', "class")
    page.fill("#mapSearch", "")

    page.focus('[data-node="sod"]')
    page.keyboard.press("Enter")
    assert "Görevler ayrılığı" in page.locator("#mapDetail h2").inner_text()

    page.locator("#mapDetail a", has_text="F0-04").click()
    page.wait_for_selector("#phases")
    assert page.evaluate("location.hash") == "#/yol-haritasi/F0/F0-04"
    page.wait_for_function("document.activeElement && document.activeElement.id === 'F0-04'")


def test_architecture_deep_link(page, base_url):
    page.goto(base_url + "/#/mimari/sn_ire")
    page.wait_for_selector("#mapDetail h2")
    assert page.locator("#mapDetail h2").inner_text() == "SN IRE API"
    assert "selected" in page.get_attribute('[data-node="sn_ire"]', "class")


def test_roadmap_filters_and_links(page, base_url):
    page.goto(base_url + "/#/yol-haritasi")
    page.wait_for_selector("#phases .phase")
    assert page.locator("#phases .phase").count() == 5
    assert page.locator(".step.current").count() == 1
    assert page.locator("#phases .need").count() >= 5
    shot(page, "web_roadmap")

    page.click('[data-status="done"]')
    chips = page.locator("#phases .item .chip.st-done").count()
    assert chips > 0 and chips == page.locator("#phases .item").count()
    page.click('[data-status="in_progress"]')
    assert page.locator("#phases .item").count() >= 1
    # Sizden beklenenler (C1.1): yalnız açık ve "sizden gereken" satırı olan maddeler
    page.click('[data-status="needs"]')
    needs = page.locator("#phases .item").count()
    assert needs >= 5 and page.locator("#phases .item .need").count() == needs
    page.click('[data-status="all"]')

    page.fill("#roadmapSearch", "eşleştirme kuyruğu")
    assert page.locator("#phases .item").count() >= 1
    page.fill("#roadmapSearch", "")

    page.locator("#F0-02 .chip.link", has_text="Kimlik çözümleme").click()
    page.wait_for_selector("#mapDetail h2")
    assert page.evaluate("location.hash") == "#/mimari/identity"


def test_mobile_layout_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    for route in ("#/genel-bakis", "#/kuyruk", "#/ci", "#/kaynaklar", "#/kurallar", "#/kontroller", "#/golge-mod",
                  "#/sema", "#/veri-modeli", "#/veri-modeli/cmdb_ci_linux_server", "#/buyuk-resim", "#/yol-haritasi",
                  "#/replika", "#/cmdb", "#/isletim-sistemleri", "#/ana-veriler", "#/ana-veriler/secim-listeleri"):
        pg.goto(base_url + "/" + route)
        pg.wait_for_selector("#view > *")
        pg.wait_for_timeout(150)
        overflow = pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"{route}: yatay taşma {overflow}px"
    # Sentetik veri işareti telefonda da görünür (Genel Bakış'ta ayrıca bant yok)
    pg.goto(base_url + "/#/genel-bakis")
    pg.wait_for_selector("#overviewStats")
    assert pg.locator(".demo-flag").is_visible()
    # Uygulama çubuğu alta iner: altı bölüm her an görünür, sekmeler üst çubuğun ikinci satırında
    hubs = pg.locator("#nav a.hub")
    assert hubs.count() == 6
    bar = pg.locator("#sidebar").bounding_box()
    assert bar["y"] + bar["height"] >= 844 - 1 and bar["width"] >= 389
    for i in range(6):
        assert hubs.nth(i).is_visible()
    pg.goto(base_url + "/#/veri-modeli")
    pg.wait_for_selector("#modelStats")
    assert pg.locator("#subnav a[data-route='veri-modeli']").is_visible()
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    # "Daha fazla" menüsü telefonda ekrandan taşmaz (X1)
    pg.locator("#subnavMore").click()
    box = pg.locator("#subnavMenu").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 + 1
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    shot(pg, "web_mobile_menu")
    context.close()
    assert not errors


def test_app_bar_hubs_tabs_and_account_panel_work_with_keyboard(page, base_url):
    """U8.10 (ADR-0041): dar uygulama çubuğu altı bölüm; bölümün sayfaları üst çubukta sekme; bölüm son açılan sekmeyi
    hatırlar; hesap paneli avatardan açılır, Esc kapatır ve odağı avatara döndürür."""
    page.goto(base_url + "/#/genel-bakis")
    page.wait_for_selector("#overviewStats")
    labels = [t.strip() for t in page.locator("#nav a.hub .hub-label").all_inner_texts()]
    assert labels == ["Ana sayfa", "İşlerim", "CMDB", "Kaynaklar", "Yönetim", "Kılavuz"]
    # Klavyeyle bölüme geç: Enter ilk sekmeyi (CMDB karşılama sayfası, F1-40) açar, sekmeler görünür
    page.locator("#nav a[data-hub=cmdb]").focus()
    page.keyboard.press("Enter")
    playwright.expect(page).to_have_url(base_url + "/#/cmdb")
    # Değişiklikler ve Maliyet devredildi (O1, ADR-0096): demo da ürünün öntanımlısını gösterir. Sade arayüz (X1,
    # ADR-0105): en çok altı sekme, az kullanılanlar "Daha fazla" menüsünde
    playwright.expect(page.locator("#subnav a.subtab")).to_have_text(["Başlangıç", "Öğeler", "İlişki haritası", "Sağlık",
                                                                         "Ana veriler", "Veri modeli"])
    playwright.expect(page.locator("#subnav a[data-route=cmdb]")).to_have_attribute("aria-current", "page")
    assert page.locator("#subnav a[data-route=ci]").get_attribute("title").startswith("Golden record")
    more = page.locator("#subnavMore")
    playwright.expect(more).to_have_attribute("aria-expanded", "false")
    playwright.expect(page.locator("#subnavMenu")).to_be_hidden()
    # Klavyeyle menü: Enter açar ve ilk öğeye odaklanır, oklar gezer, Esc kapatıp odağı düğmeye döndürür
    more.focus()
    page.keyboard.press("Enter")
    playwright.expect(more).to_have_attribute("aria-expanded", "true")
    playwright.expect(page.locator("#subnavMenu a.subnav-item strong")).to_have_text(["Senaryo", "Taban", "Eskime", "Yaşam sonu"])
    playwright.expect(page.locator("#subnavMenu a[data-route=senaryo]")).to_be_focused()
    page.keyboard.press("Escape")
    playwright.expect(page.locator("#subnavMenu")).to_be_hidden()
    playwright.expect(more).to_be_focused()
    page.keyboard.press("ArrowDown")
    playwright.expect(page.locator("#subnavMenu a[data-route=senaryo]")).to_be_focused()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    playwright.expect(page.locator("#subnavMenu a[data-route=eskime]")).to_be_focused()
    page.keyboard.press("Enter")
    # Açık sayfa menüdeyse sekme olarak görünür; menüde kalanlar azalır
    playwright.expect(page.locator("#subnav a.subtab[data-route=eskime]")).to_have_attribute("aria-current", "page")
    playwright.expect(page.locator("#subnavMenu a.subnav-item")).to_have_count(3)
    # Dışarı tıklamak menüyü kapatır
    page.click("#subnavMore")
    playwright.expect(page.locator("#subnavMenu")).to_be_visible()
    page.click("#pageTitle")
    playwright.expect(page.locator("#subnavMenu")).to_be_hidden()
    # Başka bölüme gidip dönünce son sekme açılır
    page.click("#nav a[data-hub=kaynaklar]")
    playwright.expect(page.locator("#nav a[data-hub=kaynaklar]")).to_have_attribute("aria-current", "page")
    assert page.locator("#nav a[data-hub=cmdb]").get_attribute("href") == "#/eskime"
    page.click("#nav a[data-hub=cmdb]")
    playwright.expect(page).to_have_url(base_url + "/#/eskime")
    # Belge sayfası Kılavuz bölümünde kalır
    page.goto(base_url + "/#/kilavuz")
    playwright.expect(page.locator("#nav a[data-hub=kilavuz]")).to_have_attribute("aria-current", "page")
    # Hesap paneli
    me = page.locator("#meButton")
    assert me.get_attribute("aria-expanded") == "false"
    me.focus()
    page.keyboard.press("Enter")
    playwright.expect(page.locator("#mePanel")).to_be_visible()
    assert me.get_attribute("aria-expanded") == "true"
    page.keyboard.press("Escape")
    playwright.expect(page.locator("#mePanel")).to_be_hidden()
    playwright.expect(me).to_be_focused()
    # Dışarı tıklamak da kapatır
    me.click()
    playwright.expect(page.locator("#mePanel")).to_be_visible()
    page.click("#pageTitle")
    playwright.expect(page.locator("#mePanel")).to_be_hidden()


def test_system_status_in_demo_mode_explains_itself(page, base_url):
    """U8.1: statik demo modunda sistem durumu yoktur; sayfa bunu söyler ve gezinme menüsünde Yönetim grubu görünür."""
    page.goto(base_url + "/#/sistem-durumu")
    playwright.expect(page.locator("#view .notice")).to_contain_text("canlı API ile çalışır")
    playwright.expect(page.locator("#nav a[data-hub=yonetim]")).to_have_attribute("aria-current", "page")
    playwright.expect(page.locator("#subnav a[data-route='sistem-durumu']")).to_have_attribute("aria-current", "page")


def test_time_inputs_use_istanbul_time_whatever_the_browser_timezone(browser, base_url):
    """Geçmiş an ve tarih alanı girişleri (U7.4, U8.1): arayüz saatleri İstanbul saatiyle gösterir; giriş de İstanbul
    saatiyle okunur. Tarayıcı başka saat diliminde olsa da seçilen an gösterilenle aynıdır."""
    ctx = browser.new_context(timezone_id="America/New_York")
    pg = ctx.new_page()
    pg.goto(base_url + "/")
    out = pg.evaluate("""async () => {
      const m = await import('/assets/js/lib/dom.js');
      return [m.toIstanbulInput(new Date('2026-11-26T06:30:15Z')), m.fromIstanbulInput('2026-11-26T09:30:15'),
              m.toIstanbulInput('2026-11-26T06:30:15Z', { seconds: false }), m.fromIstanbulInput('2026-11-26T09:30'),
              m.fromIstanbulInput('bozuk'), m.formatDateTimeSec('2026-11-26T06:30:15Z')];
    }""")
    assert out == ["2026-11-26T09:30:15", "2026-11-26T06:30:15.000Z", "2026-11-26T09:30", "2026-11-26T06:30:00.000Z",
                   None, "26.11.2026 09:30:15"]
    ctx.close()


def test_guide_is_layered_searchable_and_works_in_demo_mode(page, base_url):
    """U8.2 (ADR-0033): kılavuz başlangıcı kısa ve genel; konu arama, önceki/sonraki; demo modunda teknik belge açıklaması."""
    page.goto(base_url + "/#/kilavuz")
    playwright.expect(page.locator("#pageTitle")).to_have_text("Evren'e başlarken")
    article = page.locator("#guideArticle")
    playwright.expect(article.locator("h2").first).to_have_text("Ne yapmak istiyorsunuz?")
    playwright.expect(page.locator("#guideDraft")).to_have_count(0)  # içeriğin son hâli yazıldı (D1.2, F1-27)
    assert len(article.inner_text().split()) < 300  # ilk sayfa kısa
    playwright.expect(article.locator("a[href='#/kilavuz/kurulum']")).to_have_count(1)  # kurulum konusu girişten
    page.fill("#guideSearch", "devre kesici")
    playwright.expect(page.locator("#guideTopics a").first).to_be_visible()
    page.locator("#guideSearch").press("Enter")
    playwright.expect(page.locator("#guideArticle")).to_contain_text("devre kesici", ignore_case=True)
    page.goto(base_url + "/#/kilavuz/ci-bulma")
    page.click("#guideNext")
    playwright.expect(page.locator("#pageTitle")).to_have_text("CI eklemek ve düzeltmek")
    page.goto(base_url + "/#/belge/06-guvenlik")
    playwright.expect(page.locator("#docArticle .notice")).to_contain_text("canlı kurulumda")
    page.goto(base_url + "/#/yonetim")
    playwright.expect(page.locator("#task-yeni-ci")).to_be_visible()
    playwright.expect(page.get_by_text("Size düşen işler")).to_have_count(0)  # yalnız Ana sayfada (Q3)
    playwright.expect(page.locator("#task-yeni-ci .task-locked")).to_contain_text("Canlı API ile çalışır")
    page.goto(base_url + "/#/gorevler")  # U8.4: demo modunda açıklama
    playwright.expect(page.locator("#view .notice")).to_contain_text("Görevler canlı API ile çalışır")
    page.goto(base_url + "/#/kullanicilar")  # U8.3: demo modunda açıklama
    playwright.expect(page.locator("#view .notice")).to_contain_text("canlı API ile çalışır")


def test_markdown_renderer_never_creates_markup_from_text(page, base_url):
    """Güvenli Markdown: HTML ve betik metin kalır, javascript: ve bilinmeyen hedefler bağlantı olmaz, dış adres
    tıklanmaz metin olur; tablo, liste ve kod işlenir."""
    page.goto(base_url + "/")
    out = page.evaluate("""async () => {
      const { renderMarkdown, resolveHref } = await import('/assets/js/lib/markdown.js');
      const md = ['# Başlık', '<img src=x onerror="alert(1)"> ve <script>alert(2)</script>',
        '[kötü](javascript:alert(1)) [dış](https://ornek.com/a) [konu](kilavuz:sozluk) [belge](adr/0031-x.md)',
        '', '| A | B |', '| --- | --- |', '| **1** | `x<y>` |', '', '- bir', '  - iki', '', '```', '<b>kod</b>', '```'].join('\\n');
      const r = renderMarkdown(md, { base: 'adr' });
      const box = document.createElement('div'); box.append(...r.nodes);
      return { title: r.title, imgs: box.querySelectorAll('img,script').length,
        links: [...box.querySelectorAll('a')].map((a) => a.getAttribute('href')),
        text: box.textContent, table: box.querySelectorAll('td').length, nested: box.querySelectorAll('li ul li').length,
        code: box.querySelector('pre code').textContent,
        rel: [resolveHref('../06-guvenlik.md', 'adr'), resolveHref('docs/02-veri-modeli.md#x'), resolveHref('../../etc/passwd')] };
    }""")
    assert out["title"] == "Başlık" and out["imgs"] == 0
    assert out["links"] == ["#/kilavuz/sozluk", "#/belge/adr/0031-x"]
    assert "<script>alert(2)</script>" in out["text"] and "(https://ornek.com/a)" in out["text"]
    assert out["table"] == 2 and out["nested"] == 1 and out["code"] == "<b>kod</b>"
    assert out["rel"] == ["#/belge/06-guvenlik", "#/belge/02-veri-modeli", None]


def test_detail_panel_resizes_with_drag_keyboard_and_resets(page, base_url):
    """Sağdaki ayrıntı paneli sol kenarındaki tutamaçla sürüklenerek genişler/daralır; ok tuşları, Home/End ve çift
    tıklama (varsayılan) çalışır; tutamaç erişilebilir bir ayırıcıdır; telefonda panel tam ekrandır, tutamaç gizlidir."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(base_url + "/#/ci")
    page.wait_for_selector("#ciCount")
    page.locator("tbody tr").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail.open")
    # Panel sağdan kayarak açılır; tutamacın yeri animasyon bitince ölçülür.
    page.wait_for_function("() => { const r = document.getElementById('detail').getBoundingClientRect();"
                           " return Math.abs(r.right - window.innerWidth) < 1; }")
    panel = page.locator("#detail")
    handle = page.locator("#detailResize")
    assert handle.get_attribute("role") == "separator" and handle.get_attribute("aria-orientation") == "vertical"
    start = panel.bounding_box()["width"]
    assert round(start) == 600
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 200, y, steps=5)
    page.mouse.up()
    wide = panel.bounding_box()["width"]
    assert 790 <= wide <= 810, wide
    assert int(handle.get_attribute("aria-valuenow")) == round(wide)
    handle.focus()
    page.keyboard.press("ArrowRight")
    assert round(panel.bounding_box()["width"]) == round(wide) - 40
    page.keyboard.press("Home")
    assert round(panel.bounding_box()["width"]) == 380
    page.keyboard.press("End")
    assert round(panel.bounding_box()["width"]) == 1320  # 1440 - 120
    handle.dblclick()
    assert round(panel.bounding_box()["width"]) == 600
    # Genişlik başka bir kayıtta da korunur (oturum boyunca)
    handle.focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Escape")
    page.locator("tbody tr").nth(1).focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail.open")
    assert round(panel.bounding_box()["width"]) == 640
    page.set_viewport_size({"width": 390, "height": 844})
    assert not handle.is_visible()
    assert round(panel.bounding_box()["width"]) == 390


def test_master_data_area_and_moved_screens(page, base_url):
    """X1 (F1-53, ADR-0105): Ana veriler tek alanda (özet: her türün yetkili kaynağı; referans tabloları, seçim
    listeleri, işletim sistemi kataloğu sekmede). Taşınan ekranların eski adresleri yeni yere yönlenir."""
    page.goto(base_url + "/#/ana-veriler")
    page.wait_for_selector("#masterDirectory table")
    playwright.expect(page.locator("#pageTitle")).to_have_text("Ana veriler")
    playwright.expect(page.locator("#subnav a[data-route=ana-veriler]")).to_have_attribute("aria-current", "page")
    playwright.expect(page.locator("#tab-ozet")).to_have_attribute("aria-selected", "true")
    rows = page.locator("#masterDirectory tbody tr")
    playwright.expect(rows).to_have_count(8)
    playwright.expect(rows.filter(has_text="Konumlar")).to_contain_text("Evren")
    playwright.expect(rows.filter(has_text="Destek grupları")).to_contain_text("Entra ID")
    playwright.expect(rows.filter(has_text="Kişiler")).to_contain_text("Kurum dizini")
    # Sekmeler klavyeyle: seçim listeleri (Veri modeli'nden taşındı)
    page.locator("#tab-secim-listeleri").focus()
    page.keyboard.press("Enter")
    playwright.expect(page).to_have_url(base_url + "/#/ana-veriler/secim-listeleri")
    playwright.expect(page.locator("#choices-cmdb_ci-life_cycle_stage")).to_be_visible()
    playwright.expect(page.locator("#tab-secim-listeleri")).to_be_focused()
    # Eski adresler
    for old, new in (("#/veri-modeli/degerler", "#/ana-veriler/secim-listeleri"),
                     ("#/isletim-sistemleri", "#/ana-veriler/isletim-sistemleri"),
                     ("#/referans-verileri", "#/ana-veriler/konumlar")):
        page.goto(base_url + "/" + old)
        playwright.expect(page).to_have_url(base_url + "/" + new)
        playwright.expect(page.locator("#subnav a[data-route=ana-veriler]")).to_have_attribute("aria-current", "page")
    playwright.expect(page.locator("#tab-cmn_location")).to_have_attribute("aria-selected", "true")
    # Veri modeli'nde değer listeleri sekmesi yok; yeni yere bağlantı var
    page.goto(base_url + "/#/veri-modeli")
    page.wait_for_selector("#modelStats")
    playwright.expect(page.locator("#tab-degerler")).to_have_count(0)
    playwright.expect(page.locator("#modelChoicesMoved a")).to_have_attribute("href", "#/ana-veriler/secim-listeleri")
    # Yardım alt sekmenin kılavuz konusuna gider
    page.goto(base_url + "/#/ana-veriler/isletim-sistemleri")
    page.wait_for_selector("#osSummary")
    page.click("#helpOpen")
    playwright.expect(page.locator("#helpGuideLink")).to_have_attribute("href", "#/kilavuz/isletim-sistemleri")


def test_role_start_and_palette_actions(page, base_url):
    """X1: Ana sayfanın başında rolünüze göre kısayollar (demoda Konfigürasyon yöneticisi); Ctrl+K yönetim görevlerini
    de arar ve yetki gerektirmeyen görev sayfayı açar."""
    page.goto(base_url + "/#/genel-bakis")
    page.wait_for_selector("#startShortcuts")
    playwright.expect(page.locator("#startRoles")).to_contain_text("Konfigürasyon yöneticisi")
    playwright.expect(page.locator("#startShortcuts a strong")).to_have_text(
        ["CMDB sağlığı", "Taban çizgileri", "Ana veriler", "Kural merkezi", "Yönetim paneli"])
    # Demoda platformun durumu açık (kimlik yok)
    playwright.expect(page.locator("#overviewStats")).to_be_visible()
    page.locator("#startShortcuts a[data-id=ana-veriler]").focus()
    page.keyboard.press("Enter")
    playwright.expect(page).to_have_url(base_url + "/#/ana-veriler")
    # Ctrl+K: "ilişki haritası" sayfası ve aynı adlı eylem; yetki isteyen eylem (demo: yetki yok) görünmez
    page.keyboard.press("Control+k")
    page.fill("#paletteInput", "ilişki haritası")
    options = page.locator("#paletteList [role=option]")
    playwright.expect(options.filter(has_text="Eylem").first).to_contain_text("İlişki haritasını görüntüle")
    page.fill("#paletteInput", "ilişki ekle")
    playwright.expect(page.locator("#paletteList")).to_contain_text("Sonuç yok")
    page.fill("#paletteInput", "veri modelini incele")
    playwright.expect(options.first).to_contain_text("Veri modelini incele")
    page.keyboard.press("Enter")
    playwright.expect(page).to_have_url(base_url + "/#/veri-modeli")

