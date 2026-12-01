"""CDC001 on PostgreSQL 19, where wal_level = replica no longer blocks logical decoding."""

from __future__ import annotations

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import server
from pg_cdc_doctor.model import Context, Options


def cdc001(version, settings):
    db = FakeDb(
        [
            ("pg_roles", []),
            ("current_setting(n, true)", []),
        ]
    )
    ctx = Context(db, version, f"{version // 10000}.{version % 10000}", Options(), settings)
    return server.wal_level_finding(ctx)


@pytest.mark.parametrize("version", [130023, 140020, 150015, 160011, 170007, 180003])
def test_replica_is_still_a_fail_before_19(version):
    f = cdc001(version, {"wal_level": "replica"})
    assert f.severity == "fail"
    assert f.title == "wal_level is 'replica', not 'logical'"
    assert f.detail.startswith("Logical decoding needs wal_level = logical;")
    assert "effective_wal_level" not in f.detail


@pytest.mark.parametrize("effective", ["replica", "logical"])
def test_replica_on_19_warns_and_reports_the_effective_level(effective):
    f = cdc001(190000, {"wal_level": "replica", "effective_wal_level": effective})
    assert f.severity == "warn"
    assert f.id == "CDC001"
    assert f.subject == "wal_level"
    assert f.title.startswith("wal_level is replica: logical decoding runs only while")
    assert f"effective_wal_level is '{effective}' right now" in f.detail
    assert "invalidates logical slots on standbys" in f.detail
    assert "may refuse to start" in f.detail
    assert "wal_level = logical" in f.fix
    assert "none was detected here" in f.fix


def test_replica_on_19_without_the_effective_setting_still_warns():
    f = cdc001(190000, {"wal_level": "replica"})
    assert f.severity == "warn"
    assert "effective_wal_level could not be read" in f.detail


def test_minimal_on_19_still_fails():
    f = cdc001(190000, {"wal_level": "minimal", "effective_wal_level": "minimal"})
    assert f.severity == "fail"
    assert f.title == "wal_level is 'minimal', not 'logical'"
    assert "replica or higher" in f.detail


def test_logical_is_ok_on_19():
    f = cdc001(190000, {"wal_level": "logical", "effective_wal_level": "logical"})
    assert f.severity == "ok"
