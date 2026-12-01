"""Değişiklik zekâsı (Z1.1, F3-06, ADR-0065): risk düzeyi, çakışan değişiklik, planlanan ↔ gözlenen, "ne değişti?".
Saf mantık, G/Ç yok.

**Risk tek sayı değil, düzey ve gerekçedir** (ServiceNow'daki risk koşulları deseni; A1.7 güven düzeyiyle aynı dil):

* **Temel:** değişikliğin CI'larının etki zinciriyle taşıdığı hizmetlerin en yüksek iş kritikliği (P1.4 eşlemesi,
  ``metadata/priority.yaml``). Hizmet bağı yoksa ya da kritiklik girilmemişse etki bilinmiyor (politikadaki düzey).
* **Kaydırmalar:** değişiklik türü (acil yukarı, standart aşağı); penceresi örtüşen ve aynı CI'a ya da aynı hizmete
  dokunan başka değişiklik; CI'larda yakın geçmişte yetkisiz değişiklik.
* **Tabanlar:** dondurma penceresiyle örtüşme, uzun süredir hiçbir kaynakta görülmeyen CI, planlı pencerenin olmaması.

Risk her zaman bütün etkilenen hizmetlerden hesaplanır: görme yetkisi dışındaki kritik bir hizmet riski düşürmemeli.
Gerekçe görülemeyen hizmetin adını ve kritiklik değerini söylemez (ADR-0065).

**Planlanan ↔ gözlenen:** uygulanan değişikliğin penceresinde keşfin gördüğü değişiklikler planlı CI'larda mı?
Planda olmayan ama planlı CI'a doğrudan bağlı bir CI'da pencere içinde yetkisiz değişiklik varsa "planda olmayan
değişiklik" denir (bu değişikliğe ait olabilir). İzlenen öznitelik dışındaki değişiklik (yazılım, dosya) görülmez;
"gözlenmedi" başarısızlık değildir.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .change_control import fmt_local

__all__ = ["LEVELS", "LEVEL_TR", "VERIFY_TR", "ChangeRiskPolicy", "ChangeWindow", "Collision", "Factor", "FreezeWindow",
           "Observation", "RiskAssessment", "RiskInput", "assess", "collisions", "recent_summary",
           "validate_change_risk", "verify"]

LEVELS = ("low", "medium", "high")
LEVEL_TR = {"low": "Düşük", "medium": "Orta", "high": "Yüksek"}
IMPACT_TR = {1: "yüksek", 2: "orta", 3: "düşük"}
VERIFY_TR = {"not_started": "Henüz uygulanmadı", "in_progress": "Uygulamada", "as_planned": "Plana uygun",
             "unplanned": "Planda olmayan değişiklik", "not_observed": "Değişiklik gözlenmedi",
             "no_window": "Pencere yok"}
NOT_STARTED = ("new", "assess", "authorize", "scheduled")
_TOP_KEYS = {"version", "base", "unknown", "no_window", "type_shift", "collision", "history", "stale_days", "freeze"}
_TYPES = ("standard", "normal", "emergency")
_STATES = ("new", "assess", "authorize", "scheduled", "implement", "review", "closed", "canceled")
MAX_LISTED = 5


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else None
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


@dataclass(frozen=True)
class FreezeWindow:
    name: str
    start: datetime
    end: datetime
    level: str = "high"


@dataclass(frozen=True)
class ChangeRiskPolicy:
    base: Mapping[int, str] = field(default_factory=lambda: {1: "high", 2: "medium", 3: "low"})
    unknown: str = "medium"
    no_window: str = "medium"
    type_shift: Mapping[str, int] = field(default_factory=lambda: {"emergency": 1, "standard": -1})
    collision_shift: int = 1
    collision_states: tuple[str, ...] = ("authorize", "scheduled", "implement")
    tolerance_minutes: int = 60
    history_days: int = 90
    history_unauthorized: int = 2
    history_shift: int = 1
    stale_days: int = 30
    freeze: tuple[FreezeWindow, ...] = ()

    @property
    def tolerance(self) -> timedelta:
        return timedelta(minutes=self.tolerance_minutes)

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> ChangeRiskPolicy:
        """Doğrulanmış belgeden (``validate_change_risk``); belge yoksa varsayılanlar (dondurma takvimi boş)."""
        if not doc:
            return cls()
        col, hist = doc.get("collision") or {}, doc.get("history") or {}
        return cls(
            base={int(k): str(v) for k, v in (doc.get("base") or {1: "high", 2: "medium", 3: "low"}).items()},
            unknown=str(doc.get("unknown", "medium")), no_window=str(doc.get("no_window", "medium")),
            type_shift={str(k): int(v) for k, v in (doc.get("type_shift") or {}).items()},
            collision_shift=int(col.get("shift", 1)), collision_states=tuple(col.get("states") or cls.collision_states),
            tolerance_minutes=int(col.get("tolerance_minutes", 60)),
            history_days=int(hist.get("days", 90)), history_unauthorized=int(hist.get("unauthorized", 2)),
            history_shift=int(hist.get("shift", 1)), stale_days=int(doc.get("stale_days", 30)),
            freeze=tuple(FreezeWindow(str(f["name"]), _parse_time(f["start"]), _parse_time(f["end"]),  # type: ignore[arg-type]
                                      str(f.get("level", "high"))) for f in doc.get("freeze") or ()),
        )


def validate_change_risk(doc: Mapping[str, Any] | None) -> list[str]:
    """Belge hataları (Türkçe). Belge yoksa hata yok (varsayılanlar)."""
    if not doc:
        return []
    err: list[str] = []
    where = "change_risk.yaml"
    unknown = set(doc) - _TOP_KEYS
    if unknown:
        err.append(f"{where}: bilinmeyen anahtar {sorted(unknown)}")
    if doc.get("version") != 1:
        err.append(f"{where}: version 1 olmalı")
    base = doc.get("base") or {}
    if not isinstance(base, Mapping) or sorted(int(k) for k in base) != [1, 2, 3]:
        err.append(f"{where}: base 1, 2 ve 3 etkisi için düzey vermeli")
    elif any(v not in LEVELS for v in base.values()):
        err.append(f"{where}: base düzeyi low, medium veya high olmalı")
    for key in ("unknown", "no_window"):
        if doc.get(key, "medium") not in LEVELS:
            err.append(f"{where}: {key} low, medium veya high olmalı")
    for t, v in (doc.get("type_shift") or {}).items():
        if t not in _TYPES or not isinstance(v, int) or abs(v) > 2:
            err.append(f"{where}: type_shift.{t} geçersiz (tür: {', '.join(_TYPES)}; kaydırma −2…2)")
    col = doc.get("collision") or {}
    if any(s not in _STATES for s in col.get("states") or ()):
        err.append(f"{where}: collision.states Evren değişiklik sözlüğünde olmalı")
    if not 0 <= int(col.get("tolerance_minutes", 60)) <= 1440:
        err.append(f"{where}: collision.tolerance_minutes 0–1440 olmalı")
    hist = doc.get("history") or {}
    if not 1 <= int(hist.get("days", 90)) <= 730 or int(hist.get("unauthorized", 2)) < 1:
        err.append(f"{where}: history.days 1–730, history.unauthorized en az 1 olmalı")
    if not 1 <= int(doc.get("stale_days", 30)) <= 730:
        err.append(f"{where}: stale_days 1–730 olmalı")
    for i, f in enumerate(doc.get("freeze") or (), 1):
        start, end = _parse_time(f.get("start")), _parse_time(f.get("end"))
        if not str(f.get("name") or "").strip():
            err.append(f"{where}: freeze[{i}] adı yok")
        if start is None or end is None or end <= start:
            err.append(f"{where}: freeze[{i}] başlangıç ve bitiş saat dilimli ISO zaman olmalı, bitiş sonra")
        if f.get("level", "high") not in LEVELS:
            err.append(f"{where}: freeze[{i}].level low, medium veya high olmalı")
    return err


# ---------------------------------------------------------------------------------------------------- risk
@dataclass(frozen=True)
class Collision:
    number: str
    reason: str          # "ci": aynı CI; "service": aynı hizmet
    shared: int          # ortak CI veya hizmet sayısı
    start: datetime | None = None
    end: datetime | None = None


@dataclass(frozen=True)
class RiskInput:
    change_type: str | None
    window: tuple[datetime, datetime] | None
    ci_count: int
    impact: int | None = None            # etkilenen hizmetlerin en yüksek etkisi (1–3); None: bilinmiyor
    services: int = 0                    # etkilenen hizmet sayısı (hepsi)
    production: int = 0
    top_service: str | None = None       # en kritik hizmetin adı; görme yetkisi dışındaysa None
    top_criticality: str | None = None   # görülemiyorsa None
    unlinked_cis: int = 0                # hiçbir hizmete ulaşmayan CI sayısı
    collisions: Sequence[Collision] = ()
    unauthorized_recent: int = 0
    stale_cis: int = 0


@dataclass(frozen=True)
class Factor:
    key: str
    effect: str          # "base" | "up" | "down" | "floor" | "info"
    text: str

    def to_json(self) -> dict[str, str]:
        return {"key": self.key, "effect": self.effect, "text": self.text}


@dataclass(frozen=True)
class RiskAssessment:
    level: str
    factors: tuple[Factor, ...]

    @property
    def level_tr(self) -> str:
        return LEVEL_TR[self.level]

    @property
    def text(self) -> str:
        main = [f.text for f in self.factors if f.effect != "info"]
        return f"Risk {self.level_tr.lower()}: " + " ".join(main[:3])

    def to_json(self) -> dict[str, Any]:
        return {"level": self.level, "level_tr": self.level_tr, "text": self.text,
                "factors": [f.to_json() for f in self.factors]}


def _numbers(items: Sequence[Collision]) -> str:
    shown = ", ".join(c.number for c in items[:MAX_LISTED])
    return shown + (f" ve {len(items) - MAX_LISTED} kayıt daha" if len(items) > MAX_LISTED else "")


def assess(inp: RiskInput, policy: ChangeRiskPolicy) -> RiskAssessment:
    """Gerekçeli risk düzeyi. Kaydırmalar temelden sonra, tabanlar en son uygulanır."""
    factors: list[Factor] = []
    if inp.impact is not None:
        lvl = LEVELS.index(policy.base[inp.impact])
        who = (f"{inp.top_service} (iş kritikliği {inp.top_criticality})" if inp.top_service
               else "görme yetkiniz dışındaki bir hizmet")
        prod = f", {inp.production} tanesi üretimde" if inp.production else ""
        factors.append(Factor("impact", "base", f"{inp.services} hizmet etkilenir{prod}; en kritiği {who}, etki "
                                                f"{IMPACT_TR[inp.impact]}."))
    else:
        lvl = LEVELS.index(policy.unknown)
        if inp.services:
            text = f"Etkilenen {inp.services} hizmetin iş kritikliği girilmemiş; etki bilinmiyor."
        elif inp.ci_count:
            text = "CI'lar hiçbir hizmete bağlı değil; etki bilinmiyor (hizmet bağı eksik)."
        else:
            text = "Değişikliğe bağlı CI yok; etki değerlendirilemedi."
        factors.append(Factor("impact", "base", text))
    if inp.unlinked_cis and inp.impact is not None:
        factors.append(Factor("unlinked", "info", f"{inp.unlinked_cis} CI hiçbir hizmete bağlı değil; etkileri hesaba "
                                                  "katılamadı."))
    shift = policy.type_shift.get(inp.change_type or "", 0)
    if shift:
        label = {"emergency": "Acil değişiklik", "standard": "Standart (önceden onaylı) değişiklik"}.get(
            inp.change_type or "", "Değişiklik türü")
        factors.append(Factor("type", "up" if shift > 0 else "down",
                              f"{label}: bir düzey {'yukarı' if shift > 0 else 'aşağı'}."))
        lvl += shift
    if inp.collisions:
        same_ci = [c for c in inp.collisions if c.reason == "ci"]
        same_svc = [c for c in inp.collisions if c.reason == "service"]
        parts = []
        if same_ci:
            parts.append(f"aynı CI'da {_numbers(same_ci)}")
        if same_svc:
            parts.append(f"aynı hizmette {_numbers(same_svc)}")
        factors.append(Factor("collision", "up", f"Penceresi örtüşen başka değişiklik var: {'; '.join(parts)}."))
        lvl += policy.collision_shift
    if inp.unauthorized_recent >= policy.history_unauthorized:
        factors.append(Factor("history", "up", f"Bu CI'larda son {policy.history_days} günde {inp.unauthorized_recent} "
                                               "yetkisiz değişiklik tespit edildi."))
        lvl += policy.history_shift
    lvl = max(0, min(len(LEVELS) - 1, lvl))
    floors: list[tuple[int, Factor]] = []
    if inp.window is None:
        floors.append((LEVELS.index(policy.no_window), Factor(
            "window", "floor", "Planlı pencere yok; çakışma ve dondurma dönemi denetlenemedi.")))
    else:
        start, end = inp.window
        for fw in policy.freeze:
            if start < fw.end and end > fw.start:
                floors.append((LEVELS.index(fw.level), Factor(
                    "freeze", "floor", f"Pencere {fw.name} dönemiyle ({fmt_local(fw.start)} – {fmt_local(fw.end)}) "
                                       "örtüşüyor.")))
    if inp.stale_cis:
        floors.append((1, Factor("stale", "floor", f"{inp.stale_cis} CI {policy.stale_days} günden uzun süredir hiçbir "
                                                   "kaynakta görülmüyor; kayıt güncel olmayabilir.")))
    for floor, factor in floors:
        factors.append(factor)
        lvl = max(lvl, floor)
    return RiskAssessment(LEVELS[lvl], tuple(factors))


# ---------------------------------------------------------------------------------------------------- çakışma
@dataclass(frozen=True)
class ChangeWindow:
    sys_id: str
    number: str
    state: str | None
    start: datetime | None
    end: datetime | None
    cis: frozenset[str] = frozenset()
    services: frozenset[str] = frozenset()


def collisions(target: ChangeWindow, others: Iterable[ChangeWindow], policy: ChangeRiskPolicy) -> list[Collision]:
    """Penceresi (toleransla) örtüşen, çakışmaya sayılan durumdaki ve aynı CI'a ya da aynı hizmete dokunan değişiklikler.
    Aynı CI önce gelir; sonra numara sırası."""
    if target.start is None or target.end is None:
        return []
    tol = policy.tolerance
    out: list[Collision] = []
    for o in others:
        if o.sys_id == target.sys_id or o.state not in policy.collision_states or o.start is None or o.end is None:
            continue
        if not (target.start - tol <= o.end and target.end + tol >= o.start):
            continue
        shared_ci = target.cis & o.cis
        if shared_ci:
            out.append(Collision(o.number, "ci", len(shared_ci), o.start, o.end))
            continue
        shared_svc = target.services & o.services
        if shared_svc:
            out.append(Collision(o.number, "service", len(shared_svc), o.start, o.end))
    return sorted(out, key=lambda c: (c.reason != "ci", c.number))


# ---------------------------------------------------------------------------------------------------- doğrulama
@dataclass(frozen=True)
class Observation:
    ci: str
    attribute: str
    observed_at: datetime
    verdict: str
    change_number: str | None = None


def verify(number: str, state: str | None, planned: Iterable[str], window: tuple[datetime, datetime] | None,
           observations: Sequence[Observation], related_unauthorized: Sequence[Observation]) -> dict[str, Any]:
    """Planlanan ↔ gözlenen. ``observations``: değişikliğe bağlanan (onaylı sayılan) ya da planlı CI'larda penceredeki
    gözlemler; ``related_unauthorized``: planlı CI'lara doğrudan bağlı, planda olmayan CI'larda penceredeki yetkisiz
    gözlemler."""
    planned_set = set(planned)
    if state in NOT_STARTED:
        return {"status": "not_started", "status_tr": VERIFY_TR["not_started"],
                "text": "Değişiklik henüz uygulanmadı; karşılaştırma uygulama başlayınca yapılır.",
                "planned_observed": [], "planned_silent": sorted(planned_set), "unplanned": []}
    if window is None:
        return {"status": "no_window", "status_tr": VERIFY_TR["no_window"],
                "text": "Planlı ya da gerçekleşen pencere yok; gözlemler değişikliğe bağlanamaz.",
                "planned_observed": [], "planned_silent": sorted(planned_set), "unplanned": []}
    seen = {o.ci for o in observations if o.change_number == number or o.ci in planned_set}
    planned_observed = sorted(seen & planned_set)
    planned_silent = sorted(planned_set - seen)
    unplanned = sorted({o.ci for o in related_unauthorized if o.ci not in planned_set})
    if unplanned:
        status = "unplanned"
        text = (f"Pencere içinde planda olmayan {len(unplanned)} bağlı CI'da yetkisiz değişiklik gözlendi; bu "
                "değişikliğe ait olabilir. Kapsam güncellenmeli ya da değişiklik ayrıca incelenmeli.")
    elif planned_observed:
        status = "as_planned"
        text = f"Gözlenen değişiklikler planlanan {len(planned_observed)} CI'da; planda olmayan değişiklik yok."
    else:
        status = "not_observed"
        text = ("Planlı CI'ların izlenen özniteliklerinde değişiklik gözlenmedi. Yazılım ve yapılandırma dosyası "
                "değişiklikleri izlenmez; bu bir başarısızlık işareti değildir.")
    if planned_observed and planned_silent:
        text += f" {len(planned_silent)} planlı CI'da izlenen öznitelik değişmedi."
    if state == "implement":
        text = "Ara sonuç (uygulama sürüyor): " + text
    return {"status": "in_progress" if state == "implement" and status == "not_observed" else status,
            "status_tr": VERIFY_TR["in_progress" if state == "implement" and status == "not_observed" else status],
            "text": text, "planned_observed": planned_observed, "planned_silent": planned_silent, "unplanned": unplanned}


# ---------------------------------------------------------------------------------------------------- ne değişti?
def recent_summary(hours: int, observed: Sequence[Mapping[str, Any]], changes: Sequence[Mapping[str, Any]],
                   hidden: int) -> str:
    """"Son N saatte ne değişti?" cümlesi (olay incelemesinin ilk sorusu; değişiklik–olay bağına hazırlık)."""
    unauthorized = sum(1 for o in observed if o.get("verdict") == "unauthorized")
    if not observed and not changes:
        text = f"Son {hours} saatte bu CI'da ve bağımlılıklarında değişiklik görülmedi."
    else:
        parts = []
        if observed:
            parts.append(f"{len(observed)} gözlenen değişiklik" + (f" ({unauthorized} yetkisiz)" if unauthorized else ""))
        if changes:
            parts.append(f"{len(changes)} değişiklik kaydı")
        text = f"Son {hours} saatte bu CI'da ve bağımlılıklarında " + " ve ".join(parts) + "."
    if hidden:
        text += f" {hidden} bağımlılık yetkiniz dışında; onlardaki değişiklikler gösterilmez."
    return text
