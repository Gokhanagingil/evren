"""Kalite ve uyum kuralları (U8.6, ADR-0037): şablonlar sözlükle derlenir, geçersiz kural Türkçe nedenle reddedilir,
alan ve rol adları yalnızca sözlükten, ilişki denetimi izinli ilişki kurallarıyla."""
from __future__ import annotations

from pathlib import Path

import pytest

from evren_core.governance import not_retired_sql
from evren_core.metadata import load_metadata
from evren_core.quality import CHECK_KINDS, TEMPLATES, compile_rule, describe_details, relation_violations

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def test_every_template_compiles_and_names_no_product(md):
    assert {t["check_kind"] for t in TEMPLATES} == set(CHECK_KINDS) - {"matches_condition"}
    for t in TEMPLATES:
        plan = compile_rule(md, t["scope_class"], t["scope_query"], t["check_kind"], t["params"])
        assert plan.scope_sql and plan.match_sql and plan.summary
        text = (t["name"] + t["description"] + t["task_instructions"]).lower()
        assert not any(p in text for p in ("bmc", "vcenter", "zabbix", "defender", "nnmi", "servicenow"))


def test_no_relation_expands_classes_and_excludes(md):
    t = next(t for t in TEMPLATES if t["id"] == "iliskisiz-veritabani")
    plan = compile_rule(md, t["scope_class"], "", "no_relation", t["params"])
    related, excluded = plan.match_params
    assert "cmdb_ci_linux_server" in related and "cmdb_ci_business_app" in related
    assert "cmdb_ci_db_mssql_instance" in excluded
    # değerler parametre; tırnak yalnız emekliliğin sabit tanımında (C1.10: emekli ilişkili CI sayılmaz)
    assert not_retired_sql("o") in plan.match_sql
    assert "%s" in plan.match_sql and "'" not in plan.match_sql.replace(not_retired_sql("o"), "")
    assert plan.summary == "Uygulama, bilgisayar, iş uygulaması veya servis ile ilişkisi yok"
    assert plan.depends_on_roles == ()


def test_missing_fields_detail_lists_empty_fields(md):
    plan = compile_rule(md, "cmdb_ci", "used_for=Production", "missing_fields", {"fields": ["owned_by", "support_group"]})
    assert plan.detail_sql.startswith("array_remove(") and plan.detail_params == ["owned_by", "support_group"]
    assert plan.summary == "Boş alan: Sahibi, Destek grubu"
    assert describe_details("missing_fields", {"empty": ["owned_by"]}, {"owned_by": "Sahip"}) == "Boş alan: Sahip"


def test_role_rule_depends_on_role_health(md):
    plan = compile_rule(md, "cmdb_ci_server", "", "not_seen_by_role", {"role": "Monitoring"})
    assert plan.depends_on_roles == ("Monitoring",) and plan.match_params == ["Monitoring"]


@pytest.mark.parametrize(("kind", "params", "scope", "needle"), [
    ("bilinmeyen", {}, "cmdb_ci", "Bilinmeyen kural türü"),
    ("missing_fields", {"fields": []}, "cmdb_ci", "En az bir alan"),
    ("missing_fields", {"fields": ["olmayan_alan"]}, "cmdb_ci", "olmayan_alan"),
    ("missing_fields", {"fields": "owned_by"}, "cmdb_ci", "ad listesi"),
    ("missing_fields", {"fields": ["name"], "role": "x"}, "cmdb_ci", "olmayan parametre"),
    ("no_relation", {"related_classes": ["cmdb_ci_yok"]}, "cmdb_ci", "Bilinmeyen sınıf"),
    ("no_relation", {"rel_types": ["Uydurma::Tip"]}, "cmdb_ci", "Bilinmeyen ilişki tipi"),
    ("not_seen_by_role", {"role": "BMC"}, "cmdb_ci_server", "Bilinmeyen kaynak rolü"),
    ("matches_condition", {"condition": ""}, "cmdb_ci", "koşulunu yazın"),
    ("matches_condition", {"condition": "olmayan=1"}, "cmdb_ci", "Bulgu koşulu geçersiz"),
    ("matches_condition", {"condition": "name=x"}, "cmdb_ci_yok", "Bilinmeyen sınıf"),
])
def test_invalid_rules_are_rejected_in_turkish(md, kind, params, scope, needle):
    with pytest.raises(ValueError, match=needle):
        compile_rule(md, scope, "", kind, params)


def test_condition_rule_and_scope_query_are_parameterised(md):
    plan = compile_rule(md, "cmdb_ci_server", "nameSTARTSWITHist-", "matches_condition",
                        {"condition": "install_status=7^operational_status=1"})
    where, params = plan.where
    assert "ist-%" in params and 7 in params and "ist-" not in where


def test_relation_violations_use_allowed_relation_rules(md):
    rows = [("cmdb_ci_appl", "Runs on::Runs", "cmdb_ci_linux_server", "srv-1"),       # izinli
            ("cmdb_ci_linux_server", "Runs on::Runs", "cmdb_ci_appl", "uyg-1"),        # yön ters
            ("cmdb_ci_ip_switch", "Virtualized by::Virtualizes", "cmdb_ci_appl", "x")]  # izinsiz
    bad = relation_violations(md, rows)
    assert [(b["child"], b["verdict"]) for b in bad] == [("uyg-1", "reversed"), ("x", "not_allowed")]
    text = describe_details("relation_not_allowed", {"relations": bad})
    assert "yön ters" in text and "uyg-1" in text


# ------------------------------------------------------------------ kapsam boşluğu (P1.1, ADR-0046)
def test_coverage_gap_plan_has_one_parameter_per_placeholder_and_depends_on_all_roles(md):
    plan = compile_rule(md, "cmdb_ci_server", "used_for=Production", "coverage_gap",
                        {"roles": ["Monitoring", "EndpointSecurity"], "fresh_days": 7,
                         "observed_by": ["Virtualization"], "observed_within_hours": 48})
    where, params = plan.where
    assert where.count("%s") == len(params) and plan.detail_sql.count("%s") == len(plan.detail_params)
    assert plan.depends_on_roles == ("Monitoring", "EndpointSecurity", "Virtualization")
    assert "son 7 günde görülmüyor" in plan.summary and "48 saatte" in plan.summary
    assert "'active', 'retiring'" in plan.match_sql  # gölge ve emekli kaynak kapsam saymaz
    bare = compile_rule(md, "cmdb_ci_server", "", "coverage_gap", {"roles": ["Monitoring"]})
    assert bare.where[0].count("%s") == len(bare.where[1]) and bare.depends_on_roles == ("Monitoring",)


@pytest.mark.parametrize(("params", "problem"), [
    ({}, "En az bir zorunlu rol"),
    ({"roles": ["Uydurma"]}, "Bilinmeyen kaynak rolü"),
    ({"roles": ["Monitoring"], "observed_by": ["Monitoring"]}, "hem zorunlu hem gözlemci"),
    ({"roles": ["Monitoring", "Monitoring"]}, "bir kez"),
    ({"roles": ["Monitoring"], "fresh_days": 0}, "1 ile 90"),
    ({"roles": ["Monitoring"], "fresh_days": True}, "1 ile 90"),
    ({"roles": ["Monitoring"], "observed_within_hours": 1000}, "1 ile 720"),
    ({"roles": ["Monitoring"], "role": "Monitoring"}, "olmayan parametre"),
])
def test_coverage_gap_rejects_bad_parameters(md, params, problem):
    with pytest.raises(ValueError) as e:
        compile_rule(md, "cmdb_ci_server", "", "coverage_gap", params)
    assert problem in str(e.value)


def test_coverage_gap_text_names_roles_and_days_since_last_seen():
    from datetime import UTC, datetime

    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    d = {"missing": ["Monitoring", "EndpointSecurity"],
         "last_seen": {"Monitoring": "2026-11-14T09:00:00+00:00", "EndpointSecurity": None}}
    labels = {"Monitoring": "İzleme", "EndpointSecurity": "Uç nokta güvenliği"}
    assert describe_details("coverage_gap", d, role_labels=labels, now=now) == (
        "İzleme rolünde 14 gündür görülmüyor; Uç nokta güvenliği rolünde hiç görülmedi")


# ------------------------------------------------------------------ kapsam mı kimlik mi (P1.2, ADR-0046)
def test_finalize_keeps_hints_of_missing_roles_and_flags_identity_only():
    from evren_core.quality import finalize_coverage

    d = finalize_coverage({
        "missing": ["Monitoring"],
        "identity": [{"role": "Monitoring", "kind": "queue", "candidate": "q1", "data_source": "Zabbix"},
                     {"role": "Monitoring", "kind": "queue", "candidate": "q1", "data_source": "Zabbix"},
                     {"role": "EndpointSecurity", "kind": "duplicate", "ci": "x", "data_source": "Defender"}]})
    assert d["identity"] == [{"role": "Monitoring", "kind": "queue", "candidate": "q1", "data_source": "Zabbix"}]
    assert d["identity_roles"] == ["Monitoring"] and d["identity_only"] is True
    mixed = finalize_coverage({"missing": ["Monitoring", "EndpointSecurity"],
                               "identity": [{"role": "Monitoring", "kind": "queue", "candidate": "q1",
                                             "data_source": "Zabbix"}]})
    assert mixed["identity_roles"] == ["Monitoring"] and mixed["identity_only"] is False
    none = finalize_coverage({"missing": [], "identity": []})
    assert none["identity_only"] is False


def test_coverage_text_explains_identity_gap_and_duplicate():
    from datetime import UTC, datetime

    labels = {"Monitoring": "İzleme", "EndpointSecurity": "Uç nokta güvenliği"}
    d = {"missing": ["Monitoring", "EndpointSecurity"], "last_seen": {"Monitoring": None, "EndpointSecurity": None},
         "identity": [{"role": "Monitoring", "kind": "queue", "candidate": "q1", "data_source": "Zabbix"},
                      {"role": "EndpointSecurity", "kind": "duplicate", "ci": "c2", "ci_name": "ist-db-01.corp",
                       "data_source": "Defender"}]}
    text = describe_details("coverage_gap", d, role_labels=labels, now=datetime(2026, 11, 28, tzinfo=UTC))
    assert text == ("İzleme rolünde hiç görülmedi (olası kimlik boşluğu: Zabbix kaydı eşleştirme kuyruğunda); "
                    "Uç nokta güvenliği rolünde hiç görülmedi (olası mükerrer: Defender aynı ad veya IP'li başka bir "
                    "CI'a bağlı: ist-db-01.corp)")


# ------------------------------------------------------------------ kanıtlı kapanış (P1.3, ADR-0046)
_NOW = "2026-11-30T10:00:00+00:00"
_LABELS = {"Monitoring": "İzleme", "EndpointSecurity": "Uç nokta güvenliği", "Virtualization": "Sanallaştırma"}
_RUN = {"id": 12, "trigger": "source_run", "data_source": "Zabbix", "source_run": "1a2b3c4d-5e6f-0000-0000-000000000000"}


def _seen(source: str, at: str, run: str | None = "9f8e7d6c-0000-0000-0000-000000000000") -> dict:
    return {"data_source": source, "seen_at": at, "run": run}


def _closure(details, params, **kw):
    from datetime import datetime

    from evren_core.quality import closure_evidence

    return closure_evidence(kw.pop("kind", "coverage_gap"), details, params, role_labels=_LABELS,
                            now=datetime.fromisoformat(_NOW), **kw)


def test_closure_names_source_time_and_run_for_every_missing_role():
    c = _closure({"missing": ["Monitoring", "EndpointSecurity"]}, {"roles": ["Monitoring", "EndpointSecurity"]},
                 in_scope=True, run=_RUN,
                 seen={"Monitoring": _seen("Zabbix", "2026-11-30T09:05:00+00:00"),
                       "EndpointSecurity": _seen("Defender", "2026-11-29T21:40:00+00:00", None)})
    assert c["outcome"] == "resolved" and c["reason"] == "fixed"
    # Yerel saat (Europe/Istanbul); çalışma kimliğinin ilk 8 karakteri
    assert c["text"] == ("Bulgu giderildi: İzleme rolünde Zabbix gördü (30.11.2026 12:05, çalışma 9f8e7d6c); "
                         "Uç nokta güvenliği rolünde Defender gördü (30.11.2026 00:40). "
                         "Değerlendirme #12: Zabbix çalışması (1a2b3c4d) sağlıklı bitince.")
    assert [e["role"] for e in c["seen"]] == ["Monitoring", "EndpointSecurity"]
    assert c["run"] == _RUN and "unverified" not in c


def test_closure_without_fix_evidence_cancels_the_task():
    params = {"roles": ["Monitoring"], "observed_by": ["Virtualization"], "observed_within_hours": 24}
    fresh_obs = {"Virtualization": _seen("vCenter", "2026-11-30T08:00:00+00:00")}
    out = _closure({"missing": ["Monitoring"]}, params, in_scope=False, seen=fresh_obs)
    assert (out["outcome"], out["reason"]) == ("cancelled", "out_of_scope") and "kapsamında değil" in out["text"]
    # Gözlemci rol CI'ı artık görmüyor (kapatılmış makine): düzeltme kanıtı yok
    stale_obs = {"Virtualization": _seen("vCenter", "2026-11-28T08:00:00+00:00")}
    out = _closure({"missing": ["Monitoring"]}, params, in_scope=True, seen=stale_obs)
    assert (out["outcome"], out["reason"]) == ("cancelled", "not_running")
    assert "Sanallaştırma" in out["text"] and "24 saatte" in out["text"]
    # Kural değişti: eksik rol artık zorunlu değil
    out = _closure({"missing": ["EndpointSecurity"]}, params, in_scope=True, seen=fresh_obs)
    assert (out["outcome"], out["reason"]) == ("cancelled", "rule_changed")


def test_closure_prefers_fix_evidence_and_ignores_stale_sightings():
    params = {"roles": ["Monitoring"], "fresh_days": 7, "observed_by": ["Virtualization"]}
    # Gözlemci görmese de eksik rolün taze kanıtı varsa giderilmiştir
    out = _closure({"missing": ["Monitoring"]}, params, in_scope=True,
                   seen={"Monitoring": _seen("Zabbix", "2026-11-29T10:00:00+00:00")})
    assert out["reason"] == "fixed" and not out.get("unverified")
    # Kanıt kaydı tazelik dışında: kuralın kararı geçerli ama rol "okunamadı" diye yazılır
    out = _closure({"missing": ["Monitoring"]}, params, in_scope=True,
                   seen={"Monitoring": _seen("Zabbix", "2026-11-01T10:00:00+00:00"),
                         "Virtualization": _seen("vCenter", "2026-11-30T09:00:00+00:00")})
    assert out["reason"] == "fixed" and out["unverified"] == ["Monitoring"] and out["seen"] == []
    assert "kanıt kaydı okunamadı" in out["text"]


def test_closure_for_other_rule_kinds():
    out = _closure({"text": "Boş alan: Sahibi."}, {"fields": ["owned_by"]}, kind="missing_fields", in_scope=True,
                   run={"id": 3, "trigger": "manual"})
    assert out["outcome"] == "resolved"
    assert out["text"] == ("Bulgu giderildi: kural artık bu CI için bulgu üretmiyor (önceki bulgu: Boş alan: Sahibi). "
                           "Değerlendirme #3: elle istendi.")
    out = _closure({}, {"role": "Monitoring"}, kind="not_seen_by_role", in_scope=True,
                   seen={"Monitoring": _seen("Zabbix", "2026-10-01T10:00:00+00:00", None)})
    assert out["text"].startswith("Bulgu giderildi: İzleme rolünde Zabbix gördü (01.10.2026 13:00)")


def test_recovered_roles_are_recorded_while_finding_stays_open():
    from datetime import datetime

    from evren_core.quality import coverage_recovered

    now = datetime.fromisoformat(_NOW)
    params = {"roles": ["Monitoring", "EndpointSecurity"]}
    seen = {"Monitoring": _seen("Zabbix", "2026-11-30T09:05:00+00:00")}
    rec = coverage_recovered({"missing": ["Monitoring", "EndpointSecurity"]}, {"missing": ["EndpointSecurity"]},
                             params, seen, now=now)
    assert rec == [{"role": "Monitoring", "data_source": "Zabbix", "seen_at": "2026-11-30T09:05:00+00:00",
                    "run": "9f8e7d6c-0000-0000-0000-000000000000", "at": _NOW}]
    # Sonraki değerlendirmede korunur (an değişmez); rol yeniden eksilirse düşer
    again = coverage_recovered({"missing": ["EndpointSecurity"], "recovered": rec}, {"missing": ["EndpointSecurity"]},
                               params, {}, now=now.replace(hour=11))
    assert again == rec
    assert coverage_recovered({"missing": ["EndpointSecurity"], "recovered": rec},
                              {"missing": ["Monitoring", "EndpointSecurity"]}, params, seen, now=now) == []
    text = describe_details("coverage_gap", {"missing": ["EndpointSecurity"], "last_seen": {"EndpointSecurity": None},
                                             "recovered": rec}, role_labels=_LABELS, now=now)
    assert text == ("Uç nokta güvenliği rolünde hiç görülmedi; İzleme rolü giderildi (Zabbix gördü, 30.11.2026 12:05)")


def test_closure_includes_roles_recovered_earlier_with_their_evidence():
    rec = [{"role": "Monitoring", "data_source": "Zabbix", "seen_at": "2026-11-29T09:05:00+00:00", "run": None,
            "at": "2026-11-29T09:10:00+00:00"}]
    c = _closure({"missing": ["EndpointSecurity"], "recovered": rec}, {"roles": ["Monitoring", "EndpointSecurity"]},
                 in_scope=True, seen={"EndpointSecurity": _seen("Defender", "2026-11-30T09:00:00+00:00", None)})
    assert c["reason"] == "fixed" and [e["role"] for e in c["seen"]] == ["Monitoring", "EndpointSecurity"]
    assert c["text"].startswith("Bulgu giderildi: İzleme rolünde Zabbix gördü (29.11.2026 12:05); Uç nokta güvenliği "
                                "rolünde Defender gördü (30.11.2026 12:00)")


# --- S1.5b (ADR-0053): talep ile keşif karşılaştırması
@pytest.mark.parametrize(("params", "needle"), [
    ({"check": "bilinmeyen"}, "Denetim seçin"),
    ({"check": "not_seen", "since": "2026-12-01"}, "olmayan parametre: since"),
    ({"check": "no_request"}, "YYYY-AA-GG"),
    ({"check": "no_request", "since": "2026-13-40"}, "geçersiz"),
    ({"check": "size_drift", "tolerance_pct": 500}, "Sapma payı"),
    ({"check": "not_seen", "observed_by": ["ITSM"]}, "gözlemci rol değil"),
    ({"check": "not_seen", "observed_by": []}, "En az bir gözlemci"),
    ({"check": "orphan_pending", "after_days": -1}, "Bildirilmeyeli"),
])
def test_provisioning_rule_validation(md, params, needle):
    with pytest.raises(ValueError, match=needle):
        compile_rule(md, "cmdb_ci_server", "", "provisioning_gap", params)


def test_provisioning_rule_plans_depend_on_role_health_and_read_no_free_text_dates(md):
    plan = compile_rule(md, "cmdb_ci_server", "", "provisioning_gap",
                        {"check": "not_seen", "after_days": 3, "observed_by": ["Discovery"], "fresh_days": 7})
    # Yalnız kanıt veren otomasyon rolü (CI özniteliği yazmaz) kuralın sağlığına girmez: Automic çalışmasa da sonuç var
    assert plan.depends_on_roles == ("Provisioning", "Discovery") and "Automation" in md.sources.roles
    assert "last_changed" in plan.match_sql and "completed_on" not in plan.match_sql  # serbest metin tarihe çevrilmez
    assert plan.summary == "Talep tamamlandı (3 günden önce), ama Keşif (sunucu envanteri) son 7 günde görmüyor"
    orphan = compile_rule(md, "cmdb_ci_server", "", "provisioning_gap", {"check": "orphan_pending"})
    assert orphan.depends_on_roles == ("Provisioning",) and "install_status = 4" in orphan.match_sql


def test_provisioning_detail_texts():
    base = {"request": "SS-1", "tolerance": 10}
    assert describe_details("provisioning_gap", {**base, "check": "not_seen"}) == (
        "SS-1 talebi tamamlandı, ama gözlemci roller makineyi görmüyor.")
    drift = {**base, "check": "size_drift", "requested": {"cpu_count": 4, "ram": 16384},
             "observed": {"cpu_count": 4, "ram": 32768}}
    assert describe_details("provisioning_gap", drift) == "SS-1: bellek istenen 16 GB, gözlenen 32 GB."
    assert "talebi yok" in describe_details("provisioning_gap", {"check": "no_request"})


def test_network_rule_validation_and_one_parameter_per_placeholder(md):
    """C1.5 (ADR-0086): kullanım amaçları seçim listesinden; aynı amaç iki tarafta olamaz; plan parametreli."""
    plan = compile_rule(md, "cmdb_ci_server", "", "network_mismatch",
                        {"network_used_for": ["Test", "Development"], "ci_used_for": ["Production"]})
    assert plan.match_sql.count("%s") == len(plan.match_params)
    assert plan.detail_sql.count("%s") == len(plan.detail_params)
    assert plan.summary == "Test veya geliştirme ağında üretim CI'ı"
    assert "Production" not in plan.match_sql and "Test" not in plan.match_sql  # değerler parametre
    for params, needle in (({"network_used_for": ["Production"], "ci_used_for": ["Production"]}, "iki tarafta"),
                           ({"network_used_for": ["Uretim"]}, "Bilinmeyen kullanım amacı"),
                           ({"network_used_for": "Test"}, "ad listesi")):
        with pytest.raises(ValueError, match=needle):
            compile_rule(md, "cmdb_ci_server", "", "network_mismatch", params)


def test_certificate_rule_needs_certificate_scope_and_bounded_days(md):
    plan = compile_rule(md, "cmdb_ci_certificate", "", "certificate_expiry", {"days": 0})
    assert plan.summary == "Süresi dolan sertifika" and plan.detail_sql.count("%s") == len(plan.detail_params)
    with pytest.raises(ValueError, match="kapsam sınıfı Sertifika"):
        compile_rule(md, "cmdb_ci_server", "", "certificate_expiry", {"days": 30})
    with pytest.raises(ValueError, match="0 ile 365"):
        compile_rule(md, "cmdb_ci_certificate", "", "certificate_expiry", {"days": 400})


def test_network_and_certificate_texts():
    from datetime import UTC, datetime

    net = {"network": "ANK-VLAN10-TEST", "network_class": "cmdb_ci_vlan", "vlan_id": "10", "subnet": "10.10.0.0/24",
           "network_used_for_tr": "Test", "ci_used_for_tr": "Üretim", "ip": "10.10.0.15", "how": "subnet"}
    assert describe_details("network_mismatch", net) == ("Üretim CI'ı test amaçlı VLAN'da: ANK-VLAN10-TEST (VLAN 10, "
                                                         "10.10.0.0/24); IP adresi 10.10.0.15 bu alt ağda.")
    rel = {**net, "network_class": "cmdb_ci_ip_network", "vlan_id": None, "how": "relation"}
    assert describe_details("network_mismatch", rel).endswith("IP ağında: ANK-VLAN10-TEST (10.10.0.0/24); VLAN üyeliği "
                                                              "ilişkisiyle bağlı.")
    now = datetime(2026, 12, 2, 9, tzinfo=UTC)
    cert = {"cn": "portal.kurum.com.tr", "valid_to": "2026-12-14T09:00:00+00:00", "used_by_total": 7,
            "used_by": [{"name": n} for n in ("lb-ank-01", "web01", "web02", "web03", "web04")]}
    assert describe_details("certificate_expiry", cert, now=now) == (
        "portal.kurum.com.tr: süresi 12 gün sonra doluyor (14.12.2026); kullanan: lb-ank-01, web01, web02, web03, web04 "
        "ve 2 CI daha.")
    gone = {"cn": "eski", "valid_to": "2026-11-30T08:00:00+00:00", "used_by": [], "used_by_total": 0}
    assert describe_details("certificate_expiry", gone, now=now) == ("eski: süresi 2 gün önce doldu (30.11.2026); "
                                                                     "kullanan CI kayıtlı değil (ilişki yok).")


def test_customer_scope_rule_has_no_params_and_reads_only_the_narrow_view(md):
    """T1.2 (ADR-0102): kural parametresizdir; görev çalışanı kaynak kaydını değil dar görünümü okur."""
    plan = compile_rule(md, "cmdb_ci", "", "customer_scope_conflict", {})
    assert plan.summary == "Müşteri kapsamı ile şirket çelişiyor"
    assert plan.detail_sql.count("%s") == len(plan.detail_params) and plan.match_sql.count("%s") == 0
    assert "ingest.customer_scope_record" in plan.match_sql and "ingest.source_record" not in plan.match_sql
    assert "source_record" not in plan.detail_sql
    with pytest.raises(ValueError, match="olmayan parametre"):
        compile_rule(md, "cmdb_ci", "", "customer_scope_conflict", {"customer": "x"})
    assert any(t["check_kind"] == "customer_scope_conflict" for t in TEMPLATES)


def test_customer_scope_texts():
    differs = {"reason": "differs", "scopes": ["Anadolu"], "sources": ["vCenter-A"], "expected": "Anadolu Lojistik A.Ş.",
               "company": "Bora Enerji"}
    assert describe_details("customer_scope_conflict", differs) == (
        "CI'ın şirketi Bora Enerji, ama vCenter-A onu Anadolu Lojistik A.Ş. müşterisinin kapsamında görüyor.")
    unresolved = {"reason": "unresolved", "scopes": ["Anadolu Lojstk"], "unresolved": ["Anadolu Lojstk"],
                  "sources": ["Zabbix"]}
    assert describe_details("customer_scope_conflict", unresolved).startswith(
        "Kapsamdaki müşteri bir şirkete çözülemedi: Anadolu Lojstk.")
    mixed = {"reason": "multiple", "scopes": ["Anadolu", "Bora"], "sources": ["vCenter-A", "vCenter-B"]}
    assert describe_details("customer_scope_conflict", mixed) == (
        "İki müşterinin kapsamında görülüyor: Anadolu, Bora. Farklı müşterilerin kayıtları tek CI'a bağlanmış olabilir; "
        "kaynaklar: vCenter-A, vCenter-B.")
