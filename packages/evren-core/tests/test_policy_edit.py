"""Politikaların değişiklik setiyle düzenlenmesi (Z1.3, ADR-0067): set_policy işlemi, doğrulama, tersi, açıklama."""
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

REPO = Path(__file__).resolve().parents[3]
FREEZE = [{"name": "Yıl sonu dondurması", "start": "2026-12-24T00:00:00+03:00", "end": "2027-01-04T00:00:00+03:00",
           "level": "high"},
          {"name": "Bayram", "start": "2027-03-19T00:00:00+03:00", "end": "2027-03-23T00:00:00+03:00", "level": "medium"}]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_freeze_calendar_change_applies_without_touching_input(md):
    before = [f.name for f in md.change_risk_policy.freeze]
    out = apply_changes(md, [Change("set_policy", "change_risk", "freeze", {"value": FREEZE})])
    assert [f.name for f in out.change_risk_policy.freeze] == ["Yıl sonu dondurması", "Bayram"]
    assert out.change_risk_policy.freeze[1].level == "medium"
    assert [f.name for f in md.change_risk_policy.freeze] == before  # girdi metadata'sı değişmez (derin kopya)
    assert out.change_risk_policy.history_days == md.change_risk_policy.history_days  # öteki bölümler aynen


def test_approval_rules_and_thresholds_in_one_set(md):
    group = "d" * 32
    out = apply_changes(md, [
        Change("set_policy", "change_risk", "approval",
               {"value": {"low": {"required": False}, "medium": {"required": True},
                          "high": {"required": True, "groups": [group]}, "preapproved_types": []}}),
        Change("set_policy", "change_risk", "history", {"value": {"days": 60, "unauthorized": 3, "shift": 1}}),
        Change("set_policy", "change_risk", "base", {"value": {"1": "high", "2": "high", "3": "low"}}),
    ])
    pol = out.change_risk_policy
    assert pol.approval["high"].groups == (group,) and pol.preapproved_types == ()
    assert (pol.history_days, pol.history_unauthorized) == (60, 3) and pol.base[2] == "high"


@pytest.mark.parametrize(("change", "fragment"), [
    (Change("set_policy", "sn_sync", "mode", {"value": "active"}), "panelden düzenlenebilen bir politika değil"),
    (Change("set_policy", "change_risk", "surprise", {"value": 1}), "böyle bir bölüm yok"),
    (Change("set_policy", "change_risk", "stale_days", {}), "value"),
    (Change("set_policy", "change_risk", "stale_days", {"value": 30, "remove": True}), "value"),
    (Change("set_policy", "change_risk", "stale_days", {"value": "otuz"}), "stale_days 1–730"),
    (Change("set_policy", "change_risk", "freeze", {"value": [{"name": "Kısa", "start": "2027-01-02T00:00:00+03:00",
                                                              "end": "2027-01-01T00:00:00+03:00"}]}), "bitiş sonra"),
    (Change("set_policy", "change_risk", "freeze", {"value": "x" * 40_000}), "KB"),
    (Change("set_policy", "change_risk", "approval", {"value": {"high": {"required": True, "groups": ["DDK"]}}}),
     "groups"),
])
def test_invalid_policy_changes_are_rejected_with_turkish_message(md, change, fragment):
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [change])
    assert any(fragment in e for e in exc.value.errors), exc.value.errors
    assert all(e.startswith("1. işlem (Politika değişikliği)") for e in exc.value.errors)


def test_remove_returns_section_to_default(md):
    out = apply_changes(md, [Change("set_policy", "change_risk", "freeze", {"remove": True})])
    assert out.change_risk_policy.freeze == () and "freeze" not in out.change_risk


def test_inverse_restores_previous_values(md):
    changes = [Change("set_policy", "change_risk", "freeze", {"value": FREEZE}),
               Change("set_policy", "change_risk", "stale_days", {"value": 45})]
    back = inverse_changes(md, changes)
    assert back is not None and [c.element for c in back] == ["stale_days", "freeze"]
    restored = apply_changes(apply_changes(md, changes), back)
    assert restored.change_risk == md.change_risk
    # Dosyada olmayan bölüm: tersi kaldırma (varsayılana dönüş)
    no_approval = apply_changes(md, [Change("set_policy", "change_risk", "approval", {"remove": True})])
    back2 = inverse_changes(no_approval, [Change("set_policy", "change_risk", "approval",
                                                 {"value": {"high": {"required": True}}})])
    assert back2 == [Change("set_policy", "change_risk", "approval", {"remove": True})]


def test_describe_and_target_are_readable():
    c = Change("set_policy", "change_risk", "freeze", {"value": FREEZE})
    assert describe(c) == "Değişiklik politikası: Dondurma takvimi → 2 dönem (Yıl sonu dondurması, Bayram)"
    assert rule_target(c) == ("policy", "change_risk", "freeze")
    a = Change("set_policy", "change_risk", "approval",
               {"value": {"high": {"required": True, "groups": ["d" * 32]}, "low": {"required": False},
                          "preapproved_types": ["standard"]}})
    assert describe(a) == ("Değişiklik politikası: Onay kuralları → Yüksek onay gerekir (1 grup); Düşük onay gerekmez; "
                           "önceden onaylı: standart")
    assert describe(Change("set_policy", "change_risk", "history", {"value": {"days": 60, "unauthorized": 3}})) == \
        "Değişiklik politikası: Yakın geçmiş → 60 günde 3 yetkisiz değişiklik → 1 düzey yukarı"
    assert describe(Change("set_policy", "change_risk", "unknown", {"remove": True})) == \
        "Değişiklik politikası: Etki bilinmiyorsa düzey varsayılana döner"


def test_published_file_round_trips_through_loader(md, tmp_path):
    changes = parse_changes([{"op": "set_policy", "table": "change_risk", "element": "freeze", "payload": {"value": FREEZE}},
                             {"op": "set_policy", "table": "change_risk", "element": "base",
                              "payload": {"value": {"1": "high", "2": "high", "3": "medium"}}}])
    text = render_change_file({"id": "x" * 32, "name": "Bayram dondurması", "prepared_by": "a", "approved_by": "b"},
                              changes)
    assert "#   1. Değişiklik politikası: Dondurma takvimi → 2 dönem" in text
    (tmp_path / "changes").mkdir()
    (tmp_path / "changes" / "202612010900-xxxxxxxx-bayram.yaml").write_text(text, encoding="utf-8")
    loaded = load_change_files(tmp_path / "changes")
    out = apply_changes(md, loaded[0][1])
    assert [f.name for f in out.change_risk_policy.freeze] == ["Yıl sonu dondurması", "Bayram"]
    assert out.change_risk_policy.base == {1: "high", 2: "high", 3: "medium"}
    assert yaml.safe_load(text)["changes"][0]["op"] == "set_policy"



# ------------------------------------------------------------------ öteki politikalar (Z1.3b)
from evren_core.policy_edit import POLICIES  # noqa: E402


def _resolve(value, path):
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def test_every_form_field_exists_in_the_policy_files(md):
    """Panel alan tanımı gerçek belgeyle uyumlu: her bölüm dosyada var, her alan yolu bir değere çıkar (isteğe bağlı
    alanlar en az bir satırda bulunur)."""
    for pid, spec in POLICIES.items():
        doc = getattr(md, spec.attribute)
        for section, form in spec.form.items():
            assert section in spec.sections, (pid, section)
            value = doc.get(section) if section != "partitions" else doc.get("partitions")
            assert value is not None, (pid, section)
            if form["kind"] == "scalar":
                assert not isinstance(value, dict | list), (pid, section)
            elif form["kind"] == "fields":
                for f in form["fields"]:
                    key_value = {str(k): v for k, v in value.items()} if all(not isinstance(v, dict) for v in value.values()) \
                        else {str(k): {str(a): b for a, b in v.items()} for k, v in value.items()}
                    assert _resolve(key_value, f["path"]) is not None or f.get("optional"), (pid, section, f["path"])
            else:
                assert isinstance(value, list) and all(form["key"] in row for row in value), (pid, section)
                for f in form["fields"]:
                    assert any(_resolve(row, f["path"]) is not None for row in value) or f.get("optional"), (pid, f)


def test_priority_due_days_and_alert_rule_changes_apply(md):
    due = {**md.priority["due_days"], 2: 5}
    rules = [dict(r) for r in md.alerts["rules"]]
    rules[0]["for_minutes"] = 10
    out = apply_changes(md, [Change("set_policy", "priority", "due_days", {"value": due}),
                             Change("set_policy", "alerts", "rules", {"value": rules})])
    assert out.priority_policy.due_days[2] == 5 and out.alerts["rules"][0]["for_minutes"] == 10
    assert md.alerts["rules"][0]["for_minutes"] != 10 or md.alerts["rules"][0] is not out.alerts["rules"][0]


def test_retention_and_attestation_changes_apply_and_validate(md):
    tables = [dict(t) for t in md.retention["tables"]]
    tables[0]["online_months"] = 18
    out = apply_changes(md, [Change("set_policy", "retention", "tables", {"value": tables})])
    assert out.retention_policy.get(tables[0]["table"]).online_months == 18
    short = [dict(t) for t in md.retention["tables"]]
    short[0]["online_months"] = 6  # yasal/denetim alt sınırının altı reddedilir
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_policy", "retention", "tables", {"value": short})])
    assert any("13 ile 120" in e for e in exc.value.errors)
    bad = [dict(t) for t in md.retention["tables"]]
    bad[0]["table"] = "cmdb.cmdb_ci"
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_policy", "retention", "tables", {"value": bad})])
    assert any("katalogda değil" in e for e in exc.value.errors)
    pols = [dict(x) for x in md.attestation["policies"]]
    pols[0]["period_days"] = 90
    out = apply_changes(md, [Change("set_policy", "attestation", "policies", {"value": pols})])
    assert out.attestation["policies"][0]["period_days"] == 90


@pytest.mark.parametrize(("change", "fragment"), [
    (Change("set_policy", "priority", "unknown_impact", {"value": 7}), "unknown_impact"),
    (Change("set_policy", "exposure", "task_band", {"value": "low"}), "task_band"),
    (Change("set_policy", "exposure", "task_title", {"value": "Defender bakımı"}), "ürün"),
    (Change("set_policy", "trust", "corroboration", {"value": 0}), "corroboration"),
    (Change("set_policy", "redundancy", "max_depth", {"value": 99}), "max_depth"),
    (Change("set_policy", "alerts", "rules", {"value": [{"id": "x", "signal": "yok", "title": "x",
                                                          "severity": "critical"}]}), "sinyal"),
])
def test_other_policies_reject_bad_values_with_their_own_validators(md, change, fragment):
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [change])
    assert any(fragment in e.casefold() or fragment in e for e in exc.value.errors), exc.value.errors


def test_other_policy_changes_invert_and_describe(md):
    due = {**md.priority["due_days"], 1: 2}
    back = inverse_changes(md, [Change("set_policy", "priority", "due_days", {"value": due})])
    restored = apply_changes(apply_changes(md, [Change("set_policy", "priority", "due_days", {"value": due})]), back)
    assert restored.priority == md.priority
    assert describe(Change("set_policy", "trust", "manual_fresh_days", {"value": 180})) == \
        "Öznitelik güveni: Elle girilen değerin geçerliliği → 180 gün"
