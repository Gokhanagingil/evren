"""Bağımlı tanımlama kuralı değişince yerel anahtarların yeniden yazılması (C1.8, F1-38, ADR-0089, göç 0087).

Ağ adaptörü bugün ana CI içinde MAC ile tanınır. Kural "MAC yoksa ad" girdisiyle genişletilince, MAC bildirmeyen ikinci
bir kaynağın aynı adaptörü bulabilmesi için var olan adaptörlerin ad anahtarı olmalıdır. Uzlaştırıcı başlarken bağımlı
kuralın izini karşılaştırır ve anahtarları bağlı kaynak kayıtlarından yeni girdilerle yazar; eski anahtarlar kalır,
bağlar değişmez. Aynı ana CI içinde aynı adı taşıyan iki adaptör çakışma olarak sayılır. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from test_dependent_identity_pg import rec

from evren_core.changeset import Change, apply_changes
from evren_reconciler import ReconcilerStore

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
NIC = "cmdb_ci_network_adapter"


def fetch(conn, sql, *params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _fresh(conn) -> None:
    conn.execute("RESET ROLE")
    conn.execute("DELETE FROM meta.reconcile_fingerprint; DELETE FROM meta.rule_rollout; DELETE FROM meta.applied_change_file")
    conn.execute("SET ROLE evren_app_reconciler")


def _keys(conn, ci):
    return {(s, v) for s, v in fetch(conn, "SELECT signature, value FROM ingest.dependent_key WHERE ci_sys_id = %s", ci)}


def _link(conn, ds, key):
    return fetch(conn, "SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s AND active",
                 ds, key)[0][0]


def test_changed_dependent_rule_rekeys_existing_cis_so_a_second_source_finds_them(as_reconciler, metadata):
    _fresh(as_reconciler)
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    assert store.register_rule_rollout() is None  # temel çizgi (bağımlı kuralların izi dahil)
    tag = uuid.uuid4().hex[:6].upper()
    run = store.start_run(uuid.uuid4(), "NNMi", started_at=NOW)
    sw = store.apply(rec("NNMi", f"sw-{tag}", run, "cmdb_ci_ip_switch", name=f"sw-{tag}", serial_number=f"SW{tag}")).ci_sys_id
    eth = store.apply(rec("NNMi", f"sw-{tag}/if1", run, NIC, parent=f"sw-{tag}", mac_address="00:1A:2B:00:00:01",
                          name="Gi0/1")).ci_sys_id
    # Aynı cihazda aynı adı taşıyan iki adaptör (ör. iki yönetim arayüzü): MAC ile ayrı, adla ayırt edilemez
    m1 = store.apply(rec("NNMi", f"sw-{tag}/mgmt-a", run, NIC, parent=f"sw-{tag}", mac_address="00:1A:2B:00:00:02",
                         name="mgmt")).ci_sys_id
    m2 = store.apply(rec("NNMi", f"sw-{tag}/mgmt-b", run, NIC, parent=f"sw-{tag}", mac_address="00:1A:2B:00:00:03",
                         name="mgmt")).ci_sys_id
    store.finish_run(run)
    assert len({eth, m1, m2}) == 3 and _keys(as_reconciler, eth) == {("mac_address", "00:1a:2b:00:00:01")}

    # "Dağıtım": MAC yoksa ad (panelden yayımlanan değişiklik seti)
    changed = apply_changes(metadata, [Change("set_identification_rule", NIC, None, {"entries": [
        {"priority": 100, "attributes": ["mac_address"]}, {"priority": 200, "attributes": ["name"]}]})])
    changed.applied_changes = ("202612021000-c18aa001-adaptor-adi.yaml",)
    deployed = ReconcilerStore(as_reconciler, changed, clock=lambda: NOW)
    job = deployed.register_rule_rollout()
    assert job is not None and job["classes"] == [] and job["sources"] == [] and "sys_id" not in job  # uzlaştırma yok
    assert job["rekey_classes"] == [NIC] and job["rekey_total"] >= 3
    assert deployed.register_rule_rollout() is None  # aynı dağıtım ikinci kez iş açmaz

    out = deployed.apply_rule_rollouts(max_batches=100, batch=500)
    assert out["running"] is False and out["failed"] == 0 and out["cis"] == job["rekey_total"]
    status, done, total, conflicts, files = fetch(as_reconciler, """SELECT status, done, total, conflicts, change_files
                                                                     FROM meta.rule_rollout WHERE sys_id = %s""",
                                                  job["rekey_id"])[0]
    assert (status, done) == ("done", total) and conflicts >= 1 and files == ["202612021000-c18aa001-adaptor-adi.yaml"]
    # Yeni anahtar yazıldı, eskisi silinmedi (kural 3); aynı adlı iki adaptörden yalnız biri adı aldı
    assert _keys(as_reconciler, eth) == {("mac_address", "00:1a:2b:00:00:01"), ("name", "gi0/1")}
    named = [ci for ci in (m1, m2) if ("name", "mgmt") in _keys(as_reconciler, ci)]
    assert len(named) == 1

    # MAC bildirmeyen ikinci kaynak aynı adaptörü adıyla bulur: mükerrer CI açılmaz
    run2 = deployed.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    hit = deployed.apply(rec("BMC", f"{tag}-if1", run2, NIC, parent=f"sw-{tag}", parent_ds="NNMi", name="Gi0/1"))
    assert hit.outcome == "rule_match" and hit.ci_sys_id == eth
    assert _link(as_reconciler, "BMC", f"{tag}-if1") == eth
    # Üst CI değişmedi; bağımlı CI küresel dizine girmedi
    assert {r[0] for r in fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s",
                                eth)} == {sw}
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE ci_sys_id = %s", eth)[0][0] == 0


def test_without_the_rekey_the_second_source_would_open_a_duplicate(as_reconciler, metadata):
    """Boşluğun kendisi: girdi değiştiği hâlde anahtarlar yazılmamışsa ikinci kaynak yeni CI açar."""
    _fresh(as_reconciler)
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    store.register_rule_rollout()
    tag = uuid.uuid4().hex[:6].upper()
    run = store.start_run(uuid.uuid4(), "NNMi", started_at=NOW)
    store.apply(rec("NNMi", f"sw-{tag}", run, "cmdb_ci_ip_switch", name=f"sw-{tag}", serial_number=f"SW{tag}"))
    eth = store.apply(rec("NNMi", f"sw-{tag}/if2", run, NIC, parent=f"sw-{tag}", mac_address="00:1A:2B:00:00:09",
                          name="Gi0/2")).ci_sys_id
    store.finish_run(run)
    changed = apply_changes(metadata, [Change("set_identification_rule", NIC, None, {"entries": [
        {"priority": 100, "attributes": ["mac_address"]}, {"priority": 200, "attributes": ["name"]}]})])
    deployed = ReconcilerStore(as_reconciler, changed, clock=lambda: NOW)
    run2 = deployed.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    dup = deployed.apply(rec("BMC", f"{tag}-if2", run2, NIC, parent=f"sw-{tag}", parent_ds="NNMi", name="Gi0/2"))
    assert dup.outcome == "new" and dup.ci_sys_id != eth


def test_changed_cost_reconciles_and_audits_the_old_number(as_reconciler, metadata):
    """C1.8'de bulunan hata: ``cost`` sayısal sütundur, Decimal okunur; maliyeti değişen CI'ın denetim kaydı yazılamıyor
    ve uzlaştırması düşüyordu (yeniden uzlaştırma işinde de)."""
    from test_store_pg import rec as server

    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6].upper()
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = store.apply(server("ServiceNow", f"cost-{tag}", run, name=f"mt-{tag}", serial_number=f"MT{tag}",
                            cost=100, cost_cc="TRY")).ci_sys_id
    run2 = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    res = store.apply(server("ServiceNow", f"cost-{tag}", run2, name=f"mt-{tag}", serial_number=f"MT{tag}",
                             cost=150.5, cost_cc="TRY"))
    assert res.ci_sys_id == ci and res.outcome != "failed"
    assert float(fetch(as_reconciler, "SELECT cost FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]) == 150.5
    as_reconciler.execute("RESET ROLE")
    old, new = fetch(as_reconciler, """SELECT old_value, new_value FROM audit.ci_change WHERE ci_sys_id = %s
                                         AND attribute = 'cost' ORDER BY id DESC LIMIT 1""", ci)[0]
    as_reconciler.execute("SET ROLE evren_app_reconciler")
    assert (old, new) == (100, 150.5)
    # Değer aynıyken zorla yeniden uzlaştırma (yeniden uzlaştırma işinin yolu) düşmez ve "değişti" demez
    with as_reconciler.cursor() as cur:
        assert not [c for c in store._reconcile(cur, ci, None, force=True, reason="schema") if c["attribute"] == "cost"]
    # Negatif ya da sayı olmayan maliyet golden record'a yazılmaz (gerekçesiyle düşürülür)
    run3 = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(server("ServiceNow", f"cost-{tag}", run3, name=f"mt-{tag}", serial_number=f"MT{tag}", cost="yok",
                       cost_cc="TRY"))
    assert float(fetch(as_reconciler, "SELECT cost FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]) == 150.5
    dropped = fetch(as_reconciler, "SELECT conflicts -> '_dropped' -> 'cost' FROM cmdb.ci_reconciliation_state "
                                   "WHERE ci_sys_id = %s", ci)[0][0]
    assert dropped and dropped["value"] == "yok"
