"""Normalleştirme (C1.4, ADR-0085, göç 0082): üretici adının şirket kaydına çözülmesi ve yeni eşlemenin var olan CI'lara
yansıması.

Keşif üreticiyi metin olarak gönderir ("HPE", "Dell Inc."); ``manufacturer`` şirket tablosuna başvurudur. Uzlaştırıcı
metni takma ad kataloğu ve şirket adının karşılaştırma anahtarıyla çözer; çözülemeyen değer gerekçesiyle düşürülür.
Yeni takma ad ya da yeni şirket kaydı gelince yalnız üreticisi çözülemeyen CI'lar yeniden uzlaştırılır.
"""
from __future__ import annotations

import copy
import uuid

from test_store_pg import NOW, fetch, rec

from evren_core.policy_edit import apply_policy
from evren_reconciler import ReconcilerStore


def _company(conn, name: str, maker: bool = True) -> str:
    sid = uuid.uuid4().hex
    conn.execute("RESET ROLE")  # şirket referans verisidir: fikstür sahip rolüyle yazar (replika rolü ref'e yazamaz)
    conn.execute("INSERT INTO ref.core_company (sys_id, name, manufacturer) VALUES (%s, %s, %s)", (sid, name, maker))
    conn.execute("RESET ROLE")
    conn.execute("SET ROLE evren_app_reconciler")
    return sid


def _state(conn, ci):
    row = fetch(conn, """SELECT c.manufacturer, s.winners -> 'manufacturer', s.conflicts -> '_dropped' -> 'manufacturer'
                           FROM cmdb.cmdb_ci c JOIN cmdb.ci_reconciliation_state s ON s.ci_sys_id = c.sys_id
                          WHERE c.sys_id = %s""", ci)
    return row[0]


def _drain(store) -> None:
    store.register_normalization_rollout()
    store.apply_rule_rollouts(max_batches=200, batch=100)


def test_manufacturer_name_resolves_and_new_alias_reaches_dropped_cis_only(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    acme = _company(as_reconciler, f"Acme{tag} Inc.")
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    _drain(store)  # önceki testlerin ve demonun bekleyen işi kalmasın
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ok = store.apply(rec("BMC", f"nm1-{tag}", run, name=f"nrm1-{tag}", serial_number=f"NRMA{tag}",
                         manufacturer=f"ACME{tag}, Inc")).ci_sys_id
    lost = store.apply(rec("BMC", f"nm2-{tag}", run, name=f"nrm2-{tag}", serial_number=f"NRMB{tag}",
                           manufacturer=f"Zeta{tag}")).ci_sys_id
    sid, won, dropped = _state(as_reconciler, ok)
    assert sid == acme and won["normalized_from"] == f"ACME{tag}, Inc" and dropped is None   # şirket ekleri önemsiz
    sid, won, dropped = _state(as_reconciler, lost)
    assert sid is None and won is None
    assert dropped["value"] == f"Zeta{tag}" and "Normalleştirme" in dropped["reason"]

    # Aynı ada uyan iki üretici kaydı: yanlış bağ yerine boş kalır
    _company(as_reconciler, f"Dup{tag}")
    _company(as_reconciler, f"Dup{tag} Ltd.")
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    amb = store.apply(rec("BMC", f"nm3-{tag}", run, name=f"nrm3-{tag}", serial_number=f"NRMC{tag}",
                          manufacturer=f"DUP{tag}")).ci_sys_id
    assert "birden çok" in _state(as_reconciler, amb)[2]["reason"]

    # Panelden takma ad yayınlanır (politika katmanı): yeni şirket kaydı + "Zeta…" → "Zeta Holding…"
    zeta = _company(as_reconciler, f"Zeta Holding {tag}")
    policy = copy.deepcopy(metadata)
    apply_policy(policy, "normalization", "manufacturers",
                 {"value": [{"alias": f"Zeta{tag}", "name": f"Zeta Holding {tag}"}, *metadata.normalization["manufacturers"]]})
    published = ReconcilerStore(as_reconciler, policy, clock=lambda: NOW)
    job = published.register_normalization_rollout()
    assert job is not None and job["dropped_attr"] == "manufacturer" and job["total"] >= 2
    assert published.register_normalization_rollout() is None          # iz aynı: ikinci iş açılmaz
    before = fetch(as_reconciler, "SELECT sys_mod_count FROM cmdb.cmdb_ci WHERE sys_id = %s", ok)[0][0]
    out = published.apply_rule_rollouts(max_batches=200, batch=100)
    assert out["failed"] == 0 and out["changed"] >= 1
    assert _state(as_reconciler, lost)[0] == zeta
    assert _state(as_reconciler, lost)[1]["normalized_from"] == f"Zeta{tag}"
    # Üreticisi zaten çözülmüş CI'a dokunulmaz (yalnız düşürülmüş alanı olanlar)
    assert fetch(as_reconciler, "SELECT sys_mod_count FROM cmdb.cmdb_ci WHERE sys_id = %s", ok)[0][0] == before
    assert fetch(as_reconciler, "SELECT dropped_attr, status FROM meta.rule_rollout WHERE sys_id = %s",
                 job["sys_id"])[0] == ("manufacturer", "done")
