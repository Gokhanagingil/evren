"""PostgreSQL üzerinde kimlik aday dizini ve kimlik bağı okuyucusu.

``evren_core.identity.CandidateIndex`` sözleşmesinin üretim uygulaması (kesin anahtarlar). Bellek içi
dizinle aynı davranır: kesin anahtar eşleşmesi 10, ad öneki 1 puan (önek başına en çok ``limit`` aday); en yüksek
``limit`` aday döner.
Tüm sorgular verilen imleçle, çağıranın işlemi içinde çalışır.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from evren_core.identity.index import CandidateProfile
from evren_core.identity.model import IdentityKeys

__all__ = ["PostgresCandidateIndex", "PostgresLinkStore", "keys_from_json", "keys_to_json"]

_FIELDS = tuple(IdentityKeys.__dataclass_fields__)


def keys_to_json(keys: IdentityKeys) -> dict[str, list[str]]:
    return {name: sorted(getattr(keys, name)) for name in _FIELDS if getattr(keys, name)}


def keys_from_json(doc: dict[str, Any] | None) -> IdentityKeys:
    doc = doc or {}
    return IdentityKeys(**{name: frozenset(doc.get(name, ())) for name in _FIELDS})


def _postings(keys: IdentityKeys) -> list[tuple[str, str]]:
    rows = [(key_type, value) for key_type, values in keys.by_type().items() for value in values if value]
    rows += [("prefix", compact[:4]) for compact in keys.compacts if len(compact) >= 4]
    return sorted(set(rows))


#: CI'ın müşterisi (T1.3, ADR-0102): şirketi ya da şirketinin kanonik kaydı müşteri bayraklıysa kanonik şirketin
#: sys_id'si. Profilde saklanmaz, okuma anında CI'ın şirketinden türetilir (şirket elle değişince kimlik de izler).
_CUSTOMER = "(SELECT ref.customer_of(c.company::text) FROM cmdb.cmdb_ci c WHERE c.sys_id = p.ci_sys_id)"


class PostgresCandidateIndex:
    def __init__(self, cur: psycopg.Cursor[Any]) -> None:
        self.cur = cur

    def lookup(self, key_type: str, value: str, family: str | None) -> set[str]:
        self.cur.execute(
            "SELECT ci_sys_id FROM ingest.identity_key WHERE key_type = %s AND family = %s AND value = %s",
            (key_type, family or "", value),
        )
        return {row[0] for row in self.cur.fetchall()}

    def profile(self, ci_sys_id: str) -> CandidateProfile:
        self.cur.execute("SELECT class_name, family, keys, " + _CUSTOMER  # noqa: S608 - sabit parça
                         + " FROM ingest.identity_profile p WHERE p.ci_sys_id = %s", (ci_sys_id,))
        row = self.cur.fetchone()
        if row is None:
            raise KeyError(ci_sys_id)
        return CandidateProfile(ci_sys_id, row[0], row[1], keys_from_json(row[2]), row[3])

    def profiles(self, ci_sys_ids: Iterable[str]) -> dict[str, CandidateProfile]:
        ids = sorted(set(ci_sys_ids))
        if not ids:
            return {}
        self.cur.execute("SELECT ci_sys_id, class_name, family, keys, " + _CUSTOMER  # noqa: S608 - sabit parça
                         + " FROM ingest.identity_profile p WHERE p.ci_sys_id = ANY(%s::bpchar[])", (ids,))
        return {row[0]: CandidateProfile(row[0], row[1], row[2], keys_from_json(row[3]), row[4])
                for row in self.cur.fetchall()}

    def blocking_candidates(self, keys: IdentityKeys, family: str | None, limit: int = 50) -> set[str]:
        """Kesin anahtar eşleşmesi 10, ad öneki 1 puan; en yüksek ``limit`` aday.

        Önek zayıf bir ipucudur ve ortak olabilir ("srv-", "ist-"): 40.000 sunucuda tek önek on binlerce satır taşır,
        hepsini toplamak kayıt başına ~90 ms ve diske taşan sıralama demektir (yük testi, ADR-0048). Bu yüzden önek
        başına en çok ``limit`` aday alınır (dizin sırasıyla; ortak önekte hangi adayın alındığı zaten anlamsızdır —
        önceki sorgu da eşit puanlıları sys_id sırasıyla kesiyordu). Kesin anahtarlar sınırsızdır."""
        postings = _postings(keys)
        if not postings:
            return set()
        types, values = zip(*postings, strict=True)
        self.cur.execute(
            """WITH q AS (SELECT * FROM unnest(%(types)s::text[], %(values)s::text[]) AS q(key_type, value)),
                    hits AS (
                      SELECT k.ci_sys_id, 10 AS w FROM ingest.identity_key k
                        JOIN q ON q.key_type = k.key_type AND q.value = k.value
                       WHERE k.family = %(family)s AND q.key_type <> 'prefix'
                      UNION ALL
                      SELECT p.ci_sys_id, 1 FROM q CROSS JOIN LATERAL (
                        SELECT k.ci_sys_id FROM ingest.identity_key k
                         WHERE k.key_type = 'prefix' AND k.family = %(family)s AND k.value = q.value
                         ORDER BY k.ci_sys_id LIMIT %(limit)s) p
                       WHERE q.key_type = 'prefix')
               SELECT ci_sys_id, sum(w) AS score FROM hits
                GROUP BY ci_sys_id ORDER BY score DESC, ci_sys_id LIMIT %(limit)s""",
            {"types": list(types), "values": list(values), "family": family or "", "limit": limit},
        )
        return {row[0] for row in self.cur.fetchall()}

    def upsert(self, profile: CandidateProfile) -> None:
        """Anahtarları mevcut profille birleştirir (yalnızca ekler; ayırma bu yolla yapılmaz)."""
        self.cur.execute("SELECT keys FROM ingest.identity_profile WHERE ci_sys_id = %s FOR UPDATE",
                         (profile.ci_sys_id,))
        row = self.cur.fetchone()
        keys = keys_from_json(row[0]).merged(profile.keys) if row else profile.keys
        self.cur.execute(
            """INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family, keys, updated_at)
               VALUES (%s, %s, %s, %s, now())
               ON CONFLICT (ci_sys_id) DO UPDATE SET class_name = EXCLUDED.class_name, family = EXCLUDED.family,
                 keys = EXCLUDED.keys, updated_at = now()""",
            (profile.ci_sys_id, profile.class_name, profile.family, Jsonb(keys_to_json(keys))),
        )
        postings = _postings(keys)
        if postings:
            types, values = zip(*postings, strict=True)
            self.cur.execute(
                """INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id)
                   SELECT q.key_type, %s, q.value, %s FROM unnest(%s::text[], %s::text[]) AS q(key_type, value)
                   ON CONFLICT DO NOTHING""",
                (profile.family or "", profile.ci_sys_id, list(types), list(values)),
            )

    def replace(self, profile: CandidateProfile) -> None:
        """Ayırma (split): profili tam olarak verilen anahtarlarla yeniden kurar; eski anahtarlar düşer.

        Silme, yalnızca tek CI'ın anahtarlarını değiştiren ``ingest.replace_identity_keys`` işleviyle yapılır
        (göç 0007); uzlaştırıcının dizin tablosunda genel silme yetkisi yoktur.
        """
        self.cur.execute(
            """INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family, keys, updated_at)
               VALUES (%s, %s, %s, %s, now())
               ON CONFLICT (ci_sys_id) DO UPDATE SET class_name = EXCLUDED.class_name, family = EXCLUDED.family,
                 keys = EXCLUDED.keys, updated_at = now()""",
            (profile.ci_sys_id, profile.class_name, profile.family, Jsonb(keys_to_json(profile.keys))),
        )
        postings = _postings(profile.keys)
        types = [t for t, _ in postings]
        values = [v for _, v in postings]
        self.cur.execute("SELECT ingest.replace_identity_keys(%s, %s, %s::text[], %s::text[])",
                         (profile.ci_sys_id, profile.family or "", types, values))


class PostgresLinkStore:
    """Etkin kimlik bağlarını okur. Bağ yazımı meta veriyle (yöntem, olasılık, kanıt, karar veren)
    ``ReconcilerStore`` tarafından yapılır; çözümleyici bu sınıf üzerinden yazmaz."""

    def __init__(self, cur: psycopg.Cursor[Any]) -> None:
        self.cur = cur

    def get(self, data_source: str, source_key: str) -> str | None:
        self.cur.execute(
            "SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s AND active",
            (data_source, source_key),
        )
        row = self.cur.fetchone()
        return row[0] if row else None

    def set(self, data_source: str, source_key: str, ci_sys_id: str) -> None:  # pragma: no cover - sözleşme
        raise NotImplementedError("Bağlar ReconcilerStore._link ile meta veriyle yazılır")
