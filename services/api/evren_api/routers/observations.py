"""Kaynak verisi gezgini (V2, F1-51, F1-52, ADR-0106).

* ``GET /api/v1/observations``: kaynak başına son tam çalışmanın profili — türler, nesne, eşlenen, alan sayısı, Evren'in
  almadığı alan sayısı, sapan alan; gözlem deposunun durumu ve politika.
* ``GET /api/v1/observations/fields?data_source=&type=``: alan kapsamı — kaynağın gönderdiği her alan, kaç nesnede
  geldiği, Evren'in alıp almadığı (eşleme dosyasıyla), önceki tam çalışmadaki oranı.
* ``GET /api/v1/observations/records``: gözlem listesi (OpenSearch; kaynak, tür, eşlenen/eşlenmeyen, serbest arama).
* ``GET /api/v1/observations/records/{id}``: gözlem ayrıntısı — CMDB'deki karşılığı, neden CI olmadığı (alma politikası,
  eşleştirme kuyruğu, eşlemenin türü almaması), kaynağın değeri ile golden record'un değeri yan yana.

Yetki ``observation/read`` (Konfigürasyon yöneticisi; Denetçi ve break-glass yönetici '*' okumasıyla). Her erişim denetim
izine yazılır. Gözlem doğrulanmamış kaynak verisidir: golden record değildir ve hiçbir karar buradan yazılmaz. CI'ın adı
ve değeri yalnız CI'ı okuma yetkisi varsa gösterilir.
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.connectors.mapping import FieldMapping
from evren_core.connectors.runtime import load_mappings
from evren_core.connectors.sources import SOURCES
from evren_core.observation import INDEX, drift, field_coverage, mapping_paths
from evren_core.opensearch_client import OpenSearchError

from ..config import REPO_ROOT
from ..deps import ApiError, Ctx, context

log = logging.getLogger("evren.api.observations")
router = APIRouter(prefix="/api/v1", tags=["observation"])
_ID = re.compile(r"^[0-9a-f]{32}$")
_LAST_RUNS = """SELECT r.run_id, r.started_at, r.finished_at, r.completed, r.mode, r.observation_profile
                  FROM ingest.source_run r
                 WHERE r.data_source = %s AND r.observation_profile IS NOT NULL AND r.completed AND r.mode = 'snapshot'
                 ORDER BY r.started_at DESC LIMIT 2"""
STATUS_TR = {"unused": "Alınmıyor", "used": "Alınıyor", "excluded": "Dışlandı (gözleme yazılmaz)"}


@lru_cache(maxsize=32)
def _mappings(data_source: str) -> tuple[FieldMapping, ...]:
    spec = next((s for s in SOURCES.values() if s.data_source == data_source), None)
    if spec is None:
        return ()
    return tuple(load_mappings(REPO_ROOT / "connectors" / spec.mapping_dir, data_source))


def _runs(ctx: Ctx, data_source: str) -> list[dict[str, Any]]:
    rows = ctx.conn.execute(_LAST_RUNS, (data_source,)).fetchall()
    return [{"run_id": str(r[0]), "started_at": r[1].isoformat(), "finished_at": r[2].isoformat() if r[2] else None,
             "profile": r[5]} for r in rows]


def _require(ctx: Ctx, what: str, resource: str, detail: dict[str, Any] | None = None) -> None:
    ctx.require("observation", "read")
    ctx.security_event("observation_read", "allow", resource, {"view": what, **(detail or {})})


def _store(ctx: Ctx) -> dict[str, Any]:
    client = ctx.state.search
    if client is None:
        return {"available": False, "note": "Gözlem deposu (OpenSearch) bu kurulumda yok: kayıt değerleri görünmez; "
                                            "profil ve alan kapsamı çalışma kayıtlarından gelir."}
    try:
        res = client.search(INDEX, {"size": 0, "track_total_hits": True})
    except OpenSearchError as exc:
        log.warning("gözlem deposu okunamadı: %s", exc)
        return {"available": False, "note": "Gözlem deposuna şu an ulaşılamıyor; profil ve alan kapsamı görünür."}
    return {"available": True, "total": int(((res.get("hits") or {}).get("total") or {}).get("value", 0))}


@router.get("/observations")
def summary(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "summary", "observation")
    md = ctx.policy_md
    policy = md.observation_policy
    reg = md.sources
    sources = []
    for name, src in reg.sources.items():
        runs = _runs(ctx, name)
        if not runs:
            continue
        cur = runs[0]["profile"]
        prev = runs[1]["profile"] if len(runs) > 1 else None
        drifts = drift(prev, cur, policy) if prev else []
        maps = _mappings(name)
        types = []
        for t, entry in (cur.get("types") or {}).items():
            rows = field_coverage(entry, mapping_paths(maps, t))
            types.append({"type": t, "objects": entry["objects"], "mapped": entry["mapped"],
                          "unmapped": entry["objects"] - entry["mapped"], "fields": len(rows),
                          "unused": sum(1 for r in rows if r["status"] == "unused"),
                          "excluded": sum(1 for r in rows if r["status"] == "excluded"),
                          "drift": sum(1 for d in drifts if d["type"] == t),
                          "classes": entry.get("classes") or {},
                          "class_labels": [class_label(md, c) for c in (entry.get("classes") or {})]})
        types.sort(key=lambda x: (-x["objects"], x["type"]))
        sources.append({"data_source": name, "label": md_label(md, name), "role": src.role,
                        "values": bool(cur.get("values")), "run": {k: runs[0][k] for k in ("run_id", "started_at",
                                                                                         "finished_at")},
                        "types": types, "drift": len(drifts)})
    sources.sort(key=lambda s: s["label"].lower())
    return {"sources": sources, "store": _store(ctx), "policy": policy.as_json(),
            "note": "Kaynak verisi doğrulanmamıştır; golden record değildir. Profil değer taşımaz, yalnız hangi alanın kaç "
                    "nesnede geldiğini söyler."}


def class_label(md: Any, cls: str) -> str:
    return (md.class_map.get(cls) or {}).get("label_tr") or cls


def md_label(md: Any, name: str) -> str:
    row = next((d for d in md.data_sources if d["name"] == name), None)
    return (row or {}).get("label_tr") or name


@router.get("/observations/fields")
def fields(data_source: str = Query(..., max_length=64), type: str = Query("", max_length=80),
           ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "fields", f"observation/{data_source}", {"type": type})
    md = ctx.policy_md
    if data_source not in md.sources.sources:
        raise ApiError(404, "kaynak_yok", "Veri kaynağı tanımsız.")
    runs = _runs(ctx, data_source)
    if not runs or type not in (runs[0]["profile"].get("types") or {}):
        raise ApiError(404, "profil_yok", "Bu kaynak ve tür için tam çalışma profili yok.")
    entry = runs[0]["profile"]["types"][type]
    prev = (runs[1]["profile"].get("types") or {}).get(type) if len(runs) > 1 else None
    rows = field_coverage(entry, mapping_paths(_mappings(data_source), type))
    drifted = {d["path"] for d in drift(runs[1]["profile"], runs[0]["profile"], md.observation_policy)
               if d["type"] == type} if len(runs) > 1 else set()
    n0 = int(prev["objects"]) if prev else 0
    for r in rows:
        r["status_label"] = STATUS_TR[r["status"]]
        r["before_pct"] = round(100 * int((prev["fields"] or {}).get(r["path"], 0)) / n0, 1) if n0 else None
        r["drift"] = r["path"] in drifted
    # Önceki çalışmada olup bu çalışmada hiç gelmeyen alanlar da sapmadır (tabloda 0 ile)
    for path in sorted(drifted - {r["path"] for r in rows}):
        rows.append({"path": path, "count": 0, "pct": 0.0, "status": "unused", "status_label": "Artık gelmiyor",
                     "targets": [], "before_pct": round(100 * int(prev["fields"][path]) / n0, 1), "drift": True})
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in STATUS_TR}
    return {"data_source": data_source, "type": type, "objects": entry["objects"], "mapped": entry["mapped"],
            "run": {k: runs[0][k] for k in ("run_id", "started_at")},
            "previous": {k: runs[1][k] for k in ("run_id", "started_at")} if len(runs) > 1 else None,
            "counts": counts, "drift": len(drifted), "classes": entry.get("classes") or {}, "rows": rows}


def _search(ctx: Ctx, body: dict[str, Any]) -> dict[str, Any]:
    client = ctx.state.search
    if client is None:
        raise ApiError(503, "gozlem_deposu_yok", "Gözlem deposu (OpenSearch) bu kurulumda yok.")
    try:
        return client.search(INDEX, body)
    except OpenSearchError:
        raise ApiError(503, "gozlem_deposu_yok", "Gözlem deposuna şu an ulaşılamıyor.") from None


@router.get("/observations/records")
def records(data_source: str = Query(..., max_length=64), type: str | None = Query(None, max_length=80),
            mapped: bool | None = None, q: str | None = Query(None, max_length=100),
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=10_000),
            ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require(ctx, "records", f"observation/{data_source}", {"type": type, "q": bool(q)})
    filters: list[dict[str, Any]] = [{"term": {"data_source": data_source}}]
    if type is not None:
        filters.append({"term": {"type": type}})
    if mapped is not None:
        filters.append({"term": {"mapped": mapped}})
    must = [{"simple_query_string": {"query": q, "fields": ["text", "key^3"], "default_operator": "and",
                                     "flags": "AND|OR|NOT|PHRASE|PREFIX|WHITESPACE"}}] if q and q.strip() else []
    res = _search(ctx, {"query": {"bool": {"filter": filters, "must": must}}, "from": offset, "size": limit,
                        "sort": [{"last_seen": "desc"}, {"id": "asc"}], "track_total_hits": True,
                        "_source": ["id", "type", "key", "mapped", "classes", "source_keys", "first_seen", "last_seen",
                                    "fields"]})
    items = []
    for hit in (res.get("hits") or {}).get("hits") or []:
        d = hit.get("_source") or {}
        flds = d.get("fields") or {}
        name = next((flds[k] for k in ("name", "hostname", "host", "displayName", "computerDnsName") if k in flds), None)
        items.append({"id": d.get("id"), "type": d.get("type"), "key": d.get("key"), "name": name,
                      "mapped": d.get("mapped"), "classes": d.get("classes") or [],
                      "class_labels": [class_label(ctx.policy_md, c) for c in d.get("classes") or []], "field_count": len(flds),
                      "first_seen": d.get("first_seen"), "last_seen": d.get("last_seen")})
    total = int(((res.get("hits") or {}).get("total") or {}).get("value", 0))
    return {"items": items, "total": total, "offset": offset, "limit": limit}


def _ci_value(ci: dict[str, Any], attr: str) -> Any:
    if attr in ci:
        return ci[attr]
    return (ci.get("class_attributes") or {}).get(attr)


@router.get("/observations/records/{obs_id}")
def record(obs_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    if not _ID.match(obs_id):
        raise ApiError(404, "gozlem_yok", "Gözlem bulunamadı.")
    _require(ctx, "record", f"observation/{obs_id}")
    client = ctx.state.search
    if client is None:
        raise ApiError(503, "gozlem_deposu_yok", "Gözlem deposu (OpenSearch) bu kurulumda yok.")
    try:
        doc = client.get(INDEX, obs_id)
    except OpenSearchError:
        raise ApiError(503, "gozlem_deposu_yok", "Gözlem deposuna şu an ulaşılamıyor.") from None
    if not doc:
        raise ApiError(404, "gozlem_yok", "Gözlem bulunamadı (saklama süresi dolmuş olabilir).")
    ds, keys = doc["data_source"], list(doc.get("source_keys") or [])
    maps = _mappings(ds)
    used = mapping_paths(maps, doc.get("type", ""))
    # CMDB karşılığı: kaynak anahtarlarının kimlik bağı; CI yalnız okunabiliyorsa adıyla
    links = ctx.conn.execute(
        """SELECT l.source_key, l.ci_sys_id, c.name, c.sys_class_name
             FROM ingest.identity_link l JOIN cmdb.cmdb_ci c ON c.sys_id = l.ci_sys_id
            WHERE l.data_source = %s AND l.source_key = ANY(%s) AND l.active ORDER BY l.source_key""",
        (ds, keys)).fetchall() if keys else []
    cis, hidden = [], 0
    md = ctx.state.metadata
    readable = ctx.readable_cis([lk[1] for lk in links])
    for key, ci_id, name, cls in links:
        if ci_id not in readable:
            hidden += 1
            continue
        cis.append({"source_key": key, "sys_id": ci_id, "name": name, "class": cls,
                    "class_label": class_label(md, cls)})
    # Neden CI değil: alma politikası, eşleştirme kuyruğu, eşleme türü almıyor
    why: list[dict[str, Any]] = []
    linked = {c["source_key"] for c in cis} | ({lk[0] for lk in links} if hidden else set())
    for key in keys:
        if key in linked:
            continue
        hold = ctx.conn.execute("""SELECT rule_label, action, reason, until FROM ingest.admission_hold
                                    WHERE data_source = %s AND source_key = %s""", (ds, key)).fetchone()
        if hold:
            why.append({"source_key": key, "kind": "admission", "text": f"CMDB'ye alma politikası: {hold[0]} — "
                        f"{'bekletiliyor' if hold[1] == 'wait' else 'alınmıyor'}. {hold[2]}",
                        "href": "#/kurallar/alma"})
            continue
        q = ctx.conn.execute("""SELECT reason FROM ingest.match_candidate WHERE data_source = %s AND source_key = %s
                                  AND status = 'open' ORDER BY created_at DESC LIMIT 1""", (ds, key)).fetchone()
        if q:
            why.append({"source_key": key, "kind": "queue", "text": f"Eşleştirme kararı bekliyor ({q[0]}).",
                        "href": "#/kuyruk"})
        else:
            why.append({"source_key": key, "kind": "pending", "text": "Kayıt henüz uzlaştırılmadı ya da kaynak kaydı "
                        "artık gelmiyor."})
    if not doc.get("mapped"):
        why.append({"source_key": None, "kind": "unmapped",
                    "text": "Eşleme dosyası bu türü ya da bu nesneyi almıyor (koşula uymuyor). Alınması gerekiyorsa eşleme "
                            "ve gerekirse şema değişikliği gerekir.", "href": "#/kaynaklar/" + ds})
    # Alan karşılaştırması: kaynağın değeri ↔ Evren'deki karşılığı ve golden record'un değeri
    first: dict[str, Any] | None = None
    ci_fields: dict[str, dict[str, Any]] = {}
    grant = None
    if cis:
        row = ctx.conn.execute("SELECT to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = %s", (cis[0]["sys_id"],)).fetchone()
        first = row[0] if row else None
        ci_fields = md.fields_of(cis[0]["class"])
        grant = ctx.grant(cis[0]["class"], "read")
    compare = []
    for path, value in sorted((doc.get("fields") or {}).items()):
        targets = used.get(re.sub(r"\[\d+\]", "[*]", path), [])
        attr = next((t for t in targets if t in ci_fields), None)
        # Golden değer yalnız alanın hassasiyetini görebilene (CI ayrıntısıyla aynı kural)
        visible = bool(attr and grant is not None and grant.can_see(ci_fields[attr].get("sensitivity", "internal")))
        compare.append({"path": path, "value": value, "targets": targets, "attribute": attr,
                        "label": ci_fields[attr].get("label_tr") if attr else None,
                        "golden": _ci_value(first, attr) if first is not None and visible else None})
    return {"id": doc["id"], "data_source": ds, "label": md_label(ctx.policy_md, ds), "type": doc.get("type"),
            "key": doc.get("key"), "source_keys": keys, "mapped": doc.get("mapped"), "classes": doc.get("classes") or [],
            "first_seen": doc.get("first_seen"), "last_seen": doc.get("last_seen"), "excluded": doc.get("excluded") or [],
            "cis": cis, "hidden_cis": hidden, "why": why, "fields": compare,
            "note": "Doğrulanmamış kaynak verisi. Golden record'daki değer uzlaştırma kurallarıyla seçilmiştir; farklıysa "
                    "Öğeler'de değerin kaynağı görünür."}
