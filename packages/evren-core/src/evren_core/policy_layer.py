"""Yürürlükteki kurum politikası (Z1.3/Z1.3b, ADR-0067): her servis için ortak katman.

Politika değişikliği yayınlanınca hemen geçerlidir: dağıtılmış metadata'nın üzerine yayınlanmış ama bu sürümde henüz
dağıtılmamış politika setleri (yalnız ``set_policy``; yayın sırasıyla) uygulanır. Değişiklik dosyası PR ile eklenip
dağıtılınca set dağıtılmış sayılır ve katmandan düşer (aynı içerik dosyadan gelir).

API, görev çalışanı ve uzlaştırıcı aynı sınıfı kullanır: politikayı okuyan her servis aynı değeri görür. Sonuç, bekleyen
set kimlikleriyle önbelleklenir; her çağrıda tek bir küçük sorgu çalışır. Katman uygulanamazsa (beklenmez: her yayın
doğrulanır) dağıtılmış metadata kullanılır ve uyarı günlüğe yazılır.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from .changeset import POLICY_OPERATIONS, Change, ChangeError, apply_changes

__all__ = ["PolicyLayer"]

log = logging.getLogger("evren.policy")

# Dar görünüm (göç 0065): yalnız yayınlanmış set_policy işlemleri (API, görev çalışanı, uzlaştırıcı aynı sorgu)
_PENDING = """SELECT change_set FROM meta.policy_in_force WHERE NOT (artifact_name = ANY(%(applied)s))
               GROUP BY change_set, published_on ORDER BY published_on, change_set"""
_CHANGES = """SELECT target_table, target_element, payload FROM meta.policy_in_force
               WHERE change_set = ANY(%(ids)s::bpchar[]) ORDER BY published_on, change_set, sequence"""


class PolicyLayer:
    def __init__(self, base: Any) -> None:
        self.base = base
        self._key: tuple[str, ...] = ()
        self._md = base
        self._lock = threading.Lock()

    def pending(self, conn: Any) -> list[str]:
        """Yayınlanmış ama dağıtılmamış politika setleri (yayın sırasıyla)."""
        return [r[0] for r in conn.execute(_PENDING, {"applied": sorted(self.base.applied_changes)}).fetchall()]

    def current(self, conn: Any) -> Any:
        """Dağıtılmış metadata + yürürlükteki politika setleri."""
        ids = tuple(self.pending(conn))
        if not ids:
            return self.base
        if ids == self._key:
            return self._md
        changes = [Change(POLICY_OPERATIONS[0], t, e, p) for t, e, p in conn.execute(
            _CHANGES, {"ids": list(ids)}).fetchall()]
        try:
            md = apply_changes(self.base, changes)
        except ChangeError as exc:  # pragma: no cover - yayınlanmış setler doğrulanmıştır
            log.warning("yürürlükteki politika uygulanamadı, dağıtılmış değer kullanılıyor: %s", exc)
            return self.base
        with self._lock:
            self._key, self._md = ids, md
        return md
