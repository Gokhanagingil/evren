"""Değişiklik zekâsı (Z1.1, F3-06, ADR-0065): değişiklik kayıtlarından risk, çakışma ve planlanan ↔ gözlenen.

Kurallar ve karar ``evren_core.change_risk``'tedir; bu modül veriyi toplu okur:

* değişiklik kayıtları ve CI'ları (``ref.sn_change_request``, ``ref.sn_task_ci``; Evren'de doğup replikaya giden CI
  ServiceNow sys_id'sinden ``sync.sn_ci_map`` ile çözülür);
* CI'ların etki zinciriyle taşıdığı hizmetler (P1.4 ile aynı sorgu, ``priority.services_sql``);
* yakın geçmişteki yetkisiz değişiklikler (``insight.anomaly``), bayat CI'lar (``last_discovered``);
* penceredeki gözlemler (``insight.config_change``) ve planlı CI'lara doğrudan bağlı CI'lar (``cmdb_rel_ci``).

Risk bütün etkilenen hizmetlerden hesaplanır; görme yetkisi dışındaki CI ve hizmetin adı yanıta girmez (sayı verilir).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from evren_core.change_control import APPROVAL_TR, STATE_TR, TYPE_TR, fmt_local
from evren_core.change_risk import (
    ChangeRiskPolicy,
    ChangeWindow,
    Collision,
    Observation,
    RiskInput,
    assess,
    collisions,
    verify,
)
from evren_core.metadata import metadata_field_resolver
from evren_core.priority import services_sql

from .deps import Ctx

UPCOMING = ("new", "assess", "authorize", "scheduled", "implement")
RECENT = ("review", "closed")
MAX_CHANGES = 200
MAX_ACTIVE = 1000

_SELECT = """SELECT cr.sys_id, cr.number, cr.short_description, cr.type, cr.state, cr.approval, cr.start_date,
                    cr.end_date, cr.work_start, cr.work_end, cr.cmdb_ci,
                    ARRAY(SELECT t.ci_item FROM ref.sn_task_ci t WHERE t.task = cr.sys_id AND t.ci_item IS NOT NULL)
               FROM ref.sn_change_request cr"""


@dataclass
class Change:
    sys_id: str
    number: str
    short_description: str | None
    type: str | None
    state: str | None
    approval: str | None
    start_date: datetime | None
    end_date: datetime | None
    work_start: datetime | None
    work_end: datetime | None
    raw_cis: list[str] = field(default_factory=list)
    cis: list[str] = field(default_factory=list)

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> Change:
        sid, num, desc, typ, st, ap, sd, ed, ws, we, ci, task_cis = row
        raw = [c for c in [ci, *(task_cis or [])] if c]
        return cls(sid, num, desc, typ, st, ap, sd, ed, ws, we, list(dict.fromkeys(raw)))

    def window(self, now: datetime) -> tuple[datetime, datetime] | None:
        """Risk ve çakışma için planlı pencere; yoksa gerçekleşen (uygulamadaysa şimdiye uzar)."""
        if self.start_date and self.end_date and self.end_date >= self.start_date:
            return self.start_date, self.end_date
        if self.work_start:
            end = self.work_end or (now if self.state == "implement" else None)
            if end and end >= self.work_start:
                return self.work_start, end
        return None

    def actual_window(self, now: datetime) -> tuple[datetime, datetime] | None:
        """Planlanan ↔ gözlenen için gerçekleşen pencere; yoksa planlı."""
        if self.work_start:
            end = self.work_end or (now if self.state == "implement" else None)
            if end and end >= self.work_start:
                return self.work_start, end
        if self.start_date and self.end_date and self.end_date >= self.start_date:
            return self.start_date, self.end_date
        return None


def load(ctx: Ctx, where: str, params: dict[str, Any], *, order: str, limit: int) -> list[Change]:
    rows = ctx.conn.execute(f"{_SELECT} WHERE {where} ORDER BY {order} LIMIT %(limit)s",
                            {**params, "limit": limit}).fetchall()
    return [Change.from_row(r) for r in rows]


def resolve_cis(ctx: Ctx, changes: list[Change]) -> None:
    """ServiceNow sys_id → Evren CI (replikadaki eşleme; yoksa aynı sys_id). Var olmayan CI atılır."""
    raw = sorted({c for ch in changes for c in ch.raw_cis})
    if not raw:
        return
    mapped = dict(ctx.conn.execute("SELECT sn_sys_id, evren_sys_id FROM sync.sn_ci_map WHERE sn_sys_id = ANY(%s::bpchar[])",
                                   (raw,)).fetchall())
    wanted = sorted({mapped.get(c, c) for c in raw})
    exists = {r[0] for r in ctx.conn.execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                             (wanted,)).fetchall()}
    for ch in changes:
        ch.cis = list(dict.fromkeys(m for m in (mapped.get(c, c) for c in ch.raw_cis) if m in exists))


@dataclass
class Context:
    """Toplu okunan yardımcı veri."""

    services: dict[str, dict[str, dict[str, Any]]]   # CI → hizmet sys_id → {name, class, criticality, depth}
    service_info: dict[str, dict[str, Any]]          # hizmet → {used_for}
    unauthorized: dict[str, int]
    stale: set[str]
    readable: set[str]


def gather(ctx: Ctx, cis: set[str], policy: ChangeRiskPolicy) -> Context:
    md = ctx.state.metadata
    prio = md.priority_policy
    ids = sorted(cis)
    services: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    if ids:
        q, params = services_sql(md, prio)
        for start, sid, name, cls, crit, depth in ctx.conn.execute(q, {**params, "starts": ids}).fetchall():
            known = services[start].get(sid)
            if known is None or depth < known["depth"]:
                services[start][sid] = {"name": name or "(adsız)", "class": cls, "criticality": crit, "depth": depth}
        # Hizmetin kendisi değişikliğin CI'ıysa (hizmete doğrudan değişiklik) kendisi de etkilenendir
        for sid, name, cls, crit in ctx.conn.execute(
                f"""SELECT c.sys_id, c.name, c.sys_class_name, {_crit(md, prio)} FROM cmdb.cmdb_ci c
                     WHERE c.sys_id = ANY(%(ids)s::bpchar[]) AND c.sys_class_name = ANY(%(svc)s)""",  # noqa: S608
                {"ids": ids, "svc": params["services"]}).fetchall():
            services[sid].setdefault(sid, {"name": name or "(adsız)", "class": cls, "criticality": crit, "depth": 0})
    svc_ids = sorted({s for m in services.values() for s in m})
    info = {sid: {"used_for": uf} for sid, uf in ctx.conn.execute(
        "SELECT sys_id, used_for FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])", (svc_ids,)).fetchall()} if svc_ids else {}
    unauthorized = dict(ctx.conn.execute(
        """SELECT ci_sys_id, count(*) FROM insight.anomaly
            WHERE kind = 'unauthorized_change' AND ci_sys_id = ANY(%s::bpchar[])
              AND detected_at >= now() - make_interval(days => %s) GROUP BY ci_sys_id""",
        (ids, policy.history_days)).fetchall()) if ids else {}
    stale = {r[0] for r in ctx.conn.execute(
        """SELECT sys_id FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])
              AND last_discovered < now() - make_interval(days => %s)""", (ids, policy.stale_days)).fetchall()} if ids else set()
    readable = ctx.readable_cis(set(ids) | set(svc_ids))
    return Context(dict(services), info, unauthorized, stale, readable)


def _crit(md: Any, prio: Any) -> str:
    """Kritiklik alanının SQL ifadesi (sözlükten; kullanıcı girdisi değil)."""
    return metadata_field_resolver(md, prio.service_classes[0], "c")(prio.criticality_field).sql


def change_services(ch: Change, gc: Context) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for ci in ch.cis:
        for sid, s in gc.services.get(ci, {}).items():
            if sid not in out or s["depth"] < out[sid]["depth"]:
                out[sid] = s
    return out


def windows(changes: list[Change], gc: Context, now: datetime) -> list[ChangeWindow]:
    out = []
    for ch in changes:
        w = ch.window(now)
        out.append(ChangeWindow(ch.sys_id, ch.number, ch.state, w[0] if w else None, w[1] if w else None,
                                frozenset(ch.cis), frozenset(change_services(ch, gc))))
    return out


def risk(ch: Change, gc: Context, actives: list[ChangeWindow], policy: ChangeRiskPolicy, ctx: Ctx,
         now: datetime, shown: set[str]) -> tuple[Any, list[Any], dict[str, dict[str, Any]]]:
    """``shown``: çağıranın görebildiği değişiklik numaraları; öteki çakışan kaydın numarası söylenmez."""
    prio = ctx.state.metadata.priority_policy
    svcs = change_services(ch, gc)
    rated = [(prio.impact_of(s["criticality"]), sid, s) for sid, s in svcs.items()]
    rated = [(i, sid, s) for i, sid, s in rated if i is not None]
    impact = top = None
    if rated:
        impact, top_id, s = min(rated, key=lambda x: (x[0], x[2]["depth"], x[2]["name"].casefold()))
        top = (s["name"], s["criticality"]) if top_id in gc.readable else None
    w = ch.window(now)
    target = ChangeWindow(ch.sys_id, ch.number, ch.state, w[0] if w else None, w[1] if w else None,
                          frozenset(ch.cis), frozenset(svcs))
    cols = [c if c.number in shown else Collision("görme yetkiniz dışındaki bir değişiklik", c.reason, c.shared)
            for c in collisions(target, actives, policy)]
    inp = RiskInput(
        change_type=ch.type, window=w, ci_count=len(ch.cis), impact=impact, services=len(svcs),
        production=sum(1 for sid in svcs if (gc.service_info.get(sid) or {}).get("used_for") == "Production"),
        top_service=top[0] if top else None, top_criticality=top[1] if top else None,
        unlinked_cis=sum(1 for ci in ch.cis if not gc.services.get(ci)), collisions=cols,
        unauthorized_recent=sum(gc.unauthorized.get(ci, 0) for ci in ch.cis),
        stale_cis=sum(1 for ci in ch.cis if ci in gc.stale))
    return assess(inp, policy), cols, svcs


def active_changes(ctx: Ctx, policy: ChangeRiskPolicy, now: datetime) -> list[Change]:
    """Çakışmaya sayılan durumdaki, bitişi geçmemiş değişiklikler (CI'ları çözülmüş)."""
    actives = load(ctx, "cr.state = ANY(%(states)s) AND (coalesce(cr.work_end, cr.end_date) IS NULL "
                        "OR coalesce(cr.work_end, cr.end_date) >= %(since)s)",
                   {"states": list(policy.collision_states), "since": now - timedelta(days=1)},
                   order="coalesce(cr.start_date, cr.work_start) NULLS LAST, cr.number", limit=MAX_ACTIVE)
    resolve_cis(ctx, actives)
    return actives


def visible(ch: Change, gc: Context, ctx: Ctx) -> bool:
    """Değişiklik, CI'larından biri okunabiliyorsa görünür; CI'sı olmayan kayıt yalnız bütün CI'ları okuyabilene."""
    if any(ci in gc.readable for ci in ch.cis):
        return True
    return not ch.cis and ctx.grant("cmdb_ci", "read").allowed


def window_json(w: tuple[datetime, datetime] | None) -> dict[str, Any] | None:
    if w is None:
        return None
    return {"start": w[0].isoformat(), "end": w[1].isoformat(), "text": f"{fmt_local(w[0])} – {fmt_local(w[1])}"}


def head(ch: Change, now: datetime) -> dict[str, Any]:
    return {"sys_id": ch.sys_id, "number": ch.number, "short_description": ch.short_description,
            "type": ch.type, "type_label": TYPE_TR.get(ch.type or "", "—"), "state": ch.state,
            "state_label": STATE_TR.get(ch.state or "", "—"), "approval": ch.approval,
            "approval_label": APPROVAL_TR.get(ch.approval or "", "—"), "window": window_json(ch.window(now)),
            "ci_count": len(ch.cis)}


# ---------------------------------------------------------------------------------------------- planlanan ↔ gözlenen
def verifications(ctx: Ctx, changes: list[Change], now: datetime,
                  tolerance: timedelta) -> dict[str, tuple[dict[str, Any], list[Observation]]]:
    """Değişiklik başına doğrulama ve penceredeki gözlemler (toplu iki sorgu)."""
    out: dict[str, tuple[dict[str, Any], list[Observation]]] = {}
    spans = {ch.sys_id: ch.actual_window(now) for ch in changes}
    live = [ch for ch in changes if spans[ch.sys_id] and ch.state not in ("new", "assess", "authorize", "scheduled")]
    planned = {c for ch in live for c in ch.cis}
    obs: list[Observation] = []
    related: dict[str, set[str]] = defaultdict(set)
    if live:
        lo = min(spans[ch.sys_id][0] for ch in live) - tolerance  # type: ignore[index]
        hi = max(spans[ch.sys_id][1] for ch in live) + tolerance  # type: ignore[index]
        for parent, child in ctx.conn.execute(
                """SELECT parent, child FROM cmdb.cmdb_rel_ci
                    WHERE parent = ANY(%(c)s::bpchar[]) OR child = ANY(%(c)s::bpchar[])""",
                {"c": sorted(planned)}).fetchall():
            related[parent].add(child)
            related[child].add(parent)
        neighbours = {n for c in planned for n in related.get(c, ())} - planned
        rows = ctx.conn.execute(
            """SELECT ci_sys_id, attribute, observed_at, verdict, change_number FROM insight.config_change
                WHERE (change_number = ANY(%(nums)s) OR ci_sys_id = ANY(%(cis)s::bpchar[]))
                  AND observed_at BETWEEN %(lo)s AND %(hi)s
                ORDER BY observed_at""",
            {"nums": [ch.number for ch in live], "cis": sorted(planned | neighbours), "lo": lo, "hi": hi}).fetchall()
        obs = [Observation(ci, a, t, v, n) for ci, a, t, v, n in rows]
    for ch in changes:
        span = spans[ch.sys_id]
        mine: list[Observation] = []
        rel: list[Observation] = []
        if span is not None:
            lo, hi = span[0] - tolerance, span[1] + tolerance
            near = {n for c in ch.cis for n in related.get(c, ())} - set(ch.cis)
            for o in obs:
                if not lo <= o.observed_at <= hi:
                    continue
                if o.change_number == ch.number or o.ci in ch.cis:
                    mine.append(o)
                elif o.ci in near and o.verdict == "unauthorized":
                    rel.append(o)
        out[ch.sys_id] = (verify(ch.number, ch.state, ch.cis, span, mine, rel), mine + rel)
    return out


def now_utc() -> datetime:
    return datetime.now(UTC)
