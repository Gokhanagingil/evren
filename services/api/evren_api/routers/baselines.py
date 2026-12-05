"""CMDB taban çizgisi (B1, F1-49, ADR-0104): adlı ve kapsamlı taban, karşılaştırma, dört gözlü onay.

Taban bir kapsamın (sınıf ve alt sınıfları, hizmetin aşağı zinciri, ServiceNow sorgusu) alındığı andaki
konfigürasyonudur. Saklanan: an, kapsam, üyeler ve içeriğin SHA-256 özeti (``gov.baseline``). İçerik değişim geçmişinden
yeniden kurulur ve özetle doğrulanır (``evren_core.baseline``); saklama sınırına yaklaşan tabanın sıkıştırılmış kopyasını
görev çalışanı alır.

Karşılaştırma taban ↔ bugün ya da taban ↔ taban: eklenen ve çıkan CI'lar, değişen öznitelikler, eklenen ve kalkan
ilişkiler. Her değişen öznitelik için **neden** gösterilir: değişiklik denetiminin kararı (onaylı değişiklik numarası,
yetkisiz değişiklik, bekliyor; ``insight.config_change``) ya da değişim geçmişindeki neden (elle düzenleme, kaynak, eskime).
Okuma yetkisi CI başına uygulanır: okunamayan CI'ın adı ve değerleri gösterilmez, yalnız sayılır; görülemeyen alan da.

Yetki: okuma CMDB okuyan herkese (``baseline/read``); alma ve emekliye ayırma Konfigürasyon yöneticisi ve Veri
sorumlusu (``baseline/create``); onay Konfigürasyon yöneticisi, alan kişi onaylayamaz (``baseline/baseline_approve``,
veritabanı da zorlar). Müşteri personeli giremez (izin listesinde yok).
"""
from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.audit import safe_cell
from evren_core.baseline import (
    MAX_MEMBERS,
    Content,
    HistoryTooLarge,
    Scope,
    content_digest,
    decompress,
    diff,
    load_current,
    reconstruct,
    scope_text,
    validate_scope,
)
from evren_core.governance import NOT_RETIRED_SQL

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["baselines"])

_ID = r"^[0-9a-f]{32}$"
STATE_TR = {"draft": "Taslak", "approved": "Onaylı", "retired": "Emekli"}
REASON_TR = {"manual": "Elle düzenleme", "reconciliation": "Kaynak bildirdi", "staleness": "Eskime kararı",
             "merge": "Birleştirme", "split": "Ayırma", "reclassification": "Sınıf değişikliği", "import": "İçe aktarma",
             "schema": "Şema değişikliği", "sn_pull": "ServiceNow'da elle değişiklik", "exception": "Kural istisnası",
             "suspension": "Bağ askıya alındı"}


class ScopeIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    kind: Literal["class", "service", "query"]
    value: str = Field(min_length=1, max_length=2000)
    cls: str | None = Field(None, alias="class", max_length=100)

    def doc(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": self.value, "class": self.cls}


class PreviewIn(BaseModel):
    scope: ScopeIn


class BaselineIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(None, max_length=1000)
    scope: ScopeIn


class ApproveIn(BaseModel):
    note: str | None = Field(None, max_length=1000)


class RetireIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


# --- kapsam ---------------------------------------------------------------------------------------------------------

def _scope(ctx: Ctx, doc: dict[str, Any]) -> Scope:
    try:
        return validate_scope(doc, hierarchy=ctx.state.metadata.hierarchy)
    except ValueError as exc:
        raise ApiError(422, "gecersiz_kapsam", str(exc)) from None


def _service(ctx: Ctx, sys_id: str) -> tuple[str, str]:
    """Hizmet kapsamının kökü: var olmalı ve hizmet sınıfında olmalı. (ad, sınıf)"""
    md = ctx.policy_md
    row = ctx.conn.execute("SELECT name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,)).fetchone()
    services = {c for root in md.priority_policy.service_classes if root in md.hierarchy
                for c in md.hierarchy.descendants(root) | {root}}
    if row is None or row[1] not in services:
        raise ApiError(422, "gecersiz_kapsam", "Hizmet bulunamadı ya da hizmet sınıfında değil.")
    return row[0] or "(adsız)", row[1]


def _members(ctx: Ctx, scope: Scope) -> list[str]:
    """Kapsamın bugünkü üyeleri (emekliler hariç). Üyelik okuma süzgecinden bağımsızdır: taban kurumun tanımıdır;
    gösterimde okunamayan CI gizlenir. En çok ``MAX_MEMBERS`` (aşılırsa 422)."""
    md = ctx.state.metadata
    limit = MAX_MEMBERS + 1
    if scope.kind == "class":
        classes = sorted(md.hierarchy.descendants(scope.value) | {scope.value})
        rows = ctx.conn.execute(f"SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608 - emeklilik koşulu sabit
                                f"AND {NOT_RETIRED_SQL} ORDER BY c.sys_id LIMIT %s", (classes, limit)).fetchall()
    elif scope.kind == "service":
        from evren_core.cost import chain_sql
        _service(ctx, scope.value)
        query, params = chain_sql(ctx.policy_md, ctx.policy_md.priority_policy)
        rows = ctx.conn.execute(
            f"SELECT ci FROM (SELECT DISTINCT x.ci FROM ({query}) x WHERE x.service = %(svc)s "  # noqa: S608  # nosec B608 - zincir sorgusu çekirdekten, değerler parametre
            f"UNION SELECT %(svc)s::bpchar) m ORDER BY ci LIMIT %(lim)s",
            {**params, "svc": scope.value, "lim": limit}).fetchall()
    else:
        from evren_core.encoded_query import QueryError, compile_sql, parse

        from .sn_table import _Plan
        base = scope.cls or "cmdb_ci"
        try:
            plan = _Plan(ctx, base)
            where, params, _order = compile_sql(parse(scope.value), plan.resolver, plan.descendants)
        except QueryError as exc:
            raise ApiError(422, "gecersiz_kapsam", f"Sorgu geçersiz: {exc}") from None
        classes = sorted(md.hierarchy.descendants(base) | {base})
        rows = ctx.conn.execute(
            f"SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE ({where}) AND c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608 - koşul derleyiciden, değerler parametre
            f"AND {NOT_RETIRED_SQL} ORDER BY c.sys_id LIMIT %s", [*params, classes, limit]).fetchall()
    members = [str(r[0]) for r in rows]
    if len(members) > MAX_MEMBERS:
        raise ApiError(422, "kapsam_cok_genis", f"Kapsam {MAX_MEMBERS:,}".replace(",", ".") + " CI'dan geniş; "
                       "daha dar bir sınıf, hizmet ya da sorgu seçin (bütün CMDB'nin fotoğrafı alınmaz).")
    return members


def _scope_text(ctx: Ctx, scope: Scope) -> str:
    name = _service(ctx, scope.value)[0] if scope.kind == "service" else None
    return scope_text(scope, class_label=ctx.state.presenter.class_label, service_name=name)


# --- okuma ----------------------------------------------------------------------------------------------------------

_COLS = """sys_id, name, description, scope, scope_text, taken_at, member_count, relation_count, digest, state,
           created_by, approved_by, approved_at, approval_note, retired_by, retired_at, retire_reason,
           snapshot IS NOT NULL, snapshot_at"""


def _row(r: tuple[Any, ...]) -> dict[str, Any]:
    (sid, name, desc, scope, stext, taken, members, rels, digest, state, created_by, approved_by, approved_at, note,
     retired_by, retired_at, reason, has_snapshot, snapshot_at) = r
    return {"sys_id": sid, "name": name, "description": desc, "scope": scope, "scope_text": stext,
            "taken_at": taken.isoformat(), "member_count": members, "relation_count": rels, "digest": digest,
            "state": state, "state_label": STATE_TR[state], "created_by": created_by, "approved_by": approved_by,
            "approved_at": approved_at.isoformat() if approved_at else None, "approval_note": note,
            "retired_by": retired_by, "retired_at": retired_at.isoformat() if retired_at else None,
            "retire_reason": reason, "snapshot": has_snapshot,
            "snapshot_at": snapshot_at.isoformat() if snapshot_at else None}


def _load(ctx: Ctx, bid: str, lock: bool = False) -> tuple[dict[str, Any], list[str], bytes | None]:
    row = ctx.conn.execute(f"SELECT {_COLS}, members, snapshot FROM gov.baseline WHERE sys_id = %s"  # noqa: S608  # nosec B608 - sütun listesi sabit
                           + (" FOR UPDATE" if lock else ""), (bid,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Taban bulunamadı.")
    return _row(row[:-2]), list(row[-2]), row[-1]


def _caps(ctx: Ctx) -> dict[str, bool]:
    return {"create": ctx.grant("baseline", "create").allowed,
            "approve": ctx.grant("baseline", "baseline_approve").allowed}


@router.get("/baselines")
def list_baselines(ctx: Ctx = Depends(context),
                   state: Literal["draft", "approved", "retired", "live"] = "live") -> dict[str, Any]:
    ctx.require("baseline", "read")
    cond = "state <> 'retired'" if state == "live" else "state = %s"
    rows = ctx.conn.execute(f"SELECT {_COLS} FROM gov.baseline WHERE {cond} "  # noqa: S608  # nosec B608 - sütun listesi ve koşul sabit
                            "ORDER BY taken_at DESC LIMIT 200", () if state == "live" else (state,)).fetchall()
    counts = dict(ctx.conn.execute("SELECT state, count(*) FROM gov.baseline GROUP BY 1").fetchall())
    return {"items": [_row(r) for r in rows], "counts": {k: counts.get(k, 0) for k in STATE_TR},
            "can": _caps(ctx), "max_members": MAX_MEMBERS}


@router.post("/baselines/preview", dependencies=[Depends(require_csrf)])
def preview(body: PreviewIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kapsamın denetimi: kaç CI, Türkçe cümle. Geçersiz ya da çok geniş kapsam 200 ile ``valid: false`` döner."""
    ctx.require("baseline", "create")
    try:
        scope = _scope(ctx, body.scope.doc())
        members = _members(ctx, scope)
        return {"valid": True, "count": len(members), "scope_text": _scope_text(ctx, scope)}
    except ApiError as exc:
        if exc.status != 422:
            raise
        return {"valid": False, "problem": exc.message, "code": exc.code}


@router.post("/baselines", dependencies=[Depends(require_csrf)], status_code=201)
def create(body: BaselineIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Tabanı alır: üyeler ve içeriğin özeti aynı anlık görüntüden (tekrarlanabilir okuma)."""
    ctx.require("baseline", "create")
    ctx.require("cmdb_ci", "read")
    md = ctx.state.metadata
    scope = _scope(ctx, body.scope.doc())
    name = body.name.strip()
    with ctx.conn.transaction():
        ctx.conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        members = _members(ctx, scope)
        if not members:
            raise ApiError(422, "kapsam_bos", "Kapsamda CI yok.")
        content, _rows = load_current(ctx.conn, md, members)
        try:
            with ctx.conn.transaction():
                row = ctx.conn.execute(
                    """INSERT INTO gov.baseline (name, description, scope, scope_text, members, member_count,
                                                 relation_count, digest, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                    (name, (body.description or "").strip() or None, Jsonb(scope.as_dict()),
                     _scope_text(ctx, scope), members, len(members), len(content.relations), content_digest(content),
                     ctx.principal.audit_id)).fetchone()
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "ad_kullaniliyor", "Bu adla etkin bir taban var; başka bir ad verin.") from None
    ctx.security_event("baseline_create", "allow", f"gov.baseline/{row[0]}",
                       {"name": name, "scope": scope.as_dict(), "members": len(members)})
    return detail(row[0], ctx)


@router.get("/baselines/{bid}")
def detail(bid: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("baseline", "read")
    if not (len(bid) == 32 and all(ch in "0123456789abcdef" for ch in bid)):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    doc, members, _snap = _load(ctx, bid)
    readable = ctx.readable_cis(members[:2000])
    sample = ctx.conn.execute("SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[]) "
                              "ORDER BY name LIMIT 20", (sorted(readable),)).fetchall()
    who = ctx.principal.audit_id
    caps = _caps(ctx)
    return {**doc, "members_sample": [{"sys_id": s, "name": n or "(adsız)",
                                       "class_label": ctx.state.presenter.class_label(c)} for s, n, c in sample],
            "hidden_members": len(members[:2000]) - len(readable),
            "can": {"approve": caps["approve"] and doc["state"] == "draft" and doc["created_by"] != who,
                    "approve_blocked": "Tabanı alan kişi onaylayamaz (dört göz)."
                    if caps["approve"] and doc["state"] == "draft" and doc["created_by"] == who else None,
                    "retire": caps["create"] and doc["state"] != "retired"}}


# --- karşılaştırma --------------------------------------------------------------------------------------------------

def _content(ctx: Ctx, doc: dict[str, Any], members: list[str], snapshot: bytes | None) -> tuple[Content, bool, str]:
    """Tabanın içeriği: kopya varsa kopyadan, yoksa değişim geçmişinden; özet tutuyor mu ve nereden kuruldu."""
    if snapshot is not None:
        content = decompress(snapshot)
        return content, content_digest(content) == doc["digest"], "copy"
    from .timeline import require_online
    taken = datetime.fromisoformat(doc["taken_at"])
    require_online(ctx, taken)
    try:
        content = reconstruct(ctx.conn, ctx.state.metadata, members, taken)
    except HistoryTooLarge as exc:
        raise ApiError(422, "cok_eski_an", str(exc)) from None
    return content, content_digest(content) == doc["digest"], "history"


def _explanations(ctx: Ctx, cis: list[str], t0: datetime, t1: datetime) -> dict[tuple[str, str], dict[str, Any]]:
    """(CI, alan) → neden: değişiklik denetiminin kararı önce, yoksa değişim geçmişindeki neden."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if not cis:
        return out
    for ci, attr, verdict, number in ctx.conn.execute(
            """SELECT ci_sys_id, attribute, verdict, change_number FROM insight.config_change
                WHERE ci_sys_id = ANY(%s::bpchar[]) AND observed_at > %s AND observed_at <= %s
                ORDER BY observed_at""", (cis, t0, t1)).fetchall():
        key = (str(ci), attr)
        if verdict == "authorized":
            out[key] = {"kind": "authorized", "text": f"Onaylı değişiklik {number}"}
        elif verdict == "unauthorized" or (verdict == "pending" and key not in out):
            out[key] = {"kind": verdict, "text": "Yetkisiz değişiklik (anomali)" if verdict == "unauthorized"
                        else "Değişiklik denetimi bekliyor"}
    for ci, attr, reason, source, actor in ctx.conn.execute(
            """SELECT ci_sys_id, attribute, reason, data_source, actor FROM audit.ci_change
                WHERE ci_sys_id = ANY(%s::bpchar[]) AND changed_at > %s AND changed_at <= %s AND attribute <> 'relation'
                ORDER BY changed_at DESC, id DESC""", (cis, t0, t1)).fetchall():
        key = (str(ci), attr)
        if key in out:
            continue
        label = REASON_TR.get(reason, reason)
        if reason == "reconciliation":
            text = f"{label} ({source}); değişiklik denetiminin izlemediği alan"
        elif reason == "manual":
            text = f"{label} ({actor})"
        else:
            text = label
        out[key] = {"kind": "manual" if reason == "manual" else "recorded", "text": text}
    return out


def _compare(ctx: Ctx, bid: str, other: str) -> dict[str, Any]:
    ctx.require("baseline", "read")
    md, pres = ctx.state.metadata, ctx.state.presenter
    doc, members, snap = _load(ctx, bid)
    before, verified, origin = _content(ctx, doc, members, snap)
    t0 = datetime.fromisoformat(doc["taken_at"])
    if other == "now":
        scope = _scope(ctx, doc["scope"])
        after = load_current(ctx.conn, md, _members(ctx, scope))[0]
        t1, against = datetime.now(UTC), {"kind": "now", "label": "Bugün"}
        verified_other = True
    else:
        odoc, omembers, osnap = _load(ctx, other)
        after, verified_other, _o = _content(ctx, odoc, omembers, osnap)
        t1, against = datetime.fromisoformat(odoc["taken_at"]), {"kind": "baseline", "sys_id": other,
                                                                 "label": odoc["name"]}
    if t1 < t0:
        before, after, t0, t1 = after, before, t1, t0
    d = diff(before, after)
    involved = {*d.added, *d.removed, *d.changed, *(x for r in [*d.relations_added, *d.relations_removed] for x in r[1:])}
    readable = ctx.readable_cis(involved)
    names = {sid: (n or "(adsız)", c) for sid, n, c in ctx.conn.execute(
        "SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
        (sorted(readable),)).fetchall()}
    why = _explanations(ctx, sorted(set(d.changed) & readable), t0, t1)
    values = [v for sid in d.changed if sid in readable for _a, o, n in d.changed[sid] for v in (o, n)]
    refs = pres.resolve_refs(ctx.conn, [v for v in values if isinstance(v, str)])
    hidden = {"cis": 0, "attributes": 0, "relations": 0}

    def ci(sid: str) -> dict[str, Any]:
        n, c = names.get(sid, ("(adsız)", ""))
        return {"sys_id": sid, "name": n, "class_label": pres.class_label(c)}

    changed = []
    for sid, rows in d.changed.items():
        if sid not in readable:
            hidden["cis"] += 1
            continue
        cls = (after.items.get(sid) or {}).get("sys_class_name") or names.get(sid, ("", ""))[1]
        fields = md.fields_of(cls) if cls in md.class_map else {}
        grant = ctx.grant(cls, "read")
        attrs = []
        for attr, old, new in rows:
            f = fields.get(attr) or {}
            if attr != "sys_class_name" and not grant.can_see(f.get("sensitivity", "internal")):
                hidden["attributes"] += 1
                continue
            attrs.append({"attribute": attr, "label": f.get("label_tr", pres.field_label(attr)),
                          "before": pres.display(attr, old, refs), "after": pres.display(attr, new, refs),
                          "why": why.get((sid, attr), {"kind": "unknown", "text": "Değişim geçmişinde kaydı yok"})})
        if attrs:
            changed.append({**ci(sid), "attributes": attrs})
    added = [ci(s) for s in d.added if s in readable]
    removed = [ci(s) for s in d.removed if s in readable]
    hidden["cis"] += len(d.added) + len(d.removed) - len(added) - len(removed)

    def rels(keys: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
        out = []
        for t, p, c in keys:
            if p in readable and c in readable:
                out.append({"type": t, "parent": ci(p), "child": ci(c)})
            else:
                hidden["relations"] += 1
        return out

    rel_added, rel_removed = rels(d.relations_added), rels(d.relations_removed)
    kinds = [a["why"]["kind"] for c in changed for a in c["attributes"]]
    return {"baseline": doc, "against": against, "from": t0.isoformat(), "to": t1.isoformat(),
            "verified": verified and verified_other, "origin": origin, "counts": d.counts,
            "explained": {"authorized": kinds.count("authorized"), "unauthorized": kinds.count("unauthorized"),
                          "other": len(kinds) - kinds.count("authorized") - kinds.count("unauthorized")},
            "added": added, "removed": removed, "changed": changed,
            "relations_added": rel_added, "relations_removed": rel_removed, "hidden": hidden,
            "same": d.empty}


@router.get("/baselines/{bid}/compare", response_model=None)
def compare(bid: str, ctx: Ctx = Depends(context), other: str = Query("now", alias="with", pattern=r"^(now|[0-9a-f]{32})$"),
            fmt: Literal["json", "csv"] = Query("json", alias="format")) -> Any:
    if not (len(bid) == 32 and all(ch in "0123456789abcdef" for ch in bid)):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    out = _compare(ctx, bid, other)
    if fmt == "json":
        return out
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Değişiklik", "CI", "Sınıf", "Alan", "Tabanda", "Karşılaştırılan", "Neden"])
    for c in out["added"]:
        w.writerow([safe_cell(x) for x in ("Eklenen CI", c["name"], c["class_label"], "", "", "", "")])
    for c in out["removed"]:
        w.writerow([safe_cell(x) for x in ("Çıkan CI", c["name"], c["class_label"], "", "", "", "")])
    for c in out["changed"]:
        for a in c["attributes"]:
            w.writerow([safe_cell(x) for x in ("Değişen alan", c["name"], c["class_label"], a["label"], a["before"],
                                               a["after"], a["why"]["text"])])
    for label, key in (("Eklenen ilişki", "relations_added"), ("Kalkan ilişki", "relations_removed")):
        for r in out[key]:
            w.writerow([safe_cell(x) for x in (label, r["parent"]["name"], r["parent"]["class_label"], r["type"], "",
                                               r["child"]["name"], "")])
    name = f"taban-{bid[:8]}-{other if other == 'now' else other[:8]}.csv"
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# --- onay ve emeklilik ----------------------------------------------------------------------------------------------

@router.post("/baselines/{bid}/approve", dependencies=[Depends(require_csrf)])
def approve(bid: str, body: ApproveIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("baseline", "baseline_approve")
    with ctx.conn.transaction():
        doc, _m, _s = _load(ctx, bid, lock=True)
        if doc["state"] != "draft":
            raise ApiError(409, "durum_uygun_degil", f"Taban {STATE_TR[doc['state']].lower()}; yalnız taslak onaylanır.")
        if doc["created_by"] == ctx.principal.audit_id:
            raise ApiError(409, "dort_goz", "Tabanı alan kişi onaylayamaz; başka bir Konfigürasyon yöneticisi onaylar.")
        ctx.conn.execute("""UPDATE gov.baseline SET state = 'approved', approved_by = %s, approved_at = now(),
                                   approval_note = %s WHERE sys_id = %s""",
                         (ctx.principal.audit_id, (body.note or "").strip() or None, bid))
    ctx.security_event("baseline_approve", "allow", f"gov.baseline/{bid}", {"name": doc["name"]})
    return detail(bid, ctx)


@router.post("/baselines/{bid}/retire", dependencies=[Depends(require_csrf)])
def retire(bid: str, body: RetireIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("baseline", "create")
    with ctx.conn.transaction():
        doc, _m, _s = _load(ctx, bid, lock=True)
        if doc["state"] == "retired":
            raise ApiError(409, "durum_uygun_degil", "Taban zaten emekli.")
        ctx.conn.execute("""UPDATE gov.baseline SET state = 'retired', retired_by = %s, retired_at = now(),
                                   retire_reason = %s WHERE sys_id = %s""",
                         (ctx.principal.audit_id, body.reason.strip(), bid))
    ctx.security_event("baseline_retire", "allow", f"gov.baseline/{bid}", {"name": doc["name"]})
    return detail(bid, ctx)
