"""Ana verinin tek ad anahtarı (M1.2, F1-45, ADR-0099).

"Arçelik", "ARCELIK" ve "Arçelik A.Ş." aynı şirkettir; "İstanbul / DC1" ile "Istanbul-DC1" aynı konumdur. Bütün referans
tabloları (destek grubu, konum, departman, maliyet merkezi, şirket) bu anahtarla karşılaştırılır: panelin ad denetimi,
CSV planı, uzlaştırıcının ad denetimi, üretici adının şirkete çözülmesi ve veritabanındaki ``name_key`` sütunu.

Anahtar iki yerde hesaplanır ve aynı sonucu verir:

* Python'da ``name_key`` (bu modül).
* Veritabanında ``meta.name_key(ad, şirket_mi)`` (göç 0096). Üretilmiş sütun ``name_key`` bu işlevle hesaplanır;
  tekillik dizini ve mükerrer gruplaması onu kullanır.

Eşdeğerlik testle denetlenir. Bu yüzden harf katlama Unicode ayrıştırmasına (NFKD) değil açık bir eşleme tablosuna
dayanır: tablodaki harf ASCII karşılığına iner, A–Z küçülür, geri kalan her karakter ayraçtır. Veritabanının yerel
ayarına (ör. Türkçe ``lower('I') = 'ı'``) bağlı ``lower`` kullanılmaz.

Şirkette sondaki tür ekleri atılır ("A.Ş.", "Ltd. Şti.", "Inc.", "GmbH") ve sözcükler bitişik yazılır ("Türk Telekom" =
"TürkTelekom"). Öteki tablolarda sözcükler tek boşlukla birleşir.
"""
from __future__ import annotations

import re
from typing import Any

__all__ = ["COMPANY_TABLES", "FOLD_FROM", "FOLD_TO", "LEGAL_SUFFIXES", "name_key", "words"]

#: Katlanan harfler ve ASCII karşılıkları (birebir, aynı uzunlukta). Göç 0096'daki ``translate`` aynı iki metni taşır.
FOLD_FROM = ("ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "İıŞşĞğÜüÖöÇç"
             "ÂâÎîÛûÊêÉéÈèËëÄäÁáÀàÃãÅåÍíÌìÏïÓóÒòÕõØøÚúÙùÑñÝýÿ")
FOLD_TO = ("abcdefghijklmnopqrstuvwxyz"
           "iissgguuoocc"
           "aaiiuueeeeeeeeaaaaaaaaaaiiiiiioooooooouuuunnyyy")
assert len(FOLD_FROM) == len(FOLD_TO)  # nosec B101 - modül tanımının doğruluğu

#: Şirket adının sonundaki tür ekleri (yalnız birden çok sözcük varken atılır). "A.Ş." iki sözcüğe ayrılır: a, s.
LEGAL_SUFFIXES = frozenset({"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc",
                            "gmbh", "ag", "sa", "plc", "bv", "nv", "srl", "spa", "kk", "sti", "as"})

#: Ad anahtarı şirket kuralıyla hesaplanan tablolar
COMPANY_TABLES = frozenset({"core_company"})

_TABLE = str.maketrans(FOLD_FROM, FOLD_TO)
_WORD = re.compile(r"[a-z0-9]+")


def words(text: Any) -> list[str]:
    """Katlanmış sözcükler: tablodaki harfler ASCII'ye, A–Z küçüğe; kalan her karakter ayraç."""
    return _WORD.findall(str(text or "").translate(_TABLE))


def name_key(text: Any, *, company: bool = False) -> str:
    """Adın karşılaştırma anahtarı. Boş ad boş anahtar verir.

    >>> name_key("İstanbul / DC1"), name_key("ISTANBUL-dc1")
    ('istanbul dc1', 'istanbul dc1')
    >>> name_key("Arçelik A.Ş.", company=True), name_key("ARCELIK", company=True)
    ('arcelik', 'arcelik')
    """
    parts = words(text)
    if not company:
        return " ".join(parts)
    while len(parts) > 1:
        if parts[-1] in LEGAL_SUFFIXES:
            parts.pop()
        elif len(parts) > 2 and parts[-2:] == ["a", "s"]:
            del parts[-2:]
        else:
            break
    return "".join(parts)
