"""Süreç kayıtlarının veri modeli (E1.1, F4-02, ADR-0077): ServiceNow task deseni — soyağacı, alan kalıtımı, sınıfa göre
durumlar, seçim kalıtımı, öncelik, numara, değer denetimi ve dosya doğrulaması."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from evren_core.metadata import load_metadata
from evren_core.task_model import TaskModelError, load_task_model, validate_task_model

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_seed_model_is_valid_and_follows_servicenow(md):
    assert validate_task_model(md.task_model) == []
    m = md.tasks
    assert [c.name for c in m.concrete()] == ["incident", "problem", "change_request", "sc_request", "sc_req_item", "sc_task"]
    assert m.classes["task"].abstract and m.chain("incident") == ["incident", "task"]
    f = m.fields("incident")
    assert list(f)[:3] == ["number", "short_description", "description"]  # kalıtılan önce
    assert f["caller_id"].table == "incident" and f["assignment_group"].table == "task" and f["assignment_group"].column
    assert f["work_notes"].journal and m.fields("task")["work_notes"].table == "task"
    # Durumlar: ServiceNow'un saklanan değerleri; kapalılar etkin değil
    assert [s.value for s in m.states("change_request")] == [-5, -4, -3, -2, -1, 0, 3, 4]
    assert m.initial_state("change_request") == -5 and m.initial_state("incident") == 1
    assert m.is_active("incident", 6) and not m.is_active("incident", 7) and not m.is_active("incident", 8)
    assert m.states("sc_task") == m.states("task")  # kendi durumu yoksa üst sınıfınki
    assert m.choice_label("incident", "state", 6) == "Çözüldü" and m.choice_label("sc_task", "state", 3) == "Tamamlandı"
    # Seçim kalıtımı: priority task'ta tanımlı, incident'te de geçerli
    assert m.choice_label("incident", "priority", 1) == "Kritik" and m.choice_label("incident", "category", "network") == "Ağ"
    assert m.number("incident", 10001) == "INC0010001" and m.number("sc_task", 7) == "SCTASK0000007"
    assert (m.priority(1, 1), m.priority(1, 3), m.priority(2, 2), m.priority(3, 3)) == (1, 3, 3, 5)
    assert m.priority("x", 1) is None


def test_coerce_checks_fields_types_choices_and_mandatory(md):
    m = md.tasks
    out = m.coerce("incident", {"short_description": "  Yavaş  ", "impact": "1", "category": "software",
                                "due_date": "2026-12-10T10:00:00+03:00", "cmdb_ci": "a" * 32, "description": ""},
                   creating=True)
    assert out["short_description"] == "Yavaş" and out["impact"] == 1 and out["description"] is None
    assert out["due_date"].utcoffset().total_seconds() == 3 * 3600
    with pytest.raises(TaskModelError) as exc:
        m.coerce("incident", {"short_description": "x" * 161, "parola": 1, "state": 99, "priority": 1, "impact": 7,
                              "category": "kahve", "work_notes": "not", "cmdb_ci": "ABC", "due_date": "2026-12-10",
                              "known_error": True}, creating=True)
    errs = " | ".join(exc.value.errors)
    for frag in ("short_description: en çok 160", "parola: bu sınıfta böyle bir alan yok", "state: bu sınıfın durumları",
                 "priority: salt okunur", "impact: izin verilen", "category: izin verilen", "work_notes: günlük alanı",
                 "cmdb_ci: sys_id", "due_date: saat dilimli", "known_error: bu sınıfta"):
        assert frag in errs, frag
    with pytest.raises(TaskModelError) as missing:
        m.coerce("change_request", {"type": "normal"}, creating=True)
    assert missing.value.errors == ["short_description: zorunlu (Kısa açıklama)"]
    assert m.coerce("change_request", {"type": "normal"}, creating=False) == {"type": "normal"}
    for bad in ("task", "cmdb_ci"):
        with pytest.raises(TaskModelError):
            m.coerce(bad, {"short_description": "x"}, creating=True)
    with pytest.raises(TaskModelError) as boolean:
        m.coerce("problem", {"short_description": "x", "known_error": "evet"}, creating=True)
    assert "known_error: evet/hayır" in boolean.value.errors[0]


@pytest.mark.parametrize(("mutate", "fragment"), [
    (lambda d: d["classes"].append({"name": "incident", "extends": "task", "prefix": "INX"}), "iki kez tanımlı"),
    (lambda d: d["classes"][1].update(prefix="CHG"), "öneki iki sınıfta"),
    (lambda d: d["classes"][1].update(extends="yok"), "üst sınıf 'yok'"),
    (lambda d: d["classes"][1].update(extends=None), "tek kök sınıf"),
    (lambda d: d["classes"][1].update(prefix="inc"), "önek 2–8 büyük harf"),
    (lambda d: d["classes"][1]["fields"].append({"name": "x", "type": "blob"}), "tip"),
    (lambda d: d["classes"][1]["fields"].append({"name": "y", "type": "reference", "reference": "sys_password"}),
     "başvurulan tablo"),
    (lambda d: d["classes"][1]["fields"].append({"name": "z", "type": "string", "storage": "column"}), "sütun olabilir"),
    (lambda d: d["classes"][1]["states"].append({"value": 6, "label": "Tekrar"}), "durum değeri iki kez"),
    (lambda d: [s.update(inactive=False) for s in d["classes"][1]["states"]], "kapalı (inactive)"),
    (lambda d: d["classes"][1]["fields"].append({"name": "renk", "type": "string", "choice": True}), "seçim listesi"),
    (lambda d: d["priority_matrix"].pop("2-2"), "priority_matrix '2-2'"),
    (lambda d: d.update(gizli=1), "bilinmeyen anahtar"),
])
def test_validator_rejects_bad_model(md, mutate, fragment):
    doc = copy.deepcopy(md.task_model)
    mutate(doc)
    errs = validate_task_model(doc)
    assert any(fragment in e for e in errs), errs


def test_empty_model_is_harmless():
    m = load_task_model(None)
    assert m.concrete() == [] and validate_task_model(None) == []


# ------------------------------------------------------------------------------------------------ E1.2 süreç uygulaması
NOW = __import__("datetime").datetime(2026, 12, 2, 9, 0, tzinfo=__import__("datetime").UTC)


def _labels(moves):
    return [m.state.label_tr for m in moves]


def test_forms_and_transitions_follow_servicenow(md):
    m = md.tasks
    assert [s.title for s in m.form("incident")] == ["Bildirim", "Açıklama", "Durum ve atama", "İlişkili kayıtlar", "Çözüm"]
    assert [s.title for s in m.form("sc_task")] == ["Görev", "Durum ve atama", "Kapanış"]
    # Olay: çözülen yeniden açılır (Üzerinde çalışılıyor), kapanan açılamaz
    assert _labels(m.moves("incident", 1)) == ["Üzerinde çalışılıyor", "Beklemede", "Çözüldü", "İptal edildi"]
    assert [(x.state.value, x.reopen) for x in m.moves("incident", 6)] == [(2, True), (7, False)]
    assert m.moves("incident", 7) == [] and m.moves("incident", 8) == []
    # Değişiklik: türe göre; acil Değerlendirme'yi atlar, standart önceden onaylı; Yetkilendirme → Planlandı onaylı
    assert _labels(m.moves("change_request", -5, {"type": "normal"})) == ["Değerlendirme", "İptal edildi"]
    assert _labels(m.moves("change_request", -5, {"type": "emergency"})) == ["Yetkilendirme", "İptal edildi"]
    assert _labels(m.moves("change_request", -5, {"type": "standard"})) == ["Planlandı", "İptal edildi"]
    auth = {x.state.value: x for x in m.moves("change_request", -3, {"type": "normal"})}
    assert auth[-2].approval and not auth[-5].approval and 4 in auth
    assert _labels(m.moves("change_request", 0, {})) == ["Kapandı"]  # Gözden geçirmede iptal yok
    # Problem: kapanan yeniden analize alınır
    assert [(x.state.value, x.reopen) for x in m.moves("problem", 107)] == [(103, True)]
    # Katalog görevi: açık durumlar arasında serbest, kapalıdan çıkış yok
    assert _labels(m.moves("sc_task", 1)) == ["Beklemede", "Üzerinde çalışılıyor", "Tamamlandı", "Tamamlanmadan kapandı",
                                              "Atlandı"]
    assert m.moves("sc_task", 3) == []
    assert [f.name for f in m.required("incident", 6)] == ["close_code", "close_notes"]
    # E1.3: Yetkilendirme onay ister; onaylı geçiş Planlandı'ya, ret Yeni'ye
    spec = m.state("change_request", -3).approval
    assert (spec.policy, spec.on_reject) == ("change_risk", -5)
    assert m.approval_move("change_request", -3).state.value == -2 and m.approval_move("incident", 2) is None


def test_plan_create_allows_initial_and_directly_reachable_states(md):
    m = md.tasks
    assert m.plan_create("incident", {"short_description": "x"}, actor="ayse", now=NOW) == {"state": 1, "active": True}
    first_call = m.plan_create("incident", {"state": 6, "close_code": "Solution provided", "close_notes": "ok"},
                               actor="ayse", now=NOW)
    assert first_call == {"state": 6, "active": True, "resolved_at": NOW, "resolved_by": "ayse"}
    assert m.plan_create("sc_task", {"state": 3}, actor="ayse", now=NOW) == {"state": 3, "active": False,
                                                                           "closed_at": NOW, "closed_by": "ayse"}
    assert m.plan_create("change_request", {"type": "standard", "state": -2}, actor="a", now=NOW)["state"] == -2
    for cls, vals, frag in [("incident", {"state": 7, "close_code": "Duplicate", "close_notes": "x"}, "'Kapandı' durumunda"),
                            ("incident", {"state": 6}, "close_code: 'Çözüldü' durumu için zorunlu"),
                            ("change_request", {"type": "normal", "state": -2}, "açılamaz"),
                            ("change_request", {"type": "emergency", "state": -2}, "açılamaz")]:
        with pytest.raises(TaskModelError) as exc:
            m.plan_create(cls, vals, actor="a", now=NOW)
        assert any(frag in e for e in exc.value.errors), exc.value.errors


def test_plan_update_stamps_reopen_priority_and_guards(md):
    from evren_core.task_model import ApprovalRequired, ClosedRecord
    m = md.tasks
    cur = {"state": 2, "active": True, "impact": 3, "urgency": 3, "priority": 5, "short_description": "x"}
    out, move = m.plan_update("incident", cur, {"impact": 1, "urgency": 1}, actor="a", now=NOW)
    assert out == {"impact": 1, "urgency": 1, "priority": 1} and move is None
    with pytest.raises(TaskModelError) as missing:
        m.plan_update("incident", cur, {"state": 6}, actor="a", now=NOW)
    assert missing.value.errors == ["close_code: 'Çözüldü' durumu için zorunlu (Çözüm kodu)",
                                    "close_notes: 'Çözüldü' durumu için zorunlu (Kapanış notu)"]
    out, move = m.plan_update("incident", cur, {"state": 6, "close_code": "Solution provided", "close_notes": "ok"},
                              actor="a", now=NOW)
    assert move.state.value == 6 and out["resolved_at"] == NOW and out["resolved_by"] == "a" and "closed_at" not in out
    resolved = {**cur, **out}
    # Çözülmüş kayıtta zorunlu not boşaltılamaz
    with pytest.raises(TaskModelError):
        m.plan_update("incident", resolved, {"close_notes": None}, actor="a", now=NOW)
    out, move = m.plan_update("incident", resolved, {"state": 2}, actor="b", now=NOW)
    assert move.reopen and out == {"state": 2, "resolved_at": None, "resolved_by": None, "reopen_count": 1}
    out, _ = m.plan_update("incident", resolved, {"state": 7}, actor="b", now=NOW)
    assert out == {"state": 7, "active": False, "closed_at": NOW, "closed_by": "b"}
    closed = {**resolved, **out}
    with pytest.raises(ClosedRecord):
        m.plan_update("incident", closed, {"short_description": "y"}, actor="b", now=NOW)
    with pytest.raises(TaskModelError) as nope:
        m.plan_update("incident", closed, {"state": 2}, actor="b", now=NOW)
    assert "geçişine izin yok (izinli: yok)" in nope.value.errors[0]
    with pytest.raises(TaskModelError) as hold:
        m.plan_update("incident", cur, {"state": 3}, actor="b", now=NOW)
    assert "hold_reason" in hold.value.errors[0]
    with pytest.raises(TaskModelError) as mand:
        m.plan_update("incident", cur, {"short_description": None}, actor="b", now=NOW)
    assert mand.value.errors == ["short_description: zorunlu (Kısa açıklama)"]
    with pytest.raises(TaskModelError) as same:
        m.plan_update("incident", cur, {"impact": 3}, actor="b", now=NOW)
    assert same.value.errors == ["değişiklik yok"]
    chg = {"state": -3, "active": True, "type": "normal", "short_description": "x"}
    with pytest.raises(ApprovalRequired):
        m.plan_update("change_request", chg, {"state": -2}, actor="b", now=NOW)
    out, move = m.plan_update("change_request", chg, {"state": -2}, actor="b", now=NOW, approved=True)
    assert move.approval and out == {"state": -2}
    # Kapanan problem yeniden analizde açılır: kapanış ve çözülme bilgisi temizlenir
    prb = {"state": 107, "active": False, "closed_at": NOW, "closed_by": "a", "resolved_at": NOW, "resolved_by": "a",
           "resolution_code": "fix_applied", "short_description": "x"}
    out, move = m.plan_update("problem", prb, {"state": 103}, actor="c", now=NOW)
    assert move.reopen and out == {"state": 103, "resolved_at": None, "resolved_by": None, "active": True,
                                   "closed_at": None, "closed_by": None}


@pytest.mark.parametrize(("mutate", "fragment"), [
    (lambda d: d["classes"][1]["transitions"].append({"from": [1], "to": [2], "sonra": 1}), "bilinmeyen anahtar"),
    (lambda d: d["classes"][1]["transitions"].append({"from": [1], "to": [99]}), "tanımsız durum 99"),
    (lambda d: d["classes"][1]["transitions"].append({"from": [7], "to": [2]}), "yalnız yeniden açma"),
    (lambda d: d["classes"][1]["transitions"].append({"from": [6], "to": [8], "reopen": True}), "açık bir duruma"),
    (lambda d: d["classes"][1]["transitions"].append({"from": [1], "to": [2], "when": {"subcategory": ["x"]}}),
     "seçim listeli"),
    (lambda d: d["classes"][1]["transitions"].append({"from": [1], "to": [2], "when": {"category": ["kahve"]}}),
     "izin verilmeyen değer"),
    (lambda d: d["classes"][1]["form"][0]["fields"].append("yok_alan"), "formdaki 'yok_alan'"),
    (lambda d: d["classes"][1]["form"][0]["fields"].append("work_notes"), "günlük alanı olmaz"),
    (lambda d: d["classes"][1]["form"][0]["fields"].append("cmdb_ci"), "formda iki kez"),
    (lambda d: d["classes"][1]["form"][4]["fields"].remove("close_code"), "zorunlu 'close_code' alanı formda"),
    (lambda d: d["classes"][1]["form"].append({"title": "", "fields": []}), "başlığı ve alanları"),
    (lambda d: d["classes"][1]["form"].append({"title": "Durum", "risk ve atama": None, "fields": ["state"]}),
     "virgüllü başlığı tırnak"),
    (lambda d: d["classes"][1]["states"][3].update(requires=["resolved_at"]), "yazılabilir bir alan"),
    (lambda d: d["classes"][1]["states"][3].update(stamp=["close_notes"]), "salt okunur zaman ya da metin"),
    # E1.3: onay tanımı
    (lambda d: d["classes"][1]["states"][1].update(approval={"policy": "kahin", "on_reject": 1}), "onay tanımı"),
    (lambda d: d["classes"][1]["states"][1].update(approval={"policy": "change_risk", "on_reject": 1}),
     "onaylı (approval) geçiş yok"),
    (lambda d: d["classes"][3]["states"][2].update(approval={"policy": "change_risk", "on_reject": 0}),
     "reddedilince dönülecek durum"),
    (lambda d: d["classes"][1]["states"][4].update(approval={"policy": "change_risk", "on_reject": 2}),
     "kapalı 'Kapandı' durumunda onay"),
    # E1.5: onaylananın içeriği (review) kaydın alanı olmalı; günlük, durum ve onay alanı olamaz
    (lambda d: d["classes"][3]["states"][2]["approval"].update(review=["yok_alan"]), "incelenen alan 'yok_alan'"),
    (lambda d: d["classes"][3]["states"][2]["approval"].update(review=["work_notes"]), "incelenen alan 'work_notes'"),
    (lambda d: d["classes"][3]["states"][2]["approval"].update(review=["approval"]), "incelenen alan 'approval'"),
    (lambda d: d["classes"][3]["states"][2]["approval"].update(review="start_date"), "onay tanımı"),
    (lambda d: d["classes"][3]["states"][2]["approval"].update(betik="x"), "onay tanımı"),
])
def test_validator_rejects_bad_process(md, mutate, fragment):
    doc = copy.deepcopy(md.task_model)
    assert doc["classes"][1]["name"] == "incident"
    mutate(doc)
    errs = validate_task_model(doc)
    assert any(fragment in e for e in errs), errs


def test_class_without_form_or_transitions_falls_back_safely():
    doc = {"classes": [
        {"name": "task", "extends": None, "abstract": True, "prefix": "TASK",
         "fields": [{"name": "number", "type": "string", "storage": "column", "read_only": True},
                    {"name": "short_description", "type": "string", "storage": "column", "mandatory": True},
                    {"name": "state", "type": "integer", "storage": "column"},
                    {"name": "work_notes", "type": "journal", "journal": True}],
         "states": [{"value": 1, "label_tr": "Açık"}, {"value": 2, "label_tr": "Sürüyor"},
                    {"value": 3, "label_tr": "Bitti", "inactive": True}]},
        {"name": "hr_case", "extends": "task", "prefix": "HRC"}],
        "priority_matrix": {f"{i}-{u}": 3 for i in (1, 2, 3) for u in (1, 2, 3)}}
    assert validate_task_model(doc) == []
    m = load_task_model(doc)
    assert [(s.title, s.fields) for s in m.form("hr_case")] == [("Alanlar", ("short_description", "state"))]
    assert _labels(m.moves("hr_case", 1)) == ["Sürüyor", "Bitti"] and m.moves("hr_case", 3) == []
