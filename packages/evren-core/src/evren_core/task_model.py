"""Süreç kayıtlarının veri modeli (E1.1, F4-02, ADR-0077): ServiceNow task deseni, metadata'dan.

``metadata/task_model.yaml``: task soyağacı (task → incident, problem, change_request, sc_request, sc_req_item, sc_task),
alanlar (taban alanlar ``itsm.task`` sütunu, sınıf alanları ``class_attributes``), sınıfa göre durum değerleri (etkin
olmayanlar işaretli), seçim listeleri, numara önekleri ve öncelik tablosu (etki × aciliyet).

Bu modül saftır: dosyayı doğrular, alanları kalıtımla çözer, gelen değerleri tipe ve seçime göre denetler, numara ve
önceliği hesaplar. Yazma API'si ve görünüm bu modülü kullanır; alan adları kullanıcıdan gelse de yalnız modelden çözülür.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

__all__ = ["REFERENCE_TARGETS", "TaskClass", "TaskField", "TaskModel", "TaskModelError", "load_task_model",
           "validate_task_model"]

TYPES = {"string", "integer", "boolean", "glide_date_time", "reference", "journal"}
#: Başvuru alanlarının gösterebileceği tablolar (Evren'de karşılığı olan)
REFERENCE_TARGETS = {"sys_user", "sys_user_group", "cmdb_ci", "cmdb_ci_service", "task", "incident", "problem",
                     "change_request", "sc_request", "sc_req_item"}
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,79}$")
_PREFIX = re.compile(r"^[A-Z]{2,8}$")
_SYSID = re.compile(r"^[0-9a-f]{32}$")
_KEYS = {"version", "number_digits", "priority_matrix", "classes", "choices"}


class TaskModelError(ValueError):
    """Gelen değerlerin modele uymaması (alan, tip, seçim)."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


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
class State:
    value: int
    label: str
    label_tr: str
    inactive: bool = False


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

    def is_active(self, cls: str, value: Any) -> bool:
        s = self.state(cls, value)
        return s is None or not s.inactive

    def choice_values(self, cls: str, element: str) -> tuple[tuple[str, str], ...]:
        """Seçim değerleri: zincirde ilk tanımlayan tablonunki (ServiceNow'daki sys_choice kalıtımı)."""
        for c in self.chain(cls):
            if (c, element) in self.choices:
                return self.choices[(c, element)]
        return ()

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
                        bool(s.get("inactive"))) for s in c.get("states") or []))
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
        for i in (1, 2, 3):
            for u in (1, 2, 3):
                if model.priority_matrix.get((i, u)) not in (1, 2, 3, 4, 5):
                    errs.append(f"{w}: priority_matrix '{i}-{u}' 1–5 olmalı")
    return errs
