"""Self-service istemcisi ve sunucu talebi eşlemesi (S1.5, F1-31, ADR-0052): imleçli sayfalama, delta, yarıda kalan
çekme, sızıntısız hata, kayıt/oynatma, kapsam (yalnız onaylı yeni sunucu talebi), niyet alanları ve bağlamın kimliğe
girmemesi. Kaynak ``SelfServiceSimulator`` (sentetik); gerçek self-service kabulü değildir."""
from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from evren_core.connectors.gateway import DryRunGateway
from evren_core.connectors.http import HttpClient, HttpError, RecordingTransport, ReplayTransport
from evren_core.connectors.mapping import FieldMapping
from evren_core.connectors.runtime import ConnectorRunner, load_mappings
from evren_core.connectors.sources import SOURCES
from evren_core.connectors.sources.self_service import SelfServiceClient, SelfServiceSimulator
from evren_core.envelope import IngestRecord
from evren_core.identity.adapters import source_record_from_ingest as from_ingest
from evren_core.identity.keys import extract_keys

REPO = Path(__file__).resolve().parents[3]
SAMPLES = REPO / "connectors" / "self_service" / "samples"
MAPPING = REPO / "connectors" / "self_service" / "server_request.mapping.yaml"
TOKEN = "sim-" + secrets.token_hex(8)
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)


def client(sim=None, page_size: int = 3) -> SelfServiceClient:
    sim = sim or SelfServiceSimulator.from_dir(SAMPLES)
    return SelfServiceClient(HttpClient("https://self.test", transport=sim, retries=0,
                                        auth_header=HttpClient.bearer(TOKEN)), page_size=page_size)


def samples() -> dict[str, dict]:
    return {r["number"]: r for r in json.loads((SAMPLES / "requests.json").read_text(encoding="utf-8"))["requests"]}


def mapped(number: str) -> IngestRecord | None:
    import yaml

    m = FieldMapping.from_dict(yaml.safe_load(MAPPING.read_text(encoding="utf-8")))
    return m.apply(samples()[number], run_id=uuid4(), observed_at=NOW)


# ------------------------------------------------------------------ istemci
def test_cursor_paging_reads_every_server_request_and_only_reads():
    sim = SelfServiceSimulator.from_dir(SAMPLES)
    rows = list(client(sim, page_size=3).fetch())
    servers = [r for r in samples().values() if r["category"] == "server"]
    assert [r["number"] for r in rows] == sorted(r["number"] for r in servers)
    assert [q.get("cursor") for q in sim.queries] == [None, "o3", "o6"]  # imleç saydam; istemci geri verir
    assert all(q["category"] == "server" and q["limit"] == "3" for q in sim.queries)


def test_delta_asks_only_changed_requests():
    sim = SelfServiceSimulator.from_dir(SAMPLES)
    rows = list(client(sim).fetch("delta", since=datetime(2026, 11, 22, 0, 0, tzinfo=UTC)))
    assert sim.queries[0]["updated_since"] == "2026-11-22T00:00:00Z"
    assert {r["number"] for r in rows} == {"SS-2026-000587", "SS-2026-000601", "SS-2026-000615",
                                           "SS-2026-000598", "SS-2026-000611"}


def test_lost_page_is_a_partial_pull_not_a_short_list():
    with pytest.raises(HttpError, match="yarıda kaldı"):
        list(client(SelfServiceSimulator.from_dir(SAMPLES, lose_last_page=True)).fetch())


def test_errors_carry_no_server_body_or_token():
    no_token = SelfServiceClient(HttpClient("https://self.test", transport=SelfServiceSimulator.from_dir(SAMPLES),
                                            retries=0))
    with pytest.raises(HttpError) as exc:
        list(no_token.fetch())
    assert exc.value.status == 401 and "gizli" not in str(exc.value)
    with pytest.raises(HttpError) as exc:
        list(client(SelfServiceSimulator.from_dir(SAMPLES, fail_on_call=2)).fetch())
    assert exc.value.status == 503 and TOKEN not in str(exc.value)


def test_bad_page_shapes_are_rejected():
    class Bad(SelfServiceSimulator):
        def __init__(self, page):
            super().__init__([])
            self.page = page

        def send(self, method, url, headers, body, timeout):
            return self._json(200, self.page)

    for page, msg in (({"rows": []}, "biçim"), ({"items": [{"state": "x"}]}, "numara"),
                      ({"items": [{"number": "A"}], "next_cursor": 5}, "imleci")):
        with pytest.raises(HttpError, match=msg):
            list(client(Bad(page)).fetch())
    with pytest.raises(HttpError, match="Sayfa boyutu"):
        client(page_size=5000)


def test_record_and_replay_keep_no_token(tmp_path):
    rec = RecordingTransport(SelfServiceSimulator.from_dir(SAMPLES), tmp_path, {"page_size": 3})
    http = HttpClient("https://self.test", transport=rec, retries=0, auth_header=HttpClient.bearer(TOKEN))
    recorded = list(SelfServiceClient(http, page_size=3).fetch())
    rec.save()
    assert TOKEN not in "".join(f.read_text(encoding="utf-8") for f in tmp_path.iterdir())
    replay = HttpClient("https://self.test", transport=ReplayTransport.from_dir(tmp_path), retries=0)
    assert list(SelfServiceClient(replay, page_size=3).fetch()) == recorded


def test_registered_with_bearer_auth_and_simulator():
    spec = SOURCES["self_service"]
    assert (spec.data_source, spec.auth, spec.mapping_dir) == ("SelfService", "bearer", "self_service")
    assert spec.simulator == SelfServiceSimulator.from_dir


def test_samples_are_synthetic():
    doc = json.loads((SAMPLES / "requests.json").read_text(encoding="utf-8"))
    assert "SENTETİK" in doc["_aciklama"]
    assert all("SENTETİK" in r["owner"]["name"] for r in doc["requests"])


# ------------------------------------------------------------------ eşleme: kapsam ve niyet
def test_open_request_becomes_a_pending_install_server_with_intent():
    rec = mapped("SS-2026-000587")
    assert rec is not None and rec.class_hint == "cmdb_ci_linux_server" and rec.source_key == "SS-2026-000587"
    a = rec.attributes
    assert a["install_status"] == 4 and a["used_for"] == "Production"  # hazırlanıyor → kurulum bekliyor
    assert (a["name"], a["fqdn"], a["ip_address"]) == ("ist-app-07", "ist-app-07.corp.ornek.local", "10.20.30.57")
    assert (a["cpu_count"], a["ram"], a["disk_space"]) == (8, 32768, 300.0)  # istenen boyut
    assert a["owned_by"] == "b2c3d4e5f60718293a4b5c6d7e8f90a1" and a["cost_center"] == "d4e5f60718293a4b5c6d7e8f90a1b2c3"
    [rel] = rec.relations  # uygulama hizmeti bu sunucuya bağımlı
    assert (rel.type, rel.direction, rel.target_data_source, rel.target_source_key) == (
        "Depends on::Used by", "child", "ServiceNow", "5a01c2d3e4f5061728394a5b6c7d8e01")
    assert rec.external_ids == {}  # talep numarası CI kimliği değildir
    assert rec.context == {"request_number": "SS-2026-000587", "request_type": "new_server",
                           "request_state": "in_progress", "requested_by": "ayse.demir",
                           "requested_on": "2026-11-18T09:12:00Z", "automation_run": "1004862"}


def test_completed_and_windows_requests():
    done = mapped("SS-2026-000412")
    assert done.attributes["install_status"] == 1 and done.context["completed_on"] == "2026-10-03T11:05:00Z"
    win = mapped("SS-2026-000601")
    assert win.class_hint == "cmdb_ci_win_server" and win.attributes["used_for"] == "Test"
    assert win.relations == [] and win.attributes["install_status"] == 4


@pytest.mark.parametrize("number", ["SS-2026-000615",   # taslak: onaylanmamış niyet CI açmaz
                                    "SS-2026-000590",   # reddedildi
                                    "SS-2026-000598",   # ad atanmamış: kimliksiz (kural 7)
                                    "SS-2026-000603",   # kaynak artırma: değişiklik kanıtı (ADR-0053), CI özniteliği değil
                                    "SS-2026-000620"])  # sunucu dışı talep
def test_out_of_scope_requests_are_not_records(number):
    assert mapped(number) is None


def evidence(number: str) -> IngestRecord | None:
    import yaml

    m = FieldMapping.from_dict(yaml.safe_load((MAPPING.parent / "change_request.mapping.yaml").read_text(
        encoding="utf-8")))
    return m.apply(samples()[number], run_id=uuid4(), observed_at=NOW)


def test_resize_request_is_change_evidence_with_approval_window():
    """ADR-0053: kaynak artırma talebi CI kaydı değil, onaylı değişiklik kanıtıdır; pencere onaydan tamamlanmaya."""
    done = evidence("SS-2026-000603")
    assert done.class_hint == "change_evidence" and done.source_key == "SS-2026-000603" and done.relations == []
    assert done.attributes == {"kind": "request", "number": "SS-2026-000603", "short_description": "Kaynak artırma",
                               "type": "normal", "state": "closed", "approval": "approved",
                               "work_start": "2026-11-21T16:00:00Z", "work_end": "2026-11-21T22:15:00Z",
                               "target": "ist-app-02.corp.ornek.local"}
    approved = evidence("SS-2026-000611")
    assert (approved.attributes["state"], approved.attributes["approval"]) == ("scheduled", "approved")
    assert "work_end" not in approved.attributes  # başlamamış talep pencere vermez (otomasyon işi verir)
    for number in ("SS-2026-000587", "SS-2026-000620", "SS-2026-000615"):
        assert evidence(number) is None  # yeni sunucu talebi, sunucu dışı talep, taslak kaynak artırma değil


def test_unknown_environment_is_not_written():
    import yaml

    raw = {**samples()["SS-2026-000587"], "environment": "qa-eski"}
    m = FieldMapping.from_dict(yaml.safe_load(MAPPING.read_text(encoding="utf-8")))
    assert "used_for" not in m.apply(raw, run_id=uuid4(), observed_at=NOW).attributes


def test_dry_run_counts(tmp_path):
    out = tmp_path / "out.jsonl"
    report = ConnectorRunner(client(), load_mappings(REPO / "connectors" / "self_service", "SelfService"),
                             DryRunGateway(out)).run()
    assert report.completed and (report.fetched, report.sent) == (9, 6)
    assert report.by_class == {"cmdb_ci_linux_server": 3, "cmdb_ci_win_server": 1, "change_evidence": 2}


# ------------------------------------------------------------------ bağlam kimliğe girmez (ADR-0052)
def test_context_never_becomes_an_identity_key():
    """S1.4'te ServiceNow'un son güncelleyeni harici kimlik sayılıyordu: aynı kişinin güncellediği iki CI 0,99 olasılıkla
    eşleşebilirdi. Bağlam ayrı alandadır ve kimlik anahtarı üretmez."""
    def sn(key, name):
        return IngestRecord(data_source="ServiceNow", run_id=uuid4(), source_key=key, class_hint="cmdb_ci_linux_server",
                            attributes={"name": name}, external_ids={"sn_sys_id": key},
                            context={"sn_updated_by": "ayse.demir", "sn_updated_on": "2026-11-26 10:00:00"},
                            observed_at=NOW)
    a, b = extract_keys(from_ingest(sn("a" * 32, "srv-a"))), extract_keys(from_ingest(sn("b" * 32, "srv-b")))
    assert a.external_ids == {"sn_sys_id:" + "a" * 32} and not (a.external_ids & b.external_ids)
    assert not any("ayse" in v for vals in a.by_type().values() for v in vals)
