"""Platform uyarıları ve bildirimler (U8.9, ADR-0040): uyarı süre koşuluyla ateşlenir, koşul kalkınca çözülür ve
rollere bildirilir; görev atama, süre aşımı ve tırmanma bildirimleri; e-posta teslimi (ServiceNow'a teslim edilen
görevde kişiye e-posta yok), yönlendirme, yeniden deneme ve başarısızlık; tekrar üretim yok; en az yetki.

Her test tek işlemde çalışır ve geri alınır; zaman ``now`` ile ileri alınır. E-posta ve Teams bellek içi
simülatördür."""
from __future__ import annotations

import uuid
from datetime import timedelta

import psycopg
import pytest

from evren_core.metadata import load_metadata
from evren_core.ops import AlertRule, load_rules
from evren_governance.delivery import MemoryEmail, MemoryTeams
from evren_governance.notifier import Notifier
from evren_governance.ops_watch import watch

from .conftest import REPO

ROLE = "evren_app_governance"


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def as_worker(conn):
    conn.execute(f"SET LOCAL ROLE {ROLE}")


def as_owner(conn):
    conn.execute("RESET ROLE")


def start_cursors(conn):
    """Bu testin olayları işlensin: üreticiler mevcut verinin sonundan başlar (işlem geri alınır)."""
    conn.execute("""UPDATE notify.cursor SET last_id = (SELECT coalesce(max(id), 0) FROM gov.task_event)
                     WHERE stream = 'task_event'""")
    conn.execute("""UPDATE notify.cursor SET last_id = (SELECT coalesce(max(seq), 0) FROM notify.notification)
                     WHERE stream = 'delivery_plan'""")


def person(conn, email):
    sid = uuid.uuid4().hex
    conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, email, source) VALUES (%s, %s, %s, %s, 'evren')",
                 (sid, f"bil.{sid[:8]}", f"Bildirim Kişi {sid[:4]}", email))
    return sid


def group(conn, manager=None, email=None):
    sid = uuid.uuid4().hex
    conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, manager, email, source) VALUES (%s, %s, %s, %s, 'evren')",
                 (sid, f"Bildirim Grup {sid[:4]}", manager, email))
    return sid


def task(conn, *, user=None, grp=None, channel="evren", external_ref=None):
    return conn.execute(
        """INSERT INTO gov.task (kind, title, assignee_user, assignee_group, assignee_basis, due_at, source, channel,
                                 delivery_status, external_ref, created_by)
           VALUES ('manual', %s, %s, %s, %s, now() + interval '7 days', 'manual', %s, %s, %s, 'test')
           RETURNING sys_id, number""",
        (f"Bildirim görevi {uuid.uuid4().hex[:4]}", user, grp, "assigned" if user or grp else "unassigned", channel,
         "not_needed" if channel == "evren" else ("delivered" if external_ref else "pending"), external_ref)).fetchone()


def event(conn, t, action):
    conn.execute("INSERT INTO gov.task_event (task, actor, action) VALUES (%s, 'test', %s)", (t, action))


def notifier(email=None, teams=None, **kw):
    return Notifier(email=email, teams=teams, base_url="https://evren.ornek.test", **kw)


def test_rule_audiences_exist_as_roles(tx):
    roles = {r[0] for r in tx.execute("SELECT name FROM iam.role").fetchall()}
    for r in load_rules(load_metadata(REPO / "metadata").alerts):
        assert set(r.audience) <= roles, r.id


def test_alert_waits_for_duration_fires_notifies_and_resolves(tx):
    rule = AlertRule(id="test_gecit_kapali", signal="service_down", title="{subject} yanıt vermiyor",
                     severity="critical", for_minutes=5, audience=("evren_operator",), kinds=("gateway",),
                     advice="Günlüğü denetleyin.")
    t0 = tx.execute("SELECT now()").fetchone()[0]
    wid = f"test-gw-{uuid.uuid4().hex[:6]}"
    tx.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind, details)
                  VALUES (%s, %s, %s, 30, 'gateway', '{}')""", (wid, t0, t0))
    start_cursors(tx)
    as_worker(tx)
    assert watch(tx, [rule], now=t0 + timedelta(minutes=1)) == []          # canlı: koşul yok
    assert watch(tx, [rule], now=t0 + timedelta(minutes=10)) == []         # koşul başladı: bekliyor
    state = tx.execute("SELECT state FROM ops.alert WHERE rule = %s", (rule.id,)).fetchone()[0]
    assert state == "pending"
    fired = watch(tx, [rule], now=t0 + timedelta(minutes=16))
    assert [(t.action, t.title) for t in fired] == [("fired", "Alım geçidi yanıt vermiyor")]
    n = notifier(email=MemoryEmail())
    assert n.from_alerts(tx, fired) == 1
    assert n.from_alerts(tx, fired) == 0                                    # aynı geçiş ikinci kez bildirilmez
    title, aud, sev = tx.execute("""SELECT title, audience, severity FROM notify.notification
                                     WHERE source = %s""", (f"alert:{fired[0].alert_id}",)).fetchone()
    assert (title, aud, sev) == ("Alım geçidi yanıt vermiyor", "evren_operator", "critical")
    # Servis geri geldi: uyarı çözülür ve bildirilir
    as_owner(tx)
    tx.execute("UPDATE ingest.worker_heartbeat SET seen_at = %s WHERE worker_id = %s", (t0 + timedelta(minutes=17), wid))
    as_worker(tx)
    resolved = watch(tx, [rule], now=t0 + timedelta(minutes=17, seconds=30))
    assert [t.action for t in resolved] == ["resolved"]
    assert tx.execute("SELECT state, resolved_at IS NOT NULL FROM ops.alert WHERE sys_id = %s",
                      (fired[0].alert_id,)).fetchone() == ("resolved", True)
    n.from_alerts(tx, resolved)
    assert tx.execute("SELECT count(*) FROM notify.notification WHERE source = %s AND kind = 'alert_resolved'",
                      (f"alert:{fired[0].alert_id}",)).fetchone()[0] == 1


def test_short_lived_condition_never_fires(tx):
    rule = AlertRule(id="test_kisa", signal="service_down", title="{subject} yanıt vermiyor", severity="warning",
                     for_minutes=10, audience=("evren_operator",), kinds=("gateway",))
    t0 = tx.execute("SELECT now()").fetchone()[0]
    wid = f"test-gw-{uuid.uuid4().hex[:6]}"
    tx.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind, details)
                  VALUES (%s, %s, %s, 30, 'gateway', '{}')""", (wid, t0, t0))
    as_worker(tx)
    watch(tx, [rule], now=t0 + timedelta(minutes=5))
    as_owner(tx)
    tx.execute("UPDATE ingest.worker_heartbeat SET seen_at = %s WHERE worker_id = %s", (t0 + timedelta(minutes=6), wid))
    as_worker(tx)
    assert watch(tx, [rule], now=t0 + timedelta(minutes=6, seconds=10)) == []
    assert tx.execute("SELECT state, fired_at FROM ops.alert WHERE rule = 'test_kisa'").fetchone() == ("resolved", None)


def test_task_notifications_escalation_and_email_delivery(tx):
    start_cursors(tx)
    me = person(tx, "kisi@kurum.ornek")
    boss = person(tx, "yonetici@kurum.ornek")
    sn_person = person(tx, "sn@kurum.ornek")
    grp = group(tx, manager=boss, email="grup@kurum.ornek")
    a, a_no = task(tx, user=me)
    b, _ = task(tx, grp=grp)
    c, _ = task(tx, user=sn_person, channel="servicenow", external_ref="f" * 32)
    for t in (a, b, c):
        event(tx, t, "created")
    event(tx, b, "overdue")
    event(tx, a, "synced")                                                  # bildirim üretmeyen olay
    mail = MemoryEmail()
    n = notifier(email=mail)
    as_worker(tx)
    assert n.from_tasks(tx) == 5          # a atandı, b atandı, c atandı, b süresi geçti, b tırmanma (yöneticiye)
    assert n.from_tasks(tx) == 0          # imleç ilerledi; tekrar yok
    kinds = {(k, ak, aud) for k, ak, aud in tx.execute(
        """SELECT kind, audience_kind, audience FROM notify.notification
            WHERE source = ANY(%s)""", ([f"task:{t}" for t in (a, b, c)],)).fetchall()}
    assert ("task_escalated", "user", boss) in kinds and ("task_overdue", "group", grp) in kinds
    assert n.plan(tx) == 4                # c ServiceNow'da: kişiye e-posta yok (ServiceNow bildirir)
    assert n.send_due(tx) == (4, 0)
    to = sorted(m[0] for m in mail.sent)
    assert to == ["grup@kurum.ornek", "grup@kurum.ornek", "kisi@kurum.ornek", "yonetici@kurum.ornek"]
    first = next(m for m in mail.sent if m[0] == "kisi@kurum.ornek")
    assert a_no in first[1] and f"https://evren.ornek.test/#/gorevler/{a}" in first[2]
    assert tx.execute("SELECT count(*) FROM notify.delivery WHERE status = 'sent' AND notification IN "
                      "(SELECT sys_id FROM notify.notification WHERE source = ANY(%s))",
                      ([f"task:{t}" for t in (a, b, c)],)).fetchone()[0] == 4


def test_role_routes_teams_and_retry_until_failed(tx):
    start_cursors(tx)
    tx.execute("""INSERT INTO notify.route (audience_kind, audience, channel, target, min_severity, updated_by)
                  VALUES ('role', 'evren_config_manager', 'email', 'konf@kurum.ornek', 'warning', 'test'),
                         ('role', 'evren_config_manager', 'teams', 'yonetisim', 'info', 'test')""")
    orphan, _ = task(tx)
    event(tx, orphan, "created")          # sorumlusu yok → Konfigürasyon yöneticisi rolüne (uyarı önemi)
    mail, teams = MemoryEmail(fail_for={"konf@kurum.ornek"}), MemoryTeams(targets=frozenset({"yonetisim"}))
    n = notifier(email=mail, teams=teams, max_attempts=2)
    as_worker(tx)
    assert n.from_tasks(tx) == 1
    assert n.plan(tx) == 2
    assert n.send_due(tx) == (1, 0)       # Teams gitti, e-posta reddedildi (yeniden denenecek)
    assert teams.sent[0][0] == "yonetisim"
    card = teams.sent[0][1]["attachments"][0]["content"]
    assert card["body"][0]["text"].startswith("Sorumlusu olmayan görev")
    row = tx.execute("SELECT status, attempts, last_error, next_try_at > now() FROM notify.delivery "
                     "WHERE target = 'konf@kurum.ornek'").fetchone()
    assert row == ("pending", 1, "Simülatör: e-posta reddedildi", True)
    as_owner(tx)
    tx.execute("UPDATE notify.delivery SET next_try_at = now() - interval '1 minute' WHERE target = 'konf@kurum.ornek'")
    as_worker(tx)
    assert n.send_due(tx) == (0, 1)       # en çok deneme: başarısız
    assert tx.execute("SELECT status FROM notify.delivery WHERE target = 'konf@kurum.ornek'").fetchone()[0] == "failed"


@pytest.mark.parametrize("stmt", [
    "UPDATE ops.alert SET acked_by = 'x', acked_at = now(), ack_note = 'kendi kendine onay' WHERE false",
    "DELETE FROM ops.alert WHERE false",
    "UPDATE notify.notification SET title = 'x' WHERE false",
    "INSERT INTO notify.route (audience_kind, audience, channel, target, updated_by) "
    "VALUES ('role', 'evren_operator', 'email', 'x@y.zz', 'calisan')",
    "SELECT count(*) FROM notify.receipt",
    "INSERT INTO audit.security_event (principal, action, decision) VALUES ('x', 'alert_ack', 'allow')",
])
def test_worker_cannot_ack_alerts_edit_routes_or_read_receipts(tx, stmt):
    as_worker(tx)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute(stmt)


def test_notification_settings_are_validated_and_secrets_stay_out_of_messages(tmp_path):
    from evren_governance.config import ConfigError, GovernanceConfig

    base = {"EVREN_DATABASE_URL": "postgresql://x"}
    assert GovernanceConfig.from_env(base).email_mode == "kapalı"
    assert GovernanceConfig.from_env({**base, "EVREN_NOTIFY_SIMULATE": "1"}).teams_mode == "simülatör"
    with pytest.raises(ConfigError, match="geri döngü"):
        GovernanceConfig.from_env({**base, "EVREN_SMTP_HOST": "smtp.kurum.ornek", "EVREN_SMTP_TLS": "none",
                                   "EVREN_MAIL_FROM": "evren@kurum.ornek"})
    with pytest.raises(ConfigError, match="EVREN_MAIL_FROM"):
        GovernanceConfig.from_env({**base, "EVREN_SMTP_HOST": "smtp.kurum.ornek"})
    with pytest.raises(ConfigError, match="SMTP parolası"):
        GovernanceConfig.from_env({**base, "EVREN_SMTP_HOST": "smtp.kurum.ornek", "EVREN_MAIL_FROM": "evren@kurum.ornek",
                                   "EVREN_SMTP_USER": "evren"})
    hooks = tmp_path / "teams"
    hooks.write_text("# yorum\nplatform=https://kanca.ornek/gizli-yol-123\n")
    cfg = GovernanceConfig.from_env({**base, "EVREN_TEAMS_WEBHOOKS_FILE": str(hooks)})
    assert cfg.teams_webhooks == {"platform": "https://kanca.ornek/gizli-yol-123"} and "gizli" not in repr(cfg)
    hooks.write_text("platform=http://kanca.ornek/gizli-yol-123\n")
    with pytest.raises(ConfigError) as exc:
        GovernanceConfig.from_env({**base, "EVREN_TEAMS_WEBHOOKS_FILE": str(hooks)})
    assert "gizli" not in str(exc.value) and "https" in str(exc.value)


def test_rule_exception_notifications_reach_the_rule_admin_role_once(tx):
    """K1.3: onay bekleyen, süresi yaklaşan ve süresi dolan istisna bildirimi; ikinci turda tekrar yok; görev çalışanı
    istisnayı yalnızca okur."""
    ci = tx.execute("SELECT sys_id FROM cmdb.cmdb_ci ORDER BY sys_id LIMIT 1").fetchone()[0]
    tag = uuid.uuid4().hex[:8]
    rows = []
    for status, ago, left in (("pending", 0, 30), ("active", 20, 3), ("expired", 40, -1)):
        rows.append(tx.execute(
            """INSERT INTO ingest.rule_exception (kind, ci_sys_id, attribute, blocked_source, reason, valid_until,
                                                  status, requested_by, requested_at, decided_by, decided_at, ended_at)
               VALUES ('attribute_block', %s, %s, 'vCenter', 'Bildirim sınaması gerekçesi',
                       now() + make_interval(days => %s), %s, 'acan@kurum', now() - make_interval(days => %s),
                       CASE WHEN %s <> 'pending' THEN 'onay@kurum' END, CASE WHEN %s <> 'pending' THEN now() END,
                       CASE WHEN %s = 'expired' THEN now() - interval '1 day' END) RETURNING sys_id""",
            (ci, f"alan_{tag}_{status}", left, status, ago, status, status, status)).fetchone()[0])
    as_worker(tx)
    made = notifier().from_exceptions(tx)
    got = {r[0]: r[1] for r in tx.execute(
        "SELECT source, kind FROM notify.notification WHERE source = ANY(%s)", ([f"rule_exception:{s}" for s in rows],))}
    assert got == {f"rule_exception:{rows[0]}": "exception_pending", f"rule_exception:{rows[1]}": "exception_expiring",
                   f"rule_exception:{rows[2]}": "exception_expired"} and made >= 3
    assert tx.execute("SELECT DISTINCT audience FROM notify.notification WHERE source = ANY(%s)",
                      ([f"rule_exception:{s}" for s in rows],)).fetchall() == [("evren_data_steward",)]
    assert notifier().from_exceptions(tx) == 0  # aynı durum için ikinci bildirim yok
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("UPDATE ingest.rule_exception SET status = 'revoked' WHERE false")


def test_backup_alerts_from_backup_events(tx):
    """Yedekleme uyarıları (A1.1, ADR-0057): görev çalışanı rolü yedek kayıtlarını ve WAL arşivi istatistiğini
    okuyabilir; yedekleme kurulmadan uyarı yok, eskiyen yedek ve başarısız tatbikat ateşlenir."""
    from evren_governance.ops_watch import snapshot

    rules = [r for r in load_rules(load_metadata(REPO / "metadata").alerts)
             if r.signal in {"backup_stale", "wal_archive_lag", "restore_drill_overdue", "restore_drill_failed"}]
    assert len(rules) == 4
    if tx.execute("SELECT count(*) FROM ops.backup_event").fetchone()[0] or \
            tx.execute("SELECT current_setting('archive_mode') <> 'off'").fetchone()[0]:
        pytest.skip("Bu veritabanında yedekleme kurulu: boş başlangıç gereken senaryo")
    t0 = tx.execute("SELECT now()").fetchone()[0]
    as_worker(tx)
    snap = snapshot(tx, t0)
    assert not snap.backup_configured and snap.backup_last_ok is None
    assert watch(tx, rules, now=t0) == []
    as_owner(tx)
    tx.execute("""INSERT INTO ops.backup_event (kind, status, backup_id, started_at, finished_at, actor, details)
                  VALUES ('base', 'ok', '20261101T010000Z', %s, %s, 'tool:test', '{}'),
                         ('drill', 'failed', '20261101T010000Z', %s, %s, 'tool:test', '{}')""",
               (t0 - timedelta(hours=30), t0 - timedelta(hours=29), t0 - timedelta(hours=2), t0 - timedelta(hours=1)))
    as_worker(tx)
    snap = snapshot(tx, t0)
    assert snap.backup_configured and snap.drill_last_failed and snap.drill_last_ok_at is None
    watch(tx, rules, now=t0)
    fired = watch(tx, rules, now=t0 + timedelta(hours=2))
    assert {t.title for t in fired} == {"Başarılı temel yedek 31 saattir yok", "Geri yükleme tatbikatı gecikti",
                                        "Son geri yükleme tatbikatı başarısız"}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tx.execute("INSERT INTO ops.backup_event (kind, status, actor) VALUES ('base', 'ok', 'sahte')")


def test_history_keeper_opens_partitions_and_prunes_hourly_with_the_worker_role(tx):
    """A1.2 (ADR-0058): görev çalışanı bölümleri önceden açar ve süresi dolmuş yayımlanmış olayları temizler;
    yalnızca denetimli işlevlerle (DDL veya silme yetkisi yok) ve saatte bir."""
    from evren_governance.history import HistoryKeeper

    old = tx.execute("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload, created_at,
                                                   published_at)
                        VALUES ('cmdb_ci', 'gecmis-test', 'cmdb.ci.changed.v1', '{}', now() - interval '60 days', now())
                        RETURNING id""").fetchone()[0]
    as_worker(tx)
    keeper = HistoryKeeper()
    totals: dict = {}
    keeper.run(tx, totals)
    assert totals["partitions_created"] == 0 and totals["outbox_pruned"] >= 1     # bölümler zaten 3 ay ileride
    assert tx.execute("SELECT count(*) FROM events.outbox WHERE id = %s", (old,)).fetchone()[0] == 0
    again: dict = {}
    keeper.run(tx, again)
    assert again == {}                                                            # saatte bir
    ahead = tx.execute("SELECT ahead_until FROM audit.history_overview() WHERE tbl = 'audit.ci_change'").fetchone()[0]
    rule = next(r for r in load_rules(load_metadata(REPO / "metadata").alerts) if r.signal == "history_partition_missing")
    assert ahead is not None and watch(tx, [rule]) == []                         # uyarı koşulu yok


def test_retirement_candidates_notify_steward_daily_and_owner_once(tx):
    """C1.9b: son bir günde emekliye ayırma adayı olan CI varsa Veri sorumlusuna günde bir özet; adayın etkin sahibine
    öneri başına bir bilgi. Eskiyen (henüz aday olmayan) ve eski aday özetin "yeni" sayısına girmez; görev çalışanı
    öneriyi değiştiremez."""
    tag = uuid.uuid4().hex[:6]
    owner = person(tx, f"sahip.{tag}@ornek.local")
    tx.execute("UPDATE insight.staleness_case SET status = 'dismissed', closed_at = now(), decided_by = 'test', "
               "decision_note = 'sınama öncesi temizlik' WHERE status = 'open'")  # işlem sonunda geri alınır
    group = tx.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                       (uuid.uuid4().hex, f"Linux Ekibi {tag}")).fetchone()[0]
    cis = [tx.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, support_group)
                         VALUES ('cmdb_ci_linux_server', %s, %s, %s) RETURNING sys_id""",
                      (f"eski-{tag}-{i}", owner if i == 0 else None, group if i == 1 else None)).fetchone()[0]
           for i in range(3)]
    cases = [tx.execute("""INSERT INTO insight.staleness_case (ci_sys_id, stage, rule_class, last_seen, opened_at, updated_at)
                           VALUES (%s, %s, 'cmdb_ci_server', now() - make_interval(days => %s), now() - interval '30 days',
                                   now() - make_interval(days => %s)) RETURNING sys_id""",
                        (ci, stage, unseen, ago)).fetchone()[0]
             for ci, stage, unseen, ago in ((cis[0], "candidate", 95, 0), (cis[1], "candidate", 120, 5),
                                            (cis[2], "stale", 40, 0))]
    as_worker(tx)
    assert notifier().candidate_counts(tx)[:2] == (1, 2)    # eskiyen ve eski aday "yeni" sayılmaz
    day = notifier().candidate_counts(tx)[2]
    # Bildirim silinemez; aynı veritabanında önceki bir sınama bugünün özetini kalıcı yazmış olabilir (gün başına bir)
    earlier = tx.execute("SELECT count(*) FROM notify.notification WHERE dedup_key = %s",
                         (f"staleness:digest:{day}",)).fetchone()[0]
    made = notifier().from_staleness(tx)
    rows = tx.execute("""SELECT kind, audience_kind, audience, title, link FROM notify.notification
                          WHERE dedup_key LIKE 'staleness%%' AND created_at = now() ORDER BY kind""").fetchall()
    digest = [r for r in rows if r[0] == "retirement_candidates"]
    if earlier:
        assert digest == [] and made == 2                    # bugünün özeti zaten var: ikincisi yazılmaz
    else:
        assert len(digest) == 1 and digest[0][1:3] == ("role", "evren_data_steward") and digest[0][4] == "#/eskime"
        assert digest[0][3] == "1 CI emekliye ayırma adayı oldu (açık aday 2)" and made == 3
    own = [r for r in rows if r[0] == "retirement_candidate_owner"]
    assert own == [("retirement_candidate_owner", "user", owner, f"Sahibi olduğunuz CI 95 gündür görülmüyor: eski-{tag}-0",
                    f"#/ci/{cis[0]}")]
    grp = [r for r in rows if r[0] == "retirement_candidate_group"]  # C2.2: destek grubuna da bir kez
    assert grp == [("retirement_candidate_group", "group", group,
                    f"Destek grubunuzun CI'ı 120 gündür görülmüyor: eski-{tag}-1", f"#/ci/{cis[1]}")]
    assert notifier().from_staleness(tx) == 0  # aynı gün ve aynı öneri için ikinci bildirim yok
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("UPDATE insight.staleness_case SET status = 'retired' WHERE sys_id = %s", (cases[0],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("SELECT observations FROM insight.staleness_case LIMIT 1")


def _source(conn, key):
    conn.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, attributes, content_hash)
                    VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', '{}', 'x')""", (key,))


def test_queue_assignment_notifies_each_assignee_once_per_new_assignment(tx):
    """C2.2: eşleştirme kuyruğunda atanan kişiye (kişi yoksa gruba) tek bildirim; toplu atamada kayıt başına değil.
    Aynı atama ikinci turda bildirim üretmez; yeni atama yeni bildirim üretir. Görev çalışanı kuyruğun yalnız atama
    sütunlarını okuyabilir (göç 0108)."""
    tag = uuid.uuid4().hex[:6]
    user = person(tx, f"analist.{tag}@ornek.local")
    grp = tx.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                       (uuid.uuid4().hex, f"Eşleştirme Ekibi {tag}")).fetchone()[0]
    for i, (u, g) in enumerate(((user, None), (user, None), (user, grp), (None, grp))):
        _source(tx, f"kuyruk-{tag}-{i}")
        tx.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, reason, assigned_user, assigned_group,
                                                          assigned_by, assigned_at)
                      VALUES ('Zabbix', %s, 'insufficient', %s, %s, 'test', now() - interval '1 minute')""",
                   (f"kuyruk-{tag}-{i}", u, g))
    as_worker(tx)
    assert notifier().from_queue(tx) >= 2
    rows = tx.execute("""SELECT audience_kind, audience, title, link FROM notify.notification
                          WHERE kind = 'match_assigned' AND audience = ANY(%s::text[]) ORDER BY audience_kind""",
                      ([user, grp],)).fetchall()
    assert rows == [("group", grp, "Grubunuza atanmış 1 açık eşleştirme kaydı var", "#/kuyruk"),
                    ("user", user, "Size atanmış 3 açık eşleştirme kaydı var", "#/kuyruk")]
    before = len(rows)
    notifier().from_queue(tx)
    assert tx.execute("SELECT count(*) FROM notify.notification WHERE kind = 'match_assigned' AND audience = ANY(%s::text[])",
                      ([user, grp],)).fetchone()[0] == before          # aynı atama: ikinci bildirim yok
    tx.execute("RESET ROLE")
    _source(tx, f"kuyruk-{tag}-yeni")
    tx.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, reason, assigned_user, assigned_by, assigned_at)
                  VALUES ('Zabbix', %s, 'insufficient', %s, 'test', now())""", (f"kuyruk-{tag}-yeni", user))
    as_worker(tx)
    notifier().from_queue(tx)
    titles = [r[0] for r in tx.execute("""SELECT title FROM notify.notification WHERE kind = 'match_assigned'
                                           AND audience = %s ORDER BY created_at, title""", (user,)).fetchall()]
    assert "Size atanmış 4 açık eşleştirme kaydı var" in titles
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("SELECT features FROM ingest.match_candidate LIMIT 1")   # içerik okunamaz


def test_customer_staff_gets_no_notification_about_another_customers_ci(tx):
    """T1.5 (ADR-0102): şirketi müşteri olan kişiye başka müşterinin ya da sağlayıcının CI'ı hakkında bildirim
    üretilmez (veri hatasıyla sahip ya da sorumlu olmuş olabilir); kendi müşterisinin CI'ı ve sağlayıcı personeli
    bildirim alır. Bildirimde ilgili CI yazılır."""
    from evren_core.notify import Draft
    from evren_governance.notifier import insert_drafts

    tag = uuid.uuid4().hex[:6]
    a, b, vendor = (tx.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, %s) RETURNING sys_id",
                               (uuid.uuid4().hex, f"{n} {tag}", flag)).fetchone()[0]
                    for n, flag in (("Anadolu", True), ("Bora", True), ("Tedarik", False)))
    pa, pv = person(tx, f"a.{tag}@ornek.local"), person(tx, f"v.{tag}@ornek.local")
    tx.execute("UPDATE ref.sys_user SET company = %s WHERE sys_id = %s", (a, pa))
    tx.execute("UPDATE ref.sys_user SET company = %s WHERE sys_id = %s", (vendor, pv))
    ci = {k: tx.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, company) VALUES ('cmdb_ci_linux_server', %s, %s) "
                        "RETURNING sys_id", (f"bil-{k}-{tag}", co)).fetchone()[0]
          for k, co in (("a", a), ("b", b), ("p", vendor))}
    as_worker(tx)

    def draft(who, key):
        return Draft("retirement_candidate_owner", "user", who, f"Sınama {key}", "", f"#/ci/{ci[key]}", "sinama",
                     f"sinama:{tag}:{who}:{key}", "info", ci[key])
    made = insert_drafts(tx, [draft(pa, "a"), draft(pa, "b"), draft(pa, "p"), draft(pv, "b")])
    rows = tx.execute("SELECT audience, ci FROM notify.notification WHERE dedup_key LIKE %s ORDER BY title",
                      (f"sinama:{tag}:%",)).fetchall()
    assert made == 2 and set(rows) == {(pa, ci["a"]), (pv, ci["b"])}
