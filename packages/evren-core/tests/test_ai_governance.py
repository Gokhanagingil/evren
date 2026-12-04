"""Yapay zekâ yönetişimi (Z1.5, F3-05, ADR-0070): kapı, doğrulayıcı, risk düzeyi, ISO/IEC 42001 eşlemesi, panel
düzenlemesi ve YZ-01 kontrolü."""
from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import pytest

from evren_core import controls as ctl
from evren_core.ai_governance import (
    ISO42001,
    USES,
    gate,
    iso_status,
    load_ai_governance,
    risk_level,
    status_of,
    validate_ai_governance,
)
from evren_core.changeset import Change, ChangeError, apply_changes
from evren_core.metadata import load_metadata
from evren_core.policy_edit import POLICIES, section_items

REPO = Path(__file__).resolve().parents[3]
TODAY = date(2026, 12, 1)


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _doc(md, **changes):
    d = copy.deepcopy(md.ai_governance)
    for k, v in changes.items():
        d[k] = v
    return d


def test_seed_policy_is_valid_and_only_built_use_is_open(md):
    assert validate_ai_governance(md.ai_governance) == []
    pol = md.ai_policy
    assert [u for u, s in pol.uses.items() if s["state"] != "disabled"] == [
        "kurum-asistani", "eslesme-aciklama", "anomali-aciklama", "dogal-dil-sorgu", "operasyon-yardimcisi"]
    assert all(USES[u]["plan"] is None for u in USES)  # Z1.10: katalogdaki bütün yetenekler yapıldı
    st = status_of(pol, "kurum-asistani", TODAY)
    assert st["usable"] and st["assessment"]["inherent"] == "medium" and st["assessment"]["residual"] == "low"
    assert st["assessment"]["days_left"] == 182


@pytest.mark.parametrize(("likelihood", "severity", "level"), [(1, 1, "low"), (1, 2, "low"), (1, 3, "medium"),
                                                                (2, 2, "medium"), (2, 3, "high"), (3, 3, "high")])
def test_risk_level(likelihood, severity, level):
    assert risk_level(likelihood, severity) == level


def test_gate_accepts_approved_model_and_rejects_every_failure(md):
    pol = md.ai_policy
    ok = gate(pol, "kurum-asistani", model="Kurum-LLM 2026-10", today=TODAY)
    assert ok.allowed and ok.model_id == "kurum-llm" and ok.message == "Kullanıma açık."
    assert gate(pol, "kurum-asistani", model="baska-model", today=TODAY).codes == ("model_onayli_degil",)
    assert gate(pol, "kurum-asistani", model=None, today=TODAY).codes == ("model_yok",)
    assert gate(pol, "kurum-asistani", today=TODAY, with_model=False).allowed  # MCP okuması: model bilinmez
    expired = gate(pol, "kurum-asistani", model="kurum-llm", today=date(2027, 6, 2))
    assert expired.codes == ("degerlendirme_suresi_doldu",) and "01.06.2027" in expired.message
    doc = _doc(md)
    doc["uses"]["operasyon-yardimcisi"]["state"] = "disabled"
    doc["assessments"] = [a for a in doc["assessments"] if a["use"] != "operasyon-yardimcisi"]
    off = gate(load_ai_governance(doc), "operasyon-yardimcisi", today=TODAY, with_model=False)
    assert off.codes == ("kullanim_kapali", "degerlendirme_yok")
    assert gate(pol, "olmayan", today=TODAY).codes == ("kullanim_yok",)
    # Kalan risk eşiği ve veri hassasiyeti
    doc = _doc(md, max_residual="low")
    doc["assessments"][0]["residual_likelihood"] = 2
    assert gate(load_ai_governance(doc), "kurum-asistani", model="kurum-llm", today=TODAY).codes == ("kalan_risk_yuksek",)
    doc = _doc(md)
    doc["uses"]["kurum-asistani"]["data_sensitivity"] = "restricted"
    d = gate(load_ai_governance(doc), "kurum-asistani", model="kurum-llm", today=TODAY)
    assert d.codes == ("veri_hassasiyeti",) and "kısıtlı" in d.message
    assert pol.use_for_kind("ci_update") == "kurum-asistani" and pol.use_for_kind("baska") is None


def test_validator_rejects_opening_a_use_that_is_not_built_yet(md, monkeypatch):
    monkeypatch.setitem(USES, "gelecek-yetenek", {"label": "Gelecek", "purpose": "Henüz yapılmadı.", "kinds": (),
                                                  "mcp": False, "plan": "F9-99"})
    doc = copy.deepcopy(md.ai_governance)
    doc["uses"]["gelecek-yetenek"] = {"state": "pilot"}
    assert any("henüz yok" in e for e in validate_ai_governance(doc))


@pytest.mark.parametrize(("mutate", "fragment"), [
    (lambda d: d.update(max_residual="çok"), "max_residual"),
    (lambda d: d.update(decision_days=0), "decision_days"),
    (lambda d: d["uses"].update({"yeni-yetenek": {"state": "disabled"}}), "katalogda olmayan"),
    (lambda d: d["models"].append({"id": "kurum-llm-2", "label": "İkinci", "match": "kurum-llm-v2",
                                   "deployment": "on_prem", "max_sensitivity": "internal"}), "çakışıyor"),
    (lambda d: d["models"][0].update(deployment="uzay"), "deployment"),
    (lambda d: d["models"][0].update(supplier="TED 12;"), "tedarikçi kodu"),
    (lambda d: d["assessments"][0].update(next_review="2026-11-01"), "sonra olmalı"),
    (lambda d: d["assessments"][0].update(next_review="2029-12-01"), "iki yılda"),
    (lambda d: d["assessments"][0].update(likelihood=4), "1–3"),
    (lambda d: d["assessments"][0].update(residual_severity=3, residual_likelihood=3), "önlemlerden önceki"),
    (lambda d: d["assessments"][0].update(mitigations="az"), "önlemler yazılmalı"),
    (lambda d: d["assessments"].append(dict(d["assessments"][0])), "ikinci değerlendirme"),
    (lambda d: d.update(gizli=1), "bilinmeyen anahtar"),
])
def test_validator_rejects_bad_policy(md, mutate, fragment):
    doc = copy.deepcopy(md.ai_governance)
    mutate(doc)
    errs = validate_ai_governance(doc)
    assert any(fragment in e for e in errs), errs


def test_iso_mapping_is_own_words_and_reports_gaps(md):
    ids = [i["control"] for i in ISO42001]
    assert len(ids) == len(set(ids)) and all(i.startswith("A.") for i in ids)
    assert {"A.5.2", "A.6.2.8", "A.9.4", "A.10.3"} <= set(ids)
    ok = {i["control"]: i["status"] for i in iso_status(md.ai_policy, TODAY)}
    assert ok["A.5.2"] == "ok" and ok["A.2.2"] == "external" and ok["A.10.3"] == "external"
    late = {i["control"]: i["status"] for i in iso_status(md.ai_policy, date(2027, 7, 1))}
    assert late["A.5.2"] == "gap"  # açık kullanımın değerlendirmesi süresi geçti


def test_panel_edit_and_yz01_follow_policy(md):
    spec = POLICIES["ai_governance"]
    use_fields = [f["path"] for f in spec.form["uses"]["fields"]]
    assert use_fields == [[u, k] for u in ("kurum-asistani", "eslesme-aciklama", "anomali-aciklama", "dogal-dil-sorgu",
                                           "operasyon-yardimcisi")
                          for k in ("state", "data_sensitivity", "require_model", "grc_system")]  # yalnız var olanlar
    rows = [dict(a) for a in md.ai_governance["assessments"]]
    rows[0]["next_review"] = "2026-11-30"  # bugünden önce: geçersiz
    rows[0]["assessed_on"] = "2026-06-01"
    out = apply_changes(md, [Change("set_policy", "ai_governance", "assessments", {"value": rows})])
    r = ctl.evaluate_builtin(None, out, "YZ-01")
    assert (r.status, r.exceptions, r.sample_size) == ("fail", 1, 5)  # açık beş kullanımdan biri geçersiz
    assert r.evidence[0]["sys_id"] == "kurum-asistani" and "30.11.2026" in r.evidence[0]["reason"]
    assert ctl.evaluate_builtin(None, md, "YZ-01").status == "pass"
    off = apply_changes(md, [Change("set_policy", "ai_governance", "uses", {"value": {
        **md.ai_governance["uses"], "kurum-asistani": {"state": "disabled", "data_sensitivity": "internal",
                                                       "require_model": True},
        "eslesme-aciklama": {"state": "disabled"}, "anomali-aciklama": {"state": "disabled"},
        "dogal-dil-sorgu": {"state": "disabled"}, "operasyon-yardimcisi": {"state": "disabled"}}})])
    assert ctl.evaluate_builtin(None, off, "YZ-01").status == "not_applicable"
    item = section_items("ai_governance", "assessments", md.ai_governance["assessments"])[0]
    assert item["label"] == USES["kurum-asistani"]["label"] and "Olasılık (önlemlerden önce) 2 · Orta" in item["text"]
    with pytest.raises(ChangeError) as exc:
        apply_changes(md, [Change("set_policy", "ai_governance", "max_residual", {"value": "çok"})])
    assert any("max_residual" in e for e in exc.value.errors)
    assert list(ctl.CATALOG)[-3:] == ["YZ-01", "YZ-02", "LIS-01"]


# ------------------------------------------------------------------ G1 (ADR-0107): GRC'deki yapay zekâ sistemi kaydı

def _grc(**over):
    from evren_core.ai_governance import GrcAiRecord
    base = {"code": "YZS-0003", "name": "Evren kurum asistanı", "lifecycle": "production", "risk_class": "limited",
            "review_date": date(2027, 6, 1), "last_evaluated_on": date(2026, 12, 1), "human_oversight": True}
    base.update(over)
    return GrcAiRecord(**base)


def _linked(md, **uses_over):
    d = copy.deepcopy(md.ai_governance)
    d["uses"]["kurum-asistani"] = {**d["uses"]["kurum-asistani"], "grc_system": "YZS-0003", **uses_over}
    assert validate_ai_governance(d) == []
    return load_ai_governance(d)


@pytest.mark.parametrize(("record", "code"), [
    ({"risk_class": "prohibited"}, "grc_yasakli"),
    ({"risk_class": "unassessed"}, "grc_siniflandirilmadi"),
    ({"risk_class": "bilinmeyen"}, "grc_siniflandirilmadi"),
    ({"lifecycle": "idea"}, "grc_yasam_dongusu"),
    ({"lifecycle": "retired"}, "grc_yasam_dongusu"),
    ({"review_date": date(2026, 11, 30)}, "grc_gozden_gecirme"),
    ({"risk_class": "high", "human_oversight": False}, "grc_insan_gozetimi"),
])
def test_gate_follows_grc_record_for_linked_use(md, record, code):
    from dataclasses import replace
    pol = replace(_linked(md), grc={"YZS-0003": _grc(**record)})
    d = gate(pol, "kurum-asistani", model="kurum-llm", today=TODAY)
    assert not d.allowed and code in d.codes and d.source == "grc"
    assert "GRC" in d.message


def test_grc_record_replaces_local_assessment_and_fallback_is_explicit(md):
    from dataclasses import replace
    pol = _linked(md)
    # GRC kaydı geçerliyse yerel değerlendirmenin süresi geçmiş olsa da kapı açıktır (değerlendirmenin sahibi GRC)
    expired = replace(pol, assessments={**pol.assessments, "kurum-asistani": replace(
        pol.assessments["kurum-asistani"], next_review=date(2026, 1, 1))})
    ok = gate(replace(expired, grc={"YZS-0003": _grc(risk_class="high")}), "kurum-asistani", model="kurum-llm",
              today=TODAY)
    assert ok.allowed and ok.source == "grc"
    # Kayıt GRC'de yoksa kapanır
    missing = gate(replace(pol, grc={}), "kurum-asistani", model="kurum-llm", today=TODAY)
    assert not missing.allowed and missing.codes == ("grc_kayit_yok",)
    # Yansıma yoksa yerel değerlendirmeye düşülür ve bu söylenir; yerel değerlendirme de geçersizse kapanır
    fb = gate(pol, "kurum-asistani", model="kurum-llm", today=TODAY)
    assert fb.allowed and fb.source == "local_fallback"
    fb_bad = gate(expired, "kurum-asistani", model="kurum-llm", today=TODAY)
    assert not fb_bad.allowed and "degerlendirme_suresi_doldu" in fb_bad.codes
    # Evren'deki durum ve model onayı GRC yolunda da geçerli
    closed = replace(_linked(md, state="disabled"), grc={"YZS-0003": _grc()})
    assert "kullanim_kapali" in gate(closed, "kurum-asistani", model="kurum-llm", today=TODAY).codes
    assert "model_onayli_degil" in gate(replace(pol, grc={"YZS-0003": _grc()}), "kurum-asistani",
                                        model="baska-model", today=TODAY).codes
    # Bağlanmamış kullanım yerel değerlendirmeyle sürer
    assert gate(replace(pol, grc={}), "eslesme-aciklama", model="kurum-llm", today=TODAY).source == "local"
    st = status_of(replace(pol, grc={"YZS-0003": _grc()}), "kurum-asistani", TODAY)
    assert st["assessment_source"] == "grc" and st["grc_record"]["risk_class_tr"] == "sınırlı riskli"
    assert status_of(pol, "kurum-asistani", TODAY)["grc_record"] is None


def test_grc_code_is_validated_and_editable_from_panel(md):
    d = copy.deepcopy(md.ai_governance)
    d["uses"]["kurum-asistani"]["grc_system"] = "YZS 0003; DROP"
    assert any("grc_system" in e for e in validate_ai_governance(d))
    d["uses"]["kurum-asistani"]["grc_system"] = ""
    assert validate_ai_governance(d) == []
    fields = {tuple(f["path"]) for f in POLICIES["ai_governance"].form["uses"]["fields"]}
    assert ("kurum-asistani", "grc_system") in fields
