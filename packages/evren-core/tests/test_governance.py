"""Yönetişim görevleri çekirdeği (U8.4, ADR-0035): sorumlu seçimi, kanal ayarı doğrulaması, ServiceNow'a yalnızca
standart alanlar, durum yorumu, simülatörle uçtan uca kanal; veritabanı gerekmez."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from evren_core.connectors.http import HttpClient, HttpError
from evren_core.governance import (
    ALLOWED_SN_FIELDS,
    ChannelSettings,
    HandoverStats,
    Party,
    ServiceNowTaskChannel,
    ServiceNowTaskSimulator,
    TaskForChannel,
    channel_transition,
    handover_step,
    pick_assignee,
    transfer_readiness,
)

U1, U2, G1 = "1" * 32, "2" * 32, "3" * 32


@pytest.mark.parametrize(("owned", "managed", "group", "expected"), [
    (Party(U1), Party(U2), Party(G1), (U1, G1, "owned_by")),
    (Party(U1, active=False), Party(U2), Party(G1), (U2, G1, "managed_by")),
    (None, None, Party(G1), (None, G1, "support_group")),
    (Party(U1, active=False), None, Party(G1, active=False), (None, None, "unassigned")),
    (None, None, None, (None, None, "unassigned")),
])
def test_assignee_is_owner_then_manager_then_support_group(owned, managed, group, expected):
    a = pick_assignee(owned_by=owned, managed_by=managed, support_group=group)
    assert (a.user, a.group, a.basis) == expected


def test_channel_settings_validation():
    assert ChannelSettings.from_json({}).table == "sc_task"
    for bad in ({"table": "sys_user"}, {"table": "cmdb_ci"}, {"table": "Görev"}, {"close_state": "kapalı"},
                {"closed_states": {"3": "bitti"}}, {"default_group": "grup"}):
        with pytest.raises(ValueError):
            ChannelSettings.from_json(bad)
    s = ChannelSettings.from_json({"table": "vtb_task", "close_state": "3", "cancel_state": "7",
                                   "closed_states": {"3": "done", "7": "cancelled"}, "default_group": G1})
    assert s.to_json()["default_group"] == G1 and s.cancel_state == "7"


def _channel(sim: ServiceNowTaskSimulator, **settings) -> ServiceNowTaskChannel:
    http = HttpClient("https://ornek.service-now.test", transport=sim, auth_header=HttpClient.basic("u", "p"),
                      retries=0)
    return ServiceNowTaskChannel(http, ChannelSettings.from_json(settings))


def task(**kw) -> TaskForChannel:
    base = {"sys_id": "a" * 32, "number": "EGT0001001", "title": "Veri teyidi", "description": "Bakın.",
            "due_at": datetime(2026, 12, 31, 20, 0, tzinfo=UTC), "assigned_to": U1}
    return TaskForChannel(**{**base, **kw})


def test_payload_has_only_standard_task_fields_and_link():
    sim = ServiceNowTaskSimulator()
    ch = _channel(sim)
    body = ch.payload(task(assignment_group=G1, cmdb_ci="c" * 32, link="https://evren/#/gorevler/x"))
    assert set(body) <= ALLOWED_SN_FIELDS
    assert body["correlation_id"] == "a" * 32 and body["due_date"] == "2026-12-31 20:00:00"
    assert body["short_description"].startswith("[Evren EGT0001001]") and "https://evren/#/gorevler/x" in body["description"]
    assert ch.deliverable(task(assigned_to=None)) is False
    assert _channel(sim, default_group=G1).deliverable(task(assigned_to=None)) is True


def test_priority_goes_as_standard_field_and_can_be_updated():
    """P1.4: öncelik standart ``task.priority`` alanıyla gider; kritiklik değişince yalnızca öncelik ve son tarih yazılır."""
    sim = ServiceNowTaskSimulator()
    ch = _channel(sim)
    assert "priority" not in ch.payload(task())  # öncelik hesaplanmayan görev (kampanya, elle)
    rec = ch.create(task(priority=2))
    assert sim.rows[rec.sys_id]["priority"] == "2"
    ch.reprioritize(rec.sys_id, priority=1, due_at=datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    row = sim.rows[rec.sys_id]
    assert (row["priority"], row["due_date"], row["state"]) == ("1", "2026-12-05 09:00:00", "1")
    assert not sim.unknown_fields and "priority" in ALLOWED_SN_FIELDS


def test_simulated_round_trip_create_find_close_and_interpret():
    sim = ServiceNowTaskSimulator()
    ch = _channel(sim)
    rec = ch.create(task())
    assert ch.find("a" * 32) == rec and ch.create(task()) == rec  # ikinci açma yok
    assert ch.interpret(ch.get(rec.sys_id)) == "open"
    closed = ch.close(rec.sys_id, outcome="cancelled", note="İptal")
    assert closed.state == "4" and not closed.active and ch.interpret(closed) == "cancelled"
    assert not sim.unknown_fields
    sim.fail_next = 1
    with pytest.raises(HttpError) as err:
        ch.get(rec.sys_id)
    assert err.value.status == 503 and "u:p" not in str(err.value)


# ---------------------------------------------------------------------------------------------- kanal devri (A1.4)
def test_transfer_closes_record_with_transfer_state_and_standard_fields_only():
    sim = ServiceNowTaskSimulator()
    ch = _channel(sim)
    rec = ch.create(task())
    out = ch.transfer(rec.sys_id, note="Görev Evren'e taşındı (EGT0001001); karar Evren'de verilir.")
    assert out.state == "7" and not out.active and ch.interpret(out) == "cancelled"
    assert sim.rows[rec.sys_id]["close_notes"].startswith("Görev Evren'e taşındı") and not sim.unknown_fields
    assert ch.transfer(rec.sys_id, note="tekrar").state == "7"          # tekrarı zararsız (yarıda kesilen taşıma)
    assert ChannelSettings.from_json({"transfer_state": "4"}).to_json()["transfer_state"] == "4"
    with pytest.raises(ValueError, match="Taşıma"):
        ChannelSettings.from_json({"transfer_state": "atlandı"})


@pytest.mark.parametrize(("kind", "old", "new", "default", "open_", "pending", "needle"), [
    ("evren", "active", "retiring", False, 0, 0, "her zaman etkin"),
    ("servicenow", "active", "retired", False, 0, 0, "yapılamaz"),
    ("servicenow", "active", "retiring", True, 0, 0, "Varsayılan kanal"),
    ("servicenow", "retiring", "retired", False, 3, 0, "3 açık görev"),
    ("servicenow", "retiring", "retired", False, 0, 2, "açık görev"),
    ("servicenow", "retiring", "active", False, 5, 2, "taşınması sürüyor"),
])
def test_channel_transition_refusals(kind, old, new, default, open_, pending, needle):
    why = channel_transition(kind, old, new, is_default=default, open_tasks=open_, pending_transfers=pending)
    assert why and needle in why


def test_channel_transition_allowed_paths():
    for old, new, open_ in (("active", "retiring", 4), ("retiring", "active", 4), ("retiring", "retired", 0),
                            ("shadow", "active", 0), ("retired", "active", 0), ("active", "active", 9)):
        assert channel_transition("servicenow", old, new, is_default=False, open_tasks=open_,
                                  pending_transfers=0) is None


def test_handover_step_follows_lifecycle_and_counts():
    assert handover_step("active", open_tasks=9, pending_transfers=0) == "start"
    assert handover_step("retiring", open_tasks=9, pending_transfers=0) == "move"
    assert handover_step("retiring", open_tasks=9, pending_transfers=3) == "moving"
    assert handover_step("retiring", open_tasks=0, pending_transfers=0) == "retire"
    assert handover_step("retired", open_tasks=0, pending_transfers=0) == "done"


def test_transfer_readiness_findings():
    assert transfer_readiness(HandoverStats(open_tasks=12)) == ("ok", [])
    state, out = transfer_readiness(HandoverStats(open_tasks=12, unreachable=3, no_email=5, decided_30d=6,
                                                  closed_undecided_30d=2, failed_transfers=1))
    assert state == "warn" and len(out) == 4
    assert "3 açık görevin sorumlusu Evren'de görevi göremez" in out[0] and "5 açık görev" in out[1]
    assert "(%25)" in out[2] and "1 görevin ServiceNow kaydı kapatılamadı" in out[3]
