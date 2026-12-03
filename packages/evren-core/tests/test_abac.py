"""Yetkide nitelik koşulları (ABAC; S1.6, ADR-0054): doğrulama, tek kayıt kararı, SQL derlemesi, arama dizini süzgeci
(T1.5, ADR-0102), Türkçe cümle.

SQL derlemesi ile Python kararının aynı anlamı taşıdığı PostgreSQL'de ayrıca sınanır (services/api/tests/test_api_abac.py).
"""
from __future__ import annotations

import pytest

from evren_core.abac import (
    ConditionError,
    UserAttributes,
    compile_search,
    compile_sql,
    describe,
    evaluate,
    fields_of,
    merged,
    normalize,
    values_from_row,
)
from evren_core.encoded_query import FieldRef, QueryError

ME = UserAttributes("u1", ("g1", "g2"), "d1")
NOBODY = UserAttributes()
TYPES = {"support_group": "reference", "used_for": "string", "cpu_count": "integer", "virtual": "boolean"}
OWN_GROUP = {"field": "support_group", "op": "in", "value": "$user.groups"}


@pytest.mark.parametrize(("doc", "fragment"), [
    ([], "nesne"),
    ({"field": "a"}, "alan, işlem"),
    ({"field": "a", "op": "like", "value": "x"}, "İşlem geçersiz"),
    ({"field": "a;drop", "op": "eq", "value": "x"}, "Alan adı"),
    ({"field": "a", "op": "eq"}, "Değer gerekli"),
    ({"field": "a", "op": "empty", "value": "x"}, "değer verilmez"),
    ({"field": "a", "op": "eq", "value": "$user.password"}, "Kişi niteliği"),
    ({"field": "a", "op": "eq", "value": "$user.groups"}, "gruplar"),
    ({"field": "a", "op": "in", "value": "$user.sys_id"}, "gruplar"),
    ({"field": "a", "op": "in", "value": []}, "Liste"),
    ({"field": "a", "op": "in", "value": list(range(51))}, "Liste"),
    ({"field": "a", "op": "eq", "value": {"x": 1}}, "sabit"),
    ({"field": "a", "op": "eq", "value": "x" * 256}, "sabit"),
    ({"all": []}, "en az bir"),
    ({"all": [OWN_GROUP], "any": [OWN_GROUP]}, "alan, işlem"),
    ({"all": [{"any": [{"all": [OWN_GROUP]}]}]}, "düzey"),
    ({"any": [OWN_GROUP] * 11}, "karşılaştırma"),
])
def test_normalize_rejects_invalid_conditions(doc, fragment):
    with pytest.raises(ConditionError, match=fragment):
        normalize(doc)


def test_normalize_keeps_valid_conditions_and_lists_fields():
    cond = normalize({"all": [OWN_GROUP, {"any": [{"field": "used_for", "op": "ne", "value": "Production"},
                                                   {"field": "cpu_count", "op": "empty"}]}]})
    assert cond["all"][1]["any"][1] == {"field": "cpu_count", "op": "empty"}
    assert fields_of(cond) == ["support_group", "used_for", "cpu_count"]


CASES = [
    (OWN_GROUP, {"support_group": "g2"}, ME, True),
    (OWN_GROUP, {"support_group": "g9"}, ME, False),
    (OWN_GROUP, {"support_group": None}, ME, False),
    (OWN_GROUP, {"support_group": "g1"}, NOBODY, False),  # kişi kaydı yok: güvenli varsayılan
    ({"field": "support_group", "op": "not_in", "value": "$user.groups"}, {"support_group": "g1"}, NOBODY, False),
    ({"field": "assigned_to", "op": "eq", "value": "$user.sys_id"}, {"assigned_to": "u1"}, ME, True),
    ({"field": "used_for", "op": "ne", "value": "Production"}, {"used_for": "Test"}, ME, True),
    ({"field": "used_for", "op": "ne", "value": "Production"}, {}, ME, True),  # boş alan "eşit değil"
    ({"field": "used_for", "op": "eq", "value": "Production"}, {}, ME, False),
    ({"field": "used_for", "op": "not_in", "value": ["Production", "DR"]}, {"used_for": "DR"}, ME, False),
    ({"field": "cpu_count", "op": "eq", "value": "8"}, {"cpu_count": 8}, ME, True),  # türüne çevrilir
    ({"field": "cpu_count", "op": "in", "value": [4, 8]}, {"cpu_count": "8"}, ME, True),
    ({"field": "virtual", "op": "eq", "value": True}, {"virtual": "true"}, ME, True),
    ({"field": "used_for", "op": "empty"}, {"used_for": "  "}, ME, True),
    ({"field": "used_for", "op": "not_empty"}, {"used_for": "Test"}, ME, True),
    ({"any": [OWN_GROUP, {"field": "assigned_to", "op": "eq", "value": "$user.sys_id"}]}, {"assigned_to": "u1"}, ME,
     True),
    ({"all": [OWN_GROUP, {"field": "used_for", "op": "ne", "value": "Production"}]},
     {"support_group": "g1", "used_for": "Production"}, ME, False),
]


@pytest.mark.parametrize(("cond", "values", "user", "expected"), CASES)
def test_evaluate_single_record(cond, values, user, expected):
    assert evaluate(normalize(cond), values, TYPES, user) is expected


def _resolve(name):
    if name == "yok":
        raise QueryError("yok")
    kind = TYPES.get(name, "string")
    return FieldRef(f'ci."{name}"' if name != "cpu_count" else "(ci.class_attributes->>'cpu_count')::integer", kind)


def test_compile_sql_is_parametrised_and_safe_by_default():
    sql, params = compile_sql(normalize(OWN_GROUP), _resolve, ME)
    assert sql == '(ci."support_group" IS NOT NULL AND ci."support_group" = ANY(%s))' and params == [["g1", "g2"]]
    sql, params = compile_sql(normalize({"field": "used_for", "op": "ne", "value": "x'; DROP TABLE t; --"}), _resolve, ME)
    assert "DROP" not in sql and params == ["x'; DROP TABLE t; --"] and sql.startswith("NOT ")
    assert compile_sql(normalize(OWN_GROUP), _resolve, NOBODY) == ("false", [])
    sql, params = compile_sql(normalize({"all": [{"field": "cpu_count", "op": "in", "value": ["4", "x", 8]},
                                                 {"field": "used_for", "op": "empty"}]}), _resolve, ME)
    assert params == [[4, 8]] and " AND " in sql and "IS NULL OR" in sql
    with pytest.raises(QueryError):
        compile_sql(normalize({"field": "yok", "op": "empty"}), _resolve, ME)


def test_describe_in_turkish_with_value_labels():
    labels = {"support_group": "Destek grubu", "used_for": "Kullanım amacı"}
    assert describe(normalize(OWN_GROUP), labels) == "Destek grubu şunlardan biridir: kişinin gruplarından biri"
    text = describe(normalize({"all": [OWN_GROUP, {"any": [{"field": "used_for", "op": "eq", "value": "Test"},
                                                           {"field": "used_for", "op": "empty"}]}]}), labels,
                    lambda f, v: {"Test": "Test ortamı"}.get(v, v))
    assert text == ("Destek grubu şunlardan biridir: kişinin gruplarından biri ve "
                    "(Kullanım amacı eşittir: Test ortamı veya Kullanım amacı boştur)")


def test_values_and_post_change_state():
    values = values_from_row({"sys_id": "x", "support_group": "g1", "class_attributes": {"os": "RHEL"}})
    assert values == {"sys_id": "x", "support_group": "g1", "os": "RHEL"}
    after = merged(values, {"support_group": "g9", "os": None})
    assert after["support_group"] == "g9" and after["os"] == "RHEL"  # kaldırılan elle değer bugünkünü korur


def test_customer_company_is_a_list_attribute():
    """T1.4 (ADR-0102): ``$user.company`` müşterinin kanonik şirketi ve takma adlarıdır; yalnız ``in``/``not_in`` ile.
    Kişinin şirketi müşteri değilse liste boştur: koşul sağlanmaz (güvenli varsayılan)."""
    cond = normalize({"field": "company", "op": "in", "value": "$user.company"})
    types = {"company": "reference"}
    staff = UserAttributes("u1", (), None, ("c1", "c1alias"))
    assert evaluate(cond, {"company": "c1alias"}, types, staff) is True
    assert evaluate(cond, {"company": "c2"}, types, staff) is False
    assert evaluate(cond, {"company": None}, types, staff) is False
    assert evaluate(cond, {"company": "c1"}, types, UserAttributes("u2")) is False
    with pytest.raises(ConditionError, match="şirketi"):
        normalize({"field": "company", "op": "eq", "value": "$user.company"})
    assert "kişinin şirketi" in describe(cond, {"company": "Şirket"})


# ------------------------------------------------------------------ arama dizini süzgeci (T1.5, ADR-0102)
def _os_match(q, doc):
    """OpenSearch süzgeç anlamının küçük karşılığı (term, terms, exists, bool, match_all; anahtar sözcük alanı)."""
    if "match_all" in q:
        return True
    if "term" in q:
        ((f, v),) = q["term"].items()
        return doc.get(f) == v
    if "terms" in q:
        ((f, v),) = q["terms"].items()
        return doc.get(f) in v
    if "exists" in q:
        return q["exists"]["field"] in doc
    b = q["bool"]
    ok = all(_os_match(x, doc) for x in b.get("filter", [])) and not any(_os_match(x, doc) for x in b.get("must_not", []))
    if "should" in b:
        ok = ok and sum(_os_match(x, doc) for x in b["should"]) >= b.get("minimum_should_match", 1)
    return ok


def _doc(values):
    """Dizin belgesi gibi: boş değer tutulmaz, değer metne çevrilir (``search.ci_document``)."""
    return {k: str(v) for k, v in values.items() if v not in (None, "")}


def _indexed(name):
    return TYPES.get(name, "string") if name in ("support_group", "assigned_to", "used_for", "cpu_count",
                                                  "virtual", "company") else None


@pytest.mark.parametrize(("cond", "values", "user", "expected"),
                         [c for c in CASES if c[1] != {"used_for": "  "}])  # boşluk: SQL gibi boş sayılmaz
def test_search_filter_means_the_same_as_the_record_decision(cond, values, user, expected):
    q = compile_search(normalize(cond), _indexed, user)
    if "virtual" in str(cond):
        assert q is None  # mantıksal alan dizine inmez
        return
    assert q is not None and _os_match(q, _doc(values)) is expected


def test_search_filter_needs_every_field_in_the_index_and_is_safe_by_default():
    assert compile_search(normalize({"field": "os", "op": "eq", "value": "RHEL"}), _indexed, ME) is None
    assert compile_search(normalize({"any": [OWN_GROUP, {"field": "os", "op": "empty"}]}), _indexed, ME) is None
    assert compile_search(normalize(OWN_GROUP), _indexed, NOBODY) == {"bool": {"must_not": [{"match_all": {}}]}}
    q = compile_search(normalize({"field": "company", "op": "in", "value": "$user.company"}), _indexed,
                       UserAttributes("u1", (), None, ("c1", "c1alias")))
    assert q == {"terms": {"company": ["c1", "c1alias"]}}
    assert compile_search(normalize({"field": "cpu_count", "op": "in", "value": ["4", "x", 8]}), _indexed, ME) == {
        "terms": {"cpu_count": ["4", "8"]}}
