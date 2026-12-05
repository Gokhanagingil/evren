"""Olay aboneliği (webhook) yönetimi (A1.3, F2-06, ADR-0059).

* ``platform`` okuma izniyle görülür (Platform operatörü, Veri sorumlusu, Denetçi); ``platform/ops_admin`` ile
  oluşturulur, değiştirilir, sınanır, teslim yeniden gönderilir.
* Sır yalnız oluşturma ve yenileme yanıtında bir kez döner; veritabanında anahtar dosyasıyla şifreli durur, API onu
  okuyamaz (sütun yetkisi). Teslimi görev çalışanı yapar.
* Abonelik yalnız makine rolüne bağlanır (veritabanı da zorlar): abone o rolün koşulsuz okuyabildiği sınıfları ve
  alanları alır.
* Adres: yalnız https, kullanıcı bilgisi yok; yasak adrese (yerel, bağlantı yerel, izin listesinde olmayan özel ağ)
  çözülen ad reddedilir. Asıl denetim teslim anındadır (ad sonradan başka adrese dönebilir).
"""
from __future__ import annotations

import functools
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from evren_core.webhooks import (
    EVENT_TYPES,
    AddressPolicy,
    SecretBox,
    WebhookError,
    check_url,
    new_secret,
    resolve,
    secret_fingerprint,
)

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["webhook"])

STATUS_TR = {"active": "Etkin", "paused": "Duraklatıldı", "suspended": "Askıda"}
DELIVERY_TR = {"pending": "Gönderilecek", "delivered": "Teslim edildi", "skipped": "Atlandı",
               "expired": "Süresi doldu"}
_SYSID_LEN = 32
_COLS = ("sys_id, name, url, event_types, classes, role, status, secret_fingerprint, failures, next_try_at, "
         "last_success_at, last_failure_at, last_error, suspended_at, created_by, created_at, updated_by, updated_at, "
         "previous_secret_until")


@functools.lru_cache(maxsize=4)
def _box(path: str | None) -> SecretBox | None:
    return SecretBox.from_file(path)


def _require_box(ctx: Ctx) -> SecretBox:
    try:
        box = _box(ctx.state.settings.webhook_key_file)
    except WebhookError as exc:
        raise ApiError(409, "webhook_anahtari_gecersiz", str(exc)) from None
    if box is None:
        raise ApiError(409, "webhook_anahtari_yok", "Olay aboneliği için sır anahtarı yapılandırılmamış "
                                                    "(EVREN_WEBHOOK_KEY_FILE; API ve görev çalışanında aynı dosya).")
    return box


def _out(row: Any, pending: int = 0) -> dict[str, Any]:
    keys = [k.strip() for k in _COLS.split(",")]
    d = dict(zip(keys, row, strict=True))
    for k in ("next_try_at", "last_success_at", "last_failure_at", "suspended_at", "created_at", "updated_at"):
        d[k] = d[k].isoformat() if d[k] else None
    d["status_label"] = STATUS_TR[d["status"]]
    d["event_types"] = list(d["event_types"])
    d["classes"] = list(d["classes"] or [])
    d["pending"] = pending
    return d


def _get(ctx: Ctx, sys_id: str) -> dict[str, Any]:
    if len(sys_id) != _SYSID_LEN:
        raise ApiError(400, "gecersiz_kimlik", "Abonelik kimliği geçersiz.")
    row = ctx.conn.execute(f"SELECT {_COLS} FROM events.webhook_subscription WHERE sys_id = %s",  # noqa: S608
                           (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "abonelik_yok", "Olay aboneliği bulunamadı.")
    return _out(row)


def _machine_roles(ctx: Ctx) -> list[dict[str, str]]:
    return [{"name": n, "label": label or n} for n, label in ctx.conn.execute(
        "SELECT name, label_tr FROM iam.role WHERE machine AND name <> 'evren_sn_sync' ORDER BY name").fetchall()]


def _validate(ctx: Ctx, url: str | None, event_types: list[str] | None, classes: list[str] | None,
              role: str | None) -> None:
    if url is not None:
        try:
            host, port, _ = check_url(url)
            try:
                resolve(host, port, AddressPolicy.from_text(ctx.state.settings.webhook_allowed_hosts))
            except WebhookError as exc:
                if not exc.retryable:  # yasak adres: hemen söylenir; çözülemeyen ad teslimde yeniden denenir
                    raise
        except WebhookError as exc:
            raise ApiError(422, "adres_gecersiz", str(exc)) from None
    if event_types is not None:
        bad = sorted(set(event_types) - set(EVENT_TYPES))
        if not event_types or bad:
            raise ApiError(422, "olay_turu_gecersiz", f"Olay türü seçin; tanınmayan: {', '.join(bad)}" if bad
                           else "En az bir olay türü seçin.")
    if classes is not None:
        md = ctx.state.metadata
        bad = sorted(c for c in classes if c not in md.class_map)
        if bad:
            raise ApiError(422, "sinif_gecersiz", f"Tanınmayan sınıf: {', '.join(bad[:5])}")
    if role is not None and role not in {r["name"] for r in _machine_roles(ctx)}:
        raise ApiError(422, "rol_gecersiz", "Abonelik yalnız bir makine rolüne bağlanır (ör. Entegrasyon hesabı).")


def _event(ctx: Ctx, action: str, sys_id: str, detail: dict[str, Any]) -> None:
    ctx.conn.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                     "VALUES (%s, %s, %s, 'allow', %s)", (ctx.principal.audit_id, action, f"webhook:{sys_id}",
                                                          Jsonb(detail)))


@router.get("/webhooks")
def list_subscriptions(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Abonelikler (sır yok), seçilebilir olay türleri, makine rolleri ve sınıflar, anahtarın kurulu olup olmadığı."""
    ctx.require("platform", "read")
    pending = dict(ctx.conn.execute("""SELECT subscription, count(*) FROM events.webhook_delivery
                                        WHERE status = 'pending' GROUP BY subscription""").fetchall())
    rows = ctx.conn.execute(f"SELECT {_COLS} FROM events.webhook_subscription ORDER BY lower(name)").fetchall()  # noqa: S608
    try:
        configured = _box(ctx.state.settings.webhook_key_file) is not None
    except WebhookError:
        configured = False
    classes = sorted(({"name": n, "label": c.get("label_tr") or n} for n, c in ctx.state.metadata.class_map.items()),
                     key=lambda c: c["label"].casefold())
    return {"items": [_out(r, int(pending.get(r[0], 0))) for r in rows],
            "event_types": [{"id": k, "label": v} for k, v in EVENT_TYPES.items()], "roles": _machine_roles(ctx),
            "classes": classes, "configured": configured, "can_manage": ctx.grant("platform", "ops_admin").allowed}


class SubscriptionIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=9, max_length=2000)
    event_types: list[str] = Field(min_length=1, max_length=10)
    classes: list[str] = Field(default_factory=list, max_length=50)
    role: str = Field(default="evren_integration", min_length=1, max_length=80)


@router.post("/webhooks", dependencies=[Depends(require_csrf)], status_code=201)
def create_subscription(body: SubscriptionIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Yeni abonelik; sır yanıtta bir kez döner (bir daha gösterilmez)."""
    ctx.require("platform", "ops_admin")
    box = _require_box(ctx)
    url = body.url.strip()
    _validate(ctx, url, body.event_types, body.classes, body.role)
    secret = new_secret()
    me = ctx.principal.audit_id
    try:
        with ctx.conn.transaction():
            (sid,), = ctx.conn.execute(
                """INSERT INTO events.webhook_subscription (name, url, event_types, classes, role, secret_enc,
                                                            secret_fingerprint, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                (body.name.strip(), url, sorted(set(body.event_types)), sorted(set(body.classes)), body.role,
                 box.seal(secret), secret_fingerprint(secret), me)).fetchall()
            _event(ctx, "webhook_create", sid, {"name": body.name.strip(), "host": check_url(url)[0],
                                                "event_types": sorted(set(body.event_types)), "role": body.role})
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "ad_kullaniliyor", "Bu adla bir abonelik zaten var.") from None
    return {"item": _get(ctx, sid), "secret": secret,
            "message": "Abonelik oluşturuldu. Sırrı şimdi kaydedin: bir daha gösterilmez. Alıcı imzayı bu sırla "
                       "doğrular."}


class SubscriptionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=9, max_length=2000)
    event_types: list[str] | None = Field(default=None, min_length=1, max_length=10)
    classes: list[str] | None = Field(default=None, max_length=50)
    status: Literal["active", "paused"] | None = None


@router.patch("/webhooks/{sys_id}", dependencies=[Depends(require_csrf)])
def update_subscription(sys_id: str, body: SubscriptionPatch, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Ad, adres, olay türleri, sınıflar; duraklatma ve sürdürme (askıdaki abonelik sürdürülünce hata sayacı sıfırlanır,
    bekleyen teslimler hemen denenir)."""
    ctx.require("platform", "ops_admin")
    cur = _get(ctx, sys_id)
    url = body.url.strip() if body.url is not None else None
    _validate(ctx, url, body.event_types, body.classes, None)
    sets, params, changed = [], [], {}
    for col, val in (("name", body.name.strip() if body.name else None), ("url", url),
                     ("event_types", sorted(set(body.event_types)) if body.event_types else None),
                     ("classes", sorted(set(body.classes)) if body.classes is not None else None),
                     ("status", body.status)):
        if val is not None and val != cur[col]:
            sets.append(f"{col} = %s")
            params.append(val)
            changed[col] = val if col != "url" else check_url(val)[0]
    if body.status == "active" or url is not None:
        sets += ["failures = 0", "next_try_at = NULL", "suspended_at = NULL", "last_error = NULL"]
    if not changed and not (body.status == "active" and cur["status"] == "suspended"):
        return {"item": cur, "message": "Değişiklik yok."}
    sets += ["updated_by = %s", "updated_at = now()"]
    params.append(ctx.principal.audit_id)
    try:
        with ctx.conn.transaction():
            ctx.conn.execute(f"UPDATE events.webhook_subscription SET {', '.join(sets)} WHERE sys_id = %s",  # noqa: S608
                             (*params, sys_id))
            if body.status == "active":  # sürdürme: bekleyen teslimler beklemeden denensin
                ctx.conn.execute("""UPDATE events.webhook_delivery SET next_try_at = now()
                                     WHERE subscription = %s AND status = 'pending'""", (sys_id,))
            _event(ctx, "webhook_update", sys_id, changed or {"status": "active"})
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "ad_kullaniliyor", "Bu adla bir abonelik zaten var.") from None
    return {"item": _get(ctx, sys_id), "message": "Abonelik güncellendi."}


@router.post("/webhooks/{sys_id}/secret", dependencies=[Depends(require_csrf)])
def rotate_secret(sys_id: str, grace_hours: int = Query(24, ge=0, le=168),
                  ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Sırrı yeniler. Yeni sır yanıtta bir kez döner. Eski sır ``grace_hours`` boyunca (öntanımlı 24, en çok 168)
    geçerli kalır: teslimler iki imzayla gider, alıcı yeni sırrı girene kadar düşmez (R1.4). 0: eski sır hemen geçersiz
    (sızıntı şüphesinde)."""
    ctx.require("platform", "ops_admin")
    _get(ctx, sys_id)
    box = _require_box(ctx)
    secret = new_secret()
    with ctx.conn.transaction():
        until = ctx.conn.execute("SELECT events.webhook_rotate_secret(%s, %s, %s, %s, %s)",
                                 (sys_id, box.seal(secret), secret_fingerprint(secret), grace_hours,
                                  ctx.principal.audit_id)).fetchone()[0]
        _event(ctx, "webhook_secret_rotate", sys_id, {"fingerprint": secret_fingerprint(secret),
                                                      "grace_hours": grace_hours})
    message = (f"Sır yenilendi. Eski sır {grace_hours} saat daha geçerli: bu sürede her teslim iki imzayla gider. "
               "Yeni sırrı alıcıya bu süre içinde girin." if until else
               "Sır yenilendi; eski sır hemen geçersiz. Yeni sırrı alıcıya hemen girin.")
    return {"item": _get(ctx, sys_id), "secret": secret, "previous_valid_until": until, "message": message}


@router.post("/webhooks/{sys_id}/ping", dependencies=[Depends(require_csrf)], status_code=202)
def ping(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Sınama olayı kuyruğa alınır; görev çalışanı imzalı gönderir, sonuç teslim geçmişinde görünür."""
    ctx.require("platform", "ops_admin")
    _get(ctx, sys_id)
    with ctx.conn.transaction():
        (did,), = ctx.conn.execute("""INSERT INTO events.webhook_delivery (subscription, kind, requested_by)
                                      VALUES (%s, 'ping', %s) RETURNING id""",
                                   (sys_id, ctx.principal.audit_id)).fetchall()
        _event(ctx, "webhook_ping", sys_id, {"delivery": did})
    return {"delivery": did, "message": "Sınama olayı sıraya alındı; sonuç birkaç saniye içinde teslim geçmişinde."}


@router.get("/webhooks/{sys_id}/deliveries")
def deliveries(sys_id: str, ctx: Ctx = Depends(context), limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    """Son teslimler (olay içeriği değil: olay sayısı, deneme, durum kodu, hata)."""
    ctx.require("platform", "read")
    _get(ctx, sys_id)
    rows = ctx.conn.execute(
        """SELECT id, kind, event_count, event_ids[1], event_ids[cardinality(event_ids)], status, attempts, next_try_at,
                  last_status, last_error, duration_ms, delivered_at, resent_from, requested_by, created_at
             FROM events.webhook_delivery WHERE subscription = %s ORDER BY id DESC LIMIT %s""",
        (sys_id, limit)).fetchall()
    keys = ("id", "kind", "event_count", "first_event", "last_event", "status", "attempts", "next_try_at",
            "last_status", "last_error", "duration_ms", "delivered_at", "resent_from", "requested_by", "created_at")
    items = []
    for r in rows:
        d = dict(zip(keys, r, strict=True))
        for k in ("next_try_at", "delivered_at", "created_at"):
            d[k] = d[k].isoformat() if d[k] else None
        d["status_label"] = DELIVERY_TR[d["status"]]
        items.append(d)
    return {"items": items}


@router.post("/webhooks/{sys_id}/deliveries/{delivery_id}/resend", dependencies=[Depends(require_csrf)],
             status_code=202)
def resend(sys_id: str, delivery_id: int, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Teslimi aynı olaylarla yeniden kuyruğa alır (alıcı olay kimliğiyle tekrarı ayıklar). Olaylar olay kaydının
    saklama süresi içinde olmalı."""
    ctx.require("platform", "ops_admin")
    _get(ctx, sys_id)
    row = ctx.conn.execute("""SELECT kind, event_ids, event_count FROM events.webhook_delivery
                               WHERE id = %s AND subscription = %s""", (delivery_id, sys_id)).fetchone()
    if row is None:
        raise ApiError(404, "teslim_yok", "Teslim bulunamadı.")
    with ctx.conn.transaction():
        (did,), = ctx.conn.execute(
            """INSERT INTO events.webhook_delivery (subscription, kind, event_ids, event_count, resent_from,
                                                    requested_by)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (sys_id, row[0], row[1], row[2], delivery_id, ctx.principal.audit_id)).fetchall()
        _event(ctx, "webhook_resend", sys_id, {"delivery": delivery_id, "new_delivery": did})
    return {"delivery": did, "message": "Teslim yeniden sıraya alındı."}
