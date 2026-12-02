"""Kural merkezi (K1.1, ADR-0047): görünüm, sade dil cümleleri ve etki sayılarının kurallara eşlenmesi."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.identity.rules import RuleSet
from evren_core.metadata import load_metadata
from evren_core.rule_center import FAMILIES, identification_impact, reconciliation_impact, rules_view, staleness_impact

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _group(md, description: str) -> int:
    return next(i for i, r in enumerate(md.reconciliation["rules"]) if r["description"].startswith(description))


def test_view_lists_every_family_with_a_sentence_and_where_it_is_managed(md):
    view = rules_view(md)
    ids = [f["id"] for f in view["families"]]
    assert ids == ["identification", "reconciliation", "refresh", "staleness", "relations", "quality", "change_control",
                   "exceptions"]
    for f in view["families"]:
        assert f["sentence"].endswith(".") and f["title"] and f["source"]
        assert bool(f.get("tab")) != bool(f.get("href")), f["id"]  # ya bu sayfada sekme ya başka sayfaya bağlantı
    # Doğrudan panelden yönetilen aileler: kalite ve kapsam kuralları, kural istisnaları (K1.3). Diğerleri değişiklik
    # setiyle değişir (K1.2: taslak → onay → yayın).
    assert [f["id"] for f in FAMILIES if f["editable"]] == ["quality", "exceptions"]
    assert len(view["reconciliation"]) == len(md.reconciliation["rules"])
    assert all(g["sentence"].startswith(("Önce ", "Yalnızca ")) for g in view["reconciliation"])
    gov = view["reconciliation"][_group(md, "Yönetişim")]
    assert gov["sentence"] == "Önce Elle giriş, sonra ITSM / mevcut CMDB, Hazırlama (talep ve otomasyon)."
    assert view["relations"]["rules"] == len(md.relationship_rules["rules"])
    assert view["change_control"]["watched_attributes"] > 0


def test_identification_entries_carry_the_reconciler_label_and_a_plain_sentence(md):
    view = rules_view(md)
    ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
    for rule in view["identification"]:
        engine_rule = next(r for r in ruleset._rules.values() if r.applies_to == rule["applies_to"])
        assert [e["label"] for e in rule["entries"]] == [e.label for e in engine_rule.entries]
        assert all(e["sentence"].endswith("aynıysa aynı CI sayılır.") for e in rule["entries"])
    server = ruleset.for_class("cmdb_ci_linux_server")
    entry = next(e for e in view["identification"] if e["applies_to"] == server.applies_to)["entries"][0]
    assert " ve " in entry["sentence"] or "+" not in entry["sentence"]


def test_identification_impact_maps_links_and_queue_to_the_rule_of_the_ci_class(md):
    ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
    server = ruleset.for_class("cmdb_ci_linux_server")
    label = server.ordered()[0].label
    out = identification_impact(md, [
        ("cmdb_ci_linux_server", "rule", label, 5),
        ("cmdb_ci_win_server", "rule", label, 2),        # aynı kural kalıtılır
        ("cmdb_ci_linux_server", "rule", "yeni CI", 4),
        ("cmdb_ci_linux_server", "manual", "karar:merge", 1),
        ("cmdb_ci_linux_server", "import", "import", 7),
        ("bilinmeyen_sinif", "rule", label, 3),          # sözlükte olmayan sınıf: kurala düşmez, kaybolmaz
    ], [("cmdb_ci_linux_server", 2), ("bilinmeyen_sinif", 1)])
    slot = out["by_rule"][server.applies_to]
    assert slot["entries"] == {label: 7} and slot["matched"] == 7 and slot["new"] == 4 and slot["queued"] == 2
    assert out["totals"] == {"matched": 7, "new": 4, "queued": 3, "manual": 8, "other": 3}
    # Hiç etkisi olmayan kural da listede (sıfırla) görünür
    assert all(set(v) == {"entries", "matched", "new", "queued"} for v in out["by_rule"].values())


def test_reconciliation_impact_answers_where_each_value_came_from(md):
    names, gov, hw = _group(md, "Ad ve ağ kimliği"), _group(md, "Yönetişim"), _group(md, "Donanım kaynakları")
    netgear = next(i for i, r in enumerate(md.reconciliation["rules"]) if r["applies_to"] == "cmdb_ci_netgear")
    out = reconciliation_impact(md, [
        ("cmdb_ci_linux_server", "name", "Discovery", "rule", None, True, False, 3),
        ("cmdb_ci_linux_server", "name", "ITSM", "rule", None, False, False, 1),
        ("cmdb_ci_ip_switch", "name", "Network", "rule", None, False, False, 2),     # ağ cihazı kuralı ata kuralı ezer
        ("cmdb_ci_linux_server", "owned_by", "ITSM", "rule", None, False, True, 4),  # keşif yazmaya çalıştı, engellendi
        ("cmdb_ci_linux_server", "ram", "Discovery", "refresh", "vCenter", True, False, 1),
        ("cmdb_ci_linux_server", "u_ozel", "Discovery", "none", None, False, False, 6),
    ], [("cmdb_ci_linux_server", "support_group", 2)])
    g = out["groups"]
    assert g[names]["values"] == 4 and g[names]["by_role"] == {"Discovery": 3, "ITSM": 1} and g[names]["conflicts"] == 3
    assert list(g[names]["by_role"]) == ["Discovery", "ITSM"]  # çoktan aza
    assert g[netgear]["values"] == 2 and g[netgear]["by_role"] == {"Network": 2}
    assert g[gov]["blocked"] == 4 + 2 and g[gov]["values"] == 4
    assert g[hw]["values"] == 1 and g[hw]["conflicts"] == 1
    refresh = md.reconciliation["data_refresh"]
    virt = next(i for i, r in enumerate(refresh) if r["applies_to"] == "cmdb_ci_computer" and r["role"] == "Virtualization")
    assert out["refresh"][virt] == {"applied": 1, "by_source": {"vCenter": 1}}
    assert out["no_rule"] == {"values": 6, "attributes": [{"class": "cmdb_ci_linux_server", "class_label": "Linux sunucu",
                                                       "attribute": "u_ozel", "label": "u_ozel", "values": 6}]}
    assert out["totals"] == {"values": 17, "conflicts": 4, "blocked": 6, "refresh": 1, "no_rule": 6}


def test_reconciliation_impact_ignores_unknown_sources_and_classes_without_crashing(md):
    out = reconciliation_impact(md, [("yok_sinif", "name", "Discovery", "rule", None, False, False, 2),
                                     ("cmdb_ci_linux_server", "ram", "Discovery", "refresh", "BilinmeyenUrun", False,
                                      False, 1)], [("yok_sinif", "owned_by", 1)])
    assert out["totals"]["values"] == 3 and out["totals"]["refresh"] == 1 and out["totals"]["blocked"] == 1
    assert all(r["applied"] == 0 for r in out["refresh"])
    assert sum(g["values"] for g in out["groups"]) == 1  # yalnızca tanınan sınıfın satırı gruba düşer


def test_staleness_impact_counts_per_rule_and_keeps_rules_without_cases(md):
    out = staleness_impact(md, [("cmdb_ci_hardware", 3, 5, 1, 1, 0), ("cmdb_ci_vm_instance", 0, 1, 0, 0, 2)])
    assert out["by_rule"]["cmdb_ci_hardware"] == {"opened": 3, "open_now": 5, "retired": 1, "dismissed": 1,
                                                  "recovered": 0}
    assert out["totals"] == {"opened": 3, "open_now": 6, "retired": 1, "dismissed": 1, "recovered": 2}
    assert set(out["by_rule"]) >= {s["applies_to"] for s in md.reconciliation["staleness"]}


# ---------------------------------------------------------------------------------------------------------------- K1.2
from datetime import UTC, datetime, timedelta  # noqa: E402

from evren_core.changeset import ChangeError, apply_changes, describe, parse_changes  # noqa: E402
from evren_core.metadata import validate  # noqa: E402
from evren_core.reconcile import SourceValues  # noqa: E402
from evren_core.rule_center import (  # noqa: E402
    HIGH_IMPACT_VALUES,
    affected_classes,
    dry_run_notes,
    identification_dry_run,
    reconciliation_dry_run,
    staleness_dry_run,
)
from evren_core.staleness import Observation  # noqa: E402

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
HW = ["cpu_count", "cpu_core_count", "cpu_speed", "cpu_type", "ram", "disk_space", "virtual"]


def _apply(md, *items):
    return apply_changes(md, parse_changes(list(items)))


def _rule(md, cls, attrs):
    return next(r for r in md.reconciliation["rules"] if r["applies_to"] == cls and r.get("attributes") == attrs)


def test_reconciliation_rule_priorities_change_and_new_rule_is_added(md):
    new = _apply(md, {"op": "set_reconciliation_rule", "table": "cmdb_ci_computer",
                      "payload": {"attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 150, "Manual": 900}}})
    assert _rule(new, "cmdb_ci_computer", HW)["priorities"] == {"Discovery": 100, "Virtualization": 150, "Manual": 900}
    assert _rule(md, "cmdb_ci_computer", HW)["priorities"]["Virtualization"] == 100  # girdi değişmez
    new2 = _apply(md, {"op": "set_reconciliation_rule", "table": "cmdb_ci_vmware_instance",
                       "payload": {"attributes": ["vm_instance_uuid"], "priorities": {"Virtualization": 100},
                                   "description": "Sanal makine örneği kimliği"}})
    added = _rule(new2, "cmdb_ci_vmware_instance", ["vm_instance_uuid"])
    assert added["description"] == "Sanal makine örneği kimliği" and added["priorities"] == {"Virtualization": 100}
    assert "Virtualization 100" in describe(parse_changes([{"op": "set_reconciliation_rule", "table": "x",
                                                             "payload": {"attributes": ["a"], "priorities": {"Virtualization": 100}}}])[0])


@pytest.mark.parametrize(("table", "payload", "fragment"), [
    # Kural 5'in gerçek saldırı yolu: alt sınıfta yeni kural (kökteki yönetişim kuralıyla çakışmaz)
    ("cmdb_ci_linux_server", {"attributes": ["owned_by"], "priorities": {"Discovery": 100, "Manual": 10},
                              "description": "Sahip keşiften"}, "kural 5"),
    ("cmdb_ci_computer", {"attributes": HW, "priorities": {"BMC": 100}}, "kaynak rolü tanımsız"),
    ("cmdb_ci_computer", {"attributes": ["ram"], "priorities": {"Discovery": 100}, "description": "Bellek"},
     "başka bir kuralda"),
    ("cmdb_ci_computer", {"attributes": ["u_yok"], "priorities": {"Discovery": 100}, "description": "Olmayan alan"},
     "yok"),
    ("cmdb_ci_computer", {"attributes": HW, "priorities": {"Discovery": 0}}, "öncelik"),
    ("cmdb_ci_computer", {"attributes": HW, "priorities": {"Discovery": True}}, "öncelik"),
    ("cmdb_ci", {"attributes": ["*"], "priorities": {"Discovery": 100}, "description": "Hepsi"}, "'*'"),
    ("cmdb_ci_vmware_instance", {"attributes": ["vm_instance_uuid"], "priorities": {"Virtualization": 100}},
     "açıklama zorunlu"),
    ("cmdb_ci_vmware_instance", {"attributes": ["vm_instance_uuid"], "priorities": {"Virtualization": 100},
                                 "description": "vCenter kimliği"}, "kural 8"),
    ("cmdb_ci_computer", {"attributes": HW, "priorities": {"ChangeManagement": 100}}, "özniteliği yazmaz"),
    ("cmdb_ci_computer", {"attributes": HW, "priorities": {"Discovery": 100}, "fazla": 1}, "yalnızca"),
    ("yok_sinif", {"attributes": HW, "priorities": {"Discovery": 100}}, "sınıf tanımsız"),
])
def test_reconciliation_rule_changes_that_break_the_invariants_are_rejected(md, table, payload, fragment):
    with pytest.raises(ChangeError) as exc:
        _apply(md, {"op": "set_reconciliation_rule", "table": table, "payload": payload})
    assert fragment in " ".join(exc.value.errors), exc.value.errors


def test_validator_enforces_rule_5_even_outside_change_sets(md):
    """Kural 5 yalnızca değişiklik setinde değil, metadata doğrulamasında: alt sınıfta bile keşif sahiplik yazamaz."""
    import copy

    bad = copy.deepcopy(md.reconciliation)
    bad["rules"].append({"applies_to": "cmdb_ci_linux_server", "description": "Gizli kapı",
                         "attributes": ["support_group"], "priorities": {"Monitoring": 100}})
    from evren_core.metadata import Metadata

    m = Metadata(classes=md.classes, reference_tables=md.reference_tables, relationship_types=md.relationship_types,
                 choices=md.choices, data_sources=md.data_sources, identification=md.identification,
                 reconciliation=bad, source_roles=md.source_roles)
    assert any("kural 5" in e and "Monitoring" in e for e in validate(m).errors)


def test_refresh_and_staleness_rules_change_remove_and_validate(md):
    new = _apply(md, {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery",
                      "payload": {"effective_days": 14}},
                 {"op": "set_staleness_rule", "table": "cmdb_ci_hardware",
                  "payload": {"stale_after_days": 21, "absent_candidate_after_days": 60}})
    ref = next(d for d in new.reconciliation["data_refresh"] if d["applies_to"] == "cmdb_ci_computer" and d["role"] == "Discovery")
    assert ref["effective_days"] == 14
    st = next(x for x in new.reconciliation["staleness"] if x["applies_to"] == "cmdb_ci_hardware")
    assert (st["stale_after_days"], st["absent_candidate_after_days"], st["require_all_sources_absent"]) == (21, 60, True)
    gone = _apply(md, {"op": "set_refresh_rule", "table": "cmdb_ci_netgear", "element": "Network", "payload": {"remove": True}})
    assert not any(d["applies_to"] == "cmdb_ci_netgear" for d in gone.reconciliation["data_refresh"])
    for item in ({"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery", "payload": {"effective_days": 0}},
                 {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "BMC", "payload": {"effective_days": 3}},
                 {"op": "set_refresh_rule", "table": "cmdb_ci_vm_instance", "element": "Network", "payload": {"remove": True}},
                 {"op": "set_staleness_rule", "table": "cmdb_ci_hardware",
                  "payload": {"stale_after_days": 30, "absent_candidate_after_days": 20}},
                 {"op": "set_staleness_rule", "table": "yok_sinif", "payload": {"stale_after_days": 3,
                                                                                "absent_candidate_after_days": 9}}):
        with pytest.raises(ChangeError):
            _apply(md, item)


def test_apply_changes_keeps_the_other_policies(md):
    """Önceden değişiklik seti uygulanınca değişiklik denetimi, sahiplik onayı, uyarı ve replika kuralları düşüyordu."""
    new = _apply(md, {"op": "set_refresh_rule", "table": "cmdb_ci_computer", "element": "Discovery",
                      "payload": {"effective_days": 10}})
    assert new.change_control == md.change_control and new.attestation == md.attestation
    assert new.alerts == md.alerts and new.sn_sync == md.sn_sync


def test_dry_run_counts_source_and_value_changes_with_the_reconcilers_own_engine(md):
    new = _apply(md, {"op": "set_reconciliation_rule", "table": "cmdb_ci_computer",
                      "payload": {"attributes": HW, "priorities": {"Discovery": 100, "Virtualization": 150}}})
    seen = NOW - timedelta(hours=2)
    cases = [(f"{i:032x}", f"srv-{i}", "cmdb_ci_linux_server", [
        SourceValues("BMC", {"ram": 16384, "cpu_count": 4}, seen),
        SourceValues("vCenter", {"ram": 16384 if i % 2 else 32768, "cpu_count": 4}, seen)]) for i in range(4)]
    out = reconciliation_dry_run(md, new, cases, now=NOW)
    # Her CI'da ram ve cpu_count kaynağı vCenter → BMC olur; değer yalnızca çift sıralı CI'larda (32768 → 16384) değişir
    assert out["cis"] == 4 and out["changed_cis"] == 4 and out["changed"] == 8
    assert out["value_changes"] == 2 and out["source_only"] == 6
    assert out["shifts"][0]["from_role"] == "Virtualization" and out["shifts"][0]["to_role"] == "Discovery"
    assert all(set(x) == {"sys_id", "name", "attribute", "from_source", "to_source", "value_changes"} for x in out["samples"])
    assert out["high"] is False
    same = reconciliation_dry_run(md, md, cases, now=NOW)
    assert same["changed"] == 0 and same["values"] == out["values"]
    many = [(f"{i:032x}", "x", "cmdb_ci_linux_server", cases[0][3]) for i in range(HIGH_IMPACT_VALUES)]
    assert reconciliation_dry_run(md, new, many, now=NOW)["high"] is True
    notes = dry_run_notes({"reconcile": out, "sampled": True}, {r["name"]: r["label_tr"] for r in md.source_roles})
    assert "örneklem" in notes[0] and "Sanallaştırma platformu → Keşif" in notes[1]


def test_staleness_dry_run_shows_state_moves(md):
    new = _apply(md, {"op": "set_staleness_rule", "table": "cmdb_ci_hardware",
                      "payload": {"stale_after_days": 7, "absent_candidate_after_days": 30}})
    old_seen = NOW - timedelta(days=10)
    cases = [("a" * 32, "eski", "cmdb_ci_linux_server", [Observation("BMC", old_seen, "missing", True)]),
             ("b" * 32, "canli", "cmdb_ci_linux_server", [Observation("BMC", NOW, "active", True)]),
             ("c" * 32, "saglıksız", "cmdb_ci_linux_server", [Observation("BMC", old_seen, "missing", False)])]
    out = staleness_dry_run(md, new, cases, now=NOW)
    assert out["cis"] == 3 and out["changed"] == 1
    assert out["moves"] == [{"from": "Görülmüyor; süre dolmadı", "to": "Eskimiş", "count": 1}]
    assert affected_classes(md, parse_changes([{"op": "set_staleness_rule", "table": "cmdb_ci_hardware",
                                                 "payload": {"stale_after_days": 7, "absent_candidate_after_days": 30}}]))[
        "staleness"] and "cmdb_ci_linux_server" in affected_classes(
        md, parse_changes([{"op": "set_staleness_rule", "table": "cmdb_ci_hardware",
                            "payload": {"stale_after_days": 7, "absent_candidate_after_days": 30}}]))["staleness"]


# --------------------------------------------------------------------------------------------------------------- K1.2b
def _id(md, *entries, table="cmdb_ci_hardware", **extra):
    return _apply(md, {"op": "set_identification_rule", "table": table,
                       "payload": {"entries": [{"priority": p, "attributes": a} for p, a in entries], **extra}})


def test_identification_rule_entries_change_and_keep_their_origin(md):
    new = _id(md, (100, ["serial_number", "serial_number_type"]), (300, ["name"]), (500, ["ip_address"]))
    rule = next(r for r in new.identification if r["applies_to"] == "cmdb_ci_hardware")
    assert [e["priority"] for e in rule["entries"]] == [100, 300, 500]
    assert "evren_extension" not in rule["entries"][0]          # ServiceNow IRE girdisi kökenini korur
    assert rule["entries"][2]["evren_extension"] is True        # panelden eklenen yeni girdi Evren uzantısı
    old = next(r for r in md.identification if r["applies_to"] == "cmdb_ci_hardware")
    assert len(old["entries"]) == 6  # girdi değişmez
    assert "cmdb_ci_hardware tanımlama kuralı girdileri: 100: serial_number+serial_number_type" in describe(
        parse_changes([{"op": "set_identification_rule", "table": "cmdb_ci_hardware",
                        "payload": {"entries": [{"priority": 100, "attributes": ["serial_number", "serial_number_type"]}]}}])[0])


@pytest.mark.parametrize(("table", "entries", "fragment"), [
    ("cmdb_ci_appl", [(100, ["namespace"])], "tanımlı olmayan alan"),  # bağımlı kuralda yalnız sınıfın alanı (C1.8)
    ("cmdb_ci_hardware", [(100, ["hostname_x"])], "desteklenmeyen"),
    ("cmdb_ci_hardware", [(100, ["serial_number_type"])], "kimlik anahtarı"),
    ("cmdb_ci_hardware", [(100, ["name"]), (100, ["fqdn"])], "tekrarsız"),
    ("cmdb_ci_hardware", [(100, ["name"]), (200, ["name"])], "aynı öznitelik kümesi"),
    ("cmdb_ci_hardware", [], "girdi verilmeli"),
    ("cmdb_ci_hardware", [(0, ["name"])], "1–9999"),
    ("cmdb_ci_hardware", [(100, ["account_id"])], "sınıf anahtarı"),  # sınıfta tanımlı değil (doğrulayıcı)
])
def test_identification_rule_changes_that_break_the_invariants_are_rejected(md, table, entries, fragment):
    with pytest.raises(ChangeError) as exc:
        _id(md, *entries, table=table)
    assert fragment in " ".join(exc.value.errors), exc.value.errors


def test_new_identification_rule_needs_a_description_without_product_names(md):
    with pytest.raises(ChangeError, match="açıklama zorunlu"):
        _id(md, (100, ["correlation_id"]), table="cmdb_ci_storage_device") if "cmdb_ci_storage_device" in md.hierarchy \
            else _id(md, (100, ["correlation_id"]), table="cmdb_ci_printer")
    cls = "cmdb_ci_storage_device" if "cmdb_ci_storage_device" in md.hierarchy else "cmdb_ci_printer"
    with pytest.raises(ChangeError, match="kural 8"):
        _id(md, (100, ["correlation_id"]), table=cls, description="BMC kimliğiyle")
    new = _id(md, (100, ["correlation_id"]), table=cls, description="Dış sistem kimliğiyle")
    assert any(r["applies_to"] == cls and r["independent"] for r in new.identification)


def _seeded_index(md):
    """Eski kuralla iki CI kurulur: A (seri + ad + IP), B (yalnız ad, A ile aynı ad değil)."""
    from evren_core.identity import IdentityEngine, IdentityResolver, InMemoryCandidateIndex, InMemoryLinkStore, RuleSet
    from evren_core.identity.model import SourceRecord

    index, links = InMemoryCandidateIndex(), InMemoryLinkStore()
    engine = IdentityEngine(IdentityResolver(RuleSet.from_metadata(md.identification, md.hierarchy), index, links),
                            id_factory=iter([f"{i:032x}" for i in range(1, 9)]).__next__)
    a = SourceRecord("BMC", "a1", "cmdb_ci_linux_server",
                     {"name": "web-01", "serial_number": "SN-1", "ip_address": "10.0.0.5"})
    b = SourceRecord("Zabbix", "z1", "cmdb_ci_linux_server", {"name": "web-01"})
    # Kaynak içi kimlik + IP: eski kuralda "kimlik yetersiz" (IP tek başına kimlik değildir)
    ip_only = SourceRecord("Monitoring2", "m1", "cmdb_ci_linux_server", {"ip_address": "10.0.0.5"},
                           external_ids={"monitoring_hostid": "77"})
    ra, rb = engine.process(a), engine.process(b)
    return index, [(a, ra.ci_sys_id), (b, rb.ci_sys_id), (ip_only, None)], ra, rb


def test_identification_dry_run_resolves_as_if_fresh_and_flags_merge_risks(md):
    index, records, ra, rb = _seeded_index(md)
    assert rb.ci_sys_id == ra.ci_sys_id  # eski kural: ad eşleşmesiyle aynı CI
    same = identification_dry_run(md, md, records, index)
    assert same["records"] == 3 and same["changed"] == 0 and same["high"] is False
    # Ad girdisi çıkarılırsa yalnız adla gelen kayıt artık kuralla eşleşmez
    no_name = _id(md, (100, ["serial_number", "serial_number_type"]), (200, ["serial_number"]))
    out = identification_dry_run(md, no_name, records, index)
    assert out["changed"] >= 1 and any(s["source_key"] == "z1" for s in out["samples"])
    # IP ile tanıma: bağı olmayan, yalnız IP'li kayıt otomatik bağlanırdı (yanlış birleşme riski)
    by_ip = _id(md, (50, ["ip_address"]), (100, ["serial_number", "serial_number_type"]))
    ip = identification_dry_run(md, by_ip, records, index)
    assert ip["would_attach"] == 1 and next(s for s in ip["samples"] if s["source_key"] == "m1")["risk"] == "attach"
    notes = dry_run_notes({"identify": ip}, {})
    assert "otomatik bağlanırdı: 1" in notes[0] and "Var olan bağlar değişmez" in notes[1]
    # Dizine yazılmaz: prova sonrası dizin aynı
    assert len(index) == 1


# ---------------------------------------------------------------------------------------------------------------- K1.5
def test_fingerprints_change_only_for_classes_and_sources_a_rule_touches(md):
    from evren_core.changeset import Change, apply_changes
    from evren_core.rule_center import reconcile_fingerprints, rollout_scope

    base = reconcile_fingerprints(md)
    # ident: bağımlı kurallar (C1.8), norm: seçim eşlemesi (C1.8b)
    assert {k.split(":")[0] for k in base} == {"class", "source", "ident", "norm"}
    assert reconcile_fingerprints(md) == base  # kararlı
    hw = ["cpu_count", "cpu_core_count", "cpu_speed", "cpu_type", "ram", "disk_space", "virtual"]
    swap = apply_changes(md, [Change("set_reconciliation_rule", "cmdb_ci_computer", None, {
        "attributes": hw, "priorities": {"Discovery": 100, "Virtualization": 200, "Manual": 900}})])
    classes, sources = rollout_scope(base, reconcile_fingerprints(swap))
    assert "cmdb_ci_computer" in classes and "cmdb_ci_linux_server" in classes  # alt sınıflar da
    assert "cmdb_ci_netgear" not in classes and "cmdb_ci" not in classes and sources == []
    # Yalnız açıklama değişirse iz değişmez (sonuç değişmez)
    relabel = apply_changes(md, [Change("set_reconciliation_rule", "cmdb_ci_computer", None, {
        "attributes": hw, "priorities": next(r["priorities"] for r in md.reconciliation["rules"]
                                             if r["applies_to"] == "cmdb_ci_computer" and "ram" in r["attributes"]),
        "description": "Donanım kaynakları"})])
    assert rollout_scope(base, reconcile_fingerprints(relabel)) == ([], [])
    # Kaynağın yaşam döngüsü değişince yalnız o kaynak
    name = next(d["name"] for d in md.data_sources if d.get("lifecycle", "active") == "active" and d["name"] != "Manual")
    retiring = apply_changes(md, [Change("set_source_lifecycle", "ingest.data_source", name, {"lifecycle": "retiring"})])
    assert rollout_scope(base, reconcile_fingerprints(retiring)) == ([], [name])
    # Yeni anahtar (henüz CI'ı olmayan) kapsama girmez; ilk çalıştırmada temel çizgi
    assert rollout_scope({}, base) == ([], [])


def test_loaded_metadata_lists_applied_change_files(tmp_path):
    import shutil

    from evren_core.metadata import load_metadata

    copy = tmp_path / "metadata"
    shutil.copytree(REPO / "metadata", copy)
    (copy / "changes").mkdir(exist_ok=True)
    (copy / "changes" / "202611291200-aaaaaaaa-tazelik.yaml").write_text(
        "changes:\n  - {op: set_refresh_rule, table: cmdb_ci_netgear, element: Network, payload: {effective_days: 4}}\n",
        encoding="utf-8")
    md = load_metadata(copy)
    assert md.applied_changes[-1] == "202611291200-aaaaaaaa-tazelik.yaml"
    assert load_metadata(copy, apply_change_files=False).applied_changes == ()
