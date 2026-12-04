"""GRC Platformu'na kontrol sonucu ve kanıt teslimi (A1.5, F2-08, ADR-0061).

GRC Platformu'nun (``tedarik``) var olan makine sözleşmesi kullanılır; GRC'de özel geliştirme gerekmez
(``docs/MCP_SOZLESMESI.md`` Akış 4):

1. **Kanıt dosyası:** ``POST /api/tdr/evidence/upload`` (``title``, ``file_name``, ``content_base64``, ``controls``).
   Dosya, Evren'deki değiştirilemez kanıt anlık görüntüsünün (``insight.evidence_snapshot``) kararlı JSON'udur; GRC
   dosyanın SHA-256'sını kendisi hesaplayıp saklar. Evren'deki özetle GRC'deki özet aynı olmalıdır: iki sistemden
   birinde kanıtın değiştirilmesi bu karşılaştırmayla görülür.
2. **Kontrol sonucu:** ``POST /api/tdr/executions`` (``control_id``, ``status``, ``details``, ``executed_at``,
   ``sample_size``, ``exceptions``, ``severity``, ``provenance``, ``evidence_ids``). Kimlik ``X-API-Key`` (makine);
   GRC yalnızca ``execution_mode=automatic`` kontrole yazdırır. Başarısız sonuç GRC'de bulgu açar (aynı kontrolde
   açık bulgu varsa tekrar sayısı artar).

Her iki istek ``idempotency_key`` taşır: teslim satırına ve içeriğin özetine bağlıdır. Yanıt kaybolup yeniden
gönderilen istek GRC'de ikinci kayıt üretmez (aynı anahtar + aynı içerik → ``replayed``); aynı anahtarla farklı içerik
GRC'de 409'dur ve Evren bunu kalıcı ret sayar. Toplama ``partial``/``error`` ise sonuç yalnızca ``inconclusive``
olabilir (GRC de aynı kuralı uygular).

Simülatör (``GrcSimulator``) GRC'nin bu kurallarını taşır (``tedarik/modules/grc.py`` ``record_execution``,
``tedarik/http.py`` işlem anahtarı); testler ve geliştirme yığını için. Canlı kabul U10.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .connectors.http import HttpClient, HttpError, HttpResponse, Transport, UrllibTransport, read_secret

__all__ = ["FREQUENCIES", "FREQUENCY_TR", "MAX_ATTEMPTS", "RESULTS", "GrcClient", "GrcSimulator", "Outcome",
           "backoff", "canonical", "classify", "content_sha256", "due", "evidence_upload", "execution_body",
           "idempotency_key", "snapshot_content"]

RESULTS = ("pass", "fail", "inconclusive", "not_applicable")
FREQUENCIES = {"daily": 1, "weekly": 7, "monthly": 30}
FREQUENCY_TR = {"daily": "Günlük", "weekly": "Haftalık", "monthly": "Aylık", "per_run": "Her çalışmada bir kez"}
MAX_ATTEMPTS = 10
PROVENANCE_LIMIT = 32 * 1024     # GRC sınırı
MAX_EVIDENCE_BYTES = 12 * 1024 * 1024   # GRC dosya sınırı
_KEY = re.compile(r"^[A-Za-z0-9_.:-]{8,160}$")   # GRC ve KS GRC işlem anahtarı biçimi
_SEVERITIES = ("low", "medium", "high", "critical")


def canonical(doc: Mapping[str, Any]) -> bytes:
    """Kanıt için kararlı JSON (sıralı anahtarlar, sabit ayraçlar): aynı içerik → aynı SHA-256. Gölge mod raporunun
    kanıtı da aynı biçimi kullanır (``/reports/shadow/snapshots``)."""
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode()


def content_sha256(doc: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical(doc)).hexdigest()


def due(frequency: str, last_sent: datetime | None, now: datetime) -> bool:
    """Dönemsel bağ gönderim zamanı geldi mi? Kampanya (``per_run``) çalışma başına bir kez gider; zamanla değil."""
    if frequency == "per_run":
        return True
    return last_sent is None or now - last_sent >= timedelta(days=FREQUENCIES[frequency]) - timedelta(minutes=5)


def backoff(attempts: int) -> timedelta:
    """Yeniden deneme aralığı: 1, 2, 4 … dakika; en çok 6 saat."""
    return timedelta(minutes=min(2 ** max(attempts - 1, 0), 360))


def idempotency_key(kind: str, delivery: int, digest: str) -> str:
    """``evren:<tür>:<teslim>:<özet>``: teslim satırı ve içerik özetine bağlı; yeniden denemede aynı kalır."""
    key = f"evren:{kind}:{delivery}:{digest[:24]}"
    if not _KEY.match(key):  # pragma: no cover - biçim sabit
        raise ValueError(key)
    return key


def snapshot_content(result: Any, *, grc_control_id: int, grc_control_label: str | None) -> dict[str, Any]:
    """GRC'ye kanıt dosyası olarak giden ve Evren'de değiştirilemez saklanan içerik (``ControlResult``'tan)."""
    return {"report": "grc_control_result", "version": 1, "control": result.id, "title": result.title,
            "kind": result.kind, "status": result.status, "details": result.details, "why": result.why,
            "sample_size": result.sample_size, "exceptions": result.exceptions, "evidence": result.evidence,
            "evidence_total": result.evidence_total, "provenance": result.provenance, "period": result.period,
            "grc_control": {"id": grc_control_id, "label": grc_control_label},
            # Gözden geçirme kanıtları (C1.6, ADR-0087): kontrol listeli kampanyada her teyidin özü
            **({"reviews": result.extra["reviews"]} if getattr(result, "extra", {}).get("reviews") else {}),
            **({"exceptions_granted": result.extra["exceptions_granted"]}
               if getattr(result, "extra", {}).get("exceptions_granted") else {})}


def evidence_upload(content: Mapping[str, Any], *, snapshot_id: str, sha: str, grc_control_id: int,
                    evren_url: str | None) -> dict[str, Any]:
    """``POST /api/tdr/evidence/upload`` gövdesi (işlem anahtarı hariç)."""
    raw = canonical(content)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("Kanıt dosyası GRC sınırını (12 MB) aşıyor")
    day = str(content.get("provenance", {}).get("evaluated_at", ""))[:10]
    body: dict[str, Any] = {
        "title": f"Evren {content['control']} · {day}"[:200],
        "description": f"{content['title']} — Evren kanıt anlık görüntüsü {snapshot_id} (SHA-256 {sha}).",
        "confidentiality": "internal",
        "file_name": f"evren-{str(content['control']).replace(':', '-')[:60]}-{snapshot_id[:8]}.json",
        "content_base64": base64.b64encode(raw).decode("ascii"),
        "controls": [grc_control_id],
    }
    if evren_url:
        body["reference_url"] = f"{evren_url}/api/v1/grc/evidence/{snapshot_id}"
    return body


def execution_body(result: Any, *, grc_control_id: int, snapshot_id: str, sha: str, evidence_id: int | None,
                   executed_at: datetime, evren_url: str | None) -> dict[str, Any]:
    """``POST /api/tdr/executions`` gövdesi (işlem anahtarı hariç). Kanıt listesi gövdede değil kanıt dosyasındadır;
    ``provenance`` 32 KB sınırının çok altında kalır."""
    prov = {k: v for k, v in result.provenance.items() if v is not None and k != "counts"}
    collection = prov.get("collection_status", "complete")
    if collection not in ("complete", "partial", "error"):
        raise ValueError("collection_status complete, partial veya error olmalı")
    status = result.status if collection == "complete" else "inconclusive"
    prov.update({"control": result.id, "evidence_snapshot": {
        "id": snapshot_id, "sha256": sha, "items": result.evidence_total,
        **({"url": f"{evren_url}/api/v1/grc/evidence/{snapshot_id}"} if evren_url else {})}})
    if result.period:
        prov["period"] = result.period
    body: dict[str, Any] = {"control_id": grc_control_id, "status": status, "details": result.details[:20000],
                            "executed_at": executed_at.astimezone(UTC).isoformat(timespec="seconds"),
                            "provenance": prov, "exceptions": int(result.exceptions)}
    if result.sample_size is not None:
        body["sample_size"] = max(int(result.sample_size), int(result.exceptions))
    if status == "fail" and result.severity in _SEVERITIES:
        body["severity"] = result.severity
    if evidence_id is not None:
        body["evidence_ids"] = [int(evidence_id)]
    if len(json.dumps(prov, ensure_ascii=False)) > PROVENANCE_LIMIT:  # pragma: no cover - alanlar sınırlı
        raise ValueError("provenance 32 KB sınırını aşıyor")
    return body


@dataclass(frozen=True)
class Outcome:
    """Bir GRC yanıtının Evren'deki anlamı: ``ok`` (kaydedildi), ``retry`` (sonra yeniden dene), ``rejected``
    (yapılandırma veya veri hatası; insan düzeltir, kendiliğinden yeniden denenmez)."""

    state: str
    message: str
    record_id: int | None = None
    finding_id: int | None = None
    replayed: bool = False
    http_status: int | None = None


def classify(status: int, payload: Any) -> Outcome:
    body = payload if isinstance(payload, dict) else {}
    err = str(body.get("error") or "")[:300]
    if status in (200, 201) and isinstance(payload, dict):
        rid = body.get("execution_id", body.get("id"))
        return Outcome("ok", "GRC Platformu'na kaydedildi" + (" (tekrar; ilk kayıt döndü)" if body.get("replayed")
                                                              else ""),
                       int(rid) if isinstance(rid, int) else None,
                       body.get("finding_id") if isinstance(body.get("finding_id"), int) else None,
                       bool(body.get("replayed")), status)
    if 300 <= status < 400:
        return Outcome("rejected", f"GRC Platformu başka adrese yönlendiriyor (durum {status}); EVREN_GRC_URL'yi denetleyin. "
                       "Anahtar yönlendirilen adrese gönderilmez.", http_status=status)
    if status == 401:
        return Outcome("retry", "GRC Platformu makine anahtarını kabul etmedi (anahtar dosyasını denetleyin)",
                       http_status=status)
    if status == 403:
        return Outcome("rejected", err or "GRC Platformu reddetti: kontrol otomatik değil veya izin yok",
                       http_status=status)
    if status == 409:
        return Outcome("rejected", err or "İşlem anahtarı farklı içerikle kullanılmış", http_status=status)
    if status == 429 or status >= 500:
        return Outcome("retry", f"GRC Platformu şu an yanıt veremiyor (durum {status})", http_status=status)
    return Outcome("rejected", err or f"GRC Platformu isteği reddetti (durum {status})", http_status=status)


class GrcClient:
    """GRC Platformu makine API'si. Anahtar her istekte dosyadan okunur (döndürme yeniden başlatma istemez); günlüğe,
    hata iletisine ve ``repr``'a yazılmaz. Yönlendirme izlenmez (anahtar başka adrese gitmez)."""

    _OK = (200, 201, 301, 302, 303, 307, 308, 400, 401, 403, 404, 409, 413, 422, 429, 500, 502, 503, 504)

    def __init__(self, base_url: str, *, key_file: str | None = None, key: str | None = None,
                 transport: Transport | None = None, ca_file: str | None = None, allow_http: bool = False,
                 timeout: float = 20.0) -> None:
        self._key_file, self._key = key_file, key
        self.http = HttpClient(base_url, transport=transport or UrllibTransport(
            ca_file=ca_file, allow_http=allow_http, follow_redirects=False), timeout=timeout, retries=0)

    def __repr__(self) -> str:
        return f"GrcClient({self.http.base_url!r})"

    def _headers(self) -> dict[str, str]:
        key = self._key if self._key is not None else read_secret(self._key_file, "GRC Platformu makine anahtarı")
        return {"X-API-Key": key, "User-Agent": "evren-grc/1"}

    def _post(self, path: str, body: Mapping[str, Any], key: str) -> tuple[int, Any]:
        resp: HttpResponse = self.http.request("POST", path, {**body, "idempotency_key": key}, ok=self._OK,
                                               extra=self._headers())
        try:
            return resp.status, resp.json()
        except HttpError:
            return resp.status, None

    def upload_evidence(self, body: Mapping[str, Any], key: str) -> tuple[int, Any]:
        return self._post("/api/tdr/evidence/upload", body, key)

    def record_execution(self, body: Mapping[str, Any], key: str) -> tuple[int, Any]:
        return self._post("/api/tdr/executions", body, key)

    def automatic_controls(self) -> list[dict[str, Any]]:
        """Etkin otomatik kontroller (panelde seçim listesi; yalnızca bunlara sonuç yazılabilir)."""
        resp = self.http.request("GET", "/api/tdr/controls", params={"execution_mode": "automatic", "active": 1,
                                                                     "limit": 1000, "order": "code"},
                                 extra=self._headers())
        data = resp.json()
        items = data.get("items", []) if isinstance(data, dict) else data
        out = []
        for c in items or []:
            if isinstance(c, dict) and isinstance(c.get("id"), int):
                out.append({"id": c["id"], "code": str(c.get("code") or "")[:40], "name": str(c.get("name") or "")[:200],
                            "frequency": str(c.get("frequency") or "")[:20],
                            "criticality": str(c.get("criticality") or "")[:20]})
        return out


    # ----------------------------------------------------------------------------- tedarikçi ve sözleşme (Z1.6b)
    _PAGE = 1000
    _MAX_PAGES = 20

    def _list(self, path: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for page in range(self._MAX_PAGES):
            resp = self.http.request("GET", path, params={"limit": self._PAGE, "offset": page * self._PAGE,
                                                          "order": "id"}, extra=self._headers())
            data = resp.json()
            items = data.get("items", []) if isinstance(data, dict) else data
            rows = [r for r in items or [] if isinstance(r, dict)]
            out += rows
            if len(rows) < self._PAGE:
                return out
        raise HttpError(f"{path}: {self._MAX_PAGES * self._PAGE} kayıttan fazlası; yansıma yarım kalmasın diye durdu")

    def reference(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Tedarikçi ve sözleşme kodları (Evren'deki salt okunur yansıma için; ``GET /api/tdr/suppliers`` ve
        ``/contracts``, makine okuması). Geçersiz kodlu kayıt atlanır; sözleşmenin tedarikçisi kodla verilir."""
        suppliers, contracts = [], []
        code_of: dict[int, str] = {}
        for r in self._list("/api/tdr/suppliers"):
            code = str(r.get("code") or "")
            if not _CODE.match(code) or not r.get("name"):
                continue
            if isinstance(r.get("id"), int):
                code_of[r["id"]] = code
            suppliers.append({"code": code, "name": str(r["name"])[:200], "status": _short(r.get("status")),
                              "tier": _short(r.get("tier"))})
        for r in self._list("/api/tdr/contracts"):
            code = str(r.get("code") or "")
            if not _CODE.match(code) or not r.get("title"):
                continue
            notice = r.get("notice_days")
            contracts.append({"code": code, "supplier": code_of.get(r.get("supplier_id")),
                              "title": str(r["title"])[:300], "start_date": _date(r.get("start_date")),
                              "end_date": _date(r.get("end_date")),
                              "notice_days": notice if type(notice) is int and 0 <= notice <= 3650 else None,
                              "status": _short(r.get("status"))})
        return suppliers, contracts

    # ------------------------------------------------------------------- politika istisnaları (C1.7, ADR-0088)
    def policy_exceptions(self) -> list[dict[str, Any]]:
        """GRC'deki politika istisnaları (``GET /api/tdr/policy_exceptions``). GRC bugün makine anahtarına bu kaynağı
        açmaz (403); açılınca (GRC'de ``machine="r"``) Evren istisna kodunu, bağlı kontrolü ve bitişi denetler."""
        out = []
        for r in self._list("/api/tdr/policy_exceptions"):
            code = str(r.get("code") or "")
            if not _CODE.match(code) or not r.get("title") or not r.get("status"):
                continue
            control = r.get("control_id")
            out.append({"code": code, "title": str(r["title"])[:300],
                        "control_id": control if type(control) is int and control > 0 else None,
                        "risk_level": _short(r.get("risk_level")), "start_date": _date(r.get("start_date")),
                        "end_date": _date(r.get("end_date")), "status": _short(r.get("status")) or "?"})
        return out


    # ----------------------------------------------------------- yapay zekâ sistemleri (G1, F2-18, ADR-0107)
    def ai_systems(self) -> list[dict[str, Any]]:
        """GRC'deki yapay zekâ sistemleri envanteri (``GET /api/tdr/ai_systems``; ``tedarik/modules/ai_inventory.py``).
        Evren'in yapay zekâ kapısı kullanımın bağlı olduğu kaydın risk sınıfını, yaşam döngüsünü ve gözden geçirme
        tarihini okur. GRC bugün bu kaynağı makine anahtarına açmaz (403); açılınca (GRC'de ``machine="r"``) kapı GRC
        kaydına bakar. Yalnız kapının gereken alanları alınır; insan gözetiminin metni değil, tanımlı olup olmadığı."""
        out = []
        for r in self._list("/api/tdr/ai_systems"):
            code = str(r.get("code") or "")
            if not _CODE.match(code) or not r.get("name"):
                continue
            out.append({"code": code, "name": str(r["name"])[:200],
                        "lifecycle": _short(r.get("lifecycle")) or "idea",
                        "risk_class": _short(r.get("risk_class")) or "unassessed",
                        "review_date": _date(r.get("review_date")),
                        "last_evaluated_on": _date(r.get("last_evaluated_on")),
                        "human_oversight": bool(str(r.get("human_oversight") or "").strip())})
        return out


_CODE = re.compile(r"^[A-Za-z0-9-]{2,40}$")


def _short(value: Any) -> str | None:
    return str(value)[:40] if value not in (None, "") else None


def _date(value: Any) -> str | None:
    """GRC'nin ``DATE`` alanı (YYYY-AA-GG); geçersizse ``None``."""
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date().isoformat() if value else None
    except ValueError:
        return None


# --------------------------------------------------------------------------------------------------- simülatör

@dataclass
class GrcSimulator:
    """GRC Platformu'nun makine uçlarının bellek içi eşi (``Transport``). Kurallar ``tedarik/modules/grc.py``
    ``record_execution`` ve ``upload_evidence`` ile ``tedarik/http.py`` işlem anahtarından alınmıştır."""

    api_key: str = "s" * 40
    controls: dict[int, dict[str, Any]] = field(default_factory=dict)
    executions: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[int, dict[str, Any]] = field(default_factory=dict)
    findings: dict[int, dict[str, Any]] = field(default_factory=dict)
    suppliers: list[dict[str, Any]] = field(default_factory=list)   # GET /api/tdr/suppliers (Z1.6b)
    contracts: list[dict[str, Any]] = field(default_factory=list)   # GET /api/tdr/contracts
    policy_exceptions: list[dict[str, Any]] = field(default_factory=list)   # GET /api/tdr/policy_exceptions (C1.7)
    exceptions_readable: bool = False  # GRC bugün makine anahtarına istisnaları açmaz (machine=""): 403
    ai_systems: list[dict[str, Any]] = field(default_factory=list)   # GET /api/tdr/ai_systems (G1)
    ai_readable: bool = False  # GRC bugün yapay zekâ envanterini makine anahtarına açmaz (machine=""): 403
    seen: dict[str, tuple[str, str, Any]] = field(default_factory=dict)   # anahtar → (yol, gövde özeti, yanıt)
    lose_next_response: int = 0     # kaydı yap ama yanıtı kaybet (ağ kopması): yeniden deneme sınanır
    fail_next: int = 0              # 503
    requests: int = 0

    def __post_init__(self) -> None:
        if not self.controls:
            for i, code, name, mode in (
                    (101, "KTL-0101", "CMDB kapsam denetimi (izleme)", "automatic"),
                    (102, "KTL-0102", "Uç nokta koruması kapsamı", "automatic"),
                    (103, "KTL-0103", "Üretim CI sahipliği", "automatic"),
                    (104, "KTL-0104", "Değişiklik yönetimi: onaysız değişiklik", "automatic"),
                    (105, "KTL-0105", "Sahiplik onayı (dönemsel gözden geçirme)", "automatic"),
                    (106, "KTL-0106", "CMDB veri kalitesi", "automatic"),
                    (201, "KTL-0201", "Erişim gözden geçirme (elle)", "manual")):
                self.controls[i] = {"id": i, "code": code, "name": name, "execution_mode": mode, "active": 1,
                                    "frequency": "monthly", "criticality": "high"}
        if not self.suppliers:  # Sentetik tedarikçi ve sözleşme referansları (yalnız simülatör; Z1.6b)
            self.suppliers = [
                {"id": 12, "code": "TED-0012", "name": "Örnek Yazılım Dağıtım A.Ş.", "status": "active", "tier": "critical"},
                {"id": 27, "code": "TED-0027", "name": "Örnek Açık Kaynak Destek Ltd.", "status": "active",
                 "tier": "important"},
                {"id": 40, "code": "TED-0040", "name": "Örnek Veritabanı Hizmetleri A.Ş.", "status": "suspended",
                 "tier": "important"}]
            self.contracts = [
                {"id": 34, "code": "SOZ-0034", "supplier_id": 12, "title": "Kurumsal yazılım anlaşması",
                 "start_date": "2025-01-01", "end_date": "2027-12-31", "notice_days": 90, "status": "active"},
                {"id": 35, "code": "SOZ-0035", "supplier_id": 12, "title": "Bulut üretkenlik aboneliği",
                 "start_date": "2026-07-01", "end_date": "2027-06-30", "notice_days": 60, "status": "active"},
                {"id": 51, "code": "SOZ-0051", "supplier_id": 27, "title": "Linux abonelik ve destek",
                 "start_date": "2026-01-01", "end_date": "2026-12-31", "notice_days": 60, "status": "expiring"},
                {"id": 19, "code": "SOZ-0019", "supplier_id": 27, "title": "Linux destek (eski)",
                 "start_date": "2023-01-01", "end_date": "2025-12-31", "notice_days": 30, "status": "expired"},
                {"id": 62, "code": "SOZ-0062", "supplier_id": 40, "title": "Veritabanı lisans ve destek",
                 "start_date": "2024-06-01", "end_date": "2027-05-31", "notice_days": 90, "status": "active"}]
        if not self.ai_systems:  # Sentetik yapay zekâ sistemleri (yalnız simülatör; G1)
            self.ai_systems = [
                {"id": 3, "code": "YZS-0003", "name": "Evren kurum asistanı", "lifecycle": "production",
                 "risk_class": "limited", "review_date": "2027-06-01", "last_evaluated_on": "2026-12-01",
                 "human_oversight": "Öneriyi yetkili kişi kabul eder; öneren karar veremez."},
                {"id": 4, "code": "YZS-0004", "name": "Evren eşleşme açıklaması", "lifecycle": "pilot",
                 "risk_class": "minimal", "review_date": "2027-06-01", "last_evaluated_on": "2026-12-01",
                 "human_oversight": "Analist karar verir."},
                {"id": 7, "code": "YZS-0007", "name": "Deneme sohbet robotu", "lifecycle": "idea",
                 "risk_class": "unassessed", "review_date": None, "last_evaluated_on": None, "human_oversight": ""}]
        if not self.policy_exceptions:  # Sentetik politika istisnaları (yalnız simülatör; C1.7)
            self.policy_exceptions = [
                {"id": 4, "code": "IST-2026-0004", "title": "Eski muhasebe sunucusunun yaşam sonu istisnası",
                 "control_id": 106, "risk_level": "medium", "start_date": "2026-06-01", "end_date": "2027-03-31",
                 "status": "approved"},
                {"id": 9, "code": "IST-2026-0009", "title": "Test ortamı sertifika istisnası", "control_id": 106,
                 "risk_level": "low", "start_date": "2026-01-01", "end_date": "2026-06-30", "status": "expired"},
                {"id": 11, "code": "IST-2026-0011", "title": "Ağ ayrımı istisnası (talep)", "control_id": 106,
                 "risk_level": "high", "start_date": "2026-11-01", "end_date": "2027-01-31", "status": "requested"}]

    # Transport
    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None,
             timeout: float) -> HttpResponse:
        self.requests += 1
        if self.fail_next:
            self.fail_next -= 1
            return self._json(503, {"error": "Hizmet geçici olarak kullanılamıyor"})
        parts = urllib.parse.urlsplit(url)
        if not hmac.compare_digest(headers.get("X-API-Key", "").encode(), self.api_key.encode()):
            return self._json(401, {"error": "Kimlik doğrulama gerekli"})
        if method == "GET" and parts.path == "/api/tdr/controls":
            q = dict(urllib.parse.parse_qsl(parts.query))
            rows = [c for c in self.controls.values()
                    if ("execution_mode" not in q or c["execution_mode"] == q["execution_mode"])
                    and ("active" not in q or str(c["active"]) == q["active"])]
            return self._json(200, sorted(rows, key=lambda c: c["code"]))
        if method == "GET" and parts.path == "/api/tdr/policy_exceptions":
            if not self.exceptions_readable:  # GRC: tedarik/auth.py check() — kaynakta machine="" (C1.7)
                return self._json(403, {"error": "MCP anahtarı bu işleme yetkili değil"})
            q = dict(urllib.parse.parse_qsl(parts.query))
            off, lim = int(q.get("offset", 0)), max(1, min(int(q.get("limit", 200)), 1000))
            return self._json(200, sorted(self.policy_exceptions, key=lambda r: r["id"])[off:off + lim])
        if method == "GET" and parts.path == "/api/tdr/ai_systems":
            if not self.ai_readable:  # GRC: ai_inventory.SYSTEMS kaynağında machine="" (G1)
                return self._json(403, {"error": "MCP anahtarı bu işleme yetkili değil"})
            q = dict(urllib.parse.parse_qsl(parts.query))
            off, lim = int(q.get("offset", 0)), max(1, min(int(q.get("limit", 200)), 1000))
            return self._json(200, sorted(self.ai_systems, key=lambda r: r["id"])[off:off + lim])
        if method == "GET" and parts.path in ("/api/tdr/suppliers", "/api/tdr/contracts"):
            q = dict(urllib.parse.parse_qsl(parts.query))
            rows = self.suppliers if parts.path.endswith("suppliers") else self.contracts
            off, lim = int(q.get("offset", 0)), max(1, min(int(q.get("limit", 200)), 1000))
            return self._json(200, sorted(rows, key=lambda r: r["id"])[off:off + lim])
        if method != "POST" or parts.path not in ("/api/tdr/executions", "/api/tdr/evidence/upload"):
            return self._json(404, {"error": "Bulunamadı"})
        try:
            data = json.loads((body or b"").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json(400, {"error": "JSON gövdesi gerekli"})
        key = data.pop("idempotency_key", None)
        digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")).encode()).hexdigest()
        if key is not None:
            if not isinstance(key, str) or not _KEY.match(key):
                return self._json(400, {"error": "idempotency_key 8–160 güvenli karakter olmalı"})
            if key in self.seen:
                path, prior_digest, response = self.seen[key]
                if path != parts.path or prior_digest != digest:
                    return self._json(409, {"error": "Bu işlem anahtarı farklı bir istek için zaten kullanılmış"})
                return self._json(200, {**response, "replayed": True})
        handler = self._execution if parts.path.endswith("executions") else self._upload
        status, response = handler(data)
        if status in (200, 201) and key is not None:
            self.seen[key] = (parts.path, digest, response)
        if status in (200, 201) and self.lose_next_response:
            self.lose_next_response -= 1
            raise HttpError("Bağlantı koptu (simülatör)", retryable=True)
        return self._json(status, response)

    @staticmethod
    def _json(status: int, payload: Any) -> HttpResponse:
        return HttpResponse(status, {"content-type": "application/json"},
                            json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _upload(self, data: dict[str, Any]) -> tuple[int, Any]:
        try:
            raw = base64.b64decode(str(data.get("content_base64", "")), validate=True)
        except ValueError:
            return 400, {"error": "Geçersiz dosya kodlaması"}
        name = data.get("file_name") or "kanit.json"
        if not raw or len(raw) > MAX_EVIDENCE_BYTES or not str(name).endswith(".json"):
            return 400, {"error": "Dosya türüne veya boyutuna izin verilmiyor"}
        if not data.get("title"):
            return 400, {"error": "Eksik veya geçersiz alan: title"}
        controls = data.get("controls") or []
        if any(c not in self.controls for c in controls):
            return 409, {"error": "Kayıt çakışması veya geçersiz ilişki"}
        eid = 900 + len(self.evidence) + 1
        sha = hashlib.sha256(raw).hexdigest()
        self.evidence[eid] = {"id": eid, "title": data["title"], "file_name": name, "sha256": sha, "content": raw,
                              "controls": controls, "source": "mcp", "reference_url": data.get("reference_url")}
        return 201, {"id": eid, "version": 1, "sha256": sha, "file_name": name}

    def _execution(self, data: dict[str, Any]) -> tuple[int, Any]:
        allowed = {"control_id", "audit_id", "status", "details", "executed_at", "provenance", "evidence_ids",
                   "evidence_versions", "severity", "sample_size", "exceptions", "source"}
        if set(data) - allowed:
            return 400, {"error": "Bilinmeyen alan: " + ", ".join(sorted(set(data) - allowed))}
        control = self.controls.get(data.get("control_id")) if type(data.get("control_id")) is int else None
        if not control or not control["active"]:
            return 400, {"error": "Aktif ve geçerli kontrol gerekli"}
        if control["execution_mode"] != "automatic" or data.get("source", "mcp") != "mcp":
            return 403, {"error": "MCP yalnızca otomatik kontrole MCP kaynaklı sonuç yazabilir"}
        status = data.get("status")
        if status not in RESULTS:
            return 400, {"error": "Geçersiz kontrol sonucu (pass, fail, inconclusive, not_applicable)"}
        prov = data.get("provenance", {})
        if not isinstance(prov, dict) or len(json.dumps(prov)) > PROVENANCE_LIMIT:
            return 400, {"error": "provenance en fazla 32 KB JSON nesnesi olmalı"}
        coll = prov.get("collection_status")
        if coll is not None and coll not in ("complete", "partial", "error"):
            return 400, {"error": "collection_status complete, partial veya error olmalı"}
        if coll in ("partial", "error") and status != "inconclusive":
            return 400, {"error": "Eksik veya hatalı veri toplama yalnızca belirsiz sonuç olarak kaydedilebilir"}
        if status == "fail" and not str(data.get("details") or "").strip():
            return 400, {"error": "Başarısız sonuç için test sonucunu (bulguyu) açıklayın"}
        for k in ("sample_size", "exceptions"):
            if data.get(k) is not None and (type(data[k]) is not int or data[k] < 0):
                return 400, {"error": "Örnek ve istisna sayısı negatif olmayan tam sayı olmalı"}
        if data.get("sample_size") is not None and (data.get("exceptions") or 0) > data["sample_size"]:
            return 400, {"error": "İstisna sayısı örnek büyüklüğünü aşamaz"}
        if data.get("severity") is not None and data["severity"] not in _SEVERITIES:
            return 400, {"error": "Geçersiz bulgu önemi"}
        try:
            stamp = datetime.fromisoformat(str(data.get("executed_at")).replace("Z", "+00:00"))
            if stamp.tzinfo is None or stamp > datetime.now(UTC) + timedelta(minutes=5):
                raise ValueError
        except ValueError:
            return 400, {"error": "Kontrol zamanı saat dilimli ISO 8601 olmalı ve gelecekte olmamalı"}
        ids = data.get("evidence_ids", [])
        if not isinstance(ids, list) or any(type(i) is not int or i not in self.evidence for i in ids):
            return 400, {"error": "Kanıt bulunamadı"}
        xid = len(self.executions) + 1
        self.executions.append({"id": xid, **data, "source": "mcp",
                                "evidence": [{"id": i, "sha256": self.evidence[i]["sha256"]} for i in ids]})
        finding, repeated = None, False
        if status == "fail":
            open_f = next((f for f in self.findings.values() if f["control_id"] == control["id"]
                           and f["status"] == "open"), None)
            if open_f:
                open_f["recurrence"] += 1
                finding, repeated = open_f["id"], True
            else:
                finding = len(self.findings) + 1
                self.findings[finding] = {"id": finding, "control_id": control["id"], "status": "open",
                                          "severity": data.get("severity") or control["criticality"], "recurrence": 1}
        return 201, {"execution_id": xid, "finding_id": finding, "finding_repeated": repeated}
