"""CMDB karşılama sayfasının envanter özeti (C1.3b, F1-40). Saf modüldür.

On binlerce CI'ı tek listede göstermek yerine envanter tanıdık ailelere ayrılır: sunucular, sanal makineler, ağ
cihazları, veritabanları… Her CI, sınıf soyağacında ilk eşleşen ailenin içindedir (sıra önemlidir: veritabanı örneği
uygulama yazılımının alt sınıfıdır, önce veritabanına düşer). Aile listesi sözlükte olmayan sınıfları atlar; hiçbir
aileye girmeyen sınıf "Diğer"dedir. API (PostgreSQL sayımları) ve demo üreticisi aynı işlevi kullanır.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["FAMILIES", "OTHER", "Family", "family_of", "group_counts"]


@dataclass(frozen=True)
class Family:
    id: str
    label: str
    roots: tuple[str, ...]


#: Sıralı aileler: CI ilk eşleşen ailenin içindedir (ServiceNow sınıf adları)
FAMILIES: tuple[Family, ...] = (
    Family("sunucu", "Sunucular", ("cmdb_ci_server",)),
    Family("sanal", "Sanal makineler", ("cmdb_ci_vm_instance",)),
    Family("bilgisayar", "Bilgisayarlar", ("cmdb_ci_computer",)),
    Family("ag", "Ağ cihazları", ("cmdb_ci_netgear",)),
    Family("depolama", "Depolama", ("cmdb_ci_storage_device", "cmdb_ci_storage_volume", "cmdb_ci_datastore")),
    Family("veritabani", "Veritabanları", ("cmdb_ci_db_instance", "cmdb_ci_database")),
    Family("yazilim", "Uygulama yazılımları", ("cmdb_ci_appl",)),
    Family("is-uygulamasi", "İş uygulamaları", ("cmdb_ci_business_app",)),
    Family("hizmet", "Hizmetler", ("cmdb_ci_service",)),
    Family("konteyner", "Konteyner ve Kubernetes", ("cmdb_ci_kubernetes_cluster", "cmdb_ci_kubernetes_component",
                                                    "cmdb_ci_oslv_container")),
    Family("kume", "Kümeler", ("cmdb_ci_cluster", "cmdb_ci_cluster_node", "cmdb_ci_host_cluster")),
    Family("adresleme", "Ağ ve adresleme", ("cmdb_ci_ip_network", "cmdb_ci_vlan", "cmdb_ci_ip_address",
                                            "cmdb_ci_dns_name", "cmdb_ci_network_adapter")),
)
OTHER = Family("diger", "Diğer", ())


def family_of(cls: str, ancestors: Iterable[str]) -> Family:
    """Sınıfın ailesi: sınıfın kendisi ya da atalarından biri ailenin köklerindeyse (ilk eşleşen)."""
    lineage = {cls, *ancestors}
    for fam in FAMILIES:
        if lineage.intersection(fam.roots):
            return fam
    return OTHER


def group_counts(counts: Mapping[str, int], ancestors_of: Any, labels: Mapping[str, str]) -> list[dict[str, Any]]:
    """Sınıf → sayı eşlemesini ailelere toplar. ``ancestors_of(sınıf)`` soyağacını verir. Boş aile atlanır; aileler
    ve içlerindeki sınıflar büyükten küçüğe sıralanır ("Diğer" en sonda)."""
    out: dict[str, dict[str, Any]] = {}
    for cls, n in counts.items():
        if not n:
            continue
        fam = family_of(cls, ancestors_of(cls))
        item = out.setdefault(fam.id, {"id": fam.id, "label": fam.label, "roots": list(fam.roots), "count": 0,
                                        "classes": []})
        item["count"] += n
        item["classes"].append({"name": cls, "label": labels.get(cls, cls), "count": n})
    for item in out.values():
        item["classes"].sort(key=lambda c: (-c["count"], c["label"].casefold()))
    return sorted(out.values(), key=lambda f: (f["id"] == OTHER.id, -f["count"], f["label"]))
