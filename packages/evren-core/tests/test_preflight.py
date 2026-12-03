"""Üretim ön denetimi (D1.1, ADR-0093): ayar kataloğu, şablonlar, üretim compose dosyası ve denetim kuralları."""
from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest
import yaml

from evren_core import preflight as pf

REPO = Path(__file__).resolve().parents[3]
PROD = REPO / "deploy" / "production"


def _load_tool(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _template_env() -> dict[str, str]:
    return pf.parse_env_file((PROD / "evren.env.example").read_text(encoding="utf-8"))


def _filled() -> dict[str, str]:
    """Şablon, yer tutucuları gerçek değerlerle değiştirilmiş hâliyle."""
    env = {}
    for k, v in _template_env().items():
        v = v.replace(".kurum.example", ".kurum.local").replace("kurum.example", "kurum.local")
        if v == "00000000-0000-0000-0000-000000000000":
            v = "3f2b8c1e-5d4a-4e6b-9c7d-1a2b3c4d5e6f"
        env[k] = v
    return env


def _codes(findings: list[pf.Finding], level: str | None = None) -> set[str]:
    return {f.code for f in findings if level is None or f.level == level}


# ---------------------------------------------------------------------------------------------------- katalog ve şablon
def test_templates_are_generated_from_the_catalog():
    assert (PROD / "evren.env.example").read_text(encoding="utf-8") == pf.render_template()
    assert (PROD / "compose.env.example").read_text(encoding="utf-8") == pf.render_compose_env()
    tool = _load_tool("preflight_tool", REPO / "tools" / "preflight.py")
    assert tool.main(["--check-template"]) == 0


def test_every_setting_read_by_code_is_in_the_catalog():
    """Kodda okunan her EVREN_* adı katalogdadır: yeni bir ayar ön denetimden ve şablondan kaçamaz."""
    files = [*REPO.glob("services/*/evren_*/**/*.py"), *(REPO / "packages/evren-core/src").rglob("*.py"),
             REPO / "deploy" / "evren.py", *(REPO / "tools").glob("*.py")]
    names: set[str] = set()
    for f in files:
        names |= set(re.findall(r"\bEVREN_[A-Z0-9_]*[A-Z0-9]\b", f.read_text(encoding="utf-8")))
    assert names, "tarama boş"
    assert sorted(names - set(pf.BY_NAME)) == []


def test_catalog_is_consistent():
    assert len(pf.BY_NAME) == len(pf.SETTINGS)
    for s in pf.SETTINGS:
        assert s.group in pf.GROUPS, s.name
        assert s.kind in ("value", "secret", "file", "dir"), s.name
        assert s.rule in ("required", "recommended", "optional", "default", "service", "forbidden", "tool",
                          "compose"), s.name
        assert set(s.services) <= set(pf.SERVICES), s.name
        assert s.text, s.name
        if s.kind == "secret" and s.rule != "tool" and s.example:
            assert s.example.startswith(pf.SECRETS_DIR + "/"), f"{s.name}: sır yalnız servisin sır klasöründe"
        if s.rule in ("required", "recommended"):
            assert s.example, f"{s.name}: şablonda değer gerekir"
    # Doğrudan sır taşıyan ortam değişkenleri yasak, karşılığı *_FILE
    for name in ("EVREN_DATABASE_URL", "EVREN_SESSION_KEY", "EVREN_ENTRA_CLIENT_SECRET"):
        assert pf.BY_NAME[name].rule == "forbidden"
        assert pf.BY_NAME[name + "_FILE"].kind == "secret"
    for svc in pf.SERVICES:
        assert pf.SERVICE_LOGIN[svc].startswith("evren_") and pf.SERVICE_LOGIN[svc].endswith("_svc")


def test_service_logins_match_the_migration_tool():
    sys.path.insert(0, str(REPO / "tools"))
    try:
        migrate = _load_tool("migrate_tool", REPO / "tools" / "migrate.py")
    finally:
        sys.path.remove(str(REPO / "tools"))
    assert set(pf.SERVICE_LOGIN.values()) <= set(migrate.SERVICE_ROLES)


def test_template_holds_no_secret_value_and_only_placeholders_fail():
    text = (PROD / "evren.env.example").read_text(encoding="utf-8")
    env = _template_env()
    for k, v in env.items():
        s = pf.BY_NAME[k]
        assert s.rule in ("required", "recommended"), k
        if s.kind == "secret":
            assert v.startswith(pf.SECRETS_DIR + "/"), k
    for s in pf.SETTINGS:
        if s.rule == "forbidden":
            assert f"\n{s.name}=" not in text and f"# {s.name}=" not in text, s.name
    findings = pf.check(env, files=False)
    assert _codes(findings, "hata") == {"yer_tutucu"}
    filled = pf.check(_filled(), files=False)
    assert pf.errors(filled) == []
    # Kalan uyarı yalnız bildirim kanalı (e-posta/Teams şablonda isteğe bağlı)
    assert _codes(filled, "uyari") == {"bildirim_kapali"}


def test_layout_lists_every_service_secret():
    layout = pf.secret_layout()
    assert set(layout) == set(pf.SERVICES)
    for svc, items in layout.items():
        assert ("database_url", pf.BY_NAME["EVREN_DATABASE_URL_FILE"]) in items, svc
    assert {f for f, _ in layout["api"]} >= {"session_key", "entra_client_secret"}
    assert {f for f, _ in layout["worker"]} >= {"kafka_password"}
    assert "kafka_password" not in {f for f, _ in layout["governance"]}
    text = pf.layout_text()
    assert "evren_api_svc" in text and "tls.key" in text and "migrate/" in text


# ---------------------------------------------------------------------------------------------------- compose dosyası
def _compose() -> dict:
    return yaml.safe_load((PROD / "compose.yaml").read_text(encoding="utf-8"))


def test_production_compose_matches_the_catalog_and_is_hardened():
    compose = _compose()
    services = compose["services"]
    assert set(pf.SERVICES) | {"migrate", "smoke", "edge"} == set(services)
    for name in pf.SERVICES:
        svc = services[name]
        assert svc["command"][0] == name
        assert {k: str(v) for k, v in (svc.get("environment") or {}).items()} == pf.SERVICE_ENV[name], name
        assert svc["user"] == "10001:10001" and svc["read_only"] is True, name
        assert svc["cap_drop"] == ["ALL"] and "no-new-privileges:true" in svc["security_opt"], name
        assert svc["env_file"] == ["evren.env"], name
        assert any(v.endswith(f"/{name}:/run/secrets:ro") for v in svc["volumes"]), name
        assert any(v.endswith(":/etc/evren:ro") for v in svc["volumes"]), name
        assert svc["healthcheck"]["test"][-1] == name and svc.get("mem_limit"), name
        assert ("ports" in svc) == (name == "gateway"), f"{name}: yalnız geçit ve TLS vekili dışa açılır"
    for name in ("migrate", "smoke"):
        assert services[name]["profiles"] == ["tools"] and services[name]["restart"] == "no"
    edge = services["edge"]
    assert "@sha256:" in edge["image"], "TLS vekilinin imajı özetle sabit"
    assert edge["cap_drop"] == ["ALL"] and edge["cap_add"] == ["NET_BIND_SERVICE"] and edge["read_only"] is True
    edge_ip = edge["networks"]["evren"]["ipv4_address"]
    assert pf.BY_NAME["EVREN_TRUSTED_PROXIES"].example == edge_ip


def test_production_compose_has_no_development_switches_and_known_variables():
    text = (PROD / "compose.yaml").read_text(encoding="utf-8")
    for bad in ("SIMULATE", "ALLOW_HTTP", "PLAINTEXT", "INSECURE", "EVREN_AUTH_MODE: dev", "EVREN_DEV_"):
        assert bad not in text, bad
    for var in set(re.findall(r"\$\{(EVREN_[A-Z_]+)", text)):
        assert pf.BY_NAME[var].rule == "compose", var
    caddy = (PROD / "Caddyfile").read_text(encoding="utf-8")
    assert "admin off" in caddy and "-Server" in caddy and "tls1.2 tls1.3" in caddy


# ---------------------------------------------------------------------------------------------------- denetim kuralları
@pytest.mark.parametrize("name,value", [
    ("EVREN_DATABASE_URL", "postgresql://u@h/d"),
    ("EVREN_SESSION_KEY", "x"),
    ("EVREN_DEV_USER", "dev"),
    ("EVREN_CONNECTOR_ALLOW_SIMULATE", "1"),
    ("EVREN_GATEWAY_ALLOW_HTTP", "1"),
    ("EVREN_GRC_SIMULATE", "evet"),
    ("EVREN_KAFKA_ALLOW_PLAINTEXT", "true"),
])
def test_forbidden_settings_are_errors(name, value):
    findings = pf.check({**_filled(), name: value}, files=False)
    assert any(f.code == "yasak_ayar" and f.setting == name and f.level == "hata" for f in findings)
    # Değer iletiye yazılmaz
    assert not any(value in f.message for f in findings if f.setting == name and len(value) > 3)


def test_false_flags_are_not_forbidden():
    findings = pf.check({**_filled(), "EVREN_GRC_SIMULATE": "0", "EVREN_SN_TASK_ALLOW_HTTP": "false"}, files=False)
    assert "yasak_ayar" not in _codes(findings)


def test_authentication_modes():
    env = _filled()
    assert "giris_dev" in _codes(pf.check({**env, "EVREN_AUTH_MODE": "dev"}, ["api"], files=False), "hata")
    local = pf.check({**env, "EVREN_AUTH_MODE": "local"}, ["api"], files=False)
    assert "giris_yerel" in _codes(local, "uyari")
    assert not any(f.setting in pf.ENTRA_ONLY for f in local if f.code == "eksik_ayar")
    no_entra = {k: v for k, v in env.items() if not k.startswith("EVREN_ENTRA_")}
    missing = {f.setting for f in pf.check(no_entra, ["api"], files=False) if f.code == "eksik_ayar"}
    assert missing == set(pf.ENTRA_ONLY)
    assert "cerez" in _codes(pf.check({**env, "EVREN_COOKIE_SECURE": "0"}, ["api"], files=False), "hata")


def test_transport_rules():
    env = _filled()
    assert "kafka_duz" in _codes(pf.check({**env, "EVREN_KAFKA_SECURITY_PROTOCOL": "plaintext"}, ["worker"],
                                          files=False), "hata")
    # Kafka kuralı Kafka kullanmayan serviste aranmaz
    assert "kafka_duz" not in _codes(pf.check({**env, "EVREN_KAFKA_SECURITY_PROTOCOL": "PLAINTEXT"}, ["governance"],
                                              files=False))
    ssl_only = pf.check({**env, "EVREN_KAFKA_SECURITY_PROTOCOL": "SSL", "EVREN_KAFKA_PASSWORD_FILE": ""}, ["worker"],
                        files=False)
    assert "EVREN_KAFKA_PASSWORD_FILE" not in {f.setting for f in ssl_only if f.code == "eksik_ayar"}
    assert "yz_simulator" in _codes(pf.check({**env, "EVREN_AI_MODEL": "simulate"}, ["api"], files=False), "hata")
    assert "smtp_duz" in _codes(pf.check({**env, "EVREN_SMTP_TLS": "none"}, ["governance"], files=False), "hata")
    http = pf.check({**env, "EVREN_GRC_URL": "http://grc.kurum.local"}, ["governance"], files=False)
    assert any(f.code == "https_degil" and f.setting == "EVREN_GRC_URL" for f in http)
    mismatch = pf.check({**env, "EVREN_ENTRA_REDIRECT_URI": "https://baska.kurum.local/auth/entra/callback"},
                        files=False)
    assert "adres_uyumsuz" in _codes(mismatch, "uyari")


def test_unknown_setting_environment_and_feature_notes():
    env = _filled()
    found = pf.check({**env, "EVREN_KAFKA_BOOTSRAP": "x", "EVREN_ENV": "test"}, files=False)
    assert any(f.code == "bilinmeyen_ayar" and f.setting == "EVREN_KAFKA_BOOTSRAP" for f in found)
    assert "ortam_uretim_degil" in _codes(found, "uyari")
    info = _codes(pf.check({k: v for k, v in env.items() if not k.startswith(("EVREN_GRC", "EVREN_SN_"))},
                           files=False), "bilgi")
    assert {"gorev_kanali_kapali", "grc_kapali", "replika_kapali", "metrik_kapali"} <= info
    # OpenSearch yalnız API için tanımsızsa arama PostgreSQL'den: bilgi; dizinleyici için zorunlu
    no_os = {k: v for k, v in env.items() if not k.startswith("EVREN_OPENSEARCH")}
    assert "arama_pg" in _codes(pf.check(no_os, ["api"], files=False), "bilgi")
    assert any(f.setting == "EVREN_OPENSEARCH_URL" and f.code == "eksik_ayar"
               for f in pf.check(no_os, ["indexer"], files=False))
    # Bağlı ayarlar ana ayar yokken önerilmez
    assert not any(f.setting == "EVREN_OPENSEARCH_USERNAME" for f in pf.check(no_os, ["api"], files=False))
    with pytest.raises(ValueError):
        pf.check(env, ["yok"], files=False)


def test_service_env_adds_compose_constants():
    env = pf.service_env({"EVREN_ENV": "production"}, "worker")
    assert env["EVREN_KAFKA_USERNAME"] == "evren-worker"
    assert pf.parse_env_file("# yorum\nA='x y'\nB=\"z\"\n\nC=1=2\n") == {"A": "x y", "B": "z", "C": "1=2"}


# ---------------------------------------------------------------------------------------------------- dosyalar
@pytest.fixture
def secrets(tmp_path):
    d = tmp_path / "secrets"
    d.mkdir(mode=0o700)
    return d


def _write(path: Path, text: str, mode: int) -> str:
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return str(path)


@pytest.mark.parametrize("mode,code,level", [
    (0o644, "sir_acik", "hata"),
    (0o620, "sir_yazilabilir", "hata"),
    (0o600, "sir_sahibi_yazabilir", "uyari"),
    (0o400, None, None),
])
def test_secret_file_permissions(secrets, mode, code, level):
    path = _write(secrets / "grc_api_key", "x" * 40, mode)
    found = pf.check({"EVREN_GRC_API_KEY_FILE": path}, ["governance"])
    mine = [f for f in found if f.setting == "EVREN_GRC_API_KEY_FILE"]
    if code is None:
        assert mine == []
    else:
        assert [(f.code, f.level) for f in mine] == [(code, level)]
        assert "x" * 10 not in mine[0].message


def test_missing_empty_relative_and_directory_files(secrets, tmp_path):
    empty = _write(secrets / "empty", "", 0o400)
    found = pf.check({"EVREN_GRC_API_KEY_FILE": str(secrets / "yok"), "EVREN_SMTP_PASSWORD_FILE": empty,
                      "EVREN_TEAMS_WEBHOOKS_FILE": "goreli/yol", "EVREN_WEBHOOK_KEY_FILE": str(secrets)},
                     ["governance"])
    by = {f.setting: f.code for f in found if f.level == "hata"}
    assert by["EVREN_GRC_API_KEY_FILE"] == "dosya_yok"
    assert by["EVREN_SMTP_PASSWORD_FILE"] == "dosya_bos"  # noqa: S105
    assert by["EVREN_TEAMS_WEBHOOKS_FILE"] == "dosya_goreli"
    assert by["EVREN_WEBHOOK_KEY_FILE"] == "dosya_degil"
    open_dir = tmp_path / "arsiv"
    open_dir.mkdir()
    os.chmod(open_dir, 0o755)  # noqa: S103 — açık klasör bulgusu sınanıyor
    found = pf.check({"EVREN_ARCHIVE_DIR": str(open_dir)}, ["connector-runner"])
    assert any(f.code == "klasor_acik" for f in found)
    os.chmod(open_dir, 0o700)
    assert not any(f.setting == "EVREN_ARCHIVE_DIR" for f in pf.check({"EVREN_ARCHIVE_DIR": str(open_dir)},
                                                                       ["connector-runner"]))
    # Sır taşımayan klasör (imajdaki metadata) herkese okunabilir olabilir
    os.chmod(open_dir, 0o755)  # noqa: S103
    assert not any(f.setting == "EVREN_METADATA_DIR" for f in pf.check({"EVREN_METADATA_DIR": str(open_dir)},
                                                                        ["worker"]))


@pytest.mark.parametrize("dsn,codes", [
    ("postgresql://evren_api_svc:s3cr3t-parola@db.kurum.local:5432/evren?sslmode=verify-full", set()),
    ("postgresql://evren_api_svc:s3cr3t-parola@db.kurum.local/evren?sslmode=require", {"db_tls"}),
    ("postgresql://evren_owner:s3cr3t-parola@db.kurum.local/evren?sslmode=verify-full", {"db_rolu"}),
    ("host=db.kurum.local dbname=evren user=evren_api_svc password='s3cr3t-parola' sslmode=verify-ca", set()),
    ("host=127.0.0.1 dbname=evren user=evren_api_svc password=s3cr3t-parola", set()),
    ("host=db.kurum.local dbname=evren password=s3cr3t-parola", {"db_tls", "db_rolu"}),
])
def test_database_url_role_and_tls(secrets, dsn, codes):
    path = _write(secrets / "database_url", dsn, 0o400)
    found = pf.check({"EVREN_DATABASE_URL_FILE": path}, ["api"])
    mine = [f for f in found if f.setting == "EVREN_DATABASE_URL_FILE"]
    assert {f.code for f in mine} == codes
    for f in mine:
        assert "s3cr3t" not in f.message and "db.kurum.local" not in f.message


def test_connectors_file(secrets, tmp_path):
    token = _write(secrets / "token", "t" * 40, 0o644)
    cfg = tmp_path / "connectors.yaml"
    cfg.write_text(yaml.safe_dump({"connectors": [
        {"name": "zabbix-dc1", "connector": "zabbix", "simulate": "samples/zabbix", "token_file": token},
        {"name": "vcenter", "connector": "vcenter", "url": "https://vc.kurum.local",
         "password_file": str(secrets / "yok"), "ca_file": "/etc/ssl/certs"},
    ]}), encoding="utf-8")
    os.chmod(cfg, 0o644)
    found = pf.check({"EVREN_CONNECTORS_FILE": str(cfg)}, ["connector-runner"])
    codes = {f.code for f in found if f.setting == "EVREN_CONNECTORS_FILE"}
    assert {"baglayici_simulator", "sir_acik", "dosya_yok", "dosya_degil"} <= codes
    assert all("zabbix-dc1" in f.message or "vcenter" in f.message for f in found
               if f.setting == "EVREN_CONNECTORS_FILE")
    cfg.write_text("connectors: []\n", encoding="utf-8")
    assert "baglayici_yok" in _codes(pf.check({"EVREN_CONNECTORS_FILE": str(cfg)}, ["connector-runner"]), "uyari")
    cfg.write_text(": : :", encoding="utf-8")
    assert "baglayici_dosyasi" in _codes(pf.check({"EVREN_CONNECTORS_FILE": str(cfg)}, ["connector-runner"]), "hata")


# ---------------------------------------------------------------------------------------------------- araç ve açılış kapısı
def test_tool_runs_service_loaders(secrets, capsys):
    """İkinci katman: servisin kendi yükleyicisi (ör. geçersiz oturum anahtarı) — iletide sır yok."""
    pytest.importorskip("cryptography")
    pytest.importorskip("fastapi")
    tool = _load_tool("preflight_tool2", REPO / "tools" / "preflight.py")
    bad = "gecersiz " * 4  # Fernet anahtarı değil; anahtara benzeyen değişmez yazılmaz (gitleaks)
    key = _write(secrets / "session_key", bad, 0o400)
    dsn = _write(secrets / "database_url", "host=127.0.0.1 dbname=evren user=evren_api_svc", 0o400)
    env = {"EVREN_ENV": "production", "EVREN_AUTH_MODE": "local", "EVREN_COOKIE_SECURE": "1",
           "EVREN_SESSION_KEY_FILE": key, "EVREN_DATABASE_URL_FILE": dsn, "EVREN_TRUSTED_PROXIES": "172.30.240.10"}
    found = tool.run(env, ["api"])
    loader = [f for f in found if f.code == "yukleyici"]
    assert loader and "Fernet" in loader[0].message
    assert all(bad.strip() not in f.message for f in found)
    assert tool.run(env, ["api"], loaders=False) == [f for f in found if f.code != "yukleyici"]


def test_production_gate_blocks_startup(monkeypatch, capsys):
    entry = _load_tool("evren_entry", REPO / "deploy" / "evren.py")
    monkeypatch.setenv("EVREN_ENV", "development")
    assert entry.production_gate("api") == 0
    for k in [k for k in os.environ if k.startswith("EVREN_") and k != "EVREN_ENV"]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("EVREN_ENV", "production")
    monkeypatch.setenv("EVREN_AUTH_MODE", "dev")
    assert entry.production_gate("api") == 2
    err = capsys.readouterr().err
    assert "api açılmadı" in err and "Geliştirme girişi" in err
    assert entry.main(["api"]) == 2
