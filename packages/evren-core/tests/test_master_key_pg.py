"""Tek ad anahtarı Python'da ve veritabanında aynı (M1.2, ADR-0099; göç 0096). Konumda kanonik Evren satırları
arasında ad anahtarı tekil; kaynaktan gelen mükerrer alınır. Veriler sentetiktir."""
from __future__ import annotations

import os
import random
import uuid

import psycopg
import pytest

from evren_core.master_key import FOLD_FROM, LEGAL_SUFFIXES, name_key

pytestmark = pytest.mark.skipif(os.environ.get("EVREN_TEST_PG") != "1", reason="EVREN_TEST_PG=1 gerekir")

SAMPLES = [
    "Arçelik A.Ş.", "ARCELIK", "Arçelik Anonim Şirketi A.Ş.", "Türk Telekom", "TürkTelekom A.Ş.", "VMware, Inc.",
    "Koç Holding A.Ş.", "Acme Ltd. Şti.", "A.Ş.", "Inc", "AS Grup A.Ş.", "İstanbul / DC1", "ISTANBUL-dc1", "Ağ Ekibi",
    "AG EKIBI", "Île-de-France", "Łódź", "Straße", "  ", "", "Şişli Ofis (Kat 3)", "ıIİi", "x" * 300, "Ñandú — São",
]


def _corpus() -> list[str]:
    rng = random.Random(96)  # noqa: S311  # nosec B311 - test verisi, sabit tohum
    alphabet = FOLD_FROM + "abcxyz0189 ./-_,()&'\"ŁłźßΩЖ中😀\t" + "".join(sorted(LEGAL_SUFFIXES))[:40]
    out = [*SAMPLES, FOLD_FROM, FOLD_FROM.lower(), " ".join(sorted(LEGAL_SUFFIXES))]
    for _ in range(400):
        out.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24))))
    for s in sorted(LEGAL_SUFFIXES):
        out += [f"Firma {s}", f"Firma {s} {s}", f"{s} a s", f"Firma {s.upper()}."]
    return out


def test_python_and_database_keys_are_identical():
    corpus = _corpus()
    with psycopg.connect() as conn:
        rows = conn.execute("""SELECT t.ord, meta.name_key(t.name, false), meta.name_key(t.name, true)
                                 FROM unnest(%s::text[]) WITH ORDINALITY AS t(name, ord) ORDER BY t.ord""",
                            (corpus,)).fetchall()
    mismatches = [(corpus[i - 1], db, dbc, name_key(corpus[i - 1]), name_key(corpus[i - 1], company=True))
                  for i, db, dbc in rows
                  if db != name_key(corpus[i - 1]) or dbc != name_key(corpus[i - 1], company=True)]
    assert len(rows) == len(corpus) and mismatches == []


def test_name_key_column_is_generated_and_location_is_unique_among_evren_rows():
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        a, b, c = (uuid.uuid4().hex for _ in range(3))
        conn.execute("INSERT INTO ref.core_company (sys_id, name) VALUES (%s, %s), (%s, %s)",
                     (a, f"Arçelik {tag} A.Ş.", b, f"ARCELIK {tag}"))
        keys = conn.execute("SELECT DISTINCT name_key FROM ref.core_company WHERE sys_id = ANY(%s)", ([a, b],)).fetchall()
        assert keys == [(f"arcelik{tag}",)]                  # kaynaktan gelen mükerrer alınır, aynı anahtar
        # Konum: ServiceNow'dan gelen aynı anahtarlı iki satır alınır; Evren'in kanonik satırı tekildir
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s), (%s, %s)",
                     (a, f"İzmir {tag}", b, f"IZMIR-{tag}"))
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name, source) VALUES (%s, %s, 'evren')", (c, f"İzmir {tag}"))
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute("INSERT INTO ref.cmn_location (sys_id, name, source) VALUES (%s, %s, 'evren')",
                         (uuid.uuid4().hex, f"izmir   {tag}"))
        # Takma ad olarak eşlenmiş Evren satırı tekilliğe girmez; kayıt kendine eşlenemez
        d = uuid.uuid4().hex
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name, source, canonical) VALUES (%s, %s, 'evren', %s)",
                     (d, f"Izmir {tag}", c))
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE ref.cmn_location SET canonical = sys_id WHERE sys_id = %s", (c,))
        with pytest.raises(psycopg.errors.GeneratedAlways), conn.transaction():
            conn.execute("UPDATE ref.cmn_location SET name_key = 'x' WHERE sys_id = %s", (c,))
