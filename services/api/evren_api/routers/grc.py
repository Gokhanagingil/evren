"""GRC Platformu aktarımı (A1.5, F2-08, ADR-0061): kontrol bağları, gönderimler ve kanıt doğrulama.

* ``GET /api/v1/grc``: bağlar (Evren kontrolü → GRC otomatik kontrolü), bağlanabilecek kontroller (hazır kontroller,
  kalite kuralları, kampanyalar), GRC'deki otomatik kontroller (görev çalışanının okuduğu liste), son gönderimler,
  aktarımın durumu (görev çalışanının nabzından: kapalı, simülatör, açık).
* ``POST /api/v1/grc/links``, ``PATCH /api/v1/grc/links/{sys_id}``: bağ kurma, değiştirme, duraklatma, emekliye
  ayırma; ``POST /api/v1/grc/links/{sys_id}/send``: şimdi gönder isteği. Platform yöneticisi (``platform/ops_admin``);
  her değişiklik gerekçe ister ve güvenlik olayı yazar.
* ``GET /api/v1/grc/links/{sys_id}``: bağın gönderim geçmişi (GRC kayıt ve bulgu kimlikleri, kanıt özeti).
* ``GET /api/v1/grc/evidence/{id}``: GRC'ye giden kanıtın kayıttaki kararlı JSON'u; ``X-Evren-Content-SHA256``.
  GRC'deki dosyanın özeti bu başlıkla aynı olmalıdır. İçerik özetle uyuşmazsa 409 (kurcalanmış kanıt).

API GRC Platformu'na bağlanmaz; makine anahtarı yalnızca görev çalışanındadır. Gönderimi görev çalışanı yapar.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core import controls as ctl
from evren_core.grc import FREQUENCY_TR, canonical, content_sha256
from evren_core.handover import message as handover_message

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1/grc", tags=["grc"])

STATE_TR = {"active": "Etkin", "paused": "Duraklatıldı", "retired": "Emekli"}
DELIVERY_TR = {"pending": "Gönderilecek", "sent": "Gönderildi", "rejected": "Reddedildi"}
KIND_TR = {"builtin": "Hazır kontrol", "quality": "Kalite ve uyum kuralı", "campaign": "Kampanya"}
_LINK_COLS = """l.sys_id, l.control, l.grc_control_id, l.grc_control_label, l.frequency, l.state, l.send_requested_at,
                l.send_requested_by, l.last_sent_at, l.note, l.created_by, l.created_at, l.updated_by, l.updated_at"""
_DELIVERY_COLS = """d.id, d.link, d.control, d.grc_control_id, d.period, d.trigger, d.requested_by, d.snapshot, d.sha256,
                    d.status, d.sample_size, d.exceptions, d.state, d.attempts, d.next_attempt_at, d.last_error,
                    d.grc_evidence_id, d.grc_evidence_sha256, d.grc_execution_id, d.grc_finding_id, d.replayed,
                    d.created_at, d.sent_at"""


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _titles(ctx: Ctx) -> dict[str, tuple[str, str]]:
    """Bağlanabilen kontroller: anahtar → (başlık, tür). Kalite kuralı ve kampanya adları veritabanından."""
    frozen = ctx.state.settings.handover.frozen_controls()  # devredilen modülün kontrolü bağlanamaz (O1, ADR-0096)
    out = {cid: (c.title, "builtin") for cid, c in ctl.CATALOG.items() if cid not in frozen}
    for sid, name, state in ctx.conn.execute("SELECT sys_id, name, state FROM insight.quality_rule").fetchall():
        out[f"quality:{sid}"] = (name + ("" if state == "active" else f" ({state})"), "quality")
    for sid, title, name, state in ctx.conn.execute("SELECT sys_id, title, name, state FROM gov.campaign").fetchall():
        out[f"campaign:{sid}"] = (f"{name} — {title}" + ("" if state == "active" else f" ({state})"), "campaign")
    return out


def _delivery(r: tuple[Any, ...]) -> dict[str, Any]:
    (did, link, control, grc_id, period, trigger, by, snap, sha, status, sample, exc, state, attempts, nxt, err,
     ev_id, ev_sha, xid, fid, replayed, created, sent) = r
    return {"id": did, "link": link, "control": control, "grc_control_id": grc_id, "period": period,
            "trigger": trigger, "requested_by": by, "snapshot": snap, "sha256": sha, "status": status,
            "status_tr": ctl.RESULT_TR.get(status, status), "sample_size": sample, "exceptions": exc, "state": state,
            "state_tr": DELIVERY_TR[state], "attempts": attempts, "next_attempt_at": _iso(nxt), "last_error": err,
            "grc_evidence_id": ev_id, "grc_evidence_sha256": ev_sha,
            "hash_match": None if ev_sha is None else ev_sha == sha, "grc_execution_id": xid,
            "grc_finding_id": fid, "replayed": replayed, "created_at": _iso(created), "sent_at": _iso(sent)}


def _link(r: tuple[Any, ...], titles: dict[str, tuple[str, str]], cache: dict[int, dict[str, Any]],
          last: dict[str, Any] | None) -> dict[str, Any]:
    (sid, control, grc_id, label, freq, state, req_at, req_by, last_sent, note, cby, cat, uby, uat) = r
    title, kind = titles.get(control, (control, ctl.parse_key(control)[0]))
    grc = cache.get(grc_id)
    return {"sys_id": sid, "control": control, "title": title, "kind": kind, "kind_tr": KIND_TR[kind],
            "grc_control_id": grc_id, "grc_control_label": label or (f"{grc['code']} {grc['name']}" if grc else None),
            "grc_present": (grc is not None and grc["present"]) if cache else None,
            "frequency": freq, "frequency_tr": FREQUENCY_TR[freq], "state": state, "state_tr": STATE_TR[state],
            "send_requested_at": _iso(req_at), "send_requested_by": req_by, "last_sent_at": _iso(last_sent),
            "note": note, "created_by": cby, "created_at": _iso(cat), "updated_by": uby, "updated_at": _iso(uat),
            "last": last}


def _cache(ctx: Ctx) -> dict[int, dict[str, Any]]:
    return {r[0]: {"id": r[0], "code": r[1], "name": r[2], "frequency": r[3], "criticality": r[4], "present": r[5],
                   "seen_at": _iso(r[6])}
            for r in ctx.conn.execute("""SELECT id, code, name, frequency, criticality, present, seen_at
                                           FROM gov.grc_control ORDER BY code""").fetchall()}


def _require_view(ctx: Ctx) -> None:
    """Bağlar ve gönderimler CI verisi içermez: Platform operatörü (platform okuma) veya CMDB okuyucusu görür. Kanıt
    içeriği CI adları taşır; onu yalnızca CMDB okuma izni olan indirir."""
    if not (ctx.grant("platform", "read").allowed or ctx.grant("cmdb_ci", "read").allowed):
        ctx.require("platform", "read")


def _mode(ctx: Ctx) -> str:
    row = ctx.conn.execute("""SELECT details->>'grc' FROM ingest.worker_heartbeat
                               WHERE kind = 'governance' AND stopped_at IS NULL ORDER BY seen_at DESC LIMIT 1""").fetchone()
    return (row[0] if row and row[0] else None) or "bilinmiyor"


@router.get("")
def overview(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require_view(ctx)
    titles = _titles(ctx)
    cache = _cache(ctx)
    last = {r[1]: _delivery(r) for r in ctx.conn.execute(
        f"""SELECT DISTINCT ON (d.link) {_DELIVERY_COLS} FROM gov.grc_delivery d
             ORDER BY d.link, d.id DESC""").fetchall()}  # noqa: S608 - sabit sütun listesi
    links = [_link(r, titles, cache, last.get(r[0])) for r in ctx.conn.execute(
        f"SELECT {_LINK_COLS} FROM gov.grc_link l WHERE l.state <> 'retired' ORDER BY l.control").fetchall()]  # noqa: S608
    linked = {x["control"] for x in links}
    catalog = [{"key": k, "title": t, "kind": kind, "kind_tr": KIND_TR[kind]} for k, (t, kind) in titles.items()
               if k not in linked]
    recent = [_delivery(r) for r in ctx.conn.execute(
        f"SELECT {_DELIVERY_COLS} FROM gov.grc_delivery d ORDER BY d.id DESC LIMIT 30").fetchall()]  # noqa: S608
    used = {x["grc_control_id"] for x in links}
    counts = dict(ctx.conn.execute("SELECT state, count(*) FROM gov.grc_delivery GROUP BY state").fetchall())
    return {"mode": _mode(ctx), "links": links, "catalog": catalog, "deliveries": recent,
            "grc_controls": [{**c, "used": c["id"] in used} for c in cache.values() if c["present"]],
            "counts": {k: int(counts.get(k, 0)) for k in DELIVERY_TR},
            "frequencies": [{"id": k, "label": v} for k, v in FREQUENCY_TR.items()],
            "can_manage": ctx.grant("platform", "ops_admin").allowed,
            "can_read_evidence": ctx.grant("cmdb_ci", "read").allowed}


def _one(ctx: Ctx, sys_id: str) -> tuple[Any, ...]:
    row = ctx.conn.execute(f"SELECT {_LINK_COLS} FROM gov.grc_link l WHERE l.sys_id = %s",  # noqa: S608
                           (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "GRC bağı bulunamadı.")
    return row


@router.get("/links/{sys_id}")
def link_detail(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _require_view(ctx)
    row = _one(ctx, sys_id)
    history = [_delivery(r) for r in ctx.conn.execute(
        f"SELECT {_DELIVERY_COLS} FROM gov.grc_delivery d WHERE d.link = %s ORDER BY d.id DESC LIMIT 50",  # noqa: S608
        (sys_id,)).fetchall()]
    return {"item": _link(row, _titles(ctx), _cache(ctx), history[0] if history else None), "deliveries": history}


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    control: str = Field(min_length=7, max_length=41)
    grc_control_id: int = Field(gt=0, lt=2**31)
    grc_control_label: str | None = Field(default=None, max_length=250)
    frequency: Literal["daily", "weekly", "monthly", "per_run"] | None = None
    reason: str = Field(min_length=10, max_length=500)


class LinkPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grc_control_id: int | None = Field(default=None, gt=0, lt=2**31)
    grc_control_label: str | None = Field(default=None, max_length=250)
    frequency: Literal["daily", "weekly", "monthly"] | None = None
    state: Literal["active", "paused", "retired"] | None = None
    reason: str = Field(min_length=10, max_length=500)


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=500)


def _event(ctx: Ctx, action: str, sys_id: str, detail: dict[str, Any]) -> None:
    ctx.conn.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                     "VALUES (%s, %s, %s, 'allow', %s)", (ctx.principal.audit_id, action, f"grc_link:{sys_id}",
                                                          Jsonb(detail)))


def _check_grc_control(ctx: Ctx, grc_id: int, label: str | None) -> str | None:
    """GRC kontrol listesi okunmuşsa seçilen kontrol listede (etkin otomatik) olmalı; GRC elle kontrole sonuç
    yazdırmaz. Liste henüz okunmamışsa (GRC kapalı veya ilk tur) kimlik kabul edilir; ret gönderimde görünür."""
    cache = _cache(ctx)
    if not cache:
        return label
    c = cache.get(grc_id)
    if c is None or not c["present"]:
        raise ApiError(422, "grc_kontrolu_gecersiz", "Bu kimlik GRC Platformu'nda etkin bir otomatik kontrol değil. "
                       "GRC yalnızca otomatik kontrollere makine sonucu yazdırır.")
    return label or f"{c['code']} {c['name']}"[:250]


def _refuse_frozen(ctx: Ctx, control: str) -> None:
    """Devredilen modülün kontrolü (ör. CMDB-07 maruziyet, GRC'ye devredildi) GRC'ye bağlanamaz (O1, ADR-0096)."""
    module = next((m for m in ctx.state.settings.handover.frozen_modules() if control in m.controls), None)
    if module is not None:
        raise ApiError(410, "devredildi", handover_message(module))


@router.post("/links", dependencies=[Depends(require_csrf)], status_code=201)
def create_link(body: LinkIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("platform", "ops_admin")
    try:
        kind, ref = ctl.parse_key(body.control)
    except ValueError as exc:
        raise ApiError(422, "kontrol_gecersiz", str(exc)) from None
    _refuse_frozen(ctx, body.control)
    if kind == "quality" and not ctx.conn.execute("SELECT 1 FROM insight.quality_rule WHERE sys_id = %s",
                                                  (ref,)).fetchone():
        raise ApiError(422, "kontrol_gecersiz", "Kalite kuralı bulunamadı.")
    if kind == "campaign" and not ctx.conn.execute("SELECT 1 FROM gov.campaign WHERE sys_id = %s", (ref,)).fetchone():
        raise ApiError(422, "kontrol_gecersiz", "Kampanya bulunamadı.")
    frequency = "per_run" if kind == "campaign" else (body.frequency or "weekly")
    if frequency == "per_run" and kind != "campaign":
        raise ApiError(422, "siklik_gecersiz", "Her çalışmada bir kez yalnızca kampanya sonucu için seçilir.")
    label = _check_grc_control(ctx, body.grc_control_id, body.grc_control_label)
    try:
        with ctx.conn.transaction():
            sid = ctx.conn.execute(
                """INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                (body.control, body.grc_control_id, label, frequency, body.reason.strip(),
                 ctx.principal.audit_id)).fetchone()[0]
            _event(ctx, "grc_link_create", sid, {"control": body.control, "grc_control_id": body.grc_control_id,
                                                 "frequency": frequency, "reason": body.reason.strip()[:200]})
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "bag_var", "Bu Evren kontrolü veya bu GRC kontrolü zaten bağlı. Bir GRC kontrolüne tek "
                                       "kaynak sonuç yazar (çelişen sonuç olmasın).") from None
    return {"item": link_detail(sid, ctx)["item"],
            "message": "Bağ kuruldu. Görev çalışanı ilk turda sonucu ve kanıtı GRC Platformu'na gönderir."}


@router.patch("/links/{sys_id}", dependencies=[Depends(require_csrf)])
def update_link(sys_id: str, body: LinkPatch, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("platform", "ops_admin")
    row = _one(ctx, sys_id)
    control, state, freq = row[1], row[5], row[4]
    if state == "retired":
        raise ApiError(409, "emekli", "Emekli bağ değiştirilemez; gerekirse yeni bağ kurun.")
    changes: dict[str, Any] = {}
    if body.frequency is not None and body.frequency != freq:
        if control.startswith("campaign:"):
            raise ApiError(422, "siklik_gecersiz", "Kampanya sonucu her çalışmada bir kez gider; sıklığı değişmez.")
        changes["frequency"] = body.frequency
    if body.grc_control_id is not None and body.grc_control_id != row[2]:
        changes["grc_control_id"] = body.grc_control_id
        changes["grc_control_label"] = _check_grc_control(ctx, body.grc_control_id, body.grc_control_label)
    elif body.grc_control_label is not None:
        changes["grc_control_label"] = body.grc_control_label
    if body.state is not None and body.state != state:
        changes["state"] = body.state
    if not changes:
        raise ApiError(422, "degisiklik_yok", "Değişiklik yok.")
    if set(changes) != {"state"} or changes["state"] == "active":
        _refuse_frozen(ctx, control)  # devredilen kontrolün bağı yalnız durdurulur ya da emekliye ayrılır
    sets = ", ".join(f"{k} = %({k})s" for k in changes)  # anahtarlar sabit alan adları
    try:
        with ctx.conn.transaction():
            ctx.conn.execute(f"""UPDATE gov.grc_link SET {sets}, note = %(note)s, updated_by = %(by)s,
                                        updated_at = now() WHERE sys_id = %(sid)s""",  # noqa: S608
                             {**changes, "note": body.reason.strip(), "by": ctx.principal.audit_id, "sid": sys_id})
            _event(ctx, "grc_link_update", sys_id, {**changes, "reason": body.reason.strip()[:200]})
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "bag_var", "Bu GRC kontrolü başka bir Evren kontrolüne bağlı.") from None
    return {"item": link_detail(sys_id, ctx)["item"]}


@router.post("/links/{sys_id}/send", dependencies=[Depends(require_csrf)], status_code=202)
def send_now(sys_id: str, body: ReasonIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("platform", "ops_admin")
    row = _one(ctx, sys_id)
    if row[5] != "active":
        raise ApiError(409, "etkin_degil", "Yalnızca etkin bağ gönderilir.")
    _refuse_frozen(ctx, row[1])
    with ctx.conn.transaction():
        ctx.conn.execute("UPDATE gov.grc_link SET send_requested_at = now(), send_requested_by = %s WHERE sys_id = %s",
                         (ctx.principal.audit_id, sys_id))
        _event(ctx, "grc_send_request", sys_id, {"control": row[1], "reason": body.reason.strip()[:200]})
    return {"item": link_detail(sys_id, ctx)["item"],
            "message": "Gönderim istendi. Görev çalışanı bir sonraki turda değerlendirir ve gönderir."}


@router.get("/evidence/{snapshot_id}")
def evidence(snapshot_id: str, ctx: Ctx = Depends(context),
             download: bool = Query(False)) -> Response:
    """GRC'ye giden kanıtın kayıttaki kararlı JSON'u. Baytların SHA-256'sı ``X-Evren-Content-SHA256`` başlığıyla ve
    GRC'deki dosya özetiyle aynıdır; içerik kayıtlı özetle uyuşmazsa 409."""
    ctx.require("cmdb_ci", "read")
    if len(snapshot_id) != 32 or not all(c in "0123456789abcdef" for c in snapshot_id):
        raise ApiError(400, "gecersiz_kimlik", "Kanıt kimliği 32 haneli küçük harf onaltılık olmalı.")
    row = ctx.conn.execute("""SELECT content, content_sha256, generated_at FROM insight.evidence_snapshot
                               WHERE sys_id = %s AND kind = 'grc_control'""", (snapshot_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Kanıt bulunamadı.")
    content, sha, at = row
    if content_sha256(content) != sha:
        ctx.security_event("grc_evidence_tampered", "deny", f"evidence_snapshot:{snapshot_id}", {"sha256": sha})
        raise ApiError(409, "kanit_bozuk", "Kanıt içeriği kayıtlı özetle uyuşmuyor (değiştirilmiş olabilir).")
    headers = {"X-Evren-Content-SHA256": sha}
    if download:
        name = f"evren-grc-{str(content.get('control', 'kontrol')).replace(':', '-')[:40]}-{at:%Y%m%d}-{snapshot_id[:8]}.json"
        headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return Response(canonical(content), media_type="application/json", headers=headers)
