"""İstek sınırı (A1.8, ADR-0064): jeton kovası, yeniden deneme süresi, aşımın bir kez işaretlenmesi, bellek sınırı."""
from __future__ import annotations

import pytest

from evren_core.ratelimit import TokenBucket


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_burst_then_refill_per_key():
    clock = Clock()
    b = TokenBucket(60, 3, clock=clock)   # saniyede 1 jeton, en çok 3
    assert [b.take("a").allowed for _ in range(3)] == [True, True, True]
    denied = b.take("a")
    assert not denied.allowed and denied.retry_after == 1 and denied.first_denial
    again = b.take("a")
    assert not again.allowed and not again.first_denial   # aynı aşım ikinci kez işaretlenmez
    assert b.take("b").allowed                               # başka kimliğin kovası ayrı
    clock.t += 1.0
    assert b.take("a").allowed
    later = b.take("a")
    assert not later.allowed and later.first_denial          # yeni aşım yeniden işaretlenir


def test_retry_after_reflects_rate_and_never_below_one_second():
    clock = Clock()
    b = TokenBucket(6, 1, clock=clock)    # 10 saniyede bir jeton
    assert b.take("x").allowed
    d = b.take("x")
    assert not d.allowed and d.retry_after == 10
    clock.t += 9.5
    assert b.take("x").retry_after == 1


def test_disabled_limit_allows_everything_and_negative_is_rejected():
    b = TokenBucket(0, 0)
    assert not b.enabled and all(b.take("k").allowed for _ in range(1000))
    with pytest.raises(ValueError):
        TokenBucket(-1, 5)


def test_memory_is_bounded_and_idle_keys_are_dropped_first():
    clock = Clock()
    b = TokenBucket(60, 2, clock=clock, max_keys=4)
    for k in ("a", "b", "c"):
        b.take(k)
    b.take("busy")
    b.take("busy")                         # kovası boş: atılmamalı
    clock.t += 1.5                         # a, b, c dolmuş sayılır
    b.take("new")
    assert "busy" in b._state and "new" in b._state and len(b._state) <= 4


def test_cost_charges_several_tokens_and_is_capped_at_the_bucket_size():
    clock = Clock()
    b = TokenBucket(60, 10, clock=clock)
    assert b.take("t", cost=5).allowed and b.take("t", cost=5).allowed   # tek istekte beş değer: beş jeton
    d = b.take("t", cost=5)
    assert not d.allowed and d.retry_after == 5
    clock.t += 5
    assert b.take("t", cost=5).allowed
    big = TokenBucket(60, 3, clock=clock)
    assert big.take("u", cost=50).allowed                                # kova büyüklüğünden fazlası sayılmaz
    assert not big.take("u").allowed
