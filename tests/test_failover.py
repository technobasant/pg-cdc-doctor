"""Failover checks against a scripted catalog: severities, key wording and secrets."""

from __future__ import annotations

from fakes import FakeDb

from pg_cdc_doctor.checks import failover
from pg_cdc_doctor.model import Context, Options

PASSWORD = "replication-pw-9981"


def slot(name, kind="logical", *, failover=False, active=True, temporary=False, invalid=None):
    return {
        "slot_name": name,
        "slot_type": kind,
        "plugin": "pgoutput" if kind == "logical" else None,
        "database": "app" if kind == "logical" else None,
        "active": active,
        "temporary": temporary,
        "failover": failover,
        "synced": False,
        "invalidation_reason": invalid,
    }


def primary(slots, *, walsenders=1, version=170007, settings=None):
    db = FakeDb(
        [
            ("FROM pg_replication_slots", slots),
            ("FROM pg_stat_replication", [{"n": walsenders}]),
        ]
    )
    return Context(
        db, version, f"{version // 10000}.{version % 10000}", Options(), dict(settings or {})
    )


def by_id(findings):
    out: dict[str, list] = {}
    for f in findings:
        out.setdefault(f.id, []).append(f)
    return out


def sev(findings, cid):
    return [f.severity for f in by_id(findings).get(cid, [])]


# ------------------------------------------------------------------------------- CDC050 (< 17)


def test_cdc050_warns_before_17_with_a_standby():
    ctx = primary([slot("s")], version=160004)
    got = failover.run(ctx)
    assert sev(got, "CDC050") == ["warn"]
    assert not {"CDC051", "CDC052", "CDC053"} & {f.id for f in got}


def test_cdc050_counts_a_physical_slot_as_a_standby():
    ctx = primary([slot("standby_1", "physical", active=False)], walsenders=0, version=150008)
    assert sev(failover.run(ctx), "CDC050") == ["warn"]


def test_cdc050_silent_without_standbys():
    ctx = primary([slot("s")], walsenders=0, version=160004)
    assert failover.run(ctx) == []


def test_cdc050_is_ok_when_pg_failover_slots_is_preloaded():
    ctx = primary(
        [slot("s")],
        version=160004,
        settings={"shared_preload_libraries": "pg_stat_statements, pg_failover_slots"},
    )
    got = failover.run(ctx)
    assert sev(got, "CDC050") == ["ok"]
    assert "cannot verify" in got[0].detail


def test_cdc050_does_not_read_failover_columns_before_17():
    ctx = primary([slot("s")], version=160004)
    failover.run(ctx)
    slots_q = next(q for q in ctx.db.queries if "FROM pg_replication_slots" in q)
    assert "NULL::boolean AS failover" in slots_q  # the column does not exist before 17


# ---------------------------------------------------------------------------------- CDC051


def test_cdc051_warns_per_slot_without_failover():
    ctx = primary([slot("a", failover=True), slot("b"), slot("c")])
    got = failover.run(ctx)
    assert sev(got, "CDC051") == ["warn", "warn"]
    assert {f.subject for f in by_id(got)["CDC051"]} == {"b", "c"}


def test_cdc051_ok_when_every_slot_has_failover():
    ctx = primary([slot("a", failover=True)])
    assert sev(failover.run(ctx), "CDC051") == ["ok"]


def test_cdc051_silent_without_standbys_or_logical_slots():
    assert "CDC051" not in by_id(failover.run(primary([slot("a")], walsenders=0)))
    assert "CDC051" not in by_id(failover.run(primary([slot("p", "physical")])))


def test_temporary_slots_are_ignored():
    got = failover.run(primary([slot("tmp", temporary=True), slot("a", failover=True)]))
    assert sev(got, "CDC051") == ["ok"]


# ---------------------------------------------------------------------------------- CDC052


def test_cdc052_warns_when_the_list_is_empty():
    got = failover.run(primary([slot("a", failover=True)]))
    assert sev(got, "CDC052") == ["warn"]


def test_cdc052_needs_failover_slots():
    got = failover.run(primary([slot("a")]))
    assert "CDC052" not in by_id(got)


def test_cdc052_ok_when_the_list_is_set():
    ctx = primary(
        [slot("a", failover=True), slot("sb", "physical")],
        settings={"synchronized_standby_slots": "sb"},
    )
    assert sev(failover.run(ctx), "CDC052") == ["ok"]


# ---------------------------------------------------------------------------------- CDC053


def run_with_list(value, slots):
    ctx = primary(slots, settings={"synchronized_standby_slots": value})
    return by_id(failover.run(ctx)).get("CDC053", [])


def test_cdc053_ok_for_an_active_physical_slot():
    got = run_with_list("sb", [slot("a", failover=True), slot("sb", "physical")])
    assert [f.severity for f in got] == ["ok"]


def test_cdc053_fails_on_a_missing_slot_and_names_the_consequence():
    got = run_with_list("gone", [slot("a", failover=True), slot("sb", "physical")])
    assert [f.severity for f in got] == ["fail"]
    assert got[0].subject == "gone"
    assert "does not exist" in got[0].title
    assert "WAL sender" in got[0].detail and "keep waiting" in got[0].detail


def test_cdc053_fails_on_a_logical_slot():
    got = run_with_list("a", [slot("a", failover=True)])
    assert [f.severity for f in got] == ["fail"] and "not a physical" in got[0].title


def test_cdc053_fails_on_an_inactive_physical_slot():
    got = run_with_list("sb", [slot("sb", "physical", active=False)])
    assert [f.severity for f in got] == ["fail"] and "inactive" in got[0].title


def test_cdc053_fails_on_an_invalidated_slot():
    got = run_with_list("sb", [slot("sb", "physical", active=False, invalid="wal_removed")])
    assert [f.severity for f in got] == ["fail"] and "invalidated" in got[0].title
    assert "wal_removed" in got[0].detail


def test_cdc053_reports_each_bad_name_in_a_list():
    got = run_with_list('sb, "other"', [slot("sb", "physical")])
    assert [(f.subject, f.severity) for f in got] == [("other", "fail")]


# ------------------------------------------------------------------------------ standby checks


def standby_db(settings, slots=()):
    rows = [{"name": k, "setting": v} for k, v in settings.items()]
    return FakeDb(
        [
            ("FROM pg_settings", rows),
            ("FROM pg_replication_slots", list(slots)),
        ]
    )


GOOD = {
    "sync_replication_slots": "on",
    "hot_standby_feedback": "on",
    "primary_slot_name": "pgcdc_standby",
    "primary_conninfo": f"host=p port=5432 user=r password={PASSWORD} dbname=app",
}


def standby_ctx(settings, standby_slots=(), *, failover_slots=True, version=170007):
    slots = [slot("a", failover=failover_slots), slot("sb", "physical")]
    ctx = primary(slots, version=version, settings={"synchronized_standby_slots": "sb"})
    ctx.standby = standby_db(settings, standby_slots)
    return ctx


def ready(name, **kw):
    row = {"slot_name": name, "synced": True, "temporary": False, "invalidation_reason": None}
    row.update(kw)
    row["failover_ready"] = (
        bool(row["synced"]) and not row["temporary"] and row["invalidation_reason"] is None
    )
    return row


def test_a_correct_standby_has_no_findings_above_ok():
    got = failover.run(standby_ctx(GOOD, [ready("a")]))
    assert {f.severity for f in got} == {"ok"}
    assert {"CDC055", "CDC056", "CDC057", "CDC058", "CDC059"} <= {f.id for f in got}


def test_each_misconfigured_setting_fails_when_failover_slots_exist():
    cases = {
        "CDC055": ("sync_replication_slots", "off"),
        "CDC056": ("hot_standby_feedback", "off"),
        "CDC057": ("primary_slot_name", ""),
        "CDC058": ("primary_conninfo", "host=p port=5432 user=r"),
    }
    for cid, (key, value) in cases.items():
        got = failover.run(standby_ctx({**GOOD, key: value}, [ready("a")]))
        assert sev(got, cid) == ["fail"], cid
        others = [f for f in got if f.id != cid and f.severity in ("fail", "warn")]
        assert not others, (cid, [(f.id, f.severity) for f in others])


def test_without_failover_slots_only_an_intent_to_sync_makes_the_other_settings_fail():
    off = {**GOOD, "sync_replication_slots": "off", "hot_standby_feedback": "off"}
    got = failover.run(standby_ctx(off, failover_slots=False))
    # sync is off and there is nothing to synchronize: CDC055 is ok-or-info, never a failure
    assert "fail" not in {f.severity for f in got}
    assert sev(got, "CDC056") == ["info"]
    on = {**GOOD, "hot_standby_feedback": "off"}
    got = failover.run(standby_ctx(on, failover_slots=False))
    assert sev(got, "CDC056") == ["fail"]  # the operator turned sync on, so feedback is needed


def test_cdc059_states():
    rows = [
        ready("a", synced=False),
    ]
    got = failover.run(standby_ctx(GOOD, rows))
    assert sev(got, "CDC059") == ["warn"] and "synced = false" in by_id(got)["CDC059"][0].detail
    got = failover.run(standby_ctx(GOOD, []))
    assert sev(got, "CDC059") == ["warn"] and "does not exist" in by_id(got)["CDC059"][0].detail
    got = failover.run(standby_ctx(GOOD, [ready("a", temporary=True)]))
    assert "temporary" in by_id(got)["CDC059"][0].detail
    got = failover.run(standby_ctx(GOOD, [ready("a", invalidation_reason="rows_removed")]))
    assert "rows_removed" in by_id(got)["CDC059"][0].detail


def test_cdc059_is_absent_without_failover_slots():
    got = failover.run(standby_ctx(GOOD, failover_slots=False))
    assert "CDC059" not in by_id(got)


def test_an_unreadable_conninfo_is_info_not_a_failure():
    settings = {k: v for k, v in GOOD.items() if k != "primary_conninfo"}
    got = failover.run(standby_ctx(settings, [ready("a")]))
    assert sev(got, "CDC058") == ["info"]


def test_the_password_in_primary_conninfo_never_reaches_a_finding():
    broken = {**GOOD, "primary_conninfo": f"host=p user=r password={PASSWORD}"}
    got = failover.run(standby_ctx(broken, [ready("a")]))
    text = " ".join(f"{f.title} {f.detail} {f.fix} {f.subject}" for f in got)
    assert PASSWORD not in text


def test_standby_checks_are_skipped_before_17():
    ctx = primary([slot("s")], version=160004)
    ctx.standby = standby_db(GOOD)
    got = failover.run(ctx)
    assert {f.id for f in got} == {"CDC050"}
    assert ctx.standby.queries == []


def test_facts_are_queried_once():
    ctx = primary([slot("a", failover=True)])
    failover.run(ctx)
    n = len(ctx.db.queries)
    failover.facts(ctx)
    assert len(ctx.db.queries) == n
