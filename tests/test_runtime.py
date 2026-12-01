"""Runtime health checks (CDC014, CDC024-027, CDC029) against a scripted catalog."""

from __future__ import annotations

import dataclasses

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import runtime, slots
from pg_cdc_doctor.connect import ReadOnlyViolation, check_sql
from pg_cdc_doctor.model import Context, Options
from pg_cdc_doctor.profiles import GENERIC, Rule

MIB = 1024**2
GIB = 1024**3
SLOT_COLS_13 = {"slot_name", "wal_status", "safe_wal_size", "xmin", "catalog_xmin"}
SLOT_COLS_16 = SLOT_COLS_13 | {"conflicting"}
SLOT_COLS_17 = SLOT_COLS_16 | {"invalidation_reason", "inactive_since", "synced"}
STAT_COLS = {"slot_name", "spill_bytes", "total_bytes"}


def slot(name="s1", **kw):
    row = {
        "slot_name": name,
        "database": "app",
        "active": False,
        "wal_status": "reserved",
        "retained": 1024,
        "safe_wal_size": None,
        "xmin_age": None,
        "catalog_xmin_age": None,
        "conflicting": None,
        "invalidation_reason": None,
        "synced": False,
        "inactive_seconds": None,
    }
    row.update(kw)
    return row


def stat(name="s1", **kw):
    row = {
        "slot_name": name,
        "spill_txns": 0,
        "spill_count": 0,
        "spill_bytes": 0,
        "stream_txns": 0,
        "stream_count": 0,
        "stream_bytes": 0,
        "total_txns": 10,
        "total_bytes": GIB,
        "reset_age": 3600.0,
        "mem_exceeded_count": None,
    }
    row.update(kw)
    return row


def make(
    *,
    version=170007,
    slots_=(),
    stats=(),
    settings=None,
    wal=None,
    positions=None,
    sample=0.0,
    profile=GENERIC,
    in_recovery=False,
    slot_cols=None,
    stat_cols=STAT_COLS,
):
    """A context over a FakeDb. wal = (wal_bytes, window_seconds) for pg_stat_wal."""
    major = version // 10000
    cols = slot_cols or (
        SLOT_COLS_17 if major >= 17 else SLOT_COLS_16 if major >= 16 else SLOT_COLS_13
    )
    handlers = [
        ("'pg_replication_slots'::regclass", [{"attname": c} for c in sorted(cols)]),
        ("'pg_stat_replication_slots'::regclass", [{"attname": c} for c in sorted(stat_cols)]),
        ("FROM pg_replication_slots", list(slots_)),
        ("FROM pg_stat_replication_slots", list(stats)),
        ("FROM pg_stat_wal", [{"wal_bytes": wal[0], "window_seconds": wal[1]}] if wal else []),
    ]
    if positions is not None:
        it = iter(positions)
        handlers.insert(0, ("'0/0'::pg_lsn", lambda _p: [next(it)]))
    db = FakeDb(handlers)
    ctx = Context(
        db,
        version,
        f"{major}.{version % 10000}",
        Options(sample_seconds=sample),
        {"max_slot_wal_keep_size": "-1", **(settings or {})},
    )
    ctx.profile = profile
    ctx.in_recovery = in_recovery
    return ctx


def profile(**rules):
    return dataclasses.replace(
        GENERIC,
        name="acme",
        title="Acme",
        **{k: Rule(v, "https://example.com/acme") for k, v in rules.items()},
    )


def only(findings, cid):
    return [f for f in findings if f.id == cid]


def run(**kw):
    ctx = make(**kw)
    return ctx, runtime.run(ctx)


# --- the facts the Prometheus output reads ------------------------------------------------------


def test_facts_publish_every_documented_key_per_slot_and_for_the_wal():
    ctx, _ = run(
        slots_=[slot("a", xmin_age=5, retained=2048, inactive_seconds=60.0)],
        stats=[stat("a", spill_bytes=7, total_bytes=70)],
        wal=(MIB * 3600, 3600.0),
    )
    (row,) = ctx.facts["runtime_slots"]
    assert row["slot_name"] == "a"
    assert row["retained_bytes"] == 2048
    assert row["xmin_age"] == 5
    assert row["inactive_seconds"] == 60.0
    assert row["spill_bytes"] == 7 and row["total_bytes"] == 70
    assert row["stats_reset_age_seconds"] == 3600.0
    documented = runtime.__doc__ or ""
    for key in row:
        assert key in documented, f"{key} is not documented in runtime.py"
    wal = ctx.facts["runtime_wal"]
    assert wal["rate_source"] == "pg_stat_wal"
    assert wal["rate_bytes_per_s"] == pytest.approx(MIB)
    for key in wal:
        assert key in documented


def test_facts_hold_none_where_the_version_has_no_column():
    ctx, _ = run(version=130022, slots_=[slot("a")])
    (row,) = ctx.facts["runtime_slots"]
    assert row["spill_bytes"] is None and row["total_bytes"] is None
    assert row["mem_exceeded_count"] is None
    assert ctx.facts["runtime_wal"]["rate_bytes_per_s"] is None
    queries = " ".join(ctx.db.queries)
    assert "pg_stat_replication_slots" not in queries  # 13 has no such view
    assert "pg_stat_wal" not in queries
    assert "NULL::boolean AS conflicting" in queries
    assert "NULL::text AS invalidation_reason" in queries
    assert "false AS synced" in queries


def test_every_query_passes_the_read_only_guard():
    ctx, _ = run(
        version=190000,
        slots_=[slot("a")],
        stats=[stat("a")],
        wal=(1, 1.0),
        positions=[{"pos": 0.0, "t": 0.0}, {"pos": 1.0, "t": 1.0}],
        sample=0.001,
    )
    assert len(ctx.db.queries) >= 5
    for sql in ctx.db.queries:
        check_sql(sql)


def test_the_guard_allows_age_and_still_refuses_an_unknown_function():
    check_sql("SELECT age(xmin) FROM pg_replication_slots")
    with pytest.raises(ReadOnlyViolation):
        check_sql("SELECT agent(xmin) FROM pg_replication_slots")


# --- CDC024 -------------------------------------------------------------------------------------


def test_cdc024_a_lost_slot_before_17_is_wal_removed_and_offers_a_commented_drop():
    _, got = run(version=130022, slots_=[slot("dbz", wal_status="lost", retained=None)])
    (f,) = only(got, "CDC024")
    assert (f.severity, f.subject, f.title) == ("fail", "dbz", "slot is unusable: wal_removed")
    assert "max_slot_wal_keep_size" in f.fix
    assert f.fix_kind == "destructive"
    assert f.fix_sql == (runtime.drop_slot_sql("dbz"),)


@pytest.mark.parametrize(
    ("reason", "needle"),
    [
        ("rows_removed", "hot_standby_feedback"),
        ("wal_level_insufficient", "wal_level = logical"),
        ("idle_timeout", "idle_replication_slot_timeout"),
    ],
)
def test_cdc024_names_the_reason_from_17_on(reason, needle):
    _, got = run(version=180000, slots_=[slot("x", invalidation_reason=reason, wal_status="lost")])
    (f,) = only(got, "CDC024")
    assert f.title == f"slot is unusable: {reason}"
    assert needle in f.fix


def test_cdc024_a_conflicting_slot_on_16_is_flagged_without_a_reason():
    _, got = run(version=160009, slots_=[slot("x", conflicting=True)], in_recovery=True)
    (f,) = only(got, "CDC024")
    assert f.title == "slot is unusable: conflicting"
    assert "PostgreSQL 16 does not record which" in f.detail


def test_cdc024_ok_when_every_slot_is_usable_and_silent_without_slots():
    _, got = run(slots_=[slot("a"), slot("b", conflicting=False)])
    assert [(f.severity, f.subject) for f in only(got, "CDC024")] == [("ok", "2 slots")]
    _, got = run()
    assert only(got, "CDC024") == []


def test_cdc024_a_synchronized_slot_says_what_a_failover_would_find():
    _, got = run(
        version=180000,
        slots_=[slot("x", invalidation_reason="rows_removed", synced=True)],
        in_recovery=True,
    )
    assert "after a failover" in only(got, "CDC024")[0].detail


# --- CDC025 -------------------------------------------------------------------------------------


def test_cdc025_warns_above_autovacuum_freeze_max_age_and_names_the_column():
    _, got = run(
        slots_=[slot("x", catalog_xmin_age=250_000_000, xmin_age=10)],
        settings={"autovacuum_freeze_max_age": "200000000", "vacuum_failsafe_age": "1600000000"},
    )
    (f,) = only(got, "CDC025")
    assert f.severity == "warn"
    assert f.title == "slot catalog_xmin is 250,000,000 transactions old"
    assert "xmin is 10 transactions old" in f.detail
    assert "VACUUM cannot remove dead rows" in f.detail
    assert f.fix_kind == "destructive"  # the slot is inactive: a drop is offered, commented out


def test_cdc025_fails_above_the_failsafe_age_and_gives_no_drop_for_an_active_slot():
    _, got = run(
        slots_=[slot("x", active=True, xmin_age=1_700_000_000)],
        settings={"autovacuum_freeze_max_age": "200000000", "vacuum_failsafe_age": "1600000000"},
    )
    (f,) = only(got, "CDC025")
    assert f.severity == "fail"
    assert f.fix_sql == () and f.fix_kind == ""
    assert "connected but not confirming" in f.detail


def test_cdc025_thirteen_has_no_failsafe_setting_and_uses_1_6_billion():
    _, got = run(version=130022, slots_=[slot("x", xmin_age=1_500_000_000)])
    assert [f.severity for f in only(got, "CDC025")] == ["warn"]
    _, got = run(version=130022, slots_=[slot("x", xmin_age=1_650_000_000)])
    assert [f.severity for f in only(got, "CDC025")] == ["fail"]


def test_cdc025_a_failsafe_of_zero_means_disabled_and_falls_back_to_the_default():
    _, got = run(slots_=[slot("x", xmin_age=1_000_000_000)], settings={"vacuum_failsafe_age": "0"})
    assert [f.severity for f in only(got, "CDC025")] == ["warn"]


def test_cdc025_ok_reports_the_oldest_age():
    _, got = run(slots_=[slot("a", xmin_age=5), slot("b", catalog_xmin_age=900)])
    (f,) = only(got, "CDC025")
    assert f.severity == "ok" and "at most 900 transactions" in f.title


def test_cdc025_says_nothing_when_no_slot_pins_an_xid():
    _, got = run(slots_=[slot("a")])
    assert only(got, "CDC025") == []


# --- CDC026 -------------------------------------------------------------------------------------


def test_cdc026_warns_when_a_large_share_and_a_large_amount_spilled():
    _, got = run(
        slots_=[slot("x")],
        stats=[
            stat("x", spill_bytes=500 * MIB, total_bytes=1000 * MIB, spill_txns=3, spill_count=9)
        ],
        settings={"logical_decoding_work_mem": "65536"},
    )
    (f,) = only(got, "CDC026")
    assert f.severity == "warn"
    assert f.title == "500.0 MB of 1000.0 MB decoded data spilled to disk (50%)"
    assert "3 transaction(s) outgrew logical_decoding_work_mem (64.0 MB)" in f.detail
    assert "streaming = on" in f.fix


def test_cdc026_is_info_below_the_share_or_the_amount():
    _, got = run(  # large amount, small share
        slots_=[slot("a"), slot("b")],
        stats=[
            stat("a", spill_bytes=200 * MIB, total_bytes=GIB * 10),
            stat("b", spill_bytes=50 * MIB, total_bytes=60 * MIB),  # large share, small amount
        ],
    )
    assert [(f.subject, f.severity) for f in only(got, "CDC026")] == [("a", "info"), ("b", "info")]


def test_cdc026_ok_when_nothing_spilled_and_streamed_bytes_are_mentioned_when_present():
    _, got = run(slots_=[slot("x")], stats=[stat("x")])
    assert [(f.severity, f.subject) for f in only(got, "CDC026")] == [("ok", "1 slots")]
    _, got = run(
        slots_=[slot("x")],
        stats=[stat("x", spill_bytes=300 * MIB, total_bytes=GIB, stream_bytes=5 * MIB)],
    )
    assert "5.0 MB was streamed instead" in only(got, "CDC026")[0].detail


def test_cdc026_reports_the_19_memory_counter():
    _, got = run(
        version=190000,
        slots_=[slot("x")],
        stats=[stat("x", spill_bytes=MIB, mem_exceeded_count=4)],
        stat_cols=STAT_COLS | {"mem_exceeded_count"},
    )
    assert "counts 4 time(s) the limit was exceeded" in only(got, "CDC026")[0].detail


# --- CDC027 -------------------------------------------------------------------------------------

DAY = 86400.0


def test_cdc027_expresses_the_budget_in_hours_from_pg_stat_wal():
    _, got = run(
        wal=(DAY * MIB, DAY),  # 1 MiB of WAL per second
        settings={"max_slot_wal_keep_size": "10240"},  # 10 GB
    )
    (f,) = only(got, "CDC027")
    assert f.severity == "info"
    assert f.title == "max_slot_wal_keep_size retains about 2.8 h of WAL"
    assert "3.5 GB per hour" in f.detail
    assert "pg_stat_wal, averaged over the 24h 0m since its statistics were reset" in f.detail


def test_cdc027_warns_below_the_profile_hours_and_sizes_the_fix_from_the_rate():
    prof = profile(min_retention_hours=48)
    _, got = run(wal=(DAY * MIB, DAY), settings={"max_slot_wal_keep_size": "10240"}, profile=prof)
    (f,) = only(got, "CDC027")
    assert f.severity == "warn"
    assert "Acme documents 48 hours of tolerated downtime (https://example.com/acme)" in f.detail
    assert f.fix_kind == "online"
    assert f.fix_sql[0].endswith("ALTER SYSTEM SET max_slot_wal_keep_size = '169GB';")


def test_cdc027_has_a_one_hour_floor_when_the_profile_states_none():
    _, got = run(wal=(DAY * 10 * MIB, DAY), settings={"max_slot_wal_keep_size": "10240"})
    (f,) = only(got, "CDC027")
    assert f.severity == "warn" and "below 1 h" in f.title
    assert "This tool warns below 1 hour by default" in f.detail


def test_cdc027_unbounded_is_info_for_generic_and_warn_where_the_profile_says_no():
    _, got = run(wal=(DAY * MIB, DAY))
    (f,) = only(got, "CDC027")
    assert f.severity == "info" and "free disk is the limit" in f.title
    assert "WAL grows 84.4 GB a day" in f.detail
    prof = profile(unbounded_keep_ok=False, min_retention_hours=72)
    _, got = run(wal=(DAY * MIB, DAY), profile=prof)
    (f,) = only(got, "CDC027")
    assert f.severity == "warn" and "Acme advises against" in f.title
    assert "https://example.com/acme" in f.detail
    assert "max_slot_wal_keep_size = '254GB'" in f.fix  # 72 h at 1 MiB/s
    assert f.fix_sql and f.fix_kind == "online"


def test_cdc027_sampling_reads_the_lsn_twice_and_wins_over_pg_stat_wal(monkeypatch):
    slept = []
    monkeypatch.setattr(runtime.time, "sleep", slept.append)
    _, got = run(
        positions=[{"pos": 0.0, "t": 1000.0}, {"pos": 600.0 * MIB, "t": 1060.0}],  # 10 MiB/s
        sample=60,
        wal=(1, DAY),
        settings={"max_slot_wal_keep_size": "102400"},
    )
    assert slept == [60]
    (f,) = only(got, "CDC027")
    assert "sampled over 60s" in f.detail
    assert "35.2 GB per hour" in f.detail
    assert "The window is short (60s)" in f.detail  # under ten minutes


def test_cdc027_counts_a_short_pg_stat_wal_window_as_ten_minutes():
    """A fresh server's startup burst over a few seconds is not a rate: 30 MiB in 20 s would be
    1.5 MiB/s, but counted over ten minutes it is 0.05 MiB/s, and 1 GiB then lasts 5.7 hours."""
    ctx, got = run(wal=(30 * MIB, 20), settings={"max_slot_wal_keep_size": "1024"})
    (f,) = only(got, "CDC027")
    assert f.severity == "info"
    assert "counted as 10m" in f.detail and "at least this high" in f.detail
    assert ctx.facts["runtime_wal"]["window_seconds"] == 20
    assert ctx.facts["runtime_wal"]["rate_bytes_per_s"] == 30 * MIB / 600
    # A volume that breaks the budget even when spread over ten minutes still warns.
    _, got = run(wal=(600 * MIB, 20), settings={"max_slot_wal_keep_size": "1024"})
    (f,) = only(got, "CDC027")
    assert f.severity == "warn" and "at most this long" in f.detail


def test_cdc027_thirteen_cannot_measure_a_rate_and_says_how_to():
    ctx, got = run(version=130022, settings={"max_slot_wal_keep_size": "10240"})
    (f,) = only(got, "CDC027")
    assert f.severity == "info" and "hours of WAL not known" in f.title
    assert "--sample SECONDS" in f.detail
    assert ctx.facts["runtime_wal"]["rate_source"] is None


def test_cdc027_a_standby_has_no_wal_rate_and_no_finding():
    _, got = run(settings={"max_slot_wal_keep_size": "10240"}, in_recovery=True)
    assert only(got, "CDC027") == []


def test_cdc027_no_wal_in_the_window_is_not_a_division_by_zero():
    _, got = run(wal=(0, DAY), settings={"max_slot_wal_keep_size": "10240"})
    assert "no WAL was written" in only(got, "CDC027")[0].title


# --- CDC014 -------------------------------------------------------------------------------------


def test_cdc014_only_exists_from_18():
    _, got = run(version=170007, settings={"idle_replication_slot_timeout": "60"})
    assert only(got, "CDC014") == []


def test_cdc014_zero_and_a_long_timeout_are_ok():
    _, got = run(version=180000, settings={"idle_replication_slot_timeout": "0"})
    assert [f.severity for f in only(got, "CDC014")] == ["ok"]
    _, got = run(version=180000, settings={"idle_replication_slot_timeout": "172800"})
    assert [f.severity for f in only(got, "CDC014")] == ["ok"]


def test_cdc014_warns_below_24_hours_by_default_and_lists_inactive_slots():
    _, got = run(
        version=180000,
        settings={"idle_replication_slot_timeout": "3600"},
        slots_=[
            slot("old", inactive_seconds=5400.0),
            slot("fresh", inactive_seconds=600.0),
            slot("syn", inactive_seconds=9000.0, synced=True),
            slot("on", active=True),
        ],
    )
    (f,) = only(got, "CDC014")
    assert f.severity == "warn"
    assert f.title == "idle_replication_slot_timeout is 1 h, below the 24 h an outage may need"
    assert (
        "slot 'old' has been inactive for 90m: it is invalidated at the next checkpoint" in f.detail
    )
    assert "slot 'fresh' has been inactive for 10m: 50m left" in f.detail
    assert "'syn'" not in f.detail and "'on'" not in f.detail
    assert f.fix_kind == "online"
    assert f.fix_sql[0].endswith("ALTER SYSTEM SET idle_replication_slot_timeout = '86400s';")


def test_cdc014_uses_the_profile_floor_and_cites_it():
    prof = profile(idle_slot_timeout_min_s=7200)
    _, got = run(version=180000, settings={"idle_replication_slot_timeout": "3600"}, profile=prof)
    (f,) = only(got, "CDC014")
    assert "Acme documents that it needs at least 2 h (https://example.com/acme)" in f.detail
    _, got = run(version=180000, settings={"idle_replication_slot_timeout": "7200"}, profile=prof)
    assert [f.severity for f in only(got, "CDC014")] == ["ok"]


# --- CDC029 -------------------------------------------------------------------------------------


def test_cdc029_is_silent_on_a_primary():
    ctx, got = run(version=170007)
    assert only(got, "CDC029") == []
    assert "runtime_standby" not in ctx.facts


def test_cdc029_before_16_a_standby_cannot_decode():
    _, got = run(version=150010, in_recovery=True, slots_=[])
    (f,) = only(got, "CDC029")
    assert f.severity == "fail" and "PostgreSQL 15 cannot decode from a standby" in f.title


def test_cdc029_flags_feedback_off_and_no_physical_slot_and_offers_the_feedback_fix():
    ctx, got = run(version=170007, in_recovery=True, settings={"hot_standby_feedback": "off"})
    sev = {f.subject: f.severity for f in only(got, "CDC029")}
    assert sev == {"hot_standby_feedback": "fail", "primary_slot_name": "warn"}
    (fb,) = [f for f in only(got, "CDC029") if f.subject == "hot_standby_feedback"]
    assert fb.fix_sql == ("ALTER SYSTEM SET hot_standby_feedback = 'on';",)
    assert fb.fix_kind == "online"
    assert ctx.facts["runtime_standby"] == {
        "hot_standby_feedback": False,
        "primary_slot_name": None,
    }


def test_cdc029_met_prerequisites_give_one_info_with_the_idle_primary_note():
    _, got = run(
        version=170007,
        in_recovery=True,
        settings={"hot_standby_feedback": "on", "primary_slot_name": "standby1"},
    )
    (f,) = only(got, "CDC029")
    assert f.severity == "info"
    assert "pg_log_standby_snapshot()" in f.detail


def test_cdc029_a_profile_that_forbids_standby_decoding_fails():
    prof = profile(standby={"forbidden": True, "min_pg": None})
    _, got = run(
        version=170007,
        in_recovery=True,
        profile=prof,
        settings={"hot_standby_feedback": "on", "primary_slot_name": "s"},
    )
    (f,) = only(got, "CDC029")
    assert f.severity == "fail" and f.subject == "acme"
    assert "https://example.com/acme" in f.detail


def test_cdc029_a_profile_minimum_version_is_enforced():
    prof = profile(standby={"forbidden": False, "min_pg": 17})
    settings = {"hot_standby_feedback": "on", "primary_slot_name": "s"}
    _, got = run(version=160009, in_recovery=True, profile=prof, settings=settings)
    assert "only on PostgreSQL 17+" in only(got, "CDC029")[0].title
    _, got = run(version=170007, in_recovery=True, profile=prof, settings=settings)
    assert [f.severity for f in only(got, "CDC029")] == ["info"]


# --- CDC021 and the shared drop statement -------------------------------------------------------


def run_slots(row, version=170007):
    db = FakeDb(
        [
            ("pg_is_in_recovery", [{"r": False}]),
            ("FROM pg_attribute", [{"n": 1}]),
            ("FROM pg_replication_slots", [row]),
        ]
    )
    ctx = Context(db, version, "x", Options(), {})
    return db, slots.run(ctx)


def inactive_row(**kw):
    row = {
        "slot_name": "dbz",
        "slot_type": "logical",
        "plugin": "pgoutput",
        "database": "app",
        "active": False,
        "synced": False,
        "wal_status": "reserved",
        "retained": 1024,
    }
    row.update(kw)
    return row


def test_cdc021_adds_the_inactive_duration_without_changing_the_severity():
    db, got = run_slots(inactive_row(inactive_seconds=3 * 3600 + 120))
    (f,) = only(got, "CDC021")
    assert f.severity == "warn"
    assert f.detail.endswith("Inactive for 3h 2m.")
    assert "inactive_since" in db.queries[-1]


def test_cdc021_has_no_duration_where_the_column_does_not_exist():
    _, got = run_slots(inactive_row())
    assert "Inactive for" not in only(got, "CDC021")[0].detail


def test_cdc021_and_the_runtime_checks_offer_the_same_drop_statement():
    _, got = run_slots(inactive_row())
    assert only(got, "CDC021")[0].fix_sql == (runtime.drop_slot_sql("dbz"),)
