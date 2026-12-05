"""Tarayıcı testi — API modu: gerçek uvicorn + FastAPI + PostgreSQL (evren_app_api rolü), dev oturumu.

Gerekenler: göç + tohum + demo verisi yüklü veritabanı (tools/load_demo_pg.py) ve ``EVREN_TEST_PG=1``.
Konsol hatası veya CSP ihlali testi başarısız kılar.
"""
from __future__ import annotations

import os
import re
import socket
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "packages/evren-core/src", REPO / "services/api", REPO / "services/reconciler", REPO / "services/api/tests",
          REPO / "services/governance"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if not os.environ.get("EVREN_TEST_PG"):
    pytest.skip("EVREN_TEST_PG tanımlı değil", allow_module_level=True)
playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
uvicorn = pytest.importorskip("uvicorn")

from evren_api import create_app  # noqa: E402
from evren_api.config import Settings  # noqa: E402

SHOTS = os.environ.get("EVREN_SHOTS")


#: Sunucudaki uygulama (sınamada metadata'yı geçici değiştirmek için; M1.5)
APP: dict[str, Any] = {}


@pytest.fixture(scope="module")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    roles = ("evren_reader,evren_match_reviewer,evren_cmdb_editor,evren_data_steward,evren_schema_designer,"
             "evren_security_reader,evren_ci_owner")
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": roles,
                                  "EVREN_DEV_USER": "arayuz-testi", "EVREN_DEV_NAME": "Arayüz Testi",
                                  "EVREN_DB_POOL_SIZE": "4"})
    APP["app"] = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(APP["app"], host="127.0.0.1", port=port, log_level="warning"))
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


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.expected_console = []  # test, beklediği HTTP hatasının tarayıcı iletisini burada açıkça belirtir
    yield pg
    context.close()
    problems = [m for m in problems if not any(e in m for e in pg.expected_console)]
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"


def shot(pg, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=False, timeout=20000)


def test_overview_in_api_mode_shows_identity_and_synthetic_flag(page, base_url):
    page.goto(base_url + "/")
    page.wait_for_selector("#overviewStats")
    page.wait_for_selector("body[data-mode=api]")
    assert page.locator(".identity strong").inner_text() == "Arayüz Testi"
    assert "Eşleştirme analisti" in page.locator(".identity span").inner_text()
    assert page.locator(".demo-flag").is_visible()  # veritabanındaki veri sentetik (load_demo_pg)
    # Uzlaştırıcı şeridi (göç 0009; Q3) yalnız insan kararları uygulanmıyorsa ya da uygulanamadıysa görünür
    worker = page.evaluate("async () => (await (await fetch('/api/v1/summary')).json()).worker")
    if worker["state"] != "ok" and worker["pending"]["total"]:
        expect(page.locator("#workerStatus")).to_contain_text("İnsan kararları henüz uygulanmadı")
        expect(page.locator("#workerStatus a")).to_have_attribute("href", "#/sistem-durumu")
    elif not worker["failed"]:
        expect(page.locator("#workerStatus")).to_have_count(0)
    shot(page, "api_overview")


def test_overview_shows_each_count_once(page, base_url):
    """Q3: kuyruk sayısı tek yerde. Karar verebilen kişi (bu oturum Eşleştirme analisti) onu "Size düşen işler"de görür;
    özet bandı ve "Karar bekleyenler" yinelemez. Karantina kaynak sağlığında; ayrı kartı yok."""
    page.goto(base_url + "/")
    page.wait_for_selector("#overviewStats")
    hero = page.locator(".hero")
    expect(hero).to_contain_text("konfigürasyon öğesi")
    expect(hero).not_to_contain_text("insan kararı bekliyor")
    expect(hero.locator("a.btn").first).to_have_attribute("href", "#/veri-akisi")
    stats = page.locator("#overviewStats")
    expect(stats).not_to_contain_text("İnceleme bekleyen eşleşme")
    expect(stats).not_to_contain_text("Kimliği yetersiz kayıt")
    expect(stats).not_to_contain_text("Karantinadaki çalışma")
    expect(stats).to_contain_text("Yetkisiz kaynak denemesi")
    queue = page.evaluate("""async () => (await (await fetch('/api/v1/admin/attention')).json()).items
                               .filter(i => i.id === 'queue').map(i => i.count)""")
    if queue:
        todo = page.locator("#startTodo a[data-id=queue]")
        expect(todo).to_have_count(1)
        expect(todo.locator(".todo-count")).to_have_text(str(queue[0]))


def test_ci_search_detail_and_history_come_from_api(page, base_url):
    page.goto(base_url + "/#/ci")
    page.wait_for_selector("#ciCount")
    page.fill("#ciSearch", "ist-db-01")
    # Sıkı CSP ('unsafe-eval' yok) metin ifadesiyle beklemeyi de engeller; yerleşik beklemeler kullanılır.
    # İki SN mükerrer kaydı + aynı adlı VM örneği (ad araması)
    expect(page.locator("#ciCount")).to_have_text(re.compile(r"^[2-9] kayıt"))
    assert all("ist-db-01" in t.lower() for t in page.locator("#view tbody tr .cell-primary").all_inner_texts())
    page.locator("#view tbody tr").first.click()
    page.wait_for_selector("#detail.open")
    page.wait_for_selector("#ciHistory li")
    assert "→" in page.locator("#ciHistory li").first.inner_text()
    assert page.locator("#detailContent details.attr").count() > 5
    shot(page, "api_ci_detail")


def test_palette_global_search_folds_turkish_case_and_opens_ci(page, base_url):
    """Ctrl+K → /api/v1/search (bu testte OpenSearch yok: PostgreSQL yedeği, Türkçe katlama)."""
    page.goto(base_url + "/")
    page.wait_for_selector("#overviewStats")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#paletteInput")
    page.fill("#paletteInput", "İST-DB-01")
    option = page.locator("#paletteList [role=option]").filter(has_text="ist-db-01").first
    expect(option).to_be_visible()
    assert page.locator("#paletteList .pal-group").first.text_content() == "Konfigürasyon öğeleri"
    page.keyboard.press("Enter")
    page.wait_for_selector("#detail.open")
    assert "ist-db-01" in page.locator("#detailContent").inner_text().lower()


def test_queue_decision_is_persisted(page, base_url):
    from scenarios import make_review_item  # API testleriyle aynı kendi kendine yeterli senaryo

    item, target, _key = make_review_item()
    page.goto(base_url + f"/#/kuyruk/{item}")
    page.wait_for_selector("#detail.open")
    page.fill("#decisionNote", "Seri numarası doğrulandı")
    page.check(f"input[name=cand][value='{target}']")
    page.click("#mergeBtn")
    page.wait_for_selector("#toast.show")
    assert "Birleştirildi" in page.locator("#toast").inner_text()
    # Sayfa yeniden yüklense de karar kalıcıdır
    page.goto(base_url + "/#/kuyruk")
    page.wait_for_selector("#tab-decided")
    page.click("#tab-decided")
    expect(page.locator("#tab-decided")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#view tbody")).to_contain_text("Birleştirildi")
    shot(page, "api_queue_decided")


def test_ci_panel_tells_suspended_source(page, base_url):
    """Q2 (ADR-0111): çelişen bağ askıya alınınca CI paneli tek cümleyle söyler ve kuyruğa götürür."""
    from scenarios import make_suspended_item

    _, ci, _ = make_suspended_item()
    page.goto(base_url + f"/#/ci/{ci}")
    note = page.locator("#detail.open #ciSuspended")
    expect(note).to_contain_text("BMC kaydının bağı askıya alındı (seri numarası çelişkisi)")
    note.get_by_role("link", name="Eşleştirme kuyruğunda karar verin").press("Enter")
    page.wait_for_url("**/#/kuyruk")


def test_split_from_ci_panel_end_to_end(page, base_url):
    """Yanlış birleştirmeyi CI panelinden ayırma: etkilenecek değerler önceden gösterilir, istek kalıcıdır,
    uzlaştırıcı uyguladıktan sonra kayıt yeni CI'dadır."""
    from scenarios import apply_pending_splits, make_wrong_merge

    ci, links, tag = make_wrong_merge()
    page.goto(base_url + f"/#/ci/{ci}")
    page.wait_for_selector("#detail.open #ciLinks")
    button = page.locator(f"button[data-split='{links['vCenter']}']")
    assert page.locator("button[data-split]").count() == 2
    # Klavye: Enter ile açılır, Esc ile kapanır, odak düğmeye döner
    button.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#splitNote")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator(".dialog")).to_have_count(0)
    expect(button).to_be_focused()
    assert page.locator("#detail.open").count() == 1  # Esc yalnızca pencereyi kapatır
    button.click()
    expect(page.locator(".dialog .notice")).to_contain_text("temizlenir")
    page.fill("#splitNote", "Seri numarası başka sunucuya ait")
    shot(page, "api_split_dialog")
    page.click("#splitConfirm")
    expect(page.locator("#toast")).to_contain_text("Ayırma isteği kaydedildi")
    expect(page.locator("#ciLinks")).to_contain_text("Ayırma bekliyor")
    expect(page.locator("#ciSplits")).to_contain_text("Uygulanmayı bekliyor")
    shot(page, "api_split_pending")

    [new] = apply_pending_splits()
    page.reload()
    page.wait_for_selector("#detail.open #ciSplits")
    expect(page.locator("#ciSplits")).to_contain_text("Uygulandı")
    assert page.locator("button[data-split]").count() == 0  # tek kaynak kaldı
    page.click("#ciSplits a")
    expect(page.locator("#detailTitle")).to_have_text(f"wm-{tag}")
    assert page.url.endswith(f"#/ci/{new}")
    expect(page.locator("#ciLinks")).to_contain_text("Ayrıldı (insan kararı)")
    shot(page, "api_split_applied")


def test_duplicate_merge_from_ci_panel_and_undo_with_keyboard(page, base_url, browser):
    """Mükerrer CI giderme (D1.2b): olası mükerrerden birleştirme önizlemesi (önerilen ana CI gerekçesiyle, insan
    değiştirebilir), kısa gerekçe reddi, uzlaştırıcı uygular, mükerrerde şerit ve geçmiş; geri alma; mobilde taşma yok."""
    from scenarios import apply_pending_merges, make_duplicate_pair

    main, dup, tag = make_duplicate_pair()
    page.goto(base_url + f"/#/ci/{dup}")
    page.wait_for_selector("#detail.open #ciDuplicates")
    expect(page.locator("#ciDuplicates")).to_contain_text("Aynı dış kimlik")
    button = page.locator(f"button[data-merge='{main}']")
    button.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#mergeNote")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator(".dialog")).to_have_count(0)
    expect(button).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#mergeEffects")).to_contain_text(f"1 kaynak kaydı dp-{tag} CI'ına taşınır")
    expect(page.locator(f"#mergeMain input[value='{main}']")).to_be_checked()
    expect(page.locator("#mergeMain")).to_contain_text("Önerilen: En eski oluşturulan CI")
    # İnsan öneriyi değiştirebilir (klavyeyle); önizleme yeni ana CI'a göre yenilenir, odak seçimde kalır
    page.locator(f"#mergeMain input[value='{main}']").focus()
    page.keyboard.press("ArrowDown")
    expect(page.locator("#mergeEffects")).to_contain_text("CI'ına taşınır")
    expect(page.locator("#mergeEffects")).to_contain_text(f"dp-{tag} emekliye ayrılır")
    expect(page.locator(f"#mergeMain input[value='{dup}']")).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(page.locator("#mergeEffects")).to_contain_text(f"dp-{tag}-eski emekliye ayrılır")
    page.fill("#mergeNote", "kısa")
    page.locator("#mergeNote").press("Enter")
    expect(page.locator("#mergeNote")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#toast")).to_contain_text("en az 10 karakter")
    page.fill("#mergeNote", "Aynı sunucu; vCenter eski adla ikinci kayıt açmış")
    expect(page.locator("#mergeNote")).not_to_have_attribute("aria-invalid", "true")  # geçerli gerekçe işareti kaldırır
    expect(page.locator("#mergePreview")).not_to_contain_text("null")  # boş bölümler yazı olarak eklenmez
    shot(page, "api_merge_dialog")
    page.locator("#mergeNote").press("Enter")
    expect(page.locator("#toast")).to_contain_text("Birleştirme isteği kaydedildi")
    assert apply_pending_merges() == ["merge"]
    expect(page.locator("#toast")).to_contain_text("emekliye ayrıldı", timeout=15000)
    expect(page.locator("#ciMergedBanner")).to_contain_text("Mükerrer kayıt")
    expect(page.locator("#ciMergedBanner a")).to_have_text(f"dp-{tag}")
    expect(page.locator("#ciMerges")).to_contain_text("Uygulandı")
    shot(page, "api_merge_applied")

    page.locator("#mergeUndoBanner").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#undoNote")).to_be_focused()
    page.keyboard.type("İki ayrı sunucu çıktı, seri farklı")
    page.keyboard.press("Enter")
    expect(page.locator("#toast")).to_contain_text("Geri alma isteği kaydedildi")
    assert apply_pending_merges() == ["unmerge"]
    expect(page.locator("#ciMergedBanner")).to_have_count(0, timeout=15000)
    expect(page.locator("#ciMerges")).to_contain_text("Geri alındı")
    expect(page.locator("#ciLinks")).to_contain_text("vCenter")

    # Geri alma mükerrerin kimlik profilini kendi kaynak kayıtlarından kurar; senaryonun elle eklediği ortak anahtar
    # dönmez. Mobil denetim yeni bir çiftle yapılır.
    main2, dup2, _ = make_duplicate_pair()
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(base_url + f"/#/ci/{main2}")
    pg.wait_for_selector(f"#detail.open button[data-merge='{dup2}']")
    pg.locator(f"button[data-merge='{dup2}']").click()
    pg.wait_for_selector("#mergeEffects")
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    assert pg.evaluate("document.querySelector('.dialog').scrollWidth - document.querySelector('.dialog').clientWidth") <= 1
    context.close()


def test_manual_edit_from_ci_panel(page, base_url):
    """Elle düzenleme: yalnızca değişen alanlar gönderilir; uzlaştırıcı uyguladıktan sonra değer Manual kaynaklıdır."""
    from scenarios import apply_pending_edits, make_ci

    ci, name = make_ci()
    page.goto(base_url + f"/#/ci/{ci}")
    page.wait_for_selector("#detail.open #ciEdit")
    page.click("#ciEdit")
    expect(page.locator(".dialog legend").first).to_have_text("Yönetişim alanları")
    page.click("#editSave")  # hiçbir şey değişmedi: istek gönderilmez
    expect(page.locator("#toast")).to_have_text("Değişiklik yok.")
    page.select_option("#edit-used_for", "Production")
    group = page.locator("#edit-support_group option").nth(1)
    expect(group).to_be_attached()
    page.select_option("#edit-support_group", index=1)
    page.fill("#editNote", "Sahiplik devri")
    shot(page, "api_edit_dialog")
    page.click("#editSave")
    expect(page.locator("#toast")).to_contain_text("Düzenleme kaydedildi")
    expect(page.locator("#ciEdits")).to_contain_text("Uygulanmayı bekliyor")

    # Veritabanında önceki sınamaların bekleyen düzenlemeleri de olabilir: bu CI'ınki uygulananlar arasında olmalı
    assert "2 alan uygulandı" in apply_pending_edits()
    page.reload()
    page.wait_for_selector("#detail.open #ciEdits")
    expect(page.locator("#ciEdits")).to_contain_text("Kullanım amacı: uygulandı")
    used_for = page.locator("details.attr", has_text="Kullanım amacı")
    expect(used_for.locator(".src")).to_have_text("Manual")
    assert name in page.locator("#detailTitle").inner_text()
    shot(page, "api_edit_applied")


def test_shadow_report_and_evidence_snapshot(page, base_url):
    """Gölge mod raporu: kesin değil uyarısı, mükerrer önerisi, kapsam sekmeleri (klavye), kanıt kaydı ve indirme."""
    page.goto(base_url + "/#/golge-mod")
    page.wait_for_selector("#shadowStats")
    expect(page.locator("#shadowStatus")).to_contain_text("Kesin değil")
    expect(page.locator("#shadowStatus")).to_contain_text("NNMi")
    expect(page.locator("#shadowDuplicates")).to_contain_text("ist-db-01")
    expect(page.locator("#shadowDuplicates")).to_contain_text("emekliye ayırma adayı")
    # Değer farkları: yalnız yazım farkları varsayılan olarak gizli
    real_rows = page.locator("table[aria-label='Değer farkı örnekleri'] tbody tr").count()
    page.check("#driftCosmetic")
    assert page.locator("table[aria-label='Değer farkı örnekleri'] tbody tr").count() > real_rows
    page.focus("#tab-not_in_itsm")
    page.keyboard.press("Enter")
    expect(page.locator("#tab-not_in_itsm")).to_have_attribute("aria-selected", "true")
    expect(page.locator("table[aria-label=\"Keşifte olup mevcut CMDB'de olmayan CI'lar\"]")).to_be_visible()
    page.fill("#snapshotNote", "Tarayıcı testi")
    page.click("#snapshotCreate")
    expect(page.locator("#toast")).to_contain_text("değiştirilemez kanıt")
    first = page.locator("#shadowSnapshots li").first
    expect(first).to_contain_text("Tarayıcı testi")
    expect(first).to_contain_text("Kesin değil")
    href = first.locator("a").get_attribute("href")
    assert href.startswith("/api/v1/reports/shadow/snapshots/")
    shot(page, "api_shadow_report")


def test_shadow_report_mobile_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(base_url + "/#/golge-mod")
    pg.wait_for_selector("#shadowStats")
    pg.wait_for_timeout(150)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    context.close()


def test_change_set_draft_submit_then_other_person_approves_and_publishes(page, base_url):
    """Şema değişiklik seti: arayüzde hazırla ve gönder; onay ve yayın başka bir kişi (görevler ayrılığı)."""
    import uuid

    from conftest import CSRF, make_client

    element = f"u_ui_{uuid.uuid4().hex[:6]}"
    page.goto(base_url + "/#/sema")
    page.wait_for_selector("#csNew")
    page.click("#csNew")
    page.fill("#csName", "Arayüz testi alanı")
    row = page.locator(".op-row").first
    row.locator("select").nth(1).select_option("cmdb_ci_server")  # sınıf
    row.locator("input[type=text]").nth(0).fill(element)
    row.locator("input[type=text]").nth(1).fill("Arayüz testi")
    shot(page, "api_changeset_dialog")
    page.click("#csSave")
    page.wait_for_selector("#detail.open #csChanges")
    expect(page.locator("#csChanges")).to_contain_text(element)
    page.click("#cs-submit")
    expect(page.locator("#detail")).to_contain_text("Onay bekliyor")
    expect(page.locator("#csImpact")).to_contain_text("DDL yok")
    assert page.locator("#cs-approve").count() == 0  # hazırlayan onaylayamaz
    set_id = page.url.rsplit("/", 1)[1]

    with make_client(("evren_reader", "evren_schema_approver"), "arayuz-onayci") as approver:
        assert approver.post(f"/api/v1/schema/change-sets/{set_id}/approve", json={}, headers=CSRF).status_code == 200
        assert approver.post(f"/api/v1/schema/change-sets/{set_id}/publish", headers=CSRF).status_code == 200
    page.reload()
    page.wait_for_selector("#detail.open #csDownload")
    expect(page.locator("#detail")).to_contain_text("Yayınlandı")
    expect(page.locator("#detail")).to_contain_text("metadata/changes/")
    assert page.locator("#csDownload").get_attribute("href").endswith(f"/{set_id}/artifact")
    shot(page, "api_changeset_published")


def test_data_model_counts_from_db_and_add_field_opens_preset_change_set(page, base_url):
    """U4.4: Veri Modeli API modunda canlı metadata + veritabanı CI sayıları; "Bu sınıfa alan ekle" değişiklik
    setini sınıf seçili açar ve kayıttan sonra sete gider."""
    import uuid

    page.goto(base_url + "/#/veri-modeli")
    page.wait_for_selector("#modelStats")
    linux = page.locator("#view tbody tr[data-id='cmdb_ci_linux_server'] td").nth(3).inner_text()
    assert int(linux.split()[0]) > 0  # demo envanteri veritabanında
    assert page.locator("text=Demo modu").count() == 0
    page.goto(base_url + "/#/veri-modeli/cmdb_ci_rack")
    page.wait_for_selector("#detail.open #modelAddField")
    page.click("#modelAddField")
    # U8.7: alan sihirbazı sınıf seçili olarak alan adımında açılır
    expect(page.locator("#wizStepTitle")).to_have_text("2. Alanlar")
    expect(page.locator("#wf0-label")).to_be_focused()
    element = f"u_oda_{uuid.uuid4().hex[:6]}"
    page.keyboard.type("Oda")
    expect(page.locator("#wf0-name")).to_have_value("u_oda")
    page.fill("#wf0-name", element)
    page.click("#wizNext")
    expect(page.locator("#wizValid")).to_contain_text("Doğrulandı")
    expect(page.locator("#wizChanges")).to_contain_text(f"cmdb_ci_rack.{element}")
    page.fill("#wizSetName", "Kabin odası alanı")
    page.click("#wizNext")
    page.wait_for_url(re.compile(r".*#/sema/[0-9a-f]{32}$"))  # sıkı CSP: metin değerlendiren bekleme kullanılmaz
    page.wait_for_selector("#detail.open #csChanges")
    expect(page.locator("#csChanges")).to_contain_text(element)
    shot(page, "api_model_change_set")


def test_source_detail_shows_connector_credentials_without_secret(page, base_url):
    """U5.3 (0018): Veri sorumlusu kaynak ayrıntısında bağlayıcı kimliklerini görür; belirteç yalnızca son 4 karakter."""
    import uuid as _uuid

    import psycopg

    from evren_core.credentials import new_token, token_hint, token_sha256

    token = new_token()
    name = f"webtest-{_uuid.uuid4().hex[:8]}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ingest.connector_credential (name, data_source, token_sha256, token_hint, created_by,
                            expires_at) VALUES (%s, 'Zabbix', %s, %s, 'arayuz-testi', now() + interval '7 days')""",
                     (name, token_sha256(token), token_hint(token)))
    try:
        page.goto(base_url + "/#/kaynaklar/Zabbix")
        page.wait_for_selector("#detail.open")
        section = page.locator("table[aria-label='Bağlayıcı kimlikleri']")
        expect(section).to_contain_text(name)
        expect(section).to_contain_text("Etkin")
        text = page.locator("#detailContent").inner_text()
        assert token not in text and f"…{token_hint(token)}" in text
        assert "Mod" in page.locator("table[aria-label='Çalışma geçmişi'] thead").text_content()
        shot(page, "web_api_source_credentials")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM ingest.connector_credential WHERE name = %s", (name,))


def test_connector_admin_runs_cancels_and_issues_token_once_with_keyboard(page, base_url):
    """U5.3b (ADR-0021): Veri sorumlusu "Şimdi çalıştır" ile istek açar ve iptal eder; kimlik verir, belirteci bir kez
    görür (pencere kapanınca sayfada kalmaz, veritabanında yalnızca özeti), sonra kimliği iptal eder. Klavyeyle."""
    import uuid as _uuid

    import psycopg

    from evren_core.credentials import token_sha256

    runner, inst = "webtest-runner:1", f"webtest-zbx-{_uuid.uuid4().hex[:6]}"
    cred = f"webtest-{_uuid.uuid4().hex[:8]}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind)
                        VALUES (%s, now(), now(), 600, 'connector')
                        ON CONFLICT (worker_id) DO UPDATE SET seen_at = now(), stopped_at = NULL""", (runner,))
        conn.execute("""INSERT INTO ingest.connector_instance (name, connector, data_source, schedule, schedule_tz,
                            next_run_at, max_runtime_minutes, runner_id, seen_at)
                        VALUES (%s, 'zabbix', 'Zabbix', '15 */2 * * *', 'Europe/Istanbul', now() + interval '1 hour',
                                120, %s, now())""", (inst, runner))
    try:
        page.goto(base_url + "/#/kaynaklar/Zabbix")
        page.wait_for_selector("#detail.open")
        instances = page.locator("table[aria-label='Bağlayıcı örnekleri']")
        expect(instances).to_contain_text(inst)
        expect(instances).to_contain_text("Hazır")
        page.locator(f"button[data-run='{inst}']").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#runMode")).to_be_focused()
        page.locator("#runNote").fill("arayüz testi")
        page.locator("#runNote").press("Enter")  # form gönderimi
        requests = page.locator("table[aria-label='Çalıştırma istekleri']")
        expect(requests).to_contain_text("Bekliyor")
        expect(instances).to_contain_text("Çalışma sürüyor")
        shot(page, "web_api_connector_run_request")
        page.locator("button[data-cancel]").first.focus()
        page.keyboard.press("Enter")
        expect(requests.locator("tr", has_text=inst).first).to_contain_text("İptal edildi")

        # C1.9c: arşivi yazılmış geçmiş çalışma kaynağa bağlanmadan yeniden işlenir (dosya yolu girilmez)
        archived = _uuid.uuid4()
        with psycopg.connect(autocommit=True) as conn:
            rid = conn.execute("""INSERT INTO ingest.connector_run_request (instance, data_source, mode, requested_by)
                                  VALUES (%s, 'Zabbix', 'snapshot', 'webtest') RETURNING id""", (inst,)).fetchone()[0]
            conn.execute("""UPDATE ingest.connector_run_request SET status = 'running', claimed_by = %s, run_id = %s,
                                   started_at = now() WHERE id = %s""", (runner, archived, rid))
            conn.execute("""UPDATE ingest.connector_run_request SET status = 'succeeded', finished_at = now(),
                                   summary = '{"sent": 5, "fetched": 5, "archive": {"records": 5, "segments": 1,
                                              "completed": true}}' WHERE id = %s""", (rid,))
        page.locator("#requestsRefresh").click()
        expect(requests).to_contain_text("arşiv: 5 kayıt")
        page.locator(f"button[data-rerun='{archived}']").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#rerunNote")).to_be_focused()
        expect(page.locator(".overlay")).to_contain_text("Kaynağa bağlanılmaz")
        page.keyboard.type("eşleme düzeltmesi")
        page.keyboard.press("Enter")
        expect(requests.locator("tr", has_text="arşivden yeniden işleme")).to_contain_text("Bekliyor")
        with psycopg.connect(autocommit=True) as conn:
            assert conn.execute("""SELECT from_archive_run FROM ingest.connector_run_request
                                    WHERE instance = %s AND status = 'pending'""", (inst,)).fetchone()[0] == archived
            conn.execute("""UPDATE ingest.connector_run_request SET status = 'cancelled', finished_at = now()
                             WHERE instance = %s AND status = 'pending'""", (inst,))

        page.locator("#credIssue").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#credName")).to_be_focused()
        page.keyboard.type(cred)
        page.keyboard.press("Enter")
        field = page.locator("#tokenValue")
        expect(field).to_be_visible()
        token = field.input_value()
        assert len(token) > 20
        expect(page.locator("#tokenCopy")).to_be_focused()
        shot(page, "web_api_connector_token_once")
        with psycopg.connect(autocommit=True) as conn:
            assert conn.execute("SELECT token_sha256 FROM ingest.connector_credential WHERE name = %s",
                                (cred,)).fetchone()[0] == token_sha256(token)
        page.keyboard.press("Escape")
        expect(field).to_have_count(0)
        creds = page.locator("table[aria-label='Bağlayıcı kimlikleri']")
        expect(creds).to_contain_text(cred)
        assert token not in page.content()
        page.locator(f"button[data-revoke='{cred}']").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#revokeGo")).to_be_focused()
        page.keyboard.press("Enter")
        row = creds.locator("tr", has_text=cred)
        expect(row).to_contain_text("İptal edildi")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM ingest.connector_run_request WHERE instance = %s", (inst,))
            conn.execute("DELETE FROM ingest.connector_instance WHERE name = %s", (inst,))
            conn.execute("DELETE FROM ingest.worker_heartbeat WHERE worker_id = %s", (runner,))
            conn.execute("DELETE FROM ingest.connector_credential WHERE name = %s", (cred,))


def test_security_reader_sees_restricted_posture_with_notice(page, base_url):
    """ADR-0023: Güvenlik okuyucu CI ayrıntısında kısıtlı duruş bölümünü görür (uyarı notuyla); görüntüleme denetimde."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        ci = conn.execute("""SELECT ci.sys_id FROM cmdb.cmdb_ci ci WHERE NOT EXISTS (SELECT 1 FROM
                               cmdb.ci_security_posture p WHERE p.ci_sys_id = ci.sys_id) ORDER BY ci.sys_id LIMIT 1""").fetchone()[0]
        conn.execute("""INSERT INTO cmdb.ci_security_posture (ci_sys_id, data_source, protection_status, health_status,
                                                             exposure_level, risk_score, observed_at)
                        VALUES (%s, 'Defender', 'Onboarded', 'Active', 'High', 'Low', now())""", (ci,))
    try:
        page.goto(base_url + f"/#/ci/{ci}")
        page.wait_for_selector("#detail.open")
        box = page.locator("#detailContent")
        expect(box).to_contain_text("Güvenlik duruşu (kısıtlı)")
        expect(box).to_contain_text("Kısıtlı bilgi.")
        expect(box).to_contain_text("Yüksek")
        shot(page, "web_api_ci_security_posture")
        with psycopg.connect(autocommit=True) as conn:
            assert conn.execute("""SELECT count(*) FROM audit.security_event WHERE action = 'restricted_read'
                                    AND resource = %s""", (f"cmdb_ci:{ci}",)).fetchone()[0] >= 1
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM cmdb.ci_security_posture WHERE ci_sys_id = %s", (ci,))


def test_unauthorized_change_review_with_keyboard(page, base_url):
    """ADR-0025: CI ayrıntısında gözlenen değişiklik ve değişiklik kaydı görünür; Veri sorumlusu yetkisiz değişikliği
    klavyeyle "İncelendi" ve gerekçeli "Yanlış alarm" olarak işaretler, sonra yeniden açar. Karar denetim izinde."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        # Başka sınamaların anomalisi ya da gözlemi olmayan bir sunucu (düğmeler ve durum yalnız bu sınamanın kaydına ait)
        ci = conn.execute("""SELECT c.sys_id FROM cmdb.cmdb_ci c
                              WHERE c.sys_class_name IN ('cmdb_ci_linux_server', 'cmdb_ci_win_server', 'cmdb_ci_esx_server',
                                                         'cmdb_ci_server')
                                AND NOT EXISTS (SELECT 1 FROM insight.anomaly a WHERE a.ci_sys_id = c.sys_id)
                                AND NOT EXISTS (SELECT 1 FROM insight.config_change x WHERE x.ci_sys_id = c.sys_id)
                              ORDER BY c.sys_id DESC LIMIT 1""").fetchone()[0]
        anomaly = conn.execute(
            """INSERT INTO insight.anomaly (kind, severity, ci_sys_id, data_source, window_start, window_end,
                                            explanation)
               VALUES ('unauthorized_change', 'high', %s, 'BMC', now() - interval '6 hours', now(),
                       'webtest: RAM değişti') RETURNING sys_id""", (ci,)).fetchone()[0]
        conn.execute("""INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                            data_source, observed_from, observed_at, verdict, anomaly_sys_id, detail)
                        VALUES (%s, 'cmdb_ci_server', 'ram', '8192', '16384', 'BMC', now() - interval '6 hours', now(),
                                'unauthorized', %s, '{"explanation": "kapsayan onaylı değişiklik kaydı yok"}')""",
                     (ci, anomaly))
    try:
        page.goto(base_url + f"/#/ci/{ci}")
        page.wait_for_selector("#ciAnomalies")
        box = page.locator("#detailContent")
        expect(box).to_contain_text("Değişiklik denetimi")
        expect(box).to_contain_text("Onaysız değişiklik.")
        expect(page.locator("#ciObservations")).to_contain_text("RAM (MB)")
        status = page.locator("#ciAnomalies .pills").first  # durum etiketi (düğme etiketleri değil)
        expect(status).to_contain_text("Açık")
        page.locator("#ciAnomalies button[data-review='acknowledged']").focus()
        page.keyboard.press("Enter")
        expect(status).to_contain_text("İncelendi")
        expect(page.locator("#ciAnomalies")).to_be_focused()  # karar sonrası odak sonuçta, panelin başında değil
        page.locator("#ciAnomalies button[data-review='false_positive']").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#reviewNote")).to_be_focused()
        page.keyboard.press("Enter")  # gerekçesiz gönderilemez
        expect(page.locator("#reviewNote")).to_have_attribute("aria-invalid", "true")
        page.locator("#reviewNote").fill("Değişiklik başka bir sistemde kayıtlı (webtest)")
        page.keyboard.press("Enter")
        expect(status).to_contain_text("Yanlış alarm")
        expect(page.locator("#ciAnomalies")).to_contain_text("Gerekçe: Değişiklik başka bir sistemde kayıtlı")
        expect(box).not_to_contain_text("Onaysız değişiklik.")
        expect(page.locator("#ciObservations")).to_contain_text("Karar: Yanlış alarm")
        shot(page, "web_api_unauthorized_change_review")
        page.locator("#ciAnomalies button[data-review='open']").focus()
        page.keyboard.press("Enter")
        expect(status).to_contain_text("Açık")
        with psycopg.connect(autocommit=True) as conn:
            decisions = conn.execute("""SELECT detail->>'to' FROM audit.security_event WHERE action = 'anomaly_review'
                                         AND resource = %s ORDER BY id""", (f"anomaly:{anomaly}",)).fetchall()
            assert [d[0] for d in decisions] == ["acknowledged", "false_positive", "open"]
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM insight.config_change WHERE anomaly_sys_id = %s", (anomaly,))
            conn.execute("DELETE FROM insight.anomaly WHERE sys_id = %s", (anomaly,))


def test_create_ci_with_identity_check_using_keyboard(page, base_url):
    """U6.1 (ADR-0026): "Yeni CI" penceresi; uzlaştırıcı kimlik çözümlemesinden geçirir. Yeni CI açılır ve panelde
    görünür; aynı seriyle ikinci istek açılmaz (var olan CI gösterilir); aynı adlı sanal makine için gerekçeli karar."""
    import uuid as _uuid

    from scenarios import apply_pending_creates

    tag = _uuid.uuid4().hex[:8]
    stop = threading.Event()

    def worker():  # üretimde sürekli çalışan uzlaştırıcı
        while not stop.is_set():
            apply_pending_creates()
            stop.wait(0.3)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        page.goto(base_url + "/#/ci")
        page.wait_for_selector("#ciCount")
        page.locator("#ciCreate").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#createClass")).to_be_focused()
        expect(page.locator("#createClass")).to_have_value("cmdb_ci_linux_server")
        page.wait_for_selector("#edit-name")
        page.fill("#edit-name", f"web-elle-{tag}")
        page.fill("#edit-serial_number", f"WEBELLE{tag.upper()}")
        shot(page, "web_api_create_dialog")
        page.locator("#edit-name").press("Enter")  # örtük form gönderimi
        expect(page.locator("#toast")).to_contain_text(f"CI açıldı: web-elle-{tag}")
        expect(page.locator("#detailTitle")).to_have_text(f"web-elle-{tag}")
        expect(page.locator("#ciLinks")).to_contain_text("Manual")
        created = page.evaluate("location.hash").split("/")[-1]

        # aynı seri: yeni CI açılmaz, var olan gösterilir. Esc önce açık pencereyi kapatır; pencere kapanınca panel kapanır
        expect(page.locator(".overlay")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(page.locator("#detail")).not_to_have_class(re.compile(r"\bopen\b"))
        page.locator("#ciCreate").click()
        page.wait_for_selector("#edit-name")
        page.fill("#edit-name", f"baska-{tag}")
        page.fill("#edit-serial_number", f"WEBELLE{tag.upper()}")
        page.click("#createSave")
        result = page.locator("#createResult")
        expect(result).to_contain_text("Bu CI zaten var.")
        expect(result).to_contain_text(f"web-elle-{tag}")
        result.locator("a").click()
        expect(page.locator(".dialog")).to_have_count(0)
        # Panel eşzamansız açılır; kapalı panelin başlığı önceki CI'dan kalır. Önce gerçekten açılmasını bekle
        # (yoksa Esc açılmadan basılır, panel sonra açılıp "Yeni CI…" düğmesini örter: 28–29.11.2026 kararsızlığı)
        expect(page.locator("#detail")).to_have_class(re.compile(r"\bopen\b"))
        expect(page.locator("#detailTitle")).to_have_text(f"web-elle-{tag}")
        assert page.evaluate("location.hash").endswith(created)

        # sanal makine (ad kuralı yok): aynı ad karar ister; gerekçesiz zorlanamaz, gerekçeyle açılır
        for attempt in range(2):
            page.keyboard.press("Escape")
            expect(page.locator(".dialog")).to_have_count(0)
            expect(page.locator("#detail")).not_to_have_class(re.compile(r"\bopen\b"))
            page.locator("#ciCreate").click()
            page.wait_for_selector('#createFields[data-class="cmdb_ci_linux_server"]')
            page.fill("#edit-name", f"vm-web-{tag}")
            page.select_option("#createClass", "cmdb_ci_vm_instance")
            # Form yeni sınıfa göre yeniden çizilir; yazılmış ad korunur (yarış yok: data-class çizimden sonra konur)
            page.wait_for_selector('#createFields[data-class="cmdb_ci_vm_instance"]')
            expect(page.locator("#edit-name")).to_have_value(f"vm-web-{tag}")
            page.click("#createSave")
            if attempt == 0:
                expect(page.locator("#toast")).to_contain_text(f"CI açıldı: vm-web-{tag}")
                expect(page.locator("#detail")).to_have_class(re.compile(r"\bopen\b"))  # Esc'den önce açılmış olsun
        expect(page.locator("#createResult")).to_contain_text("Karar gerekiyor. Benzer CI'lar var")
        expect(page.locator("#createCandidates")).to_contain_text(f"vm-web-{tag}")
        expect(page.locator("#createReason")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#createReason")).to_have_attribute("aria-invalid", "true")
        page.fill("#createReason", "Aynı adlı ikinci sanal makine (farklı küme)")
        expect(page.locator("#createReason")).not_to_have_attribute("aria-invalid", "true")
        shot(page, "web_api_create_decision")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text(f"CI açıldı: vm-web-{tag}")
        import psycopg

        with psycopg.connect(autocommit=True) as conn:
            rows = conn.execute("""SELECT status, force_new, note FROM ingest.manual_create
                                    WHERE attributes->>'name' = %s ORDER BY requested_at""",
                                (f"vm-web-{tag}",)).fetchall()
        assert rows == [("created", False, None), ("needs_decision", False, None),
                        ("created", True, "Aynı adlı ikinci sanal makine (farklı küme)")]
    finally:
        stop.set()
        t.join(timeout=5)


def test_create_dialog_warns_when_name_is_already_in_use_by_keyboard(page, base_url):
    """A1.8 (ADR-0064): CI oluşturma penceresinde ad alanından çıkınca çakışma denetimi. Kullanımdaki ad başka biçimde
    yazılsa da bulunur (kimlik motorunun normalleştirmesi); boş ad sessiz kalır; uyarıdaki bağlantı Enter ile CI'ı açar."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    name = f"cakisma-{tag}"
    with psycopg.connect(autocommit=True) as c:
        sid = c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, install_status)
                           VALUES ('cmdb_ci_linux_server', %s, 1) RETURNING sys_id""", (name,)).fetchone()[0]
        c.execute("""INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family)
                     VALUES (%s, 'cmdb_ci_linux_server', 'computer')""", (sid,))
        c.execute("""INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id)
                     VALUES ('name', 'computer', %s, %s)""", (name, sid))
    page.goto(base_url + "/#/ci")
    page.wait_for_selector("#ciCount")
    page.locator("#ciCreate").click()
    page.wait_for_selector("#edit-name")
    expect(page.locator("#edit-name")).to_have_attribute("aria-describedby", "check-name")
    note = page.locator("#check-name")
    page.fill("#edit-name", f"{name.upper().replace('-', '_')}.corp.local")
    page.keyboard.press("Tab")
    expect(note).to_contain_text("Kullanımda:")
    expect(note).to_contain_text("Kısa ad aynı, tam ad farklı.")
    shot(page, "web_api_create_name_check")
    page.fill("#edit-name", f"bos-{tag}")
    page.keyboard.press("Tab")
    expect(note.locator(".notice")).to_have_count(0)
    page.fill("#edit-name", name)
    page.keyboard.press("Tab")
    link = note.get_by_role("link", name=name)
    link.focus()
    page.keyboard.press("Enter")
    expect(page.locator(".dialog")).to_have_count(0)
    expect(page.locator("#detailTitle")).to_have_text(name)


def test_create_dialog_mobile_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(base_url + "/#/ci")
    pg.wait_for_selector("#ciCount")
    pg.locator("#ciCreate").click()
    pg.wait_for_selector("#edit-name")
    pg.wait_for_timeout(150)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    assert pg.evaluate("document.querySelector('.dialog').scrollWidth - document.querySelector('.dialog').clientWidth") <= 1
    context.close()


def test_manual_relation_add_and_remove_with_keyboard(page, base_url):
    """U6.2 (ADR-0026 §5): CI panelinden izinli ilişki eklenir (Manual kaynağıyla) ve kaldırılır; klavyeyle."""
    import uuid as _uuid

    import psycopg
    from scenarios import apply_pending_relations

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        app = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_appl', %s) RETURNING sys_id",
                           (f"web-app-{tag}",)).fetchone()[0]
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_linux_server', %s)",
                     (f"web-srv-{tag}",))
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            apply_pending_relations()
            stop.wait(0.3)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        page.goto(base_url + f"/#/ci/{app}")
        page.wait_for_selector("#relAdd")
        page.locator("#relAdd").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#relKind")).to_be_focused()
        label = page.locator("#relKind option", has_text="Üzerinde çalışır → Bilgisayar").first.inner_text()
        page.select_option("#relKind", label=label)
        page.fill("#relSearch", f"web-srv-{tag}")
        expect(page.locator("#relTarget option")).to_have_text([f"web-srv-{tag} · Linux sunucu"])
        page.locator("#relSearch").press("ArrowDown")
        expect(page.locator("#relTarget")).to_be_focused()
        shot(page, "web_api_relation_dialog")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("İlişki eklendi.")
        rel = page.locator("#ciRelations li", has_text=f"web-srv-{tag}")
        expect(rel).to_contain_text("Runs on")
        expect(rel).to_contain_text("Manual")
        rel.locator("button[data-unrelate]").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#unrelNote")).to_be_focused()
        page.fill("#unrelNote", "Uygulama taşındı (webtest)")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("İlişki kaldırıldı.")
        expect(page.locator("#ciRelations")).to_have_count(0)
    finally:
        stop.set()
        t.join(timeout=5)


def test_csv_import_preview_commit_and_row_results(page, base_url):
    """U6.3 (ADR-0026 §6): CSV önizlemesi (Türkçe başlık, noktalı virgül, satır hataları), onay ve satır sonuçları;
    dosya içi mükerrer satır "Zaten var" olur. Klavye ile erişilebilir düğmeler."""
    import uuid as _uuid

    from scenarios import apply_pending_creates

    tag = _uuid.uuid4().hex[:6].upper()
    content = ("Ad;Seri numarası;Kullanım amacı\n"
               f"web-csv-{tag}-1;WEBCSV{tag}1;Üretim\n"
               f"web-csv-{tag}-2;WEBCSV{tag}2;Test\n"
               f"=CMD();WEBCSV{tag}3;\n"
               f"web-csv-{tag}-4;WEBCSV{tag}1;\n").encode()
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            apply_pending_creates()
            stop.wait(0.3)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        page.goto(base_url + "/#/ci")
        page.wait_for_selector("#ciCount")
        page.locator("#ciImport").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#importClass")).to_be_focused()
        page.set_input_files("#importFile", files=[{"name": "sunucular.csv", "mimeType": "text/csv", "buffer": content}])
        page.click("#importPreview")
        box = page.locator("#importPreviewBox")
        expect(box).to_contain_text("4 satır · 3 geçerli · 1 hatalı")
        expect(box).to_contain_text("ayraç: noktalı virgül")
        expect(box).to_contain_text("Seri numarası")
        expect(box).to_contain_text("Linux sunucu")  # sınıf Türkçe etiketiyle
        expect(box).to_contain_text("formül olabilecek değer")
        expect(page.locator("#importCommit")).to_have_text("İçe aktar (3 satır)")
        expect(page.locator("#importCommit")).to_be_focused()
        shot(page, "web_api_import_preview")
        page.keyboard.press("Enter")
        expect(page.locator("#importProgress")).to_contain_text("İçe aktarma tamamlandı.", timeout=20000)
        expect(page.locator("#importProgress")).to_contain_text("açılan 2 · zaten var 1")
        problems = page.locator("#importProblems")
        expect(problems).to_contain_text("Zaten var")
        expect(problems).to_contain_text(f"web-csv-{tag}-1")
        shot(page, "web_api_import_done")
    finally:
        stop.set()
        t.join(timeout=5)


def test_attestation_bulk_approve_and_reject_with_keyboard(page, base_url):
    """U6.4 (ADR-0027): "Bende" görünümünde toplu onay; CI panelinden gerekçeli ret (Enter/Esc), ret anomali açar;
    sahipsiz görünümü; uzlaştırıcı arka planda uygular."""
    from scenarios import apply_pending_attestations, make_owned_ci

    first, first_name, _ = make_owned_ci("arayuz-testi")
    second, _, _ = make_owned_ci("arayuz-testi", used_for="Test")
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            apply_pending_attestations()
            stop.wait(0.3)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        page.goto(base_url + "/#/sahiplik-onayi")
        expect(page.locator("#attCards")).to_contain_text("Kapsamda")
        expect(page.locator("#tab-mine")).to_have_attribute("aria-selected", "true")
        page.fill("#attSearch", "onay-")
        table = page.locator("#attTable")
        expect(table).to_contain_text(first_name)
        expect(table).to_contain_text("Henüz incelenmedi")
        page.locator(f'input[data-pick="{first}"]').check()
        page.locator(f'input[data-pick="{second}"]').check()
        expect(page.locator("#attBulk")).to_have_text("Seçilenleri onayla (2)")
        expect(page.locator("#attPolicies")).to_contain_text("Kullanım amacı: Üretim")
        assert "null" not in page.locator("main").inner_text()  # boş dallar metin olarak basılmaz
        shot(page, "web_api_attestation_mine")
        page.locator("#attBulk").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#attStatus")).to_contain_text("2 istek uygulandı", timeout=20000)
        row = page.locator("#attTable tr", has_text=first_name)
        expect(row).to_contain_text("Onaylı")
        # CI panelinden ret: neden + gerekçe; Esc vazgeçer, Enter gönderir
        page.goto(base_url + f"/#/ci/{second}")
        box = page.locator("#ciAttestation")
        expect(box).to_contain_text("Onaylı")
        expect(box).to_contain_text("Diğer altyapı")  # Test kullanımı → genel politika (365 gün)
        page.locator("#ciAttestReject").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#attReason")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#attReason")).to_have_count(0)
        page.locator("#ciAttestReject").click()
        page.select_option("#attReason", "data_wrong")
        page.locator("#attNote").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#attNote")).to_have_attribute("aria-invalid", "true")  # gerekçesiz gönderilmez
        page.fill("#attNote", "Seri numarası kasadakiyle uyuşmuyor")
        page.keyboard.press("Enter")
        expect(page.locator("#ciAttestation")).to_contain_text("Reddedildi", timeout=20000)
        expect(page.locator("#ciAttestation")).to_contain_text("Kayıttaki bilgiler yanlış")
        expect(page.locator("#ciAttestation")).to_contain_text("Veri sorumlusunda")
        shot(page, "web_api_attestation_rejected")
        page.goto(base_url + "/#/sahiplik-onayi")
        page.locator("#tab-orphan").click()
        expect(page.locator("#attList")).to_contain_text("sahibi ve yöneteni boş")
    finally:
        stop.set()
        t.join(timeout=5)


def test_attestation_page_mobile_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    pg = context.new_page()
    pg.goto(base_url + "/#/sahiplik-onayi")
    pg.wait_for_selector("#attCards .metric")
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    context.close()


def test_staleness_page_dismiss_and_retire_recheck_with_keyboard(page, base_url):
    """U7.1 (ADR-0028): aday ve eskimiş öneriler; "Koru…" gerekçeyle (Enter), "Emekliye ayır…" uzlaştırıcı yeniden
    denetler (CI görülüyorsa uygulanmaz); CI panelinde Eskime bölümü; Esc pencereyi kapatır."""
    from scenarios import apply_pending_retirements, make_stale_case

    cand_ci, cand_name, _ = make_stale_case("candidate")
    _, stale_name, stale_case = make_stale_case("stale", days=20)
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            apply_pending_retirements()
            stop.wait(0.3)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        page.goto(base_url + "/#/eskime")
        expect(page.locator("#staleCards")).to_contain_text("Emekliye ayırma adayı")
        expect(page.locator("#staleSources")).to_contain_text("BMC")
        page.fill("#staleSearch", cand_name)
        expect(page.locator("#staleTable")).to_contain_text(cand_name)
        assert "null" not in page.locator("main").inner_text()
        shot(page, "web_api_staleness")
        # Eskimiş öneriyi koru (klavye)
        page.locator("#tab-stale").click()
        # Arama 250 ms gecikmeyle tabloyu yeniden çizer; yanıt gelmeden odaklanılan düğme yeniden çizimde kaybolur
        with page.expect_response(lambda r: "/api/v1/staleness/cases" in r.url and "q=" in r.url):
            page.fill("#staleSearch", stale_name)
        expect(page.locator("#staleTable")).to_contain_text(stale_name)
        expect(page.locator(f'button[data-retire="{stale_case}"]')).to_have_count(0)  # eskimiş: emekliye ayrılamaz
        page.locator(f'button[data-dismiss="{stale_case}"]').focus()
        page.keyboard.press("Enter")
        expect(page.locator("#staleNote")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#staleNote")).to_have_attribute("aria-invalid", "true")  # gerekçesiz gönderilmez
        page.keyboard.type("Felaket kurtarma yedeği")
        page.keyboard.press("Enter")
        expect(page.locator("#staleStatus")).to_contain_text("Korundu", timeout=20000)
        # CI panelinden emekliye ayır: CI'ın keşif kaydı görülüyor, uzlaştırıcı uygulamaz
        page.goto(base_url + f"/#/ci/{cand_ci}")
        box = page.locator("#ciStaleness")
        expect(box).to_contain_text("Emekliye ayırma adayı")
        page.locator("#ciRetire").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#staleNote")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#staleNote")).to_have_count(0)
        page.locator("#ciRetire").click()
        page.fill("#staleNote", "Donanım iade edildi")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("yeniden görüldü", timeout=20000)
        expect(page.locator("#ciStaleness")).to_contain_text("Emekliye ayırma adayı")  # CI emekliye ayrılmadı
    finally:
        stop.set()
        t.join(timeout=5)


def test_staleness_page_mobile_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    pg = context.new_page()
    pg.goto(base_url + "/#/eskime")
    pg.wait_for_selector("#staleCards .metric")
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    context.close()


def test_dependent_ci_section_links_parent_and_adapter(page, base_url):
    """U7.2 (ADR-0029): sunucunun panelinde bağımlı ağ adaptörü (yerel anahtarıyla); adaptörün panelinde ana CI."""
    from scenarios import make_dependent_pair

    host, _, name = make_dependent_pair()
    page.goto(base_url + f"/#/ci/{host}")
    box = page.locator("#ciDependents")
    expect(box).to_contain_text("Ağ adaptörü")
    expect(box).to_contain_text("mac_address: 02:00:")
    box.get_by_role("link", name="eth0").click()
    expect(page.locator("#ciDependents")).to_contain_text(name)
    expect(page.locator("#ciDependents")).to_contain_text("bağlamında tanımlanır")
    shot(page, "web_api_dependent")


def test_impact_section_shows_affected_services_and_dependencies(page, base_url):
    """U7.3 (ADR-0030): sunucunun panelinde etkilenen hizmetler (özet + düzey), iş uygulamasının panelinde bağımlılıklar."""
    from scenarios import make_service_chain

    ids = make_service_chain()
    import psycopg

    with psycopg.connect(autocommit=True) as conn:  # A1.8: iş hizmetinin kritikliği → değişiklik öncesi "en kritik"
        conn.execute("""UPDATE cmdb.cmdb_ci SET class_attributes = class_attributes || '{"busines_criticality":
                        "2 - somewhat critical"}'::jsonb WHERE sys_id = %s""", (ids["business_service"],))
    page.goto(base_url + f"/#/ci/{ids['server']}")
    box = page.locator("#ciImpact")
    expect(box).to_contain_text("Bu CI düşerse 3 hizmet veya iş uygulaması etkilenir")
    expect(box).to_contain_text("1 tanesi üretimde")
    crit = page.locator("#ciImpactCritical")
    expect(crit).to_contain_text("En kritik etkilenen hizmet: etki-is-")
    expect(crit).to_contain_text("iş kritikliği 2 - somewhat critical (etki orta)")
    # Doğrudan bağlantıda odak panelde kalır: arka planda biten etki/geçmiş istekleri odağı ana alana çekmez
    expect(page.locator("#ciHistory")).not_to_contain_text("Yükleniyor")
    expect(page.locator("#detailTitle")).to_be_focused()
    up = page.locator("#ciImpactUp")
    expect(up).to_contain_text("etki-hizmet-")
    expect(up).to_contain_text("2. düzey")
    shot(page, "web_api_impact")
    up.get_by_role("link", name=re.compile("^etki-uygulama-")).click()
    expect(page.locator("#ciImpactDown")).to_contain_text("etki-srv-")
    assert "null" not in page.locator("#ciImpact").inner_text()


def _local_input(page, when):
    """datetime-local değeri İstanbul saatiyle (arayüz bütün saatleri İstanbul saatiyle gösterir ve girdiyi öyle okur)."""
    return when.astimezone(ZoneInfo("Europe/Istanbul")).strftime("%Y-%m-%dT%H:%M:%S")


def test_relation_map_levels_keyboard_recenter_and_past_moment(page, base_url):
    """U7.4 (ADR-0031): bağımlılık altta, bağımlı üstte; düğüm klavyeyle seçilir (ilişkiler ve bildiren kaynak);
    "Merkeze al" haritayı taşır; geçmiş an o andaki ilişkileri çizer."""
    from scenarios import make_history_ci

    ids = make_history_ci(gap=1.1)
    page.goto(base_url + f"/#/iliski-haritasi/{ids['web']}")
    nodes = page.locator("#graphScroll .gnode")
    expect(nodes).to_have_count(3)  # web, db, cache (lb elle kaldırıldı)
    expect(page.locator(f'.gnode.center[data-id="{ids["web"]}"]')).to_have_count(1)
    expect(page.locator("#graphSummary")).to_contain_text("3 CI, 2 ilişki")
    web_box = page.locator(f'.gnode[data-id="{ids["web"]}"]').bounding_box()
    db_box = page.locator(f'.gnode[data-id="{ids["db"]}"]').bounding_box()
    assert db_box["y"] > web_box["y"]  # bağımlılık altta
    # Klavye: düğüme odaklan, Enter ile seç; sağda ilişkileri ve bildiren kaynak
    page.locator(f'.gnode[data-id="{ids["db"]}"]').focus()
    page.keyboard.press("Enter")
    detail = page.locator("#graphDetail")
    expect(detail).to_contain_text("gecmis-")
    expect(page.locator("#graphNodeRels")).to_contain_text("Kullanılır")
    expect(page.locator("#graphNodeRels")).to_contain_text("Bildiren: BMC")
    assert "null" not in page.locator("main").inner_text()
    shot(page, "web_api_relation_map")
    # Merkeze al: db merkezde, web (db'ye bağımlı) üstte
    page.locator("#graphRecenter").focus()
    page.keyboard.press("Enter")
    expect(page.locator(f'.gnode.center[data-id="{ids["db"]}"]')).to_have_count(1)
    web_box = page.locator(f'.gnode[data-id="{ids["web"]}"]').bounding_box()
    db_box = page.locator(f'.gnode[data-id="{ids["db"]}"]').bounding_box()
    assert web_box["y"] < db_box["y"]
    # Geçmiş an: web'in o andaki çevresinde lb vardı, cache yoktu
    page.goto(base_url + f"/#/iliski-haritasi/{ids['web']}")
    expect(nodes).to_have_count(3)
    page.fill("#graphAt", _local_input(page, ids["between"]))
    page.locator("#graphAt").press("Enter")
    expect(page.locator(f'.gnode[data-id="{ids["lb"]}"]')).to_have_count(1)
    expect(page.locator(f'.gnode[data-id="{ids["cache"]}"]')).to_have_count(0)
    expect(page.locator("#graphSummary")).to_contain_text("anındaki ilişkiler")
    page.click("#graphAtNow")
    expect(page.locator(f'.gnode[data-id="{ids["cache"]}"]')).to_have_count(1)
    # Metin alternatifi
    page.locator("#graphList summary").click()
    expect(page.locator("#graphEdgeList")).to_contain_text("Bağımlı")


def test_relation_map_search_and_mobile_without_horizontal_overflow(browser, base_url):
    from scenarios import make_history_ci

    ids = make_history_ci()
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(base_url + "/#/iliski-haritasi")
    expect(pg.locator("#graphEmpty")).to_be_visible()
    pg.fill("#graphSearch", "gecmis-")
    pg.locator("#graphResults a").first.wait_for()
    pg.goto(base_url + f"/#/iliski-haritasi/{ids['web']}")
    expect(pg.locator("#graphScroll .gnode")).to_have_count(3)
    pg.wait_for_timeout(150)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    context.close()


def test_ci_panel_past_moment_and_timeline(page, base_url):
    """F1-19: CI panelinde seçilen andaki öznitelik ve ilişki farkı; zaman çizelgesi anlara ayrılmış; oluşmadan önceki
    an açıkça söylenir."""
    from scenarios import make_history_ci

    ids = make_history_ci(gap=1.1)
    page.goto(base_url + f"/#/ci/{ids['web']}")
    expect(page.locator("#ciMap")).to_have_attribute("href", f"#/iliski-haritasi/{ids['web']}")
    timeline = page.locator("#ciHistory")
    expect(timeline).to_contain_text("İlişki kalktı: Bağımlı →")
    expect(timeline).to_contain_text("Elle düzenleme · gecmis-testi")
    expect(timeline).to_contain_text("İşletim sistemi: RHEL 8 → RHEL 9")
    page.fill("#ciAsOfAt", _local_input(page, ids["between"]))
    page.locator("#ciAsOfAt").press("Enter")
    expect(page.locator("#ciAsOfChanged")).to_contain_text("İşletim sistemi")
    expect(page.locator("#ciAsOfChanged")).to_contain_text("RHEL 8")
    expect(page.locator("#ciAsOfChanged")).to_contain_text("Bugün: RHEL 9")
    expect(page.locator("#ciAsOfRemoved")).to_contain_text("-lb")
    expect(page.locator("#ciAsOfAdded")).to_contain_text("-cache")
    expect(page.locator("#ciAsOfMap")).to_have_attribute("href", re.compile(rf"#/iliski-haritasi/{ids['web']}@"))
    assert "null" not in page.locator("#detailContent").inner_text()
    shot(page, "web_api_ci_as_of")
    # Oluşmadan önce
    page.fill("#ciAsOfAt", _local_input(page, ids["between"] - timedelta(days=30)))
    page.click("#ciAsOfShow")
    expect(page.locator("#ciAsOfNone")).to_contain_text("henüz yoktu")
    # Saklama süresi dolup arşive alınmış an (A1.2, ADR-0058): eksik geri sarılmış hâl yerine açık ileti
    from scenarios import ensure_archive_horizon

    horizon = ensure_archive_horizon()
    page.expected_console.append("status of 422")  # API "arşivde" yanıtı (beklenen)
    page.fill("#ciAsOfAt", _local_input(page, horizon - timedelta(days=30)))
    page.locator("#ciAsOfAt").press("Enter")
    expect(page.locator("#ciAsOfArchived")).to_contain_text("01.01.2001 öncesi saklama süresi dolduğu için arşivde")
    expect(page.locator("#ciAsOfArchived")).to_have_attribute("role", "note")


def test_system_status_page_groups_states_and_refreshes_with_keyboard(page, base_url):
    """U8.1 (ADR-0032): sistem durumu; bileşenler dört grupta, durumları ve gerekçeleriyle; "Yenile" klavyeyle.
    API'nin bildirdiği her bileşen ekranda bir kartta görünür (görev çalışanı, replika ve yedekleme dahil; A1.1)."""
    page.goto(base_url + "/#/sistem-durumu")
    expect(page.locator("#subnav a[data-route='sistem-durumu']")).to_have_attribute("aria-current", "page")
    expect(page.locator("#sysOverall")).to_contain_text("Genel durum:")
    status = page.evaluate("""async () => (await (await fetch('/api/v1/system/status')).json()).components
                                .map(c => ({id: c.id, state: c.state, label: c.label}))""")
    ids = [c["id"] for c in status]
    for cid in ids:
        expect(page.locator(f"#sys-{cid}")).to_have_count(1)
    assert {"svc_governance", "svc_sn_sync", "backup"} <= set(ids)
    # Q3: kurulmamış bileşen kart değil; sayıların altındaki tek satırda, istenince ayrıntısıyla
    off = [c for c in status if c["state"] == "off"]
    assert off, "test ortamında kurulmamış bileşen beklenir (ör. OpenSearch)"
    line = page.locator("#sysOff")
    expect(line.locator("summary")).to_contain_text(f"Bu kurulumda yok ({len(off)}):")
    for c in off:
        expect(line.locator("summary")).to_contain_text(c["label"])
        expect(page.locator(f".sys-card#sys-{c['id']}")).to_have_count(0)
    expect(page.locator(".sys-card")).to_have_count(len(status) - len(off))
    expect(page.locator("#sys-opensearch")).to_be_hidden()  # testte OpenSearch yok: satırın ayrıntısında
    line.locator("summary").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#sys-opensearch")).to_be_visible()
    groups = page.locator(".sys-group")
    assert 1 <= groups.count() <= 4
    for i in range(groups.count()):  # grup yalnız kartı varsa görünür; boş başlık kalmaz
        assert groups.nth(i).locator(".sys-card").count() >= 1
    expect(page.locator("#sys-backup")).to_contain_text("Yedekleme ve kurtarma")
    expect(page.locator("#sys-backup")).to_contain_text("RPO 15 dakika · RTO 4 saat")
    # Entegrasyon kapıları (ADR-0097): veri akışı grubunda; geliştirme girişinde denetim yok
    expect(page.locator("#sys-gates")).to_contain_text("Entegrasyon kapıları")
    expect(page.locator("#sys-gates")).to_contain_text("Evren MCP sunucusu")
    expect(page.locator("#sys-history")).to_contain_text("Değişim geçmişi ve saklama")
    expect(page.locator("#sys-history")).to_contain_text("Açık bölümler")
    expect(page.locator("#sys-database")).to_contain_text("PostgreSQL")
    expect(page.locator("#sys-database .pill")).to_have_text("Çalışıyor")
    expect(page.locator("#sys-sources")).to_contain_text("Kaynak çalışmaları")
    expect(page.locator("#sysCounts .metric")).to_have_count(3)
    text = page.locator("main").inner_text()
    assert "null" not in text and "undefined" not in text
    shot(page, "web_api_system_status")
    before = page.locator("#sysOverall").inner_text()
    page.wait_for_timeout(1100)
    page.locator("#sysRefresh").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#sysOverall")).not_to_have_text(before)  # son denetim zamanı yenilendi
    expect(page.locator("#sysRefresh")).to_be_enabled()
    expect(page.locator("#sysOff")).to_have_attribute("open", "")  # yenileme açık satırı kapatmaz


def test_system_status_mobile_has_no_horizontal_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(base_url + "/#/sistem-durumu")
    expect(pg.locator("#sys-database")).to_be_visible()
    pg.wait_for_timeout(150)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    context.close()


def test_admin_panel_guides_tasks_by_permission_and_deep_links(page, base_url):
    """U8.2 (ADR-0033): yönetim paneli; görev arama, yetkisiz görevde gereken rol, derin bağlantıyla görev başlatma
    (Yeni CI penceresi), "Nasıl yapılır?" kılavuza götürür. Size düşen işler yalnız Ana sayfada (Q3)."""
    # Aşamalı açıklama (U8.10, ADR-0041): ilk bakışta en acil dört iş; gerisi "Tümünü göster" ile
    page.goto(base_url + "/")
    expect(page.locator("#startAttention h2")).to_have_text("Size düşen işler")
    items = page.locator("#startTodo li")
    expect(items.first).to_be_visible()
    total = items.count()
    assert page.locator("#startTodo li:visible").count() == min(total, 4)
    if total > 4:
        more = page.locator("#startTodoMore")
        expect(more).to_have_text(f"Tümünü göster ({total})")
        more.focus()
        page.keyboard.press("Enter")
        expect(more).to_have_attribute("aria-expanded", "true")
        assert page.locator("#startTodo li:visible").count() == total
        more.click()
        assert page.locator("#startTodo li:visible").count() == 4
    page.goto(base_url + "/#/yonetim")
    expect(page.locator(".task-group")).to_have_count(10)
    expect(page.get_by_text("Size düşen işler")).to_have_count(0)
    # Teslim denetimi (C1.8, ADR-0089): önce eksikler; hazır olanlar istenince, klavyeyle
    box = page.locator("#adminReadiness")
    expect(box.locator("h2")).to_have_text("Teslim denetimi")
    expect(page.locator("#readySummary")).to_contain_text("denetimin")
    # Q3: satır tek öğe; ne eksik ve kim düzeltir, tıklanınca düzeltme ekranı
    rows = page.locator("#adminReadiness .ready-row")
    expect(rows.first).to_be_visible()
    expect(rows.first).to_have_attribute("href", re.compile(r"^#/"))
    expect(rows.first).to_contain_text("Kim düzeltir:")
    more = page.locator("#readyMore")
    if more.count():
        expect(page.locator("#readyRest")).to_be_hidden()
        more.focus()
        page.keyboard.press("Enter")
        expect(more).to_have_attribute("aria-expanded", "true")
        expect(page.locator("#readyRest")).to_be_visible()
        page.keyboard.press("Enter")
        expect(page.locator("#readyRest")).to_be_hidden()
    # Kurallar ve kataloglar (C1.8): bu oturumda Şema tasarımcısı ve Veri sorumlusu var
    expect(page.locator("#task-kural-tanimlama-go")).to_have_attribute("href", "#/kurallar/tanimlama")
    expect(page.locator("#task-kural-istisna-go")).to_have_attribute("href", "#/kurallar/istisnalar")
    expect(page.locator("#task-iliski-kurali-go")).to_have_attribute("href", "#/veri-modeli/iliskiler")
    expect(page.locator("#task-katalog-lisans .task-locked")).to_contain_text("Politika yöneticisi")
    expect(page.locator("#task-lisans-hakki .task-locked")).to_contain_text("Lisans yöneticisi rolü gerekir")
    expect(page.locator("#task-liste-gorunumu .task-locked")).to_contain_text("Konfigürasyon yöneticisi rolü gerekir")
    expect(page.locator("#task-grc-bagi .task-locked")).to_contain_text("Platform operatörü")
    # Kurum politikaları (Z1.3): bu oturumda Politika yöneticisi yok, görev gereken rolü söyler
    expect(page.locator("#task-dondurma .task-locked")).to_contain_text("Politika yöneticisi veya Konfigürasyon yöneticisi")
    # Bu oturumda Şema onaylayıcı yok: görev açılmaz, hangi rolün gerektiğini söyler
    expect(page.locator("#task-sema-onay .task-locked")).to_contain_text("Şema onaylayıcı rolü gerekir")
    expect(page.locator("#task-kullanici .task-locked")).to_contain_text("Yetki yöneticisi rolü gerekir")
    # Denetim izi (U8.8) artık etkin: bu oturumda Denetçi yok, görev gereken rolü söyler (görevler ayrılığı)
    expect(page.locator("#task-denetim .task-locked")).to_contain_text("Denetçi rolü gerekir")
    expect(page.locator("#task-denetim")).not_to_contain_text("Hazırlanıyor")
    expect(page.locator("#task-denetim-inceleme .task-locked")).to_contain_text("Denetçi rolü gerekir")
    # Yönetişim görevleri: kampanya Konfigürasyon yöneticisi ister (F1-25); kural görevi hazırlanıyor (F1-26)
    expect(page.locator("#task-zamanli-gorev .task-locked")).to_contain_text("rolü gerekir")
    expect(page.locator("#task-kural-gorevi .task-locked")).to_contain_text("rolü gerekir")
    expect(page.locator("#task-saglik")).not_to_contain_text("Hazırlanıyor")
    # Arama: "alan" yazınca ilgili görevler kalır; Enter ilk göreve odaklar
    page.fill("#adminSearch", "alan")
    expect(page.locator("#task-alan")).to_be_visible()
    expect(page.locator("#task-csv")).to_be_hidden()
    page.locator("#adminSearch").press("Enter")
    expect(page.locator("#task-alan-go")).to_be_focused()
    page.fill("#adminSearch", "olmayan-bir-sey")
    expect(page.locator("#adminEmpty")).to_be_visible()
    page.fill("#adminSearch", "")
    assert "null" not in page.locator("main").inner_text()
    shot(page, "web_api_admin_panel")
    # Derin bağlantı: görev penceresi açılır
    page.goto(base_url + "/#/yonetim/yeni-ci")
    expect(page.locator(".dialog h2")).to_have_text("Yeni CI")
    page.keyboard.press("Escape")
    expect(page.locator(".overlay")).to_have_count(0)
    # İlişki ekle: önce CI seçici, sonra ilişki penceresi
    page.goto(base_url + "/#/yonetim")
    page.click("#task-iliski-go")
    page.fill("#pickCiSearch", "ist-db")
    page.locator("#pickCiResults .pick-item").first.click()
    expect(page.locator(".dialog h2")).to_contain_text("İlişki ekle ·")
    page.keyboard.press("Escape")
    # Nasıl yapılır → kılavuz konusu
    page.locator("#task-alan .task-help").click()
    expect(page.locator("#guideArticle")).to_contain_text("değişiklik seti")
    expect(page.locator("#pageTitle")).to_have_text("Sınıf ve alan eklemek")
    shot(page, "web_api_guide_topic")


def test_help_button_opens_the_screens_guide_topic_and_guide_reaches_technical_docs(page, base_url):
    """Her ekranın "?" yardımı kılavuzdaki konusuna bağlanır; kılavuzdan teknik belge uygulama içinde açılır."""
    page.goto(base_url + "/#/ci")
    page.wait_for_selector("#ciCount")
    page.click("#helpOpen")
    link = page.locator("#helpGuideLink")
    expect(link).to_have_text("Kılavuzda aç: CI bulmak ve incelemek")
    link.click()
    expect(page.locator(".overlay")).to_have_count(0)
    expect(page.locator("#pageTitle")).to_have_text("CI bulmak ve incelemek")
    # Teknik ayrıntı bağlantısı → oturumlu belge
    page.locator("#guideArticle a[href='#/belge/03-kimlik-ve-uzlastirma']").click()
    expect(page.locator("#docArticle")).to_contain_text("uzlaştırma")
    expect(page.locator("#docArticle table").first).to_be_visible()  # belgedeki tablolar işlenir
    assert "undefined" not in page.locator("main").inner_text()  # belge "null" sözcüğünü kendisi içerir
    shot(page, "web_api_technical_doc")
    page.goto(base_url + "/#/belge/adr/README")
    expect(page.locator("#docArticle a[href^='#/belge/adr/0031']")).to_have_count(1)  # ADR'ler arası göreli bağlantı


def test_admin_panel_and_guide_have_no_horizontal_overflow_on_mobile(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    for path, ready in (("/#/yonetim", "#task-yeni-ci"), ("/#/kilavuz", "#guideArticle h2"),
                        ("/#/kilavuz/kullanicilar", "#guideArticle table")):
        pg.goto(base_url + path)
        expect(pg.locator(ready).first).to_be_visible()
        pg.wait_for_timeout(150)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1, path
    context.close()


def test_users_and_roles_page_grants_revokes_and_explains_with_keyboard(page, base_url, browser):
    """U8.3 (ADR-0034): Yetki yöneticisi kişi ekler, gerekçeli ve süreli rol verir, görevler ayrılığı önceden
    uyarılır ve reddedilir, rol gerekçeyle geri alınır; matris, rolü taşıyanlar, yetki geçmişi; kendi kaydında
    değişiklik yok; mobilde taşma yok. Rol veritabanından verildiği için oturum açmadan hemen geçerli olur."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_iam_admin', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    try:
        page.goto(base_url + "/#/kullanicilar/yeni")
        expect(page.locator("#newUser")).to_be_focused()
        page.keyboard.type(f"web.kisi.{tag}")
        page.fill("#newName", f"Web Kişi {tag}")
        shot(page, "web_api_users_add")
        page.locator("#newName").press("Enter")
        expect(page.locator("#toast")).to_contain_text(f"Web Kişi {tag} eklendi")
        expect(page.locator("#detailTitle")).to_have_text(f"Web Kişi {tag}")
        expect(page.locator("#personRoles")).to_contain_text("Rolü yok")

        # Yetkili rol: süre kendiliğinden en uzun sınıra gelir; gerekçe kısa ise gönderilmez
        page.click("#grantOpen")
        expect(page.locator("#grantRole")).to_be_focused()
        page.select_option("#grantRole", "evren_schema_approver")
        expect(page.locator("#grantExpiryHelp")).to_contain_text("bitiş tarihi zorunlu")
        expect(page.locator("#grantRoleInfo")).to_contain_text("Şema değişiklik setlerini onaylar")
        expect(page.locator(".dialog")).not_to_contain_text("null")
        assert page.locator("#grantExpiry").input_value()
        page.fill("#grantWhy", "kısa")
        page.locator("#grantWhy").press("Enter")
        expect(page.locator("#grantWhy")).to_have_attribute("aria-invalid", "true")
        page.fill("#grantWhy", f"TALEP-{tag}: şema onay görevi")
        shot(page, "web_api_users_grant")
        page.locator("#grantWhy").press("Enter")
        expect(page.locator("#toast")).to_contain_text("Şema onaylayıcı rolü verildi")
        expect(page.locator("#personRoles")).to_contain_text("Şema onaylayıcı")
        expect(page.locator("#personRoles")).to_contain_text(f"TALEP-{tag}")

        # Görevler ayrılığı: önceden uyarı, gönderilirse API reddeder
        page.click("#grantOpen")
        page.select_option("#grantRole", "evren_schema_designer")
        expect(page.locator("#grantRoleInfo")).to_contain_text("Görevler ayrılığı")
        expect(page.locator("#grantSend")).to_be_disabled()  # API de reddeder (API testi); boşuna istek yok
        page.select_option("#grantRole", "evren_cmdb_editor")
        expect(page.locator("#grantSend")).to_be_enabled()
        page.keyboard.press("Escape")
        expect(page.locator(".dialog")).to_have_count(0)

        # Geri alma: gerekçe zorunlu
        page.locator("#personRoles .revoke-btn").first.click()
        expect(page.locator("#revokeWhy")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#revokeWhy")).to_have_attribute("aria-invalid", "true")
        page.fill("#revokeWhy", "Görev değişti, TALEP-99")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("geri alındı")
        expect(page.locator("#personRoles")).to_contain_text("Rolü yok")
        page.keyboard.press("Escape")

        # Rol–yetki matrisi ve rolü taşıyanlar
        page.click("#tab-roller")
        expect(page.locator("#roleMatrix")).to_contain_text("Konfigürasyon yöneticisi")
        expect(page.locator("#sodList")).to_contain_text("Şema onaylayıcı")
        shot(page, "web_api_users_matrix")
        page.locator(".role-link", has_text="Yetki yöneticisi").click()
        expect(page.locator("#detailTitle")).to_have_text("Yetki yöneticisi")
        page.click("#roleHolders")
        expect(page.locator("#iamRoleFilter")).to_have_value("evren_iam_admin")
        expect(page.locator("#iamList")).to_contain_text("Arayuz Testi")

        # Yetki geçmişi
        page.click("#tab-gecmis")
        expect(page.locator("#iamBody")).to_contain_text("Rol geri alındı")
        expect(page.locator("#iamBody")).to_contain_text("Görev değişti, TALEP-99")

        # Kendi kaydı: değişiklik düğmesi yok
        page.click("#tab-kisiler")
        page.fill("#iamSearch", "arayuz-testi")
        page.locator("#iamList tbody tr").first.press("Enter")
        expect(page.locator("#detailContent")).to_contain_text("Bu sizsiniz")
        expect(page.locator("#grantOpen")).to_have_count(0)

        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        for route, ready in (("#/kullanicilar", "#iamList table"), ("#/kullanicilar/roller", "#roleMatrix"),
                             ("#/kullanicilar/gecmis", "#iamBody table")):
            pg.goto(base_url + "/" + route)
            pg.wait_for_selector(ready)
            pg.wait_for_timeout(200)
            # Tanı: görünür alanın dışına taşan mutlak konumlu öğeler (kaydırma kutusundan kaçıp sayfayı genişletenler)
            wide = pg.evaluate("""() => [...document.querySelectorAll('#view *')]
                .filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1
                  && ['absolute', 'fixed'].includes(getComputedStyle(e).position))
                .slice(0, 5).map((e) => `${e.tagName}.${e.className}:${Math.round(e.getBoundingClientRect().right)}`)""")
            assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1, (route, wide)
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_conditional_permission_is_explained_previewed_and_edited_with_keyboard(page, base_url):
    """S1.6 (ADR-0054): matris koşullu izni işaretler; koşullu izinler cümlesiyle listelenir; kendi rolünün koşulu
    düzenlenemez (görevler ayrılığı, nedeni yazılı); başka rolün koşulu düzenleyicide değişir (alan, işlem, seçim
    listesi, kişi niteliği, birleşim), kişiye göre prova edilir, gerekçesiz kaydedilmez; yetki geçmişine düşer."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    role = f"abac_web_{tag}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO iam.role (name, label_tr) VALUES (%s, %s)", (role, f"Üretim dışı düzenleyici {tag}"))
        sid = conn.execute(
            """INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition)
               VALUES (%s, 'cmdb_ci_server', 'write', ARRAY['used_for', 'short_description'], 'internal', %s)
               RETURNING sys_id""", (role, Jsonb({"field": "used_for", "op": "ne", "value": "Production"}))).fetchone()[0]
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_iam_admin', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    try:
        page.goto(base_url + "/#/kullanicilar/roller")
        expect(page.locator("#roleMatrix .mx-cond").first).to_be_visible()
        own = page.locator("#condList li", has_text="CI sahibi")
        expect(own).to_contain_text("Destek grubu şunlardan biridir: kişinin gruplarından biri")
        expect(own).to_contain_text("Sahip olduğunuz rolün koşulunu değiştiremezsiniz")
        expect(own).to_contain_text("Yalnızca şu alanlar: Destek grubu")
        page.locator(f"#condList button[data-perm='{sid}']").click()
        expect(page.locator("#condField0")).to_be_focused()
        expect(page.locator(".dialog")).to_contain_text("Kullanım amacı eşit değildir: Üretim")
        expect(page.locator(".dialog")).to_contain_text("Kullanım amacı, Kısa açıklama")
        page.select_option("#condOp0", "in")
        page.select_option("#condValue0", ["Test", "Development"])
        page.click("#condAdd")
        expect(page.locator("#condField1")).to_be_focused()
        page.select_option("#condField1", "support_group")
        page.select_option("#condOp1", "in")
        page.select_option("#condKind1", "$user.groups")
        expect(page.locator("#condValue1")).to_have_count(0)
        page.select_option("#condJoin", "any")
        page.click("#condTry")
        expect(page.locator("#condPreview")).to_contain_text(
            "Kullanım amacı şunlardan biridir: Test, Geliştirme veya Destek grubu şunlardan biridir: kişinin gruplarından biri")
        expect(page.locator("#condPreview")).to_contain_text("CI koşulu sağlar")
        shot(page, "web_api_users_condition")
        page.locator("#condWhy").press("Enter")
        expect(page.locator("#condWhy")).to_have_attribute("aria-invalid", "true")
        page.fill("#condWhy", f"TALEP-{tag}: test ve geliştirme sunucuları")
        page.locator("#condWhy").press("Enter")
        expect(page.locator("#toast")).to_contain_text("koşul değişti")
        expect(page.locator(f"#condList li:has(button[data-perm='{sid}'])")).to_contain_text("Test, Geliştirme veya")
        page.click("#tab-gecmis")
        expect(page.locator("#iamBody")).to_contain_text("Yetki koşulu değişti")
        expect(page.locator("#iamBody")).to_contain_text(f"TALEP-{tag}")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_tasks_page_opens_decides_and_shows_channels(page, base_url, browser):
    """U8.4 (ADR-0035): Konfigürasyon yöneticisi tek seferlik görev açar (CI seçilir, sorumlu CI'ın sahibi), sorumlu
    kararı gerekçeyle verir; kanallar sekmesi varsayılanı ve ServiceNow ayarını gösterir; mobilde taşma yok."""
    import psycopg
    from scenarios import make_owned_ci

    _ci, ci_name, _ = make_owned_ci("arayuz-testi")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    try:
        page.goto(base_url + "/#/gorevler/yeni")
        expect(page.locator("#newTaskTitle")).to_be_focused()
        page.keyboard.type("Uygulama verilerini teyit edin")
        page.fill("#newTaskDesc", "Sahip ve destek grubu doğru mu?")
        page.fill("#newTaskCi", ci_name)
        page.locator("#newTaskCiResults .pick-item").first.click()
        expect(page.locator("#newTaskCiChosen")).to_contain_text(ci_name)
        shot(page, "web_api_tasks_new")
        page.click("#newTaskSend")
        expect(page.locator("#toast")).to_contain_text("açıldı (CI sahibi)")
        expect(page.locator("#detailTitle")).to_have_text("Uygulama verilerini teyit edin")
        expect(page.locator("#detailContent")).to_contain_text(ci_name)
        expect(page.locator("#detailContent")).to_contain_text("Teslim bekliyor")
        page.click("#taskDecide")
        expect(page.locator("#taskOutcome")).to_be_focused()
        page.select_option("#taskOutcome", "corrected")
        page.click("#taskSend")
        expect(page.locator("#taskNote")).to_have_attribute("aria-invalid", "true")
        page.fill("#taskNote", "Destek grubu güncellendi")
        shot(page, "web_api_tasks_decide")
        page.click("#taskSend")
        expect(page.locator("#toast")).to_contain_text("kapatıldı: Düzeltildi")
        expect(page.locator("#detailContent")).to_contain_text("Destek grubu güncellendi")
        expect(page.locator("#taskDecide")).to_have_count(0)
        page.keyboard.press("Escape")
        page.click("#tab-channels")
        expect(page.locator("#channelList")).to_contain_text("ServiceNow")
        expect(page.locator("#channelList")).to_contain_text("sc_task")
        expect(page.locator("#channelList")).to_contain_text("Varsayılan")
        shot(page, "web_api_tasks_channels")
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        for route, ready in (("#/gorevler/tumu", "#taskList table"), ("#/gorevler/kanallar", "#channelList")):
            pg.goto(base_url + "/" + route)
            pg.wait_for_selector(ready)
            pg.wait_for_timeout(200)
            assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1, route
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_task_channel_handover_steps_and_bulk_decision_with_keyboard(page, base_url, browser):
    """A1.4 (ADR-0060): Konfigürasyon yöneticisi Kanallar sekmesindeki devir kartıyla bir ServiceNow kanalını adım adım
    Evren'e devreder (kısa gerekçe reddedilir): yeni görevler Evren'de → açık görevler taşınır (görev çalışanının işi
    burada veritabanında taklit edilir) → emekli. Sorumlu "Bana atanan"da iki görevi seçip toplu kapatır. Mobilde taşma
    yok. Sonunda varsayılan kanal geri yüklenir."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb
    from scenarios import make_owned_ci

    name = f"sn-arayuz-{_uuid.uuid4().hex[:6]}"
    _ci, _, user = make_owned_ci("arayuz-testi")
    with psycopg.connect(autocommit=True) as conn:
        default = conn.execute("SELECT name FROM gov.task_channel WHERE is_default").fetchone()[0]
        conn.execute("INSERT INTO gov.task_channel (name, kind, label_tr, settings) VALUES (%s, 'servicenow', %s, %s)",
                     (name, "ServiceNow (arayüz)", Jsonb({"table": "sc_task"})))
        ids = [conn.execute(
            """INSERT INTO gov.task (kind, title, ci_sys_id, assignee_user, assignee_basis, due_at, source, channel,
                                     delivery_status, created_by)
               VALUES ('attestation', %s, %s, %s, 'owned_by', now() + interval '7 days', 'campaign', %s, 'pending', 'test')
               RETURNING sys_id""", (f"Veri teyidi {i}", _ci, user, name)).fetchone()[0] for i in range(2)]
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    card = page.locator(f'section.handover[data-channel="{name}"]')
    try:
        page.goto(base_url + "/#/gorevler/kanallar")
        expect(card).to_contain_text("2 açık görev")
        expect(card.locator(".handover-ready")).to_contain_text("e-posta gidemez")
        expect(card.locator('li[aria-current="step"]')).to_contain_text("Yeni görevleri Evren'de açın")
        card.locator('button[data-step="start"]').focus()
        page.keyboard.press("Enter")
        expect(page.locator("#handWhy")).to_be_focused()
        page.keyboard.type("kısa")
        page.keyboard.press("Enter")
        expect(page.locator("#handError")).to_contain_text("en az 10")
        page.fill("#handWhy", "Süreç sahibi kararı DK-12, duyuru yapıldı")
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("Yeni görevler artık Evren'de")
        expect(card.locator('li[aria-current="step"]')).to_contain_text("Açık görevleri Evren'e taşıyın")
        shot(page, "web_api_task_handover")
        card.locator('button[data-step="move"]').click()
        page.fill("#handWhy", "Devir takvimi ikinci hafta")
        page.click("#handSend")
        expect(page.locator("#toast")).to_contain_text("2 açık görev Evren'e taşınacak")
        expect(card).to_contain_text("Taşınıyor: 2 görev kaldı")
        with psycopg.connect(autocommit=True) as conn:   # görev çalışanının taşıması
            conn.execute("UPDATE gov.task SET channel = transfer_to, transfer_to = NULL, delivery_status = 'not_needed' "
                         "WHERE channel = %s", (name,))
        card.locator('button[data-step="refresh"]').click()
        expect(card.locator('li[aria-current="step"]')).to_contain_text("Kanalı emekliye ayırın")
        card.locator('button[data-step="retire"]').click()
        page.fill("#handWhy", "Devir tamamlandı, DK-12")
        page.click("#handSend")
        expect(page.locator("#toast")).to_contain_text("Kanal ayarı kaydedildi")
        expect(card).to_have_count(0)
        expect(page.locator(f'#channelList [data-name="{name}"]')).to_contain_text("Emekli")
        # Toplu karar: sorumlu iki görevi seçip kapatır
        page.click("#tab-mine")
        expect(page.locator("#taskList")).to_contain_text("Evren'de")    # taşınan görev (bayat liste değil)
        for i in ids:
            box = page.locator(f'#taskList input[data-pick="{i}"]')
            box.focus()
            page.keyboard.press("Space")
        expect(page.locator("#taskBulkCount")).to_have_text("2 görev seçildi")
        page.click("#taskBulkDecide")
        expect(page.locator("#bulkTaskSend")).to_be_focused()
        page.fill("#bulkTaskNote", "Kayıtlar güncel")
        shot(page, "web_api_tasks_bulk")
        page.click("#bulkTaskSend")
        expect(page.locator("#toast")).to_contain_text("2 görev kapatıldı")
        for i in ids:
            expect(page.locator(f'#taskList input[data-pick="{i}"]')).to_have_count(0)
        # Kanallar sekmesinden dönünce liste yeniden alınır (bayat ilk liste gösterilmez)
        page.click("#tab-channels")
        expect(page.locator("#channelList")).to_be_visible()
        page.click("#tab-mine")
        expect(page.locator("#taskList")).not_to_contain_text("Veri teyidi 0")
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        pg.goto(base_url + "/#/gorevler/kanallar")
        pg.wait_for_selector("section.handover")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi' AND granted_by = 'test-kurulum'")
            conn.execute("UPDATE gov.task SET transfer_to = NULL WHERE channel = %s", (name,))
            conn.execute("UPDATE gov.task_channel SET is_default = false WHERE is_default")
            conn.execute("UPDATE gov.task_channel SET is_default = true WHERE name = %s", (default,))


def test_campaign_defined_previewed_activated_run_and_tasks_listed(page, base_url, browser):
    """U8.5 (ADR-0036): Konfigürasyon yöneticisi panelden kampanya tanımlar; geçersiz koşul alanda gösterilir,
    önizleme kapsamı ve sorumluları sayar; etkinleştirir, gerekçeyle "şimdi çalıştır" ister; görev çalışanı turunda
    her CI'a bir görev açılır; kampanyanın görevleri listelenir; duraklatılan kampanya düzenlenebilir; mobilde
    taşma yok."""
    import uuid

    import psycopg
    from scenarios import make_owned_ci

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"kmpui{uuid.uuid4().hex[:5]}"
    cis = [make_owned_ci(owner)[0] for owner in ("kampanya-sahibi", "kampanya-sahibi", None)]
    with psycopg.connect(autocommit=True) as conn:
        for i, ci in enumerate(cis):
            conn.execute("UPDATE cmdb.cmdb_ci SET name = %s WHERE sys_id = %s", (f"{tag}-{i}", ci))
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    try:
        page.goto(base_url + "/#/gorevler/kampanyalar/yeni")
        expect(page.locator("#campKind")).to_be_focused()
        expect(page.locator("#campKindHelp")).to_contain_text("sahiplik onayı")
        page.fill("#campName", f"Çeyrek teyidi {tag}")
        page.fill("#campTitle", "Uygulama verilerini teyit edin")
        page.fill("#campInstr", "Sahip, destek grubu ve ortam doğru mu?")
        page.select_option("#campClass", "cmdb_ci_server")
        page.fill("#campQuery", "olmayan_alan=1")
        page.click("#campPreviewBtn")
        expect(page.locator("#campQuery")).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#campError [role=alert]")).to_be_visible()
        page.fill("#campQuery", f"nameSTARTSWITH{tag}")
        page.locator("#campQuery").press("Enter")
        expect(page.locator("#campPreview")).to_contain_text("3 CI kapsamda")
        expect(page.locator("#campPreview")).to_contain_text("1 kişiye")
        expect(page.locator("#campSample li")).to_have_count(3)
        shot(page, "web_api_campaign_new")
        page.click("#campActivate")
        expect(page.locator("#toast")).to_contain_text("Kampanya etkin")
        expect(page.locator("#detailTitle")).to_have_text(f"Çeyrek teyidi {tag}")
        expect(page.locator("#detailContent")).to_contain_text("Her çeyrek")
        cid = page.url.rsplit("/", 1)[-1]
        assert re.fullmatch(r"[0-9a-f]{32}", cid), page.url
        page.click("#campRunNow")
        expect(page.locator("#campWhy")).to_be_focused()
        page.fill("#campWhy", "kısa")
        page.click("#campWhySend")
        expect(page.locator("#campWhy")).to_have_attribute("aria-invalid", "true")
        page.fill("#campWhy", "Denetim öncesi erken başlatma")
        page.locator("#campWhy").press("Enter")
        expect(page.locator("#toast")).to_contain_text("Çalışma istendi")
        expect(page.locator("#campRuns")).to_contain_text("İstendi")
        # Görev çalışanı bir tur döner (ServiceNow simülatörüyle)
        cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test",
                               worker_id=f"arayuz-gov-{tag}", sync_minutes=1)
        worker = GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
        with worker.open() as conn:
            worker.cycle(conn)
        page.reload()
        expect(page.locator("#campRuns")).to_contain_text("3 kapsamda, 3 görev açıldı")
        page.wait_for_timeout(400)  # panel kayarak açılır
        shot(page, "web_api_campaign_detail")
        page.click("#campTasks")
        expect(page.locator("#taskCampaignScope")).to_be_visible()
        expect(page.locator("#taskList tbody tr")).to_have_count(3)
        expect(page.locator("#taskList")).to_contain_text(f"Uygulama verilerini teyit edin — {tag}-0")
        expect(page.locator("#taskList")).to_contain_text("Atanmamış")
        page.locator("#taskList tbody tr").first.click()
        expect(page.locator("#detailContent")).to_contain_text("Kampanyayı aç")
        page.keyboard.press("Escape")
        # Duraklat → düzenlenebilir
        page.goto(base_url + f"/#/gorevler/kampanyalar/{cid}")
        page.click("[data-transition=paused]")
        page.fill("#campWhy", "Dönem sonu dondurma süresi")
        page.click("#campWhySend")
        expect(page.locator("#toast")).to_contain_text("duraklatıldı")
        expect(page.locator("#campEdit")).to_be_visible()
        expect(page.locator("#campRunNow")).to_have_count(0)
        page.click("#campEdit")
        expect(page.locator("#campName")).to_be_focused()
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        expect(page.locator("#campaignList")).to_contain_text("Duraklatıldı")
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        pg.goto(base_url + "/#/gorevler/kampanyalar")
        pg.wait_for_selector("#campaignList table")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_quality_rule_from_template_findings_task_exception_and_health(page, base_url, browser):
    """U8.6 (ADR-0037): Konfigürasyon yöneticisi şablondan "ilişkisiz veritabanı" kuralını tanımlar, bulguları
    önizler, etkinleştirir; görev çalışanı turunda bulgular ve sorumluya görev açılır; sorumlu görevde "Geçerli
    değil" der → bulgu istisna; sağlık panosu puanı, boyut ölçümlerini ve klavyeyle gezilen eğilimi gösterir; mobil."""
    import uuid

    import psycopg
    from scenarios import make_owned_ci

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"qui{uuid.uuid4().hex[:5]}"
    make_owned_ci("arayuz-testi")  # kişi kaydı (bağımlı veritabanı CI'ı uzlaştırıcıda ana CI ister: doğrudan açılır)
    with psycopg.connect(autocommit=True) as conn:
        (me,) = conn.execute("SELECT sys_id FROM ref.sys_user WHERE user_name = 'arayuz-testi'").fetchone()
        _mine, orphan = (conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by) VALUES "
                                     "('cmdb_ci_db_instance', %s, %s) RETURNING sys_id", (name, who)).fetchone()[0]
                        for name, who in ((f"{tag}-benim", me), (f"{tag}-sahipsiz", None)))
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")

    def worker_cycle():
        cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-kural-{tag}",
                               sync_minutes=1)
        w = GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
        with w.open() as conn:
            w.cycle(conn)

    try:
        page.goto(base_url + "/#/saglik/kurallar/yeni")
        expect(page.locator("#ruleTemplate")).to_be_focused()
        page.select_option("#ruleTemplate", "iliskisiz-veritabani")
        expect(page.locator("#ruleName")).to_have_value("Uygulama veya sunucuyla ilişkisi olmayan veritabanı")
        page.fill("#ruleName", f"İlişkisiz veritabanı {tag}")
        expect(page.locator("#ruleRelated option:checked")).to_have_count(4)
        page.fill("#ruleQuery", f"nameSTARTSWITH{tag}")
        page.locator("#ruleQuery").press("Enter")
        expect(page.locator("#rulePreview")).to_contain_text("2 bulgu")
        expect(page.locator("#ruleSample li")).to_have_count(2)
        expect(page.locator("#ruleSample")).to_contain_text("ilişkisi yok")
        shot(page, "web_api_rule_new")
        page.click("#ruleActivate")
        expect(page.locator("#toast")).to_contain_text("Kural etkin")
        expect(page.locator("#detailTitle")).to_have_text(f"İlişkisiz veritabanı {tag}")
        rid = page.url.rsplit("/", 1)[-1]
        assert re.fullmatch(r"[0-9a-f]{32}", rid), page.url
        worker_cycle()
        page.reload()
        expect(page.locator("#ruleRuns")).to_contain_text("2 bulgu (2 yeni")
        page.click("#ruleFindings")
        expect(page.locator("#findingScope")).to_be_visible()
        expect(page.locator("#findingList tbody tr")).to_have_count(2)
        expect(page.locator("#findingList")).to_contain_text("Atanmamış")
        page.locator("#findingList tbody tr", has_text=f"{tag}-benim").click()
        expect(page.locator("#findingText")).to_contain_text("ilişkisi yok")
        task_link = page.locator("#findingTasks a").first
        task_number = task_link.inner_text()
        shot(page, "web_api_finding_detail")
        task_link.click()
        expect(page.locator("#taskFinding")).to_contain_text("ilişkisi yok")
        page.click("#taskDecide")
        page.select_option("#taskOutcome", "not_applicable")
        page.fill("#taskNote", "Arşiv veritabanı; bilinçli olarak bağımsız")
        page.click("#taskSend")
        expect(page.locator("#toast")).to_contain_text(f"{task_number} kapatıldı")
        page.goto(base_url + f"/#/saglik/bulgular/kural/{rid}")
        page.locator("#findingState").select_option("excepted")
        expect(page.locator("#findingList tbody tr")).to_have_count(1)
        expect(page.locator("#findingList")).to_contain_text("İstisna")
        # CI sayfasında kalite bulgusu
        page.goto(base_url + f"/#/ci/{orphan}")
        expect(page.locator("#ciFindings")).to_contain_text(f"İlişkisiz veritabanı {tag}")
        # Sağlık panosu (S1.7: mükerrer adayı, kopuk referans, sahiplik onayı ve onaysız değişiklik ölçümleri)
        from evren_governance.quality import snapshot_health

        cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-saglik-{tag}",
                               sync_minutes=1)
        w = GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
        with w.open() as conn:
            snapshot_health(conn, w.metadata, force=True)
        page.goto(base_url + "/#/saglik")
        expect(page.locator("#healthOverall")).not_to_be_empty()
        expect(page.locator("#healthDims .metric")).to_have_count(4)
        expect(page.locator("#dimPanel-completeness")).to_contain_text(f"İlişkisiz veritabanı {tag}")
        expect(page.locator("#dimPanel-correctness")).to_contain_text("Kopuk başvurusu olmayan CI")
        expect(page.locator("#dimPanel-compliance")).to_contain_text("Sahiplik onayı geçerli CI")
        expect(page.locator("#dimPanel-compliance")).to_contain_text("Onaysız yapılandırma değişikliği olmayan CI")
        dup = page.locator("#dimPanel-correctness [data-metric=duplicates]")
        expect(dup).to_contain_text("Eşleştirme kuyruğunda birden çok aday")
        dup.locator("a", has_text="CI'ı göster").focus()
        page.keyboard.press("Enter")
        expect(page).to_have_url(re.compile(r"#/ci/kapsam=mukerrer-adayi$"))
        expect(page.locator("#ciScope")).to_have_value("mukerrer-adayi")
        expect(page.locator("#view table tbody tr").first).to_be_visible()
        page.goto(base_url + "/#/saglik")
        page.locator("#trendChart").focus()
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#trendReadout")).to_contain_text("genel puan")
        page.wait_for_timeout(300)
        shot(page, "web_api_health")
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        for route, ready in (("#/saglik", "#healthDims"), ("#/saglik/bulgular", "#findingList table"),
                             ("#/saglik/kurallar", "#ruleList table")):
            pg.goto(base_url + "/" + route)
            pg.wait_for_selector(ready)
            pg.wait_for_timeout(200)
            assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1, route
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_class_wizard_builds_class_with_fields_and_choices_and_sends_for_approval(page, base_url):
    """U8.7 (ADR-0038): yönetim panelinden "Yeni sınıf ekle" sihirbazı: üst sınıf aranır ve seçilir (devralınan alan ve
    kimlik kuralı görünür), teknik ad Türkçe addan önerilir, seçim listeli alan değerleriyle eklenir, gözden geçirmede
    sunucuda doğrulanır, taslak oluşturulup onaya gönderilir; hatalı ad geri dönüp düzeltilir; klavyeyle ilerlenir."""
    import uuid

    tag = uuid.uuid4().hex[:5]
    page.goto(base_url + "/#/yonetim/sinif")
    expect(page.locator("#wizStepTitle")).to_have_text("1. Nerede duracak?")
    expect(page.locator(".wiz-step.current")).to_contain_text("Nerede duracak?")
    page.fill("#wizClassSearch", "donanım")
    page.locator("#wizClassList button[data-cls='cmdb_ci_hardware']").click()
    expect(page.locator("#wizClassInfo")).to_contain_text("alan devralınır")
    page.click("#wizNext")
    expect(page.locator("#wizClassLabel")).to_be_focused()
    page.keyboard.type(f"Kiosk cihazı {tag}")
    expect(page.locator("#wizClassName")).to_have_value(f"u_cmdb_ci_kiosk_cihazi_{tag}")
    page.fill("#wizClassName", "kiosk")
    page.locator("#wizClassName").press("Enter")
    expect(page.locator("#wizError")).to_contain_text("u_ ile başlamalı")
    page.fill("#wizClassName", f"u_cmdb_ci_kiosk_{tag}")
    page.click("#wizNext")
    expect(page.locator("#wizStepTitle")).to_have_text("3. Alanlar (isteğe bağlı)")
    page.click("#wizAddField")
    page.fill("#wf0-label", "Ekran boyutu")
    page.select_option("#wf0-type", "integer")
    expect(page.locator("#wf0-len")).to_be_hidden()
    page.click("#wizAddField")
    page.fill("#wf1-label", "Konum tipi")
    page.locator("label[for=wf1-choice]").click()
    page.fill("#wf1-values", "Lobi\nŞube girişi")
    shot(page, "web_api_class_wizard_fields")
    page.click("#wizNext")
    expect(page.locator("#wizValid")).to_contain_text("Doğrulandı")
    expect(page.locator("#wizChanges li")).to_have_count(5)
    expect(page.locator("#wizChanges")).to_contain_text("sube_girisi")
    expect(page.locator("#wizSetName")).to_have_value(f"Yeni sınıf: Kiosk cihazı {tag}")
    page.click("#wizNext")
    page.wait_for_url(re.compile(r".*#/sema/[0-9a-f]{32}$"))
    page.wait_for_selector("#detail.open #csChanges")
    expect(page.locator("#csChanges")).to_contain_text(f"u_cmdb_ci_kiosk_{tag}")
    expect(page.locator("#detail")).to_contain_text("Onay bekliyor")


def test_integration_wizard_from_catalog_to_trial_run(page, base_url, browser):
    """U8.7 (ADR-0038): "Yeni entegrasyon kur" sihirbazı: kaynak türü (rol ve kimlik türüyle), bağlantı (sır yerine
    kasadaki dosya yolu), zamanlama, geçit kimliği (belirteç bir kez), kurulum paketi (çalıştırıcı bloğu ve sır listesi;
    Evren'de saklanmaz), doğrulama: çalıştırıcı örneği bildirince deneme çalışması; mobilde taşma yok."""
    import uuid

    import psycopg

    name = f"zabbix-ui-{uuid.uuid4().hex[:5]}"
    runner = f"arayuz-runner-{uuid.uuid4().hex[:5]}"
    try:
        page.goto(base_url + "/#/yonetim/yeni-entegrasyon")
        expect(page.locator("#wizStepTitle")).to_have_text("1. Kaynak türü")
        page.click("#wizNext")
        expect(page.locator("#wizError")).to_contain_text("Bir kaynak türü seçin")
        page.locator("label[for=intConnector-zabbix]").click()
        expect(page.locator("label[for=intConnector-zabbix]")).to_contain_text("İzleme")
        page.click("#wizNext")
        expect(page.locator("#intName")).to_be_focused()
        page.fill("#intName", name)
        page.fill("#intUrl", "http://zabbix.kurum.local")
        page.click("#wizNext")
        expect(page.locator("#wizError")).to_contain_text("https://")
        page.fill("#intUrl", "https://zabbix.kurum.local/api_jsonrpc.php")
        page.fill("#int-token_file", f"/run/secrets/{name}_token")
        page.fill("#intCustomer", "Bilinmeyen Müşteri A.Ş.")  # müşteri kapsamı (T1.2): çözülmezse uyarılır
        shot(page, "web_api_integration_connection")
        page.click("#wizNext")
        page.locator("label[for=intSchedule-manual]").click()
        page.click("#wizNext")
        expect(page.locator("#intGatewayPath")).to_have_value(f"/run/secrets/evren_gateway_{name}")
        page.click("#wizNext")
        expect(page.locator("#wizError")).to_contain_text("Kimlik ver")
        page.click("#intIssue")
        expect(page.locator("#intToken")).to_be_focused()
        assert len(page.locator("#intToken").input_value()) > 20
        page.click("#wizNext")
        expect(page.locator("#intYaml")).to_contain_text(f"name: {name}")
        expect(page.locator("#intYaml")).to_contain_text("schedule: null")
        expect(page.locator("#intYaml")).to_contain_text("customer: Bilinmeyen Müşteri A.Ş.")
        expect(page.locator(".notice.warn", has_text="müşteri işaretli bir şirkete çözülmüyor")).to_be_visible()
        expect(page.locator("#intSecrets tbody tr")).to_have_count(2)
        expect(page.locator("#intSecrets")).to_contain_text("Evren alım geçidi belirteci")
        shot(page, "web_api_integration_package")
        with psycopg.connect(autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM ingest.connector_instance WHERE name = %s", (name,)).fetchone()[0] == 0
        page.click("#wizNext")
        expect(page.locator("#intChecks")).to_contain_text("Bekleniyor")
        expect(page.locator("#intChecks li.ok")).to_have_count(2)  # veri kaynağı + kimlik
        with psycopg.connect(autocommit=True) as conn:  # çalıştırıcı örneği bildirir (kurulum)
            conn.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind)
                            VALUES (%s, now(), now(), 15, 'connector')""", (runner,))
            conn.execute("""INSERT INTO ingest.connector_instance (name, connector, data_source, schedule_tz,
                                                                   max_runtime_minutes, runner_id, seen_at)
                            VALUES (%s, 'zabbix', 'Zabbix', 'Europe/Istanbul', 60, %s, now())""", (name, runner))
        expect(page.locator("#intTrial")).to_be_visible(timeout=8000)
        page.click("#intTrial")
        expect(page.locator("#intChecks")).to_contain_text("Sırada", timeout=8000)
        shot(page, "web_api_integration_verify")
        page.click("#wizNext")  # Kapat
        expect(page.locator(".overlay")).to_have_count(0)
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = context.new_page()
        pg.goto(base_url + "/#/yonetim/yeni-entegrasyon")
        pg.wait_for_selector("#wizStepTitle")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        context.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE ingest.connector_run_request SET status = 'cancelled', finished_at = now() "
                         "WHERE instance = %s AND status IN ('pending', 'running')", (name,))


@pytest.fixture(scope="module")
def auditor_url():
    """Denetçi ayrı oturumla çalışır: görevler ayrılığı gereği düzenleyici rollerle birleşemez (ADR-0039)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_auditor",
                                  "EVREN_DEV_USER": "denetci-arayuz", "EVREN_DEV_NAME": "Denetçi Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_audit_trail_filters_pivots_exports_verifies_and_reviews(browser, auditor_url, base_url, page):
    """U8.8 (ADR-0039): Denetçi ret olaylarını arar, ayrıntıda kaynak IP, istek kimliği ve mührü görür, kişiye göre iz
    sürer ve süzgeci klavyeyle kaldırır, CSV indirir; Bütünlük sekmesinde mühürleri doğrular; İncelemeler sekmesinde
    dönemi gerekçeyle kaydeder. Yetkisi olmayan kişi bildirim görür. Mobilde taşma yok."""
    import uuid as _uuid

    import psycopg
    from conftest import make_client

    from evren_governance.audit_seal import seal_streams

    tag = _uuid.uuid4().hex[:8]
    with make_client(("evren_reader",), f"web-ret-{tag}") as c:
        for _ in range(2):
            assert c.get("/api/v1/audit/events").status_code == 403
    with psycopg.connect(autocommit=True) as conn:
        if conn.execute("SELECT count(*) FROM audit.seal WHERE stream = 'security'").fetchone()[0] == 0:
            conn.execute("""INSERT INTO audit.security_event (at, principal, action, decision, detail)
                            VALUES (now() - interval '3 hours', 'test:muhur-oncesi', 'login', 'allow', '{}')""")
        conn.execute("SET ROLE evren_app_governance")
        seal_streams(conn)

    # Yetkisi olmayan (düzenleyici rollü) kişi: bildirim, API çağrısı yok
    page.goto(base_url + "/#/denetim")
    expect(page.locator("#view")).to_contain_text("Denetim izini Denetçi rolü görür")

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR", accept_downloads=True)
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(auditor_url + "/#/denetim")
    expect(pg.locator("#auditSummary .metric")).to_have_count(5)
    pg.fill("#auditSearch", f"web-ret-{tag}")
    rows = pg.locator("#auditList tbody tr")
    expect(rows).to_have_count(2)
    expect(pg.locator("#auditTotal")).to_contain_text("2 olay")
    expect(pg.locator("#auditMore")).to_be_hidden()
    expect(rows.first).to_contain_text("Yetki reddi")
    shot(pg, "web_api_audit_events")
    rows.first.focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#detailTitle")).to_contain_text("Yetki reddi: denetim izi okuma")
    expect(pg.locator("#eventSeal")).to_contain_text("Henüz mühürlenmedi")
    expect(pg.locator("#eventDetail")).to_be_visible()
    pg.wait_for_timeout(400)  # panel açılış geçişi
    shot(pg, "web_api_audit_detail")
    pg.click("#pivot-actor")
    chip = pg.locator("#auditPivots .chip")
    expect(chip).to_contain_text(f"web-ret-{tag}")
    expect(rows).to_have_count(2)
    pg.locator("#auditPivots .pivot-x").focus()
    pg.keyboard.press("Enter")
    expect(chip).to_have_count(0)
    pg.select_option("#auditOutcome", "allow")
    expect(pg.locator("#auditList .empty")).to_be_visible()
    pg.select_option("#auditOutcome", "deny")
    expect(rows).to_have_count(2)
    assert "format=csv" in (pg.get_attribute("#auditCsv", "href") or "")
    with pg.expect_download() as dl:
        pg.click("#auditCsv")
    content = Path(dl.value.path()).read_text(encoding="utf-8-sig")
    assert content.startswith("Zaman (UTC);") and content.count(f"web-ret-{tag}") == 2

    # Bütünlük: akış başına mühür, elle doğrulama
    pg.click("#tab-integrity")
    expect(pg.locator("#sealStreams .metric")).to_have_count(4)  # güvenlik, CI, görev, süreç kayıtları (E1.5)
    expect(pg.locator("#sealStream-security")).not_to_contain_text("Mühür yok")
    pg.click("#verifyRun")
    expect(pg.locator("#verifyResult .notice")).to_contain_text("mühür")
    shot(pg, "web_api_audit_integrity")

    # İnceleme: kısa not reddedilir, gerekçeyle kaydedilir; liste güncellenir
    pg.click("#tab-reviews")
    pg.click("#reviewNew")
    expect(pg.locator("#revStart")).to_be_focused()
    expect(pg.locator("#revSummary")).to_contain_text("olay")
    pg.click("#revSave")
    expect(pg.locator("#revError")).to_contain_text("en az 10")
    expect(pg.locator("#revNote")).to_be_focused()
    pg.click("label[for='revOutcome-findings']")
    pg.fill("#revNote", f"Arayüz testi incelemesi {tag}: ret olayları gözden geçirildi.")
    shot(pg, "web_api_audit_review")
    pg.click("#revSave")
    expect(pg.locator("#toast")).to_contain_text("İnceleme kaydedildi")
    expect(pg.locator("#auditBody table")).to_contain_text(f"Arayüz testi incelemesi {tag}")
    expect(pg.locator("#reviewDue")).to_contain_text("güncel")
    context.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"

    mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    mp = mobile.new_page()
    for route in ("#/denetim", "#/denetim/butunluk", "#/denetim/incelemeler"):
        mp.goto(auditor_url + "/" + route)
        expect(mp.locator("#auditBody table").first).to_be_visible()
        mp.wait_for_timeout(150)
        assert mp.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1, route
    mobile.close()


@pytest.fixture(scope="module")
def operator_url(tmp_path_factory):
    """Platform operatörü oturumu (uyarı onayı, bildirim yönlendirmesi, ADR-0040; olay abonelikleri, ADR-0059).
    Abonelik sırrının anahtarı test içinde üretilir."""
    from cryptography.fernet import Fernet

    key = tmp_path_factory.mktemp("webhook") / "anahtar"
    key.write_text(Fernet.generate_key().decode())
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all",
                                  "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_operator,evren_reader",
                                  "EVREN_DEV_USER": "operator-arayuz", "EVREN_DEV_NAME": "Operatör Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3", "EVREN_WEBHOOK_KEY_FILE": str(key)})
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


def test_notification_bell_alert_ack_and_routing(browser, operator_url):
    """U8.9 (ADR-0040): zil okunmamış sayısını gösterir; panelde bildirime tıklamak okundu sayar ve ilgili ekrana
    götürür; Sistem Durumu'nda uyarı gerekçeyle onaylanır (kısa not reddedilir); yönlendirme eklenir. Klavye, mobil."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:8]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO notify.notification (kind, severity, audience_kind, audience, title, body, link, source,
                                                         dedup_key)
                        VALUES ('alert_firing', 'critical', 'role', 'evren_operator', %s, 'Arayüz testi.',
                                '#/sistem-durumu/uyarilar', 'test', %s)""", (f"Arayüz uyarısı {tag}", f"test:{tag}"))
        conn.execute("""INSERT INTO ops.alert (rule, subject, severity, state, title, detail, audience, fired_at)
                        VALUES (%s, '', 'critical', 'firing', %s, 'Arayüz testi ayrıntısı.', '{evren_operator}', now())""",
                     (f"test_web_{tag}", f"Sınama uyarısı {tag}"))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(operator_url + "/#/genel-bakis")
    bell = pg.locator("#notifyOpen")
    expect(bell).to_be_visible()
    expect(bell.locator(".notif-badge")).to_be_visible()
    expect(bell).to_have_attribute("aria-label", re.compile(r"Bildirimler: \d+ okunmamış"))
    bell.focus()
    pg.keyboard.press("Enter")
    item = pg.locator("#notifList li", has_text=f"Arayüz uyarısı {tag}")
    expect(item).to_have_class(re.compile("unread"))
    pg.wait_for_timeout(400)
    shot(pg, "web_api_notifications_panel")
    item.locator("button").click()
    expect(pg).to_have_url(re.compile(r"#/sistem-durumu/uyarilar$"))
    expect(pg.locator("#sysAlerts")).to_be_focused()
    bell.click()
    expect(pg.locator("#notifList li", has_text=f"Arayüz uyarısı {tag}")).not_to_have_class(re.compile("unread"))
    pg.keyboard.press("Escape")

    # Uyarı onayı: kısa not reddedilir, gerekçeyle onaylanır
    alert = pg.locator("#alertList li", has_text=f"Sınama uyarısı {tag}")
    expect(alert).to_contain_text("Kritik")
    alert.get_by_role("button", name="Onayla").click()
    expect(pg.locator("#ackNote")).to_be_focused()
    pg.keyboard.type("kısa")
    pg.click("#ackSave")
    expect(pg.locator("#ackError")).to_contain_text("en az 10")
    pg.fill("#ackNote", f"Arayüz testi {tag}: ekip ilgileniyor.")
    pg.click("#ackSave")
    expect(pg.locator("#toast")).to_contain_text("Uyarı onaylandı")
    expect(pg.locator("#alertList li", has_text=f"Sınama uyarısı {tag}")).to_contain_text("Onaylandı")
    shot(pg, "web_api_alerts")

    # Bildirim yönlendirmesi: varsayılan alıcı Platform operatörü, e-posta adresiyle kaydedilir
    pg.click("#routeNew")
    expect(pg.locator("#routeAudience")).to_have_value("evren_operator")
    pg.fill("#routeTarget", f"ops-{tag}@kurum.ornek")
    pg.click("#routeSave")
    expect(pg.locator("#toast")).to_contain_text("Yönlendirme kaydedildi")
    expect(pg.locator("#sysNotify table")).to_contain_text(f"ops-{tag}@kurum.ornek")
    shot(pg, "web_api_notify_routes")
    context.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"

    mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    mp = mobile.new_page()
    mp.goto(operator_url + "/#/sistem-durumu/uyarilar")
    expect(mp.locator("#alertList")).to_be_visible()
    mp.wait_for_timeout(150)
    assert mp.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    mobile.close()


def test_webhook_subscription_created_with_keyboard_secret_once_ping_pause_and_resend(browser, operator_url):
    """A1.3 (ADR-0059): Platform operatörü klavyeyle abonelik oluşturur (http adres reddedilir), sınıf çipi ekler ve
    çıkarır; sır bir kez gösterilir ve pencere kapanınca alandan silinir; ayrıntı panelinde sınama teslim geçmişine
    düşer, duraklatma ve sürdürme, teslim edilmiş teslimi yeniden gönderme. Sistem Durumu'nda bileşen; mobil taşma."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(operator_url + "/#/olay-abonelikleri")
    expect(pg.locator("#hookStats")).to_be_visible()
    expect(pg.locator('#subnav a[data-route="olay-abonelikleri"]')).to_have_attribute("aria-current", "page")
    pg.locator("#hookNew").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#hookName")).to_be_focused()
    pg.keyboard.type(f"ITSM arayüz {tag}")
    pg.keyboard.press("Tab")
    expect(pg.locator("#hookUrl")).to_be_focused()
    pg.keyboard.type("http://93.184.216.34/evren")
    pg.click("#hookSave")
    expect(pg.locator("#hookError")).to_contain_text("https://")
    expect(pg.locator("#hookUrl")).to_have_attribute("aria-invalid", "true")
    pg.fill("#hookUrl", "https://127.0.0.1/evren")
    pg.click("#hookSave")
    expect(pg.locator("#hookError")).to_contain_text("loopback")          # sunucunun SSRF denetimi
    pg.fill("#hookUrl", "https://93.184.216.34/evren/olay")
    expect(pg.locator("#hookTypes input:checked")).to_have_count(2)       # varsayılan: oluşturma ve değişiklik
    pg.select_option("#hookClassSelect", "cmdb_ci_linux_server")
    pg.select_option("#hookClassSelect", "cmdb_ci_win_server")
    expect(pg.locator("#hookClasses li")).to_have_count(2)
    pg.locator("#hookClasses button").last.focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#hookClasses li")).to_have_count(1)
    expect(pg.locator("#hookClassSelect")).to_be_focused()
    expect(pg.locator("#hookRole")).to_have_value("evren_integration")
    shot(pg, "web_api_webhook_create")
    pg.click("#hookSave")
    secret = pg.locator("#hookSecret")
    expect(secret).to_have_value(re.compile(r"^whsec_"))
    expect(pg.locator("#hookSecretWarn")).to_contain_text("bir daha gösterilmez")
    expect(pg.locator("#hookSecretCopy")).to_be_focused()
    shot(pg, "web_api_webhook_secret")
    pg.keyboard.press("Escape")
    expect(secret).to_have_count(0)

    # Ayrıntı paneli: yeni abonelik açılır; sınama teslim geçmişine düşer
    expect(pg.locator("#detailTitle")).to_have_text(f"ITSM arayüz {tag}")
    expect(pg.locator("#detailContent")).to_contain_text("Linux sunucu")
    expect(pg.locator("#detailContent")).not_to_contain_text("whsec_")
    pg.click("#hookPing")
    expect(pg.locator("#toast")).to_contain_text("Sınama olayı sıraya alındı")
    row = pg.locator("#hookDeliveries tbody tr").first
    expect(row).to_contain_text("Sınama")
    expect(row).to_contain_text("Gönderilecek")
    expect(row.locator("button")).to_have_count(0)                      # bekleyen teslim yeniden gönderilmez
    with psycopg.connect(autocommit=True) as conn:
        sid = conn.execute("SELECT sys_id FROM events.webhook_subscription WHERE name = %s",
                           (f"ITSM arayüz {tag}",)).fetchone()[0]
        conn.execute("""UPDATE events.webhook_delivery SET status = 'delivered', attempts = 1, last_status = 204,
                               duration_ms = 42, delivered_at = now() WHERE subscription = %s""", (sid,))
    pg.click("#hookPause")
    expect(pg.locator("#toast")).to_contain_text("Abonelik güncellendi")
    expect(pg.locator("#hookPaused")).to_be_visible()
    expect(pg.locator("#hookResume")).to_be_visible()
    row = pg.locator("#hookDeliveries tbody tr").first
    expect(row).to_contain_text("Teslim edildi")
    expect(row).to_contain_text("HTTP 204 · 42 ms")
    expect(row).to_contain_text("1 deneme")
    row.get_by_role("button", name=re.compile("yeniden gönder")).click()
    expect(pg.locator("#toast")).to_contain_text("yeniden sıraya alındı")
    expect(pg.locator("#hookDeliveries tbody tr").first).to_contain_text("yeniden")
    pg.click("#hookResume")
    expect(pg.locator("#hookPause")).to_be_visible()
    shot(pg, "web_api_webhook_detail")
    pg.keyboard.press("Escape")
    listing = pg.locator("#hookBody table tbody tr", has_text=f"ITSM arayüz {tag}")
    expect(listing).to_contain_text("93.184.216.34")
    expect(listing).to_contain_text("Etkin")

    # Doğrudan bağlantı aboneliğin panelini açar
    pg.goto(operator_url + f"/#/olay-abonelikleri/{sid}")
    expect(pg.locator("#detailTitle")).to_have_text(f"ITSM arayüz {tag}")
    expect(pg.locator("#hookDeliveries tbody tr")).to_have_count(2)

    # Sistem Durumu: bileşen veri akışı grubunda
    pg.goto(operator_url + "/#/sistem-durumu")
    expect(pg.locator("#sys-webhooks")).to_contain_text("Olay abonelikleri")
    context.close()
    problems = [m for m in problems if "status of 422" not in m]   # loopback adresinin reddi (beklenen)
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"

    mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    mp = mobile.new_page()
    mp.goto(operator_url + "/#/olay-abonelikleri")
    expect(mp.locator("#hookBody table")).to_be_visible()
    mp.locator("#hookBody table tbody tr", has_text=f"ITSM arayüz {tag}").click()
    expect(mp.locator("#hookDeliveries")).to_be_visible()
    mp.wait_for_timeout(200)
    assert mp.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    mobile.close()


@pytest.fixture(scope="module")
def config_manager_url():
    """Konfigürasyon yöneticisi oturumu (ServiceNow replikası; ADR-0042)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all",
                                  "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_config_manager,evren_reader",
                                  "EVREN_DEV_USER": "konfig-arayuz", "EVREN_DEV_NAME": "Konfigürasyon Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_servicenow_replica_page_mode_approval_and_conflict_decision(browser, config_manager_url):
    """U9.1 (ADR-0042): replika sayfası; etkin mod gölge turundan önce kapalı; mod gerekçeyle değişir; bekletilen
    toplu itme klavyeyle onaylanır; çelişkide ServiceNow kaydı kabul edilir. Konsol hatası yok, mobilde taşma yok."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:8]
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE sync.replica_setting SET mode = 'off', max_changes = 200")
        o.execute("UPDATE sync.replica_run SET status = 'done', finished_at = now() "
                  "WHERE status IN ('held', 'approved', 'running')")
        shadow_done = o.execute("SELECT EXISTS (SELECT 1 FROM sync.replica_run WHERE mode = 'shadow' "
                                "AND status = 'done')").fetchone()[0]
        ci = _uuid.uuid4().hex
        o.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name) VALUES (%s, 'cmdb_ci_linux_server', %s)",
                  (ci, f"replika-arayuz-{tag}"))
        found = _uuid.uuid4().hex
        o.execute("""INSERT INTO sync.sn_ci_map (evren_sys_id, sn_class, state, identified_sn_sys_id, message)
                     VALUES (%s, 'cmdb_ci_linux_server', 'conflict', %s,
                             'ServiceNow bu CI''ı beklenenden başka bir kayıtla eşleştirdi')""", (ci, found))
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    pg.goto(config_manager_url + "/#/replika")
    expect(pg.locator("#replicaStats")).to_contain_text("Kapalı")
    expect(pg.locator("#subnav a[data-route=replika]")).to_have_attribute("aria-current", "page")

    # Mod: etkin, gölge turu yoksa seçilemez; gölge gerekçeyle seçilir (kısa gerekçe reddedilir)
    pg.locator("#replicaModeBtn").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#replicaMode-off")).to_be_focused()
    if not shadow_done:
        expect(pg.locator("#replicaMode-active")).to_be_disabled()
    pg.locator("#replicaMode-shadow").check()
    # C2.5: ServiceNow'da ilişki silme öntanımlı kapalı; kutu klavyeyle açılır, kayıtla birlikte saklanır
    expect(pg.locator("#replicaDeleteRels")).not_to_be_checked()
    pg.locator("#replicaDeleteRels").check()
    pg.fill("#replicaNote", "kısa")
    pg.click("#replicaSave")
    expect(pg.locator("#replicaError")).to_contain_text("en az 10")
    pg.fill("#replicaNote", f"Arayüz testi {tag}: önce gölge")
    pg.click("#replicaSave")
    expect(pg.locator("#toast")).to_contain_text("Gölge")
    expect(pg.locator("#toast")).to_contain_text("ServiceNow'da silinir")
    expect(pg.locator("#replicaStats")).to_contain_text("Gölge")
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE sync.replica_setting SET delete_relations = false")

    # Bekletilen toplu itme: onay klavyeyle
    with psycopg.connect(autocommit=True) as o:
        o.execute("""INSERT INTO sync.replica_run (mode, status, candidates, held_reason)
                     VALUES ('active', 'held', 321, '321 CI değişikliği tur sınırını (200) aşıyor; onay bekliyor')""")
    pg.reload()
    expect(pg.locator("#replicaHeld")).to_contain_text("321 CI değişikliği")
    pg.locator("#replicaApprove").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#replicaNote")).to_be_focused()
    pg.keyboard.type(f"Arayüz testi {tag}: ilk yükleme onayı")
    pg.click("#replicaSave")
    expect(pg.locator("#toast")).to_contain_text("321")
    expect(pg.locator("#replicaHeld")).to_have_count(0)

    # Çelişki: ServiceNow kaydını kabul et
    row = pg.locator(f"#view tbody tr[data-id='{ci}']")
    expect(row).to_contain_text("Çelişki")
    row.get_by_role("button", name="Kabul et…").click()
    expect(pg.locator("#dialogTitle")).to_contain_text(f"replika-arayuz-{tag}")
    pg.fill("#replicaNote", f"Arayüz testi {tag}: aynı sunucu")
    pg.click("#replicaSave")
    expect(pg.locator("#toast")).to_contain_text("kabul edildi")
    expect(pg.locator(f"#view tbody tr[data-id='{ci}']")).to_have_count(0)
    # Ayrıntı katlı: kapsam ve çalışmalar ilk bakışta kapalı
    expect(pg.locator("#replicaScopeBox")).not_to_have_attribute("open", "")
    pg.locator("#replicaScopeBox summary").click()
    expect(pg.locator("#replicaScope")).to_contain_text("Sunucu")
    shot(pg, "web_api_replica")
    assert "null" not in pg.locator("main").inner_text()
    context.close()
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE sync.replica_setting SET mode = 'off'")
        o.execute("UPDATE sync.replica_run SET status = 'done', finished_at = now() WHERE status IN ('held', 'approved')")

    mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    mp = mobile.new_page()
    mp.goto(config_manager_url + "/#/replika")
    expect(mp.locator("#replicaStats")).to_be_visible()
    mp.wait_for_timeout(150)
    assert mp.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    mobile.close()


def test_ai_proposal_page_accept_with_keyboard(page, base_url):
    """U9.2 (ADR-0043): İşlerim → Öneriler; ajanın önerisi gerekçesiyle görünür, yetkili kişi klavyeyle kabul eder
    (kısa gerekçe reddedilir), öneri "Karar verilen"e geçer. Konsol hatası yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:8]
    with psycopg.connect(autocommit=True) as o:
        ci = _uuid.uuid4().hex
        o.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name) VALUES (%s, 'cmdb_ci_linux_server', %s)",
                  (ci, f"oneri-arayuz-{tag}"))
        number = o.execute(
            """INSERT INTO ai.proposal (kind, target, target_label, payload, rationale, model, channel, proposed_by)
               VALUES ('ci_update', %s, %s, %s, %s, 'kurum-llm', 'mcp', 'dev:mcp-ajan') RETURNING number""",
            (ci, f"oneri-arayuz-{tag}", Jsonb({"changes": {"short_description": f"Arayüz önerisi {tag}"}}),
             "Açıklama boş; sunucunun görevini anlatan bir açıklama önerilir.")).fetchone()[0]
    problems: list[str] = []
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.goto(base_url + "/#/oneriler")
    item = page.locator(f"#proposal-{number}")
    expect(item).to_contain_text(f"Arayüz önerisi {tag}")
    expect(page.locator("#subnav a[data-route=oneriler]")).to_have_attribute("aria-current", "page")
    item.locator("summary").click()
    expect(item).to_contain_text("kurum-llm")
    item.get_by_role("button", name="Kabul et…").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#proposalNote")).to_be_focused()
    page.keyboard.type("kısa")
    page.click("#proposalSave")
    expect(page.locator("#proposalError")).to_contain_text("en az 10")
    page.fill("#proposalNote", f"Arayüz testi {tag}: açıklama doğru")
    page.click("#proposalSave")
    expect(page.locator("#toast")).to_contain_text("kabul edildi")
    expect(page.locator(f"#proposal-{number}")).to_have_count(0)
    page.click("#tab-decided")
    expect(page.locator(f"#proposal-{number}")).to_contain_text("Kabul edildi")
    shot(page, "web_api_proposals")
    assert not problems, f"Konsol hatası/CSP ihlali: {problems}"


def test_coverage_policy_template_shows_role_fields_and_one_finding_per_server(page, base_url):
    """P1.1 (ADR-0046): kapsam politikası şablonu zorunlu ve gözlemci rolleri doldurur; önizleme çalışan ama izlenmeyen
    ve korumasız sunucuyu tek bulgu olarak, eksik rolleri ve son görülmeyi yazarak gösterir; kapatılmış makine yok."""
    import uuid

    import psycopg

    tag = f"kpu{uuid.uuid4().hex[:5]}"
    with psycopg.connect(autocommit=True) as conn:
        for name, days_ago in ((f"{tag}-calisan", 0.1), (f"{tag}-kapali", 10)):
            (sid,) = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for) VALUES "
                                  "('cmdb_ci_linux_server', %s, 'Production') RETURNING sys_id", (name,)).fetchone()
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                            VALUES ('vCenter', %s, 'cmdb_ci_linux_server', 'x', now() - make_interval(secs => %s))""",
                         (f"{tag}-{sid[:8]}", days_ago * 86400))
            conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                            VALUES ('vCenter', %s, %s, 'rule', 'test')""", (f"{tag}-{sid[:8]}", sid))
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    page.goto(base_url + "/#/saglik/kurallar/yeni")
    page.select_option("#ruleTemplate", "kapsam-boslugu-uretim")
    expect(page.locator("#ruleName")).to_have_value("Üretimde çalışan ama izlenmeyen veya korumasız sunucu")
    expect(page.locator("#ruleCovRoles option:checked")).to_have_count(2)
    expect(page.locator("#ruleCovObservers option:checked")).to_have_count(2)
    expect(page.locator("#ruleCovFresh")).to_have_value("7")
    expect(page.locator("#ruleCovWithin")).to_have_value("48")
    page.fill("#ruleQuery", f"nameSTARTSWITH{tag}")
    page.locator("#ruleQuery").press("Enter")
    expect(page.locator("#rulePreview")).to_contain_text("1 bulgu")
    expect(page.locator("#ruleSample li")).to_have_count(1)
    expect(page.locator("#ruleSample")).to_contain_text(f"{tag}-calisan")
    expect(page.locator("#ruleSample")).to_contain_text("İzleme rolünde hiç görülmedi")
    shot(page, "web_api_rule_coverage")
    page.keyboard.press("Escape")


def test_coverage_finding_explains_identity_gap_and_links_to_the_queue(page, base_url):
    """P1.2 (ADR-0046): izleme sunucuyu tanıyor ama kaydı kuyrukta → bulgu "olası kimlik boşluğu" der, kuyruk kaydına
    bağlantı verir ve sorumluya görev açılmadığını söyler."""
    import uuid

    import psycopg
    from psycopg.types.json import Jsonb

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"kiu{uuid.uuid4().hex[:5]}"
    with psycopg.connect(autocommit=True) as conn:
        (srv,) = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for) VALUES "
                              "('cmdb_ci_linux_server', %s, 'Production') RETURNING sys_id", (f"{tag}-srv",)).fetchone()
        for src, key in (("vCenter", f"{tag}-vc"), ("Zabbix", f"{tag}-zbx")):
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                            VALUES (%s, %s, 'cmdb_ci_linux_server', 'x', now())""", (src, key))
        conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                        VALUES ('vCenter', %s, %s, 'rule', 'test')""", (f"{tag}-vc", srv))
        (qid,) = conn.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, reason, candidates)
                                 VALUES ('Zabbix', %s, 'Kural 2 CI ile eşleşti', %s) RETURNING sys_id""",
                              (f"{tag}-zbx", Jsonb([{"sys_id": srv, "probability": 0.99}]))).fetchone()
        for (src,) in conn.execute("SELECT name FROM ingest.data_source WHERE role = ANY(%s)",
                                   (["Monitoring", "Virtualization", "Discovery"],)).fetchall():
            conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                            breaker_state)
                            VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), true, 'ok')""",
                         (src,))
        (rid,) = conn.execute(
            """INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, scope_query, dimension, task_title,
                                                 channel, state, next_run_at, created_by)
               VALUES (%s, 'coverage_gap', %s, 'cmdb_ci_server', %s, 'coverage', 'Kapsamı tamamlayın', 'evren', 'active',
                       now() - interval '1 minute', 'test') RETURNING sys_id""",
            (f"Kapsam {tag}", Jsonb({"roles": ["Monitoring"], "observed_by": ["Virtualization", "Discovery"]}),
             f"nameSTARTSWITH{tag}")).fetchone()
    w = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-{tag}",
                                          sync_minutes=1), transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        w.cycle(conn)
    page.goto(base_url + f"/#/saglik/bulgular/kural/{rid}")
    page.locator("#findingList tbody tr", has_text=f"{tag}-srv").click()
    expect(page.locator("#findingText")).to_contain_text("olası kimlik boşluğu")
    box = page.locator("#findingIdentity")
    expect(box).to_contain_text("Sorumluya görev açılmadı")
    expect(box.locator("a")).to_have_attribute("href", f"#/kuyruk/{qid}")
    expect(page.locator("#findingTasks")).to_have_count(0)
    shot(page, "web_api_finding_identity")
    page.keyboard.press("Escape")


def test_closed_coverage_finding_shows_closure_evidence_and_trigger(page, base_url):
    """P1.3 (ADR-0046): Zabbix çalışması sağlıklı bitince kural hemen değerlendirilir; kapanan bulgu "Kapanış kanıtı"
    bölümünde CI'ı hangi kaynağın, ne zaman, hangi çalışmada gördüğünü; kural ayrıntısı tetikleyen çalışmayı gösterir."""
    import uuid

    import psycopg
    from psycopg.types.json import Jsonb

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"kek{uuid.uuid4().hex[:5]}"
    run_sql = ("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed, breaker_state) "
               "VALUES (gen_random_uuid(), 'Zabbix', 'snapshot', clock_timestamp(), clock_timestamp(), true, 'ok') "
               "RETURNING run_id")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")  # yalnız bu kural
        (srv,) = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for) VALUES "
                              "('cmdb_ci_linux_server', %s, 'Production') RETURNING sys_id", (f"{tag}-srv",)).fetchone()
        conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                        VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', 'x', now() - interval '12 days')""", (tag,))
        conn.execute("INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by) "
                     "VALUES ('Zabbix', %s, %s, 'rule', 'test')", (tag, srv))
        conn.execute(run_sql)
        (rid,) = conn.execute(
            """INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, scope_query, dimension, task_title,
                                                 channel, state, next_run_at, created_by)
               VALUES (%s, 'coverage_gap', %s, 'cmdb_ci_server', %s, 'coverage', 'İzlemeye alın', 'evren', 'active',
                       now() - interval '1 minute', 'test') RETURNING sys_id""",
            (f"İzleme kapsamı {tag}", Jsonb({"roles": ["Monitoring"]}), f"nameSTARTSWITH{tag}")).fetchone()
    w = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-{tag}",
                                          sync_minutes=1), transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        w.cycle(conn)
    with psycopg.connect(autocommit=True) as conn:
        (fid,) = conn.execute("SELECT sys_id FROM insight.finding WHERE rule = %s", (rid,)).fetchone()
        zbx = str(conn.execute(run_sql).fetchone()[0])
        conn.execute("UPDATE ingest.source_record SET last_seen = now(), last_run = %s "
                     "WHERE data_source = 'Zabbix' AND source_key = %s", (zbx, tag))
    with w.open() as conn:
        w.cycle(conn)
    page.goto(base_url + f"/#/saglik/bulgular/{fid}")
    box = page.locator("#findingClosure")
    expect(box).to_contain_text("Kapanış kanıtı")
    expect(page.locator("#detailContent .pills").first).to_contain_text("Giderildi")
    expect(page.locator("#findingText")).to_contain_text("Kapanmadan önceki durum: İzleme rolünde 12 gündür görülmüyor")
    expect(page.locator("#findingClosureSeen")).to_contain_text("İzleme · Zabbix")
    expect(page.locator("#findingClosureSeen")).to_contain_text(f"çalışma {zbx[:8]}")
    expect(box).to_contain_text(f"Zabbix çalışması ({zbx[:8]}) sağlıklı bitince")
    expect(box).to_contain_text("denetim izindedir")
    expect(page.locator("#findingTasks")).to_contain_text("Bulgu giderildi: İzleme rolünde Zabbix gördü")
    shot(page, "web_api_finding_closure")
    page.keyboard.press("Escape")
    page.goto(base_url + f"/#/saglik/kurallar/{rid}")
    expect(page.locator("#ruleRuns li").first).to_contain_text("Kaynak çalışması · Zabbix")


def test_finding_and_task_show_priority_from_the_carried_service(page, base_url):
    """P1.4 (ADR-0046): sunucu "1 - most critical" hizmeti taşıyor → bulgu listesinde ve ayrıntısında öncelik ve hizmet;
    hizmet bağı olmayan sunucuda bunun tahmin olduğu söylenir. (Görev ayrıntısındaki öncelik: test_api_quality.)"""
    import uuid

    import psycopg
    from psycopg.types.json import Jsonb

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"kpu{uuid.uuid4().hex[:5]}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")  # yalnız bu kural

        def new_ci(cls: str, name: str, attrs: dict | None = None) -> str:
            return conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES (%s, %s, %s) "
                                "RETURNING sys_id", (cls, name, Jsonb(attrs or {}))).fetchone()[0]

        def rel(parent: str, child: str, rtype: str) -> None:
            conn.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id "
                         "FROM cmdb.cmdb_rel_type WHERE name = %s", (parent, child, rtype))

        srv = new_ci("cmdb_ci_linux_server", f"{tag}-a-kritik")
        new_ci("cmdb_ci_linux_server", f"{tag}-b-sade")
        app = new_ci("cmdb_ci_appl", f"{tag}-uygulama")
        svc = new_ci("cmdb_ci_service_business", f"{tag} Online Satış", {"busines_criticality": "1 - most critical"})
        rel(app, srv, "Runs on::Runs")
        rel(svc, app, "Depends on::Used by")
        (rid,) = conn.execute(
            """INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, scope_query, dimension, severity,
                                                 task_title, channel, state, next_run_at, created_by)
               VALUES (%s, 'missing_fields', %s, 'cmdb_ci_server', %s, 'completeness', 'high', 'Destek grubunu girin',
                       'evren', 'active', now() - interval '1 minute', 'test') RETURNING sys_id""",
            (f"Destek grubu {tag}", Jsonb({"fields": ["support_group"]}), f"nameSTARTSWITH{tag}-")).fetchone()
    w = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-{tag}",
                                          sync_minutes=1), transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        w.cycle(conn)
    page.goto(base_url + f"/#/saglik/bulgular/kural/{rid}")
    rows = page.locator("#findingList tbody tr")
    expect(rows.first).to_contain_text(f"{tag}-a-kritik")  # önce yüksek öncelik
    expect(rows.first).to_contain_text("1 - Kritik")
    expect(rows.first).to_contain_text(f"{tag} Online Satış")
    rows.first.click()
    box = page.locator("#findingPriority")
    expect(box).to_contain_text("1 - Kritik")
    expect(box.locator("a")).to_have_attribute("href", f"#/ci/{svc}")
    expect(box).to_contain_text("1 - most critical · 2 ilişki adımı")
    expect(box).to_contain_text("3 gün")
    shot(page, "web_api_finding_priority")
    page.keyboard.press("Escape")
    page.goto(base_url + f"/#/saglik/bulgular/kural/{rid}")
    page.locator("#findingList tbody tr", has_text=f"{tag}-b-sade").click()
    expect(page.locator("#findingPriority")).to_contain_text("hizmet bağı yok")
    expect(page.locator("#findingPriority")).to_contain_text("tahmin edildi")
    page.keyboard.press("Escape")


def test_coverage_file_in_ci_detail_and_finding(page, base_url):
    """P1.5 (ADR-0046): CI ayrıntısında ve kapsam bulgusunda kapsam dosyası — tek cümle özet; klavyeyle açılan ayrıntıda
    rol × kaynak × son görülme, taşıdığı hizmet, sorumlu ve görev."""
    import uuid

    import psycopg
    from psycopg.types.json import Jsonb

    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance.config import GovernanceConfig
    from evren_governance.worker import GovernanceWorker

    tag = f"kkd{uuid.uuid4().hex[:5]}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")  # yalnız bu kural

        def new_ci(cls: str, name: str, attrs: dict | None = None, used_for: str | None = None) -> str:
            return conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, class_attributes) "
                                "VALUES (%s, %s, %s, %s) RETURNING sys_id", (cls, name, used_for, Jsonb(attrs or {}))).fetchone()[0]

        srv = new_ci("cmdb_ci_linux_server", f"{tag}-srv", used_for="Production")
        app = new_ci("cmdb_ci_appl", f"{tag}-uyg")
        svc = new_ci("cmdb_ci_service_business", f"{tag} Online Satış", {"busines_criticality": "1 - most critical"})
        for parent, child, rtype in ((app, srv, "Runs on::Runs"), (svc, app, "Depends on::Used by")):
            conn.execute("INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id "
                         "FROM cmdb.cmdb_rel_type WHERE name = %s", (parent, child, rtype))
        for src, age in (("vCenter", "2 hours"), ("Zabbix", "1 day"), ("Defender", "10 days")):
            key = f"{tag}-{src}"
            conn.execute("INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen) "
                         "VALUES (%s, %s, 'cmdb_ci_linux_server', 'x', now() - %s::interval)", (src, key, age))
            conn.execute("INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by) "
                         "VALUES (%s, %s, %s, 'rule', 'test')", (src, key, srv))
        for (src,) in conn.execute("SELECT name FROM ingest.data_source WHERE role = ANY(%s)",
                                   (["Monitoring", "EndpointSecurity", "Virtualization"],)).fetchall():
            conn.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed, "
                         "breaker_state) VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), "
                         "true, 'ok')", (src,))
        (rid,) = conn.execute(
            """INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, scope_query, dimension, severity,
                                                 task_title, channel, state, next_run_at, created_by)
               VALUES (%s, 'coverage_gap', %s, 'cmdb_ci_server', %s, 'coverage', 'high', 'Kapsamı tamamlayın', 'evren',
                       'active', now() - interval '1 minute', 'test') RETURNING sys_id""",
            (f"Üretim kapsamı {tag}", Jsonb({"roles": ["Monitoring", "EndpointSecurity"], "observed_by": ["Virtualization"]}),
             f"nameSTARTSWITH{tag}-")).fetchone()
    w = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"arayuz-{tag}",
                                          sync_minutes=1), transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        w.cycle(conn)
    page.goto(base_url + f"/#/ci/{srv}")
    summary = page.locator("#coverageSummary")
    expect(summary).to_contain_text(f"{tag}-srv: Uç nokta güvenliği rolü 10 gündür görmüyor")
    expect(summary).to_contain_text("Online Satış hizmetini taşıyor, öncelik 1 - Kritik")
    expect(summary).to_have_class("notice bad")
    details = page.locator("#coverageDetails")
    expect(page.locator("#coverageRoles")).to_be_hidden()  # ayrıntı istenince açılır
    details.locator("summary").focus()
    page.keyboard.press("Enter")
    roles = page.locator("#coverageRoles")
    expect(roles.locator("tr", has_text="Uç nokta güvenliği")).to_contain_text("Görmüyor (eski)")
    expect(roles.locator("tr", has_text="Uç nokta güvenliği")).to_contain_text("Defender")
    expect(roles.locator("tr", has_text="İzleme")).to_contain_text("Görüyor")
    expect(roles.locator("tr", has_text="Sanallaştırma")).to_contain_text("çalıştığını gösterir")
    expect(page.locator("#coverageServices a")).to_have_attribute("href", f"#/ci/{svc}")
    expect(details).to_contain_text(f"Politika: Üretim kapsamı {tag}")
    shot(page, "web_api_coverage_file")
    page.keyboard.press("Escape")
    page.goto(base_url + f"/#/saglik/bulgular/kural/{rid}")
    page.locator("#findingList tbody tr", has_text=f"{tag}-srv").click()
    expect(page.locator("#detailContent #coverageSummary")).to_contain_text("görev EGT")
    page.keyboard.press("Escape")


def test_rule_center_shows_live_impact_and_where_values_came_from(page, base_url):
    """K1.1 (ADR-0047): API modunda kartlar gerçek etki sayılarını gösterir; Uzlaştırma sekmesinde "bu değer nereden
    geldi?" tablosu kural başına değer sayısını ve kazanan rolleri, Tanımlama sekmesi girdi başına eşleşmeyi verir."""
    page.goto(base_url + "/#/kurallar")
    page.wait_for_selector("#ruleFamilies")
    impact = page.evaluate("fetch('/api/v1/rules/impact').then((r) => r.json())")
    rules = page.evaluate("fetch('/api/v1/rules').then((r) => r.json())")
    t = impact["identification"]["totals"]
    fmt = lambda v: f"{v:,}".replace(",", ".")  # noqa: E731 — tr-TR binlik ayırıcı
    expect(page.locator("#family-identification-impact")).to_contain_text(f"{fmt(t['matched'])} kayıt kuralla eşleşti")
    rec = impact["reconciliation"]["totals"]
    expect(page.locator("#family-reconciliation-impact")).to_contain_text(
        f"{fmt(rec['values'] - rec['no_rule'])} değer kurallarla belirlendi")
    expect(page.locator("#rulesScope")).to_contain_text("son 7 günün")
    if impact["reconciliation"]["no_rule"]["values"]:
        expect(page.locator("#rulesGaps")).to_contain_text("hiçbir uzlaştırma kuralına bağlı değil")
    page.click("#tab-uzlastirma")
    table = page.locator("#originTable")
    expect(table).to_be_visible()
    assert table.locator("tbody tr").count() == len(rules["reconciliation"])
    busiest = max(range(len(rules["reconciliation"])), key=lambda i: impact["reconciliation"]["groups"][i]["values"])
    row = table.locator("tbody tr").nth(busiest)
    expect(row.locator("td").nth(1)).to_have_text(fmt(impact["reconciliation"]["groups"][busiest]["values"]))
    assert row.locator(".rolebar i").count() == len(impact["reconciliation"]["groups"][busiest]["by_role"])
    page.click("#tab-tanimlama")
    first = rules["identification"][0]
    matched = impact["identification"]["by_rule"][first["applies_to"]]["matched"]
    expect(page.locator(f"table[aria-label='{first['class_label']} tanımlama kuralı']").locator("..").locator("..")).to_contain_text(
        f"{fmt(matched)} eşleşme")
    shot(page, "api_rule_center")


def test_baseline_taken_compared_with_reasons_and_approved_by_another_person(page, base_url, browser,
                                                                            config_manager_url):
    """B1 (ADR-0104): Veri sorumlusu sorgu kapsamıyla taban alır (kapsam denetimi), kaynak değişikliğinden sonra bugünle
    karşılaştırır (özet doğrulanır, değişen alan nedeniyle), CSV bağlantısı; satır klavyeyle açılır; başka bir kişi
    (Konfigürasyon yöneticisi) onaylar. Mobilde yatay taşma yok."""
    from scenarios import make_baseline_estate

    est = make_baseline_estate()
    tag = est["tag"]
    page.goto(base_url + "/#/taban")
    expect(page.locator('#subnav a[data-route="taban"]')).to_have_attribute("aria-current", "page")
    expect(page.locator("#baselineHelp")).to_contain_text("onaylanmış hâli")
    page.locator("#baselineNew").click()
    expect(page.locator("#dialogTitle")).to_have_text("Yeni taban")
    page.locator("#blName").fill(f"Bordro web {tag}")
    page.locator("#blKind").select_option("query")
    page.locator("#blClass").select_option("cmdb_ci_linux_server")
    page.locator("#blValue").fill(f"nameSTARTSWITHbsl-ui-{tag}")
    page.locator("#blCheck").click()
    expect(page.locator("#blPreview")).to_contain_text("2 CI")
    page.locator("#blSave").click()
    expect(page.locator("#detailTitle")).to_have_text(f"Bordro web {tag}")
    expect(page.locator("#detailContent")).to_contain_text("Taslak")
    expect(page.locator("#blApprove")).to_have_count(0)  # Veri sorumlusu onaylayamaz
    est["change"]()
    page.locator("#blAgainst").select_option("now")
    page.locator("#blCompare").click()
    expect(page.locator("#blVerified")).to_contain_text("özeti tutuyor")
    changed = page.locator("#blChanged")
    expect(changed).to_contain_text("RHEL 8")
    expect(changed).to_contain_text("RHEL 9")
    # Neden: alan değişiklik denetiminde izleniyorsa denetimin kararı (henüz bekliyor), değilse kaynak
    expect(changed).to_contain_text(re.compile(r"Değişiklik denetimi bekliyor|Kaynak bildirdi \(BMC\)"))
    expect(page.locator("#blCsv")).to_have_attribute("href", re.compile(r"format=csv"))
    shot(page, "api_baseline_compare")
    # Klavye: satıra odaklanıp Enter ayrıntıyı açar
    page.keyboard.press("Escape")
    row = page.locator("#baselineTable tbody tr", has_text=f"Bordro web {tag}")
    row.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#detailTitle")).to_have_text(f"Bordro web {tag}")
    # Başka bir kişi onaylar
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    other = ctx.new_page()
    other.goto(config_manager_url + "/#/taban")
    other.locator("#baselineTable tbody tr", has_text=f"Bordro web {tag}").click()
    other.locator("#blApprove").click()
    other.locator("#blNote").fill("Değişiklik penceresi öncesi hâl")
    other.locator("#blApproveSend").click()
    expect(other.locator("#baselineTable tbody tr", has_text=f"Bordro web {tag}")).to_contain_text("Onaylı")
    # Mobil: yatay taşma yok
    other.set_viewport_size({"width": 390, "height": 844})
    other.keyboard.press("Escape")
    assert other.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    ctx.close()


def test_rule_center_lists_records_not_admitted_with_reasons_by_keyboard(page, base_url):
    """V1 (F1-50, ADR-0103): Kural merkezi → CMDB'ye alma: kurallar Türkçe cümleyle, durumları ve kural başına bekleyen
    kayıt; Veri sorumlusu kayıtları nedeniyle görür ve kurala göre süzer. Kuralı değiştirme yeri politikadır. Klavyeyle."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    key = f"web-adm-{tag}"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                           attributes)
                        VALUES ('vCenter', %s, 'cmdb_ci_linux_server', 'x', now(), jsonb_build_object('name', %s::text))""",
                     (key, f"tmp-web-{tag}"))
        conn.execute("""INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action,
                                                            reason)
                        VALUES ('vCenter', %s, 'cmdb_ci_linux_server', 'gecici-sunucu', 'Geçici sunucu adı', 'exclude',
                                'Deneme sunucusu kurumun varlığı değil')""", (key,))
    page.goto(base_url + "/#/kurallar/alma")
    rules = page.locator("#admissionRules")
    expect(rules).to_contain_text("Geçici sunucu adı")
    expect(rules).to_contain_text("Sunucu sınıfındaki kayıt, Ad \"tmp-\" ile başlar: CMDB'ye alınmaz.")
    expect(page.locator("#admissionPolicyLink")).to_have_attribute("href", "#/politikalar/admission")
    page.locator("#admShow-gecici-sunucu").focus()
    page.keyboard.press("Enter")
    items = page.locator("#admissionItems")
    expect(items).to_contain_text(f"tmp-web-{tag}")
    expect(items).to_contain_text("Deneme sunucusu kurumun varlığı değil")
    expect(page.locator("#admShow-gecici-sunucu")).to_have_attribute("aria-pressed", "true")
    shot(page, "api_rule_center_admission")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("DELETE FROM ingest.admission_hold WHERE source_key = %s", (key,))
    # Politika sayfası: kurallar okunur özetle (değiştirmek Politika yöneticisinindir)
    page.locator("#admissionPolicyLink").click()
    expect(page.locator('#subnav a[data-route="politikalar"]')).to_have_attribute("aria-current", "page")
    expect(page.locator("#pageTitle")).to_have_text("CMDB'ye alma")  # ayrıntı yüklenince başlık politikanın adı
    expect(page.locator("#view")).to_contain_text("CMDB'ye alma")
    expect(page.locator("#view")).to_contain_text("Kısa ömürlü konteyner")


def test_rule_change_needs_a_dry_run_before_draft_and_locks_governance_fields(page, base_url):
    """K1.2 (ADR-0047): Şema tasarımcısı kuralı Kural merkezi'nden değiştirir. "Taslak oluştur" yalnızca güncel girdilerle
    yapılmış etki provasından sonra açılır; girdi değişince kapanır. Yönetişim alanlarında keşif rolleri kilitlidir
    (kural 5). Taslak değişiklik seti olur ve onay için oraya bağlanır. Klavyeyle."""
    import psycopg

    page.goto(base_url + "/#/kurallar/uzlastirma")
    page.wait_for_selector("#originTable")
    rules = page.evaluate("fetch('/api/v1/rules').then((r) => r.json())")
    gov = next(i for i, g in enumerate(rules["reconciliation"]) if g["applies_to"] == "cmdb_ci"
               and "owned_by" in [a["name"] for a in g["attributes"]])
    page.locator(f"#recEdit-{gov}").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#rulePriorities")).to_be_visible()
    assert page.locator("#prio-Discovery").is_disabled() and page.locator("#prio-Monitoring").is_disabled()
    assert not page.locator("#prio-Manual").is_disabled()
    page.keyboard.press("Escape")
    expect(page.locator(".dialog")).to_have_count(0)

    names = next(i for i, g in enumerate(rules["reconciliation"]) if g["applies_to"] == "cmdb_ci_computer"
                 and "name" in [a["name"] for a in g["attributes"]])
    page.locator(f"#recEdit-{names}").focus()
    page.keyboard.press("Enter")
    create = page.locator("#ruleCreate")
    expect(create).to_be_disabled()
    page.locator("#prio-ITSM").fill("50")
    page.locator("#ruleImpactBtn").click()
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Etki provası")
    expect(page.locator("#rulePreviewShifts")).to_contain_text("ITSM")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Yüksek etki")
    expect(create).to_be_enabled()
    page.locator("#prio-ITSM").fill("60")  # girdi değişti: prova yeniden istenir
    expect(create).to_be_disabled()
    page.locator("#ruleImpactBtn").click()
    expect(create).to_be_enabled()
    create.click()
    link = page.locator("#ruleDraftLink")
    expect(link).to_be_visible()
    set_id = link.get_attribute("href").split("/")[-1]
    with psycopg.connect() as conn:
        op, payload = conn.execute("SELECT operation, payload FROM meta.schema_change WHERE change_set = %s",
                                   (set_id,)).fetchone()
        state = conn.execute("SELECT state FROM meta.schema_change_set WHERE sys_id = %s", (set_id,)).fetchone()[0]
    assert op == "set_reconciliation_rule" and payload["priorities"]["ITSM"] == 60 and state == "draft"
    shot(page, "api_rule_change_draft")
    page.keyboard.press("Escape")

    if page.locator("#gapAdd-0").count():  # boşluktan yeni kural: açıklama zorunlu
        page.locator("#gapAdd-0").click()
        page.locator("#rulePriorities input:not([disabled])").first.fill("100")
        page.locator("#ruleImpactBtn").click()
        expect(page.locator("#rulePreviewBox")).to_contain_text("açıklama")
        expect(page.locator("#ruleCreate")).to_be_disabled()


def test_rule_center_tabs_with_edit_buttons_do_not_overflow_on_mobile(page, base_url):
    """K1.2: düzenleme sütunlu tablolar (ekran okuyucu başlığı dahil) ve iletişim kutusu telefonda yatay taşma yapmaz."""
    page.set_viewport_size({"width": 390, "height": 844})
    for tab in ("ozet", "tanimlama", "uzlastirma", "istisnalar", "tazeleme"):
        page.goto(base_url + f"/#/kurallar/{tab}")
        page.wait_for_selector(f"#tab-{tab}[aria-selected=true]")
        page.wait_for_timeout(300)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), tab
    page.locator("#refEdit-0").click()
    expect(page.locator("#refreshDays")).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_identification_rule_editor_adds_entries_and_previews_merge_risks(page, base_url):
    """K1.2b (ADR-0047): tanımlama kuralının girdileri düzenlenir (öncelik + öznitelik), girdi eklenir/kaldırılır;
    prova kayıtları bağ yok sayılarak eski/yeni kuralla çözer ve var olan bağların değişmediğini söyler. Bağımlı
    kuralda (C1.8, ADR-0089) üst bağlam sabit gösterilir, seçenekler sınıfın alanlarıdır; prova var olan bağımlı CI'ların
    yeni yerel anahtarını sayar."""
    page.goto(base_url + "/#/kurallar/tanimlama")
    page.wait_for_selector("#tab-tanimlama[aria-selected=true]")
    rules = page.evaluate("fetch('/api/v1/rules').then((r) => r.json())")["identification"]
    dep = next(i for i, r in enumerate(rules) if r["applies_to"] == "cmdb_ci_appl")
    expect(page.locator(".id-context").first).to_be_visible()
    page.locator(f"#idEdit-{dep}").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#idContext")).to_contain_text("Bağımlı kural")
    expect(page.locator("#idContext")).to_contain_text("Üst bağlam bu ekrandan değişmez")
    assert page.locator("#idEntries input[value=namespace]").count() == 0  # sınıfın alanı değil
    page.locator("#idAddEntry").click()
    added = page.locator("#idEntries fieldset.id-entry").last
    added.locator("input[type=number]").fill("200")
    added.locator("input[value=correlation_id]").check()
    page.locator("#ruleImpactBtn").click()
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Bağımlı kimlik provası")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("eski anahtarlar silinmez")
    expect(page.locator("#ruleCreate")).to_be_enabled()
    shot(page, "api_dependent_rule_editor")
    page.keyboard.press("Escape")
    expect(page.locator(".overlay")).to_have_count(0)
    hw = next(i for i, r in enumerate(rules) if r["applies_to"] == "cmdb_ci_hardware")
    page.locator(f"#idEdit-{hw}").focus()
    page.keyboard.press("Enter")
    entries = page.locator("#idEntries fieldset.id-entry")
    expect(entries).to_have_count(len(rules[hw]["entries"]))
    page.locator("#idAddEntry").click()
    expect(entries).to_have_count(len(rules[hw]["entries"]) + 1)
    new = entries.last
    expect(new.locator("input[type=number]")).to_be_focused()
    new.locator("input[type=number]").fill("50")
    new.locator("input[value=name]").check()
    new.locator("input[value=ip_address]").check()  # yeni öznitelik kümesi (ad tek başına zaten bir girdi)
    page.locator("#ruleImpactBtn").click()
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Tanımlama provası")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Var olan bağlar değişmez")
    expect(page.locator("#ruleCreate")).to_be_enabled()
    new.get_by_role("button", name=re.compile("girdiyi kaldır")).click()  # girdi değişti: prova yeniden istenir
    expect(page.locator("#ruleCreate")).to_be_disabled()
    shot(page, "api_identification_rule_editor")


def test_rule_exception_from_ci_detail_needs_a_second_person_and_can_be_revoked(page, base_url):
    """K1.3 (ADR-0047): öznitelik engeli CI detayında değerin yanından açılır (klavyeyle); açan kendi isteğine karar
    veremez; ikinci kişi onaylayınca uzlaştırıcı uygular ve değer sıradaki kaynağa geçer; geri alınınca değer döner."""
    from conftest import CSRF, make_client
    from scenarios import apply_pending_exceptions, make_wrong_merge

    ci, _links, tag = make_wrong_merge()
    apply_pending_exceptions()
    page.goto(base_url + f"/#/ci/{ci}")
    page.wait_for_selector("#detail.open")
    page.locator("#attr-ram summary").click()
    page.locator("#excOpen-ram").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#excChoice")).to_be_focused()
    expect(page.locator("#excChoice option:checked")).to_contain_text("vCenter (bugün kazanan)")
    page.fill("#excReason", "kısa")
    page.click("#excSubmit")
    expect(page.locator("#excResult")).to_contain_text("en az 10 karakter")
    page.fill("#excReason", "Sanallaştırma bu sunucunun belleğini yanlış bildiriyor; üretici kaydı açıldı")
    page.fill("#excDays", "14")
    page.click("#excSubmit")
    expect(page.locator("#toast")).to_contain_text("onaya gönderildi")
    expect(page.locator("#ciExceptions")).to_contain_text("Onay bekliyor")

    page.goto(base_url + "/#/kurallar/istisnalar")
    row = page.locator("#excTable tbody tr", has_text=f"wm-{tag}")
    expect(row).to_contain_text("Başka bir kural yöneticisi onaylar")  # dört göz: kendi isteğine düğme yok
    assert "null" not in page.locator("#exceptionsBox").inner_text()  # boş bölüm metin olarak yazılmaz
    assert row.locator("button").count() == 0
    sid = row.get_attribute("id").removeprefix("exc-")
    with make_client(("evren_reader", "evren_data_steward"), "arayuz-ikinci-kisi") as other:
        r = other.post(f"/api/v1/rules/exceptions/{sid}/decide", headers=CSRF, json={"decision": "approve"})
        assert r.status_code == 200, r.text
    assert "exception_applied" in apply_pending_exceptions()
    page.reload()
    row = page.locator("#excTable tbody tr", has_text=f"wm-{tag}")
    expect(row).to_contain_text("Etkin")
    expect(row).to_contain_text("gün kaldı")
    shot(page, "api_rule_exceptions")
    row.locator(f"#excRevoke-{sid}").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#excRevokeNote")).to_be_focused()
    page.fill("#excRevokeNote", "Kaynakta düzeltildi")
    page.click("#excRevokeConfirm")
    expect(page.locator("#toast")).to_contain_text("geri alındı")
    assert "exception_lifted" in apply_pending_exceptions()
    page.goto(base_url + f"/#/ci/{ci}")
    page.wait_for_selector("#detail.open")
    expect(page.locator("#attr-ram .v")).to_contain_text("16")  # değer geri geldi (16 GB / 16384 MB)


def test_queue_item_offers_ignore_and_no_merge_exceptions(page, base_url):
    """K1.3: eşleştirme kuyruğunda kural yöneticisi kaydı yok sayabilir veya bir adayla birleşmesini yasaklayabilir."""
    from scenarios import make_review_item

    item, target, _key = make_review_item()
    page.goto(base_url + f"/#/kuyruk/{item}")
    page.wait_for_selector("#detail.open")
    page.locator("#excNoMerge").click()
    expect(page.locator("#excChoice")).to_be_focused()
    assert page.locator("#excChoice option").count() == 2
    page.select_option("#excChoice", target)
    page.fill("#excReason", "Aynı adlı başka bir sunucu; seri numaraları farklı")
    page.click("#excSubmit")
    expect(page.locator("#toast")).to_contain_text("Birleştirme yasağı onaya gönderildi")
    page.locator("#excIgnore").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#excReason")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#excReason")).to_have_count(0)
    expect(page.locator("#excIgnore")).to_be_focused()  # Esc odağı açan düğmeye geri verir


def test_rule_change_is_reverted_from_rule_center_through_a_new_draft(page, base_url):
    """K1.4 (ADR-0047): yayımlanmış kural değişikliği Kural merkezi → Son kural değişiklikleri'nden açılır; "Geri alma
    taslağı…" ters işlemleri gösterip yeni taslak açar (klavyeyle); taslak geri aldığı seti gösterir ve her set gibi
    onaydan geçer."""
    import uuid

    from conftest import CSRF, make_client

    change = {"op": "set_refresh_rule", "table": "cmdb_ci_netgear", "element": "Network", "payload": {"effective_days": 4}}
    with make_client(("evren_reader", "evren_schema_designer"), "kural-yazari") as designer, \
            make_client(("evren_reader", "evren_schema_approver"), "kural-onaycisi") as approver:
        sid = designer.post("/api/v1/schema/change-sets", headers=CSRF, json={
            "name": f"Ağ tazelik süresi {uuid.uuid4().hex[:4]}", "changes": [change],
            "idempotency_key": f"t-{uuid.uuid4()}"}).json()["id"]
        designer.post(f"/api/v1/schema/change-sets/{sid}/submit", headers=CSRF, json={})
        approver.post(f"/api/v1/schema/change-sets/{sid}/approve", headers=CSRF, json={"note": "Sınama: geri alma"})
        assert approver.post(f"/api/v1/schema/change-sets/{sid}/publish", headers=CSRF, json={}).status_code == 200

    page.goto(base_url + "/#/kurallar")
    page.wait_for_selector("#recentRuleSets")
    page.locator(f"#recentRuleSets a[href='#/sema/{sid}']").click()
    page.wait_for_selector("#detail.open")
    expect(page.locator("#csDeploy")).to_contain_text("dağıtım bekleniyor")  # K1.5: yayın ≠ dağıtım
    expect(page.locator("#csRevertInfo")).to_contain_text("Veri tazeleme kuralı")
    page.locator("#csRevert").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#csRevertConfirm")).to_be_focused()
    expect(page.locator(".dialog")).to_contain_text("3 günden eskiyse")  # önceki hâl
    page.keyboard.press("Enter")
    expect(page.locator("#toast")).to_contain_text("Geri alma taslağı hazır")
    expect(page.locator("#csReverts")).to_contain_text("önceki sürüme döndürür")
    new_id = page.evaluate("location.hash").split("/")[-1]
    assert new_id != sid
    shot(page, "api_rule_revert")
    # Taslak her set gibi: hazırlayan (arayüz kullanıcısı) gönderir, başkası onaylar ve yayınlar; kural ilk hâline döner
    with make_client(("evren_reader", "evren_schema_designer"), "arayuz-testi") as me, \
            make_client(("evren_reader", "evren_schema_approver"), "kural-onaycisi") as approver:
        assert me.post(f"/api/v1/schema/change-sets/{new_id}/submit", headers=CSRF, json={}).status_code == 200
        approver.post(f"/api/v1/schema/change-sets/{new_id}/approve", headers=CSRF, json={"note": "Sınama: geri alma"})
        assert approver.post(f"/api/v1/schema/change-sets/{new_id}/publish", headers=CSRF, json={}).status_code == 200
    page.goto(base_url + f"/#/sema/{sid}")
    page.wait_for_selector("#detail.open")
    expect(page.locator("#csRevertInfo")).to_contain_text("Bu seti geri alan set")
    assert page.locator("#csRevert").count() == 0


def test_rule_center_shows_rereconciliation_progress_after_deployment(page, base_url):
    """K1.5 (ADR-0047): dağıtılan kural uygulanırken Kural merkezi ilerlemeyi söyler (uzlaştırıcının açtığı iş)."""
    import psycopg

    with psycopg.connect() as conn:
        rid = conn.execute("""INSERT INTO meta.rule_rollout (classes, total, done) VALUES ('{cmdb_ci_netgear}', 120, 45)
                              RETURNING sys_id""").fetchone()[0]
    try:
        page.goto(base_url + "/#/kurallar")
        page.wait_for_selector("#recentRuleSets")
        expect(page.locator("#rolloutRunning")).to_contain_text("45/120 CI yeniden uzlaştırıldı")
    finally:
        with psycopg.connect() as conn:
            conn.execute("UPDATE meta.rule_rollout SET done = total, status = 'done', finished_at = now() WHERE sys_id = %s",
                         (rid,))


def test_queue_bulk_decision_and_assignment_with_keyboard(page, base_url):
    """F1-29: kayıtlar klavyeyle seçilir, toplu karar önizlenir (gerekçesiz uygulanamaz), uygulanır; kayıt gruba
    atanır ve "Atanmamış" süzgecinden çıkar. Pencere Esc ile kapanır, odak açan düğmeye döner."""
    from scenarios import make_review_item

    a, _, _ = make_review_item()
    b, _, _ = make_review_item()
    page.goto(base_url + "/#/kuyruk")
    page.wait_for_selector(f"input[data-pick='{a}']")
    for item in (a, b):
        page.focus(f"input[data-pick='{item}']")
        page.keyboard.press("Space")
    expect(page.locator("#bulkCount")).to_have_text("2 kayıt seçildi")
    page.focus("#bulkDecide")
    page.keyboard.press("Enter")
    page.check("input[name=bulkDecision][value=defer]")
    page.click("#bulkPreviewBtn")
    expect(page.locator("#bulkSummary")).to_contain_text("2 kayıt: Ertelendi")
    expect(page.locator("#bulkApply")).to_be_disabled()  # gerekçe yok
    page.fill("#bulkNote", "Kaynak sahibinden yanıt bekleniyor")
    expect(page.locator("#bulkApply")).to_have_text("Uygula (2 kayıt)")
    page.click("#bulkApply")
    page.wait_for_selector("#toast.show")
    assert "2 kayıt için karar kaydedildi" in page.locator("#toast").inner_text()
    expect(page.locator("#bulkBar")).to_have_count(0)  # seçim temizlendi

    # Atama: pencere Esc ile kapanır, odak geri döner; sonra gruba atanır
    page.focus(f"input[data-pick='{a}']")
    page.keyboard.press("Space")
    page.click("#bulkAssign")
    expect(page.locator("#assignSearch")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#bulkAssign")).to_be_focused()
    page.click("#bulkAssign")
    page.wait_for_selector("#assignGroup option:nth-child(2)", state="attached")
    group = page.locator("#assignGroup option").nth(1)
    group_name = group.inner_text()
    page.select_option("#assignGroup", group.get_attribute("value"))
    page.click("#assignSave")
    page.wait_for_selector("#toast.show")
    expect(page.locator(f"tr[data-id='{a}']")).to_contain_text(group_name)
    page.select_option("#queueAssigned", "none")
    expect(page.locator(f"tr[data-id='{b}']")).to_have_count(1)
    expect(page.locator(f"tr[data-id='{a}']")).to_have_count(0)
    shot(page, "api_queue_bulk")


def test_relation_rule_and_impact_change_are_drafted_from_data_model(page, base_url):
    """F1-22: Veri modeli → İlişki kuralları'ndan kural eklenir (prova olmadan taslak yok) ve tipin etki yönü değişikliği
    var olan ilişki sayısını gösterir."""
    page.goto(base_url + "/#/veri-modeli/iliskiler")
    page.wait_for_selector("#relRules")
    expect(page.locator("#relTypes")).to_contain_text("Ebeveyn çocuğa bağımlı")
    page.click("#relRuleAdd")
    expect(page.locator("#relParent")).to_be_focused()
    page.select_option("#relParent", "cmdb_ci_appl")
    page.select_option("#relType", "Uses::Used by")
    page.select_option("#relChild", "cmdb_ci_database")
    page.fill("#relDesc", "Uygulama veritabanını kullanır")
    expect(page.locator("#ruleCreate")).to_be_disabled()
    page.click("#ruleImpactBtn")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("yeni gelen ilişkilere")
    page.click("#ruleCreate")
    expect(page.locator("#ruleDraftDone")).to_contain_text("Taslak oluşturuldu")
    assert re.fullmatch(r"#/sema/[0-9a-f]{32}", page.locator("#ruleDraftLink").get_attribute("href"))
    page.keyboard.press("Escape")

    page.locator("#relTypes tr", has_text="Instantiates::Instantiated by").get_by_role("button").click()
    page.select_option("#relImpact", "child")
    expect(page.locator("#relImpactHelp")).to_contain_text("Ebeveyn düşerse")
    page.click("#ruleImpactBtn")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("ilişkinin etki yönü değişir")
    page.keyboard.press("Escape")
    # C2.4: uygulama kipi panelden (aynı kip seçilemez; zorla kipinin provası izinsiz ilişkileri sayar)
    expect(page.locator("#relEnforcement")).to_contain_text("Uygulama kipi: Uyar")
    page.locator("#relEnforcementEdit").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#relEnfMode")).to_be_focused()
    page.select_option("#relEnfMode", "enforce")
    expect(page.locator("#relEnfHelp")).to_contain_text("yazılmaz")
    page.fill("#relEnfReason", "Eksik kurallar tamamlandı")
    page.click("#ruleImpactBtn")
    expect(page.locator("#rulePreviewNotes")).to_contain_text("Uyar → Zorla")
    expect(page.locator("#ruleCreate")).to_be_enabled()
    shot(page, "api_relation_rules")


def test_choice_lists_are_managed_from_data_model_with_keyboard(page, base_url, browser):
    """C1.8b (ADR-0090): Veri modeli → Değerler'den değer eklenir (bağımlı listede üst değerle), değer düzenlenir
    (etiket, kullanımdan kaldırma) ve kaynaktaki liste dışı yazım bir liste değerine eşlenir; prova olmadan taslak yok.
    Mobilde taşma yok."""
    import uuid as _uuid

    import psycopg

    raw = f"Sunucu-{_uuid.uuid4().hex[:6]}"
    with psycopg.connect(autocommit=True) as conn:
        ci = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, category, subcategory)
                             VALUES ('cmdb_ci_linux_server', %s, 'Hardware', %s) RETURNING sys_id""",
                          (f"web-{raw}", raw)).fetchone()[0]
    try:
        page.goto(base_url + "/#/veri-modeli/degerler")
        page.wait_for_selector("#choices-cmdb_ci-subcategory")
        # Değer ekle (bağımlı liste: üst değer zorunlu)
        page.locator("#chAdd-cmdb_ci-subcategory").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#chValue")).to_be_focused()
        page.fill("#chValue", "Rack")
        page.fill("#chLabel", "Kabin")
        page.click("#ruleImpactBtn")
        expect(page.locator(".dialog [role=alert]")).to_contain_text("seçin")
        page.select_option("#chParent", "Hardware")
        page.click("#ruleImpactBtn")
        expect(page.locator("#rulePreviewNotes")).to_contain_text("Yeni değer")
        expect(page.locator("#ruleCreate")).to_be_enabled()
        page.keyboard.press("Escape")
        # Değeri düzenle: kullanımdan kaldır
        page.locator("#choices-cmdb_ci-used_for").get_by_role("button", name="Düzenle: Eğitim").click()
        expect(page.locator("#chLabel")).to_be_focused()
        page.check("#chInactive")
        page.click("#ruleImpactBtn")
        expect(page.locator("#rulePreviewNotes")).to_contain_text("yeni seçimde sunulmaz")
        page.keyboard.press("Escape")
        # Liste dışı değerler: kaynaktaki yazım "Bilgisayar"a eşlenir
        page.click("#chUnlisted-cmdb_ci-subcategory")
        row = page.locator("#chUnlisted tr", has_text=raw)
        expect(row).to_contain_text("Donanım")
        row.locator("select").select_option("Computer")
        page.click("#ruleImpactBtn")
        expect(page.locator("#rulePreviewNotes")).to_contain_text('"Computer" olur')
        page.click("#ruleCreate")
        expect(page.locator("#ruleDraftDone")).to_contain_text("Taslak oluşturuldu")
        shot(page, "api_choice_unlisted")
        page.keyboard.press("Escape")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = ctx.new_page()
        pg.goto(base_url + "/#/veri-modeli/degerler")
        pg.wait_for_selector("#choices-cmdb_ci-subcategory")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        ctx.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))


def test_free_text_field_is_converted_and_wizard_warns_about_similar_fields(page, base_url):
    """M1.5 (F1-48): Değer listeleri'nden Evren'in serbest metin alanı seçim listesine çevrilir (aynı yazılan yazımlar
    birleşir, boş bırakılan liste dışı kalır; prova farklı yazım sayısını söyler); değeri olmayan seçim listesi boş liste
    olarak görünür; "Seçim listeli alan ekle…" sihirbazı seçim listesi işaretli açar ve benzer alan ile "tür" bilgisi
    için uyarır. Klavyeyle."""
    import uuid as _uuid

    import psycopg

    from evren_core.changeset import Change, apply_changes

    tag = _uuid.uuid4().hex[:6]
    field = f"u_yer_{tag}"
    app = APP["app"]
    md = app.state.metadata
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO meta.sys_dictionary (name, element, label_tr, internal_type, max_length)
                        VALUES ('cmdb_ci_server', %s, 'Bulunduğu yer', 'string', 255)""", (field,))
        ids = [conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                               VALUES ('cmdb_ci_linux_server', %s, jsonb_build_object(%s::text, %s::text))
                               RETURNING sys_id""", (f"yer-{tag}-{i}", field, v)).fetchone()[0]
               for i, v in enumerate(["Lobi", "lobi", "Depo"])]
    try:
        with_field = apply_changes(md, [Change("add_field", "cmdb_ci_server", field,
                                               {"type": "string", "label_tr": "Bulunduğu yer"})])
        app.state.metadata = with_field
        page.goto(base_url + "/#/veri-modeli/degerler")
        page.wait_for_selector("#choiceToolbar")
        page.locator("#choiceConvert").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#chConvField")).to_be_focused()
        page.select_option("#chConvField", label=f"Sunucu › Bulunduğu yer ({field})")
        table = page.locator("#chConvTable")
        expect(table).to_contain_text("Depo")
        expect(page.locator("#chConvTable tr", has_text="lobi").last.locator("input")).to_have_value("Lobi")
        expect(page.locator("#chConvValues")).not_to_contain_text("null")
        page.locator("#chConvTable tr", has_text="Depo").locator("input").fill("")
        page.click("#ruleImpactBtn")
        expect(page.locator("#rulePreviewNotes")).to_contain_text("3 farklı yazım")
        expect(page.locator("#rulePreviewNotes")).to_contain_text("seçim listesine çevrilir")
        expect(page.locator("#ruleCreate")).to_be_enabled()
        shot(page, "web_api_choice_convert")
        page.keyboard.press("Escape")
        # Çevrilmiş, değeri yok: boş liste görünür ve oradan değer eklenir
        app.state.metadata = apply_changes(with_field, [Change("modify_field", "cmdb_ci_server", field, {"choice": True})])
        page.reload()
        expect(page.locator(f"#choices-cmdb_ci_server-{field}-empty")).to_contain_text("henüz değeri yok")
        expect(page.locator(f"#chAdd-cmdb_ci_server-{field}")).to_be_visible()
        # Seçim listeli alan sihirbazı: seçim listesi işaretli; benzer alan ve tür uyarısı
        page.click("#choiceFieldAdd")
        expect(page.locator("#wizStepTitle")).to_contain_text("Hangi sınıf?")
        page.click("#wizNext")
        expect(page.locator("#wf0-choice")).to_be_checked()
        page.locator("#wf0-label").fill("Seri numarası bilgisi")
        expect(page.locator("#wf0-advice")).to_contain_text("serial_number")
        page.locator("#wf0-label").fill("Kiosk tipi")
        expect(page.locator("#wf0-advice")).to_contain_text("Bir tür mü anlatıyorsunuz?")
        expect(page.locator("#wf0-advice")).not_to_contain_text("Benzer alan")  # "tipi" genel sözcük: CPU tipi benzer değil
        shot(page, "web_api_field_wizard_advice")
        page.locator("#wf0-label").fill("Ekran parlaklığı")
        expect(page.locator("#wf0-advice")).to_be_hidden()
        page.keyboard.press("Escape")
    finally:
        app.state.metadata = md
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("""UPDATE cmdb.cmdb_ci SET install_status = 7, class_attributes = class_attributes - %s
                             WHERE sys_id = ANY(%s::bpchar[])""", (field, ids))
            conn.execute("DELETE FROM meta.sys_dictionary WHERE name = 'cmdb_ci_server' AND element = %s", (field,))


def test_reference_duplicates_are_mapped_to_a_canonical_with_keyboard(page, base_url):
    """M1.2 (ADR-0099): aynı ad anahtarını taşıyan gruplar "Olası mükerrerler"de görünür; Eşle… önerilen kanonik kaydı
    seçili açar, istek onaya gider (isteği açan karar veremez). Takma ad satırı işaretlidir, eşleme kaldırılabilir."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    canon, dup, mapped, target = (_uuid.uuid4().hex for _ in range(4))
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s), (%s, %s), (%s, %s)",
                     (canon, f"Web Ağ Ekibi {tag}", dup, f"WEB AG EKIBI {tag}", target, f"Web Hedef {tag}"))
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, canonical) VALUES (%s, %s, %s)",
                     (mapped, f"Web Eski Ad {tag}", target))
        member = _uuid.uuid4().hex
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, %s)",
                     (member, f"web.uye.{tag}", f"Web Üye {tag}"))
        conn.execute('INSERT INTO ref.sys_user_grmember (sys_id, "group", "user", source) VALUES (%s, %s, %s, %s)',
                     (_uuid.uuid4().hex, mapped, member, "servicenow"))
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, support_group) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"web-dup-{tag}", canon)).fetchone()[0]
    try:
        page.goto(base_url + "/#/ana-veriler/destek-gruplari")
        page.wait_for_selector("#refList table")
        page.locator("#refDuplicates summary").focus()
        page.keyboard.press("Enter")
        group = page.locator("#refDupList li", has_text=f"WEB AG EKIBI {tag}")
        expect(group).to_contain_text(f"Web Ağ Ekibi {tag}")
        expect(page.locator("#refDupCsv")).to_have_attribute("href", re.compile(r"duplicates\?format=csv$"))
        shot(page, "api_refdata_duplicates")
        group.locator("[data-alias]").focus()
        page.keyboard.press("Enter")
        checked = page.locator("input[type=radio]:checked")
        expect(checked).to_have_value(canon)                       # en çok kullanılan önerilir
        page.click("#refAliasGo")
        expect(page.locator("[role=alert]")).to_contain_text("en az 10")
        page.fill("#refAliasReason", "ServiceNow'da aynı ekip iki kez açılmış")
        page.click("#refAliasGo")
        expect(page.locator("#toast")).to_contain_text("1 eşleme onaya gönderildi")
        mine = page.locator("#refApprovalList li", has_text=f"WEB AG EKIBI {tag}")
        expect(mine).to_contain_text("Kanonik kayda eşleme")
        expect(mine).to_contain_text("Sizin isteğiniz")
        # Önceden eşlenmiş satır: işaretli, kanonik kayıt görünür, eşleme kaldırılabilir
        page.fill("#refSearch", f"Web Eski Ad {tag}")
        row = page.locator("#refList tbody tr", has_text=f"Web Eski Ad {tag}")
        expect(row).to_contain_text(f"Takma ad → Web Hedef {tag}")
        row.click()
        expect(page.locator("#detailContent")).to_contain_text(f"Web Hedef {tag}")
        expect(page.locator("#refMemberList")).to_contain_text(f"Web Üye {tag}")   # grup → üyeler (M1.3)
        expect(page.locator("#refMemberList")).to_contain_text("ServiceNow")
        page.click("#refUnalias")
        page.fill("#refUnaliasReason", "Eşleme yanlış yapılmış, iki ayrı ekip")
        page.click("#refUnaliasGo")
        expect(page.locator("#toast")).to_contain_text("onaya gönderildi")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_reference_data_is_entered_by_hand_and_csv_with_keyboard(page, base_url, browser):
    """C1.8b (ADR-0090) ve M1.1 (ADR-0098): Yönetim → Referans verileri. Grup sekmesi salt okunurdur (yetkili kaynak
    Entra ID); konum Evren'de girilir ve onaya gider; başka bir yöneticinin isteği Onayla ya da gerekçeyle Onaylama ile
    karara bağlanır; uzlaştırıcı yazınca geçmişte karar görünür; CSV önizlenir. Klavyeyle kullanılır, mobilde taşma yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb
    from scenarios import apply_pending_reference

    tag = _uuid.uuid4().hex[:6]

    def other_request(name: str) -> str:
        """Başka bir Konfigürasyon yöneticisinin açtığı konum isteği (onay bekliyor)."""
        with psycopg.connect(autocommit=True) as c:
            return c.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason, requested_by)
                                VALUES ('cmn_location', %s, 'create', %s, 'Tesis yönetiminin açılış yazısı', 'baska-yonetici')
                                RETURNING sys_id""", (_uuid.uuid4().hex, Jsonb({"name": name, "city": "Ankara"}))).fetchone()[0]

    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (_uuid.uuid4().hex, f"Web SN Ekibi {tag}"))
    approve = other_request(f"WEB-ONAY-{tag}")
    decline = other_request(f"WEB-RET-{tag}")
    try:
        # Eski adres (X1 öncesi Yönetim → Referans verileri) Ana veriler'in konum sekmesine yönlenir
        page.goto(base_url + "/#/referans-verileri")
        page.wait_for_selector("#refList table")
        expect(page.locator("#tab-cmn_location")).to_have_attribute("aria-selected", "true")
        expect(page).to_have_url(re.compile(r"#/ana-veriler/konumlar$"))
        # Grup: yetkili kaynak Entra ID; yeni kayıt ve düzenleme yok
        page.click("#tab-sys_user_group")
        expect(page).to_have_url(re.compile(r"#/ana-veriler/destek-gruplari$"))
        expect(page.locator("#refAuthority")).to_contain_text("salt okunur")
        expect(page.locator("#refAuthority")).to_contain_text("Entra ID")
        expect(page.locator("#refNew")).to_have_count(0)
        page.fill("#refSearch", f"Web SN Ekibi {tag}")
        row = page.locator("#refList tbody tr", has_text=f"Web SN Ekibi {tag}")
        expect(row).to_contain_text("ServiceNow")
        row.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#refReadOnly")).to_contain_text("yetkili kaynağı Kurum dizini (Entra ID")
        expect(page.locator("#refEdit")).to_have_count(0)
        expect(page.locator("#refActive")).to_have_count(0)
        page.keyboard.press("Escape")

        # Konum: gerekçesiz gönderilmez; gönderilen istek onay bekler, kendi isteğine karar verilemez
        page.click("#tab-cmn_location")
        expect(page.locator("#refAuthority")).to_have_count(0)
        page.locator("#refNew").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#ref-name")).to_be_focused()
        page.keyboard.type(f"Web DC {tag}")
        page.fill("#ref-city", "İstanbul")
        page.click("#refSave")
        expect(page.locator("#refEditResult [role=alert]")).to_contain_text("Gerekçe")
        page.fill("#refReason", "Yeni veri merkezi, açılış yazısı")
        page.click("#refSave")
        expect(page.locator("#toast")).to_contain_text("onaya gönderildi")
        assert f"Web DC {tag} eklendi" not in apply_pending_reference()
        mine = page.locator("#refApprovalList li", has_text=f"Web DC {tag}")
        expect(mine).to_contain_text("Sizin isteğiniz")
        expect(mine.locator("[data-approve]")).to_have_count(0)

        # Başkasının isteği: onay ve gerekçeli ret
        page.locator(f"[data-approve='{approve}']").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#toast")).to_contain_text("Onaylandı")
        assert f"WEB-ONAY-{tag} eklendi" in apply_pending_reference()
        page.click(f"[data-decline='{decline}']")
        expect(page.locator("#refDeclineNote")).to_be_focused()
        page.keyboard.type("kısa")
        page.click("#refDeclineGo")
        expect(page.locator("[role=alert]")).to_contain_text("en az 10")
        page.fill("#refDeclineNote", "Bu konum zaten Ankara kampüsünün parçası")
        page.click("#refDeclineGo")
        expect(page.locator("#toast")).to_contain_text("Onaylanmadı")
        expect(page.locator(f"[data-request='{decline}']")).to_have_count(0)

        page.fill("#refSearch", f"WEB-ONAY-{tag}")
        row = page.locator("#refList tbody tr", has_text=f"WEB-ONAY-{tag}")
        expect(row).to_contain_text("Evren")
        row.click()
        expect(page.locator("#refHistory")).to_contain_text("Uygulandı")
        expect(page.locator("#refHistory")).to_contain_text("Karar:")
        expect(page.locator("#refEdit")).to_be_visible()
        expect(page.locator("#refActive")).to_have_count(0)  # konum pasifleşmez
        if SHOTS:
            page.wait_for_timeout(500)  # panel kayarak açılır; görüntü açılış bitince
        shot(page, "api_refdata_detail")
        page.keyboard.press("Escape")

        # CSV önizleme hiçbir şey yazmaz
        page.fill("#refSearch", "")
        page.click("#refImport")
        csv = f"Ad;Şehir;Üst konum\nWEB-{tag};Ankara;\nWEB-{tag} / Salon;;WEB-{tag}\nWEB-{tag};Bursa;\n".encode()
        page.locator("#refFile").set_input_files(files=[{"name": "konumlar.csv", "mimeType": "text/csv", "buffer": csv}])
        page.click("#refPreview")
        expect(page.locator("#refImportResult [role=alert]")).to_contain_text("Gerekçe")
        page.fill("#refImportReason", "Konum envanteri, arayüz sınaması")
        page.click("#refPreview")
        expect(page.locator("#refPreviewBox")).to_contain_text("2 yeni")
        expect(page.locator("#refPreviewBox")).to_contain_text("1 tekrar")
        expect(page.locator("#refApply")).to_have_text("Uygula (2 istek)")
        shot(page, "api_refdata_import")
        page.keyboard.press("Escape")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
        pg = ctx.new_page()
        pg.goto(base_url + "/#/ana-veriler/konumlar")
        pg.wait_for_selector("#refList table")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        ctx.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM iam.principal_role WHERE principal_id = 'arayuz-testi'")


def test_servicenow_manual_edits_on_ci_and_replica_page_with_keyboard(page, base_url):
    """F1-12 (ADR-0051): ServiceNow'da elle yapılan değişiklik CI ayrıntısında (sonuç, kim, Evren değeri) ve SN
    replikası sayfasında özet olarak görünür; özet klavyeyle açılır."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        ci, name = conn.execute("""SELECT sys_id, name FROM cmdb.cmdb_ci
                                    WHERE sys_class_name IN ('cmdb_ci_linux_server', 'cmdb_ci_win_server')
                                    ORDER BY sys_id LIMIT 1""").fetchone()
        conn.execute("""INSERT INTO sync.sn_edit (ci_sys_id, sn_sys_id, attribute, sn_value, evren_value, edited_by,
                                                  edited_on, outcome, winner)
                        VALUES (%s, %s, 'os', 'RHEL 9.2 (webtest)', 'RHEL 9.4', 'ayse.demir', now(), 'reverted', 'BMC')""",
                     (ci, ci))
    try:
        page.goto(base_url + f"/#/ci/{ci}")
        edits = page.locator("#ciSnEdits")
        expect(edits).to_contain_text("Evren değeri geri yazılacak")
        expect(edits).to_contain_text("RHEL 9.2 (webtest)")
        expect(edits).to_contain_text("Evren değeri RHEL 9.4 (BMC)")
        expect(edits).to_contain_text("ayse.demir")
        page.goto(base_url + "/#/replika")
        summary = page.locator("#replicaEdits summary")
        expect(summary).to_contain_text("Evren değeriyle düzeltildi")
        summary.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#replicaEdits")).to_have_attribute("open", "")
        expect(page.locator("#replicaEdits")).to_contain_text(name)
        shot(page, "web_api_sn_manual_edits")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("ALTER TABLE sync.sn_edit DISABLE TRIGGER sn_edit_guard")
            conn.execute("DELETE FROM sync.sn_edit WHERE ci_sys_id = %s", (ci,))
            conn.execute("ALTER TABLE sync.sn_edit ENABLE TRIGGER sn_edit_guard")


def test_pending_install_ci_shows_the_request_intent(page, base_url):
    """F1-31 (ADR-0052): self-service talebinden doğan "kurulum bekliyor" CI'ı ayrıntıda talebi gösterir: durum, talep
    numarası, talep eden, istenen boyut ve otomasyon işi. Demo verisi sentetiktir."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        ci = conn.execute("""SELECT l.ci_sys_id FROM ingest.identity_link l
                              WHERE l.data_source = 'SelfService' AND l.source_key = 'SS-2026-001231' AND l.active
                           """).fetchone()[0]
    page.goto(base_url + f"/#/ci/{ci}")
    intent = page.locator("#ciIntent")
    expect(intent).to_contain_text("Kurulum bekliyor")
    expect(intent).to_contain_text("SS-2026-001231 · Yeni sunucu · Self-service talepleri")
    expect(intent).to_contain_text("Hazırlanıyor")
    expect(intent).to_contain_text("Talep eden demo.talep")
    expect(intent).to_contain_text("İstenen boyut: 8 CPU · 32 GB bellek · 300 GB disk")
    expect(intent).to_contain_text("otomasyon işi 1004231")
    intent.focus()
    expect(intent).to_be_focused()
    shot(page, "web_api_provisioning_intent")


def test_provisioning_rule_form_and_evidence_in_ci_detail(page, base_url):
    """S1.5b (ADR-0053): talep–keşif şablonu denetime göre alanları gösterir (klavyeyle değiştirilir) ve önizleme demo
    verisindeki keşfin görmediği tamamlanmış talebi bulur; CI ayrıntısında otomasyon işi kanıt olarak, talebi yoksa "tek
    başına onay sayılmaz" notuyla görünür."""
    import psycopg

    from evren_core.reference import evidence_sys_id

    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO iam.principal_role (principal_type, principal_id, role, granted_by, expires_at,
                                                        justification)
                        VALUES ('user', 'arayuz-testi', 'evren_config_manager', 'test-kurulum', now() + interval '1 hour',
                                'Arayüz testi') ON CONFLICT DO NOTHING""")
    page.goto(base_url + "/#/saglik/kurallar/yeni")
    page.select_option("#ruleTemplate", "hazirlandi-gorulmuyor")
    expect(page.locator("#ruleProvCheck")).to_have_value("not_seen")
    expect(page.locator("#ruleProvAfter")).to_be_visible()
    expect(page.locator("#ruleProvSince")).to_be_hidden()
    page.fill("#ruleProvAfter", "0")
    page.fill("#ruleQuery", "nameSTARTSWITHist-test-09")
    page.locator("#ruleQuery").press("Enter")
    expect(page.locator("#rulePreview")).to_contain_text("1 bulgu")
    expect(page.locator("#ruleSample")).to_contain_text("SS-2026-001260 talebi tamamlandı")
    check = page.locator("#ruleProvCheck")
    check.focus()
    check.select_option("no_request")  # klavye odağında seçim (Enter/ok tuşlarıyla aynı olay)
    expect(page.locator("#ruleProvSince")).to_be_visible()
    expect(page.locator("#ruleProvAfter")).to_be_hidden()
    page.keyboard.press("Escape")

    with psycopg.connect(autocommit=True) as conn:
        ci, fqdn = conn.execute("""SELECT sys_id, lower(fqdn) FROM cmdb.cmdb_ci WHERE fqdn IS NOT NULL
                                     AND sys_class_name = 'cmdb_ci_linux_server' ORDER BY name LIMIT 1""").fetchone()
        conn.execute("""INSERT INTO ref.change_evidence (sys_id, data_source, source_key, kind, number, short_description,
                                                          type, state, approval, work_start, work_end, target)
                        VALUES (%s, 'Automic', 'web-88001', 'automation', 'İş 88001', 'VM_RESIZE_LINUX', 'normal',
                                'closed', 'not_requested', now() - interval '3 hours', now() - interval '2 hours', %s)
                        ON CONFLICT DO NOTHING""", (evidence_sys_id("Automic", "web-88001"), fqdn))
    try:
        page.goto(base_url + f"/#/ci/{ci}")
        changes = page.locator("#ciChanges")
        expect(changes).to_contain_text("İş 88001")
        expect(changes).to_contain_text("Otomasyon işi")
        expect(changes).to_contain_text("Bağlı talep yok: iş tek başına onay sayılmaz")
        shot(page, "web_api_change_evidence")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("ALTER TABLE ref.change_evidence DISABLE TRIGGER change_evidence_no_delete")
            conn.execute("DELETE FROM ref.change_evidence WHERE source_key = 'web-88001'")
            conn.execute("ALTER TABLE ref.change_evidence ENABLE TRIGGER change_evidence_no_delete")


def test_grc_control_link_send_now_history_and_pause_with_keyboard(browser, operator_url):
    """A1.5 (ADR-0061): Platform operatörü hazır kontrolü GRC'deki otomatik kontrole klavyeyle bağlar (kısa gerekçe
    reddedilir), şimdi gönder ister (Enter), gönderim geçmişinde GRC kaydı ve iki sistemde aynı kanıt özeti görünür,
    duraklatılan bağda "Şimdi gönder" kapanır, Esc pencereyi kapatır; kalite kuralı/kampanya ekleme penceresi; mobil
    görünümde yatay taşma yok."""
    import hashlib
    import json

    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE state <> 'retired'")
        for i, code, name in ((101, "KTL-0101", "CMDB kapsam denetimi"), (103, "KTL-0103", "Üretim CI sahipliği")):
            o.execute("""INSERT INTO gov.grc_control (id, code, name, frequency, criticality, present)
                         VALUES (%s, %s, %s, 'monthly', 'high', true) ON CONFLICT (id) DO UPDATE SET present = true""",
                      (i, code, name))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(operator_url + "/#/kontroller")
    expect(pg.locator("#grcMode")).to_be_visible()
    row = pg.locator('#view tbody tr[data-id="CMDB-03"]')
    expect(row).to_contain_text("Bağlı değil")
    row.focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#grcUnlinked")).to_be_visible()
    pg.locator("#grcLinkNew").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#grcControlId")).to_be_focused()
    pg.select_option("#grcControlId", "103")
    pg.select_option("#grcFrequency", "monthly")
    pg.fill("#grcWhy", "kısa")
    pg.click("#grcSave")
    expect(pg.locator("#grcError")).to_contain_text("en az 10")
    expect(pg.locator("#grcWhy")).to_have_attribute("aria-invalid", "true")
    pg.fill("#grcWhy", "ISO 27001 A.5.9 denetim planı")
    pg.click("#grcSave")
    expect(pg.locator("#toast")).to_contain_text("Bağ kuruldu")
    expect(pg.locator("#detailContent")).to_contain_text("KTL-0103 Üretim CI sahipliği")
    expect(pg.locator("#detailContent")).to_contain_text("Aylık")
    expect(row).to_contain_text("KTL-0103")
    # Şimdi gönder: gerekçe yazıp Enter
    pg.locator("#grcSendNow").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#grcWhy")).to_be_focused()
    pg.keyboard.type("Denetçi ara kanıt istedi")
    pg.keyboard.press("Enter")
    expect(pg.locator("#toast")).to_contain_text("Gönderim istendi")
    expect(pg.locator("#detailContent")).to_contain_text("operator-arayuz")
    # Görev çalışanının gönderimi (burada kayıt olarak): GRC kaydı, bulgu ve iki sistemde aynı kanıt özeti
    content = {"report": "grc_control_result", "control": "CMDB-03", "status": "fail", "title": "Arayüz testi"}
    sha = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()
    with psycopg.connect(autocommit=True) as o:
        link = o.execute("SELECT sys_id FROM gov.grc_link WHERE control = 'CMDB-03' AND state = 'active'").fetchone()[0]
        snap = o.execute("""INSERT INTO insight.evidence_snapshot (kind, generated_by, collection_status, content,
                                                                  content_sha256)
                            VALUES ('grc_control', 'test', 'complete', %s, %s) RETURNING sys_id""",
                         (Jsonb(content), sha)).fetchone()[0]
        o.execute("""INSERT INTO gov.grc_delivery (link, control, grc_control_id, trigger, snapshot, sha256, status,
                                                   exceptions, body, state, grc_evidence_id, grc_evidence_sha256,
                                                   grc_execution_id, grc_finding_id, sent_at, attempts)
                     VALUES (%s, 'CMDB-03', 103, 'manual', %s, %s, 'fail', 2, '{}', 'sent', 901, %s, 77, 5, now(), 1)""",
                  (link, snap, sha, sha))
    pg.goto(operator_url + "/#/kontroller")
    pg.goto(operator_url + "/#/kontroller/CMDB-03")
    history = pg.locator("#grcHistory")
    expect(history).to_contain_text("Gönderildi")
    expect(history).to_contain_text("#77")
    expect(history).to_contain_text("bulgu #5")
    expect(history).to_contain_text("Özet iki sistemde aynı")
    expect(history.locator("a", has_text="İndir")).to_have_attribute("href", f"/api/v1/grc/evidence/{snap}?download=true")
    # Esc pencereyi kapatır; duraklatınca şimdi gönder kapanır
    pg.locator("#grcPause").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#grcWhy")).to_be_focused()
    pg.keyboard.press("Escape")
    expect(pg.locator(".overlay")).to_have_count(0)
    expect(pg.locator("#grcPause")).to_be_focused()
    pg.keyboard.press("Enter")
    pg.keyboard.type("GRC bakımı, CAB-881")
    pg.keyboard.press("Enter")
    expect(pg.locator("#detailContent")).to_contain_text("Duraklatıldı")
    expect(pg.locator("#grcSendNow")).to_be_disabled()
    # Kalite kuralı veya kampanya ekleme
    pg.locator("#grcAddControl").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#grcControlKey")).to_be_focused()
    pg.keyboard.press("Escape")
    expect(pg.locator(".overlay")).to_have_count(0)
    assert not [p for p in problems if "favicon" not in p], problems
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(operator_url + "/#/kontroller/CMDB-03")
    expect(mp.locator("#grcHistory")).to_contain_text("Gönderildi")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()
    context.close()
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE state <> 'retired'")


def test_exposure_page_for_security_reader_with_keyboard_and_mobile(page, browser, base_url):
    """A1.6 (ADR-0062): Güvenlik okuyucu Maruziyet sekmesini görür; liste kademeye göre sıralı, satır Enter ile
    açılır (kısıtlı duruş, iş etkisi, görev), Esc kapatır; kademe süzgeci düşüğü de gösterir; açılış denetim izinde;
    mobilde yatay taşma yok."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        ids = []
        for name, level, crit in (("sicak", "High", 4), ("dusuk", "Low", 0)):
            sid = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, install_status)
                                  VALUES ('cmdb_ci_linux_server', %s, 1) RETURNING sys_id""",
                               (f"000-mrz-{tag}-{name}",)).fetchone()[0]
            conn.execute("""INSERT INTO cmdb.ci_security_posture (ci_sys_id, data_source, exposure_level,
                                                                 vulnerabilities_critical, vulnerabilities_high, observed_at)
                            VALUES (%s, 'Defender', %s, %s, 0, now())""", (sid, level, crit))
            ids.append(sid)
    try:
        page.goto(base_url + "/#/maruziyet")
        expect(page.locator('#subnav a[data-route="maruziyet"]')).to_be_visible()
        expect(page.locator("#exposureCards .metric").first).to_be_visible()
        page.fill("#exposureSearch", f"000-mrz-{tag}")
        row = page.locator(f'#exposureList tbody tr[data-id="{ids[0]}"]')
        expect(row).to_contain_text("Kritik")
        expect(page.locator(f'#exposureList tbody tr[data-id="{ids[1]}"]')).to_have_count(0)  # varsayılan: orta ve üstü
        row.focus()
        page.keyboard.press("Enter")
        box = page.locator("#detailContent")
        expect(box).to_contain_text("Uç nokta güvenliği (kısıtlı)")
        expect(box).to_contain_text("4 kritik")
        expect(box).to_contain_text("Görev")
        shot(page, "web_api_exposure_detail")
        page.keyboard.press("Escape")
        expect(page.locator("#detail")).not_to_have_class("open")
        page.select_option("#exposureBand", "none")
        expect(page.locator(f'#exposureList tbody tr[data-id="{ids[1]}"]')).to_contain_text("Düşük")
        with psycopg.connect(autocommit=True) as conn:
            assert conn.execute("""SELECT count(*) FROM audit.security_event WHERE action = 'restricted_read'
                                    AND resource = 'exposure' AND principal = 'dev:arayuz-testi'""").fetchone()[0] >= 2
        mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
        mp = mobile.new_page()
        mp.goto(base_url + "/#/maruziyet")
        mp.wait_for_selector("#exposureCards .metric")
        assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        mobile.close()
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("DELETE FROM cmdb.ci_security_posture WHERE ci_sys_id = ANY(%s)", (ids,))


def test_exposure_tab_is_hidden_and_page_refuses_without_restricted_read(browser, operator_url):
    """A1.6: kısıtlı okuması olmayan kullanıcı sekmeyi görmez; doğrudan bağlantıda açıklama görür, liste istenmez."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    requests: list[str] = []
    pg.on("request", lambda r: requests.append(r.url))
    pg.goto(operator_url + "/#/ci")
    expect(pg.locator('#subnav a[data-route="ci"]')).to_be_visible()
    expect(pg.locator('#subnav a[data-route="maruziyet"]')).to_have_count(0)
    pg.goto(operator_url + "/#/maruziyet")
    expect(pg.locator("#exposureDenied")).to_contain_text("Güvenlik okuyucu")
    assert not any("/api/v1/exposure" in u for u in requests)
    context.close()


def test_ci_panel_shows_value_trust_with_reasons_by_keyboard(page, browser, base_url, monkeypatch):
    """A1.7 (ADR-0063): CI panelinde veri güveni özeti; satır özetinde Doğrulanmış/Çelişkili/Zayıf, satır Enter ile
    açılınca gerekçe; mobilde yatay taşma yok."""
    import uuid
    from datetime import UTC, datetime, timedelta

    import psycopg
    from psycopg.types.json import Jsonb

    import evren_api.trust_view as trust_view

    monkeypatch.setattr(trust_view, "breaker_states", lambda conn: {})
    tag = uuid.uuid4().hex[:6]
    name = f"000-guven-ui-{tag}"
    now = datetime.now(UTC)
    with psycopg.connect(autocommit=True) as c:
        sid = c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, ip_address, class_attributes)
                           VALUES ('cmdb_ci_linux_server', %s, '10.78.0.1', %s) RETURNING sys_id""",
                        (name, Jsonb({"ram": 8192}))).fetchone()[0]
        for ds, attrs, seen in (("BMC", {"name": name, "ip_address": "10.78.0.1", "ram": 4096}, now),
                                ("vCenter", {"name": name, "ram": 8192}, now),
                                ("Zabbix", {"ip_address": "10.78.0.1"}, now - timedelta(days=90))):
            key = f"{ds.lower()}-ui-{tag}"
            c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash,
                                                          last_seen) VALUES (%s, %s, 'cmdb_ci_linux_server', %s, 'x', %s)""",
                      (ds, key, Jsonb(attrs), seen))
            c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                         VALUES (%s, %s, %s, 'rule', 'test')""", (ds, key, sid))
        w = lambda s, r: {"source": s, "role": r, "basis": "rule", "reason": f"Uzlaştırma kuralı: {s}",  # noqa: E731
                          "observed_at": now.isoformat(), "overridden": [], "unauthorized": [], "shadow": []}
        c.execute("""INSERT INTO cmdb.ci_reconciliation_state (ci_sys_id, winners, conflicts, input_hash)
                     VALUES (%s, %s, '{}', 'test')""",
                  (sid, Jsonb({"name": w("BMC", "Discovery"), "ip_address": w("BMC", "Discovery"),
                               "ram": w("vCenter", "Virtualization")})))
    page.goto(base_url + f"/#/ci/{sid}")
    page.wait_for_selector("#detail.open")
    expect(page.locator("#trustSummary")).to_contain_text("3 değerin 1 doğrulanmış, 1 tek kaynaktan, 1 çelişkili")
    expect(page.locator("#attr-name summary")).to_contain_text("Doğrulanmış")
    expect(page.locator("#attr-ram summary")).to_contain_text("Çelişkili")
    expect(page.locator("#attr-ip_address summary")).not_to_contain_text("Doğrulanmış")  # Zabbix 90 gün önce: doğrulamaz
    page.locator("#attr-ram summary").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#attr-ram .trust")).to_contain_text("Bu alanda yetkili BMC farklı bir değer bildiriyor")
    shot(page, "web_api_ci_trust")
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + f"/#/ci/{sid}")
    mp.wait_for_selector("#trustSummary")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_changes_page_explains_risk_collisions_and_planned_vs_observed_by_keyboard(page, browser, base_url):
    """Z1.1 (ADR-0065): Değişiklikler sekmesi. Yaklaşan değişikliğin riski gerekçeleriyle (en kritik hizmet, aynı CI'da
    çakışma); Enter ile ayrıntı, Esc ile kapanış; kapanan değişiklikte planlanan ↔ gözlenen (planda olmayan komşu CI);
    CI panelinde "Ne değişti?"; mobilde yatay taşma yok."""
    import json as _json
    import uuid
    from datetime import UTC, datetime, timedelta

    import psycopg

    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("srv", "nb", "svc")}
    now = datetime.now(UTC)
    tomorrow = (now + timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
    week = now - timedelta(days=7)
    with psycopg.connect(autocommit=True) as c:
        for key, cls in (("srv", "cmdb_ci_linux_server"), ("nb", "cmdb_ci_linux_server"), ("svc", "cmdb_ci_service")):
            c.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, used_for, last_discovered, class_attributes)
                         VALUES (%s, %s, %s, %s, now(), %s)""",
                      (ids[key], cls, f"000-dgs-{tag}-{key}", "Production" if key == "svc" else None,
                       _json.dumps({"busines_criticality": "1 - most critical"} if key == "svc" else {})))
        for parent, child in (("svc", "srv"), ("srv", "nb")):
            c.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type
                          WHERE name = 'Depends on::Used by'""", (ids[parent], ids[child]))
        for num, st, sd, ed, ws, we in ((f"CHG{tag}1", "scheduled", tomorrow, tomorrow + timedelta(hours=2), None, None),
                                        (f"CHG{tag}2", "scheduled", tomorrow + timedelta(hours=1),
                                         tomorrow + timedelta(hours=3), None, None),
                                        (f"CHG{tag}3", "closed", week, week + timedelta(hours=2), week, week + timedelta(hours=2))):
            c.execute("""INSERT INTO ref.sn_change_request (sys_id, number, short_description, type, state, approval,
                                                            start_date, end_date, work_start, work_end, cmdb_ci, sys_updated_on)
                         VALUES (%s, %s, %s, 'normal', %s, 'approved', %s, %s, %s, %s, %s, now())""",
                      (uuid.uuid4().hex, num, f"Çekirdek yaması {num[-1]}", st, sd, ed, ws, we, ids["srv"]))
        for ci, attr, at, verdict, num in ((ids["srv"], "ram", week + timedelta(minutes=30), "authorized", f"CHG{tag}3"),
                                           (ids["nb"], "os_version", week + timedelta(minutes=40), "unauthorized", None),
                                           (ids["srv"], "cpu_count", now - timedelta(hours=3), "unauthorized", None)):
            c.execute("""INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                                                           data_source, observed_at, verdict, change_number)
                         VALUES (%s, 'cmdb_ci_linux_server', %s, '"1"', '"2"', 'BMC', %s, %s, %s)""", (ci, attr, at, verdict, num))
    page.goto(base_url + "/#/degisiklikler")
    expect(page.locator('#subnav a[data-route="degisiklikler"]')).to_be_visible()
    expect(page.locator("#changeCards .metric").first).to_be_visible()
    page.fill("#changeSearch", tag)
    row = page.locator(f'#changeList tbody tr[data-id="CHG{tag}1"]')
    expect(row).to_contain_text("Risk yüksek")
    expect(row).to_contain_text("1 değişiklik")
    row.focus()
    page.keyboard.press("Enter")
    box = page.locator("#detailContent")
    expect(page.locator("#changeRiskText")).to_contain_text(f"en kritiği 000-dgs-{tag}-svc")
    expect(page.locator("#changeFactors")).to_contain_text("aynı CI'da CHG")
    expect(page.locator("#changeCollisions")).to_contain_text(f"CHG{tag}2")
    expect(box).to_contain_text("Henüz uygulanmadı")
    shot(page, "web_api_changes_risk")
    page.keyboard.press("Escape")
    expect(page.locator("#detail")).not_to_have_class(re.compile(r"\bopen\b"))
    page.get_by_role("button", name="Son 30 günde kapanan").focus()
    page.keyboard.press("Enter")
    closed = page.locator(f'#changeList tbody tr[data-id="CHG{tag}3"]')
    expect(closed).to_contain_text("Planda olmayan değişiklik")
    closed.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#changeVerification")).to_contain_text("planda olmayan 1 bağlı CI'da yetkisiz değişiklik")
    expect(page.locator("#changeObservations")).to_contain_text(f"000-dgs-{tag}-nb")
    shot(page, "web_api_changes_verification")
    page.goto(base_url + f"/#/ci/{ids['srv']}")
    expect(page.locator("#ciRecentSummary")).to_contain_text(
        "Son 72 saatte bu CI'da ve bağımlılıklarında 1 gözlenen değişiklik (1 yetkisiz)")
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + "/#/degisiklikler")
    mp.wait_for_selector("#changeCards .metric")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_what_if_scenario_degrades_through_cluster_and_shows_single_points_by_keyboard(page, browser, base_url):
    """Z1.2 (ADR-0066): Senaryo sekmesi. Kümenin bir üyesi düşünce hizmet kapasite kaybıyla çalışır; konum seçilince iki
    üye de düşer ve hizmet kesilir. CI aramasında Enter ekler, Esc temizler. Hizmet panelinde tek hata noktaları (küme;
    yedeksiz hizmette "yedeklilik modellenmemiş olabilir"); CI panelinden senaryo açılır; mobilde yatay taşma yok."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("loc", "s1", "s2", "s3", "cluster", "svc", "svc2")}
    with psycopg.connect(autocommit=True) as c:
        c.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s)", (ids["loc"], f"000-sen-dc-{tag}"))
        for key, cls in (("s1", "cmdb_ci_linux_server"), ("s2", "cmdb_ci_linux_server"), ("s3", "cmdb_ci_linux_server"),
                         ("cluster", "cmdb_ci_cluster"), ("svc", "cmdb_ci_service"), ("svc2", "cmdb_ci_service")):
            c.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, used_for, location, last_discovered,
                                                   class_attributes)
                         VALUES (%s, %s, %s, %s, %s, now(), %s)""",
                      (ids[key], cls, f"000-sen-{tag}-{key}", "Production" if key.startswith("svc") else None,
                       ids["loc"] if key in ("s1", "s2") else None,
                       '{"busines_criticality": "1 - most critical"}' if key == "svc" else "{}"))
        for parent, child, rel in (("s1", "cluster", "Cluster of::Cluster"), ("s2", "cluster", "Cluster of::Cluster"),
                                   ("svc", "cluster", "Depends on::Used by"), ("svc2", "s3", "Depends on::Used by")):
            c.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type
                          WHERE name = %s""", (ids[parent], ids[child], rel))
    page.goto(base_url + "/#/senaryo")
    expect(page.locator('#subnav a[data-route="senaryo"]')).to_have_attribute("aria-current", "page")
    page.locator("#scenarioSearch").fill(f"000-sen-{tag}-s1")
    expect(page.locator("#scenarioSearchResults")).to_contain_text(f"000-sen-{tag}-s1")
    page.locator("#scenarioSearch").press("Enter")
    expect(page.locator("#scenarioChosen")).to_contain_text(f"000-sen-{tag}-s1")
    page.locator("#scenarioRun").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#scenarioSummary")).to_contain_text("1 hizmet kapasite kaybıyla çalışır")
    expect(page.locator("#scenarioServices")).to_contain_text(f"000-sen-{tag}-svc")
    expect(page.locator("#scenarioGroups")).to_contain_text("2 üyeden 1 tanesi düşüyor")
    expect(page.locator("#scenarioResult")).not_to_contain_text("null")  # boş öğe metne dönüşmez
    # Z1.2b: neden ve zincir, varsayım, güvenilirlik, öneriler
    expect(page.locator("#scenarioServices")).to_contain_text("kesilmiyor, kapasitesi azalıyor")
    expect(page.locator("#scenarioServices ol.chain li")).to_have_count(3)
    expect(page.locator("#scenarioServices")).to_contain_text("2 üyeden 1 tanesi düşüyor; en az 1 üye gerekir")
    expect(page.locator("#scenarioScope")).to_contain_text("Varsayım: 1 CI aynı anda çalışmıyor")
    expect(page.locator("#scenarioConfidence")).to_contain_text("Güvenilirlik: Yüksek")
    expect(page.locator("#scenarioActions")).to_contain_text("kalan üyelerin yükü")
    shot(page, "web_api_scenario_degraded")
    # Esc arama kutusunu temizler; seçilen CI çıkarılır, yerine konum seçilir
    page.locator("#scenarioSearch").fill("000-sen")
    expect(page.locator("#scenarioSearchResults li").first).to_be_visible()
    page.locator("#scenarioSearch").press("Escape")
    expect(page.locator("#scenarioSearchResults li")).to_have_count(0)
    page.get_by_role("button", name=f"000-sen-{tag}-s1 senaryodan çıkar").click()
    page.locator("#scenarioLocation").fill(f"000-sen-dc-{tag}")
    expect(page.locator("#scenarioLocationResults")).to_contain_text(f"000-sen-dc-{tag}")
    page.locator("#scenarioLocation").press("Enter")
    expect(page.locator("#scenarioPlace")).to_contain_text(f"Konum: 000-sen-dc-{tag}")
    page.locator("#scenarioRun").click()
    expect(page.locator("#scenarioSummary")).to_contain_text("hizmet kesilir")
    expect(page.locator("#scenarioSummary")).to_contain_text(f"En kritik kesilen hizmet: 000-sen-{tag}-svc")
    expect(page.locator("#scenarioServices")).to_contain_text("kalan üye yetmiyor")
    shot(page, "web_api_scenario_location")
    # Temizle: klavyeyle; seçimler, sonuç ve konum sıfırlanır, odak arama kutusuna döner
    page.locator("#scenarioClear").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#scenarioResult")).to_be_empty()
    expect(page.locator("#scenarioChosen")).to_contain_text("Henüz CI ya da konum seçilmedi")
    expect(page.locator("#scenarioSearch")).to_be_focused()
    expect(page.locator("#scenarioStatus")).to_have_text("Senaryo temizlendi.")
    # Hizmet paneli: tek hata noktası kümedir (üyelerden biri tek başına kesmez)
    page.goto(base_url + f"/#/ci/{ids['svc']}")
    expect(page.locator("#ciSpof")).to_contain_text(f"000-sen-{tag}-cluster")
    expect(page.locator("#ciSpof")).to_contain_text("Hizmete doğrudan bağlı")
    expect(page.locator("#ciSpof")).not_to_contain_text(f"000-sen-{tag}-s1")
    page.goto(base_url + f"/#/ci/{ids['svc2']}")
    expect(page.locator("#ciSpofText")).to_contain_text("yedeklilik CMDB'de modellenmemiş olabilir")
    # Sunucu panelinden senaryo: CI önceden eklenmiş, sonuç hemen
    page.goto(base_url + f"/#/ci/{ids['s3']}")
    expect(page.locator("#ciSpofBox")).to_be_empty()
    page.locator("#ciScenario").click()
    expect(page.locator("#scenarioSummary")).to_contain_text("1 hizmet kesilir (1 tanesi üretimde)")
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + f"/#/senaryo/{ids['s3']}")
    mp.wait_for_selector("#scenarioSummary")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


@pytest.fixture(scope="module")
def policy_manager_url():
    """Politika yöneticisi oturumu (Z1.3, ADR-0067)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all",
                                  "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_policy_manager,evren_reader",
                                  "EVREN_DEV_USER": "politika-arayuz", "EVREN_DEV_NAME": "Politika Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_policy_page_adds_freeze_period_with_preview_and_draft_by_keyboard(browser, policy_manager_url):
    """Z1.3 (ADR-0067): Politikalar sayfası. Dönem ekle → "Etkiyi gör" (yaklaşan değişikliklerin riski) → taslak; taslak
    bekleyen değişiklik olarak görünür. Onay kuralları ve eşik pencereleri prova yapar ve Esc ile kapanır; yayın yok.
    Değişiklikler sayfasında takvimi düzenleme bağlantısı. Konsol hatası ve mobilde yatay taşma yok."""
    import uuid as _uuid

    tag = _uuid.uuid4().hex[:6]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(policy_manager_url + "/#/politikalar")
    expect(pg.locator('#subnav a[data-route="politikalar"]')).to_have_attribute("aria-current", "page")
    # Genel bakış (Z1.3b … V2): panelden düzenlenebilen 17 politika (devredilenler bu sınamada açık); kart klavyeyle açılır
    expect(pg.locator("#policyCards article")).to_have_count(17)
    expect(pg.locator("#policyCard-admission")).to_contain_text("CMDB'ye alma")
    expect(pg.locator("#policyCard-observation")).to_contain_text("Kaynak gözlemi")
    expect(pg.locator("#policyCard-retention")).to_contain_text("geri alınamaz")
    shot(pg, "web_api_policy_overview")
    pg.locator("#policyOpen-change_risk").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#policyTitle")).to_have_text("Değişiklik politikası")
    expect(pg.locator("#policyFreeze")).to_contain_text("Yıl sonu dondurması")
    expect(pg.locator("#policyApproval")).to_contain_text("Gerekir")
    # Dönem ekle: klavyeyle aç, doldur, prova, taslak
    pg.locator("#freezeAdd").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#freezeName")).to_be_focused()
    pg.keyboard.type(f"Test dönemi {tag}")
    pg.locator("#freezeStart").fill("2031-07-01T00:00")
    pg.locator("#freezeEnd").fill("2031-07-05T00:00")
    expect(pg.locator("#ruleCreate")).to_be_disabled()
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewNotes")).to_contain_text("Yayınlanınca hemen geçerli olur")
    shot(pg, "web_api_policy_preview")
    expect(pg.locator("#ruleCreate")).to_be_enabled()
    pg.locator("#freezeEnd").fill("2031-07-06T00:00")  # girdi değişince prova yeniden istenir
    expect(pg.locator("#ruleCreate")).to_be_disabled()
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#ruleCreate")).to_be_enabled()
    pg.locator("#ruleCreate").click()
    expect(pg.locator("#ruleDraftDone")).to_contain_text("Taslak oluşturuldu")
    pg.keyboard.press("Escape")
    expect(pg.locator("#policyPending")).to_contain_text(f"Dondurma takvimi: Test dönemi {tag} eklenir")
    # Hatalı girdi: bitiş başlangıçtan önce → prova yapılmaz, açıklama
    pg.locator("#freezeAdd").click()
    pg.locator("#freezeName").fill("Ters dönem")
    pg.locator("#freezeStart").fill("2031-08-05T00:00")
    pg.locator("#freezeEnd").fill("2031-08-01T00:00")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewBox")).to_contain_text("Bitiş başlangıçtan sonra olmalı")
    pg.keyboard.press("Escape")
    # Onay kuralları: Orta riskte onayı kaldır → prova
    pg.locator("#approvalEdit").click()
    expect(pg.locator("#approvalRequired-high")).to_be_focused()
    pg.locator("#approvalRequired-medium").uncheck()
    expect(pg.locator("#approvalGroupSearch-medium")).to_be_hidden()
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewNotes")).to_be_visible()
    shot(pg, "web_api_policy_approval")
    pg.keyboard.press("Escape")
    # Eşikler: değişiklik yoksa uyarı; bayat gün değişince prova
    pg.locator("#thresholdEdit").click()
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewBox")).to_contain_text("Hiçbir eşik değişmedi")
    pg.locator("#thStaleDays").fill("45")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewNotes")).to_be_visible()
    pg.keyboard.press("Escape")
    pg.goto(policy_manager_url + "/#/degisiklikler")
    expect(pg.locator("#changePolicyLink")).to_have_attribute("href", "#/politikalar/change_risk")
    # Öteki politika (Z1.3b): görev önceliği — form sunucunun tanımından, sınır denetimi, önce → sonra provası
    pg.goto(policy_manager_url + "/#/politikalar/priority")
    expect(pg.locator("#policyTitle")).to_have_text("Görev önceliği")
    expect(pg.locator("#policySection-due_days")).to_contain_text("Öncelik 1: 3 gün")
    expect(pg.locator("#policyFixed")).to_contain_text("Yapısal alanlar")
    shot(pg, "web_api_policy_priority")
    pg.locator("#policyEdit-due_days").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#pf-due_days-1")).to_be_focused()
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewBox")).to_contain_text("Hiçbir değer değişmedi")
    pg.locator("#pf-due_days-2").fill("400")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewBox")).to_contain_text("1 ile 365 arasında")
    pg.locator("#pf-due_days-2").fill("5")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewDiff")).to_contain_text("Öncelik 2")
    expect(pg.locator("#policyPreviewDiff")).to_contain_text("5 gün")
    expect(pg.locator("#policyPreviewNotes")).to_contain_text("yeni görevlerin süresi 7 → 5 gün")
    shot(pg, "web_api_policy_generic_preview")
    expect(pg.locator("#ruleCreate")).to_be_enabled()
    pg.keyboard.press("Escape")
    expect(pg.locator("#policyEdit-due_days")).to_be_focused()
    # Satır biçimi: saklama tabloları (her tablo bir alan grubu); kısaltma yüksek etki
    pg.goto(policy_manager_url + "/#/politikalar/retention")
    pg.locator("#policyEdit-tables").click()
    expect(pg.locator("fieldset.policy-row").first).to_contain_text("CI değişim geçmişi")
    pg.locator("#pf-tables-0-online_months").fill("18")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewResult")).to_have_class(re.compile("warn"))
    expect(pg.locator("#policyPreviewNotes")).to_contain_text("Geri alınamaz")
    pg.keyboard.press("Escape")
    pg.locator("#policyBack").click()
    expect(pg.locator("#policyCards")).to_be_visible()
    assert not problems, problems
    context.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    for route, ready in (("politikalar", "#policyCards"), ("politikalar/change_risk", "#policyFreeze"),
                         ("politikalar/alerts", "#policySections")):
        mp.goto(policy_manager_url + f"/#/{route}")
        mp.wait_for_selector(ready)
        assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), route
    mobile.close()


def test_lifecycle_radar_drills_down_and_catalog_row_is_edited_by_keyboard(browser, policy_manager_url):
    """Z1.4 (ADR-0068): radar desteği biten sunucuyu ve dayandığı kritik hizmeti gösterir; ürün satırından CI listesine,
    CI ayrıntısında yaşam sonu satırı; katalogda ürün başına düzenleme (ek sözleşme tarihi) ve yeni ürün ekleme
    klavyeyle, provalı; mobilde yatay taşma yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        srv = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                              VALUES ('cmdb_ci_win_server', %s, %s) RETURNING sys_id""",
                           (f"web-ys-{tag}", Jsonb({"os": "Windows Server 2012 R2 Standard"}))).fetchone()[0]
        svc = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, class_attributes)
                              VALUES ('cmdb_ci_service_auto', %s, 'Production', %s) RETURNING sys_id""",
                           (f"web-ys-hizmet-{tag}", Jsonb({"busines_criticality": "1 - most critical"}))).fetchone()[0]
        conn.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                        SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = 'Depends on::Used by'""", (svc, srv))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(policy_manager_url + "/#/yasam-sonu")
    expect(pg.locator('#subnav a[data-route="yasam-sonu"]')).to_have_attribute("aria-current", "page")
    expect(pg.locator("#lifecycleSummary")).to_contain_text("desteği bitti")
    expect(pg.locator("#lifecycleCards")).to_contain_text("Desteği bitti")
    expect(pg.locator("#lifecycleServices")).to_contain_text(f"web-ys-hizmet-{tag}")
    expect(pg.locator("#lifecycleServices")).to_contain_text("Windows Server 2012 R2")
    shot(pg, "web_api_lifecycle_radar")
    # Ürün satırından CI listesine (klavyeyle)
    link = pg.get_by_role("link", name="Windows Server 2012 R2:", exact=False).first
    link.focus()
    pg.keyboard.press("Enter")
    pg.wait_for_function("location.hash.startsWith('#/ci/kapsam=yasam-sonu.windows-server-2012-r2')")
    expect(pg.locator("#view")).to_contain_text(f"web-ys-{tag}")
    pg.goto(policy_manager_url + f"/#/ci/{srv}")
    expect(pg.locator("#ciLifecycle")).to_contain_text("Windows Server 2012 R2: desteği bitti (10.10.2023)")
    # Katalog: ürün başına düzenleme — ek sözleşme tarihi, prova, taslak
    pg.goto(policy_manager_url + "/#/politikalar/lifecycle")
    expect(pg.locator("#policyTitle")).to_have_text("Yaşam sonu kataloğu")
    expect(pg.locator("#policyRows-products")).to_contain_text("Windows Server 2012 R2")
    pg.locator("#policyRowEdit-products-0").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#pf-products-0-support_end")).to_be_focused()
    pg.locator("#pf-products-0-extended_until").fill("2029-12-31")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewDiff")).to_contain_text("31.12.2029")
    expect(pg.locator("#policyPreviewNotes")).to_contain_text("CI sayıları")
    shot(pg, "web_api_lifecycle_catalog_preview")
    pg.keyboard.press("Escape")
    expect(pg.locator("#policyRowEdit-products-0")).to_be_focused()
    # Yeni ürün: ad, tür, aranan metin, tarih; prova; eksik bilgide açıklama
    pg.locator("#policyAdd-products").click()
    pg.locator("#pf-products-yeni-label").fill(f"Ubuntu 18.04 {tag}")
    pg.locator("#pf-products-yeni-support_end").fill("2023-05-31")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#rulePreviewBox")).to_contain_text("aranan metin ya da sürüm öneki")
    pg.locator("#pf-products-yeni-match-0-contains").fill(f"ubuntu 18 04 {tag}")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewDiff")).to_contain_text(f"Ubuntu 18.04 {tag}")
    expect(pg.locator("#ruleCreate")).to_be_enabled()
    pg.keyboard.press("Escape")
    assert not problems, problems
    context.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    for route, ready in (("yasam-sonu", "#lifecycleCards"), ("politikalar/lifecycle", "#policyRows-products")):
        mp.goto(policy_manager_url + f"/#/{route}")
        mp.wait_for_selector(ready)
        assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), route
    mobile.close()


def test_cost_page_shares_infrastructure_and_bulk_update_by_keyboard(browser, base_url):
    """Z1.4b (ADR-0069): ortak sunucunun maliyeti iki hizmete eşit paylaşılır; kapsama eksik CI'ı söyler ve CI listesine
    iner; "Toplu güncelle…" penceresi klavyeyle açılır, önizleme önce → sonra gösterir, onay düzenleme isteği açar;
    mobilde yatay taşma yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        def ci(cls: str, name: str, cost: float | None = None, attrs: dict | None = None) -> str:
            return conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, cost, cost_cc, class_attributes)
                                   VALUES (%s, %s, 'Production', %s, %s, %s) RETURNING sys_id""",
                                (cls, name, cost, "TRY" if cost is not None else None, Jsonb(attrs or {}))).fetchone()[0]
        shared = ci("cmdb_ci_linux_server", f"web-mt-ortak-{tag}", 800)
        missing = ci("cmdb_ci_linux_server", f"web-mt-eksik-{tag}")
        svc_a = ci("cmdb_ci_service_auto", f"web-mt-a-{tag}", None, {"busines_criticality": "1 - most critical"})
        svc_b = ci("cmdb_ci_service_auto", f"web-mt-b-{tag}", None, {"busines_criticality": "3 - less critical"})
        for parent, child in ((svc_a, shared), (svc_b, shared), (svc_b, missing)):
            conn.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                            SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = 'Depends on::Used by'""",
                         (parent, child))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR", accept_downloads=True)
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(base_url + "/#/maliyet")
    expect(pg.locator('#subnav a[data-route="maliyet"]')).to_have_attribute("aria-current", "page")
    expect(pg.locator("#costSummary")).to_contain_text("Aylık toplam")
    expect(pg.locator("#costCards")).to_contain_text("Kapsama")
    row_b = pg.locator("tr", has_text=f"web-mt-b-{tag}")
    expect(row_b).to_contain_text("400,00 TRY")
    expect(row_b).to_contain_text("%50")
    expect(pg.locator("tr", has_text=f"web-mt-a-{tag}")).to_contain_text("400,00 TRY")
    shot(pg, "web_api_cost")
    # Eksik CI'a iniş (klavyeyle)
    link = pg.get_by_role("link", name=f"web-mt-b-{tag}: maliyeti eksik 1 CI'ı listele")
    link.focus()
    pg.keyboard.press("Enter")
    pg.wait_for_function(f"location.hash === '#/ci/kapsam=maliyet-eksik.{svc_b}'")
    expect(pg.locator("#view")).to_contain_text(f"web-mt-eksik-{tag}")
    # Eksik maliyet dosyası indirilir; toplu güncelleme klavyeyle
    pg.goto(base_url + "/#/maliyet")
    with pg.expect_download() as dl:
        pg.locator("#costTemplate").click()
    assert "sys_id;Ad (bilgi)" in Path(dl.value.path()).read_text(encoding="utf-8-sig")
    try:
        pg.locator("#costBulk").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#bulkFile")).to_be_focused()
        pg.locator("#bulkFile").set_input_files(files=[{"name": "maliyet.csv", "mimeType": "text/csv",
                                                        "buffer": f"sys_id;cost;cost_cc\n{missing};75,5;TRY\n".encode()}])
        pg.locator("#bulkPreview").click()
        expect(pg.locator("#bulkPreviewBox")).to_contain_text("Maliyet: boş → 75.5")
        expect(pg.locator("#bulkCommit")).to_be_focused()
        shot(pg, "web_api_bulk_edit_preview")
        pg.keyboard.press("Enter")
        expect(pg.locator("#bulkDone")).to_contain_text("1 CI için düzenleme kaydedildi")
        pg.keyboard.press("Escape")
        expect(pg.locator("#costBulk")).to_be_focused()  # sayfa yenilense de odak düğmeye döner
        assert not problems, problems
        with psycopg.connect() as conn:
            assert conn.execute("SELECT attributes->>'cost' FROM ingest.manual_edit WHERE ci_sys_id = %s",
                                (missing,)).fetchone()[0] == "75.5"
    finally:
        context.close()
        # Bekleyen istek sonraki testlerin uzlaştırma turuna karışmasın (uygulama API testinde sınanıyor)
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE ingest.manual_edit SET status = 'rejected', result_note = 'Test sonu: uygulanmadı', "
                         "applied_at = now() WHERE ci_sys_id = %s AND status = 'pending'", (missing,))
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + "/#/maliyet")
    mp.wait_for_selector("#costCards")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_ai_governance_page_shows_gate_assessment_and_iso_mapping(browser, policy_manager_url):
    """Z1.5 (ADR-0070): Yapay zekâ ekranı kullanımın kapıdan geçtiğini, etki değerlendirmesini, onaylı modeli, YZ
    kontrollerini ve (açılır bölümde) ISO/IEC 42001 eşlemesini gösterir; politikada değerlendirme satırı klavyeyle
    düzenlenir ve provası kapının kararını söyler; mobilde yatay taşma yok."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(policy_manager_url + "/#/yapay-zeka")
    expect(pg.locator('#subnav a[data-route="yapay-zeka"]')).to_have_attribute("aria-current", "page")
    expect(pg.locator("#aiSummary")).to_contain_text("yapay zekâ kullanımı açık")
    expect(pg.locator("#aiUse-kurum-asistani")).to_contain_text("Kapıdan geçiyor")
    expect(pg.locator("#aiUse-kurum-asistani")).to_contain_text("Kalan risk: Düşük")
    expect(pg.locator("#aiModels")).to_contain_text("Kurum dil modeli")
    expect(pg.locator("#aiControls")).to_contain_text("YZ-01")
    expect(pg.locator("#aiIso")).to_be_hidden()
    pg.locator("#aiIsoBox summary").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#aiIso")).to_contain_text("A.5.2")
    shot(pg, "web_api_ai_governance")
    # Politika: değerlendirmenin gözden geçirme tarihi bugünden önceye çekilirse prova kapının kapanacağını söyler
    pg.goto(policy_manager_url + "/#/politikalar/ai_governance")
    expect(pg.locator("#policyTitle")).to_have_text("Yapay zekâ yönetişimi")
    pg.locator("#policyRowEdit-assessments-0").focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#pf-assessments-0-assessed_on")).to_be_focused()
    pg.locator("#pf-assessments-0-assessed_on").fill("2026-01-01")
    pg.locator("#pf-assessments-0-next_review").fill("2026-02-01")
    pg.locator("#ruleImpactBtn").click()
    expect(pg.locator("#policyPreviewNotes")).to_contain_text("kapıdan geçemeyecek")
    shot(pg, "web_api_ai_policy_preview")
    pg.keyboard.press("Escape")
    expect(pg.locator("#policyRowEdit-assessments-0")).to_be_focused()
    # G1 (ADR-0107): kullanım GRC'deki yapay zekâ sistemi kaydına panelden bağlanır (kod alanı)
    pg.locator("#policyEdit-uses").click()
    expect(pg.locator("#pf-uses-kurum-asistani-grc_system")).to_be_visible()
    pg.keyboard.press("Escape")
    assert not problems, problems
    context.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(policy_manager_url + "/#/yapay-zeka")
    mp.wait_for_selector("#aiCards")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_ai_governance_page_shows_grc_linked_use_and_unreadable_grc(browser, policy_manager_url):
    """G1 (ADR-0107): GRC kaydına bağlı kullanımda kayıt (risk sınıfı, yaşam döngüsü, gözden geçirme) ve "GRC: <risk>"
    rozeti görünür; bölüm notu son okumayı gün, ay, yıl ve saatle yazar. GRC okunamazsa not uyarıya döner ve yerel
    değerlendirmeye düşüldüğü yazılır. Yanıt sunucudan alınıp yalnız GRC alanları değiştirilir (paylaşılan veritabanına
    politika yayımlanmaz; arka uç tarafı API testinde)."""
    import json

    def linked(available: bool):
        def handle(route):
            body = route.fetch().json()
            use = next(u for u in body["uses"] if u["id"] == "kurum-asistani")
            use["grc_system"] = "YZS-0003"
            if available:
                use["assessment_source"] = "grc"
                use["grc_record"] = {"code": "YZS-0003", "name": "Evren kurum asistanı", "lifecycle": "production",
                                     "lifecycle_tr": "üretim", "risk_class": "limited", "risk_class_tr": "sınırlı riskli",
                                     "review_date": "2027-06-01", "last_evaluated_on": "2026-11-20", "human_oversight": True}
            else:
                use["assessment_source"] = "local_fallback"
                use["grc_record"] = None
            body["grc"] = {"available": available, "records": 3 if available else 0, "linked": 1,
                           "fallback": 0 if available else 1, "synced_at": "2026-12-04T05:28:55+00:00" if available else None,
                           "tried_at": "2026-12-04T05:28:55+00:00",
                           "note": None if available else "GRC kaynağı makine anahtarına kapalı (403)."}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        return handle

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.route("**/api/v1/ai/governance", linked(True))
    pg.goto(policy_manager_url + "/#/yapay-zeka")
    expect(pg.locator("#aiGrc-kurum-asistani")).to_contain_text("GRC kaydı YZS-0003 (Evren kurum asistanı): sınırlı riskli, üretim")
    expect(pg.locator("#aiGrc-kurum-asistani")).to_contain_text("gözden geçirme 01.06.2027")
    expect(pg.locator("#aiUse-kurum-asistani")).to_contain_text("GRC: sınırlı riskli")
    expect(pg.locator("#aiGrcNote")).to_contain_text("1 kullanımın değerlendirmesini GRC Platformu")
    expect(pg.locator("#aiGrcNote")).to_contain_text("son okuma 04.12.2026")
    expect(pg.locator("#aiGrcNote")).not_to_contain_text("T05")
    expect(pg.locator("#aiGrcNote")).not_to_have_class(re.compile(r"\bwarn\b"))
    shot(pg, "web_api_ai_grc")
    pg.unroute("**/api/v1/ai/governance")
    pg.route("**/api/v1/ai/governance", linked(False))
    pg.reload()
    expect(pg.locator("#aiGrcNote")).to_have_class(re.compile(r"\bwarn\b"))
    expect(pg.locator("#aiGrcNote")).to_contain_text("kayıtlar okunamıyor: GRC kaynağı makine anahtarına kapalı (403).")
    expect(pg.locator("#aiGrc-kurum-asistani")).to_contain_text("okunamadı; yerel etki değerlendirmesi kullanılıyor")
    assert not problems, problems
    context.close()


@pytest.fixture(scope="module")
def license_manager_url():
    """Lisans yöneticisi oturumu (Z1.6, ADR-0071)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_license_manager",
                                  "EVREN_DEV_USER": "lisans-arayuz", "EVREN_DEV_NAME": "Lisans Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_licenses_page_entitlement_lifecycle_by_keyboard(browser, license_manager_url):
    """Z1.6 (ADR-0071): Lisanslar ekranı ürünün uyumunu ve kullanan CI'lara inişi gösterir; hak klavyeyle eklenir,
    gerekçeyle değiştirilir (geçmişte önce → sonra), emekliye ayrılır; CSV önizlemesi formül hücresini reddeder ve
    yalnız hatasız satırı yükler; mobilde yatay taşma yok. Okuyucu sekmeyi görmez."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        for i in (1, 2):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES (%s, %s, %s)",
                         ("cmdb_ci_linux_server", f"web-lis-{i}-{tag}",
                          Jsonb({"os": "Red Hat Enterprise Linux 9.4", "cpu_core_count": 4})))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(license_manager_url + "/#/lisanslar")
        expect(pg.locator('#subnav a[data-route="lisanslar"]')).to_have_attribute("aria-current", "page")
        expect(pg.locator("#licCards")).to_contain_text("Hak yetmiyor")
        rhel = pg.locator('tr[data-id="p:rhel"]')
        expect(rhel).to_contain_text("Kurulum")
        expect(pg.locator('tr[data-id="p:microsoft-365"]')).to_contain_text("CMDB'den ölçülemez")
        shot(pg, "web_api_licenses")
        # Ürün ayrıntısı klavyeyle; kullanan CI'lara iniş
        rhel.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#licProductStatus")).to_be_visible()
        pg.locator("#licProductCis").focus()
        pg.keyboard.press("Enter")
        pg.wait_for_function("location.hash === '#/ci/kapsam=lisans.rhel'")
        expect(pg.locator("#view")).to_contain_text(f"web-lis-1-{tag}")
        expect(pg.locator("#view")).to_contain_text(f"web-lis-2-{tag}")
        # Hak ekle (klavye)
        pg.goto(license_manager_url + "/#/lisanslar")
        pg.locator("#licAdd").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entProduct")).to_be_focused()
        pg.locator("#entProduct").select_option("rhel")
        expect(pg.locator("#entMetric")).to_contain_text("Kurulum")
        pg.locator("#entName").fill(f"RHEL abonelik {tag}")
        pg.locator("#entRights").fill("10")
        pg.locator("#entType").select_option("subscription")
        pg.locator("#entSave").click()
        expect(pg.locator("#entResult")).to_contain_text("Abonelikte bitiş tarihi gerekli")
        pg.locator("#entEnd").fill("2027-06-30")
        pg.locator("#entSupplier").fill("TED-0012")
        pg.locator("#entSave").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#detailTitle")).to_have_text(f"RHEL abonelik {tag}")
        expect(pg.locator("#entHistory")).to_contain_text("Oluşturuldu")
        # Gerekçeli değişiklik: geçmişte önce → sonra
        pg.locator("#entEdit").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entRights")).to_be_focused()
        pg.locator("#entRights").fill("12")
        pg.locator("#entSave").click()
        expect(pg.locator("#entResult")).to_contain_text("gerekçesini yazın")
        expect(pg.locator("#entWhy")).to_be_focused()
        pg.locator("#entWhy").fill("Ek satın alma faturası 2026/118")
        pg.keyboard.press("Tab")
        pg.locator("#entSave").click()
        expect(pg.locator("#entHistory")).to_contain_text("Adet: 10 → 12")
        shot(pg, "web_api_license_entitlement")
        # Emekliye ayır (Esc pencereyi kapatır, odak düğmeye döner)
        pg.locator("#entRetire").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entRetireReason")).to_be_focused()
        pg.keyboard.press("Escape")
        expect(pg.locator("#entRetire")).to_be_focused()
        pg.keyboard.press("Enter")
        pg.locator("#entRetireReason").fill("Sözleşme feshedildi, hak iade edildi.")
        pg.locator("#entRetireGo").click()
        expect(pg.locator("#detailContent")).to_contain_text("Emekli")
        expect(pg.locator("#entEdit")).to_have_count(0)
        # CSV ile yükleme: formül satırı reddedilir, yalnız hatasız satır yüklenir
        pg.keyboard.press("Escape")
        pg.locator("#licImport").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#licFile")).to_be_focused()
        csv_text = f"Ad;Ürün;Ölçüt;Adet;Tedarikçi\nRHEL toplu {tag};rhel;installation;5;TED-0012\n=CMD();rhel;installation;1;\n"
        pg.locator("#licFile").set_input_files(files=[{"name": "haklar.csv", "mimeType": "text/csv",
                                                        "buffer": csv_text.encode()}])
        pg.locator("#licPreview").click()
        expect(pg.locator("#licPreviewBox")).to_contain_text("1 hak eklenecek · 1 hatalı")
        expect(pg.locator("#licPreviewBox")).to_contain_text("Formül")
        expect(pg.locator("#licCommit")).to_be_focused()
        pg.keyboard.press("Enter")
        expect(pg.locator("#licImportDone")).to_contain_text("1 lisans hakkı yüklendi")
        pg.keyboard.press("Escape")
        expect(pg.locator("#licEntitlements")).to_contain_text(f"RHEL toplu {tag}")
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("""UPDATE sam.alm_license SET state = 'retired', retired_by = 'web-test', retired_at = now(),
                                   retire_reason = 'Arayüz testi sonu temizliği' WHERE state = 'active'
                                   AND display_name IN (%s, %s)""", (f"RHEL abonelik {tag}", f"RHEL toplu {tag}"))
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(license_manager_url + "/#/lisanslar")
    mp.wait_for_selector("#licCards")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_license_allocation_and_ci_network_by_keyboard(browser, license_manager_url):
    """C1.5 (F1-36, ADR-0086): hak klavyeyle CI'a atanır (adla ara, seç, ata), atama ve geçmiş görünür; CI ayrıntısında
    ağ satırı (test VLAN'ı, IP alt ağda; C1.9e: geliştirme VLAN'ı ağ adaptörünün adresiyle) ve lisans ataması; atama
    gerekçeyle kaldırılır."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    n = int(tag[:2], 16)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, class_attributes) VALUES "
                     "('cmdb_ci_vlan', %s, 'Test', %s)", (f"VLAN-TEST-{tag}", Jsonb({"vlan_id": "77", "subnet": f"10.{n}.77.0/24"})))
        srv = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, ip_address, class_attributes) "
                           "VALUES ('cmdb_ci_linux_server', %s, 'Production', %s, %s) RETURNING sys_id",
                           (f"web-atama-{tag}", f"10.{n}.77.5", Jsonb({"os": "Red Hat Enterprise Linux 9.4"}))).fetchone()[0]
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, class_attributes) VALUES "
                     "('cmdb_ci_vlan', %s, 'Development', %s)", (f"VLAN-GEL-{tag}", Jsonb({"vlan_id": "78", "subnet": f"10.{n}.78.0/24"})))
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, ip_address, class_attributes) VALUES "
                     "('cmdb_ci_network_adapter', 'eth1', %s, %s)", (f"10.{n}.78.9", Jsonb({"cmdb_ci": srv})))
        ent = conn.execute("INSERT INTO sam.alm_license (display_name, product, license_metric, purchased_rights, created_by) "
                           "VALUES (%s, 'rhel', 'installation', 3, 'web-test') RETURNING sys_id, number",
                           (f"RHEL atama {tag}",)).fetchone()
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(license_manager_url + "/#/lisanslar")
        row = pg.locator(f'tr[data-id="e:{ent[0]}"]')
        row.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entAllocations")).to_contain_text("Henüz atama yok")
        pg.locator("#entAllocate").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#allocQuery")).to_be_focused()
        pg.keyboard.type(f"web-atama-{tag}")
        pg.keyboard.press("Enter")
        pg.locator(f"#alloc-{srv}").check()
        pg.locator("#allocNote").fill("Üretim sunucusu")
        pg.locator("#allocGo").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entAllocations")).to_contain_text(f"web-atama-{tag}")
        expect(pg.locator("#entHistory")).to_contain_text("Atandı")
        expect(pg.locator("#detailContent")).to_contain_text("Atamalar (1 / 3)")
        shot(pg, "web_api_license_allocation")
        # Ürün ayrıntısı atamaları sayar; "hakkı atanmış" listesine iniş süzgeci korur
        pg.goto(license_manager_url + "/#/lisanslar")
        pg.locator('tr[data-id="p:rhel"]').click()
        expect(pg.locator("#licAllocSummary")).to_be_visible()
        pg.locator("#licAlloc-atanmis").click()
        expect(pg).to_have_url(re.compile(r"#/ci/kapsam=lisans\.rhel\.atanmis$"))
        expect(pg.locator("#ciScope")).to_have_value("lisans.rhel.atanmis")
        expect(pg.locator("#view")).to_contain_text(f"web-atama-{tag}")
        # CI ayrıntısı: ağ ve lisans
        pg.goto(license_manager_url + f"/#/ci/{srv}")
        expect(pg.locator("#ciNetwork")).to_contain_text(f"VLAN-TEST-{tag}")
        expect(pg.locator("#ciNetwork")).to_contain_text("VLAN 77")
        expect(pg.locator("#ciNetwork")).to_contain_text("CI'ın kullanım amacından farklı")
        expect(pg.locator("#ciNetwork")).to_contain_text(f"VLAN-GEL-{tag}")
        expect(pg.locator("#ciNetwork")).to_contain_text(f"ağ adaptörü eth1 (10.{n}.78.9) bu alt ağda")
        expect(pg.locator("#ciLicenses")).to_contain_text(ent[1])
        shot(pg, "web_api_ci_network")
        # Atamayı kaldır (gerekçe zorunlu)
        pg.goto(license_manager_url + "/#/lisanslar")
        pg.locator(f'tr[data-id="e:{ent[0]}"]').click()
        pg.locator("#entAllocations button[data-allocation]").click()
        pg.locator("#allocRemoveGo").click()
        expect(pg.locator(".dialog")).to_contain_text("Gerekçe en az 10 karakter")
        pg.locator("#allocRemoveReason").fill("Sunucu kapatıldı, hak geri alındı")
        pg.locator("#allocRemoveGo").click()
        expect(pg.locator("#entAllocations")).to_contain_text("Henüz atama yok")
        expect(pg.locator("#entHistory")).to_contain_text("Atama kaldırıldı")
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("""UPDATE sam.alm_license SET state = 'retired', retired_by = 'web-test', retired_at = now(),
                                   retire_reason = 'Arayüz testi sonu temizliği' WHERE sys_id = %s""", (ent[0],))


def test_application_owner_reviews_with_checklist_by_keyboard(browser, base_url):
    """C1.6 (F1-37, ADR-0087): kontrol listeli kampanya görevinden gözden geçirme ekranına; kayıt bilgileri ve ilişkiler
    aynı ekranda; "Teyit et" bütün maddeler ve beyan işaretlenince açılır; onay penceresi ne kaydedileceğini söyler; teyit
    kanıtı (özet dahil) görünür; mobilde taşma yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb
    from scenarios import make_owned_ci

    ci, name, user = make_owned_ci("arayuz-testi")
    items = ["Sahip ve destek grubu doğru.", "İlişkiler eksiksiz ve doğru.", "Sürüm ve tür bilgisi güncel."]
    with psycopg.connect(autocommit=True) as conn:
        camp = conn.execute(
            """INSERT INTO gov.campaign (name, kind, title, scope_class, schedule, created_by, checklist)
               VALUES (%s, 'attestation', 'Uygulamanızı gözden geçirin', 'cmdb_ci_linux_server', '0 9 1 */3 *', 'test', %s)
               RETURNING sys_id""", (f"Arayüz gözden geçirme {_uuid.uuid4().hex[:6]}", Jsonb(items))).fetchone()[0]
        tid = conn.execute(
            """INSERT INTO gov.task (kind, title, ci_sys_id, assignee_user, assignee_basis, due_at, source, source_ref,
                                     dedup_key, channel, created_by, delivery_status)
               VALUES ('attestation', 'Uygulamanızı gözden geçirin', %s, %s, 'owned_by', now() + interval '20 days',
                       'campaign', %s, %s, 'evren', 'test', 'not_needed') RETURNING sys_id""",
            (ci, user, camp, f"campaign:{camp}:{ci}")).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(base_url + f"/#/gorevler/{tid}")
        expect(pg.locator("#taskReviewNote")).to_contain_text("3 maddelik kontrol listesi")
        expect(pg.locator("#taskDecide")).to_have_text("Geçerli değil / reddet…")
        pg.locator("#taskReview").focus()
        pg.keyboard.press("Enter")
        expect(pg).to_have_url(re.compile(rf"#/gozden-gecir/{tid}$"))
        expect(pg.locator("#pageTitle")).to_contain_text(name)
        expect(pg.locator("#reviewFields")).to_contain_text("Kullanım amacı")
        expect(pg.locator("#reviewChanges")).to_contain_text("Henüz değişiklik yok")
        expect(pg.locator("#reviewConfirm")).to_be_disabled()
        expect(pg.locator("#reviewLeft")).to_contain_text("4 işaret kaldı")
        for i in range(3):  # klavyeyle: odak + boşluk
            pg.locator(f"#reviewItem{i}").focus()
            pg.keyboard.press("Space")
        expect(pg.locator("#reviewConfirm")).to_be_disabled()
        pg.locator("#reviewAck").check()
        expect(pg.locator("#reviewConfirm")).to_be_enabled()
        shot(pg, "web_api_app_review")
        pg.locator("#reviewConfirm").click()
        expect(pg.locator(".dialog")).to_contain_text("Kanıt değiştirilemez")
        pg.keyboard.press("Escape")
        expect(pg.locator("#reviewConfirm")).to_be_focused()
        pg.keyboard.press("Enter")
        pg.locator("#reviewSend").click()
        expect(pg.locator("#reviewDone")).to_contain_text("Doğrulandı")
        sha = pg.locator("#reviewSha").inner_text()
        assert len(sha) == 64 and all(ch in "0123456789abcdef" for ch in sha)
        expect(pg.locator("#reviewPage")).to_contain_text("Bu teyitle yenilendi")
        pg.goto(base_url + f"/#/gorevler/{tid}")
        expect(pg.locator("#taskReviewEvidence")).to_be_visible()
        assert not problems, problems
    finally:
        context.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + f"/#/gozden-gecir/{tid}")
    mp.wait_for_selector("#reviewDone")
    # yazı tipinden bağımsız olsun: geniş eşaralıklı yazı tipiyle de taşmamalı (GitHub koşucusunun yazı tipleri farklı)
    mp.evaluate("document.querySelectorAll('*').forEach((e) => { e.style.fontFamily = 'DejaVu Sans Mono, monospace'; "
                "e.style.letterSpacing = '.6px'; })")
    wide = mp.evaluate("""() => { const w = document.documentElement.clientWidth;
        return [...document.querySelectorAll('#view *')].filter((el) => el.getBoundingClientRect().right > w + 1)
          .slice(0, 5).map((el) => `${el.tagName}#${el.id}.${el.className}`); }""")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), wide
    mobile.close()


def test_license_codes_are_suggested_and_checked_against_grc(browser, license_manager_url):
    """Z1.6b (ADR-0071): GRC yansıması varken sayfa denetlendiğini söyler; hak penceresi tedarikçi ve seçilen tedarikçinin
    sözleşmelerini önerir; GRC'de olmayan kod kaydedilmez ve hata pencerede görünür."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        had = conn.execute("SELECT count(*) FROM sam.grc_supplier").fetchone()[0]
        if not had:
            conn.execute("INSERT INTO sam.grc_supplier (code, name, status) VALUES ('TED-0012', 'Örnek Yazılım A.Ş.', "
                         "'active'), ('TED-0027', 'Örnek Destek Ltd.', 'active')")
            conn.execute("INSERT INTO sam.grc_contract (code, supplier, title, status) VALUES ('SOZ-0034', 'TED-0012', "
                         "'Kurumsal yazılım anlaşması', 'active'), ('SOZ-0051', 'TED-0027', 'Linux destek', 'active')")
            conn.execute("UPDATE sam.grc_sync SET synced_at = now(), suppliers = 2, contracts = 2, error = NULL")
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type == "error" and "422" not in m.text else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(license_manager_url + "/#/lisanslar")
        expect(pg.locator("#licGrc")).to_contain_text("GRC Platformu'ndaki kayıtlarla denetleniyor")
        pg.locator("#licAdd").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#entProduct")).to_be_focused()
        assert pg.locator("#entSupplierList option").count() >= 2
        pg.locator("#entSupplier").fill("TED-0012")
        codes = pg.locator("#entContractList option").evaluate_all("os => os.map(o => o.value)")
        assert "SOZ-0034" in codes and "SOZ-0051" not in codes  # yalnız seçilen tedarikçinin sözleşmeleri
        pg.locator("#entName").fill("GRC denetim denemesi")
        pg.locator("#entRights").fill("1")
        pg.locator("#entSupplier").fill("TED-9999")
        pg.locator("#entSave").click()
        expect(pg.locator("#entResult")).to_contain_text("Tedarikçi kodu GRC Platformu'nda yok")
        shot(pg, "web_api_license_grc")
        pg.keyboard.press("Escape")
        expect(pg.locator("#licAdd")).to_be_focused()
        assert not problems, problems
    finally:
        context.close()
        if not had:
            with psycopg.connect(autocommit=True) as conn:
                conn.execute("DELETE FROM sam.grc_contract WHERE code IN ('SOZ-0034', 'SOZ-0051')")
                conn.execute("DELETE FROM sam.grc_supplier WHERE code IN ('TED-0012', 'TED-0027')")
                conn.execute("UPDATE sam.grc_sync SET synced_at = NULL, suppliers = 0, contracts = 0")


@pytest.fixture(scope="module")
def ai_reviewer_url():
    """Eşleştirme analisti, dil modeli olarak şablon simülatörüyle (Z1.7, ADR-0072)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all",
                                  "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_match_reviewer,evren_reader",
                                  "EVREN_DEV_USER": "yz-analist-arayuz", "EVREN_DEV_NAME": "YZ Analist Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3", "EVREN_AI_MODEL": "simulate"})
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


def test_queue_item_explains_itself_and_asks_ai_for_a_second_opinion(browser, ai_reviewer_url):
    """Z1.7 (ADR-0072): kuyruk kaydı panelinde kurallı açıklama (uyuşan bilgiler) ve önerilen karar; "Yapay zekâdan
    ikinci görüş" klavyeyle istenir, yanıt öneri kaydı olur ve Öneriler'e bağlanır; mobilde yatay taşma yok."""
    import uuid as _uuid

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, serial_number) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"ea-arayuz-{tag}", f"CZ{tag}ARY")).fetchone()[0]
        conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash)
                        VALUES ('BMC', %s, 'cmdb_ci_linux_server', %s, 'x')""",
                     (f"ea-arayuz-{tag}", Jsonb({"name": f"ea-arayuz-{tag}", "serial_number": f"cz{tag}ary"})))
        cid = conn.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, kind, reason, probability,
                                                                   candidates)
                              VALUES ('BMC', %s, 'review', 'İnceleme kuyruğuna alındı (arayüz testi)', 0.9, %s)
                              RETURNING sys_id""", (f"ea-arayuz-{tag}", Jsonb([{"sys_id": ci, "probability": 0.9}]))).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(ai_reviewer_url + f"/#/kuyruk/{cid}")
        expect(pg.locator("#queueExplainText")).to_contain_text("Uyuşan: seri numarası ve ad.")
        expect(pg.locator("#queueSuggestion")).to_contain_text("Önerilen karar: Aynı CI (birleştir)")
        expect(pg.locator("#queueSuggestion")).to_contain_text("Güven: Yüksek")
        pg.locator("#queueAiAsk").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#queueAiProposal")).to_contain_text("Yapay zekâ önerisi")
        expect(pg.locator("#queueAiProposal")).to_contain_text("evren-sablon")
        expect(pg.locator("#queueAiAsk")).to_have_count(0)  # kayıt başına bir bekleyen öneri
        shot(pg, "web_api_match_explain")
        pg.goto(ai_reviewer_url + "/#/oneriler")
        expect(pg.locator("#view")).to_contain_text(f"ea-arayuz-{tag}")
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE ingest.match_candidate SET status = 'rejected', decision = 'new_ci', decided_by = 'x', "
                         "decided_at = now() WHERE sys_id = %s AND status = 'open'", (cid,))
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(ai_reviewer_url + "/#/kuyruk")
    mp.wait_for_selector("#view table")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


@pytest.fixture(scope="module")
def ai_steward_url():
    """Veri sorumlusu, dil modeli olarak şablon simülatörüyle (Z1.8, ADR-0073)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all",
                                  "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_data_steward,evren_reader",
                                  "EVREN_DEV_USER": "yz-vs-arayuz", "EVREN_DEV_NAME": "YZ Veri Sorumlusu",
                                  "EVREN_DB_POOL_SIZE": "3", "EVREN_AI_MODEL": "simulate"})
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


def test_anomalies_page_explains_hints_asks_ai_and_reviews(browser, ai_steward_url):
    """Z1.8 (ADR-0073): Anomaliler sekmesi bütün türleri listeler; satır klavyeyle açılır, olası nedenler güçlüden
    zayıfa (aynı saatlerde başka CI'larda da aynı değişiklik → toplu işlem); "Yapay zekâya sor" öneri kaydı açar;
    "Yanlış alarm…" gerekçe ister; mobilde yatay taşma yok."""
    import uuid as _uuid
    from datetime import UTC as _UTC
    from datetime import datetime as _dt

    import psycopg
    from psycopg.types.json import Jsonb

    tag = _uuid.uuid4().hex[:6]
    seed = int(_uuid.uuid4().hex[:8], 16)  # geçmişte rastgele pencere ve benzersiz değer (kirli veritabanında çakışmasın)
    at = _dt(2020, 1, 1, 9, tzinfo=_UTC) + timedelta(days=seed % 300, minutes=seed % 500)
    new_ram = 10**6 + seed % 9_000_000
    with psycopg.connect(autocommit=True) as conn:
        ids = []
        for i in range(4):
            ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_linux_server', %s) "
                              "RETURNING sys_id", (f"an-arayuz-{tag}-{i}",)).fetchone()[0]
            a = conn.execute(
                """INSERT INTO insight.anomaly (kind, severity, ci_sys_id, data_source, detected_at, details, explanation)
                   VALUES ('unauthorized_change', 'critical', %s, 'BMC', %s, %s, %s) RETURNING sys_id""",
                (ci, at, Jsonb({"attributes": [{"attribute": "ram", "old": 8192, "new": new_ram}], "considered": []}),
                 f"an-arayuz-{tag}-{i}: bellek değişti. Kaynak: BMC.")).fetchone()[0]
            conn.execute("""INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value,
                                                              data_source, observed_at, verdict, anomaly_sys_id)
                            VALUES (%s, 'cmdb_ci_linux_server', 'ram', '8192', %s, 'BMC', %s, 'unauthorized', %s)""",
                         (ci, Jsonb(new_ram), at, a))
            ids.append(a)
        vol = conn.execute(
            """INSERT INTO insight.anomaly (kind, severity, data_source, detected_at, details, explanation)
               VALUES ('source_volume', 'critical', 'NNMi', now(), %s, %s) RETURNING sys_id""",
            (Jsonb({"records": 0, "baseline": 50.0, "reasons": ["Kayıt sayısı 0"]}),
             f"Devre kesici: çalışma boş döndü ({tag})")).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(ai_steward_url + "/#/anomaliler")
        expect(pg.locator("#anomalyCards")).to_contain_text("Açık anomali")
        expect(pg.locator("#anomalyList")).to_contain_text("Yetkisiz değişiklik")
        pg.locator("#anomalyKind").select_option("source_volume")
        expect(pg.locator("#anomalyList")).not_to_contain_text("Yetkisiz değişiklik")  # süzgeç uygulandı
        row = pg.locator("#anomalyList tr", has_text=f"boş döndü ({tag})")
        row.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#anomalyHints")).to_contain_text("Çalışma boş döndü: erişim ya da kimlik hatası")
        expect(pg.locator("#anomalyHints")).to_contain_text("Ne yapmalı:")
        pg.keyboard.press("Escape")
        pg.goto(ai_steward_url + f"/#/anomaliler/{ids[0]}")
        expect(pg.locator("#anomalyParagraph")).to_contain_text("En güçlü ipucu: Toplu işlem")
        expect(pg.locator("#anomalyHint-toplu_islem")).to_contain_text("3 başka CI")
        pg.locator("#anomalyAiAsk").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#anomalyAiProposal")).to_contain_text("Yapay zekâ önerisi")
        expect(pg.locator("#anomalyAiProposal")).to_contain_text("Toplu işlem")
        expect(pg.locator("#anomalyAiAsk")).to_have_count(0)
        shot(pg, "web_api_anomaly_explain")
        pg.goto(ai_steward_url + f"/#/anomaliler/{ids[1]}")
        pg.locator("#anomalyFalse").click()
        pg.locator("#anomalyNoteSend").click()
        expect(pg.locator("#anomalyNote")).to_have_attribute("aria-invalid", "true")  # gerekçe zorunlu
        pg.locator("#anomalyNote").fill("Kaynak belleği iki birimle raporluyor.")
        pg.keyboard.press("Enter")
        expect(pg.locator("#detail")).to_contain_text("Yanlış alarm")
        pg.goto(ai_steward_url + "/#/oneriler")
        expect(pg.locator("#view")).to_contain_text(f"an-arayuz-{tag}-0")
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE insight.anomaly SET status = 'resolved' WHERE sys_id = ANY(%s)", ([*ids, vol],))
            conn.execute("UPDATE ai.proposal SET status = 'rejected', decided_by = 'test-temizlik', decided_at = now(), "
                         "decision_note = 'Test sonunda kapatıldı.' WHERE target = ANY(%s) AND status = 'pending'", (ids,))
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(ai_steward_url + "/#/anomaliler")
    mp.wait_for_selector("#anomalyCards")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_ci_page_turns_a_question_into_filters_shown_before_listing(browser, ai_steward_url):
    """Z1.9 (ADR-0074): CI sayfasında soru klavyeyle yorumlanır; anlaşılan parçalar ve eşdeğer ServiceNow sorgusu
    gösterilir, "Listele" süzgeçleri uygular; anlaşılmayan soruda yapay zekâya sorulabilir; süzgeç kaldırılır; mobilde
    yatay taşma yok."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    city = f"Kent{tag}"
    with psycopg.connect(autocommit=True) as conn:
        loc = conn.execute("INSERT INTO ref.cmn_location (sys_id, name, city) VALUES (%s, %s, %s) RETURNING sys_id",
                           (_uuid.uuid4().hex, f"{city} Merkez", city)).fetchone()[0]
        for suffix, used in (("prod", "Production"), ("test", "Test")):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, location) "
                         "VALUES ('cmdb_ci_linux_server', %s, %s, %s)", (f"nl-arayuz-{tag}-{suffix}", used, loc))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(ai_steward_url + "/#/ci")
        pg.wait_for_selector("#view table")
        pg.locator("#ciAsk").fill(f"{city} Merkez'deki üretim Linux sunucuları")
        pg.keyboard.press("Enter")
        expect(pg.locator("#ciAskParts")).to_contain_text("Sınıf: Linux sunucu")
        expect(pg.locator("#ciAskParts")).to_contain_text("Koşul: Kullanım amacı: Üretim")
        expect(pg.locator("#ciAskResult")).to_contain_text("sys_class_nameINSTANCEOFcmdb_ci_linux_server")
        expect(pg.locator("#view table")).not_to_contain_text(f"nl-arayuz-{tag}")  # plan henüz çalışmadı
        pg.locator("#ciAskRun").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#view table")).to_contain_text(f"nl-arayuz-{tag}-prod")
        expect(pg.locator("#view table")).not_to_contain_text(f"nl-arayuz-{tag}-test")
        expect(pg.locator("#ciAskActive")).to_contain_text("Soru süzgeci")
        expect(pg.locator("#ciClass")).to_have_value("cmdb_ci_linux_server")
        shot(pg, "web_api_nl_query")
        pg.locator("#ciAskClear").click()
        expect(pg.locator("#ciAskActive")).to_be_empty()
        pg.locator("#ciAsk").fill("mavi kediler")
        pg.locator("#ciAskGo").click()
        expect(pg.locator("#ciAskUnknown")).to_contain_text("mavi, kediler")
        expect(pg.locator("#ciAskRun")).to_have_count(0)
        pg.locator("#ciAskAi").click()
        expect(pg.locator("#ciAskResult")).to_contain_text("Yapay zekânın planı (model: evren-sablon)")
        assert not problems, problems
    finally:
        context.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(ai_steward_url + "/#/ci")
    mp.wait_for_selector("#ciAsk")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_change_plan_draft_orders_cluster_work_copies_servicenow_text_by_keyboard(page, browser, base_url):
    """Z1.10 (ADR-0075): CI panelinden "Değişiklik planı" CI önceden eklenmiş açılır; ikinci küme üyesi klavyeyle eklenir,
    pencere girilir. Taslak: hizmet sırayla alınırsa kesilmez, uygulama sırası, ServiceNow planlama alanlarının metni
    (geri dönüş ekibe bırakılır). Değişiklikler sayfasından bağlantı; Temizle; mobilde yatay taşma yok."""
    import uuid
    from datetime import datetime, timedelta

    import psycopg

    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("s1", "s2", "cluster", "svc")}
    with psycopg.connect(autocommit=True) as c:
        for key, cls in (("s1", "cmdb_ci_linux_server"), ("s2", "cmdb_ci_linux_server"), ("cluster", "cmdb_ci_cluster"),
                         ("svc", "cmdb_ci_service")):
            c.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, used_for, last_discovered, class_attributes)
                         VALUES (%s, %s, %s, %s, now(), %s)""",
                      (ids[key], cls, f"000-plan-{tag}-{key}", "Production" if key == "svc" else None,
                       '{"busines_criticality": "1 - most critical"}' if key == "svc" else "{}"))
        for parent, child, rel in (("s1", "cluster", "Cluster of::Cluster"), ("s2", "cluster", "Cluster of::Cluster"),
                                   ("svc", "cluster", "Depends on::Used by")):
            c.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type) SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type
                          WHERE name = %s""", (ids[parent], ids[child], rel))
    page.goto(base_url + "/#/degisiklikler")
    expect(page.locator("#changePlanLink")).to_have_attribute("href", "#/degisiklik-plani")
    page.goto(base_url + f"/#/ci/{ids['s1']}")
    page.locator("#ciChangePlan").click()
    expect(page.locator("#planChosen")).to_contain_text(f"000-plan-{tag}-s1")
    page.locator("#planSearch").fill(f"000-plan-{tag}-s2")
    expect(page.locator("#planSearchResults")).to_contain_text(f"000-plan-{tag}-s2")
    page.locator("#planSearch").press("Enter")
    expect(page.locator("#planChosen")).to_contain_text(f"000-plan-{tag}-s2")
    start = datetime.now().astimezone() + timedelta(days=70)
    page.locator("#planStart").fill(_local_input(page, start)[:16])
    page.locator("#planEnd").fill(_local_input(page, start + timedelta(hours=3))[:16])
    page.locator("#planTitle").fill("Çekirdek yaması")
    page.locator("#planRun").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#planTitleOut")).to_have_text("Çekirdek yaması — değişiklik planı taslağı")
    expect(page.locator("#planTitleOut")).to_be_focused()
    expect(page.locator("#planSummary")).to_contain_text("1 hizmet kesilir (uygulama sırasına uyulursa kesilmez)")
    expect(page.locator("#plan-sira")).to_contain_text("aynı anda en çok 1 üye bakımda olabilir")
    expect(page.locator("#plan-etki")).to_contain_text(f"000-plan-{tag}-svc")
    expect(page.locator("#plan-geri-donus")).to_contain_text("Evren bu adımları bilemez ve uydurmaz")
    expect(page.locator("#planSn-backout_plan")).to_have_value(re.compile(r"\[ekip yazar\]"))
    expect(page.locator("#planSn-risk_impact_analysis")).to_have_value(re.compile("Risk: Yüksek"))
    expect(page.locator("#planResult")).not_to_contain_text("null")
    shot(page, "web_api_change_plan")
    page.locator("#planClear").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#planResult")).to_be_empty()
    expect(page.locator("#planChosen")).to_contain_text("Henüz CI seçilmedi")
    expect(page.locator("#planSearch")).to_be_focused()
    page.locator("#planRun").click()
    expect(page.locator("#planStatus")).to_have_text("En az bir CI seçin.")
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + f"/#/degisiklik-plani/{ids['s1']}")
    expect(mp.locator("#planChosen")).to_contain_text(f"000-plan-{tag}-s1")
    mp.locator("#planRun").click()
    mp.wait_for_selector("#planSummary")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_trend_anomaly_shows_subject_and_correlated_hint(browser, ai_steward_url):
    """Z1.11 (ADR-0076): sağlık düşüşü anomalisi Anomaliler'de "CMDB sağlığı · Kapsam" konusuyla listelenir; panelde
    aynı pencerede devre kesicisi açılan kaynak en güçlü ipucu ve en çok düşen ölçüm kanıtıdır."""
    import uuid as _uuid
    from datetime import UTC as _UTC
    from datetime import datetime as _dt

    import psycopg
    from psycopg.types.json import Jsonb

    seed = int(_uuid.uuid4().hex[:8], 16)
    start = _dt(2018, 1, 1, tzinfo=_UTC) + timedelta(days=seed % 300, minutes=seed % 600)
    end = start + timedelta(hours=24)
    with psycopg.connect(autocommit=True) as o:
        o.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed, breaker_state)
                     VALUES (%s, 'Zabbix', 'snapshot', %s, false, 'open')""", (_uuid.uuid4(), start + timedelta(hours=2)))
        sid = o.execute(
            """INSERT INTO insight.anomaly (kind, severity, detected_at, window_start, window_end, details, explanation)
               VALUES ('health_decline', 'high', now(), %s, %s, %s, 'Kapsam 95 → 82 (13 puan düşüş, son 24 saatte).')
               RETURNING sys_id""",
            (start, end, Jsonb({"dimension": "coverage", "label": "Kapsam", "before": 95.0, "after": 82.0, "drop": 13.0,
                                "mode": "drop", "movers": [{"label": "İzleme kapsamı", "before": 96.0,
                                                            "after": 70.0}]}))).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    try:
        pg.goto(ai_steward_url + f"/#/anomaliler/{sid}")
        expect(pg.locator("#detailTitle")).to_have_text("CMDB sağlığı · Kapsam")
        expect(pg.locator("#anomalyHints li").first).to_contain_text("Bir kaynağın verisi eksik geldi")
        expect(pg.locator("#anomalyHints li").first).to_contain_text("Zabbix")
        expect(pg.locator("#anomalyHints")).to_contain_text("İzleme kapsamı")
        expect(pg.locator("#view table")).to_contain_text("CMDB sağlığı · Kapsam")
        shot(pg, "web_api_trend_anomaly")
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as o:
            o.execute("UPDATE insight.anomaly SET status = 'resolved' WHERE sys_id = %s", (sid,))


@pytest.fixture(scope="module")
def itsm_agent_url():
    """Süreç uzmanı oturumu (E1.1, ADR-0077)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_itsm_agent",
                                  "EVREN_DEV_USER": "surec-arayuz", "EVREN_DEV_NAME": "Süreç Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_records_page_lists_by_type_opens_record_and_adds_note_by_keyboard(browser, itsm_agent_url, base_url):
    """E1.1 (ADR-0077): Süreç kayıtları sekmesi (İşlerim). Türe göre sekme, arama; satır klavyeyle açılır: alanlar adıyla
    (atama grubu, kategori, öncelik), etkilenen CI, günlük; iş notu eklenir. Yetkisi olmayana sekme görünmez; mobilde
    yatay taşma yok."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as o:
        grp = o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                        (uuid.uuid4().hex, f"Ağ Ekibi {tag}")).fetchone()[0]
        ci = o.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_computer', %s) RETURNING sys_id",
                       (f"kayit-{tag}-sw",)).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    r = pg.request.post(itsm_agent_url + "/api/v1/records", headers={"X-Evren-Request": "1"},
                        data={"class": "incident", "values": {"short_description": f"Kat 3 ağ kesintisi {tag}", "impact": 1,
                                                             "urgency": 1, "assignment_group": grp, "cmdb_ci": ci,
                                                             "category": "network"},
                              "work_note": "Anahtar yeniden başlatıldı"})
    assert r.status == 201, r.text()
    number = r.json()["number"]
    try:
        pg.goto(itsm_agent_url + "/#/kayitlar")
        expect(pg.locator('#subnav a[data-route="kayitlar"]')).to_have_attribute("aria-current", "page")
        pg.get_by_role("tab", name=re.compile("^Olay")).click()
        pg.locator("#recordSearch").fill(tag)
        # Arama 300 ms gecikmeyle süzer; süzülmüş liste gelmeden satıra odaklanılırsa yeniden çizim odağı düşürür
        expect(pg.locator("#recordList tbody tr")).to_have_count(1)
        expect(pg.locator("#recordList")).to_contain_text(number)
        expect(pg.locator("#recordList")).to_contain_text("Kritik")
        pg.locator("#recordList tbody tr").first.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#detailTitle")).to_contain_text(number)
        expect(pg.locator("#detail")).to_contain_text(f"Ağ Ekibi {tag}")
        expect(pg.locator("#detail")).to_contain_text("Ağ")  # kategori adıyla
        expect(pg.locator("#recordCis")).to_contain_text(f"kayit-{tag}-sw")
        expect(pg.locator("#recordJournal")).to_contain_text("Anahtar yeniden başlatıldı")
        pg.locator("#recordNote").fill("Kullanıcılar bilgilendirildi")
        pg.locator("#recordNoteSend").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#recordJournal li").first).to_contain_text("Kullanıcılar bilgilendirildi")
        shot(pg, "web_api_records")
        pg.keyboard.press("Escape")
        expect(pg.locator("#detailTitle")).to_be_hidden()
    finally:
        context.close()
    # CMDB okuyucusuna sekme görünmez
    reader = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    rp = reader.new_page()
    rp.goto(base_url + "/#/gorevler")
    rp.wait_for_selector("#subnav")
    expect(rp.locator('#subnav a[data-route="kayitlar"]')).to_have_count(0)
    reader.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(itsm_agent_url + f"/#/kayitlar/{number}")
    expect(mp.locator("#detailTitle")).to_contain_text(number)
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_record_form_create_resolve_reopen_and_approval_lock(browser, itsm_agent_url):
    """E1.2 (ADR-0078): Yeni kayıt formu metadata'dan (bölümler, zorunlu alanlar, grup seçici); çözme penceresi zorunlu
    alanları ister; yeniden açma; düzenleme; normal değişiklikte Yetkilendirme → Planlandı kilitli (onay bekleniyor, E1.3).
    Klavyeyle (Enter, Esc) kullanılır; mobilde yatay taşma yok."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as o:
        o.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (uuid.uuid4().hex, f"Destek {tag}"))
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    try:
        pg.goto(itsm_agent_url + "/#/kayitlar")
        pg.locator("#recordNew").click()
        expect(pg.locator("#recFormBody")).to_have_attribute("data-class", "incident")
        expect(pg.locator("#recFormBody legend")).to_have_text(["Bildirim", "Açıklama", "Durum ve atama", "İlişkili kayıtlar",
                                                                "Çözüm"])
        # Zorunlu alan boşken gönderilmez
        pg.locator("#recCreateSave").click()
        expect(pg.locator("#rec-short_description")).to_have_attribute("aria-invalid", "true")
        pg.locator("#rec-short_description").fill(f"E-posta gelmiyor {tag}")
        pg.locator("#rec-category").select_option("software")
        pg.locator("#rec-assignment_group-q").fill(f"Destek {tag}")
        expect(pg.locator("#rec-assignment_group option", has_text=f"Destek {tag}")).to_have_count(1)
        pg.locator("#rec-assignment_group").select_option(label=f"Destek {tag}")
        pg.locator("#rec-impact").select_option("2")
        pg.locator("#rec-short_description").press("Enter")  # formda Enter gönderir
        expect(pg.locator("#detailTitle")).to_contain_text(f"E-posta gelmiyor {tag}")
        number = pg.locator("#detailTitle").inner_text().split()[0]
        expect(pg.locator("#detail")).to_contain_text(f"Destek {tag}")
        expect(pg.locator("#detail")).to_contain_text("Bildirim")  # form bölümü
        # Çözme: pencere zorunlu alanları ister
        pg.locator('.record-actions button[data-state="6"]').click()
        expect(pg.locator("#dialogTitle")).to_contain_text("Çözüldü")
        pg.locator("#recMoveSave").click()
        expect(pg.locator("#rec-close_code")).to_have_attribute("aria-invalid", "true")
        pg.locator("#rec-close_code").select_option("Solution provided")
        pg.locator("#rec-close_notes").fill("Posta kutusu kotası artırıldı")
        pg.locator("#recMoveSave").click()
        expect(pg.locator("#detail .pills").first).to_contain_text("Çözüldü")
        expect(pg.locator("#detail")).to_contain_text("Posta kutusu kotası artırıldı")
        # Yeniden aç: neden iş notuna
        pg.get_by_role("button", name="Yeniden aç").click()
        pg.locator("#recMoveNote").fill("Kullanıcı sorunun sürdüğünü bildirdi")
        pg.locator("#recMoveSave").click()
        expect(pg.locator("#detail .pills").first).to_contain_text("Üzerinde çalışılıyor")
        expect(pg.locator("#detail")).to_contain_text("Yeniden açılma")
        expect(pg.locator("#recordJournal")).to_contain_text("Kullanıcı sorunun sürdüğünü bildirdi")
        # Düzenle: yalnız değişen alan gider; Esc pencereyi kapatır
        pg.locator("#recordEdit").click()
        pg.locator("#rec-description").fill("Yalnız dış alan adlarından gelen postalar")
        pg.locator("#recEditSave").click()
        expect(pg.locator("#detail")).to_contain_text("Yalnız dış alan adlarından gelen postalar")
        pg.locator("#recordEdit").click()
        pg.keyboard.press("Escape")
        expect(pg.locator("#dialogTitle")).to_be_hidden()
        shot(pg, "web_api_record_form")
    finally:
        context.close()
    # Normal değişiklik: Yetkilendirme'de Planlandı düğmesi kilitli (onay akışı E1.3)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    cp = ctx.new_page()
    h = {"X-Evren-Request": "1"}
    r = cp.request.post(itsm_agent_url + "/api/v1/records", headers=h,
                        data={"class": "change_request", "values": {"short_description": f"Yama {tag}", "type": "normal"}})
    chg = r.json()
    for st in (-4, -3):
        chg = cp.request.patch(itsm_agent_url + f"/api/v1/records/{chg['number']}", headers=h,
                               data={"values": {"state": st}, "mod_count": chg["mod_count"]}).json()
    cp.goto(itsm_agent_url + f"/#/kayitlar/{chg['number']}")
    expect(cp.locator('.record-actions button[data-state="-2"]')).to_be_disabled()
    expect(cp.locator(".record-actions")).to_contain_text("onaylar tamamlanınca")
    expect(cp.locator("#recordApprovals")).to_contain_text("Bekliyor")  # E1.3: onay istendi
    ctx.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(itsm_agent_url + f"/#/kayitlar/{number}")
    expect(mp.locator("#detailTitle")).to_contain_text(number)
    mp.locator("#recordEdit").click()
    expect(mp.locator("#dialogTitle")).to_contain_text("düzenle")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


@pytest.fixture(scope="module")
def approver_url():
    """Onaylayıcı oturumu (E1.3, ADR-0079)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_approver",
                                  "EVREN_DEV_USER": "onaylayici-arayuz", "EVREN_DEV_NAME": "Onaylayıcı Arayüz",
                                  "EVREN_DB_POOL_SIZE": "3"})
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


def test_approvals_inbox_approve_and_reject_with_reason(browser, itsm_agent_url, approver_url):
    """E1.3 (ADR-0079): Yetkilendirme'deki değişiklik Onaylar sekmesinde görünür; kayıt panelinde Onayla → Planlandı.
    Ret gerekçesiz gönderilmez; gerekçeli ret kaydı Yeni'ye döndürür. Klavye (Enter) ve mobilde yatay taşma."""
    import uuid

    tag = uuid.uuid4().hex[:6]
    h_ = {"X-Evren-Request": "1"}
    agent = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    ap = agent.new_page()
    numbers = []
    for title in (f"Yama {tag}", f"Kural {tag}"):
        rec = ap.request.post(itsm_agent_url + "/api/v1/records", headers=h_,
                              data={"class": "change_request", "values": {"short_description": title, "type": "normal"}}).json()
        for st in (-4, -3):
            rec = ap.request.patch(itsm_agent_url + f"/api/v1/records/{rec['number']}", headers=h_,
                                   data={"values": {"state": st}, "mod_count": rec["mod_count"]}).json()
        assert rec["approvals"][0]["state"] == "requested"
        numbers.append(rec["number"])
    agent.close()
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = ctx.new_page()
    try:
        pg.goto(approver_url + "/#/onaylar")
        expect(pg.locator('#subnav a[data-route="onaylar"]')).to_have_attribute("aria-current", "page")
        expect(pg.locator("#approvalList")).to_contain_text(numbers[0])
        row = pg.locator("#approvalList tbody tr", has_text=numbers[0])
        row.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#detailTitle")).to_contain_text(numbers[0])
        expect(pg.locator("#recordApprovals")).to_contain_text("Bekliyor")
        pg.locator('#recordApprovals button[data-decide="approve"]').click()
        pg.locator("#apprComment").fill("Pencere uygun")
        pg.locator("#apprSave").click()
        expect(pg.locator("#detail .pills").first).to_contain_text("Planlandı")
        expect(pg.locator("#recordApprovals")).to_contain_text("Onaylandı")
        expect(pg.locator("#recordApprovals")).to_contain_text("Pencere uygun")
        shot(pg, "web_api_approvals")
        # Ret: gerekçesiz gönderilmez
        pg.goto(approver_url + f"/#/kayitlar/{numbers[1]}")
        pg.locator('#recordApprovals button[data-decide="reject"]').click()
        pg.locator("#apprComment").fill("kısa")
        pg.locator("#apprSave").click()
        expect(pg.locator("#apprComment")).to_have_attribute("aria-invalid", "true")
        pg.locator("#apprComment").fill("Geri dönüş planı eksik")
        pg.locator("#apprSave").click()
        expect(pg.locator("#detail .pills").first).to_contain_text("Yeni")
        expect(pg.locator("#recordApprovals")).to_contain_text("Reddedildi")
    finally:
        ctx.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(approver_url + "/#/onaylar")
    mp.wait_for_selector("#approvalList")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_record_slas_bar_filter_and_policy_panel(browser, itsm_agent_url, policy_manager_url):
    """E1.4 (ADR-0080): kayıt açılınca iş süreleri bağlanır; panelde süre başına çubuk, geçen/kalan ve hedef anı; listede
    "İş süresi" sütunu ve Aşılan / Dolmak üzere süzgeci klavyeyle; İş süresi hedefleri politikası panelde (tanım satırı
    düzenlenir, takvim seçimi yürürlükteki takvimlerden). Mobilde yatay taşma yok. Zaman yolculuğu: sürenin son
    sürdürülme anı geriye çekilir (başlangıç ve süre değiştirilemez)."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    h_ = {"X-Evren-Request": "1"}
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        nums = {}
        for key in ("gec", "yakin", "rahat"):
            r = pg.request.post(itsm_agent_url + "/api/v1/records", headers=h_,
                                data={"class": "incident", "values": {"short_description": f"SLA {key} {tag}",
                                                                      "impact": "1", "urgency": "2"}})
            assert r.status == 201, r.text()
            nums[key] = r.json()["number"]
        with psycopg.connect(autocommit=True) as o:
            for key, ago, planned, warn in (("gec", 9, -1, -3), ("yakin", 6.5, 1.5, -0.5)):
                o.execute("""UPDATE itsm.task_sla s SET resumed_at = now() - make_interval(secs => %s),
                                    planned_end_time = now() + make_interval(secs => %s),
                                    warn_time = now() + make_interval(secs => %s)
                               FROM itsm.task t WHERE t.sys_id = s.task AND t.number = %s AND s.sla = 'olay-p2-cozum'""",
                          (ago * 3600, planned * 3600, warn * 3600, nums[key]))
        pg.goto(itsm_agent_url + "/#/kayitlar")
        pg.locator("#recordSearch").fill(tag)
        expect(pg.locator("#recordList tbody tr")).to_have_count(3)
        expect(pg.locator("#recordList tbody tr", has_text=nums["gec"])).to_contain_text("Aşıldı")
        expect(pg.locator("#recordList tbody tr", has_text=nums["yakin"])).to_contain_text("Dolmak üzere")
        # Süzgeç klavyeyle
        pg.locator('#recordSlaFilter button[data-sla="breached"]').focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#recordList tbody tr")).to_have_count(1)
        expect(pg.locator("#recordStatus")).to_contain_text("aşılan")
        expect(pg.locator('#recordSlaFilter button[data-sla="breached"]')).to_have_attribute("aria-pressed", "true")
        pg.locator("#recordList tbody tr").first.focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#detailTitle")).to_contain_text(nums["gec"])
        late = pg.locator('#recordSlas li[data-sla="olay-p2-cozum"]')
        expect(late).to_contain_text("Aşıldı")
        expect(late).to_contain_text("aşım")
        expect(late.locator("progress.sla-bar.bad")).to_have_attribute("value", "100")
        resp = pg.locator('#recordSlas li[data-sla="olay-p2-yanit"]')
        expect(resp).to_contain_text("Sürüyor")
        expect(resp).to_contain_text("kaldı")
        expect(resp).to_contain_text("Hedef:")
        shot(pg, "web_api_record_slas")
        pg.locator('#recordSlaFilter button[data-sla="warning"]').click()
        expect(pg.locator("#recordList tbody tr")).to_have_count(1)
        expect(pg.locator("#recordList tbody tr")).to_contain_text(nums["yakin"])
        # Beklemede: çubuk durur (Duraklatıldı), bildirim metni toast'ta
        pg.goto(itsm_agent_url + f"/#/kayitlar/{nums['rahat']}")
        pg.locator('.record-actions button[data-state="3"]').click()
        pg.locator("#rec-hold_reason").select_option("4")
        pg.locator("#recMoveSave").click()
        expect(pg.locator("#toast")).to_contain_text("İş süresi duraklatıldı: Olay P2 çözüm")
        expect(pg.locator('#recordSlas li[data-sla="olay-p2-cozum"]')).to_contain_text("Saat durdu")
        assert not problems, problems
    finally:
        context.close()
    # Politika paneli: İş süresi hedefleri
    pc = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pp = pc.new_page()
    pp.goto(policy_manager_url + "/#/politikalar/sla")
    expect(pp.locator("#policyTitle")).to_have_text("İş süresi hedefleri")
    expect(pp.locator("#policyRows-definitions")).to_contain_text("Olay P1 yanıt")
    expect(pp.locator("#policyRows-holidays")).to_contain_text("Cumhuriyet Bayramı")
    pp.locator("#policyRowEdit-definitions-0").focus()
    pp.keyboard.press("Enter")
    expect(pp.locator("#pf-definitions-0-schedule option")).to_have_text(["Mesai saatleri", "7/24"])
    pp.locator("#pf-definitions-0-duration_minutes").fill("20")
    pp.locator("#ruleImpactBtn").click()
    expect(pp.locator("#policyPreviewDiff")).to_contain_text("20 dk")
    pp.keyboard.press("Escape")
    expect(pp.locator("#policyRowEdit-definitions-0")).to_be_focused()
    pc.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(itsm_agent_url + f"/#/kayitlar/{nums['gec']}")
    expect(mp.locator("#recordSlas")).to_be_visible()
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mp.goto(policy_manager_url + "/#/politikalar/sla")
    mp.wait_for_selector("#policyRows-definitions")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_record_history_and_changed_after_approval(browser, itsm_agent_url, approver_url):
    """E1.5 (ADR-0082): kayıt panelinde "Değişiklik geçmişi" (kim, ne zaman, hangi alan, önce → sonra; seçim ve
    başvurular adıyla; çok satırlı metin açılır bölümde, klavyeyle); onaydan sonra pencere kayınca Onaylar bölümünde
    "Onaydan sonra değişti" uyarısı. Kapalı kayıtta da okunur. Mobilde yatay taşma yok."""
    import uuid

    tag = uuid.uuid4().hex[:6]
    h_ = {"X-Evren-Request": "1"}
    agent = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = agent.new_page()
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        rec = pg.request.post(itsm_agent_url + "/api/v1/records", headers=h_, data={"class": "change_request", "values": {
            "short_description": f"Çekirdek anahtar {tag}", "type": "normal", "start_date": "2027-01-09T20:00:00+00:00",
            "end_date": "2027-01-09T22:00:00+00:00", "implementation_plan": "1. Yedek al\n2. Yükselt"}}).json()
        for st in (-4, -3):
            rec = pg.request.patch(itsm_agent_url + f"/api/v1/records/{rec['number']}", headers=h_,
                                   data={"values": {"state": st}, "mod_count": rec["mod_count"]}).json()
        approver = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
        line = rec["approvals"][0]["sys_id"]
        r = approver.new_page().request.post(approver_url + f"/api/v1/records/{rec['number']}/approvals/{line}",
                                             headers=h_, data={"decision": "approve", "comments": "Pencere uygun"})
        assert r.status == 200, r.text()
        rec = r.json()
        approver.close()
        rec = pg.request.patch(itsm_agent_url + f"/api/v1/records/{rec['number']}", headers=h_, data={
            "values": {"start_date": "2027-01-10T02:00:00+00:00", "implementation_plan": "1. Yedek al\n2. Yükselt\n3. Sına"},
            "mod_count": rec["mod_count"]}).json()
        pg.goto(itsm_agent_url + f"/#/kayitlar/{rec['number']}")
        expect(pg.locator("#recordAfterApproval")).to_contain_text("Onaydan sonra değişti")
        expect(pg.locator("#recordAfterApproval")).to_contain_text("Uygulama planı, Planlanan başlangıç")
        hist = pg.locator("#recordHistory")
        expect(hist.locator("ol.history > li").first).to_contain_text("Güncellendi")
        expect(hist).to_contain_text("Onay kararı: onaylandı")
        expect(hist).to_contain_text("dev:onaylayici-arayuz")
        expect(hist).to_contain_text("Onay (Onaylayıcı rolü): Bekliyor → Onaylandı")
        expect(hist).to_contain_text("Durum: Değerlendirme → Yetkilendirme")
        expect(hist).to_contain_text("Kayıt açıldı")
        start = hist.locator('li[data-field="start_date"]').first
        expect(start).to_contain_text("10.01.2027")
        expect(start.locator(".hist-old")).to_contain_text("09.01.2027")
        plan = hist.locator('li[data-field="implementation_plan"] summary').first
        expect(plan).to_contain_text("Uygulama planı: değişti")
        plan.focus()
        pg.keyboard.press("Enter")
        expect(hist.locator('li[data-field="implementation_plan"]').first).to_contain_text("3. Sına")
        assert hist.locator("[style]").count() == 0
        hist.scroll_into_view_if_needed()
        shot(pg, "web_api_record_history")
        assert not problems, problems
    finally:
        agent.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(itsm_agent_url + f"/#/kayitlar/{rec['number']}")
    expect(mp.locator("#recordHistory ol.history")).to_be_visible()
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_process_definition_editor_preview_draft_and_guards(browser, base_url, itsm_agent_url):
    """E1.4b (ADR-0081): Yönetim → Süreç tanımı. Durum kuralı (zorunlu alan) klavyeyle düzenlenir, "Etkiyi gör" açık
    kayıtlara etkiyi söyler, "Taslak oluştur" şema seti açar ve sayfa bekleyen seti gösterir; geçişleri boşaltmak (mahsur
    durum) reddedilir; form bölümünde alan sırası değişir; kalıtılan bölüm söylenir. Şema rolü olmayan Süreç uzmanı
    görür ama düzenleyemez. Mobilde yatay taşma yok."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(base_url + "/#/surec-tanimi")
        expect(pg.locator('#subnav a[data-route="surec-tanimi"]')).to_have_attribute("aria-current", "page")
        expect(pg.locator('#procStates tr[data-state="3"]')).to_contain_text("saat durur")
        expect(pg.locator('#procTransitions tr[data-state="6"]')).to_contain_text("yeniden açma")
        expect(pg.locator("#processBox")).not_to_contain_text("null")
        shot(pg, "web_api_process_page")
        # Durum kuralı: Üzerinde çalışılıyor'a girerken atama grubu zorunlu
        pg.locator("#prState-2").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#dialogTitle")).to_contain_text("'Üzerinde çalışılıyor' durumu")
        expect(pg.locator("#pr-req-state")).to_have_count(0)   # durumun kendisi zorunlu alan olamaz
        pg.locator("#pr-req-assignment_group").check()
        pg.locator("#ruleImpactBtn").click()
        expect(pg.locator("#processPreviewNotes")).to_contain_text("'Üzerinde çalışılıyor' durumunda 'Atama grubu' zorunlu olur")
        expect(pg.locator("#ruleCreate")).to_be_enabled()
        shot(pg, "web_api_process_state_preview")
        pg.locator("#ruleCreate").click()
        expect(pg.locator("#ruleDraftDone")).to_contain_text("Taslak oluşturuldu")
        assert re.fullmatch(r"#/sema/[0-9a-f]{32}", pg.locator("#ruleDraftLink").get_attribute("href"))
        pg.keyboard.press("Escape")
        expect(pg.locator("#processPending")).to_contain_text("Durum kuralları")
        # Geçişleri boşaltmak: durum mahsur kalır → reddedilir
        pg.locator("#prTrans-2").click()
        for box in pg.locator("#prTargets input").all():
            box.uncheck()
        pg.locator("#ruleImpactBtn").click()
        expect(pg.locator("#rulePreviewErrors")).to_contain_text("mahsur kalır")
        expect(pg.locator("#ruleCreate")).to_be_disabled()
        pg.keyboard.press("Escape")
        # Form: ilk bölümde ilk alan bir aşağı; prova açık kayıtların etkilenmediğini söyler
        pg.locator("#prSec-0").click()
        first = pg.locator("#prSecFields li").first.inner_text()
        pg.locator("#prSecFields li").first.get_by_role("button", name=re.compile("aşağı")).click()
        expect(pg.locator("#prSecFields li").nth(1)).to_contain_text(first.split("\n")[0])
        pg.locator("#ruleImpactBtn").click()
        expect(pg.locator("#processPreviewNotes")).to_contain_text("açık kayıtlar etkilenmez")
        pg.keyboard.press("Escape")
        # Kalıtılan bölüm: talep kalemi durumları görev kaydından
        pg.get_by_role("tab", name=re.compile("^Talep kalemi")).click()
        expect(pg.locator("#processBox")).to_contain_text("Görev kaydı türünden kalıtılıyor")
        assert not problems, problems
    finally:
        context.close()
    agent = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    ap = agent.new_page()
    ap.goto(itsm_agent_url + "/#/surec-tanimi")
    expect(ap.locator("#procStates")).to_be_visible()
    expect(ap.locator("#processBox")).to_contain_text("Şema tasarımcısı rolü gerekir")
    expect(ap.locator("#prState-2")).to_have_count(0)
    agent.close()
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="tr-TR")
    mp = mobile.new_page()
    mp.goto(base_url + "/#/surec-tanimi")
    mp.wait_for_selector("#procStates")
    assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    mobile.close()


def test_ci_list_tools_condition_builder_columns_views_and_export(page, base_url):
    """C1.3 (ADR-0084): CI listesinde koşul kurucu (ağ bloğu dahil; Türkçe okunuş, ServiceNow sorgusu), sütun seçici
    (ekle, sırala), sunucuda sıralama, kayıtlı görünüm (kaydet, seç, kaldır) ve aynı görünümle CSV. Klavye: Enter ile
    kayıt; Esc ile pencere kapanır. Mobilde yatay taşma yok."""
    import uuid

    pg = page
    pg.goto(base_url + "/#/ci")
    pg.wait_for_selector("#ciFilter")
    pg.select_option("#ciClass", "cmdb_ci_linux_server")
    expect(pg.locator("#ciCount")).not_to_have_text("")
    pg.click("#ciFilter")
    pg.select_option("#qbField-0-0", "used_for")
    pg.select_option("#qbOp-0-0", "!=")
    pg.select_option("#qbValue-0-0", "Production")
    pg.click("#qbAdd-0")
    pg.select_option("#qbField-0-1", "ip_address")
    pg.select_option("#qbOp-0-1", "NOTINSUBNET")
    pg.fill("#qbValue-0-1", "10.20")
    expect(pg.locator("#qbPreview")).to_contain_text("Kullanım amacı: Üretim değil ve IP adresi 10.20 ağında değil")
    expect(pg.locator("#qbCode")).to_have_text("used_for!=Production^ip_addressNOTINSUBNET10.20")
    pg.click("#qbApply")
    expect(pg.locator("#ciFilter")).to_have_text("Süzgeç (2)")
    expect(pg.locator("#ciFilterLine")).to_contain_text("10.20 ağında değil")
    rows = pg.locator("#view tbody tr")
    expect(rows.first).to_be_visible()
    # Süzgeç satırı listeden önce güncellenir: süzülmüş liste gelene kadar bekle (eski satırlar okunmasın)
    expect(pg.locator("#view tbody tr td:nth-child(3)", has_text=re.compile(r"^10\.20\."))).to_have_count(0)
    for ip in pg.locator("#view tbody tr td:nth-child(3)").all_inner_texts():
        assert not ip.startswith("10.20.")
    # Sütun ekle, sırala
    pg.click("#ciColumns")
    pg.fill("#colSearch", "Destek grubu")
    pg.check("#colPick-support_group")
    expect(pg.locator("#colChosen li").last).to_contain_text("Destek grubu")
    pg.click("#colMove-5-up")                                         # destek grubu kaynaklardan önceye
    pg.click("#colApply")
    expect(pg.locator("#view thead th").nth(5)).to_contain_text("Destek grubu")
    pg.locator("#view thead th button", has_text="IP adresi").click()
    pg.locator("#view thead th button", has_text="IP adresi").click()
    expect(pg.locator("#view thead th", has_text="IP adresi")).to_have_attribute("aria-sort", "descending")
    # Görünümü kaydet (Enter), varsayılana dön, yeniden seç
    name = f"Arayüz görünümü {uuid.uuid4().hex[:5]}"
    pg.click("#ciViewSave")
    pg.fill("#viewName", name)
    pg.press("#viewName", "Enter")
    expect(pg.locator("#ciView option:checked")).to_have_text(name)
    pg.select_option("#ciView", "")
    expect(pg.locator("#ciFilter")).to_have_text("Süzgeç")
    pg.select_option("#ciView", label=name)
    expect(pg.locator("#ciFilter")).to_have_text("Süzgeç (2)")
    expect(pg.locator("#view thead th").nth(5)).to_contain_text("Destek grubu")
    # Dışa aktarma aynı görünümle
    with pg.expect_download() as dl:
        pg.click("#ciExport")
    text = open(dl.value.path(), encoding="utf-8-sig").read()
    assert text.splitlines()[0].startswith("sys_id;Ad;Sınıf;IP adresi;İşletim sistemi;Kullanım amacı;Destek grubu")
    # Esc pencereyi kapatır; görünüm kaldırılır
    pg.click("#ciFilter")
    pg.keyboard.press("Escape")
    expect(pg.locator("#qbApply")).to_have_count(0)
    pg.click("#ciViewDelete")
    pg.click("#ciViewDeleteYes")
    expect(pg.locator("#ciView option", has_text=name)).to_have_count(0)
    pg.set_viewport_size({"width": 375, "height": 800})
    pg.click("#ciFilter")
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375


def test_cmdb_home_search_families_and_drill_down(page, base_url):
    """C1.3b (F1-40): CMDB → Başlangıç: arama önerileri (klavyeyle), özet kartları, sınıf ailesi açılır ve sınıfa
    tıklamak süzülmüş listeyi getirir; kullanım amacı çubuğu sorguyla süzer; son açılan CI listelenir; mobilde yatay
    taşma yok."""
    pg = page
    pg.goto(base_url + "/#/cmdb")
    expect(pg.locator("#cmdbSearch")).to_be_focused()
    expect(pg.locator("#cmdbTotal .metric-number")).not_to_have_text("0")
    # Aile → sınıf → liste
    fam = pg.locator("#fam-sunucu")
    expect(fam).to_have_attribute("aria-expanded", "false")
    fam.press("Enter")
    expect(fam).to_have_attribute("aria-expanded", "true")
    expect(pg.locator("#fam-sunucu-classes")).to_be_visible()
    pg.click("#cls-cmdb_ci_linux_server")
    pg.wait_for_url("**/#/ci/sinif=cmdb_ci_linux_server")
    expect(pg.locator("#ciClass")).to_have_value("cmdb_ci_linux_server")
    for cls in pg.locator("#view tbody tr td:nth-child(2)").all_inner_texts()[:10]:
        assert "Linux" in cls
    # Kullanım amacı çubuğu → sorgulu liste
    pg.goto(base_url + "/#/cmdb")
    pg.locator("#cmdbUsedFor ~ .hbar-list a", has_text="Üretim").first.click()
    expect(pg.locator("#ciFilterLine")).to_contain_text("Kullanım amacı: Üretim")
    # Arama: öneri → CI paneli; sonra "son açtıklarınız"
    pg.goto(base_url + "/#/cmdb")
    pg.fill("#cmdbSearch", "ank")
    expect(pg.locator("#cmdbSuggest li").first).to_be_visible()
    pg.press("#cmdbSearch", "ArrowDown")
    expect(pg.locator("#cmdbSug-0")).to_have_attribute("aria-selected", "true")
    name = pg.locator("#cmdbSug-0 strong").inner_text()
    pg.press("#cmdbSearch", "Enter")
    expect(pg.locator("#detailTitle")).to_have_text(name)
    pg.goto(base_url + "/#/cmdb")
    expect(pg.locator("#cmdbRecent")).to_contain_text(name)
    # Enter, öneri seçmeden: aramalı liste
    pg.fill("#cmdbSearch", "ank-db")
    pg.press("#cmdbSearch", "Enter")
    pg.wait_for_url("**/#/ci/ara=ank-db")
    expect(pg.locator("#ciSearch")).to_have_value("ank-db")
    pg.set_viewport_size({"width": 375, "height": 800})
    pg.goto(base_url + "/#/cmdb")
    expect(pg.locator("#cmdbFamilies")).to_be_visible()
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375


def test_operating_systems_page_drill_down_and_detail(page, base_url):
    """C1.4 (F1-35): İşletim sistemleri: aile → sürüm çubuğu, destek durumu yazıyla; sürüme tıklamak süzülmüş listeyi
    açar ve CI ayrıntısında katalog satırı görünür; üretici adları bölümünde çözülemeyen ad ve öneri; mobilde taşma yok."""
    pg = page
    pg.goto(base_url + "/#/isletim-sistemleri")
    expect(pg.locator("#osSummary")).to_contain_text("kataloğa eşlendi")
    row = pg.locator("#os-rhel-9")
    expect(row).to_contain_text("Red Hat Enterprise Linux 9")
    expect(row.locator(".os-support")).to_contain_text("Destekte")
    expect(pg.locator("#subnav a[data-route=ana-veriler]")).to_have_attribute("aria-current", "page")
    expect(pg).to_have_url(re.compile(r"#/ana-veriler/isletim-sistemleri$"))
    row.locator("a.hbar-row").click()
    pg.wait_for_url("**/#/ci/kapsam=isletim-sistemi.rhel-9")
    expect(pg.locator("#ciScope")).to_have_value("isletim-sistemi.rhel-9")
    pg.locator("#view tbody tr").first.click()
    expect(pg.locator("#ciOs")).to_contain_text("Red Hat Enterprise Linux 9")
    pg.goto(base_url + "/#/isletim-sistemleri")
    expect(pg.locator("#view")).to_contain_text("Hewlett-Packard")
    expect(pg.locator("#view")).to_contain_text('Öneri: "Hewlett Packard Enterprise"')
    pg.set_viewport_size({"width": 375, "height": 800})
    pg.goto(base_url + "/#/isletim-sistemleri")
    expect(pg.locator("#osMetrics")).to_be_visible()
    assert pg.evaluate("document.documentElement.scrollWidth") <= 375


def test_grc_linked_finding_request_and_exception_need_grc_code(browser, config_manager_url):
    """C1.7 (ADR-0088): GRC'ye bağlı kuralda sorumlunun istisna talebi bulguda görünür; istisna penceresi GRC politika
    istisnasının kodunu ister (yansıma yokken metin alanı, kod biçimce denetlenir); kodsuz gönderim engellenir;
    klavyeyle kullanılır. Talebin reddi aynı panelden."""
    import uuid as _uuid

    import psycopg

    tag = _uuid.uuid4().hex[:6]
    grc_id = 900_000 + _uuid.uuid4().int % 100_000
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE gov.grc_exception_sync SET synced_at = NULL")
        rid = conn.execute("""INSERT INTO insight.quality_rule (name, check_kind, scope_class, dimension, severity,
                                                               task_title, created_by)
                              VALUES (%s, 'missing_fields', 'cmdb_ci_linux_server', 'compliance', 'high', 'Eksik',
                                      'test') RETURNING sys_id""", (f"GRC arayüz kuralı {tag}",)).fetchone()[0]
        conn.execute("""INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note, created_by)
                        VALUES (%s, %s, 'KTL-ARAYUZ', 'daily', 'Arayüz sınaması bağı', 'test')""", (f"quality:{rid}", grc_id))
        ci = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, install_status)
                             VALUES ('cmdb_ci_linux_server', %s, 'Production', 1) RETURNING sys_id""",
                          (f"grc-arayuz-{tag}",)).fetchone()[0]
        fid = conn.execute("""INSERT INTO insight.finding (rule, ci_sys_id, details, exception_requested_by,
                                                           exception_requested_at, exception_request_note)
                              VALUES (%s, %s, '{"text": "Destek grubu eksik"}', 'dev:sahip', now(),
                                      'Bu sunucu ay sonunda kapanacak') RETURNING sys_id""", (rid, ci)).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(config_manager_url + f"/#/saglik/bulgular/{fid}")
        expect(pg.locator("#findingRequest")).to_contain_text("ay sonunda kapanacak")
        expect(pg.locator("#detailContent")).to_contain_text("GRC: KTL-ARAYUZ")
        expect(pg.locator("#findingReopen")).to_have_text("Talebi reddet")
        pg.locator("#findingExcept").click()
        expect(pg.locator("#qGrcCode")).to_be_visible()
        expect(pg.locator(".dialog")).to_contain_text("yalnız biçimce denetlenir")
        pg.locator("#qWhy").fill("Göç takviminde bilinçli kabul edildi")
        pg.locator("#qWhy").press("Enter")
        expect(pg.locator("#qWhyError")).to_contain_text("GRC politika istisnasının kodu gerekli")
        pg.locator("#qGrcCode").fill(f"IST-2026-{tag.upper()}")
        pg.locator("#qWhySend").click()
        expect(pg.locator("#findingException")).to_contain_text(f"GRC istisnası IST-2026-{tag.upper()}")
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE gov.grc_link SET state = 'retired' WHERE control = %s", (f"quality:{rid}",))


@pytest.fixture(scope="module")
def frozen_url():
    """Öntanımlı kurulum (O1, ADR-0096): devredilen modüller kapalı. Rol sınırlaması yok: gizleme yetkiden değil
    devirden gelir."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    roles = ("evren_reader,evren_itsm_agent,evren_approver,evren_policy_manager,evren_schema_designer,"
             "evren_security_reader,evren_config_manager")
    settings = Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": roles, "EVREN_DEV_USER": "devir-arayuz",
                                  "EVREN_DEV_NAME": "Devir Arayüz", "EVREN_DB_POOL_SIZE": "3"})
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


def test_handed_over_modules_are_hidden_and_explained(browser, frozen_url, page):
    """O1 (ADR-0095, ADR-0096): devredilen modüllerin sekmeleri, yönetim kartı ve CI panelindeki bağlantıları
    görünmez; doğrudan açılan adres nereye devredildiğini söyler. CMDB tarafı (ne değişti?, ya şöyle olursa?) kalır.
    Mobilde taşma yok."""
    import psycopg

    with psycopg.connect(autocommit=True) as conn:
        ci = conn.execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_class_name = 'cmdb_ci_linux_server' "
                          "ORDER BY name LIMIT 1").fetchone()[0]
    page.goto(frozen_url + "/#/cmdb")
    page.wait_for_selector("#subnav a[data-route='ci']")
    for route in ("degisiklikler", "maliyet", "maruziyet"):
        expect(page.locator(f"#subnav a[data-route='{route}']")).to_have_count(0)
    expect(page.locator("#subnav a[data-route='lisanslar']")).to_have_count(1)
    page.goto(frozen_url + "/#/gorevler")
    page.wait_for_selector("#subnav a[data-route='kuyruk']")
    for route in ("kayitlar", "onaylar"):
        expect(page.locator(f"#subnav a[data-route='{route}']")).to_have_count(0)

    page.goto(frozen_url + "/#/degisiklikler")
    notice = page.locator("#frozenNotice")
    expect(notice).to_contain_text("ITSM uygulamasına devredildi")
    expect(notice).to_contain_text("ADR-0095")
    expect(page.locator("#subnav a[data-route='degisiklikler']")).to_have_count(0)
    page.goto(frozen_url + "/#/maruziyet")
    expect(page.locator("#frozenNotice")).to_contain_text("GRC uygulamasına devredildi")
    page.goto(frozen_url + "/#/maliyet")
    expect(page.locator("#frozenNotice")).to_contain_text("PPM ya da finans")
    page.locator("#frozenBack").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash === '#/cmdb'")

    page.goto(frozen_url + "/#/yonetim")
    page.wait_for_selector("#task-yeni-ci")
    expect(page.locator("#task-surec-tanimi")).to_have_count(0)

    page.goto(frozen_url + f"/#/ci/{ci}")
    page.wait_for_selector("#detail.open #ciScenario")
    expect(page.locator("#ciChangePlan")).to_have_count(0)
    page.wait_for_selector("#ciRecent #ciRecentSummary")
    expect(page.locator("#ciRecent a[href^='#/degisiklikler/']")).to_have_count(0)

    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
    pg = context.new_page()
    pg.goto(frozen_url + "/#/kayitlar")
    pg.wait_for_selector("#frozenNotice")
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    context.close()


def test_ci_list_customer_filter_with_keyboard_deep_link_and_export(page, base_url):
    """T1.2 (ADR-0102): müşteri süzgeci yalnız görülebilen CI'ı olan müşterileri sayısıyla listeler; takma adlı şirketin
    CI'ı kanonik müşteride sayılır; "Sağlayıcı ve paylaşılan" ayrı seçenektir. Süzgeç klavyeyle seçilir, dışa aktarma
    aynı süzgeci taşır, #/ci/musteri=<sys_id> bağlantısı süzülmüş listeyi açar."""
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    cust, alias = uuid.uuid4().hex, uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true)",
                     (cust, f"Anadolu Lojistik {tag}"))
        conn.execute("INSERT INTO ref.core_company (sys_id, name, canonical) VALUES (%s, %s, %s)",
                     (alias, f"Anadolu Loj. {tag}", cust))
        for i, company in enumerate((cust, alias)):
            conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, company) VALUES ('cmdb_ci_linux_server', %s, %s)",
                         (f"anl-{tag}-{i}", company))
    pg = page
    pg.goto(base_url + "/#/ci")
    sel = pg.locator("#ciCustomer")
    expect(sel).to_be_visible()
    expect(sel.locator("option", has_text="Sağlayıcı ve paylaşılan")).to_have_count(1)
    option = sel.locator("option", has_text=f"Anadolu Lojistik {tag} (2)")
    expect(option).to_have_count(1)
    expect(sel.locator("option", has_text=f"Anadolu Loj. {tag}")).to_have_count(0)  # takma ad ayrı müşteri değil
    sel.focus()
    pg.select_option("#ciCustomer", cust)  # odaklı seçim kutusunda klavye seçimiyle aynı change olayı
    expect(pg.locator("#ciCount")).to_have_text(re.compile(r"^2 kayıt"))
    expect(pg.locator("#view tbody tr .cell-primary")).to_have_text([f"anl-{tag}-0", f"anl-{tag}-1"])
    with pg.expect_download() as dl:
        pg.click("#ciExport")  # bağlantı tıklanınca güncel süzgeçle kurulur
    assert f"customer={cust}" in (pg.locator("#ciExport").get_attribute("href") or "")
    assert len(open(dl.value.path(), encoding="utf-8-sig").read().strip().splitlines()) == 3  # başlık + 2 CI
    pg.goto(base_url + f"/#/ci/musteri={cust}")
    expect(pg.locator("#ciCustomer")).to_have_value(cust)
    expect(pg.locator("#ciCount")).to_have_text(re.compile(r"^2 kayıt"))
    shot(pg, "t12_customer_filter")


@pytest.fixture(scope="module")
def owner_url():
    """Yalnız CI sahibi rolüyle oturum (X1): Ana sayfa rolüne göre açılır."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_ci_owner",
                                  "EVREN_DEV_USER": "arayuz-sahip", "EVREN_DEV_NAME": "Arayüz Sahibi",
                                  "EVREN_DB_POOL_SIZE": "2"})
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


def test_ci_owner_start_page_shows_own_work_first(browser, owner_url):
    """X1 (F1-53, ADR-0105): CI sahibinin Ana sayfası: size düşen işler ve rolün kısayolları önde (sorumlu olduğu CI'lar,
    kayıtlarını onaylama, görevler); platformun durumu kapalı gelir, istenince açılır. "Sorumlu olduğum CI'lar" yalnız
    kendi CI'larını listeler. Ctrl+K yönetim görevlerinden yalnız yetkinin yettiklerini gösterir. Klavye ve mobil."""
    import uuid as _uuid

    import psycopg

    tag = f"own{_uuid.uuid4().hex[:5]}"
    with psycopg.connect(autocommit=True) as conn:
        me = conn.execute("""INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, 'arayuz-sahip', 'Arayüz Sahibi')
                             ON CONFLICT ((lower(user_name))) DO UPDATE SET active = true RETURNING sys_id""",
                          (_uuid.uuid4().hex,)).fetchone()[0]
        mine = [conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, operational_status)
                                VALUES ('cmdb_ci_linux_server', %s, %s, 1) RETURNING sys_id""",
                             (f"000-{tag}-{i}", me)).fetchone()[0] for i in range(2)]
        other = conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, operational_status)
                                VALUES ('cmdb_ci_linux_server', %s, 1) RETURNING sys_id""", (f"000-{tag}-x",)).fetchone()[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    pg = context.new_page()
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    try:
        pg.goto(owner_url + "/#/genel-bakis")
        pg.wait_for_selector("#startShortcuts")
        expect(pg.locator("#startRoles")).to_contain_text("CI sahibi")
        expect(pg.locator("#startShortcuts a strong")).to_have_text(
            ["Sorumlu olduğum CI'lar", "Kayıtlarımı onayla", "Görevlerim", "Bir CI düşerse ne olur?"])
        expect(pg.locator("#startAttention")).to_be_visible()
        # Platformun durumu kapalı: kuyruk kartları görünmez, özet satırı açar
        details = pg.locator("#platformDetails")
        expect(details).not_to_have_attribute("open", "")
        expect(pg.locator("#overviewStats")).to_be_hidden()
        details.locator("summary").focus()
        pg.keyboard.press("Enter")
        expect(pg.locator("#overviewStats")).to_be_visible()
        shot(pg, "web_api_owner_start")
        # Kısayol: yalnız kendi CI'ları (klavyeyle)
        pg.locator("#startShortcuts a[data-id=benim-ci]").focus()
        pg.keyboard.press("Enter")
        expect(pg).to_have_url(re.compile(r"#/ci/kapsam=benim$"))
        expect(pg.locator("#ciScope")).to_have_value("benim")
        pg.fill("#ciSearch", f"000-{tag}")
        expect(pg.locator("#ciCount")).to_have_text(re.compile(r"^2 kayıt"))
        # Ctrl+K: yetki isteyen yönetim görevi (ör. sınıf eklemek) görünmez; sayfa görevi görünür
        pg.keyboard.press("Control+k")
        pg.fill("#paletteInput", "sınıf ekle")
        expect(pg.locator("#paletteList")).to_contain_text("Sonuç yok")
        pg.fill("#paletteInput", "sahiplik onaylarını")
        expect(pg.locator("#paletteList [role=option]").first).to_contain_text("Sahiplik onaylarını yönet")
        pg.keyboard.press("Escape")
        # CMDB: menüde bu rolün göremediği sayfa yok (ör. lisanslar); telefon genişliğinde taşma yok
        pg.goto(owner_url + "/#/cmdb")
        pg.wait_for_selector("#subnavMore")
        expect(pg.locator("#subnav a[data-route=lisanslar]")).to_have_count(0)
        pg.set_viewport_size({"width": 390, "height": 844})
        pg.goto(owner_url + "/#/genel-bakis")
        pg.wait_for_selector("#startShortcuts")
        pg.wait_for_timeout(200)
        assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
        assert not problems, problems
    finally:
        context.close()
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = ANY(%s)", ([*mine, other],))



class _ObservationSearch:
    """Gözlem dizininin taklidi (V2): terim süzgeçleri, basit metin araması, kimlikle okuma."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs

    def search(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        bq = (body.get("query") or {}).get("bool") or {}
        hits = self.docs
        for f in bq.get("filter") or []:
            (k, v), = f["term"].items()
            hits = [d for d in hits if d.get(k) == v]
        for m in bq.get("must") or []:
            q = m["simple_query_string"]["query"].lower()
            hits = [d for d in hits if q in d.get("text", "").lower()]
        start, size = body.get("from", 0), body.get("size", 10)
        return {"hits": {"total": {"value": len(hits)}, "hits": [{"_source": d} for d in hits[start:start + size]]}}

    def get(self, index: str, doc_id: str) -> dict[str, Any] | None:
        return next((d for d in self.docs if d["id"] == doc_id), None)


@pytest.fixture(scope="module")
def observation_url():
    """Konfigürasyon yöneticisi + gözlem deposu (taklit): vCenter'ın iki tam çalışması (önceki tam, son çalışmada
    çekirdek sayısı az nesnede), 25 sanal makine; ilki CMDB'de bir CI'a bağlı (V2, ADR-0106)."""
    import json as _json
    import uuid as _uuid
    from datetime import UTC, datetime

    import psycopg

    from evren_core.observation import ObservationPolicy, Observer, index_document

    tag = _uuid.uuid4().hex[:8]
    now = datetime.now(UTC).replace(microsecond=0)
    runs = [_uuid.uuid4(), _uuid.uuid4()]

    class Rec:
        def __init__(self, key: str) -> None:
            self.source_key, self.class_hint = key, "cmdb_ci_vmware_instance"

    def vm(i: int, cpu: bool) -> dict[str, Any]:
        cfg: dict[str, Any] = {"instanceUuid": f"{tag}-{i:02d}", "name": f"gozlem-{tag}-{i:02d}"}
        if cpu:
            cfg["hardware"] = {"numCPU": 4}
        return {"_type": "VirtualMachine", "_moId": f"vm-{i}", "config": cfg, "vendorExtra": f"ozel-{i}",
                "admin_password": "gizli-deger"}

    observers = [Observer(ObservationPolicy(), "vCenter", r, values=True) for r in runs]
    docs = []
    for i in range(25):
        observers[0].observe(vm(i, True), [Rec(f"{tag}-{i:02d}")], now)
        d = observers[1].observe(vm(i, i < 5), [Rec(f"{tag}-{i:02d}")], now)
        docs.append({**index_document(d, now), "first_seen": (now - timedelta(days=3)).isoformat()})
    with psycopg.connect(autocommit=True) as o:
        for rid, at, obs in ((runs[0], now - timedelta(days=1), observers[0]), (runs[1], now - timedelta(minutes=30),
                                                                                  observers[1])):
            o.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                        observation_profile)
                         VALUES (%s, 'vCenter', 'snapshot', %s, %s, true, %s::jsonb)""",
                      (rid, at, at + timedelta(minutes=5), _json.dumps(obs.profile())))
        ci = o.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, operational_status)
                          VALUES ('cmdb_ci_vmware_instance', %s, 1) RETURNING sys_id""",
                       (f"gozlem-{tag}-00-golden",)).fetchone()[0]
        o.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash)
                     VALUES ('vCenter', %s, 'cmdb_ci_vmware_instance', 'x')""", (f"{tag}-00",))
        o.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                     VALUES ('vCenter', %s, %s, 'rule', 'sinama')""", (f"{tag}-00", ci))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_ENABLE_HANDOVER": "all", "EVREN_AUTH_MODE": "dev",
                                  "EVREN_DEV_ROLES": "evren_config_manager,evren_reader", "EVREN_DEV_USER": "gozlem-arayuz",
                                  "EVREN_DEV_NAME": "Gözlem Arayüz", "EVREN_DB_POOL_SIZE": "3"})
    server = uvicorn.Server(uvicorn.Config(create_app(settings, search_client=_ObservationSearch(docs)), host="127.0.0.1",
                                           port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield {"url": f"http://127.0.0.1:{port}", "tag": tag, "ci": ci}
    server.should_exit = True
    thread.join(timeout=5)
    with psycopg.connect(autocommit=True) as o:
        o.execute("DELETE FROM ingest.identity_link WHERE data_source = 'vCenter' AND source_key = %s", (f"{tag}-00",))
        o.execute("DELETE FROM ingest.source_record WHERE data_source = 'vCenter' AND source_key = %s", (f"{tag}-00",))
        o.execute("DELETE FROM ingest.source_run WHERE run_id = ANY(%s)", (runs,))
        o.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))


def test_source_data_explorer_fields_drift_records_and_detail(page, browser, observation_url, owner_url):
    """V2 (ADR-0106): Konfigürasyon yöneticisi kaynaktan türe, türden alanlara iner; ekran "alınmayan" alanlarla açılır,
    sapan ve alınan süzgeçleri klavyeyle seçilir; kayıtlarda arama ve ayrıntıda CMDB karşılığı, kaynağın değeri ile
    golden record; sır alanının değeri yok. Telefon genişliğinde taşma yok. Yetkisi olmayan kişi sekmeyi görmez."""
    url, tag = observation_url["url"], observation_url["tag"]
    pg = page
    pg.goto(url + "/#/kaynak-verisi")
    expect(pg.locator('#subnav a[data-route="kaynak-verisi"]')).to_have_attribute("aria-current", "page")
    expect(pg.locator("#obsBanner")).to_contain_text("golden record değildir")
    row = pg.locator('#obsSources tr[data-id="vCenter"]')
    expect(row).to_contain_text("1")         # tür sayısı
    row.focus()
    pg.keyboard.press("Enter")
    trow = pg.locator('#obsTypes tr[data-id="VirtualMachine"]')
    expect(trow).to_contain_text("25")
    trow.focus()
    pg.keyboard.press("Enter")
    # Alanlar: ekran "Alınmayan" ile açılır; eşlemenin okumadığı alan burada
    expect(pg.locator('#obsFilter [data-id="unused"]')).to_have_attribute("aria-pressed", "true")
    expect(pg.locator("#obsFields")).to_contain_text("vendorExtra")
    expect(pg.locator("#obsFields")).not_to_contain_text("config.instanceUuid")
    shot(pg, "web_api_observation_fields")
    # Sapan: çekirdek sayısı 25 nesneden 5'e düştü (%100 → %20)
    pg.locator('#obsFilter [data-id="drift"]').focus()
    pg.keyboard.press("Enter")
    expect(pg.locator('#obsFilter [data-id="drift"]')).to_have_attribute("aria-pressed", "true")
    expect(pg.locator("#obsFields")).to_contain_text("config.hardware.numCPU")
    expect(pg.locator("#obsFields")).to_contain_text("%20")
    # Dışlanan: sır alanı adıyla görünür, değeri hiçbir yerde yok
    pg.locator('#obsFilter [data-id="excluded"]').click()
    expect(pg.locator("#obsFields")).to_contain_text("admin_password")
    pg.locator('#obsFilter [data-id="used"]').click()
    expect(pg.locator("#obsFields")).to_contain_text("config.instanceUuid")
    # Kayıtlar: arama ve ayrıntı
    pg.locator('[role=tab]:has-text("Kayıtlar")').click()
    expect(pg).to_have_url(re.compile(r"#/kaynak-verisi/vCenter/VirtualMachine/kayitlar$"))
    expect(pg.locator("#obsRecordsStatus")).to_contain_text("25 kayıt")
    pg.fill("#obsSearch", f"{tag}-00")
    expect(pg.locator("#obsRecordsStatus")).to_have_text(re.compile(r"^1 kayıt"))
    rec = pg.locator("#obsRecords tbody tr").first
    rec.focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#obsCis")).to_contain_text(f"gozlem-{tag}-00-golden")
    compare = pg.locator("#obsCompare")
    expect(compare).to_contain_text(f"gozlem-{tag}-00")
    expect(compare).to_contain_text("vendorExtra")
    expect(pg.locator("#obsExcluded")).to_contain_text("admin_password")
    assert "gizli-deger" not in pg.locator("body").inner_text()
    shot(pg, "web_api_observation_record")
    pg.keyboard.press("Escape")
    expect(pg.locator("#detail")).not_to_have_class(re.compile(r"\bopen\b"))
    # Telefon genişliği
    pg.set_viewport_size({"width": 390, "height": 844})
    pg.goto(url + "/#/kaynak-verisi/vCenter/VirtualMachine")
    pg.wait_for_selector("#obsFields")
    pg.wait_for_timeout(200)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    # Yetkisi olmayan kişi (CI sahibi; ayrı tarayıcı oturumu): menüde yok; adresle gelirse API reddeder
    other = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    try:
        rp = other.new_page()
        rp.goto(owner_url + "/#/genel-bakis")
        rp.wait_for_selector("#startShortcuts")
        rp.keyboard.press("Control+k")
        rp.fill("#paletteInput", "kaynak verisi")
        expect(rp.locator("#paletteList")).not_to_contain_text("Kaynak verisi")
        rp.keyboard.press("Escape")
        rp.goto(owner_url + "/#/kaynak-verisi")
        expect(rp.locator("#view .notice.bad")).to_be_visible()
    finally:
        other.close()


def test_data_flow_shows_where_each_source_record_went(page, browser, base_url, owner_url):
    """R1.5 (ADR-0110): Veri akışı tek ekran. Kaynak başına dört sayı; sayıya tıklayınca kayıtlar ve kısa nedeni, kayda
    tıklayınca iz: ne oldu, kaynağın değeri, CMDB'deki değer, hangisinde başka kaynak öne geçti. Klavyeyle kullanılır;
    telefonda taşma yok. Bağlayıcıları görmeyen kişi yalnız sayıları görür."""
    import json
    import uuid

    import psycopg

    tag = uuid.uuid4().hex[:6]
    ci = uuid.uuid4().hex
    linked, held = f"akis-{tag}-ci", f"akis-{tag}-tut"
    with psycopg.connect(autocommit=True) as conn:
        for key in (linked, held):
            conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                               attributes)
                            VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', 'x', now(), %s)""",
                         (key, json.dumps({"name": key, "serial_number": f"ZBX-{tag}"})))
        conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, serial_number)
                        VALUES (%s, 'cmdb_ci_linux_server', %s, %s)""", (ci, f"akis-{tag}-golden", f"BMC-{tag}"))
        conn.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, rule_ref, decided_by)
                        VALUES ('Zabbix', %s, %s, 'rule', 'öncelik 300: name', 'test')""", (linked, ci))
        winners = {"name": {"source": "Zabbix", "reason": "Uzlaştırma kuralı: Zabbix önceliği 300", "overridden": []},
                   "serial_number": {"source": "BMC", "reason": "Uzlaştırma kuralı: BMC önceliği 100",
                                     "overridden": [["Zabbix", f"ZBX-{tag}"]]}}
        conn.execute("""INSERT INTO cmdb.ci_reconciliation_state (ci_sys_id, winners, conflicts, input_hash)
                        VALUES (%s, %s, '{}', 'x')""", (ci, json.dumps(winners)))
        conn.execute("""INSERT INTO ingest.admission_hold (data_source, source_key, class_name, rule_id, rule_label, action,
                                                            reason)
                        VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', 'gecici-sunucu', 'Geçici sunucu adı', 'exclude',
                                'Deneme amaçlı')""", (held,))
    pg = page
    pg.goto(base_url + "/#/veri-akisi")
    expect(pg.locator('#subnav a[data-route="veri-akisi"]')).to_have_attribute("aria-current", "page")
    row = pg.locator("#flow-Zabbix")
    expect(row).to_contain_text("CMDB'de")
    # CMDB'de sayısı bağlantıdır: klavyeyle açılır
    row.locator('a[href="#/veri-akisi/Zabbix/cmdb"]').focus()
    pg.keyboard.press("Enter")
    expect(pg).to_have_url(re.compile(r"#/veri-akisi/Zabbix/cmdb$"))
    expect(pg.locator("#flowListTitle")).to_contain_text("CMDB'de")
    pg.fill("#flowSearch", f"akis-{tag}")
    rec = pg.locator(f'#flowRecords tr[data-id="{linked}"]')
    expect(rec).to_contain_text("Kimlik kuralıyla var olan CI'a bağlandı")
    expect(pg.locator("#flowRecords tbody tr")).to_have_count(1)
    rec.focus()
    pg.keyboard.press("Enter")
    expect(pg.locator("#flowReason")).to_contain_text("CMDB'de")
    expect(pg.locator("#flowCiLink")).to_have_text(f"akis-{tag}-golden")
    attrs = pg.locator("#flowAttrs")
    expect(attrs).to_contain_text("Kullanıldı")
    expect(attrs).to_contain_text("Başka kaynak kullanıldı")
    expect(attrs).to_contain_text(f"BMC-{tag}")
    expect(pg.locator("#flowUsed")).to_contain_text("1 tanesi CMDB'de kullanılıyor")
    shot(pg, "web_api_dataflow_trace")
    pg.keyboard.press("Escape")
    expect(pg.locator("#detail")).not_to_have_class(re.compile(r"\bopen\b"))
    # Alınmayan kayıt nedenini söyler
    pg.goto(base_url + "/#/veri-akisi/Zabbix/not_admitted")
    pg.fill("#flowSearch", held)
    expect(pg.locator(f'#flowRecords tr[data-id="{held}"]')).to_contain_text("Geçici sunucu adı")
    pg.locator(f'#flowRecords tr[data-id="{held}"]').click()
    expect(pg.locator("#flowLinks a")).to_have_text("CMDB'ye alma kuralları")
    pg.keyboard.press("Escape")
    # Telefon genişliği
    pg.set_viewport_size({"width": 390, "height": 844})
    pg.goto(base_url + "/#/veri-akisi")
    pg.wait_for_selector("#flowFunnel")
    pg.wait_for_timeout(200)
    assert pg.evaluate("document.scrollingElement.scrollWidth - window.innerWidth") <= 1
    # Bağlayıcıları görmeyen kişi: sayılar var, kayıt listesi yok
    other = browser.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR")
    try:
        rp = other.new_page()
        rp.goto(owner_url + "/#/veri-akisi")
        expect(rp.locator("#flowNoList")).to_be_visible()
        expect(rp.locator("#flow-Zabbix a")).to_have_count(0)
    finally:
        other.close()


def _single_role_server(role: str, user: str, name: str):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": role,
                                  "EVREN_DEV_USER": user, "EVREN_DEV_NAME": name, "EVREN_DB_POOL_SIZE": "2"})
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
def platform_only_url():
    """Yalnız Platform operatörü (Okuyucu verilmemiş): CI okuyamaz (Q1)."""
    yield from _single_role_server("evren_operator", "arayuz-operator", "Arayüz Operatörü")


@pytest.fixture(scope="module")
def requester_only_url():
    """Yalnız Talep eden: CMDB'yi koşulla okur (yalnız sorumlu olduğu CI'lar; Q1)."""
    yield from _single_role_server("evren_requester", "arayuz-talep", "Arayüz Talep Eden")


@pytest.mark.parametrize("who", ["owner", "operator", "requester"])
def test_every_visible_tab_opens_without_permission_error(browser, owner_url, platform_only_url, requester_only_url,
                                                           who):
    """Q1: rolün menüde gördüğü her sekme (Daha fazla dahil) yetki hatası vermeden açılır. CI sahibi SN replikası,
    olay abonelikleri ve sistem durumunu görmez; yalnız platform rolü (operatör) CI okuyamadığı için CMDB, İşlerim ve
    Kaynaklar sekmelerini görmez, Sistem durumunu görür."""
    owner_url = {"owner": owner_url, "operator": platform_only_url, "requester": requester_only_url}[who]
    pg = browser.new_page(locale="tr-TR")
    denied: list[str] = []
    pg.on("response", lambda r: denied.append(f"{r.status} {r.url}") if r.status == 403 and "/api/v1/" in r.url else None)
    try:
        pg.goto(owner_url + "/#/genel-bakis")
        expect(pg.locator("#nav a.hub").first).to_be_visible()
        expect(pg.locator("#meButton")).to_have_attribute("aria-label", re.compile(r"^Hesabım: .+"))  # üst çubuk yarıda kalmaz
        pg.wait_for_load_state("networkidle")  # menü yeteneklerle yeniden kurulmuş olsun
        hubs = pg.locator("#nav a.hub").evaluate_all("els => els.map((a) => a.dataset.hub)")
        routes: list[str] = ["genel-bakis"]
        for hub in hubs:
            pg.locator(f"#nav a.hub[data-hub='{hub}']").click()
            expect(pg.locator(f"#nav a.hub[data-hub='{hub}']")).to_have_attribute("aria-current", "page")
            pg.wait_for_load_state("networkidle")
            routes += [r for r in pg.locator("#subnav [data-route]").evaluate_all("els => els.map((a) => a.dataset.route)")
                       if r not in routes]
        if who == "owner":
            assert "kaynaklar" in routes and "ci" in routes
            assert not {"replika", "olay-abonelikleri", "sistem-durumu"} & set(routes)
        elif who == "requester":
            # Koşullu okuyan kişi müşteri ekranlarının karşılığını görür; tam okuma isteyen veri sekmeleri gizli
            assert {"ci", "cmdb"} <= set(routes), routes
            assert not {"kuyruk", "kaynaklar", "veri-akisi", "sema", "sistem-durumu"} & set(routes), routes
        else:
            assert "sistem-durumu" in routes and "replika" in routes, routes
            assert not {"ci", "kuyruk", "kaynaklar", "veri-akisi", "politikalar", "yapay-zeka", "sema"} & set(routes)
            assert "cmdb" not in hubs
        for r in routes:
            pg.goto(f"{owner_url}/#/{r}")
            pg.wait_for_load_state("networkidle")
            bad = pg.locator("main .notice.error, main .notice.danger, main [role=alert]").filter(has_text="yetki")
            assert bad.count() == 0, (r, bad.all_inner_texts())
        assert not [d for d in denied if "/admin/readiness" not in d], denied
    finally:
        pg.close()
