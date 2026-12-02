"""Yerel hesap parolaları (C1.2, ADR-0083): scrypt özeti, doğrulama, kural, geçici parola."""
from __future__ import annotations

from evren_core.passwords import (
    DUMMY_HASH,
    MAX_LENGTH,
    MIN_LENGTH,
    hash_password,
    needs_rehash,
    password_problems,
    temporary_password,
    verify_password,
)


def test_hash_and_verify_round_trip_with_unique_salt():
    a, b = hash_password("mavi deniz uzak kıyıda"), hash_password("mavi deniz uzak kıyıda")
    assert a != b and a.startswith("scrypt$") and len(a.split("$")) == 6
    assert verify_password("mavi deniz uzak kıyıda", a)
    assert not verify_password("mavi deniz uzak kiyida", a)       # Türkçe harf farkı başka paroladır
    assert not needs_rehash(a)


def test_broken_or_hostile_hashes_are_rejected_without_work():
    good = hash_password("bir uzun parola cümlesi")
    n_huge = good.replace("$32768$", "$4194304$", 1)                # bellek tüketme: üst sınırı aşan N
    not_pow2 = good.replace("$32768$", "$30000$", 1)
    for stored in ("", "bcrypt$x", "scrypt$1$2$3", n_huge, not_pow2, good[:-4], "scrypt$a$b$c$d$e"):
        assert not verify_password("bir uzun parola cümlesi", stored)
        assert needs_rehash(stored)
    assert not verify_password("x" * (MAX_LENGTH + 1), good)


def test_dummy_hash_never_matches_but_costs_the_same():
    assert DUMMY_HASH.startswith("scrypt$32768$8$1$")
    assert not verify_password("", DUMMY_HASH) and not verify_password("parola", DUMMY_HASH)


def test_policy_problems_are_turkish_and_specific():
    assert password_problems("kısa") == [f"parola en az {MIN_LENGTH} karakter olmalı"]
    assert "parola kullanıcı adını ya da adınızı içeremez" in password_problems("ayse.demir2026!", "ayse.demir")
    assert "parola kullanıcı adını ya da adınızı içeremez" in password_problems("Demir ailesi 2026", "x1", "Ayşe Demir")
    assert "parola en az 4 farklı karakter içermeli" in password_problems("abababababab")
    assert "bu parola çok yaygın; başka bir parola seçin" in password_problems("Password1234")
    assert password_problems("x" * (MAX_LENGTH + 1))[0] == f"parola en çok {MAX_LENGTH} karakter olabilir"
    assert password_problems("mavi deniz uzak kıyıda", "ayse.demir", "Ayşe Demir") == []
    assert password_problems(None) == ["parola metin olmalı"]  # type: ignore[arg-type]


def test_temporary_password_meets_policy_and_is_random():
    seen = {temporary_password() for _ in range(20)}
    assert len(seen) == 20
    assert all(len(p) >= MIN_LENGTH and not password_problems(p) for p in seen)
