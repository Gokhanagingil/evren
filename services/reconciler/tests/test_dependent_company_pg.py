"""Bağımlı CI'ın şirketi (T1.6, F1-47, ADR-0102) — gerçek uzlaştırıcı ve PostgreSQL, en az yetkili rol.

Ağ adaptörü ana CI'ın parçasıdır: şirketi boşsa ana CI'ın şirketi Platform rolüyle en düşük öncelikte yazılır
(gerekçesi "Ana CI'dan"). Böylece müşteri personeli kendi sunucusunun bağımlılarını görür. Ana CI'ın şirketi değişince
bağımlı da değişir. Ana CI'ın şirketi yoksa bağımlıya şirket yazılmaz; keşif kaynağının kendi şirketi yetkisizdir
(kural 5). Her test geri alınan bir işlemde çalışır; veriler sentetiktir.
"""
from __future__ import annotations

import uuid

from test_store_pg import NOW, fetch, rec

from evren_core.envelope import ParentRef
from evren_reconciler import ReconcilerStore


def _companies(conn, tag):
    ids = {k: uuid.uuid4().hex for k in ("a", "b")}
    conn.execute("RESET ROLE")
    conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                 (ids["a"], f"Anadolu {tag}", ids["b"], f"Bora {tag}"))
    conn.execute("SET ROLE evren_app_reconciler")
    return ids


def _nic(key, run, parent, mac, **attrs):
    r = rec("NNMi", key, run, "cmdb_ci_network_adapter", name=key.split("/")[-1], mac_address=mac, **attrs)
    return r.model_copy(update={"parent": ParentRef(source_key=parent, data_source="vCenter")})


def _company(conn, ci):
    return fetch(conn, "SELECT company FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]


def test_dependent_takes_parent_company_and_follows_its_change(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    ids = _companies(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    vm = store.apply(rec("vCenter", f"vm-{tag}", vc, name=f"bag-{tag}", serial_number=f"BG{tag}0001")).ci_sys_id
    bare = store.apply(rec("vCenter", f"vm2-{tag}", vc, name=f"bos-{tag}", serial_number=f"BS{tag}0001")).ci_sys_id
    store.finish_run(vc)
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    assert store.apply(rec("ServiceNow", f"sn-{tag}", sn, name=f"bag-{tag}", serial_number=f"BG{tag}0001",
                           company=ids["a"])).ci_sys_id == vm
    store.finish_run(sn)
    assert _company(as_reconciler, vm) == ids["a"]
    nn = store.start_run(uuid.uuid4(), "NNMi", started_at=NOW)
    # Keşif kaynağının şirketi yetkisiz; ana CI'ın şirketi Platform rolüyle yazılır
    nic = store.apply(_nic(f"vm-{tag}/eth0", nn, f"vm-{tag}", "00:50:56:aa:bb:01", company=ids["b"])).ci_sys_id
    lone = store.apply(_nic(f"vm2-{tag}/eth0", nn, f"vm2-{tag}", "00:50:56:aa:bb:02")).ci_sys_id
    store.finish_run(nn)
    assert nic and lone and _company(as_reconciler, nic) == ids["a"]
    (winner,) = fetch(as_reconciler, "SELECT winners->'company' FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                      nic)[0]
    assert winner["role"] == "Platform" and winner["reason"].startswith(f"Ana CI'dan: bağımlı CI ana CI'ın şirketini "
                                                                        f"taşır (bag-{tag})")
    assert _company(as_reconciler, bare) is None and _company(as_reconciler, lone) is None  # ana CI'ın şirketi yok
    # Ana CI'ın şirketi değişti: bağımlı da değişir (ana CI'ın uzlaştırması bağımlıları yeniden uzlaştırır)
    sn2 = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(rec("ServiceNow", f"sn-{tag}", sn2, name=f"bag-{tag}", serial_number=f"BG{tag}0001", company=ids["b"]))
    store.finish_run(sn2)
    assert _company(as_reconciler, vm) == ids["b"] and _company(as_reconciler, nic) == ids["b"]
