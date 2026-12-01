"""Maruziyet görevleri (A1.6, F2-12, ADR-0062): kademe eşiğini aşan CI'ın sahibine genel metinli görev.

Görev çalışanı kısıtlı duruş tablosunu okuyamaz; yalnız ``cmdb.ci_exposure_band`` görünümünden CI başına kademeyi
görür (düzey, puan, sayı yok). Akış:

1. **Sağlık:** duruş kaynağı rolünün (``exposure.yaml`` → ``posture_role``) son çalışmaları sağlıklı değilse (devre
   kesici ``OK`` değil veya tamamlanmadı) görev açılmaz ve kademe düştü diye kapanmaz (yalnız emekli CI'ın görevi
   iptal edilir). Eksik veriyle "temiz" denmez.
2. **Açma:** taze gözlemde (``max_age_days``) kademesi eşik ve üstünde olan, emekli olmayan, açık görevi bulunmayan
   CI'lar; önce en yüksek kademe (tur başına ``max_tasks_per_cycle``). Kişi önceki görevi kapattıysa yeni görev ancak
   kapanıştan sonra gelen bir gözlem hâlâ eşiği aşıyorsa açılır; sorumlu reddettiyse sorumlu değişene kadar açılmaz.
3. **Öncelik:** P1.4 matrisi (taşıdığı hizmetin iş kritikliği × kademe); gerekçeden kademeyi ele veren aciliyet
   metni çıkarılır (``redact_priority``).
4. **Kapama:** ``gov.close_exposure_task`` (göç 0061) kararı kendisi doğrular; görev çalışanının görev kararı
   sütunlarına yazma yetkisi yoktur.

Görev başlığı, açıklaması, olayı ve nabız ayrıntısı kısıtlı bilgi taşımaz.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import psycopg

from evren_core.controls import breaker_states
from evren_core.exposure import SEVERITY_OF_BAND, ExposurePolicy, redact_priority
from evren_core.governance import NOT_RETIRED_SQL
from evren_core.metadata import Metadata
from evren_core.priority import services_sql

from .tasks import NoChannel, open_ci_tasks

log = logging.getLogger("evren.governance.exposure")

ACTOR = "evren:maruziyet"
INTERVAL_SECONDS = 300  # kademe tabloyu taramak için sık değil; kaynak çalışması günde birkaç kez


class ExposureTasks:
    def __init__(self, md: Metadata, event: Any, *, interval: float = INTERVAL_SECONDS,
                 policy: ExposurePolicy | None = None) -> None:
        self.md = md
        self._policy = policy
        self.event = event
        self.interval = interval
        self._last = float("-inf")  # hiç çalışmadı: ilk tur makinenin açık kalma süresinden bağımsız
        self.last: dict[str, Any] = {"state": "çalışmadı"}

    @property
    def policy(self) -> ExposurePolicy:
        return self._policy or self.md.exposure_policy

    def health(self, conn: psycopg.Connection[Any]) -> tuple[bool, list[str]]:
        """Duruş kaynağı rolündeki etkin kaynakların son çalışmaları sağlıklı mı? Kaynak yoksa sağlıklı değil."""
        role = self.policy.posture_role
        reg = self.md.sources
        deps = [s.name for s in reg.sources_in_role(role) if reg.writes_posture(s.name)]
        states = breaker_states(conn)
        return bool(deps) and all(states.get(d) == "ok" for d in deps), deps

    def cycle(self, conn: psycopg.Connection[Any], totals: dict[str, int], *, force: bool = False) -> None:
        policy = self.policy
        if not policy.enabled:
            self.last = {"state": "kapalı"}
            return
        if not force and time.monotonic() - self._last < self.interval:
            return
        self._last = time.monotonic()
        healthy, deps = self.health(conn)
        closed, cancelled = self.close(conn, resolve=healthy)
        opened = self.open(conn) if healthy else 0
        totals["exposure_tasks"] = totals.get("exposure_tasks", 0) + opened
        totals["exposure_closed"] = totals.get("exposure_closed", 0) + closed + cancelled
        self.last = {"state": "ok" if healthy else "kesin değil", "opened": opened, "closed": closed,
                     "cancelled": cancelled, "depends_on": deps}
        if not healthy:
            log.info("maruziyet: %s rolünün son çalışması sağlıklı değil; görev açılmadı ve kapanmadı",
                     policy.posture_role)

    # ------------------------------------------------------------------ kapama
    def close(self, conn: psycopg.Connection[Any], *, resolve: bool) -> tuple[int, int]:
        """Açık maruziyet görevleri: kademe düştüyse (sağlıklı veriyle) kapanır, CI emekliyse iptal edilir."""
        p = self.policy
        ids = [r[0] for r in conn.execute(
            "SELECT t.sys_id FROM gov.task t JOIN cmdb.cmdb_ci c ON c.sys_id = t.ci_sys_id "  # noqa: S608  # nosec B608 - sabit koşul
            f"WHERE t.source = 'exposure' AND t.state = 'open' AND (%s OR NOT {NOT_RETIRED_SQL}) ORDER BY t.created_at",
            (resolve,)).fetchall()]
        closed = cancelled = 0
        for task in ids:
            with conn.transaction():
                out = conn.execute("SELECT gov.close_exposure_task(%s, %s, %s)",
                                   (task, p.task_band, p.max_age_days)).fetchone()[0]
            closed += out == "resolved"
            cancelled += out == "cancelled"
        return closed, cancelled

    # ------------------------------------------------------------------ açma
    def candidates(self, conn: psycopg.Connection[Any]) -> list[tuple[Any, ...]]:
        p = self.policy
        return conn.execute(
            f"""SELECT b.ci_sys_id, b.band, c.name, c.owned_by, c.managed_by, c.support_group,
                       (SELECT array[t.assignee_user::text, t.assignee_group::text] FROM gov.task t
                         WHERE t.source = 'exposure' AND t.ci_sys_id = b.ci_sys_id AND t.outcome = 'rejected'
                         ORDER BY t.closed_at DESC LIMIT 1)
                  FROM cmdb.ci_exposure_band b JOIN cmdb.cmdb_ci c ON c.sys_id = b.ci_sys_id
                 WHERE gov.exposure_rank(b.band) <= gov.exposure_rank(%(band)s)
                   AND b.observed_at > now() - make_interval(days => %(age)s)
                   AND {NOT_RETIRED_SQL}
                   AND NOT EXISTS (SELECT 1 FROM gov.task t WHERE t.source = 'exposure' AND t.ci_sys_id = b.ci_sys_id
                                      AND (t.state = 'open' OR t.closed_at >= b.observed_at))
                 ORDER BY gov.exposure_rank(b.band), c.name, b.ci_sys_id
                 LIMIT %(limit)s""",  # noqa: S608  # nosec B608 - sabit koşul, değerler parametre
            {"band": p.task_band, "age": p.max_age_days, "limit": p.max_tasks_per_cycle}).fetchall()

    def priorities(self, conn: psycopg.Connection[Any], rows: list[tuple[Any, ...]]) -> dict[str, dict[str, Any]]:
        policy = self.md.priority_policy
        if not policy.enabled or not rows:
            return {}
        query, params = services_sql(self.md, policy)
        found: dict[str, list[dict[str, Any]]] = {}
        for start, sid, sname, cls, crit, depth in conn.execute(
                query, {**params, "starts": [r[0] for r in rows]}).fetchall():
            found.setdefault(start, []).append({"sys_id": sid, "name": sname, "class": cls, "criticality": crit,
                                                "depth": depth})
        return {ci: redact_priority(policy.decide(SEVERITY_OF_BAND[band], found.get(ci, []),
                                                  rule_due_days=self.policy.due_for(band)))
                for ci, band, *_ in rows}

    def open(self, conn: psycopg.Connection[Any]) -> int:
        p = self.policy
        rows = self.candidates(conn)
        if not rows:
            return 0
        prios = self.priorities(conn, rows)
        by_band: dict[str, list[dict[str, Any]]] = {}
        for ci, band, name, owned, managed, group, rejected in rows:
            prio = prios.get(ci)
            by_band.setdefault(band, []).append({
                "ci": ci, "owned_by": owned, "managed_by": managed, "support_group": group,
                "source_ref": None, "dedup_key": f"exposure:{ci}", "title": f"{p.task_title} — {name}",
                "priority": prio,
                "description": "\n\n".join(x for x in ((prio or {}).get("text", ""), p.task_instructions) if x),
                "skip_if": (lambda who, rej=rejected: rej is not None and [who.user, who.group] == list(rej))})
        opened = 0
        for band, items in by_band.items():
            try:
                with conn.transaction():
                    res = open_ci_tasks(conn, items, kind="finding", source="exposure", due_days=p.due_for(band),
                                        channel=p.channel, actor=ACTOR, event=self.event,
                                        event_detail={"via": "exposure"})
            except NoChannel:
                log.warning("maruziyet: etkin görev kanalı yok (%s); görev açılmadı", p.channel or "varsayılan")
                return opened
            opened += len(res.created)
        return opened
