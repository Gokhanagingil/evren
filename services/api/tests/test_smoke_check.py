"""Kurulum sonrası duman testi (D1.1, ADR-0093): gerçek HTTP sunucusuna karşı salt okunur denetimler."""
from __future__ import annotations

import http.server
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
import smoke_check as sc
import uvicorn
from cryptography.fernet import Fernet

from evren_api import create_app
from evren_api.config import Settings


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def evren_server(mode: str) -> Iterator[str]:
    """API'yi gerçek bir uvicorn sunucusunda açar (üretimdeki gibi Server başlığı yok)."""
    env = {"EVREN_AUTH_MODE": mode, "EVREN_DB_POOL_SIZE": "2"}
    if mode == "local":
        env["EVREN_SESSION_KEY"] = Fernet.generate_key().decode()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_env(env)), host="127.0.0.1", port=port,
                                           log_level="error", server_header=False, lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < deadline, "sunucu açılmadı"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


class _Bare(http.server.BaseHTTPRequestHandler):
    """Her şeye 200 dönen, güvenlik başlığı koymayan ve sürümünü söyleyen yanlış yapılandırılmış sunucu."""

    server_version = "nginx/1.18.0"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):  # sessiz
        pass


@contextmanager
def bare_server() -> Iterator[str]:
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Bare)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _levels(checks: list[sc.Check]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for c in checks:
        out.setdefault(c.level, []).append(c.message)
    return out


def test_smoke_passes_against_a_correctly_configured_api():
    with evren_server("local") as url:
        checks = sc.check_web(sc.Http(url), expect_auth="local")
    by = _levels(checks)
    assert "hata" not in by, by.get("hata")
    assert any("Güvenlik başlıkları tam" in m for m in by["tamam"])
    assert any("/api/v1/me → 401" in m for m in by["tamam"])
    assert any("/metrics belirteçsiz açılmıyor" in m for m in by["tamam"])
    # Düz HTTP ve yerel giriş üretimde uyarıdır
    assert any("düz HTTP" in m for m in by["uyari"])
    assert any("yerel hesaplarla" in m for m in by["uyari"])


def test_smoke_flags_development_login_and_wrong_expectation():
    with evren_server("dev") as url:
        checks = sc.check_web(sc.Http(url), expect_auth="entra")
    errors = _levels(checks)["hata"]
    assert any("Geliştirme girişi açık" in m for m in errors)
    assert any("Beklenen giriş yolu entra, görülen dev" in m for m in errors)


def test_smoke_fails_a_misconfigured_server(capsys):
    with bare_server() as url:
        checks = sc.check_web(sc.Http(url))
        gateway = sc.check_gateway(sc.Http(url))
        code = sc.main(["--url", url, "--quiet"])
    errors = _levels(checks)["hata"]
    assert any(m.startswith("Güvenlik başlığı eksik") and "Content-Security-Policy" in m for m in errors)
    assert any("Oturumsuz istek reddedilmedi" in m for m in errors)
    assert any("/metrics belirteçsiz açık" in m for m in errors)
    assert any("Giriş yolu beklenmedik" in m for m in errors)
    assert any("Server başlığı" in m for m in _levels(checks)["uyari"])
    gw = _levels(gateway)["hata"]
    assert any("TLS'siz" in m for m in gw) and any("Belirteçsiz istek reddedilmedi" in m for m in gw)
    assert code == 1
    out = capsys.readouterr().out
    assert "Duman testi BAŞARISIZ" in out and "TAMAM" not in out  # --quiet: yalnız sorunlar


def test_smoke_reports_unreachable_address():
    port = _free_port()
    checks = sc.check_web(sc.Http(f"http://127.0.0.1:{port}"))
    assert [c.level for c in checks] == ["hata"] and "bağlanılamadı" in checks[0].message
    with pytest.raises(ValueError):
        sc.Http("ftp://evren")


def test_smoke_database_uses_the_system_status_components_read_only():
    import psycopg

    from evren_api.routers.system import platform_components

    checks = sc.check_database("")  # libpq ortamı (test veritabanı)
    assert checks and not any("Bağlanılamadı" in c.message for c in checks), checks[:1]
    with psycopg.connect("") as conn, conn.cursor() as cur:
        cur.execute("SELECT now()")
        expected = [c["label"] for c in platform_components(cur, cur.fetchone()[0])]
    assert [c.area for c in checks] == expected  # sistem durumu sayfasıyla aynı bileşenler, aynı sırada
    assert "Denetim izi mühürleri" in expected
    assert {c.level for c in checks} <= {"tamam", "hata", "uyari", "bilgi"}
    bad = sc.check_database("host=127.0.0.1 port=1 connect_timeout=2")
    assert len(bad) == 1 and bad[0].level == "hata" and "127.0.0.1" not in bad[0].message
