""""Ya şöyle olursa?" (Z1.2, F3-08, ADR-0066): kesinti senaryosunun yayılımı ve tek hata noktaları. Saf mantık, G/Ç yok.

Yayılım bağımlılık yönünde yukarı doğrudur (ilişki tiplerinin etki yönü, ADR-0030):

* **Sıradan CI** bağımlılıklarından biri düşerse düşer; biri kapasite kaybıyla çalışıyorsa o da kapasite kaybıyla çalışır.
  Bu, tek yol varsayımıdır: CMDB'de yedeklilik kayıtlı değilse her bağımlılık zorunlu sayılır.
* **Yedekli grup** (küme; ``metadata/redundancy.yaml``) bağımlı olduğu üyelerden en az ``min_up`` tanesi çalıştıkça çalışır.
  Daha azı kalırsa düşer; bir kısmı düşerse kapasite kaybıyla çalışır.

Durumlar yalnız kötüleşir (``degraded`` → ``down``), bu yüzden döngülü grafta da sabit noktaya ulaşılır.

**Tek hata noktası:** bir hizmetin bağımlılıklarından, tek başına düştüğünde hizmeti düşüren CI'lar. Hizmetin altında hiç
yedekli grup yoksa sonuç "yedeksiz" değil, "yedeklilik bilgisi yok" diye söylenir: CMDB yedekliliği modellemiyor olabilir.
Kullanıcı sayısı CMDB'de olmadığı için tahmin edilmez.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["STATE_TR", "RedundancyPolicy", "simulate", "single_points", "summary_sentence", "validate_redundancy"]

STATE_TR = {"down": "Kesilir", "degraded": "Kapasite kaybıyla çalışır"}
_RANK = {None: 0, "degraded": 1, "down": 2}
_KEYS = {"version", "groups", "max_scenario_cis", "max_nodes", "max_depth", "spof_nodes"}


@dataclass(frozen=True)
class RedundancyPolicy:
    group_roots: Mapping[str, int] = field(default_factory=dict)   # sınıf → en az çalışan üye
    max_scenario_cis: int = 2000
    max_nodes: int = 5000
    max_depth: int = 10
    spof_nodes: int = 300

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> RedundancyPolicy:
        if not doc:
            return cls()
        return cls(group_roots={str(g["class"]): int(g.get("min_up", 1)) for g in doc.get("groups") or ()},
                   max_scenario_cis=int(doc.get("max_scenario_cis", 2000)), max_nodes=int(doc.get("max_nodes", 5000)),
                   max_depth=int(doc.get("max_depth", 10)), spof_nodes=int(doc.get("spof_nodes", 300)))

    def group_classes(self, hierarchy: Any) -> dict[str, int]:
        """Grup sınıfları alt sınıflarıyla; bir sınıf iki köke düşerse daha sıkı (büyük) ``min_up``."""
        out: dict[str, int] = {}
        for root, k in self.group_roots.items():
            if root not in hierarchy:
                continue
            for c in hierarchy.descendants(root) | {root}:
                out[c] = max(out.get(c, 0), k)
        return out


def validate_redundancy(doc: Mapping[str, Any] | None, *, hierarchy: Any) -> list[str]:
    if not doc:
        return []
    where = "redundancy.yaml"
    err: list[str] = []
    if set(doc) - _KEYS:
        err.append(f"{where}: bilinmeyen anahtar {sorted(set(doc) - _KEYS)}")
    if doc.get("version") != 1:
        err.append(f"{where}: version 1 olmalı")
    for i, g in enumerate(doc.get("groups") or (), 1):
        if g.get("class") not in hierarchy:
            err.append(f"{where}: groups[{i}] sınıfı sözlükte yok")
        if not isinstance(g.get("min_up", 1), int) or not 1 <= g.get("min_up", 1) <= 100:
            err.append(f"{where}: groups[{i}].min_up 1–100 olmalı")
    for key, lo, hi in (("max_scenario_cis", 1, 20000), ("max_nodes", 10, 50000), ("max_depth", 1, 20),
                        ("spof_nodes", 1, 2000)):
        v = doc.get(key)
        if v is not None and (not isinstance(v, int) or not lo <= v <= hi):
            err.append(f"{where}: {key} {lo}–{hi} olmalı")
    return err


def simulate(failed: Iterable[str], deps: Mapping[str, Iterable[str]], group_min: Mapping[str, int],
             members_total: Mapping[str, int]) -> dict[str, str]:
    """Senaryonun yayılımı. ``deps``: CI → bağımlılıkları (yayılımda görülen); ``group_min``: yedekli grup → en az
    çalışan üye; ``members_total``: grup → çalışabilecek (emekli olmayan) bütün üyeleri. Dönüş: CI → ``down`` |
    ``degraded``; senaryodaki CI'lar ``down``."""
    start = set(failed)
    state: dict[str, str] = dict.fromkeys(start, "down")
    dep_sets = {n: set(ds) for n, ds in deps.items()}
    dependents: dict[str, set[str]] = {}
    for node, ds in dep_sets.items():
        for d in ds:
            dependents.setdefault(d, set()).add(node)
    # İş listesi: yalnız durumu değişen düğümün bağımlıları yeniden değerlendirilir (her düğüm en çok iki kez kötüleşir)
    queue = [n for d in start for n in dependents.get(d, ())]
    while queue:
        node = queue.pop()
        if node in start:
            continue
        ds = dep_sets.get(node, set())
        down = sum(1 for d in ds if state.get(d) == "down")
        degraded = any(state.get(d) == "degraded" for d in ds)
        if node in group_min:
            total = max(members_total.get(node, len(ds)), len(ds))
            new = "down" if total - down < group_min[node] else ("degraded" if down or degraded else None)
        else:
            new = "down" if down else ("degraded" if degraded else None)
        if _RANK[new] > _RANK[state.get(node)]:
            state[node] = new  # type: ignore[assignment]
            queue.extend(dependents.get(node, ()))
    return state


def single_points(target: str, deps: Mapping[str, Iterable[str]], group_min: Mapping[str, int],
                  members_total: Mapping[str, int]) -> list[str]:
    """Hedefin bağımlılıkları arasından tek başına düşünce hedefi düşürenler (sıralı)."""
    candidates = sorted({d for ds in deps.values() for d in ds} - {target})
    return [c for c in candidates if simulate([c], deps, group_min, members_total).get(target) == "down"]


def summary_sentence(*, failed: int, down: int, degraded: int, production_down: int, top: str | None,
                     top_criticality: str | None, hidden: int, unlinked: int, truncated: bool) -> str:
    if down or degraded:
        parts = []
        if down:
            parts.append(f"{down} hizmet kesilir" + (f" ({production_down} tanesi üretimde)" if production_down else ""))
        if degraded:
            parts.append(f"{degraded} hizmet kapasite kaybıyla çalışır (yedekli grupta üye kalıyor)")
        text = f"Senaryoda {failed} CI düşüyor: " + ", ".join(parts) + "."
        if top:
            text += f" En kritik kesilen hizmet: {top}" + (f" (iş kritikliği {top_criticality})." if top_criticality else ".")
    else:
        text = f"Senaryoda {failed} CI düşüyor; hiçbir hizmet etkilenmiyor."
    if unlinked:
        text += f" {unlinked} CI hiçbir hizmete bağlı değil; etkileri bilinmiyor."
    if hidden:
        text += f" {hidden} etkilenen CI görme yetkiniz dışında; adları gösterilmez, sayılara dahildir."
    if truncated:
        text += " Yayılım sınıra ulaştı; sonuç eksik olabilir."
    return text
