"""Veri paylaşımı (P2, ADR-0108): tüketici dosyası, kapsam cümlesi, destek durumu, sözleşme listesi (veritabanısız)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from evren_core.metadata import load_metadata
from evren_core.share import VIEWS, Consumer, load_consumers, scope_text, worst_state

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_defaults_give_everything_but_nothing_more():
    cons, errs = load_consumers({"consumers": [{"name": "itsm", "description": "ITSM uygulaması"}]})
    assert errs == []
    (c,) = cons
    assert c == Consumer(name="itsm", description="ITSM uygulaması")
    assert c.role == "evren_share_itsm"
    assert (c.classes, c.include_provider, c.customers, c.include_retired, c.connection_limit) == (None, True, None, True, 10)


def test_scope_fields_are_read():
    cons, errs = load_consumers({"consumers": [
        {"name": "grc", "description": "GRC Platformu", "classes": ["cmdb_ci_server", "cmdb_ci_server"],
         "provider": False, "customers": ["Örnek Müşteri A.Ş.", "0123456789abcdef0123456789abcdef"],
         "retired": False, "connection_limit": 3},
        {"name": "ppm", "description": "PPM uygulaması", "customers": "none"}]})
    assert errs == []
    grc, ppm = cons
    assert grc.classes == ("cmdb_ci_server",)  # tekrar düşer
    assert grc.customers == ("Örnek Müşteri A.Ş.", "0123456789abcdef0123456789abcdef")
    assert (grc.include_provider, grc.include_retired, grc.connection_limit) == (False, False, 3)
    assert ppm.customers == () and ppm.include_provider


@pytest.mark.parametrize(("raw", "message"), [
    ({"name": "ITSM", "description": "x x x"}, "küçük harf"),
    ({"name": "itsm", "description": "x"}, "description 3–300"),
    ({"name": "itsm", "description": "ITSM", "password": "x"}, "bilinmeyen alan: password"),
    ({"name": "itsm", "description": "ITSM", "classes": "cmdb_ci"}, "classes boş olmayan"),
    ({"name": "itsm", "description": "ITSM", "classes": []}, "classes boş olmayan"),
    ({"name": "itsm", "description": "ITSM", "customers": "hepsi"}, "customers 'all', 'none'"),
    ({"name": "itsm", "description": "ITSM", "provider": "evet"}, "provider true ya da false"),
    ({"name": "itsm", "description": "ITSM", "retired": 1}, "retired true ya da false"),
    ({"name": "itsm", "description": "ITSM", "provider": False, "customers": "none"}, "ne sağlayıcının ne müşterilerin"),
    ({"name": "itsm", "description": "ITSM", "connection_limit": 0}, "connection_limit 1–200"),
    ({"name": "itsm", "description": "ITSM", "connection_limit": True}, "connection_limit 1–200"),
])
def test_invalid_consumer_is_rejected_with_a_turkish_reason(raw, message):
    _, errs = load_consumers({"consumers": [raw]})
    assert any(message in e for e in errs), errs


def test_file_shape_duplicates_and_unknown_classes(md):
    assert load_consumers({"tuketiciler": []})[1] == ["dosya yalnız 'consumers' listesini içermeli"]
    assert load_consumers({"consumers": {"name": "x"}})[1] == ["consumers bir liste olmalı"]
    assert load_consumers(None) == ([], [])
    _, errs = load_consumers({"consumers": [{"name": "itsm", "description": "ITSM"},
                                            {"name": "itsm", "description": "ITSM 2"}]})
    assert any("aynı ad iki kez" in e for e in errs)
    _, errs = load_consumers({"consumers": [{"name": "grc", "description": "GRC", "classes": ["cmdb_ci_yok"]}]},
                             hierarchy=md.hierarchy)
    assert any("sözlükte olmayan sınıf: cmdb_ci_yok" in e for e in errs)


def test_example_desired_state_file_is_valid(md):
    doc = yaml.safe_load((REPO / "deploy/production/share-consumers.example.yaml").read_text(encoding="utf-8"))
    cons, errs = load_consumers(doc, hierarchy=md.hierarchy)
    assert errs == []
    assert {c.name for c in cons} == {"itsm", "grc"}


def test_scope_sentence():
    assert scope_text(None, True, None, True) == (
        "bütün CI sınıfları; sağlayıcının kendi CI'ları ve bütün müşterilerin CI'ları; emekli CI'lar dahil.")
    assert scope_text(["cmdb_ci_server"], False, ["a" * 32], False, {"a" * 32: "Örnek A.Ş."}) == (
        "cmdb_ci_server (alt sınıflarıyla); şu müşterilerin CI'ları: Örnek A.Ş.; emekli CI'lar hariç.")
    many = [f"{i:032x}" for i in range(7)]
    assert "ve 2 müşteri daha" in scope_text(None, False, many, True)
    assert "hiçbir CI" in scope_text(None, False, [], True)


def test_worst_support_state():
    assert worst_state(["supported", "ending"]) == "ending"
    assert worst_state(["extended", "ended", "supported"]) == "ended"
    assert worst_state([]) is None


def test_contract_view_list_matches_the_migration():
    """``VIEWS`` göç 0107'deki share_v1 görünümleriyle aynı (yeni görünüm hem burada hem belgede olmalı)."""
    sql = (REPO / "db/migrations/0107_share_v1.sql").read_text(encoding="utf-8")
    created = re.findall(r"CREATE OR REPLACE VIEW share_v1\.(\w+)", sql)
    assert sorted(created) == sorted(VIEWS)
    for v in VIEWS:  # her görünümün açıklaması var; sütun açıklamaları veritabanı testinde
        assert f"COMMENT ON VIEW share_v1.{v} IS" in sql
    assert "ci_security_posture" not in sql and "email" not in sql  # kısıtlı veri ve kişisel iletişim yok
