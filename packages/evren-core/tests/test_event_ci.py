"""Olaydan CI'a bağlama (C2.3, F4-01): olay kimlik motoruyla çözülür, hiçbir şey yazılmaz."""
import pytest

from evren_core.event_ci import EventError, Hit, decide, parse, plan, run
from evren_core.identity import CandidateProfile, SourceRecord, extract_keys

A, B = "a" * 32, "b" * 32


def rec(source, key, cls="cmdb_ci_linux_server", scope=None, **attrs):
    return SourceRecord(source, key, cls, attrs, {}, {}, customer_scope=scope)


def hits_of(engine, event):
    """API'deki kimlik dizini sorgusunun bellek içi karşılığı: olayın anahtarlarını taşıyan CI'lar (aile, müşteri)."""
    index = engine.resolver.index
    found: dict[tuple[str, str], set[str]] = {}
    for family in engine.resolver.rules.hierarchy.families:
        for t, vals in event.keys.by_type().items():
            for v in vals:
                for ci in index.lookup(t, v, family):
                    found.setdefault((family, ci), set()).add(t)
    return [Hit(f, ci, index.profile(ci).class_name, index.profile(ci).customer, frozenset(ts))
            for (f, ci), ts in found.items()]


def add_ci(engine, sys_id, **attrs):
    """CI'ı doğrudan aday dizinine ekler (aynı adlı iki CI: kuyruktan "yeni CI" kararıyla açılmış gibi)."""
    keys = extract_keys(rec("Manual", sys_id, **attrs))
    engine.resolver.index.upsert(CandidateProfile(sys_id, "cmdb_ci_linux_server", "cmdb_ci_hardware", keys))
    return sys_id


def resolve(engine, states=None, ip_hits=(), class_hint=None, customer=None, customer_given=False, **fields):
    event = parse({k: v if isinstance(v, list) else [v] for k, v in fields.items()})
    h = engine.resolver.rules.hierarchy
    attempts = run(engine.resolver, event, plan(hits_of(engine, event), h, class_hint, customer, customer_given))
    return decide(attempts, states or {}, ip_hits, hits_of(engine, event))


def test_serial_in_event_finds_ci_with_high_confidence(engine):
    ci = engine.process(rec("BMC", "h-1", name="db-prod-01", serial_number="SGH123XYZ")).ci_sys_id
    out = resolve(engine, serial="sgh123xyz", name="tamamen-baska")
    assert out["status"] == "matched" and out["ci"] == ci
    assert out["confidence"] == "high" and "seri" in out["matched_on"]
    assert out["reasons"][0].startswith("Tanımlama kuralıyla bulundu")


def test_hostname_alone_matches_with_medium_confidence(engine):
    ci = engine.process(rec("BMC", "h-1", name="app-01", serial_number="AAA111")).ci_sys_id
    out = resolve(engine, name="APP_01.corp.local")
    assert out["status"] == "matched" and out["ci"] == ci and out["confidence"] == "medium"
    assert out["matched_on"] == ["ad"]


def test_serial_wins_over_name_but_the_name_owner_is_reported(engine):
    a = engine.process(rec("BMC", "h-1", name="app-01", serial_number="AAA111")).ci_sys_id
    b = engine.process(rec("BMC", "h-2", name="app-02", serial_number="BBB222")).ci_sys_id
    # Kimlik motorunun kuralı: seri addan önce gelir (uzlaştırıcıyla aynı karar); ad başka CI'ın, söylenir
    out = resolve(engine, name="app-01", serial="BBB222")
    assert out["status"] == "matched" and out["ci"] == b and out["confidence"] == "high"
    assert out["name_elsewhere"] == [a] and any("başka bir CI'a ait" in r for r in out["reasons"])


def test_conflicting_identity_is_ambiguous_not_guessed(engine):
    a = engine.process(rec("BMC", "h-1", name="app-01", serial_number="AAA111")).ci_sys_id
    # Ad bir CI'ın, seri onunkiyle çelişiyor: kural 7 — CI seçilmez
    out = resolve(engine, name="app-01", serial="CCC333")
    assert out["status"] == "ambiguous" and out["ci"] is None and out["candidates"] == [a]


def test_same_name_in_two_customers_needs_customer_scope(engine):
    a = engine.process(rec("vCenter-A", "vm-1", scope=A, name="web01", ip_address="10.0.0.5")).ci_sys_id
    b = engine.process(rec("vCenter-B", "vm-1", scope=B, name="web01", ip_address="10.0.0.5")).ci_sys_id
    out = resolve(engine, name="web01")
    assert out["status"] == "ambiguous" and set(out["candidates"]) == {a, b}
    assert "müşteri" in out["reasons"][0]
    scoped = resolve(engine, name="web01", customer=B, customer_given=True)
    assert scoped["status"] == "matched" and scoped["ci"] == b


def test_ip_only_event_is_probable_when_one_live_ci_carries_it(engine):
    ci = engine.process(rec("BMC", "h-1", name="sw-core-01", serial_number="NET-1", ip_address="10.9.9.9")).ci_sys_id
    out = resolve(engine, ip_hits=[ci], ip="10.9.9.9")
    assert out["status"] == "probable" and out["ci"] == ci and out["confidence"] == "low"
    two = resolve(engine, ip_hits=[ci, "c" * 32], ip="10.9.9.9")
    assert two["status"] == "ambiguous" and two["ci"] is None and len(two["candidates"]) == 2


def test_retired_namesake_is_skipped_when_one_live_ci_remains(engine):
    old = add_ci(engine, "e" * 32, name="app-01", serial_number="OLD12345")
    new = add_ci(engine, "f" * 32, name="app-01", serial_number="NEW67890")
    out = resolve(engine, states={old: "retired", new: "in_use"}, name="app-01")
    assert out["status"] == "matched" and out["ci"] == new and "emekli" in out["reasons"][0]
    # İkisi de canlıysa seçilmez
    both = resolve(engine, states={old: "in_use", new: "in_use"}, name="app-01")
    assert both["status"] == "ambiguous" and set(both["candidates"]) == {old, new}


def test_match_on_retired_ci_is_reported(engine):
    ci = engine.process(rec("BMC", "h-1", name="eski-01", serial_number="ESK123456")).ci_sys_id
    out = resolve(engine, states={ci: "retired"}, serial="ESK123456")
    assert out["status"] == "matched" and any("emekli" in r for r in out["reasons"])


def test_unknown_event_is_not_found_and_nothing_is_written(engine):
    engine.process(rec("BMC", "h-1", name="app-01", serial_number="AAA111"))
    before = dict(engine.resolver.links.items())
    out = resolve(engine, name="hic-yok-99", serial="ZZZ999")
    assert out["status"] == "not_found" and out["ci"] is None
    assert dict(engine.resolver.links.items()) == before


def test_class_hint_limits_to_its_family(engine):
    engine.process(rec("BMC", "h-1", name="app-01", serial_number="AAA111"))
    out = resolve(engine, class_hint="cmdb_ci_business_app", name="app-01")
    assert out["status"] == "not_found"


@pytest.mark.parametrize(("fields", "fragment"), [
    ({}, "en az bir"),
    ({"host": ["x"]}, "Bilinmeyen alan"),
    ({"ip": ["10.0.0.1"] * 6}, "en çok 5"),
    ({"name": ["a", "b"]}, "tek değer"),
    ({"name": ["x" * 300]}, "255"),
    ({"name": ["localhost"]}, "kimlik anahtarı çıkmadı"),
])
def test_invalid_event_input_is_rejected_in_turkish(fields, fragment):
    with pytest.raises(EventError, match=fragment):
        parse(fields)
