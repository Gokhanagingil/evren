"""Uygulama sahibinin gözden geçirmesi (C1.6, ADR-0087): kontrol listesi doğrulaması, işaretler, beyan, sonucun
değişikliğe göre belirlenmesi, anlık görüntünün sıradan bağımsız özeti ve GRC kanıt satırı."""
from __future__ import annotations

import hashlib

from evren_core.app_review import (
    APPLICATION_REVIEW_CHECKLIST,
    answers,
    canonical,
    outcome,
    review_summary,
    snapshot,
    statement,
    validate_checklist,
)


def test_checklist_validation():
    assert validate_checklist(list(APPLICATION_REVIEW_CHECKLIST)) == []
    assert validate_checklist("madde") == ["Kontrol listesi madde listesi olmalı."]
    errs = validate_checklist(["Kısa", "Aynı madde burada.", "aynı  MADDE burada.", "x" * 301] + ["Geçerli madde."] * 0)
    assert errs == ["1. madde 5–300 karakter olmalı.", "3. madde tekrar ediyor.", "4. madde 5–300 karakter olmalı."]
    assert "en çok 15" in validate_checklist([f"Madde numarası {i}" for i in range(16)])[0]


def test_answers_outcome_and_statement():
    rows, missing = answers(["A maddesi", "B maddesi", "C maddesi"], [0, 2])
    assert [r["checked"] for r in rows] == [True, False, True] and missing == [2]
    assert answers(["A maddesi"], [0])[1] == []
    assert outcome([]) == "confirmed" and outcome([{"kind": "edit"}]) == "corrected"
    assert statement("Bordro") == ("Yukarıdaki konuları kontrol ettim; Bordro kaydının bilgilerinin ve ilişkilerinin "
                                   "güncel olduğunu teyit ediyorum.")


def test_snapshot_digest_is_order_independent_and_canonical():
    ci = {"sys_id": "a" * 32, "name": "Bordro", "sys_class_name": "cmdb_ci_business_app"}
    rels = [{"type": "Depends on::Used by", "direction": "parent", "target": "c" * 32, "target_name": "db01"},
            {"type": "Depends on::Used by", "direction": "parent", "target": "b" * 32, "target_name": "app01"}]
    doc, sha = snapshot(ci, {"version": "4.2", "used_for": "Production"}, rels)
    doc2, sha2 = snapshot(ci, {"used_for": "Production", "version": "4.2"}, list(reversed(rels)))
    assert sha == sha2 and doc == doc2 and [r["target"] for r in doc["relations"]] == ["b" * 32, "c" * 32]
    assert sha == hashlib.sha256(canonical(doc).encode()).hexdigest()
    _, changed = snapshot(ci, {"version": "4.3", "used_for": "Production"}, rels)
    assert changed != sha


def test_review_summary_for_grc():
    row = {"sys_id": "r" * 32, "ci_sys_id": "a" * 32, "ci_name": "Bordro", "reviewer": "dev:sahip", "reviewer_name": "Sahip",
           "reviewed_at": "2026-12-02T10:00:00+00:00", "outcome": "corrected",
           "checklist": [{"item": "A", "checked": True}, {"item": "B", "checked": True}],
           "changes": [{"kind": "edit"}], "snapshot_sha256": "f" * 64}
    assert review_summary(row) == {"review": "r" * 32, "ci": "a" * 32, "name": "Bordro", "reviewer": "dev:sahip",
                                   "reviewer_name": "Sahip", "reviewed_at": "2026-12-02T10:00:00+00:00",
                                   "outcome": "corrected", "checklist": "2/2", "changes": 1, "snapshot_sha256": "f" * 64}
