"""Taban çizgisinin kopyası (B1, F1-49, ADR-0104).

Tabanın içeriği değişim geçmişinden yeniden kurulur; geçmişin çevrimiçi saklama süresi dolunca (ADR-0058) taban anından
sonraki değişiklikler arşive gider ve geri sarma imkânsızlaşır. Görev çalışanı, saklama sınırına ``MARGIN_DAYS`` kalan
etkin tabanın içeriğini geçmişten kurar, **özet tutarsa** sıkıştırılmış kopyasını yazar (bir kez). Özet tutmazsa kopya
yazılmaz (yanlış içerik kanıt olamaz) ve sayılır; karşılaştırma da aynı durumu ``verified: false`` ile söyler.
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from evren_core.baseline import HistoryTooLarge, compress, content_digest, reconstruct
from evren_core.retention import add_months, month_start

log = logging.getLogger("evren.governance.baselines")
EVERY_SECONDS = 3600
#: Saklama sınırından bu kadar gün önce kopya alınır (görev çalışanı bir süre durmuş olsa da yetişir)
MARGIN_DAYS = 45
BATCH = 200


def purge_date(taken_at: datetime, online_months: int) -> datetime:
    """Taban anının ayındaki değişikliklerin çevrimiçi geçmişten kalkabileceği ilk an (``retention.due_months``)."""
    return add_months(month_start(taken_at), online_months + 1)


class BaselineKeeper:
    def __init__(self, metadata: Any, every: float = EVERY_SECONDS) -> None:
        self.metadata = metadata
        self.every = every
        self._last = 0.0

    def run(self, conn: psycopg.Connection[Any], totals: dict[str, int], *, force: bool = False,
            now: datetime | None = None) -> None:
        if not force and self._last and time.monotonic() - self._last < self.every:
            return
        self._last = time.monotonic()
        policy = self.metadata.retention_policy.get("audit.ci_change")
        if policy is None or not policy.online_months:
            return
        now = now or datetime.now(UTC)
        # Kopyası gereken en geç an: bu andan önce alınmış tabanların ayı yakında çevrimiçi geçmişten kalkar
        latest = month_start(add_months(now + timedelta(days=MARGIN_DAYS), -(policy.online_months + 1)))
        latest = add_months(latest, 1)
        try:
            rows = conn.execute("""SELECT sys_id, taken_at, members, digest FROM gov.baseline
                                    WHERE snapshot IS NULL AND state <> 'retired' AND taken_at < %s
                                    ORDER BY taken_at LIMIT %s""", (latest, BATCH)).fetchall()
        except psycopg.Error as exc:
            log.warning("taban kopyası sınaması yapılamadı (%s)", type(exc).__name__)
            return
        for sid, taken_at, members, digest in rows:
            try:
                with conn.transaction():
                    content = reconstruct(conn, self.metadata, members, taken_at)
                    if content_digest(content) != digest:
                        totals["baseline_unverified"] = totals.get("baseline_unverified", 0) + 1
                        log.warning("taban %s geçmişten kurulamadı: özet tutmuyor; kopya yazılmadı", sid)
                        continue
                    conn.execute("UPDATE gov.baseline SET snapshot = %s, snapshot_at = now() WHERE sys_id = %s "
                                 "AND snapshot IS NULL", (compress(content), sid))
                totals["baseline_snapshots"] = totals.get("baseline_snapshots", 0) + 1
            except (psycopg.Error, HistoryTooLarge) as exc:
                log.warning("taban %s kopyası alınamadı (%s)", sid, type(exc).__name__)
