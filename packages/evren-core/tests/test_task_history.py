"""Süreç kaydının değişiklik geçmişi (E1.5, F4-04, ADR-0082): sys_audit satırlarından değişiklikler (aynı an ve kişi tek
değişiklik), seçim, durum ve başvuruların adıyla gösterilmesi, görülemeyen CI'ın gizli kalması, not özetinin
denetlenmesi, onaydan sonra onaylananın içeriğinde değişenler. Veriler sentetiktir."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core.metadata import load_metadata
from evren_core.task_history import AuditRow, Lookup, after_approval, digest, history

REPO = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
CHG = "c" * 32
GROUP = "g" * 32
USER = "u" * 32
CI1, CI2 = "1" * 32, "2" * 32
LINE = "a" * 32
SLA = "s" * 32
NOTE = "n" * 32


@pytest.fixture(scope="module")
def model():
    return load_metadata(REPO / "metadata").tasks


def _row(i: int, minutes: int, field: str, old: str | None, new: str | None, *, table: str = "change_request",
         key: str = CHG, user: str = "dev:ayse", reason: str = "update", digest_: str | None = None) -> AuditRow:
    return AuditRow(i, T0 + timedelta(minutes=minutes), table, key, field, old, new, user, reason, i, digest_)


def _lookup(**kw) -> Lookup:
    base = {"names": {GROUP: "Ağ Ekibi", USER: "Ayşe Yılmaz", CI1: "web-01", CI2: "Görülemeyen CI"},
            "approvals": {LINE: "Değişiklik Kurulu"}, "slas": {SLA: "Talep teslimi"}, "journal": {NOTE: digest("Not")}}
    return Lookup(**{**base, **kw})


def test_rows_of_one_transaction_form_one_change_with_names(model):
    rows = [
        _row(1, 0, "short_description", None, "Çekirdek anahtar yükseltmesi", reason="create"),
        _row(2, 0, "state", None, "-5", reason="create"),
        _row(3, 0, "active", None, "true", reason="create"),
        _row(4, 0, "assignment_group", None, GROUP, reason="create"),
        _row(5, 5, "state", "-5", "-4"),
        _row(6, 5, "type", "emergency", "normal"),
        _row(7, 5, "start_date", None, "2026-12-05T20:00:00+00:00"),
        _row(8, 5, "implementation_plan", "Eski plan", "Yeni plan"),
        _row(9, 6, "work_notes", None, None, table="sys_journal_field", key=NOTE, reason="journal",
             digest_=digest("Not")),
    ]
    out = history(model, "change_request", rows, _lookup())
    assert [c["title"] for c in out] == ["Not eklendi", "Durum: Yeni → Değerlendirme", "Kayıt açıldı"]
    created = out[2]
    assert created["user"] == "dev:ayse" and created["at"] == T0.isoformat()
    by = {ln["field"]: ln for ln in created["lines"]}
    assert "active" not in by     # açılışta sistem alanı gösterilmez
    assert by["assignment_group"]["new_display"] == "Ağ Ekibi" and by["state"]["new_display"] == "Yeni"
    upd = {ln["field"]: ln for ln in out[1]["lines"]}
    assert (upd["type"]["old_display"], upd["type"]["new_display"]) == ("Acil", "Normal")
    assert upd["start_date"]["type"] == "datetime" and upd["implementation_plan"]["type"] == "multiline"
    assert upd["implementation_plan"]["label"] == "Uygulama planı"
    note = out[0]["lines"][0]
    assert (note["label"], note["new_display"], note["integrity"]) == ("İş notu", "eklendi", "uyuşuyor")


def test_approval_sla_ci_and_tampered_note(model):
    rows = [
        _row(1, 0, "state", None, "requested", table="sysapproval_approver", key=LINE, reason="approval"),
        _row(2, 0, "state", "-4", "-3"),
        _row(3, 0, "approval", "not requested", "requested"),
        _row(4, 30, "state", "requested", "approved", table="sysapproval_approver", key=LINE, reason="approval",
             user="dev:kurul"),
        _row(5, 30, "approval", "requested", "approved", user="dev:kurul"),
        _row(6, 30, "state", "-3", "-2", user="dev:kurul"),
        _row(7, 40, "stage", None, "in_progress", table="task_sla", key=SLA, reason="sla"),
        _row(8, 41, "has_breached", "false", "true", table="task_sla", key=SLA, reason="sla", user="evren:is-suresi"),
        _row(9, 50, "ci_item", None, CI2, table="task_ci", key="t" * 32, reason="ci"),
        _row(10, 51, "comments", None, None, table="sys_journal_field", key=NOTE, reason="journal",
             digest_=digest("Önceki metin")),
    ]
    out = history(model, "change_request", rows, _lookup())
    titles = [c["title"] for c in out]
    assert titles == ["Not eklendi", "Güncellendi", "İş süresi", "İş süresi", "Onay kararı: onaylandı",
                      "Durum: Değerlendirme → Yetkilendirme"]
    decided = out[4]["lines"]
    assert decided[-1]["label"] == "Onay (Değişiklik Kurulu)" and decided[-1]["new_display"] == "Onaylandı"
    assert [ln["field"] for ln in decided][:2] == ["state", "approval"]    # kayıt alanları önce
    assert out[3]["lines"][0]["new_display"] == "Sürüyor" and out[2]["lines"][0]["new_display"] == "Hedef aşıldı"
    assert out[1]["lines"][0]["new_display"] == "Görülemeyen CI"     # görülemeyen CI'ın adı gizli
    assert out[0]["lines"][0]["integrity"] == "uyuşmuyor"
    # Onay satırının grubu yoksa onaylayıcı rolü
    assert history(model, "change_request", rows[:1], _lookup(approvals={}))[0]["lines"][0]["label"] == \
        "Onay (Onaylayıcı rolü)"
    # Not bulunamazsa
    assert history(model, "change_request", rows[-1:], _lookup(journal={}))[0]["lines"][0]["integrity"] == "bulunamadı"


def test_changed_after_approval_lists_reviewed_content_and_added_cis(model):
    assert "start_date" in model.approval_review("change_request") and model.approval_review("incident") == ()
    rows = [
        _row(1, 0, "start_date", None, "2026-12-05T20:00:00+00:00"),
        _row(2, 10, "approval", "requested", "approved", user="dev:kurul"),
        _row(3, 10, "state", "-3", "-2", user="dev:kurul"),
        _row(4, 20, "work_start", None, "2026-12-05T20:05:00+00:00"),       # gerçekleşen: incelenmez
        _row(5, 25, "assigned_to", None, USER),                             # atama: incelenmez
        _row(6, 30, "start_date", "2026-12-05T20:00:00+00:00", "2026-12-06T02:00:00+00:00"),
        _row(7, 31, "ci_item", None, CI1, table="task_ci", key="t" * 32, reason="ci"),
        _row(8, 40, "start_date", "2026-12-06T02:00:00+00:00", "2026-12-06T03:00:00+00:00", user="dev:veli"),
    ]
    out = after_approval(model, "change_request", rows, "approved")
    assert [(c["field"], c["label"]) for c in out] == [("start_date", "Planlanan başlangıç"),
                                                       ("task_ci", "Etkilenen CI eklendi")]
    assert out[0]["by"] == "dev:veli"       # alan başına son değişiklik
    # Onaydan önce değişen sayılmaz; kayıt onaylı değilse (yeni tur, ret, gerekmiyor) boş
    assert after_approval(model, "change_request", rows[:3], "approved") == []
    assert after_approval(model, "change_request", rows, "requested") == []
    assert after_approval(model, "change_request", rows, "not_required") == []
    # Onay hiç verilmemişse boş; ikinci onaydan sonrası sayılır
    assert after_approval(model, "change_request", rows[:1], "approved") == []
    again = [*rows, _row(9, 50, "approval", "requested", "approved", user="dev:kurul")]
    assert after_approval(model, "change_request", again, "approved") == []
