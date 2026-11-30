"""Kapsam dosyası (P1.5, ADR-0046): bir CI'ın kapsam durumu tek cümlede; ayrıntısı rol × kaynak × son görülme.

Kapalı döngü kapsam güvencesinin tek ekranıdır. Bir sorumlu, konfigürasyon yöneticisi veya denetçi şu soruları aynı
yerde yanıtlar: bu CI'ı hangi rol görmeli (kapsam politikası), kim görüyor ve en son ne zaman, ne eksik, hangi hizmeti
taşıyor, öncelik ne, görev kimde.

Bu modül saftır. Bağlantı satırlarını, politikayı, hizmetleri ve bulgu/görev bilgisini alır; rol satırlarını ve özeti
üretir. Sorgular API'dedir. Kapsam yalnız etkin ve devrediliyor kaynaklarla sayılır; gölge ve emekli kaynak satırda
görünür ama kapsam saymaz (ADR-0009).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .change_control import fmt_local

__all__ = ["STATE_TR", "CoveragePolicy", "observing_roles", "role_rows", "summarize"]

#: Rol satırının durumu
STATE_TR = {"ok": "Görüyor", "stale": "Görmüyor (eski)", "missing": "Hiç görmedi", "shadow_only": "Yalnız gölge kaynak",
            "seen": "Görüyor", "not_seen": "Görmüyor"}
COUNTED = ("active", "retiring")


@dataclass(frozen=True)
class CoveragePolicy:
    """CI'ı kapsayan etkin kapsam kurallarının birleşimi: zorunlu roller, gözlemci roller, en sıkı tazelik ve pencere."""

    required: tuple[str, ...] = ()
    observers: tuple[str, ...] = ()
    fresh_days: int = 7
    within_hours: int = 48
    rules: tuple[dict[str, Any], ...] = ()

    @classmethod
    def combine(cls, rules: Sequence[Mapping[str, Any]]) -> CoveragePolicy:
        """``rules``: ``{sys_id, name, severity, params}`` (kapsam boşluğu kuralları; CI'ı kapsayanlar)."""
        if not rules:
            return cls()
        req: list[str] = []
        obs: list[str] = []
        for r in rules:
            p = r.get("params") or {}
            req += [x for x in p.get("roles") or [] if x not in req]
            obs += [x for x in p.get("observed_by") or [] if x not in obs]
        obs = [o for o in obs if o not in req]
        fresh = min(int((r.get("params") or {}).get("fresh_days", 7)) for r in rules)
        within = min(int((r.get("params") or {}).get("observed_within_hours", 48)) for r in rules)
        return cls(tuple(req), tuple(obs), fresh, within,
                   tuple({"sys_id": r.get("sys_id"), "name": r.get("name"), "severity": r.get("severity")} for r in rules))


def observing_roles(md: Any) -> list[str]:
    """CI'ı gözlemleyen roller (kayıt sırasıyla): CI özniteliği yazan, elle giriş, platform ve değişiklik kaydı olmayan."""
    return [name for name, r in md.sources.roles.items()
            if r.ci_attribute_source and r.kind not in ("manual", "platform") and not r.change_source]


def _as_time(v: Any) -> datetime | None:
    if isinstance(v, str) and v:
        try:
            v = datetime.fromisoformat(v)
        except ValueError:
            return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    return None


def role_rows(roles: Sequence[str], role_labels: Mapping[str, str], links: Sequence[Mapping[str, Any]],
              policy: CoveragePolicy, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Rol × kaynak × son görülme. ``links``: CI'ın etkin bağları ``{data_source, role, lifecycle, last_seen, run}``.
    Zorunlu rol tazelikle (``ok``/``stale``/``missing``), gözlemci rol çalışıyor penceresiyle, diğerleri bilgi olarak
    (``seen``/``not_seen``) değerlendirilir. Politikadaki ama gözlem listesinde olmayan rol de satır alır."""
    now = now or datetime.now(UTC)
    order = list(roles) + [r for r in (*policy.required, *policy.observers) if r not in roles]
    out = []
    for role in order:
        sources = []
        for link in links:
            if link.get("role") != role:
                continue
            at = _as_time(link.get("last_seen"))
            sources.append({"data_source": link.get("data_source"), "lifecycle": link.get("lifecycle"),
                            "counts": link.get("lifecycle") in COUNTED, "last_seen": at.isoformat() if at else None,
                            "age_days": (now - at).days if at else None,
                            "run": str(link["run"]) if link.get("run") else None})
        sources.sort(key=lambda s: (not s["counts"], -(_as_time(s["last_seen"]) or datetime.min.replace(tzinfo=UTC))
                                    .timestamp()))
        counted = [s for s in sources if s["counts"] and s["last_seen"]]
        best = counted[0] if counted else None
        last = _as_time(best["last_seen"]) if best else None
        required, observer = role in policy.required, role in policy.observers
        if required:
            state = ("ok" if last and last >= now - timedelta(days=policy.fresh_days)
                     else "stale" if last else "shadow_only" if sources else "missing")
        elif observer:
            state = ("ok" if last and last >= now - timedelta(hours=policy.within_hours)
                     else "stale" if last else "shadow_only" if sources else "missing")
        else:
            state = "seen" if last else "shadow_only" if sources else "not_seen"
        out.append({"role": role, "role_tr": role_labels.get(role, role), "required": required, "observer": observer,
                    "state": state, "state_tr": STATE_TR[state], "last_seen": best["last_seen"] if best else None,
                    "age_days": best["age_days"] if best else None, "data_source": best["data_source"] if best else None,
                    "sources": sources})
    return out


def _gap_text(row: Mapping[str, Any]) -> str:
    label = row["role_tr"]
    if row["state"] == "stale":
        days = row.get("age_days")
        return f"{label} rolü {days} gündür görmüyor" if days else f"{label} rolü bugün görmedi"
    if row["state"] == "shadow_only":
        return f"{label} rolünde yalnız gölge kaynak görüyor"
    return f"{label} rolü hiç görmedi"


def summarize(ci_name: str, rows: Sequence[Mapping[str, Any]], policy: CoveragePolicy, *,
              priority: Mapping[str, Any] | None = None, task: Mapping[str, Any] | None = None,
              identity_only: bool = False, now: datetime | None = None) -> tuple[str, str]:
    """Tek cümlelik özet ve tonu (``good``, ``warn``, ``bad``, ``neutral``).

    Sıra: ne eksik (veya kapsamda olduğu), taşıdığı hizmet ve öncelik, görev kimde veya sorun nerede çözülür."""
    now = now or datetime.now(UTC)
    gaps = [r for r in rows if r["required"] and r["state"] != "ok"]
    observers = [r for r in rows if r["observer"]]
    running = not observers or any(r["state"] == "ok" for r in observers)
    if not policy.required:
        seen = [r["role_tr"] for r in rows if r["state"] in ("seen", "ok")]
        head = ("hiçbir kapsam politikasının kapsamında değil"
                + (f"; görenler: {', '.join(seen)}" if seen else "; hiçbir rol görmüyor"))
        tone = "neutral"
    elif not running:
        head = (f"son {policy.within_hours} saatte çalıştığına dair kanıt yok (kapatılmış olabilir); kapsam "
                "değerlendirilmiyor")
        tone = "neutral"
    elif gaps:
        head = "; ".join(_gap_text(r) for r in gaps)
        tone = "bad" if priority and int(priority.get("priority") or 5) <= 2 else "warn"
    else:
        labels = [r["role_tr"] for r in rows if r["required"]]
        head = f"kapsamda; {', '.join(labels)} son {policy.fresh_days} günde gördü"
        tone = "good"
    parts = [head]
    svc = (priority or {}).get("service")
    open_gap = bool(gaps) and running  # öncelik yalnız giderilecek bir eksik varken anlamlıdır
    if svc and open_gap:
        parts.append(f"{svc.get('name')} hizmetini taşıyor, öncelik {priority.get('priority_tr')}")  # type: ignore[union-attr]
    elif svc:
        parts.append(f"{svc.get('name')} hizmetini taşıyor (iş kritikliği {svc.get('criticality')})")
    elif open_gap and priority:
        parts.append(f"taşıdığı hizmet bilinmiyor, öncelik {priority.get('priority_tr')} (tahmin)")
    if open_gap:
        if identity_only:
            parts.append("kaynak bu CI'ı büyük olasılıkla tanıyor, kaydı eşleştirme kuyruğunda")
        elif task:
            due = _as_time(task.get("due_at"))
            who = task.get("assignee") or "atanmamış"
            parts.append(f"görev {task.get('number')} · {who}" + (f" · son tarih {fmt_local(due)[:10]}" if due else ""))
        else:
            parts.append("görev henüz açılmadı (sonraki değerlendirmede)")
    text = f"{ci_name}: " + "; ".join(parts) + "."
    return text, tone
