"""ServiceNow'da elle yapılan değişikliklerin çekilmesi (S1.4, F1-12, ADR-0051) — gerçek uzlaştırıcı ve PostgreSQL.

Replikayı geri okuyan kaynak (ServiceNow CMDB) iki tür kayıt getirir:

* **Yankı:** son güncelleyen Evren'in entegrasyon kullanıcısı. Evren'in kendi yazdığıdır; kaynak kaydının değerleri
  değişmez, golden record değişmez, değişiklik kaydı açılmaz.
* **İnsan değişikliği:** uzlaştırmadan geçer. ServiceNow'un kazandığı alanda (destek grubu, geçiş döneminde ITSM)
  değer Evren'e alınır; başka kaynağın yönettiği alanda (işletim sistemi: keşif) Evren değeri kalır ve değişiklik
  "geri yazılacak" olarak kaydedilir (sn-sync yeniden iter).

Replikaya hiç itilmemiş CI'da ServiceNow sıradan ITSM kaynağıdır. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from test_store_pg import NOW, fetch, rec

from evren_core.envelope import IngestRecord
from evren_reconciler import ReconcilerStore

CLS = "cmdb_ci_linux_server"


def sn_rec(run, sn_id, by, *, on="2026-11-26 09:30:00", **attrs) -> IngestRecord:
    """Replikadan çekilen ServiceNow kaydı: kaynak anahtarı ServiceNow sys_id'si, son güncelleyen ``by``."""
    ctx = {"sn_updated_on": on}
    if by:
        ctx["sn_updated_by"] = by
    return IngestRecord(data_source="ServiceNow", run_id=run, source_key=sn_id, class_hint=CLS, attributes=attrs,
                        external_ids={"sn_sys_id": sn_id}, context=ctx, observed_at=NOW)


def world(store: ReconcilerStore, conn, *, pushed: bool = True) -> tuple[str, str, str]:
    """ServiceNow'dan gelmiş bir sunucu (destek grubu ServiceNow'dan), keşif işletim sistemini bildiriyor; CI replikaya
    itilmiş (``sync.sn_ci_map``)."""
    tag = uuid.uuid4().hex[:6]
    sn_id, group = uuid.uuid4().hex, uuid.uuid4().hex
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ci = store.apply(sn_rec(run, sn_id, "ilk.yukleme", name=f"srv-{tag}", serial_number=f"SE{tag}", os="RHEL 9.3",
                            support_group=group)).ci_sys_id
    store.finish_run(run)
    b = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    assert store.apply(rec("BMC", f"b-{tag}", b, name=f"srv-{tag}", serial_number=f"SE{tag}", os="RHEL 9.4")
                       ).ci_sys_id == ci
    store.finish_run(b)
    if pushed:
        conn.execute("""INSERT INTO sync.sn_ci_map (evren_sys_id, sn_sys_id, sn_class, state, last_pushed_hash,
                                                    last_pushed_at, pushed_version)
                        VALUES (%s, %s, %s, 'in_sync', 'x', %s, 1)""", (ci, sn_id, CLS, NOW - timedelta(hours=1)))
    return ci, sn_id, group


def golden(conn, ci):
    return fetch(conn, "SELECT class_attributes->>'os', support_group FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0]


def edits(conn, ci):
    return fetch(conn, """SELECT attribute, sn_value, evren_value, edited_by, outcome, winner, repushed_at IS NULL
                            FROM sync.sn_edit WHERE ci_sys_id = %s ORDER BY attribute""", ci)


def test_echo_of_evrens_own_write_is_not_taken(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci, sn_id, group = world(store, as_reconciler)
    assert golden(as_reconciler, ci) == ("RHEL 9.4", group)  # keşif işletim sisteminde kazanır
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    # Replikada Evren'in yazdığı değerler (entegrasyon kullanıcısı); kaynak kaydı ServiceNow'un ilk değerini korur
    res = store.apply(sn_rec(run, sn_id, "evren.integration", on="2026-11-26 10:00:00", name="yanki-adi",
                             os="RHEL 9.4", support_group=group))
    store.finish_run(run)
    assert (res.outcome, res.ci_sys_id) == ("unchanged", ci)
    attrs, last_run = fetch(as_reconciler, "SELECT attributes, last_run FROM ingest.source_record "
                                           "WHERE data_source = 'ServiceNow' AND source_key = %s", sn_id)[0]
    assert attrs["os"] == "RHEL 9.3" and "yanki-adi" not in str(attrs) and last_run == run  # sayılır, alınmaz
    assert golden(as_reconciler, ci) == ("RHEL 9.4", group) and edits(as_reconciler, ci) == []


def test_human_edit_is_taken_where_servicenow_rules_and_reverted_where_discovery_rules(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci, sn_id, _group = world(store, as_reconciler)
    new_group = uuid.uuid4().hex
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(sn_rec(run, sn_id, "ayse.demir", on="2026-11-26 10:05:00", **{**same(as_reconciler, ci),
                       "os": "RHEL 9.2", "support_group": new_group}))
    store.finish_run(run)
    assert golden(as_reconciler, ci) == ("RHEL 9.4", new_group)
    assert edits(as_reconciler, ci) == [
        ("os", "RHEL 9.2", "RHEL 9.4", "ayse.demir", "reverted", "BMC", True),             # keşif yönetir: geri yazılır
        ("support_group", new_group, new_group, "ayse.demir", "accepted", "ServiceNow", True),  # ITSM yönetir: alındı
    ]
    # Aynı kaydın tekrar gelmesi yeni değişiklik değildir
    run2 = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(sn_rec(run2, sn_id, "ayse.demir", on="2026-11-26 10:05:00", **{**same(as_reconciler, ci),
                       "os": "RHEL 9.2", "support_group": new_group}))
    store.finish_run(run2)
    assert len(edits(as_reconciler, ci)) == 2


def test_identity_conflicting_edit_goes_to_the_queue_not_to_the_edit_log(as_reconciler, metadata):
    """Linux sunucuda işletim sistemini "Windows" yapmak başka bir makine olabilir (kural 7): kayıt kuyruğa gider,
    insan karar verir; elle değişiklik kaydı açılmaz."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci, sn_id, _ = world(store, as_reconciler)
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    res = store.apply(sn_rec(run, sn_id, "ayse.demir", **same(as_reconciler, ci), os="Windows Server 2022"))
    store.finish_run(run)
    assert res.outcome == "review" and edits(as_reconciler, ci) == []
    assert golden(as_reconciler, ci)[0] == "RHEL 9.4"


def test_before_replication_servicenow_is_an_ordinary_itsm_source(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci, sn_id, _group = world(store, as_reconciler, pushed=False)
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(sn_rec(run, sn_id, "ayse.demir", **same(as_reconciler, ci), os="RHEL 9.2"))
    store.finish_run(run)
    assert edits(as_reconciler, ci) == [] and golden(as_reconciler, ci)[0] == "RHEL 9.4"
    run2 = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    res = store.apply(sn_rec(run2, sn_id, None, **same(as_reconciler, ci), os="RHEL 9.1"))  # güncelleyen bilinmiyor
    store.finish_run(run2)
    assert res.ci_sys_id == ci and edits(as_reconciler, ci) == []


def same(conn, ci):
    """ServiceNow kaydının değişmeyen alanları (gerçek çekmede kayıt bütün alanlarıyla gelir)."""
    name, serial, group = fetch(conn, "SELECT name, serial_number, support_group FROM cmdb.cmdb_ci WHERE sys_id = %s",
                                ci)[0]
    return {"name": name, "serial_number": serial, "support_group": group}


def test_edit_records_are_append_only(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci, sn_id, _ = world(store, as_reconciler)
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    store.apply(sn_rec(run, sn_id, "ayse.demir", **same(as_reconciler, ci), os="RHEL 9.2"))
    store.finish_run(run)
    import psycopg
    import pytest

    as_reconciler.execute("RESET ROLE")
    for stmt in ("UPDATE sync.sn_edit SET outcome = 'accepted' WHERE ci_sys_id = %s",
                 "DELETE FROM sync.sn_edit WHERE ci_sys_id = %s"):
        with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
            as_reconciler.execute(stmt, (ci,))
    as_reconciler.execute("UPDATE sync.sn_edit SET repushed_at = now() WHERE ci_sys_id = %s", (ci,))  # bir kez
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        as_reconciler.execute("UPDATE sync.sn_edit SET repushed_at = now() + interval '1 hour' WHERE ci_sys_id = %s",
                              (ci,))
    as_reconciler.execute("SET ROLE evren_app_reconciler")


def test_last_updater_is_context_not_identity(as_reconciler, metadata):
    """ADR-0052: son güncelleyen ve güncellenme zamanı bağlamdır. S1.4'te harici kimlik olarak yazılıyordu; aynı kişinin
    güncellediği iki CI kimlik dizininde ortak anahtar taşıyor ve her yeni çekme dizine yeni bir zaman ekliyordu."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    ids = [uuid.uuid4().hex for _ in range(2)]
    for i, sn_id in enumerate(ids):
        store.apply(sn_rec(run, sn_id, "ayse.demir", name=f"ctx-{sn_id[:6]}", serial_number=f"CTX{i}{sn_id[:6]}"))
    store.finish_run(run)
    rows = fetch(as_reconciler, "SELECT context, external_ids FROM ingest.source_record WHERE data_source = "
                                "'ServiceNow' AND source_key = ANY(%s) ORDER BY source_key", sorted(ids))
    assert [r[0]["sn_updated_by"] for r in rows] == ["ayse.demir", "ayse.demir"]
    assert all(set(r[1]) == {"sn_sys_id"} for r in rows)
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE key_type = 'ext' "
                                "AND value = ANY(%s)", [f"sn_sys_id:{i}" for i in ids]) == [(2,)]  # dizine giriyor
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE key_type = 'ext' "
                                "AND value LIKE 'sn\\_updated%%'") == [(0,)]
