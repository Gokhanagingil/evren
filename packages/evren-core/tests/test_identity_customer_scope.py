"""Kimlik müşteri kapsamında (T1.3, F1-47, ADR-0102).

Ad, FQDN ve IP müşteri içinde benzersizdir: iki müşterinin aynı adlı ya da aynı özel IP'li sunucusu iki ayrı CI olur.
Seri, UUID ve MAC küreseldir: başka bir müşterinin CI'ına uyarsa kayıt otomatik bağlanmaz, "farklı müşteri"
gerekçesiyle kuyruğa gider. Kapsamsız kayıt (paylaşılan araç) müşteri CI'ına yalnız küresel kimlikle bağlanabilir.
"""
from dataclasses import replace

from evren_core.identity import Outcome, SourceRecord

A, B = "a" * 32, "b" * 32


def rec(source, key, scope=None, cls="cmdb_ci_linux_server", **attrs):
    return SourceRecord(source, key, cls, attrs, {}, {}, customer_scope=scope)


def test_same_name_and_private_ip_in_two_customers_stay_two_cis(engine):
    a = engine.process(rec("vCenter-A", "vm-1", A, name="web01", ip_address="10.0.0.5"))
    b = engine.process(rec("vCenter-B", "vm-1", B, name="web01", ip_address="10.0.0.5"))
    assert a.outcome is Outcome.NEW and b.outcome is Outcome.NEW and a.ci_sys_id != b.ci_sys_id
    # Aynı müşterinin ikinci aracı adla aynı CI'ı bulur
    again = engine.process(rec("Zabbix-A", "h-9", A, name="web01.musteri-a.local", ip_address="10.0.0.5"))
    assert again.outcome in (Outcome.RULE_MATCH, Outcome.SCORE_MATCH) and again.ci_sys_id == a.ci_sys_id
    assert engine.resolver.index.profile(a.ci_sys_id).customer == A


def test_global_key_on_another_customers_ci_goes_to_queue_as_different_customer(engine):
    a = engine.process(rec("vCenter-A", "vm-1", A, name="db01", serial_number="VMW-1234"))
    b = engine.process(rec("vCenter-B", "vm-7", B, name="baska-ad", serial_number="VMW-1234"))
    assert b.outcome is Outcome.REVIEW and b.ci_sys_id == a.ci_sys_id
    assert b.reasons[0].startswith("Farklı müşteri") and any(f.code == "customer_conflict" for f in b.features)
    # Ad da aynı olsa birleşmez (kural girdisi eşleşir ama farklı müşteri)
    c = engine.process(rec("Zabbix-B", "z-7", B, name="db01", serial_number="VMW-1234"))
    assert c.outcome is Outcome.REVIEW and c.reasons[0].startswith("Farklı müşteri")


def test_unscoped_record_binds_customer_ci_only_by_global_identity(engine):
    a = engine.process(rec("vCenter-A", "vm-1", A, name="app01", serial_number="SN-77", ip_address="10.1.1.1"))
    # Paylaşılan izleme aracı seriyle görür: aynı fiziksel nesne, bağlanır
    shared = engine.process(rec("Zabbix", "h-1", None, name="app01", serial_number="sn-77"))
    assert shared.outcome is Outcome.RULE_MATCH and shared.ci_sys_id == a.ci_sys_id
    # Yalnız ad ve IP: başka kapsamdaki CI'a taşmaz, sağlayıcının CI'ı olur
    by_name = engine.process(rec("NNMi", "n-1", None, name="app01", ip_address="10.1.1.1"))
    assert by_name.outcome is Outcome.NEW and by_name.ci_sys_id != a.ci_sys_id
    assert engine.resolver.index.profile(by_name.ci_sys_id).customer is None


def test_scoped_record_adopts_provider_ci_by_global_identity_but_not_by_name(engine):
    p = engine.process(rec("BMC", "h-1", None, name="srv05", serial_number="CZ5001234"))
    adopted = engine.process(rec("vCenter-A", "vm-5", A, name="srv05-vm", serial_number="cz5001234"))
    assert adopted.outcome is Outcome.RULE_MATCH and adopted.ci_sys_id == p.ci_sys_id
    assert engine.resolver.index.profile(p.ci_sys_id).customer == A  # kapsamsız CI kapsamı devralır
    q = engine.process(rec("BMC", "h-2", None, name="srv06"))
    by_name = engine.process(rec("vCenter-A", "vm-6", A, name="srv06", ip_address="10.9.9.9"))
    assert by_name.outcome is Outcome.NEW and by_name.ci_sys_id != q.ci_sys_id


def test_unresolved_scope_never_matches_by_name_and_queues_on_customer_ci(engine):
    a = engine.process(rec("vCenter-A", "vm-1", A, name="mail01", serial_number="MX-100200"))
    lost = engine.process(rec("vCenter-X", "vm-1", "?bilinmeyen", name="mail01"))
    assert lost.outcome is Outcome.NEW and lost.ci_sys_id != a.ci_sys_id
    clash = engine.process(rec("vCenter-X", "vm-2", "?bilinmeyen", name="mail02", serial_number="MX-100200"))
    assert clash.outcome is Outcome.REVIEW and clash.reasons[0].startswith("Farklı müşteri")


def test_linked_record_keeps_its_link_when_scope_differs(engine):
    """Bağlı kayıtta müşteri farkı kuyruk açmaz; bunu kalite kuralı gösterir (T1.2)."""
    first = engine.process(rec("vCenter-A", "vm-1", A, name="old01", serial_number="LX-300400"))
    moved = engine.process(replace(rec("vCenter-A", "vm-1", B, name="old01", serial_number="LX-300400")))
    assert moved.outcome is Outcome.LINKED and moved.ci_sys_id == first.ci_sys_id


def test_without_scopes_behaviour_is_unchanged(engine):
    """Kapsam kullanılmayan kurulumda (hepsi kapsamsız) eşleşme eskisi gibi."""
    a = engine.process(rec("Zabbix", "10501", name="abc-1", ip_address="10.0.0.5"))
    b = engine.process(rec("BMC", "h-77", name="abc_1", serial_number="CZ1234ABCD"))
    assert b.outcome is Outcome.RULE_MATCH and b.ci_sys_id == a.ci_sys_id
