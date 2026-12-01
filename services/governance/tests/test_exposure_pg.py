"""Maruziyet görevleri (A1.6, F2-12, ADR-0062): görev çalışanı rolüyle, gerçek PostgreSQL.

Sınananlar: kademe görünümünün Python hesabıyla aynı olması (bütün birleşimler); eşiği aşan CI'ın sahibine genel metinli
görev (kademe, düzey, puan, sayı sızmaz; öncelik P1.4'ten, aciliyet metni çıkarılmış); duruş kaynağının son çalışması
sağlıksızken görev açılmaması ve kapanmaması; bayat gözlem; kademe düşünce kendiliğinden kapanma ve emekli CI'da iptal;
kişi kapattıktan sonra ancak yeni gözlemle yeniden açılma; reddeden sorumluya yeniden açılmama; tur başına sınır; görev
çalışanının kısıtlı tabloyu okuyamaması ve görevi işlev dışında kapatamaması. Veriler sentetiktir."""
from __future__ import annotations

import itertools
import json
import re
import uuid
from dataclasses import replace

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.exposure import ExposurePolicy, band
from evren_core.metadata import load_metadata
from evren_governance.exposure import ExposureTasks

from .conftest import REPO

ROLE = "evren_app_governance"
MD = load_metadata(REPO / "metadata")
LEAKS = ("High", "Medium", "Informational", "kuralın önemi", "aciliyet", "urgency", "risk", "zafiyet sayısı",
         "exposure_level", "CVE")


@pytest.fixture
def tx():
    """Her test kendi işleminde; mevcut duruşlar (başka testler, demo) bu testi etkilemesin. Defender'ın son çalışması
    sağlıklı."""
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        conn.execute("DELETE FROM cmdb.ci_security_posture")
        healthy_run(conn)
        yield conn


def healthy_run(conn, state: str = "ok", completed: bool = True, minutes: int = 1) -> None:
    conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed, breaker_state)
                    VALUES (%s, 'Defender', 'snapshot', now() + make_interval(mins => %s), %s, %s)""",
                 (uuid.uuid4(), minutes, completed, state))


def user(conn) -> str:
    sid = uuid.uuid4().hex
    conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source, active) VALUES (%s, %s, %s, 'evren', true)",
                 (sid, f"mrz.{sid[:8]}", f"Maruziyet Kişi {sid[:6]}"))
    return sid


def server(conn, name: str, owner: str | None = None, status: int = 1) -> str:
    return conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, install_status)
                           VALUES ('cmdb_ci_linux_server', %s, %s, %s) RETURNING sys_id""",
                        (name, owner, status)).fetchone()[0]


def posture(conn, ci: str, *, level=None, risk=None, critical=None, high=None, minutes: int = 1) -> None:
    """Gözlem anı işlemin anına göre (``now()`` işlem boyunca sabit): ``minutes`` sonra."""
    conn.execute("""INSERT INTO cmdb.ci_security_posture (ci_sys_id, data_source, exposure_level, risk_score,
                                                         vulnerabilities_critical, vulnerabilities_high, observed_at)
                    VALUES (%s, 'Defender', %s, %s, %s, %s, now() + make_interval(mins => %s))
                    ON CONFLICT (ci_sys_id) DO UPDATE SET exposure_level = EXCLUDED.exposure_level,
                      risk_score = EXCLUDED.risk_score, vulnerabilities_critical = EXCLUDED.vulnerabilities_critical,
                      vulnerabilities_high = EXCLUDED.vulnerabilities_high, observed_at = EXCLUDED.observed_at""",
                 (ci, level, risk, critical, high, minutes))


def event(conn, task, action, detail):
    conn.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, 'evren:gorev', %s, %s)",
                 (task, action, Jsonb(detail)))


def run(conn, worker: ExposureTasks | None = None) -> ExposureTasks:
    worker = worker or ExposureTasks(MD, event, interval=0)
    conn.execute(f"SET LOCAL ROLE {ROLE}")
    worker.cycle(conn, {}, force=True)
    conn.execute("RESET ROLE")
    return worker


def tasks(conn, ci: str) -> list[dict]:
    cur = conn.execute("SELECT * FROM gov.task WHERE ci_sys_id = %s AND source = 'exposure' ORDER BY created_at, number",
                       (ci,))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def events(conn, task: str) -> list[tuple[str, str, dict]]:
    return conn.execute("SELECT actor, action, detail FROM gov.task_event WHERE task = %s ORDER BY id",
                        (task,)).fetchall()


def test_band_view_matches_python_for_every_combination(tx):
    levels, risks = (None, "None", "Low", "Medium", "High"), (None, "None", "Informational", "Low", "Medium", "High")
    combos = list(itertools.product(levels, risks, (None, 0, 2), (None, 0, 3)))
    ids = []
    for i, (lv, rk, c, h) in enumerate(combos):
        ci = server(tx, f"000-band-{i:03d}")
        posture(tx, ci, level=lv, risk=rk, critical=c, high=h)
        ids.append(ci)
    got = dict(tx.execute("SELECT ci_sys_id, band FROM cmdb.ci_exposure_band WHERE ci_sys_id = ANY(%s)",
                          (ids,)).fetchall())
    for ci, combo in zip(ids, combos, strict=True):
        assert got[ci] == band(*combo), combo


def test_high_exposure_opens_generic_prioritized_task_without_restricted_details(tx):
    owner = user(tx)
    ci = server(tx, "000-mrz-kritik", owner)
    posture(tx, ci, level="High", risk="High", critical=37, high=41)
    clean = server(tx, "000-mrz-temiz", owner)
    posture(tx, clean, level="Low", risk="Low", critical=0, high=0)
    medium = server(tx, "000-mrz-orta", owner)
    posture(tx, medium, level="Medium", high=2)
    worker = run(tx)
    assert worker.last == {"state": "ok", "opened": 1, "closed": 0, "cancelled": 0, "depends_on": ["Defender"]}
    [t] = tasks(tx, ci)
    assert not tasks(tx, clean) and not tasks(tx, medium)  # eşik "yüksek"
    assert (t["kind"], t["source"], t["source_ref"], t["dedup_key"]) == ("finding", "exposure", None, f"exposure:{ci}")
    assert t["title"] == "Güvenlik bakımı gerekiyor — 000-mrz-kritik" and t["assignee_user"] == owner
    assert t["priority"] is not None and "urgency" not in t["priority_basis"]
    assert t["priority_basis"]["text"].endswith("güvenlik ekibinin bildirimi.")
    (_, action, detail), = events(tx, t["sys_id"])
    assert action == "created" and detail["via"] == "exposure"
    text = json.dumps([t["title"], t["description"], t["priority_basis"], detail], ensure_ascii=False)
    for leak in LEAKS:
        assert leak not in text, leak
    assert not re.search(r"\b(37|41)\b", text)
    # Süre kademenin en uzun süresini aşmaz (kritik: 7 gün)
    assert (t["due_at"] - t["created_at"]).days <= 7
    # İkinci tur: açık görev varken yenisi açılmaz
    assert run(tx).last["opened"] == 0 and len(tasks(tx, ci)) == 1


def test_unhealthy_or_partial_posture_source_neither_opens_nor_closes(tx):
    owner = user(tx)
    ci = server(tx, "000-mrz-saglik", owner)
    posture(tx, ci, level="High")
    healthy_run(tx, state="warn", minutes=2)  # son çalışma: devre kesici uyarıda
    worker = run(tx)
    assert worker.last["state"] == "kesin değil" and worker.last["opened"] == 0 and not tasks(tx, ci)
    healthy_run(tx, state="ok", minutes=3)
    run(tx)
    [t] = tasks(tx, ci)
    posture(tx, ci, level="Low", minutes=5)                  # kademe düştü ama son çalışma tamamlanmadı
    healthy_run(tx, state="ok", completed=False, minutes=4)
    assert run(tx).last["closed"] == 0 and tasks(tx, ci)[0]["state"] == "open"
    healthy_run(tx, state="ok", minutes=6)
    worker = run(tx)
    [t] = tasks(tx, ci)
    assert worker.last["closed"] == 1 and (t["state"], t["outcome"], t["closed_by"]) == ("done", "resolved",
                                                                                          "evren:maruziyet")
    assert "kendiliğinden kapandı" in t["outcome_note"]
    assert [a for _, a, _ in events(tx, t["sys_id"])] == ["created", "completed"]


def test_no_posture_source_means_no_decision(tx):
    md = load_metadata(REPO / "metadata")
    worker = ExposureTasks(md, event, interval=0)
    worker.health = lambda conn: (False, [])  # rolde duruş yazan kaynak yok
    ci = server(tx, "000-mrz-kaynaksiz", user(tx))
    posture(tx, ci, level="High")
    assert run(tx, worker).last["state"] == "kesin değil" and not tasks(tx, ci)


def test_stale_observation_opens_nothing(tx):
    ci = server(tx, "000-mrz-bayat", user(tx))
    posture(tx, ci, level="High", critical=1, minutes=-8 * 24 * 60)
    assert run(tx).last["opened"] == 0 and not tasks(tx, ci)


def test_retired_ci_task_is_cancelled_even_when_source_is_unhealthy(tx):
    ci = server(tx, "000-mrz-emekli", user(tx))
    posture(tx, ci, level="High")
    run(tx)
    tx.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))
    healthy_run(tx, state="open", minutes=2)
    worker = run(tx)
    [t] = tasks(tx, ci)
    assert worker.last["cancelled"] == 1 and (t["state"], t["outcome"]) == ("cancelled", "cancelled")


def test_person_closed_task_reopens_only_with_newer_observation(tx):
    ci = server(tx, "000-mrz-kisi", user(tx))
    posture(tx, ci, level="High")
    run(tx)
    [t] = tasks(tx, ci)
    tx.execute("""UPDATE gov.task SET state = 'done', outcome = 'corrected', closed_by = 'kisi',
                  closed_at = now() + interval '2 minutes' WHERE sys_id = %s""", (t["sys_id"],))
    assert run(tx).last["opened"] == 0  # kapanıştan sonra gözlem yok: yeni görev açılmaz
    posture(tx, ci, level="High", minutes=10)  # yeni tarama hâlâ yüksek
    assert run(tx).last["opened"] == 1 and [x["state"] for x in tasks(tx, ci)] == ["done", "open"]


def test_rejected_task_is_not_reopened_for_the_same_assignee(tx):
    owner = user(tx)
    ci = server(tx, "000-mrz-red", owner)
    posture(tx, ci, level="High")
    run(tx)
    [t] = tasks(tx, ci)
    tx.execute("""UPDATE gov.task SET state = 'done', outcome = 'rejected', closed_by = 'kisi',
                  closed_at = now() + interval '2 minutes' WHERE sys_id = %s""", (t["sys_id"],))
    posture(tx, ci, level="High", minutes=10)
    assert run(tx).last["opened"] == 0
    other = user(tx)
    tx.execute("UPDATE cmdb.cmdb_ci SET owned_by = %s WHERE sys_id = %s", (other, ci))
    assert run(tx).last["opened"] == 1 and tasks(tx, ci)[-1]["assignee_user"] == other


def test_cap_per_cycle_takes_highest_band_first(tx):
    owner = user(tx)
    high = [server(tx, f"000-mrz-y{i}", owner) for i in range(3)]
    for ci in high:
        posture(tx, ci, level="High")
    crit = server(tx, "000-mrz-zz-kritik", owner)
    posture(tx, crit, level="High", critical=1)
    worker = ExposureTasks(MD, event, interval=0, policy=replace(MD.exposure_policy, max_tasks_per_cycle=2))
    assert run(tx, worker).last["opened"] == 2
    assert tasks(tx, crit) and sum(bool(tasks(tx, ci)) for ci in high) == 1


def test_worker_cannot_read_posture_or_close_tasks_outside_the_function(tx):
    ci = server(tx, "000-mrz-yetki", user(tx))
    posture(tx, ci, level="High")
    run(tx)
    [t] = tasks(tx, ci)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute(f"SET LOCAL ROLE {ROLE}")
        tx.execute("SELECT exposure_level FROM cmdb.ci_security_posture LIMIT 1")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute(f"SET LOCAL ROLE {ROLE}")
        tx.execute("UPDATE gov.task SET state = 'done', outcome = 'resolved', closed_by = 'x', closed_at = now() "
                   "WHERE sys_id = %s", (t["sys_id"],))
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    # İşlev kararı kendisi doğrular: kademe hâlâ yüksekken kapatmaz; geçersiz eşik reddedilir
    assert tx.execute("SELECT gov.close_exposure_task(%s, 'high', 7)", (t["sys_id"],)).fetchone()[0] is None
    with pytest.raises(psycopg.errors.InvalidParameterValue), tx.transaction():
        tx.execute("SELECT gov.close_exposure_task(%s, 'none', 7)", (t["sys_id"],))
    # Kural görevi bu işlevle kapanmaz (yalnız source = 'exposure')
    tx.execute("RESET ROLE")
    rule_task = tx.execute(
        """INSERT INTO gov.task (kind, title, ci_sys_id, assignee_basis, due_at, source, channel, created_by)
           VALUES ('finding', 'Kural görevi', %s, 'unassigned', now() + interval '1 day', 'rule', 'evren', 'test')
           RETURNING sys_id""", (ci,)).fetchone()[0]
    posture(tx, ci, level="Low", minutes=30)
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    assert tx.execute("SELECT gov.close_exposure_task(%s, 'high', 7)", (rule_task,)).fetchone()[0] is None
    assert tx.execute("SELECT gov.close_exposure_task(%s, 'high', 7)", (t["sys_id"],)).fetchone()[0] == "resolved"
    tx.execute("RESET ROLE")


def test_disabled_policy_and_interval(tx):
    ci = server(tx, "000-mrz-kapali", user(tx))
    posture(tx, ci, level="High")
    off = ExposureTasks(MD, event, interval=0, policy=ExposurePolicy.from_document(None))
    assert run(tx, off).last == {"state": "kapalı"} and not tasks(tx, ci)
    slow = ExposureTasks(MD, event, interval=3600)
    slow._last = __import__("time").monotonic()
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    slow.cycle(tx, {})  # aralık dolmadı: tur atlanır
    tx.execute("RESET ROLE")
    assert slow.last == {"state": "çalışmadı"} and not tasks(tx, ci)


def test_alternative_channel_from_policy(tx):
    ci = server(tx, "000-mrz-kanal", user(tx))
    posture(tx, ci, level="High")
    run(tx, ExposureTasks(MD, event, interval=0, policy=replace(MD.exposure_policy, channel="evren")))
    [t] = tasks(tx, ci)
    assert t["channel"] == "evren" and t["delivery_status"] == "not_needed"
    missing = ExposureTasks(MD, event, interval=0, policy=replace(MD.exposure_policy, channel="olmayan-kanal"))
    other = server(tx, "000-mrz-kanal2", user(tx))
    posture(tx, other, level="High")
    assert run(tx, missing).last["opened"] == 0 and not tasks(tx, other)


# ------------------------------------------------------------------ CMDB-07: GRC'ye yalnız sayı

def test_exposure_control_sends_counts_only_and_partial_data_is_inconclusive(tx):
    from evren_core.controls import evaluate_builtin
    from evren_core.grc import execution_body, snapshot_content

    owner = user(tx)
    hot = server(tx, "000-mrz-ktl-sicak", owner)
    posture(tx, hot, level="High", critical=37)
    cold = server(tx, "000-mrz-ktl-soguk", owner)
    posture(tx, cold, level="Low", critical=0, high=0)
    stale = server(tx, "000-mrz-ktl-bayat", owner)
    posture(tx, stale, level="High", minutes=-30 * 24 * 60)  # bayat gözlem örneğe girmez
    run(tx)
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    r = evaluate_builtin(tx, MD, "CMDB-07")
    assert (r.status, r.exceptions, r.sample_size, r.evidence) == ("fail", 1, 2, [])
    assert r.provenance["restricted"] is True and r.provenance["counts"] == {"open_tasks": 1, "overdue_tasks": 0}
    content = snapshot_content(r, grc_control_id=107, grc_control_label="KTL-0107")
    body = execution_body(r, grc_control_id=107, snapshot_id="c" * 32, sha="d" * 64, evidence_id=None,
                          executed_at=r_time(tx), evren_url=None)
    text = json.dumps([content, body, r.details], ensure_ascii=False, default=str)
    for name in ("000-mrz-ktl-sicak", hot, "High", "vulnerabilities", "exposure_level", "risk_score"):
        assert name not in text, name
    # Zafiyet sayısı (37) hiçbir sayısal alanda yok. Metinde aranmaz: zaman damgası "…:37…" içerebilir (GitHub CI'da
    # bir kez böyle kırmızı oldu)
    assert 37 not in set(_numbers([content, body]))
    tx.execute("RESET ROLE")
    healthy_run(tx, state="warn", minutes=5)  # kısmi veri
    tx.execute(f"SET LOCAL ROLE {ROLE}")
    r = evaluate_builtin(tx, MD, "CMDB-07")
    assert r.status == "inconclusive" and r.provenance["collection_status"] == "partial"
    assert execution_body(r, grc_control_id=107, snapshot_id="c" * 32, sha="d" * 64, evidence_id=None,
                          executed_at=r_time(tx), evren_url=None)["status"] == "inconclusive"
    tx.execute("RESET ROLE")


def r_time(conn):
    return conn.execute("SELECT now() - interval '1 minute'").fetchone()[0]


def _numbers(value):
    """JSON yapısındaki bütün sayılar (bool hariç)."""
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _numbers(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _numbers(v)
