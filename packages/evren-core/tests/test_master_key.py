"""Ana verinin tek ad anahtarı (M1.2, F1-45, ADR-0099): aynı adın farklı yazımları tek anahtara iner; şirkette tür
ekleri atılır. Veritabanındaki ``meta.name_key`` ile eşdeğerlik ``test_master_key_pg.py``'dedir."""
from __future__ import annotations

import pytest

from evren_core.master_key import FOLD_FROM, FOLD_TO, LEGAL_SUFFIXES, name_key, words
from evren_core.normalization import company_key


@pytest.mark.parametrize(("a", "b"), [
    ("İstanbul / DC1", "ISTANBUL-dc1"),
    ("Ağ Ekibi", "AG EKIBI"),
    ("  Çağrı   Merkezi ", "cagri merkezi"),
    ("Şişli Ofis (Kat 3)", "sisli ofis kat 3"),
    ("Île-de-France", "ile de france"),
])
def test_spellings_of_the_same_name_share_a_key(a, b):
    assert name_key(a) == name_key(b) == name_key(b.upper())


@pytest.mark.parametrize(("a", "b"), [
    ("Arçelik A.Ş.", "ARCELIK"),
    ("Arçelik Anonim Şirketi A.Ş.", "arcelik anonim sirketi"),
    ("Türk Telekom", "TürkTelekom A.Ş."),
    ("VMware, Inc.", "vmware"),
    ("Koç Holding A.Ş.", "Koc Holding AS"),
    ("Hewlett Packard Enterprise Co.", "hewlett-packard enterprise"),
    ("Acme Ltd. Şti.", "ACME"),
])
def test_company_names_drop_legal_suffixes(a, b):
    assert name_key(a, company=True) == name_key(b, company=True)
    assert company_key(a) == name_key(a, company=True)  # üretici çözümü aynı anahtarı kullanır


def test_suffix_is_only_dropped_when_something_remains():
    assert name_key("Inc", company=True) == "inc"            # tek sözcük: atılmaz
    assert name_key("A.Ş.", company=True) == "as"            # yalnız tür eki olan ad boş anahtar vermez
    assert name_key("AS Grup A.Ş.", company=True) == "asgrup"
    assert name_key("Inc", company=False) == "inc"


def test_different_names_keep_different_keys():
    assert name_key("Ankara DC") != name_key("AnkaraDC")      # konum ve grupta sözcük sınırı anlamlıdır
    assert name_key("Ankara DC", company=True) == name_key("AnkaraDC", company=True)  # şirkette bitişik
    assert name_key("DC1") != name_key("DC2")


def test_empty_and_unknown_characters():
    assert name_key(None) == name_key("") == name_key("  / - ") == ""
    # Tabloda olmayan harf ayraçtır (veritabanıyla aynı kural): Ł ve ź ayraç, ó → o
    assert words("Łódź") == ["od"]
    assert name_key("Straße") == "stra e"


def test_fold_table_is_one_to_one_and_ascii():
    assert len(FOLD_FROM) == len(FOLD_TO) and len(set(FOLD_FROM)) == len(FOLD_FROM)
    assert FOLD_TO.isascii() and FOLD_TO.islower()
    assert all(s.isascii() and s.isalnum() for s in LEGAL_SUFFIXES)
