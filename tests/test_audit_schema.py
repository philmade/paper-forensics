"""Offline checks for the optional review and source fields in the audit schema."""

import pytest

from engine.store import validate_audit

BASE = {
    "schema_version": "1.0",
    "target": "PMC0000000",
    "summary": "Example.",
    "outcome": "sound",
    "flags": [],
    "method": [],
}
CHECK = {"reviewer_type": "model", "reviewer": "Example Model 1.0", "saw_draft_first": True, "result": "No changes."}
SOURCE = {"kind": "article", "name": "Main article", "version": "publisher PDF", "status": "full"}


def test_fields_are_optional():
    assert validate_audit(BASE) == (True, [])


def test_complete_entries_are_accepted():
    ok, errors = validate_audit({**BASE, "second_check": [CHECK], "sources_read": [SOURCE]})
    assert ok, errors


def test_unavailable_source_needs_no_version():
    missing = {"kind": "supplement", "name": "Supplement 1", "status": "not-available", "note": "Damaged file."}
    ok, errors = validate_audit({**BASE, "sources_read": [missing]})
    assert ok, errors


@pytest.mark.parametrize(
    "extra",
    [
        {"second_check": [{k: v for k, v in CHECK.items() if k != "saw_draft_first"}]},
        {"second_check": [{**CHECK, "reviewer_type": "robot"}]},
        {"second_check": [{**CHECK, "reviewer": ""}]},
        {"second_check": [{**CHECK, "result": ""}]},
        {"sources_read": [{k: v for k, v in SOURCE.items() if k != "name"}]},
        {"sources_read": [{**SOURCE, "status": "skimmed"}]},
        {"sources_read": [{**SOURCE, "verison": "typo"}]},
    ],
)
def test_incomplete_or_unknown_entries_are_rejected(extra):
    ok, _ = validate_audit({**BASE, **extra})
    assert not ok
