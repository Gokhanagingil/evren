"""İş süresi uyarısı, ihlali ve onay hatırlatması (E1.4, F4-06, ADR-0080): görev çalışanı rolüyle, gerçek PostgreSQL.

Sınananlar: uyarı eşiğini geçen süreye ``warned_at`` ve atanana bildirim; hedefi geçen süreye ``has_breached``,
hedefin dolduğu an ve atanan ile gruba bildirim; bayat hedef anının yenilenmesi; duraklatılmış süreye dokunulmaması;
ikinci turda yeni bildirim olmaması; politikadaki süreyi geçen onay satırına gruba bir kez hatırlatma, grupsuz satırda
Onaylayıcı rolüne, yeni satıra hatırlatma olmaması. Geri alınan işlemde; veriler sentetiktir."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from evren_core.metadata import load_metadata
from evren_governance.sla_watch import watch

from .conftest import REPO

ROLE = "evren_app_governance"
MD = load_metadata(REPO / "metadata")


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def _task(conn, cls, number, user, group, state=2):
    return conn.execute(
        """INSERT INTO itsm.task (sys_class_name, number, short_description, state, assigned_to, assignment_group,
                                  opened_by, sys_created_by, sys_updated_by)
           VALUES (%s, %s, %s, %s, %s, %s, 'x', 'x', 'x') RETURNING sys_id""",
        (cls, number, f"Sentetik {number}", state, user, group)).fetchone()[0]


def _sla(conn, task, *, hours_ago, duration_h=8, stage="in_progress", planned=None):
    now = datetime.now(UTC)
    start = now - timedelta(hours=hours_ago)
    if stage == "paused":
        return conn.execute(
            """INSERT INTO itsm.task_sla (task, sla, sla_label, kind, schedule, duration_seconds, stage, start_time,
                                          business_elapsed, pause_time, sys_created_by, sys_updated_by)
               VALUES (%s, 'olay-p2-cozum', 'Olay P2 çözüm', 'resolution', '7x24', %s, 'paused', %s, %s, now(), 'x', 'x')
               RETURNING sys_id""", (task, duration_h * 3600, start, int(duration_h * 3600 * 0.9))).fetchone()[0]
    return conn.execute(
        """INSERT INTO itsm.task_sla (task, sla, sla_label, kind, schedule, duration_seconds, start_time, resumed_at,
                                      planned_end_time, warn_time, sys_created_by, sys_updated_by)
           VALUES (%s, 'olay-p2-cozum', 'Olay P2 çözüm', 'resolution', '7x24', %s, %s, %s, %s, %s, 'x', 'x')
           RETURNING sys_id""",
        (task, duration_h * 3600, start, start, planned or start + timedelta(hours=duration_h),
         start + timedelta(hours=duration_h * 0.75))).fetchone()[0]


def _notes(conn, prefix):
    return conn.execute("SELECT kind, audience_kind, audience, severity, title, link FROM notify.notification "
                        "WHERE dedup_key LIKE %s ORDER BY audience_kind", (prefix + "%",)).fetchall()


def test_warning_breach_refresh_and_idempotence(tx):
    tag = uuid.uuid4().hex[:6]
    user = uuid.uuid4().hex
    tx.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source, active) VALUES (%s, %s, %s, 'evren', true)",
               (user, f"sla-{tag}", f"Ayşe {tag}"))
    group = tx.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                       (uuid.uuid4().hex, f"Masa {tag}")).fetchone()[0]
    n = uuid.uuid4().int % 10**6
    near = _sla(tx, _task(tx, "incident", f"INC9{n:06d}", user, group), hours_ago=7)            # %87
    late = _sla(tx, _task(tx, "incident", f"INC8{n:06d}", user, group), hours_ago=9)            # %112
    stale = _sla(tx, _task(tx, "incident", f"INC7{n:06d}", None, group), hours_ago=1,
                 planned=datetime.now(UTC) + timedelta(days=30))
    paused = _sla(tx, _task(tx, "incident", f"INC6{n:06d}", user, group, state=3), hours_ago=20, stage="paused")
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    out = watch(tx, MD)
    assert out["sla_warning"] >= 1 and out["sla_breached"] >= 1 and out["sla_refreshed"] >= 1
    row = tx.execute("SELECT warned_at IS NOT NULL, has_breached FROM itsm.task_sla WHERE sys_id = %s", (near,)).fetchone()
    assert row == (True, False)
    flag, breached_at, resumed, warned = tx.execute(
        "SELECT has_breached, breached_at, resumed_at, warned_at FROM itsm.task_sla WHERE sys_id = %s", (late,)).fetchone()
    assert flag and abs((breached_at - (resumed + timedelta(hours=8))).total_seconds()) < 2 and warned is None
    # E1.5 (ADR-0082): uyarı ve ihlal süreç kaydının geçmişine tetikleyiciyle yazılır (görev çalışanı yazamaz)
    hist = tx.execute("""SELECT documentkey, fieldname, newvalue, "user" FROM itsm.sys_audit
                          WHERE documentkey = ANY(%s) AND reason = 'sla'""", ([near, late],)).fetchall()
    assert (late, "has_breached", "true", "evren:is-suresi") in hist and (near, "has_breached", "true", "evren:is-suresi") \
        not in hist
    assert any(r[0] == near and r[1] == "warned_at" and r[3] == "evren:is-suresi" for r in hist)
    planned = tx.execute("SELECT planned_end_time, resumed_at FROM itsm.task_sla WHERE sys_id = %s", (stale,)).fetchone()
    assert abs((planned[0] - (planned[1] + timedelta(hours=8))).total_seconds()) < 2
    assert tx.execute("SELECT warned_at, has_breached, sys_updated_by FROM itsm.task_sla WHERE sys_id = %s",
                      (paused,)).fetchone() == (None, False, "x")
    warn = _notes(tx, f"sla:{near}:")
    assert [(k, a, aud, sev) for k, a, aud, sev, _t, _l in warn] == [("sla_warning", "user", user, "warning")]
    assert warn[0][4].startswith(f"İş süresi dolmak üzere: INC9{n:06d} · Olay P2 çözüm (%8")
    assert warn[0][5] == f"#/kayitlar/INC9{n:06d}"
    assert [(k, a, sev) for k, a, _aud, sev, _t, _l in _notes(tx, f"sla:{late}:")] == [
        ("sla_breached", "group", "critical"), ("sla_breached", "user", "critical")]
    assert _notes(tx, f"sla:{stale}:") == [] and _notes(tx, f"sla:{paused}:") == []
    # İkinci tur: aynı süre için yeni bildirim ve işaret yok
    before = tx.execute("SELECT sys_id, warned_at, breached_at FROM itsm.task_sla WHERE sys_id = ANY(%s) ORDER BY 1",
                        ([near, late],)).fetchall()
    watch(tx, MD)
    assert len(_notes(tx, f"sla:{near}:")) == 1 and len(_notes(tx, f"sla:{late}:")) == 2
    assert tx.execute("SELECT sys_id, warned_at, breached_at FROM itsm.task_sla WHERE sys_id = ANY(%s) ORDER BY 1",
                      ([near, late],)).fetchall() == before


def test_approval_reminder_once_to_group_or_approver_role(tx):
    tag = uuid.uuid4().hex[:6]
    group = tx.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s) RETURNING sys_id",
                       (uuid.uuid4().hex, f"DDK {tag}")).fetchone()[0]
    n = uuid.uuid4().int % 10**6
    chg = _task(tx, "change_request", f"CHG9{n:06d}", None, None, state=-3)
    hours = MD.sla_policy.approval_reminder_hours

    def line(grp, age_h):
        return tx.execute(
            """INSERT INTO itsm.sysapproval_approver (sysapproval, source_table, "group", requested_by, sys_created_on,
                                                      sys_created_by, sys_updated_by)
               VALUES (%s, 'change_request', %s, 'x', now() - make_interval(hours => %s), 'x', 'x') RETURNING sys_id""",
            (chg, grp, age_h)).fetchone()[0]
    old_grp, old_role, fresh = line(group, hours + 2), line(None, hours + 30), line(group, 1)
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    out = watch(tx, MD)
    assert out["approval_reminders"] >= 2
    g = _notes(tx, f"approval:{old_grp}:")
    assert [(k, a, aud, link) for k, a, aud, _s, _t, link in g] == [("approval_reminder", "group", group, "#/onaylar")]
    assert g[0][4] == f"Karar bekleyen onay: CHG9{n:06d} · Sentetik CHG9{n:06d}"
    r = _notes(tx, f"approval:{old_role}:")
    assert [(a, aud) for _k, a, aud, _s, _t, _l in r] == [("role", "evren_approver")]
    assert _notes(tx, f"approval:{fresh}:") == []
    watch(tx, MD)
    assert len(_notes(tx, f"approval:{old_grp}:")) == 1
