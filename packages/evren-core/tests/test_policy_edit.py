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
    (Change("set_policy", "priority", "matrix", {"value": {}}), "panelden düzenlenebilen bir politika değil"),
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
