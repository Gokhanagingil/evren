"""İş süresi hedefleri (E1.4, F4-06, ADR-0080): ServiceNow SLA deseni (``contract_sla`` tanımı, ``task_sla`` kayıt başına).

Kurum politikasıdır (``metadata/sla.yaml``; panelden değişiklik setiyle, dört göz): takvimler (mesai, 7/24), resmî
tatiller, tanımlar (hangi sınıf, hangi öncelik, yanıt mı çözüm mü, süre, takvim), uyarı eşiği ve onay hatırlatma
süresi. Sınıf başına hangi durumların duraklattığı, tamamladığı ve iptal ettiği süreç kuralıdır (``tables``; dosyada,
süreç tanımıyla birlikte değişir).

Koşullar bildirimseldir (betik yok):

* **Yanıt** (``response``): kayıt ilk durumundayken işler; ilk durumdan çıkınca tamamlanır. Kayıt ilk durumu atlayarak
  açılırsa yanıt hedefi uygulanmaz (yanıt açılışta verilmiştir).
* **Çözüm** (``resolution``): kayıt açıkken işler; ``pause`` durumlarında duraklar, ``stop`` durumlarında tamamlanır.
  Olayda Çözüldü duraklatır, Kapandı tamamlar: yeniden açılan olayın saati kaldığı yerden sürer.
* ``cancel`` durumları (İptal) işleyen süreyi iptal eder.
* Başlama koşulu sınıf ve önceliktir (tanımda öncelik yoksa her öncelik). Öncelik değişip tanım artık uymazsa süre
  iptal edilir; yeni önceliğin tanımı kaydın açılış anından başlar (geriye dönük; aradaki duraklamalar sayılmaz,
  ServiceNow'un varsayılanı). Tamamlanan tanım aynı kayıtta yeniden başlamaz.

Zaman hesabı saf ve veritabanısızdır: takvimde geçen iş saniyesi, iş saniyesi eklenmiş an, okuma anında ilerleme.
Saat dilimi sabit farktır (``utc_offset``; Türkiye 2016'dan beri yaz saati uygulamıyor, tzdata bağımlılığı gerekmez).
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any

__all__ = ["DAY_PRESETS", "KIND_TR", "STAGE_TR", "WALL_CLOCK", "Action", "Definition", "Progress", "Schedule",
           "SlaPolicy", "SlaRow", "TableRule", "duration_text", "evaluate", "fmt_duration", "load_sla", "progress",
           "validate_sla"]

KIND_TR = {"response": "Yanıt", "resolution": "Çözüm"}
STAGE_TR = {"in_progress": "Sürüyor", "paused": "Duraklatıldı", "completed": "Tamamlandı", "cancelled": "İptal edildi"}
#: Panelde seçilebilen gün kümeleri (1 Pazartesi … 7 Pazar)
DAY_PRESETS: dict[str, list[int]] = {"Pazartesi–Cuma": [1, 2, 3, 4, 5], "Pazartesi–Cumartesi": [1, 2, 3, 4, 5, 6],
                                     "Her gün": [1, 2, 3, 4, 5, 6, 7]}
_KEYS = {"version", "utc_offset", "schedules", "holidays", "tables", "definitions", "warn_pct",
         "approval_reminder_hours"}
_SCHEDULE_KEYS = {"id", "label", "days", "start", "end", "holidays"}
_DEF_KEYS = {"id", "label", "table", "kind", "priority", "duration_minutes", "schedule"}
_HHMM = re.compile(r"^([01]\d|2[0-4]):([0-5]\d)$")
_OFFSET = re.compile(r"^[+-](0\d|1[0-4]):([0-5]\d)$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
_MAX_DAYS = 3660


def _hhmm(text: str) -> int:
    h, m = (int(x) for x in text.split(":"))
    return h * 60 + m


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


@dataclass(frozen=True)
class Schedule:
    """Haftanın günleri (1 Pazartesi … 7 Pazar), günlük başlangıç ve bitiş (dakika), tatillerin sayılıp sayılmadığı."""
    id: str
    label: str
    days: frozenset[int]
    start_min: int
    end_min: int
    holidays: bool
    tz: timezone
    holiday_dates: frozenset[date] = frozenset()

    def _window(self, day: date) -> tuple[datetime, datetime] | None:
        if day.isoweekday() not in self.days or (self.holidays and day in self.holiday_dates):
            return None
        base = datetime.combine(day, time(0, 0), self.tz)
        return base + timedelta(minutes=self.start_min), base + timedelta(minutes=self.end_min)

    @property
    def always(self) -> bool:
        return len(self.days) == 7 and self.start_min == 0 and self.end_min == 24 * 60 and not self.holidays

    def text(self, seconds: int) -> str:
        """Bu takvimdeki iş süresinin okunuşu: 7/24'te gün ve saat; mesaide tam günler "iş günü", gerisi saat
        (mesaideki "1 gün" 24 saat değildir)."""
        if self.always:
            return fmt_duration(seconds)
        daily = (self.end_min - self.start_min) * 60
        s = abs(int(seconds))
        if daily and s >= daily and s % daily == 0:
            return f"{s // daily} iş günü"
        return fmt_duration(seconds, days=False)

    def seconds_between(self, a: datetime, b: datetime) -> int:
        """[a, b) aralığında takvime düşen saniye."""
        if b <= a:
            return 0
        if self.always:
            return int((b - a).total_seconds())
        total = 0
        day = a.astimezone(self.tz).date()
        last = b.astimezone(self.tz).date()
        for _ in range(_MAX_DAYS):
            w = self._window(day)
            if w is not None:
                lo, hi = max(a, w[0]), min(b, w[1])
                if hi > lo:
                    total += int((hi - lo).total_seconds())
            if day >= last:
                break
            day += timedelta(days=1)
        return total

    def add(self, start: datetime, seconds: int) -> datetime:
        """``start``'tan itibaren takvimde ``seconds`` iş saniyesinin dolduğu an."""
        left = max(0, int(seconds))
        if self.always:
            return start + timedelta(seconds=left)
        day = start.astimezone(self.tz).date()
        for _ in range(_MAX_DAYS):
            w = self._window(day)
            if w is not None:
                lo = max(start, w[0])
                if w[1] > lo:
                    avail = int((w[1] - lo).total_seconds())
                    if left <= avail:
                        return lo + timedelta(seconds=left)
                    left -= avail
            day += timedelta(days=1)
        return start + timedelta(seconds=left)  # pragma: no cover - takvim en az bir gün açık (doğrulayıcı)


#: Takvimi politikadan kaldırılmış süre duvar saatiyle (7/24) işler
WALL_CLOCK = Schedule("7x24", "7/24", frozenset(range(1, 8)), 0, 24 * 60, False, UTC)


@dataclass(frozen=True)
class TableRule:
    pause: tuple[int, ...] = ()
    stop: tuple[int, ...] = ()
    cancel: tuple[int, ...] = ()


@dataclass(frozen=True)
class Definition:
    id: str
    label: str
    table: str
    kind: str                       # response | resolution
    priority: int | None            # None: her öncelik
    duration_minutes: int
    schedule: str

    @property
    def seconds(self) -> int:
        return self.duration_minutes * 60

    def matches(self, priority: int | None) -> bool:
        return self.priority is None or priority == self.priority


@dataclass(frozen=True)
class SlaPolicy:
    schedules: Mapping[str, Schedule] = field(default_factory=dict)
    tables: Mapping[str, TableRule] = field(default_factory=dict)
    definitions: tuple[Definition, ...] = ()
    warn_pct: int = 75
    approval_reminder_hours: int = 8

    def for_table(self, table: str) -> list[Definition]:
        return [d for d in self.definitions if d.table == table]

    def definition(self, did: str) -> Definition | None:
        return next((d for d in self.definitions if d.id == did), None)

    def schedule(self, sid: str | None) -> Schedule:
        return self.schedules.get(sid or "") or WALL_CLOCK


def _tz(text: str) -> timezone:
    sign = -1 if text.startswith("-") else 1
    h, m = (int(x) for x in text[1:].split(":"))
    return timezone(sign * timedelta(hours=h, minutes=m))


def _rows(value: Any) -> list[Mapping[str, Any]]:
    return [r for r in value if isinstance(r, Mapping)] if isinstance(value, list) else []


def load_sla(doc: Mapping[str, Any] | None) -> SlaPolicy:
    """Doğrulanmış belgeden politika (dosya yoksa boş: hiçbir kayda süre bağlanmaz)."""
    d = doc or {}
    tz = _tz(str(d.get("utc_offset") or "+03:00"))
    hol = frozenset(date.fromisoformat(str(h.get("date"))) for h in _rows(d.get("holidays")))
    schedules = {str(s["id"]): Schedule(str(s["id"]), str(s.get("label") or s["id"]),
                                        frozenset(int(x) for x in s.get("days") or ()),
                                        _hhmm(str(s.get("start", "00:00"))), _hhmm(str(s.get("end", "24:00"))),
                                        bool(s.get("holidays")), tz, hol)
                 for s in _rows(d.get("schedules"))}
    tables = {str(k): TableRule(tuple(int(x) for x in v.get("pause") or ()), tuple(int(x) for x in v.get("stop") or ()),
                                tuple(int(x) for x in v.get("cancel") or ()))
              for k, v in (d.get("tables") or {}).items() if isinstance(v, Mapping)}
    defs = tuple(Definition(str(x["id"]), str(x.get("label") or x["id"]), str(x.get("table")), str(x.get("kind")),
                            int(x["priority"]) if x.get("priority") is not None else None,
                            int(x.get("duration_minutes") or 0), str(x.get("schedule")))
                 for x in _rows(d.get("definitions")))
    return SlaPolicy(schedules, tables, defs, int(d.get("warn_pct", 75)), int(d.get("approval_reminder_hours", 8)))


def validate_sla(doc: Mapping[str, Any] | None, tasks: Any = None) -> list[str]:
    """``tasks``: süreç kayıtlarının modeli (``TaskModel``; sınıf ve durum denetimi için). Yoksa yalnız biçim denetlenir."""
    if not doc:
        return []
    w = "sla.yaml"
    errs: list[str] = []
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"{w}: bilinmeyen anahtar {sorted(extra)}")
    if not _OFFSET.match(str(doc.get("utc_offset", "+03:00"))):
        errs.append(f"{w}: saat farkı ±SS:DD olmalı (ör. +03:00)")
    for k in ("schedules", "holidays", "definitions"):
        if doc.get(k) is not None and not isinstance(doc.get(k), list):
            errs.append(f"{w}: {k} liste olmalı")
    tables = doc.get("tables") or {}
    if not isinstance(tables, Mapping):
        errs.append(f"{w}: tables sözlük olmalı")
    if errs:
        return errs
    seen_days: set[str] = set()
    for h in doc.get("holidays") or []:
        if not isinstance(h, Mapping) or set(h) - {"date", "label"}:
            errs.append(f"{w}: tatil yalnız gün (date) ve ad (label) taşır")
            continue
        try:
            date.fromisoformat(str(h.get("date")))
        except ValueError:
            errs.append(f"{w}: tatil günü YYYY-AA-GG olmalı: {h.get('date')}")
        if not str(h.get("label") or "").strip():
            errs.append(f"{w}: {h.get('date')} tatilinin adı olmalı")
        if str(h.get("date")) in seen_days:
            errs.append(f"{w}: {h.get('date')} tatil olarak iki kez yazılmış")
        seen_days.add(str(h.get("date")))
    raw_schedules = [s for s in doc.get("schedules") or [] if isinstance(s, Mapping)]
    schedules = {str(s.get("id")): s for s in raw_schedules}
    if not schedules:
        errs.append(f"{w}: en az bir takvim olmalı")
    if len(schedules) != len(doc.get("schedules") or []):
        errs.append(f"{w}: takvim kimlikleri benzersiz olmalı")
    for sid, s in schedules.items():
        at = f"{w}: takvim {sid}"
        if set(s) - _SCHEDULE_KEYS:
            errs.append(f"{at}: bilinmeyen alan {sorted(set(s) - _SCHEDULE_KEYS)}")
        if not _ID.match(sid):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tire olmalı")
        if not 2 <= len(str(s.get("label") or "").strip()) <= 60:
            errs.append(f"{at}: ad 2–60 karakter olmalı")
        days = s.get("days") or []
        if not isinstance(days, list) or not days or any(not _int(x) or not 1 <= x <= 7 for x in days):
            errs.append(f"{at}: günler 1 (Pazartesi) … 7 (Pazar) olmalı ve boş olmamalı")
        st, en = str(s.get("start", "")), str(s.get("end", ""))
        if not _HHMM.match(st) or not _HHMM.match(en) or _hhmm(st) >= _hhmm(en) or _hhmm(en) > 24 * 60:
            errs.append(f"{at}: başlangıç ve bitiş SS:DD olmalı, başlangıç bitişten önce (ör. 08:30–18:00)")
        if not isinstance(s.get("holidays", False), bool):
            errs.append(f"{at}: tatiller evet ya da hayır olmalı")
    for t, rule in tables.items():
        if tasks is not None and (t not in tasks.classes or tasks.classes[t].abstract):
            errs.append(f"{w}: '{t}' kayıt açılabilen bir sınıf değil")
            continue
        if not isinstance(rule, Mapping) or set(rule) - {"pause", "stop", "cancel"}:
            errs.append(f"{w}: '{t}' süreç kuralı yalnız pause, stop ve cancel içerir")
            continue
        if tasks is not None:
            known = {s.value for s in tasks.states(t)}
            for key in ("pause", "stop", "cancel"):
                bad = [x for x in rule.get(key) or [] if x not in known]
                if bad:
                    errs.append(f"{w}: '{t}'.{key} bu sınıfın durumu değil: {bad}")
            if tasks.initial_state(t) in set(rule.get("stop") or []) | set(rule.get("cancel") or []):
                errs.append(f"{w}: '{t}' ilk durumu tamamlayan ya da iptal eden durum olamaz")
        if not rule.get("stop"):
            errs.append(f"{w}: '{t}' en az bir tamamlayan durum (stop) olmalı")
        groups = [set(rule.get(k) or []) for k in ("pause", "stop", "cancel")]
        if groups[0] & groups[1] or groups[0] & groups[2] or groups[1] & groups[2]:
            errs.append(f"{w}: '{t}' bir durum yalnız bir işe bakar (duraklatma, tamamlama ya da iptal)")
    ids: set[str] = set()
    slots: dict[tuple[str, str], list[tuple[int | None, str]]] = {}
    for dfn in doc.get("definitions") or []:
        if not isinstance(dfn, Mapping):
            errs.append(f"{w}: tanım sözlük olmalı")
            continue
        did = str(dfn.get("id"))
        at = f"{w}: tanım {did}"
        if not _ID.match(did):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tire olmalı")
        if did in ids:
            errs.append(f"{at}: kimlik iki kez kullanılmış")
        ids.add(did)
        if set(dfn) - _DEF_KEYS:
            errs.append(f"{at}: bilinmeyen alan {sorted(set(dfn) - _DEF_KEYS)}")
        if not 2 <= len(str(dfn.get("label") or "").strip()) <= 80:
            errs.append(f"{at}: ad 2–80 karakter olmalı")
        if dfn.get("table") not in tables:
            errs.append(f"{at}: sınıfın süreç kuralı (tables) tanımlı olmalı")
        if dfn.get("kind") not in KIND_TR:
            errs.append(f"{at}: tür yanıt (response) ya da çözüm (resolution) olmalı")
        pr = dfn.get("priority")
        if pr is not None and (not _int(pr) or not 1 <= pr <= 5):
            errs.append(f"{at}: öncelik 1–5 olmalı (boş: her öncelik)")
        dm = dfn.get("duration_minutes")
        if not _int(dm) or not 5 <= dm <= 60 * 24 * 90:
            errs.append(f"{at}: süre 5 dakika ile 90 gün arasında olmalı")
        if dfn.get("schedule") not in schedules:
            errs.append(f"{at}: takvim tanımlı olmalı")
        slots.setdefault((str(dfn.get("table")), str(dfn.get("kind"))), []).append((pr if _int(pr) else None, did))
    # Aynı sınıf ve türde bir kayda iki tanım uyamaz (hangisinin işleyeceği belirsiz kalır)
    for (table, kind), items in slots.items():
        for i, (p, a) in enumerate(items):
            for q, b in items[i + 1:]:
                if p is None or q is None or p == q:
                    scope = "her öncelik" if p is None or q is None else f"öncelik {p}"
                    errs.append(f"{w}: '{a}' ve '{b}' aynı kayda uyar ({table}, {KIND_TR.get(kind, kind)}, {scope})")
    wp = doc.get("warn_pct", 75)
    if not _int(wp) or not 50 <= wp <= 95:
        errs.append(f"{w}: uyarı eşiği %50–95 olmalı")
    ar = doc.get("approval_reminder_hours", 8)
    if not _int(ar) or not 1 <= ar <= 168:
        errs.append(f"{w}: onay hatırlatması 1–168 saat olmalı")
    return errs


# ---------------------------------------------------------------------------------------------------- olaylar
@dataclass(frozen=True)
class SlaRow:
    """Kayıttaki bir iş süresi (``itsm.task_sla``): olay hesabı için gereken kadarı."""
    sys_id: str
    definition: str
    stage: str


@dataclass(frozen=True)
class Action:
    kind: str                       # attach | pause | resume | complete | cancel
    definition: Definition
    row: SlaRow | None = None       # attach dışında: değişen süre
    start: datetime | None = None   # attach: başlangıç (geriye dönük olabilir)
    paused: bool = False            # attach: duraklatılmış başlar (kayıt duraklatan durumda)


def evaluate(policy: SlaPolicy, cls: str, state: int | None, priority: int | None, rows: Sequence[SlaRow], *,
             initial_state: int, opened_at: datetime, now: datetime) -> list[Action]:
    """Kayıt açılınca ya da değişince yapılacak iş süresi olayları (ServiceNow'da koşullar her kayıt ve güncellemede
    değerlendirilir). ``rows``: kaydın mevcut iş süreleri."""
    rule = policy.tables.get(cls)
    if rule is None or state is None:
        return []
    out: list[Action] = []
    for d in policy.for_table(cls):
        mine = [r for r in rows if r.definition == d.id]
        running = next((r for r in mine if r.stage in ("in_progress", "paused")), None)
        if d.kind == "response":
            finished, paused = state != initial_state, False
        else:
            finished, paused = state in rule.stop, state in rule.pause
        if running is None:
            if (d.matches(priority) and state not in rule.cancel and not finished
                    and not any(r.stage == "completed" for r in mine)):
                out.append(Action("attach", d, None, min(opened_at, now), paused))
            continue
        if state in rule.cancel or not d.matches(priority):
            out.append(Action("cancel", d, running))
        elif finished:
            out.append(Action("complete", d, running))
        elif paused and running.stage == "in_progress":
            out.append(Action("pause", d, running))
        elif not paused and running.stage == "paused":
            out.append(Action("resume", d, running))
    return out


# ---------------------------------------------------------------------------------------------------- ilerleme
@dataclass(frozen=True)
class Progress:
    elapsed: int                    # iş saniyesi
    left: int                       # kalan iş saniyesi (eksi: aşım)
    pct: int
    breached: bool
    warning: bool
    planned_end: datetime | None    # işleyen süre: hedefin dolacağı an
    warn_at: datetime | None        # işleyen süre: uyarı eşiğinin dolacağı an


def progress(stage: str, business_elapsed: int, resumed_at: datetime | None, duration_seconds: int,
             schedule: Schedule, *, warn_pct: int, now: datetime) -> Progress:
    """Okuma anında ilerleme. ``business_elapsed``: son duraklatmaya (ya da sürdürmeye) kadar biriken iş saniyesi;
    işleyen sürede ``resumed_at``'tan bu yana takvimde geçen süre eklenir."""
    running = stage == "in_progress" and resumed_at is not None
    elapsed = business_elapsed + (schedule.seconds_between(resumed_at, now) if running and resumed_at else 0)
    left = duration_seconds - elapsed
    pct = int(elapsed * 100 // duration_seconds) if duration_seconds > 0 else 0
    planned = warn_at = None
    if running and resumed_at is not None:
        planned = schedule.add(resumed_at, max(0, duration_seconds - business_elapsed))
        warn_at = schedule.add(resumed_at, max(0, math.ceil(duration_seconds * warn_pct / 100) - business_elapsed))
    breached = duration_seconds > 0 and elapsed >= duration_seconds
    return Progress(elapsed, left, min(pct, 999), breached, not breached and pct >= warn_pct, planned, warn_at)


def fmt_duration(seconds: int, *, days: bool = True) -> str:
    """İnsan okur süre: '2 sa 15 dk', '3 gün 4 sa', '45 dk'; ``days=False`` ile gün yerine saat ('28 sa 30 dk')."""
    s = abs(int(seconds))
    d, rem = divmod(s, 86400) if days else (0, s)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = [f"{d} gün"] if d else []
    if h:
        parts.append(f"{h} sa")
    if m and not d:
        parts.append(f"{m} dk")
    return " ".join(parts) or "1 dk'dan az"


def duration_text(minutes: int, schedule: Schedule | None = None) -> str:
    """Tanım süresi takvimine göre: '4 sa', '5 iş günü', '1 sa 30 dk'."""
    return (schedule or WALL_CLOCK).text(minutes * 60)
