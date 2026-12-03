"""Microsoft Entra ID dizin istemcisi (M1.4, F1-42, ADR-0101): kişi, grup ve grup üyeliği (Dizin rolü).

* **Kimlik doğrulama:** Entra istemci kimliği akışı (client credentials), Defender istemcisiyle aynı. Kapsam
  ``https://graph.microsoft.com/.default``; uygulama izni yalnız okuma (``User.Read.All``, ``GroupMember.Read.All``).
  İstemci sırrı dosyadan okunur; belirteç bellekte tutulur, günlüğe ve kayda yazılmaz; 401'de bir kez yenilenir.
* **Uçlar (Microsoft Graph v1.0):**
  - ``GET /v1.0/users?$select=id,userPrincipalName,displayName,mail,accountEnabled,companyName&$top=…``
  - ``GET /v1.0/groups?$select=id,displayName,mail,securityEnabled&$filter=securityEnabled eq true&$top=…``
  - ``GET /v1.0/groups/{id}/members/microsoft.graph.user?$select=id&$top=…``
* **Sayfalama:** ``@odata.nextLink`` yalnız aynı şema ve ana bilgisayardaysa izlenir (belirteç başka sunucuya gitmez).
* **Kişisel veri en az:** telefon, adres, unvan, yönetici gibi alanlar istenmez. ``companyName`` müşteri personelinin
  şirketidir (müşteri ayrımı, T1); Evren şirket kaydına adla çözer.
* **Kayıtlar:** ``_table`` ``sys_user``, ``sys_user_group`` ya da ``sys_user_grmember``; anahtar ``key`` alanında
  (kişi ve grupta nesne kimliği, üyelikte ``grup:kişi``). Uzlaştırıcı dizin kaydını mevcut satıra bağlar (ADR-0101).

``EntraSimulator`` belirteç ucunu ve Graph alt kümesini örnek veriyle yanıtlar.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from ..http import HttpClient, HttpError, HttpResponse

__all__ = ["DEFAULT_SCOPE", "EntraClient", "EntraSimulator"]

DEFAULT_SCOPE = "https://graph.microsoft.com/.default"
USER_SELECT = "id,userPrincipalName,displayName,mail,accountEnabled,companyName"
GROUP_SELECT = "id,displayName,mail,securityEnabled"
_TENANT = re.compile(r"^[0-9a-fA-F-]{36}$|^[a-z0-9.-]+\.onmicrosoft\.com$")
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class EntraClient:
    data_source = "EntraID"

    def __init__(self, http: HttpClient, login: HttpClient, *, tenant: str, client_id: str, client_secret: str,
                 scope: str = DEFAULT_SCOPE, page_size: int = 999) -> None:
        if not _TENANT.match(tenant):
            raise HttpError("Entra kiracı kimliği geçersiz (GUID veya <ad>.onmicrosoft.com)")
        if not 1 <= page_size <= 999:
            raise HttpError("Sayfa boyutu 1–999 olmalı (Graph sınırı)")
        self.http, self.login = http, login
        self._tenant, self._client_id, self._secret, self._scope = tenant, client_id, client_secret, scope
        self.page_size = page_size
        self.token_requests = 0

    def __repr__(self) -> str:
        return f"EntraClient({self.http!r})"

    def _authenticate(self) -> None:
        self.token_requests += 1
        doc = self.login.post_form(f"/{self._tenant}/oauth2/v2.0/token", {
            "grant_type": "client_credentials", "client_id": self._client_id, "client_secret": self._secret,
            "scope": self._scope})
        token = doc.get("access_token") if isinstance(doc, dict) else None
        if not isinstance(token, str) or not token:
            raise HttpError("Entra belirteç yanıtında erişim belirteci yok")
        self.http.extra_headers["Authorization"] = f"Bearer {token}"

    def _get(self, path: str) -> dict[str, Any]:
        if "Authorization" not in self.http.extra_headers:
            self._authenticate()
        for attempt in (1, 2):
            try:
                doc = self.http.request("GET", path).json()
            except HttpError as exc:
                if exc.status == 401 and attempt == 1:  # belirteç süresi doldu: bir kez yenile
                    self._authenticate()
                    continue
                raise
            if not isinstance(doc, dict) or not isinstance(doc.get("value"), list):
                raise HttpError("Graph yanıtı beklenen biçimde değil")
            return doc
        raise HttpError("Entra kimlik doğrulaması başarısız")  # pragma: no cover

    def _next_path(self, link: Any) -> str:
        """``@odata.nextLink`` yalnız Graph ile aynı şema/ana bilgisayarda izlenir; yol + sorgu döner."""
        if not isinstance(link, str):
            raise HttpError("Graph sonraki sayfa bağlantısı geçersiz")
        nxt, base = urllib.parse.urlsplit(link), urllib.parse.urlsplit(self.http.base_url)
        if (nxt.scheme, nxt.netloc.lower()) != (base.scheme, base.netloc.lower()) or not nxt.path.startswith("/v1.0/"):
            raise HttpError("Graph sonraki sayfa bağlantısı başka bir adrese gidiyor; izlenmedi")
        return nxt.path + ("?" + nxt.query if nxt.query else "")

    def _pages(self, path: str) -> Iterator[dict[str, Any]]:
        next_path: str | None = path
        while next_path:
            doc = self._get(next_path)
            yield from (r for r in doc["value"] if isinstance(r, dict))
            link = doc.get("@odata.nextLink")
            next_path = self._next_path(link) if link else None

    def fetch(self, mode: Literal["snapshot", "delta"] = "snapshot",
              since: datetime | None = None) -> Iterator[dict[str, Any]]:
        """Kişiler, güvenlik grupları ve her grubun kişi üyeleri. Dizin her çalışmada tam liste verir (delta yok):
        görülmeyen kişi ve grup pasifleşir, görülmeyen üyelik kalkar."""
        top = self.page_size
        for u in self._pages(f"/v1.0/users?$select={USER_SELECT}&$top={top}"):
            oid = str(u.get("id") or "")
            if not _GUID.match(oid):
                continue
            yield {"_table": "sys_user", "key": oid.lower(), "entra_oid": oid.lower(),
                   "user_name": u.get("userPrincipalName"), "name": u.get("displayName"), "email": u.get("mail"),
                   "active": u.get("accountEnabled"), "company_name": u.get("companyName")}
        groups = []
        flt = urllib.parse.quote("securityEnabled eq true")
        for g in self._pages(f"/v1.0/groups?$select={GROUP_SELECT}&$filter={flt}&$top={top}"):
            gid = str(g.get("id") or "")
            if not _GUID.match(gid):
                continue
            groups.append(gid.lower())
            yield {"_table": "sys_user_group", "key": gid.lower(), "entra_group_id": gid.lower(),
                   "name": g.get("displayName"), "email": g.get("mail"), "active": True}
        for gid in groups:
            for m in self._pages(f"/v1.0/groups/{gid}/members/microsoft.graph.user?$select=id&$top={top}"):
                uid = str(m.get("id") or "")
                if _GUID.match(uid):
                    yield {"_table": "sys_user_grmember", "key": f"{gid}:{uid.lower()}", "entra_group_id": gid,
                           "entra_oid": uid.lower()}


# ---------------------------------------------------------------------------------------------------- simülatör
class EntraSimulator:
    """Belirteç ucu ve Graph alt kümesi (``Transport``). Örnek veri ``connectors/entra/samples/directory.json``:
    ``{"users": [...], "groups": [...], "members": {grup_id: [kişi_id, ...]}}``. Sayfa boyutu ``$top`` ile; sonraki
    sayfa ``@odata.nextLink``. Belirteçsiz istek 401."""

    TOKEN = "sim-entra-token"  # noqa: S105  # nosec B105 - simülatörün sahte belirteci, sır değil

    def __init__(self, data: dict[str, Any], *, base_url: str = "https://graph.microsoft.com") -> None:
        self.data, self.base_url = data, base_url.rstrip("/")
        self.calls: list[str] = []

    @classmethod
    def from_dir(cls, path: Path) -> EntraSimulator:
        return cls(json.loads((path / "directory.json").read_text(encoding="utf-8")))

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None,
             timeout: float) -> HttpResponse:
        parts = urllib.parse.urlsplit(url)
        self.calls.append(f"{method} {parts.path}")
        if parts.path.endswith("/oauth2/v2.0/token"):
            form = urllib.parse.parse_qs((body or b"").decode())
            if form.get("grant_type") != ["client_credentials"] or not form.get("client_secret"):
                return HttpResponse(400, {}, b'{"error":"invalid_request"}')
            return HttpResponse(200, {}, json.dumps({"access_token": self.TOKEN, "expires_in": 3600}).encode())
        if headers.get("Authorization") != f"Bearer {self.TOKEN}":
            return HttpResponse(401, {}, b'{"error":{"code":"InvalidAuthenticationToken"}}')
        query = urllib.parse.parse_qs(parts.query)
        top = int((query.get("$top") or ["999"])[0])
        skip = int((query.get("$skiptoken") or ["0"])[0])
        path = parts.path
        if path == "/v1.0/users":
            rows = self.data.get("users", [])
        elif path == "/v1.0/groups":
            rows = [g for g in self.data.get("groups", []) if g.get("securityEnabled", True)]
        else:
            m = re.match(r"^/v1\.0/groups/([0-9a-f-]{36})/members/microsoft\.graph\.user$", path)
            if not m:
                return HttpResponse(404, {}, b'{"error":{"code":"Request_ResourceNotFound"}}')
            rows = [{"id": uid} for uid in self.data.get("members", {}).get(m.group(1), [])]
        page = rows[skip:skip + top]
        doc: dict[str, Any] = {"value": page}
        if skip + top < len(rows):
            q = dict(query)
            q["$skiptoken"] = [str(skip + top)]
            doc["@odata.nextLink"] = f"{self.base_url}{path}?{urllib.parse.urlencode(q, doseq=True)}"
        return HttpResponse(200, {}, json.dumps(doc).encode())
