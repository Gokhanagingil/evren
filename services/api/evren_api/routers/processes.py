"""Süreç tanımı (E1.4b, F4-06, ADR-0081): kayıt türünün formu, durum geçişleri ve durum kuralları — panelde görünüm.

* ``GET /api/v1/processes?class=<sınıf>``: kayıt türleri (açık kayıt sayısıyla) ve seçilen türün yürürlükteki süreci
  (``process_view.definition``), bu türe dokunan bekleyen değişiklik setleri ve yayınlanmış ama henüz dağıtılmamış setler.

Değişiklik ``/api/v1/schema`` değişiklik seti akışıyla yapılır (``set_process`` işlemi; prova
``/schema/process-preview``). Süreç tanımı şema metadata'sıdır (kural 6): Şema tasarımcısı hazırlar, başkası onaylar,
yayın dağıtımla yürürlüğe girer. Görmek için süreç kayıtlarını okuma ya da şema hazırlama/onay izni yeter.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.changeset import PROCESS_OPERATIONS

from ..deps import Ctx, context
from ..errors import ApiError
from ..process_view import definition, open_by_state
from .schema import STATE_TR

router = APIRouter(prefix="/api/v1", tags=["surec-tanimi"])


def can_view(ctx: Ctx) -> bool:
    return (ctx.grant("task", "read").allowed or ctx.grant("schema", "schema_draft").allowed
            or ctx.grant("schema", "schema_approve").allowed)


@router.get("/processes")
def processes(ctx: Ctx = Depends(context),
              cls: str | None = Query(None, alias="class", pattern=r"^[a-z_]{3,40}$")) -> dict[str, Any]:
    if not can_view(ctx):
        ctx.require("task", "read")
    md = ctx.state.metadata
    tasks = md.tasks
    names = [c.name for c in tasks.concrete()]
    if not names:
        raise ApiError(404, "bulunamadi", "Süreç modeli tanımlı değil.")
    cls = cls or ("incident" if "incident" in names else names[0])
    if cls not in names:
        raise ApiError(400, "gecersiz_sinif", "Bilinmeyen kayıt türü.")
    me = ctx.principal.audit_id
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT sys_class_name, count(*) FROM itsm.task WHERE active GROUP BY 1")
        counts = dict(cur.fetchall())
        by_state = open_by_state(cur, cls)
        cur.execute("""SELECT s.sys_id, s.name, s.state, s.created_by, s.published_on, s.artifact_name, s.reverts,
                              array_agg(DISTINCT c.target_element ORDER BY c.target_element)
                         FROM meta.schema_change_set s JOIN meta.schema_change c ON c.change_set = s.sys_id
                        WHERE c.operation = ANY(%s) AND c.target_table = %s
                          AND s.state IN ('draft', 'in_review', 'approved', 'published')
                        GROUP BY s.sys_id ORDER BY s.created_on DESC LIMIT 30""", (list(PROCESS_OPERATIONS), cls))
        rows = cur.fetchall()
    applied = ctx.state.applied_change_files
    sections = {"form": "Form", "transitions": "Durum geçişleri", "states": "Durum kuralları"}
    pending, undeployed = [], []
    # Dağıtılmamış bir set ve onu geri alan dağıtılmamış set birbirini götürür: ikisi de listelenmez
    waiting = {r[0]: r[6] for r in rows if r[2] == "published" and r[5] not in ctx.state.applied_change_files}
    cancelled = {sid for sid, rev in waiting.items() if rev in waiting} | {rev for rev in waiting.values() if rev in waiting}
    for sid, name, state, by, published, artifact, _rev, elems in rows:
        entry = {"id": sid, "name": name, "state": state, "state_label": STATE_TR[state], "mine": by == me,
                 "sections": [sections.get(e, e) for e in elems or []]}
        if state != "published":
            pending.append(entry)
        elif artifact not in applied and sid not in cancelled:
            undeployed.append({**entry, "published_on": published.isoformat() if published else None})
    return {"classes": [{"name": c.name, "label": c.label_tr, "prefix": c.prefix, "open": counts.get(c.name, 0)}
                        for c in tasks.concrete()],
            "class": cls, "definition": definition(md, cls, by_state), "pending": pending, "undeployed": undeployed,
            "can": {"draft": ctx.grant("schema", "schema_draft").allowed,
                    "approve": ctx.grant("schema", "schema_approve").allowed}}
