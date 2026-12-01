"""Eğilim anomalileri (Z1.11, F3-12, ADR-0076): sağlık ölçümlerinde ve kaynak hacminde ani düşüş ya da süregelen
kötüleşme. Kurallı, modelsiz.

İki tür:

* ``health_decline`` — CMDB sağlık puanı (genel ya da bir boyut) düştü. Görev çalışanı saatte bir ölçer
  (``insight.health_snapshot``). İki sınama:

  - **ani düşüş:** son ölçüm, ``window_hours`` önceki ölçümden ``drop_points`` ya da daha fazla düşük;
  - **süregelen kötüleşme:** son ``sustained_days`` günün günlük değerleri hiç yükselmeden ilerlemiş ve toplam düşüş en az
    ``sustained_points``.

  Hangi ölçümün düştüğü (ör. "izleme kapsamı %95 → %82") ölçümün ayrıntısından çıkarılır; ipucunun çekirdeği budur.

* ``source_decline`` — bir veri kaynağının tam (anlık görüntü) çalışmalarında kayıt sayısı süregelen biçimde azaldı.
  Devre kesici (``source_volume``, ADR-0010) bir çalışmayı yakın geçmişin ortancasıyla karşılaştırır. Her çalışmada biraz
  azalan kaynakta taban da birlikte kayar ve devre kesici açılmaz. Bu sınama, pencerenin ilk çalışmalarının ortancası ile
  son çalışmaların ortancasını karşılaştırır.

  Devredilen ya da emekli (``retiring``/``retired``) kaynakta azalma beklenir ve sınanmaz. Devre kesicinin açtığı (çalışma
  yarım kaldı) çalışmalar hesaba girmez: o durum ``source_volume`` anomalisidir.

Aynı konu (boyut ya da kaynak) için açık ya da incelemedeki bir anomali varken yenisi açılmaz. Eşikler kurum
politikasıdır (``metadata/trend.yaml``) ve panelden değişiklik setiyle düzenlenir (ADR-0067).
"""
from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Any

__all__ = ["DIMENSIONS_TR", "Finding", "TrendPolicy", "health_findings", "load_trend", "source_finding",
           "validate_trend"]

DIMENSIONS_TR = {"overall": "Genel puan", "completeness": "Tamlık", "correctness": "Doğruluk", "compliance": "Uyum",
                 "coverage": "Kapsam"}
DEFAULTS: dict[str, Any] = {
    "health": {"window_hours": 24, "drop_points": 5, "sustained_days": 7, "sustained_points": 3},
    "source": {"window_days": 30, "min_runs": 6, "edge_runs": 3, "decline_pct": 20},
}
_KEYS = {"version", "health", "source"}
_LIMITS = {
    ("health", "window_hours"): (1, 168), ("health", "drop_points"): (1, 50),
    ("health", "sustained_days"): (3, 30), ("health", "sustained_points"): (1, 50),
    ("source", "window_days"): (7, 180), ("source", "min_runs"): (4, 100),
    ("source", "edge_runs"): (1, 10), ("source", "decline_pct"): (5, 90),
}


@dataclass(frozen=True)
class TrendPolicy:
    window_hours: int = 24
    drop_points: int = 5
    sustained_days: int = 7
    sustained_points: int = 3
    window_days: int = 30
    min_runs: int = 6
    edge_runs: int = 3
    decline_pct: int = 20


def load_trend(doc: Mapping[str, Any] | None) -> TrendPolicy:
    d = doc or {}
    h = {**DEFAULTS["health"], **(d.get("health") or {})}
    s = {**DEFAULTS["source"], **(d.get("source") or {})}
    return TrendPolicy(int(h["window_hours"]), int(h["drop_points"]), int(h["sustained_days"]),
                       int(h["sustained_points"]), int(s["window_days"]), int(s["min_runs"]), int(s["edge_runs"]),
                       int(s["decline_pct"]))


def validate_trend(doc: Mapping[str, Any] | None) -> list[str]:
    if not doc:
        return []
    errs: list[str] = []
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"trend.yaml: bilinmeyen anahtar {sorted(extra)}")
    for section in ("health", "source"):
        sec = doc.get(section)
        if sec is None:
            continue
        if not isinstance(sec, Mapping):
            errs.append(f"trend.yaml: {section} bir eşleme olmalı")
            continue
        unknown = set(sec) - set(DEFAULTS[section])
        if unknown:
            errs.append(f"trend.yaml: {section} içinde bilinmeyen anahtar {sorted(unknown)}")
        for key, value in sec.items():
            if (section, key) not in _LIMITS:
                continue
            lo, hi = _LIMITS[(section, key)]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                errs.append(f"trend.yaml: {section}.{key} {lo}–{hi} arasında tam sayı olmalı")
    p = load_trend({k: v for k, v in doc.items() if k in ("health", "source")}) if not errs else None
    if p is not None and p.min_runs < 2 * p.edge_runs:
        errs.append("trend.yaml: source.min_runs, uç çalışma sayısının (edge_runs) en az iki katı olmalı")
    return errs


@dataclass(frozen=True)
class Finding:
    kind: str                 # "health_decline" | "source_decline"
    subject: str              # boyut adı ya da veri kaynağı
    mode: str                 # "drop" (ani) | "sustained" (süregelen)
    severity: str             # "medium" | "high"
    text: str
    window: tuple[datetime, datetime]
    details: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------------- sağlık
@dataclass(frozen=True)
class Snapshot:
    taken_at: datetime
    scores: Mapping[str, float | None]          # overall, completeness, correctness, compliance, coverage
    metrics: Mapping[str, float | None] = field(default_factory=dict)   # ölçüm kimliği → yüzde
    labels: Mapping[str, str] = field(default_factory=dict)              # ölçüm kimliği → Türkçe ad


def snapshot_from_row(taken_at: datetime, scores: Mapping[str, Any], details: Mapping[str, Any] | None) -> Snapshot:
    """``insight.health_snapshot`` satırından: puanlar ve ayrıntıdaki ölçümlerin yüzdeleri."""
    metrics: dict[str, float | None] = {}
    labels: dict[str, str] = {}
    for dim, d in ((details or {}).get("dimensions") or {}).items():
        for m in (d or {}).get("metrics") or []:
            mid = f"{dim}:{m.get('id')}"
            metrics[mid] = None if m.get("pct") is None else float(m["pct"])
            labels[mid] = str(m.get("label") or m.get("id"))
    return Snapshot(taken_at, {k: None if v is None else float(v) for k, v in scores.items()}, metrics, labels)


def _fmt(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _movers(first: Snapshot, last: Snapshot, dim: str, limit: int = 3) -> list[dict[str, Any]]:
    """Boyutta en çok düşen ölçümler (öncesi → sonrası). Genel puanda bütün boyutlara bakılır."""
    out = []
    for mid, after in last.metrics.items():
        if dim != "overall" and not mid.startswith(f"{dim}:"):
            continue
        before = first.metrics.get(mid)
        if before is None or after is None or after >= before:
            continue
        out.append({"id": mid, "label": last.labels.get(mid, mid), "before": round(before, 1), "after": round(after, 1),
                    "drop": round(before - after, 1)})
    return sorted(out, key=lambda m: (-m["drop"], m["label"]))[:limit]


def _daily(series: Sequence[Snapshot]) -> list[Snapshot]:
    """Gün başına son ölçüm (UTC günü), sıralı."""
    by_day: dict[Any, Snapshot] = {}
    for s in sorted(series, key=lambda x: x.taken_at):
        by_day[s.taken_at.date()] = s
    return [by_day[d] for d in sorted(by_day)]


def health_findings(series: Sequence[Snapshot], policy: TrendPolicy, *,
                    skip: set[str] | frozenset[str] = frozenset()) -> list[Finding]:
    """Sağlık ölçüm dizisinden eğilim bulguları. ``skip``: açık anomalisi olan boyutlar (yenisi açılmaz). Bir boyutta
    hem ani hem süregelen düşüş varsa ani olan yazılır (daha acil). Genel puan ve onu sürükleyen boyut birlikte düşerse
    yalnız boyut yazılır: genel puan ancak hiçbir boyut tek başına eşiği aşmıyorsa yazılır."""
    if len(series) < 2:
        return []
    ordered = sorted(series, key=lambda x: x.taken_at)
    last = ordered[-1]
    cutoff = last.taken_at - timedelta(hours=policy.window_hours)
    earlier = [s for s in ordered if s.taken_at <= cutoff]
    base = earlier[-1] if earlier else None
    days = _daily(ordered)[-policy.sustained_days:]
    found: dict[str, Finding] = {}
    for dim in ("completeness", "correctness", "compliance", "coverage", "overall"):
        if dim in skip or last.scores.get(dim) is None:
            continue
        if dim == "overall" and found:
            continue
        now = float(last.scores[dim])  # type: ignore[arg-type]
        name = DIMENSIONS_TR[dim]
        if base is not None and base.scores.get(dim) is not None:
            before = float(base.scores[dim])  # type: ignore[arg-type]
            drop = before - now
            if drop >= policy.drop_points:
                movers = _movers(base, last, dim)
                text = (f"{name} {_fmt(before)} → {_fmt(now)} ({_fmt(drop)} puan düşüş, son "
                        f"{policy.window_hours} saatte).")
                found[dim] = Finding("health_decline", dim, "drop", "high" if drop >= 2 * policy.drop_points else
                                     "medium", text, (base.taken_at, last.taken_at),
                                     {"dimension": dim, "label": name, "before": round(before, 1),
                                      "after": round(now, 1), "drop": round(drop, 1), "movers": movers,
                                      "threshold": policy.drop_points, "hours": policy.window_hours})
                continue
        if len(days) >= policy.sustained_days:
            vals = [d.scores.get(dim) for d in days]
            if all(v is not None for v in vals):
                fv = [float(v) for v in vals]  # type: ignore[arg-type]
                total = fv[0] - fv[-1]
                if all(b <= a for a, b in itertools.pairwise(fv)) and total >= policy.sustained_points:
                    movers = _movers(days[0], days[-1], dim)
                    text = (f"{name} {len(days)} gündür hiç yükselmeden düşüyor: {_fmt(fv[0])} → {_fmt(fv[-1])} "
                            f"({_fmt(total)} puan).")
                    found[dim] = Finding("health_decline", dim, "sustained", "medium", text,
                                         (days[0].taken_at, days[-1].taken_at),
                                         {"dimension": dim, "label": name, "before": round(fv[0], 1),
                                          "after": round(fv[-1], 1), "drop": round(total, 1), "movers": movers,
                                          "daily": [round(v, 1) for v in fv], "threshold": policy.sustained_points,
                                          "days": len(days)})
    return list(found.values())


# ---------------------------------------------------------------------------------------------------- kaynak
def source_finding(source: str, label: str, runs: Sequence[tuple[datetime, int]], policy: TrendPolicy) -> Finding | None:
    """Kaynağın pencere içindeki tam çalışmaları (başlangıç, kayıt sayısı) → süregelen azalma bulgusu ya da None."""
    ordered = sorted(runs)
    if len(ordered) < policy.min_runs:
        return None
    k = policy.edge_runs
    first = median(c for _, c in ordered[:k])
    last = median(c for _, c in ordered[-k:])
    if first <= 0:
        return None
    pct = (first - last) / first * 100
    if pct < policy.decline_pct:
        return None
    counts = [c for _, c in ordered]
    steady = all(b <= a for a, b in itertools.pairwise(counts))
    text = (f"{label} kayıt sayısı {len(ordered)} çalışmada {round(first)} → {round(last)} (%{round(pct)} azalma"
            + ("; her çalışmada biraz daha az" if steady else "") + ").")
    return Finding("source_decline", source, "sustained", "high" if pct >= 2 * policy.decline_pct else "medium", text,
                   (ordered[0][0], ordered[-1][0]),
                   {"data_source": source, "label": label, "before": round(first), "after": round(last),
                    "pct": round(pct, 1), "runs": len(ordered), "steady": steady,
                    "counts": counts[-20:], "threshold": policy.decline_pct, "window_days": policy.window_days})
