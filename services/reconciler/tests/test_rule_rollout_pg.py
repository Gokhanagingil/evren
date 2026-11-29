"""Kural değişikliğinin dağıtımdan sonra uygulanması (K1.5, ADR-0047, göç 0044).

Uzlaştırıcı içeriği değişmeyen kaynak kaydını yeniden uzlaştırmaz; dağıtılan kural var olan CI'lara ancak çalışan
başlarken kural izi karşılaştırılıp etkilenen sınıflar ve kaynaklar yeniden uzlaştırılınca yansır.
"""
from __future__ import annotations

import uuid

from test_store_pg import NOW, fetch, fetch_audit, rec

from evren_core.changeset import Change, apply_changes
from evren_reconciler import ReconcilerStore

HW = ["cpu_count", "cpu_core_count", "cpu_speed", "cpu_type", "ram", "disk_space", "virtual"]


def _fresh(conn) -> None:
    """Bu test kendi temel çizgisiyle başlar (işlem sonunda geri alınır)."""
    conn.execute("RESET ROLE")
    conn.execute("DELETE FROM meta.reconcile_fingerprint; DELETE FROM meta.rule_rollout; DELETE FROM meta.applied_change_file")
    conn.execute("SET ROLE evren_app_reconciler")


def _server(store: ReconcilerStore, tag: str) -> str:
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = store.apply(rec("BMC", f"{tag}-b", bmc, name=f"srv-{tag}", serial_number=f"CZJ{tag.upper()}9", ram=8192)).ci_sys_id
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    assert store.apply(rec("vCenter", f"{tag}-v", vc, name=f"srv-{tag}", serial_number=f"CZJ{tag.upper()}9",
                           ram=16384)).ci_sys_id == ci
    return ci


def _ram(conn, ci):
    return fetch(conn, "SELECT class_attributes->>'ram' FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]


def test_deployed_rule_change_reaches_existing_cis_once(as_reconciler, metadata):
    _fresh(as_reconciler)
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    assert store.register_rule_rollout() is None  # ilk çalıştırma: yalnız temel çizgi
    ci = _server(store, "ro1")
    assert _ram(as_reconciler, ci) == "16384"  # donanımda sanallaştırma önce

    # "Dağıtım": keşif öne alınır (değişiklik dosyası uygulanmış metadata ile çalışan yeniden başlar)
    swapped = apply_changes(metadata, [Change("set_reconciliation_rule", "cmdb_ci_computer", None, {
        "attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 200, "Manual": 900}})])
    swapped.applied_changes = ("202611291800-abcdef01-kesif-once.yaml",)
    deployed = ReconcilerStore(as_reconciler, swapped, clock=lambda: NOW)
    # Kaynak verisi değişmeden yeni çalışma: içerik aynı olduğu için uzlaştırılmaz (boşluğun kendisi)
    vc = deployed.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    assert deployed.apply(rec("vCenter", "ro1-v", vc, name="srv-ro1", serial_number="CZJRO19", ram=16384)).outcome == "unchanged"
    assert _ram(as_reconciler, ci) == "16384"

    job = deployed.register_rule_rollout()
    assert job is not None and "cmdb_ci_linux_server" in job["classes"] and "cmdb_ci_netgear" not in job["classes"]
    assert job["sources"] == [] and job["total"] >= 1 and job["change_files"] == ["202611291800-abcdef01-kesif-once.yaml"]
    assert deployed.register_rule_rollout() is None  # aynı dağıtım ikinci kez iş açmaz

    out = deployed.apply_rule_rollouts(max_batches=100, batch=50)
    assert out["running"] is False and out["cis"] == job["total"] and out["changed"] >= 1 and out["failed"] == 0
    assert _ram(as_reconciler, ci) == "8192"  # kural var olan CI'a yansıdı
    status, done, total, changed = fetch(as_reconciler, """SELECT status, done, total, changed FROM meta.rule_rollout
                                                            WHERE sys_id = %s""", job["sys_id"])[0]
    assert (status, done) == ("done", total) and changed >= 1
    reason = fetch_audit(as_reconciler, """SELECT reason FROM audit.ci_change WHERE ci_sys_id = %s AND attribute = 'ram'
                                            ORDER BY id DESC LIMIT 1""", ci)[0][0]
    assert reason == "schema"
    assert fetch(as_reconciler, "SELECT name FROM meta.applied_change_file") == [("202611291800-abcdef01-kesif-once.yaml",)]
    assert deployed.apply_rule_rollouts()["batches"] == 0


def test_source_lifecycle_change_rereconciles_only_that_sources_cis(as_reconciler, metadata):
    _fresh(as_reconciler)
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    store.register_rule_rollout()
    ci = _server(store, "ro2")
    retiring = apply_changes(metadata, [Change("set_source_lifecycle", "ingest.data_source", "vCenter",
                                               {"lifecycle": "retiring"})])
    job = ReconcilerStore(as_reconciler, retiring, clock=lambda: NOW).register_rule_rollout()
    assert job is not None and job["classes"] == [] and job["sources"] == ["vCenter"]
    linked = fetch(as_reconciler, "SELECT count(DISTINCT ci_sys_id) FROM ingest.identity_link WHERE data_source = "
                                  "'vCenter' AND active")[0][0]
    assert job["total"] == linked and ci


def test_worker_turn_registers_and_finishes_the_rollout(as_reconciler, metadata):
    from evren_reconciler.worker import Worker, WorkerConfig

    _fresh(as_reconciler)
    ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW).register_rule_rollout()
    ci = _server(ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW), "ro3")
    swapped = apply_changes(metadata, [Change("set_reconciliation_rule", "cmdb_ci_computer", None, {
        "attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 200, "Manual": 900}})])
    worker = Worker(WorkerConfig(conninfo="", role="", poll_seconds=30, worker_id=f"k15-{uuid.uuid4().hex[:6]}",
                                 rollout_batches=1000), swapped)
    totals = worker.run_once(as_reconciler)
    assert totals["rollout"] >= 1 and worker.rollout_running is False
    assert worker.details()["rule_rollout_running"] is False
    assert _ram(as_reconciler, ci) == "8192"
