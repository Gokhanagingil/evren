"""Lisans yönetimi (Z1.6, F3-11, ADR-0071): katalog doğrulaması, eşleme, kullanım ölçütleri, uyum durumları."""
from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import pytest

from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.licensing import (
    Usage,
    compliance,
    entitlement_active,
    load_licensing,
    match_sql,
    norm,
    usage,
    validate_licensing,
)
from evren_core.metadata import load_metadata
from evren_core.policy_edit import section_items

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_seed_catalog_is_valid_and_matches_by_all_texts(md):
    assert validate_licensing(md.licensing, hierarchy=md.hierarchy) == []
    pol, h = md.licensing_policy, md.hierarchy
    dc, std, sql = pol.product("windows-server-datacenter"), pol.product("windows-server-standard"), pol.product("sql-server")
    assert dc.matches(h, "cmdb_ci_win_server", "Microsoft Windows Server 2019 Datacenter")
    assert dc.matches(h, "cmdb_ci_esx_server", "WindowsServer2022 DATACENTER")  # bilgisayar sınıfı altında
    assert not dc.matches(h, "cmdb_ci_win_server", "Microsoft Windows Server 2019 Standard")
    assert std.matches(h, "cmdb_ci_win_server", "Windows Server 2016 Standard Edition")
    assert not std.matches(h, "cmdb_ci_appl", "Windows Server Standard")  # sınıf dışı
    assert sql.matches(h, "cmdb_ci_db_mssql_instance", "MSSQLSERVER") and not sql.matches(h, "cmdb_ci_db_ora_instance", "x")
    assert pol.product("microsoft-365").measurable is False and pol.expiry_warn_days == 90


def test_match_sql_uses_dictionary_field_and_parameters(md):
    pol = md.licensing_policy
    cond, params = match_sql(md, pol.product("windows-server-datacenter"), "c")
    assert "c.class_attributes->>'os'" in cond and cond.count("LIKE %s") == 2
    assert params[1:] == ["%windowsserver%", "%datacenter%"] and "cmdb_ci_win_server" in params[0]
    cond, params = match_sql(md, pol.product("sql-server"), "ci")
    assert "LIKE" not in cond and params == [["cmdb_ci_db_mssql_instance"]]
    assert norm("Red Hat Enterprise Linux 9.4") == "redhatenterpriselinux94"


ROWS = [  # (ci, taşıyan bilgisayar, çekirdek, host, host çekirdeği)
    ("g1", "g1", 4, "esx1", 32),
    ("g2", "g2", 4, "esx1", 32),
    ("p1", "p1", 16, "p1", 16),
    ("sql1", "s1", 8, "s1", 8),
    ("sql2", "s1", 8, "s1", 8),   # aynı sunucuda ikinci örnek: çekirdek bir kez
    ("g3", "g3", None, "esx2", None),
]


@pytest.mark.parametrize(("metric", "value", "unknown"), [
    ("installation", 6, 0), ("core", 4 + 4 + 16 + 8, 1), ("host", 4, 0), ("host_core", 32 + 16 + 8, 1),
    ("user", 0, 0)])
def test_usage_metrics_count_each_computer_and_host_once(metric, value, unknown):
    u = usage(ROWS, metric)
    assert (u.value, u.unknown, u.cis, u.hosts) == (value, unknown, 6, 4)


def test_compliance_statuses(md):
    pol = md.licensing_policy
    dc, m365 = pol.product("windows-server-datacenter"), pol.product("microsoft-365")
    over = compliance(dc, 40, Usage(56, 1, 6, 4), collection_complete=False)
    assert (over.status, over.delta, over.status_tr) == ("over", -16, "Aşım")  # bilinen kullanım bile aşıyor: kesin
    assert compliance(dc, 0, Usage(8, 0, 1, 1), collection_complete=True).status == "unlicensed"
    unsure = compliance(dc, 64, Usage(56, 1, 6, 4), collection_complete=True)
    assert unsure.status == "inconclusive" and "çekirdek sayısı yok" in unsure.reasons[0]
    partial = compliance(dc, 64, Usage(56, 0, 6, 4), collection_complete=False)
    assert partial.status == "inconclusive" and "Keşif" in partial.reasons[0]
    ok = compliance(dc, 64, Usage(56, 0, 6, 4), collection_complete=True)
    assert (ok.status, ok.delta) == ("ok", 8)
    assert compliance(dc, 0, Usage(0, 0, 0, 0), collection_complete=True).status == "unused"
    nm = compliance(m365, 500, Usage(0, 0, 0, 0), collection_complete=True)
    assert nm.status == "not_measurable" and nm.rights == 500 and "sayılamaz" in nm.reasons[0]


def test_entitlement_active_window():
    t = date(2026, 12, 1)
    assert entitlement_active(None, None, "active", t)
    assert not entitlement_active(date(2027, 1, 1), None, "active", t)
    assert not entitlement_active(None, date(2026, 11, 30), "active", t)
    assert entitlement_active(date(2026, 12, 1), date(2026, 12, 1), "active", t)
    assert not entitlement_active(None, None, "retired", t)


@pytest.mark.parametrize(("mutate", "fragment"), [
    (lambda d: d["products"][0].update(id="Büyük"), "kimlik"),
    (lambda d: d["products"][0].update(metric="cpu"), "ölçüt"),
    (lambda d: d["products"][0].update(kind="donanim"), "tür"),
    (lambda d: d["products"][0].update(contains=[]), "en az bir aranan metin"),
    (lambda d: d["products"][0].update(contains=["a"]), "2–80"),
    (lambda d: d["products"][3].update(classes=["cmdb_ci_win_server"]), "uygun değil"),
    (lambda d: d["products"][3].update(classes=["yok_sinif"]), "bilinmeyen sınıf"),
    (lambda d: d["products"].append(dict(d["products"][0])), "iki kez"),
    (lambda d: d.update(expiry_warn_days=1), "expiry_warn_days"),
    (lambda d: d.update(fiyat=1), "bilinmeyen anahtar"),
])
def test_validator_rejects_bad_catalog(md, mutate, fragment):
    doc = copy.deepcopy(md.licensing)
    mutate(doc)
    errs = validate_licensing(doc, hierarchy=md.hierarchy)
    assert any(fragment in e for e in errs), errs


def test_panel_edit_changes_metric_and_summary(md):
    rows = [dict(r) for r in md.licensing["products"]]
    rows[1]["metric"] = "installation"
    out = apply_changes(md, [Change("set_policy", "licensing", "products", {"value": rows})])
    assert out.licensing_policy.product("windows-server-standard").metric == "installation"
    item = section_items("licensing", "products", rows)[1]
    assert item["label"] == "Windows Server Standard" and "Ölçüt Kurulum" in item["text"]
    with pytest.raises(ChangeError):
        apply_changes(md, [Change("set_policy", "licensing", "expiry_warn_days", {"value": 0})])
    assert load_licensing(None).products == ()
