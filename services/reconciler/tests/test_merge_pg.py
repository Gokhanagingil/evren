"""Mükerrer CI giderme (D1.2b, F1-43, göç 0094, ADR-0094) — gerçek uzlaştırıcı, PostgreSQL, en az yetkili rol.

İstek API rolüyle yazılır, uzlaştırıcı uygular. Birleştirme: mükerrerin kaynak kayıtları, ilişkileri (bildirenleriyle),
bağımlı CI'ları, elle ilişkileri ve yalnız mükerrerde elle girilmiş değerler ana CI'a geçer; mükerrer emekliye ayrılır,
``duplicate_of`` ana CI'ı gösterir, silinmez. Geri alma hepsini eski yerine koyar. Engeller ve birleştirme yasağı
istisnası uygulama anında yeniden denetlenir. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_rule_exception_pg import _open
from test_store_pg import NOW, fetch, fetch_audit, rec

from evren_core.envelope import IngestRecord, ParentRef, RelationRef
from evren_reconciler import ReconcilerStore

DEPENDS = "Depends on::Used by"
RUNS_ON = "Runs on::Runs"
BY = "analist@kurum"


def as_owner(conn, sql, *params):
    conn.execute("RESET ROLE")
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def as_api(conn, sql, *params):
    """İsteği API'nin rolüyle yazar (yalnız istek sütunlarına INSERT yetkisi var)."""
    conn.execute("SET ROLE evren_app_api")
    try:
        with conn.transaction():
            return fetch(conn, sql, *params)
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def merge_request(conn, main, dup, *, by=BY) -> str:
    return as_api(conn, """INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, note, requested_by)
                           VALUES ('merge', %s, %s, 'Aynı sunucu iki kez kayıtlı', %s) RETURNING sys_id""",
                  main, dup, by)[0][0]


def unmerge_request(conn, merge_id, main, dup, *, by="ikinci@kurum") -> str:
    return as_api(conn, """INSERT INTO ingest.merge_request (action, main_ci, duplicate_ci, undo_of, note, requested_by)
                           VALUES ('unmerge', %s, %s, %s, 'Yanlış birleştirildi, geri alınıyor', %s)
                           RETURNING sys_id""", main, dup, merge_id, by)[0][0]


def request_row(conn, sid):
    return fetch(conn, "SELECT status, result_note, details FROM ingest.merge_request WHERE sys_id = %s", sid)[0]


def ci_row(conn, ci):
    return fetch(conn, """SELECT name, duplicate_of, install_status, life_cycle_stage, short_description,
                                 class_attributes FROM cmdb.cmdb_ci WHERE sys_id = %s""", ci)[0]


def rel(conn, parent, child, rel_type):
    return fetch(conn, """SELECT r.sys_id FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                           WHERE r.parent = %s AND r.child = %s AND t.name = %s""", parent, child, rel_type)


def reporters(conn, rel_sys_id):
    return sorted(fetch(conn, "SELECT data_source, source_key FROM cmdb.cmdb_rel_ci_source WHERE rel_sys_id = %s",
                        rel_sys_id))


def link(conn, ds, key):
    return fetch(conn, """SELECT ci_sys_id, method, decided_by FROM ingest.identity_link
                           WHERE data_source = %s AND source_key = %s AND active""", ds, key)[0]


def estate(store, conn, tag):
    """Ana CI (BMC, seri ve işletim sistemi), mükerrer (vCenter: başka adla, serisiz; bellek, ağ adaptörü, X'e bağımlılık),
    X (BMC) ve mükerrerde çalışan uygulama Y (elle ilişki), mükerrerde elle girilmiş açıklama."""
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    main = store.apply(rec("BMC", f"mg-{tag}-a", bmc, name=f"srv-{tag}", serial_number=f"MG{tag}1",
                           os="RHEL 9.4")).ci_sys_id
    x = store.apply(rec("BMC", f"mg-{tag}-x", bmc, name=f"db-{tag}", serial_number=f"MG{tag}9")).ci_sys_id
    store.finish_run(bmc)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    dup_rec = IngestRecord(data_source="vCenter", run_id=vc, source_key=f"mg-{tag}-v", class_hint="cmdb_ci_linux_server",
                           attributes={"name": f"srv-{tag}-eski", "ram": 16384, "cpu_count": 4},
                           lookup={"mac_addresses": [f"00:50:56:{tag[:2]}:{tag[2:4]}:{tag[4:6]}"]},
                           relations=[RelationRef(type=DEPENDS, direction="parent", target_source_key=f"mg-{tag}-x",
                                                  target_data_source="BMC")], observed_at=NOW)
    dup = store.apply(dup_rec).ci_sys_id
    nic = store.apply(IngestRecord(data_source="vCenter", run_id=vc, source_key=f"mg-{tag}-v/nic0",
                                   class_hint="cmdb_ci_network_adapter",
                                   attributes={"name": "nic0", "mac_address": f"00:50:56:{tag[:2]}:{tag[2:4]}:{tag[4:6]}"},
                                   parent=ParentRef(source_key=f"mg-{tag}-v"), observed_at=NOW)).ci_sys_id
    store.finish_run(vc)
    assert len({main, dup, x}) == 3 and nic not in (main, dup)
    (app,), = as_owner(conn, "INSERT INTO cmdb.cmdb_ci (sys_class_name, name) VALUES ('cmdb_ci_appl', %s) "
                             "RETURNING sys_id", f"bordro-{tag}")
    as_owner(conn, """INSERT INTO ingest.manual_relation (ci_sys_id, target_sys_id, type, direction, action, requested_by)
                      VALUES (%s, %s, %s, 'parent', 'add', 'mehmet')""", app, dup, RUNS_ON)
    store.apply_manual_relations()
    as_owner(conn, """INSERT INTO ingest.manual_edit (ci_sys_id, attributes, requested_by) VALUES (%s, %s, 'mehmet')""",
             dup, Jsonb({"short_description": "Eski kayıt, yedekleme ekibi kullanıyor"}))
    store.apply_manual_edits()
    return {"main": main, "dup": dup, "x": x, "nic": nic, "app": app}


def test_merge_moves_everything_to_the_main_ci_and_undo_restores_it(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    e = estate(store, as_reconciler, tag)
    main, dup, x, nic, app = e["main"], e["dup"], e["x"], e["nic"], e["app"]
    [old_rel] = rel(as_reconciler, dup, x, DEPENDS)
    assert reporters(as_reconciler, old_rel[0]) == [("vCenter", f"mg-{tag}-v")]
    assert rel(as_reconciler, app, dup, RUNS_ON)
    (old_link,), = fetch(as_reconciler, "SELECT method FROM ingest.identity_link WHERE source_key = %s AND active",
                         f"mg-{tag}-v")

    req = merge_request(as_reconciler, main, dup)
    [res] = store.apply_merges()
    assert (res.outcome, res.ci_sys_id) == ("merge", main), res
    status, note, details = request_row(as_reconciler, req)
    assert status == "applied" and note.startswith(f"1 kaynak kaydı srv-{tag} CI'ına taşındı") and "emekliye" in note

    # Kaynak kaydı ana CI'a 'merge' yöntemiyle, isteyenin adıyla; eski bağ geçmişte
    assert link(as_reconciler, "vCenter", f"mg-{tag}-v") == (main, "merge", BY)
    assert fetch(as_reconciler, """SELECT end_reason FROM ingest.identity_link WHERE source_key = %s AND NOT active""",
                 f"mg-{tag}-v") == [(f"mükerrer birleştirildi: {BY}",)]
    # Ana CI artık mükerrerin kaynağının değerlerini de taşır; mükerrerde elle girilen açıklama ana CI'a aktarıldı
    name, dup_of, _, _, desc, attrs = ci_row(as_reconciler, main)
    assert (name, dup_of, attrs.get("ram"), attrs.get("os")) == (f"srv-{tag}", None, 16384, "RHEL 9.4")
    assert desc == "Eski kayıt, yedekleme ekibi kullanıyor" and details["carried"] == {"short_description": desc}
    # Mükerrer: silinmedi, emekli, duplicate_of ana CI; kimlik profili boş (yeni kayıt ona eşleşmez)
    name, dup_of, install, stage, _, _ = ci_row(as_reconciler, dup)
    assert (dup_of, install, stage) == (main, 7, "End of Life")
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE ci_sys_id = %s", dup) == [(0,)]
    # İlişki bildireniyle ana CI'a taşındı; elle ilişki ana CI'ı gösterir
    assert rel(as_reconciler, dup, x, DEPENDS) == []
    [new_rel] = rel(as_reconciler, main, x, DEPENDS)
    assert reporters(as_reconciler, new_rel[0]) == [("vCenter", f"mg-{tag}-v")]
    assert rel(as_reconciler, app, dup, RUNS_ON) == [] and rel(as_reconciler, app, main, RUNS_ON)
    (app_rels,), = fetch(as_reconciler, "SELECT relations FROM ingest.source_record WHERE data_source = 'Manual' "
                                        "AND source_key = %s", app)
    assert [r["target_source_key"] for r in app_rels] == [main]
    # Bağımlı CI (ağ adaptörü) ana CI'a geçti: sys_id korunur, başvuru alanı ana CI
    assert fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s", nic) == \
        [(main,)]
    assert details["dependents"] == 1 and len(details["links"]) == 1
    # Denetim ve olay
    assert fetch_audit(as_reconciler, """SELECT new_value, actor, reason FROM audit.ci_change
                                         WHERE ci_sys_id = %s AND attribute = 'duplicate_of'""", dup) == \
        [(main, BY, "merge")]
    (ev,), = fetch(as_reconciler, "SELECT payload FROM events.outbox WHERE event_type = 'evren.ci.merged.v1' "
                                  "AND aggregate_id = %s", dup)
    assert ev["main_ci"] == main and ev["by"] == BY and ev["carried"] == ["short_description"]
    # Sonraki çalışmada kayıt ana CI'da kalır; mükerrere dönmez
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    again = store.apply(rec("vCenter", f"mg-{tag}-v", vc, name=f"srv-{tag}-eski", ram=32768, cpu_count=4))
    assert again.ci_sys_id == main

    # Aynı mükerrer ikinci kez birleştirilemez
    twice = merge_request(as_reconciler, x, dup)
    [rej] = store.apply_merges()
    assert rej.outcome == "merge_rejected" and "zaten başka bir CI ile birleştirilmiş" in rej.summary
    assert request_row(as_reconciler, twice)[0] == "rejected"

    # Geri alma: her şey eski yerine
    undo = unmerge_request(as_reconciler, req, main, dup)
    [back] = store.apply_merges()
    assert (back.outcome, back.ci_sys_id) == ("unmerge", dup), back
    status, note, _ = request_row(as_reconciler, undo)
    assert status == "applied" and note.startswith("Birleştirme geri alındı: 1 kaynak kaydı")
    assert link(as_reconciler, "vCenter", f"mg-{tag}-v") == (dup, old_link, "ikinci@kurum")
    name, dup_of, install, stage, _, attrs = ci_row(as_reconciler, dup)
    assert (dup_of, install, stage) == (None, None, None) and attrs.get("ram") == 32768
    name, _, _, _, desc, attrs = ci_row(as_reconciler, main)
    assert desc is None and "ram" not in attrs and attrs.get("os") == "RHEL 9.4"
    assert rel(as_reconciler, main, x, DEPENDS) == [] and rel(as_reconciler, dup, x, DEPENDS) == [old_rel]
    assert reporters(as_reconciler, old_rel[0]) == [("vCenter", f"mg-{tag}-v")]
    assert rel(as_reconciler, app, main, RUNS_ON) == [] and rel(as_reconciler, app, dup, RUNS_ON)
    (app_rels,), = fetch(as_reconciler, "SELECT relations FROM ingest.source_record WHERE data_source = 'Manual' "
                                        "AND source_key = %s", app)
    assert [r["target_source_key"] for r in app_rels] == [dup]
    assert fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s", nic) == \
        [(dup,)]
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE ci_sys_id = %s", dup)[0][0] > 0
    assert fetch(as_reconciler, "SELECT count(*) FROM events.outbox WHERE event_type = 'evren.ci.unmerged.v1' "
                                "AND aggregate_id = %s", dup) == [(1,)]
    # Bir birleştirme en çok bir kez geri alınır
    with pytest.raises(psycopg.errors.UniqueViolation):
        unmerge_request(as_reconciler, req, main, dup)


def test_blockers_are_checked_again_when_applied(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    a = store.apply(rec("BMC", f"bl-{tag}-a", run, name=f"bl-{tag}-a", serial_number=f"BL{tag}1")).ci_sys_id
    b = store.apply(rec("BMC", f"bl-{tag}-b", run, name=f"bl-{tag}-b", serial_number=f"BL{tag}2")).ci_sys_id
    c = store.apply(rec("BMC", f"bl-{tag}-c", run, name=f"bl-{tag}-c")).ci_sys_id
    store.finish_run(run)
    # Seri numaraları farklı: iki ayrı nesne (kural 7)
    merge_request(as_reconciler, a, b)
    [res] = store.apply_merges()
    assert res.outcome == "merge_rejected" and "Seri numaraları farklı" in res.summary
    # Emekli CI ana CI olamaz
    as_owner(as_reconciler, "UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", a)
    merge_request(as_reconciler, a, c)
    [res] = store.apply_merges()
    assert res.outcome == "merge_rejected" and "emekli bir CI ana CI olamaz" in res.summary
    # Kendisiyle birleştirme veritabanı kısıtıyla da engellenir
    with pytest.raises(psycopg.errors.CheckViolation):
        merge_request(as_reconciler, b, b)
    # Hiçbir şey taşınmadı
    assert link(as_reconciler, "BMC", f"bl-{tag}-c")[0] == c
    assert fetch(as_reconciler, "SELECT duplicate_of FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                 [a, b, c]) == [(None,)] * 3


def test_no_merge_exception_blocks_the_merge(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    a = store.apply(rec("BMC", f"nm-{tag}-a", run, name=f"nm-{tag}", serial_number=f"NM{tag}1")).ci_sys_id
    store.finish_run(run)
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    b = store.apply(rec("vCenter", f"nm-{tag}-v", vc, name=f"nm-{tag}-x", ram=2048)).ci_sys_id
    store.finish_run(vc)
    assert a != b
    _open(as_reconciler, "no_merge", data_source="vCenter", source_key=f"nm-{tag}-v", ci_sys_id=a)
    merge_request(as_reconciler, a, b)
    [res] = store.apply_merges()
    assert res.outcome == "merge_rejected" and "Birleştirme yasağı" in res.summary
    assert link(as_reconciler, "vCenter", f"nm-{tag}-v")[0] == b


def test_undo_leaves_links_that_changed_after_the_merge_and_import_follows_the_main_ci(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    mac = f"00:50:56:{tag[:2]}:{tag[2:4]}:{tag[4:6]}"
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    a = store.apply(rec("BMC", f"un-{tag}-a", run, name=f"un-{tag}", serial_number=f"UN{tag}1")).ci_sys_id
    store.finish_run(run)
    # Mükerrerin iki kaynak kaydı var (aynı MAC): biri birleştirmeden sonra ayrı bir CI'a ayrılacak
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    b = store.apply(rec("vCenter", f"un-{tag}-v", vc, name=f"un-{tag}-x", ram=2048, _lookup={"mac_addresses": [mac]}))
    z = store.apply(rec("vCenter", f"un-{tag}-z", vc, name=f"un-{tag}-x", cpu_count=2, _lookup={"mac_addresses": [mac]}))
    store.finish_run(vc)
    assert b.ci_sys_id == z.ci_sys_id != a
    b = b.ci_sys_id
    merge_id = merge_request(as_reconciler, a, b)
    [res] = store.apply_merges()
    assert res.outcome == "merge" and len(request_row(as_reconciler, merge_id)[2]["links"]) == 2
    (lz,), = fetch(as_reconciler, "SELECT sys_id FROM ingest.identity_link WHERE source_key = %s AND active",
                   f"un-{tag}-z")
    as_api(as_reconciler, """INSERT INTO ingest.split_request (link_sys_id, ci_sys_id, data_source, source_key, note,
                                                               requested_by)
                             VALUES (%s, %s, 'vCenter', %s, 'ayrı makine', 'x') RETURNING sys_id""",
           lz, a, f"un-{tag}-z")
    [split] = store.apply_splits()
    assert split.outcome == "split"
    # İlk yükleme mükerrerin sys_id'siyle yeniden gelirse kayıt ana CI'a bağlanır (mükerrere dönmez)
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    assert store.import_record(rec("ServiceNow", b, sn, name=f"un-{tag}-x"), b).ci_sys_id == a
    unmerge_request(as_reconciler, merge_id, a, b)
    [back] = store.apply_merges()
    assert back.outcome == "unmerge" and "1 kaynak kaydının bağı birleştirmeden sonra değiştiği" in back.summary
    assert link(as_reconciler, "vCenter", f"un-{tag}-v")[0] == b
    assert link(as_reconciler, "vCenter", f"un-{tag}-z")[0] == split.ci_sys_id   # sonradan ayrılan kayıt yerinde


def _task(conn, number, ci, *, active=True):
    """Süreç kaydı (olay) sahibi rolle yazılır; CI alanı ve etkilenen CI satırı mükerreri gösterir."""
    closed = "NULL" if active else "now()"
    (sid,), = as_owner(conn, f"""INSERT INTO itsm.task (sys_class_name, number, short_description, state, active, cmdb_ci,
                                                        opened_by, sys_created_by, sys_updated_by, closed_at)
                                 VALUES ('incident', %s, 'Disk doluyor', %s, %s, %s, 'ayse', 'ayse', 'ayse', {closed})
                                 RETURNING sys_id""", number, 2 if active else 7, active, ci)
    as_owner(conn, "INSERT INTO itsm.task_ci (task, ci_item, sys_created_by) VALUES (%s, %s, 'ayse')", sid, ci)
    return sid


def test_open_process_records_follow_the_main_ci_and_closed_ones_stay(as_reconciler, metadata):
    """ServiceNow'un "related items" adımı: açık olay, problem, değişiklik ve talepler ana CI'ı gösterir; kapanmış kayıt
    kanıttır, değişmez. Geri alma yalnız birleştirmenin taşıdığı ve hâlâ açık kayıtları döndürür. Alan geçmişi isteyenin
    adıyla. Uzlaştırıcı süreç tablolarına doğrudan yazamaz; işlev yalnız bekleyen istekle çalışır."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    cis = estate(store, as_reconciler, tag)
    main, dup = cis["main"], cis["dup"]
    n = int(tag, 16) % 10**7
    open_inc = _task(as_reconciler, f"INC{n:07d}1", dup)
    closed_inc = _task(as_reconciler, f"INC{n:07d}2", dup, active=False)
    both = _task(as_reconciler, f"INC{n:07d}3", main)
    as_owner(as_reconciler, "INSERT INTO itsm.task_ci (task, ci_item, sys_created_by) VALUES (%s, %s, 'ayse')",
             both, dup)

    def ci_of(task):
        return as_owner(as_reconciler, "SELECT cmdb_ci FROM itsm.task WHERE sys_id = %s", task)[0][0]

    def items(task):
        return sorted(r[0] for r in as_owner(as_reconciler, "SELECT ci_item FROM itsm.task_ci WHERE task = %s", task))

    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
        as_reconciler.execute("UPDATE itsm.task SET cmdb_ci = %s WHERE sys_id = %s", (main, open_inc))
    merge_id = merge_request(as_reconciler, main, dup)
    [res] = store.apply_merges()
    assert res.outcome == "merge" and "2 açık süreç kaydı ana CI'a bağlandı" in res.summary
    assert ci_of(open_inc) == main and items(open_inc) == [main]
    assert ci_of(closed_inc) == dup and items(closed_inc) == [dup]  # kapanmış kayıt kanıttır
    assert items(both) == [main]  # aynı CI iki kez etkilenen olmaz
    records = request_row(as_reconciler, merge_id)[2]["records"]
    assert records["tasks"] == [open_inc]
    assert sorted((x["task"], x["had_main"]) for x in records["task_ci"]) == sorted([(open_inc, False), (both, True)])
    hist = as_owner(as_reconciler, """SELECT fieldname, oldvalue, newvalue, "user" FROM itsm.sys_audit
                                       WHERE task = %s AND reason IN ('update', 'ci') ORDER BY id""", open_inc)
    assert ("cmdb_ci", dup, main, BY) in hist and ("ci_item", None, main, BY) in hist
    # İşlev yalnız bekleyen istekle çalışır (uygulanmış istekle yeniden çağrılamaz)
    with pytest.raises(psycopg.errors.InvalidParameterValue), as_reconciler.transaction():
        as_reconciler.execute("SELECT itsm.merge_move_records(%s)", (merge_id,))

    # Birleştirmeden sonra kapanan kayıt geri alınmaz; açık kalanlar döner
    as_owner(as_reconciler, "UPDATE itsm.task SET active = false, state = 7, closed_at = now() WHERE sys_id = %s", both)
    unmerge_request(as_reconciler, merge_id, main, dup)
    [back] = store.apply_merges()
    assert back.outcome == "unmerge" and f"1 açık süreç kaydı yeniden srv-{tag}-eski CI'ını gösteriyor" in back.summary
    assert ci_of(open_inc) == dup and items(open_inc) == [dup]
    assert items(both) == [main] and ci_of(closed_inc) == dup
