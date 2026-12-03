"""Görev çalışanında devredilen modüller (O1, ADR-0096): öntanımlı olarak maruziyet görevleri, iş süresi sınaması ve
devredilen kontrolün (CMDB-07) GRC teslimi çalışmaz; açılınca çalışır."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from evren_core.governance import ServiceNowTaskSimulator
from evren_core.grc import GrcClient, GrcSimulator
from evren_core.handover import Handover
from evren_governance import GovernanceConfig, GovernanceWorker
from evren_governance import worker as worker_module
from evren_governance.config import ConfigError
from evren_governance.grc import GrcExporter

from .test_grc_pg import MD


def test_config_default_freezes_and_unknown_module_is_refused():
    base = {"EVREN_DATABASE_URL": "postgresql:///evren"}
    assert GovernanceConfig.from_env(base).handover.frozen("exposure")
    assert GovernanceConfig.from_env({**base, "EVREN_ENABLE_HANDOVER": "all"}).handover.frozen_modules() == []
    with pytest.raises(ConfigError, match="bilinmeyen modül"):
        GovernanceConfig.from_env({**base, "EVREN_ENABLE_HANDOVER": "grc"})


def _worker(handover: Handover) -> GovernanceWorker:
    cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", sync_minutes=1, handover=handover,
                           worker_id=f"test-devir-{uuid.uuid4().hex[:6]}")
    return GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())


@pytest.mark.parametrize(("handover", "expected"), [(Handover(), []), (Handover.everything(), ["exposure", "sla"])])
def test_worker_skips_frozen_jobs(monkeypatch, handover, expected):
    calls: list[str] = []
    w = _worker(handover)
    monkeypatch.setattr(w.exposure, "cycle", lambda conn, totals: calls.append("exposure"))
    monkeypatch.setattr(worker_module, "watch_sla", lambda conn, md: calls.append("sla") or {"notifications": 0})
    with w.open() as conn:
        w.cycle(conn)
    assert calls == expected


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        conn.execute("UPDATE gov.grc_link SET state = 'retired'")
        yield conn


def _exporter(sim: GrcSimulator, frozen: frozenset[str]) -> GrcExporter:
    client = GrcClient("https://grc.ornek.test", key=sim.api_key, transport=sim)
    return GrcExporter(MD, client=client, mode="simülatör", public_url="https://evren.ornek.test", simulator=sim,
                       frozen_controls=frozen)


def test_frozen_control_link_is_not_delivered(tx):
    """Panelden önce kurulmuş bir CMDB-07 bağı dondurmadan sonra teslim edilmez; sonucu GRC kendi üretir."""
    tx.execute("""INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note, created_by,
                                            send_requested_at, send_requested_by)
                  VALUES ('CMDB-07', 907, 'KTL-0907 Maruziyet', 'daily', 'Dondurma öncesi bağ', 'test', now(), 'test')""")
    sim = GrcSimulator()
    assert _exporter(sim, Handover().frozen_controls()).enqueue(tx, {}) == 0
    assert tx.execute("SELECT count(*) FROM gov.grc_delivery WHERE control = 'CMDB-07'").fetchone()[0] == 0
    assert _exporter(sim, frozenset()).enqueue(tx, {}) == 1


def test_exporter_takes_frozen_controls_from_config():
    cfg = GovernanceConfig(conninfo="", grc_simulate=True)
    assert GrcExporter.from_config(cfg, MD).frozen_controls == {"CMDB-07"}
    cfg = GovernanceConfig(conninfo="", handover=Handover.everything())
    assert GrcExporter.from_config(cfg, MD).frozen_controls == frozenset()
