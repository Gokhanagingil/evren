"""Süreç tanımı (E1.4b, F4-06, ADR-0081): panelde görünüm ve açık kayıtlara etki provası.

* ``definition``: sınıfın yürürlükteki süreci — durumlar (açık kayıt sayısı, duruma girerken zorunlu alanlar, iş süresi
  etkisi), geçişler (elle geçilebilen ve özel: onayla, yeniden açma, türe göre), form, alan adayları; değişiklik içeriği
  için ham değer (``raw``) ve hangi bölümün sınıfa özgü, hangisinin kalıtılan olduğu.
* ``dry_run``: ``set_process`` işlemlerinin açık kayıtlara etkisi — geçişi kalkan, yeni zorunlu alanı boş olan, iş süresi
  etkisi değişen, formdan çıkan alanda değeri olan, artık girilemeyen durumda bekleyen kayıtlar (sayı ve örnek numara).
  Yazmaz. Kayıtlar silinmez ve durumları değişmez; etki kaydın bir sonraki güncellemesinde görülür.
"""
from __future__ import annotations

import re
from typing import Any

from psycopg import sql

from evren_core.changeset import PROCESS_OPERATIONS, Change
from evren_core.process_edit import SECTIONS, process_inverse
from evren_core.task_model import SLA_ROLE_TR, TaskModel

#: Bu kadar açık kayıt etkilenirse prova "yüksek etki" der; onaylayan gerekçe yazar (değişiklik seti akışı)
PROCESS_HIGH = 25
_COL = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_SLA_EFFECT = {None: "saat işler", "pause": "saat durur", "stop": "süre tamamlanır", "cancel": "süre iptal olur"}


def _targets(model: TaskModel, cls: str, state: int) -> set[int]:
    return {x for t in model.transitions(cls) or () if state in t.sources for x in t.targets}


def _incoming(model: TaskModel, cls: str, state: int) -> bool:
    return any(state in t.targets for t in model.transitions(cls) or ())


def definition(md: Any, cls: str, open_by_state: dict[int, int]) -> dict[str, Any]:
    tasks = md.tasks
    fields = tasks.fields(cls)
    states = tasks.states(cls)
    labels = {s.value: s.label_tr for s in states}
    first = tasks.initial_state(cls) if states else None
    required_by: dict[str, list[str]] = {}
    for s in states:
        for n in s.requires:
            required_by.setdefault(n, []).append(s.label_tr)
    in_form = {n for sec in tasks.form(cls) for n in sec.fields}
    rows = []
    for s in states:
        plain = sorted({x for t in tasks.transitions(cls) or () if s.value in t.sources and not (t.approval or t.reopen
                                                                                                   or t.when)
                        for x in t.targets}, key=[st.value for st in states].index)
        special = []
        for t in tasks.transitions(cls) or ():
            if s.value not in t.sources or not (t.approval or t.reopen or t.when):
                continue
            kind = "approval" if t.approval else "reopen" if t.reopen else "when"
            cond = "; ".join(f"{fields[k].label_tr if k in fields else k}: "
                             + ", ".join(tasks.choice_label(cls, k, v) or v for v in vals) for k, vals in t.when.items())
            text = {"approval": "onaylar tamamlanınca", "reopen": "yeniden açma", "when": cond}[kind]
            special.append({"kind": kind, "text": text, "targets": [{"value": x, "label": labels.get(x, str(x))}
                                                                     for x in t.targets]})
        rows.append({"value": s.value, "label": s.label_tr, "inactive": s.inactive, "initial": s.value == first,
                     "approval": s.approval is not None, "open": open_by_state.get(s.value, 0),
                     "requires": [{"name": n, "label": fields[n].label_tr if n in fields else n} for n in s.requires],
                     "sla": s.sla, "sla_label": _SLA_EFFECT[s.sla],
                     "plain": [{"value": x, "label": labels.get(x, str(x))} for x in plain], "special": special,
                     "reachable": s.value == first or _incoming(tasks, cls, s.value)})
    form = [{"title": sec.title, "fields": [{"name": n, "label": fields[n].label_tr if n in fields else n,
                                             "mandatory": bool(fields.get(n) and fields[n].mandatory),
                                             "read_only": bool(fields.get(n) and fields[n].read_only),
                                             "required_by": required_by.get(n, [])} for n in sec.fields]}
            for sec in tasks.form(cls)]
    candidates = [{"name": f.name, "label": f.label_tr, "writable": not (f.read_only or f.journal),
                   "in_form": f.name in in_form, "mandatory": f.mandatory}
                  for f in sorted(fields.values(), key=lambda x: x.label_tr.casefold()) if not f.journal]
    owner = {sec: tasks.owner(cls, sec) for sec in SECTIONS}
    raw = {}
    for sec in SECTIONS:
        if owner[sec] is None:
            raw[sec] = []
            continue
        # Kalıtılan bölüm: sahibinin değeri (sınıfa yazılınca sınıfa özgü olur)
        raw[sec] = process_inverse(md, owner[sec], sec).get("value", [])
    k = tasks.classes[cls]
    return {"class": cls, "label": k.label_tr, "prefix": k.prefix, "open": sum(open_by_state.values()),
            "states": rows, "form": form, "fields": candidates, "raw": raw,
            "own": {sec: owner[sec] == cls for sec in SECTIONS},
            "inherits": {sec: (tasks.classes[owner[sec]].label_tr if owner[sec] and owner[sec] != cls else None)
                         for sec in SECTIONS},
            "sections": dict(SECTIONS), "sla_roles": {k2: v for k2, v in SLA_ROLE_TR.items()}}


def open_by_state(cur: Any, cls: str) -> dict[int, int]:
    cur.execute("SELECT state, count(*) FROM itsm.task WHERE sys_class_name = %s AND active GROUP BY state", (cls,))
    return {int(s): int(n) for s, n in cur.fetchall() if s is not None}


def _samples(cur: Any, cls: str, state: int, extra: sql.Composable | None = None, params: tuple[Any, ...] = ()) -> tuple[int, list[str]]:
    q = sql.SQL("SELECT count(*), (array_agg(number ORDER BY opened_at))[1:3] FROM itsm.task "
                "WHERE sys_class_name = %s AND active AND state = %s")
    if extra is not None:
        q = q + sql.SQL(" AND ") + extra
    cur.execute(q, (cls, state, *params))
    n, sample = cur.fetchone()
    return int(n or 0), list(sample or [])


def _empty(model: TaskModel, cls: str, name: str) -> tuple[sql.Composable, tuple[Any, ...]]:
    f = model.fields(cls).get(name)
    if f is not None and f.column and _COL.match(name):
        return sql.SQL("({c} IS NULL OR {c}::text = '')").format(c=sql.Identifier(name)), ()
    return sql.SQL("coalesce(class_attributes->>%s, '') = ''"), (name,)


def _has_value(model: TaskModel, cls: str, name: str) -> tuple[sql.Composable, tuple[Any, ...]]:
    f = model.fields(cls).get(name)
    if f is not None and f.column and _COL.match(name):
        return sql.SQL("({c} IS NOT NULL AND {c}::text <> '')").format(c=sql.Identifier(name)), ()
    return sql.SQL("coalesce(class_attributes->>%s, '') <> ''"), (name,)


def dry_run(cur: Any, before: Any, after: Any, changes: list[Change]) -> dict[str, Any]:
    """Süreç işlemlerinin açık kayıtlara etkisi (yazmaz)."""
    classes = sorted({c.table for c in changes if c.op in PROCESS_OPERATIONS})
    out: list[dict[str, Any]] = []
    notes: list[str] = []
    affected = 0
    for cls in classes:
        old, new = before.tasks, after.tasks
        label = new.classes[cls].label_tr
        open_ = open_by_state(cur, cls)
        states = {s.value: s for s in new.states(cls)}
        olds = {s.value: s for s in old.states(cls)}
        fields = new.fields(cls)
        item: dict[str, Any] = {"class": cls, "label": label, "open": sum(open_.values()), "transitions": [],
                                "requires": [], "sla": [], "form_removed": [], "form_added": [], "unreachable": []}
        for v, s in states.items():
            n_open = open_.get(v, 0)
            lost = _targets(old, cls, v) - _targets(new, cls, v)
            gained = _targets(new, cls, v) - _targets(old, cls, v)
            if lost or gained:
                n, sample = _samples(cur, cls, v) if lost and n_open else (n_open, [])
                item["transitions"].append({"state": s.label_tr, "lost": [states[x].label_tr for x in sorted(lost) if x in states],
                                            "gained": [states[x].label_tr for x in sorted(gained) if x in states],
                                            "open": n_open, "samples": sample if lost else []})
                lost_t = ", ".join(f"'{states[x].label_tr}'" for x in sorted(lost) if x in states)
                gained_t = ", ".join(f"'{states[x].label_tr}'" for x in sorted(gained) if x in states)
                if lost:
                    affected += n_open
                    notes.append(f"{label}: '{s.label_tr}' durumundan artık {lost_t} durumuna geçilemez"
                                 + (f"; bu durumda {n_open} açık kayıt var." if n_open else " (bu durumda açık kayıt yok)."))
                if gained:
                    notes.append(f"{label}: '{s.label_tr}' durumundan {gained_t} durumuna geçilebilir (yeni).")
            added = [n for n in s.requires if n not in (olds[v].requires if v in olds else ())]
            for name in added:
                cond, params = _empty(new, cls, name)
                n, sample = _samples(cur, cls, v, cond, params) if n_open else (0, [])
                flabel = fields[name].label_tr if name in fields else name
                item["requires"].append({"state": s.label_tr, "field": flabel, "missing": n, "samples": sample})
                affected += n
                notes.append(f"{label}: '{s.label_tr}' durumunda '{flabel}' zorunlu olur"
                             + (f"; bu durumdaki {n} açık kayıtta boş, bir sonraki güncellemede doldurulmalı." if n
                                else " (bu durumda alanı boş açık kayıt yok)."))
            removed_req = [n for n in (olds[v].requires if v in olds else ()) if n not in s.requires]
            for name in removed_req:
                flabel = fields[name].label_tr if name in fields else name
                item["requires"].append({"state": s.label_tr, "field": flabel, "removed": True, "missing": 0, "samples": []})
                notes.append(f"{label}: '{s.label_tr}' durumunda '{flabel}' artık zorunlu değil.")
            if v in olds and olds[v].sla != s.sla:
                n = 0
                sample: list[str] = []
                if n_open:
                    n, sample = _samples(cur, cls, v, sql.SQL(
                        "EXISTS (SELECT 1 FROM itsm.task_sla x WHERE x.task = itsm.task.sys_id "
                        "AND x.stage IN ('in_progress', 'paused'))"))
                item["sla"].append({"state": s.label_tr, "from": _SLA_EFFECT[olds[v].sla], "to": _SLA_EFFECT[s.sla],
                                    "running": n, "samples": sample})
                affected += n
                notes.append(f"{label}: '{s.label_tr}' durumunda iş süresi: {_SLA_EFFECT[olds[v].sla]} → "
                             f"{_SLA_EFFECT[s.sla]}"
                             + (f"; bu durumda süresi olan {n} açık kayıtta bir sonraki güncellemede uygulanır." if n
                                else " (bu durumda süresi olan açık kayıt yok)."))
            first = new.initial_state(cls)
            if v != first and not _incoming(new, cls, v) and _incoming(old, cls, v):
                item["unreachable"].append({"state": s.label_tr, "open": n_open})
                notes.append(f"{label}: '{s.label_tr}' durumuna artık hiçbir geçiş yok; yeni kayıt bu duruma giremez"
                             + (f" (bugün orada {n_open} açık kayıt var, çıkabilirler)." if n_open else "."))
        old_form = [n for sec in old.form(cls) for n in sec.fields]
        new_form = [n for sec in new.form(cls) for n in sec.fields]
        for name in old_form:
            if name in new_form:
                continue
            cond, params = _has_value(new, cls, name)
            cur.execute(sql.SQL("SELECT count(*) FROM itsm.task WHERE sys_class_name = %s AND active AND ") + cond,
                        (cls, *params))
            n = int(cur.fetchone()[0] or 0)
            flabel = fields[name].label_tr if name in fields else name
            item["form_removed"].append({"field": flabel, "with_value": n})
            notes.append(f"{label}: '{flabel}' formdan çıkar" + (f"; {n} açık kayıtta değeri var, değer kalır ama "
                                                                 "ekranda görünmez." if n else "."))
        item["form_added"] = [fields[n].label_tr if n in fields else n for n in new_form if n not in old_form]
        if item["form_added"]:
            notes.append(f"{label}: forma eklenen alanlar: {', '.join(item['form_added'])}.")
        if not any(item[k] for k in ("transitions", "requires", "sla", "form_removed", "form_added", "unreachable")):
            moved = [sec["title"] for sec in ({"title": s2.title} for s2 in new.form(cls))]
            notes.append(f"{label}: açık kayıtlar etkilenmez (yalnız düzen ya da başlık değişir: {', '.join(moved)}).")
        out.append(item)
    notes.append("Kayıtlar silinmez ve durumları değişmez. Yayınlanınca değişiklik dosyası oluşur; değişiklik dağıtımla "
                 "yürürlüğe girer ve her kaydın bir sonraki güncellemesinde uygulanır.")
    return {"classes": out, "notes": notes, "affected": affected, "high": affected >= PROCESS_HIGH}
