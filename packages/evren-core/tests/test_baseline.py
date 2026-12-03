"""CMDB taban çizgisi (B1, F1-49, ADR-0104): kapsam, kanonik özet, geçmişten yeniden kurma, fark, kopya."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evren_core.baseline import (
    EXCLUDED,
    Content,
    compress,
    content_digest,
    current_item,
    decompress,
    diff,
    rewind,
    scope_text,
    validate_scope,
)
from evren_core.metadata import load_metadata
from evren_core.timeline import Change, RelationRow

REPO = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
A, B, C, X = "a" * 32, "b" * 32, "c" * 32, "d" * 32
DEP = "Depends on::Used by"


@pytest.fixture(scope="module")
def md():
    return load_metadata(REPO / "metadata")


def _ch(at, attr, old, new, seq=1):
    return Change(at=at, seq=seq, attribute=attr, old=old, new=new)


def test_scope_validation_rejects_the_whole_cmdb_and_bad_values(md):
    assert validate_scope({"kind": "class", "value": "cmdb_ci_server"}, hierarchy=md.hierarchy).value == "cmdb_ci_server"
    assert validate_scope({"kind": "query", "value": "used_for=Production", "class": "cmdb_ci_server"},
                          hierarchy=md.hierarchy).cls == "cmdb_ci_server"
    for doc, fragment in [({"kind": "class", "value": "cmdb_ci"}, "Bütün CMDB"),
                          ({"kind": "class", "value": "yok"}, "sözlükte yok"),
                          ({"kind": "service", "value": "ABC"}, "32 haneli"),
                          ({"kind": "query", "value": ""}, "boş olamaz"),
                          ({"kind": "query", "value": "x" * 2001}, "2000"),
                          ({"kind": "fotograf", "value": "x"}, "Kapsam türü"),
                          (None, "Kapsam verilmeli")]:
        with pytest.raises(ValueError, match=fragment):
            validate_scope(doc, hierarchy=md.hierarchy)
    s = validate_scope({"kind": "class", "value": "cmdb_ci_server"}, hierarchy=md.hierarchy)
    assert scope_text(s, class_label=lambda c: "Sunucu") == "Sunucu sınıfı ve alt sınıfları"


def test_digest_is_canonical_and_excludes_review_and_discovery_fields():
    one = Content({A: {"name": "srv1", "ram": 16384}, B: {"name": "srv2"}}, {(DEP, A, B)})
    two = Content({B: {"name": "srv2"}, A: {"ram": 16384, "name": "srv1"}}, {(DEP, A, B)})
    assert content_digest(one) == content_digest(two)  # sıra özeti değiştirmez
    assert content_digest(one) != content_digest(Content({**one.items, B: {"name": "srv2b"}}, one.relations))
    assert content_digest(one) != content_digest(Content(one.items, set()))
    item = current_item({"name": "srv1", "last_discovered": "2026-12-01", "attested_date": "2026-12-01", "os": None,
                         "serial_number": "S1"}, ["name", "last_discovered", "attested_date", "os", "serial_number"])
    assert item == {"name": "srv1", "serial_number": "S1"} and {"last_discovered", "attested_date"} <= EXCLUDED


def test_rewind_restores_attributes_and_relations_at_the_moment():
    now = Content({A: {"sys_class_name": "cmdb_ci_linux_server", "name": "srv1", "ram": 32768, "os": "RHEL 9"},
                   B: {"sys_class_name": "cmdb_ci_linux_server", "name": "srv2"}}, {(DEP, A, B)})
    changes = {A: [_ch(T0 + timedelta(days=2), "ram", 16384, 32768, 1),
                   _ch(T0 + timedelta(days=3), "os", None, "RHEL 9", 2),
                   _ch(T0 + timedelta(days=3), "attested_date", "2026-01-01", "2026-11-04", 3),
                   _ch(T0 - timedelta(days=1), "name", "eski", "srv1", 4)]}
    rows = [RelationRow(DEP, A, B, T0 + timedelta(days=5)), RelationRow(DEP, A, X, T0 - timedelta(days=9))]
    rel_changes = [_ch(T0 + timedelta(days=5), "relation", None, {"type": DEP, "parent": A, "child": B}, 5),
                   _ch(T0 + timedelta(days=6), "relation", {"type": DEP, "parent": A, "child": C}, None, 6)]
    allowed = {"cmdb_ci_linux_server": {"name", "ram", "os", "attested_date"}}.get
    then = rewind(now, changes, rows, rel_changes, T0, lambda c: allowed(c, set()))
    assert then.items[A] == {"sys_class_name": "cmdb_ci_linux_server", "name": "srv1", "ram": 16384}
    assert then.items[B] == {"sys_class_name": "cmdb_ci_linux_server", "name": "srv2"}
    # sonradan açılan A→B o anda yoktu; sonradan kalkan A→C vardı; A→X baştan beri var
    assert then.relations == {(DEP, A, X), (DEP, A, C)}
    d = diff(then, now)
    assert d.changed[A] == [("os", None, "RHEL 9"), ("ram", 16384, 32768)]
    assert d.relations_added == [(DEP, A, B)] and sorted(d.relations_removed) == [(DEP, A, C), (DEP, A, X)]
    assert not d.added and not d.removed and d.counts["attributes"] == 2


def test_diff_membership_and_compressed_copy_round_trips():
    before = Content({A: {"name": "a"}, B: {"name": "b"}})
    after = Content({B: {"name": "b"}, C: {"name": "c"}})
    d = diff(before, after)
    assert (d.added, d.removed, d.changed) == ([C], [A], {}) and not d.empty
    assert diff(before, before).empty
    blob = compress(before)
    assert compress(before) == blob  # aynı içerik aynı bayt (zaman damgası sabit)
    assert content_digest(decompress(blob)) == content_digest(before)
