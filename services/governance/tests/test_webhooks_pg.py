"""Olay aboneliği teslimi (A1.3, ADR-0059): olay kaydından dağıtım, toplu ve imzalı teslim, rol görünürlüğü (sınıf
reddi, hassasiyet), geri çekilme ve askıya alma, yasak adres, izin daralması, sınama, yeniden gönderme, süresi dolan
olay. Görev çalışanı rolüyle; her test tek işlemde çalışır ve geri alınır. Alıcı bellek içi simülatördür."""
from __future__ import annotations

import uuid

import psycopg
import pytest
from cryptography.fernet import Fernet

from evren_core.metadata import load_metadata
from evren_core.webhooks import (
    PING_TYPE,
    SUSPEND_AFTER,
    AddressPolicy,
    SecretBox,
    SimulatedReceiver,
    WebhookError,
    new_secret,
    secret_fingerprint,
    verify,
)
from evren_governance.webhooks import WebhookDispatcher

from .conftest import REPO

ROLE = "evren_app_governance"
BOX = SecretBox(Fernet.generate_key())
MD = load_metadata(REPO / "metadata")
LINUX, WIN = "cmdb_ci_linux_server", "cmdb_ci_win_server"


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        # Bu testin olayları ve abonelikleri: önceki olaylar dağıtılmış; diğer abonelikler duraklatılmış ve hiçbir
        # sınıfa abone değil sayılır (duraklatılmış abonelik de teslim biriktirir)
        conn.execute("UPDATE events.outbox SET fanout_at = now() WHERE fanout_at IS NULL")
        conn.execute("""UPDATE events.webhook_subscription SET status = 'paused', classes = '{x_test_yok}'""")
        yield conn


def as_worker(conn):
    conn.execute(f"SET LOCAL ROLE {ROLE}")


def as_owner(conn):
    conn.execute("RESET ROLE")


def machine_role(conn, *, max_sensitivity="internal", deny=None):
    name = f"webhook_test_{uuid.uuid4().hex[:6]}"
    conn.execute("INSERT INTO iam.role (name, label_tr, machine) VALUES (%s, %s, true)", (name, f"Webhook {name}"))
    conn.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect)
                    VALUES (%s, 'cmdb_ci', 'read', %s, 'allow')""", (name, max_sensitivity))
    if deny:
        conn.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect)
                        VALUES (%s, %s, 'read', 'internal', 'deny')""", (name, deny))
    return name


def subscription(conn, *, role="evren_integration", types=("cmdb.ci.created.v1", "cmdb.ci.changed.v1"), classes=(),
                 url="https://alici.ornek.test/evren"):
    secret = new_secret()
    sid = conn.execute("""INSERT INTO events.webhook_subscription (name, url, event_types, classes, role, secret_enc,
                                                                    secret_fingerprint, created_by)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, 'test') RETURNING sys_id""",
                       (f"Test {uuid.uuid4().hex[:6]}", url, list(types), list(classes), role, BOX.seal(secret),
                        secret_fingerprint(secret))).fetchone()[0]
    return sid, secret


def event(conn, etype, cls, changes=None):
    sys_id = uuid.uuid4().hex
    payload = {"class": cls, "sys_id": sys_id, "changes": changes or [
        {"attribute": "name", "old": None, "new": f"web-{sys_id[:4]}", "source": "Zabbix"},
        {"attribute": "ram", "old": 8, "new": 16, "source": "Zabbix"}]}
    from psycopg.types.json import Jsonb
    return conn.execute("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload)
                           VALUES ('cmdb_ci', %s, %s, %s) RETURNING id""", (sys_id, etype, Jsonb(payload))).fetchone()[0]


def run(conn, receiver, *, send=True):
    d = WebhookDispatcher(MD, transport=receiver, box=BOX)
    as_worker(conn)
    marked, created = d.fanout(conn)
    out = d.send(conn) if send else None
    as_owner(conn)
    return marked, created, out


def deliveries(conn, sid):
    return conn.execute("""SELECT kind, event_ids, status, attempts, last_status, last_error FROM events.webhook_delivery
                            WHERE subscription = %s ORDER BY id""", (sid,)).fetchall()


def test_events_are_batched_signed_and_limited_to_what_the_role_may_read(tx):
    everything, secret_a = subscription(tx)
    narrow_role = machine_role(tx, max_sensitivity="public", deny=WIN)
    narrow, secret_b = subscription(tx, role=narrow_role, types=("cmdb.ci.changed.v1",))
    linux_new = event(tx, "cmdb.ci.created.v1", LINUX)
    linux_chg = event(tx, "cmdb.ci.changed.v1", LINUX)
    win_chg = event(tx, "cmdb.ci.changed.v1", WIN)
    tx.execute("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload)
                  VALUES ('audit', 'x', 'audit.security_event', '{}')""")        # abone olunamaz
    rx = SimulatedReceiver(secret=None)
    marked, created, out = run(tx, rx)
    assert marked == 4 and created == 2 and out["delivered"] == 2
    assert deliveries(tx, everything)[0][1:3] == ([linux_new, linux_chg, win_chg], "delivered")
    assert deliveries(tx, narrow)[0][1:3] == ([linux_chg], "delivered")          # reddedilen sınıf ve tür yok
    by_url = {r["headers"]["webhook-id"]: r for r in rx.requests}
    assert len(by_url) == 2
    for req in rx.requests:
        h = req["headers"]
        assert h["content-type"] == "application/cloudevents-batch+json" and h["webhook-signature"].startswith("v1,")
        assert h["webhook-id"].startswith("dlv_")
    full = next(r for r in rx.requests if len(r["body"]) == 3)["body"]
    assert [e["id"] for e in full] == [f"outbox-{i}" for i in (linux_new, linux_chg, win_chg)]
    assert {e["type"] for e in full} == {"evren.cmdb.ci.created.v1", "evren.cmdb.ci.changed.v1"}
    assert [c["attribute"] for c in full[1]["data"]["changes"]] == ["name", "ram"]
    limited = next(r for r in rx.requests if len(r["body"]) == 1)["body"][0]
    assert limited["id"] == f"outbox-{linux_chg}" and limited["data"]["changes"] == []  # public rol: alanlar gitmez
    # İmzalar abonelik sırrıyla doğrulanır, öteki aboneliğin sırrıyla tutmaz
    for req in rx.requests:
        own, other = (secret_a, secret_b) if len(req["body"]) == 3 else (secret_b, secret_a)
        verify(own, req["headers"], req["raw"])
        with pytest.raises(WebhookError, match="İmza tutmuyor"):
            verify(other, req["headers"], req["raw"])
    assert tx.execute("SELECT failures, last_success_at IS NOT NULL FROM events.webhook_subscription WHERE sys_id = %s",
                      (everything,)).fetchone() == (0, True)
    assert tx.execute("SELECT count(*) FROM events.outbox WHERE fanout_at IS NULL").fetchone()[0] == 0


def test_receiver_failures_back_off_then_suspend_and_alert(tx):
    sid, _ = subscription(tx)
    event(tx, "cmdb.ci.changed.v1", LINUX)
    rx = SimulatedReceiver(plan=[500, "timeout"] + [503] * SUSPEND_AFTER)
    run(tx, rx)
    (_, _, status, attempts, code, error), = deliveries(tx, sid)
    assert (status, attempts, code, error) == ("pending", 1, 500, "Alıcı 500 döndü")
    sub = tx.execute("SELECT failures, next_try_at > now(), status FROM events.webhook_subscription WHERE sys_id = %s",
                     (sid,)).fetchone()
    assert sub == (1, True, "active")
    run(tx, rx)                                                     # geri çekilme süresi dolmadı: denenmez
    assert deliveries(tx, sid)[0][3] == 1
    for _ in range(SUSPEND_AFTER):
        tx.execute("UPDATE events.webhook_subscription SET next_try_at = now() - interval '1 second' WHERE sys_id = %s",
                   (sid,))
        tx.execute("UPDATE events.webhook_delivery SET next_try_at = now() - interval '1 second' WHERE subscription = %s",
                   (sid,))
        run(tx, rx)
    status, failures, error = tx.execute("""SELECT status, failures, last_error FROM events.webhook_subscription
                                             WHERE sys_id = %s""", (sid,)).fetchone()
    assert status == "suspended" and failures == SUSPEND_AFTER and error.startswith("Alıcı 503")
    assert deliveries(tx, sid)[0][2] == "pending"                    # olay kaybolmaz: sürdürülünce gider
    assert any(r["status"] == 500 for r in rx.requests) and len(rx.requests) == SUSPEND_AFTER - 1  # zaman aşımı istek değil
    from evren_core.ops import AlertRule, OpsSnapshot, evaluate
    from evren_governance.ops_watch import snapshot
    as_worker(tx)
    snap = snapshot(tx)
    as_owner(tx)
    assert any(n.startswith("Test ") for n in snap.webhooks_suspended)
    rule = AlertRule(id="w", signal="webhook_suspended", title="{subject}", severity="warning", for_minutes=0,
                     audience=("evren_operator",))
    assert evaluate(OpsSnapshot(now=snap.now, webhooks_suspended=("Test x",)), [rule])[0].subject == "Test x"


def test_rotation_grace_signs_with_both_secrets_until_it_ends(tx):
    """R1.4: geçiş süresinde teslim iki imzayla gider; eski ya da yeni sırrı bilen alıcı doğrular. Süre geçince eski
    sır silinir ve yalnız yeni sırla imzalanır."""
    sid, old = subscription(tx)
    new = new_secret()
    tx.execute("""UPDATE events.webhook_subscription SET previous_secret_enc = secret_enc,
                         previous_secret_until = now() + interval '1 hour', secret_enc = %s, secret_fingerprint = %s
                   WHERE sys_id = %s""", (BOX.seal(new), secret_fingerprint(new), sid))
    event(tx, "cmdb.ci.changed.v1", LINUX)
    rx_old = SimulatedReceiver(secret=old)
    run(tx, rx_old)
    sig = rx_old.requests[0]["headers"]["webhook-signature"]
    assert rx_old.requests[0]["verified"] is True and len(sig.split()) == 2
    verify(new, rx_old.requests[0]["headers"], rx_old.requests[0]["raw"])          # yeni sır da doğrular
    tx.execute("UPDATE events.webhook_subscription SET previous_secret_until = now() - interval '1 second' "
               "WHERE sys_id = %s", (sid,))
    event(tx, "cmdb.ci.changed.v1", LINUX)
    rx_new = SimulatedReceiver(secret=old)
    run(tx, rx_new)
    assert rx_new.requests[0]["verified"] is False and len(rx_new.requests[0]["headers"]["webhook-signature"].split()) == 1
    assert tx.execute("SELECT previous_secret_enc, previous_secret_until FROM events.webhook_subscription "
                      "WHERE sys_id = %s", (sid,)).fetchone() == (None, None)


def test_gone_receiver_suspends_at_once_without_retry(tx):
    """R1.4: alıcı 410 dönerse uç nokta kapatılmış sayılır; abonelik hemen askıya alınır, olay kaybolmaz."""
    sid, _ = subscription(tx)
    event(tx, "cmdb.ci.changed.v1", LINUX)
    run(tx, SimulatedReceiver(plan=[410]))
    status, error = tx.execute("SELECT status, last_error FROM events.webhook_subscription WHERE sys_id = %s",
                               (sid,)).fetchone()
    assert status == "suspended" and "410" in error and "kapatılmış" in error
    assert deliveries(tx, sid)[0][2] == "pending"


def test_forbidden_address_suspends_at_once(tx):
    sid, _ = subscription(tx, url="https://ic-sistem.kurum.local/evren")
    event(tx, "cmdb.ci.created.v1", LINUX)
    private = SimulatedReceiver(resolver=lambda *a, **k: [(2, 1, 6, "", ("10.20.30.40", 443))])
    run(tx, private)
    status, error = tx.execute("SELECT status, last_error FROM events.webhook_subscription WHERE sys_id = %s",
                               (sid,)).fetchone()
    assert status == "suspended" and "izin listesi" in error and private.requests == []
    # Kurum izin listesindeki ad için özel ağ adresi kabul edilir
    tx.execute("""UPDATE events.webhook_subscription SET status = 'active', failures = 0, next_try_at = NULL
                  WHERE sys_id = %s""", (sid,))
    tx.execute("UPDATE events.webhook_delivery SET next_try_at = now() WHERE subscription = %s", (sid,))
    listed = SimulatedReceiver(policy=AddressPolicy((".kurum.local",)),
                               resolver=lambda *a, **k: [(2, 1, 6, "", ("10.20.30.40", 443))])
    run(tx, listed)
    assert deliveries(tx, sid)[0][2] == "delivered" and len(listed.requests) == 1


def test_permission_narrowing_after_fanout_is_applied_at_send_time(tx):
    role = machine_role(tx)
    sid, _ = subscription(tx, role=role)
    event(tx, "cmdb.ci.changed.v1", WIN)
    run(tx, SimulatedReceiver(), send=False)
    tx.execute("""INSERT INTO iam.permission (role, resource, operation, max_sensitivity, effect)
                  VALUES (%s, %s, 'read', 'internal', 'deny')""", (role, WIN))
    rx = SimulatedReceiver()
    run(tx, rx)
    assert deliveries(tx, sid)[0][2] == "skipped" and rx.requests == []


def test_ping_resend_and_expired_events(tx):
    sid, secret = subscription(tx)
    eid = event(tx, "cmdb.ci.changed.v1", LINUX)
    tx.execute("INSERT INTO events.webhook_delivery (subscription, kind) VALUES (%s, 'ping')", (sid,))
    rx = SimulatedReceiver(secret=secret)
    run(tx, rx)
    assert [r["body"][0]["type"] for r in rx.requests] == [PING_TYPE, "evren.cmdb.ci.changed.v1"]
    assert all(r["verified"] for r in rx.requests)
    first = tx.execute("SELECT id FROM events.webhook_delivery WHERE subscription = %s AND kind = 'events'",
                       (sid,)).fetchone()[0]
    tx.execute("""INSERT INTO events.webhook_delivery (subscription, kind, event_ids, event_count, resent_from)
                  SELECT subscription, kind, event_ids, event_count, id FROM events.webhook_delivery WHERE id = %s""",
               (first,))
    tx.execute("""INSERT INTO events.webhook_delivery (subscription, kind, event_ids, event_count)
                  VALUES (%s, 'events', ARRAY[-1, -2]::bigint[], 2)""", (sid,))       # olay kaydında yok
    run(tx, rx)
    rows = deliveries(tx, sid)
    assert [r[2] for r in rows] == ["delivered", "delivered", "delivered", "expired"]
    assert rx.requests[-1]["body"][0]["id"] == f"outbox-{eid}"                      # aynı olay kimliği (tekilleştirme)
    assert rx.requests[-1]["headers"]["webhook-id"] != rx.requests[1]["headers"]["webhook-id"]


@pytest.mark.parametrize("status", ["paused", "suspended"])
def test_paused_or_suspended_subscription_accumulates_and_sends_after_resume(tx, status):
    """Duraklatılan veya askıya alınan abonelik olay kaybetmez: teslim birikir, gönderilmez; sürdürülünce gider."""
    sid, secret = subscription(tx)
    tx.execute("UPDATE events.webhook_subscription SET status = %s WHERE sys_id = %s", (status, sid))
    eid = event(tx, "cmdb.ci.created.v1", LINUX)
    rx = SimulatedReceiver(secret)
    marked, created, _ = run(tx, rx)
    assert marked == 1 and created == 1 and rx.requests == []
    assert [(r[1], r[2]) for r in deliveries(tx, sid)] == [([eid], "pending")]
    tx.execute("UPDATE events.webhook_subscription SET status = 'active' WHERE sys_id = %s", (sid,))
    run(tx, rx)
    assert [r[2] for r in deliveries(tx, sid)] == ["delivered"] and rx.requests[0]["verified"]


def test_least_privilege(tx):
    sid, _ = subscription(tx)
    as_worker(tx)
    for stmt in ("UPDATE events.webhook_subscription SET url = 'https://kotu.ornek/' WHERE sys_id = %s",
                 "UPDATE events.webhook_subscription SET role = 'evren_integration' WHERE sys_id = %s",
                 "UPDATE events.webhook_subscription SET secret_enc = 'x' WHERE sys_id = %s"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
            tx.execute(stmt, (sid,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("UPDATE events.outbox SET payload = '{}' WHERE false")
    as_owner(tx)
    with pytest.raises(psycopg.errors.CheckViolation, match="makine rolüne"), tx.transaction():
        tx.execute("UPDATE events.webhook_subscription SET role = 'evren_reader' WHERE sys_id = %s", (sid,))
