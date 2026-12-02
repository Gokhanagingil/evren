"""Kural istisnaları (K1.3, ADR-0047, göç 0042).

Kural herkese uygulanır; istisna tek bir CI'ın tek bir alanına ya da tek bir kaynak kaydına uygulanır:

* ``attribute_block`` — bu CI'da bu alan için bu veri kaynağının değeri yok sayılır; sıradaki yetkili kaynak kazanır.
* ``ignore_record``   — bu kaynak kaydı kimlik çözümlemesine girmez, CI açmaz (yalnızca bağlı olmayan kayıt).
* ``no_merge``        — bu kaynak kaydı bu CI'a otomatik bağlanmaz, kuyruk kararıyla da bağlanamaz.

Her istisna gerekçeli, süreli (en çok 365 gün) ve dört gözle onaylıdır: açan onaylayamaz (veritabanı kısıtı da
zorlar). API golden record'a yazmaz; etkisini uzlaştırıcı uygular, süresi dolanı kapatır (kural 1). İstisna silinmez;
geri alınır. Aynı sınıf, alan ve kaynak rolünde istisnalar birikirse kural değişikliği önerilir: istisna kuralın
yerine geçmemeli.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.identity.rules import RuleSet
from evren_core.rule_center import EXCEPTION_KINDS

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash

router = APIRouter(prefix="/api/v1", tags=["kural merkezi"])

KIND_TR = EXCEPTION_KINDS
STATUS_TR = {"pending": "Onay bekliyor", "active": "Etkin", "rejected": "Reddedildi", "revoked": "Geri alındı",
             "expired": "Süresi doldu"}
MAX_DAYS = 365
#: Aynı sınıf + alan + kaynak rolünde bu kadar açık öznitelik engeli varsa kural değişikliği önerilir
PATTERN_MIN = 3
#: Sistem alanları istisnaya konu olmaz (kimlik ve uzlaştırıcının türettiği alanlar)
_SYSTEM = {"sys_id", "sys_class_name", "sys_created_on", "sys_updated_on", "sys_created_by", "sys_updated_by",
           "sys_mod_count", "discovery_source", "first_discovered", "last_discovered"}


def _audit(ctx: Ctx, action: str, resource: str, detail: dict[str, Any]) -> None:
    ctx.conn.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                     "VALUES (%s, %s, %s, 'allow', %s)", (ctx.principal.audit_id, action, resource, Jsonb(detail)))


def _source_label(ctx: Ctx, name: str | None) -> str | None:
    if not name:
        return None
    try:
        return ctx.state.metadata.sources.source(name).label_tr
    except Exception:  # kaldırılmış kaynak: adı gösterilir
        return name


def _row(ctx: Ctx, r: dict[str, Any], me: str, admin: bool) -> dict[str, Any] | None:
    """Liste satırı. CI'ın sınıfında okuma izni yoksa istisna gösterilmez (yalnızca sayıya girer)."""
    pres = ctx.state.presenter
    md = ctx.state.metadata
    cls = r["sys_class_name"]
    if cls and not ctx.grant(cls, "read").allowed:
        return None
    label = None
    if r["attribute"]:
        label = (md.fields_of(cls).get(r["attribute"], {}).get("label_tr") if cls in md.hierarchy else None) \
            or r["attribute"]
    target = {"attribute_block": f"{r['ci_name'] or '(adsız)'} · {label} · {_source_label(ctx, r['blocked_source'])}",
              "ignore_record": f"{_source_label(ctx, r['data_source'])} · {r['source_key']}",
              "no_merge": f"{_source_label(ctx, r['data_source'])} · {r['source_key']} ↛ {r['ci_name'] or '(adsız)'}"}
    status = r["status"]
    return {
        "sys_id": r["sys_id"], "kind": r["kind"], "kind_label": KIND_TR[r["kind"]], "target": target[r["kind"]],
        "ci_sys_id": r["ci_sys_id"], "ci_name": r["ci_name"], "class": cls,
        "class_label": pres.class_label(cls) if cls else None, "attribute": r["attribute"], "attribute_label": label,
        "blocked_source": r["blocked_source"], "data_source": r["data_source"], "source_key": r["source_key"],
        "reason": r["reason"], "status": status, "status_label": STATUS_TR[status],
        "valid_until": r["valid_until"].isoformat(), "days_left": max(0, r["days_left"]) if status == "active" else None,
        "requested_by": r["requested_by"], "requested_at": r["requested_at"].isoformat(),
        "decided_by": r["decided_by"], "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
        "decision_note": r["decision_note"], "ended_by": r["ended_by"],
        "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None, "end_note": r["end_note"],
        "applied": r["applied"], "apply_error": r["apply_error"],
        "own": r["requested_by"] == me,
        "can_decide": admin and status == "pending" and r["requested_by"] != me,
        "can_revoke": admin and status == "active",
    }


_SELECT = """
    SELECT e.sys_id, e.kind, e.data_source, e.source_key, e.ci_sys_id, e.attribute, e.blocked_source, e.reason,
           e.valid_until, e.status, e.requested_by, e.requested_at, e.decided_by, e.decided_at, e.decision_note,
           e.ended_by, e.ended_at, e.end_note, e.applied, e.apply_error, c.name AS ci_name, c.sys_class_name,
           extract(day FROM e.valid_until - now())::int AS days_left
      FROM ingest.rule_exception e LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = e.ci_sys_id"""


def exceptions_for_ci(ctx: Ctx, ci: str) -> list[dict[str, Any]]:
    """CI detayında gösterilen açık istisnalar (öznitelik engeli ve birleştirme yasağı)."""
    me, admin = ctx.principal.audit_id, ctx.grant("rules", "rules_admin").allowed
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_SELECT + " WHERE e.ci_sys_id = %s AND e.status IN ('pending', 'active') "
                              "ORDER BY e.requested_at DESC LIMIT 50", (ci,))
        return [x for r in cur.fetchall() if (x := _row(ctx, r, me, admin))]


@router.get("/rules/exceptions")
def list_exceptions(ctx: Ctx = Depends(context), status: Literal["open", "closed", "all"] = Query("open"),
                    limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    me = ctx.principal.audit_id
    admin = ctx.grant("rules", "rules_admin").allowed
    states = {"open": ["pending", "active"], "closed": ["rejected", "revoked", "expired"],
              "all": list(STATUS_TR)}[status]
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_SELECT + " WHERE e.status = ANY(%s) ORDER BY (e.status = 'pending') DESC, e.requested_at DESC "
                              "LIMIT %s", (states, limit))
        rows = cur.fetchall()
        cur.execute("SELECT status, count(*) AS n FROM ingest.rule_exception GROUP BY 1")
        counts = {r["status"]: r["n"] for r in cur.fetchall()}
        # Birikme: aynı sınıf + alan + kaynak rolünde açık engeller kuralın kendisinin yanlış olabileceğini gösterir
        cur.execute("""SELECT c.sys_class_name AS cls, e.attribute, d.role, count(*) AS n
                         FROM ingest.rule_exception e JOIN cmdb.cmdb_ci c ON c.sys_id = e.ci_sys_id
                         JOIN ingest.data_source d ON d.name = e.blocked_source
                        WHERE e.kind = 'attribute_block' AND e.status IN ('pending', 'active')
                        GROUP BY 1, 2, 3 HAVING count(*) >= %s ORDER BY 4 DESC LIMIT 20""", (PATTERN_MIN,))
        patterns = cur.fetchall()
        cur.execute("SELECT count(*) AS n FROM insight.finding WHERE state = 'excepted'")
        findings = cur.fetchone()["n"]
    pres = ctx.state.presenter
    md = ctx.state.metadata
    items = [x for r in rows if (x := _row(ctx, r, me, admin))]
    hints = []
    for p in patterns:
        if not ctx.grant(p["cls"], "read").allowed:
            continue
        label = md.fields_of(p["cls"]).get(p["attribute"], {}).get("label_tr", p["attribute"]) \
            if p["cls"] in md.hierarchy else p["attribute"]
        hints.append({"class": p["cls"], "class_label": pres.class_label(p["cls"]), "attribute": p["attribute"],
                      "attribute_label": label, "role": p["role"], "count": p["n"],
                      "message": f"{pres.class_label(p['cls'])} sınıfında {label} alanı için {p['role']} rolünün "
                                 f"değeri {p['n']} CI'da istisnayla engellenmiş. İstisna kuralın yerine geçmemeli: "
                                 "uzlaştırma önceliğini değiştirmeyi düşünün."})
    return {"items": items, "status": status, "counts": {k: counts.get(k, 0) for k in STATUS_TR},
            "patterns": hints, "finding_exceptions": {"excepted": findings, "href": "#/saglik/bulgular/istisna"},
            "kinds": [{"id": k, "label": v} for k, v in KIND_TR.items()], "max_days": MAX_DAYS,
            "can": {"request": admin, "decide": admin}}


class ExceptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["attribute_block", "ignore_record", "no_merge"]
    ci_sys_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    attribute: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,79}$")
    blocked_source: str | None = Field(default=None, max_length=80)
    data_source: str | None = Field(default=None, max_length=80)
    source_key: str | None = Field(default=None, min_length=1, max_length=512)
    reason: str = Field(min_length=10, max_length=2000)
    days: int = Field(ge=1, le=MAX_DAYS)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


def _dependent(ctx: Ctx, cls: str) -> bool:
    md = ctx.state.metadata
    rule = RuleSet.from_metadata(md.identification, md.hierarchy).for_class(cls)
    return rule is not None and not rule.independent


def _validate(ctx: Ctx, cur: Any, body: ExceptionIn) -> tuple[dict[str, Any], str]:
    """İstisnanın hedefini doğrular; (sütunlar, hedefin kısa adı) döner. Hata Türkçe ve ne yapılacağını söyler."""
    md = ctx.state.metadata
    reg = md.sources

    def need(**fields: Any) -> None:
        missing = [k for k, v in fields.items() if not v]
        extra = [k for k in ("ci_sys_id", "attribute", "blocked_source", "data_source", "source_key")
                 if k not in fields and getattr(body, k)]
        if missing or extra:
            raise ApiError(422, "gecersiz_hedef", f"{KIND_TR[body.kind]} için gereken alanlar: {', '.join(fields)}.",
                           [{"eksik": missing, "fazla": extra}])

    def ci_row(ci: str | None) -> tuple[str, str]:
        cur.execute("SELECT sys_class_name, coalesce(name, '(adsız)') FROM cmdb.cmdb_ci WHERE sys_id = %s", (ci,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        ctx.require(row[0], "read")
        return row[0], row[1]

    def source_name(name: str | None) -> str:
        try:
            return reg.source(str(name)).name
        except Exception:
            raise ApiError(422, "kaynak_yok", "Veri kaynağı tanımsız.") from None

    if body.kind == "attribute_block":
        need(ci_sys_id=body.ci_sys_id, attribute=body.attribute, blocked_source=body.blocked_source)
        cls, name = ci_row(body.ci_sys_id)
        src = source_name(body.blocked_source)
        fields = md.fields_of(cls)
        if body.attribute not in fields or body.attribute in _SYSTEM:
            raise ApiError(422, "alan_yok", "Bu alan CI'ın sınıfında yok ya da istisnaya konu olamaz.")
        if reg.role_of(src) == "Manual":
            raise ApiError(422, "elle_deger", "Elle girilen değer istisnayla değil, elle düzenlemeyle kaldırılır.")
        cur.execute("""SELECT sr.attributes ? %s FROM ingest.identity_link l
                         JOIN ingest.source_record sr USING (data_source, source_key)
                        WHERE l.ci_sys_id = %s AND l.active AND l.data_source = %s""",
                    (body.attribute, body.ci_sys_id, src))
        reports = [r[0] for r in cur.fetchall()]
        if not reports:
            raise ApiError(422, "kaynak_bagli_degil", "Bu veri kaynağı bu CI'a bağlı değil; engellenecek değer yok.")
        if not any(reports):
            raise ApiError(422, "kaynak_bildirmiyor", "Bu veri kaynağı bu alanı bildirmiyor; engellenecek değer yok.")
        label = fields[body.attribute].get("label_tr", body.attribute)
        return ({"ci_sys_id": body.ci_sys_id, "attribute": body.attribute, "blocked_source": src},
                f"{name} · {label} · {_source_label(ctx, src)}")

    if body.kind == "ignore_record":
        need(data_source=body.data_source, source_key=body.source_key)
    else:
        need(data_source=body.data_source, source_key=body.source_key, ci_sys_id=body.ci_sys_id)
    src = source_name(body.data_source)
    cur.execute("SELECT class_hint FROM ingest.source_record WHERE data_source = %s AND source_key = %s",
                (src, body.source_key))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "kayit_yok", "Kaynak kaydı bulunamadı.")
    ctx.require(row[0] if row[0] in md.hierarchy else "cmdb_ci", "read")
    if row[0] in md.hierarchy and _dependent(ctx, row[0]):
        raise ApiError(422, "bagimli_sinif", "Bağımlı sınıfın kaydı ana CI'ı üzerinden çözülür; istisnayı ana kayda "
                                             "açın.")
    cur.execute("""SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s AND active""",
                (src, body.source_key))
    linked = cur.fetchone()
    target = {"data_source": src, "source_key": body.source_key}
    if body.kind == "ignore_record":
        if linked:
            raise ApiError(409, "bagli_kayit", "Kayıt bir CI'a bağlı. Yok saymadan önce birleştirmeyi ayırın "
                                               "(kural 3: birleştirme geri alınabilir, CI silinmez).")
        return target, f"{_source_label(ctx, src)} · {body.source_key}"
    _, name = ci_row(body.ci_sys_id)
    if linked and linked[0] == body.ci_sys_id:
        raise ApiError(409, "once_ayirin", "Kayıt zaten bu CI'a bağlı. Önce birleştirmeyi ayırın; yasak sonraki "
                                           "eşleşmeleri engeller.")
    return {**target, "ci_sys_id": body.ci_sys_id}, f"{_source_label(ctx, src)} · {body.source_key} ↛ {name}"


@router.post("/rules/exceptions", dependencies=[Depends(require_csrf)], status_code=201)
def create_exception(body: ExceptionIn, ctx: Ctx = Depends(context)) -> JSONResponse:
    ctx.require("rules", "rules_admin")
    me = ctx.principal.audit_id
    digest = request_hash("rule_exception", body.model_dump(exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, me, body.idempotency_key, digest)) is not None:
            return prior
        cols, label = _validate(ctx, cur, body)
        # Sütun adları doğrulayıcının sabit kümesinden gelir; yine de tanımlayıcı olarak alıntılanır
        cur.execute(sql.SQL("SELECT sys_id, status FROM ingest.rule_exception WHERE kind = %s AND {} "
                            "AND status IN ('pending', 'active')").format(
                        sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in cols)),
                    (body.kind, *cols.values()))
        if (open_ := cur.fetchone()) is not None:
            raise ApiError(409, "acik_istisna_var", "Bu hedef için açık bir istisna zaten var.",
                           [{"sys_id": open_[0], "status": open_[1]}])
        names = ["kind", *cols, "reason", "requested_by"]
        cur.execute(sql.SQL("INSERT INTO ingest.rule_exception ({}, valid_until) VALUES ({}, "
                            "now() + make_interval(days => %s)) RETURNING sys_id, valid_until").format(
                        sql.SQL(", ").join(map(sql.Identifier, names)), sql.SQL(", ").join([sql.Placeholder()] * len(names))),
                    (body.kind, *cols.values(), body.reason.strip(), me, body.days))
        sys_id, until = cur.fetchone()
        _audit(ctx, "rule_exception_request", f"rule_exception:{sys_id}",
               {"kind": body.kind, **cols, "days": body.days})
        response = {"sys_id": sys_id, "status": "pending", "status_label": STATUS_TR["pending"],
                    "valid_until": until.isoformat(), "target": label, "replayed": False,
                    "message": f"{KIND_TR[body.kind]} onaya gönderildi ({label}). Başka bir kural yöneticisi "
                               "onaylayınca uzlaştırıcı uygular."}
        remember(cur, me, body.idempotency_key, "/api/v1/rules/exceptions", digest, 201, response)
    return JSONResponse(response, status_code=201)


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=2000)


class RevokeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=5, max_length=2000)


def _locked(ctx: Ctx, cur: Any, sys_id: str) -> tuple[Any, ...]:
    """İstisnayı kilitler. Karar ve geri alma, hedef CI'ın sınıfını okuyamayan kişiye kapalıdır (listede de görmez)."""
    cur.execute("""SELECT e.kind, e.status, e.requested_by, e.valid_until > now(), c.sys_class_name
                     FROM ingest.rule_exception e LEFT JOIN cmdb.cmdb_ci c ON c.sys_id = e.ci_sys_id
                    WHERE e.sys_id = %s FOR UPDATE OF e""", (sys_id,))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "İstisna bulunamadı.")
    if row[4]:
        ctx.require(row[4], "read")
    return row[:4]


@router.post("/rules/exceptions/{sys_id}/decide", dependencies=[Depends(require_csrf)])
def decide_exception(sys_id: str, body: DecideIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("rules", "rules_admin")
    me = ctx.principal.audit_id
    note = body.note.strip()
    if body.decision == "reject" and len(note) < 5:
        raise ApiError(422, "not_gerekli", "Ret gerekçesini yazın (en az 5 karakter).")
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        kind, status, requester, alive = _locked(ctx, cur, sys_id)
        if status != "pending":
            raise ApiError(409, "karar_verilmis", "Bu istisnaya zaten karar verilmiş.", [{"status": status}])
        if requester == me:
            raise ApiError(403, "hazirlayan_onaylayamaz", "İstisnayı açan kişi onaylayamaz veya reddedemez (dört göz).")
        if body.decision == "approve" and not alive:
            raise ApiError(409, "suresi_dolmus", "İstisnanın süresi onaydan önce doldu; yeniden açın.")
        new = "active" if body.decision == "approve" else "rejected"
        cur.execute("""UPDATE ingest.rule_exception SET status = %s, decided_by = %s, decided_at = now(),
                              decision_note = %s WHERE sys_id = %s""", (new, me, note or None, sys_id))
        _audit(ctx, "rule_exception_decision", f"rule_exception:{sys_id}", {"kind": kind, "decision": body.decision})
    msg = ("İstisna onaylandı; uzlaştırıcı birkaç saniye içinde uygular." if new == "active"
           else "İstisna reddedildi.")
    return {"sys_id": sys_id, "status": new, "status_label": STATUS_TR[new], "message": msg}


@router.post("/rules/exceptions/{sys_id}/revoke", dependencies=[Depends(require_csrf)])
def revoke_exception(sys_id: str, body: RevokeIn, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Etkin istisnayı süresinden önce kaldırır. Riski azalttığı için tek kişi yeterlidir (açan da geri alabilir)."""
    ctx.require("rules", "rules_admin")
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        kind, status, _req, _alive = _locked(ctx, cur, sys_id)
        if status != "active":
            raise ApiError(409, "etkin_degil", "Yalnızca etkin istisna geri alınabilir.", [{"status": status}])
        cur.execute("""UPDATE ingest.rule_exception SET status = 'revoked', ended_by = %s, ended_at = now(),
                              end_note = %s WHERE sys_id = %s""", (ctx.principal.audit_id, body.note.strip(), sys_id))
        _audit(ctx, "rule_exception_revoke", f"rule_exception:{sys_id}", {"kind": kind})
    return {"sys_id": sys_id, "status": "revoked", "status_label": STATUS_TR["revoked"],
            "message": "İstisna geri alındı; uzlaştırıcı etkisini kaldırır (kural yeniden herkese uygulanır)."}


def no_merge_targets(cur: Any, data_source: str, source_key: str) -> set[str]:
    """Kuyruk kararında denetlenir: bu kaydın bağlanamayacağı CI'lar (etkin birleştirme yasakları)."""
    cur.execute("""SELECT ci_sys_id FROM ingest.rule_exception WHERE kind = 'no_merge' AND data_source = %s
                      AND source_key = %s AND status = 'active' AND valid_until > now()""", (data_source, source_key))
    return {str(r[0]) for r in cur.fetchall()}
