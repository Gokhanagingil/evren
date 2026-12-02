"""Süreç kayıtlarının veri modeli (E1.1, F4-02, ADR-0077): ServiceNow task deseni, metadata'dan.

``metadata/task_model.yaml``: task soyağacı (task → incident, problem, change_request, sc_request, sc_req_item, sc_task),
alanlar (taban alanlar ``itsm.task`` sütunu, sınıf alanları ``class_attributes``), sınıfa göre durum değerleri (etkin
olmayanlar işaretli), seçim listeleri, numara önekleri ve öncelik tablosu (etki × aciliyet).

Bu modül saftır: dosyayı doğrular, alanları kalıtımla çözer, gelen değerleri tipe ve seçime göre denetler, numara ve
önceliği hesaplar. Yazma API'si ve görünüm bu modülü kullanır; alan adları kullanıcıdan gelse de yalnız modelden çözülür.

Süreç uygulaması (E1.2, F4-06, ADR-0078): form bölümleri, izinli durum geçişleri (koşullu, onaylı, yeniden açma), duruma
girerken zorunlu alanlar ve sistem damgaları da buradadır. ``plan_create`` ve ``plan_update`` yazılacak değerleri hesaplar
(kapanış ve çözülme bilgisi, yeniden açılma sayısı, öncelik); veritabanına yazmaz.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

__all__ = ["APPROVAL_POLICIES", "REFERENCE_TARGETS", "SLA_ROLES", "SLA_ROLE_TR", "ApprovalRequired", "ApprovalSpec",
           "ClosedRecord", "FormSection", "Move", "TaskClass", "TaskField", "TaskModel", "TaskModelError", "Transition",
           "load_task_model", "validate_task_model"]

TYPES = {"string", "integer", "boolean", "glide_date_time", "reference", "journal"}
#: Başvuru alanlarının gösterebileceği tablolar (Evren'de karşılığı olan)
REFERENCE_TARGETS = {"sys_user", "sys_user_group", "cmdb_ci", "cmdb_ci_service", "task", "incident", "problem",
                     "change_request", "sc_request", "sc_req_item"}
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,79}$")
_PREFIX = re.compile(r"^[A-Z]{2,8}$")
_SYSID = re.compile(r"^[0-9a-f]{32}$")
_KEYS = {"version", "number_digits", "priority_matrix", "classes", "choices"}
_TRANSITION_KEYS = {"from", "to", "when", "approval", "reopen"}
#: Onaycıyı belirleyen kurum politikaları (E1.3): change_risk → risk düzeyine göre gerekli mi ve hangi gruplar (Z1.3)
APPROVAL_POLICIES = {"change_risk"}
#: Durumun iş süresine etkisi (E1.4b, ADR-0081): bu durumda işleyen süre duraklar, tamamlanır ya da iptal olur
SLA_ROLES = ("pause", "stop", "cancel")
SLA_ROLE_TR = {"pause": "saat durur", "stop": "süre tamamlanır", "cancel": "süre iptal olur"}
_STATE_KEYS = {"value", "label", "label_tr", "inactive", "requires", "stamp", "approval", "verify", "sla"}


class TaskModelError(ValueError):
    """Gelen değerlerin modele uymaması (alan, tip, seçim)."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class ApprovalRequired(TaskModelError):
    """Geçiş elle yapılamaz; onay akışı yapar (E1.3)."""


class ClosedRecord(TaskModelError):
    """Kapalı kayıt yalnız yeniden açma geçişiyle değişir."""


@dataclass(frozen=True)
class TaskField:
    name: str
    type: str
    label_tr: str
    column: bool = False
    max_length: int | None = None
    choice: bool = False
    reference: str | None = None
    mandatory: bool = False
    read_only: bool = False
    multiline: bool = False
    journal: bool = False
    table: str = "task"            # alanın tanımlandığı sınıf


@dataclass(frozen=True)
class ApprovalSpec:
    """Bu duruma girince onay istenir (E1.3, ADR-0079)."""
    policy: str                         # kimin onaylayacağını belirleyen politika (change_risk)
    on_reject: int                      # reddedilen kaydın döneceği durum
    review: tuple[str, ...] = ()        # onaylananın içeriği: onaydan sonra değişirse kayıtta gösterilir (E1.5)


@dataclass(frozen=True)
class State:
    value: int
    label: str
    label_tr: str
    inactive: bool = False
    requires: tuple[str, ...] = ()      # bu duruma girerken (ve bu durumdayken) dolu olması gereken alanlar
    stamp: tuple[str, ...] = ()         # bu duruma girince sistemin doldurduğu alanlar (zaman → an, metin → kişi)
    approval: ApprovalSpec | None = None
    sla: str | None = None              # iş süresine etkisi: pause | stop | cancel (E1.4b)


@dataclass(frozen=True)
class Transition:
    sources: tuple[int, ...]
    targets: tuple[int, ...]
    when: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    approval: bool = False
    reopen: bool = False


@dataclass(frozen=True)
class FormSection:
    title: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Move:
    """Kayıt için izinli bir sonraki durum."""
    state: State
    approval: bool = False
    reopen: bool = False


@dataclass(frozen=True)
class TaskClass:
    name: str
    label: str
    label_tr: str
    extends: str | None
    prefix: str
    abstract: bool = False
    fields: tuple[TaskField, ...] = ()
    states: tuple[State, ...] = ()
    transitions: tuple[Transition, ...] | None = None    # None → zincirdeki ilk tanım
    form: tuple[FormSection, ...] | None = None


@dataclass(frozen=True)
class TaskModel:
    classes: Mapping[str, TaskClass]
    choices: Mapping[tuple[str, str], tuple[tuple[str, str], ...]]   # (tablo, alan) → ((değer, Türkçe etiket), …)
    priority_matrix: Mapping[tuple[int, int], int] = field(default_factory=dict)
    number_digits: int = 7

    # ---------------------------------------------------------------- sınıf zinciri
    def chain(self, cls: str) -> list[str]:
        """Sınıftan köke (ör. incident → task)."""
        out: list[str] = []
        cur: str | None = cls
        while cur is not None and cur in self.classes and cur not in out:
            out.append(cur)
            cur = self.classes[cur].extends
        return out

    def concrete(self) -> list[TaskClass]:
        return [c for c in self.classes.values() if not c.abstract]

    def fields(self, cls: str) -> dict[str, TaskField]:
        """Kalıtılan alanlar önce; aynı ad alt sınıfta tanımlıysa alt sınıfınki geçerli."""
        out: dict[str, TaskField] = {}
        for c in reversed(self.chain(cls)):
            for f in self.classes[c].fields:
                out[f.name] = f
        return out

    def states(self, cls: str) -> tuple[State, ...]:
        """Sınıfın durum değerleri: zincirde ilk tanımlayan sınıfınki."""
        for c in self.chain(cls):
            if self.classes[c].states:
                return self.classes[c].states
        return ()

    def state(self, cls: str, value: Any) -> State | None:
        try:
            v = int(value)
        except (TypeError, ValueError):
            return None
        return next((s for s in self.states(cls) if s.value == v), None)

    def initial_state(self, cls: str) -> int:
        return self.states(cls)[0].value

    def sla_rule(self, cls: str) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
        """İş süresinin durum kuralı (E1.4b): (duraklatan, tamamlayan, iptal eden) durumlar."""
        st = self.states(cls)
        return tuple(tuple(s.value for s in st if s.sla == r) for r in SLA_ROLES)  # type: ignore[return-value]

    def owner(self, cls: str, section: str) -> str | None:
        """Süreç bölümünü (``form``, ``transitions``, ``states``) zincirde tanımlayan sınıf; yoksa ``None``."""
        for c in self.chain(cls):
            k = self.classes[c]
            if (section == "states" and k.states) or (section == "form" and k.form is not None) \
                    or (section == "transitions" and k.transitions is not None):
                return c
        return None

    def is_active(self, cls: str, value: Any) -> bool:
        s = self.state(cls, value)
        return s is None or not s.inactive

    def choice_values(self, cls: str, element: str) -> tuple[tuple[str, str], ...]:
        """Seçim değerleri: zincirde ilk tanımlayan tablonunki (ServiceNow'daki sys_choice kalıtımı)."""
        for c in self.chain(cls):
            if (c, element) in self.choices:
                return self.choices[(c, element)]
        return ()

    def approval_review(self, cls: str) -> tuple[str, ...]:
        """Onaylananın içeriği: sınıfın onay isteyen durumunun ``review`` alanları (E1.5)."""
        return next((s.approval.review for s in self.states(cls) if s.approval is not None), ())

    def choice_label(self, cls: str, element: str, value: Any) -> str | None:
        if value is None:
            return None
        if element == "state":
            s = self.state(cls, value)
            return s.label_tr if s else None
        return next((t for v, t in self.choice_values(cls, element) if v == str(value)), None)

    def priority(self, impact: Any, urgency: Any) -> int | None:
        try:
            return self.priority_matrix.get((int(impact), int(urgency)))
        except (TypeError, ValueError):
            return None

    def number(self, cls: str, n: int) -> str:
        return f"{self.classes[cls].prefix}{n:0{self.number_digits}d}"

    # ---------------------------------------------------------------- form ve geçişler
    def form(self, cls: str) -> tuple[FormSection, ...]:
        """Sınıfın formu: zincirde ilk tanımlayanınki; hiçbiri tanımlamadıysa bütün alanlar tek bölümde."""
        for c in self.chain(cls):
            if self.classes[c].form is not None:
                return self.classes[c].form or ()
        names = tuple(n for n, f in self.fields(cls).items() if not f.journal and n != "number")
        return (FormSection("Alanlar", names),) if names else ()

    def transitions(self, cls: str) -> tuple[Transition, ...] | None:
        """İzinli geçişler: zincirde ilk tanımlayanınki; hiçbiri tanımlamadıysa None (açık durumlar arasında serbest)."""
        for c in self.chain(cls):
            if self.classes[c].transitions is not None:
                return self.classes[c].transitions
        return None

    def moves(self, cls: str, current: Any, values: Mapping[str, Any] | None = None) -> list[Move]:
        """Kaydın bulunduğu durumdan izinli sonraki durumlar (durum sırasıyla). ``values``: koşullu geçiş için kaydın
        değerleri (ör. değişiklik türü)."""
        cur = self.state(cls, current)
        if cur is None:
            return []
        vals = values or {}
        table = self.transitions(cls)
        found: dict[int, Move] = {}
        if table is None:
            if not cur.inactive:
                found = {s.value: Move(s) for s in self.states(cls) if s.value != cur.value}
        else:
            for t in table:
                if cur.value not in t.sources:
                    continue
                if any(str(vals.get(k)) not in allowed for k, allowed in t.when.items()):
                    continue
                for v in t.targets:
                    target = self.state(cls, v)
                    if target is not None and target.value != cur.value and v not in found:
                        found[v] = Move(target, t.approval, t.reopen)
        order = [s.value for s in self.states(cls)]
        return sorted(found.values(), key=lambda m: order.index(m.state.value))

    def approval_move(self, cls: str, state: Any, values: Mapping[str, Any] | None = None) -> Move | None:
        """Onay durumundan onayla yürüyen geçiş (ör. Yetkilendirme → Planlandı)."""
        return next((m for m in self.moves(cls, state, values) if m.approval), None)

    def required(self, cls: str, state: Any) -> list[TaskField]:
        s = self.state(cls, state)
        fields = self.fields(cls)
        return [fields[n] for n in (s.requires if s else ()) if n in fields]

    def _stamp(self, cls: str, names: Iterable[str], *, actor: str, now: datetime) -> dict[str, Any]:
        fields = self.fields(cls)
        return {n: (now if fields[n].type == "glide_date_time" else actor) for n in names if n in fields}

    def _missing(self, cls: str, state: Any, merged: Mapping[str, Any]) -> list[str]:
        s = self.state(cls, state)
        label = s.label_tr if s else str(state)
        return [f"{f.name}: '{label}' durumu için zorunlu ({f.label_tr})" for f in self.required(cls, state)
                if merged.get(f.name) in (None, "")]

    def plan_create(self, cls: str, values: Mapping[str, Any], *, actor: str, now: datetime) -> dict[str, Any]:
        """Kayıt açılırken yazılacak durum alanları. Kayıt ilk durumda ya da ilk durumdan elle geçilebilen bir durumda
        açılır (ör. ilk aramada çözülen olay); onaylı ya da yeniden açma geçişiyle varılan durumda açılamaz. Duruma
        girerken zorunlu alanlar istenir, damgalar ve kapanış bilgisi yazılır."""
        initial = self.initial_state(cls)
        state = initial if values.get("state") is None else int(values["state"])
        errs: list[str] = []
        if state != initial:
            move = next((m for m in self.moves(cls, initial, values) if m.state.value == state), None)
            if move is None or move.approval or move.reopen:
                errs.append(f"state: kayıt '{self.choice_label(cls, 'state', state)}' durumunda açılamaz "
                            f"(ilk durum '{self.choice_label(cls, 'state', initial)}' ve oradan elle geçilebilenler)")
        errs += self._missing(cls, state, values)
        if errs:
            raise TaskModelError(errs)
        s = self.state(cls, state)
        out: dict[str, Any] = {"state": state, "active": not (s and s.inactive)}
        out.update(self._stamp(cls, s.stamp if s else (), actor=actor, now=now))
        if s and s.inactive:
            out.update(closed_at=now, closed_by=actor)
        return out

    def plan_update(self, cls: str, current: Mapping[str, Any], changes: Mapping[str, Any], *, actor: str,
                    now: datetime, approved: bool = False) -> tuple[dict[str, Any], Move | None]:
        """Güncellemede yazılacak değerler ve (varsa) durum geçişi. ``changes`` ``coerce(creating=False)`` çıktısıdır.

        * Kapalı kayıt yalnız yeniden açma geçişiyle değişir (``ClosedRecord``).
        * Durum değişiyorsa geçiş izinli olmalı; onaylı geçiş yalnız onay tamamlandıysa (``approved``: onay akışı
          ya da onayın gerekmediği) yapılır, yoksa ``ApprovalRequired``.
        * Zorunlu alanlar boşaltılamaz; bulunulan (ya da girilen) durumun zorunlu alanları dolu olmalı.
        * Duruma girince damgalar, kapalı duruma girince kapanış anı ve kişisi yazılır; yeniden açmada durum damgaları
          ve kapanış bilgisi temizlenir, ``reopen_count`` artar. Etki ya da aciliyet değişirse öncelik yeniden
          hesaplanır. Değişmeyen değer yazılmaz; hiçbir şey değişmiyorsa hata.
        """
        fields = self.fields(cls)
        cur_state = current.get("state")
        new_state = changes.get("state", cur_state)
        merged = {**current, **changes}
        cur = self.state(cls, cur_state)
        move: Move | None = None
        if new_state != cur_state:
            move = next((m for m in self.moves(cls, cur_state, merged) if m.state.value == new_state), None)
            if move is None:
                allowed = ", ".join(f"'{m.state.label_tr}'" for m in self.moves(cls, cur_state, merged)) or "yok"
                raise TaskModelError([f"state: '{self.choice_label(cls, 'state', cur_state)}' → "
                                      f"'{self.choice_label(cls, 'state', new_state)}' geçişine izin yok (izinli: {allowed})"])
            if move.approval and not approved:
                raise ApprovalRequired([f"state: '{move.state.label_tr}' durumuna onay akışıyla geçilir; elle geçilemez"])
        elif cur is not None and cur.inactive:
            raise ClosedRecord(["kapalı kayıt değiştirilemez; yalnız izinli yeniden açma geçişiyle açılır"])
        errs = [f"{f.name}: zorunlu ({f.label_tr})" for f in fields.values()
                if f.mandatory and f.name in changes and changes[f.name] in (None, "")]
        errs += self._missing(cls, new_state, merged)
        if errs:
            raise TaskModelError(errs)
        out = {k: v for k, v in changes.items() if current.get(k) != v}
        if "impact" in changes or "urgency" in changes:
            prio = self.priority(merged.get("impact"), merged.get("urgency"))
            if prio is not None and prio != current.get("priority"):
                out["priority"] = prio
        if move is not None:
            target = move.state
            out["state"] = target.value
            if move.reopen:
                # Yeniden açılan kayıt çözülmemiş sayılır: bütün durum damgaları (ör. çözülme anı ve kişisi) temizlenir
                out.update({n: None for st in self.states(cls) for n in st.stamp if n in fields and current.get(n) is not None})
                if "reopen_count" in fields:
                    out["reopen_count"] = int(current.get("reopen_count") or 0) + 1
            out.update(self._stamp(cls, target.stamp, actor=actor, now=now))
            if target.inactive and not (cur and cur.inactive):
                out.update(active=False, closed_at=now, closed_by=actor)
            elif not target.inactive and cur is not None and cur.inactive:
                out.update(active=True, closed_at=None, closed_by=None)
        if not out:
            raise TaskModelError(["değişiklik yok"])
        return out, move

    # ---------------------------------------------------------------- değer denetimi
    def coerce(self, cls: str, values: Mapping[str, Any], *, creating: bool) -> dict[str, Any]:
        """Gelen değerleri modele göre denetler ve dönüştürür. Bilinmeyen, salt okunur ve günlük alanları reddedilir;
        boş değer ``None`` olur. ``creating``: zorunlu alanlar istenir. Hatalar toplu bildirilir (TaskModelError)."""
        if cls not in self.classes or self.classes[cls].abstract:
            raise TaskModelError([f"'{cls}' kayıt açılabilen bir sınıf değil"])
        fields = self.fields(cls)
        errs: list[str] = []
        out: dict[str, Any] = {}
        for name, raw in values.items():
            f = fields.get(name)
            if f is None:
                errs.append(f"{name}: bu sınıfta böyle bir alan yok")
                continue
            if f.journal:
                errs.append(f"{name}: günlük alanı; iş notu ve yorum ayrı eklenir")
                continue
            if f.read_only:
                errs.append(f"{name}: salt okunur alan (sistem doldurur)")
                continue
            try:
                out[name] = self._value(cls, f, raw)
            except ValueError as exc:
                errs.append(f"{name}: {exc}")
        if creating:
            for f in fields.values():
                if f.mandatory and out.get(f.name) in (None, ""):
                    errs.append(f"{f.name}: zorunlu ({f.label_tr})")
        if errs:
            raise TaskModelError(errs)
        return out

    def _value(self, cls: str, f: TaskField, raw: Any) -> Any:
        if raw is None or raw == "":
            return None
        if f.type == "string":
            if not isinstance(raw, str):
                raise ValueError("metin olmalı")
            text = raw.strip()
            if f.max_length and len(text) > f.max_length:
                raise ValueError(f"en çok {f.max_length} karakter")
            if f.choice and not self._allowed(cls, f.name, text):
                raise ValueError("izin verilen değerlerden biri olmalı")
            return text
        if f.type == "integer":
            if isinstance(raw, bool):
                raise ValueError("tam sayı olmalı")
            try:
                value = int(raw)
            except (TypeError, ValueError):
                raise ValueError("tam sayı olmalı") from None
            if f.name == "state":
                if self.state(cls, value) is None:
                    raise ValueError("bu sınıfın durumlarından biri olmalı")
            elif f.choice and not self._allowed(cls, f.name, str(value)):
                raise ValueError("izin verilen değerlerden biri olmalı")
            return value
        if f.type == "boolean":
            if not isinstance(raw, bool):
                raise ValueError("evet/hayır (true/false) olmalı")
            return raw
        if f.type == "glide_date_time":
            try:
                t = datetime.fromisoformat(str(raw))
            except ValueError:
                raise ValueError("saat dilimli ISO 8601 zaman olmalı") from None
            if t.tzinfo is None:
                raise ValueError("saat dilimli ISO 8601 zaman olmalı")
            return t
        if f.type == "reference":
            if not isinstance(raw, str) or not _SYSID.match(raw):
                raise ValueError("sys_id (32 onaltılık karakter) olmalı")
            return raw
        raise ValueError("desteklenmeyen alan tipi")

    def _allowed(self, cls: str, element: str, value: str) -> bool:
        allowed = self.choice_values(cls, element)
        return not allowed or any(v == value for v, _ in allowed)


# ---------------------------------------------------------------------------------------------------- yükleme
def _ints(raw: Any) -> tuple[int, ...]:
    return tuple(int(x) for x in (raw if isinstance(raw, list) else [raw]))


def _approval_spec(raw: Any) -> ApprovalSpec | None:
    if not isinstance(raw, Mapping):
        return None
    return ApprovalSpec(str(raw.get("policy")), int(raw.get("on_reject")),
                        tuple(str(x) for x in raw.get("review") or []))


def _transition(raw: Mapping[str, Any]) -> Transition:
    when = {str(k): tuple(str(x) for x in (v if isinstance(v, list) else [v])) for k, v in (raw.get("when") or {}).items()}
    return Transition(_ints(raw.get("from")), _ints(raw.get("to")), when, bool(raw.get("approval")), bool(raw.get("reopen")))


def _field(raw: Mapping[str, Any], table: str) -> TaskField:
    return TaskField(str(raw["name"]), str(raw["type"]), str(raw.get("label_tr") or raw["name"]),
                     column=raw.get("storage") == "column", max_length=raw.get("max_length"),
                     choice=bool(raw.get("choice")), reference=raw.get("reference"),
                     mandatory=bool(raw.get("mandatory")), read_only=bool(raw.get("read_only")),
                     multiline=bool(raw.get("multiline")), journal=bool(raw.get("journal")), table=table)


def load_task_model(doc: Mapping[str, Any] | None) -> TaskModel:
    d = doc or {}
    classes: dict[str, TaskClass] = {}
    for c in d.get("classes") or []:
        classes[str(c["name"])] = TaskClass(
            str(c["name"]), str(c.get("label") or c["name"]), str(c.get("label_tr") or c["name"]), c.get("extends"),
            str(c.get("prefix") or "TASK"), bool(c.get("abstract")),
            tuple(_field(f, str(c["name"])) for f in c.get("fields") or []),
            tuple(State(int(s["value"]), str(s.get("label") or s["value"]), str(s.get("label_tr") or s["value"]),
                        bool(s.get("inactive")), tuple(str(x) for x in s.get("requires") or []),
                        tuple(str(x) for x in s.get("stamp") or []), _approval_spec(s.get("approval")),
                        str(s["sla"]) if s.get("sla") else None)
                  for s in c.get("states") or []),
            None if c.get("transitions") is None else tuple(_transition(t) for t in c.get("transitions") or []),
            None if c.get("form") is None else tuple(FormSection(str(f.get("title") or ""), tuple(str(x) for x in
                                                                                                  f.get("fields") or []))
                                                     for f in c.get("form") or []))
    choices = {(str(ch["table"]), str(ch["element"])): tuple((str(v["value"]), str(v.get("label_tr") or v["value"]))
                                                              for v in ch.get("values") or [])
               for ch in d.get("choices") or []}
    matrix: dict[tuple[int, int], int] = {}
    for k, v in (d.get("priority_matrix") or {}).items():
        a, _, b = str(k).partition("-")
        matrix[(int(a), int(b))] = int(v)
    return TaskModel(classes, choices, matrix, int(d.get("number_digits") or 7))


def _dupes(items: Iterable[str]) -> set[str]:
    seen: set[str] = set()
    out: set[str] = set()
    for i in items:
        (out if i in seen else seen).add(i)
    return out


def _validate_process(doc: Mapping[str, Any], model: TaskModel, w: str) -> list[str]:
    """Form, durum kuralları ve geçişler (E1.2)."""
    errs: list[str] = []
    for c in doc.get("classes") or []:
        at = f"{w}: {c.get('name')}"
        for t in c.get("transitions") or []:
            extra = set(t) - _TRANSITION_KEYS if isinstance(t, Mapping) else {"?"}
            if extra:
                errs.append(f"{at}: geçişte bilinmeyen anahtar {sorted(extra)}")
            try:
                _transition(t)
            except (TypeError, ValueError, AttributeError):
                errs.append(f"{at}: geçişin from/to değerleri tam sayı olmalı")
        for st in c.get("states") or []:
            if isinstance(st, Mapping) and set(st) - _STATE_KEYS:
                errs.append(f"{at}: durumda bilinmeyen anahtar {sorted(map(str, set(st) - _STATE_KEYS))}")
            if isinstance(st, Mapping) and st.get("sla") is not None and st.get("sla") not in SLA_ROLES:
                errs.append(f"{at}: durumun iş süresi etkisi {'|'.join(SLA_ROLES)} olmalı")
            ap = st.get("approval") if isinstance(st, Mapping) else None
            if ap is None:
                continue
            if not isinstance(ap, Mapping) or not {"policy", "on_reject"} <= set(ap) <= {"policy", "on_reject", "review"} \
                    or ap.get("policy") not in APPROVAL_POLICIES \
                    or not isinstance(ap.get("on_reject"), int) or isinstance(ap.get("on_reject"), bool) \
                    or not isinstance(ap.get("review", []), list) or not all(isinstance(x, str) for x in ap.get("review", [])):
                errs.append(f"{at}: durumun onay tanımı {{policy: {'|'.join(sorted(APPROVAL_POLICIES))}, on_reject: <durum>, "
                            "review: [alan, …]}} olmalı")
        for sec in c.get("form") or []:
            if not isinstance(sec, Mapping) or not str(sec.get("title") or "").strip() or not sec.get("fields"):
                errs.append(f"{at}: form bölümünün başlığı ve alanları olmalı")
            elif set(sec) - {"title", "fields"}:
                # YAML akış eşlemesinde tırnaksız virgüllü başlık bölünür: {title: Durum, risk ve atama, …}
                errs.append(f"{at}: form bölümünde bilinmeyen anahtar {sorted(map(str, set(sec) - {'title', 'fields'}))} "
                            "(virgüllü başlığı tırnak içine alın)")
    if errs:
        return errs
    for c in model.classes.values():
        at = f"{w}: {c.name}"
        fields = model.fields(c.name)
        states = {s.value: s for s in model.states(c.name)}
        for s in states.values():
            for n in s.requires:
                f = fields.get(n)
                if f is None or f.journal or f.read_only:
                    errs.append(f"{at}: '{s.label_tr}' durumunun zorunlu alanı '{n}' yazılabilir bir alan olmalı")
            for n in s.stamp:
                f = fields.get(n)
                if f is None or not f.read_only or f.type not in ("glide_date_time", "string"):
                    errs.append(f"{at}: '{s.label_tr}' durumunun damgası '{n}' salt okunur zaman ya da metin alanı olmalı")
        table = model.transitions(c.name) or ()
        if states:
            first = model.initial_state(c.name)
            if states[first].sla in ("stop", "cancel"):
                errs.append(f"{at}: ilk durum ('{states[first].label_tr}') iş süresini tamamlayamaz ya da iptal edemez")
            # Açık durumdan çıkış yoksa o durumdaki kayıt mahsur kalır (E1.4b; geçiş tanımı yoksa durumlar serbest)
            for s in states.values():
                if model.transitions(c.name) is not None and not s.inactive and not any(s.value in t.sources for t in table):
                    errs.append(f"{at}: açık '{s.label_tr}' durumundan hiçbir geçiş yok; bu durumdaki kayıtlar mahsur kalır")
        for s in states.values():
            if s.approval is None:
                continue
            if s.inactive:
                errs.append(f"{at}: kapalı '{s.label_tr}' durumunda onay istenemez")
            for n in s.approval.review:
                f = fields.get(n)
                if f is None or f.journal or n in ("state", "approval"):
                    errs.append(f"{at}: '{s.label_tr}' onayında incelenen alan '{n}' kaydın alanı olmalı (günlük, durum ve "
                                "onay alanı olamaz)")
            if not any(s.value in t.sources and t.approval for t in table):
                errs.append(f"{at}: '{s.label_tr}' durumunda onay isteniyor ama buradan onaylı (approval) geçiş yok")
            if s.approval.on_reject not in states or not any(
                    s.value in t.sources and s.approval.on_reject in t.targets and not t.approval for t in table):
                errs.append(f"{at}: '{s.label_tr}' reddedilince dönülecek durum ({s.approval.on_reject}) buradan izinli "
                            "bir geçiş olmalı")
        for t in table:
            for v in (*t.sources, *t.targets):
                if v not in states:
                    errs.append(f"{at}: geçişte tanımsız durum {v}")
            if any(v in states and states[v].inactive for v in t.sources) and not t.reopen:
                errs.append(f"{at}: kapalı durumdan geçiş yalnız yeniden açma (reopen) olabilir")
            if t.reopen and any(v in states and states[v].inactive for v in t.targets):
                errs.append(f"{at}: yeniden açma açık bir duruma gitmeli")
            for k, vals in t.when.items():
                f = fields.get(k)
                if f is None or not f.choice:
                    errs.append(f"{at}: geçiş koşulu '{k}' seçim listeli bir alan olmalı")
                elif any(not model._allowed(c.name, k, v) for v in vals):
                    errs.append(f"{at}: geçiş koşulunda '{k}' için izin verilmeyen değer")
        if c.abstract:
            continue
        seen: list[str] = []
        for sec in model.form(c.name):
            for n in sec.fields:
                f = fields.get(n)
                if f is None:
                    errs.append(f"{at}: formdaki '{n}' alanı bu sınıfta yok")
                elif f.journal:
                    errs.append(f"{at}: formda günlük alanı olmaz ('{n}'; iş notu ayrı eklenir)")
                seen.append(n)
        for n in _dupes(seen):
            errs.append(f"{at}: '{n}' alanı formda iki kez")
        need = {f.name for f in fields.values() if f.mandatory and not f.read_only}
        need |= {n for s in states.values() for n in s.requires}
        for n in sorted(need - set(seen)):
            errs.append(f"{at}: zorunlu '{n}' alanı formda olmalı (yoksa ekrandan doldurulamaz)")
    return errs


def validate_task_model(doc: Mapping[str, Any] | None) -> list[str]:
    if not doc:
        return []
    errs: list[str] = []
    w = "task_model.yaml"
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"{w}: bilinmeyen anahtar {sorted(extra)}")
    digits = doc.get("number_digits", 7)
    if not isinstance(digits, int) or isinstance(digits, bool) or not 5 <= digits <= 10:
        errs.append(f"{w}: number_digits 5–10 arasında olmalı")
    classes = [c for c in doc.get("classes") or [] if isinstance(c, Mapping)]
    names = [str(c.get("name")) for c in classes]
    for n in _dupes(names):
        errs.append(f"{w}: '{n}' sınıfı iki kez tanımlı")
    for p in _dupes(str(c.get("prefix")) for c in classes):
        errs.append(f"{w}: '{p}' öneki iki sınıfta kullanılıyor")
    roots = [c for c in classes if c.get("extends") is None]
    if [str(r.get("name")) for r in roots] != ["task"]:
        errs.append(f"{w}: tek kök sınıf 'task' olmalı")
    for c in classes:
        at = f"{w}: {c.get('name')}"
        if not _NAME.match(str(c.get("name"))):
            errs.append(f"{at}: sınıf adı küçük harf, rakam ve alt çizgi olmalı")
        if c.get("extends") is not None and c.get("extends") not in names:
            errs.append(f"{at}: üst sınıf '{c.get('extends')}' tanımlı değil")
        if not _PREFIX.match(str(c.get("prefix") or "")):
            errs.append(f"{at}: önek 2–8 büyük harf olmalı (ör. INC)")
        own = [str(f.get("name")) for f in c.get("fields") or [] if isinstance(f, Mapping)]
        for n in _dupes(own):
            errs.append(f"{at}: '{n}' alanı iki kez tanımlı")
        for f in c.get("fields") or []:
            fa = f"{at}.{f.get('name')}"
            if not _NAME.match(str(f.get("name"))):
                errs.append(f"{fa}: alan adı küçük harf, rakam ve alt çizgi olmalı")
            if f.get("type") not in TYPES:
                errs.append(f"{fa}: tip {sorted(TYPES)} değerlerinden biri olmalı")
            if f.get("type") == "reference" and f.get("reference") not in REFERENCE_TARGETS:
                errs.append(f"{fa}: başvurulan tablo {sorted(REFERENCE_TARGETS)} içinden olmalı")
            if f.get("storage") == "column" and c.get("name") != "task":
                errs.append(f"{fa}: yalnız taban sınıfın alanları sütun olabilir (sınıf alanı JSONB'de)")
            if f.get("journal") and f.get("type") != "journal":
                errs.append(f"{fa}: günlük alanının tipi journal olmalı")
        states = c.get("states") or []
        if states:
            vals = [s.get("value") for s in states if isinstance(s, Mapping)]
            if any(not isinstance(v, int) or isinstance(v, bool) for v in vals):
                errs.append(f"{at}: durum değerleri tam sayı olmalı")
            if _dupes(str(v) for v in vals):
                errs.append(f"{at}: durum değeri iki kez tanımlı")
            if not any(s.get("inactive") for s in states if isinstance(s, Mapping)):
                errs.append(f"{at}: en az bir kapalı (inactive) durum olmalı")
            if all(s.get("inactive") for s in states if isinstance(s, Mapping)):
                errs.append(f"{at}: en az bir açık durum olmalı")
    if not errs:
        model = load_task_model(doc)
        for c in model.classes.values():
            if not model.states(c.name):
                errs.append(f"{w}: {c.name}: durum değerleri yok (kendisinde ya da üst sınıfta)")
            for f in model.fields(c.name).values():
                if f.choice and f.name != "state" and not model.choice_values(c.name, f.name):
                    errs.append(f"{w}: {c.name}.{f.name}: seçim listesi (choices) yok")
        for ch in doc.get("choices") or []:
            if ch.get("table") not in names:
                errs.append(f"{w}: seçim listesi tanımsız tabloya ait: {ch.get('table')}")
        errs += _validate_process(doc, model, w)
        for i in (1, 2, 3):
            for u in (1, 2, 3):
                if model.priority_matrix.get((i, u)) not in (1, 2, 3, 4, 5):
                    errs.append(f"{w}: priority_matrix '{i}-{u}' 1–5 olmalı")
    return errs
