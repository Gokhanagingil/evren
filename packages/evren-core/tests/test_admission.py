"""CMDB'ye alma politikası (V1, F1-50, ADR-0103): karar, bekleme, doğrulama, panel kataloğu, Türkçe cümle."""
from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core.admission import AdmissionRule, decide, describe, load_admission, validate_admission
from evren_core.metadata import load_metadata
from evren_core.policy_edit import POLICIES, apply_policy

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _rule(**kw):
    base = {"id": "r", "label": "Kural", "cls": "cmdb_ci_server", "action": "exclude", "reason": "Neden yazıldı"}
    return AdmissionRule(**{**base, **kw})


def test_first_matching_rule_decides_and_disabled_rules_do_not(md):
    rules = [_rule(id="kapali", enabled=False, cls="cmdb_ci_linux_server"),
             _rule(id="tmp", attribute="name", op="starts_with", value="TMP-"),
             _rule(id="hepsi", cls="cmdb_ci_linux_server", action="wait", wait_hours=24)]
    kw = {"role": "Discovery", "first_seen": NOW, "now": NOW, "hierarchy": md.hierarchy}
    # Alt sınıf kuralın sınıfına girer; karşılaştırma büyük/küçük harften bağımsız
    d = decide(rules, cls="cmdb_ci_linux_server", attributes={"name": "tmp-deneme"}, **kw)
    assert d and d.rule.id == "tmp" and d.held and d.until is None and "alınmaz" in d.text
    d = decide(rules, cls="cmdb_ci_linux_server", attributes={"name": "uretim-01"}, **kw)
    assert d and d.rule.id == "hepsi" and d.until == NOW + timedelta(hours=24) and "24 saat" in d.text
    assert decide(rules, cls="cmdb_ci_win_server", attributes={"name": "uretim-01"}, **kw) is None
    assert decide(rules, cls="cmdb_ci_ip_switch", attributes={"name": "tmp-sw"}, **kw) is None  # başka aile


def test_wait_rule_admits_after_the_wait_and_role_and_conditions_narrow(md):
    wait = [_rule(action="wait", wait_hours=24, role="Virtualization")]
    seen = NOW - timedelta(hours=25)
    assert decide(wait, cls="cmdb_ci_server", role="Virtualization", attributes={}, first_seen=seen, now=NOW,
                  hierarchy=md.hierarchy) is None  # süre doldu: alınır
    assert decide(wait, cls="cmdb_ci_server", role="Discovery", attributes={}, first_seen=NOW, now=NOW,
                  hierarchy=md.hierarchy) is None  # başka rol
    empty = [_rule(attribute="assigned_to", op="empty")]
    assert decide(empty, cls="cmdb_ci_server", role=None, attributes={"assigned_to": "  "}, first_seen=NOW, now=NOW,
                  hierarchy=md.hierarchy)
    assert decide(empty, cls="cmdb_ci_server", role=None, attributes={"assigned_to": "u1"}, first_seen=NOW, now=NOW,
                  hierarchy=md.hierarchy) is None
    contains = [_rule(attribute="name", op="contains", value="TEST")]
    assert decide(contains, cls="cmdb_ci_server", role=None, attributes={"name": "app-Test-01"}, first_seen=NOW,
                  now=NOW, hierarchy=md.hierarchy)
    assert decide(contains, cls="cmdb_ci_server", role=None, attributes={}, first_seen=NOW, now=NOW,
                  hierarchy=md.hierarchy) is None  # alan yoksa "içerir" sağlanmaz
    # Türkçe karakter ve büyük/küçük harf: "İŞ-" ile başlayan kural "is-deneme" adını da yakalar
    turkish = [_rule(attribute="name", op="starts_with", value="İŞ-")]
    for name in ("is-deneme", "İŞ-DENEME", "Iş-deneme"):
        assert decide(turkish, cls="cmdb_ci_server", role=None, attributes={"name": name}, first_seen=NOW, now=NOW,
                      hierarchy=md.hierarchy), name
    assert decide(turkish, cls="cmdb_ci_server", role=None, attributes={"name": "isdeneme"}, first_seen=NOW, now=NOW,
                  hierarchy=md.hierarchy) is None


@pytest.mark.parametrize(("rule", "fragment"), [
    ({"class": "cmdb_ci"}, "kök sınıf"),
    ({"class": "yok"}, "sınıf sözlükte yok"),
    ({"role": "Zabbix"}, "kaynak rolü yok"),
    ({"label": "Zabbix test sunucuları"}, "ürün adı"),
    ({"attribute": "yok_alan", "op": "equals", "value": "x"}, "alanı yok"),
    ({"attribute": "name", "op": "like", "value": "x"}, "op"),
    ({"attribute": "name", "op": "empty", "value": "x"}, "değer verilmez"),
    ({"op": "equals"}, "alan yok"),
    ({"action": "wait"}, "wait_hours"),
    ({"action": "exclude", "wait_hours": 5}, "yalnız"),
    ({"id": "Büyük"}, "id"),
    ({"reason": "kısa"}, "reason"),
])
def test_validation_rejects_bad_rules(md, rule, fragment):
    base = {"id": "kural", "label": "Deneme kuralı", "class": "cmdb_ci_server", "action": "exclude",
            "reason": "Deneme amaçlı neden"}
    errs = validate_admission({"version": 1, "rules": [{**base, **rule}]}, hierarchy=md.hierarchy,
                              fields_of=md.fields_of, roles=[r["name"] for r in md.source_roles],
                              products=["Zabbix", "vCenter"])
    assert any(fragment in e for e in errs), errs


def test_shipped_policy_is_valid_and_off_and_panel_round_trips(md):
    rules = load_admission(md.admission)
    assert rules and not any(r.enabled for r in rules)  # örnek kurallar kapalı: kurum açar
    assert md.admission_rules == rules
    spec = POLICIES["admission"]
    assert spec.attribute == "admission" and set(spec.form) == {"rules"}
    m = copy.deepcopy(md)
    on = [{**r, "enabled": True} if r["id"] == "gecici-sunucu" else r for r in md.admission["rules"]]
    apply_policy(m, "admission", "rules", {"value": on})
    assert [r.id for r in m.admission_rules if r.enabled] == ["gecici-sunucu"]
    with pytest.raises(ValueError):
        apply_policy(m, "admission", "rules", {"value": [{**on[0], "class": "cmdb_ci"}]})


def test_rule_sentence_in_turkish():
    r = _rule(role="Virtualization", attribute="name", op="starts_with", value="tmp-", action="wait", wait_hours=24)
    text = describe(r, class_label="Sunucu", role_label="Sanallaştırma platformu", attribute_label="Ad")
    assert text == ("Sunucu sınıfındaki Sanallaştırma platformu rolündeki kaynaktan gelen kayıt, Ad \"tmp-\" ile "
                    "başlar: 24 saat görülmeye devam ederse CMDB'ye alınır.")
    assert describe(_rule(enabled=False)).endswith("(Kapalı)")
