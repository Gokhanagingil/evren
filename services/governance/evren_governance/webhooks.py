"""Olay aboneliği teslimi (A1.3, F2-06, ADR-0059): olay kaydından abonelere dağıtım ve imzalı teslim.

Görev çalışanının tek etkin örneğinde çalışır (ADR-0057): aynı teslim iki örnekten gitmez.

1. **Dağıtım:** ``events.outbox``'ta dağıtılmamış olaylar (``fanout_at IS NULL``) kimlik sırasıyla alınır. Etkin
   abonelikler için olay türü, sınıf süzgeci ve bağlı rolün koşulsuz okuma izni denetlenir; uyan olaylar en çok 100'lük
   teslimlere bölünür ve olaylar dağıtılmış işaretlenir. Abonelik yoksa da işaretlenir (dizin küçük kalır).
2. **Teslim:** zamanı gelen teslimler abonelik sırasıyla gönderilir. Gövde olay kaydından yeniden üretilir; rol
   izinleri o anki hâliyle yeniden uygulanır (izin daralmışsa olay gitmez). İmza sırrı anahtar dosyasıyla çözülür.
   Başarısızlıkta teslim ve abonelik üstel geri çekilir; art arda ``SUSPEND_AFTER`` başarısızlıkta veya kalıcı
   hatada (yasak adres) abonelik askıya alınır, uyarı açılır. Bir abonelikte hata olunca o turda sonraki teslimleri
   beklenir (sıra korunur).
3. **Temizlik:** süresi dolan teslim kayıtları ``events.webhook_prune`` ile silinir (ADR-0058).
"""
from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import psycopg

from evren_core.authz import SENSITIVITY_RANK, Authorizer
from evren_core.messaging import outbox_message
from evren_core.metadata import Metadata
from evren_core.search import hidden_fields
from evren_core.webhooks import (
    EVENT_TYPES,
    SUSPEND_AFTER,
    AddressPolicy,
    PinnedHttpsTransport,
    SecretBox,
    SimulatedReceiver,
    WebhookError,
    batch_body,
    chunk_events,
    next_delay,
    ping_event,
    role_view,
    signed_headers,
)

__all__ = ["WebhookDispatcher"]

log = logging.getLogger("evren.governance.webhooks")


class WebhookDispatcher:
    def __init__(self, metadata: Metadata, *, transport: Any, box: SecretBox | None, fanout_batch: int = 1000,
                 fanout_rounds: int = 5, send_limit: int = 200, per_subscription: int = 20) -> None:
        self.md = metadata
        self.hidden = hidden_fields(metadata)
        self.authz = Authorizer(metadata.hierarchy, ttl_seconds=30)
        self.transport = transport
        self.box = box
        self.fanout_batch, self.fanout_rounds = fanout_batch, fanout_rounds
        self.send_limit, self.per_subscription = send_limit, per_subscription

    @classmethod
    def from_config(cls, config: Any, metadata: Metadata) -> WebhookDispatcher:
        try:
            box = SecretBox.from_file(config.webhook_key_file)
        except WebhookError as exc:  # çalışan durmaz; teslim kapalı kalır, nabızda görünür
            log.error("webhook teslimi kapalı: %s", exc)
            box = None
        policy = AddressPolicy.from_text(config.webhook_allowed_hosts)
        transport = SimulatedReceiver() if config.webhook_simulate else PinnedHttpsTransport(
            policy, ca_file=config.webhook_ca_file)
        return cls(metadata, transport=transport, box=box)

    @property
    def mode(self) -> str:
        if self.box is None:
            return "kapalı (anahtar yok)"
        return "simülatör" if isinstance(self.transport, SimulatedReceiver) else "açık"

    # ------------------------------------------------------------------ görünürlük
    def _readable(self, conn: psycopg.Connection[Any], role: str, cls: str | None) -> tuple[bool, int]:
        if not cls:
            return False, 0
        grant = self.authz.grant(self.authz.permissions(conn, frozenset([role])), cls, "read")
        return grant.allowed, SENSITIVITY_RANK.get(grant.max_sensitivity, 0)

    def _in_classes(self, cls: str | None, classes: list[str]) -> bool:
        if not classes:
            return True
        if not cls or cls not in self.md.hierarchy:
            return False
        return cls in classes or any(c in classes for c in self.md.hierarchy.ancestors(cls))

    def _field_rank(self, cls: str) -> Any:
        fields = self.md.fields_of(cls) if cls in self.md.hierarchy else {}
        return lambda name: SENSITIVITY_RANK.get(fields.get(name, {}).get("sensitivity", "internal"), 3)

    @staticmethod
    def _classes(conn: psycopg.Connection[Any], rows: list[Any]) -> dict[int, str | None]:
        out = {r[0]: (r[3] or {}).get("class") for r in rows}
        missing = list({r[2] for r in rows if not out[r[0]]})
        if missing:
            found = dict(conn.execute("SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s)",
                                      (missing,)).fetchall())
            for r in rows:
                out[r[0]] = out[r[0]] or found.get(r[2])
        return out

    # ------------------------------------------------------------------ dağıtım
    def fanout(self, conn: psycopg.Connection[Any]) -> tuple[int, int]:
        """(işaretlenen olay, açılan teslim). Duraklatılmış ve askıdaki abonelik de teslim alır ama gönderilmez:
        olaylar birikir, sürdürülünce sırayla gider (en az bir kez; olay kaydının saklama süresi içinde)."""
        subs = conn.execute("SELECT sys_id, role, event_types, classes FROM events.webhook_subscription").fetchall()
        marked = created = 0
        for _ in range(self.fanout_rounds):
            with conn.transaction():
                rows = conn.execute("""SELECT id, event_type, aggregate_id, payload FROM events.outbox
                                        WHERE fanout_at IS NULL ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""",
                                    (self.fanout_batch,)).fetchall()
                if not rows:
                    break
                wanted = [r for r in rows if r[1] in EVENT_TYPES]
                per_sub: dict[str, list[int]] = defaultdict(list)
                if subs and wanted:
                    classes = self._classes(conn, wanted)
                    for sid, role, types, sub_classes in subs:
                        for r in wanted:
                            cls = classes[r[0]]
                            if (r[1] in types and self._in_classes(cls, list(sub_classes or []))
                                    and self._readable(conn, role, cls)[0]):
                                per_sub[sid].append(r[0])
                for sid, ids in per_sub.items():
                    for part in chunk_events(ids):
                        conn.execute("""INSERT INTO events.webhook_delivery (subscription, kind, event_ids, event_count)
                                        VALUES (%s, 'events', %s, %s)""", (sid, part, len(part)))
                        created += 1
                conn.execute("UPDATE events.outbox SET fanout_at = now() WHERE id = ANY(%s)", ([r[0] for r in rows],))
                marked += len(rows)
            if len(rows) < self.fanout_batch:
                break
        return marked, created

    # ------------------------------------------------------------------ teslim
    def _body(self, conn: psycopg.Connection[Any], sub: dict[str, Any], kind: str,
              ids: list[int]) -> tuple[str, bytes | None]:
        if kind == "ping":
            return "ok", batch_body([ping_event(sub["sys_id"], datetime.now(UTC))])
        rows = conn.execute("""SELECT id, aggregate_type, aggregate_id, event_type, payload, created_at FROM events.outbox
                                WHERE id = ANY(%s) ORDER BY id""", (ids,)).fetchall()
        if not rows:
            return "expired", None
        cols = ("id", "aggregate_type", "aggregate_id", "event_type", "payload", "created_at")
        rowmaps = [dict(zip(cols, r, strict=True)) for r in rows]
        classes = self._classes(conn, [(r["id"], r["event_type"], r["aggregate_id"], r["payload"]) for r in rowmaps])
        events = []
        for r in rowmaps:
            cls = classes[r["id"]]
            readable, rank = self._readable(conn, sub["role"], cls)
            if not self._in_classes(cls, list(sub["classes"] or [])):
                readable = False
            event = json.loads(outbox_message(r, self.hidden)[2])
            view = role_view(event, readable=readable, max_rank=rank, field_rank=self._field_rank(cls or ""))
            if view is not None:
                events.append(view)
        return ("ok", batch_body(events)) if events else ("skipped", None)

    def send(self, conn: psycopg.Connection[Any]) -> dict[str, int]:
        out = {"delivered": 0, "failed": 0, "skipped": 0, "expired": 0, "suspended": 0}
        if self.box is None:
            return out
        # Süresi geçen eski sır (R1.4) temizlenir: artık imzalanmaz
        conn.execute("""UPDATE events.webhook_subscription SET previous_secret_enc = NULL, previous_secret_until = NULL
                         WHERE previous_secret_until <= now()""")
        cols = ("id", "subscription", "kind", "event_ids", "attempts", "url", "role", "secret_enc", "failures", "name",
                "classes", "previous_enc")
        rows = [dict(zip(cols, r, strict=True)) for r in conn.execute(
            """SELECT d.id, d.subscription, d.kind, d.event_ids, d.attempts, s.url, s.role, s.secret_enc, s.failures,
                      s.name, s.classes,
                      CASE WHEN s.previous_secret_until > now() THEN s.previous_secret_enc END
                 FROM events.webhook_delivery d JOIN events.webhook_subscription s ON s.sys_id = d.subscription
                WHERE d.status = 'pending' AND d.next_try_at <= now() AND s.status = 'active'
                  AND (s.next_try_at IS NULL OR s.next_try_at <= now())
                ORDER BY d.subscription, d.id LIMIT %s""", (self.send_limit,)).fetchall()]
        by_sub: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            by_sub[r["subscription"]].append(r)
        for sid, items in by_sub.items():
            try:
                secret = self.box.open(items[0]["secret_enc"])
                previous = self.box.open(items[0]["previous_enc"]) if items[0]["previous_enc"] else None
            except WebhookError as exc:
                self._suspend(conn, sid, str(exc))
                out["suspended"] += 1
                continue
            failures = items[0]["failures"]
            for d in items[:self.per_subscription]:
                sub = {"sys_id": sid, "role": d["role"], "classes": d["classes"]}
                state, body = self._body(conn, sub, d["kind"], list(d["event_ids"]))
                if body is None:
                    conn.execute("UPDATE events.webhook_delivery SET status = %s, last_error = %s WHERE id = %s",
                                 (state, "Olaylar artık olay kaydında yok (saklama süresi doldu)" if state == "expired"
                                  else "Rolün okuyabileceği olay kalmadı", d["id"]))
                    out[state] += 1
                    continue
                ok, code, error, ms, permanent = self._post(d["url"], secret, f"dlv_{d['id']}", body, previous)
                attempts = d["attempts"] + 1
                if ok:
                    conn.execute("""UPDATE events.webhook_delivery SET status = 'delivered', attempts = %s,
                                           last_status = %s, last_error = NULL, duration_ms = %s, delivered_at = now()
                                     WHERE id = %s""", (attempts, code, ms, d["id"]))
                    conn.execute("""UPDATE events.webhook_subscription SET failures = 0, last_success_at = now(),
                                           next_try_at = NULL, last_error = NULL WHERE sys_id = %s""", (sid,))
                    failures = 0
                    out["delivered"] += 1
                    continue
                failures += 1
                out["failed"] += 1
                conn.execute("""UPDATE events.webhook_delivery SET attempts = %s, last_status = %s, last_error = %s,
                                       duration_ms = %s, next_try_at = now() + %s WHERE id = %s""",
                             (attempts, code, error, ms, next_delay(attempts), d["id"]))
                if permanent or failures >= SUSPEND_AFTER:
                    self._suspend(conn, sid, error)
                    out["suspended"] += 1
                else:
                    conn.execute("""UPDATE events.webhook_subscription SET failures = %s, last_failure_at = now(),
                                           last_error = %s, next_try_at = now() + %s WHERE sys_id = %s""",
                                 (failures, error, next_delay(failures), sid))
                break  # sıra korunur: bu abonelik bir sonraki denemeye kadar bekler
        return out

    def _post(self, url: str, secret: str, msg_id: str, body: bytes,
              previous: str | None = None) -> tuple[bool, int | None, str | None, int, bool]:
        """(başarılı, durum kodu, hata, süre ms, kalıcı hata mı)."""
        t0 = time.monotonic()
        try:
            resp = self.transport.post(url, signed_headers(secret, msg_id, int(time.time()), body, previous), body)
        except WebhookError as exc:
            return False, None, str(exc)[:300], int((time.monotonic() - t0) * 1000), not exc.retryable
        ms = int((time.monotonic() - t0) * 1000)
        if 200 <= resp.status < 300:
            return True, resp.status, None, ms, False
        if resp.status == 410:  # Standard Webhooks: alıcı bu uç noktayı kapattı; yeniden denenmez (R1.4)
            return False, 410, "Alıcı 410 döndü: uç nokta kapatılmış; abonelik askıya alındı", ms, True
        if 300 <= resp.status < 400:
            return False, resp.status, "Alıcı yönlendirme döndü (yönlendirme izlenmez; adresi güncelleyin)", ms, False
        return False, resp.status, f"Alıcı {resp.status} döndü", ms, False

    @staticmethod
    def _suspend(conn: psycopg.Connection[Any], sid: str, error: str | None) -> None:
        conn.execute("""UPDATE events.webhook_subscription SET status = 'suspended', suspended_at = now(),
                               failures = failures + 1, last_failure_at = now(), last_error = %s WHERE sys_id = %s""",
                     ((error or "")[:300] or None, sid))
        log.warning("webhook aboneliği askıya alındı: %s", sid)

    # ------------------------------------------------------------------ tur
    def cycle(self, conn: psycopg.Connection[Any], totals: dict[str, int]) -> None:
        marked, created = self.fanout(conn)
        sent = self.send(conn)
        pruned = conn.execute("SELECT events.webhook_prune()").fetchone()[0]  # type: ignore[index]
        totals.update({"webhook_events": marked, "webhook_batches": created, "webhook_delivered": sent["delivered"],
                       "webhook_failed": sent["failed"], "webhook_suspended": sent["suspended"],
                       "webhook_pruned": int(pruned or 0)})
