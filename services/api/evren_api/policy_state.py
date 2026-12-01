"""Yürürlükteki kurum politikası (Z1.3, ADR-0067).

Politika değişikliği yayınlanınca hemen geçerli olur: dağıtılmış metadata'nın üzerine yayınlanmış ama bu sürümde
henüz dağıtılmamış politika setleri (yayın sırasıyla) uygulanır. Değişiklik dosyası yine ``metadata/changes/`` altına
PR ile eklenir; dağıtılınca set dağıtılmış sayılır ve katmandan düşer (aynı içerik dosyadan gelir).

Yalnız politika işlemleri katmanlanır (politika seti başka işlem içeremez); sınıf, alan ve kural değişiklikleri yine
dağıtımla etkili olur (ADR-0015). Sonuç, yayınlanmış politika setlerinin sayısı ve son yayın anıyla önbelleklenir: her
istekte tek bir küçük sorgu.
"""
from __future__ import annotations

import threading
from typing import Any

from evren_core.changeset import POLICY_OPERATIONS, Change, apply_changes

from .deps import Ctx

_LOCK = threading.Lock()

_PENDING = """SELECT s.sys_id, s.artifact_name, s.published_on FROM meta.schema_change_set s
               WHERE s.state = 'published' AND NOT (s.artifact_name = ANY(%(applied)s))
                 AND EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id
                                AND c.operation = ANY(%(ops)s))
               ORDER BY s.published_on, s.sys_id"""


def pending_policy_sets(ctx: Ctx) -> list[tuple[str, str, Any]]:
    """Yayınlanmış ama dağıtılmamış politika setleri: (sys_id, dosya adı, yayın anı)."""
    return [tuple(r) for r in ctx.conn.execute(  # type: ignore[misc]
        _PENDING, {"applied": sorted(ctx.state.applied_change_files), "ops": list(POLICY_OPERATIONS)}).fetchall()]


def current_metadata(ctx: Ctx) -> Any:
    """Dağıtılmış metadata + yürürlükteki politika setleri. Politika okuyan her uç bunu kullanır."""
    base = ctx.state.metadata
    sets = pending_policy_sets(ctx)
    if not sets:
        return base
    key = tuple(s[0] for s in sets)
    cache = getattr(ctx.state, "policy_cache", None)
    if cache and cache[0] == key:
        return cache[1]
    changes: list[Change] = []
    for sid, _name, _at in sets:
        changes += [Change(op, t, e, p) for op, t, e, p in ctx.conn.execute(
            """SELECT operation, target_table, target_element, payload FROM meta.schema_change
                WHERE change_set = %s AND operation = ANY(%s) ORDER BY sequence""",
            (sid, list(POLICY_OPERATIONS))).fetchall()]
    md = apply_changes(base, changes)  # her yayında doğrulandı; burada hata beklenmez
    with _LOCK:
        ctx.state.policy_cache = (key, md)
    return md
