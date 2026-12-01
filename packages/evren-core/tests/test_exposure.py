"""Maruziyet çekirdeği (A1.6, ADR-0062): kademe hesabı, eşik, öncelik gerekçesinin kısıtlı bilgiden arındırılması,
politika doğrulaması (ürün adı ve kısıtlı bilgi ipucu reddedilir) ve CMDB-07 kataloğu."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.controls import CATALOG, EXPOSURE, parse_key
from evren_core.exposure import BAND_TR, ExposurePolicy, at_least, band, redact_priority, validate_exposure
from evren_core.metadata import load_metadata

REPO = Path(__file__).resolve().parents[3]

ROLES = {"EndpointSecurity": object(), "Monitoring": object()}
POSTURE = {"EndpointSecurity"}.__contains__
GOOD = {"version": 1, "posture_role": "EndpointSecurity", "task_band": "high", "max_age_days": 7,
        "due_days": {"critical": 7, "high": 14, "medium": 30}, "task_title": "Güvenlik bakımı gerekiyor",
        "task_instructions": "Ayrıntı güvenlik ekibinde."}


@pytest.mark.parametrize(("args", "expected"), [
    ((None, None, None, None), None),                 # veri yok: bilinmiyor, "yok" değil
    (("High", None, 1, None), "critical"),
    ((None, "High", 3, 0), "critical"),
    (("High", "Low", 0, 0), "high"),
    (("Low", "Low", 2, 0), "high"),                   # kritik zafiyet tek başına yüksek
    (("Medium", None, 0, 0), "medium"),
    (("Low", "Low", 0, 4), "medium"),                 # yüksek zafiyet tek başına orta
    (("Low", None, 0, 0), "low"),
    ((None, "Informational", None, None), "low"),
    (("None", "None", 0, 0), "none"),
    ((None, None, 0, 0), "none"),                     # sayılar bilinen sıfır
])
def test_band(args, expected):
    assert band(*args) == expected and BAND_TR[expected]


def test_at_least_and_unknown_never_passes():
    assert at_least("critical", "high") and at_least("high", "high") and not at_least("medium", "high")
    assert not at_least(None, "medium") and not at_least("bilinmeyen", "low")


def test_redacted_priority_hides_urgency_and_severity_but_keeps_service_reason():
    policy = load_metadata(REPO / "metadata").priority_policy
    prio = policy.decide("critical", [{"sys_id": "a" * 32, "name": "Ödeme", "criticality": "1 - most critical",
                                       "depth": 2}], rule_due_days=7)
    out = redact_priority(prio)
    assert "urgency" not in out and "urgency_tr" not in out and out["priority"] == prio["priority"]
    assert "kuralın önemi" not in out["text"] and "Ödeme" in out["text"]
    assert out["text"].endswith("güvenlik ekibinin bildirimi.")
    assert redact_priority({"priority": 3, "text": ""})["text"] == ""


def test_policy_defaults_and_document():
    off = ExposurePolicy.from_document(None)
    assert not off.enabled and off.task_band == "high"
    pol = ExposurePolicy.from_document({**GOOD, "channel": "evren"})
    assert pol.enabled and pol.channel == "evren" and pol.due_for("critical") == 7 and pol.due_for("low") == 30


def test_validation_rejects_weak_or_leaky_policy():
    assert validate_exposure(GOOD, roles=ROLES, products=["Defender"], posture_roles=POSTURE) == []
    assert validate_exposure(None, roles=ROLES, products=[], posture_roles=POSTURE) == []
    cases = [
        ({"posture_role": "Yok"}, "kaynak rolü"),
        ({"posture_role": "Monitoring"}, "duruş kaynağı"),
        ({"task_band": "low"}, "task_band"),
        ({"max_age_days": 0}, "max_age_days"),
        ({"due_days": {"critical": 7}}, "her kademe"),
        ({"due_days": {"critical": 7, "high": 999}}, "due_days.high"),
        ({"task_title": "Defender uyarısı"}, "ürün adı"),
        ({"task_instructions": "Risk puanı yüksek"}, "kısıtlı bilgi"),
        ({"task_instructions": "CVE-2026-1 yamalanmalı"}, "kısıtlı bilgi"),
        ({"channel": "kanal; DROP"}, "channel"),
        ({"bilinmeyen": 1}, "bilinmeyen anahtar"),
        ({"version": 2}, "version"),
    ]
    for change, word in cases:
        errs = validate_exposure({**GOOD, **change}, roles=ROLES, products=["Defender"], posture_roles=POSTURE)
        assert any(word in e for e in errs), (change, errs)


def test_exposure_control_is_in_catalog_and_restricted():
    assert parse_key("CMDB-07") == ("builtin", "CMDB-07") and list(CATALOG).index("CMDB-07") == 6
    assert EXPOSURE.role == "EndpointSecurity" and "CI listesi" in EXPOSURE.why
