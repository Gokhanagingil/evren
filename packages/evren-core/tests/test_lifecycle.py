"""Yaşam sonu kataloğu (Z1.4, F3-07, ADR-0068): eşleme, destek durumu, doğrulayıcı, kalite kuralı planı."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.lifecycle import load_lifecycle, norm, validate_lifecycle
from evren_core.metadata import load_metadata
from evren_core.policy_edit import section_items, section_text
from evren_core.quality import compile_rule, describe_details

REPO = Path(__file__).resolve().parents[3]
TODAY = date(2026, 12, 1)


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_seed_catalog_is_valid_and_states_follow_dates(md):
    assert validate_lifecycle(md.lifecycle, hierarchy=md.hierarchy, fields_of=md.fields_of) == []
    pol = md.lifecycle_policy
    state = {p.id: p.state(TODAY, pol.warn_months) for p in pol.products}
    assert state["windows-server-2012-r2"] == "ended"
    assert state["windows-server-2016"] == "ending"        # 12.01.2027: 12 ay içinde
    assert state["windows-server-2022"] == "extended"      # ana destek 13.10.2026'da bitti
    assert state["rhel-9"] == "supported"
    assert state["tomcat-9"] == "ending"


def test_normalised_matching_and_version_prefix(md):
    pol, h = md.lifecycle_policy, md.hierarchy
    assert norm("Microsoft Windows Server 2012 R2 Standard") == "microsoftwindowsserver2012r2standard"
    assert pol.classify(h, "cmdb_ci_win_server", {"os": "WindowsServer2012R2"}).id == "windows-server-2012-r2"
    assert pol.classify(h, "cmdb_ci_win_server", {"os": "Windows Server 2012 Datacenter"}).id == "windows-server-2012"
    assert pol.classify(h, "cmdb_ci_linux_server", {"os": "RedHatEnterpriseLinux", "os_version": "8.10"}).id == "rhel-8"
    assert pol.classify(h, "cmdb_ci_linux_server", {"os": "RedHatEnterpriseLinux", "os_version": "80"}) is None
    assert pol.classify(h, "cmdb_ci_db_mssql_instance", {"version": "15.0.4382.1"}).id == "sql-server-2019"
    assert pol.classify(h, "cmdb_ci_db_mssql_instance", {"version": "150"}) is None
    assert pol.classify(h, "cmdb_ci_ip_switch", {"os": "Windows Server 2012"}) is None  # sınıf dışı
    assert pol.classify(h, "cmdb_ci_win_server", {"os": "Windows Server 2025"}) is None  # katalogda yok


def test_contract_extension_and_hardware_model():
    pol = load_lifecycle({"warn_months": 6, "products": [
        {"id": "eski-os", "label": "Eski OS", "kind": "os", "match": [{"contains": "eski os"}],
         "support_end": "2026-01-01", "extended_until": "2028-06-30"},
        {"id": "kasa-g9", "label": "Kasa G9", "kind": "hardware", "match": [{"contains": "kasa g9"}],
         "support_end": "2027-03-01"}]})
    eski, kasa = pol.products
    assert eski.end == date(2028, 6, 30) and eski.state(TODAY, 6) == "supported"
    assert eski.to_json(TODAY, 6)["support_end"] == "2026-01-01"  # üreticinin tarihi yine görünür
    assert kasa.state(TODAY, 6) == "ending" and kasa.state(date(2027, 3, 2), 6) == "ended"


class _H:
    def __contains__(self, name):
        return name != "yok_sinif"

    def is_a(self, a, b):
        return a == b

    def descendants(self, n):
        return set()


@pytest.mark.parametrize(("row", "fragment"), [
    ({"id": "A b", "label": "x y", "kind": "os", "match": [{"contains": "ab"}], "support_end": "2030-01-01"}, "kimlik"),
    ({"id": "ok-1", "label": "x y", "kind": "cloud", "support_end": "2030-01-01"}, "tür"),
    ({"id": "ok-1", "label": "x y", "kind": "os", "match": [{}], "support_end": "2030-01-01"}, "sürüm öneki gerekli"),
    ({"id": "ok-1", "label": "x y", "kind": "os", "match": [{"contains": "ab", "regex": ".*"}],
      "support_end": "2030-01-01"}, "yalnız field"),
    ({"id": "ok-1", "label": "x y", "kind": "software", "classes": ["yok_sinif"], "match": [{"version_prefix": "1"}],
      "support_end": "2030-01-01"}, "bilinmeyen sınıf"),
    ({"id": "ok-1", "label": "x y", "kind": "software", "match": [{"version_prefix": "1.*"}],
      "support_end": "2030-01-01"}, "sürüm öneki"),
    ({"id": "ok-1", "label": "x y", "kind": "os", "match": [{"contains": "ab"}], "support_end": "31.12.2030"},
     "YYYY-AA-GG"),
    ({"id": "ok-1", "label": "x y", "kind": "os", "match": [{"contains": "ab"}], "support_end": "2030-01-01",
      "mainstream_end": "2031-01-01"}, "ana destek"),
    ({"id": "ok-1", "label": "x y", "kind": "os", "match": [{"contains": "ab"}], "support_end": "2030-01-01",
      "extended_until": "2029-01-01"}, "ek sözleşme"),
])
def test_validator_rejects_bad_rows(row, fragment):
    errs = validate_lifecycle({"products": [row]}, hierarchy=_H())
    assert any(fragment in e for e in errs), errs


def test_validator_rejects_shadowed_and_duplicate_rows():
    rows = [{"id": "genel", "label": "Genel", "kind": "os", "match": [{"contains": "windows server"}],
             "support_end": "2030-01-01"},
            {"id": "ozel", "label": "Özel", "kind": "os", "match": [{"contains": "windows server 2012"}],
             "support_end": "2023-10-10"},
            {"id": "ozel", "label": "Özel 2", "kind": "os", "match": [{"contains": "linux"}], "support_end": "2030-01-01"}]
    errs = validate_lifecycle({"products": rows})
    assert any("gölgeliyor" in e for e in errs) and any("iki kez" in e for e in errs)
    # Sürüm önekli genel satır gölgelemez (önek ayırır)
    ok = [{"id": "rhel-7", "label": "RHEL 7", "kind": "os", "match": [{"contains": "red hat", "version_prefix": "7"}],
           "support_end": "2024-06-30"},
          {"id": "rhel-8", "label": "RHEL 8", "kind": "os", "match": [{"contains": "red hat", "version_prefix": "8"}],
           "support_end": "2029-05-31"}]
    assert validate_lifecycle({"products": ok}) == []


def test_panel_edit_adds_contract_date_and_summaries(md):
    rows = [dict(r) for r in md.lifecycle["products"]]
    rows[0]["extended_until"] = "2029-12-31"
    out = apply_changes(md, [Change("set_policy", "lifecycle", "products", {"value": rows})])
    p = out.lifecycle_policy.products[0]
    assert p.end == date(2029, 12, 31) and p.state(TODAY, 12) == "extended"  # ek sözleşme: yalnız güvenlik desteği
    item = section_items("lifecycle", "products", rows)[0]
    assert item["label"] == "Windows Server 2012 R2" and "Kurumun ek sözleşmesiyle bitiş 31.12.2029" in item["text"]
    assert section_text("lifecycle", "warn_months", 12) == "12 ay"
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_policy", "lifecycle", "warn_months", {"value": 0})])
    assert any("warn_months" in e for e in exc.value.errors)


def test_quality_rule_plan_and_description(md):
    plan = compile_rule(md, "cmdb_ci", "", "lifecycle_risk", {"states": ["ended"], "kinds": ["os"]})
    assert plan.summary == "Yaşam sonu: desteği bitti (işletim sistemi)"
    assert plan.detail_sql and "::jsonb" in plan.detail_sql
    assert plan.match_params[-1] == [p.id for p in md.lifecycle_policy.in_states(["ended"], date.today())
                                     if p.kind == "os"]
    with pytest.raises(ValueError, match="Durumlar"):
        compile_rule(md, "cmdb_ci", "", "lifecycle_risk", {"states": ["supported"]})
    with pytest.raises(ValueError, match=r"bilinmeyen|olmayan parametre"):
        compile_rule(md, "cmdb_ci", "", "lifecycle_risk", {"regex": "x"})
    text = describe_details("lifecycle_risk", {"label": "Windows Server 2016", "state": "ending", "end": "2027-01-12",
                                               "vendor_end": "2027-01-12"})
    assert text == "Windows Server 2016: desteği bitiyor (12.01.2027)"
    text = describe_details("lifecycle_risk", {"label": "Eski OS", "state": "extended", "end": "2028-06-30",
                                               "vendor_end": "2026-01-01"})
    assert text == "Eski OS: yalnız güvenlik desteği var (30.06.2028 tarihine kadar) · kurumun ek sözleşmesiyle"
