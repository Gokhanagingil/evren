#!/usr/bin/env python3
"""Kurulum sonrası duman testi (D1.1, ADR-0093) — SALT OKUNUR: hiçbir kayıt yazmaz, oturum açmaz.

    docker compose run --rm smoke                                   # üretim yığınında (deploy/production)
    python tools/smoke_check.py --url https://evren.kurum.local --ca-file /etc/evren/ca/kurum-ca.pem
    python tools/smoke_check.py --url … --gateway-url https://evren-alim.kurum.local:8089 --database

Denetimler:

* **Arayüz ve API (kullanıcının açtığı adres):** canlılık ve hazırlık; sertifika (geçerli, süresi); güvenlik başlıkları
  (``evren_core.web`` ile birebir, HTTPS'te HSTS); oturumsuz API isteğinin 401 alması; /metrics'in belirteçsiz
  açılmaması; giriş yolunun (Entra'ya ya da yerel giriş sayfasına) yönlenmesi; sunucu sürümünün sızmaması.
* **Alım geçidi (isteğe bağlı):** canlılık, belirteçsiz isteğin 401 alması, TLS.
* **Veritabanı (isteğe bağlı, ``--database``):** sistem durumu sayfasının bileşenleri aynı hesapla — göçler, servis
  nabızları, olay yayını, yedekleme, değişim geçmişi, denetim izi mühürleri … Bağlantı salt okunur oturumla açılır
  (``default_transaction_read_only``).

Hata varsa çıkış kodu 1. Çıktıda sır ya da bağlantı bilgisi yoktur.
"""
from __future__ import annotations

import argparse
import http.client
import os
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in ("packages/evren-core/src", "services/api"):
    if str(REPO_ROOT / _p) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / _p))

from evren_core.web import HSTS, SECURITY_HEADERS  # noqa: E402

#: Sertifikanın bitmesine bu kadar gün kala uyarı
CERT_WARN_DAYS = 30
ENTRA_HOST = "login.microsoftonline.com"
STATE_LEVEL = {"bad": "hata", "warn": "uyari", "off": "bilgi", "ok": "tamam"}
LEVEL_TR = {"tamam": "TAMAM", "hata": "HATA", "uyari": "UYARI", "bilgi": "BİLGİ"}


@dataclass(frozen=True)
class Check:
    level: str  # tamam | hata | uyari | bilgi
    area: str
    message: str

    def line(self) -> str:
        return f"{LEVEL_TR[self.level]:<5} {self.area}: {self.message}"


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes
    cert: dict[str, Any] | None


class Http:
    """Yönlendirme izlemeyen, sertifika doğrulayan küçük istemci (yalnız GET)."""

    def __init__(self, base: str, *, ca_file: str | None = None, timeout: float = 10.0) -> None:
        parts = urlsplit(base)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ValueError("Adres https://sunucu[:port] biçiminde olmalı")
        self.scheme, self.host = parts.scheme, parts.hostname
        self.port = parts.port or (443 if parts.scheme == "https" else 80)
        self.prefix = parts.path.rstrip("/")
        self.timeout = timeout
        self.context = ssl.create_default_context(cafile=ca_file) if parts.scheme == "https" else None

    def get(self, path: str, headers: dict[str, str] | None = None) -> Response:
        if self.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=self.context)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("GET", self.prefix + path, headers={"Accept": "application/json, text/html",
                                                             "User-Agent": "evren-smoke-check", **(headers or {})})
            r = conn.getresponse()
            body = r.read(262_144)
            cert = conn.sock.getpeercert() if self.scheme == "https" and conn.sock else None  # type: ignore[union-attr]
            return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, body, cert)
        finally:
            conn.close()


def _cert_days(cert: dict[str, Any] | None) -> int | None:
    if not cert or "notAfter" not in cert:
        return None
    return int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)


def check_web(client: Http, *, expect_auth: str | None = None) -> list[Check]:
    """Kullanıcının açtığı adres: arayüz, API, giriş yolu ve güvenlik başlıkları."""
    area = "Arayüz ve API"
    out: list[Check] = []
    try:
        health = client.get("/healthz")
    except ssl.SSLCertVerificationError as exc:
        return [Check("hata", area, f"Sertifika doğrulanamadı ({exc.verify_message}); kurum CA paketini "
                                    "--ca-file ile verin ya da sertifikayı düzeltin")]
    except (OSError, http.client.HTTPException) as exc:
        return [Check("hata", area, f"Adrese bağlanılamadı ({type(exc).__name__})")]
    out.append(Check("tamam" if health.status == 200 else "hata", area, f"Canlılık (/healthz) → {health.status}"))
    ready = client.get("/readyz")
    out.append(Check("tamam" if ready.status == 200 else "hata", area,
                     f"Hazırlık, veritabanı erişimi (/readyz) → {ready.status}"))
    if client.scheme != "https":
        out.append(Check("uyari", area, "Adres düz HTTP: kullanıcı trafiği TLS ters vekilinden geçmeli"))
    else:
        days = _cert_days(health.cert)
        if days is None:
            out.append(Check("uyari", area, "Sertifikanın bitiş tarihi okunamadı"))
        elif days < 0:
            out.append(Check("hata", area, "Sertifikanın süresi dolmuş"))
        elif days < CERT_WARN_DAYS:
            out.append(Check("uyari", area, f"Sertifikanın bitmesine {days} gün var"))
        else:
            out.append(Check("tamam", area, f"Sertifika geçerli ({days} gün kaldı)"))

    page = client.get("/")
    missing = [k for k, v in SECURITY_HEADERS.items() if page.headers.get(k.lower()) != v]
    if client.scheme == "https" and page.headers.get("strict-transport-security") != HSTS:
        missing.append("Strict-Transport-Security")
    out.append(Check("hata" if missing else "tamam", area,
                     ("Güvenlik başlığı eksik ya da farklı: " + ", ".join(missing)) if missing else
                     f"Güvenlik başlıkları tam (CSP script-src 'self'{', HSTS' if client.scheme == 'https' else ''})"))
    server = page.headers.get("server", "")
    if any(ch.isdigit() for ch in server) or "uvicorn" in server.lower():
        out.append(Check("uyari", area, "Server başlığı yazılım sürümünü açık ediyor; ters vekilde kaldırın"))
    if page.status not in (200, 303):
        out.append(Check("hata", area, f"Ana sayfa açılmıyor → {page.status}"))

    for path in ("/api/v1/me", "/api/v1/ci?limit=1"):
        r = client.get(path)
        out.append(Check("tamam" if r.status == 401 else "hata", area,
                         f"Oturumsuz istek reddediliyor ({path.split('?')[0]} → {r.status})" if r.status == 401 else
                         f"Oturumsuz istek reddedilmedi ({path.split('?')[0]} → {r.status}); kimlik doğrulama kapalı "
                         "olabilir"))
    metrics = client.get("/metrics")
    out.append(Check("tamam" if metrics.status in (401, 404) else "hata", area,
                     f"/metrics belirteçsiz açılmıyor (→ {metrics.status})" if metrics.status in (401, 404) else
                     f"/metrics belirteçsiz açık (→ {metrics.status})"))

    login = client.get("/auth/login")
    location = login.headers.get("location", "")
    target = urlsplit(location)
    if login.status in (302, 303) and target.hostname == ENTRA_HOST:
        mode = "entra"
        out.append(Check("tamam", area, "Giriş Entra ID'ye yönleniyor"))
    elif login.status in (302, 303) and target.path.endswith("/giris.html") and not target.hostname:
        mode = "local"
        out.append(Check("uyari", area, "Giriş yerel hesaplarla (local): kurum standardı Entra ve MFA"))
    elif login.status in (302, 303) and target.path in ("", "/") and not target.hostname:
        mode = "dev"
        out.append(Check("hata", area, "Geliştirme girişi açık (dev): üretimde verilemez"))
    else:
        mode = "?"
        out.append(Check("hata", area, f"Giriş yolu beklenmedik (/auth/login → {login.status})"))
    if expect_auth and mode != expect_auth:
        out.append(Check("hata", area, f"Beklenen giriş yolu {expect_auth}, görülen {mode}"))
    return out


def check_gateway(client: Http) -> list[Check]:
    area = "Alım geçidi"
    try:
        health = client.get("/healthz")
    except ssl.SSLCertVerificationError as exc:
        return [Check("hata", area, f"Sertifika doğrulanamadı ({exc.verify_message})")]
    except (OSError, http.client.HTTPException) as exc:
        return [Check("hata", area, f"Adrese bağlanılamadı ({type(exc).__name__})")]
    out = [Check("tamam" if health.status == 200 else "hata", area, f"Canlılık (/healthz) → {health.status}")]
    if client.scheme != "https":
        out.append(Check("hata", area, "Geçit TLS'siz: bağlayıcı belirteçleri ağda açık gider"))
    else:
        days = _cert_days(health.cert)
        if days is not None:
            out.append(Check("hata" if days < 0 else "uyari" if days < CERT_WARN_DAYS else "tamam", area,
                             "Sertifikanın süresi dolmuş" if days < 0 else f"Sertifika geçerli ({days} gün kaldı)"))
    r = client.get("/ingest/v1/runs/00000000-0000-0000-0000-000000000000")
    out.append(Check("tamam" if r.status == 401 else "hata", area,
                     f"Belirteçsiz istek reddediliyor (→ {r.status})" if r.status == 401 else
                     f"Belirteçsiz istek reddedilmedi (→ {r.status})"))
    return out


def check_database(conninfo: str) -> list[Check]:
    """Sistem durumu sayfasının bileşenleri (API ile aynı hesap), salt okunur oturumda."""
    import psycopg

    from evren_api.routers.system import platform_components

    out: list[Check] = []
    try:
        with psycopg.connect(conninfo, options="-c default_transaction_read_only=on", connect_timeout=10) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT now()")
                now = cur.fetchone()[0]
                components = platform_components(cur, now)
    except psycopg.Error as exc:
        return [Check("hata", "Veritabanı", f"Bağlanılamadı ya da sorgu reddedildi ({type(exc).__name__})")]
    for c in components:
        level = STATE_LEVEL[c["state"]]
        out.append(Check(level, c["label"], c["summary"]))
    return out


def summary(checks: list[Check]) -> str:
    n = {lvl: sum(1 for c in checks if c.level == lvl) for lvl in LEVEL_TR}
    head = "Duman testi BAŞARISIZ" if n["hata"] else "Duman testi geçti"
    return f"{head}: {n['tamam']} tamam, {n['hata']} hata, {n['uyari']} uyarı, {n['bilgi']} bilgi"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("EVREN_PUBLIC_URL"),
                    help="kullanıcıların açtığı adres (öntanımlı EVREN_PUBLIC_URL)")
    ap.add_argument("--gateway-url", default=os.environ.get("EVREN_GATEWAY_URL"),
                    help="alım geçidinin adresi (öntanımlı EVREN_GATEWAY_URL)")
    ap.add_argument("--ca-file", default=os.environ.get("EVREN_SMOKE_CA_FILE") or None,
                    help="kurum CA paketi (öntanımlı sistem güven deposu)")
    ap.add_argument("--expect-auth", choices=("entra", "local"), help="beklenen giriş yolu")
    ap.add_argument("--database", action="store_true",
                    help="veritabanı bileşenleri (EVREN_DATABASE_URL_FILE; salt okunur oturum)")
    ap.add_argument("--quiet", action="store_true", help="yalnız sorunları yaz")
    args = ap.parse_args(argv)
    if not args.url:
        ap.error("--url ya da EVREN_PUBLIC_URL gerekli")

    checks: list[Check] = []
    try:
        checks += check_web(Http(args.url, ca_file=args.ca_file), expect_auth=args.expect_auth)
        if args.gateway_url:
            checks += check_gateway(Http(args.gateway_url, ca_file=args.ca_file))
    except ValueError as exc:
        ap.error(str(exc))
    if args.database:
        path = os.environ.get("EVREN_DATABASE_URL_FILE")
        if not path:
            checks.append(Check("hata", "Veritabanı", "EVREN_DATABASE_URL_FILE tanımlı değil"))
        else:
            try:
                conninfo = Path(path).read_text(encoding="utf-8").strip()
            except OSError:
                checks.append(Check("hata", "Veritabanı", "Bağlantı dosyası okunamadı"))
            else:
                checks += check_database(conninfo)
    for c in checks:
        if args.quiet and c.level in ("tamam", "bilgi"):
            continue
        print(c.line())
    print(summary(checks) + f" — {datetime.now(UTC):%d.%m.%Y %H:%M} UTC")
    return 1 if any(c.level == "hata" for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
