"""Seçim listelerinin panelden yönetimi (C1.8b, F1-41, ADR-0090): değer ekleme, etiket ve sıra, kullanımdan kaldırma,
eşlenen eski değerler; kod ve üst değer değişmez. Kategori ve alt kategori seçim listesi (alt kategori kategoriye bağlı)."""
from __future__ import annotations

import pytest

from evren_core import rule_center
from evren_core.changeset import Change, ChangeError, apply_changes, describe
from evren_core.metadata import generate_seed_sql, validate


def _mod(element, **payload):
    return Change("modify_choice", "cmdb_ci", element, payload)


def _values(md, element):
    return md.choice_list("cmdb_ci", element)["values"]


def _v(md, element, value):
    return next(v for v in _values(md, element) if str(v["value"]) == value)


def test_category_and_subcategory_are_dependent_choice_lists(metadata):
    fields = metadata.fields_of("cmdb_ci")
    assert fields["category"]["choice"] and fields["subcategory"]["choice"]
    assert fields["category"]["type"] == "string"  # ServiceNow'da metin alanı; liste Evren uzantısı
    sub = metadata.choice_list("cmdb_ci", "subcategory")
    assert sub["depends_on"] == "category"
    cats = {v["value"] for v in _values(metadata, "category")}
    assert {"Hardware", "Software", "Network"} <= cats
    assert all(v["dependent_value"] in cats for v in sub["values"])
    assert _v(metadata, "subcategory", "Computer")["dependent_value"] == "Hardware"


def test_label_sequence_and_deactivation_change_but_the_code_never_does(metadata):
    new = apply_changes(metadata, [_mod("used_for", value="Demonstration", label_tr="Gösterim", inactive=True),
                                   _mod("used_for", value="Training", sequence=0)])
    demo = _v(new, "used_for", "Demonstration")
    assert demo["label_tr"] == "Gösterim" and demo["inactive"] is True and demo["label"] == "Demonstration"
    assert _values(new, "used_for")[0]["value"] == "Training"  # sıra görüntü sırasıdır
    assert [v["sequence"] for v in _values(new, "used_for")] == sorted(v["sequence"] for v in _values(new, "used_for"))
    back = apply_changes(new, [_mod("used_for", value="Demonstration", inactive=False)])
    assert "inactive" not in _v(back, "used_for", "Demonstration")
    sql = generate_seed_sql(new)
    assert "'Demonstration', 'Demonstration', 'Gösterim'" in sql and ", true) ON CONFLICT (name, element, value)" in sql
    assert "kullanımdan kaldırılır" in describe(_mod("used_for", value="Demonstration", inactive=True))


@pytest.mark.parametrize(("payload", "fragment"), [
    ({"value": "Production", "new_value": "Prod"}, "kod ve üst değer değiştirilemez"),
    ({"value": "Production", "dependent_value": "x"}, "kod ve üst değer değiştirilemez"),
    ({"value": "Yok"}, "listede böyle bir değer yok"),
    ({"value": "Production"}, "değişecek bir şey verilmedi"),
    ({"value": "Production", "label_tr": ""}, "etiket 1–80"),
    ({"value": "Production", "sequence": -1}, "sıra 0–100000"),
    ({"value": "Production", "inactive": "evet"}, "true/false"),
    ({"value": "Production", "aliases": ["Test"]}, "listede ayrı bir değer"),
])
def test_modify_choice_rejects_meaning_changes_and_bad_values(metadata, payload, fragment):
    with pytest.raises(ChangeError, match=fragment):
        apply_changes(metadata, [Change("modify_choice", "cmdb_ci", "used_for", payload)])


def test_aliases_map_old_spellings_to_one_value_only(metadata):
    new = apply_changes(metadata, [_mod("subcategory", value="Computer", aliases=["Server", "Sunucu", " Server "])])
    assert _v(new, "subcategory", "Computer")["aliases"] == ["Server", "Sunucu"]
    assert new.choice_aliases()[("cmdb_ci", "subcategory")] == {"server": "Computer", "sunucu": "Computer"}
    with pytest.raises(ChangeError, match="zaten \"Computer\" değerine eşli"):
        apply_changes(new, [_mod("subcategory", value="Storage", aliases=["SUNUCU"])])
    with pytest.raises(ChangeError, match="eşlenen eski değeri"):
        apply_changes(new, [Change("add_choice", "cmdb_ci", "subcategory",
                                   {"value": "Sunucu", "label_tr": "Sunucu", "dependent_value": "Hardware"})])
    cleared = apply_changes(new, [_mod("subcategory", value="Computer", aliases=[])])
    assert "aliases" not in _v(cleared, "subcategory", "Computer") and cleared.choice_aliases() == {}


def test_add_choice_needs_the_parent_value_on_a_dependent_list(metadata):
    new = apply_changes(metadata, [Change("add_choice", "cmdb_ci", "subcategory",
                                          {"value": "Rack", "label_tr": "Kabin", "dependent_value": "Hardware"})])
    rack = _v(new, "subcategory", "Rack")
    assert rack["dependent_value"] == "Hardware" and rack["sequence"] == max(v["sequence"] for v in _values(new, "subcategory"))
    with pytest.raises(ChangeError, match="geçerli bir üst değer"):
        apply_changes(metadata, [Change("add_choice", "cmdb_ci", "subcategory", {"value": "Rack", "label_tr": "Kabin"})])
    with pytest.raises(ChangeError, match="bağımlı değil"):
        apply_changes(metadata, [Change("add_choice", "cmdb_ci", "used_for",
                                        {"value": "Lab", "label_tr": "Laboratuvar", "dependent_value": "Hardware"})])
    assert "üst değer \"Hardware\"" in describe(Change("add_choice", "cmdb_ci", "subcategory",
                                                      {"value": "Rack", "label_tr": "Kabin", "dependent_value": "Hardware"}))


def test_validator_rejects_bad_aliases_and_flags(metadata):
    import copy

    md = copy.deepcopy(metadata)
    used = md.choice_list("cmdb_ci", "used_for")["values"]
    used[0]["aliases"] = ["Test"]          # listedeki başka değer
    used[1]["inactive"] = "evet"
    used[2]["aliases"] = ["prod-x"]
    used[3]["aliases"] = ["PROD-X"]        # iki değere eşli
    errors = validate(md).errors
    assert any("listedeki başka bir değerle aynı" in e for e in errors)
    assert any("inactive true/false" in e for e in errors)
    assert any("iki ayrı değere eşlenmiş" in e for e in errors)


def test_alias_change_is_fingerprinted_and_scoped_to_the_old_values(metadata):
    old = rule_center.reconcile_fingerprints(metadata)
    assert "norm:choice.cmdb_ci.subcategory" in old
    new_md = apply_changes(metadata, [_mod("subcategory", value="Computer", aliases=["Server", "Sunucu"]),
                                      _mod("used_for", value="Training", label_tr="Eğitim ortamı")])
    new = rule_center.reconcile_fingerprints(new_md)
    changed = {k for k in new if old.get(k) != new[k]}
    assert changed == {"norm:choice.cmdb_ci.subcategory"}  # etiket değişimi uzlaştırmayı etkilemez
    scope = rule_center.alias_scope(new_md, old, new)
    assert scope == [{"table": "cmdb_ci", "field": "subcategory", "storage": "column", "values": ["Server", "Sunucu"]}]
    assert rule_center.alias_scope(new_md, {}, new) == []  # ilk çalıştırma: temel çizgi
    assert rule_center.rollout_scope(old, new) == ([], [])


def test_choice_change_is_reversible_and_targets_one_value(metadata):
    """K1.4 deseni: seçim değerinin etiketi, sırası, kullanımı ve eşlemesi önceki hâline döner (kod aynı)."""
    from evren_core.changeset import inverse_changes, rule_target

    changes = [_mod("subcategory", value="Computer", aliases=["Sunucu"], sequence=5),
               _mod("used_for", value="Training", label_tr="Eğitim ortamı", inactive=True)]
    after = apply_changes(metadata, changes)
    back = inverse_changes(metadata, changes)
    assert back is not None and [c.payload["value"] for c in back] == ["Training", "Computer"]
    assert back[0].payload == {"value": "Training", "label_tr": _v(metadata, "used_for", "Training")["label_tr"],
                               "inactive": False}
    position = [v["value"] for v in _values(metadata, "subcategory")].index("Computer")
    assert back[1].payload["aliases"] == [] and back[1].payload["sequence"] == (position + 1) * 10  # varsayılan sıra
    restored = apply_changes(after, back)
    for element in ("subcategory", "used_for"):
        assert [(v["value"], v.get("label_tr"), v.get("inactive"), v.get("aliases")) for v in _values(restored, element)] \
            == [(v["value"], v.get("label_tr"), v.get("inactive"), v.get("aliases")) for v in _values(metadata, element)]
    assert rule_target(changes[0]) == ("choice", "cmdb_ci", "subcategory", "Computer")
    # Değer eklemenin tersi yok: karışık set geri alınamaz (değer silinmez)
    assert inverse_changes(metadata, [*changes, Change("add_choice", "cmdb_ci", "used_for",
                                                         {"value": "Lab", "label_tr": "Laboratuvar"})]) is None


def test_free_text_field_becomes_a_choice_list_only_for_evren_fields(metadata):
    """M1.5 (F1-48): Evren'in u_ metin alanı seçim listesine çevrilir; yazımlar aynı sette değere eşlenir. ServiceNow
    alanı, metin olmayan alan, zaten seçim listeli alan çevrilmez; seçim listesi kaldırılamaz."""
    from evren_core.model_view import model_view

    add = Change("add_field", "cmdb_ci_server", "u_bulundugu_yer", {"type": "string", "label_tr": "Bulunduğu yer"})
    num = Change("add_field", "cmdb_ci_server", "u_adet", {"type": "integer", "label_tr": "Adet"})
    md = apply_changes(metadata, [add, num])
    conv = [Change("modify_field", "cmdb_ci_server", "u_bulundugu_yer", {"choice": True}),
            Change("add_choice", "cmdb_ci_server", "u_bulundugu_yer", {"value": "lobi", "label_tr": "Lobi"}),
            Change("modify_choice", "cmdb_ci_server", "u_bulundugu_yer", {"value": "lobi", "aliases": ["Lobi", "LOBİ"]})]
    out = apply_changes(md, conv)
    assert out.fields_of("cmdb_ci_server")["u_bulundugu_yer"]["choice"] is True
    assert set(out.choice_aliases()[("cmdb_ci_server", "u_bulundugu_yer")].values()) == {"lobi"}  # yazımlar → "lobi"
    assert "seçim listesine çevrilir" in describe(conv[0])
    for change, fragment in (
            (Change("modify_field", "cmdb_ci", "name", {"choice": True}), "kalıtılan alan|u_ önekli"),
            (Change("modify_field", "cmdb_ci_server", "u_adet", {"choice": True}), "u_ önekli metin"),
            (Change("modify_field", "cmdb_ci_server", "u_bulundugu_yer", {"choice": False}), "kaldırılamaz")):
        with pytest.raises(ChangeError, match=fragment):
            apply_changes(md, [change])
    with pytest.raises(ChangeError, match="zaten seçim listeli"):
        apply_changes(out, [conv[0]])
    # Değeri henüz olmayan seçim listesi Değer listeleri'nde boş liste olarak görünür
    empty = apply_changes(md, conv[:1])
    view = model_view(empty)
    entry = next(c for c in view["choices"] if c["element"] == "u_bulundugu_yer")
    assert entry["empty"] is True and entry["values"] == [] and entry["label_tr"] == "Bulunduğu yer"
    assert view["stats"]["choice_lists"] == len(metadata.choices) + 1
    assert not any(c.get("empty") for c in model_view(metadata)["choices"])
