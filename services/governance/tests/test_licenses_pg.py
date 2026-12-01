"""Lisans uyumunun GRC köprüsü (Z1.6b, F3-11, ADR-0071): görev çalışanı rolüyle, gerçek PostgreSQL.

Sınananlar: GRC Platformu'ndaki tedarikçi ve sözleşme kodlarının yansıması (sözleşmenin tedarikçisi kodla; GRC boş ya da
hatalı dönerse önceki yansıma korunur); aşım ve süresi yaklaşan hak için gruba görev (tek açık görev); hak yetince ya
da hak yenilenince görevin kendiliğinden kapanması, emekli hakta iptal; veri eksikken (sonuçsuz) "giderildi"
denmemesi; grup bulunamazsa atanmamış görev; LIS-01 kontrolü (kanıtta ürün ve sayılar, CI adı yok); görev çalışanının
hakları değiştirememesi ve görevi işlev dışında kapatamaması. Veriler sentetiktir."""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.controls import evaluate_builtin
from evren_core.grc import GrcClient, GrcSimulator
from evren_core.metadata import load_metadata
from evren_governance.grc import GrcExporter
from evren_governance.licenses import LicenseTasks

from .conftest import REPO

ROLE = "evren_app_governance"
MD = load_metadata(REPO / "metadata")
TODAY = datetime.now(UTC).date()


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def as_worker(conn):
    conn.execute(f"SET LOCAL ROLE {ROLE}")


def as_owner(conn):
    conn.execute("RESET ROLE")


def healthy(conn, md, state: str = "ok") -> None:
    """Keşif ve sanallaştırma rolündeki kaynakların son çalışması (işlemin anından sonra)."""
    for role in ("Discovery", "Virtualization"):
        for s in md.sources.sources_in_role(role):
            conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed, breaker_state)
                            VALUES (%s, %s, 'snapshot', now() + interval '1 minute', true, %s)""",
                         (uuid.uuid4(), s.name, state))


def world(conn, *, group: str | None = "Lisans Yönetimi Test"):
    tag = uuid.uuid4().hex[:6]
    text = f"GovLis{tag}"
    md = replace(MD, licensing={"version": 1, "expiry_warn_days": 30,
                                "tasks": {"enabled": True, "group": group, "due_days": 10},
                                "products": [{"id": f"gl-{tag}", "label": f"GL {tag} OS", "kind": "os",
                                              "contains": [text], "metric": "installation"}]})
    for i in range(3):
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes) VALUES "
                     "('cmdb_ci_linux_server', %s, %s)", (f"gl-{i}-{tag}", Jsonb({"os": f"{text} 9"})))
    gid = None
    if group:
        gid = uuid.uuid4().hex
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, source, active) VALUES (%s, %s, 'evren', true)",
                     (gid, group))
    healthy(conn, md)
    return md, f"gl-{tag}", gid


def entitlement(conn, product: str, rights: int, *, end: date | None = None) -> str:
    return conn.execute("""INSERT INTO sam.alm_license (display_name, product, license_metric, purchased_rights,
                                                        license_type, end_date, created_by)
                           VALUES ('Test hakkı', %s, 'installation', %s, %s, %s, 'test') RETURNING sys_id""",
                        (product, rights, "subscription" if end else "perpetual", end)).fetchone()[0]


def event(conn, task, action, detail):
    conn.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, 'evren:gorev', %s, %s)",
                 (task, action, Jsonb(detail)))


def run(conn, md, today: date = TODAY) -> LicenseTasks:
    worker = LicenseTasks(md, event, interval=0)
    as_worker(conn)
    worker.cycle(conn, {}, force=True, today=today)
    as_owner(conn)
    return worker


def tasks(conn, ref_prefix: str) -> list[dict]:
    cur = conn.execute("SELECT * FROM gov.task WHERE source = 'license' AND source_ref LIKE %s ORDER BY created_at",
                       (f"{ref_prefix}%",))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def test_short_product_opens_one_group_task_and_closes_when_rights_cover(tx):
    md, pid, gid = world(tx)
    entitlement(tx, pid, 1)
    w = run(tx, md)
    [t] = tasks(tx, f"product:{pid}")
    assert (t["state"], t["assignee_group"], t["assignee_basis"], t["kind"]) == ("open", gid, "support_group", "finding")
    assert "3 kurulum kullanılıyor, etkin hak 1; 2 kurulum eksik" in t["description"] and "gl-0-" not in t["description"]
    assert w.last["opened"] == 1 and w.last["short"] == 1
    run(tx, md)
    assert len(tasks(tx, f"product:{pid}")) == 1  # tek açık görev
    # Keşif sağlıksızken hak yetse bile "giderildi" denmez (sonuçsuz)
    entitlement(tx, pid, 5)
    healthy(tx, md, "warn")
    tx.execute("UPDATE ingest.source_run SET started_at = now() + interval '2 minutes' WHERE breaker_state = 'warn'")
    run(tx, md)
    assert tasks(tx, f"product:{pid}")[0]["state"] == "open"
    healthy(tx, md)
    tx.execute("UPDATE ingest.source_run SET started_at = now() + interval '3 minutes' "
               "WHERE breaker_state = 'ok' AND started_at > now()")
    run(tx, md)
    [t] = tasks(tx, f"product:{pid}")
    assert (t["state"], t["outcome"], t["closed_by"]) == ("done", "resolved", "evren:lisans")
    assert "karşılıyor" in t["outcome_note"]


def test_expiring_entitlement_task_closes_on_renewal_and_cancels_on_retire(tx):
    md, pid, _ = world(tx)
    entitlement(tx, pid, 10)
    renew = entitlement(tx, pid, 1, end=TODAY + timedelta(days=12))
    drop = entitlement(tx, pid, 1, end=TODAY + timedelta(days=20))
    run(tx, md)
    t1 = tasks(tx, f"expiring:{renew}")[0]
    assert tasks(tx, f"expiring:{drop}")[0]["state"] == "open"
    assert "12 gün" in t1["description"] and (t1["due_at"].date() - TODAY).days in (9, 10)  # süre ≤ politika
    tx.execute("UPDATE sam.alm_license SET end_date = %s WHERE sys_id = %s", (TODAY + timedelta(days=200), renew))
    tx.execute("""UPDATE sam.alm_license SET state = 'retired', retired_at = now(), retired_by = 'test',
                         retire_reason = 'Yenilenmeyecek, sözleşme bitti.' WHERE sys_id = %s""", (drop,))
    run(tx, md)
    assert (tasks(tx, f"expiring:{renew}")[0]["outcome"], tasks(tx, f"expiring:{drop}")[0]["state"]) == (
        "resolved", "cancelled")
    # Süresi geçmiş hak için yeni görev açılmaz (uyarı yalnız ileriye)
    old = entitlement(tx, pid, 1, end=TODAY - timedelta(days=1))
    run(tx, md)
    assert tasks(tx, f"expiring:{old}") == []


def test_missing_group_opens_unassigned_and_disabled_policy_does_nothing(tx):
    md, pid, _ = world(tx, group=None)
    md = replace(md, licensing={**md.licensing, "tasks": {"enabled": True, "group": "Olmayan Grup", "due_days": 5}})
    run(tx, md)
    [t] = tasks(tx, f"product:{pid}")
    assert (t["assignee_basis"], t["assignee_group"]) == ("unassigned", None)
    off = replace(md, licensing={**md.licensing, "tasks": {"enabled": False}})
    assert run(tx, off).last == {"state": "kapalı"}


def test_lis01_control_counts_short_products_without_ci_names(tx):
    md, pid, _ = world(tx)
    as_worker(tx)
    r = evaluate_builtin(tx, md, "LIS-01")
    assert (r.status, r.exceptions, r.sample_size) == ("fail", 1, 1)  # hakkı yok
    assert r.evidence[0]["name"].startswith("GL ") and r.evidence[0]["gap"] == 3 and "gl-0" not in r.details
    as_owner(tx)
    entitlement(tx, pid, 3)
    as_worker(tx)
    assert evaluate_builtin(tx, md, "LIS-01").status == "pass"
    as_owner(tx)
    healthy(tx, md, "warn")
    tx.execute("UPDATE ingest.source_run SET started_at = now() + interval '5 minutes' WHERE breaker_state = 'warn'")
    as_worker(tx)
    unsure = evaluate_builtin(tx, md, "LIS-01")
    assert unsure.status == "inconclusive" and unsure.provenance["collection_status"] == "partial"
    empty = replace(md, licensing={"version": 1, "products": []})
    assert evaluate_builtin(tx, empty, "LIS-01").status == "not_applicable"
    as_owner(tx)


def test_worker_reads_entitlements_but_cannot_change_them_or_close_tasks_directly(tx):
    md, pid, _ = world(tx)
    lid = entitlement(tx, pid, 1)
    run(tx, md)
    [t] = tasks(tx, f"product:{pid}")
    for stmt, args in (("UPDATE sam.alm_license SET purchased_rights = 99 WHERE sys_id = %s", (lid,)),
                       ("SELECT count(*) FROM sam.alm_license_history", ()),
                       ("UPDATE gov.task SET state = 'done', outcome = 'resolved', closed_by = 'x', closed_at = now() "
                        "WHERE sys_id = %s", (t["sys_id"],))):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
            as_worker(tx)
            tx.execute(stmt, args)
    as_worker(tx)
    with pytest.raises(psycopg.errors.InvalidParameterValue), tx.transaction():
        tx.execute("SELECT gov.close_license_task(%s, 1, true)", (t["sys_id"],))
    # Başka kaynaklı görev bu işlevle kapanmaz
    as_owner(tx)
    other = tx.execute("""INSERT INTO gov.task (kind, title, assignee_basis, due_at, source, channel, created_by)
                          VALUES ('manual', 'Elle görev', 'unassigned', now() + interval '1 day', 'manual', 'evren',
                                  'test') RETURNING sys_id""").fetchone()[0]
    as_worker(tx)
    assert tx.execute("SELECT gov.close_license_task(%s, 30, true)", (other,)).fetchone()[0] is None
    as_owner(tx)


# ---------------------------------------------------------------------------------------------- GRC yansıması
def exporter(sim: GrcSimulator) -> GrcExporter:
    client = GrcClient("https://grc.ornek.test", key=sim.api_key, transport=sim)
    return GrcExporter(MD, client=client, mode="simülatör", public_url="https://evren.ornek.test", simulator=sim)


def test_grc_supplier_and_contract_mirror(tx):
    sim = GrcSimulator()
    sim.suppliers.append({"id": 99, "code": "kötü kod!", "name": "Geçersiz kod atlanır"})
    ex = exporter(sim)
    as_worker(tx)
    assert ex.refresh_reference(tx, force=True) == 3 + 5
    as_owner(tx)
    assert tx.execute("SELECT supplier, end_date, status FROM sam.grc_contract WHERE code = 'SOZ-0062'").fetchone() == (
        "TED-0040", date(2027, 5, 31), "active")
    assert tx.execute("SELECT suppliers, contracts, error FROM sam.grc_sync").fetchone() == (3, 5, None)
    # GRC boş dönerse ya da hata verirse önceki yansıma korunur, hata kaydedilir
    sim.suppliers.clear()
    sim.contracts.clear()
    as_worker(tx)
    assert ex.refresh_reference(tx, force=True) == 0
    sim.fail_next = 1
    assert ex.refresh_reference(tx, force=True) == 0
    as_owner(tx)
    assert tx.execute("SELECT count(*) FROM sam.grc_supplier").fetchone()[0] == 3
    assert tx.execute("SELECT error FROM sam.grc_sync").fetchone()[0]
    # Yansıma yalnız görev çalışanınca yazılır; API ve denetçi okur
    for role in ("evren_app_api", "evren_auditor_ro"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
            tx.execute(f"SET LOCAL ROLE {role}")
            tx.execute("DELETE FROM sam.grc_supplier")


def test_first_cycle_runs_even_on_a_freshly_booted_machine(tx, monkeypatch):
    """time.monotonic() makinenin açık kalma süresidir; aralıktan kısa süredir açık makinede ilk tur atlanmamalı."""
    import time as _time

    monkeypatch.setattr(_time, "monotonic", lambda: 120.0)
    md, pid, _ = world(tx)
    w = LicenseTasks(md, event)  # varsayılan aralık 1 saat, zorlamasız
    as_worker(tx)
    w.cycle(tx, {})
    ex = exporter(GrcSimulator())
    assert ex.refresh_reference(tx) == 8 and ex.refresh_controls(tx) > 0
    as_owner(tx)
    assert w.last["state"] == "ok" and len(tasks(tx, f"product:{pid}")) == 1
