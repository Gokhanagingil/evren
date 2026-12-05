"""İstek bağlamı: kimlik, veritabanı bağlantısı, izinler ve CSRF denetimi."""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

import psycopg
from fastapi import Depends, Request
from psycopg.types.json import Jsonb

from evren_core.abac import (
    ConditionError,
    UserAttributes,
    compile_search,
    compile_sql,
    evaluate,
    merged,
    normalize,
    values_from_row,
)
from evren_core.encoded_query import QueryError
from evren_core.metadata import metadata_field_resolver

from .authz import SENSITIVITY_RANK, Conditional, Grant
from .errors import ApiError
from .security import Principal

__all__ = ["CUSTOMER_SOD", "Ctx", "context", "context_for", "effective_roles", "require_csrf", "user_attributes_for",
           "user_principal_id"]

_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass
class Ctx:
    request: Request
    conn: psycopg.Connection[Any]
    principal: Principal
    perms: list[dict[str, Any]]
    _user: tuple[bool, dict[str, str] | None] = field(default=(False, None), repr=False)
    _attrs: UserAttributes | None = field(default=None, repr=False)
    _policy_md: Any = field(default=None, repr=False)
    _customer: bool | None = field(default=None, repr=False)

    @property
    def state(self) -> Any:
        return self.request.app.state

    @property
    def policy_md(self) -> Any:
        """Yürürlükteki politika (ADR-0067): dağıtılmış metadata + yayınlanmış politika setleri; istek başına bir kez."""
        if self._policy_md is None:
            from .policy_state import current_metadata  # döngüsel içe aktarmayı önler
            self._policy_md = current_metadata(self)
        return self._policy_md

    def grant(self, resource: str, operation: str) -> Grant:
        return self.state.authorizer.grant(self.perms, resource, operation)

    def require(self, resource: str, operation: str) -> Grant:
        g = self.grant(resource, operation)
        if not g.allowed:
            self.security_event(f"{operation}:{resource}", "deny", resource)
            raise ApiError(403, "yetki_yok", "Bu işlem için yetkiniz yok.", [{"resource": resource, "operation": operation}])
        return g

    # ------------------------------------------------------------------ nitelik koşulları (ABAC; ADR-0054)
    def user_attributes(self) -> UserAttributes:
        """Koşuldaki ``$user.*``: Evren kişi kaydı, departmanı, ServiceNow grup üyelikleri ve oturumdaki Entra
        gruplarının eşlendiği gruplar. Kişi kaydı yoksa nitelikler boştur (koşullu izin verilmez)."""
        if self._attrs is None:
            user = self.sys_user()
            self._attrs = user_attributes_for(self.conn, user["sys_id"] if user else None,
                                              [g for g in self.principal.groups if _GUID.match(str(g).lower())])
        return self._attrs

    def _ci_values(self, sys_id: str) -> tuple[str, dict[str, Any]] | None:
        row = self.conn.execute("SELECT sys_class_name, to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = %s",
                                (sys_id,)).fetchone()
        return (row[0], values_from_row(row[1])) if row else None

    def _types(self, cls: str) -> dict[str, str]:
        return {n: str(f.get("type", "string")) for n, f in self.state.metadata.fields_of(cls).items()}

    def _matched(self, g: Grant, cls: str, values: dict[str, Any],
                 after: dict[str, Any] | None = None) -> list[Conditional]:
        """Kaydın (ve verilirse değişiklikten sonraki hâlinin) sağladığı koşullu izinler. Bozuk koşul izin vermez."""
        types, user, out = self._types(cls), self.user_attributes(), []
        for c in g.conditions:
            try:
                cond = normalize(c.condition)
            except ConditionError:
                continue
            if evaluate(cond, values, types, user) and (after is None or evaluate(cond, after, types, user)):
                out.append(c)
        return out

    def record_grant(self, resource: str, operation: str, sys_id: str, *,
                     changes: dict[str, Any] | None = None) -> Grant:
        """Kayda göre yetki: koşulsuz izin varsa o; yoksa koşullu izinlerden CI'ın sağladıkları. Yazmada
        ``changes`` verilirse koşul değişiklikten sonraki hâlde de sağlanmalıdır (kişi CI'ı yetkisinin dışına
        taşıyamaz). Sağlanan izinlerin en yüksek hassasiyeti ve alanları (biri sınırsızsa sınırsız) döner."""
        g = self.grant(resource, operation)
        if g.allowed or not g.conditional:
            return g
        found = self._ci_values(sys_id)
        if found is None:
            return Grant(False)
        cls, values = found
        matched = self._matched(g, cls, values, merged(values, changes) if changes else None)
        if not matched:
            return Grant(False, conditions=g.conditions)
        top = max((c.max_sensitivity for c in matched), key=lambda s: SENSITIVITY_RANK[s])
        fields = None if any(c.fields is None for c in matched) else frozenset().union(*(c.fields or set()
                                                                                          for c in matched))
        return Grant(True, top, fields=fields)

    def require_record(self, resource: str, operation: str, sys_id: str, *,
                       changes: dict[str, Any] | None = None) -> Grant:
        g = self.record_grant(resource, operation, sys_id, changes=changes)
        if not g.allowed:
            why = "condition_after" if changes and self.record_grant(resource, operation, sys_id).allowed else (
                "condition" if g.conditions else "role")
            self.security_event(f"{operation}:{resource}", "deny", f"cmdb_ci:{sys_id}", {"reason": why})
            msg = {"condition_after": "Değişiklikten sonra CI, yetkinizin koşulunun dışında kalır.",
                   "condition": "Bu CI, yetkinizin koşulunu sağlamıyor."}.get(why, "Bu işlem için yetkiniz yok.")
            raise ApiError(403, "yetki_yok", msg, [{"resource": resource, "operation": operation}])
        return g

    def readable_cis(self, ids: Any) -> set[str]:
        """Verilen CI'lardan okunabilenler (sınıf izni ya da koşulu sağlayan kayıt). İlişki, bağımlı ve başvuru
        adlarını göstermeden önce kullanılır: koşullu okuyan kişi koşul dışındaki komşunun adını görmez."""
        wanted = sorted({i for i in ids if isinstance(i, str) and i})
        if not wanted:
            return set()
        if not self.grant("cmdb_ci", "read").conditional and not any(
                self.grant(c, "read").conditional for c in self.state.metadata.hierarchy.descendants("cmdb_ci")):
            rows = self.conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                                     (wanted,)).fetchall()
            return {sid for sid, c in rows if self.grant(c, "read").allowed}
        out: set[str] = set()
        rows = self.conn.execute(
            "SELECT sys_id, sys_class_name, to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = ANY(%s::bpchar[])",
            (wanted,)).fetchall()
        for sid, cls, doc in rows:
            g = self.grant(cls, "read")
            if g.allowed or (g.conditional and self._matched(g, cls, values_from_row(doc))):
                out.add(sid)
        return out

    def shared_infra(self, ids: Any) -> dict[str, dict[str, Any]]:
        """Müşteri personeline paylaşılan altyapı (T1.5, ADR-0102): okuyamadığı komşulardan sağlayıcının CI'ları
        (şirketi dolu ve müşteri değil, ``ref.customer_of`` boş) yalnız adı, sınıfı ve operasyonel durumuyla. Başka
        müşterinin CI'ı ve şirketi boş CI (kime ait olduğu bilinmez) gizli kalır. Müşteri dışındaki oturumda boştur.
        Çağıran yalnız okuyabildiği bir CI'ın komşularını verir; ayrıntı, liste ve arama paylaşılan CI'ı göstermez."""
        wanted = sorted({i for i in ids if isinstance(i, str) and i})
        if not wanted or not self.customer:
            return {}
        rows = self.conn.execute(
            """SELECT c.sys_id, c.name, c.sys_class_name, c.operational_status
                 FROM cmdb.cmdb_ci c JOIN ref.core_company k ON k.sys_id = c.company
                WHERE c.sys_id = ANY(%s::bpchar[]) AND ref.customer_of(c.company::text) IS NULL""",
            (wanted,)).fetchall()
        pres = self.state.presenter
        return {sid: {"name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls),
                      "operational_status": pres.display("operational_status", status, {})}
                for sid, name, cls, status in rows}

    def _read_plan(self, resource: str) -> tuple[list[str], list[tuple[list[str], list[Conditional]]]] | None:
        """Okuma planı: koşulsuz okunan alt sınıflar ve koşullu okunan sınıf grupları (aynı koşul kümesi). Kaynak ve
        bütün alt sınıfları koşulsuz okunuyorsa ``None``; hiç okuma yoksa 403. SQL süzgeci (``read_filter``) ve arama
        dizini süzgeci (``search_filter``) aynı planı derler."""
        g = self.grant(resource, "read")
        if not g.allowed and not g.conditional:
            self.require(resource, "read")
        md = self.state.metadata
        classes = sorted(md.hierarchy.descendants(resource) | {resource}) if resource in md.hierarchy else [resource]
        if g.allowed and all(self.grant(c, "read").allowed for c in classes):
            return None  # bütün alt sınıflar koşulsuz okunur: süzgeç yok
        plain: list[str] = []
        groups: dict[tuple[int, ...], list[str]] = {}
        conds: list[Conditional] = []
        for cls in classes:
            cg = self.grant(cls, "read")
            if cg.allowed:
                plain.append(cls)
            elif cg.conditional:
                key = []
                for c in cg.conditions:
                    if c not in conds:
                        conds.append(c)
                    key.append(conds.index(c))
                groups.setdefault(tuple(sorted(key)), []).append(cls)
        return plain, [(members, [conds[i] for i in key]) for key, members in groups.items()]

    def read_filter(self, resource: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
        """Liste ve sorgular için okuma süzgeci (sınıf ve koşul birlikte): kaynak ve bütün alt sınıfları koşulsuz
        okunuyorsa ``None``. Yoksa: koşulsuz okunan alt sınıflar olduğu gibi, koşullu okunan sınıflar koşulların
        VEYA'sıyla, reddedilen alt sınıflar hiç (parametreli SQL; alanlar sözlükten, ``metadata_field_resolver``).
        Hiç okuma yoksa 403. (S1.7'de bulundu: kök sınıf okunurken alt sınıfta ``deny`` listede uygulanmıyordu.)"""
        plan = self._read_plan(resource)
        if plan is None:
            return None
        plain, groups = plan
        md = self.state.metadata
        user = self.user_attributes()
        parts: list[str] = []
        params: list[Any] = []
        if plain:
            parts.append(f"{alias}.sys_class_name = ANY(%s)")
            params.append(plain)
        for members, conds in groups:
            usable = []
            for c in conds:
                base = c.resource if c.resource in md.hierarchy else "cmdb_ci"
                try:
                    usable.append(compile_sql(normalize(c.condition), metadata_field_resolver(md, base, alias), user))
                except (ConditionError, QueryError):
                    continue  # bozuk koşul izin vermez
            if not usable:
                continue
            parts.append(f"({alias}.sys_class_name = ANY(%s) AND (" + " OR ".join(u[0] for u in usable) + "))")
            params.append(members)
            for u in usable:
                params += u[1]
        return ("(" + " OR ".join(parts) + ")" if parts else "false"), params

    def search_filter(self, resource: str = "cmdb_ci") -> dict[str, Any] | None:
        """Okuma süzgecinin arama dizini karşılığı (T1.5, ADR-0102): ``read_filter`` ile aynı plan, koşullar
        ``abac.compile_search`` ile. Koşulsuz okumada her şey; bir koşul dizinde tutulmayan (ya da gizli hassasiyetteki)
        bir alana bakıyorsa ``None``: arama fazlasını getirip kayıt kayıt süzer. Bozuk koşul SQL'deki gibi izin vermez."""
        from evren_core.search import FILTERABLE, hidden_fields

        plan = self._read_plan(resource)
        if plan is None:
            return {"match_all": {}}
        plain, groups = plan
        md = self.state.metadata
        user = self.user_attributes()
        hidden = hidden_fields(md)
        parts: list[dict[str, Any]] = []
        if plain:
            parts.append({"terms": {"sys_class_name": plain}})
        for members, conds in groups:
            usable = []
            for c in conds:
                base = c.resource if c.resource in md.hierarchy else "cmdb_ci"
                resolve = metadata_field_resolver(md, base, "ci")

                def field_type(name: str, resolve: Any = resolve) -> str | None:
                    if name not in FILTERABLE or name in hidden:
                        return None
                    ref = resolve(name)
                    if name != "sys_class_name" and ref.sql != f'ci."{name}"':
                        return None  # sınıf özniteliği: dizinde yok
                    return "string" if ref.type == "sys_class_name" else ref.type
                try:
                    q = compile_search(normalize(c.condition), field_type, user)
                except (ConditionError, QueryError):
                    continue  # bozuk koşul izin vermez
                if q is None:
                    return None
                usable.append(q)
            if usable:
                parts.append({"bool": {"filter": [{"terms": {"sys_class_name": members}}],
                                       "should": usable, "minimum_should_match": 1}})
        return {"bool": {"should": parts, "minimum_should_match": 1}} if parts else {
            "bool": {"must_not": [{"match_all": {}}]}}

    def listing_grant(self, resource: str, alias: str = "ci") -> tuple[Grant, tuple[str, list[Any]] | None]:
        """Liste/sorgu için alan görünürlüğü ve satır süzgeci. Koşullu okumada görünür alanlar koşullu izinlerin en
        düşük hassasiyetiyle sınırlanır (her satır en dar izinle gösterilir)."""
        g = self.grant(resource, "read")
        filt = self.read_filter(resource, alias)
        if g.allowed:
            return g, filt
        low = min((c.max_sensitivity for c in g.conditions), key=lambda s: SENSITIVITY_RANK[s])
        return Grant(True, low), filt

    @property
    def customer(self) -> bool:
        """Oturum müşteri personeli mi (müşteri rolü; T1.4, ADR-0102)? Kurum içi paylaşımlar ona gösterilmez."""
        if self._customer is None:
            self._customer = is_customer(self.conn, self.principal.roles)
        return self._customer

    def sys_user(self) -> dict[str, str] | None:
        """Oturumdaki kişinin etkin ``ref.sys_user`` kaydı (sahiplik onayı, ADR-0027). Entra oturumunda yalnızca
        değişmez nesne kimliğiyle (``entra_oid``) eşlenir; değişebilen UPN/e-posta yetki kararında kullanılmaz.
        Geliştirme oturumunda kullanıcı adıyla. Eşlenemezse ``None``."""
        if self._user[0]:
            return self._user[1]
        p = self.principal
        if p.mode == "entra":
            row = self.conn.execute(
                "SELECT sys_id, user_name, name FROM ref.sys_user WHERE active AND entra_oid = %s::uuid",
                (p.id,)).fetchone() if _GUID.match(p.id.lower()) else None
        else:
            row = self.conn.execute(
                "SELECT sys_id, user_name, name FROM ref.sys_user WHERE active AND lower(user_name) = lower(%s)",
                (p.id,)).fetchone()
        user = {"sys_id": row[0], "user_name": row[1], "name": row[2] or row[1]} if row else None
        self._user = (True, user)
        return user

    def security_event(self, action: str, decision: str, resource: str | None = None,
                       detail: dict[str, Any] | None = None) -> None:
        """Güvenlik olayını yazar. İstek bir veritabanı işleminin içindeyse (ör. ret ardından ApiError ile geri
        alınacak işlem) olay ayrı bir bağlantıyla yazılır; böylece ret kaydı geri alınmaz."""
        rid, ip = request_origin(self.request)
        params = (self.principal.audit_id, action, resource, decision, Jsonb(detail or {}), ip or None, rid or None)
        query = ("INSERT INTO audit.security_event (principal, action, resource, decision, detail, client_ip, request_id) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)")
        if self.conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
            self.conn.execute(query, params)
            return
        with self.state.pool.connection() as other:
            other.execute(query, params)


def user_attributes_for(conn: psycopg.Connection[Any], user_sys_id: str | None,
                        entra_groups: list[str] | tuple[str, ...] = ()) -> UserAttributes:
    """Kişinin koşul nitelikleri: departman, etkin grup üyelikleri (ServiceNow) ve Entra gruplarının eşlendiği gruplar.
    Panelde koşul provası da bunu kullanır (aynı anlam)."""
    groups: set[str] = set()
    dept = None
    if user_sys_id:
        row = conn.execute("SELECT department FROM ref.sys_user WHERE sys_id = %s", (user_sys_id,)).fetchone()
        dept = row[0] if row else None
        groups |= {r[0] for r in conn.execute(
            """SELECT m."group" FROM ref.sys_user_grmember m JOIN ref.sys_user_group g ON g.sys_id = m."group"
                WHERE m."user" = %s AND g.active""", (user_sys_id,)).fetchall()}
    if entra_groups:
        groups |= {r[0] for r in conn.execute(
            "SELECT sys_id FROM ref.sys_user_group WHERE active AND entra_group_id = ANY(%s::uuid[])",
            (list(entra_groups),)).fetchall()}
    # Müşteri personelinin şirketi (T1.4, ADR-0102): kişinin şirketi müşteri bayraklıysa kanonik kayıt ve takma adları.
    # Şirket dizinden gelir (ADR-0101); müşteri değilse ya da yoksa liste boştur, şirket koşulu sağlanmaz.
    company: tuple[str, ...] = ()
    if user_sys_id:
        company = tuple(sorted(str(r[0]) for r in conn.execute(
            """SELECT k.sys_id FROM ref.sys_user u
                 JOIN ref.core_company k ON coalesce(k.canonical, k.sys_id)::text = ref.customer_of(u.company::text)
                WHERE u.sys_id = %s""", (user_sys_id,)).fetchall()))
    return UserAttributes(user_sys_id, tuple(sorted(groups)), dept, company)


SAFE_METHODS = ("GET", "HEAD")


def field_visible(ctx: Ctx, cls: str, field_name: str) -> bool:
    """Alan bu sınıfta çağırana görünür mü (hassasiyet sınırı)? Koşullu okumada koşullu izinlerin en genişi."""
    sens = str((ctx.state.metadata.fields_of(cls).get(field_name) or {}).get("sensitivity", "internal"))
    g = ctx.grant(cls, "read")
    if g.allowed:
        return g.can_see(sens)
    top = max((c.max_sensitivity for c in g.conditions), key=lambda s: SENSITIVITY_RANK[s], default=None)
    return top is not None and SENSITIVITY_RANK.get(sens, 3) <= SENSITIVITY_RANK[top]


#: Kapı reddinin denetim izine bir kez yazıldığı (istemci, kapı) çiftleri; süreç belleğinde, sınırlı
_GATE_DENIALS: set[tuple[str, str]] = set()
_GATE_DENIALS_MAX = 1000


def _deny_gate(request: Request, ident: Any, gate: str) -> None:
    """Belirteç geçerli ama istemci uygulaması bu kapıya bağlı bir tüketici değil (ADR-0097): 403. Her (istemci,
    kapı) çiftinin ilk reddi denetim izine yazılır; aynı istemcinin tekrarı izi şişirmez."""
    from evren_core.gates import GATES

    key = (ident.client or "-", gate)
    if key not in _GATE_DENIALS and len(_GATE_DENIALS) < _GATE_DENIALS_MAX:
        _GATE_DENIALS.add(key)
        rid, ip = request_origin(request)
        with request.app.state.pool.connection() as conn:
            conn.execute("""INSERT INTO audit.security_event (principal, action, resource, decision, detail, client_ip,
                                                                request_id)
                            VALUES (%s, 'gate_denied', %s, 'deny', %s, %s, %s)""",
                         (f"entra:{ident.oid}", gate, Jsonb({"gate": gate, "client": ident.client or None,
                                                             "path": request.url.path[:200]}),
                          ip or None, rid or None))
    raise ApiError(403, "kapi_kapali", f"{GATES[gate].label} kapısı bu istemci uygulamasına açık değil: kapı yalnız "
                                       "adıyla kaydedilmiş tüketicilere açılır (ADR-0097). Kayıt için Evren "
                                       "yöneticisine başvurun.")


def bearer_principal(request: Request, *, purpose: str, gate: str) -> Principal:
    """Makine ve kullanıcı adına çalışan istemciler: Entra erişim belirteci (``Authorization: Bearer``); geliştirme
    kurulumunda geliştirme kimliği. Roller belirtecin uygulama rolleridir; veritabanı atamaları ``context_for`` içinde
    eklenir. MCP, ServiceNow uyumlu Table API ve ``/api/v1`` okumaları ortak kullanır (ADR-0043, ADR-0044, ADR-0064).
    Belirteçle gelen istek ``request.state.bearer`` ile işaretlenir: istek sınırı bu istemcilere uygulanır.

    ``gate``: girilen entegrasyon kapısı (``rest``, ``table_api``, ``mcp``). Belirtecin istemci uygulaması (``azp``)
    tüketici kaydında bu kapıya bağlı değilse 403 ``kapi_kapali`` (ADR-0097); kayıt yoksa kapılar kapalıdır."""
    from .entra import ENTRA_ROLE_MAP, Denied, Unavailable

    settings = request.app.state.settings
    if settings.auth_mode == "dev":
        roles = frozenset(settings.dev_roles)
        return Principal(settings.dev_user, settings.dev_name, roles, "dev", base_roles=roles)
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer ") or request.app.state.entra is None:
        raise ApiError(401, "belirtec_gerekli", f"{purpose} için Entra erişim belirteci (Authorization: Bearer) gerekir.")
    try:
        ident = request.app.state.entra.verify_access(auth[7:].strip())
    except Denied:
        raise ApiError(401, "belirtec_gecersiz", "Erişim belirteci geçersiz veya süresi dolmuş.") from None
    except Unavailable:
        raise ApiError(503, "kimlik_saglayici", "Kimlik sağlayıcının imza anahtarlarına şu an ulaşılamıyor.") from None
    if request.app.state.settings.consumers.allowed(ident.client, gate) is None:
        _deny_gate(request, ident, gate)
    request.state.bearer = True
    base = frozenset(ENTRA_ROLE_MAP[r] for r in ident.app_roles if r in ENTRA_ROLE_MAP)
    return Principal(ident.oid, ident.name, base, "entra", ident.groups, base)


def principal_from_request(request: Request) -> Principal:
    """Oturum çerezi; taşıyıcı belirteçle yalnız okuma (GET). Belirteçli istemci (self-service, raporlama) REST'i
    okuyabilir ama yazamaz: yazma insan oturumu ve CSRF başlığı ister (ADR-0064)."""
    settings = request.app.state.settings
    if settings.auth_mode == "dev":
        roles = frozenset(settings.dev_roles)
        return Principal(settings.dev_user, settings.dev_name, roles, "dev", base_roles=roles)
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        if request.method not in SAFE_METHODS:
            raise ApiError(403, "belirtecle_yazma_yok", "Erişim belirteciyle yalnız okuma yapılır; değişiklik "
                                                        "oturum açmış bir kişiyle yapılır.")
        return bearer_principal(request, purpose="REST API okuması", gate="rest")
    principal = request.app.state.sessions.decode(request.cookies.get(settings.session_cookie))
    if principal is None:
        raise ApiError(401, "oturum_gerekli", "Oturum açmanız gerekiyor.")
    return principal


def user_principal_id(principal: Principal) -> str:
    """``iam.principal_role`` içindeki kişi kimliği: Entra'da nesne kimliği (oid), geliştirmede kullanıcı adı."""
    return principal.id.lower()


#: Görevler ayrılığı: müşteri personeli rolü ile kurum personeli rolü aynı kişide (T1.4, ADR-0102)
CUSTOMER_SOD = "Müşteri rolü kurum personeli rolleriyle aynı kişide birleşemez"


def effective_roles(conn: psycopg.Connection[Any], principal: Principal) -> tuple[frozenset[str], list[str]]:
    """Kimlik sağlayıcının rolleri + veritabanındaki süresi dolmamış atamalar (kişiye ve gruplarına). Her istekte
    okunur: geri alınan veya süresi dolan rol hemen düşer. Gruplar: Entra'da oturumdaki rol verilmiş gruplar,
    geliştirmede ve yerel girişte kişinin ``ref.sys_user_grmember`` üyelikleri (Entra grup kimliği bağlı gruplar).
    ServiceNow'dan alınan üyelik rol vermez (C1.9d, ADR-0091): rol veren üyelik kimlik sağlayıcıdan ya da Evren'den
    gelir; ServiceNow yöneticisi bir kişiyi gruba ekleyerek Evren yetkisi veremez.
    Dönüş: (roller, görevler ayrılığı çatışmaları)."""
    groups = list(principal.groups)
    with conn.cursor() as cur:
        if principal.mode in ("dev", "local"):
            cur.execute("""SELECT g.entra_group_id::text FROM ref.sys_user u
                             JOIN ref.sys_user_grmember m ON m."user" = u.sys_id AND m.source <> 'servicenow'
                             JOIN ref.sys_user_group g ON g.sys_id = m."group"
                            WHERE lower(u.user_name) = lower(%s) AND g.entra_group_id IS NOT NULL AND g.active""",
                        (principal.id,))
            groups += [r[0] for r in cur.fetchall()]
        cur.execute("""SELECT role FROM iam.principal_role
                        WHERE (expires_at IS NULL OR expires_at > now())
                          AND ((principal_type = 'user' AND principal_id = %s)
                               OR (principal_type = 'group' AND principal_id = ANY(%s)))""",
                    (user_principal_id(principal), groups))
        roles = set(principal.base_roles) | {r[0] for r in cur.fetchall()}
        # Kimlik sağlayıcının rolleri kendi aralarında girişte denetlendi (Entra) veya yapılandırmadır (geliştirme);
        # burada veritabanı atamasının yol açtığı çatışmalar aranır
        cur.execute("SELECT role_a, role_b, description FROM iam.sod_constraint WHERE role_a = ANY(%s) AND role_b = ANY(%s)",
                    (sorted(roles), sorted(roles)))
        conflicts = [d for a, b, d in cur.fetchall() if not {a, b} <= principal.base_roles]
        # Müşteri rolü kurum personeli rolleriyle birleşemez (T1.4, ADR-0102): kaynağı ne olursa olsun (kimlik
        # sağlayıcı, kişiye ya da gruba atama); rol çiftiyle değil rolün işaretiyle, sonradan eklenen roller de kapsanır
        if roles:
            cur.execute("SELECT bool_or(customer), bool_or(NOT customer) FROM iam.role WHERE name = ANY(%s)",
                        (sorted(roles),))
            has_customer, has_staff = cur.fetchone() or (False, False)  # type: ignore[misc]
            if has_customer and has_staff:
                conflicts.append(CUSTOMER_SOD)
    return frozenset(roles), conflicts


def request_origin(request: Request) -> tuple[str, str]:
    """(istek kimliği, kaynak IP) — denetim izi için; IP geçersizse boş (ör. test istemcisi)."""
    rid = getattr(request.state, "request_id", "") or ""
    host = request.client.host if request.client else ""
    try:
        ip = str(ipaddress.ip_address(host))
    except ValueError:
        ip = ""
    return rid, ip


def context(request: Request) -> Iterator[Ctx]:
    yield from context_for(request, principal_from_request(request))


def enforce_limit(request: Request, principal: Principal, bucket: str, cost: int = 1, scope: str = "") -> None:
    """İstek sınırı (ADR-0064): kova doluysa 429 ve ``Retry-After``. ``cost``: istekte harcanan jeton (ör. denetlenen
    değer sayısı). ``scope``: kimliğin altında ayrı kova (ör. MCP araç adı, R1.3). Her aşımın ilk reddi denetim izine
    yazılır (her reddedilen istek değil)."""
    limiter = getattr(request.app.state, "limits", {}).get(bucket)
    if limiter is None:
        return
    decision = limiter.take(f"{principal.audit_id}\x1f{scope}" if scope else principal.audit_id, cost)
    if decision.allowed:
        return
    request.app.state.metrics.rate_limited(bucket)
    if decision.first_denial:
        rid, ip = request_origin(request)
        with request.app.state.pool.connection() as conn:
            conn.execute("""INSERT INTO audit.security_event (principal, action, resource, decision, detail, client_ip,
                                                                request_id)
                            VALUES (%s, 'rate_limited', %s, 'deny', %s, %s, %s)""",
                         (principal.audit_id, f"{bucket}:{scope}" if scope else bucket,
                          Jsonb({"bucket": bucket, "path": request.url.path[:200], **({"scope": scope} if scope else {})}),
                          ip or None, rid or None))
    wait = decision.retry_after
    raise ApiError(429, "cok_fazla_istek", f"Çok fazla istek; {wait} saniye sonra yeniden deneyin.",
                   [f"İstek sınırı aşıldı; {wait} saniye sonra yeniden deneyin."], headers={"Retry-After": str(wait)})


def ensure_local_session(conn: psycopg.Connection[Any], principal: Principal) -> None:
    """Yerel hesabın oturumu hâlâ geçerli mi (ADR-0083): hesap kapalıysa, parola değişimi bekliyorsa ya da oturum
    sürümü tutmuyorsa (parola değişti, sıfırlandı, giriş kapatılıp açıldı) oturum düşer. Her istekte okunur."""
    row = conn.execute("SELECT active, must_change, session_version FROM iam.local_account WHERE username = %s",
                       (principal.id,)).fetchone()
    if row is None or not row[0] or row[1] or row[2] != principal.session_version:
        raise ApiError(401, "oturum_gerekli", "Oturumunuz sona erdi; yeniden giriş yapın.")


def context_for(request: Request, principal: Principal) -> Iterator[Ctx]:
    """Kimliği bilinen istek için bağlam (oturum çerezi veya taşıyıcı belirteç): etkin roller, izinler. Belirteçle
    gelen istemciye istek sınırı uygulanır (ADR-0064)."""
    if getattr(request.state, "bearer", False):
        enforce_limit(request, principal, "bearer")
    rid, ip = request_origin(request)
    with request.app.state.pool.connection() as conn:
        # Bu bağlantıdaki her denetim olayına istek kimliği ve kaynak IP işlenir (tetikleyici); bağlantı havuza
        # dönerken temizlenir (db.make_pool, reset).
        conn.execute("SELECT set_config('evren.request_id', %s, false), set_config('evren.client_ip', %s, false)",
                     (rid, ip))
        if principal.mode == "local":
            ensure_local_session(conn, principal)
        roles, conflicts = effective_roles(conn, principal)
        if conflicts:
            raise ApiError(403, "gorevler_ayriligi", "Rolleriniz görevler ayrılığı kuralıyla çatışıyor; yetki "
                                                     "yöneticinize başvurun.", [{"kural": c} for c in conflicts])
        principal = replace(principal, roles=roles)
        customer_gate(conn, roles, request)
        perms = request.app.state.authorizer.permissions(conn, principal.roles)
        yield Ctx(request, conn, principal, perms)


#: Müşteri personelinin (müşteri rolü) erişebildiği uçlar (T1.4, ADR-0102): izin listesi. Listede olmayan her uç —
#: sonradan eklenenler dahil — müşteri rolüne kapalıdır; kurum içi bilgi (belgeler, politikalar, kaynaklar, kural,
#: kuyruk, yönetim, denetim) sızmaz. Açık uçlar satır süzgecini uygular (yalıtım testi her GET ucunu tarar).
CUSTOMER_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((m, re.compile(p)) for m, p in (
    ("GET", r"/api/v1/me"),
    ("GET", r"/api/v1/meta/classes"),
    ("GET", r"/api/v1/ci"),
    ("GET", r"/api/v1/ci/(columns|customers|export)"),
    ("GET", r"/api/v1/ci/[0-9a-f]{32}"),
    ("GET", r"/api/v1/ci/[0-9a-f]{32}/(graph|impact)"),  # T1.5: paylaşılan altyapı sınırlı görünür
    ("GET", r"/api/v1/search"),
    ("GET", r"/api/v1/cmdb/overview"),
    ("GET", r"/api/v1/notifications(/count)?"),
    ("POST", r"/api/v1/notifications/read(-all)?"),
    ("GET", r"/api/v1/list-views"),
    ("POST", r"/api/v1/list-views"),
    ("PATCH", r"/api/v1/list-views/[0-9a-f]{32}"),
    ("DELETE", r"/api/v1/list-views/[0-9a-f]{32}"),
    ("GET", r"/api/now(/v2)?/table/[a-z0-9_]+(/[0-9a-f]{32})?"),
))


def is_customer(conn: psycopg.Connection[Any], roles: frozenset[str] | set[str]) -> bool:
    """Rollerden biri müşteri rolü mü (``iam.role.customer``)?"""
    if not roles:
        return False
    row = conn.execute("SELECT bool_or(customer) FROM iam.role WHERE name = ANY(%s)", (sorted(roles),)).fetchone()
    return bool(row and row[0])


def customer_gate(conn: psycopg.Connection[Any], roles: frozenset[str], request: Request) -> None:
    """Müşteri rolü yalnız izin listesindeki uçlara erişir (T1.4, ADR-0102)."""
    if not is_customer(conn, roles):
        return
    path, method = request.url.path.rstrip("/") or "/", request.method
    method = "GET" if method == "HEAD" else method
    if any(m == method and pat.fullmatch(path) for m, pat in CUSTOMER_PATHS):
        return
    raise ApiError(403, "musteri_kapsami_disi", "Bu işlem müşteri personeline açık değil.")


def module_gate(module_id: str) -> Callable[..., None]:
    """Devredilen modülün ucu (O1, ADR-0095, ADR-0096): modül donmuşsa 410 ``devredildi``. Kimlik önce doğrulanır
    (oturumsuz istek 401 alır, modülün durumunu öğrenmez)."""
    from evren_core.handover import MODULES, message

    module = MODULES[module_id]

    def gate(request: Request, ctx: Ctx = Depends(context)) -> None:
        if request.app.state.settings.handover.frozen(module_id):
            raise ApiError(410, "devredildi", message(module))
    return gate


def require_csrf(request: Request) -> None:
    """Durum değiştiren isteklerde özel başlık + aynı köken (Origin varsa)."""
    if request.headers.get("x-evren-request") != "1":
        raise ApiError(403, "csrf", "İstek doğrulama başlığı eksik.")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
        raise ApiError(403, "csrf", "İstek başka bir kökenden geldi.")
