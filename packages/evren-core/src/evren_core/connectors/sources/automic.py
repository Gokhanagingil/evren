"""Automic Automation (eski adıyla UC4; kurumda "Atomic") istemcisi (F1-31, S1.5b): otomasyon işlerinin geçmişi.

Otomasyon rolündedir (hazırlama türü, CI özniteliği yazmaz). İş geçmişi onaylı değişiklik kanıtıdır (ADR-0053):
kaynak artırma gibi bir işin gerçekleşen penceresi, bağlı olduğu onaylı talep (self-service) ile birlikte yetkisiz
değişiklik tespitine girer.

* **Uç:** AE REST API, ``GET {temel}/executions`` (temel adres istemci numarasını içerir:
  ``https://awi.kurum.local:8088/ae/api/v1/100``). Süzgeçler: ``name`` (iş akışı adı kalıbı, ör. ``VM_*``),
  ``time_frame_from`` (ISO 8601 UTC), ``include_deactivated=true`` (biten işler), ``max_results``.
* **Sayfalama:** yanıt ``{"data": [...], "hasmore": bool}``; sonuçlar etkinleştirme zamanı ve çalışma numarasına göre
  azalan sıradadır. Sonraki sayfa son çalışma numarasıyla (``start_at_run_id``) istenir; tekrar gelen numara atlanır,
  ilerlemeyen sayfa hata verir (sonsuz döngü yok).
* **Değişkenler:** hedef makine ve talep numarası işin değişkenlerindedir: ``GET {temel}/executions/{run_id}/variables``.
  Ad biçimi (``&HOSTNAME#``) sadeleştirilir (``HOSTNAME``); hangi değişkenin kullanılacağı eşleme dosyasındadır.
* **Durum:** Automic durum kodu (``status``) kaba sınıfa çevrilir: 1900 → ``ended_ok``, 1800–1899 → ``ended_not_ok``
  (iptal dahil), 1300–1799 → ``active``; diğerleri ``other``. Sözlüğe çeviri eşleme dosyasındadır.
* **Kimlik doğrulama:** Basic (Automic kullanıcısı ``KULLANICI/BÖLÜM``, parola dosyadan). Yalnızca okuma.
* **Delta:** ``since`` zaman aralığının başıdır; tam liste ``lookback_days`` (varsayılan 30) günü getirir.

Uç adları, sayfalama parametresi ve yanıt alanları kurumdaki AE sürümünde doğrulanacak (``verify: true``, U10).
``AutomicSimulator`` aynı alt kümeyi sentetik örnek veriyle yanıtlar.
"""
from __future__ import annotations

import fnmatch
import json
import re
import urllib.parse
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from ..http import HttpClient, HttpError, HttpResponse

__all__ = ["DEFAULT_WORKFLOWS", "AutomicClient", "AutomicSimulator", "status_class"]

DEFAULT_WORKFLOWS = ("VM_*",)
_PATTERN = re.compile(r"^[A-Z0-9_.*$#@-]{1,200}$")
_VAR = re.compile(r"^&?([A-Za-z0-9_.$@-]{1,80})#?$")


def status_class(code: Any) -> str:
    """Automic durum kodu → ``ended_ok`` | ``ended_not_ok`` | ``active`` | ``other``."""
    try:
        n = int(code)
    except (TypeError, ValueError):
        return "other"
    if n == 1900:
        return "ended_ok"
    if 1800 <= n <= 1899:
        return "ended_not_ok"
    if 1300 <= n <= 1799:
        return "active"
    return "other"


def _variables(doc: Any) -> dict[str, str]:
    """``{"data": [{"name": "&HOST#", "value": "x"}]}`` veya ``{"data": {"&HOST#": "x"}}`` → ``{"HOST": "x"}``."""
    data = doc.get("data") if isinstance(doc, dict) else None
    pairs: list[tuple[Any, Any]] = []
    if isinstance(data, list):
        pairs = [(v.get("name"), v.get("value")) for v in data if isinstance(v, dict)]
    elif isinstance(data, dict):
        pairs = list(data.items())
    else:
        raise HttpError("Automic değişken yanıtı beklenen biçimde değil")
    out: dict[str, str] = {}
    for name, value in pairs:
        m = _VAR.match(str(name or ""))
        if m and value is not None and len(str(value)) <= 512:
            out[m.group(1).upper()] = str(value)
    return out


class AutomicClient:
    data_source = "Automic"

    def __init__(self, http: HttpClient, *, workflows: tuple[str, ...] = DEFAULT_WORKFLOWS, page_size: int = 200,
                 lookback_days: int = 30, clock: Callable[[], datetime] | None = None) -> None:
        if not 2 <= page_size <= 1000:  # sonraki sayfa son numarayı da içerir: tek kayıtlık sayfa ilerlemez
            raise HttpError("Sayfa boyutu 2–1000 olmalı")
        if not 1 <= lookback_days <= 365:
            raise HttpError("Geriye bakış 1–365 gün olmalı")
        if not workflows or not all(_PATTERN.match(w) for w in workflows):
            raise HttpError("İş akışı adı kalıbı geçersiz")
        self.http, self.workflows, self.page_size, self.lookback_days = http, workflows, page_size, lookback_days
        self.clock = clock or (lambda: datetime.now(UTC))

    def __repr__(self) -> str:
        return f"AutomicClient({self.http!r})"

    def fetch(self, mode: Literal["snapshot", "delta"] = "snapshot",
              since: datetime | None = None) -> Iterator[dict[str, Any]]:
        start = since if (mode == "delta" and since is not None) else self.clock() - timedelta(days=self.lookback_days)
        frm = start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        seen: set[str] = set()
        for pattern in self.workflows:
            cursor: str | None = None
            while True:
                doc = self.http.get_json("/executions", name=pattern, time_frame_from=frm, include_deactivated="true",
                                         max_results=self.page_size, start_at_run_id=cursor)
                if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
                    raise HttpError("Automic yanıtı beklenen biçimde değil")
                new = 0
                last = cursor
                for row in doc["data"]:
                    run_id = str(row.get("run_id") or "") if isinstance(row, dict) else ""
                    if not run_id.isdigit():
                        raise HttpError("Automic iş kaydında çalışma numarası yok")
                    last = run_id
                    if run_id in seen:
                        continue
                    seen.add(run_id)
                    new += 1
                    state = status_class(row.get("status"))
                    variables = (_variables(self.http.get_json(f"/executions/{run_id}/variables"))
                                 if state != "other" else {})
                    yield {**row, "run_id": run_id, "_state": state, "variables": variables}
                if not doc.get("hasmore"):
                    break
                if new == 0 or last == cursor:
                    raise HttpError("Automic sayfalaması ilerlemiyor; çekme yarıda kaldı")
                cursor = last


class AutomicSimulator:
    """AE REST ``/executions`` ve ``/executions/{run_id}/variables`` alt kümesi (``Transport``). Örnek:
    ``connectors/automic/samples/executions.json``. Basic kimliği yoksa 401; yalnızca GET. ``name`` kalıbı,
    ``time_frame_from`` ve ``start_at_run_id`` (dahil) süzgeçleri; sonuçlar çalışma numarasına göre azalan.
    ``stall``: ``hasmore`` hep doğru ve aynı sayfa (ilerlemeyen sayfalama sınaması)."""

    def __init__(self, executions: list[dict[str, Any]], *, stall: bool = False) -> None:
        self.executions = sorted(executions, key=lambda e: int(e["run_id"]), reverse=True)
        self.stall = stall
        self.queries: list[dict[str, str]] = []
        self.variable_calls = 0

    @classmethod
    def from_dir(cls, directory: str | Path, **kw: Any) -> AutomicSimulator:
        doc = json.loads((Path(directory) / "executions.json").read_text(encoding="utf-8"))
        return cls(doc["executions"], **kw)

    @staticmethod
    def _json(status: int, payload: Any) -> HttpResponse:
        return HttpResponse(status, {"content-type": "application/json"}, json.dumps(payload).encode("utf-8"))

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None,
             timeout: float) -> HttpResponse:
        if not str(headers.get("Authorization", "")).startswith("Basic "):
            return self._json(401, {"code": 45103, "error": "gizli ayrıntı"})
        if method != "GET":
            return self._json(405, {"code": 0})
        parts = urllib.parse.urlsplit(url)
        path = parts.path.rstrip("/")
        m = re.search(r"/executions/(\d+)/variables$", path)
        if m:
            self.variable_calls += 1
            ex = next((e for e in self.executions if str(e["run_id"]) == m.group(1)), None)
            if ex is None:
                return self._json(404, {"code": 45000})
            return self._json(200, {"data": [{"name": f"&{k}#", "value": v}
                                             for k, v in (ex.get("_variables") or {}).items()]})
        if not path.endswith("/executions"):
            return self._json(404, {"code": 45000})
        q = dict(urllib.parse.parse_qsl(parts.query))
        self.queries.append(q)
        rows = [e for e in self.executions if fnmatch.fnmatchcase(str(e["name"]), q.get("name", "*"))]
        if q.get("time_frame_from"):
            frm = datetime.fromisoformat(q["time_frame_from"].replace("Z", "+00:00"))
            rows = [e for e in rows if datetime.fromisoformat(str(e["activation_time"]).replace("Z", "+00:00")) >= frm]
        if q.get("start_at_run_id") and not self.stall:
            rows = [e for e in rows if int(e["run_id"]) <= int(q["start_at_run_id"])]
        limit = int(q.get("max_results", "100"))
        page = rows[:limit]
        out = [{k: v for k, v in e.items() if k != "_variables"} for e in page]
        return self._json(200, {"data": out, "total": len(rows), "hasmore": self.stall or len(rows) > limit})
