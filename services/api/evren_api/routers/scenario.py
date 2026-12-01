""""Ya şöyle olursa?" (Z1.2, F3-08, ADR-0066): kesinti senaryosu ve tek hata noktaları.

Yalnız okur. Senaryo: seçilen CI'lar ve/veya bir konumdaki bütün CI'lar düşerse hangi hizmetler kesilir, hangileri kapasite
kaybıyla çalışır (yedekli grup), hangi CI'lar etkilenir. Mantık ``evren_core.scenario``'dadır; bu modül grafı toplu okur
(etki yönünde, düzey düzey; düğüm ve derinlik sınırlı).

Görme yetkisi: senaryoya adıyla eklenen CI okunabilir olmalı. Konum seçilince konumdaki bütün CI'lar sayılır (görülemeyenler
de); görülemeyen CI ve hizmetin adı yazılmaz, sayıları söylenir. Sonuç bütün graftan hesaplanır: gizli bir katman
etkilenen hizmeti saklamamalı.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.encoded_query import QueryError
from evren_core.metadata import metadata_field_resolver
from evren_core.scenario import (
    STATE_TR,
    chain,
    confidence,
    dependency_path,
    method_text,
    propagate,
    recommendations,
    single_points,
    summary_sentence,
)

from ..deps import Ctx, context
from ..errors import ApiError
from .impact import SERVICE_ROOTS

router = APIRouter(prefix="/api/v1", tags=["senaryo"])

MAX_NAMED = 50
_RETIRED = "(coalesce(c.life_cycle_stage, '') = 'End of Life' OR coalesce(c.install_status, 0) = 7)"
NOTE = ("Kullanıcı sayısı CMDB'de yok; tahmin edilmez. Etkilenen hizmetlerin sahibi ve destek grubu gösterilir. "
        "Yedekli grup (küme) dışında her bağımlılık zorunlu sayılır.")


def _valid_id(v: str) -> bool:
    return len(v) == 32 and all(x in "0123456789abcdef" for x in v)


def _kinds(ctx: Ctx) -> tuple[list[str], list[str]]:
    """Etki taşıyan ilişki tipleri: ``parent`` (ebeveyn çocuğa bağımlı) ve ``child`` (çocuk ebeveyne bağımlı)."""
    dirs = ctx.state.metadata.impact_directions
    return [t for t, d in dirs.items() if d == "parent"], [t for t, d in dirs.items() if d == "child"]


def _edges(ctx: Ctx, nodes: list[str], *, up: bool) -> list[tuple[str, str]]:
    """(bağımlı, bağımlılık) kenarları. ``up``: düğümlere bağımlı olanlar; değilse düğümlerin bağımlılıkları."""
    pk, ck = _kinds(ctx)
    if up:  # düğüm bağımlılıktır
        q = """SELECT r.parent, r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                WHERE t.name = ANY(%(pk)s) AND r.child = ANY(%(n)s::bpchar[])
               UNION ALL
               SELECT r.child, r.parent FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                WHERE t.name = ANY(%(ck)s) AND r.parent = ANY(%(n)s::bpchar[])"""
    else:  # düğüm bağımlıdır
        q = """SELECT r.parent, r.child FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                WHERE t.name = ANY(%(pk)s) AND r.parent = ANY(%(n)s::bpchar[])
               UNION ALL
               SELECT r.child, r.parent FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                WHERE t.name = ANY(%(ck)s) AND r.child = ANY(%(n)s::bpchar[])"""
    return [(a, b) for a, b in ctx.conn.execute(q, {"pk": pk, "ck": ck, "n": nodes}).fetchall()]


def _walk(ctx: Ctx, starts: set[str], *, up: bool, max_nodes: int, max_depth: int) -> tuple[dict[str, set[str]], dict[str, int], bool]:
    """Düzey düzey yürüyüş. Dönüş: bağımlı → bağımlılıklar, düğüm → derinlik, sınıra ulaşıldı mı."""
    deps: dict[str, set[str]] = defaultdict(set)
    depth = dict.fromkeys(starts, 0)
    frontier = set(starts)
    truncated = False
    for level in range(1, max_depth + 1):
        if not frontier:
            break
        new: set[str] = set()
        for dependent, dependency in _edges(ctx, sorted(frontier), up=up):
            deps[dependent].add(dependency)
            nxt = dependent if up else dependency
            if nxt not in depth:
                depth[nxt] = level
                new.add(nxt)
        if len(depth) > max_nodes:
            truncated = True
            break
        frontier = new
    else:
        truncated = bool(frontier) and bool(_edges(ctx, sorted(frontier), up=up))
    return deps, depth, truncated


def _info(ctx: Ctx, ids: list[str], stale_days: int = 30) -> dict[str, dict[str, Any]]:
    md = ctx.state.metadata
    prio = md.priority_policy
    try:
        crit = metadata_field_resolver(md, "cmdb_ci_service", "c")(prio.criticality_field).sql
    except QueryError:
        crit = "NULL"
    rows = ctx.conn.execute(
        # Kritiklik alanı sözlükten çözülür, emeklilik koşulu sabit; değerler parametre
        f"""SELECT c.sys_id, c.name, c.sys_class_name, c.used_for, {crit}, {_RETIRED}, u.name, g.name,
                   c.last_discovered < now() - make_interval(days => %(stale)s)
              FROM cmdb.cmdb_ci c
              LEFT JOIN ref.sys_user u ON u.sys_id = c.owned_by
              LEFT JOIN ref.sys_user_group g ON g.sys_id = c.support_group
             WHERE c.sys_id = ANY(%(ids)s::bpchar[])""", {"ids": ids, "stale": stale_days}).fetchall()  # noqa: S608  # nosec B608
    return {sid: {"sys_id": sid, "name": name or "(adsız)", "class": cls, "used_for": uf, "criticality": cr,
                  "retired": bool(ret), "owner": own, "support_group": grp, "stale": bool(stale)}
            for sid, name, cls, uf, cr, ret, own, grp, stale in rows}


def _members_total(ctx: Ctx, groups: list[str]) -> dict[str, int]:
    """Yedekli grubun çalışabilecek (emekli olmayan) bütün üyeleri: yayılımda görülmeyenler de sayılır."""
    if not groups:
        return {}
    pk, ck = _kinds(ctx)
    return dict(ctx.conn.execute(
        # Yalnız sabit emeklilik koşulu biçimlenir; değerler parametre
        f"""SELECT x.g, count(DISTINCT x.m) FROM (
              SELECT r.parent AS g, r.child AS m FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
               WHERE t.name = ANY(%(pk)s) AND r.parent = ANY(%(g)s::bpchar[])
              UNION ALL
              SELECT r.child, r.parent FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
               WHERE t.name = ANY(%(ck)s) AND r.child = ANY(%(g)s::bpchar[])) x
             JOIN cmdb.cmdb_ci c ON c.sys_id = x.m
            WHERE NOT {_RETIRED} GROUP BY x.g""", {"pk": pk, "ck": ck, "g": groups}).fetchall())  # noqa: S608  # nosec B608


def _service_classes(ctx: Ctx) -> set[str]:
    h = ctx.state.metadata.hierarchy
    return {c for root in SERVICE_ROOTS if root in h for c in h.descendants(root) | {root}}


def _need_read(ctx: Ctx) -> None:
    """CI okuma izni (kök sınıfta ya da bir alt sınıfta; koşullu da olur). Adları gösterilecek CI'lar ayrıca süzülür."""
    for c in ctx.state.metadata.hierarchy.descendants("cmdb_ci") | {"cmdb_ci"}:
        g = ctx.grant(c, "read")
        if g.allowed or g.conditional:
            return
    ctx.require("cmdb_ci", "read")


@router.get("/scenario")
def scenario(ctx: Ctx = Depends(context), ci: list[str] = Query([], max_length=MAX_NAMED),
             location: str | None = Query(None, max_length=32)) -> dict[str, Any]:
    """Senaryo: seçilen CI'lar ve/veya konumdaki bütün CI'lar düşerse etkilenen hizmetler ve CI'lar."""
    _need_read(ctx)
    md = ctx.state.metadata
    policy = md.redundancy_policy
    if any(not _valid_id(c) for c in ci) or (location is not None and not _valid_id(location)):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    failed: set[str] = set()
    named = dict(ctx.conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                  (sorted(set(ci)),)).fetchall()) if ci else {}
    for c in dict.fromkeys(ci):
        if c not in named:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        ctx.require_record(named[c], "read", c)
        failed.add(c)
    loc = None
    if location:
        row = ctx.conn.execute("SELECT sys_id, name FROM ref.cmn_location WHERE sys_id = %s", (location,)).fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Konum bulunamadı.")
        loc = {"sys_id": row[0], "name": row[1]}
        at = [r[0] for r in ctx.conn.execute(
            f"SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE c.location = %s AND NOT {_RETIRED} LIMIT %s",  # noqa: S608  # nosec B608 - sabit koşul
            (location, policy.max_scenario_cis + 1)).fetchall()]
        failed |= set(at)
    if not failed:
        raise ApiError(400, "senaryo_bos", "Senaryoda CI yok: en az bir CI ya da CI'ı olan bir konum seçin.")
    if len(failed) > policy.max_scenario_cis:
        raise ApiError(400, "senaryo_buyuk", f"Senaryo çok büyük (en çok {policy.max_scenario_cis} CI); konumu daraltın.")
    deps, depth, truncated = _walk(ctx, failed, up=True, max_nodes=policy.max_nodes, max_depth=policy.max_depth)
    info = _info(ctx, sorted(depth), policy.stale_days)
    live = {n for n in depth if n in info and (n in failed or not info[n]["retired"])}
    deps = {n: {d for d in ds if d in live} for n, ds in deps.items() if n in live}
    groups = policy.group_classes(md.hierarchy)
    group_min = {n: groups[info[n]["class"]] for n in live if info[n]["class"] in groups}
    totals = _members_total(ctx, sorted(group_min))
    outcome = propagate(failed, deps, group_min, totals)
    state = outcome.state
    readable = ctx.readable_cis(set(state))
    svc_classes = _service_classes(ctx)
    prio = md.priority_policy
    pres = ctx.state.presenter

    def row(n: str) -> dict[str, Any]:
        i = info[n]
        return {"sys_id": n, "name": i["name"], "class_label": pres.class_label(i["class"]), "state": state[n],
                "state_tr": STATE_TR[state[n]], "criticality": i["criticality"], "impact": prio.impact_of(i["criticality"]),
                "production": i["used_for"] == "Production", "owner": i["owner"], "support_group": i["support_group"],
                "depth": depth.get(n, 0)}

    def step(n: str) -> dict[str, Any]:
        """Gerekçe zincirinin bir halkası; görülemeyen CI'ın adı yazılmaz."""
        st = "failed" if n in failed else state.get(n)
        out: dict[str, Any] = {"state": st, "state_tr": "Senaryoda düşüyor" if st == "failed" else STATE_TR.get(st or "", "")}
        if n in readable and n in info:
            out.update(sys_id=n, name=info[n]["name"], class_label=pres.class_label(info[n]["class"]))
        else:
            out.update(sys_id=None, name="görme yetkiniz dışındaki bir CI", class_label=None)
        if n in outcome.groups:
            d, t, m = outcome.groups[n]
            out["note"] = f"{t} üyeden {d} tanesi düşüyor; en az {m} üye gerekir"
        return out

    def reason(n: str, path: list[str]) -> str:
        """Kısa gerekçe: kesilme ya da kapasite kaybının nedeni (zincirin ilk ve belirleyici halkası)."""
        start = step(path[0])["name"] if path else "senaryodaki bir CI"
        grp = next((g for g in path if g in outcome.groups), None)
        if state[n] == "degraded" and grp is not None:
            d, t, m = outcome.groups[grp]
            return (f"{step(grp)['name']} kümesinde {t} üyeden {d} tanesi düşüyor; en az {m} üye çalıştığı için hizmet "
                    "kesilmiyor, kapasitesi azalıyor.")
        if grp is not None:
            d, t, m = outcome.groups[grp]
            return (f"{step(grp)['name']} kümesinde {t} üyeden {d} tanesi düşüyor; en az {m} gerekirken kalan üye "
                    "yetmiyor.")
        hops = len(path) - 2
        return (f"{start} düşüyor ve hizmet ona {'doğrudan' if hops <= 0 else f'{hops} ara CI üzerinden'} bağlı; "
                "zincirde yedekli grup yok.")

    services = [n for n in state if n in info and info[n]["class"] in svc_classes and n not in failed]
    rows_svc = []
    for n in services:
        if n not in readable:
            continue
        path = chain(n, outcome, failed)
        rows_svc.append({**row(n), "reason": reason(n, path), "path": [step(x) for x in path]})
    visible_svc = sorted(rows_svc, key=lambda r: (r["state"] != "down", r["impact"] or 9, r["name"].casefold()))
    down_svc = [n for n in services if state[n] == "down"]
    rated = [(prio.impact_of(info[n]["criticality"]), n) for n in down_svc]
    rated = [(i, n) for i, n in rated if i is not None]
    top = min(rated, key=lambda x: (x[0], info[x[1]]["name"].casefold()))[1] if rated else None
    # Hiçbir hizmete ulaşmayan senaryo CI'ları: bağımlılık yönünde hizmetlerden aşağı inilerek bulunur
    with_service: set[str] = set()
    stack = list(services)
    while stack:
        n = stack.pop()
        for d in deps.get(n, ()):
            if d not in with_service:
                with_service.add(d)
                stack.append(d)
    failed_infra = [f for f in failed if f in info and info[f]["class"] not in svc_classes]
    unlinked_ids = [f for f in failed_infra if f not in with_service]
    unlinked = len(unlinked_ids)
    group_rows = [{**row(n), "members_down": outcome.groups.get(n, (0, 0, 0))[0],
                   "members_total": outcome.groups.get(n, (0, max(totals.get(n, 0), len(deps.get(n, ()))), 0))[1],
                   "min_up": group_min[n]}
                  for n in group_min if n in state and n in readable]
    hidden = sum(1 for n in state if n not in readable)
    affected = [n for n in state if n not in failed]
    degraded_svc = [n for n in services if state[n] == "degraded"]
    no_crit = sum(1 for n in services if info[n]["criticality"] is None)
    stale = sum(1 for n in state if n in info and info[n]["stale"] and info[n]["class"] not in svc_classes)
    support_groups = {info[n]["support_group"] for n in services if info[n]["support_group"]}
    summary = summary_sentence(
        failed=len(failed), down=len(down_svc), degraded=len(degraded_svc),
        production_down=sum(1 for n in down_svc if info[n]["used_for"] == "Production"),
        top=info[top]["name"] if top and top in readable else (None if not top else "görme yetkiniz dışındaki bir hizmet"),
        top_criticality=info[top]["criticality"] if top and top in readable else None,
        hidden=hidden, unlinked=unlinked, truncated=truncated)
    conf = confidence(failed_infra=len(failed_infra), unlinked=unlinked, stale=stale, stale_days=policy.stale_days,
                      services=len(services), services_no_crit=no_crit, redundancy_known=bool(group_min),
                      services_down=len(down_svc), truncated=truncated)
    by_class = Counter(pres.class_label(info[n]["class"]) for n in failed if n in info)

    def brief(ids: list[str]) -> list[dict[str, Any]]:
        out = [{"sys_id": n, "name": info[n]["name"], "class_label": pres.class_label(info[n]["class"]),
                "state": state.get(n), "state_tr": STATE_TR.get(state.get(n, ""), "")}
               for n in ids if n in readable and n in info]
        return sorted(out, key=lambda r: (r["class_label"], r["name"].casefold()))[:100]

    other = [n for n in affected if n not in set(services) and n not in group_min]
    return {
        "scenario": {"cis": len(failed), "location": loc,
                     "named": [row(n) for n in sorted(failed, key=lambda x: info.get(x, {}).get("name") or "")
                               if n in readable and n in info][:20],
                     "by_class": [{"class_label": k, "count": v} for k, v in by_class.most_common()],
                     "method": method_text(policy.max_depth)},
        "summary": summary, "confidence": conf.to_json(),
        "recommendations": recommendations(services_down=len(down_svc), services_degraded=len(degraded_svc),
                                           support_groups=len(support_groups), unlinked=unlinked,
                                           services_no_crit=no_crit, redundancy_known=bool(group_min)),
        "services": visible_svc, "services_hidden": sum(1 for n in services if n not in readable),
        "groups": sorted(group_rows, key=lambda r: (r["state"] != "down", r["name"].casefold())),
        "affected_other": brief(other), "unlinked_cis": brief(unlinked_ids),
        "counts": {"failed": len(failed), "affected_down": sum(1 for n in affected if state[n] == "down"),
                   "affected_degraded": sum(1 for n in affected if state[n] == "degraded"),
                   "services_down": len(down_svc), "services_degraded": len(degraded_svc),
                   "hidden": hidden, "unlinked": unlinked, "stale": stale, "services_no_criticality": no_crit},
        "truncated": truncated, "redundancy_known": bool(group_min), "note": NOTE,
    }


@router.get("/ci/{sys_id}/spof")
def single_points_of_failure(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Tek hata noktaları: hizmetin bağımlılıklarından tek başına düştüğünde hizmeti kesenler."""
    if not _valid_id(sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    row = ctx.conn.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    ctx.require_record(row[0], "read", sys_id)
    if row[0] not in _service_classes(ctx):
        return {"sys_id": sys_id, "applicable": False, "items": [], "hidden": 0,
                "text": "Tek hata noktası araması hizmetler ve iş uygulamaları içindir."}
    md = ctx.state.metadata
    policy = md.redundancy_policy
    deps, depth, truncated = _walk(ctx, {sys_id}, up=False, max_nodes=policy.spof_nodes, max_depth=policy.max_depth)
    info = _info(ctx, sorted(depth))
    live = {n for n in depth if n in info and (n == sys_id or not info[n]["retired"])}
    deps = {n: {d for d in ds if d in live} for n, ds in deps.items() if n in live}
    groups = policy.group_classes(md.hierarchy)
    group_min = {n: groups[info[n]["class"]] for n in live if info[n]["class"] in groups}
    totals = _members_total(ctx, sorted(group_min))
    points = single_points(sys_id, deps, group_min, totals)
    paths = {p: dependency_path(sys_id, p, deps) for p in points}
    readable = ctx.readable_cis({n for path in paths.values() for n in path} | set(points))
    pres = ctx.state.presenter

    def via(p: str) -> list[str]:
        """Hizmetten tek hata noktasına yol (ara halkalar; görülemeyen adı yazılmaz)."""
        return [info[n]["name"] if n in readable and n in info else "görme yetkiniz dışındaki bir CI"
                for n in paths[p][1:-1]]

    items = sorted(({"sys_id": p, "name": info[p]["name"], "class_label": pres.class_label(info[p]["class"]),
                     "depth": depth.get(p, 0), "group": p in group_min, "via": via(p)}
                    for p in points if p in readable),
                   key=lambda r: (r["depth"], r["name"].casefold()))
    hidden = len(points) - len(items)
    if len(live) <= 1:
        text = "Bu hizmetin kayıtlı bağımlılığı yok; tek hata noktası hesaplanamadı."
    else:
        text = (f"{len(points)} CI tek başına düştüğünde bu hizmet kesilir." if points
                else "Tek başına düştüğünde bu hizmeti kesen CI yok.")
        if not group_min:
            text += (" Bağımlılıklarda yedekli grup (küme) kayıtlı değil: her bağımlılık tek hata noktası sayıldı; "
                     "yedeklilik CMDB'de modellenmemiş olabilir.")
    if hidden:
        text += f" {hidden} tanesi görme yetkiniz dışında."
    if truncated:
        text += " Bağımlılık sayısı sınırı aştı; sonuç eksik olabilir."
    return {"sys_id": sys_id, "applicable": True, "items": items, "hidden": hidden, "dependencies": len(live) - 1,
            "redundancy_known": bool(group_min), "truncated": truncated, "text": text}
