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
from evren_core.metadata import Metadata
from evren_core.reconcile import SourceValues
from evren_core.staleness import Observation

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


def rule_dry_run(cur: Any, base: Metadata, proposed: Metadata, changes: Iterable[Change], *,
                 now: datetime | None = None, limit: int = rule_center.DRY_RUN_LIMIT) -> dict[str, Any] | None:
    """Kural işlemi yoksa ``None``. Varsa ``{"reconcile", "staleness", "sampled", "high", "notes"}``."""
    items = [c for c in changes if c.op in RULE_OPERATIONS]
    if not items:
        return None
    now = now or datetime.now(UTC)
    classes = rule_center.affected_classes(proposed, items)
    out: dict[str, Any] = {"reconcile": None, "staleness": None, "sampled": False, "limit": limit}
    if classes["reconcile"]:
        cis, more = _pick(cur, classes["reconcile"], limit)
        out["reconcile"] = rule_center.reconciliation_dry_run(base, proposed, _reconcile_cases(cur, cis), now=now)
        out["sampled"] |= more
    if classes["staleness"]:
        cis, more = _pick(cur, classes["staleness"], limit)
        out["staleness"] = rule_center.staleness_dry_run(base, proposed, _staleness_cases(cur, proposed, cis), now=now)
        out["sampled"] |= more
    out["high"] = bool((out["reconcile"] or {}).get("high") or (out["staleness"] or {}).get("high"))
    out["notes"] = rule_center.dry_run_notes(out, {r["name"]: r["label_tr"] for r in proposed.source_roles})
    return out
