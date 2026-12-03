"""Eğilim anomalileri (Z1.11, F3-12, ADR-0076): görev çalışanı saatlik sağlık ölçümünden sonra sınar.

* Sağlık: son günlerin ölçümleri (``insight.health_snapshot``) → ani düşüş ya da süregelen kötüleşme (``health_decline``).
* Kaynak: devre kesicinin geçtiği (``ok``/``warn``) tam çalışmaların kayıt sayısı → süregelen azalma
  (``source_decline``). Yalnız gözlemci roller (keşif, izleme, güvenlik türü) sınanır: değişiklik kaydı, talep,
  otomasyon işi ve elle giriş gibi kaynakların sayısı doğal olarak dalgalanır. Devredilen ve emekli kaynaklar sınanmaz.

* Alan sapması (V2, F1-52, ADR-0106): kaynağın son iki tam çalışmasının gözlem profili karşılaştırılır; doluluğu
  politikadaki eşikten çok düşen alan varsa kaynak başına bir ``field_drift`` anomalisi (aynı çalışma için bir kez).

Karar ``evren_core.trend``'dedir; bu modül okur ve anomaliyi ekler. Aynı konuda açık ya da incelemedeki anomali varken
yenisi açılmaz. Görev çalışanı anomalinin durumunu değiştiremez (inceleme Veri sorumlusunun).
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from evren_core.metadata import Metadata
from evren_core.observation import drift
from evren_core.sources import OBSERVER_KINDS
from evren_core.trend import Finding, health_findings, snapshot_from_row, source_finding

log = logging.getLogger("evren.governance.trend")

KINDS = ("health_decline", "source_decline")


def detect_field_drift(conn: psycopg.Connection[Any], md: Metadata) -> int:
    """Alan sapması: kaynağın son iki tam anlık çalışmasının profili (değersiz) karşılaştırılır. Aynı son çalışma için
    açılmış anomali varsa (kapanmış olsa da) yenisi açılmaz; kaynak başına tek anomali, en çok düşen 20 alanla."""
    pol = md.observation_policy
    opened = 0
    seen = {str((d or {}).get("run_id")) for (d,) in conn.execute(
        "SELECT details FROM insight.anomaly WHERE kind = 'field_drift'").fetchall()}
    for name, label in conn.execute("SELECT name, label_tr FROM ingest.data_source ORDER BY name").fetchall():
        runs = conn.execute(
            """SELECT run_id, started_at, observation_profile FROM ingest.source_run
                WHERE data_source = %s AND completed AND mode = 'snapshot' AND observation_profile IS NOT NULL
                ORDER BY started_at DESC LIMIT 2""", (name,)).fetchall()
        if len(runs) < 2 or str(runs[0][0]) in seen:
            continue
        found = drift(runs[1][2], runs[0][2], pol)
        if not found:
            continue
        top = found[:20]
        worst = top[0]
        severity = "high" if worst["after_pct"] == 0 or worst["before_pct"] - worst["after_pct"] >= 60 else "medium"
        text = (f"{label or name}: {len(found)} alanın doluluğu son tam çalışmada {pol.drift_drop_points} yüzde puanından "
                f"çok düştü (en çok: {worst['type'] + ' · ' if worst['type'] else ''}{worst['path']} "
                f"%{worst['before_pct']:g} → %{worst['after_pct']:g}).")
        conn.execute(
            """INSERT INTO insight.anomaly (kind, severity, data_source, details, explanation, window_start, window_end)
               VALUES ('field_drift', %s, %s, %s, %s, %s, %s)""",
            (severity, name, Jsonb({"run_id": str(runs[0][0]), "previous_run_id": str(runs[1][0]), "count": len(found),
                                    "fields": top}), text, runs[1][1], runs[0][1]))
        opened += 1
    if opened:
        log.info("alan sapması anomalisi: %s kaynak", opened)
    return opened


def _open(conn: psycopg.Connection[Any]) -> tuple[set[str], set[str]]:
    """Açık ya da incelemedeki eğilim anomalilerinin konuları: (sağlık boyutları, kaynaklar)."""
    dims: set[str] = set()
    sources: set[str] = set()
    for kind, src, details in conn.execute(
            "SELECT kind, data_source, details FROM insight.anomaly WHERE kind = ANY(%s) "
            "AND status IN ('open', 'acknowledged')", (list(KINDS),)).fetchall():
        if kind == "health_decline":
            dims.add(str((details or {}).get("dimension") or ""))
        elif src:
            sources.add(src)
    return dims, sources


def _insert(conn: psycopg.Connection[Any], f: Finding) -> None:
    conn.execute(
        """INSERT INTO insight.anomaly (kind, severity, data_source, details, explanation, window_start, window_end)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (f.kind, f.severity, f.subject if f.kind == "source_decline" else None, Jsonb({**f.details, "mode": f.mode}),
         f.text, f.window[0], f.window[1]))


def detect(conn: psycopg.Connection[Any], md: Metadata, *, now: datetime | None = None) -> dict[str, int]:
    """Bir sınama turu. Döner: açılan sağlık ve kaynak anomalisi sayıları."""
    now = now or datetime.now(UTC)
    pol = md.trend_policy
    dims, sources = _open(conn)
    out = {"trend_health": 0, "trend_source": 0}
    since = now - max(timedelta(days=pol.sustained_days + 1), timedelta(hours=pol.window_hours + 2))
    series = [snapshot_from_row(t, {"overall": o, "completeness": a, "correctness": b, "compliance": c, "coverage": d},
                                details)
              for t, o, a, b, c, d, details in conn.execute(
                  """SELECT taken_at, overall, completeness, correctness, compliance, coverage, details
                       FROM insight.health_snapshot WHERE taken_at >= %s AND taken_at <= %s ORDER BY taken_at""",
                  (since, now)).fetchall()]
    for f in health_findings(series, pol, skip=dims):
        _insert(conn, f)
        out["trend_health"] += 1
    reg = md.sources
    for name, role, lifecycle, label in conn.execute(
            "SELECT name, role, lifecycle, label_tr FROM ingest.data_source ORDER BY name").fetchall():
        if name in sources or lifecycle in ("retiring", "retired"):
            continue
        if role not in reg.roles or reg.roles[role].kind not in OBSERVER_KINDS:
            continue
        runs = conn.execute(
            """SELECT started_at, record_count FROM ingest.source_run
                WHERE data_source = %s AND completed AND mode = 'snapshot' AND breaker_state IN ('ok', 'warn')
                  AND record_count IS NOT NULL AND started_at >= %s AND started_at <= %s
                ORDER BY started_at""", (name, now - timedelta(days=pol.window_days), now)).fetchall()
        f = source_finding(name, label or name, [(t, int(c)) for t, c in runs], pol)
        if f is not None:
            _insert(conn, f)
            out["trend_source"] += 1
    out["field_drift"] = detect_field_drift(conn, md)
    if out["trend_health"] or out["trend_source"]:
        log.info("eğilim anomalisi: sağlık %s, kaynak %s", out["trend_health"], out["trend_source"])
    return out
