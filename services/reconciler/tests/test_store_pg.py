"""Uzlaştırıcı deposu: gerçek PostgreSQL, en az yetkili rol, uçtan uca davranış."""
from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from evren_core.envelope import IngestRecord, RelationRef
from evren_reconciler import ReconcilerStore

NOW = datetime(2026, 11, 25, 6, 0, tzinfo=UTC)


def rec(ds: str, key: str, run: uuid.UUID, cls: str = "cmdb_ci_linux_server", observed: datetime = NOW, **attrs):
    lookup = attrs.pop("_lookup", {})
    return IngestRecord(data_source=ds, run_id=run, source_key=key, class_hint=cls, attributes=attrs,
                        lookup=lookup, observed_at=observed)


def fetch(conn, sql, *params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def fetch_audit(conn, sql, *params):
    """Denetim izi salt ekleme: uzlaştırıcı yazar ama okuyamaz; denetçi rolüyle okunur ve role geri dönülür."""
    conn.execute("SET ROLE evren_auditor_ro")
    try:
        return fetch(conn, sql, *params)
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def test_demo_estate_matches_in_memory_pipeline(as_reconciler):
    """Aynı sentetik girdi: bellek içi hat (demo.json) ile PostgreSQL uzlaştırıcısı aynı golden record'u üretir."""
    import build_demo
    import load_demo_pg

    summary = load_demo_pg.load(as_reconciler, role=None)  # rol fikstürle zaten evren_app_reconciler
    demo = build_demo.build()
    assert summary["nnmi_partial"] == "open"

    # Bağımlı CI'lar (keşifin çalışan yazılımı ve veri dosya sistemleri, F1-23) ana CI bağlamında yalnızca uzlaştırıcıda
    # çözülür; bellek içi hat onları bilerek atlar. Geri kalan golden record birebir aynıdır.
    deps = dict(fetch(as_reconciler, """SELECT c.sys_class_name, count(*) FROM cmdb.cmdb_ci c
                                         WHERE EXISTS (SELECT 1 FROM ingest.dependent_key k WHERE k.ci_sys_id = c.sys_id)
                                         GROUP BY 1"""))
    assert sum(deps.values()) == 28 and deps["cmdb_ci_file_system"] == 4 and deps["cmdb_ci_db_ora_instance"] == 4
    by_class = dict(fetch(as_reconciler, """SELECT sys_class_name, count(*) FROM cmdb.cmdb_ci c WHERE NOT EXISTS
                                              (SELECT 1 FROM ingest.dependent_key k WHERE k.ci_sys_id = c.sys_id)
                                             GROUP BY 1"""))
    expected: dict[str, int] = {}
    for c in demo["cis"]:
        expected[c["class"]] = expected.get(c["class"], 0) + 1
    assert by_class == expected

    kinds = dict(fetch(as_reconciler, "SELECT kind, count(*) FROM ingest.match_candidate WHERE status = 'open' GROUP BY 1"))
    assert kinds == {"review": demo["summary"]["queue_review"], "insufficient": demo["summary"]["queue_insufficient"]}

    # ServiceNow'dan içe aktarılan CI'lar aynı sys_id'yi taşır: öznitelik değerleri birebir karşılaştırılır
    compared = 0
    for c in demo["cis"]:
        row = fetch(as_reconciler, "SELECT to_jsonb(ci) FROM cmdb.cmdb_ci ci WHERE sys_id = %s", c["sys_id"])
        if not row:
            continue  # yeni CI'ların sys_id'si iki uygulamada farklı üretilir
        doc = row[0][0]
        for a in c["attributes"]:
            got = doc.get(a["attribute"], doc["class_attributes"].get(a["attribute"]))
            if got is None:
                continue  # sözlükte bu sınıf için alan yok (ör. sunucuda bios_uuid): uzlaştırma durumunda raporlanır
            if a["attribute"] == "manufacturer":
                continue  # uzlaştırıcı üretici adını şirket kaydına çözer (C1.4); bellek içi hat metni taşır
            assert got == a["value"], (c["name"], a["attribute"])
            compared += 1
    assert compared > 300

    # Üretici adları şirket kaydına çözüldü (C1.4): "HPE" takma adla, "VMware, Inc." adla; Ankara'daki eski sunucuların
    # "Hewlett-Packard" adı için takma ad yok (demo bilerek eklemez): gerekçesiyle düşürüldü
    makers = dict(fetch(as_reconciler, """SELECT co.name, count(*) FROM cmdb.cmdb_ci c
                                           JOIN ref.core_company co ON co.sys_id = c.manufacturer GROUP BY 1"""))
    assert makers.get("Hewlett Packard Enterprise") and makers.get("VMware, Inc."), makers
    dropped = fetch(as_reconciler, """SELECT conflicts -> '_dropped' -> 'manufacturer' ->> 'value',
                                             conflicts -> '_dropped' -> 'manufacturer' ->> 'reason'
                                        FROM cmdb.ci_reconciliation_state WHERE conflicts -> '_dropped' ? 'manufacturer'""")
    assert dropped and {v for v, _ in dropped} == {"Hewlett-Packard"} and all("Normalleştirme" in r for _, r in dropped), dropped


def test_unchanged_record_only_touches_last_seen(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    r = rec("BMC", "k1", run, name="srv-a", serial_number="CZJ0000001", os="RHEL 9")
    first = store.apply(r)
    assert first.outcome == "new" and first.changes
    audit_before = fetch_audit(as_reconciler, "SELECT count(*) FROM audit.ci_change WHERE ci_sys_id = %s",
                               first.ci_sys_id)
    again = store.apply(r.model_copy(update={"observed_at": NOW + timedelta(hours=1)}))
    assert again.outcome == "unchanged" and again.ci_sys_id == first.ci_sys_id
    assert fetch_audit(as_reconciler, "SELECT count(*) FROM audit.ci_change WHERE ci_sys_id = %s",
                       first.ci_sys_id) == audit_before
    assert fetch(as_reconciler, "SELECT last_seen FROM ingest.source_record WHERE data_source = 'BMC' AND source_key = 'k1'"
                 )[0][0] == NOW + timedelta(hours=1)


def test_deleted_record_without_link_opens_no_ci(as_reconciler, metadata):
    """Q1: kaynağın "silindi" bildirdiği ve hiçbir CI'a bağlı olmayan nesne CI açmaz, kimlik dizinine girmez; aynı adla
    sonradan gelen gerçek kayıt yeni CI açar (boş CI'a bağlanmaz). Bağlı kaydın silinmesi eskisi gibi uzlaştırılır."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    gone = store.apply(rec("BMC", "del-1", run, name="srv-silinen-q1", serial_number="CZJQ1DEL01").model_copy(
        update={"deleted": True}))
    assert gone.outcome == "deleted" and gone.ci_sys_id is None
    assert fetch(as_reconciler, "SELECT count(*) FROM cmdb.cmdb_ci WHERE name = 'srv-silinen-q1'")[0][0] == 0
    assert fetch(as_reconciler, """SELECT status FROM ingest.source_record WHERE data_source = 'BMC'
                                    AND source_key = 'del-1'""")[0][0] == "deleted"
    real = store.apply(rec("BMC", "del-2", run, name="srv-silinen-q1", serial_number="CZJQ1DEL02"))
    assert real.outcome == "new"


def test_change_writes_audit_outbox_and_provenance(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = store.apply(rec("BMC", "k2", run, name="srv-b", serial_number="CZJ0000002", os="RHEL 9.3")).ci_sys_id
    res = store.apply(rec("BMC", "k2", run, name="srv-b", serial_number="CZJ0000002", os="RHEL 9.4"))
    assert [(c["attribute"], c["old"], c["new"]) for c in res.changes] == [("os", "RHEL 9.3", "RHEL 9.4")]
    assert fetch_audit(as_reconciler, "SELECT new_value, data_source, reason FROM audit.ci_change WHERE ci_sys_id = %s "
                 "AND attribute = 'os' ORDER BY id DESC LIMIT 1", ci)[0] == ("RHEL 9.4", "BMC", "reconciliation")
    winners = fetch(as_reconciler, "SELECT winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", ci)[0][0]
    assert winners["os"]["source"] == "BMC" and winners["os"]["role"] == "Discovery"
    events = fetch(as_reconciler, "SELECT event_type, payload FROM events.outbox WHERE aggregate_id = %s ORDER BY id", ci)
    assert events[0][0] == "cmdb.ci.created.v1" and events[-1][0] == "cmdb.ci.changed.v1"
    assert events[-1][1]["changes"] == [{"attribute": "os", "old": "RHEL 9.3", "new": "RHEL 9.4", "source": "BMC"}]


def test_monitoring_tool_cannot_write_governance_field(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    run = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    res = store.apply(rec("Zabbix", "z1", run, name="srv-c", asset_tag="DMB-1",
                          _lookup={"mac_addresses": ["00:50:56:aa:bb:cc"]}))
    assert fetch(as_reconciler, "SELECT asset_tag, name FROM cmdb.cmdb_ci WHERE sys_id = %s", res.ci_sys_id)[0] == (None, "srv-c")
    conflicts = fetch(as_reconciler, "SELECT conflicts FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                      res.ci_sys_id)[0][0]
    assert conflicts["asset_tag"] == [["Zabbix", "DMB-1"]]


def test_shadow_product_compares_but_never_writes_or_creates(conn, metadata):
    """ADR-0009: yeni keşif ürünü gölge modda; mevcut CI'a bağlanır ama değer yazmaz, eşleşmeyen kayıt CI açmaz."""
    conn.execute("""INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle, connector)
                    VALUES ('YeniKesif', 'Yeni keşif ürünü (test)', 'discovery', 'Discovery', 2, 'shadow', 'yeni')""")
    md = copy.deepcopy(metadata)
    md.data_sources.append({"name": "YeniKesif", "label_tr": "Yeni keşif ürünü (test)", "role": "Discovery",
                            "role_rank": 2, "lifecycle": "shadow", "connector": "yeni", "mappings": []})
    conn.execute("SET ROLE evren_app_reconciler")
    store = ReconcilerStore(conn, md, clock=lambda: NOW)
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = store.apply(rec("BMC", "b1", bmc, name="srv-d", serial_number="CZJ0000004", os="RHEL 9.4")).ci_sys_id
    shadow = store.start_run(uuid.uuid4(), "YeniKesif", started_at=NOW)
    matched = store.apply(rec("YeniKesif", "y1", shadow, name="srv-d", serial_number="CZJ0000004", os="RHEL 9.5"))
    assert matched.ci_sys_id == ci
    assert fetch(conn, "SELECT class_attributes->>'os' FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0] == "RHEL 9.4"  # BMC kazanır
    winners = fetch(conn, "SELECT winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s", ci)[0][0]
    assert winners["os"]["shadow"] == [["YeniKesif", "RHEL 9.5"]]
    unmatched = store.apply(rec("YeniKesif", "y2", shadow, name="srv-yeni", serial_number="CZJ0000099"))
    assert unmatched.outcome == "unmatched_shadow" and unmatched.ci_sys_id is None
    assert fetch(conn, "SELECT kind FROM ingest.match_candidate WHERE source_key = 'y2'")[0][0] == "unmatched_shadow"
    conn.execute("RESET ROLE")


def test_shadow_product_writes_no_relation_or_discovery_date(conn, metadata):
    """ADR-0009 (Q1): gölgedeki ürün CI'a bağlanır ama ilişki açmaz ve keşif tarihini ilerletmez; ikisi de golden
    record'dur. Etkin kaynağa geçince aynı kayıtlar yazar."""
    conn.execute("""INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle, connector)
                    VALUES ('YeniKesif', 'Yeni keşif ürünü (test)', 'discovery', 'Discovery', 2, 'shadow', 'yeni')""")
    md = copy.deepcopy(metadata)
    md.data_sources.append({"name": "YeniKesif", "label_tr": "Yeni keşif ürünü (test)", "role": "Discovery",
                            "role_rank": 2, "lifecycle": "shadow", "connector": "yeni", "mappings": []})
    conn.execute("SET ROLE evren_app_reconciler")
    store = ReconcilerStore(conn, md, clock=lambda: NOW)
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    a = store.apply(rec("BMC", "q1-a", bmc, name="srv-q1a", serial_number="CZJQ1000A1")).ci_sys_id
    b = store.apply(rec("BMC", "q1-b", bmc, name="srv-q1b", serial_number="CZJQ1000B1")).ci_sys_id
    before = fetch(conn, "SELECT last_discovered FROM cmdb.cmdb_ci WHERE sys_id = %s", a)[0][0]
    later = NOW + timedelta(hours=2)
    shadow = store.start_run(uuid.uuid4(), "YeniKesif", started_at=later)
    store.apply(rec("YeniKesif", "q1-yb", shadow, observed=later, name="srv-q1b", serial_number="CZJQ1000B1"))
    ya = rec("YeniKesif", "q1-ya", shadow, observed=later, name="srv-q1a", serial_number="CZJQ1000A1").model_copy(
        update={"relations": [RelationRef(type="Depends on::Used by", direction="parent", target_source_key="q1-yb")]})
    assert store.apply(ya).ci_sys_id == a
    store.finish_run(shadow)
    pair = "SELECT count(*) FROM cmdb.cmdb_rel_ci WHERE (parent = %s AND child = %s) OR (parent = %s AND child = %s)"
    assert fetch(conn, pair, a, b, b, a)[0][0] == 0
    assert fetch(conn, "SELECT last_discovered FROM cmdb.cmdb_ci WHERE sys_id = %s", a)[0][0] == before
    conn.execute("RESET ROLE")


def test_partial_run_never_marks_missing_but_complete_run_does(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    first = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW - timedelta(days=1))
    for i in range(3):
        store.apply(rec("Zabbix", f"p{i}", first, name=f"srv-p{i}", _lookup={"mac_addresses": [f"00:50:56:00:00:0{i}"]}))
    store.finish_run(first)
    partial = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    store.apply(rec("Zabbix", "p0", partial, name="srv-p0", _lookup={"mac_addresses": ["00:50:56:00:00:00"]}))
    verdict = store.finish_run(partial, completed=False)
    assert verdict.state.value == "open"
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.source_record WHERE data_source = 'Zabbix' "
                 "AND source_key LIKE 'p%%' AND status = 'missing'")[0][0] == 0
    assert fetch(as_reconciler, "SELECT kind FROM insight.anomaly WHERE data_source = 'Zabbix' ORDER BY detected_at DESC "
                 "LIMIT 1")[0][0] == "source_volume"


def test_import_keeps_servicenow_sys_id_and_review_goes_to_queue(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    sn = store.start_run(uuid.uuid4(), "ServiceNow", started_at=NOW)
    a = "a" * 31 + "1"
    b = "a" * 31 + "2"
    store.import_record(rec("ServiceNow", a, sn, name="dup-01", serial_number="CZJ00000A1"), a)
    store.import_record(rec("ServiceNow", b, sn, name="dup-01", serial_number="CZJ00000B2"), b)
    assert {r[0] for r in fetch(as_reconciler, "SELECT sys_id FROM cmdb.cmdb_ci WHERE name = 'dup-01'")} == {a, b}
    zb = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    res = store.apply(rec("Zabbix", "zz", zb, name="DUP_01"))
    assert res.outcome == "review"
    cands = fetch(as_reconciler, "SELECT candidates, kind FROM ingest.match_candidate WHERE source_key = 'zz' AND status = 'open'")
    assert {c["sys_id"] for c in cands[0][0]} == {a, b} and cands[0][1] == "review"


@pytest.mark.parametrize("statement", [
    "DELETE FROM ingest.identity_key",
    "DELETE FROM cmdb.cmdb_ci",
    "SELECT count(*) FROM audit.ci_change",
    "UPDATE audit.ci_change SET actor = 'x'",
])
def test_reconciler_least_privilege(as_reconciler, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
        as_reconciler.execute(statement)


def test_class_identity_keys_are_indexed_and_match_across_sources(as_reconciler, metadata):
    """U4.2 (ADR-0019): bulut hesabı account_id ile tanınır; anahtar dizinde attr:account_id türüyle durur."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    first = store.apply(rec("vCenter", "acc-1", uuid.uuid4(), cls="cmdb_ci_cloud_service_account",
                            name="Üretim aboneliği", account_id="4F2A-99B1"))
    second = store.apply(rec("BMC", "acc-x", uuid.uuid4(), cls="cmdb_ci_cloud_service_account",
                             name="Azure Prod", account_id="4f2a-99b1"))
    assert first.ci_sys_id and second.ci_sys_id == first.ci_sys_id
    keys = fetch(as_reconciler, "SELECT key_type, value FROM ingest.identity_key WHERE ci_sys_id = %s "
                                "AND key_type LIKE 'attr:%%'", first.ci_sys_id)
    assert keys == [("attr:account_id", "4f2a-99b1")]
    doc = fetch(as_reconciler, "SELECT class_attributes FROM cmdb.cmdb_ci WHERE sys_id = %s", first.ci_sys_id)[0][0]
    assert doc["account_id"]  # sınıf alanı JSONB'de, sözlük tetikleyicisinden geçti


def test_identity_key_type_constraint_rejects_unknown_types(conn):
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute("INSERT INTO ingest.identity_key (key_type, value, ci_sys_id) "
                     "VALUES ('attr:Kötü Alan', 'x', repeat('0', 32))")
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute("INSERT INTO ingest.identity_key (key_type, value, ci_sys_id) VALUES ('hostname', 'x', repeat('0', 32))")


def test_ownership_fields_follow_governance(as_reconciler, metadata):
    """U4.3: maliyet merkezini ITSM yazar, keşif ezemez; sahiplik onayını yalnızca Manual (onay akışı) yazar."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    cc, other = "cc" + "0" * 30, "cd" + "0" * 30
    sn = store.apply(rec("ServiceNow", "sn-own", uuid.uuid4(), name="srv-own", serial_number="CZJ0000077",
                         cost_center=cc, attested="true"))
    bmc = store.apply(rec("BMC", "b-own", uuid.uuid4(), name="srv-own", serial_number="CZJ0000077",
                          cost_center=other, attested=True))
    assert bmc.ci_sys_id == sn.ci_sys_id
    row = fetch(as_reconciler, "SELECT cost_center, attested, attested_by FROM cmdb.cmdb_ci WHERE sys_id = %s",
                sn.ci_sys_id)[0]
    assert row == (cc, None, None)
    winners, conflicts = fetch(as_reconciler, "SELECT winners, conflicts FROM cmdb.ci_reconciliation_state "
                                              "WHERE ci_sys_id = %s", sn.ci_sys_id)[0]
    # Yetkili kaynak değer verdi: keşif aracının denemesi kazanan kararda "yetkisiz" olarak durur
    assert winners["cost_center"]["source"] == "ServiceNow" and "BMC" in winners["cost_center"]["unauthorized"]
    # Onayı yazmaya yetkili hiçbir kaynak yok: değer yazılmaz, iki deneme de çakışma olarak raporlanır
    assert {"ServiceNow", "BMC"} == {a[0] for a in conflicts["attested"]}
