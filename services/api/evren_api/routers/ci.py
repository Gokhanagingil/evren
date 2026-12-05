"""Konfigürasyon öğeleri: arama/listeleme (imleçli), CI 360° (kaynak bilgisiyle), değişim geçmişi, ayırma,
elle düzenleme.

API golden record'a yazmaz (CLAUDE.md kural 1): ayırma isteği ``ingest.split_request``'e (göç 0007, ADR-0011),
elle düzenleme ``ingest.manual_edit``'e (göç 0008) yazılır; uzlaştırıcı uygular.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
from datetime import UTC, datetime
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, Response
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.audit import safe_cell
from evren_core.change_control import APPROVAL_TR, STATE_TR, TYPE_TR, VERDICT_TR
from evren_core.encoded_query import QueryError
from evren_core.governance import not_retired_sql
from evren_core.health import attestation_invalid_sql, dangling_sql, duplicate_sql, reference_checks
from evren_core.metadata import CORE_COLUMNS
from evren_core.trust import summarize

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from ..network_view import ci_certificates, ci_network
from ..present import COVERAGE_ROLES
from ..trust_view import assess_cis
from .attestation import ci_attestation
from .cost import SCOPES as COST_SCOPES
from .cost import scope_sql as cost_scope
from .insight import ANOMALY_STATUS
from .licenses import ci_allocations
from .licenses import scope_sql as license_scope
from .lifecycle import SCOPES as LIFECYCLE_SCOPES
from .lifecycle import ci_lifecycle
from .lifecycle import scope_sql as lifecycle_scope
from .manual import manual_relation_keys
from .merge import ci_merges
from .os_catalog import SCOPES as OS_SCOPES
from .os_catalog import ci_os
from .os_catalog import scope_sql as os_scope
from .platform import _LIVE, _SERVER, _and, _coverage_sql, _not
from .quality import ci_findings
from .rule_exceptions import exceptions_for_ci
from .staleness import ci_staleness

router = APIRouter(prefix="/api/v1", tags=["ci"])

SCOPES: dict[str, sql.Composable] = {
    # Kapsam boşlukları emekli sunucuyu saymaz (genel bakıştaki sayı, CMDB-01/02/04 ve sağlık ölçümüyle aynı; C1.10)
    "izlenmeyen": _and(_SERVER, _LIVE, _not(_coverage_sql("monitoring"))),
    "korumasiz": _and(_SERVER, _LIVE, _not(_coverage_sql("security"))),
    "itsm-yok": _and(_SERVER, _LIVE, _not(_coverage_sql("itsm"))),
    "yetkisiz": sql.SQL("EXISTS (SELECT 1 FROM cmdb.ci_reconciliation_state s WHERE s.ci_sys_id = ci.sys_id "
                        "AND s.conflicts - '_dropped' <> '{}'::jsonb)"),
    # ADR-0025: açık (veya incelenen) yetkisiz değişiklik anomalisi olan CI'lar
    "yetkisiz-degisiklik": sql.SQL("EXISTS (SELECT 1 FROM insight.anomaly a WHERE a.ci_sys_id = ci.sys_id "
                                   "AND a.kind = 'unauthorized_change' AND a.status IN ('open', 'acknowledged'))"),
}
# CMDB sağlığının ölçümlerinden ayrıntıya iniş (S1.7, ADR-0055): pano ile liste aynı SQL üreteçlerini kullanır
HEALTH_SCOPES = {"mukerrer-adayi": "Mükerrer adayı", "kopuk-referans": "Kopuk başvurusu olan",
                 "onay-gecersiz": "Sahiplik onayı geçerli olmayan"}


def _health_scope(ctx: Ctx, scope: str) -> tuple[str, list[Any]]:
    md = ctx.state.metadata
    if scope == "mukerrer-adayi":
        return duplicate_sql("ci"), []
    if scope == "kopuk-referans":
        checks = reference_checks(md, "ci")
        present = {t for t in {c.table for c in checks}
                   if ctx.conn.execute(f"SELECT EXISTS (SELECT 1 FROM {t})").fetchone()[0]}  # noqa: S608 - sabit liste
        where, params = dangling_sql([c for c in checks if c.table in present])
        return f"({where}) AND {not_retired_sql('ci')}", params  # sağlık ölçümü emekliyi saymaz (C1.10)
    return attestation_invalid_sql(ctx.policy_md.attestation_policy, md.hierarchy, "ci")


_COVERAGE_CASE = sql.SQL(" ").join(
    sql.SQL("WHEN d.role IN ({}) THEN {}").format(sql.SQL(", ").join(sql.Literal(r) for r in roles), sql.Literal(flag))
    for flag, roles in COVERAGE_ROLES.items())
_SYSID_LEN = 32
_SYSID = r"^[0-9a-f]{32}$"
SPLIT_STATUS = {"pending": "Uygulanmayı bekliyor", "applied": "Uygulandı", "rejected": "Reddedildi"}


class ManualEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attributes: dict[str, Any] = Field(min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=2000)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class SplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    link_id: str = Field(pattern=_SYSID)
    target_ci: str | None = Field(default=None, pattern=_SYSID)
    note: str | None = Field(default=None, max_length=2000)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


def _split_blocker(method: str, others: int, may_create: bool, has_target: bool,
                   data_source: str = "") -> tuple[int, str, str] | None:
    """Ayırmayı engelleyen durum (HTTP kodu, hata kodu, Türkçe ileti). Uzlaştırıcı aynı denetimi yeniden yapar.

    ``others``: CI'da kalacak, elle giriş dışındaki etkin kaynak kaydı sayısı."""
    if data_source == "Manual":
        return (422, "elle_giris_bagi",
                "Elle giriş kaydı ayrılmaz; elle girilen değerleri Düzenle ile kaldırın.")
    if method == "import":
        return (422, "ilk_yukleme_bagi",
                "Bu CI'ın sys_id'si bu kaynak kaydından geliyor (ilk yükleme); bunun yerine diğer kayıtları ayırın.")
    if others == 0:
        return 409, "tek_kaynak", "CI'ın tek kaynak kaydı ayrılamaz."
    if not has_target and not may_create:
        return 422, "kaynak_ci_acamaz", "Bu kaynak yeni CI açamaz (gölge/devir); hedef CI seçin."
    return None


def _valid_sysid(sys_id: str) -> None:
    if len(sys_id) != _SYSID_LEN or not all(c in "0123456789abcdef" for c in sys_id):
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")


def _cursor_encode(name: str, sys_id: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([name, sys_id]).encode()).decode()


def _cursor_decode(token: str) -> tuple[str, str]:
    try:
        name, sys_id = json.loads(base64.urlsafe_b64decode(token.encode()))
        if not isinstance(name, str) or not isinstance(sys_id, str) or len(sys_id) != _SYSID_LEN:
            raise ValueError
        return name, sys_id
    except (ValueError, TypeError, json.JSONDecodeError):
        raise ApiError(400, "gecersiz_imlec", "Sayfalama imleci geçersiz.") from None


def _like(q: str) -> str:
    return "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


#: CI listesinde müşteri süzgeci (T1.2, ADR-0102): sağlayıcının CI'ı (şirketi boş ya da müşteri değil)
PROVIDER = "saglayici"
#: CI'ın şirketinin kanonik kaydı (takma ad satırı kanonik kayda çözülür; ADR-0099)
_CI_CUSTOMER = ("(SELECT coalesce(cc.canonical, cc.sys_id) FROM ref.core_company cc WHERE cc.sys_id = ci.company "
                "AND (cc.customer OR EXISTS (SELECT 1 FROM ref.core_company k WHERE k.sys_id = cc.canonical "
                "AND k.customer)))")


def _customer_filter(customer: str) -> tuple[sql.Composable, list[Any]]:
    """``saglayici``: şirketi boş ya da müşteri bayraklı olmayan CI (kurumun kendi ve paylaşılan altyapısı).
    ``<sys_id>``: CI'ın şirketi bu müşteri ya da onun takma adı."""
    if customer == PROVIDER:
        return sql.SQL(f"{_CI_CUSTOMER} IS NULL"), []
    if not re.fullmatch(_SYSID, customer):
        raise ApiError(400, "gecersiz_musteri", "Müşteri süzgeci bir şirket sys_id'si ya da 'saglayici' olmalı.")
    return sql.SQL(f"{_CI_CUSTOMER} = %s"), [customer]


def _list_filters(ctx: Ctx, cls: str | None, source: str | None, scope: str | None, query: str | None,
                  q: str | None, customer: str | None = None) -> tuple[list[sql.Composable], list[Any]]:
    """CI listesinin süzgeçleri (sınıf, kaynak, kapsam, müşteri, alan koşulları, serbest arama); liste, dışa aktarma ve
    karşılama sayfası aynı süzgeci kullanır. Satır süzgeci (ABAC) her zaman ilk koşuldur."""
    md = ctx.state.metadata
    if cls and cls not in md.hierarchy:  # girdi doğrulaması yetki denetiminden önce: yazım hatası "ret" kaydı üretmez
        raise ApiError(400, "gecersiz_sinif", "Sınıf sözlükte yok.")
    where: list[sql.Composable] = [sql.SQL("true")]
    params: list[Any] = []
    # Koşullu okumada satır süzgeci (ABAC, ADR-0054): koşul sözlükten derlenir, değerler parametre
    _g, row_filter = ctx.listing_grant(cls or "cmdb_ci", "ci")
    if row_filter is not None:
        where.append(sql.SQL(row_filter[0]))
        params += row_filter[1]
    if cls:
        where.append(sql.SQL("ci.sys_class_name IN (SELECT descendant FROM meta.class_closure WHERE ancestor = %s)"))
        params.append(cls)
    if customer:
        c_sql, c_params = _customer_filter(customer)
        where.append(c_sql)
        params += c_params
    if source:
        if source not in md.sources.sources:
            raise ApiError(400, "gecersiz_kaynak", "Veri kaynağı tanımsız.")
        where.append(sql.SQL("EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.ci_sys_id = ci.sys_id AND l.active "
                             "AND l.data_source = %s)"))
        params.append(source)
    if scope:
        if scope in HEALTH_SCOPES:
            scope_sql, scope_params = _health_scope(ctx, scope)
            where.append(sql.SQL(scope_sql))
            params += scope_params
        elif scope.startswith("yasam-sonu") and (lc := lifecycle_scope(ctx, scope)) is not None:
            # Yaşam sonu radarından ayrıntıya iniş (Z1.4, ADR-0068): durum ya da ürün
            where.append(sql.SQL(lc[0]))
            params += lc[1]
        elif scope.startswith("lisans.") and (ls := license_scope(ctx, scope)) is not None:
            # Lisanslar sayfasından ayrıntıya iniş (Z1.6, ADR-0071): ürünü kullanan CI'lar
            where.append(sql.SQL(ls[0]))
            params += ls[1]
        elif scope.startswith("maliyet-") and (cs := cost_scope(ctx, scope)) is not None:
            # Maliyet sayfasından ayrıntıya iniş (Z1.4b, ADR-0069): maliyeti eksik ya da dağıtılmayan CI'lar
            where.append(sql.SQL(cs[0]))
            params += cs[1]
        elif scope.startswith(("isletim-sistemi", "uretici-")) and (os_sc := os_scope(ctx, scope)) is not None:
            # İşletim sistemleri sekmesinden ayrıntıya iniş (C1.4, ADR-0085): katalog satırı, eşlenmeyen, çelişen,
            # girilmemiş; üreticisi çözülemeyen
            where.append(sql.SQL(os_sc[0]))
            params += os_sc[1]
        elif scope == "benim":
            # Role göre başlangıç (X1, ADR-0105): sorumlusu olduğum CI'lar; sorumlu alanları sahiplik onayıyla aynı
            # (varsayılan sahibi ya da yöneteni). Oturumdaki kişi kurum dizininde eşlenmemişse liste boştur.
            me = ctx.sys_user()
            if me is None:
                where.append(sql.SQL("FALSE"))
            else:
                where.append(sql.SQL("%s = ANY({})").format(sql.SQL(ctx.policy_md.attestation_policy.owners_sql("ci"))))
                params.append(me["sys_id"])
        elif scope not in SCOPES:
            raise ApiError(400, "gecersiz_kapsam", "Kapsam filtresi tanımsız.",
                           [{"izinli": sorted([*SCOPES, "benim", *HEALTH_SCOPES, *LIFECYCLE_SCOPES, *COST_SCOPES, *OS_SCOPES,
                                               "yasam-sonu.<ürün>", "maliyet-eksik.<hizmet>",
                                               "lisans.<ürün>", "lisans.<ürün>.atanmis|atamasiz|kullanmayan",
                                               "isletim-sistemi.<katalog satırı>"])}])
        else:
            where.append(SCOPES[scope])
    if query:
        # Alan koşulları (ServiceNow encoded query; doğal dille sorgunun planı da bu yoldan, Z1.9 ADR-0074): Table API ile
        # aynı derleyici ve görünürlük — alan adları sözlükten, görülemeyen alan sorgulanamaz, değerler parametre
        from evren_core.encoded_query import QueryError, compile_sql, parse

        from .sn_table import _Plan
        try:
            qplan = _Plan(ctx, cls or "cmdb_ci")
            q_sql, q_params, _order = compile_sql(parse(query), qplan.resolver, qplan.descendants)
        except QueryError as exc:
            raise ApiError(400, "gecersiz_sorgu", f"Sorgu geçersiz: {exc}") from None
        where.append(sql.SQL("ci.sys_id IN (SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE {})").format(sql.SQL(q_sql)))
        params += q_params
    if q:
        where.append(sql.SQL("(lower(coalesce(ci.name, '')) LIKE %s OR lower(coalesce(ci.fqdn, '')) LIKE %s "
                             "OR coalesce(ci.ip_address, '') LIKE %s OR ci.sys_id = %s)"))
        like = _like(q.strip())
        params += [like, like, like, q.strip().lower()]
    return where, params


#: Liste araçları (C1.3, ADR-0084): ek sütun sayısı ve sıralamalı sayfalamanın üst sınırı
MAX_LIST_FIELDS = 20
MAX_SORT_OFFSET = 10_000
_FIELD_NAME = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)?")
#: Ek sütun olarak seçilemeyen alanlar (listede zaten var ya da iç alan)
_HIDDEN_COLUMNS = {"sys_id", "class_attributes"}


def _list_plan(ctx: Ctx, cls: str | None) -> Any:
    """Sütun ve sıralama için Table API'nin alan planı: görünürlük (sınıf, hassasiyet, koşullu okuma) aynıdır. Görünen
    değerler arayüzde Türkçe etiketle (Table API ServiceNow'daki gibi sözlük etiketini döndürür; bu plan istek başınadır)."""
    from .sn_table import _Plan

    table = cls or "cmdb_ci"
    plan = _Plan(ctx, table)
    md = ctx.state.metadata
    plan.labels["sys_class_name"] = {c["name"]: c.get("label_tr") or c.get("label") or c["name"] for c in md.classes}
    for name, fdef in md.fields_of(table).items():
        if name in plan.labels and fdef.get("choice") and (ch := md.choice_list(fdef["_table"], name)):
            plan.labels[name] = {str(v["value"]): v.get("label_tr") or v.get("label") or str(v["value"])
                                 for v in ch["values"]}
    return plan


def _pick_fields(plan: Any, raw: str | None) -> tuple[list[str], list[str]]:
    """İstenen ek sütunlar → (kullanılabilen, atlanan). Görülemeyen ya da sözlükte olmayan alan atlanır."""
    if not raw:
        return [], []
    wanted = list(dict.fromkeys(f.strip() for f in raw.split(",") if f.strip()))[:MAX_LIST_FIELDS]
    keep, skipped = [], []
    for f in wanted:
        if not _FIELD_NAME.fullmatch(f) or f in _HIDDEN_COLUMNS:
            skipped.append(f[:80])
            continue
        try:
            plan.resolver(f)
        except (QueryError, ApiError):  # alan yok ya da görülemiyor: atlanır, yanıt bildirir
            skipped.append(f)
            continue
        keep.append(f)
    return keep, skipped


def _field_values(ctx: Ctx, plan: Any, ids: list[str], fields: list[str]) -> dict[str, dict[str, Any]]:
    """Sayfadaki CI'ların ek sütun değerleri: ham değer ve görünen değer (seçim etiketi, başvurunun adı)."""
    if not ids or not fields:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        rows, _total = plan.select(ctx, ctx.request, where="c.sys_id = ANY(%s)", params=[chunk], order="",
                                   fields=["sys_id", *fields], limit=len(chunk), offset=0, plain=True, display="all")
        for r in rows:
            out[r["sys_id"]["value"]] = {f: r[f] for f in fields}
    return out


def _sort_spec(plan: Any, sort: str | None) -> tuple[str, bool] | None:
    """``alan`` ya da ``-alan`` → (SQL ifadesi, azalan mı). Ad artan sırası öntanımlıdır (dizinli yol)."""
    if not sort or sort in ("name", "+name"):
        return None
    desc = sort.startswith("-")
    name = sort.lstrip("+-")
    if not _FIELD_NAME.fullmatch(name):
        raise ApiError(400, "gecersiz_siralama", "Sıralama alanı geçersiz.")
    try:
        expr = plan.resolver(name).sql
    except (QueryError, ApiError):
        raise ApiError(400, "gecersiz_siralama", f"'{name}' alanına göre sıralanamaz (alan yok ya da görme yetkiniz "
                                                 "yok).") from None
    # IP adresi metin olarak değil adres sırasıyla (10.9 < 10.77)
    return (f"meta.try_inet(({expr})::text)" if name.endswith("ip_address") else expr), desc


def _sorted_ids(ctx: Ctx, filters: sql.Composable, params: list[Any], spec: tuple[str, bool], offset: int,
                limit: int) -> list[str]:
    expr, desc = spec
    # sıralama ifadesi sözlükten çözülür (Table API planı); değerler parametre
    q = sql.SQL("SELECT c.sys_id FROM cmdb.cmdb_ci c WHERE c.sys_id IN (SELECT ci.sys_id FROM cmdb.cmdb_ci ci "
                "WHERE {f}) ORDER BY {e} {d} NULLS LAST, c.sys_id LIMIT %s OFFSET %s").format(
        f=filters, e=sql.SQL(expr), d=sql.SQL("DESC" if desc else "ASC"))
    return [r[0] for r in ctx.conn.execute(q, (*params, limit, offset)).fetchall()]


@router.get("/ci")
def list_cis(ctx: Ctx = Depends(context), q: str | None = Query(None, max_length=200),
             cls: str | None = Query(None, alias="class", max_length=80),
             source: str | None = Query(None, max_length=64), scope: str | None = Query(None, max_length=80),
             query: str | None = Query(None, max_length=4000),
             fields: str | None = Query(None, max_length=1500), sort: str | None = Query(None, max_length=80),
             customer: str | None = Query(None, max_length=32),
             cursor: str | None = Query(None, max_length=512), limit: int = Query(100, ge=1, le=1000)) -> dict[str, Any]:
    """CI listesi. ``fields``: ek sütunlar (sözlük alanları, en çok 20; görülemeyen atlanır, ``skipped_fields``).
    ``sort``: ``alan`` ya da ``-alan`` (öntanımlı ad sırası); sıralamalı listede sayfalama ilk 10.000 kayıtla sınırlı.
    ``customer``: müşteri şirketinin sys_id'si ya da ``saglayici`` (ADR-0102)."""
    where, params = _list_filters(ctx, cls, source, scope, query, q, customer)
    plan = _list_plan(ctx, cls) if (fields or sort) else None
    extra, skipped = _pick_fields(plan, fields) if plan else ([], [])
    spec = _sort_spec(plan, sort) if plan else None
    filters = sql.SQL(" AND ").join(where)
    page_where: sql.Composable = filters
    page_params = list(params)
    ordered: list[str] | None = None
    offset = 0
    if spec is not None:
        if cursor:
            if not re.fullmatch(r"o:\d{1,5}", cursor) or int(cursor[2:]) > MAX_SORT_OFFSET:
                raise ApiError(400, "gecersiz_imlec", "Sayfalama imleci geçersiz.")
            offset = int(cursor[2:])
        ordered = _sorted_ids(ctx, filters, params, spec, offset, limit + 1)
        page_where, page_params = sql.SQL("ci.sys_id = ANY(%s)"), [ordered]
    elif cursor:
        name, sys_id = _cursor_decode(cursor)
        page_where = _and(filters, sql.SQL("(lower(coalesce(ci.name, '')), ci.sys_id) > (%s, %s)"))
        page_params += [name, sys_id]
    # Süzgeçsiz liste ad sırası dizininden yürür (göç 0047). Süzgeç varken önce süzülür, sonra yalnız sonuç sıralanır
    # (OFFSET 0 çiti): planlayıcı eşleşmelerin ad sırasına eşit dağıldığını varsayar; sınıf veya kaynak adla kümelenince
    # (bütün ağ cihazları sunuculardan önce gibi) dizinden yürüyüş 100.000 satır gezer (yük testi, docs/12).
    source_sql = (sql.SQL("cmdb.cmdb_ci ci WHERE {}").format(page_where) if len(where) == 1 or ordered is not None
                  else sql.SQL(
        "(SELECT ci.sys_id, ci.name, ci.sys_class_name, ci.ip_address, ci.fqdn, ci.class_attributes, ci.used_for "
        "FROM cmdb.cmdb_ci ci WHERE {} OFFSET 0) ci").format(page_where))
    with ctx.conn.cursor() as cur:
        cur.execute(sql.SQL(
            """SELECT ci.sys_id, ci.name, ci.sys_class_name, ci.ip_address, ci.fqdn, ci.class_attributes->>'os',
                      ci.used_for, lower(coalesce(ci.name, '')),
                      ARRAY(SELECT DISTINCT l.data_source FROM ingest.identity_link l
                             WHERE l.ci_sys_id = ci.sys_id AND l.active ORDER BY 1),
                      ARRAY(SELECT DISTINCT CASE {cov} END FROM ingest.identity_link l
                             JOIN ingest.data_source d ON d.name = l.data_source
                            WHERE l.ci_sys_id = ci.sys_id AND l.active),
                      (SELECT p.name FROM ingest.dependent_key k JOIN cmdb.cmdb_ci p ON p.sys_id = k.parent_ci_sys_id
                        WHERE k.ci_sys_id = ci.sys_id ORDER BY k.created_at DESC LIMIT 1)
                 FROM {source}
                ORDER BY lower(coalesce(ci.name, '')), ci.sys_id LIMIT %s""").format(cov=_COVERAGE_CASE, source=source_sql),
            (*page_params, limit + 1))
        rows = cur.fetchall()
        if ordered is not None:
            pos = {sid: i for i, sid in enumerate(ordered)}
            rows.sort(key=lambda r: pos[r[0]])
        cur.execute(sql.SQL("SELECT count(*) FROM (SELECT 1 FROM cmdb.cmdb_ci ci WHERE {} LIMIT 10001) t").format(filters),
                    params)
        total = cur.fetchone()[0]  # type: ignore[index]
    pres = ctx.state.presenter
    items = []
    for sys_id, name, cls_name, ip, fqdn, os_, used_for, _sort, sources, cov, parent_name in rows[:limit]:
        # Bağımlı CI (yazılım, dosya sistemi…) listede ana CI'ıyla tanınır: aynı adlı "/u01"lar ayırt edilir (ADR-0050)
        items.append({"sys_id": sys_id, "name": name or "(adsız)", "class": cls_name,
                      "class_label": pres.class_label(cls_name), "ip_address": ip, "fqdn": fqdn, "os": os_,
                      "used_for": used_for, "used_for_label": pres.choice("used_for", used_for) if used_for else None,
                      "sources": sources, "coverage": {f: f in cov for f in COVERAGE_ROLES}, "parent_name": parent_name})
    if ordered is not None:
        more = len(rows) > limit and offset + limit < MAX_SORT_OFFSET
        nxt = f"o:{offset + limit}" if more else None
    else:
        nxt = _cursor_encode(rows[limit - 1][7], rows[limit - 1][0]) if len(rows) > limit else None
    if extra:
        values = _field_values(ctx, plan, [i["sys_id"] for i in items], extra)
        for i in items:
            i["values"] = values.get(i["sys_id"], {})
    out: dict[str, Any] = {"items": items, "count": total if total <= 10000 else "10000+", "next_cursor": nxt,
                           "limit": limit}
    if fields:
        out["fields"], out["skipped_fields"] = extra, skipped
    if sort:
        out["sort"] = sort
    return out


#: Sözlükte etiketi olmayan sistem alanları (ServiceNow adları korunur, etiketleri Türkçe)
_SYSTEM_LABELS = {"sys_class_name": "Sınıf", "sys_created_on": "Oluşturulma", "sys_updated_on": "Son güncelleme",
                  "sys_created_by": "Oluşturan", "sys_updated_by": "Son güncelleyen", "sys_mod_count": "Güncelleme sayısı"}
#: Liste açılınca gelen sütunlar (kayıtlı görünüm yoksa)
DEFAULT_COLUMNS = ("name", "sys_class_name", "ip_address", "os", "used_for")
EXPORT_MAX = 10_000


def _column_labels(ctx: Ctx, cls: str | None) -> dict[str, str]:
    md = ctx.state.metadata
    labels = dict(_SYSTEM_LABELS)
    for name, fdef in md.fields_of(cls or "cmdb_ci").items():
        labels[name] = fdef.get("label_tr") or fdef.get("label") or name
    return labels


@router.get("/ci/columns")
def list_columns(ctx: Ctx = Depends(context),
                 cls: str | None = Query(None, alias="class", max_length=80)) -> dict[str, Any]:
    """Liste sütunu ve süzgeç alanı olarak kullanılabilecek alanlar (C1.3, ADR-0084): sınıfın sözlük alanları ve sistem
    alanları; kişinin göremediği alan listede yoktur. Seçim listeli alanlarda değerler ve etiketleri gelir."""
    md = ctx.state.metadata
    if cls and cls not in md.hierarchy:
        raise ApiError(400, "gecersiz_sinif", "Sınıf sözlükte yok.")
    ctx.listing_grant(cls or "cmdb_ci", "ci")
    plan = _list_plan(ctx, cls)
    labels = _column_labels(ctx, cls)
    out = []
    for name, (_sql, ftype, target) in plan.fields.items():
        if name in _HIDDEN_COLUMNS or "." in name:
            continue
        item: dict[str, Any] = {"name": name, "label": labels.get(name, name), "type": ftype}
        if target:
            item["reference"] = target
        if name in plan.labels:
            item["choices"] = [{"value": v, "label": lbl} for v, lbl in sorted(plan.labels[name].items(),
                                                                              key=lambda kv: kv[1].casefold())][:500]
        out.append(item)
    out.sort(key=lambda f: f["label"].casefold())
    return {"class": cls or "cmdb_ci", "fields": out, "default": [c for c in DEFAULT_COLUMNS if c in plan.fields],
            "max_fields": MAX_LIST_FIELDS}


@router.get("/ci/customers")
def list_customers(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """CI listesinin müşteri süzgeci (T1.2, ADR-0102): çağıranın görebildiği emekli olmayan CI'ı olan müşteriler ve
    sağlayıcının CI sayısı. Satır süzgeci (ABAC) uygulanır: görülemeyen CI'ın müşterisi listede çıkmaz."""
    where, params = _list_filters(ctx, None, None, None, None, None)
    where.append(sql.SQL(not_retired_sql("ci")))
    rows = ctx.conn.execute(sql.SQL(
        "SELECT x.customer, k.name, x.n FROM (SELECT " + _CI_CUSTOMER + " AS customer, count(*) AS n "  # noqa: S608
        "FROM cmdb.cmdb_ci ci WHERE {f} GROUP BY 1) x LEFT JOIN ref.core_company k ON k.sys_id = x.customer "
        "ORDER BY x.customer IS NOT NULL, k.name").format(f=sql.SQL(" AND ").join(where)), params).fetchall()
    customers = [{"sys_id": str(r[0]).strip(), "name": r[1], "count": r[2]} for r in rows if r[0] is not None]
    provider = next((r[2] for r in rows if r[0] is None), 0)
    return {"customers": customers, "provider": provider}


@router.get("/ci/export")
def export_cis(ctx: Ctx = Depends(context), q: str | None = Query(None, max_length=200),
               cls: str | None = Query(None, alias="class", max_length=80),
               source: str | None = Query(None, max_length=64), scope: str | None = Query(None, max_length=80),
               query: str | None = Query(None, max_length=4000), fields: str | None = Query(None, max_length=1500),
               sort: str | None = Query(None, max_length=80), customer: str | None = Query(None, max_length=32)) -> Response:
    """Listenin o anki hâli CSV olarak (aynı süzgeç, sütun ve sıra; en çok 10.000 satır). Hücreler formül olarak
    yorumlanmaz; her dışa aktarma denetim izine yazılır (kim, hangi süzgeç, kaç satır)."""
    where, params = _list_filters(ctx, cls, source, scope, query, q, customer)
    filters = sql.SQL(" AND ").join(where)
    plan = _list_plan(ctx, cls)
    extra, _skipped = _pick_fields(plan, fields or ",".join(DEFAULT_COLUMNS))
    columns = list(dict.fromkeys(["name", *extra]))
    spec = _sort_spec(plan, sort) or (plan.resolver("name").sql, False)
    ids = _sorted_ids(ctx, filters, params, spec, 0, EXPORT_MAX + 1)
    truncated = len(ids) > EXPORT_MAX
    ids = ids[:EXPORT_MAX]
    values = _field_values(ctx, plan, ids, columns)
    labels = _column_labels(ctx, cls)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["sys_id", *(labels.get(c, c) for c in columns)])
    for sid in ids:
        row = values.get(sid, {})
        w.writerow([sid, *(safe_cell(str((row.get(c) or {}).get("display_value") or "")) for c in columns)])
    ctx.security_event("ci_export", "allow", cls or "cmdb_ci",
                       {"rows": len(ids), "truncated": truncated, "class": cls, "scope": scope, "source": source,
                        "customer": customer, "query": (query or "")[:500], "search": bool(q), "fields": columns})
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="evren-ci-{stamp}.csv"',
                             "Cache-Control": "no-store", "X-Evren-Truncated": "1" if truncated else "0"})


def _sn_edits(ctx: Ctx, sys_id: str) -> list[dict[str, Any]]:
    """ServiceNow replikasında bu CI'da elle yapılan son değişiklikler (F1-12, ADR-0051)."""
    from .replica import sn_edit_rows

    rows = ctx.conn.execute(
        """SELECT e.ci_sys_id, NULL, e.attribute, e.sn_value, e.evren_value, e.edited_by, e.edited_on, e.outcome,
                  e.winner, e.repushed_at, e.detected_at
             FROM sync.sn_edit e WHERE e.ci_sys_id = %s ORDER BY e.detected_at DESC, e.id DESC LIMIT 10""",
        (sys_id,)).fetchall()
    return sn_edit_rows(ctx, rows)


#: Değişiklik kanıtının kaynağı (ADR-0025, ADR-0053)
EVIDENCE_KIND_TR = {"servicenow": "Değişiklik kaydı", "request": "Self-service talebi", "automation": "Otomasyon işi"}
#: Hazırlama rolündeki talebin türü ve durumu (F1-31, ADR-0052); sözleşme değerleri kurum ortamında doğrulanır (U10)
REQUEST_TYPE_TR = {"new_server": "Yeni sunucu", "resize": "Kaynak artırma", "decommission": "Emekliye ayırma"}
REQUEST_STATE_TR = {"approved": "Onaylandı", "in_progress": "Hazırlanıyor", "completed": "Tamamlandı",
                    "cancelled": "İptal edildi", "rejected": "Reddedildi", "submitted": "Onay bekliyor"}


def _intent(ctx: Ctx, sys_id: str, install_status: Any) -> dict[str, Any] | None:
    """Bu CI'ın niyetini taşıyan talepler (Hazırlama rolü; F1-31, ADR-0052): talep bağlamı ve istenen boyut. Talep
    numarası, durumu ve talep eden kaynak kaydının bağlamındadır (kimlik değildir); boyut kaynak kaydının değerleridir
    (golden record'da keşfin gördüğü değer önce gelir)."""
    rows = ctx.conn.execute(
        """SELECT sr.data_source, d.label_tr, sr.source_key, sr.context, sr.attributes, sr.last_seen, sr.status
             FROM ingest.identity_link l
             JOIN ingest.source_record sr ON sr.data_source = l.data_source AND sr.source_key = l.source_key
             JOIN ingest.data_source d ON d.name = sr.data_source
             JOIN meta.source_role r ON r.name = d.role
            WHERE l.ci_sys_id = %s AND l.active AND r.kind = 'provisioning'
            ORDER BY sr.context->>'requested_on' DESC NULLS LAST, sr.source_key LIMIT 10""", (sys_id,)).fetchall()
    if not rows:
        return None
    requests = []
    for ds, label, key, cx, attrs, seen, status in rows:
        cx, attrs = cx or {}, attrs or {}
        rtype, state = cx.get("request_type"), cx.get("request_state")
        requests.append({
            "data_source": ds, "data_source_label": label, "number": cx.get("request_number") or key,
            "type": rtype, "type_label": REQUEST_TYPE_TR.get(rtype or "", rtype),
            "state": state, "state_label": REQUEST_STATE_TR.get(state or "", state),
            "requested_by": cx.get("requested_by"), "requested_on": cx.get("requested_on"),
            "completed_on": cx.get("completed_on"), "automation_run": cx.get("automation_run"),
            "size": {k: attrs.get(k) for k in ("cpu_count", "ram", "disk_space") if attrs.get(k) is not None},
            "last_seen": _iso(seen), "reported": status == "active"})
    return {"requests": requests, "pending_install": str(install_status) == "4"}


@router.get("/ci/{sys_id}")
def get_ci(sys_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _valid_sysid(sys_id)
    md = ctx.state.metadata
    pres = ctx.state.presenter
    with ctx.conn.cursor() as cur:
        # Elle düzenleme istekleri CI'dan ÖNCE okunur: uzlaştırıcı isteğin durumunu ve golden record'u aynı işlemde
        # yazar. Her sorgu kendi anını gördüğü için (READ COMMITTED) bu sıra, "uygulandı" görünen her isteğin değerinin
        # de görünmesini güvenceye alır; ters sırada ikisinin arasına düşen uzlaştırma eski değeri "uygulandı" gösterirdi.
        # Satırlar yalnız okuma yetkisi doğrulandıktan sonra yanıta girer.
        cur.execute(
            """SELECT sys_id, status, attributes, requested_by, requested_at, result, result_note
                 FROM ingest.manual_edit WHERE ci_sys_id = %s ORDER BY requested_at DESC LIMIT 10""", (sys_id,))
        edits = cur.fetchall()
        cur.execute("SELECT attributes FROM ingest.source_record WHERE data_source = 'Manual' AND source_key = %s",
                    (sys_id,))
        manual_row = cur.fetchone()
        cur.execute("SELECT to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE ci.sys_id = %s", (sys_id,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        doc = row[0]
        cls = doc["sys_class_name"]
        grant = ctx.require_record(cls, "read", sys_id)  # koşullu okuma kayda göre (ADR-0054)
        cur.execute("SELECT winners, conflicts FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", (sys_id,))
        st = cur.fetchone() or ({}, {})
        winners, conflicts = st
        cur.execute(
            """SELECT l.data_source, l.source_key, l.method, l.rule_ref, l.probability, l.decided_by, l.decided_at,
                      sr.last_seen, sr.status, d.role, l.sys_id,
                      EXISTS (SELECT 1 FROM ingest.split_request s WHERE s.link_sys_id = l.sys_id AND s.status = 'pending')
                 FROM ingest.identity_link l
                 JOIN ingest.source_record sr USING (data_source, source_key)
                 JOIN ingest.data_source d ON d.name = l.data_source
                WHERE l.ci_sys_id = %s AND l.active ORDER BY l.data_source, l.source_key""", (sys_id,))
        links = cur.fetchall()
        cur.execute(
            """SELECT sys_id, status, data_source, source_key, requested_by, requested_at, result_ci, result_note,
                      applied_at, CASE WHEN ci_sys_id = %s THEN 'source' ELSE 'result' END, ci_sys_id
                 FROM ingest.split_request WHERE ci_sys_id = %s OR result_ci = %s
                ORDER BY requested_at DESC LIMIT 20""", (sys_id, sys_id, sys_id))
        splits = [{"id": i, "status": st, "status_label": SPLIT_STATUS[st], "data_source": ds, "source_key": key,
                   "requested_by": by, "requested_at": at.isoformat(), "result_ci": res, "note": note,
                   "applied_at": done.isoformat() if done else None, "side": side, "ci_sys_id": src_ci}
                  for i, st, ds, key, by, at, res, note, done, side, src_ci in cur.fetchall()]
        cur.execute(
            """SELECT t.name, 'parent', r.child, c.name, r.discovery_source,
                      ARRAY(SELECT DISTINCT p.data_source FROM cmdb.cmdb_rel_ci_source p WHERE p.rel_sys_id = r.sys_id
                             ORDER BY 1)
                 FROM cmdb.cmdb_rel_ci r
                 JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type JOIN cmdb.cmdb_ci c ON c.sys_id = r.child
                WHERE r.parent = %s
               UNION ALL
               SELECT t.name, 'child', r.parent, c.name, r.discovery_source,
                      ARRAY(SELECT DISTINCT p.data_source FROM cmdb.cmdb_rel_ci_source p WHERE p.rel_sys_id = r.sys_id
                             ORDER BY 1)
                 FROM cmdb.cmdb_rel_ci r
                 JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type JOIN cmdb.cmdb_ci c ON c.sys_id = r.parent
                WHERE r.child = %s""", (sys_id, sys_id))
        rel_rows = cur.fetchall()
        manual_rels = manual_relation_keys(ctx.conn, sys_id)
        # source: ilk bildiren (cmdb_rel_ci.discovery_source); sources: bugün bildirenler (ADR-0031)
        relations = [{"type": t, "direction": d, "target": tid, "target_name": tn or "(adsız)", "source": src,
                      "sources": list(srcs or [src]), "manual": (t, d, tid) in manual_rels}
                     for t, d, tid, tn, src, srcs in rel_rows]
        cur.execute(
            """SELECT r.sys_id, r.action, r.type, CASE WHEN r.ci_sys_id = %s THEN r.direction
                        WHEN r.direction = 'parent' THEN 'child' ELSE 'parent' END,
                      CASE WHEN r.ci_sys_id = %s THEN r.target_sys_id ELSE r.ci_sys_id END, c.name, r.requested_by,
                      r.requested_at
                 FROM ingest.manual_relation r
                 JOIN cmdb.cmdb_ci c ON c.sys_id = CASE WHEN r.ci_sys_id = %s THEN r.target_sys_id ELSE r.ci_sys_id END
                WHERE r.status = 'pending' AND (r.ci_sys_id = %s OR r.target_sys_id = %s)
                ORDER BY r.requested_at""", (sys_id, sys_id, sys_id, sys_id, sys_id))
        pending_relations = [{"id": i, "action": a, "type": t, "direction": d, "target": tid,
                              "target_name": tn or "(adsız)", "requested_by": by, "requested_at": at.isoformat()}
                             for i, a, t, d, tid, tn, by, at in cur.fetchall()]
        # Bağımlı CI kimliği (ADR-0029): bu CI'a bağlı bağımlılar ve bağımlıysa ana CI'ı
        cur.execute("""SELECT k.ci_sys_id, c.name, c.sys_class_name,
                              string_agg(DISTINCT k.signature || ': ' || k.value, ' · ')
                         FROM ingest.dependent_key k JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
                        WHERE k.parent_ci_sys_id = %s GROUP BY 1, 2, 3 ORDER BY c.sys_class_name, lower(c.name)
                        LIMIT 500""", (sys_id,))
        dep_rows = cur.fetchall()
        cur.execute("""SELECT DISTINCT k.parent_ci_sys_id, c.name, c.sys_class_name FROM ingest.dependent_key k
                         JOIN cmdb.cmdb_ci c ON c.sys_id = k.parent_ci_sys_id WHERE k.ci_sys_id = %s""", (sys_id,))
        parent_rows = cur.fetchall()
    # Komşu CI'ların adı yalnızca okunabiliyorsa gösterilir (sınıf izni veya koşulu sağlayan kayıt; ADR-0054)
    visible = ctx.readable_cis([r["target"] for r in relations] + [r["target"] for r in pending_relations]
                               + [r[0] for r in dep_rows] + [r[0] for r in parent_rows])
    # Müşteri personeline paylaşılan altyapı yalnız adı, sınıfı ve durumuyla (T1.5, ADR-0102); bağlantı verilmez
    shared = ctx.shared_infra([r["target"] for r in relations if r["target"] not in visible])
    for rel in relations + pending_relations:
        if rel["target"] in shared and "action" not in rel:
            rel["target_name"], rel["hidden"], rel["shared"] = shared[rel["target"]]["name"], True, shared[rel["target"]]
        elif rel["target"] not in visible:
            rel["target_name"], rel["hidden"] = "(görme yetkiniz olmayan CI)", True
    fields = md.fields_of(cls)
    values: dict[str, Any] = {}
    for name in fields:
        v = doc.get(name) if name in CORE_COLUMNS else doc["class_attributes"].get(name)
        if v is not None and grant.can_see(fields[name].get("sensitivity", "internal")):
            values[name] = v
    refs = pres.resolve_refs(ctx.conn, [v for v in values.values() if isinstance(v, str)] +
                             [v for att in conflicts.values() if isinstance(att, list) for _, v in att
                              if isinstance(v, str)])
    # CI'a başvuran alanlar (ör. ağ adaptörünün bağlı olduğu CI): okuma izni olan sınıfta CI adıyla gösterilir
    ci_refs = [v for n, v in values.items() if isinstance(v, str) and v not in refs and re.match(_SYSID, v)
               and str(fields[n].get("reference") or "").startswith("cmdb_ci")]
    if ci_refs:
        with ctx.conn.cursor() as cur:
            cur.execute("SELECT sys_id, name, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                        (ci_refs,))
            found = cur.fetchall()
        shown = ctx.readable_cis([r[0] for r in found])
        refs.update({sid: name or "(adsız)" for sid, name, _c in found if sid in shown})
    attrs = []
    derived = {"discovery_source": "İlk keşfeden kaynak", "first_discovered": "Bağlı kaynakların ilk görülme zamanı",
               "last_discovered": "Keşif rollerindeki kaynakların son gözlem zamanı"}
    for name in sorted(values, key=lambda n: (n != "name", n)):
        w = winners.get(name) or ({"source": "Evren", "role": "Platform", "reason": f"Evren türetir: {derived[name]}"}
                                  if name in derived else {})
        attrs.append({
            "attribute": name, "label": fields[name].get("label_tr", name), "value": values[name],
            "type": fields[name].get("type", "string"),
            "display": pres.display(name, values[name], refs), "source": w.get("source", "—"),
            "role": w.get("role", ""), "reason": w.get("reason", "Uzlaştırma kaydı yok (ilk yükleme öncesi değer)"),
            "observed_at": w.get("observed_at"),
            "overridden": [{"source": s, "value": v, "display": pres.display(name, v, refs)} for s, v in w.get("overridden", [])],
            "unauthorized": w.get("unauthorized", []),
            "shadow": [{"source": s, "display": pres.display(name, v, refs)} for s, v in w.get("shadow", [])],
            "excepted": w.get("excepted", []),  # istisnayla yok sayılan kaynaklar (K1.3)
            "normalized_from": w.get("normalized_from"),  # kaynağın yazdığı ad (üretici; C1.4)
        })
    # Öznitelik güveni (A1.7, ADR-0063): yalnız görülebilen ve uzlaştırma kaydı olan alanlar; türetilmiş alanlar hariç
    trust = assess_cis(ctx, {sys_id: doc}, {sys_id: [a["attribute"] for a in attrs if a["attribute"] not in derived]},
                       winners={sys_id: winners}).get(sys_id, {})
    for a in attrs:
        t = trust.get(a["attribute"])
        a["trust"] = t.to_json() if t else None
    trust_summary = summarize(t.level for t in trust.values())
    rejected = [{"attribute": a, "label": fields.get(a, {}).get("label_tr", a),
                 "attempts": [{"source": s, "display": pres.display(a, v, refs)} for s, v in att]}
                for a, att in sorted(conflicts.items()) if a != "_dropped" and grant.can_see(
                    fields.get(a, {}).get("sensitivity", "internal"))]
    roles = {r[0]: r[9] for r in links}
    reg = md.sources
    write = ctx.record_grant(cls, "write", sys_id)  # koşullu yazma: CI koşulu sağlıyorsa, izinli alanlar (ADR-0054)
    editable = ctx.state.edit_policy.fields(cls, write)
    manual_values = manual_row[0] if manual_row else {}
    edit_fields = []
    for name, spec in editable.items():
        raw = doc.get(name) if name in CORE_COLUMNS else doc["class_attributes"].get(name)
        if raw is not None and not grant.can_see(spec.sensitivity):
            raw = None
        edit_fields.append({**spec.as_json(), "value": raw, "manual_value": manual_values.get(name),
                            "display": pres.display(name, raw, refs) if raw is not None else None,
                            "source": (winners.get(name) or {}).get("source")})
    edit_fields.sort(key=lambda f: (not f["governed"], f["label"].casefold()))
    can_split = ctx.grant(cls, "split").allowed

    observed = sum(1 for r in links if r[0] != "Manual")

    def split_state(method: str, ds: str, pending: bool) -> dict[str, Any]:
        blocker = _split_blocker(method, observed - 1, ds in reg.sources and reg.may_create_ci(ds), False, ds)
        return {"allowed": can_split and not pending and blocker is None, "pending": pending,
                "reason": "Ayırma isteği uygulanmayı bekliyor" if pending else blocker[2] if blocker else None}

    coverage = {flag: any(role in rs for role in roles.values()) for flag, rs in COVERAGE_ROLES.items()}
    posture = _security_posture(ctx, sys_id, grant)
    change_control = _change_control(ctx, sys_id, fields, grant, pres, refs)
    out = {
        "sys_id": sys_id, "class": cls, "class_label": pres.class_label(cls), "name": doc.get("name") or "(adsız)",
        "fqdn": doc.get("fqdn"), "ip_address": doc.get("ip_address"), "os": doc["class_attributes"].get("os"),
        "used_for": doc.get("used_for"), "used_for_label": pres.choice("used_for", doc.get("used_for")),
        "support_group": refs.get(doc.get("support_group") or "", doc.get("support_group")),
        "owned_by": refs.get(doc.get("owned_by") or "", doc.get("owned_by")) if doc.get("owned_by") else None,
        "operational_status": pres.choice("operational_status", doc.get("operational_status")),
        "sources": sorted(roles), "attributes": attrs, "trust_summary": trust_summary, "rejected": rejected,
        "suspended": _suspended(ctx, sys_id),
        "lifecycle": ci_lifecycle(ctx, sys_id, cls),
        "os_catalog": ci_os(ctx, doc),
        "networks": ci_network(ctx, sys_id, doc),  # VLAN üyeliği ve IP'nin en dar ağı (C1.5)
        "certificates": ci_certificates(ctx, sys_id, cls, doc),
        "licenses": ci_allocations(ctx, sys_id),  # bu cihaza atanmış lisans hakları (C1.5b)
        "relations": relations,
        "pending_relations": pending_relations, "can_relate": ctx.grant("cmdb_rel_ci", "create").allowed,
        "can_unrelate": ctx.grant("cmdb_rel_ci", "delete").allowed,
        "links": [{"data_source": ds, "role": role, "source_key": key, "outcome": method,
                   "summary": f"{method}" + (f" · {rule}" if rule else "") + (f" · %{float(prob) * 100:.1f}" if prob else "")
                              + (f" · karar: {by}" if method in ("manual", "split") else ""),
                   "observed_at": seen.isoformat(), "status": status, "id": link_id, "method": method,
                   "split": split_state(method, ds, pending)}
                  for ds, key, method, rule, prob, by, _at, seen, status, role, link_id, pending in links],
        "can_split": can_split, "splits": splits, "can_edit": bool(edit_fields), "editable": edit_fields,
        "edits": [{"id": i, "status": st, "status_label": SPLIT_STATUS[st], "attributes": sorted(attrs),
                   "requested_by": by, "requested_at": at.isoformat(), "result": res, "note": note}
                  for i, st, attrs, by, at, res, note in edits],
        "server": cls in md.hierarchy and "cmdb_ci_server" in md.hierarchy.ancestors(cls),
        "coverage": coverage, "unauthorized_count": len(rejected), "change_control": change_control,
        "unauthorized_changes": change_control["open_unauthorized"],
        "attestation": ci_attestation(ctx, sys_id, cls, doc),
        "exceptions": exceptions_for_ci(ctx, sys_id), "can_except": ctx.grant("rules", "rules_admin").allowed,
        "dependents": [{"sys_id": d, "name": n or "(adsız)", "class": c, "class_label": pres.class_label(c), "key": k}
                       for d, n, c, k in dep_rows if d in visible],
        "depends_on": [{"sys_id": d, "name": n or "(adsız)", "class": c, "class_label": pres.class_label(c)}
                       for d, n, c in parent_rows if d in visible],
        "staleness": ci_staleness(ctx, sys_id, cls),
        "dedup": ci_merges(ctx, sys_id, cls, doc),  # mükerrer giderme: ana CI, olası mükerrerler, geçmiş (D1.2b)
        "findings": ci_findings(ctx, sys_id),
        "sn_edits": _sn_edits(ctx, sys_id),
        "intent": _intent(ctx, sys_id, doc.get("install_status")),
        "golden_version": doc.get("golden_version"), "sys_updated_on": doc.get("sys_updated_on"),
        **({"security_posture": posture} if posture is not None else {}),
    }
    return _customer_view(out) if ctx.customer else out


#: Müşteri personeline CI ayrıntısında dönen alanlar (T1.6, ADR-0102): CI'ın verisi (öznitelikler görme sınırıyla),
#: ilişkileri (paylaşılan altyapı sınırlı), bağımlıları, ağı, sertifikası ve yaşam sonu durumu. Kaynak kayıtları ve kimlik
#: kararları, elle düzenleyen personel, değer kaynakları, anomaliler, bulgular, istisnalar, lisans atamaları, mükerrer
#: adayları ve kapsam sağlayıcının işletim bilgisidir; dönmez (veri en aza indirilir).
def _suspended(ctx: Ctx, sys_id: str) -> list[dict[str, Any]]:
    """Bu CI'a bağı askıya alınmış kaynak kayıtları (Q2, ADR-0111): kimlik çelişkisi kuyrukta karar bekliyor, kaynağın
    değerleri bu CI'a yazılmıyor. Yalnız kaynak, kayıt anahtarı, neden ve zaman (değer yok)."""
    rows = ctx.conn.execute(
        """SELECT l.data_source, l.source_key, l.end_reason, l.ended_at
             FROM ingest.identity_link l
            WHERE l.ci_sys_id = %s AND l.suspended ORDER BY l.ended_at DESC, l.data_source LIMIT 20""",
        (sys_id,)).fetchall()
    return [{"data_source": ds, "source_key": key, "reason": (why or "").removeprefix("askıya alındı: "),
             "since": at.isoformat() if at else None} for ds, key, why, at in rows]


CUSTOMER_DETAIL = ("sys_id", "class", "class_label", "name", "used_for", "used_for_label", "operational_status",
                   "lifecycle", "os_catalog", "networks", "certificates", "dependents", "depends_on", "sys_updated_on")
_CUSTOMER_ATTR = ("attribute", "label", "value", "type", "display")
_CUSTOMER_REL = ("type", "direction", "target", "target_name", "hidden", "shared")


def _customer_view(full: dict[str, Any]) -> dict[str, Any]:
    out = {k: full[k] for k in CUSTOMER_DETAIL if k in full}
    out["customer"] = True
    out["attributes"] = [{k: a[k] for k in _CUSTOMER_ATTR if k in a} for a in full["attributes"]]
    out["relations"] = [{k: r[k] for k in _CUSTOMER_REL if k in r} for r in full["relations"]]
    return out


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _change_control(ctx: Ctx, sys_id: str, fields: dict[str, Any], grant: Any, pres: Any,
                    refs: dict[str, Any]) -> dict[str, Any]:
    """Değişiklik denetimi (ADR-0025): gözlenen değişiklikler (alan hassasiyetine göre süzülür) ve CI'a bağlı değişiklik
    kayıtları. CI Evren'de doğup replikaya gittiyse ServiceNow'daki sys_id'si de aranır."""
    with ctx.conn.cursor() as cur:
        cur.execute(
            """SELECT c.attribute, c.old_value, c.new_value, c.data_source, c.observed_from, c.observed_at, c.verdict,
                      c.change_number, c.detail->>'explanation', COALESCE((c.detail->>'late')::bool, false),
                      c.evaluated_at, a.status
                 FROM insight.config_change c LEFT JOIN insight.anomaly a ON a.sys_id = c.anomaly_sys_id
                WHERE c.ci_sys_id = %s ORDER BY c.observed_at DESC, c.attribute LIMIT 50""", (sys_id,))
        observations = [
            {"attribute": a, "label": fields.get(a, {}).get("label_tr", a), "old": o, "new": n,
             "old_display": pres.display(a, o, refs), "new_display": pres.display(a, n, refs), "source": ds,
             "observed_from": _iso(f), "observed_at": _iso(t), "verdict": v, "verdict_label": VERDICT_TR[v],
             "change_number": num, "explanation": why, "late": late, "evaluated_at": _iso(ev),
             "anomaly_status": ast, "anomaly_status_label": ANOMALY_STATUS.get(ast) if ast else None}
            for a, o, n, ds, f, t, v, num, why, late, ev, ast in cur.fetchall()
            if grant.can_see(fields.get(a, {}).get("sensitivity", "internal"))]
        cur.execute("SELECT sn_sys_id FROM sync.sn_ci_map WHERE evren_sys_id = %s AND sn_sys_id IS NOT NULL", (sys_id,))
        ids = [sys_id, *(r[0] for r in cur.fetchall())]
        # ServiceNow değişiklik kayıtları ve hazırlama kanıtı (talep, otomasyon işi; ADR-0053). İşin onayı bağlı talepten.
        cur.execute(
            """SELECT * FROM (
                 SELECT cr.number, cr.short_description, cr.type, cr.state, cr.approval, cr.start_date, cr.end_date,
                        cr.work_start, cr.work_end, 'servicenow' AS kind, NULL::text AS request_number
                   FROM ref.sn_change_request cr
                  WHERE cr.cmdb_ci = ANY(%(ids)s::bpchar[])
                     OR EXISTS (SELECT 1 FROM ref.sn_task_ci t WHERE t.task = cr.sys_id
                                                               AND t.ci_item = ANY(%(ids)s::bpchar[]))
                 UNION ALL
                 SELECT e.number, e.short_description,
                        CASE WHEN e.kind = 'automation' THEN coalesce(r.type, e.type) ELSE e.type END, e.state,
                        CASE WHEN e.kind = 'automation' THEN coalesce(r.approval, 'not_requested') ELSE e.approval END,
                        e.start_date, e.end_date, e.work_start, e.work_end, e.kind, e.request_number
                   FROM ref.change_evidence e
                   LEFT JOIN LATERAL (SELECT q.type, q.approval FROM ref.change_evidence q
                                       WHERE e.kind = 'automation' AND q.kind = 'request'
                                         AND q.number = e.request_number AND q.target = e.target
                                       ORDER BY q.sys_updated_on DESC LIMIT 1) r ON true
                  WHERE e.ci_sys_id = ANY(%(ids)s::bpchar[])
                     OR (e.target IS NOT NULL AND e.target = (SELECT lower(fqdn) FROM cmdb.cmdb_ci
                                                               WHERE sys_id = %(ci)s))) x
                ORDER BY COALESCE(work_start, start_date) DESC NULLS LAST, number DESC LIMIT 20""",
            {"ids": ids, "ci": sys_id})
        changes = [{"number": num, "short_description": desc, "type": t, "type_label": TYPE_TR.get(t or "", "—"),
                    "state": st, "state_label": STATE_TR.get(st or "", "—"), "approval": ap,
                    "approval_label": APPROVAL_TR.get(ap or "", "—"), "start_date": _iso(sd), "end_date": _iso(ed),
                    "work_start": _iso(ws), "work_end": _iso(we), "kind": kind,
                    "kind_label": EVIDENCE_KIND_TR[kind], "request_number": req}
                   for num, desc, t, st, ap, sd, ed, ws, we, kind, req in cur.fetchall()]
        cur.execute(
            """SELECT sys_id, status, severity, detected_at, explanation, related_change, reviewed_by, reviewed_at,
                      review_note
                 FROM insight.anomaly WHERE ci_sys_id = %s AND kind = 'unauthorized_change'
                ORDER BY detected_at DESC LIMIT 20""", (sys_id,))
        anomalies = [{"sys_id": i, "status": st, "status_label": ANOMALY_STATUS.get(st, st), "severity": sev,
                      "detected_at": _iso(at), "explanation": why, "related_change": rel, "reviewed_by": by,
                      "reviewed_at": _iso(rat), "review_note": note}
                     for i, st, sev, at, why, rel, by, rat, note in cur.fetchall()]
    open_unauthorized = sum(1 for a in anomalies if a["status"] in ("open", "acknowledged"))
    return {"observations": observations, "changes": changes, "anomalies": anomalies,
            "open_unauthorized": open_unauthorized, "can_review": ctx.grant("anomaly", "anomaly_review").allowed}


def _security_posture(ctx: Ctx, sys_id: str, grant: Any) -> dict[str, Any] | None:
    """KISITLI güvenlik duruşu (ADR-0023): yalnızca ``restricted`` okuma yetkisiyle (Güvenlik okuyucu, Denetçi).
    Yetkisiz kullanıcıya bölümün varlığı da gösterilmez; her gösterim denetim izine ``restricted_read`` yazılır."""
    if not grant.can_see("restricted"):
        return None
    row = ctx.conn.execute(
        """SELECT data_source, protection_status, health_status, exposure_level, risk_score, vulnerabilities_critical,
                  vulnerabilities_high, last_seen, observed_at FROM cmdb.ci_security_posture WHERE ci_sys_id = %s""",
        (sys_id,)).fetchone()
    if row is None:
        return None
    ds, protection, health, exposure, risk, crit, high, seen, observed = row
    ctx.security_event("restricted_read", "allow", f"cmdb_ci:{sys_id}", {"table": "cmdb.ci_security_posture"})
    return {"data_source": ds, "protection_status": protection, "health_status": health, "exposure_level": exposure,
            "risk_score": risk, "vulnerabilities_critical": crit, "vulnerabilities_high": high,
            "last_seen": seen.isoformat() if seen else None, "observed_at": observed.isoformat()}


@router.patch("/ci/{sys_id}", dependencies=[Depends(require_csrf)], status_code=202)
def edit_ci(sys_id: str, body: ManualEditRequest, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Elle düzenleme isteği: değerler Manual kaynak kaydı olarak uzlaştırmaya girer (202: uzlaştırıcı uygular)."""
    _valid_sysid(sys_id)
    p = ctx.principal
    row = ctx.conn.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    grant = ctx.require_record(row[0], "write", sys_id)
    values = ctx.state.edit_policy.validate(ctx.conn, row[0], grant, body.attributes)
    # Koşullu yazma değişiklikten sonraki hâlde de sağlanmalı: kişi CI'ı yetkisinin dışına taşıyamaz (ADR-0054)
    ctx.require_record(row[0], "write", sys_id, changes=values)
    digest = request_hash(sys_id, "edit", values, body.note)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        cur.execute("""INSERT INTO ingest.manual_edit (ci_sys_id, attributes, note, requested_by)
                       VALUES (%s, %s, %s, %s) RETURNING sys_id""", (sys_id, Jsonb(values), body.note, p.audit_id))
        req_id = cur.fetchone()[0]  # type: ignore[index]
        payload = {"id": req_id, "ci_sys_id": sys_id, "attributes": sorted(values), "by": p.audit_id}
        cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                    "VALUES ('cmdb_ci', %s, 'evren.ci.edit.requested.v1', %s)", (sys_id, Jsonb(payload)))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'ci_edit', %s, 'allow', %s)", (p.audit_id, f"cmdb_ci:{sys_id}", Jsonb(payload)))
        response = {"id": req_id, "status": "pending", "status_label": SPLIT_STATUS["pending"], "ci_sys_id": sys_id,
                    "attributes": sorted(values), "replayed": False,
                    "message": "Düzenleme kaydedildi; uzlaştırıcı değerleri Manual kaynağı olarak uyguladığında CI "
                               "güncellenir."}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/ci/{sys_id}", digest, 202, response)
    return JSONResponse(response, status_code=202)


@router.post("/ci/{sys_id}/split", dependencies=[Depends(require_csrf)], status_code=202)
def split_ci(sys_id: str, body: SplitRequest, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Yanlış birleştirilmiş kaynak kaydını CI'dan ayırma isteği (202: uzlaştırıcı uygular)."""
    _valid_sysid(sys_id)
    p = ctx.principal
    md = ctx.state.metadata
    digest = request_hash(sys_id, body.model_dump(exclude={"idempotency_key"}))
    # Yetki denetimleri işlem dışında: ret kaydı işlemle birlikte geri alınmasın.
    row = ctx.conn.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "CI bulunamadı.")
    ctx.require(row[0], "split")
    target_cls = None
    if body.target_ci and body.target_ci != sys_id:
        trow = ctx.conn.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s",
                                (body.target_ci,)).fetchone()
        if trow is None:
            raise ApiError(422, "hedef_yok", "Hedef CI bulunamadı.")
        target_cls = trow[0]
        ctx.require(target_cls, "merge")
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        cur.execute(
            """SELECT l.ci_sys_id, l.active, l.method, l.data_source, l.source_key, sr.class_hint,
                      (SELECT count(*) FROM ingest.identity_link o WHERE o.ci_sys_id = l.ci_sys_id AND o.active
                          AND o.sys_id <> l.sys_id AND o.data_source <> 'Manual')
                 FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key)
                WHERE l.sys_id = %s""", (body.link_id,))
        link = cur.fetchone()
        if link is None or link[0] != sys_id or not link[1]:
            raise ApiError(422, "bag_yok", "Bu bağ, CI'ın etkin kaynak kayıtları arasında değil.")
        _, _, method, ds, key, class_hint, others = link
        reg = md.sources
        if blocker := _split_blocker(method, others, ds in reg.sources and reg.may_create_ci(ds),
                                     body.target_ci is not None, ds):
            raise ApiError(*blocker)
        if body.target_ci == sys_id:
            raise ApiError(422, "hedef_ayni", "Hedef CI, ayrılan CI ile aynı olamaz.")
        h = md.hierarchy
        if target_cls and class_hint in h and target_cls in h and not h.compatible(class_hint, target_cls):
            raise ApiError(422, "sinif_uyumsuz", "Kaynak kaydının sınıfı hedef CI ile uyumsuz.",
                           [{"kayit": class_hint, "hedef": target_cls}])
        try:
            with ctx.conn.transaction():
                cur.execute(
                    """INSERT INTO ingest.split_request (link_sys_id, ci_sys_id, data_source, source_key, target_ci,
                                                        note, requested_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                    (body.link_id, sys_id, ds, key, body.target_ci, body.note, p.audit_id))
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "bekleyen_ayirma", "Bu kaynak kaydı için bekleyen bir ayırma isteği var.") from None
        req_id = cur.fetchone()[0]  # type: ignore[index]
        payload = {"id": req_id, "ci_sys_id": sys_id, "data_source": ds, "source_key": key,
                   "target_ci": body.target_ci, "by": p.audit_id}
        cur.execute("INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload) "
                    "VALUES ('cmdb_ci', %s, 'evren.ci.split.requested.v1', %s)", (sys_id, Jsonb(payload)))
        cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                    "VALUES (%s, 'ci_split', %s, 'allow', %s)", (p.audit_id, f"cmdb_ci:{sys_id}", Jsonb(payload)))
        response = {"id": req_id, "status": "pending", "status_label": SPLIT_STATUS["pending"], "ci_sys_id": sys_id,
                    "data_source": ds, "source_key": key, "target_ci": body.target_ci, "replayed": False,
                    "message": "Ayırma isteği kaydedildi; uzlaştırıcı uyguladığında kayıt "
                               + ("seçilen CI'a" if body.target_ci else "yeni bir CI'a")
                               + " taşınır ve iki CI yeniden uzlaştırılır."}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/ci/{sys_id}/split", digest, 202, response)
    return JSONResponse(response, status_code=202)


@router.get("/ci/{sys_id}/history")
def ci_history(sys_id: str, ctx: Ctx = Depends(context), limit: int = Query(100, ge=1, le=1000)) -> dict[str, Any]:
    if len(sys_id) != _SYSID_LEN:
        raise ApiError(400, "gecersiz_sys_id", "sys_id 32 haneli küçük harf onaltılık olmalı.")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = %s", (sys_id,))
        row = cur.fetchone()
        if row is None:
            raise ApiError(404, "bulunamadi", "CI bulunamadı.")
        grant = ctx.require(row[0], "read")
        fields = ctx.state.metadata.fields_of(row[0])
        cur.execute("""SELECT changed_at, attribute, old_value, new_value, data_source, actor, reason
                         FROM audit.ci_change WHERE ci_sys_id = %s ORDER BY changed_at DESC, id DESC LIMIT %s""",
                    (sys_id, limit))
        items = [{"changed_at": at.isoformat(), "attribute": a, "old": o, "new": n, "source": s, "actor": who,
                  "reason": r} for at, a, o, n, s, who, r in cur.fetchall()
                 if a == "sys_class_name" or grant.can_see(fields.get(a, {}).get("sensitivity", "internal"))]
    return {"items": items}
