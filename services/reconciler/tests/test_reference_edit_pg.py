"""Referans verisinin elle girişi (C1.8b, F1-41, ADR-0090, göç 0089) — gerçek uzlaştırıcı ve PostgreSQL.

API isteği ``ingest.reference_edit``'e yazar; uzlaştırıcı satırı ``source = 'evren'`` ile yazar. ServiceNow'dan gelen
satır Evren'de değişmez; Evren satırını ServiceNow alımı ezmez; aynı adla ikinci satır açılmaz; satır silinmez, etkinlik
sütunu olan tabloda pasifleşir. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid

from psycopg.types.json import Jsonb
from test_store_pg import NOW, fetch, rec

from evren_reconciler import ReconcilerStore


def _request(conn, table, ref, action, values=None, reason="Sentetik sınama gerekçesi"):
    """İsteği API rolüyle yazar (yetki: yalnız istek sütunları), uzlaştırıcı rolüne döner."""
    conn.execute("SET ROLE evren_app_api")
    try:
        return conn.execute("""INSERT INTO ingest.reference_edit (table_name, ref_sys_id, action, values, reason,
                                                                  requested_by)
                               VALUES (%s, %s, %s, %s, %s, 'sinama') RETURNING sys_id""",
                            (table, ref, action, Jsonb(values or {}), reason)).fetchone()[0]
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def _status(conn, rid):
    return fetch(conn, "SELECT status, result_note FROM ingest.reference_edit WHERE sys_id = %s", rid)[0]


def test_reference_edits_create_update_deactivate_and_guard_servicenow_rows(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    loc, grp, sn_grp = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    as_reconciler.execute("RESET ROLE")
    as_reconciler.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (sn_grp, f"SN Grubu {tag}"))
    as_reconciler.execute("SET ROLE evren_app_reconciler")

    r1 = _request(as_reconciler, "cmn_location", loc, "create", {"name": f"DC {tag}", "city": "Ankara"})
    r2 = _request(as_reconciler, "sys_user_group", grp, "create", {"name": f"Evren Grubu {tag}", "email": "g@ornek.local"})
    r3 = _request(as_reconciler, "sys_user_group", uuid.uuid4().hex, "create", {"name": f"sn grubu {tag}"})  # aynı ad
    r4 = _request(as_reconciler, "sys_user_group", sn_grp, "update", {"email": "x@ornek.local"})  # ServiceNow satırı
    r5 = _request(as_reconciler, "cmn_location", loc, "deactivate")  # konumda etkinlik sütunu yok
    out = store.apply_reference_edits()
    assert len(out) == 5
    assert _status(as_reconciler, r1) == ("applied", f"DC {tag} eklendi")
    assert _status(as_reconciler, r2)[0] == "applied"
    assert _status(as_reconciler, r3) == ("rejected", f"Uygulanamadı: \"sn grubu {tag}\" adıyla kayıt zaten var")
    assert _status(as_reconciler, r4)[0] == "rejected" and "ServiceNow'da değiştirin" in _status(as_reconciler, r4)[1]
    assert _status(as_reconciler, r5) == ("rejected", "Uygulanamadı: bu tabloda kayıt pasifleştirilemez")
    assert fetch(as_reconciler, "SELECT name, city, source FROM ref.cmn_location WHERE sys_id = %s", loc) == [
        (f"DC {tag}", "Ankara", "evren")]
    assert fetch(as_reconciler, "SELECT email, source FROM ref.sys_user_group WHERE sys_id = %s", sn_grp) == [
        (None, "servicenow")]

    # Güncelleme yalnız gönderilen alanı yazar; alt konum üst konuma bağlanır; grup pasifleşir ve yeniden etkinleşir
    child = uuid.uuid4().hex
    r6 = _request(as_reconciler, "cmn_location", loc, "update", {"country": "TR"})
    r7 = _request(as_reconciler, "cmn_location", child, "create", {"name": f"DC {tag} / Salon A", "parent": loc})
    r8 = _request(as_reconciler, "sys_user_group", grp, "deactivate")
    store.apply_reference_edits()
    assert [_status(as_reconciler, r)[0] for r in (r6, r7, r8)] == ["applied"] * 3
    assert fetch(as_reconciler, "SELECT city, country FROM ref.cmn_location WHERE sys_id = %s", loc) == [("Ankara", "TR")]
    assert fetch(as_reconciler, "SELECT parent FROM ref.cmn_location WHERE sys_id = %s", child) == [(loc,)]
    assert fetch(as_reconciler, "SELECT active FROM ref.sys_user_group WHERE sys_id = %s", grp) == [(False,)]
    # Pasif grubun adı yeni kayda açıktır (ServiceNow'da da pasif satırın adı yeniden kullanılabilir)
    r9 = _request(as_reconciler, "sys_user_group", uuid.uuid4().hex, "create", {"name": f"EVREN GRUBU {tag}"})
    r10 = _request(as_reconciler, "sys_user_group", grp, "activate")
    store.apply_reference_edits()
    assert _status(as_reconciler, r9)[0] == "applied"
    assert _status(as_reconciler, r10) == ("applied", "Kayıt yeniden etkin")


def test_request_cannot_create_an_existing_id_or_write_invalid_values(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    sid = uuid.uuid4().hex
    tag = uuid.uuid4().hex[:6]
    r1 = _request(as_reconciler, "core_company", sid, "create", {"name": f"Şirket {tag}", "vendor": True})
    r2 = _request(as_reconciler, "core_company", sid, "create", {"name": f"Şirket {tag} 2"})
    r3 = _request(as_reconciler, "cmn_cost_center", uuid.uuid4().hex, "create",
                  {"name": f"MM {tag}", "manager": "x' OR 1=1"})
    r4 = _request(as_reconciler, "cmn_department", uuid.uuid4().hex, "update", {"name": "Yok"})
    store.apply_reference_edits()
    assert _status(as_reconciler, r1)[0] == "applied"
    assert _status(as_reconciler, r2) == ("rejected", "Uygulanamadı: bu kimlikle kayıt zaten var")
    assert _status(as_reconciler, r3)[0] == "rejected"  # sys_id biçimi alım doğrulamasıyla aynı
    assert _status(as_reconciler, r4) == ("rejected", "Uygulanamadı: kayıt bulunamadı")
    assert fetch(as_reconciler, "SELECT vendor, manufacturer, source FROM ref.core_company WHERE sys_id = %s", sid) == [
        (True, False, "evren")]


def test_servicenow_ingestion_does_not_overwrite_an_evren_location(as_reconciler, metadata):
    """Kaynak koruması konum, departman ve şirkete de uygulanır (göç 0089): ServiceNow aynı kimlikle gelse de Evren
    satırı kalır."""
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
