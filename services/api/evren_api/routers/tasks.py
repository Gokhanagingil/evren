"""Yönetişim görevleri (U8.4, ADR-0035, F1-24).

* Herkes kendine ve grubuna atanan görevleri görür ve kararını verir (``mine``, ``group``).
* Konfigürasyon yöneticisi (``governance`` / ``task_admin``) görev açar, iptal eder, bütün görevleri ve kanalları
  yönetir; Denetçi (``audit_read``) hepsini salt okunur görür.
* Görev ServiceNow kanalındaysa görev çalışanı teslim eder (``pg_notify('evren_task')`` ile uyanır). Karar Evren'de
  verilir; çalışan ServiceNow kaydını kararla kapatır.
* Kanal devri (A1.4, ADR-0060): devir hazırlığı ölçümü, "yeni görevleri Evren'e aç" (Evren varsayılan, ServiceNow
  devrediliyor), açık görevlerin taşınması (çalışan ServiceNow kaydını kapatır), emekliye ayırma. Toplu karar
  (yalnız "Doğrulandı / yapıldı"; bulgu görevleri tek tek).
"""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from evren_core.governance import (
    CHANNEL_LIFECYCLE_TR,
    DECISIONS,
    OUTCOMES,
    ChannelSettings,
    HandoverStats,
    Party,
    channel_transition,
    handover_step,
    pick_assignee,
    transfer_readiness,
)
from evren_core.priority import PRIORITY_TR

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash

router = APIRouter(prefix="/api/v1", tags=["gorevler"])

_KEY = r"^[A-Za-z0-9_.:-]{8,128}$"
_SYSID = re.compile(r"^[0-9a-f]{32}$")
MIN_TEXT = 10
KIND_TR = {"manual": "Tek seferlik", "attestation": "Veri güncelliği teyidi", "access_review": "Erişim gözden geçirme",
           "checklist": "Kontrol listesi", "finding": "Bulgu"}
BASIS_TR = {"owned_by": "CI sahibi", "managed_by": "CI'ı yöneten", "support_group": "Destek grubu",
            "assigned": "Elle atandı", "unassigned": "Atanmamış"}
BULK_MAX = 200
DELIVERY_TR = {"pending": "Teslim bekliyor", "delivered": "ServiceNow'da açık", "not_needed": "Evren'de",
               "failed": "Teslim edilemedi", "closed_sent": "ServiceNow'da kapatıldı",
               "kept_in_evren": "Evren'de (ServiceNow'da karşılık yok)"}


def _admin(ctx: Ctx) -> bool:
    return ctx.grant("governance", "task_admin").allowed


def _auditor(ctx: Ctx) -> bool:
    return ctx.grant("audit", "audit_read").allowed


def _my_groups(ctx: Ctx, user: dict[str, str] | None) -> list[str]:
    if not user:
        return []
    return [r[0] for r in ctx.conn.execute('SELECT "group" FROM ref.sys_user_grmember WHERE "user" = %s',
                                           (user["sys_id"],)).fetchall()]


_SELECT = """SELECT t.sys_id, t.number, t.kind, t.title, t.state, t.outcome, t.due_at, t.created_at, t.closed_at,
                    t.channel, ch.label_tr, ch.kind, t.delivery_status, t.external_number, t.external_closed,
                    t.ci_sys_id, ci.name, ci.sys_class_name, t.assignee_user, coalesce(u.name, u.user_name),
                    t.assignee_group, g.name, t.assignee_basis, t.source, t.priority, t.priority_basis
               FROM gov.task t
               JOIN gov.task_channel ch ON ch.name = t.channel
               LEFT JOIN cmdb.cmdb_ci ci ON ci.sys_id = t.ci_sys_id
               LEFT JOIN ref.sys_user u ON u.sys_id = t.assignee_user
               LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignee_group"""


def _item(r: tuple[Any, ...]) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "sys_id": r[0], "number": r[1], "kind": r[2], "kind_tr": KIND_TR.get(r[2], r[2]), "title": r[3],
        "state": r[4], "outcome": r[5], "outcome_tr": OUTCOMES.get(r[5]) if r[5] else None,
        "due_at": r[6].isoformat(), "overdue": r[4] == "open" and r[6] < now, "created_at": r[7].isoformat(),
        "closed_at": r[8].isoformat() if r[8] else None,
        "channel": r[9], "channel_tr": r[10], "channel_kind": r[11], "delivery_status": r[12],
        "delivery_tr": DELIVERY_TR.get(r[12], r[12]), "external_number": r[13], "external_closed": r[14],
        "ci": {"sys_id": r[15], "name": r[16], "class": r[17]} if r[15] else None,
        "assignee": {"user": r[18], "user_name": r[19], "group": r[20], "group_name": r[21], "basis": r[22],
                     "basis_tr": BASIS_TR.get(r[22], r[22])},
        "source": r[23],
        # Öncelik (P1.4): kural görevinde hesaplanır (hizmet kritikliği × kural önemi); diğer görevlerde yok
        "priority": r[24], "priority_tr": PRIORITY_TR.get(r[24]) if r[24] else None,
        "priority_basis": r[25],
    }


@router.get("/tasks")
def list_tasks(ctx: Ctx = Depends(context),
               view: Literal["mine", "all", "unassigned", "attention"] = "mine",
               state: Literal["open", "closed", "all"] = "open", q: str = Query("", max_length=120),
               campaign: str | None = Query(None, pattern=r"^[0-9a-f]{32}$"),
               limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict[str, Any]:
    """Görevler. ``mine``: bana veya grubuma atanan; ``all``/``unassigned``/``attention`` Konfigürasyon yöneticisi ve
    Denetçi içindir (``attention``: teslim edilemeyen veya ServiceNow'da kararsız kapatılan)."""
    admin, auditor = _admin(ctx), _auditor(ctx)
    user = ctx.sys_user()
    groups = _my_groups(ctx, user)
    conds: list[str] = []
    params: list[Any] = []
    if view == "mine":
        conds.append("(t.assignee_user = %s OR t.assignee_group = ANY(%s))")
        params += [user["sys_id"] if user else None, groups]
    elif not (admin or auditor):
        ctx.require("governance", "task_admin")
    elif view == "unassigned":
        conds.append("t.assignee_basis = 'unassigned'")
    elif view == "attention":
        conds.append("(t.delivery_status = 'failed' OR (t.external_closed AND t.state = 'open'))")
    if state == "open":
        conds.append("t.state = 'open'")
    elif state == "closed":
        conds.append("t.state <> 'open'")
    if campaign:
        conds.append("t.source = 'campaign' AND t.source_ref = %s")
        params.append(campaign)
    if q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conds.append("(t.title ILIKE %s OR t.number ILIKE %s OR ci.name ILIKE %s)")
        params += [like, like, like]
    where = " AND ".join(conds) or "true"
    with ctx.conn.cursor() as cur:
        cur.execute(f"{_SELECT} WHERE {where} ORDER BY (t.state = 'open') DESC, coalesce(t.priority, 3), t.due_at, t.number "
                    "LIMIT %s OFFSET %s",
                    (*params, limit + 1, offset))
        rows = cur.fetchall()
        cur.execute("""SELECT count(*) FILTER (WHERE assignee_user = %s OR assignee_group = ANY(%s)),
                              count(*), count(*) FILTER (WHERE assignee_basis = 'unassigned'),
                              count(*) FILTER (WHERE delivery_status = 'failed' OR external_closed)
                         FROM gov.task WHERE state = 'open'""", (user["sys_id"] if user else None, groups))
        mine, all_, unassigned, attention = cur.fetchone()  # type: ignore[misc]
    more = len(rows) > limit
    counts = {"mine": mine}
    if admin or auditor:
        counts |= {"all": all_, "unassigned": unassigned, "attention": attention}
    return {"items": [_item(r) for r in rows[:limit]], "more": more, "counts": counts,
            "can_admin": admin, "can_read_all": admin or auditor, "mapped": user is not None}


def _load(ctx: Ctx, sys_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not _SYSID.fullmatch(sys_id):
        raise ApiError(404, "bulunamadi", "Görev bulunamadı.")
    with ctx.conn.cursor() as cur:
        cur.execute(f"{_SELECT} WHERE t.sys_id = %s", (sys_id,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Görev bulunamadı.")
        cur.execute("""SELECT description, outcome_note, closed_by, created_by, delivery_note, external_state,
                              due_at, dedup_key, source_ref FROM gov.task WHERE sys_id = %s""", (sys_id,))
        extra = cur.fetchone()
    item = _item(row)
    user = ctx.sys_user()
    mine = bool(user) and (item["assignee"]["user"] == user["sys_id"]
                           or (item["assignee"]["group"] in _my_groups(ctx, user)))
    if not (mine or _admin(ctx) or _auditor(ctx)):
        raise ApiError(404, "bulunamadi", "Görev bulunamadı.")  # varlığı sızdırılmaz
    item |= {"description": extra[0], "outcome_note": extra[1], "closed_by": extra[2], "created_by": extra[3],
             "delivery_note": extra[4], "external_state": extra[5], "source_ref": extra[8]}
    return item, {"mine": mine, "user": user}


def review_checklist(cur: psycopg.Cursor[Any], source: str | None, source_ref: str | None) -> list[str]:
    """Kampanya görevinin kontrol listesi (ADR-0087): doluysa teyit yalnız gözden geçirme ekranından yapılır."""
    if source != "campaign" or not source_ref:
        return []
    row = cur.execute("SELECT checklist FROM gov.campaign WHERE sys_id = %s", (source_ref,)).fetchone()
    return list(row[0] or []) if row else []


REVIEW_ONLY = ("confirmed", "corrected")


@router.get("/tasks/{sys_id}")
def get_task(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    item, who = _load(ctx, sys_id)
    rows = ctx.conn.execute("SELECT at, actor, action, detail FROM gov.task_event WHERE task = %s ORDER BY id DESC LIMIT 50",
                            (sys_id,)).fetchall()
    item["events"] = [{"at": a.isoformat(), "actor": b, "action": c, "detail": d} for a, b, c, d in rows]
    open_ = item["state"] == "open"
    item["can_complete"] = open_ and (who["mine"] or _admin(ctx))
    item["can_cancel"] = open_ and _admin(ctx)
    if item["source"] == "exposure":
        # Maruziyet görevi (ADR-0062): risk kabulü Evren'de değil, zafiyet yönetimi aracındadır (geçerli değil yok).
        # Bakım yapıldı denince bir sonraki tarama doğrular; hâlâ gerekiyorsa yeni görev açılır.
        item["outcomes"] = [{"id": k, "label": v} for k, v in EXPOSURE_OUTCOMES.items()]
    elif item["kind"] == "finding":
        # Kural görevi (ADR-0037): karar bulguya döner — istisna veya sorumlu ayıklaması
        item["outcomes"] = [{"id": "corrected", "label": "Düzeltildi (kural sonraki değerlendirmede doğrular)"},
                            {"id": "not_applicable", "label": "Geçerli değil (süreli istisna)"},
                            {"id": "rejected", "label": "Reddedildi (sorumlusu ben değilim)"}]
        item["finding"] = _finding(ctx, item.get("source_ref"))
        if (item["finding"] or {}).get("grc"):
            # GRC'ye bağlı kural (C1.7, ADR-0088): "geçerli değil" istisna değil, istisna talebidir
            item["outcomes"][1]["label"] = "Geçerli değil (istisna talebi; GRC istisnasıyla karara bağlanır)"
    else:
        item["outcomes"] = [{"id": k, "label": OUTCOMES[k]} for k in DECISIONS]
    with ctx.conn.cursor() as cur:
        checklist = review_checklist(cur, item["source"], item.get("source_ref"))
        review = cur.execute("SELECT sys_id, reviewed_at, outcome FROM gov.task_review WHERE task = %s",
                             (sys_id,)).fetchone()
    if checklist:
        # Gözden geçirme (ADR-0087): teyit kontrol listesiyle ve kanıtla; buradan yalnız "geçerli değil" ve "ret"
        item["review"] = {"required": True, "items": len(checklist), "can_review": open_ and who["mine"],
                          "done": {"sys_id": review[0], "reviewed_at": review[1].isoformat(), "outcome": review[2]}
                          if review else None}
        item["outcomes"] = [o for o in item["outcomes"] if o["id"] not in REVIEW_ONLY]
    return item


def _finding(ctx: Ctx, finding: str | None) -> dict[str, Any] | None:
    if not finding:
        return None
    row = ctx.conn.execute("""SELECT f.sys_id, f.state, q.sys_id, q.name, q.description, q.exception_days, f.details,
                                     f.exception_until, f.exception_requested_at,
                                     (SELECT coalesce(l.grc_control_label, l.grc_control_id::text) FROM gov.grc_link l
                                       WHERE l.control = 'quality:' || q.sys_id AND l.state <> 'retired')
                                FROM insight.finding f JOIN insight.quality_rule q ON q.sys_id = f.rule
                               WHERE f.sys_id = %s""", (finding,)).fetchone()
    if row is None:
        return None
    return {"sys_id": row[0], "state": row[1], "rule": {"sys_id": row[2], "name": row[3], "why": row[4]},
            "exception_days": row[5], "summary": (row[6] or {}).get("text") or "",
            "exception_until": row[7].isoformat() if row[7] else None,
            "exception_requested_at": row[8].isoformat() if row[8] else None, "grc": row[9]}


class AssigneeIn(BaseModel):
    mode: Literal["auto", "user", "group"] = "auto"
    sys_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(default="", max_length=4000)
    ci_sys_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    assignee: AssigneeIn = Field(default_factory=AssigneeIn)
    due_days: int = Field(default=14, ge=1, le=365)
    channel: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{1,40}$")
    idempotency_key: str = Field(pattern=_KEY)


def _party(cur: psycopg.Cursor[Any], table: str, sys_id: str | None) -> Party | None:
    if not sys_id:
        return None
    cur.execute(f"SELECT sys_id, active, source FROM ref.{table} WHERE sys_id = %s", (sys_id,))  # noqa: S608 - sabit tablo
    r = cur.fetchone()
    return Party(r[0], r[1], r[2]) if r else None


@router.post("/tasks", dependencies=[Depends(require_csrf)], status_code=201)
def create_task(body: TaskIn, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Tek seferlik görev aç. Sorumlu: CI'ın sahibi → yöneteni → destek grubu (``auto``) veya seçilen kişi/grup."""
    ctx.require("governance", "task_admin")
    p = ctx.principal
    digest = request_hash("task", body.model_dump(mode="json", exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        ci = None
        if body.ci_sys_id:
            cur.execute("SELECT sys_id, name, sys_class_name, owned_by, managed_by, support_group FROM cmdb.cmdb_ci "
                        "WHERE sys_id = %s", (body.ci_sys_id,))
            ci = cur.fetchone()
            if ci is None or not ctx.grant(ci[2], "read").allowed:
                raise ApiError(404, "ci_yok", "CI bulunamadı.")
        if body.assignee.mode == "auto":
            if ci is None:
                raise ApiError(422, "ci_gerekli", "Sorumluyu CI'dan bulmak için bir CI seçin veya kişi/grup seçin.")
            who = pick_assignee(owned_by=_party(cur, "sys_user", ci[3]), managed_by=_party(cur, "sys_user", ci[4]),
                                support_group=_party(cur, "sys_user_group", ci[5]))
            user, grp, basis = who.user, who.group, who.basis
        else:
            table = "sys_user" if body.assignee.mode == "user" else "sys_user_group"
            target = _party(cur, table, body.assignee.sys_id)
            if target is None or not target.active:
                raise ApiError(422, "sorumlu_yok", "Seçilen kişi veya grup bulunamadı ya da pasif.")
            user, grp, basis = (target.sys_id, None, "assigned") if table == "sys_user" else (None, target.sys_id,
                                                                                              "assigned")
        if body.channel:
            cur.execute("SELECT name, kind FROM gov.task_channel WHERE lifecycle = 'active' AND name = %s",
                        (body.channel,))
        else:
            cur.execute("SELECT name, kind FROM gov.task_channel WHERE lifecycle = 'active' AND is_default")
        ch = cur.fetchone()
        if ch is None:
            raise ApiError(422, "kanal_yok", "Etkin görev kanalı bulunamadı.")
        due = datetime.now(UTC) + timedelta(days=body.due_days)
        cur.execute("""INSERT INTO gov.task (kind, title, description, ci_sys_id, assignee_user, assignee_group,
                                             assignee_basis, due_at, source, channel, delivery_status, created_by)
                       VALUES ('manual', %s, %s, %s, %s, %s, %s, %s, 'manual', %s, %s, %s)
                       RETURNING sys_id, number""",
                    (body.title.strip(), body.description.strip(), body.ci_sys_id, user, grp, basis, due, ch[0],
                     "not_needed" if ch[1] == "evren" else "pending", p.audit_id))
        sys_id, number = cur.fetchone()  # type: ignore[misc]
        cur.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, 'created', %s)",
                    (sys_id, p.audit_id, Jsonb({"channel": ch[0], "basis": basis})))
        cur.execute("SELECT pg_notify('evren_task', %s)", (sys_id,))
        msg = f"{number} açıldı ({BASIS_TR[basis]})."
        if basis == "unassigned":
            msg = f"{number} açıldı ama CI'ın sahibi, yöneteni ve destek grubu yok: görev atanmamış listesinde."
        response = {"sys_id": sys_id, "number": number, "basis": basis, "channel": ch[0], "message": msg}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/tasks", digest, 201, response)
    return JSONResponse({**response, "replayed": False}, status_code=201)


EXPOSURE_OUTCOMES = {"corrected": "Bakım yapıldı (sonraki tarama doğrular; hâlâ gerekiyorsa görev yeniden açılır)",
                     "rejected": "Reddedildi (sorumlusu ben değilim)"}


class CompleteIn(BaseModel):
    outcome: Literal["confirmed", "corrected", "not_applicable", "rejected"]
    note: str = Field(default="", max_length=2000)


@router.post("/tasks/{sys_id}/complete", dependencies=[Depends(require_csrf)])
def complete_task(sys_id: str, body: CompleteIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Görevin kararı: sorumlu kişi, sorumlu grubun üyesi veya Konfigürasyon yöneticisi verir."""
    item, who = _load(ctx, sys_id)
    if not (who["mine"] or _admin(ctx)):
        ctx.require("governance", "task_admin")
    if item["state"] != "open":
        raise ApiError(409, "kapali", "Görev zaten kapalı.")
    if item["source"] == "exposure" and body.outcome not in EXPOSURE_OUTCOMES:
        raise ApiError(422, "gecersiz_karar", "Güvenlik bakımı görevinde karar: bakım yapıldı veya reddedildi.")
    note = body.note.strip()
    if body.outcome != "confirmed" and len(note) < MIN_TEXT:
        raise ApiError(422, "aciklama_gerekli", f"Bu karar için en az {MIN_TEXT} karakterlik açıklama yazın.")
    actor = ctx.principal.audit_id
    with ctx.conn.cursor() as cur:
        if body.outcome in REVIEW_ONLY and review_checklist(cur, item["source"], item.get("source_ref")):
            raise ApiError(409, "gozden_gecirme_gerekli", "Bu görev gözden geçirme ekranında kontrol listesiyle teyit "
                                                          "edilir; teyit kanıt olarak saklanır.")
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("""UPDATE gov.task SET state = 'done', outcome = %s, outcome_note = %s, closed_by = %s,
                              closed_at = now() WHERE sys_id = %s AND state = 'open'""",
                    (body.outcome, note or None, actor, sys_id))
        if not cur.rowcount:
            raise ApiError(409, "kapali", "Görev zaten kapalı.")
        cur.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, 'completed', %s)",
                    (sys_id, actor, Jsonb({"outcome": body.outcome})))
        cur.execute("SELECT pg_notify('evren_task', %s)", (sys_id,))
    tail = " ServiceNow kaydı da kapatılacak." if item["delivery_status"] == "delivered" else ""
    return {"sys_id": sys_id, "state": "done", "message": f"{item['number']} kapatıldı: {OUTCOMES[body.outcome]}.{tail}"}


class BulkCompleteIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=BULK_MAX)
    note: str = Field(default="", max_length=2000)


@router.post("/tasks/bulk-complete", dependencies=[Depends(require_csrf)])
def bulk_complete(body: BulkCompleteIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Seçilen görevleri "Doğrulandı / yapıldı" kararıyla kapatır (ör. sahiplik teyidi kampanyası). Her görev ayrı
    denetlenir: yalnız kişinin veya grubunun görevi (Konfigürasyon yöneticisi hepsini); bulgu görevi ve kapalı görev
    atlanır, nedeni döner. Görünmeyen görevin varlığı sızmaz ("bulunamadı")."""
    ids = list(dict.fromkeys(i for i in body.ids if _SYSID.fullmatch(i)))
    admin = _admin(ctx)
    user = ctx.sys_user()
    groups = _my_groups(ctx, user)
    note = body.note.strip() or None
    actor = ctx.principal.audit_id
    done: list[str] = []
    skipped: list[dict[str, str]] = []
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("""SELECT t.sys_id, t.number, t.kind, t.state, t.assignee_user, t.assignee_group,
                              t.source = 'campaign' AND coalesce(jsonb_array_length(c.checklist), 0) > 0
                         FROM gov.task t LEFT JOIN gov.campaign c ON t.source = 'campaign' AND c.sys_id = t.source_ref
                        WHERE t.sys_id = ANY(%s) FOR UPDATE OF t""", (ids,))
        rows = {r[0]: r for r in cur.fetchall()}
        for sid in body.ids:
            r = rows.get(sid)
            mine = bool(r) and bool(user) and (r[4] == user["sys_id"] or r[5] in groups)  # type: ignore[index]
            if r is None or not (mine or admin):
                skipped.append({"id": sid, "reason": "Görev bulunamadı."})
            elif r[3] != "open":
                skipped.append({"id": sid, "number": r[1], "reason": "Görev zaten kapalı."})
            elif r[2] == "finding":
                skipped.append({"id": sid, "number": r[1], "reason": "Bulgu görevi tek tek karara bağlanır."})
            elif r[6]:
                skipped.append({"id": sid, "number": r[1],
                                "reason": "Kontrol listeli gözden geçirme tek tek teyit edilir (kanıt)."})
            else:
                cur.execute("""UPDATE gov.task SET state = 'done', outcome = 'confirmed', outcome_note = %s,
                                      closed_by = %s, closed_at = now() WHERE sys_id = %s AND state = 'open'""",
                            (note, actor, sid))
                cur.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, 'completed', %s)",
                            (sid, actor, Jsonb({"outcome": "confirmed", "bulk": True})))
                done.append(sid)
        if done:
            cur.execute("SELECT pg_notify('evren_task', 'bulk')")
    msg = f"{len(done)} görev kapatıldı: {OUTCOMES['confirmed']}."
    if skipped:
        msg += f" {len(skipped)} görev atlandı."
    return {"done": done, "skipped": skipped, "message": msg}


class CancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/tasks/{sys_id}/cancel", dependencies=[Depends(require_csrf)])
def cancel_task(sys_id: str, body: CancelIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("governance", "task_admin")
    item, _ = _load(ctx, sys_id)
    if len(body.reason.strip()) < MIN_TEXT:
        raise ApiError(422, "gerekce_gerekli", f"İptal gerekçesi en az {MIN_TEXT} karakter olmalı.")
    actor = ctx.principal.audit_id
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("""UPDATE gov.task SET state = 'cancelled', outcome = 'cancelled', outcome_note = %s,
                              closed_by = %s, closed_at = now() WHERE sys_id = %s AND state = 'open'""",
                    (body.reason.strip(), actor, sys_id))
        if not cur.rowcount:
            raise ApiError(409, "kapali", "Görev zaten kapalı.")
        cur.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, %s, 'cancelled', %s)",
                    (sys_id, actor, Jsonb({"reason": body.reason.strip()})))
        cur.execute("SELECT pg_notify('evren_task', %s)", (sys_id,))
    return {"sys_id": sys_id, "state": "cancelled", "message": f"{item['number']} iptal edildi."}


@router.get("/task-channels")
def list_channels(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    if not (_admin(ctx) or _auditor(ctx)):
        ctx.require("governance", "task_admin")
    with ctx.conn.cursor() as cur:
        cur.execute("""SELECT c.name, c.kind, c.label_tr, c.lifecycle, c.is_default, c.settings, c.updated_by, c.updated_at,
                              count(t.sys_id) FILTER (WHERE t.state = 'open'),
                              count(t.sys_id) FILTER (WHERE t.delivery_status = 'failed' AND t.state = 'open'),
                              count(t.sys_id) FILTER (WHERE t.transfer_to IS NOT NULL)
                         FROM gov.task_channel c LEFT JOIN gov.task t ON t.channel = c.name
                        GROUP BY c.name ORDER BY c.is_default DESC, c.name""")
        channels = [{"name": a, "kind": b, "label_tr": c, "lifecycle": d, "lifecycle_tr": CHANNEL_LIFECYCLE_TR.get(d, d),
                     "is_default": e, "settings": f, "updated_by": g, "updated_at": h.isoformat() if h else None,
                     "open": i, "failed": j, "transfer_pending": k}
                    for a, b, c, d, e, f, g, h, i, j, k in cur.fetchall()]
        for ch in channels:
            if ch["kind"] != "evren":
                try:  # eksik kaydedilmiş ayar varsayılanlarla tamamlanır (ekranda "undefined" görünmesin)
                    ch["settings"] = ChannelSettings.from_json(ch["settings"] or {}).to_json()
                except ValueError:
                    pass
                ch["handover"] = _handover(ctx, cur, ch)
        cur.execute("""SELECT seen_at, stopped_at, details FROM ingest.worker_heartbeat WHERE kind = 'governance'
                        ORDER BY seen_at DESC LIMIT 1""")
        hb = cur.fetchone()
    worker = None
    if hb:
        worker = {"seen_at": hb[0].isoformat(), "stopped": hb[1] is not None, "channel": (hb[2] or {}).get("channel"),
                  "alive": hb[1] is None and hb[0] > datetime.now(UTC) - timedelta(minutes=5)}
    return {"channels": channels, "worker": worker, "can_admin": _admin(ctx)}


def _handover(ctx: Ctx, cur: psycopg.Cursor[Any], ch: dict[str, Any]) -> dict[str, Any]:
    """Devir kartı (ADR-0060): adım ve hazırlık ölçümü. Sorumlunun Evren'de görevi görebilmesi: Entra oturumunda kişi
    veya grup üyesinin değişmez kimliği (``entra_oid``) eşlenmiş olmalı; geliştirme oturumunda etkin kullanıcı yeter."""
    mapped = "x.entra_oid IS NOT NULL" if ctx.state.settings.auth_mode == "entra" else "x.active"
    cur.execute(f"""
        SELECT count(*) FILTER (WHERE t.state = 'open'),
               count(*) FILTER (WHERE t.state = 'open' AND NOT (
                   EXISTS (SELECT 1 FROM ref.sys_user x WHERE x.sys_id = t.assignee_user AND x.active AND {mapped})
                   OR EXISTS (SELECT 1 FROM ref.sys_user_grmember m JOIN ref.sys_user x ON x.sys_id = m."user"
                               WHERE m."group" = t.assignee_group AND x.active AND {mapped}))),
               count(*) FILTER (WHERE t.state = 'open' AND nullif(trim(u.email), '') IS NULL
                                  AND nullif(trim(g.email), '') IS NULL),
               count(*) FILTER (WHERE t.state = 'open' AND t.assignee_basis = 'unassigned'),
               count(*) FILTER (WHERE t.transfer_to IS NOT NULL),
               count(*) FILTER (WHERE t.transfer_to IS NOT NULL AND t.transfer_attempts > 0),
               count(*) FILTER (WHERE t.state = 'done' AND t.outcome = ANY(%s) AND t.closed_at > now() - interval '30 days'),
               (SELECT count(DISTINCT e.task) FROM gov.task_event e JOIN gov.task t2 ON t2.sys_id = e.task
                 WHERE e.action = 'external_closed' AND e.at > now() - interval '30 days'
                   AND (t2.channel = %s OR EXISTS (SELECT 1 FROM gov.task_event f WHERE f.task = e.task
                                                     AND f.action = 'transferred' AND f.detail->>'from' = %s)))
          FROM gov.task t
          LEFT JOIN ref.sys_user u ON u.sys_id = t.assignee_user
          LEFT JOIN ref.sys_user_group g ON g.sys_id = t.assignee_group
         WHERE t.channel = %s""", (list(DECISIONS), ch["name"], ch["name"], ch["name"]))  # noqa: S608 - koşul sabit
    stats = HandoverStats(*[int(v or 0) for v in cur.fetchone()])  # type: ignore[union-attr]
    state, findings = transfer_readiness(stats)
    step = handover_step(ch["lifecycle"], open_tasks=stats.open_tasks, pending_transfers=stats.pending_transfers)
    return {"step": step, "state": state, "findings": findings, "stats": stats.__dict__}


def _channel_event(cur: psycopg.Cursor[Any], actor: str, action: str, name: str, detail: dict[str, Any]) -> None:
    cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                "VALUES (%s, %s, %s, 'allow', %s)", (actor, action, f"task_channel:{name}", Jsonb(detail)))


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


def _reason(body: ReasonIn) -> str:
    reason = body.reason.strip()
    if len(reason) < MIN_TEXT:
        raise ApiError(422, "gerekce_gerekli", f"Gerekçe en az {MIN_TEXT} karakter olmalı.")
    return reason


@router.post("/task-channels/{name}/handover", dependencies=[Depends(require_csrf)])
def start_handover(name: str, body: ReasonIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Devrin ilk adımı: yeni görevler Evren'de açılır (Evren varsayılan kanal), bu kanal "devrediliyor" olur (yeni
    görev almaz; açık görevleri eşitlenmeye devam eder). Geri alınabilir (kanalı yeniden etkin yapmak)."""
    ctx.require("governance", "task_admin")
    reason = _reason(body)
    actor = ctx.principal.audit_id
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("SELECT kind, lifecycle, is_default FROM gov.task_channel WHERE name = %s FOR UPDATE", (name,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Kanal bulunamadı.")
        kind, lifecycle, is_default = row
        if kind == "evren":
            raise ApiError(422, "evren_kanali", "Evren kanalı devredilmez; devir başka bir kanaldan Evren'e yapılır.")
        if lifecycle != "active":
            raise ApiError(409, "etkin_degil", "Devir yalnız etkin kanaldan başlar.")
        cur.execute("UPDATE gov.task_channel SET is_default = false, updated_by = %s, updated_at = now() WHERE is_default",
                    (actor,))
        cur.execute("UPDATE gov.task_channel SET is_default = true, updated_by = %s, updated_at = now() "
                    "WHERE kind = 'evren' AND name = 'evren'", (actor,))
        cur.execute("UPDATE gov.task_channel SET lifecycle = 'retiring', updated_by = %s, updated_at = now() "
                    "WHERE name = %s", (actor, name))
        _channel_event(cur, actor, "task_channel_handover", name, {"step": "start", "was_default": is_default,
                                                                   "reason": reason})
        cur.execute("SELECT pg_notify('evren_task', %s)", (name,))
    return {"name": name, "message": "Yeni görevler artık Evren'de açılıyor. Açık görevler taşınana kadar bu kanalda "
                                     "eşitlenmeye devam eder."}


@router.post("/task-channels/{name}/transfer", dependencies=[Depends(require_csrf)])
def request_transfer(name: str, body: ReasonIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Devredilen kanalın açık görevleri Evren'e taşınır. Görev çalışanı ServiceNow kaydını standart alanlarla kapatır
    ve görevin kanalını değiştirir; görevin kimliği, numarası ve geçmişi aynı kalır. Tekrar istemek zararsızdır."""
    ctx.require("governance", "task_admin")
    reason = _reason(body)
    actor = ctx.principal.audit_id
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("SELECT kind, lifecycle FROM gov.task_channel WHERE name = %s FOR UPDATE", (name,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Kanal bulunamadı.")
        if row[0] == "evren":
            raise ApiError(422, "evren_kanali", "Evren kanalından taşıma yapılmaz.")
        if row[1] != "retiring":
            raise ApiError(409, "devir_baslamadi", "Önce yeni görevleri Evren'e açın (kanal devrediliyor olmalı); "
                                                   "aksi hâlde taşınan görevlerin yerine yenileri bu kanala açılır.")
        # Yeni istek ve daha önce ServiceNow kaydı kapatılamadığı için bekleyen görevler (yeniden denenir)
        cur.execute("""UPDATE gov.task SET transfer_to = 'evren', transfer_attempts = 0
                        WHERE channel = %s AND state = 'open' AND (transfer_to IS NULL OR transfer_attempts > 0)
                        RETURNING sys_id""", (name,))
        ids = [r[0] for r in cur.fetchall()]
        if ids:
            cur.execute("""INSERT INTO gov.task_event (task, actor, action, detail)
                           SELECT x, %s, 'transfer_requested', %s FROM unnest(%s::text[]) AS x""",
                        (actor, Jsonb({"from": name, "to": "evren"}), ids))
        _channel_event(cur, actor, "task_transfer_request", name, {"count": len(ids), "reason": reason})
        cur.execute("SELECT pg_notify('evren_task', %s)", (name,))
    return {"name": name, "requested": len(ids),
            "message": f"{len(ids)} açık görev Evren'e taşınacak; görev çalışanı ServiceNow kayıtlarını kapatıyor."
            if ids else "Taşınacak açık görev yok."}


class ChannelPatch(BaseModel):
    is_default: bool | None = None
    lifecycle: Literal["shadow", "active", "retiring", "retired"] | None = None
    settings: dict[str, Any] | None = None
    reason: str = Field(min_length=1, max_length=500)


@router.patch("/task-channels/{name}", dependencies=[Depends(require_csrf)])
def update_channel(name: str, body: ChannelPatch, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Varsayılan kanal, yaşam döngüsü ve ServiceNow ayarı (hedef tablo, durum eşlemesi, varsayılan atama grubu)."""
    ctx.require("governance", "task_admin")
    if len(body.reason.strip()) < MIN_TEXT:
        raise ApiError(422, "gerekce_gerekli", f"Gerekçe en az {MIN_TEXT} karakter olmalı.")
    actor = ctx.principal.audit_id
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("SELECT kind, lifecycle, is_default, settings FROM gov.task_channel WHERE name = %s FOR UPDATE", (name,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "Kanal bulunamadı.")
        kind, lifecycle, is_default, settings = row
        changes: dict[str, Any] = {}
        if body.settings is not None:
            if kind != "servicenow":
                raise ApiError(422, "ayar_yok", "Evren kanalının ayarı yoktur.")
            try:
                settings = ChannelSettings.from_json(body.settings).to_json()
            except ValueError as exc:
                raise ApiError(422, "ayar_gecersiz", str(exc)) from None
            changes["settings"] = settings
        if body.lifecycle is not None and body.lifecycle != lifecycle:
            cur.execute("""SELECT count(*) FILTER (WHERE state = 'open'), count(*) FILTER (WHERE transfer_to IS NOT NULL)
                             FROM gov.task WHERE channel = %s""", (name,))
            open_n, pending_n = cur.fetchone()  # type: ignore[misc]
            why = channel_transition(kind, lifecycle, body.lifecycle, is_default=is_default, open_tasks=open_n,
                                     pending_transfers=pending_n)
            if why:
                raise ApiError(409 if open_n or pending_n else 422, "gecis_yapilamaz", why)
            changes["lifecycle"] = lifecycle = body.lifecycle
        if body.is_default and not is_default:
            if lifecycle != "active":
                raise ApiError(422, "etkin_degil", "Yalnızca etkin kanal varsayılan olabilir.")
            cur.execute("UPDATE gov.task_channel SET is_default = false, updated_by = %s, updated_at = now() "
                        "WHERE is_default", (actor,))
            changes["is_default"] = True
        elif is_default and (body.is_default is False or lifecycle != "active"):
            raise ApiError(422, "varsayilan_gerekli", "Varsayılan kanal kaldırılmadan önce başka bir kanalı varsayılan "
                                                       "yapın.")
        if not changes:
            return {"name": name, "changed": [], "message": "Değişiklik yok."}
        cur.execute("""UPDATE gov.task_channel SET settings = %s, lifecycle = %s,
                              is_default = CASE WHEN %s THEN true ELSE is_default END, updated_by = %s, updated_at = now()
                        WHERE name = %s""",
                    (Jsonb(settings), lifecycle, bool(changes.get("is_default")), actor, name))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'task_channel_update', %s, 'allow', %s)",
                    (actor, f"task_channel:{name}", Jsonb({"changes": sorted(changes), "reason": body.reason.strip()})))
        cur.execute("SELECT pg_notify('evren_task', %s)", (name,))
    return {"name": name, "changed": sorted(changes), "message": "Kanal ayarı kaydedildi."}
