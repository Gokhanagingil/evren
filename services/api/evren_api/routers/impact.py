"""Etki analizi (U7.3, ADR-0030): bir CI düşerse neler etkilenir (yukarı) ve CI neye bağımlıdır (aşağı).

İlişki tipinin hangi ucunun diğerine bağımlı olduğu ``metadata/relationship_types.yaml`` → ``impact`` alanındadır
(``parent``: ebeveyn çocuğa bağımlı; ``child``: tersi; ``none``: bağımlılık yok). Yürüyüş özyinelemeli SQL'dir: döngüye
girmez, derinlik ve düğüm sayısıyla sınırlıdır. Okuma izni olmayan sınıftaki CI gösterilmez (sayısı döner) ama yürüyüş
onun üzerinden devam eder: gizli bir ara katman, okunabilir bir hizmetin etkilendiğini saklamamalıdır.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from psycopg import sql

from evren_core.encoded_query import QueryError
from evren_core.governance import not_retired_sql, retired_sql
from evren_core.metadata import metadata_field_resolver
from evren_core.priority import IMPACT_TR

from ..deps import Ctx, context, field_visible
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["impact"])

MAX_NODES = 500
#: Hizmet katmanı sınıfları (CSDM): etki özetinde ayrıca listelenir
SERVICE_ROOTS = ("cmdb_ci_service", "cmdb_ci_business_app", "cmdb_ci_business_capability")

_WALK = """
WITH RECURSIVE kinds(type_name, dir) AS (SELECT * FROM unnest(%(types)s::text[], %(dirs)s::text[])),
edges AS (
  SELECT CASE WHEN k.dir = 'parent' THEN r.parent ELSE r.child END AS dependent,
         CASE WHEN k.dir = 'parent' THEN r.child ELSE r.parent END AS dependency,
         t.name AS type_name
    FROM cmdb.cmdb_rel_ci r
    JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
    JOIN kinds k ON k.type_name = t.name),
walk(ci, depth, type_name, via, path) AS (
  SELECT e.{near}, 1, e.type_name, e.{far}, ARRAY[%(start)s::text, e.{near}::text]
    FROM edges e WHERE e.{far} = %(start)s
  UNION ALL
  SELECT e.{near}, w.depth + 1, e.type_name, e.{far}, w.path || e.{near}::text
    FROM edges e JOIN walk w ON e.{far} = w.ci JOIN cmdb.cmdb_ci x ON x.sys_id = w.ci
   WHERE w.depth < %(depth)s AND NOT (e.{near}::text = ANY(w.path)) AND {live_x})
SELECT DISTINCT ON (w.ci) w.ci, w.depth, w.type_name, w.via, c.name, c.sys_class_name, c.used_for,
       {retired_c}, {crit}
  FROM walk w JOIN cmdb.cmdb_ci c ON c.sys_id = w.ci
 ORDER BY w.ci, w.depth
 LIMIT %(limit)s
"""


def readable_ids(ctx: Ctx, rows: list[tuple[Any, ...]]) -> set[str]:
    """Okunabilen düğümler tek sorguda: sınıf izni, reddedilen alt sınıf ve koşullu okumada CI'ın koşulu (ADR-0054).
    Kök sınıfta hiç okuma izni olmayan (yalnız alt sınıf okuyan) rolde sınıf izni yeterlidir (eski davranış)."""
    if not rows:
        return set()
    g = ctx.grant("cmdb_ci", "read")
    if not (g.allowed or g.conditional):
        allowed: dict[str, bool] = {}
        return {r[0] for r in rows if allowed.setdefault(r[5], ctx.grant(r[5], "read").allowed)}
    filt = ctx.read_filter("cmdb_ci", "ci")
    if filt is None:
        return {r[0] for r in rows}
    # Süzgeçteki alanlar sözlükten, değerler parametre (deps.read_filter)
    q = "SELECT ci.sys_id FROM cmdb.cmdb_ci ci WHERE ci.sys_id = ANY(%s) AND " + filt[0]  # noqa: S608  # nosec B608
    return {r[0] for r in ctx.conn.execute(q, [[r[0] for r in rows], *filt[1]]).fetchall()}


def _walk(ctx: Ctx, start: str, start_name: str, direction: Literal["up", "down"], depth: int) -> dict[str, Any]:
    md = ctx.policy_md
    pres = ctx.state.presenter
    kinds = {name: d for name, d in md.impact_directions.items() if d != "none"}
    labels = {t["name"]: str(t.get("label_tr") or t["name"]) for t in md.relationship_types}
    # Yukarı: bu CI'a bağımlı olanlar (bağımlılığı bu olan kenarın bağımlı ucu); aşağı: bu CI'ın bağımlılıkları
    near, far = ("dependent", "dependency") if direction == "up" else ("dependency", "dependent")
    crit_field = md.priority_policy.criticality_field
    try:
        crit = metadata_field_resolver(md, "cmdb_ci_service", "c")(crit_field).sql
    except QueryError:
        crit = "NULL"
    # near/far sabit iki değerden, kritiklik alanı sözlükten; kullanıcı girdisi değil
    # Emekli CI gösterilir (soluk) ama zincir onun üzerinden yürümez (C1.10; "ya şöyle olursa?" ve öncelikle aynı)
    query = sql.SQL(_WALK.format(near=near, far=far, crit=crit, live_x=not_retired_sql("x"), retired_c=retired_sql("c")))
    with ctx.conn.cursor() as cur:
        cur.execute(query, {"types": list(kinds), "dirs": list(kinds.values()), "start": start, "depth": depth,
                            "limit": MAX_NODES + 1})
        rows = cur.fetchall()
    truncated = len(rows) > MAX_NODES
    rows = rows[:MAX_NODES]
    readable = readable_ids(ctx, rows)
    # Müşteri personeline paylaşılan altyapı yalnız adı, sınıfı ve durumuyla (T1.5, ADR-0102); hizmet sayılmaz
    shared = ctx.shared_infra([r[0] for r in rows if r[0] not in readable])
    hidden = 0
    services = [c for root in SERVICE_ROOTS if root in md.hierarchy for c in md.hierarchy.descendants(root)]
    nodes = []
    for ci, d, type_name, via, name, cls, used_for, retired, criticality in rows:
        if ci not in readable and ci not in shared:
            hidden += 1
            continue
        # Bağımlı ucun bakışından fiil: uygulama "Üzerinde çalışır" sunucu, veritabanı "İçinde" örnek
        parent_label, _, child_label = labels.get(type_name, type_name).partition("::")
        phrase = parent_label if kinds.get(type_name) == "parent" else (child_label or parent_label)
        if ci in shared:
            nodes.append({"sys_id": ci, "name": shared[ci]["name"], "class": cls, "class_label": pres.class_label(cls),
                          "depth": d, "type": type_name, "phrase": phrase, "via": via, "service": False,
                          "used_for": None, "production": False, "retired": bool(retired), "criticality": None,
                          "shared": True, "operational_status": shared[ci]["operational_status"]})
            continue
        nodes.append({"sys_id": ci, "name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls),
                      "depth": d, "type": type_name, "phrase": phrase, "via": via, "service": cls in services,
                      "used_for": used_for, "production": used_for == "Production", "retired": bool(retired),
                      "criticality": criticality if cls in services and field_visible(ctx, cls, crit_field) else None})
    names = {start: start_name, **{n["sys_id"]: n["name"] for n in nodes}}  # gizli CI'ın adı sızmaz
    for n in nodes:
        n["via_name"] = names.get(n["via"], "(gizli CI)")
    nodes.sort(key=lambda n: (n["depth"], not n["service"], n["class_label"], n["name"].casefold()))
    return {"nodes": nodes, "services": [n for n in nodes if n["service"]], "hidden": hidden, "truncated": truncated,
            "count": len(nodes)}


@router.get("/ci/{sys_id}/impact")
def impact(sys_id: str, ctx: Ctx = Depends(context), depth: int = Query(6, ge=1, le=10)) -> dict[str, Any]:
    """CI düşerse etkilenenler (``upstream``) ve CI'ın bağımlılıkları (``downstream``); hizmet katmanı ayrıca."""
    if len(sys_id) != 32 or any(ch not in "0123456789abcdef" for ch in sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT sys_class_name, name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,))
        row = cur.fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    ctx.require_record(row[0], "read", sys_id)  # koşullu okumada CI'ın koşulu (ör. talep edenin kendi sunucusu)
    up = _walk(ctx, sys_id, row[1] or "(adsız)", "up", depth)
    down = _walk(ctx, sys_id, row[1] or "(adsız)", "down", depth)
    live = [n for n in up["services"] if not n["retired"]]  # emekli hizmet etkilenmez (kritiklikle aynı; C1.10)
    summary = {"affected_services": len(live),
               "affected_production_services": sum(1 for n in live if n["production"]),
               "affected": sum(1 for n in up["nodes"] if not n["retired"]),
               "dependencies": sum(1 for n in down["nodes"] if not n["retired"]),
               "highest_criticality": highest_criticality(ctx, up["services"])}
    summary["text"] = impact_sentence(summary, up["hidden"])
    return {"sys_id": sys_id, "name": row[1], "depth": depth, "upstream": up, "downstream": down, "summary": summary}


def highest_criticality(ctx: Ctx, services: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Etkilenen hizmetlerin en yüksek iş kritikliği (P1.4 ile aynı eşleme, ``metadata/priority.yaml``): değişiklik
    öncesi "neyi riske atıyorum?" sorusunun cevabı. Yalnız görülebilen hizmetlerden; emekli hizmet sayılmaz."""
    policy = ctx.policy_md.priority_policy
    rated = [(policy.impact_of(n["criticality"]), n) for n in services if n["criticality"] and not n["retired"]]
    rated = [(i, n) for i, n in rated if i is not None]
    if not rated:
        return None
    impact, svc = min(rated, key=lambda x: (x[0], x[1]["depth"], x[1]["name"].casefold()))
    return {"value": svc["criticality"], "impact": impact, "impact_tr": IMPACT_TR[impact],
            "service": {"sys_id": svc["sys_id"], "name": svc["name"], "class_label": svc["class_label"]}}


def impact_sentence(summary: dict[str, Any], hidden: int) -> str:
    """Tek cümle özet (self-service talep formu ve CI ayrıntısı aynı cümleyi gösterir)."""
    n, prod, crit = summary["affected_services"], summary["affected_production_services"], summary["highest_criticality"]
    if n:
        text = f"Bu CI düşerse {n} hizmet veya iş uygulaması etkilenir" + (f" ({prod} tanesi üretimde)" if prod else "")
        text += (f"; en kritik: {crit['service']['name']} (iş kritikliği {crit['value']}, etki {crit['impact_tr']})."
                 if crit else "; etkilenen hizmetlerin iş kritikliği girilmemiş.")
    elif summary["affected"]:
        text = "Bu CI'a bağımlı CI'lar var; hizmet katmanına ulaşan bağımlılık yok."
    else:
        text = "Bu CI'a bağımlı, görebildiğiniz bir CI yok." if hidden else "Bu CI'a bağımlı CI yok."
    if hidden:
        text += f" {hidden} CI yetkiniz dışında; kritiklik yalnız görebildiğiniz hizmetlerden hesaplandı."
    return text
