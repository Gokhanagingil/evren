"""Referans verisinin elle girişi (C1.8b, ADR-0090, göç 0089) ve ana veri yetkisi (M1.1, ADR-0098, göç 0095) —
gerçek uzlaştırıcı ve PostgreSQL.

API isteği ``ingest.reference_edit``'e "onay bekliyor" durumuyla yazar; isteği açan değil başka bir kişi
``ingest.decide_reference_edit`` ile onaylar; uzlaştırıcı yalnız onaylanmış isteği uygular. Yetkili kaynağı Evren olan
tek tablo konumdur: ServiceNow'dan gelen konum onaylı ilk düzenlemede devralınır ve alım onu artık ezmez. Öteki
tablolarda yalnız ADR-0090'dan kalan Evren satırının etkinliği değişir. Her test geri alınan bir işlemde çalışır.
Veriler sentetiktir.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_store_pg import NOW, fetch, rec

from evren_reconciler import ReconcilerStore

MASTER_DATA = ("ALTER TABLE ingest.reference_edit ADD CONSTRAINT reference_edit_master_data "
               "CHECK (table_name = 'cmn_location' OR action IN ('deactivate', 'activate')) NOT VALID")


def _as(conn, role):
    conn.execute("RESET ROLE" if role is None else f"SET ROLE {role}")


def _request(conn, table, ref, action, values=None, reason="Sentetik sınama gerekçesi", *, approve=True):
    """İsteği API rolüyle yazar (yetki: yalnız istek sütunları); ``approve`` ise başka bir kişi onaylar."""
    _as(conn, "evren_app_api")
    try:
        rid = conn.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason,
                                                                 requested_by)
                              VALUES (%s, %s, %s, %s, %s, 'giren') RETURNING sys_id""",
                           (table, ref, action, Jsonb(values or {}), reason)).fetchone()[0]
        if approve:
            conn.execute("SELECT ingest.decide_reference_edit(%s, 'onaylayan', true, NULL)", (rid,))
        return rid
    finally:
        _as(conn, "evren_app_reconciler")


def _legacy_request(conn, table, ref, action, values):
    """Göç 0095'in kısıtından önce açılmış, onaylı sayılan istek. Kısıt geri alınan işlemde kaldırılır; çağıran
    uzlaştırıcıyı çalıştırdıktan sonra ``_restore_constraint`` ile geri koyar."""
    _as(conn, None)
    conn.execute("ALTER TABLE ingest.reference_edit DROP CONSTRAINT IF EXISTS reference_edit_master_data")
    rid = conn.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason, requested_by,
                                                             status)
                          VALUES (%s, %s, %s, %s, 'Eski dönem isteği gerekçesi', 'eski', 'pending') RETURNING sys_id""",
                       (table, ref, action, Jsonb(values))).fetchone()[0]
    _as(conn, "evren_app_reconciler")
    return rid


def _restore_constraint(conn):
    _as(conn, None)
    conn.execute(MASTER_DATA)
    _as(conn, "evren_app_reconciler")


def _status(conn, rid):
    return fetch(conn, "SELECT status, result_note FROM ingest.reference_edit WHERE sys_id = %s", rid)[0]


def _insert(conn, sql, *params):
    _as(conn, None)
    conn.execute(sql, params)
    _as(conn, "evren_app_reconciler")


def test_location_is_written_only_after_approval_and_servicenow_rows_are_adopted(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    loc, sn_loc, waiting = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    _insert(as_reconciler, "INSERT INTO ref.cmn_location (sys_id, name, city) VALUES (%s, %s, 'Ankara')", sn_loc, f"SN {tag}")

    r1 = _request(as_reconciler, "cmn_location", loc, "create", {"name": f"DC {tag}", "city": "Ankara"})
    r2 = _request(as_reconciler, "cmn_location", waiting, "create", {"name": f"Bekleyen {tag}"}, approve=False)
    r3 = _request(as_reconciler, "cmn_location", uuid.uuid4().hex, "create", {"name": f"Dc—{tag}"})  # aynı anahtar (ayraç farkı)
    r4 = _request(as_reconciler, "cmn_location", loc, "deactivate")  # konumun etkinlik alanı yok
    r5 = _request(as_reconciler, "cmn_location", sn_loc, "update", {"city": "İzmir"})  # ServiceNow satırı devralınır
    out = store.apply_reference_edits()
    assert len(out) == 4  # onay bekleyen uygulanmaz
    assert _status(as_reconciler, r1) == ("applied", f"DC {tag} eklendi")
    assert _status(as_reconciler, r2) == ("proposed", None)
    assert fetch(as_reconciler, "SELECT count(*) FROM ref.cmn_location WHERE sys_id = %s", waiting) == [(0,)]
    assert _status(as_reconciler, r3) == ("rejected", f"Uygulanamadı: \"Dc—{tag}\" adıyla kayıt zaten var (\"DC {tag}\")")
    assert _status(as_reconciler, r4) == ("rejected", "Uygulanamadı: bu tabloda kayıt pasifleştirilemez")
    assert _status(as_reconciler, r5) == ("applied", f"SN {tag} güncellendi (city); kayıt ServiceNow'dan Evren'e devralındı")
    assert fetch(as_reconciler, "SELECT name, city, source FROM ref.cmn_location WHERE sys_id = ANY(%s) ORDER BY name",
                 [loc, sn_loc]) == [(f"DC {tag}", "Ankara", "evren"), (f"SN {tag}", "İzmir", "evren")]

    # Devralınan konumu ServiceNow alımı artık ezmez
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    res = store.apply(rec("ServiceNow", sn_loc, run, cls="cmn_location", name=f"SN {tag}", city="Bursa"))
    assert res.outcome == "reference_protected"
    assert fetch(as_reconciler, "SELECT city FROM ref.cmn_location WHERE sys_id = %s", sn_loc) == [("İzmir",)]

    # Güncelleme yalnız gönderilen alanı yazar; alt konum üst konuma bağlanır
    child = uuid.uuid4().hex
    r6 = _request(as_reconciler, "cmn_location", loc, "update", {"country": "TR"})
    r7 = _request(as_reconciler, "cmn_location", child, "create", {"name": f"DC {tag} / Salon A", "parent": loc})
    store.apply_reference_edits()
    assert [_status(as_reconciler, r)[0] for r in (r6, r7)] == ["applied"] * 2
    assert fetch(as_reconciler, "SELECT city, country FROM ref.cmn_location WHERE sys_id = %s", loc) == [("Ankara", "TR")]
    assert fetch(as_reconciler, "SELECT parent FROM ref.cmn_location WHERE sys_id = %s", child) == [(loc,)]


def test_source_owned_tables_only_change_activity_of_legacy_evren_rows(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    legacy, sn_grp = uuid.uuid4().hex, uuid.uuid4().hex
    _insert(as_reconciler, "INSERT INTO ref.sys_user_group (sys_id, name, source) VALUES (%s, %s, 'evren')",
            legacy, f"Eski Grup {tag}")
    _insert(as_reconciler, "INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", sn_grp, f"SN Grubu {tag}")

    r1 = _request(as_reconciler, "sys_user_group", legacy, "deactivate")
    r2 = _request(as_reconciler, "sys_user_group", sn_grp, "deactivate")
    store.apply_reference_edits()
    assert _status(as_reconciler, r1) == ("applied", "Kayıt pasifleştirildi")
    assert _status(as_reconciler, r2) == ("rejected", "Uygulanamadı: kaynaktan gelen kayıt Evren'de değişmez; "
                                                      "yetkili kaynağında değiştirin")
    r3 = _request(as_reconciler, "sys_user_group", legacy, "activate")
    store.apply_reference_edits()
    assert _status(as_reconciler, r3) == ("applied", "Kayıt yeniden etkin")
    assert fetch(as_reconciler, "SELECT sys_id, active FROM ref.sys_user_group WHERE sys_id = ANY(%s) ORDER BY name",
                 [legacy, sn_grp]) == [(legacy, True), (sn_grp, True)]

    # Veritabanı yeni oluşturma ve düzenlemeyi kabul etmez (kural 13)
    _as(as_reconciler, "evren_app_api")
    for table, action in (("sys_user_group", "create"), ("core_company", "create"), ("cmn_department", "update"),
                          ("cmn_cost_center", "update")):
        with pytest.raises(psycopg.errors.CheckViolation, match="reference_edit_master_data"), as_reconciler.transaction():
            as_reconciler.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason,
                                                                        requested_by)
                                     VALUES (%s, %s, %s, %s, 'Sentetik sınama gerekçesi', 'giren')""",
                                  (table, uuid.uuid4().hex, action, Jsonb({"name": f"Yeni {tag}"})))
    _as(as_reconciler, "evren_app_reconciler")
    # ADR-0090 döneminden kalmış onaylı oluşturma ve düzenleme isteği de uygulanmaz (uzlaştırıcıda savunma derinliği)
    r4 = _legacy_request(as_reconciler, "core_company", uuid.uuid4().hex, "create", {"name": f"Şirket {tag}"})
    r5 = _legacy_request(as_reconciler, "sys_user_group", legacy, "update", {"email": "g@ornek.local"})
    store.apply_reference_edits()
    _restore_constraint(as_reconciler)
    for rid in (r4, r5):
        assert _status(as_reconciler, rid) == (
            "rejected", "Uygulanamadı: ana veri yetkili kaynağından gelir; Evren'de oluşturulmaz ve değiştirilmez")
    assert fetch(as_reconciler, "SELECT count(*) FROM ref.core_company WHERE name = %s", f"Şirket {tag}") == [(0,)]


def test_four_eyes_is_enforced_by_the_database(as_reconciler, metadata):
    loc = uuid.uuid4().hex
    rid = _request(as_reconciler, "cmn_location", loc, "create", {"name": f"Dört göz {loc[:6]}"}, approve=False)
    _as(as_reconciler, "evren_app_api")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="kendi isteğini"), as_reconciler.transaction():
            as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, 'giren', true, NULL)", (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
            as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, '  ', true, NULL)", (rid,))
        with pytest.raises(psycopg.errors.CheckViolation, match="gerekçe"), as_reconciler.transaction():
            as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, 'onaylayan', false, 'kısa')", (rid,))
        with pytest.raises(psycopg.errors.NoDataFound), as_reconciler.transaction():
            as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, 'onaylayan', true, NULL)", (uuid.uuid4().hex,))
        # API durumu doğrudan yazamaz; onayı yalnız işlev verir
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
            as_reconciler.execute("UPDATE ingest.reference_edit SET status = 'pending' WHERE sys_id = %s", (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
            as_reconciler.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason,
                                                                        requested_by, status)
                                     VALUES ('cmn_location', %s, 'create', '{"name": "x"}', 'Onaylı açılış denemesi',
                                             'giren', 'pending')""", (uuid.uuid4().hex,))
        assert as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, 'onaylayan', false, %s)",
                                     (rid, "Konum adı kurum standardına uymuyor")).fetchone() == ("declined",)
        with pytest.raises(psycopg.errors.CheckViolation, match="onay beklemiyor"), as_reconciler.transaction():
            as_reconciler.execute("SELECT ingest.decide_reference_edit(%s, 'onaylayan', true, NULL)", (rid,))
    finally:
        _as(as_reconciler, "evren_app_reconciler")
    assert fetch(as_reconciler, "SELECT status, decided_by, decision_note, result_note, applied_at IS NOT NULL "
                                "FROM ingest.reference_edit WHERE sys_id = %s", rid) == [
        ("declined", "onaylayan", "Konum adı kurum standardına uymuyor", "Onaylanmadı", True)]
    # Karar veren isteği açan olamaz: sahip rolü de kısıtı aşamaz
    _as(as_reconciler, None)
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        as_reconciler.execute("UPDATE ingest.reference_edit SET decided_by = requested_by WHERE sys_id = %s", (rid,))
    _as(as_reconciler, "evren_app_reconciler")


def test_request_cannot_create_an_existing_id_or_write_invalid_values(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    sid = uuid.uuid4().hex
    tag = uuid.uuid4().hex[:6]
    r1 = _request(as_reconciler, "cmn_location", sid, "create", {"name": f"Konum {tag}", "country": "TR"})
    r2 = _request(as_reconciler, "cmn_location", sid, "create", {"name": f"Konum {tag} 2"})
    r3 = _request(as_reconciler, "cmn_location", uuid.uuid4().hex, "create", {"name": f"Bozuk {tag}", "parent": "x' OR 1=1"})
    r4 = _request(as_reconciler, "cmn_location", uuid.uuid4().hex, "update", {"city": "Yok"})
    store.apply_reference_edits()
    assert _status(as_reconciler, r1)[0] == "applied"
    assert _status(as_reconciler, r2) == ("rejected", "Uygulanamadı: bu kimlikle kayıt zaten var")
    assert _status(as_reconciler, r3)[0] == "rejected"  # sys_id biçimi alım doğrulamasıyla aynı
    assert _status(as_reconciler, r4) == ("rejected", "Uygulanamadı: kayıt bulunamadı")
    assert fetch(as_reconciler, "SELECT country, source FROM ref.cmn_location WHERE sys_id = %s", sid) == [("TR", "evren")]


def test_servicenow_ingestion_does_not_overwrite_an_evren_location(as_reconciler, metadata):
    """Kaynak koruması (göç 0089): ServiceNow aynı kimlikle gelse de Evren satırı kalır."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    loc = uuid.uuid4().hex
    rid = _request(as_reconciler, "cmn_location", loc, "create", {"name": f"Evren DC {loc[:6]}", "city": "Bursa"})
    store.apply_reference_edits()
    assert _status(as_reconciler, rid)[0] == "applied"
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    res = store.apply(rec("ServiceNow", loc, run, cls="cmn_location", name="SN adı", city="İzmir"))
    assert res.outcome == "reference_protected"
    assert fetch(as_reconciler, "SELECT name, city, source FROM ref.cmn_location WHERE sys_id = %s", loc) == [
        (f"Evren DC {loc[:6]}", "Bursa", "evren")]


def _ci_from_servicenow(store, run, name, **attrs):
    key = uuid.uuid4().hex
    res = store.apply(rec("ServiceNow", key, run, name=name, **attrs))
    return res.ci_sys_id


def test_duplicate_group_is_mapped_to_its_canonical_and_cis_follow(as_reconciler, metadata):
    """ADR-0099: ServiceNow'daki mükerrer grup ("AG EKIBI") Evren'de kanonik gruba ("Ağ Ekibi") eşlenir; kaynak satırı
    değişmez, CI'lar kanonik gruba çözülür, eşleme kaldırılınca geri döner."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    canon, dup, other = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    _insert(as_reconciler, "INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s), (%s, %s), (%s, %s)",
            canon, f"Ağ Ekibi {tag}", dup, f"AG EKIBI {tag}", other, f"Sunucu Ekibi {tag}")
    assert fetch(as_reconciler, "SELECT count(DISTINCT name_key) FROM ref.sys_user_group WHERE sys_id = ANY(%s)",
                 [canon, dup]) == [(1,)]
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = _ci_from_servicenow(store, run, f"alias-{tag}", support_group=dup, assignment_group=dup)
    assert fetch(as_reconciler, "SELECT support_group FROM cmdb.cmdb_ci WHERE sys_id = %s", ci) == [(dup,)]

    rid = _request(as_reconciler, "sys_user_group", dup, "alias", {"canonical": canon})
    store.apply_reference_edits()
    status, note = _status(as_reconciler, rid)
    assert status == "applied" and note.endswith("kanonik kaydına eşlendi; 2 CI yeniden uzlaştırılacak")
    assert fetch(as_reconciler, "SELECT name, canonical, source FROM ref.sys_user_group WHERE sys_id = %s", dup) == [
        (f"AG EKIBI {tag}", canon, "servicenow")]                  # kaynak satırı yerinde, yalnız eşlendi
    store.apply_rule_rollouts(max_batches=50)
    assert fetch(as_reconciler, "SELECT support_group, assignment_group FROM cmdb.cmdb_ci WHERE sys_id = %s", ci) == [
        (canon, canon)]
    winner = fetch(as_reconciler, """SELECT winners -> 'support_group' ->> 'normalized_from'
                                       FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s""", ci)
    assert winner == [(dup,)]                                       # "bu değer nereden geldi?": kaynağın yazdığı takma ad
    # Yeni gelen kayıt da doğrudan kanonik gruba çözülür
    ci2 = _ci_from_servicenow(store, run, f"alias2-{tag}", support_group=dup)
    assert fetch(as_reconciler, "SELECT support_group FROM cmdb.cmdb_ci WHERE sys_id = %s", ci2) == [(canon,)]

    # Zincir yok: kanonik kayıt takma ad olamaz, takma adı olan kayıt başka yere eşlenemez, kayıt kendine eşlenemez
    r1 = _request(as_reconciler, "sys_user_group", other, "alias", {"canonical": dup})
    r2 = _request(as_reconciler, "sys_user_group", canon, "alias", {"canonical": other})
    r3 = _request(as_reconciler, "sys_user_group", other, "alias", {"canonical": other})
    store.apply_reference_edits()
    assert "kendisi bir takma ad" in _status(as_reconciler, r1)[1]
    assert "takma adlar var" in _status(as_reconciler, r2)[1]
    assert _status(as_reconciler, r3) == ("rejected", "Uygulanamadı: kayıt kendine eşlenemez")

    # Eşleme kaldırılınca kaynağın yazdığı grup geri gelir
    r4 = _request(as_reconciler, "sys_user_group", dup, "unalias")
    store.apply_reference_edits()
    assert _status(as_reconciler, r4)[0] == "applied"
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    store.apply_rule_rollouts(max_batches=50)
    assert fetch(as_reconciler, "SELECT support_group FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s)", [ci, ci2]) == [
        (dup,), (dup,)]


def test_duplicate_company_no_longer_blocks_manufacturer_resolution(as_reconciler, metadata):
    """Mükerrer şirket ("Arçelik A.Ş." ve "ARCELIK") üretici adını belirsiz yapıyordu; eşlenince ad kanonik kayda
    çözülür ve üreticisi düşmüş CI yeniden uzlaştırılır."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    canon, dup = uuid.uuid4().hex, uuid.uuid4().hex
    _insert(as_reconciler, "INSERT INTO ref.core_company (sys_id, name, manufacturer) VALUES (%s, %s, true), (%s, %s, true)",
            canon, f"Kuzey{tag} Elektronik A.Ş.", dup, f"KUZEY{tag} ELEKTRONIK")
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = _ci_from_servicenow(store, run, f"maker-{tag}", manufacturer=f"Kuzey{tag} Elektronik")
    assert fetch(as_reconciler, "SELECT manufacturer FROM cmdb.cmdb_ci WHERE sys_id = %s", ci) == [(None,)]
    rid = _request(as_reconciler, "core_company", dup, "alias", {"canonical": canon})
    store.apply_reference_edits()
    assert _status(as_reconciler, rid)[0] == "applied"
    store.apply_rule_rollouts(max_batches=200, batch=200)
    assert fetch(as_reconciler, "SELECT manufacturer FROM cmdb.cmdb_ci WHERE sys_id = %s", ci) == [(canon,)]


def test_company_customer_flag_and_parent_come_from_servicenow(as_reconciler, metadata):
    """M1.3 (ADR-0100): ServiceNow core_company'nin customer ve parent alanları alımla gelir; bayrağı göndermeyen eski
    kayıt NOT NULL sütunu boşaltmaya çalışmaz (öntanım "hayır" kalır)."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    holding, sub, old = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    assert store.apply(rec("ServiceNow", holding, run, cls="core_company", name="Örnek Holding A.Ş.",
                           customer="true")).outcome == "reference"
    assert store.apply(rec("ServiceNow", sub, run, cls="core_company", name="Örnek Holding Bilişim A.Ş.",
                           customer="true", parent=holding)).outcome == "reference"
    assert store.apply(rec("ServiceNow", old, run, cls="core_company", name="Eski Tedarikçi",
                           vendor="true")).outcome == "reference"
    rows = fetch(as_reconciler, "SELECT sys_id, customer, parent, vendor FROM ref.core_company WHERE sys_id = ANY(%s)",
                 [holding, sub, old])
    assert sorted(rows) == sorted([(holding, True, None, False), (sub, True, holding, False), (old, False, None, True)])
    # Bayrak ServiceNow'da kalkınca Evren'de de kalkar; üst şirket kendisi olamaz
    store.apply(rec("ServiceNow", sub, run, cls="core_company", name="Örnek Holding Bilişim A.Ş.", customer="false",
                    parent=holding, observed=NOW + timedelta(minutes=1)))
    assert fetch(as_reconciler, "SELECT customer FROM ref.core_company WHERE sys_id = %s", sub) == [(False,)]
    _as(as_reconciler, None)
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        as_reconciler.execute("UPDATE ref.core_company SET parent = sys_id WHERE sys_id = %s", (holding,))
    _as(as_reconciler, "evren_app_reconciler")
