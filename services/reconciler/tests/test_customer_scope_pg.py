"""Müşteri kapsamı (T1.2, F1-47, ADR-0102; göç 0099) — gerçek uzlaştırıcı ve PostgreSQL.

Müşterinin ağını tarayan bağlayıcı örneği müşteriyi kayıt bağlamında bildirir (``context.customer_scope``). Uzlaştırıcı
şirketi boş CI'a kapsamın çözüldüğü müşteri şirketini Platform rolüyle en düşük öncelikte yazar; ITSM'in (ve elle
girişin) şirketi her zaman kazanır. Kapsam müşteri bayraklı tek bir şirkete çözülmezse ya da iki müşterinin kapsamı tek
CI'daysa şirket yazılmaz; bunu kalite kuralı (customer_scope_conflict) yakalar. Keşif kaynağının kendi ``company``
özniteliği yetkisizdir (kural 5). Her test geri alınan bir işlemde çalışır; veriler sentetiktir.
"""
from __future__ import annotations

import uuid

from test_store_pg import NOW, fetch, fetch_audit, rec

from evren_reconciler import ReconcilerStore


def _seed(conn, tag):
    """İki müşteri (biri takma adıyla), müşteri olmayan bir şirket."""
    ids = {k: uuid.uuid4().hex for k in ("a", "a_alias", "b", "vendor")}
    conn.execute("RESET ROLE")
    conn.execute("""INSERT INTO ref.core_company (sys_id, name, customer) VALUES
                    (%s, %s, true), (%s, %s, true), (%s, %s, false)""",
                 (ids["a"], f"Anadolu Lojistik {tag} A.Ş.", ids["b"], f"Bora Enerji {tag}",
                  ids["vendor"], f"Kurum Tedarikçi {tag}"))
    conn.execute("INSERT INTO ref.core_company (sys_id, name, customer, canonical) VALUES (%s, %s, false, %s)",
                 (ids["a_alias"], f"Anadolu Lojistik {tag} (eski)", ids["a"]))
    conn.execute("SET ROLE evren_app_reconciler")
    return ids


def _scoped(record, scope):
    return record.model_copy(update={"context": {**record.context, "customer_scope": scope}})


def _company(conn, ci):
    return fetch(conn, "SELECT company FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]


def test_scope_fills_empty_company_with_lowest_priority(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    ids = _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    # Kapsamdaki ad tek ad anahtarıyla çözülür (büyük/küçük harf ve şirket türü eki fark etmez)
    res = store.apply(_scoped(rec("vCenter", f"vm-{tag}", vc, name=f"mus-{tag}", serial_number=f"MS{tag}",
                                  company=ids["b"]), f"ANADOLU LOJİSTİK {tag}"))
    store.finish_run(vc)
    ci = res.ci_sys_id
    # Keşif kaynağının şirketi yetkisiz (kural 5); kapsamın müşterisi Platform rolüyle yazıldı
    assert _company(as_reconciler, ci) == ids["a"]
    (winners,) = fetch(as_reconciler, "SELECT winners->'company' FROM cmdb.ci_reconciliation_state "
                                      "WHERE ci_sys_id = %s", ci)[0]
    assert winners["source"] == "Evren" and winners["role"] == "Platform"
    assert winners["reason"].startswith(f"Müşteri kapsamı: kaynak örneği müşteriyi bildirdi (ANADOLU LOJİSTİK {tag})")
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    # ITSM başka bir müşteriyi söylüyor: kimlik müşteri kapsamında (T1.3), kayıt "farklı müşteri" kuyruğuna; şirket aynı
    other = store.apply(rec("ServiceNow", f"sn-{tag}-b", sn, name=f"mus-{tag}", serial_number=f"MS{tag}",
                            company=ids["b"]))
    assert other.outcome == "review" and "Farklı müşteri" in other.summary and _company(as_reconciler, ci) == ids["a"]
    # ITSM'in şirketi kapsamdan önce gelir (elle, ITSM ve hazırlama her zaman kazanır): müşteri olmayan şirket
    # (sağlayıcının kendi kaydı) seriyle aynı CI'a bağlanır ve kapsamın yazdığı şirketi geçer; çelişkiyi kural gösterir
    vendor = store.apply(rec("ServiceNow", f"sn-{tag}-v", sn, name=f"mus-{tag}", serial_number=f"MS{tag}",
                             company=ids["vendor"]))
    store.finish_run(sn)
    assert vendor.ci_sys_id == ci and _company(as_reconciler, ci) == ids["vendor"]


def test_unresolved_or_mixed_scope_writes_no_company(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    ids = _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    # Müşteri olmayan şirketin adı ya da bilinmeyen ad: çözülmez, şirket boş kalır (değer uydurulmaz)
    vendor = store.apply(_scoped(rec("vCenter", f"vm-v-{tag}", vc, name=f"ted-{tag}", serial_number=f"TD{tag}"),
                                 f"Kurum Tedarikçi {tag}")).ci_sys_id
    unknown = store.apply(_scoped(rec("vCenter", f"vm-u-{tag}", vc, name=f"bil-{tag}", serial_number=f"BL{tag}"),
                                  f"Bilinmeyen {tag}")).ci_sys_id
    # Takma ad (müşteri işareti yok) ile değil, kanonik müşteri kaydıyla çözülür
    canonical = store.apply(_scoped(rec("vCenter", f"vm-c-{tag}", vc, name=f"kan-{tag}", serial_number=f"KN{tag}"),
                                    f"Bora Enerji {tag}")).ci_sys_id
    store.finish_run(vc)
    assert _company(as_reconciler, vendor) is None
    assert _company(as_reconciler, unknown) is None
    assert _company(as_reconciler, canonical) == ids["b"]
    # İki müşterinin kapsamı tek CI'da: kapsam yeni değer üretmez, var olan şirket sessizce değişmez (hangisi doğru,
    # insan karar verir; kalite kuralı customer_scope_conflict "multiple" bulgusu açar)
    zb = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    assert store.apply(_scoped(rec("Zabbix", f"z-{tag}", zb, name=f"kan-{tag}", serial_number=f"KN{tag}"),
                               f"Anadolu Lojistik {tag}")).ci_sys_id == canonical
    store.finish_run(zb)
    assert _company(as_reconciler, canonical) == ids["b"]
    assert fetch_audit(as_reconciler, "SELECT count(*) FROM audit.ci_change WHERE ci_sys_id = %s "
                                      "AND attribute = 'company'", canonical) == [(1,)]


def test_unscoped_records_leave_company_to_governance_sources(as_reconciler, metadata):
    """Kapsamsız (sağlayıcı) kayıt şirket üretmez; paylaşılan altyapının şirketi boş kalır (ADR-0102 madde 5)."""
    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    ci = store.apply(rec("vCenter", f"vm-p-{tag}", vc, name=f"ortak-{tag}", serial_number=f"OR{tag}")).ci_sys_id
    store.finish_run(vc)
    assert _company(as_reconciler, ci) is None
    assert fetch(as_reconciler, "SELECT winners ? 'company' FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                 ci) == [(False,)]
