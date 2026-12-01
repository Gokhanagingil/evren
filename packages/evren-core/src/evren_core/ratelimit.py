"""İstek sınırı (A1.8, ADR-0064): kimlik başına jeton kovası. Saf mantık, G/Ç yok; saat dışarıdan verilebilir.

Self-service gibi kullanıcıya dönük bir uygulama seçim listelerinde yazdıkça sorgu gönderir; hatalı bir istemci veya
ele geçirilmiş bir belirteç Evren'i boğabilir ya da ad/IP çakışma denetimiyle ağ haritası çıkarabilir. Kova her kimlik
için ayrıdır: dakikada ``per_minute`` jeton dolar, en çok ``burst`` jeton birikir. Boş kovada istek reddedilir ve kaç
saniye sonra yeniden denenebileceği söylenir (HTTP 429, ``Retry-After``).

Bir reddetme dizisinin yalnız ilki ``first_denial`` ile işaretlenir: denetim izine her reddedilen istek değil, her
aşım bir kez yazılır (denetim izinin kendisi boğulmaz).

Sınır API sürecinin belleğindedir: birden çok API örneğinde etkin sınır örnek sayısıyla çarpılır. Kesin küresel sınır
gerekiyorsa önündeki ters vekilde uygulanır (docs/06).
"""
from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["Decision", "TokenBucket"]


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after: int = 0        # saniye; yalnız reddedilince
    first_denial: bool = False  # bu aşımın ilk reddi mi (denetim izine bir kez yazılır)


class TokenBucket:
    """Kimlik başına kova. ``per_minute`` 0 ise sınır kapalıdır (her istek geçer)."""

    def __init__(self, per_minute: int, burst: int, *, clock: Callable[[], float] = time.monotonic,
                 max_keys: int = 10000) -> None:
        if per_minute < 0 or burst < 0:
            raise ValueError("istek sınırı negatif olamaz")
        self.rate = per_minute / 60.0
        self.burst = float(max(burst, 1)) if per_minute else 0.0
        self.clock = clock
        self.max_keys = max_keys
        self._state: dict[str, list[float]] = {}  # anahtar → [jeton, son güncelleme, ret dizisinde mi (0/1)]
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.rate > 0

    def take(self, key: str, cost: int = 1) -> Decision:
        """``cost`` jeton harcar (ör. tek istekte denetlenen değer sayısı); en çok kova büyüklüğü kadar sayılır."""
        if not self.enabled:
            return Decision(True)
        need = float(min(max(cost, 1), self.burst))
        now = self.clock()
        with self._lock:
            st = self._state.get(key)
            if st is None:
                if len(self._state) >= self.max_keys:
                    self._prune(now)
                st = self._state[key] = [self.burst, now, 0.0]
            tokens = min(self.burst, st[0] + (now - st[1]) * self.rate)
            st[1] = now
            if tokens >= need:
                st[0], st[2] = tokens - need, 0.0
                return Decision(True)
            st[0] = tokens
            first = st[2] == 0.0
            st[2] = 1.0
            return Decision(False, max(1, math.ceil((need - tokens) / self.rate)), first)

    def _prune(self, now: float) -> None:
        """Bellek sınırı: kovası dolmuş (uzun süredir istek göndermeyen) kimlikler atılır; yetmezse en eskiler."""
        full = [k for k, (tok, last, _) in self._state.items() if tok + (now - last) * self.rate >= self.burst]
        for k in full:
            del self._state[k]
        if len(self._state) >= self.max_keys:
            for k, _ in sorted(self._state.items(), key=lambda kv: kv[1][1])[: len(self._state) // 2]:
                del self._state[k]
