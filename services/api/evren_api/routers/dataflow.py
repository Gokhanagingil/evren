"""Veri akışı (R1.5, ADR-0110): kaynaktan gelen kayıt akıl katmanından geçtikten sonra nereye vardı?

* ``GET /api/v1/dataflow``: kaynak başına dört sayı (CMDB'de, bekliyor, alınmadı, artık gelmiyor) ve son çalışma.
  CMDB okuyan herkese açık; yalnız sayı.
* ``GET /api/v1/dataflow/records?data_source=&outcome=&q=``: bir kaynağın bir sonuçtaki kayıtları ve kısa nedenleri.
* ``GET /api/v1/dataflow/record?data_source=&key=``: tek kaydın izi: kaynaktan ne geldi, akıl katmanı ne yaptı, CMDB'de
  hangi değeri kullanıldı, hangisinde başka kaynak öne geçti.

Kayıt listesi ve iz kaynak verisidir: bağlayıcıları gören rollere açılır (Veri sorumlusu, Denetçi; CMDB'ye alınmayanlar
ekranıyla aynı kural). CI'ın adı ve değerleri yalnız CI'ı okuma yetkisi ve alanın hassasiyeti izin verirse görünür.
Hiçbir şey yazmaz; bugünkü durumdan okunur (evren_core.dataflow).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.dataflow import (
    OUTCOME_HELP,
    OUTCOME_SQL,
    OUTCOMES,
    QUEUE_KIND,
    attribute_rows,
    created_ci,
    link_sentence,
    summary_sentence,
)
from evren_core.master_key import FOLD_FROM, FOLD_TO

from ..deps import ApiError, Ctx, context

router = APIRouter(prefix="/api/v1", tags=["dataflow"])
_DS = r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$"
_FOLD = str.maketrans(FOLD_FROM, FOLD_TO)


def _labels(ctx: Ctx) -> tuple[dict[str, str], dict[str, str]]:
    md = ctx.policy_md
    roles = {r["name"]: r.get("label_tr") or r["name"] for r in md.source_roles}
    return ({d["name"]: d.get("label_tr") or d["name"] for d in md.data_sources},
            {d["name"]: roles.get(d.get("role") or "", d.get("role") or "") for d in md.data_sources})


def _need_list(ctx: Ctx) -> None:
    ctx.require("cmdb_ci", "read")
    ctx.require("data_source", "connector_read")


@router.get("/dataflow")
def overview(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    labels, roles = _labels(ctx)
    counts: dict[str, dict[str, int]] = {}
    for ds, outcome, n in ctx.conn.execute(
            f"SELECT sr.data_source, {OUTCOME_SQL}, count(*) FROM ingest.source_record sr GROUP BY 1, 2"  # noqa: S608  # nosec B608 - sabit ifade
    ).fetchall():
        counts.setdefault(ds, dict.fromkeys(OUTCOMES, 0))[outcome] = n
    runs = {ds: (start, done, ok, breaker) for ds, start, done, ok, breaker in ctx.conn.execute(
        """SELECT DISTINCT ON (data_source) data_source, started_at, finished_at, completed, breaker_state
             FROM ingest.source_run ORDER BY data_source, started_at DESC""").fetchall()}
    sources = []
    for ds in sorted(set(counts) | set(runs), key=lambda x: labels.get(x, x).lower()):
        c = counts.get(ds) or dict.fromkeys(OUTCOMES, 0)
        run = runs.get(ds)
        sources.append({
            "data_source": ds, "label": labels.get(ds, ds), "role": roles.get(ds, ""), "counts": c,
            "received": c["cmdb"] + c["waiting"] + c["not_admitted"], "sentence": summary_sentence(c),
            "last_run": None if run is None else {
                "started_at": run[0].isoformat(), "finished_at": run[1].isoformat() if run[1] else None,
                "completed": bool(run[2]), "breaker": run[3]}})
    totals = {k: sum(s["counts"][k] for s in sources) for k in OUTCOMES}
    return {"sources": sources, "totals": totals, "labels": OUTCOMES, "help": OUTCOME_HELP,
            "can_list": ctx.grant("data_source", "connector_read").allowed,
            "note": "Kişi, grup, konum ve değişiklik kayıtları CI değildir; Ana veriler'de görünür."}


def _reason(outcome: str, row: dict[str, Any]) -> str:
    if outcome == "cmdb":
        return link_sentence(row["method"], row["rule_ref"], row["probability"],
                             created_ci(row["method"], row["rule_ref"], row["source_key"], row["ci"]))
    if outcome == "gone":
        base = "Kaynak silindi dedi." if row["status"] == "deleted" else "Kaynak son tam çalışmada göndermedi."
        return base + (" CI CMDB'de kalır; eskime kuralı karar verir." if row["ci"] else "")
    if row["hold_rule"]:
        verb = "bekletiliyor" if row["hold_action"] == "wait" else "alınmıyor"
        return f"CMDB'ye alma politikası ({row['hold_rule']}): {verb}. {row['hold_reason'] or ''}".strip()
    if row["ignored"]:
        return "Kayıt istisnası: kayıt yok sayılıyor."
    if row["queue_kind"]:
        kind = QUEUE_KIND.get(row["queue_kind"], "Karar bekliyor")
        return f"{kind}: {row['queue_reason']}" if row["queue_reason"] else kind + "."
    if outcome == "not_admitted" and row["fix_at_source"]:
        return "Analist kararı: kaynakta düzeltilecek. Kaynak kaydı düzeltip yeniden gönderince yeniden değerlendirilir."
    return ("Henüz bir CI'a bağlanmadı: uzlaştırıcı sıradaki turda işler; bağımlı kayıtsa ana kaydın bağlanmasını "
            "bekler.")


_ROWS = f"""
SELECT x.source_key, x.class_hint, x.attributes->>'name', x.last_seen, x.status, x.outcome,
       l.ci_sys_id, l.method, l.rule_ref, l.probability, h.rule_label, h.action, h.reason,
       EXISTS (SELECT 1 FROM ingest.rule_exception e WHERE e.kind = 'ignore_record' AND e.data_source = x.data_source
                  AND e.source_key = x.source_key AND e.status = 'active' AND e.valid_until > now()),
       m.kind, m.reason, x.first_seen, x.attributes,
       EXISTS (SELECT 1 FROM ingest.match_candidate f WHERE f.data_source = x.data_source
                  AND f.source_key = x.source_key AND f.decision = 'fix_at_source')
  FROM (SELECT sr.*, {OUTCOME_SQL} AS outcome FROM ingest.source_record sr WHERE sr.data_source = %s) x
  LEFT JOIN ingest.identity_link l ON l.data_source = x.data_source AND l.source_key = x.source_key AND l.active
  LEFT JOIN ingest.admission_hold h ON h.data_source = x.data_source AND h.source_key = x.source_key
  LEFT JOIN LATERAL (SELECT kind, reason FROM ingest.match_candidate c
                      WHERE c.data_source = x.data_source AND c.source_key = x.source_key AND c.status = 'open'
                      ORDER BY c.created_at DESC LIMIT 1) m ON true"""  # noqa: S608  # nosec B608 - OUTCOME_SQL sabit, değerler parametre


def _dict(r: tuple[Any, ...]) -> dict[str, Any]:
    keys = ("source_key", "class", "name", "last_seen", "status", "outcome", "ci", "method", "rule_ref", "probability",
            "hold_rule", "hold_action", "hold_reason", "ignored", "queue_kind", "queue_reason", "first_seen",
            "attributes", "fix_at_source")
    return dict(zip(keys, r, strict=True))


@router.get("/dataflow/records")
def records(ctx: Ctx = Depends(context), data_source: str = Query(..., pattern=_DS),
            outcome: str = Query(..., pattern=r"^(cmdb|waiting|not_admitted|gone)$"),
            q: str = Query("", max_length=100), limit: int = Query(50, ge=1, le=200),
            offset: int = Query(0, ge=0, le=100_000)) -> dict[str, Any]:
    _need_list(ctx)
    cond, params = "", [data_source, outcome]
    key = q.strip().translate(_FOLD)  # Türkçe ve aksanlı harf veritabanında da aynı tabloyla katlanır
    if key:
        cond = " AND translate(coalesce(x.attributes->>'name', '') || ' ' || x.source_key, %s, %s) LIKE %s"
        params += [FOLD_FROM, FOLD_TO, "%" + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"]
    rows = [_dict(r) for r in ctx.conn.execute(
        f"{_ROWS} WHERE x.outcome = %s{cond} ORDER BY x.last_seen DESC NULLS LAST, x.source_key LIMIT %s OFFSET %s",
        [*params, limit + 1, offset]).fetchall()]
    more = len(rows) > limit
    rows = rows[:limit]
    readable = ctx.readable_cis([r["ci"] for r in rows if r["ci"]])
    names = dict(ctx.conn.execute("SELECT sys_id, name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s)",
                                  (sorted(readable),)).fetchall()) if readable else {}
    pres = ctx.state.presenter
    items = [{"source_key": r["source_key"], "name": r["name"] or r["source_key"], "class": r["class"],
              "class_label": pres.class_label(r["class"]), "outcome": r["outcome"], "reason": _reason(r["outcome"], r),
              "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
              "ci": ({"sys_id": r["ci"], "name": names.get(r["ci"]) or "(adsız)"} if r["ci"] in readable
                     else ({"hidden": True} if r["ci"] else None))}
             for r in rows]
    labels, _ = _labels(ctx)
    return {"data_source": data_source, "label": labels.get(data_source, data_source), "outcome": outcome,
            "outcome_label": OUTCOMES[outcome], "items": items, "more": more, "offset": offset}


def _golden(ci: dict[str, Any], attr: str) -> Any:
    """Golden record'un değeri: ortak alan sütunda, sınıf alanı class_attributes içinde."""
    return ci[attr] if attr in ci else (ci.get("class_attributes") or {}).get(attr)


def _fmt(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return None  # yapısal değerler (ilişki, ağ listesi) tabloda gösterilmez
    return value


@router.get("/dataflow/record")
def record(ctx: Ctx = Depends(context), data_source: str = Query(..., pattern=_DS),
           key: str = Query(..., min_length=1, max_length=400)) -> dict[str, Any]:
    _need_list(ctx)
    row = ctx.conn.execute(f"{_ROWS} WHERE x.source_key = %s", (data_source, key)).fetchone()
    if row is None:
        raise ApiError(404, "kayit_yok", "Kaynak kaydı bulunamadı.")
    r = _dict(row)
    md, pres = ctx.state.metadata, ctx.state.presenter
    labels, roles = _labels(ctx)
    ci_id = r["ci"]
    visible = bool(ci_id) and ci_id in ctx.readable_cis([ci_id])
    ci = None
    winners: dict[str, Any] = {}
    conflicts: dict[str, Any] = {}
    golden: dict[str, Any] = {}
    cls = r["class"]
    if visible:
        doc = ctx.conn.execute("SELECT to_jsonb(c) FROM cmdb.cmdb_ci c WHERE sys_id = %s", (ci_id,)).fetchone()
        golden = doc[0] if doc else {}
        cls = golden.get("sys_class_name") or cls
        st = ctx.conn.execute("SELECT winners, conflicts FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                              (ci_id,)).fetchone()
        winners, conflicts = (st[0] or {}, st[1] or {}) if st else ({}, {})
        ci = {"sys_id": ci_id, "name": golden.get("name") or "(adsız)", "class_label": pres.class_label(cls)}
    fields = md.fields_of(cls) if cls in md.hierarchy else {}
    grant = ctx.grant(cls, "read") if fields else None
    attrs = r["attributes"] or {}
    rows = []
    if r["outcome"] == "cmdb" and visible:
        rows = attribute_rows(attrs, data_source, fields, winners, conflicts)
    else:
        rows = [{"attribute": a, "label": fields[a].get("label_tr") or a, "status": None, "status_label": None,
                 "note": None, "winner": None} for a in sorted(attrs) if a in fields]
    for x in rows:
        sens = fields[x["attribute"]].get("sensitivity", "internal")
        can = grant is not None and grant.allowed and grant.can_see(sens)
        x["source_value"] = _fmt(attrs.get(x["attribute"])) if can else None
        x["cmdb_value"] = _fmt(_golden(golden, x["attribute"])) if can and visible else None
        x["hidden"] = not can
    rows = [x for x in rows if x["source_value"] is not None or x["hidden"]]
    used = sum(1 for x in rows if x["status"] in ("used", "same"))
    return {
        "data_source": data_source, "label": labels.get(data_source, data_source), "role": roles.get(data_source, ""),
        "source_key": r["source_key"], "name": r["name"] or r["source_key"], "class": r["class"],
        "class_label": pres.class_label(r["class"]), "status": r["status"],
        "first_seen": r["first_seen"].isoformat() if r["first_seen"] else None,
        "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
        "outcome": r["outcome"], "outcome_label": OUTCOMES[r["outcome"]], "reason": _reason(r["outcome"], r),
        "ci": ci, "ci_hidden": bool(ci_id) and not visible, "attributes": rows,
        "used": used if r["outcome"] == "cmdb" and visible else None,
        "links": [x for x in (
            {"label": "CI'ı aç", "href": f"#/ci/{ci_id}"} if visible else None,
            {"label": "Eşleştirme kuyruğu", "href": "#/kuyruk"} if r["queue_kind"] else None,
            {"label": "CMDB'ye alma kuralları", "href": "#/kurallar/alma"} if r["hold_rule"] else None,
            {"label": "Kural istisnaları", "href": "#/kurallar/istisnalar"} if r["ignored"] else None,
        ) if x],
    }
