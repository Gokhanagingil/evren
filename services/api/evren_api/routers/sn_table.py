"""ServiceNow uyumlu Table API — okuma (U9.3a, F2-05, ADR-0044).

ServiceNow'dan CMDB okuyan entegrasyonlar (raporlama, otomasyon, CI seçiciler, GRC Platformu) yalnızca adres ve kimlik
değiştirerek Evren'i okuyabilir:

* ``GET /api/now/table/{tablo}``: ``sysparm_query`` (encoded query; ``evren_core.encoded_query`` ile güvenli SQL),
  ``sysparm_fields``, ``sysparm_limit`` (varsayılan ve en çok 10000), ``sysparm_offset``,
  ``sysparm_display_value`` (``false``/``true``/``all``), ``sysparm_exclude_reference_link``. Sonuçsuz sorgu 200
  ve boş dizi döner (ServiceNow v2 davranışı; ``/api/now/v2/`` yolu da aynıdır).
  Üst sınıf tablosu alt sınıfların kayıtlarını da döner (ServiceNow tablo kalıtımı); alanlar istenen tablonunkilerdir.
* ``GET /api/now/table/{tablo}/{sys_id}``.
* Tablolar: CMDB sınıfları (``cmdb_ci`` soyağacı), ``cmdb_rel_ci``, ``cmdb_rel_type`` ve referans tabloları
  (``sys_user``, ``sys_user_group``, ``cmn_location``…); referans bağlantıları böylece boşa düşmez.

Yanıt ServiceNow biçimindedir: ``{"result": …}``; değerler metin (boş değer ``""``), zaman UTC
``YYYY-MM-DD hh:mm:ss``, referans ``{"link", "value"}``; ``X-Total-Count`` ve ``Link`` (first/prev/next/last)
başlıkları; hata ``{"error": {"message", "detail"}, "status": "failure"}``.

Görünen değer (A1.5, ADR-0061; GRC Platformu'nun CMDB senkronu ``all`` ister): referansın görünen değeri hedef
kaydın adıdır (CI, kişi, grup, konum, şirket, ilişki türü), seçim alanınınki etiketi (``label``), sınıfınki sınıf
etiketidir. Zaman ve sayı değerle aynıdır (UTC). ``true``: yalnız görünen değer (referansta ``{"link",
"display_value"}``); ``all``: ``{"display_value", "value"}`` (+ ``link``). Okunamayan CI'ın adı görünmez (boş).

Dot-walk (tek düzey): ``sysparm_query`` ve ``sysparm_fields`` içinde referans alanından ilişki türü ve referans
tablolarının sütunlarına (ör. ``type.name``, ``owned_by.user_name``, ``support_group.manager``). CI'a dot-walk
yoktur: CI'ın görünürlüğü sınıf ve koşulla süzülür, alt sorgu bu süzgeci taşıyamaz.

Yalnız doğrulanmış veri (A1.7, ADR-0063; Evren eki, ServiceNow'da yoktur): CI tablolarında
``sysparm_evren_min_trust=verified`` (yalnız doğrulanmış) veya ``single`` (doğrulanmış ve tek kaynaktan) istenirse
güven düzeyi yetmeyen alanların değeri boş (``""``) döner; satır gizlenmez. Boşaltılan değer sayısı
``X-Evren-Trust-Masked`` başlığındadır. Sistem alanları (``sys_*``) ve Evren'in türettiği alanlar süzülmez.

Hesaplanan yaşam sonu sütunları (C1.7, ADR-0088; Evren eki): CI tablolarında ``sysparm_fields`` içinde
``evren_os_end_of_support`` (işletim sisteminin) ve ``evren_end_of_support`` (CI'ın kendi ürününün: yazılım ya da donanım
modeli) istenirse yaşam sonu kataloğundaki geçerli destek bitişi (``YYYY-MM-DD``; eşlenmeyen CI'da ``""``) döner. Salt
okunurdur, sorguda kullanılamaz; yalnız açıkça istenince hesaplanır (alan listesi verilmeyen istekte yoktur). GRC
Platformu'nun yaşam sonu kuralları (``u_os_end_of_support``, ``u_end_of_support`` eşlemesi) bunlara bağlanır.

Güvenlik:

* Okuma izni tabloya göre; reddedilen alt sınıfın kayıtları üst tablo sorgusunda da yoktur.
* Hassasiyet sınırını aşan alan yanıtta yoktur ve **sorguda da kullanılamaz** (görünmeyen değer süzgeçle sezdirilemez).
* İlişki, iki ucu da okunabilen CI'lar arasındaysa görünür. Kişi e-postası yalnızca gizli düzeyi görebilene.
* ``javascript:`` değerleri reddedilir; alan adları yalnızca sözlükten çözülür (dot-walk'ta hedef sütun da).
  Görme yetkisi olmayan alan dot-walk ile de okunamaz ve süzgeçte kullanılamaz (ör. kişi e-postası).
* Kimlik: oturum veya (Entra'da) taşıyıcı belirteç. Yazma yoktur (IRE uyumlu yazma ayrı adım).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from evren_core.encoded_query import FieldRef, QueryError, compile_sql, parse
from evren_core.lifecycle import SUPPORT_END_FIELDS, support_end_sql
from evren_core.metadata import metadata_field_resolver
from evren_core.reference import REFERENCE_TABLES
from evren_core.trust import MIN_LEVELS

from ..deps import Ctx, bearer_principal, context_for, principal_from_request
from ..errors import ApiError
from ..trust_view import mask_untrusted

router = APIRouter(prefix="/api/now", tags=["servicenow-uyumlu"])

MAX_LIMIT = 10_000  # ServiceNow'un varsayılanı; sayfalamayan eski betik veriyi sessizce eksik almasın
_HEX = frozenset("0123456789abcdef")
# alan → (SQL ifadesi, sözlük tipi, referans tablosu)
Field = tuple[str, str, str | None]
_CI_SYSTEM = ("sys_id", "sys_class_name", "sys_created_on", "sys_updated_on", "sys_created_by", "sys_updated_by",
              "sys_mod_count")
_REL_FIELDS: dict[str, Field] = {
    "sys_id": ("r.sys_id", "string", None), "parent": ("r.parent", "reference", "cmdb_ci"),
    "child": ("r.child", "reference", "cmdb_ci"), "type": ("r.type", "reference", "cmdb_rel_type"),
    "sys_created_on": ("r.sys_created_on", "glide_date_time", None),
    "sys_updated_on": ("r.sys_updated_on", "glide_date_time", None),
    "sys_mod_count": ("r.sys_mod_count", "integer", None)}
_REL_TYPE_FIELDS: dict[str, Field] = {
    "sys_id": ("t.sys_id", "string", None), "name": ("t.name", "string", None),
    "parent_descriptor": ("t.parent_descriptor", "string", None),
    "child_descriptor": ("t.child_descriptor", "string", None)}
# Lisans hakkı (Z1.6b, ADR-0071): ServiceNow Software Entitlement [alm_license] adlarıyla; Evren uzantıları
# (product, supplier, contract) GRC Platformu kodlarıdır. Okuma lisans izniyle (Lisans yöneticisi, Denetçi, Konfigürasyon
# yöneticisi); GRC Platformu'nun tedarikçi sayfası hakları buradan okur.
_LICENSE_FIELDS: dict[str, Field] = {
    "sys_id": ("l.sys_id", "string", None), "number": ("l.number", "string", None),
    "display_name": ("l.display_name", "string", None), "product": ("l.product", "string", None),
    "license_metric": ("l.license_metric", "string", None), "license_type": ("l.license_type", "string", None),
    "purchased_rights": ("l.purchased_rights", "integer", None),
    "start_date": ("l.start_date", "glide_date_time", None), "end_date": ("l.end_date", "glide_date_time", None),
    "supplier": ("l.supplier", "string", None), "contract": ("l.contract", "string", None),
    "po_number": ("l.po_number", "string", None), "state": ("l.state", "string", None),
    "sys_created_on": ("l.created_at", "glide_date_time", None),
    "sys_created_by": ("l.created_by", "string", None),
    "sys_updated_on": ("coalesce(l.updated_at, l.created_at)", "glide_date_time", None)}
# referans tablolarında sys_id sütunlarının gösterdiği tablo (ServiceNow sözlüğü)
_REF_TARGETS = {("sys_user", "department"): "cmn_department", ("sys_user", "company"): "core_company",
                ("sys_user_group", "manager"): "sys_user",
                ("cmn_location", "parent"): "cmn_location", ("cmn_department", "company"): "core_company",
                ("cmn_cost_center", "manager"): "sys_user", ("cmn_cost_center", "parent"): "cmn_cost_center",
                ("cmdb_model", "manufacturer"): "core_company", ("core_company", "parent"): "core_company"}
_REF_TYPES = {"text": "string", "bool": "boolean", "datetime": "glide_date_time", "choice": "choice",
              "sysid": "reference"}
_CONFIDENTIAL = {("sys_user", "email")}  # kişisel veri: yalnızca gizli düzeyi görebilene (KVKK, en az veri)
# referans tablosunun görünen değer sütunu (ServiceNow sözlüğündeki "display" alanı); verilmeyen tabloda ``name``
_DISPLAY_COLUMN = {"cmdb_model": "COALESCE(d.display_name, d.name)"}
DISPLAY_MODES = ("false", "true", "all")


def _err(status: int, message: str, detail: str) -> ApiError:
    """``/api/now/`` altındaki hata ServiceNow biçimine çevrilir (``errors.py``): ileti + ayrıntı."""
    return ApiError(status, "servicenow_uyumlu", message, [detail])


def sn_context(request: Request) -> Iterator[Ctx]:
    """Oturum çerezi veya taşıyıcı belirteç: makine entegrasyonları ServiceNow'daki gibi ``Authorization`` başlığıyla
    gelir. Çerezle gelen istek yalnızca okur (GET); başka kökenin okuması tarayıcının aynı köken kuralıyla engellenir."""
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        principal = bearer_principal(request, purpose="ServiceNow uyumlu API", gate="table_api")
    else:
        principal = principal_from_request(request)
    yield from context_for(request, principal)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        v = value if value.tzinfo else value.replace(tzinfo=UTC)
        return v.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


class _Plan:
    """İstenen tablonun planı: görülebilir alanlar, kaynak, temel süzgeç (yetki), sıralama anahtarı."""

    def __init__(self, ctx: Ctx, table: str) -> None:
        self.md = md = ctx.state.metadata
        self.base_sql, self.base_params = "TRUE", []
        self.fields: dict[str, Field]
        self.labels: dict[str, dict[str, str]] = {}  # alan → değer → görünen değer (seçim etiketi, sınıf etiketi)
        self.confidential = False                    # kişi e-postası (dot-walk hedefinde de)
        if table in ("cmdb_rel_ci", "cmdb_rel_type"):
            self._need(ctx, "cmdb_rel_ci")
            if table == "cmdb_rel_type":
                self.fields, self.source, self.key = dict(_REL_TYPE_FIELDS), "cmdb.cmdb_rel_type t", "t.sys_id"
                return
            readable = self._readable(ctx, "cmdb_ci")
            self.fields, self.source, self.key = dict(_REL_FIELDS), "cmdb.cmdb_rel_ci r", "r.sys_id"
            # İki uç da okunabilmeli: sınıf izni ve koşullu okumada koşul (ADR-0054)
            ends: list[str] = []
            self.base_params = []
            for alias, col in (("p", "parent"), ("q", "child")):
                extra = ctx.read_filter("cmdb_ci", alias) if ctx.grant("cmdb_ci", "read").conditional else None
                cond = f"{alias}.sys_id = r.{col} AND {alias}.sys_class_name = ANY(%s)"
                if extra:
                    cond += " AND " + extra[0]  # alanlar sözlükten, değerler parametre
                ends.append(f"EXISTS (SELECT 1 FROM cmdb.cmdb_ci {alias} WHERE {cond})")  # noqa: S608
                self.base_params += [readable, *(extra[1] if extra else [])]
            self.base_sql = " AND ".join(ends)
            return
        if table == "alm_license":
            self._need(ctx, "license")
            self.fields, self.source, self.key = dict(_LICENSE_FIELDS), "sam.alm_license l", "l.sys_id"
            return
        if table in REFERENCE_TABLES:
            ref = REFERENCE_TABLES[table]
            # Referans araması ile aynı izin (/api/v1/ref) ya da tabloya özel okuma izni: Talep eden rolü seçim
            # listesi için yalnız maliyet merkezini, destek grubunu ve konumu okur, CMDB'nin tamamını değil (ADR-0064)
            own = ctx.grant(table, "read")
            grant = own if own.allowed else self._need(ctx, "cmdb_ci")
            self.confidential = grant.can_see("confidential")
            self.source, self.key = f'ref."{ref.db_table}" x', "x.sys_id"
            self.fields = {"sys_id": ("x.sys_id", "string", None)}
            for col, ctype in ref.columns.items():
                if (table, col) in _CONFIDENTIAL and not grant.can_see("confidential"):
                    continue
                target = _REF_TARGETS.get((table, col))
                self.fields[col] = (f'x."{col}"', _REF_TYPES[ctype] if target or ctype != "sysid" else "string", target)
            self.fields["sys_updated_on"] = ("x.sys_updated_on", "glide_date_time", None)
            return
        if table not in md.hierarchy or "cmdb_ci" not in md.hierarchy.ancestors(table):
            raise _err(400, f"Invalid table {table}",
                          "Okunabilen tablolar: CMDB sınıfları, cmdb_rel_ci, cmdb_rel_type, referans tabloları ve alm_license.")
        # Koşullu okumada satırlar koşulla süzülür, alanlar koşullu izinlerin en dar hassasiyetiyle (ADR-0054)
        row_filter = None
        if ctx.grant(table, "read").conditional:
            grant, row_filter = ctx.listing_grant(table, "c")
        else:
            grant = self._need(ctx, table)
        resolve = metadata_field_resolver(md, table, "c")
        self.confidential = grant.can_see("confidential")
        self.fields = {}
        for name in _CI_SYSTEM:
            ref_ = resolve(name)
            self.fields[name] = (ref_.sql, ref_.type, None)
        self.labels["sys_class_name"] = {c["name"]: c.get("label") or c["name"] for c in md.classes}
        for name, fdef in md.fields_of(table).items():
            if grant.can_see(fdef.get("sensitivity", "internal")):
                ref_ = resolve(name)
                target = fdef.get("reference") if fdef["type"] == "reference" else None
                self.fields[name] = (ref_.sql, ref_.type, target)
                if fdef.get("choice") and (ch := md.choice_list(fdef["_table"], name)):
                    self.labels[name] = {str(v["value"]): v.get("label") or str(v["value"]) for v in ch["values"]}
        self.source, self.key = "cmdb.cmdb_ci c", "c.sys_id"
        self.base_sql, self.base_params = "c.sys_class_name = ANY(%s)", [self._readable(ctx, table)]
        if row_filter is not None:
            self.base_sql += " AND " + row_filter[0]
            self.base_params += row_filter[1]

    @staticmethod
    def _need(ctx: Ctx, resource: str) -> Any:
        grant = ctx.grant(resource, "read")
        if not grant.allowed:
            ctx.security_event(f"read:{resource}", "deny", resource, {"api": "sn_table"})
            raise _err(403, "User Not Authorized", "Bu tabloyu okuma yetkiniz yok.")
        return grant

    def _readable(self, ctx: Ctx, table: str) -> list[str]:
        """Tablo ve alt sınıfları; okuması reddedilen alt sınıf (``deny``) çıkarılır."""
        return sorted(c for c in self.md.hierarchy.descendants(table) | {table}
                      if ctx.grant(c, "read").allowed or ctx.grant(c, "read").conditional)

    def resolver(self, name: str) -> FieldRef:
        f = self.walk(name) if "." in name else self.fields.get(name)
        if f is None:
            raise QueryError(f"'{name}' alanı yok veya görme yetkiniz yok")
        return FieldRef(f[0], f[1])

    def walk(self, name: str) -> Field:
        """Tek düzey dot-walk: referans alanından ilişki türünün veya referans tablosunun sütununa. Hedef sütun da
        sabit sözlükten çözülür; görme yetkisi olmayan sütun yok sayılmaz, reddedilir. Sonuç ``self.fields``'a girer
        (aynı istekte alan listesi ve sıralama da kullanır)."""
        if name in self.fields:
            return self.fields[name]
        head, _, tail = name.partition(".")
        if "." in tail:
            raise QueryError(f"Dot-walk yalnızca bir düzey: {name}")
        f = self.fields.get(head)
        if f is None or f[1] != "reference" or not f[2]:
            raise QueryError(f"'{head}' referans alanı yok veya görme yetkiniz yok")
        target = f[2]
        if target == "cmdb_rel_type":
            cols = {k: (v[1], v[2]) for k, v in _REL_TYPE_FIELDS.items()}
            source = "cmdb.cmdb_rel_type"
        elif target in REFERENCE_TABLES:
            ref = REFERENCE_TABLES[target]
            cols = {"sys_id": ("string", None), "sys_updated_on": ("glide_date_time", None)}
            for col, ctype in ref.columns.items():
                if (target, col) in _CONFIDENTIAL and not self.confidential:
                    continue
                to = _REF_TARGETS.get((target, col))
                cols[col] = (_REF_TYPES[ctype] if to or ctype != "sysid" else "string", to)
            source = f'ref."{ref.db_table}"'
        else:
            raise QueryError(f"CI'a dot-walk desteklenmez ({name}); CI'ı kendi tablosundan sorgulayın")
        if tail not in cols:
            raise QueryError(f"'{name}' alanı yok veya görme yetkiniz yok")
        ftype, to = cols[tail]
        # tablo ve sütun adı sabit sözlükten; kullanıcı girdisi SQL'e yalnız parametreyle girer
        field: Field = (f'(SELECT w."{tail}" FROM {source} w WHERE w.sys_id = {f[0]})', ftype, to)  # noqa: S608  # nosec B608
        self.fields[name] = field
        return field

    def descendants(self, cls: str) -> set[str]:
        if cls not in self.md.hierarchy:
            raise QueryError(f"Bilinmeyen sınıf: {cls}")
        return self.md.hierarchy.descendants(cls)

    def pick(self, raw: str | None) -> list[str]:
        if not raw:
            return list(self.fields)
        wanted = [f.strip() for f in raw.split(",") if f.strip()]
        for f in wanted:
            if "." in f and f not in self.fields:
                try:
                    self.walk(f)
                except QueryError:
                    continue  # ServiceNow gibi: çözülemeyen alan atlanır
        chosen = list(dict.fromkeys(f for f in wanted if f in self.fields))  # ServiceNow gibi: bilinmeyen alan atlanır
        return chosen or ["sys_id"]

    def select(self, ctx: Ctx, request: Request, *, where: str, params: list[Any], order: str, fields: list[str],
               limit: int, offset: int, plain: bool, display: str = "false") -> tuple[list[dict[str, Any]], int]:
        cols = ", ".join(f'{self.fields[f][0]} AS "{f}"' for f in fields)
        order_sql = f"{order}, {self.key}" if order else self.key
        # alan ifadeleri ve kaynak sözlükten/sabitten; kullanıcı değerleri yalnızca parametre
        query = (f"SELECT {cols}, count(*) OVER () FROM {self.source} WHERE ({self.base_sql}) "  # noqa: S608  # nosec B608
                 f"AND ({where}) ORDER BY {order_sql} LIMIT %s OFFSET %s")
        rows = ctx.conn.execute(query, (*self.base_params, *params, limit, offset)).fetchall()
        base = str(request.base_url).rstrip("/")
        names = self._display_names(ctx, fields, rows) if display != "false" else {}
        out = []
        for row in rows:
            rec: dict[str, Any] = {}
            for i, f in enumerate(fields):
                _sql, ftype, target = self.fields[f]
                value = _text(row[i])
                is_ref = ftype == "reference" and bool(target) and value != ""
                if display == "false":
                    rec[f] = {"link": f"{base}/api/now/table/{target}/{value}", "value": value} \
                        if is_ref and not plain else value
                    continue
                shown = names.get((target or "", value), "") if is_ref else self.labels.get(f, {}).get(value, value)
                item: dict[str, Any] = {"display_value": shown, "value": value} if display == "all" else \
                    {"display_value": shown}
                if is_ref and not plain:
                    item["link"] = f"{base}/api/now/table/{target}/{value}"
                rec[f] = item if display == "all" or (is_ref and not plain) else shown
            out.append(rec)
        return out, int(rows[0][-1]) if rows else 0

    def _display_names(self, ctx: Ctx, fields: list[str], rows: list[Any]) -> dict[tuple[str, str], str]:
        """Sayfadaki referansların görünen değerleri, hedef tablo başına tek sorguyla. CI adı yalnızca okunabilen
        CI'da (sınıf ve koşul süzgeci); okunamayanın adı boş kalır (varlığı ve adı sezdirilmez)."""
        wanted: dict[str, set[str]] = {}
        for i, f in enumerate(fields):
            _sql, ftype, target = self.fields[f]
            if ftype == "reference" and target:
                wanted.setdefault(target, set()).update(str(r[i]) for r in rows if r[i] not in (None, ""))
        names: dict[tuple[str, str], str] = {}
        for target, ids in wanted.items():
            if not ids:
                continue
            ids_list = sorted(ids)
            if target == "cmdb_rel_type":
                q, params = "SELECT d.sys_id, d.name FROM cmdb.cmdb_rel_type d WHERE d.sys_id = ANY(%s)", [ids_list]
            elif target in REFERENCE_TABLES:
                col = _DISPLAY_COLUMN.get(target, "d.name")
                q = f'SELECT d.sys_id, {col} FROM ref."{REFERENCE_TABLES[target].db_table}" d WHERE d.sys_id = ANY(%s)'  # noqa: S608  # nosec B608 - sabit sözlük
                params = [ids_list]
            elif target in self.md.hierarchy:
                if not (ctx.grant("cmdb_ci", "read").allowed or ctx.grant("cmdb_ci", "read").conditional):
                    continue
                try:
                    filt = ctx.read_filter("cmdb_ci", "d")
                except ApiError:
                    continue
                q = "SELECT d.sys_id, d.name FROM cmdb.cmdb_ci d WHERE d.sys_id = ANY(%s)"
                params = [ids_list]
                if filt is not None:
                    q += " AND " + filt[0]  # alanlar sözlükten, değerler parametre (ADR-0054)
                    params += filt[1]
            else:
                continue
            for sid, name in ctx.conn.execute(q, params).fetchall():
                names[(target, str(sid))] = _text(name)
        return names


def _links(request: Request, *, offset: int, limit: int, total: int) -> str:
    base = str(request.base_url).rstrip("/") + request.url.path
    params = dict(request.query_params)

    def link(off: int, rel: str) -> str:
        return f'<{base}?{urlencode({**params, "sysparm_offset": str(off), "sysparm_limit": str(limit)})}>;rel="{rel}"'

    last = max(0, (total - 1) // limit * limit)
    parts = [link(0, "first")]
    if offset > 0:
        parts.append(link(max(0, offset - limit), "prev"))
    if offset + limit < total:
        parts.append(link(offset + limit, "next"))
    parts.append(link(last, "last"))
    return ",".join(parts)


def _display_value(value: str) -> str:
    mode = value.lower()
    if mode not in DISPLAY_MODES:
        raise _err(400, "sysparm_display_value geçersiz", "Değerler: false, true, all.")
    return mode


@router.get("/table/{table}")
@router.get("/v2/table/{table}", include_in_schema=False)
def table_list(table: str, request: Request, ctx: Ctx = Depends(sn_context),
               sysparm_query: str | None = Query(None, max_length=8000),
               sysparm_fields: str | None = Query(None, max_length=4000),
               sysparm_limit: int = Query(MAX_LIMIT, ge=1, le=MAX_LIMIT),
               sysparm_offset: int = Query(0, ge=0, le=10_000_000),
               sysparm_display_value: str = Query("false", max_length=10),
               sysparm_exclude_reference_link: bool = Query(False),
               sysparm_evren_min_trust: str | None = Query(None, max_length=10)) -> JSONResponse:
    display = _display_value(sysparm_display_value)
    plan = _Plan(ctx, table)
    fields = plan.pick(sysparm_fields)
    computed = _computed(plan, sysparm_fields)
    if computed and fields == ["sys_id"] and not _named(sysparm_fields, "sys_id"):
        fields = []  # yalnız hesaplanan sütun istendi: sys_id yalnız eşleme için sorgulanır
    query_fields = _with_sys_id(_trust_fields(plan, fields, sysparm_evren_min_trust), computed)
    try:
        where, params, order = compile_sql(parse(sysparm_query), plan.resolver, plan.descendants)
    except QueryError as exc:
        raise _err(400, "Geçersiz sorgu", str(exc)) from None
    rows, total = plan.select(ctx, request, where=where, params=params, order=order, fields=query_fields,
                              limit=sysparm_limit, offset=sysparm_offset, plain=sysparm_exclude_reference_link,
                              display=display)
    headers = {"X-Total-Count": str(total),
               "Link": _links(request, offset=sysparm_offset, limit=sysparm_limit, total=total)}
    if sysparm_evren_min_trust:
        headers["X-Evren-Trust-Masked"] = str(_apply_trust(ctx, rows, fields, query_fields, sysparm_evren_min_trust))
    _fill_computed(ctx, rows, computed, display, keep_sys_id="sys_id" in fields)
    return JSONResponse({"result": rows}, headers=headers)


def _named(raw: str | None, name: str) -> bool:
    return bool(raw) and name in {f.strip() for f in raw.split(",")}


def _computed(plan: _Plan, raw: str | None) -> list[str]:
    """İstenen hesaplanan yaşam sonu sütunları (yalnız CI tablolarında ve açıkça adı verilince)."""
    if not raw or plan.key != "c.sys_id":
        return []
    return [f for f in dict.fromkeys(x.strip() for x in raw.split(",")) if f in SUPPORT_END_FIELDS]


def _with_sys_id(fields: list[str], computed: list[str]) -> list[str]:
    return fields if not computed or "sys_id" in fields else [*fields, "sys_id"]


def _fill_computed(ctx: Ctx, rows: list[dict[str, Any]], computed: list[str], display: str, *,
                   keep_sys_id: bool) -> None:
    """Hesaplanan sütunları sayfanın CI'ları için tek sorguyla doldurur (yürürlükteki yaşam sonu kataloğuyla)."""
    if not computed:
        return
    ids = [(r["sys_id"]["value"] if isinstance(r.get("sys_id"), dict) else r.get("sys_id")) for r in rows]
    found: dict[str, tuple[Any, ...]] = {}
    if ids:
        md = ctx.policy_md
        exprs, params = [], []
        for f in computed:
            sql, p = support_end_sql(md, md.lifecycle_policy, f)
            exprs.append(sql)
            params += p
        cur = ctx.conn.execute(f"SELECT c.sys_id, {', '.join(exprs)} FROM cmdb.cmdb_ci c "  # noqa: S608  # nosec B608
                               "WHERE c.sys_id = ANY(%s)", [*params, ids])  # ifadeler sözlükten, değerler parametre
        found = {str(r[0]): tuple(r[1:]) for r in cur.fetchall()}
    for r, sid in zip(rows, ids, strict=True):
        values = found.get(str(sid), (None,) * len(computed))
        for f, v in zip(computed, values, strict=True):
            text = _text(v)
            r[f] = text if display == "false" else ({"display_value": text, "value": text} if display == "all"
                                                    else text)
        if not keep_sys_id:
            r.pop("sys_id", None)


def _trust_fields(plan: _Plan, fields: list[str], minimum: str | None) -> list[str]:
    """Güven süzgeci (A1.7, ADR-0063) yalnız CI tablolarında; CI kimliği için ``sys_id`` sorguya eklenir."""
    if minimum is None:
        return fields
    if minimum not in MIN_LEVELS:
        raise _err(400, "Geçersiz güven düzeyi", f"sysparm_evren_min_trust: {', '.join(MIN_LEVELS)}")
    if plan.key != "c.sys_id":
        raise _err(400, "Güven süzgeci yok", "sysparm_evren_min_trust yalnız CI tablolarında kullanılır.")
    return fields if "sys_id" in fields else [*fields, "sys_id"]


def _apply_trust(ctx: Ctx, rows: list[dict[str, Any]], fields: list[str], query_fields: list[str],
                 minimum: str) -> int:
    masked = mask_untrusted(ctx, rows, fields, minimum)
    if "sys_id" not in fields and "sys_id" in query_fields:
        for r in rows:
            r.pop("sys_id", None)
    return masked


@router.get("/table/{table}/{sys_id}")
@router.get("/v2/table/{table}/{sys_id}", include_in_schema=False)
def table_get(table: str, sys_id: str, request: Request, ctx: Ctx = Depends(sn_context),
              sysparm_fields: str | None = Query(None, max_length=4000),
              sysparm_display_value: str = Query("false", max_length=10),
              sysparm_exclude_reference_link: bool = Query(False),
              sysparm_evren_min_trust: str | None = Query(None, max_length=10)) -> JSONResponse:
    display = _display_value(sysparm_display_value)
    plan = _Plan(ctx, table)
    fields = plan.pick(sysparm_fields)
    computed = _computed(plan, sysparm_fields)
    if computed and fields == ["sys_id"] and not _named(sysparm_fields, "sys_id"):
        fields = []
    query_fields = _with_sys_id(_trust_fields(plan, fields, sysparm_evren_min_trust), computed)
    rows: list[dict[str, Any]] = []
    if len(sys_id) == 32 and set(sys_id) <= _HEX:
        rows, _ = plan.select(ctx, request, where=f"{plan.key} = %s", params=[sys_id], order="",
                              fields=query_fields, limit=1, offset=0,
                              plain=sysparm_exclude_reference_link, display=display)
    if not rows:
        raise _err(404, "No Record found", "Kayıt yok veya erişim kuralı okumayı kısıtlıyor.")
    headers = {}
    if sysparm_evren_min_trust:
        headers["X-Evren-Trust-Masked"] = str(_apply_trust(ctx, rows, fields, query_fields, sysparm_evren_min_trust))
    _fill_computed(ctx, rows, computed, display, keep_sys_id="sys_id" in fields)
    return JSONResponse({"result": rows[0]}, headers=headers)
