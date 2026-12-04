"""Metadata değişiklik setleri (F1-11, ADR-0015): işlemler, kurallar, doğrulama, dosya biçimi."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evren_core.changeset import (
    Change,
    ChangeError,
    apply_changes,
    describe,
    inverse_changes,
    load_change_files,
    parse_changes,
    render_change_file,
    rule_target,
)
from evren_core.metadata import load_metadata
from evren_core.quality import relation_violations

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _apply(md, *items):
    return apply_changes(md, parse_changes(items))


def test_add_field_is_jsonb_custom_and_inherited(md):
    out = _apply(md, {"op": "add_field", "table": "cmdb_ci_server", "element": "u_backup_policy",
                      "payload": {"type": "string", "label_tr": "Yedekleme politikası", "max_length": 100}})
    f = out.fields_of("cmdb_ci_linux_server")["u_backup_policy"]
    assert f["storage"] == "jsonb" and f["sensitivity"] == "internal" and f["_table"] == "cmdb_ci_server"
    assert "u_backup_policy" not in md.fields_of("cmdb_ci_server")  # girdi değişmez


def test_change_set_keeps_every_other_metadata_document(md):
    """Değişiklik seti yalnızca dokunduğu belgeyi değiştirir; öncelik ve saklama politikası gibi diğer belgeler taşınır
    (A1.2'de bulundu: yeniden kurulumda bu alanlar düşüyor, politika sessizce boşalıyordu)."""
    out = _apply(md, {"op": "add_field", "table": "cmdb_ci_server", "element": "u_backup_policy",
                      "payload": {"type": "string", "label_tr": "Yedekleme politikası", "max_length": 100}})
    for name in ("priority", "retention", "alerts", "attestation", "change_control", "sn_sync", "health"):
        assert getattr(out, name) == getattr(md, name) and getattr(md, name), name
    assert out.priority_policy == md.priority_policy and out.retention_policy == md.retention_policy
    assert "u_backup_policy" in out.fields_of("cmdb_ci_linux_server")       # sınıf hiyerarşisi yeniden kuruldu


@pytest.mark.parametrize(("item", "fragment"), [
    ({"op": "add_field", "table": "cmdb_ci_server", "element": "backup", "payload": {"type": "string", "label_tr": "x"}},
     "u_ ile başlamalı"),
    ({"op": "add_field", "table": "cmdb_ci_yok", "element": "u_x", "payload": {"type": "string", "label_tr": "x"}},
     "sınıf tanımsız"),
    ({"op": "add_field", "table": "cmdb_ci_server", "element": "u_x", "payload": {"type": "blob", "label_tr": "x"}},
     "tipi geçersiz"),
    ({"op": "add_field", "table": "cmdb_ci_server", "element": "u_x", "payload": {"type": "reference", "label_tr": "x",
                                                                                  "reference": "cmdb_ci"}},
     "referans tablosu tanımsız"),
    ({"op": "modify_field", "table": "cmdb_ci_linux_server", "element": "name", "payload": {"label_tr": "x"}},
     "kalıtılan alan"),
    ({"op": "modify_field", "table": "cmdb_ci", "element": "name", "payload": {"max_length": 10}}, "yalnızca artırılabilir"),
    ({"op": "modify_field", "table": "cmdb_ci", "element": "name", "payload": {"type": "integer"}}, "yalnızca etiket"),
    ({"op": "deprecate_field", "table": "cmdb_ci", "element": "name", "payload": {}}, "fiziksel kolon"),
    ({"op": "add_choice", "table": "cmdb_ci", "element": "name", "payload": {"value": "x", "label_tr": "x"}},
     "seçim listeli bir alan değil"),
    ({"op": "add_choice", "table": "cmdb_ci", "element": "used_for", "payload": {"value": "Production", "label_tr": "x"}},
     "zaten var"),
    ({"op": "add_data_source", "table": "ingest.data_source", "element": "BMC", "payload": {"role": "Discovery",
                                                                                          "label_tr": "x"}},
     "zaten var"),
    ({"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "BMC", "payload": {"lifecycle": "retired"}},
     "geçişine izin yok"),
    ({"op": "add_class", "table": "u_cmdb_ci_kiosk", "element": None, "payload": {"parent": "cmdb_ci_yok", "label_tr": "x"}},
     "üst sınıf tanımsız"),
])
def test_invalid_changes_are_rejected_with_turkish_reason(md, item, fragment):
    with pytest.raises(ChangeError) as exc:
        _apply(md, item)
    assert any(fragment in e for e in exc.value.errors), exc.value.errors


def test_all_errors_are_reported_together(md):
    with pytest.raises(ChangeError) as exc:
        _apply(md, {"op": "add_field", "table": "cmdb_ci_server", "element": "bad", "payload": {}},
               {"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "Yok", "payload": {}})
    assert len(exc.value.errors) == 2 and exc.value.errors[0].startswith("1. işlem")


def test_product_swap_through_change_sets(md):
    """ADR-0009 akışı: yeni ürün gölge eklenir, sonra etkin + devir, sonra eskisi emekli."""
    a = _apply(md, {"op": "add_data_source", "table": "ingest.data_source", "element": "KesifB",
                    "payload": {"role": "Discovery", "label_tr": "Keşif-B", "connector": "kesif_b"}})
    assert a.sources.source("KesifB").lifecycle == "shadow" and not a.sources.may_create_ci("KesifB")
    # Etkin ürün doğrudan emekli olamaz; aynı rolde aynı sırada iki yazan kaynak olamaz
    with pytest.raises(ChangeError):
        _apply(a, {"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "KesifB",
                   "payload": {"lifecycle": "active", "role_rank": 1}})
    b = _apply(a, {"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "BMC",
                   "payload": {"lifecycle": "retiring", "role_rank": 2}},
               {"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "KesifB",
                "payload": {"lifecycle": "active", "role_rank": 1}})
    assert b.sources.may_create_ci("KesifB") and not b.sources.may_create_ci("BMC")
    c = _apply(b, {"op": "set_source_lifecycle", "table": "ingest.data_source", "element": "BMC",
                   "payload": {"lifecycle": "retired"}})
    assert not c.sources.writes_attributes("BMC")
    assert c.reconciliation == md.reconciliation  # kurallar değişmedi


def test_add_class_then_field_and_choice(md):
    out = _apply(md,
                 {"op": "add_class", "table": "u_cmdb_ci_kiosk", "payload": {"parent": "cmdb_ci_hardware",
                                                                             "label_tr": "Kiosk"}},
                 {"op": "add_field", "table": "u_cmdb_ci_kiosk", "element": "u_screen", "payload": {
                     "type": "string", "label_tr": "Ekran", "choice": True}},
                 {"op": "add_choice", "table": "u_cmdb_ci_kiosk", "element": "u_screen",
                  "payload": {"value": "touch", "label_tr": "Dokunmatik"}})
    assert out.hierarchy.compatible("u_cmdb_ci_kiosk", "cmdb_ci_hardware")
    assert "serial_number" in out.fields_of("u_cmdb_ci_kiosk")


def test_change_file_roundtrip_and_load_order(md, tmp_path):
    base = REPO / "metadata"
    work = tmp_path / "metadata"
    work.mkdir()
    for f in base.glob("*.yaml"):
        (work / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    changes = parse_changes([{"op": "add_field", "table": "cmdb_ci_server", "element": "u_backup_policy",
                              "payload": {"type": "string", "label_tr": "Yedekleme politikası"}}])
    text = render_change_file({"id": "a" * 32, "name": "Yedekleme alanı", "prepared_by": "u1", "approved_by": "u2",
                               "approved_on": "2026-11-25T10:00:00+00:00", "published_on": "2026-11-25T11:00:00+00:00"},
                              changes)
    assert text.startswith("# Evren değişiklik seti: Yedekleme alanı") and describe(changes[0]) in text
    (work / "changes").mkdir()
    (work / "changes" / "202611251100-aaaaaaaa.yaml").write_text(text, encoding="utf-8")
    assert yaml.safe_load(text)["approved_by"] == "u2"
    loaded = load_metadata(work)
    assert "u_backup_policy" in loaded.fields_of("cmdb_ci_server")
    assert "u_backup_policy" not in load_metadata(work, apply_change_files=False).fields_of("cmdb_ci_server")
    # Aynı dosyanın ikinci kez uygulanması açık hata verir (alan zaten var)
    (work / "changes" / "202611251200-bbbbbbbb.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ChangeError, match=r"202611251200-bbbbbbbb\.yaml"):
        load_metadata(work)
    assert [n for n, _ in load_change_files(work / "changes")] == ["202611251100-aaaaaaaa.yaml", "202611251200-bbbbbbbb.yaml"]


# ------------------------------------------------------------------------------------------- K1.4 önceki sürüme dönüş
def _rules(m):
    """Karşılaştırma için kural durumu (liste sırası ve köken işaretleri hariç)."""
    rec = m.reconciliation
    return {
        "rules": sorted((r["applies_to"], tuple(sorted(r["attributes"])), tuple(sorted(r["priorities"].items())))
                        for r in rec.get("rules", []) if isinstance(r.get("attributes"), list)),
        "refresh": sorted((d["applies_to"], d["role"], d["effective_days"]) for d in rec.get("data_refresh", [])),
        "staleness": sorted((x["applies_to"], x["stale_after_days"], x["absent_candidate_after_days"])
                            for x in rec.get("staleness", [])),
        "identification": sorted((r["applies_to"], tuple(sorted((e["priority"], tuple(e["attributes"]))
                                                                for e in r.get("entries", []))))
                                 for r in m.identification),
    }


HW = ["cpu_count", "cpu_core_count", "cpu_speed", "cpu_type", "ram", "disk_space", "virtual"]
ROUND_TRIPS = {
    "öncelik değişir": [Change("set_reconciliation_rule", "cmdb_ci_computer", None, {
        "attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 200, "Manual": 900}})],
    "yeni uzlaştırma kuralı": [Change("set_reconciliation_rule", "cmdb_ci_linux_server", None, {
        "attributes": ["warranty_expiration"], "priorities": {"ITSM": 100, "Manual": 900}, "description": "Garanti bitişi"})],
    "tazelik değişir ve yeni tazelik": [
        Change("set_refresh_rule", "cmdb_ci_computer", "Discovery", {"effective_days": 14}),
        Change("set_refresh_rule", "cmdb_ci_netgear", "Monitoring", {"effective_days": 5})],
    "tazelik kaldırılır": [Change("set_refresh_rule", "cmdb_ci_computer", "Virtualization", {"remove": True})],
    "eskime değişir ve kaldırılır": [
        Change("set_staleness_rule", "cmdb_ci_hardware", None, {"stale_after_days": 7, "absent_candidate_after_days": 30}),
        Change("set_staleness_rule", "cmdb_ci_vm_instance", None, {"remove": True})],
    "tanımlama girdileri": [Change("set_identification_rule", "cmdb_ci_hardware", None, {"entries": [
        {"priority": 50, "attributes": ["name", "ip_address"]}, {"priority": 100, "attributes": ["serial_number"]}]})],
    "aynı kurala iki işlem": [
        Change("set_refresh_rule", "cmdb_ci_computer", "Discovery", {"effective_days": 20}),
        Change("set_refresh_rule", "cmdb_ci_computer", "Discovery", {"effective_days": 30})],
}


@pytest.mark.parametrize("name", list(ROUND_TRIPS))
def test_inverse_brings_rules_back_to_the_previous_version(md, name):
    changes = ROUND_TRIPS[name]
    after = apply_changes(md, changes)
    assert _rules(after) != _rules(md), name
    back = inverse_changes(md, changes)
    assert back is not None and len(back) == len(changes)
    restored = apply_changes(after, back)
    assert _rules(restored) == _rules(md), name


def test_inverse_of_a_new_rule_removes_it_and_removal_is_validated(md):
    new = Change("set_identification_rule", "cmdb_ci_linux_server", None, {
        "entries": [{"priority": 100, "attributes": ["serial_number"]}], "description": "Linux sunucu: seri"})
    if any(r["applies_to"] == "cmdb_ci_linux_server" for r in md.identification):
        pytest.skip("sınıfın kendi kuralı var")
    [back] = inverse_changes(md, [new])
    assert back.payload == {"remove": True} and "kaldırılır" in describe(back)
    assert _rules(apply_changes(apply_changes(md, [new]), [back])) == _rules(md)
    with pytest.raises(ChangeError, match="kendi tanımlama kuralı yok"):
        apply_changes(md, [back])
    with pytest.raises(ChangeError, match="kaldırılacak uzlaştırma kuralı yok"):
        apply_changes(md, [Change("set_reconciliation_rule", "cmdb_ci_computer", None,
                                  {"attributes": ["olmayan"], "remove": True})])
    with pytest.raises(ChangeError, match="yalnızca kuralın alanları"):
        apply_changes(md, [Change("set_reconciliation_rule", "cmdb_ci_computer", None,
                                  {"attributes": HW, "remove": True, "priorities": {"Manual": 1}})])
    dep = next(r["applies_to"] for r in md.identification if not r.get("independent", True))
    with pytest.raises(ChangeError, match="bağımlı kural"):
        apply_changes(md, [Change("set_identification_rule", dep, None, {"remove": True})])


def test_inverse_needs_rule_only_sets_and_keeps_descriptions_valid(md):
    assert inverse_changes(md, [Change("add_choice", "cmdb_ci", "used_for", {"value": "X", "label_tr": "X"})]) is None
    assert inverse_changes(md, []) is None
    # Ürün adı içeren temel açıklama (ör. "vCenter UUID") geri dönüşte nötr açıklamaya döner (kural 8 doğrulaması);
    # girdiler aynen geri gelir. Temel kural kaldırılamaz (doğrulama defteri ona başvurur): kaldırma yalnız sonradan
    # eklenen kuralın geri alınmasıdır.
    vm = next(r for r in md.identification if r["applies_to"] == "cmdb_ci_vm_instance")
    assert "vCenter" in vm["description"]
    entries = [{"priority": e["priority"], "attributes": e["attributes"]} for e in vm["entries"]]
    relabel = Change("set_identification_rule", "cmdb_ci_vm_instance", None,
                     {"entries": entries, "description": "Sanal makine örneği"})
    [back] = inverse_changes(md, [relabel])
    assert back.payload["description"] == "Önceki sürüme dönüş" and back.payload["entries"] == entries
    assert _rules(apply_changes(apply_changes(md, [relabel]), [back])) == _rules(md)
    with pytest.raises(ChangeError):
        apply_changes(md, [Change("set_identification_rule", "cmdb_ci_vm_instance", None, {"remove": True})])


def test_rule_target_identifies_the_rule_an_operation_touches():
    a = Change("set_reconciliation_rule", "cmdb_ci_computer", None, {"attributes": ["ram", "cpu_count"]})
    b = Change("set_reconciliation_rule", "cmdb_ci_computer", None, {"attributes": ["cpu_count", "ram"], "remove": True})
    assert rule_target(a) == rule_target(b)
    assert rule_target(Change("set_refresh_rule", "cmdb_ci_computer", "Discovery", {})) != \
        rule_target(Change("set_refresh_rule", "cmdb_ci_computer", "Monitoring", {}))
    assert rule_target(Change("add_choice", "cmdb_ci", "used_for", {})) is None


# --------------------------------------------------------------------------- ilişki modeli işlemleri (F1-22, ADR-0049)
def _rel_rules(m):
    return sorted((r["parent"], r["type"], r["child"], r.get("description")) for r in m.relationship_rules["rules"])


def _rule(op, parent, rtype, child, **extra):
    return Change(op, "cmdb_rel_rule", None, {"parent": parent, "type": rtype, "child": child, **extra})


def test_relation_rule_add_and_remove_round_trip_through_inverse(md):
    add = _rule("add_relation_rule", "cmdb_ci_appl", "Uses::Used by", "cmdb_ci_database",
                description="Uygulama veritabanını kullanır")
    after = apply_changes(md, [add])
    assert ("cmdb_ci_appl", "Uses::Used by", "cmdb_ci_database", "Uygulama veritabanını kullanır") in _rel_rules(after)
    assert after.relations.check("cmdb_ci_appl_tomcat" if "cmdb_ci_appl_tomcat" in md.class_map else "cmdb_ci_appl",
                                      "Uses::Used by", "cmdb_ci_database").allowed
    [back] = inverse_changes(md, [add])
    assert back.op == "remove_relation_rule"
    assert _rel_rules(apply_changes(after, [back])) == _rel_rules(md)
    # Kaldırmanın tersi açıklamasıyla geri ekler
    existing = next(r for r in md.relationship_rules["rules"] if r.get("description"))
    remove = _rule("remove_relation_rule", existing["parent"], existing["type"], existing["child"])
    [readd] = inverse_changes(md, [remove])
    assert readd.op == "add_relation_rule" and readd.payload["description"] == existing["description"][:200]
    assert _rel_rules(apply_changes(apply_changes(md, [remove]), [readd])) == _rel_rules(md)
    assert rule_target(add) == rule_target(back) != rule_target(remove)
    assert describe(add) == "İzinli ilişki eklenir: cmdb_ci_appl --Uses::Used by--> cmdb_ci_database"


@pytest.mark.parametrize(("change", "fragment"), [
    # Ters yön kalıtımla da tanınır: uygulama → bilgisayar kuralı varken Linux sunucu → uygulama reddedilir
    (_rule("add_relation_rule", "cmdb_ci_linux_server", "Runs on::Runs", "cmdb_ci_appl"), "ters yönlü kural var"),
    (_rule("add_relation_rule", "cmdb_ci_appl", "Runs on::Runs", "cmdb_ci_computer"), "zaten var"),
    (_rule("add_relation_rule", "cmdb_ci_yok", "Runs on::Runs", "cmdb_ci_appl"), "sınıf tanımsız"),
    (_rule("add_relation_rule", "cmdb_ci_appl", "Yok::Yok", "cmdb_ci_computer"), "ilişki tipi tanımsız"),
    (_rule("add_relation_rule", "cmdb_ci_appl", "Uses::Used by", "cmdb_ci_database", description="x" * 201), "200"),
    (_rule("add_relation_rule", "cmdb_ci_appl", "Uses::Used by", "cmdb_ci_database", verify=True), "tanımsız alan"),
    (_rule("remove_relation_rule", "cmdb_ci_appl", "Uses::Used by", "cmdb_ci_database"), "böyle bir izinli ilişki"),
    (Change("modify_relationship_type", "cmdb_rel_type", "Yok::Yok", {"impact": "none"}), "tanımsız"),
    (Change("modify_relationship_type", "cmdb_rel_type", "Runs on::Runs", {"impact": "parent"}), "değişiklik yok"),
    (Change("modify_relationship_type", "cmdb_rel_type", "Runs on::Runs", {"name": "X::Y"}), "ServiceNow anahtarı"),
    (Change("modify_relationship_type", "cmdb_rel_type", "Runs on::Runs", {"impact": "both"}), "etki yönü"),
    (Change("add_relationship_type", "cmdb_rel_type", "Runs on::Runs", {"label_tr": "A::B", "impact": "none"}), "zaten var"),
    (Change("add_relationship_type", "cmdb_rel_type", "runs ON::runs", {"label_tr": "A::B", "impact": "none"}), "zaten var"),
    (Change("add_relationship_type", "cmdb_rel_type", "Tek taraf", {"label_tr": "A::B", "impact": "none"}), "biçiminde"),
    (Change("add_relationship_type", "cmdb_rel_type", "Backs up::Backed up by", {"label_tr": "Yedekler", "impact": "none"}),
     "Türkçe ad"),
])
def test_invalid_relation_changes_are_rejected(md, change, fragment):
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [change])
    assert fragment in " ".join(exc.value.errors)


def test_relationship_type_add_and_impact_change(md):
    add = Change("add_relationship_type", "cmdb_rel_type", "Backs up::Backed up by",
                 {"label_tr": "Yedekler::Yedeklenir", "impact": "child"})
    flip = Change("modify_relationship_type", "cmdb_rel_type", "Connects to::Connected by", {"impact": "parent"})
    after = apply_changes(md, [add, flip, _rule("add_relation_rule", "cmdb_ci_server", "Backs up::Backed up by",
                                                "cmdb_ci_database")])
    assert after.impact_directions["Backs up::Backed up by"] == "child" and after.impact_directions["Connects to::Connected by"] == "parent"
    assert md.impact_directions["Connects to::Connected by"] == "none"  # girdi değişmez
    # Etki yönü değişikliği geri alınır; tip eklemenin tersi yok (tip ServiceNow anahtarı, ilişkiler ona bağlanır)
    [back] = inverse_changes(md, [flip])
    assert back.payload == {"impact": "none"}
    assert inverse_changes(md, [add]) is None
    assert "etki yönü → ebeveyn çocuğa bağımlı" in describe(flip)
    assert rule_target(flip) == ("relation_type", "Connects to::Connected by")


def test_relation_enforcement_mode_changes_through_change_set_and_inverse(md):
    """C2.4: uygulama kipi (kapalı, uyar, zorla) değişiklik setiyle değişir; kurallara dokunmaz, tersi önceki kip."""
    assert md.relations.enforcement == "warn"
    c = Change("set_relation_enforcement", "cmdb_rel_rule", None, {"enforcement": "enforce"})
    after = apply_changes(md, [c])
    assert after.relations.enforcement == "enforce"
    assert _rel_rules(after) == _rel_rules(md)
    [back] = inverse_changes(md, [c])
    assert back.payload == {"enforcement": "warn"} and rule_target(back) == rule_target(c) == ("relation_enforcement",)
    assert apply_changes(after, [back]).relations.enforcement == "warn"
    assert describe(c) == "İlişki kurallarının uygulama kipi: Zorla"
    # Kapalı kipte izinsiz ilişki kalite bulgusu olmaz
    off = apply_changes(md, [Change("set_relation_enforcement", "cmdb_rel_rule", None, {"enforcement": "off"})])
    row = [("cmdb_ci_linux_server", "Runs on::Runs", "cmdb_ci_appl", "uyg-1")]
    assert relation_violations(md, row) and relation_violations(off, row) == []


@pytest.mark.parametrize(("payload", "fragment"), [
    ({"enforcement": "warn"}, "zaten bu"),
    ({"enforcement": "strict"}, "off, warn ya da enforce"),
    ({"enforcement": "off", "rules": []}, "off, warn ya da enforce"),
])
def test_invalid_relation_enforcement_is_rejected(md, payload, fragment):
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_relation_enforcement", "cmdb_rel_rule", None, payload)])
    assert fragment in " ".join(exc.value.errors)
