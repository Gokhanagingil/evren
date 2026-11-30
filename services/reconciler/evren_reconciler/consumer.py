"""Alım tüketicisi (U2, ADR-0017) — ``evren.ingest.record.v1`` → kimlik çözümleme ve uzlaştırma → golden record.

Teslim garantisi: **en az bir kez** okunur, etkisi **bir kez** olur.

* Toplu okuma ``tx_batch`` kayıtlık (varsayılan 20) veritabanı işlemleriyle uygulanır; her kayıt kendi kayıt
  noktasındadır (SAVEPOINT), hatalı kayıt yalnız kendini geri alır ve DLQ'ya gider. Kayıt başına işlem onayı (fsync)
  yerine 20 kayıtta bir onay: günlük tekrarlarda yaklaşık iki kat hız. İşlem kısa tutulur, çünkü kayıtların CI satırı ve
  kimlik kilitleri işlem sonuna kadar tutulur; paralel tüketicilerde 200 kayıtlık işlem birinci gün yüklemesini
  sıraya sokar (yük testi: 4 çalışanla 105 → 420 kayıt/sn; docs/12).
* Ofsetler yalnızca kaydın işlemi tamamlanınca saklanır. Çökme veya yeniden dengeleme sonrası aynı kayıtlar
  yeniden gelebilir; içerik özeti aynı olduğundan "değişmedi" yolundan geçer ve çalışma sayaçları kaynak kayıtlarından
  hesaplandığı için iki kez sayılmaz. Geri alınan toplu okumadaki zehirli mesaj DLQ'da ikinci kez görülebilir
  (başlıktaki bölüm/ofset aynıdır).
* Geçici hatada (kilitlenme, bağlantı) o işlem geri alınır ve her bölüm işlenmemiş ilk mesajına geri sarılır. Sonraki
  okuma kayıt başına işlemle yapılır (ilerleme güvencesi: başka bir tüketiciyle kilitlenen toplu işlem
  aynı toplulukta yeniden kilitlenmez); başarılı okumadan sonra toplu işleme dönülür.
* Sözleşmeye uymayan (zehirli) mesaj kuyruğu kilitlemez: değiştirilmeden ``evren.dlq.v1``'e, nedeni başlıkta
  yazılır ve geçilir. Beklenmeyen hata da hata kimliğiyle DLQ'ya gider (ayrıntı günlükte).
* Geçici DLQ hatası da aynı yoldan yeniden denenir (üstel bekleme; kayıp yok).
* Tüketici kaydın çalışmasını doğrular: çalışma yoksa veya başka kaynağa aitse DLQ (geçidi atlatma girişimi).
"""
from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from evren_core.kafka_client import Publisher, PublishError
from evren_core.messaging import TOPIC_DLQ, TOPIC_RECORD, MessageError, decode_record, dlq_headers
from evren_core.sources import SourceRegistryError

from .store import ReconcilerStore

__all__ = ["IngestConsumer", "TransientError"]

log = logging.getLogger("evren.reconciler.consumer")


class TransientError(RuntimeError):
    """Geçici sorun (veritabanı veya DLQ): mesaj işlenmedi, yeniden denenecek."""


@dataclass
class Counters:
    processed: int = 0
    dead_lettered: int = 0
    retried: int = 0


class IngestConsumer:
    """Kafka tüketicisi + DLQ üreticisi + uzlaştırıcı deposu. Kafka nesneleri dışarıdan verilir (testte taklit)."""

    def __init__(self, store: ReconcilerStore, consumer: Any, dlq: Publisher, *, batch: int = 200, tx_batch: int = 20,
                 poll_timeout: float = 1.0, topic_partition: Callable[[str, int, int], Any] | None = None) -> None:
        self.store = store
        self.consumer = consumer
        self.dlq = dlq
        self.batch = batch
        self.tx_batch = max(tx_batch, 1)
        self.poll_timeout = poll_timeout
        self.counters = Counters()
        self.single = False  # geçici hatadan sonraki okuma kayıt başına işlemle (ilerleme güvencesi)
        self._run_sources: dict[uuid.UUID, str] = {}
        self._tp = topic_partition or _confluent_tp

    def subscribe(self) -> None:
        self.consumer.subscribe([TOPIC_RECORD])

    # ------------------------------------------------------------------ tek mesaj
    def handle(self, msg: Any) -> str:
        """``processed`` | ``dlq``; geçici sorunda ``TransientError``."""
        try:
            env = decode_record(msg.value(), msg.key())
        except MessageError as exc:
            return self._dead_letter(msg, str(exc))
        rec = env.data
        try:
            owner = self._run_source(rec.run_id)
        except psycopg.OperationalError as exc:
            raise TransientError(type(exc).__name__) from None
        if owner is None:
            return self._dead_letter(msg, "Çalışma bulunamadı (geçit dışından yazım?)")
        if owner != rec.data_source:
            return self._dead_letter(msg, "Çalışma başka veri kaynağına ait")
        try:
            with self.store.conn.transaction():  # kayıt noktası: hatalı kayıt yalnız kendini geri alır
                self.store.apply(rec)
        except psycopg.OperationalError as exc:
            raise TransientError(type(exc).__name__) from None
        except (psycopg.Error, SourceRegistryError, ValueError, KeyError, TypeError) as exc:
            error_id = uuid.uuid4().hex[:12]
            log.error("Kayıt uygulanamadı (hata kimliği %s): %s %s:%s", error_id, type(exc).__name__,
                      rec.data_source, rec.source_key, exc_info=exc)
            return self._dead_letter(msg, f"Uygulanamadı: {type(exc).__name__}", error_id=error_id)
        return "processed"

    def _run_source(self, run_id: uuid.UUID) -> str | None:
        if run_id not in self._run_sources:
            with self.store.conn.cursor() as cur:
                cur.execute("SELECT data_source FROM ingest.source_run WHERE run_id = %s", (run_id,))
                row = cur.fetchone()
            if row is None:
                return None
            if len(self._run_sources) > 10_000:
                self._run_sources.clear()
            self._run_sources[run_id] = row[0]
        return self._run_sources[run_id]

    def _dead_letter(self, msg: Any, reason: str, *, error_id: str | None = None) -> str:
        headers = dlq_headers(reason, origin_topic=msg.topic(), partition=msg.partition(), offset=msg.offset(),
                              error_id=error_id)
        try:
            self.dlq.publish([(TOPIC_DLQ, msg.key() or b"", msg.value() or b"", headers)], timeout=15)
        except PublishError:
            raise TransientError("DLQ yazılamadı") from None
        log.warning("DLQ: %s (bölüm %s ofset %s)", reason, msg.partition(), msg.offset())
        return "dlq"

    # ------------------------------------------------------------------ döngü
    def poll_once(self) -> int:
        """Bir toplu okuma: ``tx_batch`` kayıtlık işlemlerle uygulanır, ofsetler işlem tamamlanınca saklanır
        (``single``: kayıt başına işlem). Geçici hatada o işlem geri alınır ve geri sarılır."""
        msgs = []
        for msg in self.consumer.consume(num_messages=self.batch, timeout=self.poll_timeout):
            err = msg.error()
            if err is not None:
                log.warning("Kafka mesaj hatası: %s", err)
                continue
            msgs.append(msg)
        if not msgs:
            return 0
        if self.single:
            return self._one_by_one(msgs)
        for start in range(0, len(msgs), self.tx_batch):
            group = msgs[start:start + self.tx_batch]
            results: list[str] = []
            try:
                with self.store.conn.transaction():
                    for msg in group:
                        results.append(self.handle(msg))
            except (TransientError, psycopg.OperationalError) as exc:
                self._rewind(msgs[start:])
                self.single = True
                raise TransientError(str(exc) or type(exc).__name__) from None
            for msg in group:
                self.consumer.store_offsets(message=msg)
            self._count(results)
        return len(msgs)

    def _one_by_one(self, msgs: list[Any]) -> int:
        for i, msg in enumerate(msgs):
            try:
                with self.store.conn.transaction():
                    result = self.handle(msg)
            except (TransientError, psycopg.OperationalError) as exc:
                self._rewind(msgs[i:])
                raise TransientError(str(exc) or type(exc).__name__) from None
            self.consumer.store_offsets(message=msg)
            self._count([result])
        self.single = False
        return len(msgs)

    def _rewind(self, msgs: list[Any]) -> None:
        """Her bölümü, işlenmemiş ilk mesajına geri sarar."""
        self.counters.retried += 1
        first: dict[tuple[str, int], int] = {}
        for m in msgs:
            key = (m.topic(), m.partition())
            first[key] = min(first.get(key, m.offset()), m.offset())
        for (topic, partition), offset in first.items():
            self.consumer.seek(self._tp(topic, partition, offset))

    def _count(self, results: list[str]) -> None:
        self.counters.processed += results.count("processed")
        self.counters.dead_lettered += results.count("dlq")

    def serve(self, stop: threading.Event, *, on_cycle: Callable[[int], None] | None = None) -> None:
        backoff = 1.0
        while not stop.is_set():
            try:
                n = self.poll_once()
                backoff = 1.0
                if on_cycle:
                    on_cycle(n)
            except TransientError as exc:
                log.warning("geçici hata (%s); %.0f sn sonra yeniden denenecek", exc, backoff)
                stop.wait(backoff)
                backoff = min(backoff * 2, 60.0)
                if on_cycle:
                    on_cycle(0)


def _confluent_tp(topic: str, partition: int, offset: int) -> Any:
    from confluent_kafka import TopicPartition

    return TopicPartition(topic, partition, offset)

