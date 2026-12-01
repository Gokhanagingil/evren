"""Yürürlükteki politika (Z1.3b, ADR-0067): panelden yayınlanan sahiplik onayı dönemi uzlaştırıcının bir sonraki
turunda geçerli (dağıtım beklemeden); uzlaştırma kuralları katmandan etkilenmez."""
from __future__ import annotations

import uuid

from psycopg.types.json import Jsonb

from evren_reconciler.store import ReconcilerStore
from evren_reconciler.worker import Worker, WorkerConfig


def publish(conn, table: str, element: str, payload: dict) -> None:
    sid = uuid.uuid4().hex
    conn.execute("INSERT INTO meta.schema_change_set (sys_id, name, created_by) VALUES (%s, 'Politika sınaması', 'h')",
                 (sid,))
    conn.execute("""INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element,
                                                    payload) VALUES (%s, 1, 'set_policy', %s, %s, %s)""",
                 (sid, table, element, Jsonb(payload)))
    conn.execute("UPDATE meta.schema_change_set SET state = 'in_review' WHERE sys_id = %s", (sid,))
    conn.execute("UPDATE meta.schema_change_set SET state = 'approved', approved_by = 'o', approved_on = now() "
                 "WHERE sys_id = %s", (sid,))
    conn.execute("""UPDATE meta.schema_change_set SET state = 'published', published_by = 'o', published_on = now(),
                           artifact_name = %s, artifact = 'x', artifact_sha256 = repeat('a', 64) WHERE sys_id = %s""",
                 (f"202612010900-{sid[:8]}-onay-donemi.yaml", sid))


def test_reconciler_uses_published_attestation_period(conn, metadata):
    pols = [dict(p) for p in metadata.attestation["policies"]]
    pols[0]["period_days"] = 91
    publish(conn, "attestation", "policies", {"value": pols})
    conn.execute("SET ROLE evren_app_reconciler")
    try:
        worker = Worker(WorkerConfig(conninfo="", worker_id=f"pol-{uuid.uuid4().hex[:6]}"), metadata)
        live = worker.policy_md(conn)
        store = ReconcilerStore(conn, live)
        assert store.attestation.policies[0].period.days == 91
        assert metadata.attestation_policy.policies[0].period.days != 91 or live is not metadata
        assert live.reconciliation == metadata.reconciliation              # kurallar dağıtılmış hâliyle
        assert worker.policy_md(conn) is live                              # önbellek: aynı bekleyen setler
    finally:
        conn.execute("RESET ROLE")
