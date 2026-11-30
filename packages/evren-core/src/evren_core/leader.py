"""Tek etkin örnek (A1.1, ADR-0057): yan etkisi dışarıya giden çalışanlar (ServiceNow'a yazma, e-posta ve Teams
teslimi) aynı anda tek örnekle çalışır; diğer örnekler sıcak yedek olarak bekler.

PostgreSQL'in oturum düzeyindeki danışma kilidi kullanılır: etkin örneğin bağlantısı koparsa (süreç öldü, düğüm
gitti, yük devri) kilit kendiliğinden bırakılır ve bekleyen örnek sonraki turunda devralır. Ek bir koordinasyon
servisi (etcd, ZooKeeper) gerekmez. Kilit yeniden girişli olduğu için aynı oturumda bir kez istenir.
"""
from __future__ import annotations

from typing import Any

__all__ = ["GOVERNANCE_LOCK", "SN_SYNC_LOCK", "LeaderLock"]

GOVERNANCE_LOCK = 0x45564756  # "EVGV"
SN_SYNC_LOCK = 0x45565353     # "EVSS"


class LeaderLock:
    def __init__(self, key: int) -> None:
        self.key = key
        self._pid: int | None = None
        self.standby = False

    def acquire(self, conn: Any) -> bool:
        """Bu örnek etkin mi? Bağlantı (oturum) değişince kilit yeniden istenir."""
        pid = conn.info.backend_pid
        if self._pid != pid:
            got = conn.execute("SELECT pg_try_advisory_lock(%s)", (self.key,)).fetchone()[0]
            self._pid = pid if got else None
        self.standby = self._pid != pid
        return not self.standby

    @property
    def role(self) -> str:
        return "standby" if self.standby else "active"
