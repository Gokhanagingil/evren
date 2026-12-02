"""Seçim listesinin eşlenen eski değerleri (C1.8b, F1-41, ADR-0090, göç 0088) — gerçek uzlaştırıcı ve PostgreSQL.

Kaynak alt kategoriye serbest metin gönderir ("Sunucu"). Liste dışı değer olduğu gibi yazılır (ServiceNow da saklar).
Eşleme yayımlanıp dağıtılınca uzlaştırıcı o eski değeri taşıyan CI'ları yeniden uzlaştırır ve değer liste değerine
çevrilir; "bu değer nereden geldi?" sorusunda kaynağın yazımı görünür. Kullanımdan kaldırılan değeri kaynak göndermeye
devam ederse yazılır. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid

from test_store_pg import NOW, fetch, rec

from evren_core.changeset import Change, apply_changes
from evren_reconciler import ReconcilerStore


def _fresh(conn) -> None:
    conn.execute("RESET ROLE")
    conn.execute("DELETE FROM meta.reconcile_fingerprint; DELETE FROM meta.rule_rollout; DELETE FROM meta.applied_change_file")
    conn.execute("SET ROLE evren_app_reconciler")


def _sub(conn, ci):
    return fetch(conn, "SELECT category, subcategory FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0]


def test_published_alias_rewrites_existing_values_and_maps_new_records(as_reconciler, metadata):
    _fresh(as_reconciler)
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    assert store.register_rule_rollout() is None  # temel çizgi (seçim listelerinin izi dahil)
    tag = uuid.uuid4().hex[:6].upper()
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    a = store.apply(rec("ServiceNow", f"sn-{tag}-a", run, name=f"al-{tag}-a", serial_number=f"AL{tag}A",
                        category="Hardware", subcategory="Sunucu")).ci_sys_id
    b = store.apply(rec("ServiceNow", f"sn-{tag}-b", run, name=f"al-{tag}-b", serial_number=f"AL{tag}B",
                        category="Hardware", subcategory="SERVER ")).ci_sys_id
    c = store.apply(rec("ServiceNow", f"sn-{tag}-c", run, name=f"al-{tag}-c", serial_number=f"AL{tag}C",
                        category="Hardware", subcategory="Computer")).ci_sys_id
    assert _sub(as_reconciler, a) == ("Hardware", "Sunucu")  # liste dışı değer olduğu gibi saklanır

    mapped = apply_changes(metadata, [Change("modify_choice", "cmdb_ci", "subcategory",
                                             {"value": "Computer", "aliases": ["Sunucu", "Server"]})])
    mapped.applied_changes = ("202612021930-c18b0001-alt-kategori-eslemesi.yaml",)
    deployed = ReconcilerStore(as_reconciler, mapped, clock=lambda: NOW)
    job = deployed.register_rule_rollout()
    assert job is not None and job["classes"] == [] and job["alias_total"] >= 2 and "sys_id" not in job
    assert deployed.register_rule_rollout() is None
    out = deployed.apply_rule_rollouts(max_batches=100, batch=500)
    assert out["running"] is False and out["failed"] == 0 and out["changed"] >= 2
    assert _sub(as_reconciler, a) == ("Hardware", "Computer") and _sub(as_reconciler, b)[1] == "Computer"
    assert _sub(as_reconciler, c)[1] == "Computer"
    match, status = fetch(as_reconciler, "SELECT value_match, status FROM meta.rule_rollout WHERE sys_id = %s",
                          job["alias_ids"][0])[0]
    assert status == "done" and match["field"] == "subcategory" and match["values"] == ["server", "sunucu"]
    # "Bu değer nereden geldi?": kaynağın yazımı kazananın yanında
    winners = fetch(as_reconciler, "SELECT winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", a)[0][0]
    assert winners["subcategory"]["normalized_from"] == "Sunucu" and winners["subcategory"]["source"] == "ServiceNow"

    # Yeni gelen kayıt alımda çevrilir; eşlemesi olmayan yazım olduğu gibi kalır
    run2 = deployed.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    d = deployed.apply(rec("ServiceNow", f"sn-{tag}-d", run2, name=f"al-{tag}-d", serial_number=f"AL{tag}D",
                           category="Hardware", subcategory="sunucu")).ci_sys_id
    e = deployed.apply(rec("ServiceNow", f"sn-{tag}-e", run2, name=f"al-{tag}-e", serial_number=f"AL{tag}E",
                           category="Hardware", subcategory="Blade")).ci_sys_id
    assert _sub(as_reconciler, d)[1] == "Computer" and _sub(as_reconciler, e)[1] == "Blade"


def test_deactivated_value_from_a_source_is_still_written(as_reconciler, metadata):
    """Kullanımdan kaldırma yalnız yeni elle seçimi engeller; kaynağın gönderdiği değer gerçeği yansıtır."""
    retired = apply_changes(metadata, [Change("modify_choice", "cmdb_ci", "used_for",
                                              {"value": "Demonstration", "inactive": True})])
    store = ReconcilerStore(as_reconciler, retired, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6].upper()
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = store.apply(rec("ServiceNow", f"sn-{tag}-x", run, name=f"de-{tag}", serial_number=f"DE{tag}",
                         used_for="Demonstration")).ci_sys_id
    assert fetch(as_reconciler, "SELECT used_for FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0] == "Demonstration"
