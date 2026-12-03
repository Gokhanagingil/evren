"""Aday dizini: bir kaynak kaydının karşılaştırılacağı CI'ları hızla bulur (blocking).

``CandidateIndex`` bir protokoldür. Testler ve küçük partiler için bellek içi
uygulama burada; üretim uygulaması aynı arayüzü PostgreSQL (kesin anahtarlar)
ve OpenSearch (bulanık ad araması) üzerinde gerçekleştirir.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from .model import IdentityKeys

__all__ = ["CandidateIndex", "CandidateProfile", "InMemoryCandidateIndex"]


@dataclass(frozen=True)
class CandidateProfile:
    ci_sys_id: str
    class_name: str
    family: str | None
    keys: IdentityKeys
    #: CI'ın müşterisi (T1.3, ADR-0102): şirketi müşteri bayraklıysa kanonik şirketin sys_id'si; yoksa ``None``
    customer: str | None = None


class CandidateIndex(Protocol):
    def lookup(self, key_type: str, value: str, family: str | None) -> set[str]: ...

    def profile(self, ci_sys_id: str) -> CandidateProfile: ...

    def profiles(self, ci_sys_ids: Iterable[str]) -> dict[str, CandidateProfile]:
        """Birden çok adayın profili tek seferde (bulanık eşleştirmede ~50 aday; kayıt başına tek sorgu)."""
        ...

    def blocking_candidates(self, keys: IdentityKeys, family: str | None, limit: int = 50) -> set[str]: ...

    def upsert(self, profile: CandidateProfile) -> None: ...


class InMemoryCandidateIndex:
    def __init__(self) -> None:
        self._profiles: dict[str, CandidateProfile] = {}
        self._postings: dict[tuple[str, str | None, str], set[str]] = defaultdict(set)
        self._prefix: dict[tuple[str | None, str], set[str]] = defaultdict(set)

    def __len__(self) -> int:
        return len(self._profiles)

    def upsert(self, profile: CandidateProfile) -> None:
        existing = self._profiles.get(profile.ci_sys_id)
        keys = existing.keys.merged(profile.keys) if existing else profile.keys
        customer = profile.customer if profile.customer is not None else (existing.customer if existing else None)
        merged = CandidateProfile(profile.ci_sys_id, profile.class_name, profile.family, keys, customer)
        self._profiles[profile.ci_sys_id] = merged
        for key_type, values in keys.by_type().items():
            for value in values:
                self._postings[(key_type, merged.family, value)].add(merged.ci_sys_id)
        for compact in keys.compacts:
            self._prefix[(merged.family, compact[:4])].add(merged.ci_sys_id)

    def lookup(self, key_type: str, value: str, family: str | None) -> set[str]:
        return set(self._postings.get((key_type, family, value), ()))

    def profile(self, ci_sys_id: str) -> CandidateProfile:
        return self._profiles[ci_sys_id]

    def profiles(self, ci_sys_ids: Iterable[str]) -> dict[str, CandidateProfile]:
        return {c: self._profiles[c] for c in ci_sys_ids if c in self._profiles}

    def blocking_candidates(self, keys: IdentityKeys, family: str | None, limit: int = 50) -> set[str]:
        """Ortak anahtar sayısına göre en olası ``limit`` adayı döndürür.

        Ad öneki (ilk 4 karakter) yalnızca bulanık karşılaştırma için aday getirir;
        kesin anahtarlar her zaman önceliklidir.
        """
        hits: Counter[str] = Counter()
        for key_type, values in keys.by_type().items():
            for value in values:
                for ci in self.lookup(key_type, value, family):
                    hits[ci] += 10
        for prefix in {c[:4] for c in keys.compacts if len(c) >= 4}:
            # Önek başına en çok ``limit`` aday (PostgreSQL dizini gibi; ortak önek ölçekte binlerce CI taşır)
            for ci in sorted(self._prefix.get((family, prefix), ()))[:limit]:
                hits[ci] += 1
        return {ci for ci, _ in hits.most_common(limit)}
