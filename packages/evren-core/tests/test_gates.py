"""Entegrasyon kapıları ve adı konmuş tüketiciler (D1.3, ADR-0097): kayıt biçimi, karar ve ön denetim."""
from __future__ import annotations

import pytest

from evren_core.gates import ENV, GATES, Consumer, ConsumerError, Registry, parse_consumers
from evren_core.preflight import check

A = "11111111-2222-4333-8444-555555555555"
B = "66666666-7777-4888-9999-000000000000"


def test_parse_consumers_with_comments_and_case():
    text = f"""
    # ad            istemci kimliği                           kapılar
    grc-platformu   {A.upper()}   table_api,rest   # GRC'nin CMDB modülü
    kurum-mcp       {B}           mcp
    """
    reg = Registry(parse_consumers(text), True)
    assert reg.allowed(A, "table_api").name == "grc-platformu"
    assert reg.allowed(A.upper(), "rest").name == "grc-platformu"   # GUID büyük/küçük harf duyarsız
    assert reg.allowed(A, "mcp") is None                             # bağlı olmadığı kapı kapalı
    assert reg.allowed(B, "mcp").name == "kurum-mcp"
    assert reg.allowed("99999999-2222-4333-8444-555555555555", "rest") is None
    assert reg.allowed(None, "rest") is None and reg.allowed("", "mcp") is None
    status = {g["id"]: g for g in reg.status()}
    assert status["rest"]["consumers"] == ["grc-platformu"] and status["mcp"]["open"] is True
    with pytest.raises(KeyError):
        reg.allowed(A, "ingest")                                     # belirteçli kapı değil


def test_without_registry_every_token_gate_is_closed():
    reg = Registry()
    assert reg.configured is False
    assert all(reg.allowed(A, g) is None for g in GATES)
    assert all(not g["open"] and g["consumers"] == [] for g in reg.status())
    assert Registry.load(None).configured is False


@pytest.mark.parametrize(("line", "fragment"), [
    (f"grc {A}", "üç alan"),
    (f"GRC-Platformu {A} rest", "küçük harf"),
    ("grc 1234 rest", "GUID"),
    (f"grc {A} rest,ingest", "bilinmeyen kapı ingest"),
    (f"grc {A} ,", "bilinmeyen kapı (boş)"),
])
def test_malformed_lines_are_refused(line, fragment):
    with pytest.raises(ConsumerError, match="satır 1") as err:
        parse_consumers(line)
    assert fragment in str(err.value)


def test_duplicate_name_or_client_is_refused():
    with pytest.raises(ConsumerError, match="adı ikinci kez"):
        parse_consumers(f"grc {A} rest\ngrc {B} mcp")
    with pytest.raises(ConsumerError, match="istemci kimliği ikinci kez kayıtlı \\('grc'\\)"):
        parse_consumers(f"grc {A} rest\nmcp {A} mcp")


def test_load_reads_file_and_reports_unreadable(tmp_path):
    path = tmp_path / "integration_consumers"
    path.write_text(f"kurum-mcp {B} mcp\n", encoding="utf-8")
    reg = Registry.load(str(path))
    assert reg.configured and reg.allowed(B, "mcp") == Consumer("kurum-mcp", B, frozenset({"mcp"}))
    with pytest.raises(ConsumerError, match="okunamadı"):
        Registry.load(str(tmp_path / "yok"))


def _api_env(**extra):
    return {"EVREN_ENV": "production", "EVREN_AUTH_MODE": "entra", **extra}


def test_preflight_reports_closed_gates_and_bad_registry():
    codes = {(f.level, f.code) for f in check(_api_env(), ["api"], files=False)}
    assert ("bilgi", "kapilar_kapali") in codes
    bad = check(_api_env(**{ENV: "/etc/evren/integration_consumers"}), ["api"],
                stat_fn=lambda p: type("St", (), {"st_mode": 0o100644, "st_size": 10, "st_uid": 0})(),
                read=lambda p: f"grc {A} rest,olmayan\n")
    found = [f for f in bad if f.code == "tuketici_dosyasi"]
    assert found and found[0].level == "hata" and "olmayan" in found[0].message
    good = check(_api_env(**{ENV: "/etc/evren/integration_consumers"}), ["api"],
                 stat_fn=lambda p: type("St", (), {"st_mode": 0o100644, "st_size": 10, "st_uid": 0})(),
                 read=lambda p: f"grc {A} rest\n")
    assert not [f for f in good if f.code in ("tuketici_dosyasi", "kapilar_kapali")]
