"""CMDB karşılama sayfasının aile özeti (C1.3b, F1-40)."""
from __future__ import annotations

from pathlib import Path

from evren_core.cmdb_overview import FAMILIES, OTHER, family_of, group_counts
from evren_core.metadata import load_metadata

MD = load_metadata(Path(__file__).resolve().parents[3] / "metadata")


def test_every_family_root_exists_in_the_dictionary():
    for fam in FAMILIES:
        for root in fam.roots:
            assert root in MD.hierarchy, root


def test_first_matching_family_wins_by_lineage():
    anc = MD.hierarchy.ancestors
    assert family_of("cmdb_ci_linux_server", anc("cmdb_ci_linux_server")).id == "sunucu"
    assert family_of("cmdb_ci_computer", anc("cmdb_ci_computer")).id == "bilgisayar"
    assert family_of("cmdb_ci_db_ora_instance", anc("cmdb_ci_db_ora_instance")).id == "veritabani"  # appl altı
    assert family_of("cmdb_ci_app_server_tomcat", anc("cmdb_ci_app_server_tomcat")).id == "yazilim"
    assert family_of("cmdb_ci_kubernetes_cluster", anc("cmdb_ci_kubernetes_cluster")).id == "konteyner"  # küme altı
    assert family_of("cmdb_ci_win_cluster", anc("cmdb_ci_win_cluster")).id == "kume"
    assert family_of("cmdb_ci_rack", anc("cmdb_ci_rack")) is OTHER


def test_group_counts_orders_families_and_classes():
    labels = {c["name"]: c["label_tr"] for c in MD.classes}
    out = group_counts({"cmdb_ci_linux_server": 5, "cmdb_ci_win_server": 7, "cmdb_ci_rack": 9, "cmdb_ci_ip_switch": 2,
                        "cmdb_ci_vlan": 0}, MD.hierarchy.ancestors, labels)
    assert [f["id"] for f in out] == ["sunucu", "ag", "diger"]           # "Diğer" büyük olsa da en sonda
    assert out[0]["count"] == 12 and [c["name"] for c in out[0]["classes"]] == ["cmdb_ci_win_server", "cmdb_ci_linux_server"]
    assert out[0]["label"] == "Sunucular" and out[0]["roots"] == ["cmdb_ci_server"]
