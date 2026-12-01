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

__all__ = ["STATE_TR", "Confidence", "Outcome", "RedundancyPolicy", "chain", "confidence", "dependency_path",
           "method_text", "propagate", "recommendations", "simulate", "single_points", "summary_sentence",
           "validate_redundancy"]

STATE_TR = {"down": "Kesilir", "degraded": "Kapasite kaybıyla çalışır"}
_RANK = {None: 0, "degraded": 1, "down": 2}
_KEYS = {"version", "groups", "max_scenario_cis", "max_nodes", "max_depth", "spof_nodes", "stale_days"}
CONFIDENCE_TR = {"high": "Yüksek", "medium": "Orta", "low": "Düşük"}
#: Bağsız CI oranı bu değeri geçerse güvenilirlik düşüktür: sonucun büyük kısmı bilinmiyor
UNLINKED_LOW = 0.5


@dataclass(frozen=True)
class RedundancyPolicy:
    group_roots: Mapping[str, int] = field(default_factory=dict)   # sınıf → en az çalışan üye
    max_scenario_cis: int = 2000
    max_nodes: int = 5000
    max_depth: int = 10
    spof_nodes: int = 300
    stale_days: int = 30                  # bu süreden uzun süredir hiçbir kaynakta görülmeyen CI: ilişkisi bayat olabilir

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> RedundancyPolicy:
        if not doc:
            return cls()
        return cls(group_roots={str(g["class"]): int(g.get("min_up", 1)) for g in doc.get("groups") or ()},
                   max_scenario_cis=int(doc.get("max_scenario_cis", 2000)), max_nodes=int(doc.get("max_nodes", 5000)),
                   max_depth=int(doc.get("max_depth", 10)), spof_nodes=int(doc.get("spof_nodes", 300)),
                   stale_days=int(doc.get("stale_days", 30)))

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
                        ("spof_nodes", 1, 2000), ("stale_days", 1, 730)):
        v = doc.get(key)
        if v is not None and (not isinstance(v, int) or not lo <= v <= hi):
            err.append(f"{where}: {key} {lo}–{hi} olmalı")
    return err


@dataclass(frozen=True)
class Outcome:
    """Yayılımın sonucu ve gerekçesi. ``cause``: düğüm → durumunu belirleyen bağımlılık (zincir buradan kurulur);
    ``groups``: yedekli grup → (düşen üye, çalışabilecek üye, en az gereken)."""
    state: dict[str, str]
    cause: dict[str, str]
    groups: dict[str, tuple[int, int, int]]


def propagate(failed: Iterable[str], deps: Mapping[str, Iterable[str]], group_min: Mapping[str, int],
              members_total: Mapping[str, int]) -> Outcome:
    """Senaryonun yayılımı. ``deps``: CI → bağımlılıkları (yayılımda görülen); ``group_min``: yedekli grup → en az
    çalışan üye; ``members_total``: grup → çalışabilecek (emekli olmayan) bütün üyeleri. Senaryodaki CI'lar ``down``.

    Durum yalnız kötüleştiğinde kaydedilir; o anda durumu belirleyen bağımlılık (kesilen ya da kapasite kaybeden)
    gerekçe olarak saklanır. Durumlar geri dönmediği için gerekçe sonuna kadar geçerli kalır."""
    start = set(failed)
    state: dict[str, str] = dict.fromkeys(start, "down")
    cause: dict[str, str] = {}
    groups: dict[str, tuple[int, int, int]] = {}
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
        ds = sorted(dep_sets.get(node, set()))
        downs = [d for d in ds if state.get(d) == "down"]
        degraded = [d for d in ds if state.get(d) == "degraded"]
        if node in group_min:
            total = max(members_total.get(node, len(ds)), len(ds))
            groups[node] = (len(downs), total, group_min[node])
            new = "down" if total - len(downs) < group_min[node] else ("degraded" if downs or degraded else None)
            why = (downs or degraded or [None])[0]
        else:
            new = "down" if downs else ("degraded" if degraded else None)
            why = (downs if new == "down" else degraded or [None])[0]
        if _RANK[new] > _RANK[state.get(node)]:
            state[node] = new  # type: ignore[assignment]
            if why is not None:
                cause[node] = why
            queue.extend(dependents.get(node, ()))
    return Outcome(state, cause, groups)


def simulate(failed: Iterable[str], deps: Mapping[str, Iterable[str]], group_min: Mapping[str, int],
             members_total: Mapping[str, int]) -> dict[str, str]:
    """Yalnız durumlar: CI → ``down`` | ``degraded`` (``propagate``)."""
    return propagate(failed, deps, group_min, members_total).state


def chain(node: str, outcome: Outcome, failed: Iterable[str], *, limit: int = 15) -> list[str]:
    """Düğümün durumunun gerekçe zinciri: senaryodaki CI'dan düğüme (ilk öğe düşen CI, son öğe düğümün kendisi)."""
    start = set(failed)
    path, seen, cur = [node], {node}, node
    while cur not in start and cur in outcome.cause and len(path) < limit:
        cur = outcome.cause[cur]
        if cur in seen:
            break
        seen.add(cur)
        path.append(cur)
    return list(reversed(path))


def dependency_path(target: str, dependency: str, deps: Mapping[str, Iterable[str]], *, limit: int = 15) -> list[str]:
    """Hedeften bağımlılığa en kısa bağımlılık yolu (hedef → … → bağımlılık); yoksa boş liste."""
    prev: dict[str, str] = {}
    frontier, seen = [target], {target}
    while frontier and dependency not in seen:
        nxt = []
        for n in frontier:
            for d in sorted(deps.get(n, ())):
                if d not in seen:
                    seen.add(d)
                    prev[d] = n
                    nxt.append(d)
        frontier = nxt
    if dependency not in seen:
        return []
    path = [dependency]
    while path[-1] != target and len(path) < limit:
        path.append(prev[path[-1]])
    return list(reversed(path))


def method_text(max_depth: int) -> str:
    return (f"Bağımlılık ilişkileri etki yönünde yukarı doğru izlendi (en çok {max_depth} adım). Küme gibi yedekli "
            "gruplar en az gereken sayıda üye çalıştıkça kesilmez; öteki CI'lar bağımlılıklarından biri kesilince "
            "kesilir. Fiziksel bağlantı, sahiplik ve IP ilişkileri etki taşımaz; emekli CI'lar hesaba katılmaz.")


@dataclass(frozen=True)
class Confidence:
    level: str
    reasons: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        text = (f"Güvenilirlik {CONFIDENCE_TR[self.level].lower()}: " + " ".join(self.reasons) if self.reasons else
                "Güvenilirlik yüksek: senaryodaki CI'lar hizmetlere bağlı, veriler güncel, iş kritikliği girilmiş.")
        return {"level": self.level, "level_tr": CONFIDENCE_TR[self.level], "reasons": list(self.reasons), "text": text}


def confidence(*, failed_infra: int, unlinked: int, stale: int, stale_days: int, services: int, services_no_crit: int,
               redundancy_known: bool, services_down: int, truncated: bool) -> Confidence:
    """Sonucun ne kadar güvenilir olduğu ve nedenleri. Analiz CMDB ilişkileri kadar iyidir: hizmete bağlı olmayan CI,
    bayat veri, girilmemiş kritiklik ve modellenmemiş yedeklilik sonucu zayıflatır.

    ``failed_infra``: senaryodaki hizmet olmayan CI sayısı; ``unlinked``: bunlardan hiçbir hizmete ulaşmayanlar."""
    low: list[str] = []
    medium: list[str] = []
    if truncated:
        low.append("Yayılım sınıra ulaştı; bazı etkiler hesaplanmadı.")
    if unlinked:
        text = (f"Senaryodaki {failed_infra} CI'dan {unlinked} tanesi hiçbir hizmete bağlı değil; bunların etkisi "
                "hesaba katılamadı.")
        (low if failed_infra and unlinked / failed_infra >= UNLINKED_LOW else medium).append(text)
    if stale:
        medium.append(f"{stale} CI {stale_days} günden uzun süredir hiçbir kaynakta görülmedi; ilişkileri güncel "
                      "olmayabilir.")
    if services_no_crit:
        medium.append(f"Etkilenen {services} hizmetten {services_no_crit} tanesinin iş kritikliği girilmemiş; öncelik "
                      "sırası eksik.")
    if services_down and not redundancy_known:
        medium.append("Zincirde küme kaydı yok: yedeklilik CMDB'de modellenmemişse kesinti olduğundan büyük görünür.")
    level = "low" if low else ("medium" if medium else "high")
    return Confidence(level, tuple(low + medium))


def recommendations(*, services_down: int, services_degraded: int, support_groups: int, unlinked: int,
                    services_no_crit: int, redundancy_known: bool) -> list[str]:
    """Senaryodan çıkan kısa öneriler (yapılacak iş ve veri eksiği)."""
    out = []
    if services_down:
        out.append(f"Kesilecek {services_down} hizmetin sahiplerine ve destek gruplarına önceden haber verin"
                   + (f" ({support_groups} destek grubu)." if support_groups else "."))
    if services_degraded:
        out.append(f"Kapasite kaybıyla çalışacak {services_degraded} hizmette kalan üyelerin yükü taşıyıp "
                   "taşımayacağını doğrulayın.")
    if unlinked:
        out.append(f"Hiçbir hizmete bağlı olmayan {unlinked} CI'ın hizmet ilişkilerini tamamlayın; tamamlanmadan "
                   "etkileri bilinmez.")
    if services_no_crit:
        out.append(f"{services_no_crit} hizmetin iş kritikliğini girin; kesinti önceliği buna göre belirlenir.")
    if services_down and not redundancy_known:
        out.append("Kesilen hizmetlerin zincirinde küme varsa CMDB'ye işleyin (sunucu \"Kümesi\" küme); yoksa bu "
                   "hizmetler için yedeklilik değerlendirin.")
    if not out:
        out.append("Bu senaryo hiçbir hizmeti etkilemiyor; ek önlem gerekmiyor.")
    return out


def single_points(target: str, deps: Mapping[str, Iterable[str]], group_min: Mapping[str, int],
                  members_total: Mapping[str, int]) -> list[str]:
    """Hedefin bağımlılıkları arasından tek başına düşünce hedefi düşürenler (sıralı)."""
    candidates = sorted({d for ds in deps.values() for d in ds} - {target})
    return [c for c in candidates if propagate([c], deps, group_min, members_total).state.get(target) == "down"]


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
