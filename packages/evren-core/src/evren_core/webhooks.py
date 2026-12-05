"""İmzalı webhook ile olay aboneliği (A1.3, F2-06, ADR-0059).

Dış sistemler CI yaşam döngüsü olaylarına HTTPS ile abone olur. Teslimi görev çalışanı yapar (tek etkin örnek,
ADR-0057); kaynak, golden record değişikliğiyle aynı işlemde yazılan olay kaydıdır (``events.outbox``). Kafka
açık olsun olmasın aynı çalışır.

* **Biçim:** CloudEvents toplu gövdesi (``application/cloudevents-batch+json``). Her olay mevcut sözleşmedir
  (``evren_core.messaging.outbox_message``); kimlik ``outbox-<id>``, alıcı tekrarı onunla ayıklar (en az bir kez).
* **İmza ("Standard Webhooks"):** ``webhook-id``, ``webhook-timestamp`` ve ``webhook-signature: v1,<base64>``
  başlıkları; imza ``HMAC-SHA256(sır, "<id>.<zaman>.<gövde>")``. Alıcı zamanı 5 dakikadan eski isteği reddeder
  (yeniden oynatma). Sır ``whsec_`` önekli, bir kez gösterilir; veritabanında anahtar dosyasıyla şifreli durur.
* **Görünürlük:** Abonelik bir makine rolüne bağlıdır. Olay, rolün o sınıfta KOŞULSUZ okuma izni varsa gider;
  değişiklik listesinden rolün göremeyeceği hassasiyetteki alanlar çıkarılır. Gizli (confidential/restricted)
  alanların değeri olay kaydında zaten yoktur; webhook'ta alan da gönderilmez.
* **Adres (SSRF):** Yalnız https; kullanıcı bilgisi yok. Ad çözülür ve BÜTÜN adresler denetlenir; bağlantı
  denetlenen adrese sabitlenir (ad sonradan başka adrese dönemez), sertifika ve SNI ad üzerinden doğrulanır,
  yönlendirme izlenmez. Döngü, bağlantı yerel, çoklu yayın, ayrılmış adresler her zaman reddedilir; özel ağ
  adresi yalnızca ad kurum izin listesindeyse kabul edilir.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

__all__ = ["BATCH_CONTENT_TYPE", "EVENT_TYPES", "MAX_BATCH_EVENTS", "PING_TYPE",
           "SIGNATURE_TOLERANCE", "SUSPEND_AFTER", "AddressPolicy", "PinnedHttpsTransport", "SecretBox",
           "SimulatedReceiver", "WebhookError", "WebhookResponse", "batch_body", "check_url", "chunk_events",
           "new_secret", "next_delay", "ping_event", "role_view", "secret_fingerprint", "sign", "signed_headers",
           "status_findings", "verify"]

#: Abone olunabilen olay türleri (olay kaydındaki ad → Türkçe açıklama)
EVENT_TYPES: dict[str, str] = {
    "cmdb.ci.created.v1": "CI oluşturuldu",
    "cmdb.ci.changed.v1": "CI değişti (öznitelik, ilişki, yaşam döngüsü)",
    "evren.ci.split.v1": "Birleştirme ayrıldı",
    "evren.ci.merged.v1": "Mükerrer CI ana CI ile birleştirildi",
    "evren.ci.unmerged.v1": "Mükerrer CI birleştirmesi geri alındı",
}
PING_TYPE = "evren.webhook.ping.v1"
BATCH_CONTENT_TYPE = "application/cloudevents-batch+json"
MAX_BATCH_EVENTS = 100
SIGNATURE_TOLERANCE = timedelta(minutes=5)
#: Art arda bu kadar başarısız denemeden sonra abonelik askıya alınır (geri çekilmeyle yaklaşık 4 saat)
SUSPEND_AFTER = 10
MAX_RESPONSE_BYTES = 64 * 1024
SECRET_PREFIX = "whsec_"  # noqa: S105  # nosec B105 - önek, sır değil (Standard Webhooks)


class WebhookError(ValueError):
    """Webhook hatası; ileti sır, gövde veya alıcı yanıtı içermez."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


# ---------------------------------------------------------------------------------------------- sır ve imza
def new_secret() -> str:
    return SECRET_PREFIX + base64.b64encode(secrets.token_bytes(32)).decode()


def _key(secret: str) -> bytes:
    if not secret.startswith(SECRET_PREFIX):
        raise WebhookError("Webhook sırrı tanınmadı")
    try:
        return base64.b64decode(secret[len(SECRET_PREFIX):], validate=True)
    except (ValueError, TypeError):
        raise WebhookError("Webhook sırrı tanınmadı") from None


def secret_fingerprint(secret: str) -> str:
    """Sırrın kısa parmak izi (gösterim ve karşılaştırma için; sırrı açığa çıkarmaz)."""
    return hashlib.sha256(_key(secret)).hexdigest()[:12]


def sign(secret: str, msg_id: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(_key(secret), f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def signed_headers(secret: str, msg_id: str, timestamp: int, body: bytes,
                   previous: str | None = None) -> dict[str, str]:
    """İmzalı başlıklar. ``previous``: döndürmenin geçiş süresindeki eski sır (R1.4); imza listesine o da eklenir
    (Standard Webhooks: boşlukla ayrılmış ``v1,…`` listesi), alıcı hangisini biliyorsa onunla doğrular."""
    sigs = [sign(secret, msg_id, timestamp, body)] + ([sign(previous, msg_id, timestamp, body)] if previous else [])
    return {"content-type": BATCH_CONTENT_TYPE, "user-agent": "Evren-Webhook/1", "webhook-id": msg_id,
            "webhook-timestamp": str(timestamp), "webhook-signature": " ".join(sigs)}


def verify(secret: str, headers: Mapping[str, str], body: bytes, *, now: float | None = None,
           tolerance: timedelta = SIGNATURE_TOLERANCE) -> None:
    """Alıcı tarafı doğrulaması (belgedeki örnek ve testler): imza ve zaman penceresi. Hata varsa ``WebhookError``."""
    h = {k.lower(): v for k, v in headers.items()}
    msg_id, ts, sigs = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature", "")
    if not msg_id or not ts or not sigs:
        raise WebhookError("İmza başlıkları eksik")
    try:
        when = int(ts)
    except ValueError:
        raise WebhookError("Zaman damgası geçersiz") from None
    if abs((time.time() if now is None else now) - when) > tolerance.total_seconds():
        raise WebhookError("İstek zaman penceresinin dışında (yeniden oynatma olabilir)")
    expected = sign(secret, msg_id, when, body)
    if not any(hmac.compare_digest(expected, s) for s in sigs.split()):
        raise WebhookError("İmza tutmuyor")


@dataclass(frozen=True)
class SecretBox:
    """Abonelik sırrının veritabanında şifreli saklanması (Fernet; anahtar yalnız dosyadan)."""

    key: bytes = field(repr=False)

    @classmethod
    def from_file(cls, path: str | Path | None) -> SecretBox | None:
        if not path:
            return None
        try:
            key = Path(path).read_text(encoding="utf-8").strip().encode()
        except OSError:
            raise WebhookError("Webhook anahtar dosyası okunamadı") from None
        try:
            from cryptography.fernet import Fernet

            Fernet(key)
        except (ValueError, TypeError):
            raise WebhookError("Webhook anahtarı geçersiz (Fernet anahtarı bekleniyor)") from None
        return cls(key)

    def seal(self, secret: str) -> bytes:
        from cryptography.fernet import Fernet

        return Fernet(self.key).encrypt(secret.encode())

    def open(self, token: bytes) -> str:
        from cryptography.fernet import Fernet, InvalidToken

        try:
            return Fernet(self.key).decrypt(bytes(token)).decode()
        except InvalidToken:
            raise WebhookError("Webhook sırrı çözülemedi (anahtar değişmiş olabilir)") from None


# ---------------------------------------------------------------------------------------------- adres denetimi
@dataclass(frozen=True)
class AddressPolicy:
    """``allowed_hosts``: özel ağdaki alıcılar için kurum izin listesi (tam ad veya ``.alanadi`` soneki)."""

    allowed_hosts: tuple[str, ...] = ()
    allow_loopback: bool = False  # yalnız testler (ortam değişkeniyle açılamaz)

    def host_listed(self, host: str) -> bool:
        host = host.lower().rstrip(".")
        return any(host == a or (a.startswith(".") and host.endswith(a)) for a in self.allowed_hosts)

    @classmethod
    def from_text(cls, text: str | None) -> AddressPolicy:
        hosts = tuple(sorted({h.strip().lower() for h in (text or "").replace(",", " ").split() if h.strip()}))
        return cls(hosts)


def check_url(url: str) -> tuple[str, int, str]:
    """Abonelik adresi: (ad, kapı, yol+sorgu). Yalnız https, kullanıcı bilgisi ve parça yok."""
    if not isinstance(url, str) or len(url) > 2000 or any(c.isspace() for c in url):
        raise WebhookError("Adres geçersiz")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise WebhookError("Yalnız https adresine teslim edilir")
    if parts.username or parts.password or "@" in parts.netloc:
        raise WebhookError("Adreste kullanıcı bilgisi olamaz (kimlik doğrulama imzayla yapılır)")
    if parts.fragment:
        raise WebhookError("Adreste parça (#) olamaz")
    host = (parts.hostname or "").lower()
    if not host:
        raise WebhookError("Adreste ad yok")
    try:
        port = parts.port or 443
    except ValueError:
        raise WebhookError("Adresin kapısı geçersiz") from None
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return host, port, path


def check_address(ip_text: str, host: str, policy: AddressPolicy) -> None:
    """Bağlanılacak adres izinli mi? Değilse ``WebhookError`` (neden Türkçe, adres yansıtılmaz)."""
    ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        if policy.allow_loopback:
            return
        raise WebhookError("Yerel (loopback) adrese teslim edilmez")
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise WebhookError("Bağlantı yerel, çoklu yayın veya ayrılmış adrese teslim edilmez (ör. bulut meta-verisi)")
    if not ip.is_global and not policy.host_listed(host):
        raise WebhookError("Özel ağ adresine yalnız kurum izin listesindeki adlar için teslim edilir")


def resolve(host: str, port: int, policy: AddressPolicy,
            resolver: Callable[..., Any] = socket.getaddrinfo) -> list[str]:
    """Adı çözer; BÜTÜN adresler izinli olmalı (biri bile değilse ret: karışık kayıtla atlatma olmasın)."""
    try:
        ip_literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip_literal = None
    if ip_literal is not None:
        addrs = [str(ip_literal)]
    else:
        try:
            infos = resolver(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise WebhookError("Alıcının adı çözülemedi", retryable=True) from None
        addrs = list(dict.fromkeys(str(i[4][0]) for i in infos))
    if not addrs:
        raise WebhookError("Alıcının adı çözülemedi", retryable=True)
    for a in addrs:
        check_address(a, host, policy)
    return addrs


# ---------------------------------------------------------------------------------------------- taşıma
@dataclass(frozen=True)
class WebhookResponse:
    status: int
    seconds: float


class _PinnedConnection(http.client.HTTPSConnection):
    """Denetlenen adrese bağlanır; sertifika ve SNI ad üzerinden doğrulanır."""

    def __init__(self, host: str, ip: str, port: int, context: ssl.SSLContext, timeout: float) -> None:
        super().__init__(host, port, context=context, timeout=timeout)
        self._pinned_ip = ip
        self._ctx = context

    def connect(self) -> None:
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._ctx.wrap_socket(sock, server_hostname=self.host)


class PinnedHttpsTransport:
    """Gerçek teslim: ad çözülür, adresler denetlenir, bağlantı denetlenen adrese sabitlenir, yönlendirme izlenmez."""

    def __init__(self, policy: AddressPolicy | None = None, *, ca_file: str | None = None, timeout: float = 10.0,
                 resolver: Callable[..., Any] = socket.getaddrinfo) -> None:
        self.policy = policy or AddressPolicy()
        self.context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
        self.timeout = timeout
        self.resolver = resolver

    def post(self, url: str, headers: Mapping[str, str], body: bytes) -> WebhookResponse:
        host, port, path = check_url(url)
        ips = resolve(host, port, self.policy, self.resolver)
        t0 = time.monotonic()
        last: BaseException | None = None
        # Denetlenen adresler sırayla denenir (ör. ad hem IPv6 hem IPv4'e çözülür, alıcı yalnız birinde dinler).
        # İstek yalnız bağlantı ve TLS el sıkışması kurulunca gönderilir: başka adrese geçmek tekrar teslim üretmez.
        for ip in ips:
            conn = _PinnedConnection(host, ip, port, self.context, self.timeout)
            try:
                conn.connect()
            except (OSError, ssl.SSLError) as exc:
                conn.close()
                last = exc
                continue
            try:
                conn.request("POST", path, body=body, headers=dict(headers))
                resp = conn.getresponse()
                resp.read(MAX_RESPONSE_BYTES)
                return WebhookResponse(resp.status, round(time.monotonic() - t0, 3))
            except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
                last = exc
                break
            finally:
                conn.close()
        kind = "zaman aşımı" if isinstance(last, TimeoutError | socket.timeout) else type(last).__name__
        raise WebhookError(f"Alıcıya ulaşılamadı ({kind})", retryable=True)


@dataclass
class SimulatedReceiver:
    """Bellek içi alıcı (testler, önizleme). ``plan``: sırayla dönecek durum kodları veya ``"timeout"``; bitince 200.
    İmzayı ``secret`` ile doğrular; ``requests`` gelen istekleri tutar."""

    secret: str | None = None
    plan: list[int | str] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    policy: AddressPolicy = field(default_factory=AddressPolicy)
    resolver: Callable[..., Any] | None = None

    def post(self, url: str, headers: Mapping[str, str], body: bytes) -> WebhookResponse:
        host, port, _ = check_url(url)
        if self.resolver is not None:
            resolve(host, port, self.policy, self.resolver)
        outcome = self.plan.pop(0) if self.plan else 200
        if outcome == "timeout":
            raise WebhookError("Alıcıya ulaşılamadı (zaman aşımı)", retryable=True)
        verified = None
        if self.secret:
            try:
                verify(self.secret, headers, body)
                verified = True
            except WebhookError:
                verified = False
        self.requests.append({"url": url, "headers": dict(headers), "body": json.loads(body), "raw": body,
                              "verified": verified, "status": outcome})
        return WebhookResponse(int(outcome), 0.01)


# ---------------------------------------------------------------------------------------------- gövde
def role_view(event: Mapping[str, Any], *, readable: bool, max_rank: int,
              field_rank: Callable[[str], int]) -> dict[str, Any] | None:
    """CloudEvent'in abonenin rolüne göre görünümü. Sınıf okunamıyorsa ``None``; değişiklik listesinden rolün
    göremeyeceği alanlar ve değeri olay kaydında gizlenmiş alanlar çıkarılır (alan adı da gitmez)."""
    if not readable:
        return None
    out = dict(event)
    data = dict(event.get("data") or {})
    changes = data.get("changes")
    if isinstance(changes, list):
        data["changes"] = [c for c in changes if isinstance(c, Mapping) and not c.get("redacted")
                           and (c.get("attribute") == "relation" or field_rank(str(c.get("attribute"))) <= max_rank)]
    out["data"] = data
    return out


def ping_event(subscription: str, at: datetime) -> dict[str, Any]:
    return {"specversion": "1.0", "id": f"ping-{secrets.token_hex(8)}", "source": "urn:evren:cmdb", "type": PING_TYPE,
            "time": at.isoformat(), "subject": subscription, "datacontenttype": "application/json",
            "data": {"message": "Evren webhook sınaması"}}


def batch_body(events: Sequence[Mapping[str, Any]]) -> bytes:
    return json.dumps(list(events), ensure_ascii=False, separators=(",", ":"), default=str).encode()


def chunk_events(ids: Sequence[int], *, max_events: int = MAX_BATCH_EVENTS) -> list[list[int]]:
    return [list(ids[i:i + max_events]) for i in range(0, len(ids), max_events)]


# ---------------------------------------------------------------------------------------------- yeniden deneme
def next_delay(attempt: int) -> timedelta:
    """Üstel geri çekilme: 1, 2, 4, … dakika, en çok 60 dakika."""
    return timedelta(minutes=min(2 ** max(attempt - 1, 0), 60))


def status_findings(*, active: int, paused: int, suspended: Iterable[str], pending: int,
                    oldest_pending: datetime | None, failed_24h: int, now: datetime, delivered_24h: int = 0,
                    backlog_warn: timedelta = timedelta(minutes=30)) -> tuple[str, list[str]]:
    suspended = list(suspended)
    if not (active or paused or suspended):
        return "off", ["Olay aboneliği yok."]
    bad: list[str] = []
    warn: list[str] = []
    if suspended:
        warn.append(f"Askıya alınan abonelik: {', '.join(suspended[:3])}{'…' if len(suspended) > 3 else ''} "
                    "(alıcı art arda yanıt vermedi; düzeltilince sürdürün).")
    if oldest_pending is not None and now - oldest_pending > backlog_warn:
        warn.append(f"{pending} teslim bekliyor; en eskisi {int((now - oldest_pending).total_seconds() // 60)} dk önce.")
    # Sonunda teslim edilen yeniden deneme olağandır; hiç başarılı teslim yoksa alıcı sorunludur (henüz askıda değil)
    if failed_24h and not delivered_24h:
        warn.append(f"Son 24 saatte {failed_24h} başarısız deneme, hiç başarılı teslim yok.")
    if bad:
        return "bad", bad + warn
    if warn:
        return "warn", warn
    return "ok", []
