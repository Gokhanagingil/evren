"""Taban çizgisinin kopyası (B1, F1-49, ADR-0104): görev çalışanı rolüyle, gerçek PostgreSQL.

Sınananlar: saklama sınırı uzaktayken kopya alınmaz; sınıra yaklaşınca içerik geçmişten kurulur ve özet tutarsa
sıkıştırılmış kopya yazılır (kopyadan kurulan içerik aynı özeti verir); özet tutmazsa kopya yazılmaz ve sayılır; kopya
bir kez yazılır; emekli taban kopyalanmaz. Geri alınan işlemde; veriler sentetiktir."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.baseline import content_digest, decompress, load_current
from evren_core.envelope import IngestRecord
from evren_core.metadata import load_metadata
from evren_governance.baselines import BaselineKeeper, purge_date

from .conftest import REPO

MD = load_metadata(REPO / "metadata")


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        # Öteki testlerin tabanları bu işlemde kopyalanmasın (geri alınır)
        conn.execute("UPDATE gov.baseline SET state = 'retired', retired_by = 'sinama', retired_at = now() "
                     "WHERE state <> 'retired'")
        yield conn


def _baseline(conn, name, members, digest):
    return conn.execute("""INSERT INTO gov.baseline (name, scope, scope_text, members, member_count, relation_count,
                                                     digest, created_by)
                           VALUES (%s, %s, 'sınama kapsamı', %s, %s, 0, %s, 'sinama') RETURNING sys_id""",
                        (name, Jsonb({"kind": "class", "value": "cmdb_ci_linux_server"}), members, len(members),
                         digest)).fetchone()[0]


def test_copy_is_taken_before_history_leaves_and_only_when_the_digest_holds(tx):
    import sys
    sys.path.insert(0, str(REPO / "services/reconciler"))
    from evren_reconciler import ReconcilerStore

    tag = uuid.uuid4().hex[:6]
    tx.execute("SET ROLE evren_app_reconciler")
    store = ReconcilerStore(tx, MD)
    run = store.start_run(uuid.uuid4(), "BMC")
    ids = [store.apply(IngestRecord(data_source="BMC", run_id=run, source_key=f"kopya-{tag}-{k}",
                                    class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                    attributes={"name": f"kopya-{tag}-{k}", "serial_number": f"KPY{tag}{k}"})).ci_sys_id
           for k in range(3)]
    store.finish_run(run)
    tx.execute("RESET ROLE")
    content, _rows = load_current(tx, MD, ids)
    good = _baseline(tx, f"Kopya {tag}", ids, content_digest(content))
    bad = _baseline(tx, f"Bozuk {tag}", ids, "f" * 64)
    old = _baseline(tx, f"Emekli {tag}", ids, content_digest(content))
    tx.execute("UPDATE gov.baseline SET state = 'retired', retired_by = 'sinama', retired_at = now() WHERE sys_id = %s",
               (old,))
    taken = tx.execute("SELECT taken_at FROM gov.baseline WHERE sys_id = %s", (good,)).fetchone()[0]
    tx.execute("SET ROLE evren_app_governance")
    keeper = BaselineKeeper(MD)
    totals: dict[str, int] = {}
    keeper.run(tx, totals, force=True)  # sınır uzak: kopya yok
    assert totals == {}
    online = MD.retention_policy.get("audit.ci_change").online_months
    near = purge_date(taken, online) - timedelta(days=10)
    keeper.run(tx, totals, force=True, now=near)
    assert totals == {"baseline_snapshots": 1, "baseline_unverified": 1}
    snap = {sid: blob for sid, blob in tx.execute("SELECT sys_id, snapshot FROM gov.baseline WHERE sys_id = ANY(%s)",
                                                  ([good, bad, old],)).fetchall()}
    assert snap[bad] is None and snap[old] is None
    assert content_digest(decompress(snap[good])) == content_digest(content)
    with pytest.raises(psycopg.errors.CheckViolation):  # kopya bir kez yazılır
        with tx.transaction():
            tx.execute("UPDATE gov.baseline SET snapshot = '\\x00', snapshot_at = now() WHERE sys_id = %s", (good,))
