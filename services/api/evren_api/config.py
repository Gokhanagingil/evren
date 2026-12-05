"""Yapılandırma: yalnızca ortam değişkenleri; sırlar dosya yolundan (``*_FILE``) okunur ve loglanmaz.

Güvenli varsayılanlar:
* ``EVREN_AUTH_MODE`` zorunludur; anonim erişim yoktur.
* ``dev`` modu yalnızca geri döngü adresinde (127.0.0.1, ::1) çalışır ve oturum açtırmaz. Geliştirme yığınında
  (compose) konteyner içinden yayın için ``EVREN_DEV_CONTAINER=1`` açıkça verilir: o zaman tüm arayüzlerde dinler
  ama yalnızca geri döngü ve özel ağ adreslerinden gelen isteklere yanıt verir; compose portu ana makinede
  yalnızca 127.0.0.1'e yayınlar (ADR-0016).
* ``entra`` modu HTTPS çerezi (``EVREN_COOKIE_SECURE=1``) ve dosyadan okunan oturum anahtarı ister.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet

from evren_core.gates import ConsumerError, Registry
from evren_core.handover import Handover, HandoverError
from evren_core.opensearch_client import OpenSearchConfigError, OpenSearchSettings

from .entra import EntraConfig, configure_entra

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DEV_ROLES = ("evren_reader", "evren_match_reviewer")


class ConfigError(ValueError):
    """Yapılandırma hatası; mesaj sır içermez."""


def _read_secret(env: Mapping[str, str], name: str) -> str | None:
    path = env.get(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip()
    return env.get(name) or None


def _opensearch(env: Mapping[str, str]) -> OpenSearchSettings | None:
    if not env.get("EVREN_OPENSEARCH_URL"):
        return None
    try:
        return OpenSearchSettings.from_env(env)
    except OpenSearchConfigError as exc:
        raise ConfigError(str(exc)) from None


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _trusted_proxies(raw: str) -> tuple[str, ...]:
    out = []
    for item in (p.strip() for p in raw.split(",")):
        if not item:
            continue
        try:
            out.append(str(ipaddress.ip_network(item, strict=False)))
        except ValueError:
            raise ConfigError(f"EVREN_TRUSTED_PROXIES geçersiz adres: {item[:60]!r} (IP veya CIDR)") from None
    if any(n in ("0.0.0.0/0", "::/0") for n in out):
        raise ConfigError("EVREN_TRUSTED_PROXIES her adrese güvenemez; vekilin adresini yazın")
    return tuple(out)


def _metrics_token(env: Mapping[str, str]) -> str | None:
    path = env.get("EVREN_METRICS_TOKEN_FILE")
    if not path:
        return None
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise ConfigError("EVREN_METRICS_TOKEN_FILE okunamadı") from None
    if len(token) < 24:
        raise ConfigError("Metrik belirteci en az 24 karakter olmalı (tahmin edilemez, rastgele)")
    return token


def _count(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or int(raw) > 1_000_000:
        raise ConfigError(f"{name} 0 ile 1000000 arasında bir tam sayı olmalı")
    return int(raw)


@dataclass(frozen=True)
class AiModelSettings:
    """``EVREN_AI_MODEL``: ``simulate`` (şablon simülatörü; model değil) ya da ``openai`` (OpenAI uyumlu şirket içi
    uç: ``EVREN_AI_MODEL_URL``, ``EVREN_AI_MODEL_NAME``; anahtar ``EVREN_AI_MODEL_KEY_FILE``, sertifika
    ``EVREN_AI_MODEL_CA_FILE``; HTTP yalnız ``EVREN_AI_MODEL_ALLOW_HTTP=1``)."""

    kind: str
    url: str | None = None
    name: str | None = None
    key_file: str | None = None
    ca_file: str | None = None
    allow_http: bool = False


def _consumers(env: Mapping[str, str]) -> Registry:
    """Entegrasyon kapılarının adı konmuş tüketicileri (D1.3, ADR-0097). Dosya yoksa belirteçli kapılar kapalı."""
    try:
        return Registry.load(env.get("EVREN_INTEGRATION_CONSUMERS_FILE") or None)
    except ConsumerError as exc:
        raise ConfigError(str(exc)) from None


def _handover(env: Mapping[str, str]) -> Handover:
    try:
        return Handover.from_env(env)
    except HandoverError as exc:
        raise ConfigError(str(exc)) from None


def _ai_model(env: Mapping[str, str]) -> AiModelSettings | None:
    kind = env.get("EVREN_AI_MODEL", "").strip()
    if not kind:
        return None
    if kind == "simulate":
        return AiModelSettings("simulate")
    if kind != "openai":
        raise ConfigError("EVREN_AI_MODEL yalnız simulate ya da openai olabilir")
    url, name = env.get("EVREN_AI_MODEL_URL", "").strip(), env.get("EVREN_AI_MODEL_NAME", "").strip()
    allow_http = env.get("EVREN_AI_MODEL_ALLOW_HTTP") == "1"
    if not url or not name:
        raise ConfigError("EVREN_AI_MODEL=openai için EVREN_AI_MODEL_URL ve EVREN_AI_MODEL_NAME gerekir")
    if not url.startswith("https://") and not (allow_http and url.startswith("http://")):
        raise ConfigError("EVREN_AI_MODEL_URL https olmalı (http yalnız EVREN_AI_MODEL_ALLOW_HTTP=1 ile)")
    return AiModelSettings("openai", url, name, env.get("EVREN_AI_MODEL_KEY_FILE") or None,
                           env.get("EVREN_AI_MODEL_CA_FILE") or None, allow_http)


@dataclass(frozen=True)
class Settings:
    auth_mode: str
    host: str = "127.0.0.1"
    port: int = 8088
    db_conninfo: str = field(default="", repr=False)
    db_role: str = "evren_app_api"
    db_pool_size: int = 10
    statement_timeout_ms: int = 5000
    cookie_secure: bool = False
    session_key: bytes = field(default=b"", repr=False)
    session_hours: int = 8
    dev_user: str = "dev"
    dev_name: str = "Geliştirici"
    dev_roles: tuple[str, ...] = DEFAULT_DEV_ROLES
    web_root: Path = REPO_ROOT / "apps" / "web"
    entra: EntraConfig | None = None
    dev_container: bool = False
    opensearch: OpenSearchSettings | None = None  # U3: küresel arama; yoksa PostgreSQL yedeği
    #: Önündeki ters vekil/yük dengeleyici adresleri (IP veya CIDR). Yalnızca bunlardan gelen X-Forwarded-For
    #: güvenilir; denetim izindeki kaynak IP buradan gelir (ADR-0039). Boşsa doğrudan bağlanan adres yazılır.
    trusted_proxies: tuple[str, ...] = ()
    #: /metrics belirteci (ADR-0040); yalnızca dosyadan. Yoksa /metrics kapalıdır (404).
    metrics_token: str | None = field(default=None, repr=False)
    #: Olay aboneliği (ADR-0059): sır şifreleme anahtarı dosyası (yoksa abonelik oluşturulamaz) ve özel ağdaki
    #: alıcılar için kurum izin listesi (görev çalışanıyla aynı değer)
    webhook_key_file: str | None = None
    webhook_allowed_hosts: str | None = None
    #: İstek sınırı (ADR-0064): taşıyıcı belirteçle gelen istemciler (makine ve kullanıcı adına) kimlik başına dakikada
    #: ``rate_limit_per_minute`` istek, en çok ``rate_limit_burst`` birikim; ad/IP çakışma denetimi herkes için ayrıca
    #: daha dar. 0 sınırı kapatır.
    rate_limit_per_minute: int = 600
    rate_limit_burst: int = 120
    name_check_per_minute: int = 30
    name_check_burst: int = 10
    #: MCP aracı başına (kimlik × araç) ayrıca: tek bir aracı döngüde çağıran ajan öteki araçları tüketmez (R1.3)
    mcp_tool_per_minute: int = 60
    mcp_tool_burst: int = 20
    #: Dil modeli (Z1.7, ADR-0072): yoksa yapay zekâdan ikinci görüş kapalıdır (kurallı açıklama her zaman çalışır)
    ai_model: AiModelSettings | None = None
    #: Devredilen modüller (O1, ADR-0096): öntanımlı hepsi donmuş; EVREN_ENABLE_HANDOVER yalnız test ve geçiş denemesi
    handover: Handover = field(default_factory=Handover)
    consumers: Registry = field(default_factory=Registry)  # entegrasyon kapılarının tüketicileri (ADR-0097)

    @property
    def session_cookie(self) -> str:
        return "__Host-evren_session" if self.cookie_secure else "evren_session"

    @property
    def person_entry(self) -> bool:
        """Kişi kaydı Evren'de açılabilir mi (kural 13, ADR-0098). Kişinin yetkili kaynağı kurum dizinidir (Entra ID):
        Entra kipinde kişi Evren'de açılmaz, adı ve e-postası değişmez. Tek istisna Entra'sız kiplerdir (geliştirme ve
        test sunucusunun yerel girişi, ADR-0083): kurum dizini bağlanana kadar kişiyi Yetki yöneticisi açar."""
        return self.auth_mode != "entra"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        mode = env.get("EVREN_AUTH_MODE", "")
        if mode not in ("dev", "entra", "local"):
            raise ConfigError("EVREN_AUTH_MODE zorunlu: dev, local veya entra")
        host = env.get("EVREN_HOST", "127.0.0.1")
        secure = env.get("EVREN_COOKIE_SECURE") == "1"
        dev_container = env.get("EVREN_DEV_CONTAINER") == "1"
        if dev_container and mode != "dev":
            raise ConfigError("EVREN_DEV_CONTAINER yalnızca dev modunda geçerlidir")
        if mode == "dev":
            # Tüm arayüzler yalnızca açıkça istenen geliştirme konteynerinde; istemci adresi süzgeci app.py'de.
            if not _loopback(host) and not (dev_container and host in ("0.0.0.0", "::")):  # noqa: S104
                raise ConfigError("dev modu yalnızca geri döngü adresinde çalışır (EVREN_HOST=127.0.0.1); "
                                  "geliştirme konteynerinde EVREN_DEV_CONTAINER=1 ve EVREN_HOST=0.0.0.0")
            if any(k.startswith("EVREN_ENTRA_") and v for k, v in env.items()):
                raise ConfigError("Entra yapılandırması için EVREN_AUTH_MODE=entra gerekir")
            key = (_read_secret(env, "EVREN_SESSION_KEY") or Fernet.generate_key().decode()).encode()
            entra = None
        elif mode == "local":
            # Yerel kullanıcı girişi (ADR-0083): Entra öncesi kurulumlar. HTTPS çerezi zorunlu; yalnızca geri döngü
            # adresinde (yerel deneme) düz HTTP'ye izin verilir. Oturum anahtarı dosyadan (yeniden başlatmada oturumlar
            # düşmesin, birden çok örnek aynı anahtarı paylaşsın).
            if not secure and not _loopback(host):
                raise ConfigError("local modu HTTPS çerezi ister: EVREN_COOKIE_SECURE=1 (yalnızca 127.0.0.1'de düz HTTP)")
            if any(k.startswith("EVREN_ENTRA_") and v for k, v in env.items()):
                raise ConfigError("Entra yapılandırması için EVREN_AUTH_MODE=entra gerekir")
            secret_key = _read_secret(env, "EVREN_SESSION_KEY")
            if not secret_key:
                raise ConfigError("local modu oturum anahtarı ister: EVREN_SESSION_KEY_FILE")
            key = secret_key.encode()
            entra = None
        else:
            if not secure:
                raise ConfigError("entra modu HTTPS çerezi ister: EVREN_COOKIE_SECURE=1")
            secret_key = _read_secret(env, "EVREN_SESSION_KEY")
            if not secret_key:
                raise ConfigError("entra modu oturum anahtarı ister: EVREN_SESSION_KEY_FILE")
            key = secret_key.encode()
            entra = configure_entra(env)
        try:
            Fernet(key)
        except ValueError:
            raise ConfigError("Oturum anahtarı geçerli bir Fernet anahtarı değil") from None
        roles = tuple(r.strip() for r in env.get("EVREN_DEV_ROLES", ",".join(DEFAULT_DEV_ROLES)).split(",") if r.strip())
        return cls(
            auth_mode=mode, host=host, port=int(env.get("EVREN_PORT", "8088")),
            db_conninfo=_read_secret(env, "EVREN_DATABASE_URL") or "",
            db_role=env.get("EVREN_DB_ROLE", "evren_app_api"),
            db_pool_size=int(env.get("EVREN_DB_POOL_SIZE", "10")),
            cookie_secure=secure, session_key=key,
            session_hours=int(env.get("EVREN_SESSION_HOURS", "8")),
            dev_user=env.get("EVREN_DEV_USER", "dev"), dev_name=env.get("EVREN_DEV_NAME", "Geliştirici"),
            dev_roles=roles, entra=entra, dev_container=dev_container, opensearch=_opensearch(env),
            trusted_proxies=_trusted_proxies(env.get("EVREN_TRUSTED_PROXIES", "")),
            metrics_token=_metrics_token(env),
            webhook_key_file=env.get("EVREN_WEBHOOK_KEY_FILE") or None,
            webhook_allowed_hosts=env.get("EVREN_WEBHOOK_ALLOWED_HOSTS") or None,
            rate_limit_per_minute=_count(env, "EVREN_RATE_LIMIT_PER_MINUTE", 600),
            rate_limit_burst=_count(env, "EVREN_RATE_LIMIT_BURST", 120),
            name_check_per_minute=_count(env, "EVREN_NAME_CHECK_PER_MINUTE", 30),
            name_check_burst=_count(env, "EVREN_NAME_CHECK_BURST", 10),
            mcp_tool_per_minute=_count(env, "EVREN_MCP_TOOL_PER_MINUTE", 60),
            mcp_tool_burst=_count(env, "EVREN_MCP_TOOL_BURST", 20),
            ai_model=_ai_model(env),
            handover=_handover(env),
            consumers=_consumers(env),
        )
