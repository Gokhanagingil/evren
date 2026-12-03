"""Eğilim anomalileri (Z1.11, F3-12, ADR-0076): görev çalışanı rolüyle, gerçek PostgreSQL.

Sınananlar: sağlıkta ani düşüş anomali açar (en çok düşen ölçümle), aynı boyutta açık anomali varken yenisi açılmaz;
gözlemci kaynağın süregelen azalması anomali açar, devredilen kaynak ve gözlemci olmayan rol sınanmaz, devre kesicisi
açık çalışmalar hesaba girmez; görev çalışanı anomalinin durumunu değiştiremez. Ölçümler ve çalışmalar gelecekteki bir
anda (öteki testlerin verisinden ayrık) ve geri alınan işlemde. Veriler sentetiktir."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.metadata import load_metadata
from evren_governance.trend import detect

from .conftest import REPO

ROLE = "evren_app_governance"
MD = load_metadata(REPO / "metadata")
NOW = datetime(2031, 6, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        # Öteki testlerin açık eğilim anomalileri bu işlemde görünmesin (geri alınır)
        conn.execute("UPDATE insight.anomaly SET status = 'resolved' WHERE kind IN ('health_decline', 'source_decline') "
                     "AND status IN ('open', 'acknowledged')")
        yield conn


def snapshot(conn, at, *, coverage, monitoring):
    details = {"total_ci": 1000, "dimensions": {"coverage": {"metrics": [
        {"id": "monitoring", "label": "İzleme kapsamı", "pct": monitoring}]}}}
    conn.execute("""INSERT INTO insight.health_snapshot (taken_at, overall, completeness, correctness, compliance,
                                                        coverage, details)
                    VALUES (%s, 88, 90, 92, 85, %s, %s)""", (at, coverage, Jsonb(details)))


def run(conn, source, at, count, breaker="ok"):
    conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                   record_count, breaker_state)
                    VALUES (%s, %s, 'snapshot', %s, %s, true, %s, %s)""",
                 (uuid.uuid4(), source, at, at + timedelta(minutes=10), count, breaker))


def as_worker(conn):
    conn.execute(f"SET LOCAL ROLE {ROLE}")


def opened(conn, kind):
    """Bu testin açtığı anomaliler: pencereleri gelecekteki ana göre (öteki testlerin, ör. görev çalışanı turunun gerçek
    zamanlı açtıkları karışmaz)."""
    return conn.execute("SELECT data_source, severity, details, explanation FROM insight.anomaly "
                        "WHERE kind = %s AND window_end >= %s ORDER BY data_source",
                        (kind, NOW - timedelta(days=60))).fetchall()


def test_health_drop_opens_one_anomaly_with_the_metric_that_fell(tx):
    snapshot(tx, NOW - timedelta(hours=26), coverage=95, monitoring=96)
    snapshot(tx, NOW - timedelta(hours=1), coverage=86, monitoring=77)
    as_worker(tx)
    assert detect(tx, MD, now=NOW) == {"trend_health": 1, "trend_source": 0, "field_drift": 0}
    [(src, sev, details, text)] = opened(tx, "health_decline")
    assert src is None and sev == "medium" and details["dimension"] == "coverage" and details["mode"] == "drop"
    assert details["movers"][0]["label"] == "İzleme kapsamı" and text.startswith("Kapsam 95 → 86")
    # İkinci tur: aynı boyutta açık anomali var, yenisi açılmaz
    assert detect(tx, MD, now=NOW + timedelta(hours=1))["trend_health"] == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tx.execute("UPDATE insight.anomaly SET status = 'resolved' WHERE kind = 'health_decline'")


def test_observer_source_creeping_decline_and_what_is_not_checked(tx):
    observer = next(s.name for s in MD.sources.sources.values()
                    if MD.sources.roles[s.role].kind == "monitoring")
    retiring = next(s.name for s in MD.sources.sources.values()
                    if MD.sources.roles[s.role].kind == "discovery")
    reference = next(s.name for s in MD.sources.sources.values()
                     if MD.sources.roles[s.role].kind not in ("discovery", "monitoring", "security"))
    tx.execute("UPDATE ingest.data_source SET lifecycle = 'retiring' WHERE name = %s", (retiring,))
    counts = [1000, 960, 920, 880, 840, 800, 760, 720]
    for name in (observer, retiring, reference):
        for i, c in enumerate(counts):
            run(tx, name, NOW - timedelta(days=len(counts) - i), c)
    # Devre kesicisi açık (yarım) çalışma hesaba girmez: yoksa son ortanca çok daha düşük çıkardı
    run(tx, observer, NOW - timedelta(hours=2), 10, breaker="open")
    as_worker(tx)
    out = detect(tx, MD, now=NOW)
    assert out["trend_source"] == 1
    [(src, sev, details, text)] = opened(tx, "source_decline")
    assert src == observer and sev == "medium" and details["before"] == 960 and details["after"] == 760
    assert details["steady"] is True and "%21 azalma" in text
    assert detect(tx, MD, now=NOW + timedelta(hours=1))["trend_source"] == 0  # açık anomali var


def _profile(objects, fields):
    return Jsonb({"version": 1, "values": True, "types": {"Host": {
        "objects": objects, "mapped": objects, "fields": fields, "excluded": [], "classes": {}}}})


def test_field_drift_opens_one_anomaly_per_source_and_run_once(tx):
    """V2 (F1-52, ADR-0106): son iki tam çalışmanın profili; doluluğu eşikten çok düşen alan → kaynak başına bir
    'field_drift' anomalisi, aynı çalışma için bir kez. Az nesneli tür ve eksik çalışma karşılaştırılmaz."""
    from evren_governance.trend import detect_field_drift

    tx.execute("UPDATE insight.anomaly SET details = details || '{\"run_id\": \"eski\"}' WHERE kind = 'field_drift'")
    runs = []
    for i, (fields, completed) in enumerate(((({"serial": 95, "name": 100, "ram": 90}), True),
                                             ({"serial": 10, "name": 100}, False),     # eksik çalışma: atlanır
                                             ({"serial": 30, "name": 100, "ram": 88}, True))):
        rid = uuid.uuid4()
        runs.append(rid)
        tx.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                     observation_profile)
                      VALUES (%s, 'Zabbix', 'snapshot', %s, %s, %s, %s)""",
                   (rid, NOW + timedelta(days=i), NOW + timedelta(days=i, minutes=5), completed, _profile(100, fields)))
    as_worker(tx)
    assert detect_field_drift(tx, MD) == 1
    tx.execute("RESET ROLE")
    (src, sev, details, text), = tx.execute(
        "SELECT data_source, severity, details, explanation FROM insight.anomaly WHERE kind = 'field_drift' "
        "AND details->>'run_id' = %s", (str(runs[2]),)).fetchall()
    assert src == "Zabbix" and sev == "high" and details["count"] == 1
    assert details["fields"][0]["path"] == "serial" and details["previous_run_id"] == str(runs[0])
    assert "serial %95 → %30" in text
    as_worker(tx)
    assert detect_field_drift(tx, MD) == 0      # aynı son çalışma için yeniden açılmaz
