"""Automic (UC4) istemcisi ve iş eşlemesi (S1.5b, F1-31, ADR-0053): ad kalıbı ve zaman süzgeci, azalan sırada çalışma
numarasıyla sayfalama, değişken adlarının sadeleştirilmesi, ilerlemeyen sayfa, sızıntısız hata, kayıt/oynatma,
durum sınıfı ve kanıt eşlemesi. Kaynak ``AutomicSimulator`` (sentetik); gerçek Automic kabulü değildir."""
from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from evren_core.connectors.gateway import DryRunGateway
from evren_core.connectors.http import HttpClient, HttpError, RecordingTransport, ReplayTransport
from evren_core.connectors.mapping import FieldMapping
from evren_core.connectors.runtime import ConnectorRunner, load_mappings
from evren_core.connectors.sources import SOURCES
from evren_core.connectors.sources.automic import AutomicClient, AutomicSimulator, _variables, status_class
from evren_core.reference import ReferenceDataError, coerce_reference, evidence_sys_id

REPO = Path(__file__).resolve().parents[3]
SAMPLES = REPO / "connectors" / "automic" / "samples"
MAPPING = REPO / "connectors" / "automic" / "execution.mapping.yaml"
PW = "sim-" + secrets.token_hex(8)
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
BASE = "https://awi.test/ae/api/v1/100"


def client(sim=None, page_size: int = 2, **kw) -> AutomicClient:
    sim = sim or AutomicSimulator.from_dir(SAMPLES)
    return AutomicClient(HttpClient(BASE, transport=sim, retries=0, auth_header=HttpClient.basic("EVREN/SERVIS", PW)),
                         page_size=page_size, clock=lambda: NOW, **kw)


def test_status_codes_are_classified():
    assert [status_class(c) for c in (1900, "1900", 1800, 1850, 1550, 1300, 1700, 1910, None, "x")] == [
        "ended_ok", "ended_ok", "ended_not_ok", "ended_not_ok", "active", "active", "active", "other", "other",
        "other"]


def test_variables_both_shapes():
    assert _variables({"data": [{"name": "&HOSTNAME#", "value": "a"}, {"name": "bad name", "value": "x"}]}) == {
        "HOSTNAME": "a"}
    assert _variables({"data": {"&request_no#": "SS-1", "&DOMAIN#": None}}) == {"REQUEST_NO": "SS-1"}
    with pytest.raises(HttpError, match="biçimde"):
        _variables({"rows": []})


def test_paging_by_run_id_with_name_and_time_filters():
    sim = AutomicSimulator.from_dir(SAMPLES)
    rows = list(client(sim, page_size=2).fetch())
    # VM_* kalıbı, son 30 gün: yedekleme işi ve 15.09'daki iş dışarıda; azalan sıra, tekrar yok
    assert [r["run_id"] for r in rows] == ["1004880", "1004871", "1004862", "1004790"]
    assert [q.get("start_at_run_id") for q in sim.queries] == [None, "1004871", "1004862"]
    assert all(q["name"] == "VM_*" and q["include_deactivated"] == "true" and q["time_frame_from"] ==
               "2026-10-31T09:00:00Z" for q in sim.queries)
    first = next(r for r in rows if r["run_id"] == "1004790")
    assert first["_state"] == "ended_ok" and first["variables"]["REQUEST_NO"] == "SS-2026-000603"
    assert sim.variable_calls == 4


def test_delta_starts_at_since():
    sim = AutomicSimulator.from_dir(SAMPLES)
    rows = list(client(sim).fetch("delta", since=datetime(2026, 11, 27, tzinfo=UTC)))
    assert sim.queries[0]["time_frame_from"] == "2026-11-27T00:00:00Z"
    assert [r["run_id"] for r in rows] == ["1004880", "1004862"]


def test_stalled_paging_is_an_error_not_a_loop():
    with pytest.raises(HttpError, match="ilerlemiyor"):
        list(client(AutomicSimulator.from_dir(SAMPLES, stall=True)).fetch())


def test_errors_carry_no_body_or_password_and_options_are_checked():
    no_auth = AutomicClient(HttpClient(BASE, transport=AutomicSimulator.from_dir(SAMPLES), retries=0), clock=lambda: NOW)
    with pytest.raises(HttpError) as exc:
        list(no_auth.fetch())
    assert exc.value.status == 401 and "gizli" not in str(exc.value) and PW not in str(exc.value)
    for kw, msg in (({"page_size": 1}, "Sayfa"), ({"lookback_days": 0}, "Geriye"), ({"workflows": ("vm; drop",)}, "kalıb")):
        with pytest.raises(HttpError, match=msg):
            client(**kw)


def test_record_and_replay_keep_no_password(tmp_path):
    rec = RecordingTransport(AutomicSimulator.from_dir(SAMPLES), tmp_path, {"page_size": 2})
    http = HttpClient(BASE, transport=rec, retries=0, auth_header=HttpClient.basic("EVREN/SERVIS", PW))
    recorded = list(AutomicClient(http, page_size=2, clock=lambda: NOW).fetch())
    rec.save()
    assert PW not in "".join(f.read_text(encoding="utf-8") for f in tmp_path.iterdir())
    replay = HttpClient(BASE, transport=ReplayTransport.from_dir(tmp_path), retries=0)
    assert list(AutomicClient(replay, page_size=2, clock=lambda: NOW).fetch()) == recorded


def test_registered_and_samples_synthetic():
    spec = SOURCES["automic"]
    assert (spec.data_source, spec.auth, spec.mapping_dir) == ("Automic", "basic", "automic")
    assert "SENTETİK" in json.loads((SAMPLES / "executions.json").read_text(encoding="utf-8"))["_aciklama"]


# ------------------------------------------------------------------ eşleme: onaylı değişiklik kanıtı
def mapped(run_id: str):
    rows = {r["run_id"]: r for r in client(page_size=10).fetch()}
    m = FieldMapping.from_dict(yaml.safe_load(MAPPING.read_text(encoding="utf-8")))
    return m.apply(rows[run_id], run_id=uuid4(), observed_at=NOW)


def test_job_becomes_automation_evidence_linked_to_its_request():
    rec = mapped("1004790")
    assert rec.class_hint == "change_evidence" and rec.source_key == "1004790" and rec.external_ids == {}
    assert rec.attributes == {"kind": "automation", "number": "İş 1004790", "short_description": "VM_RESIZE_LINUX",
                              "type": "normal", "state": "closed", "approval": "not_requested",
                              "work_start": "2026-11-21T22:02:00Z", "work_end": "2026-11-21T22:14:00Z",
                              "target": "ist-app-02.corp.ornek.local", "request_number": "SS-2026-000603"}
    assert rec.context["workflow"] == "VM_RESIZE_LINUX"
    assert mapped("1004862").attributes["state"] == "implement"     # sürüyor
    assert mapped("1004880").attributes["state"] == "canceled"      # yarıda kaldı: yetki vermez
    assert "request_number" not in mapped("1004871").attributes     # talebi olmayan iş


def test_dry_run_and_evidence_values_fit_the_table(tmp_path):
    report = ConnectorRunner(client(), load_mappings(REPO / "connectors" / "automic", "Automic"),
                             DryRunGateway(tmp_path / "o.jsonl")).run()
    assert report.completed and (report.fetched, report.sent) == (4, 4) and report.by_class == {"change_evidence": 4}
    values = coerce_reference("change_evidence", "1004790", mapped("1004790").attributes)
    assert values["work_end"] == datetime(2026, 11, 21, 22, 14, tzinfo=UTC) and values["kind"] == "automation"
    with pytest.raises(ReferenceDataError, match="sözlükte"):
        coerce_reference("change_evidence", "x", {"kind": "otomasyon", "number": "İş 1"})
    with pytest.raises(ReferenceDataError, match="100"):
        coerce_reference("change_evidence", "x", {"kind": "request", "number": "S" * 101})
    assert evidence_sys_id("Automic", "1") != evidence_sys_id("SelfService", "1")
    assert len(evidence_sys_id("Automic", "1")) == 32
