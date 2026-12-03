"""Alım geçidi (U2, ADR-0017) — bağlayıcıların tek giriş noktası.

Doğrulama zinciri: belirteç (bağlayıcı kimliği) → kaynak yetkisi (kimlik yalnızca kendi veri kaynağına yazar; emekli
kaynak yazamaz) → zarf şeması (bilinmeyen alan reddedilir) → çalışma durumu → boyut ve hız sınırı → Kafka teslimi.
Geçit eşleştirme, uzlaştırma veya CMDB yazımı yapmaz; kaynak kaydına erişimi de yoktur (göç 0012).

| Uç nokta | Sonuç |
| --- | --- |
| ``POST /ingest/v1/runs`` | Çalışma açar (201; aynı kimlikle tekrar: 200) |
| ``POST /ingest/v1/runs/{run_id}/records`` | Toplu kayıt; Kafka onayından sonra 202 |
| ``POST /ingest/v1/runs/{run_id}/complete`` | Kapanış ister (bildirilen sayı); uzlaştırıcı tümünü işleyince kapatır |
| ``GET /ingest/v1/runs/{run_id}`` | Çalışma durumu (açık, kapanıyor, kapandı + devre kesici) |
| ``POST /api/now/identifyreconcile?sysparm_data_source=…`` | IRE uyumlu alım (ADR-0045): yük tek bir delta çalışması
  olur, öğeler kaynak kaydı olarak Kafka'ya; yanıt IRE biçiminde, öğeler ``QUEUED`` |
| ``POST /api/now/identifyreconcile/query?sysparm_data_source=…`` | Aynı yükü yalnızca doğrular; hiçbir şey yazılmaz |

Hatalar: 400 şema/kayıt, 401 kimlik, 403 kaynak yetkisi, 404 çalışma, 409 çalışma durumu, 411/413 gövde, 429 hız,
503 Kafka. Hata gövdesi girdiyi yansıtmaz. ``/api/now/`` altında hata ServiceNow biçimindedir
(``{"error": {"message", "detail"}, "status": "failure"}``).
"""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from uuid import UUID, uuid4

import psycopg
from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from evren_core.credentials import token_sha256, well_formed
from evren_core.envelope import IngestEnvelope, RunEnvelope, RunSummary
from evren_core.ire_inbound import IreInputError, parse_payload
from evren_core.ire_inbound import response as ire_response
from evren_core.kafka_client import KafkaPublisher, Publisher, PublishError
from evren_core.messaging import (
    TOPIC_OBSERVATION,
    TOPIC_RECORD,
    TOPIC_RUN,
    MessageError,
    encode_observation,
    encode_record,
    observation_key,
    partition_key,
)
from evren_core.metadata import Metadata, load_metadata
from evren_core.sources import SourceRegistryError
from evren_core.web import SECURITY_HEADERS

from .config import GatewaySettings

log = logging.getLogger("evren.gateway")
FUTURE_SKEW = timedelta(minutes=10)


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[Any] | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details or [], headers


class Credential(NamedTuple):
    id: UUID
    name: str
    data_source: str
    per_minute: int

    @property
    def principal(self) -> str:
        return f"connector:{self.name}"


class RecordBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    records: list[IngestEnvelope] = Field(min_length=1)


class ObservationBatch(BaseModel):
    """Kaynak gözlemleri (V2, ADR-0106): içerik ``evren_core.messaging`` ile doğrulanır (biçim, boyut)."""
    model_config = ConfigDict(extra="forbid")
    observations: list[dict[str, Any]] = Field(min_length=1)


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: dict[str, Any]


PROFILE_MAX_BYTES = 2_000_000


def _check_profile(profile: dict[str, Any]) -> bool:
    """Profil yalnız sayı ve alan adı taşır: ``{version, values, types: {tür: {objects, mapped, fields: {yol: sayı},
    excluded: [yol], classes: {sınıf: sayı}}}}``. Değer taşıyan ya da biçimi bozuk profil reddedilir."""
    types = profile.get("types")
    if profile.get("version") != 1 or not isinstance(profile.get("values"), bool) or not isinstance(types, dict):
        return False
    for t, e in types.items():
        if not isinstance(t, str) or not isinstance(e, dict) or set(e) != {"objects", "mapped", "fields", "excluded", "classes"}:
            return False
        if not all(isinstance(e[k], int) and e[k] >= 0 for k in ("objects", "mapped")):
            return False
        if not all(isinstance(k, str) and isinstance(v, int) for k, v in (*e["fields"].items(), *e["classes"].items())):
            return False
        if not isinstance(e["excluded"], list) or not all(isinstance(x, str) for x in e["excluded"]):
            return False
    return True


class RateLimiter:
    """Kimlik başına kova: dakikada ``per_minute`` kayıt, kısa patlamalara izin verir. Süreç içi (örnek başına)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._buckets: dict[UUID, tuple[float, float]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def take(self, cred: Credential, n: int) -> float | None:
        """Kayıtları düşer; yetmiyorsa kaç saniye sonra deneneceğini döndürür."""
        rate = cred.per_minute / 60.0
        now = self._clock()
        with self._lock:
            tokens, last = self._buckets.get(cred.id, (float(cred.per_minute), now))
            tokens = min(float(cred.per_minute), tokens + (now - last) * rate)
            if tokens >= n:
                self._buckets[cred.id] = (tokens - n, now)
                return None
            self._buckets[cred.id] = (tokens, now)
            return max(1.0, (n - tokens) / rate)


def make_pool(settings: GatewaySettings) -> ConnectionPool:
    def configure(conn: psycopg.Connection[Any]) -> None:
        conn.autocommit = True
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(settings.db_role)))
        conn.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(settings.statement_timeout_ms)))
        conn.execute("SET application_name = 'evren-gateway'")

    return ConnectionPool(settings.db_conninfo, min_size=1, max_size=settings.db_pool_size, configure=configure,
                          open=False, name="evren-gateway", timeout=10)


def _err(code: str, message: str, details: list[Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or []}}


def _respond(request: Request, status: int, code: str, message: str, details: list[Any] | None = None,
             headers: dict[str, str] | None = None) -> JSONResponse:
    """``/api/now/`` (ServiceNow uyumlu) altında ServiceNow hata biçimi; diğer yollarda geçidin kendi biçimi."""
    if request.url.path.startswith("/api/now/"):
        detail = next((d for d in details or [] if isinstance(d, str)), "")
        return JSONResponse({"error": {"message": message, "detail": detail}, "status": "failure"}, status,
                            headers=headers)
    return JSONResponse(_err(code, message, details), status, headers=headers)


def create_app(settings: GatewaySettings, *, pool: Any | None = None, publisher: Publisher | None = None,
               metadata: Metadata | None = None, clock: Callable[[], datetime] | None = None) -> FastAPI:
    md = metadata or load_metadata(settings.metadata_dir)
    registry = md.sources
    own_pool = pool is None
    pool = pool or make_pool(settings)
    publisher = publisher or KafkaPublisher(settings.kafka, "evren-gateway")
    limiter = RateLimiter()
    now = clock or (lambda: datetime.now(UTC))
    # Nabız (sistem durumu, U8.1): örnek başına kabul edilen kayıt ve Kafka teslim hatası; Kafka bağlantısı ayrıntıda
    stats = {"accepted": 0, "publish_failed": 0, "observations": 0}
    started = time.time()
    worker_id = f"gateway-{socket.gethostname()}-{os.getpid()}"
    stop = threading.Event()

    def beat(*, stopped: bool = False) -> None:
        """Tek nabız yazar; veritabanına ulaşılamazsa sessizce bir sonrakini bekler (geçit isteği etkilenmez)."""
        details = {"kafka": {"ok": bool(publisher.ready(timeout=2.0))}}
        try:
            with pool.connection(timeout=5) as conn:
                conn.execute(
                    """INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, stopped_at, processed, failed,
                                                           poll_seconds, kind, details)
                       VALUES (%(id)s, to_timestamp(%(started)s), now(), CASE WHEN %(stopped)s THEN now() END,
                               %(done)s, %(failed)s, %(poll)s, 'gateway', %(details)s)
                       ON CONFLICT (worker_id) DO UPDATE SET seen_at = now(),
                         stopped_at = CASE WHEN %(stopped)s THEN now() END, processed = EXCLUDED.processed,
                         failed = EXCLUDED.failed, details = EXCLUDED.details""",
                    {"id": worker_id, "started": started, "stopped": stopped, "done": stats["accepted"],
                     "failed": stats["publish_failed"], "poll": max(settings.heartbeat_seconds, 1),
                     "details": Jsonb(details)})
        except Exception as exc:  # nabız yazılamazsa geçit çalışmayı sürdürür
            log.warning("Geçit nabzı yazılamadı (%s)", type(exc).__name__)

    def beat_loop() -> None:
        while not stop.wait(settings.heartbeat_seconds):
            beat()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if own_pool:
            pool.open(wait=False)
        thread = None
        if settings.heartbeat_seconds > 0 and own_pool:
            beat()
            thread = threading.Thread(target=beat_loop, name="gateway-heartbeat", daemon=True)
            thread.start()
        yield
        stop.set()
        if thread is not None:
            thread.join(timeout=5)
            beat(stopped=True)
        publisher.close()
        if own_pool:
            pool.close()

    app = FastAPI(title="Evren alım geçidi", version="1", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)

    # ------------------------------------------------------------------ ara katmanlar ve hata sözleşmesi
    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Any]) -> Response:
        if request.method in ("POST", "PUT", "PATCH"):
            length = request.headers.get("content-length")
            if length is None or not length.isdigit():
                response: Response = JSONResponse(_err("uzunluk_gerekli", "Content-Length başlığı gerekli."), 411)
            elif int(length) > settings.max_body_bytes:
                response = JSONResponse(_err("govde_buyuk", "İstek gövdesi çok büyük.",
                                             [{"max_bytes": settings.max_body_bytes}]), 413)
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(GatewayError)
    async def gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        return _respond(request, exc.status, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"field": ".".join(str(p) for p in e.get("loc", ())), "type": e.get("type")}
                   for e in exc.errors()[:50]]
        if request.url.path.startswith("/api/now/"):
            fields = ", ".join(sorted({str(d["field"]) for d in details}))
            return _respond(request, 400, "gecersiz_istek", "İstek doğrulanamadı.", [f"Geçersiz: {fields}"])
        return JSONResponse(_err("gecersiz_zarf", "Zarf şemaya uymuyor.", details), 400)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "bulunamadi" if exc.status_code == 404 else "istek_hatasi"
        return _respond(request, exc.status_code, code,
                        "Kaynak bulunamadı." if exc.status_code == 404 else "İstek işlenemedi.")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        error_id = f"{int(time.time() * 1000):x}"
        log.error("Beklenmeyen hata %s: %s", error_id, type(exc).__name__, exc_info=exc)
        return _respond(request, 500, "ic_hata", f"Beklenmeyen hata (hata kimliği {error_id}).")

    # ------------------------------------------------------------------ kimlik ve yetki
    def audit(principal: str, action: str, resource: str, decision: str, detail: dict[str, Any]) -> None:
        with pool.connection() as conn:
            conn.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                         "VALUES (%s, %s, %s, %s, %s)", (principal, action, resource, decision, Jsonb(detail)))

    def credential(request: Request) -> Credential:
        auth = request.headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not well_formed(token.strip()):
            raise GatewayError(401, "kimlik_gerekli", "Geçerli bir bağlayıcı belirteci gerekli.",
                               headers={"WWW-Authenticate": "Bearer"})
        with pool.connection() as conn, conn.cursor() as cur:
            cur.execute("""SELECT id, name, data_source, max_records_per_minute, last_used_at
                             FROM ingest.connector_credential
                            WHERE token_sha256 = %s AND revoked_at IS NULL AND expires_at > now()""",
                        (token_sha256(token.strip()),))
            row = cur.fetchone()
            if row is None:
                raise GatewayError(401, "kimlik_gecersiz", "Belirteç geçersiz, süresi dolmuş veya iptal edilmiş.",
                                   headers={"WWW-Authenticate": "Bearer"})
            if row[4] is None or row[4] < now() - timedelta(minutes=1):
                cur.execute("UPDATE ingest.connector_credential SET last_used_at = now() WHERE id = %s", (row[0],))
        return Credential(row[0], row[1], row[2], row[3])

    def require_source(cred: Credential, data_source: str, action: str) -> None:
        if data_source != cred.data_source:
            audit(cred.principal, action, f"data_source:{data_source}", "deny",
                  {"reason": "kimlik başka kaynağa bağlı", "credential_source": cred.data_source})
            raise GatewayError(403, "kaynak_yetkisi_yok", "Bu belirteç yalnızca kendi veri kaynağı adına yazabilir.")
        try:
            src = registry.source(data_source)
        except SourceRegistryError:
            raise GatewayError(403, "kaynak_tanimsiz", "Veri kaynağı tanımlı değil.") from None
        if src.lifecycle == "retired":
            audit(cred.principal, action, f"data_source:{data_source}", "deny", {"reason": "emekli kaynak"})
            raise GatewayError(403, "kaynak_emekli", "Emekliye ayrılmış veri kaynağı veri gönderemez.")

    def load_run(cur: psycopg.Cursor[Any], run_id: UUID, cred: Credential, *, lock: bool = False) -> dict[str, Any]:
        query = sql.SQL("""SELECT data_source, opened_by, accepted_count, reported_count, reported_completed,
                                  reported_error_count, close_requested_at, finished_at, completed, record_count,
                                  breaker_state, breaker_reasons
                             FROM ingest.source_run WHERE run_id = %s {}""").format(
            sql.SQL("FOR UPDATE") if lock else sql.SQL(""))
        cur.execute(query, (run_id,))
        row = cur.fetchone()
        # Başka kaynağın çalışması da "bulunamadı" döner: kimlik, varlığını öğrenemez.
        if row is None or row[0] != cred.data_source:
            raise GatewayError(404, "calisma_yok", "Çalışma bulunamadı.")
        keys = ("data_source", "opened_by", "accepted", "reported", "reported_completed", "reported_errors",
                "close_requested_at", "finished_at", "completed", "record_count", "breaker_state", "breaker_reasons")
        return dict(zip(keys, row, strict=True))

    def run_status(run_id: UUID, run: dict[str, Any]) -> dict[str, Any]:
        state = "finished" if run["finished_at"] else "closing" if run["close_requested_at"] else "open"
        return {"run_id": str(run_id), "state": state,
                "state_label": {"open": "Açık", "closing": "Kapanıyor (kayıtlar işleniyor)", "finished": "Kapandı"}[state],
                "accepted": run["accepted"], "reported": run["reported"], "processed": run["record_count"],
                "completed": run["completed"] if run["finished_at"] else None,
                "breaker_state": run["breaker_state"], "breaker_reasons": list(run["breaker_reasons"] or [])}

    def publish_run_event(env: RunEnvelope, cred: Credential) -> None:
        """Çalışma olayları bilgilendirme amaçlıdır (izleme); çalışmanın kendisi veritabanında yönetilir."""
        try:
            publisher.publish([(TOPIC_RUN, cred.data_source.encode(), env.model_dump_json().encode(),
                                [("evren-connector", cred.name.encode())])], timeout=5)
        except PublishError:
            log.warning("Çalışma olayı Kafka'ya yazılamadı (%s %s)", env.type, env.data.run_id)

    # ------------------------------------------------------------------ uç noktalar
    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> JSONResponse:
        try:
            with pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
        except Exception:
            return JSONResponse({"status": "unavailable", "database": False}, 503)
        if not publisher.ready():
            return JSONResponse({"status": "unavailable", "kafka": False}, 503)
        return JSONResponse({"status": "ok"})

    @app.post("/ingest/v1/runs", status_code=201)
    def open_run(body: RunEnvelope, cred: Credential = Depends(credential)) -> JSONResponse:
        if body.type != "evren.ingest.run.started.v1":
            raise GatewayError(400, "olay_turu", "Çalışma açmak için evren.ingest.run.started.v1 gönderin.")
        d = body.data
        require_source(cred, d.data_source, "ingest_run_open")
        with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT data_source, opened_by FROM ingest.source_run WHERE run_id = %s", (d.run_id,))
            prior = cur.fetchone()
            if prior is not None:
                if tuple(prior) != (cred.data_source, cred.name):
                    raise GatewayError(409, "calisma_kimligi_kullanilmis", "Bu çalışma kimliği daha önce kullanılmış.")
                return JSONResponse(run_status(d.run_id, load_run(cur, d.run_id, cred)) | {"replayed": True}, 200)
            cur.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, opened_by, notes)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
                        (d.run_id, d.data_source, d.mode, d.started_at, cred.name, d.notes))
            cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                        "VALUES (%s, 'ingest_run_open', %s, 'allow', %s)",
                        (cred.principal, f"source_run:{d.run_id}", Jsonb({"mode": d.mode, "data_source": d.data_source})))
        publish_run_event(body, cred)
        return JSONResponse({"run_id": str(d.run_id), "state": "open", "state_label": "Açık", "replayed": False}, 201)

    @app.post("/ingest/v1/runs/{run_id}/records", status_code=202)
    def post_records(run_id: UUID, body: RecordBatch, cred: Credential = Depends(credential)) -> dict[str, Any]:
        if len(body.records) > settings.max_batch:
            raise GatewayError(413, "toplu_buyuk", f"Toplu gönderimde en fazla {settings.max_batch} kayıt olabilir.")
        with pool.connection() as conn, conn.cursor() as cur:
            run = load_run(cur, run_id, cred)
        if run["close_requested_at"] or run["finished_at"]:
            raise GatewayError(409, "calisma_kapali", "Kapanışı istenmiş veya kapanmış çalışmaya kayıt eklenemez.")
        require_source(cred, cred.data_source, "ingest_records")
        errors: list[dict[str, Any]] = []
        messages = []
        horizon = now() + FUTURE_SKEW
        ingested = now().isoformat().encode()
        for i, env in enumerate(body.records):
            r = env.data
            if r.data_source != cred.data_source:
                errors.append({"index": i, "field": "data.data_source", "type": "kaynak_uyumsuz"})
            elif r.run_id != run_id:
                errors.append({"index": i, "field": "data.run_id", "type": "calisma_uyumsuz"})
            elif r.observed_at > horizon:
                errors.append({"index": i, "field": "data.observed_at", "type": "gelecek_tarih"})
            else:
                try:
                    value = encode_record(env)
                except MessageError:
                    errors.append({"index": i, "field": "data", "type": "kayit_buyuk"})
                    continue
                messages.append((TOPIC_RECORD, partition_key(r), value,
                                 [("evren-connector", cred.name.encode()), ("evren-ingested-at", ingested)]))
        if errors:
            raise GatewayError(400, "gecersiz_kayit", "Toplu gönderimdeki kayıtlar reddedildi; hiçbiri alınmadı.",
                               errors[:50])
        if (wait := limiter.take(cred, len(messages))) is not None:
            raise GatewayError(429, "hiz_siniri", "Dakikalık kayıt sınırı aşıldı.",
                               [{"per_minute": cred.per_minute}], headers={"Retry-After": str(int(wait + 0.999))})
        try:
            publisher.publish(messages, timeout=settings.publish_timeout_s)
        except PublishError:
            stats["publish_failed"] += 1
            raise GatewayError(503, "kafka_kullanilamaz", "Kayıtlar olay omurgasına teslim edilemedi; yeniden deneyin.",
                               headers={"Retry-After": "5"}) from None
        stats["accepted"] += len(messages)
        with pool.connection() as conn:
            conn.execute("UPDATE ingest.source_run SET accepted_count = accepted_count + %s WHERE run_id = %s",
                         (len(messages), run_id))
        return {"run_id": str(run_id), "accepted": len(messages)}

    @app.post("/ingest/v1/runs/{run_id}/observations", status_code=202)
    def post_observations(run_id: UUID, body: ObservationBatch, cred: Credential = Depends(credential)) -> dict[str, Any]:
        """Kaynak gözlemleri (V2, ADR-0106) gözlem konusuna. Değerleri bağlayıcı süzer (sır, kısıtlı ve kişisel veri);
        dizinleyici yürürlükteki politikayla yeniden süzer. Geçit PostgreSQL'e değer yazmaz."""
        if len(body.observations) > settings.max_batch:
            raise GatewayError(413, "toplu_buyuk", f"Toplu gönderimde en fazla {settings.max_batch} gözlem olabilir.")
        with pool.connection() as conn, conn.cursor() as cur:
            run = load_run(cur, run_id, cred)
        if run["close_requested_at"] or run["finished_at"]:
            raise GatewayError(409, "calisma_kapali", "Kapanışı istenmiş veya kapanmış çalışmaya gözlem eklenemez.")
        require_source(cred, cred.data_source, "ingest_records")
        errors: list[dict[str, Any]] = []
        messages = []
        for i, doc in enumerate(body.observations):
            if doc.get("data_source") != cred.data_source:
                errors.append({"index": i, "field": "data_source", "type": "kaynak_uyumsuz"})
            elif doc.get("run_id") != str(run_id):
                errors.append({"index": i, "field": "run_id", "type": "calisma_uyumsuz"})
            else:
                try:
                    messages.append((TOPIC_OBSERVATION, observation_key(doc), encode_observation(doc),
                                     [("evren-connector", cred.name.encode())]))
                except MessageError:
                    errors.append({"index": i, "field": "observation", "type": "gozlem_gecersiz"})
        if errors:
            raise GatewayError(400, "gecersiz_gozlem", "Toplu gönderimdeki gözlemler reddedildi; hiçbiri alınmadı.",
                               errors[:50])
        if (wait := limiter.take(cred, len(messages))) is not None:
            raise GatewayError(429, "hiz_siniri", "Dakikalık kayıt sınırı aşıldı.",
                               [{"per_minute": cred.per_minute}], headers={"Retry-After": str(int(wait + 0.999))})
        try:
            publisher.publish(messages, timeout=settings.publish_timeout_s)
        except PublishError:
            stats["publish_failed"] += 1
            raise GatewayError(503, "kafka_kullanilamaz", "Gözlemler olay omurgasına teslim edilemedi; yeniden deneyin.",
                               headers={"Retry-After": "5"}) from None
        stats["observations"] += len(messages)
        return {"run_id": str(run_id), "accepted": len(messages)}

    @app.post("/ingest/v1/runs/{run_id}/profile", status_code=202)
    def post_profile(run_id: UUID, body: ProfileBody, cred: Credential = Depends(credential)) -> dict[str, Any]:
        """Çalışmanın gözlem profili (V2): alan adı ve nesne sayısı, değer yok. Çalışma kaydına bir kez yazılır."""
        encoded = json.dumps(body.profile, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode()) > PROFILE_MAX_BYTES:
            raise GatewayError(413, "profil_buyuk", "Gözlem profili 2 MB'ı aşamaz.")
        if not _check_profile(body.profile):
            raise GatewayError(400, "gecersiz_profil", "Gözlem profili biçimi geçersiz (yalnız alan adı ve sayı).")
        require_source(cred, cred.data_source, "ingest_records")
        with pool.connection() as conn, conn.cursor() as cur:
            run = load_run(cur, run_id, cred)
            if run["close_requested_at"] or run["finished_at"]:
                raise GatewayError(409, "calisma_kapali", "Kapanmış çalışmanın profili yazılamaz.")
            cur.execute("UPDATE ingest.source_run SET observation_profile = %s::jsonb WHERE run_id = %s "
                        "AND observation_profile IS NULL", (encoded, run_id))
            if cur.rowcount == 0:
                raise GatewayError(409, "profil_var", "Bu çalışmanın profili zaten yazıldı.")
        return {"run_id": str(run_id), "accepted": True}

    @app.post("/ingest/v1/runs/{run_id}/complete", status_code=202)
    def complete_run(run_id: UUID, body: RunEnvelope, cred: Credential = Depends(credential)) -> JSONResponse:
        if body.type != "evren.ingest.run.completed.v1":
            raise GatewayError(400, "olay_turu", "Kapanış için evren.ingest.run.completed.v1 gönderin.")
        d = body.data
        if d.run_id != run_id:
            raise GatewayError(400, "calisma_uyumsuz", "Zarftaki çalışma kimliği adresle uyuşmuyor.")
        require_source(cred, d.data_source, "ingest_run_close")
        with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            run = load_run(cur, run_id, cred, lock=True)
            reported = (d.record_count, d.completed, d.error_count)
            if run["close_requested_at"] or run["finished_at"]:
                if (run["reported"], run["reported_completed"], run["reported_errors"]) == reported:
                    return JSONResponse(run_status(run_id, run) | {"replayed": True}, 200)
                raise GatewayError(409, "calisma_kapali", "Çalışmanın kapanışı farklı değerlerle zaten istenmiş.")
            if d.record_count > run["accepted"]:
                raise GatewayError(409, "sayi_uyumsuz", "Bildirilen kayıt sayısı geçide ulaşan kayıt sayısından fazla.",
                                   [{"reported": d.record_count, "accepted": run["accepted"]}])
            cur.execute("""UPDATE ingest.source_run SET reported_count = %s, reported_completed = %s,
                                  reported_error_count = %s, close_requested_at = now() WHERE run_id = %s""",
                        (*reported, run_id))
            cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                        "VALUES (%s, 'ingest_run_close', %s, 'allow', %s)",
                        (cred.principal, f"source_run:{run_id}",
                         Jsonb({"reported": d.record_count, "accepted": run["accepted"], "completed": d.completed,
                                "errors": d.error_count})))
            run = load_run(cur, run_id, cred)
        publish_run_event(body, cred)
        return JSONResponse(run_status(run_id, run) | {"replayed": False}, 202)

    @app.get("/ingest/v1/runs/{run_id}")
    def get_run(run_id: UUID, cred: Credential = Depends(credential)) -> dict[str, Any]:
        with pool.connection() as conn, conn.cursor() as cur:
            return run_status(run_id, load_run(cur, run_id, cred))

    # ------------------------------------------------------------------ IRE uyumlu alım (ADR-0045)
    def ire_parse(payload: Any, data_source: str, cred: Credential, action: str, run_id: UUID) -> Any:
        require_source(cred, data_source, action)
        try:
            return parse_payload(payload, md=md, data_source=data_source, run_id=run_id, now=now(),
                                 max_items=settings.max_batch)
        except IreInputError as exc:
            raise GatewayError(400, "gecersiz_ire", "IRE yükü reddedildi; hiçbir öğe alınmadı.", [exc.detail]) from None

    @app.post("/api/now/identifyreconcile/query")
    def ire_query(payload: Any = Body(...), sysparm_data_source: str = Query(..., min_length=1, max_length=64),
                  cred: Credential = Depends(credential)) -> dict[str, Any]:
        parsed = ire_parse(payload, sysparm_data_source, cred, "ire_query", UUID(int=0))
        return ire_response(parsed, operation="VALIDATED", run_id=None, status_path=None)

    @app.post("/api/now/identifyreconcile")
    def ire_commit(payload: Any = Body(...), sysparm_data_source: str = Query(..., min_length=1, max_length=64),
                   cred: Credential = Depends(credential)) -> dict[str, Any]:
        """Yük tek bir delta çalışması olur: aç → kayıtları Kafka'ya → kapanış iste. Golden record'a yazılmaz;
        uzlaştırıcı kaynak kaydı olarak işler. Kafka teslim edemezse çalışma eksik kapanır (devre kesici)."""
        run_id = uuid4()
        parsed = ire_parse(payload, sysparm_data_source, cred, "ire_ingest", run_id)
        if (wait := limiter.take(cred, len(parsed.records))) is not None:
            raise GatewayError(429, "hiz_siniri", "Dakikalık kayıt sınırı aşıldı.",
                               [f"Dakikada en çok {cred.per_minute} kayıt."],
                               headers={"Retry-After": str(int(wait + 0.999))})
        started = now()
        with pool.connection() as conn, conn.transaction():
            conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, opened_by, notes)
                            VALUES (%s, %s, 'delta', %s, %s, %s)""",
                         (run_id, cred.data_source, started, cred.name, "IRE uyumlu alım (/api/now/identifyreconcile)"))
        ingested = started.isoformat().encode()
        messages = []
        for i, rec in enumerate(parsed.records):
            env = IngestEnvelope(id=f"{run_id}:{i}", source=f"urn:evren:ire:{cred.name}", time=started, data=rec)
            try:
                value = encode_record(env)
            except MessageError:
                close_failed(run_id, cred, len(parsed.records))
                raise GatewayError(400, "kayit_buyuk", "Bir öğe olay boyut sınırını aşıyor; hiçbir öğe alınmadı.",
                                   [f"items[{i}] çok büyük."]) from None
            messages.append((TOPIC_RECORD, partition_key(rec), value,
                             [("evren-connector", cred.name.encode()), ("evren-ingested-at", ingested)]))
        try:
            publisher.publish(messages, timeout=settings.publish_timeout_s)
        except PublishError:
            stats["publish_failed"] += 1
            close_failed(run_id, cred, len(messages))
            raise GatewayError(503, "kafka_kullanilamaz", "Kayıtlar olay omurgasına teslim edilemedi; yeniden deneyin.",
                               ["Hiçbir öğe alınmadı."], headers={"Retry-After": "5"}) from None
        stats["accepted"] += len(messages)
        with pool.connection() as conn, conn.transaction():
            conn.execute("""UPDATE ingest.source_run SET accepted_count = %s, reported_count = %s,
                                   reported_completed = true, reported_error_count = 0, close_requested_at = now()
                             WHERE run_id = %s""", (len(messages), len(messages), run_id))
            conn.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                         "VALUES (%s, 'ire_ingest', %s, 'allow', %s)",
                         (cred.principal, f"source_run:{run_id}",
                          Jsonb({"items": len(messages), "relations": len(parsed.relations),
                                 "data_source": cred.data_source})))
        summary = RunSummary(data_source=cred.data_source, run_id=run_id, mode="delta", completed=True,
                             record_count=len(messages), started_at=started)
        for kind in ("evren.ingest.run.started.v1", "evren.ingest.run.completed.v1"):
            publish_run_event(RunEnvelope(id=f"{run_id}:{kind}", source=f"urn:evren:ire:{cred.name}", time=started,
                                          type=kind, data=summary), cred)
        return ire_response(parsed, operation="QUEUED", run_id=run_id, status_path=f"/ingest/v1/runs/{run_id}")

    def close_failed(run_id: UUID, cred: Credential, n: int) -> None:
        """Teslim edilemeyen IRE çalışması hemen eksik kapanış ister: uzlaştırıcı çalışmayı eksik sayar ve devre kesici
        bu kaynağın yıkıcı işlemlerini durdurur."""
        with pool.connection() as conn:
            conn.execute("""UPDATE ingest.source_run SET reported_count = 0, reported_completed = false,
                                   reported_error_count = %s, close_requested_at = now() WHERE run_id = %s""",
                         (n, run_id))

    app.state.pool, app.state.publisher, app.state.limiter = pool, publisher, limiter
    app.state.beat, app.state.worker_id = beat, worker_id
    return app
