"""Süreç kaydının değişiklik geçmişi (E1.5, F4-04, ADR-0082): ``itsm.sys_audit`` satırlarından okunur geçmiş.

ServiceNow'da alan geçmişi ``sys_audit``'te tutulur, ekranda "history set" olarak okunur. Evren'de satırları veritabanı
tetikleyicileri yazar (kayıt, onay satırı, iş süresi, etkilenen CI, günlük); bu modül okuma anında geçmişi kurar:

* **Değişiklik:** aynı işlemde (aynı an, aynı kişi) yazılan satırlar tek değişikliktir: kayıt açma, güncelleme, durum
  geçişi, onay kararı (onay satırı ile kaydın onay alanı ve ilerleyen durumu birlikte), iş süresi olayı.
* **Satır:** alanın Türkçe adı, önceki ve sonraki değer; seçim ve durum değerleri adıyla, başvurular (kişi, grup, CI,
  kayıt) adıyla. Görülemeyen CI'ın adı gizli kalır (kayıt ayrıntısıyla aynı ölçüt).
* **Not:** günlük metni geçmişte tekrarlanmaz; satırda özeti vardır. Bugünkü metnin özeti tutmazsa satır
  "uyuşmuyor" der (günlük sonradan değiştirilmiş).
* **Onaydan sonra değişenler:** kayıt onaylıysa, onaydan sonra onaylananın içeriğinde (süreç modelinde onay durumunun
  ``review`` alanları) değişen alanlar ve eklenen etkilenen CI'lar. Yeniden onay kuralı ayrı adımdır (ADR-0082).

Saf modüldür: satırları ve adları çağıran getirir.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .approval import STATE_TR as APPROVAL_LINE_TR
from .sla import STAGE_TR
from .task_model import TaskModel

__all__ = ["JOURNAL_TR", "REASON_TR", "AuditRow", "Lookup", "after_approval", "digest", "history"]

JOURNAL_TR = {"work_notes": "İş notu", "comments": "Yorum"}
REASON_TR = {"create": "Kayıt açıldı", "update": "Güncellendi", "approval": "Onay", "sla": "İş süresi",
             "ci": "Etkilenen CI", "journal": "Not eklendi"}
_KIND_ORDER = {"field": 0, "ci": 1, "approval": 2, "sla": 3, "journal": 4}


@dataclass(frozen=True)
class AuditRow:
    id: int
    at: datetime
    table: str          # değişen satırın tablosu: kaydın sınıfı, sysapproval_approver, task_sla, task_ci, sys_journal_field
    key: str            # değişen satırın sys_id'si (documentkey)
    field: str
    old: str | None
    new: str | None
    user: str
    reason: str
    checkpoint: int = 0
    digest: str | None = None


@dataclass(frozen=True)
class Lookup:
    """Okuma anında çözülen adlar (çağıran getirir)."""
    names: Mapping[str, str] = field(default_factory=dict)        # başvuru sys_id → ad (görülemeyen CI gizli)
    approvals: Mapping[str, str] = field(default_factory=dict)    # onay satırı → grup adı
    slas: Mapping[str, str] = field(default_factory=dict)         # iş süresi satırı → tanım adı
    journal: Mapping[str, str] = field(default_factory=dict)      # günlük kaydı → bugünkü metnin özeti


def digest(text: str) -> str:
    """Günlük metninin özeti (veritabanı tetikleyicisiyle aynı: UTF-8 SHA-256)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _kind(row: AuditRow) -> str:
    return {"sysapproval_approver": "approval", "task_sla": "sla", "task_ci": "ci",
            "sys_journal_field": "journal"}.get(row.table, "field")


def _field_value(model: TaskModel, cls: str, name: str, value: str | None, lk: Lookup) -> str | None:
    if value is None:
        return None
    f = model.fields(cls).get(name)
    if name == "state":
        try:
            return model.choice_label(cls, "state", int(value)) or value
        except ValueError:
            return value
    if f is None:
        return value
    if f.choice:
        return model.choice_label(cls, name, value) or value
    if f.type == "reference":
        return lk.names.get(value) or "bilinmeyen kayıt"
    if f.type == "boolean":
        return "Evet" if value == "true" else "Hayır"
    return value


def _line(model: TaskModel, cls: str, row: AuditRow, lk: Lookup) -> dict[str, Any]:
    kind = _kind(row)
    out: dict[str, Any] = {"id": row.id, "kind": kind, "field": row.field, "old": row.old, "new": row.new,
                           "type": "text"}
    if kind == "field":
        f = model.fields(cls).get(row.field)
        out["label"] = f.label_tr if f else row.field
        out["type"] = ("datetime" if f is not None and f.type == "glide_date_time"
                       else "multiline" if f is not None and f.multiline else "text")
        out["old_display"] = _field_value(model, cls, row.field, row.old, lk)
        out["new_display"] = _field_value(model, cls, row.field, row.new, lk)
    elif kind == "approval":
        group = lk.approvals.get(row.key) or "Onaylayıcı rolü"
        out["label"] = f"Onay ({group})"
        out["old_display"] = APPROVAL_LINE_TR.get(row.old or "", row.old)
        out["new_display"] = APPROVAL_LINE_TR.get(row.new or "", row.new)
    elif kind == "sla":
        name = lk.slas.get(row.key) or "iş süresi"
        out["label"] = f"İş süresi: {name}"
        if row.field == "stage":
            out["old_display"] = STAGE_TR.get(row.old or "", row.old)
            out["new_display"] = STAGE_TR.get(row.new or "", row.new)
        elif row.field == "warned_at":
            out["old_display"], out["new_display"] = None, "Uyarı eşiği geçildi"
        else:
            out["old_display"], out["new_display"] = None, "Hedef aşıldı"
    elif kind == "ci":
        out["label"] = "Etkilenen CI"
        out["old_display"] = lk.names.get(row.old or "") if row.old else None
        out["new_display"] = lk.names.get(row.new or "") if row.new else None
        if row.old and not out["old_display"]:
            out["old_display"] = "bilinmeyen CI"
        if row.new and not out["new_display"]:
            out["new_display"] = "bilinmeyen CI"
    else:
        out["label"] = JOURNAL_TR.get(row.field, row.field)
        out["old_display"], out["new_display"] = None, "eklendi"
        now = lk.journal.get(row.key)
        out["integrity"] = ("bulunamadı" if now is None else "uyuşuyor" if now == row.digest else "uyuşmuyor")
    return out


def _title(model: TaskModel, cls: str, rows: Sequence[AuditRow], lines: Sequence[Mapping[str, Any]]) -> str:
    reasons = {r.reason for r in rows}
    if "create" in reasons:
        return REASON_TR["create"]
    state = next((ln for ln in lines if ln["kind"] == "field" and ln["field"] == "state"), None)
    decided = [ln for ln in lines if ln["kind"] == "approval" and ln["new"] in ("approved", "rejected")]
    if decided:
        return f"Onay kararı: {decided[0]['new_display'].lower()}"
    if state is not None:
        return f"Durum: {state['old_display'] or '—'} → {state['new_display'] or '—'}"
    if any(ln["kind"] == "approval" and ln["new"] == "requested" for ln in lines):
        return "Onay istendi"
    if reasons == {"approval"}:
        return REASON_TR["approval"]
    if reasons <= {"sla"}:
        return "İş süresi"
    if reasons <= {"journal"}:
        return REASON_TR["journal"]
    return REASON_TR["update"]


def history(model: TaskModel, cls: str, rows: Sequence[AuditRow], lk: Lookup) -> list[dict[str, Any]]:
    """Değişiklikler (yeniden eskiye). Aynı an ve aynı kişinin satırları tek değişikliktir."""
    ordered = sorted(rows, key=lambda r: r.id, reverse=True)
    groups: list[list[AuditRow]] = []
    for r in ordered:
        if groups and groups[-1][0].at == r.at and groups[-1][0].user == r.user:
            groups[-1].append(r)
        else:
            groups.append([r])
    fields = list(model.fields(cls))
    pos = {n: i for i, n in enumerate(fields)}
    out = []
    for g in groups:
        lines = [_line(model, cls, r, lk) for r in g]
        lines.sort(key=lambda ln: (_KIND_ORDER[ln["kind"]], pos.get(ln["field"], len(pos)), ln["id"]))
        if any(r.reason == "create" for r in g):     # açılışta sistem alanı (etkin) gösterilmez
            lines = [ln for ln in lines if ln["field"] != "active" or ln["kind"] != "field"]
        out.append({"at": g[0].at.isoformat(), "user": g[0].user, "checkpoint": max(r.checkpoint for r in g),
                    "title": _title(model, cls, g, lines), "lines": lines})
    return out


def after_approval(model: TaskModel, cls: str, rows: Sequence[AuditRow], current_approval: Any) -> list[dict[str, Any]]:
    """Onaydan sonra onaylananın içeriğinde değişenler (alan başına son değişiklik; süreç modelindeki sırayla,
    etkilenen CI en sonda).

    Kayıt bugün onaylı değilse (istendi, reddedildi, gerekmiyor) boş döner: ya yeni tur sürüyor ya da onaylayan yok."""
    if current_approval != "approved":
        return []
    review = set(model.approval_review(cls))
    ordered = sorted(rows, key=lambda r: r.id)
    start = None
    for i, r in enumerate(ordered):
        if r.table == cls and r.field == "approval" and r.new == "approved":
            start = i
    if start is None:
        return []
    labels = model.fields(cls)
    changed: dict[str, dict[str, Any]] = {}
    for r in ordered[start + 1:]:
        if r.table == cls and r.field in review:
            f = labels.get(r.field)
            changed[r.field] = {"field": r.field, "label": f.label_tr if f else r.field, "at": r.at.isoformat(),
                                "by": r.user}
        elif r.table == "task_ci" and r.new is not None:
            changed["task_ci"] = {"field": "task_ci", "label": "Etkilenen CI eklendi", "at": r.at.isoformat(),
                                  "by": r.user}
    order = {n: i for i, n in enumerate(model.approval_review(cls))}
    return sorted(changed.values(), key=lambda c: order.get(c["field"], len(order)))
