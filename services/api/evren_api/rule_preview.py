"""Kural değişikliğinin etki provası (K1.2, ADR-0047).

Önerilen kural, bugünkü kaynak kayıtları üzerinde uzlaştırıcının kendi motoruyla (``evren_core.rule_center``) kuru
çalıştırılır: aynı girdiler eski ve yeni metadata ile ayrı ayrı uzlaştırılır, eskime kararı eski ve yeni eşiklerle ayrı
ayrı verilir. Hiçbir şey yazılmaz. Okunanlar uzlaştırıcının okuduklarıyla aynıdır (etkin kimlik bağları, ``active``
veya ``missing`` kaynak kayıtları, kaynağın son çalışmasının sağlığı); yanıtta değer yoktur, yalnızca alan, kaynak ve
sayı. En çok ``DRY_RUN_LIMIT`` CI denenir (en son güncellenenler önce); üstü "örneklem" olarak işaretlenir.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from evren_core import rule_center
from evren_core.changeset import RULE_OPERATIONS, Change
from evren_core.identity import RuleSet
from evren_core.identity.index import CandidateProfile
from evren_core.identity.model import IdentityKeys, SourceRecord
from evren_core.metadata import Metadata
from evren_core.reconcile import SourceValues
from evren_core.staleness import Observation
from evren_reconciler.pg_identity import PostgresCandidateIndex  # uzlaştırıcının dizin okuyucusu (aynı imaj)

__all__ = ["rule_dry_run"]


def _pick(cur: Any, classes: list[str], limit: int) -> tuple[list[tuple[str, str, str]], bool]:
    cur.execute("""SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_class_name = ANY(%s)
                    ORDER BY sys_updated_on DESC, sys_id LIMIT %s""", (classes, limit + 1))
    rows = cur.fetchall()
    return [(str(a), str(b or ""), str(c)) for a, b, c in rows[:limit]], len(rows) > limit


def _reconcile_cases(cur: Any, cis: list[tuple[str, str, str]]) -> list[tuple[str, str, str, list[SourceValues]]]:
    if not cis:
        return []
    cur.execute("""SELECT l.ci_sys_id, sr.data_source, sr.attributes, sr.last_seen
                     FROM ingest.identity_link l
                     JOIN ingest.source_record sr USING (data_source, source_key)
                    WHERE l.active AND l.ci_sys_id = ANY(%s::bpchar[]) AND sr.status IN ('active', 'missing')
                    ORDER BY l.ci_sys_id, sr.data_source, sr.source_key""", ([c[0] for c in cis],))
    inputs: dict[str, list[SourceValues]] = {}
    for ci, ds, attrs, seen in cur.fetchall():
        inputs.setdefault(str(ci), []).append(SourceValues(ds, attrs or {}, seen))
    return [(sid, name, cls, inputs.get(sid, [])) for sid, name, cls in cis]


def _staleness_cases(cur: Any, md: Metadata, cis: list[tuple[str, str, str]]
                     ) -> list[tuple[str, str, str, list[Observation]]]:
    if not cis:
        return []
    reg = md.sources
    observers = sorted(n for n in reg.sources if reg.counts_for_staleness(n))
    cur.execute("""SELECT DISTINCT ON (data_source) data_source, completed IS TRUE AND breaker_state = 'ok'
                     FROM ingest.source_run ORDER BY data_source, started_at DESC""")
    health = dict(cur.fetchall())
    cur.execute("""SELECT l.ci_sys_id, sr.data_source, sr.last_seen, sr.status
                     FROM ingest.identity_link l
                     JOIN ingest.source_record sr USING (data_source, source_key)
                    WHERE l.active AND l.ci_sys_id = ANY(%s::bpchar[]) AND l.data_source = ANY(%s)
                      AND sr.status IN ('active', 'missing')""", ([c[0] for c in cis], observers))
    obs: dict[str, list[Observation]] = {}
    for ci, ds, seen, status in cur.fetchall():
        obs.setdefault(str(ci), []).append(Observation(ds, seen, status, bool(health.get(ds, False))))
    return [(sid, name, cls, obs.get(sid, [])) for sid, name, cls in cis]


class _ReadOnlyIndex:
    """Uzlaştırıcının PostgreSQL aday dizini, yalnızca okuma: prova dizine yazamaz (API rolünün de yazma yetkisi yok)."""

    def __init__(self, cur: Any) -> None:
        self._inner = PostgresCandidateIndex(cur)

    def lookup(self, key_type: str, value: str, family: str | None) -> set[str]:
        return self._inner.lookup(key_type, value, family)

    def profile(self, ci_sys_id: str) -> CandidateProfile:
        return self._inner.profile(ci_sys_id)

    def profiles(self, ci_sys_ids: Any) -> dict[str, CandidateProfile]:
        return self._inner.profiles(ci_sys_ids)

    def blocking_candidates(self, keys: IdentityKeys, family: str | None, limit: int = 50) -> set[str]:
        return self._inner.blocking_candidates(keys, family, limit)

    def upsert(self, profile: CandidateProfile) -> None:  # pragma: no cover - çözümleyici çağırmaz
        raise RuntimeError("Prova aday dizinine yazmaz")


def _company_sources(md: Metadata) -> list[str]:
    """Kök sınıfta şirket yazmaya yetkili veri kaynakları (elle, ITSM, hazırlama…): kaydın kendi şirketi müşteri
    kapsamıdır (uzlaştırıcının ``_record_scope``'u ile aynı kural; T1.3, ADR-0102)."""
    roles = {role for item in (md.reconciliation or {}).get("rules", []) if item.get("applies_to") == "cmdb_ci"
             and "company" in (item.get("attributes") or []) for role in item.get("priorities", {})}
    return sorted(d["name"] for d in md.data_sources if d.get("role") in roles)


def _identify_cases(cur: Any, classes: list[str], limit: int,
                    company_sources: list[str] | None = None) -> tuple[list[tuple[SourceRecord, str | None]], bool]:
    """Bu sınıflardaki en son değişen kaynak kayıtları ve bugünkü bağlı CI'ları (uzlaştırıcının okuduğu alanlar).
    Müşteri kapsamı (T1.3): örneğin bildirdiği kapsamın şirketi (çözülmezse ``?`` belirteci), yoksa şirket yazmaya
    yetkili kaynakta kaydın kendi şirketinin müşterisi."""
    cur.execute("""SELECT sr.data_source, sr.source_key, sr.class_hint, sr.attributes, sr.lookup, sr.external_ids,
                          sr.last_seen,
                          coalesce((SELECT coalesce(s.company, '?' || s.scope_key) FROM ingest.customer_scope_record s
                                     WHERE s.data_source = sr.data_source AND s.source_key = sr.source_key),
                                   CASE WHEN sr.data_source = ANY(%s) AND sr.attributes->>'company' ~ '^[0-9a-f]{32}$'
                                        THEN ref.customer_of(sr.attributes->>'company') END) AS scope
                     FROM ingest.source_record sr
                    WHERE sr.status IN ('active', 'missing') AND sr.class_hint = ANY(%s)
                    ORDER BY sr.last_changed DESC, sr.data_source, sr.source_key LIMIT %s""",
                (company_sources or [], classes, limit + 1))
    rows = cur.fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    if not rows:
        return [], False
    cur.execute("""SELECT l.data_source, l.source_key, l.ci_sys_id FROM ingest.identity_link l
                     JOIN unnest(%s::text[], %s::text[]) AS q(ds, sk) ON q.ds = l.data_source AND q.sk = l.source_key
                    WHERE l.active""", ([r[0] for r in rows], [r[1] for r in rows]))
    links = {(a, b): str(c) for a, b, c in cur.fetchall()}
    out = [(SourceRecord(ds, sk, cls, attrs or {}, lookup or {}, ext or {}, seen, scope), links.get((ds, sk)))
           for ds, sk, cls, attrs, lookup, ext, seen, scope in rows]
    return out, more


def _dependent_cases(cur: Any, classes: list[str], limit: int
                     ) -> tuple[list[tuple[str, str, str, str, list[dict[str, Any]]]], bool]:
    """Bu sınıflardaki yerel anahtarı olan bağımlı CI'lar (ana CI'larıyla) ve bağlı kaynak kayıtlarının öznitelikleri
    (uzlaştırıcının anahtarı kurduğu girdi; C1.8)."""
    cur.execute("""SELECT c.sys_id, c.name, c.sys_class_name, min(k.parent_ci_sys_id)
                     FROM cmdb.cmdb_ci c JOIN ingest.dependent_key k ON k.ci_sys_id = c.sys_id
                    WHERE c.sys_class_name = ANY(%s)
                    GROUP BY c.sys_id, c.name, c.sys_class_name, c.sys_updated_on
                    ORDER BY c.sys_updated_on DESC, c.sys_id LIMIT %s""", (classes, limit + 1))
    rows = cur.fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    if not rows:
        return [], False
    cur.execute("""SELECT l.ci_sys_id, sr.attributes FROM ingest.identity_link l
                     JOIN ingest.source_record sr USING (data_source, source_key)
                    WHERE l.active AND l.ci_sys_id = ANY(%s::bpchar[]) AND sr.status IN ('active', 'missing')""",
                ([r[0] for r in rows],))
    attrs: dict[str, list[dict[str, Any]]] = {}
    for ci, a in cur.fetchall():
        attrs.setdefault(str(ci), []).append(a or {})
    return [(str(ci), str(name or ci), str(cls), str(parent), attrs.get(str(ci), []))
            for ci, name, cls, parent in rows], more


def _ci_names(cur: Any, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    cur.execute("SELECT sys_id, name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])", (sorted(ids),))
    return {str(a): str(b or a) for a, b in cur.fetchall()}


def rule_dry_run(cur: Any, base: Metadata, proposed: Metadata, changes: Iterable[Change], *,
                 now: datetime | None = None, limit: int = rule_center.DRY_RUN_LIMIT) -> dict[str, Any] | None:
    """Kural işlemi yoksa ``None``. Varsa ``{"reconcile", "staleness", "sampled", "high", "notes"}``."""
    items = [c for c in changes if c.op in RULE_OPERATIONS]
    if not items:
        return None
    now = now or datetime.now(UTC)
    classes = rule_center.affected_classes(proposed, items)
    out: dict[str, Any] = {"reconcile": None, "staleness": None, "identify": None, "dependent": None, "sampled": False,
                           "limit": limit}
    if classes["reconcile"]:
        cis, more = _pick(cur, classes["reconcile"], limit)
        out["reconcile"] = rule_center.reconciliation_dry_run(base, proposed, _reconcile_cases(cur, cis), now=now)
        out["sampled"] |= more
    if classes["staleness"]:
        cis, more = _pick(cur, classes["staleness"], limit)
        out["staleness"] = rule_center.staleness_dry_run(base, proposed, _staleness_cases(cur, proposed, cis), now=now)
        out["sampled"] |= more
    # Bağımlı kural (C1.8): kayıt küresel çözülmez; var olan bağımlı CI'ların yeni yerel anahtarları denenir
    dep_rules = [c.table for c in items if c.op == "set_identification_rule"
                 and any(r["applies_to"] == c.table and not r.get("independent", True) for r in proposed.identification)]
    dep_classes = rule_center.dependent_rule_classes(proposed, dep_rules)
    if dep_classes:
        cases_d, more = _dependent_cases(cur, dep_classes, min(limit, rule_center.IDENTITY_DRY_RUN_LIMIT * 4))
        out["dependent"] = rule_center.dependent_dry_run(base, proposed, cases_d)
        out["sampled"] |= more
    # Yalnız kuralı gerçekten değişen sınıflar: kendi kuralı olan alt sınıf (ör. uygulamanın altındaki vCenter) denenmez;
    # kaldırmada üst sınıfın kuralına geçen sınıf eski metadata'dan bulunur
    tables = {c.table for c in items if c.op == "set_identification_rule"}
    governed = [RuleSet.from_metadata(m.identification, m.hierarchy) for m in (base, proposed)]
    independent = [c for c in classes["identify"] if c not in dep_classes
                   and any((r := g.for_class(c)) is not None and r.applies_to in tables for g in governed)]
    if independent:
        cases, more = _identify_cases(cur, independent, min(limit, rule_center.IDENTITY_DRY_RUN_LIMIT),
                                      _company_sources(base))
        ide = rule_center.identification_dry_run(base, proposed, cases, _ReadOnlyIndex(cur))
        names = _ci_names(cur, {x for s in ide["samples"] for x in (s["current_ci"], s["to_ci"]) if x})
        for smp in ide["samples"]:
            smp["current_name"] = names.get(smp["current_ci"] or "")
            smp["to_name"] = names.get(smp["to_ci"] or "")
        out["identify"] = ide
        out["sampled"] |= more
    out["high"] = any(bool((out[k] or {}).get("high")) for k in ("reconcile", "staleness", "identify", "dependent"))
    out["notes"] = rule_center.dry_run_notes(out, {r["name"]: r["label_tr"] for r in proposed.source_roles})
    return out
