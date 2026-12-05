"""Üretim ön denetimi (D1.1, ADR-0093): yapılandırmanın üretim kurallarına uyduğunu kurulumdan önce ve her servis
açılırken denetler.

Üç parça tek kaynaktan gelir:

* **Ayar kataloğu** (``SETTINGS``): Evren servislerinin okuduğu her ``EVREN_*`` ayarı; hangi servisin okuduğu, türü
  (değer, sır dosyası, sır olmayan dosya), üretimde zorunlu mu, önerilen mi, yasak mı ve Türkçe açıklaması.
* **Yapılandırma şablonu** (``render_template``): ``deploy/production/evren.env.example`` bu katalogdan üretilir;
  ``tools/preflight.py --check-template`` depodaki şablonun güncel olduğunu denetler.
* **Denetim** (``check``): ortam değişkenleri + dosya izinleri → bulgular (hata, uyarı, bilgi). ``EVREN_ENV=production``
  ile servis açılırken aynı denetim çalışır; hata varsa servis açılmaz (``deploy/evren.py``).

Denetim hiçbir sırrın değerini yazmaz: dosya için yalnızca yolu, sahibi ve izinleri; bağlantı dizesi için yalnızca
TLS kipinin uygun olup olmadığı söylenir. Servislerin kendi yapılandırma yükleyicileri ayrıca çalıştırılır
(``tools/preflight.py``); bu modül yükleyicilerin üstüne üretim kurallarını ekler (simülatör, düz HTTP, geliştirme
anahtarı, yer tutucu değer, dosya izinleri).
"""
from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

#: Uzun süre çalışan Evren servisleri (compose servis adları; ``evren <komut>`` ile aynı)
SERVICES = ("api", "worker", "ingest", "gateway", "indexer", "governance", "sn-sync", "connector-runner")
KAFKA = ("worker", "ingest", "gateway", "indexer")
WORKERS = ("worker", "ingest", "indexer", "governance", "sn-sync", "connector-runner")
ALL = SERVICES

#: Servis başına sabit ortam (compose.yaml ``environment``; şablonda yok). Kafka'da her servis ayrı kimlikle bağlanır
#: ve konu ACL'leriyle sınırlanır (ADR-0017 §7). Test, compose dosyasının bununla aynı olduğunu denetler.
SERVICE_ENV: dict[str, dict[str, str]] = {
    "api": {"EVREN_HOST": "0.0.0.0", "EVREN_PORT": "8088"},  # noqa: S104 — konteyner içi; dışa yalnız TLS vekili
    "worker": {"EVREN_KAFKA_USERNAME": "evren-worker"},
    "ingest": {"EVREN_KAFKA_USERNAME": "evren-ingest"},
    "gateway": {"EVREN_GATEWAY_HOST": "0.0.0.0", "EVREN_GATEWAY_PORT": "8089",  # noqa: S104
                "EVREN_KAFKA_USERNAME": "evren-gateway"},
    "indexer": {"EVREN_KAFKA_USERNAME": "evren-indexer"},
    "governance": {},
    "sn-sync": {},
    "connector-runner": {},
}

#: Servisin veritabanı giriş rolü (tools/migrate.py SERVICE_ROLES; en az yetki, 0003). Bağlantı dizesi başka rolle
#: (ör. sahip rolüyle) bağlanıyorsa ön denetim reddeder.
SERVICE_LOGIN = {"api": "evren_api_svc", "worker": "evren_worker_svc", "ingest": "evren_ingest_svc",
                 "gateway": "evren_gateway_svc", "indexer": "evren_indexer_svc", "governance": "evren_governance_svc",
                 "sn-sync": "evren_sync_svc", "connector-runner": "evren_connector_svc"}

#: Servisin sırları konteynerde bu klasöre bağlanır (servis başına ayrı klasör: yalnız kendi sırları)
SECRETS_DIR = "/run/secrets"
#: Sır olmayan yapılandırma (kurum CA paketi, bağlayıcı örnekleri) bütün servislere salt okunur bağlanır
CONFIG_DIR = "/etc/evren"

LEVELS = ("hata", "uyari", "bilgi")
LEVEL_TR = {"hata": "HATA", "uyari": "UYARI", "bilgi": "BİLGİ"}


@dataclass(frozen=True)
class Setting:
    """Bir ``EVREN_*`` ayarı.

    ``kind``: ``value`` (düz değer), ``secret`` (sır dosyasının yolu), ``file`` (sır olmayan dosya: CA, sertifika,
    bağlayıcı örnekleri), ``dir`` (klasör). ``rule``: ``required`` (üretimde zorunlu), ``recommended`` (yoksa uyarı),
    ``optional`` (yoksa sorun değil; bazen bilgi), ``default`` (öntanımlı doğru; değiştirmeyin), ``service`` (compose'da
    servis başına), ``forbidden`` (üretimde verilemez), ``tool`` (servis değil, araç okur; şablonda yok), ``compose``
    (compose dosyasının değişkeni; .env'de, konteynere geçmez).
    """

    name: str
    group: str
    services: tuple[str, ...]
    kind: str
    rule: str
    text: str
    example: str = ""


def _s(name: str, group: str, services: Iterable[str], kind: str, rule: str, text: str, example: str = "") -> Setting:
    return Setting(name, group, tuple(services), kind, rule, text, example)


S = SECRETS_DIR
C = CONFIG_DIR
G_ENV, G_DB, G_AUTH, G_KAFKA, G_OS, G_GW, G_RUN = ("Ortam", "Veritabanı", "Giriş ve oturum", "Olay omurgası (Kafka)",
                                                  "Arama (OpenSearch)", "Alım geçidi", "Bağlayıcı çalıştırıcı")
G_SNT, G_SNR, G_GRC, G_NOTE, G_HOOK, G_AI, G_OPS = ("ServiceNow görev kanalı", "ServiceNow replikası",
                                                    "GRC Platformu", "Bildirimler", "Olay aboneliği (webhook)",
                                                    "Yapay zekâ", "İzleme, sınırlar ve zamanlama")
G_DEV, G_TOOL = "Yalnız geliştirme ve deneme (üretimde verilemez)", "Araçlar (servis değil)"
G_COMPOSE = "Compose değişkenleri (.env; konteynere geçmez)"
GROUPS = (G_ENV, G_DB, G_AUTH, G_KAFKA, G_OS, G_GW, G_RUN, G_SNT, G_SNR, G_GRC, G_NOTE, G_HOOK, G_AI, G_OPS, G_DEV,
          G_TOOL, G_COMPOSE)
A, GOV, SNS, RUN, GW, IDX = ("api",), ("governance",), ("sn-sync",), ("connector-runner",), ("gateway",), ("indexer",)

SETTINGS: tuple[Setting, ...] = (
    # ------------------------------------------------------------------ ortam
    _s("EVREN_ENV", G_ENV, ALL, "value", "required",
       "Üretim kipi. production: her servis açılırken bu denetimi çalıştırır; hata varsa açılmaz.", "production"),
    _s("EVREN_LOG_LEVEL", G_ENV, ALL, "value", "optional",
       "Günlük düzeyi: INFO (öntanımlı API'de), WARNING (öntanımlı çalışanlarda). Günlüğe sır yazılmaz.", "INFO"),
    # ------------------------------------------------------------------ veritabanı
    _s("EVREN_DATABASE_URL_FILE", G_DB, ALL, "secret", "required",
       "Servisin KENDİ giriş rolüyle PostgreSQL bağlantı dizesi (libpq; sslmode=verify-full önerilir). Her servisin "
       "sır klasöründe ayrı dosya: evren_api_svc, evren_worker_svc …", f"{S}/database_url"),
    _s("EVREN_DB_POOL_SIZE", G_DB, A, "value", "optional", "API bağlantı havuzu (öntanımlı 10).", "10"),
    _s("EVREN_DB_ROLE", G_DB, ALL, "value", "default",
       "Servisin üstlendiği grup rolü (evren_app_api …). Öntanımlı doğrudur; değiştirmeyin."),
    _s("EVREN_DATABASE_URL", G_DEV, ALL, "value", "forbidden",
       "Bağlantı dizesi parola taşır; üretimde yalnız dosyadan (EVREN_DATABASE_URL_FILE)."),
    # ------------------------------------------------------------------ giriş ve oturum
    _s("EVREN_AUTH_MODE", G_AUTH, A, "value", "required",
       "Giriş yolu: entra (kurum standardı, MFA). local yalnız Entra bağlanana kadar (ADR-0083); dev verilemez.",
       "entra"),
    _s("EVREN_ENTRA_TENANT_ID", G_AUTH, A, "value", "required", "Entra kiracı kimliği (GUID).",
       "00000000-0000-0000-0000-000000000000"),
    _s("EVREN_ENTRA_CLIENT_ID", G_AUTH, A, "value", "required", "Evren uygulama kaydının istemci kimliği (GUID).",
       "00000000-0000-0000-0000-000000000000"),
    _s("EVREN_ENTRA_CLIENT_SECRET_FILE", G_AUTH, A, "secret", "required",
       "Uygulama kaydının istemci sırrı (dosyada; kasa döndürür).", f"{S}/entra_client_secret"),
    _s("EVREN_ENTRA_REDIRECT_URI", G_AUTH, A, "value", "required",
       "Entra dönüş adresi; uygulama kaydında aynısı yazılı olmalı.",
       "https://evren.kurum.example/auth/entra/callback"),
    _s("EVREN_ENTRA_AUTH_CONTEXT", G_AUTH, A, "value", "required",
       "Koşullu erişim kimlik doğrulama bağlamı (c1…c99): yükseltilmiş işlemlerde MFA ister.", "c1"),
    _s("EVREN_ENTRA_SCOPES", G_AUTH, A, "value", "optional",
       "Kullanıcı adına belirteçte aranan kapsam(lar), virgülle (öntanımlı Evren.Access). Evren uygulama kaydının "
       "'Expose an API' bölümünde tanımlanır; scp'de bunlardan biri yoksa belirteç reddedilir (R1.3)."),
    _s("EVREN_ENTRA_CLIENT_SECRET", G_DEV, A, "value", "forbidden",
       "İstemci sırrı ortam değişkeninde verilmez; EVREN_ENTRA_CLIENT_SECRET_FILE."),
    _s("EVREN_INTEGRATION_CONSUMERS_FILE", G_AUTH, A, "file", "optional",
       "Entegrasyon kapılarının adı konmuş tüketicileri: satır başına 'ad istemci-kimliği kapı[,kapı]' (kapılar: rest, "
       "table_api, mcp). Yoksa belirteçle girilen kapıların hepsi kapalı (ADR-0097). Sır değildir.",
       f"{C}/integration_consumers"),
    _s("EVREN_COOKIE_SECURE", G_AUTH, A, "value", "required",
       "Oturum çerezi yalnız HTTPS'te (__Host- öneki). Üretimde 1.", "1"),
    _s("EVREN_SESSION_KEY_FILE", G_AUTH, A, "secret", "required",
       "Oturum şifreleme anahtarı (Fernet, 44 karakter). Bütün API örneklerinde aynı dosya.", f"{S}/session_key"),
    _s("EVREN_SESSION_KEY", G_DEV, A, "value", "forbidden",
       "Oturum anahtarı ortam değişkeninde verilmez; EVREN_SESSION_KEY_FILE."),
    _s("EVREN_SESSION_HOURS", G_AUTH, A, "value", "optional", "Oturum süresi, saat (öntanımlı 8).", "8"),
    _s("EVREN_TRUSTED_PROXIES", G_AUTH, A, "value", "recommended",
       "Önündeki TLS ters vekilinin IP ya da CIDR'si (virgülle). Denetim izindeki kaynak IP buradan güvenilir okunur.",
       "172.30.240.10"),
    _s("EVREN_HOST", G_AUTH, A, "value", "service", "API'nin dinlediği adres (konteyner içi; compose verir)."),
    _s("EVREN_PORT", G_AUTH, A, "value", "service", "API'nin dinlediği port (compose verir)."),
    # ------------------------------------------------------------------ Kafka
    _s("EVREN_KAFKA_BOOTSTRAP", G_KAFKA, KAFKA, "value", "required", "Kafka aracıları (host:port, virgülle).",
       "kafka1.kurum.example:9093,kafka2.kurum.example:9093"),
    _s("EVREN_KAFKA_SECURITY_PROTOCOL", G_KAFKA, KAFKA, "value", "optional",
       "SASL_SSL (öntanımlı) ya da SSL (yalnız istemci sertifikası). PLAINTEXT verilemez.", "SASL_SSL"),
    _s("EVREN_KAFKA_SASL_MECHANISM", G_KAFKA, KAFKA, "value", "default", "SCRAM-SHA-512 (öntanımlı)."),
    _s("EVREN_KAFKA_USERNAME", G_KAFKA, KAFKA, "value", "service",
       "Servis başına Kafka kimliği (evren-worker, evren-ingest, evren-gateway, evren-indexer; compose verir)."),
    _s("EVREN_KAFKA_PASSWORD_FILE", G_KAFKA, KAFKA, "secret", "required",
       "Servisin Kafka kimliğinin parolası (her servisin klasöründe kendi parolası).", f"{S}/kafka_password"),
    _s("EVREN_KAFKA_CA_FILE", G_KAFKA, KAFKA, "file", "recommended",
       "Kafka sertifikasını imzalayan kurum CA paketi.", f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_KAFKA_CERT_FILE", G_KAFKA, KAFKA, "file", "optional",
       "İstemci sertifikası (karşılıklı TLS isteniyorsa; anahtarla birlikte).", f"{S}/kafka_client_cert"),
    _s("EVREN_KAFKA_KEY_FILE", G_KAFKA, KAFKA, "secret", "optional", "İstemci sertifikasının özel anahtarı.",
       f"{S}/kafka_client_key"),
    _s("EVREN_KAFKA_CONSUMER_GROUP", G_KAFKA, ("worker", "ingest", "indexer"), "value", "default",
       "Tüketici grubu (evren-reconciler, evren-indexer). Öntanımlı doğrudur; ACL'ler buna göre."),
    _s("EVREN_KAFKA_ALLOW_PLAINTEXT", G_DEV, KAFKA, "value", "forbidden", "Şifresiz Kafka (yalnız geliştirme yığını)."),
    # ------------------------------------------------------------------ OpenSearch
    _s("EVREN_OPENSEARCH_URL", G_OS, (*A, *IDX), "value", "required",
       "OpenSearch adresi (https). API'de yoksa arama PostgreSQL'den yapılır; dizinleyici için zorunlu.",
       "https://opensearch.kurum.example:9200"),
    _s("EVREN_OPENSEARCH_USERNAME", G_OS, (*A, *IDX), "value", "recommended",
       "OpenSearch güvenlik eklentisindeki Evren kullanıcısı.", "evren"),
    _s("EVREN_OPENSEARCH_PASSWORD_FILE", G_OS, (*A, *IDX), "secret", "recommended", "OpenSearch kullanıcı parolası.",
       f"{S}/opensearch_password"),
    _s("EVREN_OPENSEARCH_CA_FILE", G_OS, (*A, *IDX), "file", "recommended", "OpenSearch sertifikasının CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_OPENSEARCH_ALLOW_HTTP", G_DEV, (*A, *IDX), "value", "forbidden", "Şifresiz OpenSearch (geliştirme)."),
    # ------------------------------------------------------------------ alım geçidi
    _s("EVREN_GATEWAY_TLS_CERT_FILE", G_GW, GW, "file", "required",
       "Alım geçidinin TLS sertifikası (bağlayıcıların gördüğü ad; zincirle).", f"{S}/gateway_tls_cert"),
    _s("EVREN_GATEWAY_TLS_KEY_FILE", G_GW, GW, "secret", "required", "Alım geçidi sertifikasının özel anahtarı.",
       f"{S}/gateway_tls_key"),
    _s("EVREN_GATEWAY_TLS_CLIENT_CA_FILE", G_GW, GW, "file", "optional",
       "İstemci sertifikalarını imzalayan CA: verilirse geçit karşılıklı TLS ister. Evren'in bağlayıcı çalıştırıcısı "
       "bugün istemci sertifikası sunmaz (belirteç + TLS); yalnız sertifika sunabilen dış bağlayıcılar için.",
       f"{C}/ca/baglayici-ca.pem"),
    _s("EVREN_GATEWAY_MAX_BODY_BYTES", G_GW, GW, "value", "optional", "İstek gövdesi üst sınırı (bayt)."),
    _s("EVREN_GATEWAY_MAX_BATCH", G_GW, GW, "value", "optional", "Bir istekteki en çok kayıt."),
    _s("EVREN_GATEWAY_HEARTBEAT_SECONDS", G_GW, GW, "value", "optional", "Geçit nabız aralığı (sn)."),
    _s("EVREN_GATEWAY_PUBLISH_TIMEOUT", G_GW, GW, "value", "optional", "Kafka'ya teslim zaman aşımı (sn)."),
    _s("EVREN_GATEWAY_HOST", G_GW, GW, "value", "service", "Geçidin dinlediği adres (compose verir)."),
    _s("EVREN_GATEWAY_PORT", G_GW, GW, "value", "service", "Geçidin dinlediği port (compose verir)."),
    _s("EVREN_GATEWAY_INSECURE_HTTP", G_DEV, GW, "value", "forbidden", "TLS'siz geçit (yalnız geliştirme yığını)."),
    # ------------------------------------------------------------------ bağlayıcı çalıştırıcı
    _s("EVREN_CONNECTORS_FILE", G_RUN, RUN, "file", "required",
       "Bağlayıcı örnekleri (kaynak adresi, zamanlama, sır dosyalarının yolları; sır değeri yazılmaz).",
       f"{C}/connectors.yaml"),
    _s("EVREN_GATEWAY_URL", G_RUN, RUN, "value", "required", "Alım geçidinin adresi (https).",
       "https://evren-alim.kurum.example:8089"),
    _s("EVREN_GATEWAY_CA_FILE", G_RUN, RUN, "file", "recommended", "Alım geçidi sertifikasının CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_CONNECTOR_MAX_PARALLEL", G_RUN, RUN, "value", "optional", "Aynı anda en çok çalışma (1–16; öntanımlı 2).",
       "2"),
    _s("EVREN_SCHEDULE_TZ", G_RUN, RUN, "value", "optional", "Zamanlamanın saat dilimi (öntanımlı Europe/Istanbul).",
       "Europe/Istanbul"),
    _s("EVREN_ARCHIVE_DIR", G_RUN, RUN, "dir", "recommended",
       "Ham yük arşivi klasörü (şifreli birim; arşivden yeniden işleme için).", "/var/lib/evren/archive"),
    _s("EVREN_ARCHIVE_KEY_FILE", G_RUN, RUN, "secret", "recommended", "Ham yük arşivinin şifreleme anahtarı.",
       f"{S}/archive_key"),
    _s("EVREN_ARCHIVE_RETENTION_DAYS", G_RUN, RUN, "value", "optional", "Arşiv saklama süresi, gün (öntanımlı 30).",
       "30"),
    _s("EVREN_RUNNER_NAME", G_RUN, RUN, "value", "optional", "Çalıştırıcı örneğinin adı (öntanımlı makine:süreç)."),
    _s("EVREN_CONNECTOR_ALLOW_SIMULATE", G_DEV, RUN, "value", "forbidden",
       "Sentetik örnek veriyle çalışan bağlayıcı (simülatör)."),
    _s("EVREN_GATEWAY_ALLOW_HTTP", G_DEV, RUN, "value", "forbidden",
       "Alım geçidine düz HTTP (bağlayıcı belirteci ağda açık gider; yalnız geliştirme yığını)."),
    # ------------------------------------------------------------------ ServiceNow görev kanalı
    _s("EVREN_SN_TASK_URL", G_SNT, GOV, "value", "optional",
       "ServiceNow örneği (görevlerin ServiceNow'a teslimi). Yoksa görevler Evren'de kalır.",
       "https://servicenow.kurum.example"),
    _s("EVREN_SN_TASK_USER", G_SNT, GOV, "value", "optional", "Temel kimlikte kullanıcı (belirteç yoksa).",
       "evren.gorev"),
    _s("EVREN_SN_TASK_PASSWORD_FILE", G_SNT, GOV, "secret", "optional", "Temel kimlikte parola.",
       f"{S}/sn_task_password"),
    _s("EVREN_SN_TASK_TOKEN_FILE", G_SNT, GOV, "secret", "optional", "OAuth belirteci (parolanın yerine).",
       f"{S}/sn_task_token"),
    _s("EVREN_SN_TASK_CA_FILE", G_SNT, GOV, "file", "optional", "ServiceNow'a giden yolun CA paketi (vekil varsa).",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_TASK_SYNC_MINUTES", G_SNT, GOV, "value", "optional", "Görev durumu eşitleme aralığı, dk (öntanımlı 5).",
       "5"),
    _s("EVREN_SN_TASK_SIMULATE", G_DEV, GOV, "value", "forbidden", "ServiceNow görev kanalı simülatörü."),
    _s("EVREN_SN_TASK_ALLOW_HTTP", G_DEV, GOV, "value", "forbidden", "ServiceNow'a düz HTTP."),
    # ------------------------------------------------------------------ ServiceNow replikası
    _s("EVREN_SN_REPLICA_URL", G_SNR, SNS, "value", "optional",
       "ServiceNow örneği (CMDB replikası, IRE ile). Yoksa replika kapalıdır.", "https://servicenow.kurum.example"),
    _s("EVREN_SN_REPLICA_USER", G_SNR, SNS, "value", "optional", "Temel kimlikte kullanıcı.", "evren.replika"),
    _s("EVREN_SN_REPLICA_PASSWORD_FILE", G_SNR, SNS, "secret", "optional", "Temel kimlikte parola.",
       f"{S}/sn_replica_password"),
    _s("EVREN_SN_REPLICA_TOKEN_FILE", G_SNR, SNS, "secret", "optional", "OAuth belirteci (parolanın yerine).",
       f"{S}/sn_replica_token"),
    _s("EVREN_SN_REPLICA_CA_FILE", G_SNR, SNS, "file", "optional", "ServiceNow'a giden yolun CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_SN_SOURCE_NAME", G_SNR, SNS, "value", "optional", "IRE'de Evren'in kaynak adı (discovery_source)."),
    _s("EVREN_REPLICA_BATCH", G_SNR, SNS, "value", "optional", "Bir turda gönderilen CI sayısı."),
    _s("EVREN_REPLICA_LIMIT", G_SNR, SNS, "value", "optional", "Toplu değişiklik freni: turda en çok değişiklik."),
    _s("EVREN_SN_REPLICA_SIMULATE", G_DEV, SNS, "value", "forbidden", "ServiceNow replika simülatörü."),
    _s("EVREN_SN_REPLICA_ALLOW_HTTP", G_DEV, SNS, "value", "forbidden", "ServiceNow'a düz HTTP."),
    # ------------------------------------------------------------------ GRC Platformu
    _s("EVREN_GRC_URL", G_GRC, GOV, "value", "optional",
       "GRC Platformu adresi (kontrol sonucu ve kanıt teslimi). Yoksa gönderim yapılmaz.", "https://grc.kurum.example"),
    _s("EVREN_GRC_API_KEY_FILE", G_GRC, GOV, "secret", "optional", "GRC makine anahtarı (en az 32 karakter).",
       f"{S}/grc_api_key"),
    _s("EVREN_GRC_CA_FILE", G_GRC, GOV, "file", "optional", "GRC Platformu sertifikasının CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_GRC_SIMULATE", G_DEV, GOV, "value", "forbidden", "GRC Platformu simülatörü."),
    _s("EVREN_GRC_ALLOW_HTTP", G_DEV, GOV, "value", "forbidden", "GRC'ye düz HTTP."),
    # ------------------------------------------------------------------ bildirimler
    _s("EVREN_PUBLIC_URL", G_NOTE, GOV, "value", "recommended",
       "Evren'in kullanıcıların açtığı adresi (bildirimdeki bağlantılar; duman testinin öntanımlı adresi).",
       "https://evren.kurum.example"),
    _s("EVREN_SMTP_HOST", G_NOTE, GOV, "value", "optional", "E-posta sunucusu. Yoksa e-posta gönderilmez.",
       "smtp.kurum.example"),
    _s("EVREN_SMTP_PORT", G_NOTE, GOV, "value", "optional", "SMTP portu (starttls 587, ssl 465).", "587"),
    _s("EVREN_SMTP_TLS", G_NOTE, GOV, "value", "optional", "starttls (öntanımlı) ya da ssl. none verilemez.",
       "starttls"),
    _s("EVREN_SMTP_USER", G_NOTE, GOV, "value", "optional", "SMTP kullanıcısı (kimlik isteniyorsa).", "evren"),
    _s("EVREN_SMTP_PASSWORD_FILE", G_NOTE, GOV, "secret", "optional", "SMTP parolası.", f"{S}/smtp_password"),
    _s("EVREN_SMTP_CA_FILE", G_NOTE, GOV, "file", "optional", "SMTP sertifikasının CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_MAIL_FROM", G_NOTE, GOV, "value", "optional", "Gönderen adresi.", "evren@kurum.example"),
    _s("EVREN_TEAMS_WEBHOOKS_FILE", G_NOTE, GOV, "secret", "optional",
       "Teams kanal webhook adresleri (JSON; adres sır taşır).", f"{S}/teams_webhooks"),
    _s("EVREN_NOTIFY_SIMULATE", G_DEV, GOV, "value", "forbidden", "E-posta ve Teams simülatörü."),
    # ------------------------------------------------------------------ webhook
    _s("EVREN_WEBHOOK_KEY_FILE", (G_HOOK), ("api", "governance"), "secret", "optional",
       "Abonelik sırlarını şifreleyen anahtar; API ve görev çalışanında aynı dosya. Yoksa abonelik açılamaz.",
       f"{S}/webhook_key"),
    _s("EVREN_WEBHOOK_ALLOWED_HOSTS", G_HOOK, ("api", "governance"), "value", "optional",
       "Özel ağdaki alıcılar için kurum izin listesi (virgülle; ikisinde aynı)."),
    _s("EVREN_WEBHOOK_CA_FILE", G_HOOK, GOV, "file", "optional", "Alıcı sertifikalarının CA paketi.",
       f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_WEBHOOK_SIMULATE", G_DEV, GOV, "value", "forbidden", "Webhook teslim simülatörü."),
    # ------------------------------------------------------------------ yapay zekâ
    _s("EVREN_AI_MODEL", G_AI, A, "value", "optional",
       "openai: OpenAI uyumlu şirket içi uç. Boşsa yapay zekâ görüşü kapalıdır (kurallı açıklamalar çalışır). "
       "simulate verilemez.", "openai"),
    _s("EVREN_AI_MODEL_URL", G_AI, A, "value", "optional", "Modelin adresi (https).", "https://llm.kurum.example/v1"),
    _s("EVREN_AI_MODEL_NAME", G_AI, A, "value", "optional", "Model adı (Yapay zekâ yönetişiminde onaylı olmalı)."),
    _s("EVREN_AI_MODEL_KEY_FILE", G_AI, A, "secret", "optional", "Modelin erişim anahtarı.", f"{S}/ai_model_key"),
    _s("EVREN_AI_MODEL_CA_FILE", G_AI, A, "file", "optional", "Model ucunun CA paketi.", f"{C}/ca/kurum-ca.pem"),
    _s("EVREN_AI_MODEL_ALLOW_HTTP", G_DEV, A, "value", "forbidden", "Modele düz HTTP."),
    # ------------------------------------------------------------------ izleme, sınırlar
    _s("EVREN_METRICS_TOKEN_FILE", G_OPS, A, "secret", "optional",
       "/metrics belirteci (en az 24 karakter). Yoksa /metrics kapalıdır.", f"{S}/metrics_token"),
    _s("EVREN_RATE_LIMIT_PER_MINUTE", G_OPS, A, "value", "optional",
       "Belirteçli istemci başına dakikada istek (öntanımlı 600)."),
    _s("EVREN_RATE_LIMIT_BURST", G_OPS, A, "value", "optional", "Birikim (öntanımlı 120)."),
    _s("EVREN_NAME_CHECK_PER_MINUTE", G_OPS, A, "value", "optional", "Ad/IP çakışma denetimi, dakikada (30)."),
    _s("EVREN_NAME_CHECK_BURST", G_OPS, A, "value", "optional", "Ad/IP çakışma denetimi birikimi (10)."),
    _s("EVREN_MCP_TOOL_PER_MINUTE", G_OPS, A, "value", "optional", "MCP aracı başına, kimlik başına dakikada (60)."),
    _s("EVREN_MCP_TOOL_BURST", G_OPS, A, "value", "optional", "MCP aracı başına birikim (20)."),
    _s("EVREN_WORKER_HEALTH_FILE", G_OPS, WORKERS, "value", "required",
       "Nabız dosyası (konteyner sağlık denetimi okur; her konteynerin kendi /tmp'si).", "/tmp/evren.alive"),  # noqa: S108
    _s("EVREN_WORKER_POLL_SECONDS", G_OPS, ("worker", "governance", "sn-sync", "connector-runner"), "value",
       "optional", "Çalışanların tarama aralığı, sn."),
    _s("EVREN_STALENESS_SECONDS", G_OPS, ("worker",), "value", "optional", "Eskime denetimi aralığı, sn (600)."),
    _s("EVREN_WORKER_NAME", G_OPS, ("governance", "sn-sync"), "value", "optional", "Örnek adı (öntanımlı makine:süreç)."),
    _s("EVREN_METADATA_DIR", G_OPS, ("worker", "ingest", "gateway", "indexer", "connector-runner"), "dir", "default",
       "Metadata klasörü (imajdaki). Öntanımlı doğrudur; değiştirmeyin."),
    # ------------------------------------------------------------------ yalnız geliştirme
    _s("EVREN_DEV_CONTAINER", G_DEV, A, "value", "forbidden", "Geliştirme konteyneri (dev oturumu)."),
    _s("EVREN_DEV_USER", G_DEV, A, "value", "forbidden", "Geliştirme oturumunun kullanıcısı."),
    _s("EVREN_DEV_NAME", G_DEV, A, "value", "forbidden", "Geliştirme oturumunun adı."),
    _s("EVREN_DEV_ROLES", G_DEV, A, "value", "forbidden", "Geliştirme oturumunun rolleri."),
    _s("EVREN_ALLOW_DEMO", G_DEV, (), "value", "forbidden", "Sentetik demo verisi yükleme izni."),
    _s("EVREN_ENABLE_HANDOVER", G_DEV, (*A, *GOV), "value", "forbidden",
       "Devredilen modülleri açar (all ya da itsm,change,exposure,cost; O1, ADR-0096). Yalnız testler ve geçiş "
       "denemesi; üretimde bu modüller kapalıdır."),
    # ------------------------------------------------------------------ araçlar (servis değil)
    _s("EVREN_BACKUP_DIR", G_TOOL, (), "dir", "tool", "tools/backup.py: yedek hedefi (veritabanı sunucusunda)."),
    _s("EVREN_BACKUP_DSN_FILE", G_TOOL, (), "secret", "tool", "tools/backup.py: çoğaltma yetkili bağlantı dizesi."),
    _s("EVREN_BACKUP_KEY_FILE", G_TOOL, (), "secret", "tool", "tools/backup.py: yedek şifreleme anahtarı."),
    _s("EVREN_PG_BIN", G_TOOL, (), "dir", "tool", "tools/backup.py: PostgreSQL araçlarının klasörü."),
    _s("EVREN_CONNECTOR_TOKEN_FILE", G_TOOL, (), "secret", "tool", "tools/connector_run.py: geçit belirteci."),
    _s("EVREN_SOURCE_URL", G_TOOL, (), "value", "tool", "tools/connector_run.py: kaynak adresi."),
    _s("EVREN_SOURCE_USER", G_TOOL, (), "value", "tool", "tools/connector_run.py: kaynak kullanıcısı."),
    _s("EVREN_SOURCE_PASSWORD_FILE", G_TOOL, (), "secret", "tool", "tools/connector_run.py: kaynak parolası."),
    _s("EVREN_SOURCE_TOKEN_FILE", G_TOOL, (), "secret", "tool", "tools/connector_run.py: kaynak belirteci."),
    _s("EVREN_SOURCE_CA_FILE", G_TOOL, (), "file", "tool", "tools/connector_run.py: kaynak CA paketi."),
    _s("EVREN_SOURCE_TENANT_ID", G_TOOL, (), "value", "tool", "tools/connector_run.py: OAuth kiracısı."),
    _s("EVREN_SOURCE_CLIENT_ID", G_TOOL, (), "value", "tool", "tools/connector_run.py: OAuth istemcisi."),
    _s("EVREN_SOURCE_CLIENT_SECRET_FILE", G_TOOL, (), "secret", "tool", "tools/connector_run.py: OAuth sırrı."),
    _s("EVREN_SOURCE_LOGIN_URL", G_TOOL, (), "value", "tool", "tools/connector_run.py: OAuth giriş adresi."),
    _s("EVREN_SOURCE_SCOPE", G_TOOL, (), "value", "tool", "tools/connector_run.py: OAuth kapsamı."),
    _s("EVREN_SOURCE_LOOKBACK_DAYS", G_TOOL, (), "value", "tool", "tools/connector_run.py: geriye bakış (gün)."),
    _s("EVREN_SN_INSTANCE", G_TOOL, (), "value", "tool", "tools/sn_metadata_export.py: ServiceNow örneği."),
    _s("EVREN_SN_USER", G_TOOL, (), "value", "tool", "tools/sn_metadata_export.py: salt okunur kullanıcı."),
    _s("EVREN_SN_PASSWORD_FILE", G_TOOL, (), "secret", "tool", "tools/sn_metadata_export.py: parola."),
    _s("EVREN_SN_TOKEN_FILE", G_TOOL, (), "secret", "tool", "tools/sn_metadata_export.py: belirteç."),
    _s("EVREN_SMOKE_CA_FILE", G_TOOL, (), "file", "tool",
       "tools/smoke_check.py: kullanıcı adresinin sertifikasını doğrulayan kurum CA paketi."),
    _s("EVREN_BUILD_CA_FILE", G_TOOL, (), "file", "tool", "İmaj derlemesi: kurumsal vekil CA paketi (derleme sırrı)."),
    _s("EVREN_BUILD_OS_UPDATES", G_TOOL, (), "value", "tool", "İmaj derlemesi: Debian güvenlik güncellemeleri (1)."),
    # ------------------------------------------------------------------ compose değişkenleri (deploy/production/.env)
    _s("EVREN_IMAGE", G_COMPOSE, (), "value", "compose",
       "Kurum kayıt defterindeki taranmış Evren imajı, özetiyle (etiket değil).",
       "kayit.kurum.example/evren@sha256:<imaj-özeti>"),
    _s("EVREN_SITE", G_COMPOSE, (), "value", "compose",
       "Kullanıcıların açtığı ad (TLS sertifikasındaki ad; EVREN_PUBLIC_URL ile aynı).", "evren.kurum.example"),
    _s("EVREN_SECRETS", G_COMPOSE, (), "dir", "compose", "Servis başına sır klasörlerinin kökü (0700, sahibi root).",
       "/opt/evren/secrets"),
    _s("EVREN_CONFIG", G_COMPOSE, (), "dir", "compose",
       "Sır olmayan yapılandırma (ca/kurum-ca.pem, connectors.yaml) → konteynerde /etc/evren.", "/opt/evren/config"),
    _s("EVREN_ARCHIVE_PATH", G_COMPOSE, (), "dir", "compose",
       "Ham yük arşivinin ana makinedeki klasörü (şifreli birim; sahibi 10001, 0700).", "/var/lib/evren/archive"),
    _s("EVREN_EDGE_BIND", G_COMPOSE, (), "value", "compose", "TLS vekilinin 443'ü dinlediği ana makine adresi.",
       "0.0.0.0"),  # noqa: S104 — şablon örneği
    _s("EVREN_GATEWAY_BIND", G_COMPOSE, (), "value", "compose",
       "Alım geçidinin 8089'u dinlediği ana makine adresi (yalnız bağlayıcıların ağı).", "0.0.0.0"),  # noqa: S104
)
BY_NAME: dict[str, Setting] = {s.name: s for s in SETTINGS}

#: Üretimde https olması gereken adresler
HTTPS = ("EVREN_PUBLIC_URL", "EVREN_ENTRA_REDIRECT_URI", "EVREN_SN_TASK_URL", "EVREN_SN_REPLICA_URL", "EVREN_GRC_URL",
         "EVREN_OPENSEARCH_URL", "EVREN_AI_MODEL_URL", "EVREN_GATEWAY_URL")
#: Yalnız ``auth_mode=entra`` iken zorunlu olanlar
ENTRA_ONLY = ("EVREN_ENTRA_TENANT_ID", "EVREN_ENTRA_CLIENT_ID", "EVREN_ENTRA_CLIENT_SECRET_FILE",
              "EVREN_ENTRA_REDIRECT_URI", "EVREN_ENTRA_AUTH_CONTEXT")
#: Şablondaki yer tutucular: .example alan adı (RFC 2606) ve sıfır GUID
PLACEHOLDER = re.compile(r"\.example(?=$|[:/?#,])|^0{8}-0{4}-0{4}-0{4}-0{12}$")
#: Kuruma ait veri taşıyan klasörler: başkalarına kapalı olmalı (imajdaki metadata klasörü gibi sır taşımayanlar değil)
PRIVATE_DIRS = frozenset({"EVREN_ARCHIVE_DIR", "EVREN_BACKUP_DIR"})
#: Ana ayarı tanımlı değilse önerilmeyen (o özellik kapalı) ayarlar
DEPENDS = {"EVREN_OPENSEARCH_USERNAME": "EVREN_OPENSEARCH_URL", "EVREN_OPENSEARCH_PASSWORD_FILE": "EVREN_OPENSEARCH_URL",
           "EVREN_OPENSEARCH_CA_FILE": "EVREN_OPENSEARCH_URL", "EVREN_KAFKA_CA_FILE": "EVREN_KAFKA_BOOTSTRAP",
           "EVREN_KAFKA_PASSWORD_FILE": "EVREN_KAFKA_BOOTSTRAP"}


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    service: str | None
    setting: str | None
    message: str

    def line(self) -> str:
        where = f"[{self.service}] " if self.service else ""
        return f"{LEVEL_TR[self.level]:<5} {where}{self.message}"


def _relevant(setting: Setting, services: Iterable[str]) -> bool:
    return bool(set(setting.services) & set(services))


def _set(env: Mapping[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _truthy(value: str) -> bool:
    return value.lower() not in ("", "0", "false", "no", "hayır", "hayir", "off")


StatFn = Callable[[str], os.stat_result]


def _file_findings(setting: Setting, path: str, service: str | None, stat_fn: StatFn) -> list[Finding]:
    """Dosyanın varlığı, türü ve (sırsa) izinleri. İçerik okunmaz."""
    name = setting.name
    if not path.startswith("/"):
        return [Finding("hata", "dosya_goreli", service, name, f"{name}: mutlak yol olmalı ({path[:120]})")]
    try:
        st = stat_fn(path)
    except FileNotFoundError:
        return [Finding("hata", "dosya_yok", service, name, f"{name}: dosya yok ({path[:120]})")]
    except OSError as exc:
        return [Finding("hata", "dosya_okunamadi", service, name,
                        f"{name}: dosyaya erişilemiyor ({path[:120]}; {type(exc).__name__})")]
    if setting.kind == "dir":
        if not stat.S_ISDIR(st.st_mode):
            return [Finding("hata", "klasor_degil", service, name, f"{name}: klasör değil ({path[:120]})")]
        if name in PRIVATE_DIRS and st.st_mode & 0o007:
            return [Finding("hata", "klasor_acik", service, name,
                            f"{name}: klasöre başkaları erişebiliyor (izin {stat.S_IMODE(st.st_mode):04o}; 0700 olmalı)")]
        return []
    if not stat.S_ISREG(st.st_mode):
        return [Finding("hata", "dosya_degil", service, name, f"{name}: düzenli dosya değil ({path[:120]})")]
    if st.st_size == 0:
        return [Finding("hata", "dosya_bos", service, name, f"{name}: dosya boş ({path[:120]})")]
    if setting.kind == "secret":
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o007:
            return [Finding("hata", "sir_acik", service, name,
                            f"{name}: sır dosyasını herkes okuyabiliyor (izin {mode:04o}; 0400 olmalı)")]
        if mode & 0o022:
            return [Finding("hata", "sir_yazilabilir", service, name,
                            f"{name}: sır dosyasına başkası yazabiliyor (izin {mode:04o}; 0400 olmalı)")]
        if mode & 0o200:
            return [Finding("uyari", "sir_sahibi_yazabilir", service, name,
                            f"{name}: sır dosyası yazılabilir (izin {mode:04o}); salt okunur (0400) önerilir")]
    return []


def _dsn_findings(path: str, service: str | None, read: Callable[[str], str]) -> list[Finding]:
    """Bağlantı dizesi: sunucu sertifikası doğrulanıyor mu, servis kendi giriş rolüyle mi bağlanıyor. Parola ve adres
    yazılmaz; yalnız rol adı (sır değil) iletide geçer."""
    try:
        dsn = read(path).strip()
    except OSError:
        return []  # dosya bulgusu ayrıca yazılır
    params: dict[str, str] = {}
    if "://" in dsn:
        parts = urlsplit(dsn)
        params["host"] = parts.hostname or ""
        params.update(dict(parse_qsl(parts.query)))
        params["user"] = parts.username or params.get("user", "")
    else:
        for m in re.finditer(r"(\w+)\s*=\s*('(?:[^'\\]|\\.)*'|\S+)", dsn):
            params[m.group(1)] = m.group(2).strip("'")
    out: list[Finding] = []
    host = params.get("host", "") or params.get("hostaddr", "")
    local = not host or host.startswith("/") or host in ("localhost", "127.0.0.1", "::1")
    mode = params.get("sslmode", "")
    if not local and mode not in ("verify-full", "verify-ca"):
        out.append(Finding("uyari", "db_tls", service, "EVREN_DATABASE_URL_FILE",
                           "Veritabanı bağlantısında sunucu sertifikası doğrulanmıyor: bağlantı dizesine "
                           "sslmode=verify-full (ve sslrootcert) ekleyin"))
    expected = SERVICE_LOGIN.get(service or "")
    user = params.get("user", "")
    if expected and user != expected:
        out.append(Finding("hata", "db_rolu", service, "EVREN_DATABASE_URL_FILE",
                           f"Servis kendi giriş rolüyle bağlanmalı: {expected} (bağlantı dizesindeki rol "
                           f"{user or 'yok'}); sahip rolü yalnız göçte kullanılır"))
    return out


def _connector_findings(path: str, stat_fn: StatFn, read: Callable[[str], str]) -> list[Finding]:
    """Bağlayıcı örnek dosyası: simülatör yasak; sır dosyalarının izinleri."""
    import yaml

    from .connectors.instances import secret_files

    out: list[Finding] = []
    try:
        raw = yaml.safe_load(read(path)) or {}
    except (OSError, yaml.YAMLError):
        return [Finding("hata", "baglayici_dosyasi", "connector-runner", "EVREN_CONNECTORS_FILE",
                        "Bağlayıcı örnek dosyası okunamadı ya da YAML değil")]
    items = raw.get("connectors") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return [Finding("hata", "baglayici_dosyasi", "connector-runner", "EVREN_CONNECTORS_FILE",
                        "Bağlayıcı örnek dosyasında 'connectors' listesi yok")]
    if not items:
        out.append(Finding("uyari", "baglayici_yok", "connector-runner", "EVREN_CONNECTORS_FILE",
                           "Bağlayıcı örneği tanımlı değil; kaynaklardan veri gelmez"))
    secret_setting = Setting("connector", G_RUN, RUN, "secret", "required", "")
    file_setting = Setting("connector", G_RUN, RUN, "file", "required", "")
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "?")[:60]
        if item.get("simulate"):
            out.append(Finding("hata", "baglayici_simulator", "connector-runner", "EVREN_CONNECTORS_FILE",
                               f"Bağlayıcı '{name}' sentetik örnek veriyle (simulate) tanımlı; üretimde gerçek kaynak "
                               "adresi ve kimliği gerekir"))
        for entry in secret_files(item):
            key, fpath = entry["key"], entry["path"]
            target = file_setting if key == "ca_file" else secret_setting
            for f in _file_findings(target, fpath, "connector-runner", stat_fn):
                out.append(Finding(f.level, f.code, f.service, "EVREN_CONNECTORS_FILE",
                                   f"Bağlayıcı '{name}' {key}: " + f.message.split(": ", 1)[1]))
    return out


def _consumer_findings(path: str, read: Callable[[str], str]) -> list[Finding]:
    """Tüketici kaydı biçimce doğru mu (API açılışta da reddeder; ön denetim önceden söyler)."""
    from .gates import ConsumerError, parse_consumers

    try:
        consumers = parse_consumers(read(path))
    except OSError:
        return [Finding("hata", "tuketici_dosyasi", "api", "EVREN_INTEGRATION_CONSUMERS_FILE",
                        "Tüketici kaydı okunamadı")]
    except ConsumerError as exc:
        return [Finding("hata", "tuketici_dosyasi", "api", "EVREN_INTEGRATION_CONSUMERS_FILE", str(exc))]
    if not consumers:
        return [Finding("bilgi", "kapilar_kapali", "api", "EVREN_INTEGRATION_CONSUMERS_FILE",
                        "Tüketici kaydı boş: belirteçle girilen kapılar kapalı (ADR-0097)")]
    return []


def check(env: Mapping[str, str], services: Iterable[str] = SERVICES, *, files: bool = True,
          stat_fn: StatFn = os.stat, read: Callable[[str], str] | None = None) -> list[Finding]:
    """Üretim kuralları. ``env`` servisin göreceği ortam (şablon + servis başına sabitler); ``files``: dosya varlığı ve
    izinleri de denetlenir. Bulgular düzeyine göre sıralıdır; hiçbiri sır değeri taşımaz."""
    services = tuple(services)
    unknown = sorted(set(services) - set(SERVICES))
    if unknown:
        raise ValueError(f"Bilinmeyen servis: {', '.join(unknown)}")
    reader = read or (lambda p: Path(p).read_text(encoding="utf-8"))
    out: list[Finding] = []

    def add(level: str, code: str, setting: str | None, message: str, service: str | None = None) -> None:
        out.append(Finding(level, code, service, setting, message))

    # Tanınmayan ayar (yazım hatası) — kural tablosu bütün EVREN_* adlarını içerir
    for name in sorted(k for k in env if k.startswith("EVREN_")):
        if name not in BY_NAME:
            add("uyari", "bilinmeyen_ayar", name, f"{name}: tanınmayan ayar (yazım hatası olabilir); yok sayılır")

    if _set(env, "EVREN_ENV") != "production":
        add("uyari", "ortam_uretim_degil", "EVREN_ENV",
            "EVREN_ENV=production değil: servisler açılışta bu denetimi çalıştırmaz")

    # Yasak: geliştirme, simülatör, düz HTTP; ortam değişkeninde sır
    for s in SETTINGS:
        if s.rule != "forbidden":
            continue
        value = _set(env, s.name)
        if not value or (s.name not in ("EVREN_DATABASE_URL", "EVREN_SESSION_KEY", "EVREN_ENTRA_CLIENT_SECRET",
                                        "EVREN_DEV_USER", "EVREN_DEV_NAME", "EVREN_DEV_ROLES")
                         and not _truthy(value)):
            continue
        add("hata", "yasak_ayar", s.name, f"{s.name} üretimde verilemez — {s.text}")
    if _set(env, "EVREN_KAFKA_SECURITY_PROTOCOL").upper() == "PLAINTEXT" and set(services) & set(KAFKA):
        add("hata", "kafka_duz", "EVREN_KAFKA_SECURITY_PROTOCOL", "Kafka şifresiz (PLAINTEXT): SASL_SSL ya da SSL olmalı")
    if _set(env, "EVREN_AI_MODEL") == "simulate" and "api" in services:
        add("hata", "yz_simulator", "EVREN_AI_MODEL",
            "EVREN_AI_MODEL=simulate şablon simülatörüdür, model değildir: üretimde kurum modeli (openai) ya da boş")
    if _set(env, "EVREN_SMTP_TLS").lower() == "none" and "governance" in services:
        add("hata", "smtp_duz", "EVREN_SMTP_TLS", "Şifresiz SMTP (none) üretimde verilemez: starttls ya da ssl")

    # Giriş
    if "api" in services:
        mode = _set(env, "EVREN_AUTH_MODE")
        if mode == "dev":
            add("hata", "giris_dev", "EVREN_AUTH_MODE", "Geliştirme girişi (dev) üretimde verilemez: entra", "api")
        elif mode == "local":
            add("uyari", "giris_yerel", "EVREN_AUTH_MODE",
                "Yerel hesaplarla giriş (local): kurum standardı Entra ve MFA; yalnız Entra bağlanana kadar", "api")
        if _set(env, "EVREN_COOKIE_SECURE") not in ("", "1"):
            add("hata", "cerez", "EVREN_COOKIE_SECURE", "EVREN_COOKIE_SECURE=1 olmalı (çerez yalnız HTTPS'te)", "api")

    # Zorunlu ve önerilen
    entra = _set(env, "EVREN_AUTH_MODE") == "entra"
    protocol = _set(env, "EVREN_KAFKA_SECURITY_PROTOCOL").upper() or "SASL_SSL"
    for s in SETTINGS:
        if s.rule not in ("required", "recommended") or not _relevant(s, services) or _set(env, s.name):
            continue
        if s.name in ENTRA_ONLY and not entra:
            continue
        if s.name == "EVREN_KAFKA_PASSWORD_FILE" and protocol != "SASL_SSL":
            continue
        if s.name in DEPENDS and not _set(env, DEPENDS[s.name]):
            continue
        which = [x for x in s.services if x in services]
        if s.name == "EVREN_OPENSEARCH_URL" and "indexer" not in services:
            add("bilgi", "arama_pg", s.name, "OpenSearch tanımlı değil: arama PostgreSQL'den yapılır", "api")
            continue
        level = "hata" if s.rule == "required" else "uyari"
        if s.name == "EVREN_OPENSEARCH_URL" and level == "hata":
            which = ["indexer"]
        add(level, "eksik_ayar" if level == "hata" else "onerilen_ayar", s.name,
            f"{s.name} {'tanımlı değil' if level == 'hata' else 'önerilir'} — {s.text}",
            which[0] if len(which) == 1 else None)

    # Adresler
    for name in HTTPS:
        value = _set(env, name)
        if value and not value.lower().startswith("https://") and _relevant(BY_NAME[name], services):
            add("hata", "https_degil", name, f"{name} https olmalı")
    public, redirect = _set(env, "EVREN_PUBLIC_URL"), _set(env, "EVREN_ENTRA_REDIRECT_URI")
    if public and redirect and entra and urlsplit(public).hostname != urlsplit(redirect).hostname:
        add("uyari", "adres_uyumsuz", "EVREN_ENTRA_REDIRECT_URI",
            "Entra dönüş adresinin sunucusu EVREN_PUBLIC_URL ile aynı değil")

    # Yer tutucular (şablondan kalan örnek değer)
    for s in SETTINGS:
        value = _set(env, s.name)
        if value and _relevant(s, services) and s.kind == "value" and PLACEHOLDER.search(value):
            add("hata", "yer_tutucu", s.name, f"{s.name}: şablondaki örnek değer değiştirilmemiş")

    # Özellik durumu (bilgi)
    if "governance" in services:
        if not _set(env, "EVREN_SN_TASK_URL"):
            add("bilgi", "gorev_kanali_kapali", "EVREN_SN_TASK_URL",
                "ServiceNow görev kanalı kapalı: yönetişim görevleri Evren'de kalır", "governance")
        if not _set(env, "EVREN_GRC_URL"):
            add("bilgi", "grc_kapali", "EVREN_GRC_URL", "GRC Platformu'na kontrol sonucu gönderilmez", "governance")
        if not (_set(env, "EVREN_SMTP_HOST") and _set(env, "EVREN_MAIL_FROM")) and not _set(env,
                                                                                         "EVREN_TEAMS_WEBHOOKS_FILE"):
            add("uyari", "bildirim_kapali", "EVREN_SMTP_HOST",
                "E-posta ve Teams tanımlı değil: bildirimler yalnız uygulama içinde görünür", "governance")
    if "sn-sync" in services and not _set(env, "EVREN_SN_REPLICA_URL"):
        add("bilgi", "replika_kapali", "EVREN_SN_REPLICA_URL", "ServiceNow replikası kapalı", "sn-sync")
    if "api" in services and not _set(env, "EVREN_METRICS_TOKEN_FILE"):
        add("bilgi", "metrik_kapali", "EVREN_METRICS_TOKEN_FILE", "/metrics kapalı (belirteç tanımlı değil)", "api")
    if "api" in services and entra and not _set(env, "EVREN_INTEGRATION_CONSUMERS_FILE"):
        add("bilgi", "kapilar_kapali", "EVREN_INTEGRATION_CONSUMERS_FILE",
            "Belirteçle girilen kapılar (REST okuma, Table API, MCP) kapalı: kayıtlı tüketici yok (ADR-0097)", "api")

    # Dosyalar
    if files:
        seen: set[str] = set()
        for s in SETTINGS:
            value = _set(env, s.name)
            if not value or s.kind not in ("secret", "file", "dir") or not _relevant(s, services):
                continue
            if s.name == "EVREN_WORKER_HEALTH_FILE" or s.name in seen:
                continue
            seen.add(s.name)
            which = [x for x in s.services if x in services]
            svc = which[0] if len(which) == 1 else None
            found = _file_findings(s, value, svc, stat_fn)
            out.extend(found)
            if s.name == "EVREN_DATABASE_URL_FILE" and not found:
                out.extend(_dsn_findings(value, svc, reader))
            if s.name == "EVREN_CONNECTORS_FILE" and not found:
                out.extend(_connector_findings(value, stat_fn, reader))
            if s.name == "EVREN_INTEGRATION_CONSUMERS_FILE" and not found:
                out.extend(_consumer_findings(value, reader))
    order = {lvl: i for i, lvl in enumerate(LEVELS)}
    return sorted(out, key=lambda f: (order[f.level], f.service or "", f.setting or "", f.code))


def errors(findings: Iterable[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == "hata"]


def summary(findings: list[Finding]) -> str:
    n = {lvl: sum(1 for f in findings if f.level == lvl) for lvl in LEVELS}
    if n["hata"]:
        return f"Ön denetim BAŞARISIZ: {n['hata']} hata, {n['uyari']} uyarı, {n['bilgi']} bilgi"
    return f"Ön denetim geçti: {n['uyari']} uyarı, {n['bilgi']} bilgi"


def service_env(env: Mapping[str, str], service: str) -> dict[str, str]:
    """Servisin göreceği ortam: ortak ayarlar + compose'un servis başına verdikleri (compose ``environment`` kazanır)."""
    return {**env, **SERVICE_ENV[service]}


def parse_env_file(text: str) -> dict[str, str]:
    """``KEY=değer`` satırları (compose env_file biçimi; tırnaklar ve # yorumlar)."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def secret_layout() -> dict[str, list[tuple[str, Setting]]]:
    """Servis → sır klasörüne konacak dosyalar (dosya adı, ayar). Şablondaki yollardan türetilir."""
    out: dict[str, list[tuple[str, Setting]]] = {svc: [] for svc in SERVICES}
    for s in SETTINGS:
        if s.example.startswith(SECRETS_DIR + "/") and s.rule not in ("tool", "forbidden", "compose"):
            for svc in s.services:
                out[svc].append((s.example.rsplit("/", 1)[1], s))
    return out


_RULE_TR = {"required": "zorunlu", "recommended": "önerilir", "optional": "isteğe bağlı"}


def render_template() -> str:
    """``deploy/production/evren.env.example``: bütün servislerin ortak ortam dosyası (compose ``env_file``)."""
    lines = [
        "# Evren — ÜRETİM yapılandırma şablonu (D1.1, ADR-0093).",
        "# BU DOSYA ÜRETİLİR: python tools/preflight.py --template > deploy/production/evren.env.example",
        "# Kaynağı packages/evren-core/src/evren_core/preflight.py (ayar kataloğu). Elle düzenlemeyin.",
        "#",
        "# Kullanım: kopyalayın (/opt/evren/evren.env), değerleri kendi ortamınıza göre değiştirin, sonra ön denetim:",
        "#   sh deploy/production/preflight.sh",
        "# Bu dosyaya SIR DEĞERİ yazılmaz: sırlar servis başına klasördeki dosyalardadır (/run/secrets/<ad>; docs/17).",
        "# .example ile biten adresler ve sıfır GUID yer tutucudur; değiştirilmeden kalırsa ön denetim hata verir.",
        "# '# AD=…' satırları isteğe bağlıdır: kullanacaksanız başındaki # işaretini kaldırın.",
    ]
    for group in GROUPS:
        if group in (G_DEV, G_TOOL, G_COMPOSE):
            continue
        items = [s for s in SETTINGS if s.group == group and s.rule not in ("forbidden", "tool")]
        if not items:
            continue
        lines += ["", f"# {'=' * 100}"[:102], f"# {group}", f"# {'=' * 100}"[:102]]
        for s in items:
            who = ", ".join(s.services) if set(s.services) != set(ALL) else "bütün servisler"
            if s.rule in ("default", "service"):
                lines.append(f"# {s.name} — {s.text} [{who}]")
                continue
            lines.append(f"# {s.text} [{who}; {_RULE_TR[s.rule]}]")
            value = s.example
            if s.rule in ("required", "recommended") and value:
                lines.append(f"{s.name}={value}")
            else:
                lines.append(f"# {s.name}={value}")
    lines += ["", f"# {'=' * 100}"[:102], f"# {G_DEV}", f"# {'=' * 100}"[:102],
              "# Aşağıdakiler bu dosyada YER ALMAZ; verilirse servis açılmaz:"]
    for s in SETTINGS:
        if s.rule == "forbidden":
            lines.append(f"#   {s.name} — {s.text}")
    return "\n".join(lines) + "\n"


def render_compose_env() -> str:
    """``deploy/production/compose.env.example`` → ``.env``: compose dosyasının değişkenleri (konteynere geçmez)."""
    lines = ["# Evren — ÜRETİM compose değişkenleri (D1, ADR-0093). BU DOSYA ÜRETİLİR: python tools/preflight.py "
             "--compose-env", "# compose.yaml ile aynı klasörde .env adıyla durur; docker compose kendiliğinden okur, "
             "konteynere geçmez.", "# Servis ayarları evren.env'dedir (şablon: evren.env.example)."]
    for s in SETTINGS:
        if s.rule != "compose":
            continue
        lines.append(f"# {s.text}")
        required = s.name in ("EVREN_IMAGE", "EVREN_SITE")
        lines.append(f"{'' if required else '# '}{s.name}={s.example}")
    return "\n".join(lines) + "\n"


def layout_text() -> str:
    """Servis başına sır klasörü (docs/17 ve ``tools/preflight.py --layout``)."""
    rows = ["migrate/   (göç ve duman testi; tek seferlik işler)",
            "  database_url           sahip rolünün bağlantı dizesi (şemayı kurar; CREATEROLE)",
            "  evren_*_svc            servis giriş rollerinin parolaları (göç rolleri açar/parolalar; DBA açıyorsa "
            "gerekmez)"]
    for svc, items in secret_layout().items():
        rows.append(f"{svc}/")
        for fname, s in items:
            note = f"; giriş rolü {SERVICE_LOGIN[svc]}" if fname == "database_url" else ""
            rows.append(f"  {fname:<22} {s.name} ({_RULE_TR.get(s.rule, s.rule)}{note})")
        if svc == "connector-runner":
            rows.append("  <kaynak sırları>       connectors.yaml'daki *_file yolları (kaynak parolası/belirteci, "
                        "geçit belirteci)")
    rows += ["edge/   (TLS ters vekili; sahibi 0)", "  tls.crt                kurum sertifikası (zincirle)",
             "  tls.key                özel anahtar"]
    return "\n".join(rows) + "\n"


def as_dict(findings: Iterable[Finding]) -> list[dict[str, Any]]:
    return [{"level": f.level, "code": f.code, "service": f.service, "setting": f.setting, "message": f.message}
            for f in findings]
