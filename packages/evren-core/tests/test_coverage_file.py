"""Kapsam dosyası (P1.5, ADR-0046): rol × kaynak × son görülme satırları ve tek cümlelik özet."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from evren_core.coverage_file import CoveragePolicy, observing_roles, role_rows, summarize
from evren_core.metadata import load_metadata

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
LABELS = {"Discovery": "Keşif", "Virtualization": "Sanallaştırma", "Monitoring": "İzleme",
          "EndpointSecurity": "Uç nokta güvenliği", "ITSM": "ITSM"}
POLICY = CoveragePolicy.combine([{"sys_id": "r1", "name": "Üretim kapsamı", "severity": "high",
                                  "params": {"roles": ["Monitoring", "EndpointSecurity"], "fresh_days": 7,
                                             "observed_by": ["Virtualization"], "observed_within_hours": 48}}])


def link(source: str, role: str, at: str, lifecycle: str = "active", run: str | None = None) -> dict:
    return {"data_source": source, "role": role, "lifecycle": lifecycle, "last_seen": at, "run": run}


def rows(links: list[dict], policy: CoveragePolicy = POLICY) -> list[dict]:
    return role_rows(["Discovery", "Virtualization", "Monitoring", "EndpointSecurity", "ITSM"], LABELS, links, policy,
                     now=NOW)


def by_role(rs: list[dict]) -> dict:
    return {r["role"]: r for r in rs}


def test_observing_roles_skip_manual_platform_and_change_records():
    md = load_metadata(REPO / "metadata")
    roles = observing_roles(md)
    assert {"Discovery", "Virtualization", "Monitoring", "EndpointSecurity", "ITSM"} <= set(roles)
    assert not {"Manual", "Platform", "ChangeManagement"} & set(roles)


def test_policy_combines_rules_with_strictest_freshness():
    p = CoveragePolicy.combine([
        {"name": "A", "params": {"roles": ["Monitoring"], "fresh_days": 7, "observed_by": ["Virtualization"]}},
        {"name": "B", "params": {"roles": ["EndpointSecurity", "Monitoring"], "fresh_days": 3,
                                 "observed_by": ["Monitoring"], "observed_within_hours": 24}}])
    assert p.required == ("Monitoring", "EndpointSecurity") and p.observers == ("Virtualization",)
    assert (p.fresh_days, p.within_hours) == (3, 24)
    assert CoveragePolicy.combine([]).required == ()


def test_required_roles_are_judged_by_freshness_and_shadow_sources_do_not_count():
    rs = by_role(rows([link("vCenter", "Virtualization", "2026-11-30T07:00:00+00:00"),
                       link("Zabbix", "Monitoring", "2026-11-29T09:00:00+00:00", run="9f8e7d6c-0000"),
                       link("Defender", "EndpointSecurity", "2026-11-20T09:00:00+00:00"),
                       link("YeniEDR", "EndpointSecurity", "2026-11-30T08:00:00+00:00", lifecycle="shadow")]))
    assert rs["Monitoring"]["state"] == "ok" and rs["Monitoring"]["data_source"] == "Zabbix"
    edr = rs["EndpointSecurity"]
    assert edr["state"] == "stale" and edr["age_days"] == 10 and edr["data_source"] == "Defender"
    assert [s["data_source"] for s in edr["sources"]] == ["Defender", "YeniEDR"]  # sayılan önce
    assert edr["sources"][1]["counts"] is False
    assert rs["Virtualization"]["observer"] and rs["Virtualization"]["state"] == "ok"
    assert rs["Discovery"]["state"] == "not_seen" and not rs["Discovery"]["required"]


def test_only_shadow_and_never_seen_states():
    rs = by_role(rows([link("YeniEDR", "EndpointSecurity", "2026-11-30T08:00:00+00:00", lifecycle="shadow")]))
    assert rs["EndpointSecurity"]["state"] == "shadow_only" and rs["Monitoring"]["state"] == "missing"


def test_summary_names_gap_service_priority_and_task():
    rs = rows([link("vCenter", "Virtualization", "2026-11-30T07:00:00+00:00"),
               link("Zabbix", "Monitoring", "2026-11-29T09:00:00+00:00"),
               link("Defender", "EndpointSecurity", "2026-11-20T09:00:00+00:00")])
    prio = {"priority": 1, "priority_tr": "1 - Kritik", "service": {"name": "Online Satış"}}
    task = {"number": "EGT0001003", "assignee": "Ayşe Demir", "due_at": "2026-12-03T09:00:00+00:00"}
    text, tone = summarize("IST-CRM-03", rs, POLICY, priority=prio, task=task, now=NOW)
    assert text == ("IST-CRM-03: Uç nokta güvenliği rolü 10 gündür görmüyor; Online Satış hizmetini taşıyor, öncelik "
                    "1 - Kritik; görev EGT0001003 · Ayşe Demir · son tarih 03.12.2026.")
    assert tone == "bad"
    text, tone = summarize("IST-CRM-03", rs, POLICY, priority={"priority": 3, "priority_tr": "3 - Orta"},
                           identity_only=True, now=NOW)
    assert "taşıdığı hizmet bilinmiyor, öncelik 3 - Orta (tahmin)" in text and "eşleştirme kuyruğunda" in text
    assert tone == "warn"


@pytest.mark.parametrize(("links", "policy", "expected", "tone"), [
    ([link("vCenter", "Virtualization", "2026-11-30T07:00:00+00:00"), link("Zabbix", "Monitoring", "2026-11-29T09:00:00+00:00"),
      link("Defender", "EndpointSecurity", "2026-11-29T09:00:00+00:00")], POLICY,
     "web-01: kapsamda; İzleme, Uç nokta güvenliği son 7 günde gördü.", "good"),
    ([link("vCenter", "Virtualization", "2026-11-20T07:00:00+00:00")], POLICY,
     "web-01: son 48 saatte çalıştığına dair kanıt yok (kapatılmış olabilir); kapsam değerlendirilmiyor.", "neutral"),
    ([link("Zabbix", "Monitoring", "2026-11-29T09:00:00+00:00")], CoveragePolicy(),
     "web-01: hiçbir kapsam politikasının kapsamında değil; görenler: İzleme.", "neutral"),
    ([], CoveragePolicy(), "web-01: hiçbir kapsam politikasının kapsamında değil; hiçbir rol görmüyor.", "neutral"),
])
def test_summary_for_covered_not_running_and_out_of_policy(links, policy, expected, tone):
    assert summarize("web-01", rows(links, policy), policy, now=NOW) == (expected, tone)


def test_summary_without_task_says_it_comes_next():
    rs = rows([link("vCenter", "Virtualization", "2026-11-30T07:00:00+00:00")])
    text, _ = summarize("web-02", rs, POLICY, now=NOW)
    assert text == ("web-02: İzleme rolü hiç görmedi; Uç nokta güvenliği rolü hiç görmedi; görev henüz açılmadı "
                    "(sonraki değerlendirmede).")


def test_priority_is_named_only_when_there_is_a_gap_to_fix():
    prio = {"priority": 1, "priority_tr": "1 - Kritik",
            "service": {"name": "Online Satış", "criticality": "1 - most critical"}}
    covered = rows([link("vCenter", "Virtualization", "2026-11-30T07:00:00+00:00"),
                    link("Zabbix", "Monitoring", "2026-11-29T09:00:00+00:00"),
                    link("Defender", "EndpointSecurity", "2026-11-29T09:00:00+00:00")])
    text, tone = summarize("web-01", covered, POLICY, priority=prio, now=NOW)
    assert tone == "good" and text.endswith("; Online Satış hizmetini taşıyor (iş kritikliği 1 - most critical).")
    off = rows([link("vCenter", "Virtualization", "2026-11-20T07:00:00+00:00")])
    text, _ = summarize("web-01", off, POLICY, priority=prio, now=NOW)
    assert "öncelik" not in text and "Online Satış hizmetini taşıyor (iş kritikliği" in text
