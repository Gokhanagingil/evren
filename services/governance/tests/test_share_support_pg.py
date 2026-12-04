"""Görev çalışanı paylaşım sözleşmesinin destek sonu değerlerini yazar (P2, ADR-0108): ilk turda, sonra saatte bir ve
yürürlükteki politika değişince; aralık dolmadan tekrar hesaplamaz."""
from __future__ import annotations

import uuid

import psycopg

from evren_core.governance import ServiceNowTaskSimulator
from evren_governance import GovernanceConfig, GovernanceWorker
from evren_governance.share_support import SupportRefresher


def test_worker_cycle_writes_support_values_and_run_time():
    cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", sync_minutes=1,
                           worker_id=f"test-paylasim-{uuid.uuid4().hex[:6]}")
    w = GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())
    with w.open() as conn:
        conn.execute("UPDATE gov.ci_support_run SET computed_at = NULL WHERE id = 1")
        totals = w.cycle(conn)
        assert "share_support" in totals
        run = conn.execute("SELECT computed_at, items, warn_months FROM gov.ci_support_run WHERE id = 1").fetchone()
        assert run[0] is not None and run[1] == totals["share_support"] and run[2] == 12
        again = w.cycle(conn)  # aralık dolmadı, politika aynı: yeniden hesaplanmaz
        assert "share_support" not in again


def test_refresher_runs_again_when_policy_object_changes(monkeypatch):
    calls: list[object] = []
    monkeypatch.setattr("evren_governance.share_support.refresh_support", lambda conn, md: calls.append(md) or 0)
    r, totals = SupportRefresher(), {}
    a, b = object(), object()
    r.run(None, a, totals)
    r.run(None, a, totals)
    r.run(None, b, totals)  # panelden yayınlanan politika: yeni metadata nesnesi
    assert calls == [a, b]
