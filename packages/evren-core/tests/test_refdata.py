"""Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090): alan doğrulaması, CSV okuma ve CSV planı.

Veriler sentetiktir."""
from __future__ import annotations

from evren_core.refdata import MAX_CSV_ROWS, TABLES, clean_values, fold_name, parse_csv, plan_csv
from evren_core.reference import REFERENCE_TABLES

PEOPLE = {"ayse.kaya": "u-ayse"}
LOCATIONS = {"istanbul": "loc-ist"}


def resolve(table: str, key: str, value: str) -> str | None:
    if table == "sys_user" and key == "user_name":
        return PEOPLE.get(value.lower())
    if table == "cmn_location":
        return LOCATIONS.get(fold_name(value))
    if table == "core_company":
        return {"orneksirket": "co-1"}.get(fold_name(value))
    return None


def test_tables_are_the_five_reference_tables_and_columns_match_ingestion():
    assert set(TABLES) == {"sys_user_group", "cmn_location", "cmn_department", "cmn_cost_center", "core_company"}
    for t in TABLES.values():
        assert t.fields[0].name == "name"
        assert {f.name for f in t.fields} <= set(REFERENCE_TABLES[t.name].columns)  # alım ile aynı sütunlar
        assert t.can_deactivate == REFERENCE_TABLES[t.name].has_active  # pasifleştirme yalnız etkinlik sütunu varsa
        assert REFERENCE_TABLES[t.name].has_source  # Evren satırını ServiceNow ezmez


def test_clean_values_validates_types_resolves_references_and_clears_empty():
    grp = TABLES["sys_user_group"]
    values, errors = clean_values(grp, {"name": " Linux Ekibi ", "email": "Linux@Ornek.Local", "manager": "ayse.kaya"},
                                  creating=True, resolve=resolve)
    assert errors == [] and values == {"name": "Linux Ekibi", "email": "linux@ornek.local", "manager": "u-ayse"}
    _, errors = clean_values(grp, {"name": "X", "email": "yanlis", "manager": "yok.kimse", "owner": "z"},
                             creating=True, resolve=resolve)
    assert "Tanımsız alan: owner" in errors
    assert any(e.startswith("E-posta:") for e in errors) and any("\"yok.kimse\" bulunamadı" in e for e in errors)
    # Boş değer alanı temizler; ad boş olamaz; yeni kayıtta ad zorunlu
    values, errors = clean_values(grp, {"manager": ""}, creating=False, resolve=resolve)
    assert values == {"manager": None} and errors == []
    assert "Ad: boş olamaz" in clean_values(grp, {"name": "  "}, creating=False, resolve=resolve)[1]
    assert "Ad: zorunlu" in clean_values(grp, {"email": "a@b.c"}, creating=True, resolve=resolve)[1]
    assert any("en çok 100" in e for e in clean_values(grp, {"name": "x" * 101}, creating=True, resolve=resolve)[1])


def test_clean_values_reads_yes_no_in_turkish():
    co = TABLES["core_company"]
    values, errors = clean_values(co, {"name": "Örnek", "manufacturer": "Evet", "vendor": "hayır"}, creating=True,
                                  resolve=resolve)
    assert errors == [] and values["manufacturer"] is True and values["vendor"] is False
    assert any("evet ya da hayır" in e for e in clean_values(co, {"name": "Ö", "vendor": "belki"}, creating=True,
                                                               resolve=resolve)[1])


def test_parse_csv_accepts_turkish_labels_semicolons_and_bom():
    loc = TABLES["cmn_location"]
    rows, errors = parse_csv(loc, "﻿Ad;Şehir;Üst konum\nDC1;İstanbul;İstanbul\n;;\nDC2;Ankara;\n")
    assert errors == [] and rows == [{"name": "DC1", "city": "İstanbul", "parent": "İstanbul"},
                                     {"name": "DC2", "city": "Ankara", "parent": ""}]
    rows, errors = parse_csv(loc, "name,city,renk\nDC3,İzmir,mavi\n")
    assert errors == ["Tanınmayan sütun: renk"]
    assert parse_csv(loc, "Şehir\nİzmir\n")[1] == ["Ad (name) sütunu zorunlu"]
    assert parse_csv(loc, "  ")[1] == ["Dosya boş"]
    big = "Ad\n" + "".join(f"K{i}\n" for i in range(MAX_CSV_ROWS + 5))
    rows, errors = parse_csv(loc, big)
    assert len(rows) == MAX_CSV_ROWS and errors == [f"En çok {MAX_CSV_ROWS} satır"]


def test_plan_csv_creates_updates_and_adopts_locations():
    """Konumun yetkili kaynağı Evren'dir (ADR-0098): ServiceNow'dan gelen konum da güncellenir ve onaylanınca devralınır."""
    loc = TABLES["cmn_location"]
    existing = {
        "istanbul": ("loc-ist", "servicenow", {"full_name": None, "parent": None, "city": "İstanbul", "country": "TR"}),
        "izmir": ("loc-izm", "servicenow", {"full_name": None, "parent": None, "city": "İzmir", "country": "TR"}),
        "dc9": ("loc-dc9", "evren", {"full_name": None, "parent": None, "city": "Bursa", "country": None}),
        "dc8": ("loc-dc8", "evren", {"full_name": None, "parent": None, "city": "Kocaeli", "country": None}),
    }
    rows = [
        {"name": "Ankara", "city": "Ankara"},                          # yeni
        {"name": "Ankara / DC2", "parent": "Ankara"},                  # yeni; üst kaydı aynı dosyada
        {"name": "İSTANBUL", "city": "Istanbul"},                      # ServiceNow'dan gelmiş: devralınır
        {"name": "DC9", "city": "İzmir"},                              # Evren kaydı: güncellenir
        {"name": "DC8", "city": "Kocaeli"},                            # değişiklik yok
        {"name": "ankara", "city": "X"},                               # aynı dosyada tekrar
        {"name": "Kayıp", "parent": "Olmayan yer"},                    # üst kayıt bulunamadı
        {"name": "İzmir", "city": "İzmir"},                            # ServiceNow'dan gelmiş, değişiklik yok
    ]
    plan = plan_csv(loc, rows, existing, resolve)
    by = {p["row"]: p for p in plan}
    assert [by[i]["action"] for i in range(1, 9)] == ["create", "create", "update", "update", "unchanged",
                                                      "duplicate", "invalid", "unchanged"]
    assert by[2]["values"]["parent"] == "pending:ankara"  # API uygularken yeni kaydın kimliğine çevrilir
    assert by[3]["sys_id"] == "loc-ist" and by[3]["values"] == {"city": "Istanbul"} and by[3]["adopt"] is True
    assert by[4]["values"] == {"city": "İzmir"} and by[4]["sys_id"] == "loc-dc9" and by[4]["adopt"] is False
    assert by[8]["adopt"] is False  # değişmeyen satır devralınmaz
    assert by[5]["values"] == {} and by[7]["errors"] == ["Üst konum: \"Olmayan yer\" bulunamadı"]


def test_only_location_is_owned_by_evren_and_each_table_names_its_authority():
    """Kural 13: ana veri Evren'de oluşturulmaz; her tablo yetkili kaynağını söyler, kaynağı başka olan tabloda CSV
    planı kaynaktaki kaydı "dokunulmaz" sayar (API zaten 409 döner; savunma derinliği)."""
    assert [t.name for t in TABLES.values() if t.evren_owned] == ["cmn_location"]
    assert TABLES["sys_user_group"].authority.startswith("Kurum dizini (Entra ID")
    assert TABLES["core_company"].authority == "ServiceNow (ileride CRM)"
    grp = TABLES["sys_user_group"]
    plan = plan_csv(grp, [{"name": "Ağ Ekibi", "email": "ag@ornek.local"}],
                    {"ag ekibi": ("g-1", "servicenow", {"email": None, "manager": None})}, resolve)
    assert plan[0]["action"] == "servicenow" and "Entra ID" in plan[0]["errors"][0]
