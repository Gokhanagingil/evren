"""Self-service istemcisi (F1-31, S1.5): kurumun self-service uygulamasındaki sunucu talepleri (Hazırlama rolü).

Self-service kurum içi bir uygulamadır; okunabilir arayüzü kurum ortamında doğrulanacak (U10). Bu istemci Evren'in
önerdiği salt okunur sözleşmeyi uygular (docs/04 → Self-service). Uygulama bir veritabanı görünümü sunarsa yalnızca bu
dosyanın taşıma katmanı değişir; eşleme ve kurallar aynı kalır.

* **Kimlik doğrulama:** ``Authorization: Bearer`` (belirteç dosyadan; salt okuma kapsamlı hizmet hesabı).
* **Uç:** ``GET /api/v1/requests?category=server&limit=…[&updated_since=…][&cursor=…]``. Yanıt
  ``{"items": [...], "next_cursor": "…" | null, "total": n}``. İmleç saydamdır; istemci onu yalnızca geri verir.
* **Sayfalama:** ``next_cursor`` boşalana kadar. İlk sayfanın ``total`` değeri sonda denetlenir: daha az kayıt gelmişse
  çekme yarıda kalmış sayılır ve hata verir (çalışma "tamamlanmadı" kapanır, eksik kayıt eskime sayılmaz).
* **Delta:** taleplerin güvenilir ``updated_on`` alanı vardır; ``updated_since`` (UTC, ISO 8601) ile yalnız değişen
  talepler istenir. Tam liste (snapshot) bütün sunucu taleplerini getirir.
* **Kapsam:** kategori sunucu taleplerine sunucu tarafında, tür ve durum eşleme dosyasında süzülür (yalnız onaylanmış
  yeni sunucu talepleri CI'a dönüşür). Kişi verisi olarak yalnızca talep edenin kullanıcı adı alınır (bağlam).
* **Hata:** sunucu gövdesi ve başlıkları iletiye yazılmaz; yalnızca durum kodu.

``SelfServiceSimulator`` aynı alt kümeyi sentetik örnek veriyle yanıtlar (``connectors/self_service/samples``). Gerçek
self-service kabulü yerine geçmez.
"""
from __future__ import annotations

import json
import urllib.parse
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ..http import HttpClient, HttpError, HttpResponse

__all__ = ["SelfServiceClient", "SelfServiceSimulator"]

PATH = "/api/v1/requests"


class SelfServiceClient:
    data_source = "SelfService"

    def __init__(self, http: HttpClient, *, page_size: int = 500, category: str = "server") -> None:
        if not 1 <= page_size <= 1000:
            raise HttpError("Sayfa boyutu 1–1000 olmalı")
        self.http, self.page_size, self.category = http, page_size, category

    def __repr__(self) -> str:
        return f"SelfServiceClient({self.http!r})"

    def fetch(self, mode: Literal["snapshot", "delta"] = "snapshot",
              since: datetime | None = None) -> Iterator[dict[str, Any]]:
        params: dict[str, Any] = {"category": self.category, "limit": self.page_size}
        if mode == "delta" and since is not None:
            params["updated_since"] = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        total: int | None = None
        count = 0
        cursor: str | None = None
        while True:
            doc = self.http.get_json(PATH, **params, cursor=cursor)
            if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
                raise HttpError("Self-service yanıtı beklenen biçimde değil")
            if total is None:
                announced = doc.get("total")
                total = announced if isinstance(announced, int) and not isinstance(announced, bool) else None
            for row in doc["items"]:
                if not isinstance(row, dict) or not row.get("number"):
                    raise HttpError("Self-service talep kaydında numara yok")
                count += 1
                yield row
            nxt = doc.get("next_cursor")
            if nxt in (None, ""):
                break
            if not isinstance(nxt, str) or len(nxt) > 512 or nxt == cursor:
                raise HttpError("Self-service sonraki sayfa imleci geçersiz")
            cursor = nxt
        if total is not None and count < total:
            raise HttpError(f"Self-service çekmesi yarıda kaldı: {count}/{total} talep geldi")


class SelfServiceSimulator:
    """``GET /api/v1/requests`` alt kümesi (``Transport``). Örnek: ``connectors/self_service/samples/requests.json``.

    Belirteçsiz istek 401; yalnızca GET. ``category`` ve ``updated_since`` süzgeci, ``limit`` ve imleç. İmleç sunucunun
    iç biçimidir (burada ``o<n>``). ``fail_on_call``: verilen sıradaki çağrıda 503. ``lose_last_page``: son sayfayı
    boş döndürür ama ``total`` doğru kalır (yarıda kalan çekme sınaması).
    """

    def __init__(self, requests: list[dict[str, Any]], *, fail_on_call: int | None = None,
                 lose_last_page: bool = False) -> None:
        self.requests = sorted(requests, key=lambda r: str(r.get("number")))
        self.fail_on_call, self.lose_last_page = fail_on_call, lose_last_page
        self.calls = 0
        self.queries: list[dict[str, str]] = []

    @classmethod
    def from_dir(cls, directory: str | Path, **kw: Any) -> SelfServiceSimulator:
        doc = json.loads((Path(directory) / "requests.json").read_text(encoding="utf-8"))
        return cls(doc["requests"], **kw)

    @staticmethod
    def _json(status: int, payload: Any) -> HttpResponse:
        return HttpResponse(status, {"content-type": "application/json"}, json.dumps(payload).encode("utf-8"))

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None,
             timeout: float) -> HttpResponse:
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            return HttpResponse(503, {}, b"")
        if not str(headers.get("Authorization", "")).startswith("Bearer "):
            return self._json(401, {"error": "unauthorized", "detail": "gizli ayrıntı"})
        parts = urllib.parse.urlsplit(url)
        if method != "GET":
            return self._json(405, {"error": "method_not_allowed"})
        if parts.path != PATH:
            return self._json(404, {"error": "not_found"})
        q = dict(urllib.parse.parse_qsl(parts.query))
        self.queries.append(q)
        rows = [r for r in self.requests if not q.get("category") or r.get("category") == q["category"]]
        if q.get("updated_since"):
            since = datetime.fromisoformat(q["updated_since"].replace("Z", "+00:00"))
            rows = [r for r in rows if datetime.fromisoformat(str(r["updated_on"]).replace("Z", "+00:00")) >= since]
        limit = int(q.get("limit", "100"))
        start = int(q["cursor"][1:]) if q.get("cursor", "").startswith("o") else 0
        page = rows[start:start + limit]
        more = start + limit < len(rows)
        if self.lose_last_page and not more:
            page = []
        return self._json(200, {"items": page, "next_cursor": f"o{start + limit}" if more else None,
                                "total": len(rows)})
