"""Onay kuralları (E1.3, ADR-0079): kaydın onay durumu, karar sonrası satırlar, dört göz ve grup üyeliği."""
from __future__ import annotations

import pytest

from evren_core.approval import Line, actor_block, decide, overall


def _lines(*states, groups=("g1", "g2", None)):
    return [Line(f"l{i}", groups[i % len(groups)], st, "gonderen") for i, st in enumerate(states)]


def test_overall_needs_every_line_and_one_rejection_rejects():
    assert overall(_lines("requested", "requested")).state == "requested"
    assert overall(_lines("approved", "requested")) .pending == 1
    assert overall(_lines("approved", "approved")).state == "approved"
    assert overall(_lines("approved", "rejected", "not_required")).state == "rejected"
    assert overall([]).state == "requested"  # satırsız kayıt onaylı sayılmaz


def test_decide_rejection_closes_other_pending_lines():
    lines = _lines("requested", "requested", "approved")
    changes, res = decide(lines, "l0", "approve")
    assert changes == {"l0": "approved"} and res.state == "requested" and res.pending == 1
    changes, res = decide(lines, "l1", "reject")
    assert changes == {"l1": "rejected", "l0": "not_required"} and res.state == "rejected"
    changes, res = decide(_lines("approved", "requested"), "l1", "approve")
    assert res.state == "approved"
    with pytest.raises(ValueError):
        decide(_lines("approved", "requested"), "l0", "approve")
    with pytest.raises(ValueError):
        decide(lines, "yok", "approve")


@pytest.mark.parametrize(("line", "actor", "user", "groups", "fragment"), [
    (Line("l", "g1", "approved", "a"), "b", "u", ("g1",), "karara bağlanmış"),
    (Line("l", "g1", "requested", "a"), "acan", "u", ("g1",), "kaydı açan"),
    (Line("l", "g1", "requested", "gonderen"), "gonderen", "u", ("g1",), "onaya gönderen"),
    (Line("l", "g1", "requested", "a"), "b", "atanan", ("g1",), "kayda atanan"),
    (Line("l", "g1", "requested", "a"), "b", "u", ("g2",), "grubun üyesi değil"),
    (Line("l", "g1", "requested", "a"), "b", None, (), "kişi kaydınız yok"),
])
def test_actor_block_four_eyes_and_membership(line, actor, user, groups, fragment):
    block = actor_block(line, actor=actor, actor_user=user, actor_groups=groups,
                        record={"opened_by": "acan", "assigned_to": "atanan"})
    assert block is not None and fragment in block


def test_actor_allowed_by_membership_or_role_line():
    rec = {"opened_by": "acan", "assigned_to": "atanan"}
    assert actor_block(Line("l", "g1", "requested", "a"), actor="b", actor_user="u", actor_groups=("g1",), record=rec) is None
    # Entra grubu eşlemesiyle üyelik: kişi kaydı olmasa da grup bilinir
    assert actor_block(Line("l", "g1", "requested", "a"), actor="b", actor_user=None, actor_groups=("g1",), record=rec) is None
    # Grupsuz satır: rol yeter (rolü API denetler)
    assert actor_block(Line("l", None, "requested", "a"), actor="b", actor_user=None, actor_groups=(), record=rec) is None
