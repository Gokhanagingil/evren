"""Politika görünümü ve etki provası (Z1.3, ADR-0067).

* ``change_risk_view``: değişiklik politikasının panel görünümü (dondurma takvimi, onay kuralları, eşikler) ve düzenleme
  için ham bölümler.
* ``policy_dry_run``: eski ve yeni politikayla yaklaşan ve süren değişikliklerin risk düzeyi ve onay durumu; kaç
  değişikliğin düzeyi değişir, kaç değişiklikte onay eksik kalır. Yazmaz. Örnek numaralar yalnız hazırlayanın
  görebildiği değişikliklerden; sayılar bütün değişikliklerden.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from evren_core.change_control import fmt_local
from evren_core.change_risk import LEVEL_TR, LEVELS, ChangeRiskPolicy, approval_check

from .change_view import MAX_CHANGES, UPCOMING, active_changes, gather, load, now_utc, resolve_cis, risk, visible, windows
from .deps import Ctx

#: Yüksek etki (onayda gerekçe ister): bu kadar değişikliğin risk düzeyi değişir ya da bu kadar yeni "onay eksik"
POLICY_HIGH_LEVELS = 10
POLICY_HIGH_MISSING = 5
SAMPLES = 10
TYPE_TR = {"standard": "Standart", "normal": "Normal", "emergency": "Acil"}


def group_names(ctx: Ctx, ids: Iterable[str]) -> dict[str, str]:
    """Onaylayan grupların adları (ServiceNow destek grupları; ad gizli bilgi değil, seçim listesinde de görünür)."""
    wanted = sorted({i for i in ids if i})
    if not wanted:
        return {}
    return dict(ctx.conn.execute("SELECT sys_id, name FROM ref.sys_user_group WHERE sys_id = ANY(%s::bpchar[])",
                                 (wanted,)).fetchall())


def approval_groups(ctx: Ctx, policy: ChangeRiskPolicy) -> dict[str, list[str]]:
    """Düzey → onaylayan grup adları (kayıtta bulunmayan grup "bilinmeyen grup" olarak yazılır)."""
    names = group_names(ctx, [g for r in policy.approval.values() for g in r.groups])
    return {lv: [names.get(g, "bilinmeyen grup") for g in policy.approval[lv].groups] for lv in LEVELS}


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def change_risk_view(ctx: Ctx, md: Any) -> dict[str, Any]:
    pol: ChangeRiskPolicy = md.change_risk_policy
    now = now_utc()
    names = group_names(ctx, [g for r in pol.approval.values() for g in r.groups])
    freeze = [{"name": f.name, "start": f.start.isoformat(), "end": f.end.isoformat(), "level": f.level,
               "level_tr": LEVEL_TR[f.level], "text": f"{fmt_local(f.start)} – {fmt_local(f.end)}",
               "state": "past" if f.end < now else ("active" if f.start <= now else "upcoming")}
              for f in sorted(pol.freeze, key=lambda f: f.start)]
    approval = [{"level": lv, "level_tr": LEVEL_TR[lv], "required": pol.approval[lv].required,
                 "groups": [{"sys_id": g, "name": names.get(g, "bilinmeyen grup")} for g in pol.approval[lv].groups]}
                for lv in reversed(LEVELS)]
    return {
        "freeze": freeze,
        "approval": {"levels": approval, "preapproved_types": list(pol.preapproved_types),
                     "preapproved_tr": [TYPE_TR.get(t, t) for t in pol.preapproved_types]},
        "thresholds": {"history_days": pol.history_days, "history_unauthorized": pol.history_unauthorized,
                       "history_shift": pol.history_shift, "stale_days": pol.stale_days,
                       "tolerance_minutes": pol.tolerance_minutes, "collision_shift": pol.collision_shift,
                       "type_shift": dict(pol.type_shift), "unknown": pol.unknown, "unknown_tr": LEVEL_TR[pol.unknown],
                       "no_window": pol.no_window, "no_window_tr": LEVEL_TR[pol.no_window],
                       "base": {str(k): v for k, v in sorted(pol.base.items())}},
        # Düzenleme bölüm bölüm yapılır: panel yeni değeri bu ham değerden üretir
        "raw": _json_safe({k: v for k, v in (md.change_risk or {}).items() if k != "version"}),
    }


def _evaluate(ctx: Ctx, policy: ChangeRiskPolicy, now: datetime) -> dict[str, tuple[str, str, bool]]:
    """Yaklaşan ve süren değişiklik numarası → (düzey, onay durumu, hazırlayan görebiliyor mu)."""
    changes = load(ctx, "cr.state = ANY(%(states)s) AND (coalesce(cr.work_end, cr.end_date) IS NULL "
                        "OR coalesce(cr.work_end, cr.end_date) >= %(since)s)",
                   {"states": list(UPCOMING), "since": now - timedelta(days=1)},
                   order="coalesce(cr.start_date, cr.work_start) NULLS LAST, cr.number", limit=MAX_CHANGES)
    resolve_cis(ctx, changes)
    actives = active_changes(ctx, policy, now)
    gc = gather(ctx, {c for ch in [*changes, *actives] for c in ch.cis}, policy)
    shown = {a.number for a in [*actives, *changes] if visible(a, gc, ctx)}
    aw = windows(actives, gc, now)
    out = {}
    for ch in changes:
        a, _cols, _svcs = risk(ch, gc, aw, policy, ctx, now, shown)
        out[ch.number] = (a.level, approval_check(a.level, ch.type, ch.state, ch.approval, policy).status,
                          ch.number in shown)
    return out


def policy_dry_run(ctx: Ctx, before: Any, after: Any) -> dict[str, Any]:
    """Değişiklik politikası değişikliğinin etki provası. Yalnız sayı ve görülebilen değişiklik numarası döner."""
    now = now_utc()
    old = _evaluate(ctx, before.change_risk_policy, now)
    new = _evaluate(ctx, after.change_risk_policy, now)
    moved = [(n, old[n][0], new[n][0], new[n][2]) for n in new if n in old and old[n][0] != new[n][0]]
    pairs = Counter((a, b) for _n, a, b, _v in moved)
    missing_before = sum(1 for v in old.values() if v[1] == "missing")
    missing_after = sum(1 for v in new.values() if v[1] == "missing")
    samples = [{"number": n, "from": a, "from_tr": LEVEL_TR[a], "to": b, "to_tr": LEVEL_TR[b]}
               for n, a, b, v in moved if v][:SAMPLES]
    notes = []
    if moved:
        detail = ", ".join(f"{k} {LEVEL_TR[a]} → {LEVEL_TR[b]}" for (a, b), k in pairs.most_common())
        notes.append(f"Yaklaşan ve süren {len(new)} değişiklikten {len(moved)} tanesinin riski değişir ({detail}).")
    else:
        notes.append(f"Yaklaşan ve süren {len(new)} değişikliğin risk düzeyi değişmez.")
    if missing_after != missing_before:
        notes.append(f"Onay eksik değişiklik sayısı {missing_before} → {missing_after}.")
    hidden = sum(1 for _n, _a, _b, v in moved if not v)
    if hidden:
        notes.append(f"Düzeyi değişenlerden {hidden} tanesi görme yetkiniz dışında; numarası yazılmaz.")
    notes.append("Yayınlanınca hemen geçerli olur; değişiklik dosyası kalıcı kayıt için sürüm kontrolüne eklenir.")
    high = len(moved) >= POLICY_HIGH_LEVELS or missing_after - missing_before >= POLICY_HIGH_MISSING
    return {"checked": len(new), "changed": len(moved),
            "transitions": [{"from": a, "to": b, "count": k} for (a, b), k in pairs.most_common()],
            "approval_missing": {"before": missing_before, "after": missing_after},
            "samples": samples, "high": high, "notes": notes}
