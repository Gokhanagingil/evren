"""Yürürlükteki politika (Z1.3b, ADR-0067): panelden yayınlanan politika seti dağıtım beklemeden görev çalışanında
geçerli olur (uyarı kuralları, maruziyet süreleri); saklama süreleri veritabanı işlevinin okuduğu tabloya onaylı
setten uygulanır. Dağıtılmış sayılan set katmandan düşer.

Test tek işlemde çalışır ve geri alınır; set sahip rolüyle yayınlanmış gibi yazılır, okuma görev çalışanı rolüyle."""
from __future__ import annotations

import uuid
from dataclasses import replace

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.metadata import load_metadata
from evren_governance import GovernanceConfig, GovernanceWorker

from .conftest import REPO

ROLE = "evren_app_governance"


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def publish(conn, changes: list[tuple[str, str, dict]]) -> str:
    """Politika setini taslak → onay → yayın geçişleriyle yazar (API'nin yaptığı gibi); dosya adını döndürür."""
    sid = uuid.uuid4().hex
    name = f"202612010900-{sid[:8]}-politika-sinama.yaml"
    conn.execute("INSERT INTO meta.schema_change_set (sys_id, name, created_by) VALUES (%s, 'Politika sınaması', 'h')",
                 (sid,))
    for i, (table, element, payload) in enumerate(changes, 1):
        conn.execute("""INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element,
                                                        payload) VALUES (%s, %s, 'set_policy', %s, %s, %s)""",
                     (sid, i, table, element, Jsonb(payload)))
    conn.execute("UPDATE meta.schema_change_set SET state = 'in_review' WHERE sys_id = %s", (sid,))
    conn.execute("UPDATE meta.schema_change_set SET state = 'approved', approved_by = 'o', approved_on = now() "
                 "WHERE sys_id = %s", (sid,))
    conn.execute("""UPDATE meta.schema_change_set SET state = 'published', published_by = 'o', published_on = now(),
                           artifact_name = %s, artifact = 'x', artifact_sha256 = repeat('a', 64) WHERE sys_id = %s""",
                 (name, sid))
    return name


def test_published_policy_takes_effect_in_the_worker_without_deploy(tx):
    md = load_metadata(REPO / "metadata")
    worker = GovernanceWorker(GovernanceConfig(conninfo="", public_url="https://evren.ornek.test",
                                               worker_id=f"test-pol-{uuid.uuid4().hex[:6]}"),
                              metadata=md, connect=lambda: psycopg.connect())
    rules = [dict(r) for r in md.alerts["rules"]]
    rules[0]["for_minutes"] = 17
    due = {**md.exposure["due_days"], "critical": 2}
    tables = [{**t, "online_months": 30} if t["table"] == "audit.ci_change" else dict(t) for t in md.retention["tables"]]
    name = publish(tx, [("alerts", "rules", {"value": rules})])
    publish(tx, [("exposure", "due_days", {"value": due})])
    publish(tx, [("retention", "tables", {"value": tables})])

    tx.execute(f"SET LOCAL ROLE {ROLE}")
    first = worker.alert_rules  # önbellek: yenilemede temizlenmeli
    totals: dict = {}
    worker.refresh_policy(tx, totals)
    live = worker.metadata
    assert live is not md and live.alerts["rules"][0]["for_minutes"] == 17
    assert next(r for r in worker.alert_rules if r.id == rules[0]["id"]).for_minutes == 17
    assert worker.alert_rules is not first
    assert worker.exposure.md is live and worker.exposure.policy.due_for("critical") == 2
    assert md.alerts["rules"][0]["for_minutes"] != 17 or md.alerts is not live.alerts  # dağıtılmış metadata değişmez
    assert totals["retention_applied"] >= 1
    assert tx.execute("SELECT online_months FROM meta.retention_policy WHERE tbl = 'audit.ci_change'").fetchone()[0] == 30

    # Aynı turda tekrar: önbellekten, saklama yeniden yazılmaz
    again: dict = {}
    worker.refresh_policy(tx, again)
    assert worker.metadata is live and again["retention_applied"] == 0

    # Uyarı seti dağıtıldı (dosya eklendi): katmandan düşer, öteki setler kalır
    deployed = replace(md, applied_changes=(*md.applied_changes, name))
    worker2 = GovernanceWorker(worker.config, metadata=deployed, connect=lambda: psycopg.connect())
    worker2.refresh_policy(tx, {})
    assert worker2.metadata.alerts["rules"][0]["for_minutes"] == md.alerts["rules"][0]["for_minutes"]
    assert worker2.exposure.policy.due_for("critical") == 2
