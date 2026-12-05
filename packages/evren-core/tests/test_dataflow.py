"""Veri akışı (R1.5, ADR-0110): bağ cümlesi, öznitelik sonucu ve kaynak özeti."""
from __future__ import annotations

from evren_core.dataflow import (
    ATTRIBUTE_STATUS,
    OUTCOME_HELP,
    OUTCOME_SQL,
    OUTCOMES,
    attribute_rows,
    attribute_status,
    created_ci,
    link_sentence,
    summary_sentence,
)


def test_four_outcomes_and_sql_names_each_one():
    assert list(OUTCOMES) == ["cmdb", "waiting", "not_admitted", "gone"]
    assert set(OUTCOME_HELP) == set(OUTCOMES)
    for name in OUTCOMES:
        assert f"'{name}'" in OUTCOME_SQL
    assert "%s" not in OUTCOME_SQL  # parametresiz; yalnız sr takma adı


def test_new_ci_vs_existing_ci():
    assert created_ci("rule", "yeni CI", "k", "c")
    assert created_ci("rule", "yeni bağımlı CI", "k", "c")
    assert created_ci("manual", "karar:new_ci", "k", "c")
    assert created_ci("import", "import", "abc", "abc")
    assert not created_ci("import", "import", "abc", "def")
    assert not created_ci("rule", "öncelik 100: serial_number", "k", "c")


def test_link_sentences():
    assert link_sentence("rule", "yeni CI", None, True) == "Eşleşen CI yoktu; yeni CI açtı."
    assert link_sentence("rule", "öncelik 300: name", None, False) == \
        "Kimlik kuralıyla var olan CI'a bağlandı (öncelik 300: name)."
    assert link_sentence("score", None, 0.874, False) == "Olasılık puanıyla var olan CI'a bağlandı (%87)."
    assert link_sentence("manual", "karar:merge", None, False) == "Analist kararıyla var olan CI'a bağlandı."
    assert link_sentence("split", "ayırma:abc", None, False).startswith("Birleştirme ayrıldı")
    assert link_sentence("import", "import", None, True).startswith("İlk yükleme: kaynaktaki sys_id ile yeni CI")
    assert link_sentence("rule", None, None, False) == "Var olan CI'a bağlandı."


def _w(source, **extra):
    return {"source": source, "reason": f"Uzlaştırma kuralı: {source}", "overridden": [], "shadow": [],
            "unauthorized": [], **extra}


def test_attribute_status_each_case():
    winners = {
        "name": _w("Zabbix"),
        "os": _w("BMC"),
        "serial_number": _w("BMC", overridden=[["Zabbix", "X"]]),
        "owned_by": _w("ServiceNow", unauthorized=["Zabbix"]),
        "ram": _w("BMC", shadow=[["Zabbix", 1]]),
    }
    conflicts = {"_dropped": {"bios_uuid": {"source": "Zabbix", "reason": "Biçim uyumsuz", "value": "x"}}}
    got = {a: attribute_status(a, "Zabbix", winners, conflicts)[0]
           for a in ("name", "os", "serial_number", "owned_by", "ram", "bios_uuid", "fqdn")}
    assert got == {"name": "used", "os": "same", "serial_number": "other", "owned_by": "blocked", "ram": "shadow",
                   "bios_uuid": "dropped", "fqdn": "unused"}
    assert attribute_status("serial_number", "Zabbix", winners, conflicts)[1].startswith("BMC kullanıldı.")
    assert set(got.values()) <= set(ATTRIBUTE_STATUS)


def test_attribute_rows_only_for_class_fields():
    fields = {"name": {"label_tr": "Ad"}, "os": {"label_tr": "İşletim sistemi"}}
    rows = attribute_rows({"name": "a", "os": "Linux", "yabanci": 1}, "Zabbix", fields,
                          {"name": _w("Zabbix"), "os": _w("BMC")}, {})
    assert [(r["attribute"], r["status"], r["label"]) for r in rows] == [
        ("name", "used", "Ad"), ("os", "same", "İşletim sistemi")]


def test_summary_sentence():
    assert summary_sentence({"cmdb": 0, "waiting": 0, "not_admitted": 0, "gone": 4}) == "Bugün gelen kayıt yok."
    assert summary_sentence({"cmdb": 50, "waiting": 3, "not_admitted": 2, "gone": 1}) == \
        "55 kaydın 50 tanesi CMDB'de, 3 tanesi bekliyor, 2 tanesi alınmadı."
    assert summary_sentence({"cmdb": 7}) == "7 kaydın 7 tanesi CMDB'de."
