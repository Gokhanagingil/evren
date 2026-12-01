"""CMDB sağlık puanlaması (F1-09): oranlar, boyut ve genel puan, derece; metadata kuralları."""
from __future__ import annotations

from pathlib import Path

from evren_core.health import Ratio, completeness_ratio, dimension_score, grade, overall_score
from evren_core.metadata import load_metadata, validate

REPO = Path(__file__).resolve().parents[3]


def test_ratio_and_bad_counts():
    assert Ratio(3, 4).pct == 75.0 and Ratio(0, 0).pct is None
    assert Ratio.from_bad(1, 4).pct == 75.0 and Ratio.from_bad(9, 4).pct == 0.0


def test_completeness_weights_recommended_half():
    # 10 CI; 2 zorunlu alan tamamen dolu, 2 önerilen alan boş → 2·2·10 / (10·(4+2)) = %66,7
    r = completeness_ratio(10, {"name": 10, "ip_address": 10}, {"fqdn": 0, "owned_by": 0})
    assert r.pct == 66.7
    assert completeness_ratio(0, {"name": 0}, {}).pct is None


def test_dimension_and_overall_scores_ignore_unmeasurable():
    assert dimension_score([Ratio(1, 2), Ratio(0, 0), Ratio(2, 2)]) == 75.0
    assert dimension_score([Ratio(0, 0)]) is None
    scores = {"completeness": 80.0, "correctness": 90.0, "compliance": None, "coverage": 60.0}
    # Uyum ölçülemedi: ağırlıklar 30/30/20 → (80·30 + 90·30 + 60·20) / 80 = 78,75 → 78,8
    assert overall_score(scores) == 78.8
    assert overall_score(dict.fromkeys(scores)) is None


def test_grade_thresholds():
    assert [grade(s) for s in (90, 85, 75, 69.9, None)] == ["good", "good", "warn", "bad", "unknown"]
    assert grade(80, {"good": 80, "warn": 50}) == "good"


def test_health_rules_are_valid_and_reference_dictionary_fields():
    md = load_metadata(REPO / "metadata")
    assert md.health["weights"] == {"completeness": 30, "correctness": 30, "compliance": 20, "coverage": 20}
    assert validate(md).ok
    md.health = {**md.health, "completeness": [{"applies_to": "cmdb_ci_server", "required": ["uydurma"]}]}
    assert any("alan tanımsız: uydurma" in e for e in validate(md).errors)


# ------------------------------------------------------------------ S1.7: ölçüm SQL'leri (pano ve ayrıntı ortak)
def _md():
    return load_metadata(Path(__file__).resolve().parents[3] / "metadata")


def test_reference_checks_come_from_the_dictionary():
    from evren_core.health import reference_checks

    checks = {c.field: c for c in reference_checks(_md(), "ci")}
    assert checks["support_group"].table == "ref.sys_user_group" and checks["support_group"].classes is None
    assert checks["owned_by"].table == "ref.sys_user" and checks["manufacturer"].table == "ref.core_company"
    assert checks["owned_by"].expr == 'ci."owned_by"'
    nic = checks["cmdb_ci"]  # ağ bağdaştırıcısının bağlı olduğu CI: sınıfa özgü alan, CI tablosu
    assert nic.table == "cmdb.cmdb_ci" and "cmdb_ci_network_adapter" in nic.classes and "class_attributes" in nic.expr
    assert "duplicate_of" not in checks  # yabancı anahtarla korunur


def test_dangling_sql_is_parametrised_and_safe_when_empty():
    from evren_core.health import dangling_sql, reference_checks

    checks = [c for c in reference_checks(_md(), "c") if c.field in ("owned_by", "cmdb_ci")]
    sql, params = dangling_sql(checks)
    assert " OR " in sql and "NOT EXISTS (SELECT 1 FROM ref.sys_user t" in sql and "cmdb.cmdb_ci t" in sql
    assert params == [list(next(c for c in checks if c.field == "cmdb_ci").classes)]
    assert dangling_sql([]) == ("false", [])


def test_attestation_and_duplicate_sql():
    import pytest

    from evren_core.attestation import AttestationPolicy
    from evren_core.health import attestation_invalid_sql, duplicate_sql

    md = _md()
    sql, params = attestation_invalid_sql(md.attestation_policy, md.hierarchy, "ci")
    assert "IS NOT NULL AND NOT" in sql and "ci.attested_by::text = ANY" in sql and len(params) % 2 == 0
    assert attestation_invalid_sql(AttestationPolicy.from_document(None), md.hierarchy) == ("false", [])
    # bağıntısız alt sorgu: görünüm bir kez hesaplanır (CI başına yeniden çalışan plan yok)
    assert duplicate_sql("ci") == "ci.sys_id IN (SELECT d.ci_sys_id FROM ingest.duplicate_candidate d OFFSET 0)"
    with pytest.raises(ValueError):
        duplicate_sql("ci; DROP TABLE x")
