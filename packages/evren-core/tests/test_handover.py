"""Devredilen modüllerin dondurulması (O1, ADR-0096): ayar, katalog ve kataloğun gerçek adlarla uyumu."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from evren_core import controls
from evren_core.changeset import OPERATIONS
from evren_core.handover import ENV, MODULES, Handover, HandoverError, check_catalog, message, parse_enabled
from evren_core.policy_edit import POLICIES
from evren_core.preflight import SETTINGS

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("build_guide", REPO / "tools" / "build_guide.py")
bg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bg)


def test_default_freezes_every_handed_over_module():
    ho = Handover()
    assert [m.id for m in ho.frozen_modules()] == ["itsm", "change", "exposure", "cost"]
    assert all(ho.frozen(m) for m in MODULES)
    assert ho.frozen_routes() >= {"kayitlar", "onaylar", "surec-tanimi", "degisiklikler", "degisiklik-plani",
                                  "maruziyet", "maliyet"}
    assert ho.frozen_policies() == {"sla", "change_risk", "exposure", "cost"}
    assert ho.frozen_schema_ops() == {"set_process"}
    assert ho.frozen_mcp_tools() == {"change_risk", "draft_change_plan"}
    assert ho.frozen_controls() == {"CMDB-07"}
    assert Handover.from_env({}).enabled == frozenset()


def test_cmdb_side_of_change_and_licensing_stay_open():
    """'Ne değişti?', yetkisiz değişiklik (CMDB-05), lisans ve yapay zekâ yönetişimi CMDB'nin işi ya da G1'e kadar
    açık: katalogda yoklar."""
    ho = Handover()
    assert "CMDB-05" not in ho.frozen_controls() and "LIS-01" not in ho.frozen_controls()
    assert not {"lisanslar", "yapay-zeka", "kontroller", "senaryo", "yasam-sonu"} & ho.frozen_routes()
    assert not {"licensing", "ai_governance", "lifecycle", "change_control"} & ho.frozen_policies()


def test_enable_all_or_named_modules():
    assert Handover.from_env({ENV: "all"}).frozen_modules() == []
    ho = Handover.from_env({ENV: " itsm , cost "})
    assert ho.enabled == {"itsm", "cost"}
    assert [m.id for m in ho.frozen_modules()] == ["change", "exposure"]
    assert ho.module_of_policy("change_risk").id == "change" and ho.module_of_policy("sla") is None
    assert ho.module_of_op("set_process") is None
    assert Handover().module_of_op("set_process").id == "itsm"
    assert Handover().module_of_op("add_field") is None
    assert parse_enabled("") == frozenset() and parse_enabled(None) == frozenset()


@pytest.mark.parametrize("value", ["hepsi", "itsm,grc", "ALL"])
def test_unknown_module_is_refused(value):
    with pytest.raises(HandoverError, match="bilinmeyen modül"):
        parse_enabled(value)


def test_unknown_module_id_raises():
    with pytest.raises(KeyError):
        Handover().frozen("lisans")


def test_message_names_the_receiving_application():
    text = message(MODULES["exposure"])
    assert "GRC uygulamasına devredildi" in text and "ADR-0095" in text
    assert MODULES["cost"].to_json() == {"id": "cost", "label": MODULES["cost"].label, "to": "PPM ya da finans",
                                         "reason": MODULES["cost"].reason, "routes": ["maliyet"]}


def test_catalog_names_exist():
    """Katalogdaki her ad gerçekten var: yanlış yazılmış bir ad hiçbir şeyi dondurmaz (sessiz açık kalma)."""
    assert check_catalog(bg.app_routes(), "routes") == []
    assert check_catalog(POLICIES, "policies") == []
    assert check_catalog(OPERATIONS, "schema_ops") == []
    assert check_catalog(controls.CATALOG, "controls") == []
    assert check_catalog(["yok"], "routes")  # denetim gerçekten çalışıyor


def test_setting_is_forbidden_in_production():
    s = next(x for x in SETTINGS if x.name == ENV)
    assert s.rule == "forbidden" and set(s.services) == {"api", "governance"}
