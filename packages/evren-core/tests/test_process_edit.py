"""Süreç tanımının değişiklik setiyle düzenlenmesi (E1.4b, F4-06, ADR-0081): set_process işlemi — durum kuralları
(zorunlu alanlar, iş süresi etkisi), geçişler, form; kalıtılan bölümün sınıfa özgü kopyası, üst sınıfa dönüş, tersi
(geri alma), değişiklik dosyası, tehlikeli değişikliklerin reddi (mahsur durum, onay akışını bozan geçiş, formdan
çıkan zorunlu alan, durum ekleme/kaldırma, ilk durumun süreyi bitirmesi) ve biçim denetimi."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from evren_core.changeset import (
    OPERATIONS,
    Change,
    ChangeError,
    apply_changes,
    describe,
    inverse_changes,
    parse_changes,
    render_change_file,
    rule_target,
)
from evren_core.metadata import load_metadata

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(ROOT / "metadata")


def _states(md, cls):
    return [{"value": s.value, "requires": list(s.requires), "sla": s.sla} for s in md.tasks.states(cls)]


def _transitions(md, cls):
    owner = md.tasks.owner(cls, "transitions")
    entry = next(c for c in md.task_model["classes"] if c["name"] == owner)
    return copy.deepcopy(entry["transitions"])


def _form(md, cls):
    return [{"title": s.title, "fields": list(s.fields)} for s in md.tasks.form(cls)]


def _apply(md, cls, element, value):
    return apply_changes(md, [Change("set_process", cls, element, {"value": value})])


def test_state_rules_change_and_invert(md):
    st = _states(md, "incident")
    st[1]["requires"] = ["assignment_group"]          # Üzerinde çalışılıyor: atama grubu zorunlu
    st[5]["sla"] = None                                 # İptal: iş süresine etkisi kalkar
    c = Change("set_process", "incident", "states", {"value": st})
    out = apply_changes(md, [c])
    assert out.tasks.state("incident", 2).requires == ("assignment_group",)
    assert out.sla_policy.tables["incident"].cancel == ()
    # Ad, kapalılık, damga korunur
    assert out.tasks.state("incident", 6).stamp == ("resolved_at", "resolved_by") and out.tasks.state("incident", 7).inactive
    back = inverse_changes(md, [c])
    assert back is not None and apply_changes(out, back).tasks.states("incident") == md.tasks.states("incident")
    assert md.tasks.state("incident", 2).requires == ()   # girdi değişmez
    assert rule_target(c) == ("process", "incident", "states") and "set_process" in OPERATIONS
    assert describe(c).startswith("incident süreci: Durum kuralları → 1: zorunlu yok; 2: zorunlu assignment_group")


def test_inherited_section_becomes_class_specific_and_can_return(md):
    assert md.tasks.owner("sc_req_item", "states") == "task"
    st = _states(md, "sc_req_item")
    st[0]["sla"] = "pause"                               # Bekliyor'da saat dursun yalnız talep kaleminde
    out = _apply(md, "sc_req_item", "states", st)
    assert out.tasks.owner("sc_req_item", "states") == "sc_req_item"
    assert out.sla_policy.tables["sc_req_item"].pause == (-5,) and out.sla_policy.tables["sc_task"].pause == ()
    back = inverse_changes(md, [Change("set_process", "sc_req_item", "states", {"value": st})])
    assert back == [Change("set_process", "sc_req_item", "states", {"remove": True})]
    again = apply_changes(out, back)
    assert again.tasks.owner("sc_req_item", "states") == "task"


def test_transitions_change_and_invert(md):
    tr = _transitions(md, "incident")
    tr.append({"from": [2], "to": [1]})                  # Üzerinde çalışılıyor → Yeni (geri gönder)
    out = _apply(md, "incident", "transitions", tr)
    assert [m.state.value for m in out.tasks.moves("incident", 2)] == [1, 3, 6, 8]
    back = inverse_changes(md, [Change("set_process", "incident", "transitions", {"value": tr})])
    assert apply_changes(out, back).tasks.transitions("incident") == md.tasks.transitions("incident")


def test_form_change_and_change_file_roundtrip(md):
    form = _form(md, "incident")
    form[0]["fields"] = list(reversed(form[0]["fields"]))
    form.append({"title": "Ek", "fields": ["due_date"]})
    c = Change("set_process", "incident", "form", {"value": form})
    out = apply_changes(md, [c])
    assert [s.title for s in out.tasks.form("incident")][-1] == "Ek"
    text = render_change_file({"id": "x" * 32, "name": "Olay formu"}, [c])
    import yaml
    again = parse_changes(yaml.safe_load(text)["changes"])
    assert again == [c] and "incident süreci: Form → 6 bölüm" in text


@pytest.mark.parametrize(("element", "mutate", "message"), [
    # Mahsur durum: açık durumdan hiç geçiş kalmaz
    ("transitions", lambda v: [t for t in v if t["from"] != [0]], "mahsur kalır"),   # Gözden geçirme → Kapandı kalkar
    # Onay akışı: Yetkilendirme'den onaylı geçiş kalkar
    ("transitions", lambda v: [t for t in v if not t.get("approval")], "onaylı (approval) geçiş yok"),
    # Ret dönüşü: Yetkilendirme → Yeni yolu kalkar
    ("transitions", lambda v: [{**t, "from": [-4]} if t["from"] == [-4, -3] else t for t in v], "reddedilince"),
    # Kapalı durumdan yeniden açma dışı geçiş
    ("transitions", lambda v: [*v, {"from": [3], "to": [-5]}], "yalnız yeniden açma"),
    # Tanımsız durum
    ("transitions", lambda v: [*v, {"from": [-5], "to": [99]}], "tanımsız durum"),
])
def test_dangerous_transition_changes_are_rejected(md, element, mutate, message):
    cls = "change_request"
    with pytest.raises(ChangeError) as e:
        _apply(md, cls, element, mutate(_transitions(md, cls)))
    assert any(message in x for x in e.value.errors), e.value.errors


def test_dangerous_state_and_form_changes_are_rejected(md):
    st = _states(md, "incident")
    with pytest.raises(ChangeError, match="eklenemez ya da kaldırılamaz"):
        _apply(md, "incident", "states", st[:-1])
    with pytest.raises(ChangeError, match="eklenemez ya da kaldırılamaz"):
        _apply(md, "incident", "states", [*st, {"value": 9, "requires": [], "sla": None}])
    bad = copy.deepcopy(st)
    bad[0]["sla"] = "stop"
    with pytest.raises(ChangeError, match="ilk durum"):
        _apply(md, "incident", "states", bad)
    bad = copy.deepcopy(st)
    bad[1]["requires"] = ["work_notes"]
    with pytest.raises(ChangeError, match="yazılabilir bir alan"):
        _apply(md, "incident", "states", bad)
    bad = copy.deepcopy(st)
    bad[1]["requires"] = ["rfc", "u_yok"]
    with pytest.raises(ChangeError):
        _apply(md, "incident", "states", bad)
    form = _form(md, "incident")
    # Zorunlu alan (kısa açıklama) ve durumun istediği alan (çözüm kodu) formdan çıkarılamaz
    no_short = [{**s, "fields": [f for f in s["fields"] if f != "short_description"]} for s in form]
    with pytest.raises(ChangeError, match="zorunlu 'short_description' alanı formda olmalı"):
        _apply(md, "incident", "form", no_short)
    no_code = [s for s in form if s["title"] != "Çözüm"]
    with pytest.raises(ChangeError, match="close_code"):
        _apply(md, "incident", "form", no_code)
    dup = [*form, {"title": "Tekrar", "fields": ["category"]}]
    with pytest.raises(ChangeError, match="iki kez"):
        _apply(md, "incident", "form", dup)
    # Çözüm süresi tanımı olan sınıfta tamamlayan durum kalmazsa iş süresi politikası reddeder
    no_stop = [{**s, "sla": None if s["sla"] == "stop" else s["sla"]} for s in st]
    with pytest.raises(ChangeError, match="tamamlayan durum yok"):
        _apply(md, "incident", "states", no_stop)


@pytest.mark.parametrize(("cls", "element", "payload", "message"), [
    ("task", "form", {"value": [{"title": "A", "fields": ["state"]}]}, "düzenlenebilen bir kayıt türü değil"),
    ("cmdb_ci", "form", {"value": []}, "düzenlenebilen bir kayıt türü değil"),
    ("incident", "sla", {"value": []}, "süreç bölümü"),
    ("incident", "form", {"value": [], "remove": True}, "ya yeni değer"),
    ("incident", "form", {"value": [{"title": "", "fields": ["state"]}]}, "başlık"),
    ("incident", "transitions", {"value": [{"from": [1], "to": ["2"]}]}, "tam sayı"),
    ("incident", "transitions", {"value": [{"from": [1], "to": [2], "script": "x"}]}, "yalnız from"),
    ("incident", "states", {"value": [{"value": 1, "requires": [], "sla": "always"}]}, "durum kuralı"),
    ("sc_req_item", "states", {"remove": True}, "zaten üst sınıftan"),
    ("incident", "transitions", {"remove": True}, "tanımsız durum"),
])
def test_payload_shape_and_inheritance_errors(md, cls, element, payload, message):
    with pytest.raises(ChangeError) as e:
        apply_changes(md, [Change("set_process", cls, element, payload)])
    assert any(message in x for x in e.value.errors), e.value.errors
