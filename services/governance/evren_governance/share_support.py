"""Paylaşım sözleşmesinin politikaya bağlı değerleri (P2, ADR-0108).

``share_v1.ci_support`` işletim sisteminin katalog adını ve destek sonunu verir; ikisi de kurum politikasına (normalleştirme
ve yaşam sonu kataloğu) bağlıdır ve panelden değişir. Görev çalışanı bunları saatte bir ve yürürlükteki politika
değişince ``gov.ci_support``'a yeniden yazar (``evren_core.share.refresh_support``). Hata turu durdurmaz; tüketici
``computed_at`` ile tazeliği görür.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import psycopg

from evren_core.share import refresh_support

log = logging.getLogger("evren.governance.share")
EVERY_SECONDS = 3600


class SupportRefresher:
    def __init__(self, every: float = EVERY_SECONDS) -> None:
        self.every = every
        self._last = 0.0
        self._md: Any = None

    def run(self, conn: psycopg.Connection[Any], md: Any, totals: dict[str, int], *, force: bool = False) -> None:
        due = force or not self._last or time.monotonic() - self._last >= self.every or md is not self._md
        if not due:
            return
        self._last, self._md = time.monotonic(), md
        try:
            totals["share_support"] = refresh_support(conn, md)
        except psycopg.Error as exc:
            log.warning("paylaşım için destek sonu hesaplanamadı (%s)", type(exc).__name__)
