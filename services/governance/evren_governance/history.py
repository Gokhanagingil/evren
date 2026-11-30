"""Değişim geçmişinin bakımı (A1.2, F2-10, ADR-0058): aylık bölümlerin önceden açılması ve süresi dolmuş
yayımlanmış olayların temizliği.

İkisi de veritabanındaki denetimli işlevlerle yapılır (``audit.history_ensure_partitions``,
``events.outbox_prune``); görev çalışanı DDL veya silme yetkisi taşımaz. Saatte bir çalışır; görev çalışanı tek
etkin örnekle çalıştığı için iki örnek aynı bölümü açmaya çalışmaz (işlev ayrıca danışma kilidi alır).
Arşivleme ve süresi dolan geçmişin kaldırılması burada değildir: şifreli arşiv ve anahtar yalnızca arşiv aracındadır
(``tools/backup.py history-archive``).
"""
from __future__ import annotations

import logging
import time
from typing import Any

import psycopg

__all__ = ["HistoryKeeper"]

log = logging.getLogger("evren.governance.history")
EVERY_SECONDS = 3600


class HistoryKeeper:
    def __init__(self, every: float = EVERY_SECONDS) -> None:
        self.every = every
        self._last = 0.0

    def due(self) -> bool:
        return time.monotonic() - self._last >= self.every or self._last == 0.0

    def run(self, conn: psycopg.Connection[Any], totals: dict[str, int], *, force: bool = False) -> None:
        if not (force or self.due()):
            return
        self._last = time.monotonic()
        try:
            created = conn.execute("SELECT partition_name, rescued FROM audit.history_ensure_partitions()").fetchall()
            pruned = conn.execute("SELECT events.outbox_prune()").fetchone()[0]  # type: ignore[index]
        except psycopg.Error as exc:
            log.warning("geçmiş bakımı yapılamadı: %s", type(exc).__name__)
            totals["history_failed"] = totals.get("history_failed", 0) + 1
            return
        for name, rescued in created:
            log.info("değişim geçmişi bölümü açıldı: %s%s", name,
                     f" (varsayılan bölümden {rescued} kayıt taşındı)" if rescued else "")
        totals["partitions_created"] = len(created)
        totals["outbox_pruned"] = int(pruned or 0)
