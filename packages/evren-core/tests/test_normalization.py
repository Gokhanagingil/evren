"""Normalleştirme (C1.4, F1-35, ADR-0085): işletim sistemi kataloğu (üç kademe, sürüm türü, çelişki), SQL ile aynı
anlam, doğrulama, üretici adının şirket kaydına çözülmesi."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.metadata import load_metadata, validate
from evren_core.normalization import company_key, load_normalization, os_classify_sql, resolve_company, validate_normalization
from evren_core.policy_edit import POLICIES, apply_policy

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _doc(**extra):
    base = {"operating_systems": [
        {"id": "rhel-9", "label": "RHEL 9", "publisher": "Red Hat", "family": "RHEL", "version": "9",
         "match": [{"contains": "red hat enterprise linux 9"}, {"contains": "red hat enterprise linux", "version_prefix": "9"}]},
        {"id": "rhel-8", "label": "RHEL 8", "publisher": "Red Hat", "family": "RHEL", "version": "8",
         "match": [{"contains": "red hat enterprise linux 8"}, {"contains": "red hat enterprise linux", "version_prefix": "8"}]},
        {"id": "rhel", "label": "RHEL (sürüm belirsiz)", "publisher": "Red Hat", "family": "RHEL",
         "match": [{"contains": "red hat enterprise linux"}]}]}
    return {**base, **extra}


def test_three_tiers_name_beats_version_and_family_is_last():
    pol = load_normalization(_doc())
    assert pol.classify_os("Red Hat Enterprise Linux 8.6", "9.2").id == "rhel-8"          # ad kazanır
    assert pol.version_conflict("Red Hat Enterprise Linux 8.6", "9.2").id == "rhel-9"     # çelişki işaretlenir
    assert pol.classify_os("RedHatEnterpriseLinux", "9.4").id == "rhel-9"                 # adda sürüm yok: sürüm alanı
    assert pol.classify_os("Red Hat Enterprise Linux", None).id == "rhel"                  # yalnız aile
    assert pol.classify_os("Red Hat Enterprise Linux", "90.1").id == "rhel"                # önek "9" ≠ "90"
    assert pol.classify_os("CentOS", "7") is None and pol.classify_os("", "") is None
    assert pol.version_conflict("RedHatEnterpriseLinux", "9.4") is None


def test_repository_catalog_editions_and_known_values(md):
    pol = md.normalization_policy
    e = pol.classify_os("Microsoft Windows Server 2012 R2 Standard", "6.3.9600")
    assert e.id == "windows-server-2012-r2" and e.lifecycle == "windows-server-2012-r2"
    assert pol.edition_of(e, "Microsoft Windows Server 2012 R2 Standard") == "Standard"
    assert pol.classify_os("WindowsServer2022").id == "windows-server-2022"
    assert pol.classify_os("Microsoft Windows 11 Enterprise").id == "windows-11"
    assert pol.edition_of(pol.classify_os("Microsoft Windows 11 Enterprise"), "Microsoft Windows 11 Enterprise") == "Enterprise"
    # "Enterprise" Red Hat'in adında geçer ama Red Hat ailesinde sürüm türü tanımlı değil
    assert pol.edition_of(pol.classify_os("Red Hat Enterprise Linux 9.4"), "Red Hat Enterprise Linux 9.4") is None
    assert pol.classify_os("Ubuntu", "22.04.3").id == "ubuntu-22-04"
    assert pol.classify_os("VMware ESXi", "8.0.2").type == "hypervisor"
    assert not validate(md).errors


def test_sql_matches_python(md):
    import psycopg  # noqa: F401  (yalnız SQL metnini derleriz; bağlantı gerekmez)
    pol = md.normalization_policy
    sql, params = os_classify_sql(md, pol, "c")
    assert sql.startswith("(CASE WHEN NOT (c.sys_class_name = ANY(%s))") and params[0][0].startswith("cmdb_ci")
    # Kademe sırası: bütün 1. kademe koşulları 2. kademeden önce
    ids = [p for p in params[1:] if isinstance(p, str) and not p.startswith("%") and not p.endswith(".%")]
    first_version_tier = next(i for i, p in enumerate(params) if isinstance(p, str) and p.endswith(".%"))
    assert params.index("%windowsserver2022%") < first_version_tier
    assert "rhel" in ids and ids.index("rhel") > ids.index("rhel-9")
    assert os_classify_sql(md, load_normalization({}), "c") == ("NULL::text", [])


def test_validation_messages():
    bad = _doc(editions={"Yok": ["Standard"]}, manufacturers=[{"alias": "HPE", "name": "Hewlett Packard Enterprise"},
                                                              {"alias": "hpe", "name": "HP"},
                                                              {"alias": "Dell Inc.", "name": "Dell"}])
    bad["operating_systems"].insert(0, {"id": "genel", "label": "Genel", "publisher": "X", "family": "RHEL", "version": "x",
                                        "match": [{"contains": "red hat enterprise linux"}]})
    bad["operating_systems"].append({"id": "rhel", "label": "x", "publisher": "Red Hat", "family": "RHEL",
                                     "match": [{"contains": "rhel", "version_prefix": "9"}], "lifecycle": "yok"})
    errs = validate_normalization(bad, lifecycle_ids=["rhel-9"])
    text = " | ".join(errs)
    assert "gölgeliyor" in text and "iki kez kullanılmış" in text and "aile satırında" in text
    assert "yaşam sonu kataloğunda böyle bir ürün yok: yok" in text and "böyle bir aile yok: Yok" in text
    assert "iki kez tanımlanmış" in text and "takma ad şirketin adıyla aynı" in text
    assert validate_normalization(_doc(), lifecycle_ids=[]) == []


def test_company_key_and_resolution():
    assert company_key("VMware, Inc.") == company_key("VMware") == "vmware"
    assert company_key("Dell Inc.") == "dell" and company_key("Türk Telekom A.Ş.") == "turktelekom"
    assert company_key("Inc") == "inc"                                   # yalnız ek: atılmaz
    pol = load_normalization({"manufacturers": [{"alias": "HPE", "name": "Hewlett Packard Enterprise"}]})
    companies = {"hewlettpackardenterprise": [("a" * 32, True)], "vmware": [("b" * 32, False)],
                 "hp": [("c" * 32, True), ("d" * 32, True)], "dell": [("e" * 32, False), ("f" * 32, True)]}
    assert resolve_company("HPE", pol, companies) == ("a" * 32, "")
    assert resolve_company("VMware, Inc.", pol, companies) == ("b" * 32, "")   # üretici işareti yoksa da tek kayıt
    assert resolve_company("Dell Inc.", pol, companies) == ("f" * 32, "")      # üretici işaretli olan seçilir
    sid, why = resolve_company("HP", pol, companies)
    assert sid is None and "birden çok" in why
    sid, why = resolve_company("Lenovo", pol, companies)
    assert sid is None and "Normalleştirme" in why


def test_policy_panel_round_trip(md):
    import copy
    spec = POLICIES["normalization"]
    assert spec.attribute == "normalization" and set(spec.form) == {"operating_systems", "manufacturers"}
    m = copy.deepcopy(md)
    rows = [{"alias": "Lenovo Group", "name": "Lenovo"}, *md.normalization["manufacturers"]]
    apply_policy(m, "normalization", "manufacturers", {"value": rows})
    assert m.normalization_policy.manufacturer_name("LENOVO GROUP") == "Lenovo"
    with pytest.raises(ValueError):
        apply_policy(m, "normalization", "manufacturers", {"value": [{"alias": "x", "name": "x"}]})
