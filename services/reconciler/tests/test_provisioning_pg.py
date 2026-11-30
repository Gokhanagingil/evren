"""Hazırlama rolü ve self-service talepleri (S1.5, F1-31, ADR-0052) — gerçek uzlaştırıcı ve PostgreSQL.

Talepteki niyet CI açılmadan Evren'e gelir: onaylı ama kurulmamış sunucu "Kurulum bekliyor" CI'ı olarak doğar, sahip,
maliyet merkezi, ortam ve uygulama hizmeti bağıyla. Keşif makineyi görünce kimlikle (FQDN) aynı CI'a bağlanır ve
gözlemlediği alanlarda kazanır; yönetişim alanlarını ezemez (kural 5). Niyet ITSM'in ve elle girişin gerisindedir.
Kaynaklar sentetik simülatörlerdir; gerçek self-service kabulü değildir (U10)."""
from __future__ import annotations

import uuid

from test_connector_servicenow_pg import APP, NOW, fetch, run
from test_manual_pg import _edit

from evren_core.envelope import IngestRecord
from evren_reconciler import ReconcilerStore

SVC = "5a01c2d3e4f5061728394a5b6c7d8e01"   # örnek uygulama hizmeti: Müşteri Portalı - Üretim
OWNER = "b2c3d4e5f60718293a4b5c6d7e8f90a1"
CC = "d4e5f60718293a4b5c6d7e8f90a1b2c3"
DOMAIN = "corp.ornek.local"


def ci_by_link(conn, ds, key):
    rows = fetch(conn, "SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s "
                       "AND active", ds, key)
    return rows[0][0] if rows else None


def golden(conn, ci, *cols):
    return fetch(conn, f"SELECT {', '.join(cols)} FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0]  # sütunlar test sabiti


def winner(conn, ci, attr):
    return fetch(conn, "SELECT winners->%s->>'source' FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                 attr, ci)[0][0]


def request(run, number, host, *, state="in_progress", os="Red Hat Enterprise Linux 9", owner=OWNER, **extra):
    attrs = {"name": host, "fqdn": f"{host}.{DOMAIN}", "os": os, "cpu_count": 8, "ram": 32768, "owned_by": owner,
             "cost_center": CC, "used_for": "Production",
             "install_status": {"approved": 4, "in_progress": 4, "completed": 1}[state], **extra}
    cls = "cmdb_ci_win_server" if "Windows" in os else "cmdb_ci_linux_server"
    return IngestRecord(data_source="SelfService", run_id=run, source_key=number, class_hint=cls, attributes=attrs,
                        context={"request_number": number, "request_state": state, "requested_by": "ayse.demir"},
                        observed_at=NOW)


def discovered(run, key, host, *, os="Red Hat Enterprise Linux 9.4 (Plow)", cpu=4, serial=None):
    cls = "cmdb_ci_win_server" if "Windows" in os else "cmdb_ci_linux_server"
    return IngestRecord(data_source="BMC", run_id=run, source_key=key, class_hint=cls, observed_at=NOW, attributes={
        "name": host, "fqdn": f"{host}.{DOMAIN}", "os": os, "cpu_count": cpu, "ram": 15872,
        "serial_number": serial or f"VMware-42 {uuid.uuid4().hex[:8]}"})


def apply_run(store, ds, *records):
    run_id = uuid.uuid4()
    store.start_run(run_id, ds, started_at=NOW)
    out = [store.apply(r(run_id) if callable(r) else r) for r in records]
    store.finish_run(run_id)
    return out


def test_requests_from_the_simulator_flow_into_cis_with_intent(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    for name in ("servicenow", "bmc", "self_service"):
        run(store, name)
    # Tamamlanmış talep keşfin ve ServiceNow'un gördüğü sunucuya bağlanır: tek CI, dört kaynak
    assert ci_by_link(as_reconciler, "SelfService", "SS-2026-000412") == APP
    assert winner(as_reconciler, APP, "owned_by") == "ServiceNow"  # ITSM, niyetten önce gelir
    assert winner(as_reconciler, APP, "os") == "BMC"                # keşif gözlemi niyetten önce gelir
    # Hazırlanıyor: kurulum bekliyor CI'ı, talepteki niyetle
    new = ci_by_link(as_reconciler, "SelfService", "SS-2026-000587")
    assert new not in (None, APP)
    assert golden(as_reconciler, new, "name", "fqdn", "sys_class_name", "install_status", "used_for", "owned_by",
                  "cost_center", "class_attributes->>'cpu_count'") == (
        "ist-app-07", "ist-app-07.corp.ornek.local", "cmdb_ci_linux_server", 4, "Production", OWNER, CC, "8")
    # Uygulama hizmeti yeni sunucuya bağımlı (CSDM); ilişkiyi talep bildirir
    assert fetch(as_reconciler, """SELECT r.discovery_source FROM cmdb.cmdb_rel_ci r
                                     JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type AND t.name = 'Depends on::Used by'
                                    WHERE r.parent = %s AND r.child = %s""", SVC, new) == [("SelfService",)]
    win = ci_by_link(as_reconciler, "SelfService", "SS-2026-000601")
    assert golden(as_reconciler, win, "sys_class_name", "install_status", "used_for") == (
        "cmdb_ci_win_server", 4, "Test")
    unseen = ci_by_link(as_reconciler, "SelfService", "SS-2026-000377")  # tamamlandı ama keşif görmüyor (S1.5b)
    assert golden(as_reconciler, unseen, "install_status") == (1,)
    # Kapsam dışı talepler kayıt olmaz (4 sunucu talebi + 2 kaynak artırma kanıtı, ADR-0053); kuyruğa düşen yok
    assert fetch(as_reconciler, "SELECT class_hint, count(*) FROM ingest.source_record WHERE data_source = 'SelfService' "
                                "GROUP BY 1 ORDER BY 1") == [("change_evidence", 2), ("cmdb_ci_linux_server", 3),
                                                             ("cmdb_ci_win_server", 1)]
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.match_candidate WHERE data_source = 'SelfService'") == [
        (0,)]
    # Hazırlama gözlemci değildir: CI'ı canlı tutmaz, eskime kararına katılmaz (ADR-0028)
    assert "SelfService" not in store._observer_sources()
    # Bağlam kaynak kaydında; kimlik dizinine girmez
    ctx, ext = fetch(as_reconciler, "SELECT context, external_ids FROM ingest.source_record "
                                    "WHERE data_source = 'SelfService' AND source_key = 'SS-2026-000587'")[0]
    assert ctx["request_state"] == "in_progress" and ctx["requested_by"] == "ayse.demir" and ext == {}
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE key_type = 'ext' "
                                "AND value LIKE 'request%%'") == [(0,)]


def test_discovery_joins_the_pending_ci_and_wins_what_it_observes(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    host, number = f"ist-yeni-{tag}", f"SS-T-{tag}"
    [pending] = apply_run(store, "SelfService", lambda r: request(r, number, host))
    assert pending.outcome == "new"
    assert golden(as_reconciler, pending.ci_sys_id, "install_status", "class_attributes->>'cpu_count'") == (4, "8")
    [seen] = apply_run(store, "BMC", lambda r: discovered(r, f"bmc-{tag}", host, cpu=4))
    assert (seen.ci_sys_id, seen.outcome) == (pending.ci_sys_id, "rule_match")  # aynı CI (FQDN), yeni CI yok
    ci = pending.ci_sys_id
    assert golden(as_reconciler, ci, "class_attributes->>'cpu_count'", "class_attributes->>'os'", "owned_by",
                  "install_status") == ("4", "Red Hat Enterprise Linux 9.4 (Plow)", OWNER, 4)
    assert winner(as_reconciler, ci, "cpu_count") == "BMC" and winner(as_reconciler, ci, "owned_by") == "SelfService"
    # Talep tamamlanınca kurulum durumu "Kurulu" olur; keşif bu alanı yazamaz
    apply_run(store, "SelfService", lambda r: request(r, number, host, state="completed"))
    assert golden(as_reconciler, ci, "install_status") == (1,)
    assert fetch(as_reconciler, "SELECT count(*) FROM cmdb.cmdb_ci WHERE name = %s", host) == [(1,)]


def test_request_arriving_after_discovery_attaches_to_the_seen_machine(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    host = f"ist-once-{tag}"
    [seen] = apply_run(store, "BMC", lambda r: discovered(r, f"bmc-{tag}", host))
    assert golden(as_reconciler, seen.ci_sys_id, "owned_by", "install_status") == (None, None)
    [req] = apply_run(store, "SelfService", lambda r: request(r, f"SS-T-{tag}", host, state="completed"))
    assert req.ci_sys_id == seen.ci_sys_id
    assert golden(as_reconciler, seen.ci_sys_id, "owned_by", "cost_center", "install_status") == (OWNER, CC, 1)


def test_intent_yields_to_servicenow_and_to_manual_edits(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    host, other = f"ist-sahip-{tag}", "c" * 32
    sn_id = uuid.uuid4().hex  # geçiş döneminde ServiceNow'da kayıtlı sunucu (sys_id korunur)
    [sn] = apply_run(store, "ServiceNow", lambda r: IngestRecord(
        data_source="ServiceNow", run_id=r, source_key=sn_id, class_hint="cmdb_ci_linux_server", observed_at=NOW,
        attributes={"name": host, "fqdn": f"{host}.{DOMAIN}", "owned_by": other}, external_ids={"sn_sys_id": sn_id}))
    [req] = apply_run(store, "SelfService", lambda r: request(r, f"SS-T-{tag}", host, state="completed"))
    ci = req.ci_sys_id
    assert ci == sn.ci_sys_id == sn_id
    assert golden(as_reconciler, ci, "owned_by", "cost_center") == (other, CC)  # ITSM sahipte önce; maliyet talepten
    manual = "d" * 32  # Evren arayüzünde elle düzeltme (API isteği → uzlaştırma)
    _edit(as_reconciler, ci, {"owned_by": manual})
    [res] = [r for r in store.apply_manual_edits() if r.ci_sys_id == ci]
    assert res.outcome == "manual" and golden(as_reconciler, ci, "owned_by") == (manual,)


def test_os_conflict_with_the_request_goes_to_the_queue(as_reconciler, metadata):
    """Linux istenmiş makinenin adını taşıyan Windows makine başka bir makine olabilir (kural 7): insan karar verir."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    host = f"ist-catisma-{tag}"
    [req] = apply_run(store, "SelfService", lambda r: request(r, f"SS-T-{tag}", host))
    [seen] = apply_run(store, "BMC", lambda r: discovered(r, f"bmc-{tag}", host, os="Microsoft Windows Server 2022"))
    assert seen.outcome == "review" and ci_by_link(as_reconciler, "BMC", f"bmc-{tag}") is None
    assert golden(as_reconciler, req.ci_sys_id, "install_status", "class_attributes->>'os'") == (
        4, "Red Hat Enterprise Linux 9")
