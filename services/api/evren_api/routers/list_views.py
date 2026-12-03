"""Kayıtlı liste görünümleri (C1.3, F1-34, ADR-0084).

Görünüm bir listenin sütunlarını, süzgecini (ServiceNow encoded query), sınıfını, kapsamını ve sırasını saklar.
Kişisel görünümü sahibi yönetir; paylaşılan görünümü yalnız "Paylaşılan liste görünümleri" yetkisi olan
(``list_view`` / ``write``; Konfigürasyon yöneticisi) kaydeder, değiştirir, kaldırır. Görünüm yetki vermez: listeyi
açanın yetkisi uygulanır (göremediği alan sütun olarak gelmez, süzgeçte kullanılamaz). Paylaşılan görünüm işlemleri
denetim izine yazılır.
"""
from __future__ import annotations

import re
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator

from evren_core.encoded_query import QueryError, parse

from ..deps import Ctx, context, require_csrf, user_principal_id
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["liste görünümleri"])

_FIELD = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)?")
_SYSID = r"^[0-9a-f]{32}$"
MAX_VIEWS = 100


class ViewDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: list[str] = Field(default_factory=list, max_length=20)
    query: str | None = Field(None, max_length=4000)
    class_name: str | None = Field(None, max_length=80)
    scope: str | None = Field(None, max_length=80)
    source: str | None = Field(None, max_length=64)
    customer: str | None = Field(None, pattern=r"^([0-9a-f]{32}|saglayici)$")
    q: str | None = Field(None, max_length=200)
    sort: str | None = Field(None, max_length=80)

    @field_validator("columns")
    @classmethod
    def _columns(cls, v: list[str]) -> list[str]:
        for c in v:
            if not _FIELD.fullmatch(c):
                raise ValueError(f"geçersiz sütun adı: {c[:40]}")
        return list(dict.fromkeys(v))

    @field_validator("sort")
    @classmethod
    def _sort(cls, v: str | None) -> str | None:
        if v and not _FIELD.fullmatch(v.lstrip("+-")):
            raise ValueError("geçersiz sıralama alanı")
        return v


class ViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    list: Literal["cmdb_ci"] = "cmdb_ci"
    name: str = Field(min_length=1, max_length=80)
    shared: bool = False
    definition: ViewDefinition


class ViewPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, min_length=1, max_length=80)
    definition: ViewDefinition | None = None


def _can_share(ctx: Ctx) -> bool:
    return ctx.grant("list_view", "write").allowed


def _check(ctx: Ctx, d: ViewDefinition) -> dict[str, Any]:
    md = ctx.state.metadata
    if d.class_name and d.class_name not in md.hierarchy:
        raise ApiError(422, "gecersiz_sinif", "Görünümdeki sınıf sözlükte yok.")
    if d.query:
        try:
            parse(d.query)
        except QueryError as exc:
            raise ApiError(422, "gecersiz_sorgu", f"Görünümdeki süzgeç geçersiz: {exc}") from None
    return d.model_dump(exclude_none=True)


def _row(ctx: Ctx, r: tuple[Any, ...], me: str, share: bool) -> dict[str, Any]:
    sid, name, owner, shared, definition, updated_at, updated_by = r
    mine = owner == me
    return {"sys_id": sid, "name": name, "shared": shared, "mine": mine, "definition": definition,
            "can_edit": (share if shared else mine), "updated_at": updated_at.isoformat(), "updated_by": updated_by}


@router.get("/list-views")
def list_views(ctx: Ctx = Depends(context), list_id: Literal["cmdb_ci"] = Query("cmdb_ci", alias="list")) -> dict[str, Any]:
    """Kişinin kendi görünümleri ve paylaşılanlar (önce paylaşılanlar, sonra ada göre). Müşteri personeli kurum içi
    paylaşılan görünümleri görmez (ad ve süzgeç kurum içi bilgi taşıyabilir; ADR-0102), yalnız kendi görünümlerini."""
    ctx.listing_grant("cmdb_ci", "ci")
    me = user_principal_id(ctx.principal)
    share = _can_share(ctx)
    rows = ctx.conn.execute(
        """SELECT sys_id, name, owner, shared, definition, updated_at, updated_by FROM ui.list_view
            WHERE list_id = %s AND ((shared AND NOT %s) OR owner = %s) ORDER BY shared DESC, lower(name) LIMIT %s""",
        (list_id, ctx.customer, me, MAX_VIEWS)).fetchall()
    return {"items": [_row(ctx, r, me, share) for r in rows], "can_share": share}


@router.post("/list-views", dependencies=[Depends(require_csrf)], status_code=201)
def create_view(body: ViewBody, ctx: Ctx = Depends(context)) -> JSONResponse:
    ctx.listing_grant("cmdb_ci", "ci")
    if body.shared and not _can_share(ctx):
        raise ApiError(403, "paylasim_yetkisi_yok", "Paylaşılan görünüm kaydetme yetkiniz yok; kendiniz için kaydedin.")
    definition = _check(ctx, body.definition)
    me = user_principal_id(ctx.principal)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM ui.list_view WHERE list_id = %s AND owner = %s", (body.list, me))
        if cur.fetchone()[0] >= MAX_VIEWS:  # type: ignore[index]
            raise ApiError(409, "cok_fazla_gorunum", f"En çok {MAX_VIEWS} görünüm kaydedebilirsiniz; eskilerini silin.")
        try:
            with ctx.conn.transaction():
                cur.execute("""INSERT INTO ui.list_view (list_id, name, owner, shared, definition, created_by, updated_by)
                               VALUES (%s, %s, %s, %s, %s, %s, %s)
                               RETURNING sys_id, name, owner, shared, definition, updated_at, updated_by""",
                            (body.list, body.name.strip(), me, body.shared, Jsonb(definition), ctx.principal.audit_id,
                             ctx.principal.audit_id))
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "ad_var", "Bu adla bir görünüm zaten var; başka bir ad seçin.") from None
        row = cur.fetchone()
        if body.shared:
            ctx.security_event("list_view_share", "allow", body.list, {"name": body.name.strip(), "view": row[0]})  # type: ignore[index]
    return JSONResponse({**_row(ctx, row, me, _can_share(ctx)),  # type: ignore[arg-type]
                         "message": f"\"{body.name.strip()}\" kaydedildi{' (herkes görür)' if body.shared else ''}."},
                        status_code=201)


def _editable(ctx: Ctx, cur: psycopg.Cursor[Any], sys_id: str) -> tuple[Any, ...]:
    cur.execute("""SELECT sys_id, name, owner, shared, definition, updated_at, updated_by, list_id FROM ui.list_view
                    WHERE sys_id = %s FOR UPDATE""", (sys_id,))
    row = cur.fetchone()
    me = user_principal_id(ctx.principal)
    if row is None or (not row[3] and row[2] != me):
        raise ApiError(404, "bulunamadi", "Görünüm bulunamadı.")
    if row[3] and not _can_share(ctx):
        raise ApiError(403, "paylasim_yetkisi_yok", "Paylaşılan görünümü yalnız Konfigürasyon yöneticisi değiştirir.")
    return row


@router.patch("/list-views/{sys_id}", dependencies=[Depends(require_csrf)])
def update_view(sys_id: str, body: ViewPatch, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    if not re.fullmatch(_SYSID, sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    me = user_principal_id(ctx.principal)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        row = _editable(ctx, cur, sys_id)
        name = body.name.strip() if body.name else row[1]
        definition = _check(ctx, body.definition) if body.definition else row[4]
        try:
            with ctx.conn.transaction():
                cur.execute("""UPDATE ui.list_view SET name = %s, definition = %s, updated_at = now(), updated_by = %s
                                WHERE sys_id = %s RETURNING sys_id, name, owner, shared, definition, updated_at, updated_by""",
                            (name, Jsonb(definition), ctx.principal.audit_id, sys_id))
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "ad_var", "Bu adla bir görünüm zaten var; başka bir ad seçin.") from None
        new = cur.fetchone()
        if row[3]:
            ctx.security_event("list_view_share", "allow", row[7], {"name": name, "view": sys_id, "change": "update"})
    return {**_row(ctx, new, me, _can_share(ctx)), "message": f"\"{name}\" güncellendi."}  # type: ignore[arg-type]


@router.delete("/list-views/{sys_id}", dependencies=[Depends(require_csrf)])
def delete_view(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Görünüm bir arayüz tercihidir, CMDB kaydı değildir: silinir. Paylaşılanın silinmesi denetim izine yazılır."""
    if not re.fullmatch(_SYSID, sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        row = _editable(ctx, cur, sys_id)
        cur.execute("DELETE FROM ui.list_view WHERE sys_id = %s", (sys_id,))
        if row[3]:
            ctx.security_event("list_view_unshare", "allow", row[7], {"name": row[1], "view": sys_id})
    return {"message": f"\"{row[1]}\" kaldırıldı."}
