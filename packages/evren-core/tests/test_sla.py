"""İş süresi hedefleri (E1.4, F4-06, ADR-0080): takvim hesabı (mesai, tatil, 7/24), olay değerlendirmesi (bağlama,
duraklatma, sürdürme, tamamlama, iptal, öncelik değişimi, geriye dönük başlangıç), okuma anında ilerleme, doğrulayıcı,
panelden değişiklik ve bildirim taslakları. Veriler sentetiktir."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evren_core.changeset import Change, apply_changes
from evren_core.metadata import load_metadata, validate
from evren_core.notify import KINDS, ApprovalWait, SlaInfo, approval_reminder_drafts, safe_link, sla_drafts
from evren_core.policy_edit import POLICIES, section_items
from evren_core.sla import SlaRow, evaluate, fmt_duration, load_sla, progress, validate_sla

ROOT = Path(__file__).resolve().parents[3]
TR = timezone(timedelta(hours=3))


@pytest.fixture(scope="module")
def md():
    return load_metadata(ROOT / "metadata")


@pytest.fixture(scope="module")
def pol(md):
    return md.sla_policy


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TR)


# ------------------------------------------------------------------------------------------------------- takvim
def test_business_hours_skip_nights_weekends_and_holidays(pol):
    mesai = pol.schedule("mesai")
    # Cuma 17:00 → Pazartesi 09:30: Cuma 1 sa + Pazartesi 1 sa
    assert mesai.seconds_between(at(2027, 3, 5, 17), at(2027, 3, 8, 9, 30)) == 2 * 3600
    # Cuma 17:30 + 1 sa iş süresi → Pazartesi 09:00
    assert mesai.add(at(2027, 3, 5, 17, 30), 3600) == at(2027, 3, 8, 9, 0)
    # 23 Nisan 2027 Cuma resmî tatil: Perşembe 17:00 + 2 sa → Pazartesi 09:30
    assert mesai.add(at(2027, 4, 22, 17), 2 * 3600) == at(2027, 4, 26, 9, 30)
    assert mesai.seconds_between(at(2027, 4, 23, 0), at(2027, 4, 24, 0)) == 0
    # Mesai dışında açılan kaydın saati mesai başında işlemeye başlar
    assert mesai.add(at(2027, 3, 3, 20), 30 * 60) == at(2027, 3, 4, 9, 0)
    # 7/24 duvar saatidir; bilinmeyen takvim de 7/24 sayılır (politikadan kaldırılmış takvim)
    full = pol.schedule("7x24")
    assert full.always and full.seconds_between(at(2027, 3, 5, 17), at(2027, 3, 8, 9, 30)) == 64 * 3600 + 1800
    assert pol.schedule("silinmis").always


def test_fmt_duration_is_readable():
    assert fmt_duration(45 * 60) == "45 dk"
    assert fmt_duration(2 * 3600 + 15 * 60) == "2 sa 15 dk"
    assert fmt_duration(3 * 86400 + 4 * 3600 + 59) == "3 gün 4 sa"
    assert fmt_duration(-90 * 60) == "1 sa 30 dk" and fmt_duration(10) == "1 dk'dan az"
    assert fmt_duration(28 * 3600 + 1800, days=False) == "28 sa 30 dk"


def test_schedule_reads_business_time_in_work_days(pol):
    mesai, full = pol.schedule("mesai"), pol.schedule("7x24")
    assert mesai.text(2850 * 60) == "5 iş günü" and mesai.text(1710 * 60) == "3 iş günü"
    assert mesai.text(120 * 60) == "2 sa" and mesai.text(600 * 60) == "10 sa"   # 9,5 saatlik mesaide 10 sa ≠ 1 gün
    assert full.text(480 * 60) == "8 sa" and full.text(26 * 3600) == "1 gün 2 sa"


# ------------------------------------------------------------------------------------------------------- olaylar
OPENED = at(2027, 3, 3, 10)
NOW = at(2027, 3, 3, 11)


def ev(pol, state, prio, rows=(), cls="incident", initial=1, now=NOW):
    return [(a.kind, a.definition.id, a.paused) for a in
            evaluate(pol, cls, state, prio, list(rows), initial_state=initial, opened_at=OPENED, now=now)]


def test_incident_attaches_response_and_resolution_by_priority(pol):
    assert ev(pol, 1, 2) == [("attach", "olay-p2-yanit", False), ("attach", "olay-p2-cozum", False)]
    acts = evaluate(pol, "incident", 1, 2, [], initial_state=1, opened_at=OPENED, now=NOW)
    assert all(a.start == OPENED for a in acts)
    # P5 için tanım yok; tablo kuralı olmayan sınıf (değişiklik) süre almaz
    assert ev(pol, 1, 5) == []
    assert ev(pol, -5, 2, cls="change_request", initial=-5) == []
    # İlk durumu atlayan kayıt: yanıt hedefi uygulanmaz, çözüm başlar; Beklemede açılırsa duraklatılmış başlar
    assert ev(pol, 2, 3) == [("attach", "olay-p3-cozum", False)]
    assert ev(pol, 3, 3) == [("attach", "olay-p3-cozum", True)]
    # İptal edilmiş açılan kayıt süre almaz; talep kaleminde öncelik koşulu yok
    assert ev(pol, 8, 1) == []
    assert ev(pol, -5, 4, cls="sc_req_item", initial=-5) == [("attach", "talep-teslim", False)]


def test_state_changes_pause_resume_complete_and_cancel(pol):
    resp, res = SlaRow("r1", "olay-p2-yanit", "in_progress"), SlaRow("r2", "olay-p2-cozum", "in_progress")
    assert ev(pol, 2, 2, [resp, res]) == [("complete", "olay-p2-yanit", False)]      # ilk yanıt
    done = SlaRow("r1", "olay-p2-yanit", "completed")
    assert ev(pol, 3, 2, [done, res]) == [("pause", "olay-p2-cozum", False)]          # Beklemede
    paused = SlaRow("r2", "olay-p2-cozum", "paused")
    assert ev(pol, 2, 2, [done, paused]) == [("resume", "olay-p2-cozum", False)]
    assert ev(pol, 6, 2, [done, res]) == [("pause", "olay-p2-cozum", False)]          # Çözüldü saati durdurur
    assert ev(pol, 2, 2, [done, paused]) == [("resume", "olay-p2-cozum", False)]      # yeniden açılınca sürer
    assert ev(pol, 7, 2, [done, paused]) == [("complete", "olay-p2-cozum", False)]    # Kapandı tamamlar
    assert ev(pol, 8, 2, [resp, res]) == [("cancel", "olay-p2-yanit", False), ("cancel", "olay-p2-cozum", False)]
    # Değişmeyen durumda olay yok; tamamlanan tanım yeniden başlamaz
    assert ev(pol, 2, 2, [done, res]) == []
    assert ev(pol, 2, 2, [done, SlaRow("r2", "olay-p2-cozum", "completed")]) == []


def test_priority_change_cancels_and_attaches_retroactively(pol):
    rows = [SlaRow("r1", "olay-p3-yanit", "in_progress"), SlaRow("r2", "olay-p3-cozum", "in_progress")]
    acts = evaluate(pol, "incident", 1, 1, rows, initial_state=1, opened_at=OPENED, now=NOW)
    assert [(a.kind, a.definition.id) for a in acts] == [
        ("attach", "olay-p1-yanit"), ("cancel", "olay-p3-yanit"), ("attach", "olay-p1-cozum"), ("cancel", "olay-p3-cozum")]
    assert {a.start for a in acts if a.kind == "attach"} == {OPENED}   # açılış anından (geriye dönük)
    # İptal edilen eski tanım yeni önceliğe yeniden bağlanmaz; eski önceliğe dönünce yeniden başlar
    back = [SlaRow("r2", "olay-p3-cozum", "cancelled"), SlaRow("r3", "olay-p1-cozum", "in_progress")]
    assert ev(pol, 2, 3, back) == [("cancel", "olay-p1-cozum", False), ("attach", "olay-p3-cozum", False)]


# ------------------------------------------------------------------------------------------------------- ilerleme
def test_progress_warning_breach_and_planned_end(pol):
    full = pol.schedule("7x24")
    start = at(2027, 3, 3, 10)
    p = progress("in_progress", 0, start, 4 * 3600, full, warn_pct=75, now=start + timedelta(hours=2))
    assert (p.pct, p.warning, p.breached, p.left) == (50, False, False, 2 * 3600)
    assert p.planned_end == start + timedelta(hours=4) and p.warn_at == start + timedelta(hours=3)
    p = progress("in_progress", 0, start, 4 * 3600, full, warn_pct=75, now=start + timedelta(hours=3, minutes=1))
    assert p.warning and not p.breached
    p = progress("in_progress", 0, start, 4 * 3600, full, warn_pct=75, now=start + timedelta(hours=5))
    assert p.breached and not p.warning and p.left == -3600 and p.pct == 125
    # Duraklatılmışta saat durur: biriken süre sayılır, hedef anı yoktur
    p = progress("paused", 3 * 3600 + 600, None, 4 * 3600, full, warn_pct=75, now=start + timedelta(days=3))
    assert p.warning and p.elapsed == 3 * 3600 + 600 and p.planned_end is None
    # Mesai takviminde hedef anı mesaiye göre: Cuma 17:00 sürdürme, kalan 2 sa iş süresi → Cuma 1 sa + Pazartesi 1 sa
    mesai = pol.schedule("mesai")
    p = progress("in_progress", 3600, at(2027, 3, 5, 17), 3 * 3600, mesai, warn_pct=75, now=at(2027, 3, 6, 12))
    assert p.elapsed == 2 * 3600 and p.planned_end == at(2027, 3, 8, 9, 30)


# ------------------------------------------------------------------------------------------------------- doğrulama
def test_shipped_policy_is_valid(md):
    assert validate_sla(md.sla, md.tasks) == []
    assert not [e for e in validate(md).errors if "sla" in e]
    assert {d.table for d in md.sla_policy.definitions} == {"incident", "sc_req_item"}


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda d: d["definitions"].append({**d["definitions"][0], "id": "ikinci"}), "aynı kayda uyar"),
    (lambda d: d["definitions"].append({"id": "her-oncelik", "label": "Her öncelik", "table": "incident",
                                        "kind": "response", "duration_minutes": 60, "schedule": "mesai"}),
     "her öncelik"),
    (lambda d: d.update(tables={"incident": {"stop": [7]}}), "süreç tanımına taşındı"),
    (lambda d: d["definitions"].append({**d["definitions"][0], "id": "gorev", "table": "task"}),
     "kayıt açılabilen bir sınıf değil"),
    (lambda d: d["definitions"].append({"id": "problem-cozum", "label": "Problem çözüm", "table": "problem",
                                        "kind": "resolution", "duration_minutes": 600, "schedule": "mesai"}),
     "süreyi tamamlayan durum yok"),
    (lambda d: d["schedules"][0].update(start="18:00", end="08:30"), "başlangıç bitişten önce"),
    (lambda d: d["schedules"][0].update(days=[]), "günler"),
    (lambda d: d["holidays"].append(dict(d["holidays"][0])), "iki kez"),
    (lambda d: d["holidays"].append({"date": "2027-13-01", "label": "Yok"}), "YYYY-AA-GG"),
    (lambda d: d["definitions"][0].update(schedule="vardiya"), "takvim tanımlı"),
    (lambda d: d["definitions"][0].update(duration_minutes=2), "5 dakika"),
    (lambda d: d["definitions"][0].update(priority=7), "öncelik 1–5"),
    (lambda d: d["definitions"][0].update(when="script"), "bilinmeyen alan"),
    (lambda d: d.update(warn_pct=99), "%50–95"),
    (lambda d: d.update(approval_reminder_hours=0), "1–168 saat"),
    (lambda d: d.update(utc_offset="Europe/Istanbul"), "saat farkı"),
])
def test_validator_rejects(md, mutate, message):
    doc = copy.deepcopy(md.sla)
    mutate(doc)
    errs = validate_sla(doc, md.tasks)
    assert any(message in e for e in errs), errs


def test_state_sla_roles_live_in_the_process_model(md):
    """E1.4b: hangi durumun saati durdurduğu süreç tanımındadır (task_model.yaml durumunda sla)."""
    from evren_core.task_model import validate_task_model
    assert md.sla_policy.tables["incident"].pause == (3, 6) and md.sla_policy.tables["incident"].stop == (7,)
    assert md.sla_policy.tables["sc_req_item"].cancel == (4, 7)   # task tabanından kalıtılır
    bad = copy.deepcopy(md.task_model)
    inc = next(c for c in bad["classes"] if c["name"] == "incident")
    inc["states"][0]["sla"] = "stop"
    assert any("ilk durum" in e for e in validate_task_model(bad))
    inc["states"][0]["sla"] = "sometimes"
    assert any("iş süresi etkisi" in e for e in validate_task_model(bad))


def test_empty_policy_attaches_nothing():
    assert load_sla(None).definitions == () and validate_sla({}) == []


# ------------------------------------------------------------------------------------------------------- panel
def test_panel_edits_definition_and_holidays(md):
    spec = POLICIES["sla"]
    assert spec.label == "İş süresi hedefleri" and set(spec.form) <= set(spec.sections)
    defs = [dict(d) for d in md.sla["definitions"]]
    defs[3]["duration_minutes"] = 180
    hol = [*md.sla["holidays"], {"date": "2027-03-09", "label": "Ramazan Bayramı 1. gün"}]
    out = apply_changes(md, [Change("set_policy", "sla", "definitions", {"value": defs}),
                             Change("set_policy", "sla", "holidays", {"value": hol}),
                             Change("set_policy", "sla", "warn_pct", {"value": 80})])
    assert out.sla_policy.definition("olay-p1-cozum").duration_minutes == 180 and out.sla_policy.warn_pct == 80
    assert out.sla_policy.schedule("mesai").seconds_between(at(2027, 3, 9, 0), at(2027, 3, 10, 0)) == 0
    assert md.sla_policy.definition("olay-p1-cozum").duration_minutes == 240   # girdi değişmez
    items = section_items("sla", "definitions", md.sla["definitions"])
    assert items[0]["label"] == "Olay P1 yanıt" and "Süre (takvimde geçen) 15 dk" in items[0]["text"]
    # Çakışan tanım dört gözden önce reddedilir
    bad = [*defs, {**defs[0], "id": "kopya"}]
    with pytest.raises(ValueError, match="aynı kayda uyar"):
        apply_changes(md, [Change("set_policy", "sla", "definitions", {"value": bad})])


# ------------------------------------------------------------------------------------------------------- bildirim
def test_sla_and_approval_reminder_drafts():
    x = SlaInfo("a" * 32, "INC0010001", "Ödeme servisi yavaş", "Olay P1 çözüm", 80, "48 dk", "u1", "g1")
    warn = sla_drafts("warning", x)
    assert [(d.audience_kind, d.audience) for d in warn] == [("user", "u1")]
    assert warn[0].title == "İş süresi dolmak üzere: INC0010001 · Olay P1 çözüm (%80)" and "48 dk kaldı" in warn[0].body
    breach = sla_drafts("breached", x)
    assert [(d.audience_kind, d.severity) for d in breach] == [("user", "critical"), ("group", "critical")]
    assert len({d.dedup_key for d in [*warn, *breach]}) == 3
    nobody = sla_drafts("warning", SlaInfo("b" * 32, "INC1", "x", "y", 75, "1 sa", None, None))
    assert [(d.audience_kind, d.audience) for d in nobody] == [("role", "evren_itsm_agent")]
    assert sla_drafts("something", x) == []
    grp = approval_reminder_drafts(ApprovalWait("c" * 32, "CHG0010004", "Çekirdek anahtar", "g9", 9))
    assert (grp[0].audience_kind, grp[0].audience, grp[0].link) == ("group", "g9", "#/onaylar") and "9 saattir" in grp[0].body
    role = approval_reminder_drafts(ApprovalWait("d" * 32, "CHG1", "x", None, 30))
    assert (role[0].audience_kind, role[0].audience) == ("role", "evren_approver")
    for d in [*warn, *breach, *grp]:
        assert safe_link(d.link) == d.link and d.kind in KINDS and len(d.title) <= 200

