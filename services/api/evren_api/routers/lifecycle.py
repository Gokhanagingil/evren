"""Yaşam sonu radarı (Z1.4, F3-07, ADR-0068): desteği biten veya bitmek üzere olan bileşenler ve taşıdıkları hizmetler.

Ürün kataloğu yürürlükteki politikadır (``ctx.policy_md.lifecycle_policy``; panelden değişir, ADR-0067). Eşleme SQL
ile yapılır (``evren_core.lifecycle.classify_sql``; Python eşlemesiyle aynı anlam). Sayılar kişinin okuyabildiği
CI'lardan; görülemeyen hizmetin adı yazılmaz, yalnız sayılır. Yazmaz.
"""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from evren_core.governance import NOT_RETIRED_SQL, not_retired_sql
from evren_core.lifecycle import KIND_TR, STATE_TR, classify_sql
from evren_core.metadata import metadata_field_resolver
from evren_core.priority import services_sql

from ..deps import Ctx, context

router = APIRouter(prefix="/api/v1", tags=["yaşam sonu"])

RISKY = ("ended", "ending")
ORDER = {"ended": 0, "ending": 1, "extended": 2, "supported": 3}
MAX_RISKY_CIS = 5000
MAX_SERVICES = 30
MAX_UNMATCHED = 12
#: CI listesinde ayrıntıya iniş: durum kapsamları ve ürün kapsamı (``yasam-sonu.<ürün>``)
SCOPES = {"yasam-sonu-bitti": ("Desteği bitmiş", ("ended",)), "yasam-sonu-bitiyor": ("Desteği bitiyor", ("ending",))}


def today() -> Any:
    return datetime.now(UTC).date()


def _classes(md: Any, roots: list[str]) -> list[str]:
    return sorted({d for c in roots if c in md.hierarchy for d in md.hierarchy.descendants(c) | {c}})


def scope_sql(ctx: Ctx, scope: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
    """CI listesi kapsamı: durum (``yasam-sonu-bitti``, ``yasam-sonu-bitiyor``) ya da ürün (``yasam-sonu.<kimlik>``).
    Tanımsızsa ``None``."""
    md = ctx.policy_md
    pol = md.lifecycle_policy
    if scope in SCOPES:
        ids = [p.id for p in pol.in_states(SCOPES[scope][1], today())]
    elif scope.startswith("yasam-sonu.") and any(p.id == scope[11:] for p in pol.products):
        ids = [scope[11:]]
    else:
        return None
    cls_sql, params = classify_sql(md, pol.products, alias)
    # Radar sayıları emekliyi saymaz; listesi de saymaz (C1.10)
    return f"{cls_sql} = ANY(%s) AND {not_retired_sql(alias)}", [*params, ids]


def scope_label(ctx: Ctx, scope: str) -> str | None:
    if scope in SCOPES:
        return SCOPES[scope][0]
    p = next((p for p in ctx.policy_md.lifecycle_policy.products if scope == f"yasam-sonu.{p.id}"), None)
    return f"Yaşam sonu: {p.label}" if p else None


def ci_lifecycle(ctx: Ctx, sys_id: str, cls: str) -> dict[str, Any] | None:
    """CI ayrıntısındaki yaşam döngüsü satırı: ürün ve durum; sınıf katalogda yoksa ``None``."""
    md = ctx.policy_md
    pol = md.lifecycle_policy
    if not pol.enabled or cls not in _classes(md, pol.classes()):
        return None
    cls_sql, params = classify_sql(md, pol.products)
    pid = ctx.conn.execute(f"SELECT {cls_sql} FROM cmdb.cmdb_ci c WHERE c.sys_id = %s",  # noqa: S608  # nosec B608
                           [*params, sys_id]).fetchone()[0]
    product = next((p for p in pol.products if p.id == pid), None)
    if product is None:
        return {"state": "unknown", "state_tr": STATE_TR["unknown"]}
    return product.to_json(today(), pol.warn_months)


def _filter(ctx: Ctx) -> tuple[str, list[Any]]:
    f = ctx.read_filter("cmdb_ci", "c")
    return (f"AND ({f[0]})", list(f[1])) if f else ("", [])


@router.get("/lifecycle")
def radar(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Radar: duruma göre CI sayıları, ürünler, risk taşıyan hizmetler, kataloğa eşlenmeyen değerler."""
    flt, fparams = _filter(ctx)
    md = ctx.policy_md
    pol = md.lifecycle_policy
    now = today()
    by_id = {p.id: p for p in pol.products}
    classes = _classes(md, pol.classes())
    counts = dict.fromkeys([*ORDER, "unknown"], 0)
    per_product: Counter[str] = Counter()
    risky_cis: list[tuple[str, str]] = []
    unmatched: list[dict[str, Any]] = []
    if pol.enabled:
        cls_sql, cparams = classify_sql(md, pol.products)
        base = (f"FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL} {flt}")
        for pid, n in ctx.conn.execute(
                f"SELECT p, count(*) FROM (SELECT {cls_sql} AS p {base}) x GROUP BY p",  # noqa: S608  # nosec B608
                [*cparams, classes, *fparams]).fetchall():
            if pid is None:
                counts["unknown"] += n
            else:
                per_product[pid] += n
                counts[by_id[pid].state(now, pol.warn_months)] += n
        risky_ids = [p.id for p in pol.in_states(RISKY, now)]
        if risky_ids:
            risky_cis = [tuple(r) for r in ctx.conn.execute(  # type: ignore[misc]
                f"SELECT sys_id, p FROM (SELECT c.sys_id, {cls_sql} AS p {base}) x WHERE p = ANY(%s) "  # noqa: S608  # nosec B608
                "ORDER BY sys_id LIMIT %s", [*cparams, classes, *fparams, risky_ids, MAX_RISKY_CIS]).fetchall()]
        unmatched = _unmatched(ctx, md, pol, cls_sql, cparams, flt, fparams)
    visible, hidden, unlinked = _services(ctx, md, risky_cis, by_id, now, pol.warn_months)
    services = visible[:MAX_SERVICES]
    products = sorted((p.to_json(now, pol.warn_months) | {"cis": per_product.get(p.id, 0), "scope": f"yasam-sonu.{p.id}"}
                       for p in pol.products), key=lambda x: (ORDER[x["state"]], x["cis"] == 0, x["end"], x["label"]))
    rule = ctx.conn.execute("SELECT sys_id, name, state FROM insight.quality_rule WHERE check_kind = 'lifecycle_risk' "
                            "ORDER BY state = 'active' DESC, name LIMIT 1").fetchone()
    critical = sum(1 for s in visible if s["impact"] == 1)
    risky_n = counts["ended"] + counts["ending"]
    if not pol.enabled:
        summary = "Yaşam sonu kataloğu boş: Politikalar → Yaşam sonu kataloğuna ürün ekleyin."
    elif risky_n == 0:
        summary = "Desteği biten ya da bitmek üzere olan CI yok."
    elif len(visible) + hidden == 0:
        summary = (f"{counts['ended']} CI'ın desteği bitti, {counts['ending']} CI'ın desteği {pol.warn_months} ay "
                   "içinde bitiyor; bunlara dayanan hizmet bulunamadı (hiçbir hizmete bağlı değiller, etkileri "
                   "bilinmiyor).")
    else:
        summary = (f"{counts['ended']} CI'ın desteği bitti, {counts['ending']} CI'ın desteği {pol.warn_months} ay "
                   f"içinde bitiyor; {len(visible) + hidden} hizmet bunlara dayanıyor"
                   + (f" ({critical} tanesi en kritik düzeyde)." if critical else "."))
    return {
        "summary": summary, "today": now.isoformat(), "warn_months": pol.warn_months, "counts": counts,
        "counts_tr": {k: STATE_TR[k] for k in counts}, "products": products, "services": services,
        "services_total": len(visible), "services_hidden": hidden, "risky_unlinked": unlinked,
        "risky_truncated": len(risky_cis) >= MAX_RISKY_CIS,
        "unmatched": unmatched,
        "rule": {"id": rule[0], "name": rule[1], "state": rule[2]} if rule else None,
        "can": {"policy": ctx.grant("policy", "policy_draft").allowed},
        "note": "Destek bitişleri kurum politikasıdır: üreticinin tarihi kurumun ek sözleşmesiyle değişebilir. "
                "Katalogda olmayan ürünler \"Kataloğa eşlenmedi\" sayılır.",
    }


def _services(ctx: Ctx, md: Any, risky: list[tuple[str, str]], by_id: dict[str, Any], now: Any,
              warn: int) -> tuple[list[dict[str, Any]], int, int]:
    """Riskli CI'ların etki zinciriyle taşıdığı hizmetler (P1.4 hizmet zinciri sorgusu). Döner: (görülebilen
    hizmetler, görülemeyen hizmet sayısı, hiçbir hizmete bağlı olmayan riskli CI sayısı)."""
    if not risky:
        return [], 0, 0
    prio = md.priority_policy
    query, qp = services_sql(md, prio)
    product_of = dict(risky)
    agg: dict[str, dict[str, Any]] = {}
    linked: set[str] = set()
    for start, sid, name, cls, crit, _depth in ctx.conn.execute(query, {**qp, "starts": list(product_of)}).fetchall():
        linked.add(start)
        p = by_id[product_of[start]]
        a = agg.setdefault(sid, {"sys_id": sid, "name": name or "(adsız)", "class": cls, "criticality": crit,
                                 "impact": prio.impact_of(crit), "cis": set(), "products": {}, "worst": "supported",
                                 "end": None})
        a["cis"].add(start)
        a["products"][p.id] = p.label
        st = p.state(now, warn)
        if ORDER[st] < ORDER[a["worst"]]:
            a["worst"] = st
        if a["end"] is None or p.end < a["end"]:
            a["end"] = p.end
    readable = ctx.readable_cis(set(agg))
    labels = {c["name"]: c.get("label_tr") or c["name"] for c in md.classes}
    out = [{"sys_id": a["sys_id"], "name": a["name"], "class_label": labels.get(a["class"], a["class"]),
            "criticality": a["criticality"], "impact": a["impact"], "cis": len(a["cis"]),
            "products": sorted(a["products"].values()), "worst": a["worst"], "worst_tr": STATE_TR[a["worst"]],
            "end": a["end"].isoformat()} for a in agg.values() if a["sys_id"] in readable]
    out.sort(key=lambda s: (s["impact"] or 9, ORDER[s["worst"]], s["end"], s["name"].casefold()))
    return out, len(agg) - len(out), len(product_of) - len(linked)


def _unmatched(ctx: Ctx, md: Any, pol: Any, cls_sql: str, cparams: list[Any], flt: str,
               fparams: list[Any]) -> list[dict[str, Any]]:
    """Kataloğa eşlenmeyen değerler (katalog bakımı için): işletim sistemi adı ya da yazılım sınıfı ve sürümü."""
    out: list[dict[str, Any]] = []
    labels = {c["name"]: c.get("label_tr") or c["name"] for c in md.classes}
    if any(p.kind == "os" for p in pol.products):
        computers = _classes(md, ["cmdb_ci_computer"])
        os_expr = metadata_field_resolver(md, "cmdb_ci_computer", "c")("os").sql
        for value, n in ctx.conn.execute(
                f"SELECT {os_expr}, count(*) FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608
                f"AND {NOT_RETIRED_SQL} {flt} AND {cls_sql} IS NULL AND {os_expr} IS NOT NULL GROUP BY 1 "
                "ORDER BY 2 DESC, 1 LIMIT %s", [computers, *fparams, *cparams, MAX_UNMATCHED]).fetchall():
            out.append({"kind": "os", "kind_tr": KIND_TR["os"], "value": value, "cis": n})
    software = sorted({c for p in pol.products if p.kind == "software" for c in p.classes})
    if software:
        ver = metadata_field_resolver(md, "cmdb_ci_appl", "c")("version").sql
        for cls, value, n in ctx.conn.execute(
                f"SELECT c.sys_class_name, {ver}, count(*) FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608
                f"AND {NOT_RETIRED_SQL} {flt} AND {cls_sql} IS NULL GROUP BY 1, 2 ORDER BY 3 DESC, 1 LIMIT %s",
                [_classes(md, software), *fparams, *cparams, MAX_UNMATCHED]).fetchall():
            out.append({"kind": "software", "kind_tr": KIND_TR["software"],
                        "value": f"{labels.get(cls, cls)} {value or '(sürüm yok)'}", "cis": n})
    # Katalogda hiç satırı olmayan yazılım sınıfları (ör. web sunucusu yazılımı): katalog boşluğu
    appl = _classes(md, ["cmdb_ci_appl"])
    covered = set(_classes(md, software))
    missing = [c for c in appl if c not in covered]
    if missing:
        for cls, n in ctx.conn.execute(
                f"SELECT c.sys_class_name, count(*) FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608
                f"AND {NOT_RETIRED_SQL} {flt} GROUP BY 1 ORDER BY 2 DESC LIMIT %s",
                [missing, *fparams, MAX_UNMATCHED]).fetchall():
            out.append({"kind": "class", "kind_tr": "Katalogda olmayan yazılım", "value": labels.get(cls, cls),
                        "cis": n})
    return out
