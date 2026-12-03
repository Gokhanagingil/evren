"""Kimlik müşteri kapsamında (T1.3, F1-47, ADR-0102) — gerçek uzlaştırıcı ve PostgreSQL.

İki müşterinin aynı adlı ve aynı özel IP'li sunucusu iki ayrı CI olur ve her biri kendi müşterisinin şirketini alır.
Seri başka müşterinin CI'ına uyarsa kayıt "farklı müşteri" gerekçesiyle kuyruğa düşer. Kapsamsız paylaşılan araç
müşteri CI'ına seriyle bağlanır, adla bağlanmaz. ITSM kaydının kapsamı kendi şirketinden gelir. Her test geri alınan
bir işlemde çalışır; veriler sentetiktir.
"""
from __future__ import annotations

import uuid

from test_store_pg import NOW, fetch, rec

from evren_reconciler import ReconcilerStore


def _seed(conn, tag):
    ids = {k: uuid.uuid4().hex for k in ("a", "b")}
    conn.execute("RESET ROLE")
    conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                 (ids["a"], f"Anadolu {tag}", ids["b"], f"Bora {tag}"))
    conn.execute("SET ROLE evren_app_reconciler")
    return ids


def _scoped(record, scope):
    return record.model_copy(update={"context": {**record.context, "customer_scope": scope}})


def _company(conn, ci):
    return fetch(conn, "SELECT company FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]


def test_same_name_and_ip_in_two_customers_are_two_cis_and_serial_clash_is_queued(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    ids = _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    name, ip = f"web-{tag}", "10.77.0.5"
    va = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    a = store.apply(_scoped(rec("vCenter", f"a-{tag}", va, name=name, ip_address=ip, serial_number=f"VMW{tag}A"),
                            f"Anadolu {tag}"))
    b = store.apply(_scoped(rec("vCenter", f"b-{tag}", va, name=name, ip_address=ip, serial_number=f"VMW{tag}B"),
                            f"Bora {tag}"))
    assert a.outcome == "new" and b.outcome == "new" and a.ci_sys_id != b.ci_sys_id
    assert (_company(as_reconciler, a.ci_sys_id), _company(as_reconciler, b.ci_sys_id)) == (ids["a"], ids["b"])
    # B'nin başka bir aracı A'nın CI'ının serisini bildirirse kendiliğinden birleşmez
    clash = store.apply(_scoped(rec("vCenter", f"b2-{tag}", va, name=f"baska-{tag}", serial_number=f"VMW{tag}A"),
                                f"Bora {tag}"))
    store.finish_run(va)
    assert clash.outcome == "review" and clash.summary.startswith("İnceleme")
    reasons = fetch(as_reconciler, """SELECT reason FROM ingest.match_candidate
                                       WHERE data_source = 'vCenter' AND source_key = %s""", f"b2-{tag}")
    assert reasons and "Farklı müşteri" in reasons[0][0], reasons


def test_shared_tool_binds_by_serial_not_by_name_and_itsm_uses_its_company(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    ids = _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    name = f"app-{tag}"
    va = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    a = store.apply(_scoped(rec("vCenter", f"a-{tag}", va, name=name, ip_address="10.78.0.9", serial_number=f"SN{tag}A"),
                            f"Anadolu {tag}")).ci_sys_id
    b = store.apply(_scoped(rec("vCenter", f"b-{tag}", va, name=name, ip_address="10.78.0.9"), f"Bora {tag}")).ci_sys_id
    store.finish_run(va)
    zb = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    # Paylaşılan izleme aracı (kapsamsız): seriyle A'nın CI'ına bağlanır; yalnız adla iki müşteriden birine taşmaz
    by_serial = store.apply(rec("Zabbix", f"z1-{tag}", zb, name=name, serial_number=f"sn{tag}a"))
    by_name = store.apply(rec("Zabbix", f"z2-{tag}", zb, name=name, ip_address="10.78.0.9"))
    store.finish_run(zb)
    assert by_serial.ci_sys_id == a
    assert by_name.ci_sys_id not in (a, b)
    assert _company(as_reconciler, by_name.ci_sys_id) is None  # sağlayıcının CI'ı
    # ITSM kaydının kapsamı kendi şirketi: aynı ad, her biri kendi müşterisinin CI'ına
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    to_b = store.apply(rec("ServiceNow", f"sn-{tag}-b", sn, name=name, company=ids["b"]))
    to_a = store.apply(rec("ServiceNow", f"sn-{tag}-a", sn, name=name, company=f"ANADOLU {tag}"))
    store.finish_run(sn)
    # Ad kuralı (öncelik 300) kapsamda tek adaya iner: T1.3'ten önce üç aynı adlı CI yüzünden kuyruğa düşerdi
    assert (to_b.outcome, to_b.ci_sys_id) == ("rule_match", b) and (to_a.outcome, to_a.ci_sys_id) == ("rule_match", a)
