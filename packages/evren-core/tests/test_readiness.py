"""Teslim denetimi (C1.8, F1-38, ADR-0089): sayımlardan denetim sonucu. Saf mantık; sayıları API toplar."""
from __future__ import annotations

from evren_core.readiness import CHECKS, CRITICAL_ROLES, assess, summary

READY = {
    "sources_active": 4, "sources_shadow": 1, "sources_never_ran": 0, "sources_unhealthy": 0,
    "credentials_active": 4, "credentials_expiring": 0, "credentials_expired_in_use": 0,
    "classes_without_rule": [], "groups": 12, "users": 40,
    "roles_held": {name: 1 for name in CRITICAL_ROLES}, "schema_people": 3,
    "default_channel": "Evren", "routes_active": 2, "rules_active": 8, "rules_draft": 1, "campaigns_active": 2,
    "lifecycle_products": 30, "os_entries": 25, "freeze_periods": 1,
    "sets_draft": 0, "sets_in_review": 0, "sets_approved": 0, "grc_links": 3, "grc_controls": 5,
    "backup_age_days": 0, "drill_age_days": 20,
}


def _by_id(values):
    return {r["id"]: r for r in assess(values)}


def test_every_check_has_one_result_in_screen_order_with_a_fix_screen():
    out = assess(READY)
    assert [r["id"] for r in out] == [c.id for c in CHECKS]
    assert len({c.id for c in CHECKS}) == len(CHECKS)
    for r in out:
        assert r["status"] in {"ok", "warn", "todo", "info"} and r["detail"] and r["role"]
        assert r["href"].startswith("#/")


def test_a_fully_prepared_installation_is_all_ready():
    out = assess(READY)
    assert {r["status"] for r in out} == {"ok"}
    s = summary(out)
    assert s == {"ok": len(CHECKS), "warn": 0, "todo": 0, "info": 0, "total": len(CHECKS)}


def test_an_empty_installation_says_what_is_missing_and_who_fixes_it():
    r = _by_id({})
    assert r["sources"]["status"] == "todo" and "veri gelmiyor" in r["sources"]["detail"]
    assert r["source_health"]["status"] == "info"  # kaynak yokken sağlık sorusu anlamsız
    assert r["reference"]["status"] == "todo" and r["reference"]["role"] == "Veri sorumlusu"  # grup ve kişi kaynaktan (kural 13)
    assert "Evren'de girilmez" in r["reference"]["detail"]
    assert r["task_channel"]["status"] == "todo" and r["quality"]["status"] == "todo"
    assert r["backup"]["status"] == "todo" and r["backup"]["detail"] == "Hiç başarılı yedek alınmadı."
    assert r["roles"]["status"] == "warn" and all(label in r["roles"]["detail"] for label in CRITICAL_ROLES.values())
    assert r["four_eyes"]["status"] == "warn" and "en az iki kişi" in r["four_eyes"]["detail"]
    assert r["freeze"]["status"] == "info" and r["grc"]["status"] == "info"
    s = summary(assess({}))
    assert s["total"] == s["ok"] + s["warn"] + s["todo"] and s["info"] == 3


def test_partial_states_are_warnings_with_counts():
    r = _by_id({**READY, "sources_unhealthy": 1, "sources_never_ran": 2, "credentials_expiring": 1,
                "credentials_expired_in_use": 1, "classes_without_rule": [f"cmdb_ci_x{i}" for i in range(7)],
                "roles_held": {"evren_auditor": 1}, "schema_people": 1, "routes_active": 0, "campaigns_active": 0,
                "sets_in_review": 2, "sets_approved": 1, "grc_links": 0, "backup_age_days": 3, "drill_age_days": None})
    assert r["source_health"]["detail"] == "1 kaynağın son çalışması sağlıksız (devre kesici), 2 kaynak hiç çalışmadı."
    assert r["credentials"]["status"] == "warn" and "30 gün" in r["credentials"]["detail"]
    ident = r["identification"]
    assert ident["status"] == "warn" and "ve 2 sınıf daha" in ident["detail"] and "cmdb_ci_x5" not in ident["detail"]
    assert "Denetçi" not in r["roles"]["detail"] and "Konfigürasyon yöneticisi" in r["roles"]["detail"]
    assert r["notifications"]["status"] == "warn" and r["campaign"]["status"] == "warn"
    assert r["pending_sets"]["status"] == "warn" and "2 set onay bekliyor" in r["pending_sets"]["detail"]
    assert r["grc"]["status"] == "warn" and "5 otomatik kontrol" in r["grc"]["detail"]
    assert r["backup"]["status"] == "warn" and "hiç tatbikat" in r["backup"]["detail"]


def test_only_drafts_is_information_and_bad_values_count_as_zero():
    r = _by_id({**READY, "sets_draft": 2})
    assert r["pending_sets"]["status"] == "info"
    # Sayı olmayan değer (bool, metin) sıfır sayılır: denetim yanlış "hazır" demez
    r = _by_id({**READY, "sources_active": True, "rules_active": "8"})
    assert r["sources"]["status"] == "todo" and r["quality"]["status"] == "todo"
    r = _by_id({**READY, "drill_age_days": 120})
    assert r["backup"]["status"] == "warn" and "120 gün" in r["backup"]["detail"]


def test_company_parent_cycle_is_a_warning_not_a_fix():
    """R1.2: üst şirket zincirindeki döngü gösterilir; düzeltme yeri ServiceNow (kural 13)."""
    r = {x["id"]: x for x in assess({**READY, "company_cycles": 2})}
    assert r["reference"]["status"] == "warn"
    assert "2 şirket" in r["reference"]["detail"] and "ServiceNow'da düzeltilmeli" in r["reference"]["detail"]
    assert {x["id"]: x for x in assess(READY)}["reference"]["status"] == "ok"
