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
