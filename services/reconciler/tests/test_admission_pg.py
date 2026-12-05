"""CMDB'ye alma politikası (V1, F1-50, ADR-0103) — gerçek uzlaştırıcı ve PostgreSQL, en az yetkili rol.

Kural yalnız yeni CI açılmasını engeller: alınmayan kayıt saklanır, nedeni bekletme tablosunda; aynı içerik yeniden
gelince yine değerlendirilir. Bekleme kuralı süre dolunca kaydı alır (kaynak yeniden göndermese de, yeniden
değerlendirmeyle). Kural kapanınca bekleyen kayıt alınır. Var olan CI'a kimlikle bağlanan kayıt yine bağlanır.
Kimliği yetersiz ve alınmayan kayıt kuyruğa düşmez. Her test geri alınan bir işlemde çalışır; veriler sentetiktir.
"""
from __future__ import annotations

import copy
import uuid
from datetime import timedelta

from test_store_pg import NOW, fetch, rec

from evren_core.envelope import IngestRecord, RelationRef
from evren_reconciler import ReconcilerStore

RUNS_ON = "Runs on::Runs"
DEPENDS = "Depends on::Used by"

RULES = [
    {"id": "gecici", "label": "Geçici sunucu", "class": "cmdb_ci_server", "attribute": "name", "op": "starts_with",
     "value": "tmp-", "action": "exclude", "reason": "Deneme sunucusu kurumun varlığı değil"},
    {"id": "sanal-bekle", "label": "Yeni sanal makine", "class": "cmdb_ci_vmware_instance", "role": "Virtualization",
     "action": "wait", "wait_hours": 24, "reason": "Kısa ömürlü sanal makine CMDB'yi kirletmesin"},
]


def _md(metadata, rules=RULES):
    md = copy.deepcopy(metadata)
    md.admission = {"version": 1, "rules": copy.deepcopy(rules)}
    return md


def _hold(conn, key):
    rows = fetch(conn, "SELECT rule_id, action, until FROM ingest.admission_hold WHERE source_key = %s", key)
    return rows[0] if rows else None


def _links(conn, key):
    return fetch(conn, "SELECT ci_sys_id FROM ingest.identity_link WHERE source_key = %s AND active", key)


def test_excluded_record_is_kept_without_a_ci_and_reevaluated(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    clock = {"now": NOW}
    store = ReconcilerStore(as_reconciler, _md(metadata), clock=lambda: clock["now"])
    run = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    held = store.apply(rec("vCenter", f"vm-{tag}-t", run, name=f"TMP-{tag}", serial_number=f"TMP{tag}0001"))
    kept = store.apply(rec("vCenter", f"vm-{tag}-u", run, name=f"uretim-{tag}", serial_number=f"URT{tag}0001"))
    assert held.outcome == "not_admitted" and held.ci_sys_id is None and "Geçici sunucu" in held.summary
    assert kept.outcome == "new" and kept.ci_sys_id
    assert _hold(as_reconciler, f"vm-{tag}-t")[:2] == ("gecici", "exclude") and not _links(as_reconciler, f"vm-{tag}-t")
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.source_record WHERE source_key = %s", f"vm-{tag}-t")[0][0]
    # Aynı içerik yeniden gelir: "değişmedi" diye geçilmez, yeniden değerlendirilir
    again = store.apply(rec("vCenter", f"vm-{tag}-t", run, name=f"TMP-{tag}", serial_number=f"TMP{tag}0001"))
    assert again.outcome == "not_admitted"
    store.finish_run(run)
    # Kural kaldırıldı (panelden yayın): yeniden değerlendirme kaynağı beklemeden kaydı alır
    open_store = ReconcilerStore(as_reconciler, _md(metadata, RULES[1:]), clock=lambda: clock["now"])
    out = open_store.recheck_admission()
    assert out["admitted"] >= 1 and _links(as_reconciler, f"vm-{tag}-t") and _hold(as_reconciler, f"vm-{tag}-t") is None


def test_wait_rule_admits_after_the_wait_without_a_new_run(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    clock = {"now": NOW}
    store = ReconcilerStore(as_reconciler, _md(metadata), clock=lambda: clock["now"])
    run = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    first = store.apply(rec("vCenter", f"vm-{tag}-w", run, "cmdb_ci_vmware_instance", name=f"yeni-{tag}",
                            serial_number=f"VMW{tag}0001"))
    store.finish_run(run)
    rule, action, until = _hold(as_reconciler, f"vm-{tag}-w")
    assert first.outcome == "not_admitted" and (rule, action) == ("sanal-bekle", "wait") and until == NOW + timedelta(hours=24)
    clock["now"] = NOW + timedelta(hours=23)
    assert store.recheck_admission(due_only=True)["admitted"] == 0
    clock["now"] = NOW + timedelta(hours=25)
    out = store.recheck_admission(due_only=True)
    assert out["admitted"] >= 1 and _links(as_reconciler, f"vm-{tag}-w") and _hold(as_reconciler, f"vm-{tag}-w") is None


def test_admitted_record_gets_its_relations_without_waiting_for_the_next_run(as_reconciler, metadata):
    """İlişkiler çalışma kapanışında yazılır; bekletmeden alınan kaydın kendi bildirdiği ve aynı kaynakta ona işaret
    eden ilişkiler alındığı anda yazılır."""
    tag = uuid.uuid4().hex[:6]
    clock = {"now": NOW}
    store = ReconcilerStore(as_reconciler, _md(metadata), clock=lambda: clock["now"])
    run = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    host = store.apply(rec("vCenter", f"vh-{tag}", run, name=f"esx-{tag}", serial_number=f"ESX{tag}0001")).ci_sys_id
    vm = IngestRecord(data_source="vCenter", run_id=run, source_key=f"vm-{tag}-r", class_hint="cmdb_ci_vmware_instance",
                      attributes={"name": f"yeni-{tag}", "serial_number": f"VMR{tag}0001"},
                      relations=[RelationRef(type=RUNS_ON, direction="parent", target_source_key=f"vh-{tag}")],
                      observed_at=NOW)
    assert store.apply(vm).outcome == "not_admitted"
    store.apply(IngestRecord(data_source="vCenter", run_id=run, source_key=f"db-{tag}", class_hint="cmdb_ci_linux_server",
                             attributes={"name": f"vt-{tag}", "serial_number": f"VTB{tag}0001"},
                             relations=[RelationRef(type=DEPENDS, direction="parent", target_source_key=f"vm-{tag}-r")],
                             observed_at=NOW))
    store.finish_run(run)
    rels = "SELECT count(*) FROM cmdb.cmdb_rel_ci WHERE child = %s OR parent = %s"
    assert fetch(as_reconciler, rels, host, host)[0][0] == 0  # alınmayan kaydın ilişkisi yazılmadı
    clock["now"] = NOW + timedelta(hours=25)
    assert store.recheck_admission(due_only=True)["admitted"] >= 1
    (ci,), = _links(as_reconciler, f"vm-{tag}-r")
    assert fetch(as_reconciler, rels, ci, ci)[0][0] == 2  # sanal makine → host ve sunucu → sanal makine


def test_policy_does_not_touch_existing_cis_and_keeps_excluded_records_out_of_the_queue(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    plain = ReconcilerStore(as_reconciler, metadata)  # politika yokken açılmış CI
    run = plain.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = plain.apply(rec("BMC", f"bmc-{tag}", run, name=f"tmp-eski-{tag}", serial_number=f"OLD{tag}0001")).ci_sys_id
    plain.finish_run(run)
    store = ReconcilerStore(as_reconciler, _md(metadata))
    run = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    # Kurala uyan ama var olan CI'a kimlikle bağlanan kayıt bağlanır (zenginleştirme; CI'a dokunulmaz)
    linked = store.apply(rec("vCenter", f"vm-{tag}-e", run, name=f"tmp-eski-{tag}", serial_number=f"OLD{tag}0001"))
    assert linked.ci_sys_id == ci and linked.outcome in ("rule_match", "score_match")
    # Kimliği yetersiz ve alınmayan kayıt kuyruğa düşmez
    weak = store.apply(rec("vCenter", f"vm-{tag}-x", run, name=f"tmp-{tag}-x"))
    store.finish_run(run)
    assert weak.outcome == "not_admitted"
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.match_candidate WHERE source_key = %s AND status = 'open'",
                 f"vm-{tag}-x")[0][0] == 0


def test_held_record_that_links_to_an_existing_ci_loses_its_hold(as_reconciler, metadata):
    """Q1: bekletilen kayıt sonradan var olan bir CI'a (aynı seri) bağlanırsa bekletme satırı kalkar; alınmayanlar
    ekranı ve Veri akışı onu "alınmadı" saymaz. Yeniden değerlendirme hâlâ bekletileni "alındı" saymaz."""
    tag = uuid.uuid4().hex[:6]
    store = ReconcilerStore(as_reconciler, _md(metadata), clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    held = store.apply(rec("vCenter", f"vm-{tag}-h", run, name=f"tmp-{tag}", serial_number=f"HLD{tag}0001"))
    other = store.apply(rec("vCenter", f"vm-{tag}-x", run, name=f"tmp-{tag}-2", serial_number=f"HLD{tag}0002"))
    assert held.outcome == other.outcome == "not_admitted" and _hold(as_reconciler, f"vm-{tag}-h")
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = uuid.uuid4().hex
    store.import_record(rec("ServiceNow", ci, sn, name=f"kayitli-{tag}", serial_number=f"HLD{tag}0001"), ci)
    out = store.recheck_admission()
    assert _links(as_reconciler, f"vm-{tag}-h") == [(ci,)] and _hold(as_reconciler, f"vm-{tag}-h") is None
    assert _hold(as_reconciler, f"vm-{tag}-x") and out["checked"] >= 2 and out["admitted"] >= 1
