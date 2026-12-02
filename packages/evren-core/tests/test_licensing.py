"""Lisans yönetimi (Z1.6, F3-11, ADR-0071): katalog doğrulaması, eşleme, kullanım ölçütleri, uyum durumları."""
from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import pytest

from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.licensing import (
    Usage,
    allocation_status,
    allocation_text,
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


def test_grc_notes_compare_codes_with_grc_records():
    from evren_core.licensing import grc_notes
    t = date(2026, 12, 1)
    sup = {"TED-1": {"name": "A", "status": "active"}, "TED-2": {"name": "B", "status": "terminated"}}
    con = {"SOZ-1": {"supplier": "TED-1", "title": "S", "end_date": date(2027, 6, 30), "status": "active"},
           "SOZ-2": {"supplier": "TED-2", "title": "E", "end_date": date(2026, 1, 31), "status": "expired"}}
    ent = {"supplier": "TED-1", "contract": "SOZ-1", "end_date": date(2027, 1, 1), "state": "active"}
    assert grc_notes(ent, sup, con, t) == []
    assert grc_notes(ent, {}, {}, t) == []  # GRC bağlı değil: denetim yok
    assert "yok" in grc_notes({**ent, "supplier": "TED-9"}, sup, con, t)[0]
    assert "başka bir tedarikçiye" in grc_notes({**ent, "contract": "SOZ-2"}, sup, con, t)[0]
    late = grc_notes({**ent, "end_date": date(2028, 1, 1)}, sup, con, t)
    assert "sözleşmenin bitişinden" in late[0]
    old = grc_notes({"supplier": "TED-2", "contract": "SOZ-2", "end_date": None, "state": "active"}, sup, con, t)
    assert any("ilişkisi bitmiş" in n for n in old) and any("süresi dolmuş" in n for n in old)
    assert grc_notes({"supplier": "TED-1", "contract": None, "state": "active"}, sup, con, t) == ["Sözleşme kodu girilmemiş."]


@pytest.mark.parametrize(("tasks", "fragment"), [
    ({"enabled": "evet"}, "tasks.enabled"), ({"group": "x"}, "tasks.group"), ({"due_days": 0}, "tasks.due_days"),
    ({"kanal": "x"}, "tasks yalnız")])
def test_validator_rejects_bad_task_settings(md, tasks, fragment):
    doc = {**copy.deepcopy(md.licensing), "tasks": tasks}
    assert any(fragment in e for e in validate_licensing(doc, hierarchy=md.hierarchy))


def test_grc_client_reads_suppliers_and_contracts_with_codes():
    from evren_core.grc import GrcClient, GrcSimulator
    sim = GrcSimulator()
    sim.suppliers.append({"id": 77, "code": "geçersiz kod", "name": "Atlanır"})
    sim.contracts.append({"id": 78, "code": "SOZ-0078", "supplier_id": 999, "title": "Tedarikçisi bilinmeyen",
                          "end_date": "2027-02-30", "notice_days": -5})
    client = GrcClient("https://grc.ornek.test", key=sim.api_key, transport=sim)
    client._PAGE = 2  # sayfalama da sınansın
    sups, cons = client.reference()
    assert [s["code"] for s in sups] == ["TED-0012", "TED-0027", "TED-0040"]
    by = {c["code"]: c for c in cons}
    assert by["SOZ-0034"]["supplier"] == "TED-0012" and by["SOZ-0034"]["end_date"] == "2027-12-31"
    assert by["SOZ-0078"] == {"code": "SOZ-0078", "supplier": None, "title": "Tedarikçisi bilinmeyen",
                              "start_date": None, "end_date": None, "notice_days": None, "status": None}


def test_allocation_status_counts_gaps_only_when_the_product_is_allocated():
    """C1.5b (ADR-0086): atama yapılmamış ürün izlenmez; yapılmışsa atamasız kullanan, kullanmayan atama, etkin olmayan
    hakka ya da emekli CI'a atama ve hakkı aşan atama ayrı sayılır."""
    pol = load_licensing({"products": [{"id": "sqlx", "label": "SQL X", "kind": "software",
                                        "classes": ["cmdb_ci_appl"], "contains": ["sqlx"], "metric": "core"}]})
    p = pol.products[0]
    ents = [{"sys_id": "e1", "number": "LIS1", "purchased_rights": 10}]
    assert allocation_status(p, ents, [], ["s1", "s2"])["tracked"] is False
    assert allocation_text(allocation_status(p, ents, [], ["s1"])) == []

    def a(ci, qty, lic="e1", retired=False):
        return {"product": "sqlx", "licensed_by": lic, "allocated_to": ci, "quantity": qty, "ci_retired": retired}
    st = allocation_status(p, ents, [a("s1", 8), a("s9", 4), a("s7", 2, lic="eski"), a("s8", 1, retired=True)],
                           ["s1", "s2", "s2"])
    assert (st["allocated"], st["devices"], st["unallocated"], st["not_using"], st["stale"]) == (12, 2, 1, 1, 2)
    assert st["over"] == [{"number": "LIS1", "allocated": 12, "rights": 10}]
    text = allocation_text(st)
    assert text[0] == "1 bilgisayar ürünü kullanıyor ama hak ataması yok."
    assert "geri alınabilir" in text[1] and "LIS1: atanan 12, hak 10." in text
