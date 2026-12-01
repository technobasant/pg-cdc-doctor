"""Slot and server-version checks against a scripted catalog."""

from __future__ import annotations

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import server, slots
from pg_cdc_doctor.model import Context, Options


def slot_row(name, *, active, synced):
    return {
        "slot_name": name,
        "slot_type": "logical",
        "plugin": "pgoutput",
        "database": "app",
        "active": active,
        "synced": synced,
        "wal_status": "reserved",
        "retained": 1024,
    }


def run_slots(rows, version=170007):
    db = FakeDb(
        [
            ("pg_is_in_recovery", [{"r": True}]),
            ("FROM pg_attribute", [{"n": 1}]),
            ("FROM pg_replication_slots", rows),
        ]
    )
    ctx = Context(db, version, f"{version // 10000}.{version % 10000}", Options(), {})
    return slots.run(ctx)


def test_cdc021_skips_a_slot_synchronized_to_a_standby():
    got = run_slots([slot_row("dbz", active=False, synced=True)])
    assert "CDC021" not in {f.id for f in got}
    assert [f.severity for f in got if f.id == "CDC020"] == ["ok"]


def test_cdc021_still_flags_an_inactive_slot_that_is_not_synchronized():
    got = run_slots([slot_row("dbz", active=False, synced=False)])
    assert [f.severity for f in got if f.id == "CDC021"] == ["warn"]


@pytest.mark.parametrize(("version", "eol"), [(130022, "November 2025"), (140019, "November 2026")])
def test_cdc010_says_old_majors_are_out_of_community_support_but_still_checked(version, eol):
    ctx = Context(FakeDb([]), version, "x", Options(), {})
    (f,) = server.version_findings(ctx)
    assert f.severity == "info"
    assert eol in f.detail
    assert "out of community support" in f.detail
    assert "still run" in f.detail


def test_cdc010_has_no_end_of_life_note_for_a_supported_major():
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    (f,) = server.version_findings(ctx)
    assert "end of life" not in f.detail
