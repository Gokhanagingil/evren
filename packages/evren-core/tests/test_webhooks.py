"""İmzalı webhook (A1.3, ADR-0059): imza ve zaman penceresi, sırrın şifrelenmesi, adres denetimi (SSRF), rol görünümü,
gruplama, geri çekilme, durum bulguları ve gerçek TLS üzerinden sabitlenmiş bağlantı (yönlendirme izlenmez). Sırlar ve
sertifikalar test içinde üretilir."""
from __future__ import annotations

import datetime as dt
import http.server
import json
import ssl
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from evren_core.webhooks import (
    EVENT_TYPES,
    AddressPolicy,
    PinnedHttpsTransport,
    SecretBox,
    WebhookError,
    batch_body,
    check_address,
    check_url,
    chunk_events,
    new_secret,
    next_delay,
    resolve,
    role_view,
    secret_fingerprint,
    sign,
    signed_headers,
    status_findings,
    verify,
)

NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)


# ------------------------------------------------------------------------------------------------- imza
def test_signature_roundtrip_window_and_wrong_secret():
    secret, other = new_secret(), new_secret()
    body = batch_body([{"id": "outbox-1", "type": "evren.cmdb.ci.changed.v1"}])
    ts = int(time.time())
    headers = signed_headers(secret, "dlv_1", ts, body)
    verify(secret, headers, body)
    assert headers["webhook-signature"] == sign(secret, "dlv_1", ts, body)
    with pytest.raises(WebhookError, match="İmza tutmuyor"):
        verify(other, headers, body)
    with pytest.raises(WebhookError, match="İmza tutmuyor"):
        verify(secret, headers, body + b" ")                                   # gövde değişti
    with pytest.raises(WebhookError, match="İmza tutmuyor"):
        verify(secret, {**headers, "webhook-id": "dlv_2"}, body)               # kimlik değişti
    with pytest.raises(WebhookError, match="zaman penceresinin"):
        verify(secret, headers, body, now=ts + 301)                            # yeniden oynatma
    with pytest.raises(WebhookError, match="eksik"):
        verify(secret, {"webhook-id": "x"}, body)
    # Sır yenilenirken alıcı birden çok imzayı kabul edebilir (boşlukla ayrılmış)
    both = {**headers, "webhook-signature": f"{sign(other, 'dlv_1', ts, body)} {headers['webhook-signature']}"}
    verify(secret, both, body)
    assert secret.startswith("whsec_") and len(secret_fingerprint(secret)) == 12
    assert secret_fingerprint(secret) != secret_fingerprint(other)


def test_secret_is_sealed_with_the_key_file(tmp_path):
    key = tmp_path / "anahtar"
    key.write_text(Fernet.generate_key().decode())
    box = SecretBox.from_file(key)
    secret = new_secret()
    token = box.seal(secret)
    assert secret.encode() not in token and box.open(token) == secret
    with pytest.raises(WebhookError, match="çözülemedi"):
        SecretBox(Fernet.generate_key()).open(token)
    assert SecretBox.from_file(None) is None
    key.write_text("gecersiz")
    with pytest.raises(WebhookError, match="geçersiz"):
        SecretBox.from_file(key)
    with pytest.raises(WebhookError, match="okunamadı"):
        SecretBox.from_file(tmp_path / "yok")


# ------------------------------------------------------------------------------------------------- adres
@pytest.mark.parametrize(("url", "needle"), [
    ("http://alici.ornek.com/x", "Yalnız https"),
    ("https://kullanici:parola@alici.ornek.com/x", "kullanıcı bilgisi"),
    ("https://alici.ornek.com/x#parca", "parça"),
    ("https:///yol", "ad yok"),
    ("https://alici.ornek.com:99999/", "kapısı"),
    ("https://alici ornek.com/", "geçersiz"),
])
def test_bad_urls(url, needle):
    with pytest.raises(WebhookError, match=needle):
        check_url(url)


def test_good_url_parts():
    assert check_url("https://Alici.Ornek.com:8443/evren/olay?kanal=cmdb") == ("alici.ornek.com", 8443,
                                                                               "/evren/olay?kanal=cmdb")
    assert check_url("https://alici.ornek.com") == ("alici.ornek.com", 443, "/")


@pytest.mark.parametrize(("ip", "needle"), [
    ("127.0.0.1", "loopback"), ("::1", "loopback"), ("::ffff:127.0.0.1", "loopback"),
    ("169.254.169.254", "meta-verisi"), ("fe80::1", "meta-verisi"), ("224.0.0.1", "çoklu yayın"),
    ("0.0.0.0", "ayrılmış"), ("240.0.0.1", "ayrılmış"),  # noqa: S104 - denetlenen adres, bağlanılmıyor
    ("10.1.2.3", "izin listesindeki"), ("192.168.1.10", "izin listesindeki"), ("172.16.0.5", "izin listesindeki"),
    ("100.64.0.1", "izin listesindeki"), ("fd00::1", "izin listesindeki"),
])
def test_forbidden_addresses(ip, needle):
    with pytest.raises(WebhookError, match=needle) as exc:
        check_address(ip, "alici.ornek.com", AddressPolicy())
    assert ip not in str(exc.value)                                           # adres iletiye yansımaz
    assert exc.value.retryable is False


def test_private_addresses_only_for_listed_hosts_and_never_loopback():
    policy = AddressPolicy.from_text("ic-sistem.kurum.local, .bt.kurum.local")
    check_address("10.1.2.3", "ic-sistem.kurum.local", policy)
    check_address("10.1.2.3", "olay.bt.kurum.local", policy)
    check_address("93.184.216.34", "alici.ornek.com", AddressPolicy())
    with pytest.raises(WebhookError):
        check_address("10.1.2.3", "baska.kurum.local", policy)
    with pytest.raises(WebhookError, match="loopback"):
        check_address("127.0.0.1", "ic-sistem.kurum.local", policy)       # izin listesi döngüyü açmaz
    with pytest.raises(WebhookError, match="meta-verisi"):
        check_address("169.254.169.254", "ic-sistem.kurum.local", policy)


def test_every_resolved_address_must_be_allowed():
    def mixed(*_a, **_k):
        return [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("10.0.0.7", 443))]

    with pytest.raises(WebhookError, match="izin listesindeki"):
        resolve("alici.ornek.com", 443, AddressPolicy(), mixed)
    assert resolve("93.184.216.34", 443, AddressPolicy()) == ["93.184.216.34"]   # ad değil, adres

    def fails(*_a, **_k):
        raise OSError("çözülemedi")

    with pytest.raises(WebhookError, match="çözülemedi") as exc:
        resolve("yok.ornek.com", 443, AddressPolicy(), fails)
    assert exc.value.retryable


# ------------------------------------------------------------------------------------------------- gövde
EVENT = {"id": "outbox-9", "type": "evren.cmdb.ci.changed.v1",
         "data": {"class": "cmdb_ci_linux_server", "changes": [
             {"attribute": "name", "new": "web-01"}, {"attribute": "ram", "new": 16},
             {"attribute": "u_gizli", "new": None, "redacted": True}, {"attribute": "relation", "new": {"child": "x"}}]}}
RANKS = {"name": 1, "ram": 2, "u_gizli": 3}


def test_role_view_keeps_only_what_the_role_may_see():
    assert role_view(EVENT, readable=False, max_rank=3, field_rank=RANKS.get) is None
    full = role_view(EVENT, readable=True, max_rank=1, field_rank=RANKS.get)
    assert [c["attribute"] for c in full["data"]["changes"]] == ["name", "relation"]   # ram gizli, redacted gitmez
    assert [c["attribute"] for c in EVENT["data"]["changes"]][1] == "ram"              # girdi değişmez


def test_batches_backoff_and_catalog():
    assert [len(c) for c in chunk_events(list(range(250)))] == [100, 100, 50]
    assert [next_delay(a).total_seconds() / 60 for a in (1, 2, 3, 7, 8, 20)] == [1, 2, 4, 60, 60, 60]
    assert set(EVENT_TYPES) == {"cmdb.ci.created.v1", "cmdb.ci.changed.v1", "evren.ci.split.v1",
                                "evren.ci.merged.v1", "evren.ci.unmerged.v1"}
    assert json.loads(batch_body([EVENT]))[0]["id"] == "outbox-9"


def test_status_findings():
    base = {"active": 2, "paused": 0, "suspended": [], "pending": 0, "oldest_pending": None, "failed_24h": 0,
            "now": NOW}
    assert status_findings(**{**base, "active": 0})[0] == "off"
    assert status_findings(**base) == ("ok", [])
    state, msgs = status_findings(**{**base, "suspended": ["ITSM"]})
    assert state == "warn" and "ITSM" in msgs[0]
    state, msgs = status_findings(**{**base, "pending": 40, "oldest_pending": NOW - dt.timedelta(minutes=45)})
    assert state == "warn" and "45 dk" in msgs[0]
    assert status_findings(**{**base, "failed_24h": 3, "delivered_24h": 12}) == ("ok", [])   # yeniden deneme olağan
    state, msgs = status_findings(**{**base, "failed_24h": 3})
    assert state == "warn" and "hiç başarılı teslim yok" in msgs[0]


# ------------------------------------------------------------------------------------------------- belge örneği
def test_receiver_example_in_the_api_document_verifies_real_deliveries():
    """docs/08'deki alıcı örneği (alıcı ekibine verilen kod) Evren'in imzasını doğrular, yanlış sırrı ve eski
    zaman damgasını reddeder: belge kodla birlikte bozulamaz."""
    doc = (Path(__file__).resolve().parents[3] / "docs" / "08-api-ve-entegrasyon.md").read_text(encoding="utf-8")
    section = doc.split("**Alıcı tarafında doğrulama**", 1)[1]
    code = section.split("```python", 1)[1].split("```", 1)[0]
    ns: dict = {}
    exec(compile(code, "docs/08-api-ve-entegrasyon.md", "exec"), ns)  # noqa: S102  # nosec B102 - depodaki belge
    secret = new_secret()
    body = batch_body([{"id": "outbox-7", "type": "evren.cmdb.ci.changed.v1", "data": {"class": "cmdb_ci_linux_server"}}])
    headers = signed_headers(secret, "dlv_7", int(time.time()), body)
    assert ns["verify"](secret, headers, body)[0]["id"] == "outbox-7"
    with pytest.raises(ValueError, match="imza"):
        ns["verify"](new_secret(), headers, body)
    with pytest.raises(ValueError, match="imza"):
        ns["verify"](secret, headers, body + b" ")
    old = signed_headers(secret, "dlv_7", int(time.time()) - 600, body)
    with pytest.raises(ValueError, match="zaman"):
        ns["verify"](secret, old, body)


# ------------------------------------------------------------------------------------------------- gerçek TLS
def _certificate(tmp: Path) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5))
            .not_valid_after(dt.datetime.now(dt.UTC) + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = tmp / "cert.pem", tmp / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_file, key_file


@pytest.fixture
def https_receiver(tmp_path) -> Iterator[tuple[int, list[dict], Path]]:
    got: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["content-length"]))
            got.append({"path": self.path, "headers": dict(self.headers), "body": body})
            if self.path.startswith("/yonlendir"):
                self.send_response(302)
                self.send_header("Location", "https://169.254.169.254/latest/meta-data")
            else:
                self.send_response(204)
            self.end_headers()

        def log_message(self, *_a) -> None:
            return

    cert, key = _certificate(tmp_path)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], got, cert
    server.shutdown()


def test_pinned_tls_delivery_does_not_follow_redirects(https_receiver):
    port, got, cert = https_receiver
    secret = new_secret()
    body = batch_body([EVENT])
    transport = PinnedHttpsTransport(AddressPolicy(allow_loopback=True), ca_file=str(cert), timeout=5)
    resp = transport.post(f"https://localhost:{port}/evren", signed_headers(secret, "dlv_7", int(time.time()), body),
                          body)
    assert resp.status == 204
    verify(secret, got[0]["headers"], got[0]["body"])                           # alıcı imzayı doğrular
    headers = {k.lower(): v for k, v in got[0]["headers"].items()}
    assert got[0]["path"] == "/evren" and headers["content-type"] == "application/cloudevents-batch+json"
    redirect = transport.post(f"https://localhost:{port}/yonlendir", {"content-type": "application/json"}, b"[]")
    assert redirect.status == 302 and len(got) == 2                             # meta-veri adresine gidilmedi
    # Varsayılan politika döngü adresini reddeder; sertifikası tanınmayan alıcıya bağlanılmaz
    with pytest.raises(WebhookError, match="loopback"):
        PinnedHttpsTransport(timeout=5).post(f"https://localhost:{port}/evren", {}, b"[]")
    with pytest.raises(WebhookError, match="ulaşılamadı") as exc:
        PinnedHttpsTransport(AddressPolicy(allow_loopback=True), timeout=5).post(
            f"https://localhost:{port}/evren", {}, b"[]")
    assert exc.value.retryable and len(got) == 2


def test_pinned_delivery_tries_every_checked_address(https_receiver):
    """Ad birden çok adrese çözülür ve alıcı yalnız birinde dinlerse sıradaki denetlenmiş adres denenir (ör. önce IPv6
    döngü adresi, sunucu IPv4'te). İstek yalnız bağlantı kurulunca gider: tek istek ulaşır."""
    import socket

    port, got, cert = https_receiver

    def resolver(host, prt, **_kw):       # ilk adreste (127.0.0.3) dinleyen yok: bağlantı reddedilir
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.3", prt)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", prt))]

    transport = PinnedHttpsTransport(AddressPolicy(allow_loopback=True), ca_file=str(cert), timeout=5,
                                     resolver=resolver)
    assert transport.post(f"https://localhost:{port}/evren", {"content-type": "application/json"}, b"[]").status == 204
    assert len(got) == 1
