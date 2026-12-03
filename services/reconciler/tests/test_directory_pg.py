"""Kurum dizininin alımı (M1.4, F1-42, ADR-0101; göç 0098) — gerçek uzlaştırıcı ve PostgreSQL.

Dizin rolündeki kaynak (EntraID) kişi, grup ve üyeliğin yetkili kaynağıdır (kural 13). Kişi Entra nesne kimliğiyle,
yoksa kullanıcı adıyla ServiceNow'dan gelmiş satırı devralır (sys_id korunur); grup yalnız bağlanmış dizin grup
kimliğiyle eşlenir; üyelik grup ve kişiyle çözülür. Görülmeyen dizin satırı pasifleşir ya da kalkar; ServiceNow alımı
devralınmış satırı ezmez; Evren'in üyeliği korunur. Replika ServiceNow karşılığını ``ref.sn_counterpart`` ile bulur.
Her test geri alınan bir işlemde çalışır; veriler sentetiktir, canlı Entra kabulü değildir.
"""
from __future__ import annotations

import uuid

from test_store_pg import fetch, rec

from evren_core.reference import directory_sys_id
from evren_reconciler import ReconcilerStore

U1, U2, U3, U4, U8, U9 = (f"1a2b3c4d-000{i}-4a00-8000-00000000e00{i}" for i in (1, 2, 3, 4, 8, 9))
G1, G2 = "2b3c4d5e-0001-4b00-8000-00000000f001", "2b3c4d5e-0002-4b00-8000-00000000f002"
SN_USER, SN_CONFLICT = "d1000000000000000000000000000001", "d1000000000000000000000000000002"
SN_GROUP, SN_GROUP_AG = "d2000000000000000000000000000001", "d2000000000000000000000000000002"
SN_MEMBER, EVREN_MEMBER = "d3000000000000000000000000000001", "d3000000000000000000000000000002"
DEPT, CUSTOMER = "d4000000000000000000000000000001", "d5000000000000000000000000000001"
DS = "EntraID"


def _seed(conn, tag):
    conn.execute("RESET ROLE")
    conn.execute("INSERT INTO ref.cmn_department (sys_id, name) VALUES (%s, %s)", (DEPT, f"Altyapı {tag}"))
    conn.execute("""INSERT INTO ref.sys_user (sys_id, user_name, name, email, department, source) VALUES
                    (%s, %s, 'Ayşe (SN)', 'ayse.sn@ornek.local', %s, 'servicenow'),
                    (%s, %s, 'Çakışan', NULL, NULL, 'servicenow')""",
                 (SN_USER, f"ayse.{tag}@ornek.local", DEPT, SN_CONFLICT, f"cakisma.{tag}@ornek.local"))
    conn.execute("UPDATE ref.sys_user SET entra_oid = %s WHERE sys_id = %s", (U9, SN_CONFLICT))
    conn.execute("""INSERT INTO ref.sys_user_group (sys_id, name, entra_group_id, source) VALUES
                    (%s, %s, %s, 'servicenow'), (%s, %s, NULL, 'servicenow')""",
                 (SN_GROUP, f"Linux {tag}", G1, SN_GROUP_AG, f"Ağ Ekibi {tag}"))
    conn.execute("""INSERT INTO ref.sys_user_grmember (sys_id, "group", "user", source) VALUES
                    (%s, %s, %s, 'servicenow'), (%s, %s, %s, 'evren')""",
                 (SN_MEMBER, SN_GROUP, SN_USER, EVREN_MEMBER, SN_GROUP_AG, SN_USER))
    conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true)",
                 (CUSTOMER, f"Örnek Müşteri {tag} A.Ş."))
    conn.execute("SET ROLE evren_app_reconciler")


def _records(run, tag, *, drop=()):
    users = [rec(DS, U1, run, "sys_user", entra_oid=U1, user_name=f"AYSE.{tag}@ornek.local", name="Ayşe Yılmaz",
                 email="Ayse@Ornek.Local", active=True),
             rec(DS, U2, run, "sys_user", entra_oid=U2, user_name=f"yeni.{tag}@ornek.local", name="Yeni Kişi",
                 active=True),
             rec(DS, U3, run, "sys_user", entra_oid=U3, user_name=f"musteri.{tag}@m.ornek", name="Müşteri Personeli",
                 active=True, company_name=f"ÖRNEK MÜŞTERİ {tag}"),
             rec(DS, U4, run, "sys_user", entra_oid=U4, user_name=f"dis.{tag}@d.ornek", name="Dış Personel",
                 active=False, company_name=f"Bilinmeyen {tag} Ltd. Şti.")]
    groups = [rec(DS, G1, run, "sys_user_group", entra_group_id=G1, name=f"SG-Linux {tag}", active=True),
              rec(DS, G2, run, "sys_user_group", entra_group_id=G2, name=f"Ağ Ekibi {tag}", active=True)]
    members = [rec(DS, f"{g}:{u}", run, "sys_user_grmember", entra_group_id=g, entra_oid=u)
               for g, u in ((G1, U1), (G2, U2), (G1, U3))]
    return [r for r in members + users + groups if r.source_key not in drop]  # üyelik önce: bekletilir


def _run(store, tag, *, drop=()):
    run = uuid.uuid4()
    store.start_run(run, DS)
    out = {r.source_key: store.apply(r) for r in _records(run, tag, drop=drop)}
    return run, out, store.finish_run(run)


def test_directory_adopts_servicenow_people_and_bound_groups(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    _run_id, out, _verdict = _run(store, tag)
    assert out[f"{G1}:{U1}"].outcome == "reference_deferred"            # kişi ve grup henüz yok: bekletildi
    # Kişi: kullanıcı adıyla (büyük/küçük harf duyarsız) ServiceNow satırı devralındı; sys_id ve departman korundu
    assert "devralındı" in out[U1].summary
    assert fetch(as_reconciler, """SELECT sys_id, source, entra_oid::text, name, email, department FROM ref.sys_user
                                    WHERE entra_oid = %s::uuid""", U1) == [
        (SN_USER, "entra", U1, "Ayşe Yılmaz", "ayse@ornek.local", DEPT)]
    # Dizinde doğan kişi: kararlı sys_id; müşteri personelinin şirketi tek ad anahtarıyla çözüldü
    assert fetch(as_reconciler, "SELECT sys_id, source FROM ref.sys_user WHERE entra_oid = %s::uuid", U2) == [
        (directory_sys_id("sys_user", U2), "entra")]
    assert fetch(as_reconciler, "SELECT company FROM ref.sys_user WHERE entra_oid = %s::uuid", U3) == [(CUSTOMER,)]
    # Çözülemeyen şirket boş kalır, kayıt sonraki çalışmada yeniden denenir; pasif hesap pasif yazılır
    assert out[U4].summary.startswith("Şirket çözülemedi")
    assert fetch(as_reconciler, "SELECT company, active FROM ref.sys_user WHERE entra_oid = %s::uuid", U4) == [
        (None, False)]
    assert fetch(as_reconciler, "SELECT content_hash FROM ingest.source_record WHERE data_source = %s AND "
                                "source_key = %s", DS, U4) == [("deferred",)]
    # Grup: yalnız bağlı dizin kimliğiyle eşlendi; aynı adlı bağsız ServiceNow grubu ayrı kaldı (insan eşler)
    assert fetch(as_reconciler, "SELECT name, source FROM ref.sys_user_group WHERE sys_id = %s", SN_GROUP) == [
        (f"SG-Linux {tag}", "entra")]
    assert fetch(as_reconciler, """SELECT sys_id, source FROM ref.sys_user_group WHERE name = %s
                                    ORDER BY source""", f"Ağ Ekibi {tag}") == [
        (directory_sys_id("sys_user_group", G2), "entra"), (SN_GROUP_AG, "servicenow")]
    # Üyelik: ServiceNow satırı devralındı, bekletilen üyelik çalışma kapanışında yazıldı, Evren üyeliği korundu
    assert set(fetch(as_reconciler, """SELECT sys_id, source FROM ref.sys_user_grmember WHERE "group" = %s""",
                     SN_GROUP)) == {(SN_MEMBER, "entra"), (directory_sys_id("sys_user_grmember", f"{G1}:{U3}"), "entra")}
    assert fetch(as_reconciler, 'SELECT source FROM ref.sys_user_grmember WHERE sys_id = %s', EVREN_MEMBER) == [
        ("evren",)]


def test_servicenow_cannot_overwrite_directory_rows_and_username_conflict_is_refused(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    _run(store, tag)
    sn = uuid.uuid4()
    store.start_run(sn, "ServiceNow")
    res = store.apply(rec("ServiceNow", SN_USER, sn, "sys_user", user_name=f"ayse.{tag}@ornek.local", name="Eski Ad",
                          active="false"))
    assert res.outcome == "reference_protected"
    assert fetch(as_reconciler, "SELECT name, active FROM ref.sys_user WHERE sys_id = %s", SN_USER) == [
        ("Ayşe Yılmaz", True)]
    # Kullanıcı adı başka bir dizin kimliğine bağlı: yazılmaz, satır değişmez
    run = uuid.uuid4()
    store.start_run(run, DS)
    res = store.apply(rec(DS, U8, run, "sys_user", entra_oid=U8, user_name=f"cakisma.{tag}@ornek.local", name="X"))
    assert res.outcome == "reference_conflict" and "başka bir dizin kimliğine" in res.summary
    assert fetch(as_reconciler, "SELECT entra_oid::text, source FROM ref.sys_user WHERE sys_id = %s", SN_CONFLICT) == [
        (U9, "servicenow")]
    # Bozuk dizin kaydı yazılmaz
    bad = store.apply(rec(DS, "bozuk", run, "sys_user", entra_oid="bozuk", user_name="x@y"))
    assert bad.outcome == "reference_invalid" and "GUID" in bad.summary


def test_unseen_directory_rows_retire_only_on_a_healthy_full_run(as_reconciler, metadata):
    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    for _ in range(3):                                  # taban çizgisi en az üç tam çalışma ister
        _run(store, tag)
    run, _out, verdict = _run(store, tag, drop={U2, f"{G2}:{U2}"})
    assert verdict.allows_destructive
    assert fetch(as_reconciler, "SELECT active FROM ref.sys_user WHERE entra_oid = %s::uuid", U2) == [(False,)]
    assert fetch(as_reconciler, """SELECT count(*) FROM ref.sys_user_grmember WHERE "user" = %s""",
                 directory_sys_id("sys_user", U2)) == [(0,)]
    assert fetch(as_reconciler, "SELECT active FROM ref.sys_user WHERE sys_id = %s", SN_USER) == [(True,)]
    assert fetch(as_reconciler, "SELECT source FROM ref.sys_user_grmember WHERE sys_id = %s", EVREN_MEMBER) == [
        ("evren",)]
    assert fetch(as_reconciler, "SELECT active FROM ref.sys_user WHERE sys_id = %s", SN_CONFLICT) == [(True,)]
    assert "görülmeyen referans: 2" in fetch(as_reconciler, "SELECT notes FROM ingest.source_run WHERE run_id = %s",
                                              run)[0][0]
    # Geri gelen kişi yeniden etkinleşir, üyeliği yeniden yazılır
    _run(store, tag)
    assert fetch(as_reconciler, "SELECT active FROM ref.sys_user WHERE entra_oid = %s::uuid", U2) == [(True,)]
    assert fetch(as_reconciler, """SELECT source FROM ref.sys_user_grmember WHERE "user" = %s""",
                 directory_sys_id("sys_user", U2)) == [("entra",)]


def test_shadow_directory_records_but_does_not_write(as_reconciler, metadata):
    import dataclasses

    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    shadow = dataclasses.replace(metadata, data_sources=[{**d, "lifecycle": "shadow"} if d["name"] == DS else d
                                                         for d in metadata.data_sources])
    store = ReconcilerStore(as_reconciler, shadow)
    run = uuid.uuid4()
    store.start_run(run, DS)
    res = store.apply(rec(DS, U2, run, "sys_user", entra_oid=U2, user_name=f"yeni.{tag}@ornek.local", name="Y"))
    assert res.outcome == "reference_skipped"
    assert fetch(as_reconciler, "SELECT count(*) FROM ref.sys_user WHERE entra_oid = %s::uuid", U2) == [(0,)]


def test_replica_finds_servicenow_counterpart_of_directory_person_and_canonical_group(as_reconciler, metadata):
    """Dizinde doğan kişi ServiceNow'a sonradan gelirse aynı kullanıcı adlı ServiceNow kaydı; kanonik Entra grubunun
    ServiceNow karşılığı takma ad satırı. İşlev yalnız replikaya açık."""
    tag = uuid.uuid4().hex[:6]
    _seed(as_reconciler, tag)
    store = ReconcilerStore(as_reconciler, metadata)
    _run(store, tag)
    sn = uuid.uuid4()
    store.start_run(sn, "ServiceNow")
    late = "d1000000000000000000000000000009"     # ServiceNow'a sonradan gelen aynı kişi (farklı sys_id)
    assert store.apply(rec("ServiceNow", late, sn, "sys_user", user_name=f"YENI.{tag}@ornek.local",
                           name="Yeni Kişi")).outcome == "reference_conflict"
    entra_group = directory_sys_id("sys_user_group", G2)
    as_reconciler.execute("RESET ROLE")
    as_reconciler.execute("UPDATE ref.sys_user_group SET canonical = %s WHERE sys_id = %s", (entra_group, SN_GROUP_AG))
    as_reconciler.execute("SET ROLE evren_app_sync")
    try:
        def cp(table, sid):
            return fetch(as_reconciler, "SELECT ref.sn_counterpart(%s, %s)", table, sid)[0][0]
        assert cp("sys_user", directory_sys_id("sys_user", U2)) == late
        assert cp("sys_user", directory_sys_id("sys_user", U4)) is None        # ServiceNow'da yok
        assert cp("sys_user_group", entra_group) == SN_GROUP_AG
        assert cp("cmdb_ci", entra_group) is None
    finally:
        as_reconciler.execute("SET ROLE evren_app_reconciler")
