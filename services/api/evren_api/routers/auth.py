"""Oturum: Entra ID girişi ve dönüşü, yerel kullanıcı girişi (Entra öncesi kurulumlar, ADR-0083), çıkış.

Roller: Entra uygulama rolleri (``Evren.*`` → IAM rolü) + ``iam.principal_role`` içinde kullanıcıya (oid) veya
gruba atanmış, süresi dolmamış roller. Çereze yalnızca uygulama rolleri ve rol verilmiş gruplar yazılır;
veritabanındaki atamalar her istekte yeniden okunur (ADR-0034). Grup üyeliği yoluyla oluşan görevler ayrılığı (SoD) çatışması oturumu
reddeder (docs/07: "uygulama katmanında denetlenir"). Her giriş kararı ``audit.security_event``'e yazılır.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core import local_accounts
from evren_core.passwords import DUMMY_HASH, hash_password, needs_rehash, password_problems, verify_password

from ..deps import effective_roles, principal_from_request, request_origin, require_csrf
from ..entra import ENTRA_ROLE_MAP, Denied, Unavailable
from ..errors import ApiError
from ..security import Principal

router = APIRouter(tags=["oturum"])


def _security_event(request: Request, principal: str, action: str, decision: str, detail: dict[str, Any]) -> None:
    rid, ip = request_origin(request)
    with request.app.state.pool.connection() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO audit.security_event (principal, action, decision, detail, client_ip, request_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s)", (principal, action, decision, Jsonb(detail), ip or None, rid or None))


def resolve_roles(conn: Any, oid: str, groups: tuple[str, ...], app_roles: tuple[str, ...]) -> tuple[set[str], list[str]]:
    roles = {ENTRA_ROLE_MAP[r] for r in app_roles if r in ENTRA_ROLE_MAP}
    with conn.cursor() as cur:
        cur.execute(
            """SELECT role FROM iam.principal_role
                WHERE (expires_at IS NULL OR expires_at > now())
                  AND ((principal_type = 'user' AND principal_id = %s)
                       OR (principal_type = 'group' AND principal_id = ANY(%s)))""", (oid, list(groups)))
        roles |= {r[0] for r in cur.fetchall()}
        cur.execute("SELECT role_a, role_b, description FROM iam.sod_constraint WHERE role_a = ANY(%s) AND role_b = ANY(%s)",
                    (sorted(roles), sorted(roles)))
        conflicts = [d for _a, _b, d in cur.fetchall()]
    return roles, conflicts


@router.get("/auth/login", include_in_schema=False)
def login(request: Request) -> Response:
    settings = request.app.state.settings
    if settings.auth_mode == "dev":
        return RedirectResponse("/", status_code=303)
    if settings.auth_mode == "local":
        return RedirectResponse("/giris.html", status_code=303)
    url, flow_cookie = request.app.state.entra.begin()
    resp = RedirectResponse(url, status_code=303)
    resp.headers.append("set-cookie", flow_cookie)
    return resp


@router.get("/auth/entra/callback", include_in_schema=False)
def callback(request: Request) -> Response:
    state = request.app.state
    if state.settings.auth_mode != "entra":
        raise ApiError(404, "bulunamadi", "Kaynak bulunamadı.")
    try:
        ident = state.entra.finish(request.url.query, request.headers.get("cookie", ""))
    except Denied as exc:
        _security_event(request, "entra:anonim", "login", "deny", {"reason": str(exc)})
        raise ApiError(403, "giris_reddedildi", "Oturum açılamadı.", [{"neden": str(exc)}]) from None
    except Unavailable as exc:
        raise ApiError(503, "kimlik_saglayici", "Kimlik sağlayıcıya ulaşılamıyor; biraz sonra deneyin.",
                       [{"neden": str(exc)}]) from None
    with state.pool.connection() as conn:
        roles, conflicts = resolve_roles(conn, ident.oid, ident.groups, ident.app_roles)
    who = f"entra:{ident.oid}"
    if conflicts:
        _security_event(request, who, "login", "deny", {"reason": "sod_conflict", "conflicts": conflicts})
        raise ApiError(403, "gorevler_ayriligi", "Rolleriniz görevler ayrılığı kuralıyla çatışıyor; yetki yöneticinize başvurun.",
                       [{"kural": c} for c in conflicts])
    if not roles:
        _security_event(request, who, "login", "deny", {"reason": "role_missing"})
        raise ApiError(403, "rol_yok", "Evren için atanmış bir rolünüz yok.")
    base = frozenset(ENTRA_ROLE_MAP[r] for r in ident.app_roles if r in ENTRA_ROLE_MAP)
    with state.pool.connection() as conn:
        granted = [g for (g,) in conn.execute(
            "SELECT DISTINCT principal_id FROM iam.principal_role WHERE principal_type = 'group' AND principal_id = ANY(%s)",
            (list(ident.groups),)).fetchall()]
    principal = Principal(ident.oid, ident.name, frozenset(roles), "entra", tuple(granted), base)
    _security_event(request, who, "login", "allow", {"roles": sorted(roles)})
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(state.settings.session_cookie, state.sessions.encode(principal), max_age=state.sessions.ttl,
                    httponly=True, secure=True, samesite="strict", path="/")
    resp.delete_cookie("__Host-evren_flow", path="/", secure=True, httponly=True, samesite="lax")
    return resp


@router.post("/auth/logout", include_in_schema=False, dependencies=[Depends(require_csrf)])
def logout(request: Request) -> Response:
    settings = request.app.state.settings
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(settings.session_cookie, path="/", secure=settings.cookie_secure, httponly=True,
                       samesite="strict")
    return resp


# ---------------------------------------------------------------------------------------- yerel giriş (ADR-0083)
class LocalLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=1, max_length=256)
    new_password: str | None = Field(None, max_length=256)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def _local_only(request: Request) -> None:
    if request.app.state.settings.auth_mode != "local":
        raise ApiError(404, "bulunamadi", "Kaynak bulunamadı.")


def _login_limit(request: Request) -> None:
    _rid, ip = request_origin(request)
    decision = request.app.state.limits["login"].take(ip or "bilinmiyor", 1)
    if decision.allowed:
        return
    if decision.first_denial:
        _security_event(request, "local:anonim", "rate_limited", "deny", {"bucket": "login"})
    raise ApiError(429, "cok_fazla_istek", f"Çok fazla giriş denemesi; {decision.retry_after} saniye sonra yeniden deneyin.",
                   headers={"Retry-After": str(decision.retry_after)})


@router.post("/auth/local/login", include_in_schema=False, dependencies=[Depends(require_csrf)])
def local_login(body: LocalLogin, request: Request) -> Response:
    """Yerel kullanıcı girişi. Başarısızlıkta tek genel ileti; art arda hatalı denemede geçici kilit. İlk girişte (ve
    sıfırlamadan sonra) ``new_password`` ile parola değişimi zorunludur; o olmadan 409 ``parola_degisimi_gerekli``."""
    _local_only(request)
    _login_limit(request)
    state = request.app.state
    username = local_accounts.local_username(body.username)
    now = datetime.now(UTC)
    outcome: str
    version = 0
    with state.pool.connection() as conn:
        with conn.transaction(), conn.cursor() as cur:
            acc = local_accounts.load_account(cur, username, lock=True)
            if acc is None:
                verify_password(body.password, DUMMY_HASH)     # aynı maliyet: hesabın varlığı süreden anlaşılmasın
                outcome = "unknown"
            elif not acc.active:
                verify_password(body.password, DUMMY_HASH)
                outcome = "inactive"
            elif acc.locked_until is not None and acc.locked_until > now:
                verify_password(body.password, DUMMY_HASH)
                outcome = "locked"
            elif not verify_password(body.password, acc.password_hash):
                failed = acc.failed_count + 1
                lock = now + timedelta(minutes=local_accounts.LOCK_MINUTES) if failed >= local_accounts.MAX_FAILED else None
                cur.execute("""UPDATE iam.local_account SET failed_count = %s, locked_until = %s, updated_at = now(),
                                      updated_by = 'local:giris' WHERE username = %s""",
                            (0 if lock else failed, lock, username))
                outcome = "locked_now" if lock else "bad_password"
            elif acc.must_change and not body.new_password:
                cur.execute("UPDATE iam.local_account SET failed_count = 0, locked_until = NULL WHERE username = %s",
                            (username,))
                outcome = "must_change"
            else:
                if body.new_password is not None:
                    problems = password_problems(body.new_password, username, acc.display_name)
                    if body.new_password == body.password:
                        problems.append("yeni parola eskisiyle aynı olamaz")
                    if problems:
                        raise ApiError(422, "parola_kurali", "Yeni parola kabul edilmedi: " + "; ".join(problems) + ".",
                                       [{"sorun": p} for p in problems])
                    version = local_accounts.change_password(cur, username, body.new_password, f"local:{username}")
                else:
                    version = acc.session_version
                if body.new_password is None and needs_rehash(acc.password_hash):
                    cur.execute("UPDATE iam.local_account SET password_hash = %s WHERE username = %s",
                                (hash_password(body.password), username))
                cur.execute("""UPDATE iam.local_account SET failed_count = 0, locked_until = NULL, last_login_at = now()
                                WHERE username = %s""", (username,))
                outcome = "ok"
        who = f"local:{username}"
        if outcome == "must_change":
            _security_event(request, who, "login", "deny", {"reason": "password_change_required"})
            raise ApiError(409, "parola_degisimi_gerekli", "İlk girişte (ya da parola sıfırlandıktan sonra) yeni parola "
                                                         "belirlemeniz gerekiyor.")
        if outcome != "ok":
            _security_event(request, who if outcome != "unknown" else "local:anonim", "login", "deny",
                            {"reason": outcome, "username": username[:120]})
            raise ApiError(401, "giris_basarisiz", local_accounts.GENERIC_FAILURE)
        assert acc is not None
        principal = Principal(username, acc.display_name, frozenset(), "local", session_version=version)
        roles, conflicts = effective_roles(conn, principal)
    if conflicts:
        _security_event(request, who, "login", "deny", {"reason": "sod_conflict", "conflicts": conflicts})
        raise ApiError(403, "gorevler_ayriligi", "Rolleriniz görevler ayrılığı kuralıyla çatışıyor; yetki yöneticinize "
                                                 "başvurun.", [{"kural": c} for c in conflicts])
    if not roles:
        _security_event(request, who, "login", "deny", {"reason": "role_missing"})
        raise ApiError(403, "rol_yok", "Evren için atanmış bir rolünüz yok; yetki yöneticinize başvurun.")
    _security_event(request, who, "login", "allow",
                    {"roles": sorted(roles), "password_changed": body.new_password is not None})
    resp = JSONResponse({"ok": True, "name": acc.display_name})
    resp.set_cookie(state.settings.session_cookie, state.sessions.encode(principal),
                    max_age=state.sessions.ttl, httponly=True, secure=state.settings.cookie_secure, samesite="strict",
                    path="/")
    return resp


@router.post("/auth/local/password", include_in_schema=False, dependencies=[Depends(require_csrf)])
def local_password(body: PasswordChange, request: Request) -> Response:
    """Oturumdaki yerel kullanıcının parola değişimi (eski parola zorunlu). Öteki oturumlar düşer; bu oturum yeni
    çerezle sürer."""
    _local_only(request)
    _login_limit(request)
    principal = principal_from_request(request)
    if principal.mode != "local":
        raise ApiError(403, "yerel_hesap_degil", "Parola değişimi yalnız yerel hesaplar içindir.")
    username = principal.id
    with request.app.state.pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        acc = local_accounts.load_account(cur, username, lock=True)
        if acc is None or not acc.active or not verify_password(body.current_password, acc.password_hash):
            ok = False
        else:
            problems = password_problems(body.new_password, username, acc.display_name)
            if body.new_password == body.current_password:
                problems.append("yeni parola eskisiyle aynı olamaz")
            if problems:
                raise ApiError(422, "parola_kurali", "Yeni parola kabul edilmedi: " + "; ".join(problems) + ".",
                               [{"sorun": p} for p in problems])
            version = local_accounts.change_password(cur, username, body.new_password, f"local:{username}")
            ok = True
    _security_event(request, f"local:{username}", "password_change", "allow" if ok else "deny", {})
    if not ok:
        raise ApiError(403, "parola_hatali", "Şu anki parola hatalı.")
    state = request.app.state
    resp = JSONResponse({"ok": True, "message": "Parolanız değişti. Başka cihazlardaki oturumlarınız kapandı."})
    resp.set_cookie(state.settings.session_cookie,
                    state.sessions.encode(Principal(username, principal.name, frozenset(), "local",
                                                    session_version=version)),
                    max_age=state.sessions.ttl, httponly=True, secure=state.settings.cookie_secure, samesite="strict",
                    path="/")
    return resp
