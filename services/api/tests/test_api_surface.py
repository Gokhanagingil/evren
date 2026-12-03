"""Yüzey denetimi (D1.3, ADR-0097): uygulamadaki her API ucu kimlik ister.

Üretim biçiminde (Entra, tüketici kaydı yok) oturumsuz ve belirteçsiz istek her uçta 401 alır. Bilinçli olarak açık
uçlar aşağıdaki listededir; yeni bir uç eklendiğinde bu test onu kendiliğinden kapsar (unutulan yetki denetimi
yakalanır). Kimlikten önce çalışan bir kapı (CSRF) isteğe başlıkla geçilir, böylece ölçülen şey kimlik denetimidir.
"""
from __future__ import annotations

import re

from cryptography.fernet import Fernet
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from evren_api.app import create_app
from evren_api.config import Settings
from evren_api.entra import Entra

from .test_api_mcp import access_token
from .test_entra import CLIENT, CONFIG, TENANT, FakeJwks

#: Kimliksiz açık olan uçlar (yöntem, yol) → beklenen durumlar. Hiçbiri CMDB verisi dönmez.
PUBLIC: dict[tuple[str, str], tuple[int, ...]] = {
    ("GET", "/healthz"): (200,),                  # canlılık: yalnız {"status": "ok"}
    ("GET", "/readyz"): (200, 503),               # hazırlık: veritabanına ulaşılıyor mu; ayrıntı sızdırmaz
    ("GET", "/content/backend.json"): (200,),     # arayüz işareti: kip ve giriş türü (sır değil)
    ("GET", "/metrics"): (401, 404),              # belirteç dosyası yoksa kapalı (404), varsa belirteç ister
    ("GET", "/{path:path}"): (200, 404),          # statik arayüz dosyaları (yalnız izinli uzantılar)
    ("GET", "/auth/login"): (302, 307, 404),      # giriş akışı: Entra'ya yönlendirme (kipe göre)
    ("GET", "/auth/entra/callback"): (400, 403),  # dönüş: durum ve nonce denetimi; sahte istek reddedilir
    ("POST", "/auth/logout"): (200,),             # çerezi siler; kimlik gerektirmez
    ("POST", "/auth/local/login"): (401, 404, 422),     # yerel giriş (yalnız local kipte); biçim hatası 422
    ("POST", "/auth/local/password"): (401, 404, 422),  # oturum ister; boş gövde önce biçimden düşer
    ("GET", "/mcp"): (401, 405),                  # MCP yalnız POST
    ("POST", "/mcp"): (400, 401),                 # JSON-RPC biçim hatası 400 (veri yok), geçerli istek kimlik ister
}


def _app() -> TestClient:
    env = {"EVREN_AUTH_MODE": "entra", "EVREN_COOKIE_SECURE": "1", "EVREN_SESSION_KEY": Fernet.generate_key().decode(),
           "EVREN_ENTRA_TENANT_ID": TENANT, "EVREN_ENTRA_CLIENT_ID": CLIENT, "EVREN_ENTRA_AUTH_CONTEXT": "c1",
           "EVREN_ENTRA_REDIRECT_URI": CONFIG.redirect, "EVREN_ENTRA_CLIENT_SECRET": "x" * 32, "EVREN_DB_POOL_SIZE": "2"}
    settings = Settings.from_env(env)
    return TestClient(create_app(settings, entra=Entra(settings.entra, jwks=FakeJwks())), base_url="https://evren.ornek.test")


def _api_routes(routes) -> list[APIRoute]:
    """Uygulamanın bütün API rotaları; dahil edilen yönlendiricilerin içine de iner (FastAPI 0.16x)."""
    out: list[APIRoute] = []
    for r in routes:
        if isinstance(r, APIRoute):
            out.append(r)
        elif hasattr(r, "original_router"):
            out.extend(_api_routes(r.original_router.routes))
    return out


def _routes(app) -> list[tuple[str, str]]:
    return sorted({(m, r.path) for r in _api_routes(app.routes) for m in r.methods - {"HEAD"}})


def test_every_api_route_requires_identity():
    unexpected = []
    with _app() as c:
        routes = _routes(c.app)
        assert len(routes) > 200  # uç kataloğu gerçekten tarandı
        for method, path in routes:
            url = re.sub(r"\{[^}]+\}", "x", path)
            r = c.request(method, url, headers={"X-Evren-Request": "1"}, json={})
            expected = PUBLIC.get((method, path), (401,))
            if r.status_code not in expected:
                unexpected.append(f"{method} {path} → {r.status_code}")
    assert unexpected == []


def test_unregistered_token_cannot_reach_any_api_route():
    """Geçerli ama kayıtsız tüketici belirteci: her uç 401 (oturum ister) ya da 403 (kapı kapalı); hiçbiri veri dönmez."""
    leaks = []
    auth = {"authorization": f"Bearer {access_token()}", "X-Evren-Request": "1"}
    with _app() as c:
        for method, path in _routes(c.app):
            if (method, path) in PUBLIC:
                continue
            r = c.request(method, re.sub(r"\{[^}]+\}", "x", path), headers=auth, json={})
            if r.status_code not in (401, 403):
                leaks.append(f"{method} {path} → {r.status_code}")
    assert leaks == []
