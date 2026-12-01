"""Hizmet ve birim bazında maliyet (Z1.4b, F3-07, ADR-0069): hizmet, birim ve maliyet merkezi toplamları, kapsama.

Politika yürürlüktekidir (``ctx.policy_md.cost_policy``; panelden değişir, ADR-0067). Dağıtım
``evren_core.cost.allocate`` ile okuma anında yapılır: hizmetten aşağı zincirdeki her CI'ın maliyeti ona dayanan
hizmetlere eşit paylaştırılır; başka bir hizmete ulaşınca durulur. Maliyetler kişinin okuyabildiği CI'lardan
hesaplanır; görülemeyen hizmetin adı yazılmaz, yalnız sayısı ve payı söylenir. Yazmaz.

Maliyeti eksik CI'ların dosyası (``/cost/template``) toplu güncelleme biçimindedir: doldurulup Maliyet sekmesindeki
"Toplu güncelle…" ile geri yüklenir (``/bulk-edits``, uzlaştırmadan geçer).
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from evren_core.audit import safe_cell
from evren_core.cost import allocate, chain_sql
from evren_core.governance import NOT_RETIRED_SQL
from evren_core.metadata import metadata_field_resolver

from ..deps import Ctx, context

router = APIRouter(prefix="/api/v1", tags=["maliyet"])

MAX_SERVICES = 50
MAX_GROUPS = 30
MAX_SCOPE_IDS = 20000
MAX_TEMPLATE_ROWS = 2000   # toplu güncellemenin satır sınırıyla aynı
SCOPES = {"maliyet-eksik": "Maliyeti eksik (hizmet zincirinde)", "maliyet-dagitilmayan": "Maliyeti var, hizmete bağlı değil"}


def _filter(ctx: Ctx) -> tuple[str, list[Any]]:
    f = ctx.read_filter("cmdb_ci", "c")
    return (f"AND ({f[0]})", list(f[1])) if f else ("", [])


def _service_classes(md: Any) -> list[str]:
    return sorted({c for root in md.priority_policy.service_classes if root in md.hierarchy
                   for c in md.hierarchy.descendants(root) | {root}})


def _model(ctx: Ctx) -> dict[str, Any]:
    """Hesabın ham hâli: hizmetler (hepsi; görünürlük ayrı), zincir, CI'lar (okunabilen), dağıtım."""
    md = ctx.policy_md
    pol, prio = md.cost_policy, md.priority_policy
    flt, fparams = _filter(ctx)
    svc_classes = _service_classes(md)
    crit = metadata_field_resolver(md, prio.service_classes[0], "c")(prio.criticality_field).sql
    services = {r[0]: r for r in ctx.conn.execute(
        f"SELECT c.sys_id, c.name, c.sys_class_name, {crit}, c.department FROM cmdb.cmdb_ci c "  # noqa: S608  # nosec B608
        f"WHERE c.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL}", [svc_classes]).fetchall()}
    visible = {r[0] for r in ctx.conn.execute(
        f"SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL} {flt}",  # noqa: S608  # nosec B608
        [svc_classes, *fparams]).fetchall()}
    query, qp = chain_sql(md, prio)
    chain = [(s, ci) for s, ci in ctx.conn.execute(query, qp).fetchall()]
    chain_ids = sorted({ci for _s, ci in chain})
    rows = ctx.conn.execute(
        "SELECT c.sys_id, c.sys_class_name, c.cost, c.cost_cc, c.cost_center, c.name FROM cmdb.cmdb_ci c "  # noqa: S608  # nosec B608
        f"WHERE (c.sys_id = ANY(%s::bpchar[]) OR c.cost IS NOT NULL) AND {NOT_RETIRED_SQL} {flt}",
        [chain_ids, *fparams]).fetchall()
    cis = {r[0]: (r[1], r[2], r[3]) for r in rows}
    extra = {r[0]: (r[4], r[5]) for r in rows}
    expected = pol.expected_classes(md.hierarchy)
    alloc = allocate(pol, services, chain, cis, expected)
    return {"md": md, "policy": pol, "prio": prio, "services": services, "visible": visible, "chain": chain,
            "cis": cis, "extra": extra, "expected": expected, "alloc": alloc}


def _names(ctx: Ctx, table: str, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    q = {"cmn_department": "SELECT sys_id, name FROM ref.cmn_department WHERE sys_id = ANY(%s::bpchar[])",
         "cmn_cost_center": "SELECT sys_id, name FROM ref.cmn_cost_center WHERE sys_id = ANY(%s::bpchar[])"}[table]
    return {sid: name or "(adsız)" for sid, name in ctx.conn.execute(q, (sorted(ids),)).fetchall()}


def _pct(ratio: float | None) -> int | None:
    return None if ratio is None else round(ratio * 100)


@router.get("/cost")
def cost_view(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Maliyet: toplam, dağıtılan ve dağıtılmayan, hizmetler (büyükten küçüğe), birimler ve maliyet merkezleri, kapsama."""
    m = _model(ctx)
    md, pol, alloc = m["md"], m["policy"], m["alloc"]
    labels = {c["name"]: c.get("label_tr") or c["name"] for c in md.classes}
    shown = [s for s in alloc.services.values() if s.sys_id in m["visible"]]
    hidden = [s for s in alloc.services.values() if s.sys_id not in m["visible"]]
    shown.sort(key=lambda s: (-s.total, m["services"][s.sys_id][1] or ""))
    readable_items = ctx.readable_cis({ci for s in shown[:MAX_SERVICES] for ci, _a in s.items[:5]})
    names = {ci: n for ci, (_cc, n) in m["extra"].items()}
    out_services = []
    for s in shown[:MAX_SERVICES]:
        sid, name, cls, crit, dept = m["services"][s.sys_id]
        out_services.append({
            "sys_id": sid, "name": name or "(adsız)", "class_label": labels.get(cls, cls), "criticality": crit,
            "impact": m["prio"].impact_of(crit), "department": dept, "own": round(s.own, 2),
            "shared": round(s.shared, 2), "total": round(s.total, 2), "cis": len(s.items),
            "expected": s.expected, "costed": s.costed, "coverage": _pct(s.coverage),
            "missing": s.expected - s.costed,
            "top": [{"sys_id": ci, "name": names.get(ci) or "(adsız)", "amount": round(a, 2)}
                    for ci, a in s.items[:5] if ci in readable_items]})
    dept_names = _names(ctx, "cmn_department", {m["services"][s.sys_id][4] for s in shown if m["services"][s.sys_id][4]})
    for s in out_services:
        s["department_name"] = dept_names.get(s["department"]) if s["department"] else None
    by_dept: dict[str | None, list[float]] = defaultdict(lambda: [0.0, 0])
    for s in shown:
        g = by_dept[m["services"][s.sys_id][4]]
        g[0] += s.total
        g[1] += 1
    departments = sorted(({"id": k, "name": dept_names.get(k) if k else None, "amount": round(v[0], 2),
                           "services": int(v[1])} for k, v in by_dept.items()),
                         key=lambda d: (-d["amount"], d["name"] or "￿"))[:MAX_GROUPS]
    by_cc: dict[str | None, list[float]] = defaultdict(lambda: [0.0, 0])
    for ci, (_cls, cost, cc) in m["cis"].items():
        if cost is not None and pol.counts(cc):
            g = by_cc[m["extra"][ci][0]]
            g[0] += float(cost)
            g[1] += 1
    cc_names = _names(ctx, "cmn_cost_center", {k for k in by_cc if k})
    cost_centers = sorted(({"id": k, "name": cc_names.get(k) if k else None, "amount": round(v[0], 2),
                            "cis": int(v[1])} for k, v in by_cc.items()),
                          key=lambda d: (-d["amount"], d["name"] or "￿"))[:MAX_GROUPS]
    coverage = _pct(alloc.coverage)
    money = lambda v: f"{v:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")  # noqa: E731
    if alloc.costed_cis == 0:
        summary = ("Henüz maliyet girilmemiş. Maliyeti eksik CI'ların dosyasını indirip doldurun ve \"Toplu güncelle…\" "
                   "ile yükleyin.")
    else:
        carrying = sum(1 for s in alloc.services.values() if s.total > 0)
        summary = (f"{pol.period_tr} toplam {money(alloc.total)} {pol.currency}. {carrying} hizmete "
                   f"{money(alloc.allocated)} {pol.currency} dağıtıldı; {money(alloc.unallocated)} {pol.currency} "
                   "hiçbir hizmete bağlı değil.")
        if coverage is not None and coverage < 100:
            summary += (f" Hizmet zincirlerinde maliyeti beklenen CI'ların %{coverage}'inde maliyet var; toplamlar "
                        "eksik olabilir.")
    return {
        "summary": summary, "currency": pol.currency, "period": pol.period, "period_tr": pol.period_tr,
        "totals": {"total": round(alloc.total, 2), "allocated": round(alloc.allocated, 2),
                   "unallocated": round(alloc.unallocated, 2), "unallocated_cis": alloc.unallocated_cis,
                   "hidden": round(sum(s.total for s in hidden), 2), "costed_cis": alloc.costed_cis},
        "coverage": {"pct": coverage, "expected": alloc.expected, "costed": alloc.expected_costed,
                     "missing": alloc.expected - alloc.expected_costed,
                     "classes": [labels.get(c, c) for c in pol.expected]},
        "other_currency": [{"currency": k, "cis": v} for k, v in sorted(alloc.other_currency.items())],
        "services": out_services, "services_total": len(shown), "services_hidden": len(hidden),
        "departments": departments, "cost_centers": cost_centers,
        "can": {"policy": ctx.grant("policy", "policy_draft").allowed,
                "edit": ctx.grant("cmdb_ci", "write").allowed or ctx.grant("cmdb_ci", "write").conditional},
        "note": "Maliyet CI'ın Maliyet alanından gelir; ortak altyapının maliyeti ona dayanan hizmetlere eşit "
                "paylaştırılır. Hizmetten hizmete dağıtım yapılmaz: maliyet en yakın hizmette kalır.",
    }


def _scope_ids(ctx: Ctx, scope: str) -> list[str] | None:
    """CI listesi kapsamının CI'ları: ``maliyet-eksik`` (zincirde, beklenen sınıfta, sayılan maliyeti yok; hizmete
    göre daraltılabilir: ``maliyet-eksik.<hizmet>``) ve ``maliyet-dagitilmayan``. Tanımsızsa ``None``."""
    base, _, svc = scope.partition(".")
    if base not in SCOPES or (svc and base != "maliyet-eksik"):
        return None
    m = _model(ctx)
    pol, cis = m["policy"], m["cis"]
    if base == "maliyet-dagitilmayan":
        held = {ci for _s, ci in m["chain"]}
        return sorted(ci for ci, (cls, cost, cc) in cis.items()
                      if cost is not None and pol.counts(cc) and ci not in held and ci not in m["services"])
    if svc and svc not in m["visible"]:
        return []
    return sorted({ci for s, ci in m["chain"] if (not svc or s == svc) and ci in cis and ci not in m["services"]
                   and cis[ci][0] in m["expected"] and not (cis[ci][1] is not None and pol.counts(cis[ci][2]))})


def scope_sql(ctx: Ctx, scope: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
    ids = _scope_ids(ctx, scope)
    if ids is None:
        return None
    return f"{alias}.sys_id = ANY(%s::bpchar[])", [ids[:MAX_SCOPE_IDS]]


def scope_label(ctx: Ctx, scope: str) -> str | None:
    base, _, svc = scope.partition(".")
    if base not in SCOPES:
        return None
    if svc and ctx.readable_cis({svc}):
        row = ctx.conn.execute("SELECT name FROM cmdb.cmdb_ci WHERE sys_id = %s", (svc,)).fetchone()
        return f"Maliyeti eksik: {row[0] if row else svc}"
    return SCOPES[base]


@router.get("/cost/template")
def cost_template(scope: str = Query("maliyet-eksik", max_length=80, pattern=r"^[a-z0-9.-]+$"),
                  ctx: Ctx = Depends(context)) -> Response:
    """Toplu güncelleme dosyası (CSV, ``;`` ayraçlı, UTF-8 BOM): ``sys_id``, bilgi sütunları (yüklemede yok sayılır),
    ``cost`` ve ``cost_cc``. Hücreler formül olarak yorumlanmaz (``safe_cell``)."""
    ids = _scope_ids(ctx, scope)
    if ids is None:
        from ..errors import ApiError
        raise ApiError(400, "gecersiz_kapsam", "Kapsam tanımsız.", [{"izinli": [*SCOPES, "maliyet-eksik.<hizmet>"]}])
    pol = ctx.policy_md.cost_policy
    labels = {c["name"]: c.get("label_tr") or c["name"] for c in ctx.policy_md.classes}
    rows = ctx.conn.execute("SELECT sys_id, name, sys_class_name, cost, cost_cc FROM cmdb.cmdb_ci "
                            "WHERE sys_id = ANY(%s::bpchar[]) ORDER BY sys_class_name, name, sys_id LIMIT %s",
                            (ids, MAX_TEMPLATE_ROWS)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["sys_id", "Ad (bilgi)", "Sınıf (bilgi)", "cost", "cost_cc"])
    for sid, name, cls, cost, cc in rows:
        w.writerow([sid, safe_cell(name or ""), safe_cell(labels.get(cls, cls)),
                    "" if cost is None else f"{cost}", cc or pol.currency])
    ctx.security_event("cost_template", "allow", "cmdb_ci", {"scope": scope, "rows": len(rows)})
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="maliyet-eksik.csv"',
                             "Cache-Control": "no-store"})
