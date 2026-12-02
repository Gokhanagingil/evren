"""Süreç kayıtlarında onay (E1.3, F4-06, ADR-0079): ServiceNow ``sysapproval_approver`` deseni.

Bir kayıt onay isteyen duruma girince (metadata: durumun ``approval`` tanımı) kimin onaylayacağı kurum politikasından
çıkar (değişiklikte risk düzeyine göre; Z1.3). Her onaylayan grup için bir onay satırı açılır; grubun herhangi bir üyesi
karar verir. Grup tanımlı değilse satır Onaylayıcı rolündeki herhangi birine açıktır.

Kurallar (saf, veritabanısız):

* bütün satırlar onaylanınca kayıt onaylanır; bir ret kaydı reddeder ve bekleyen öbür satırlar "artık gerekmiyor" olur;
* dört göz: kaydı açan, onaya gönderen ve kayda atanan kişi onaylayamaz;
* grup satırında karar veren o grubun üyesi olmalı (ServiceNow üyeliği ya da Entra grubu eşlemesi);
* ret gerekçesi zorunludur; karara bağlanmış satır değişmez (veritabanı tetikleyicisi de durdurur).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

__all__ = ["DECISIONS", "MIN_REJECT_REASON", "STATE_TR", "Line", "Overall", "actor_block", "decide", "overall"]

#: Onay satırı durumları (ServiceNow'daki değerler; kurum örneğinden doğrulanmalı)
STATE_TR = {"requested": "Bekliyor", "approved": "Onaylandı", "rejected": "Reddedildi",
            "not_required": "Artık gerekmiyor", "cancelled": "İptal edildi"}
DECISIONS = {"approve": "approved", "reject": "rejected"}
MIN_REJECT_REASON = 10


@dataclass(frozen=True)
class Line:
    sys_id: str
    group: str | None
    state: str
    requested_by: str | None = None


@dataclass(frozen=True)
class Overall:
    """Kaydın onay durumu: ``requested`` | ``approved`` | ``rejected``; ``closed``: bekleyen satır kalmadı."""
    state: str
    pending: int


def overall(lines: Iterable[Line]) -> Overall:
    current = list(lines)
    if any(x.state == "rejected" for x in current):
        return Overall("rejected", 0)
    pending = sum(1 for x in current if x.state == "requested")
    if current and pending == 0 and all(x.state in ("approved", "not_required") for x in current):
        return Overall("approved", 0)
    return Overall("requested", pending)


def decide(lines: Sequence[Line], line_id: str, decision: str) -> tuple[dict[str, str], Overall]:
    """Karar sonrası satır durumları (değişenler) ve kaydın onay durumu. Ret, bekleyen öbür satırları "artık gerekmiyor"
    yapar (ServiceNow'daki gibi)."""
    target = DECISIONS[decision]
    line = next((x for x in lines if x.sys_id == line_id), None)
    if line is None or line.state != "requested":
        raise ValueError("onay satırı bekliyor durumunda değil")
    changes = {line_id: target}
    if target == "rejected":
        changes.update({x.sys_id: "not_required" for x in lines if x.sys_id != line_id and x.state == "requested"})
    after = [Line(x.sys_id, x.group, changes.get(x.sys_id, x.state), x.requested_by) for x in lines]
    return changes, overall(after)


def actor_block(line: Line, *, actor: str, actor_user: str | None, actor_groups: Iterable[str],
                record: Mapping[str, str | None]) -> str | None:
    """Kişi bu satırda karar veremiyorsa nedeni (Türkçe); verebiliyorsa None. ``record``: opened_by, assigned_to
    (sys_user sys_id). ``actor``: denetim kimliği; ``actor_user``: kişinin sys_user kaydı (yoksa None)."""
    if line.state != "requested":
        return "bu onay karara bağlanmış"
    if actor == record.get("opened_by"):
        return "kaydı açan kişi onaylayamaz (dört göz)"
    if line.requested_by and actor == line.requested_by:
        return "onaya gönderen kişi onaylayamaz (dört göz)"
    if actor_user and actor_user == record.get("assigned_to"):
        return "kayda atanan kişi onaylayamaz (dört göz)"
    if line.group is not None:
        if actor_user is None and line.group not in set(actor_groups):
            return "Evren kişi kaydınız yok; grup üyeliğiniz bilinmiyor"
        if line.group not in set(actor_groups):
            return "onaylayan grubun üyesi değilsiniz"
    return None
