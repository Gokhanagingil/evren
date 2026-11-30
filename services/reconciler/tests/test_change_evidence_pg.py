"""Hazırlama kanıtı ve yetkisiz değişiklik tespiti (S1.5b, F1-31, ADR-0053) — gerçek uzlaştırıcı ve PostgreSQL.

Self-service'teki kaynak artırma talebi ve Automic otomasyon işi, ServiceNow değişiklik kaydının yanında onaylı
değişiklik kanıtıdır. İşin onayı bağlı olduğu talepten gelir; talebi olmayan veya başka makinenin talebine bağlanan iş
tek başına yetki vermez. Kaynaklar sentetik simülatörlerdir; gerçek kabul değildir (U10)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from conftest import REPO
from test_connector_servicenow_pg import APP, fetch
from test_connector_servicenow_pg import run as run_source

from evren_core.connectors.gateway import DryRunGateway
from evren_core.connectors.http import HttpClient
from evren_core.connectors.runtime import ConnectorRunner, load_mappings
from evren_core.connectors.sources.automic import AutomicClient, AutomicSimulator
from evren_core.envelope import IngestRecord
from evren_reconciler import ReconcilerStore

T0 = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=8)
DOMAIN = "corp.ornek.local"
MUH11 = "6c2d3e4f5061728394a5b6c7d8e9f0a1"  # ServiceNow örneğindeki ist-muh-11


def bmc(run, key, host, ram, at):
    return IngestRecord(data_source="BMC", run_id=run, source_key=key, class_hint="cmdb_ci_linux_server",
                        observed_at=at, attributes={"name": host, "fqdn": f"{host}.{DOMAIN}",
                                                    "serial_number": f"SER-{key}", "os": "RHEL 9.4", "ram": ram})


def evidence(ds, key, run, **attrs):
    return IngestRecord(data_source=ds, run_id=run, source_key=key, class_hint="change_evidence", attributes=attrs,
                        observed_at=T0)


def apply_run(store, ds, at, *makers):
    """Değişenler kipinde çalışma: tek kayıtlık çalışma devre kesicide hacim düşüşü sayılmaz."""
    run_id = uuid.uuid4()
    store.start_run(run_id, ds, mode="delta", started_at=at)
    out = [store.apply(m(run_id)) for m in makers]
    store.finish_run(run_id, finished_at=at + timedelta(minutes=5))
    return out


def changed_host(store, tag):
    """Sunucu T0'da 16 GB, T1'de 32 GB görülür: RAM değişikliği T0–T1 arasında (gözlem)."""
    host = f"degisim-{tag}"
    [first] = apply_run(store, "BMC", T0, lambda r: bmc(r, f"b-{tag}", host, 16384, T0))
    apply_run(store, "BMC", T1, lambda r: bmc(r, f"b-{tag}", host, 32768, T1))
    return first.ci_sys_id, f"{host}.{DOMAIN}"


def request(number, target, *, state="scheduled", approval="approved", start=None, end=None):
    return lambda r: evidence("SelfService", number, r, kind="request", number=number, type="normal", state=state,
                              approval=approval, short_description="Kaynak artırma", target=target,
                              work_start=start, work_end=end)


def job(run_no, target, *, request_number=None, start=T0 + timedelta(hours=2), end=T0 + timedelta(hours=2, minutes=12),
        state="closed"):
    return lambda r: evidence("Automic", str(run_no), r, kind="automation", number=f"İş {run_no}", type="normal",
                              state=state, approval="not_requested", short_description="VM_RESIZE_LINUX",
                              target=target, work_start=start, work_end=end, request_number=request_number)


def verdict(conn, ci):
    return fetch(conn, """SELECT verdict, change_number, change_kind, detail->>'window' FROM insight.config_change
                           WHERE ci_sys_id = %s AND attribute = 'ram'""", ci)[0]


def evaluate(store, clock):
    clock[0] = T1 + timedelta(hours=2)
    return store.evaluate_config_changes()


@pytest.fixture
def world(as_reconciler, metadata):
    clock = [T0]
    return ReconcilerStore(as_reconciler, metadata, clock=lambda: clock[0]), clock


def test_evidence_from_the_simulators_lands_on_the_right_ci(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: T0)
    for name in ("servicenow", "bmc", "self_service"):
        run_source(store, name)
    sim = AutomicSimulator.from_dir(REPO / "connectors/automic/samples")
    client = AutomicClient(HttpClient("https://awi.test/ae/api/v1/100", transport=sim,
                                      auth_header=HttpClient.basic("EVREN/SERVIS", "x"), retries=0),
                           clock=lambda: datetime(2026, 11, 30, tzinfo=UTC))
    gw = type("G", (DryRunGateway,), {"sent": [], "send": lambda self, run_id, recs: (self.sent.extend(recs),
                                                                                      DryRunGateway.send(self, run_id,
                                                                                                         recs))[1]})()
    assert ConnectorRunner(client, load_mappings(REPO / "connectors/automic", "Automic"), gw).run().completed
    apply_run(store, "Automic", T0, *[(lambda r, x=x: x.model_copy(update={"run_id": r})) for x in gw.sent])
    rows = {r[0]: r[1:] for r in fetch(as_reconciler, """SELECT number, kind, state, approval, ci_sys_id, target,
                                                                 request_number FROM ref.change_evidence""")}
    assert rows["SS-2026-000603"] == ("request", "closed", "approved", APP, "ist-app-02.corp.ornek.local", None)
    assert rows["SS-2026-000611"][:4] == ("request", "scheduled", "approved", MUH11)  # Windows sunucu, iş yarıda
    assert rows["İş 1004790"] == ("automation", "closed", "not_requested", APP, "ist-app-02.corp.ornek.local",
                                  "SS-2026-000603")
    assert rows["İş 1004871"][-1] is None and rows["İş 1004880"][1] == "canceled"
    pending = fetch(as_reconciler, "SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = 'SelfService' "
                                   "AND source_key = 'SS-2026-000587'")[0][0]
    assert rows["İş 1004862"][1:4] == ("implement", "not_requested", pending)  # kurulum bekliyor CI'ı
    assert "İş 1004891" not in rows  # yedekleme işi ad süzgecinde kalır
    # kanıt CI açmaz, kimlik bağı kurmaz
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_link WHERE data_source = 'Automic'") == [(0,)]


def test_job_of_an_approved_request_authorizes_the_change(as_reconciler, world):
    store, clock = world
    tag = uuid.uuid4().hex[:6]
    ci, fqdn = changed_host(store, tag)
    number = f"SS-T-{tag}"
    apply_run(store, "SelfService", T0, request(number, fqdn, start=None))  # onaylı, henüz başlamamış: pencere yok
    apply_run(store, "Automic", T0, job(f"7{tag[:5]}", fqdn.upper(), request_number=number))
    assert evaluate(store, clock)["authorized"] == 1
    assert verdict(as_reconciler, ci) == ("authorized", f"İş 7{tag[:5]} ({number})", "automation", "gerçekleşen")


def test_job_without_request_or_for_another_machine_does_not_authorize(as_reconciler, world):
    store, clock = world
    tag = uuid.uuid4().hex[:6]
    ci, fqdn = changed_host(store, tag)
    other = f"SS-B-{tag}"
    apply_run(store, "SelfService", T0, request(other, f"baska-{tag}.{DOMAIN}"))   # başka makinenin talebi
    apply_run(store, "Automic", T0, job(f"8{tag[:5]}", fqdn), job(f"9{tag[:5]}", fqdn, request_number=other))
    assert evaluate(store, clock)["unauthorized"] == 1
    assert verdict(as_reconciler, ci)[0] == "unauthorized"
    (details, text), = fetch(as_reconciler, """SELECT details, explanation FROM insight.anomaly
                                              WHERE kind = 'unauthorized_change' AND ci_sys_id = %s""", ci)
    reasons = {c["number"]: c["reason"] for c in details["considered"]}
    assert "istenmedi" in reasons[f"İş 8{tag[:5]}"] and "istenmedi" in reasons[f"İş 9{tag[:5]} ({other})"]
    assert "kapsayan onaylı değişiklik kaydı yok" in text


def test_request_in_progress_authorizes_from_its_approval(as_reconciler, world):
    store, clock = world
    tag = uuid.uuid4().hex[:6]
    ci, fqdn = changed_host(store, tag)
    number = f"SS-P-{tag}"
    apply_run(store, "SelfService", T0, request(number, fqdn, state="implement", start=T0 - timedelta(hours=1)))
    assert evaluate(store, clock)["authorized"] == 1
    assert verdict(as_reconciler, ci) == ("authorized", number, "request", "gerçekleşen")


def test_rejected_request_and_failed_job_do_not_authorize(as_reconciler, world):
    store, clock = world
    tag = uuid.uuid4().hex[:6]
    _ci, fqdn = changed_host(store, tag)
    number = f"SS-R-{tag}"
    apply_run(store, "SelfService", T0, request(number, fqdn, state="canceled", approval="rejected",
                                                 start=T0, end=T1))
    apply_run(store, "Automic", T0, job(f"6{tag[:5]}", fqdn, request_number=number, state="canceled"))
    assert evaluate(store, clock)["unauthorized"] == 1


def test_evidence_is_kept_and_written_only_by_the_change_role(as_reconciler, world, metadata):
    store, _ = world
    tag = uuid.uuid4().hex[:6]
    [res] = apply_run(store, "SelfService", T0, request(f"SS-K-{tag}", f"yok-{tag}.{DOMAIN}"))
    assert res.outcome == "reference" and res.ci_sys_id is None  # CI yok: değerlendirmede FQDN ile aranır
    gone = IngestRecord(data_source="SelfService", run_id=uuid.uuid4(), source_key=f"SS-K-{tag}",
                        class_hint="change_evidence", attributes={"kind": "request", "number": f"SS-K-{tag}"},
                        deleted=True, observed_at=T1)
    assert store.apply(gone).outcome in ("reference_kept", "unchanged")
    bad = evidence("BMC", f"x-{tag}", uuid.uuid4(), kind="request", number="SAHTE", state="closed", approval="approved")
    assert store.apply(bad).outcome == "reference_skipped"  # keşif rolü onay kanıtı yazamaz
    assert fetch(as_reconciler, "SELECT count(*) FROM ref.change_evidence WHERE number = 'SAHTE'") == [(0,)]
    as_reconciler.execute("RESET ROLE")
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        as_reconciler.execute("DELETE FROM ref.change_evidence WHERE source_key = %s", (f"SS-K-{tag}",))
    as_reconciler.execute("SET ROLE evren_app_reconciler")
