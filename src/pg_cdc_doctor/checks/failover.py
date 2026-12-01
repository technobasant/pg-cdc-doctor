"""Failover checks: CDC050-CDC053 on the primary, CDC055-CDC059 on a standby (--standby-dsn).

The rules follow the PostgreSQL documentation "Logical Replication Failover" and the settings
synchronized_standby_slots, sync_replication_slots, hot_standby_feedback, primary_slot_name and
primary_conninfo (PostgreSQL 17 and 18). Where the documentation is silent the check says so and
quotes what was measured on a real server instead (docs/checks.md, version notes).
"""

from __future__ import annotations

from typing import Any

import psycopg

from ..model import Context, Finding
from ..util import quote_ident, quote_literal
from ._base import finding

_STANDBY_SETTINGS = (
    "sync_replication_slots",
    "hot_standby_feedback",
    "primary_slot_name",
    "primary_conninfo",
)


def facts(ctx: Context) -> dict[str, Any]:
    """Slots and physical replication clients of the primary, queried once and cached."""
    if "failover" in ctx.facts:
        return ctx.facts["failover"]
    cols = (
        "failover, synced, invalidation_reason::text AS invalidation_reason"
        if ctx.major >= 17
        else "NULL::boolean AS failover, NULL::boolean AS synced, NULL::text AS invalidation_reason"
    )
    slots = ctx.db.query(
        "SELECT slot_name::text AS slot_name, slot_type::text AS slot_type,"
        f" plugin::text AS plugin, database::text AS database, active, temporary, {cols}"
        " FROM pg_replication_slots ORDER BY slot_name"
    )
    senders = ctx.db.one(
        "SELECT count(*)::int AS n FROM pg_stat_replication r"
        " JOIN pg_stat_activity a ON a.pid = r.pid"
        " WHERE a.datid IS NULL AND coalesce(r.state, '') <> 'backup'"
        " AND coalesce(a.application_name, '') NOT IN ('pg_receivewal', 'pg_basebackup')"
    )["n"]
    physical = [s for s in slots if s["slot_type"] == "physical" and not s["temporary"]]
    logical = [s for s in slots if s["slot_type"] == "logical" and not s["temporary"]]
    out = {
        "slots": slots,
        "physical_slots": physical,
        "logical_slots": logical,
        "failover_slots": [s for s in logical if s["failover"]],
        "walsenders": senders,
        "has_standbys": senders > 0 or bool(physical),
    }
    ctx.facts["failover"] = out
    return out


def _slot_list(value: str | None) -> list[str]:
    """synchronized_standby_slots is a comma separated list of slot names (identifiers)."""
    return [p.strip().strip('"') for p in (value or "").split(",") if p.strip().strip('"')]


def enable_in_place_fix(slot: str) -> str:
    """How to turn failover on for an existing slot without losing its position (measured on
    PostgreSQL 17 and 18: failover becomes true, restart_lsn and confirmed_flush_lsn stay)."""
    return (
        "Enable failover on the existing slot, which keeps its position (PostgreSQL 17 and "
        'later): psql "dbname=<db> replication=database" -c \'ALTER_REPLICATION_SLOT '
        f"{quote_ident(slot)} ( FAILOVER true )'. The command waits while a consumer holds the "
        "slot, so stop the consumer first. For a PostgreSQL subscription, disable it, run "
        "ALTER SUBSCRIPTION <name> SET (failover = true), then enable it."
    )


def _sync_slots_sql(ctx: Context, f: dict[str, Any]) -> tuple[str, ...]:
    """ALTER SYSTEM for CDC052, only when the standby's physical slot is known: the standby named
    one in primary_slot_name (--standby-dsn) and that slot exists on the primary."""
    if ctx.standby is None:
        return ()
    rows = ctx.standby.query(
        "SELECT name::text AS name, setting FROM pg_settings WHERE name = ANY(%s)",
        (["primary_slot_name"],),
    )
    name = next((r["setting"] for r in rows if r["name"] == "primary_slot_name"), "") or ""
    name = name.strip()
    if not name or name not in {s["slot_name"] for s in f["physical_slots"]}:
        return ()
    return (f"ALTER SYSTEM SET synchronized_standby_slots = {quote_literal(name)};",)


def run(ctx: Context) -> list[Finding]:
    f = facts(ctx)
    out: list[Finding] = []
    if ctx.major < 17:
        out += _before_17(ctx, f)
    else:
        out += _primary(ctx, f)
    if ctx.standby is not None:
        out += _standby(ctx, f)
    return out


# ------------------------------------------------------------------------------------ primary


def _before_17(ctx: Context, f: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    if f["has_standbys"]:
        preload = [p.strip() for p in (ctx.setting("shared_preload_libraries") or "").split(",")]
        n = (
            f"{f['walsenders']} physical replication client(s), "
            f"{len(f['physical_slots'])} physical slot(s)"
        )
        if "pg_failover_slots" in preload:
            out.append(
                finding(
                    ctx,
                    "CDC050",
                    "ok",
                    "pg_failover_slots",
                    "pg_failover_slots is preloaded, so logical slots are copied to standbys",
                    f"{n}. PostgreSQL {ctx.ver_str} does not copy logical slots to standbys by "
                    "itself; the extension named in shared_preload_libraries does. This tool "
                    "cannot verify that the extension's own settings are correct.",
                )
            )
        else:
            out.append(
                finding(
                    ctx,
                    "CDC050",
                    "warn",
                    "standbys",
                    f"PostgreSQL {ctx.ver_str} does not carry logical slots to a standby",
                    f"The primary has {n}. Before PostgreSQL 17 a logical replication slot exists "
                    "only on the server that created it, so after a failover the promoted standby "
                    "has no slot and the consumer must take a new snapshot or lose changes. "
                    "PostgreSQL 17 added failover of logical slots (release notes: 'Enable the "
                    "failover of logical slots').",
                    "Upgrade to PostgreSQL 17 or later and create the slot with failover = true, "
                    "plan for a re-snapshot after a failover, or use an extension that copies "
                    "slots to standbys such as pg_failover_slots (listed in "
                    "shared_preload_libraries).",
                )
            )
    return out


def _primary(ctx: Context, f: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    logical, failover_slots = f["logical_slots"], f["failover_slots"]

    if f["has_standbys"] and logical:
        off = [s for s in logical if not s["failover"]]
        for s in off:
            out.append(
                finding(
                    ctx,
                    "CDC051",
                    "warn",
                    s["slot_name"],
                    "logical slot is not failover-enabled but a physical standby exists",
                    "The slot has failover = false, so it is never synchronized to the standby. "
                    "After a failover the promoted server has no such slot and the consumer "
                    "must take a new snapshot.",
                    enable_in_place_fix(s["slot_name"])
                    + " Recreating the slot is the last resort, because the new slot has no "
                    "position: pg_create_logical_replication_slot(name, plugin, failover => "
                    "true), or slot.failover = true in the Debezium connector (it applies only "
                    "when the connector creates the slot). Drop the old slot only after the "
                    "consumer has been moved to the new one.",
                )
            )
        if not off:
            out.append(
                finding(
                    ctx,
                    "CDC051",
                    "ok",
                    f"{len(logical)} slots",
                    f"all {len(logical)} logical slot(s) are failover-enabled",
                )
            )

    names = _slot_list(ctx.setting("synchronized_standby_slots"))
    if failover_slots:
        if not names:
            out.append(
                finding(
                    ctx,
                    "CDC052",
                    "warn",
                    "synchronized_standby_slots",
                    "failover slots exist but synchronized_standby_slots is empty",
                    f"{len(failover_slots)} failover-enabled logical slot(s) exist. Slot "
                    "synchronization copies slots to the standby asynchronously; the "
                    "documentation says it is 'highly recommended' to name the standby's "
                    "physical slot in synchronized_standby_slots so that logical consumers never "
                    "get ahead of the standby, which is what makes the standby safe to promote.",
                    "ALTER SYSTEM SET synchronized_standby_slots = '<physical slot of the "
                    "standby>'; SELECT pg_reload_conf();",
                    fix_sql=_sync_slots_sql(ctx, f),
                    fix_kind="online" if _sync_slots_sql(ctx, f) else "",
                )
            )
        else:
            out.append(
                finding(
                    ctx,
                    "CDC052",
                    "ok",
                    "synchronized_standby_slots",
                    "synchronized_standby_slots names " + ", ".join(names),
                )
            )

    if names:
        by_name = {s["slot_name"]: s for s in f["slots"]}
        bad = 0
        for name in names:
            slot = by_name.get(name)
            if slot is None:
                reason, why = "does not exist", "no slot with that name exists"
            elif slot["slot_type"] != "physical":
                reason, why = "is not a physical slot", "it is a logical slot"
            elif slot["invalidation_reason"]:
                reason, why = (
                    "is invalidated",
                    f"invalidation_reason = {slot['invalidation_reason']}",
                )
            elif not slot["active"]:
                reason, why = "is inactive", "no standby is attached to it (active = false)"
            else:
                continue
            bad += 1
            out.append(
                finding(
                    ctx,
                    "CDC053",
                    "fail",
                    name,
                    f"synchronized_standby_slots names '{name}', which {reason}",
                    f"Slot '{name}': {why}. The PostgreSQL documentation for "
                    "synchronized_standby_slots says logical replication will not proceed if a "
                    "named slot does not exist or is invalidated: the logical WAL sender (and "
                    "pg_logical_slot_get_changes() and similar functions) wait until the named "
                    "physical slots have confirmed the WAL, and keep waiting if they never can, "
                    "so the consumer stops receiving changes while the primary keeps running. "
                    "The documentation does not cover the other two cases; measured on "
                    "PostgreSQL 17 and 18, a named logical slot, and a named physical slot with "
                    "no standby attached once new WAL is written, block the same way (the "
                    "WAL sender waits in WaitForStandbyConfirmation and the server log repeats a "
                    "WARNING such as 'does not have active_pid').",
                    "Start the standby attached to that slot, or correct the list: ALTER SYSTEM "
                    "SET synchronized_standby_slots = '<existing physical slot of the standby>'; "
                    "SELECT pg_reload_conf();",
                )
            )
        if not bad:
            out.append(
                finding(
                    ctx,
                    "CDC053",
                    "ok",
                    "synchronized_standby_slots",
                    f"every slot named exists, is physical and is active ({', '.join(names)})",
                )
            )
    return out


# ------------------------------------------------------------------------------------ standby


def _flag(value: str | None) -> bool | None:
    if value is None:
        return None
    return value.lower() in ("on", "true", "1", "yes")


def _conninfo_has_dbname(conninfo: str) -> bool | None:
    try:
        parsed = psycopg.conninfo.conninfo_to_dict(conninfo)
    except psycopg.Error:
        return None
    return bool(str(parsed.get("dbname") or "").strip())


def _standby(ctx: Context, f: dict[str, Any]) -> list[Finding]:
    if ctx.major < 17:
        return []
    sdb = ctx.standby
    assert sdb is not None
    out: list[Finding] = []
    failover_slots = f["failover_slots"]
    needs = bool(failover_slots)
    s = {
        r["name"]: r["setting"]
        for r in sdb.query(
            "SELECT name::text AS name, setting FROM pg_settings WHERE name = ANY(%s)",
            (list(_STANDBY_SETTINGS),),
        )
    }
    sync_on = _flag(s.get("sync_replication_slots"))
    intends = needs or bool(sync_on)

    def report(cid, bad, subject, title, detail, fix, *, good_title):
        if bad is None:
            return
        if not bad:
            out.append(finding(ctx, cid, "ok", subject, good_title))
        else:
            sev = "fail" if (needs if cid == "CDC055" else intends) else "info"
            if sev == "info":
                title += " (no failover slot exists yet, so nothing is affected now)"
            out.append(finding(ctx, cid, sev, subject, title, detail, fix))

    report(
        "CDC055",
        None if sync_on is None else not sync_on,
        "sync_replication_slots",
        "sync_replication_slots is off on the standby",
        f"The primary has {len(failover_slots)} failover slot(s) but the standby does not "
        "synchronize them: after a promotion the consumer's slot is missing.",
        "On the standby: ALTER SYSTEM SET sync_replication_slots = on; SELECT pg_reload_conf();",
        good_title="sync_replication_slots is on",
    )
    hsf = _flag(s.get("hot_standby_feedback"))
    report(
        "CDC056",
        None if hsf is None else not hsf,
        "hot_standby_feedback",
        "hot_standby_feedback is off on the standby",
        "Slot synchronization needs hot_standby_feedback = on on the standby (documentation: "
        "Logical Replication Failover, slot synchronization). Without it the primary may remove "
        "rows the synchronized slots still need and the standby's copy is invalidated.",
        "On the standby: ALTER SYSTEM SET hot_standby_feedback = on; SELECT pg_reload_conf();",
        good_title="hot_standby_feedback is on",
    )
    slot_name = s.get("primary_slot_name")
    report(
        "CDC057",
        None if slot_name is None else not slot_name.strip(),
        "primary_slot_name",
        "primary_slot_name is empty on the standby",
        "Slot synchronization needs a physical replication slot between the standby and the "
        "primary (documentation: primary_slot_name), so that the primary keeps the WAL and "
        "catalog rows the synchronized slots need.",
        "Create a physical slot on the primary and set primary_slot_name on the standby, then "
        "also name it in synchronized_standby_slots on the primary.",
        good_title=f"primary_slot_name is {slot_name}",
    )
    conninfo = s.get("primary_conninfo")
    has_db = None if conninfo is None else _conninfo_has_dbname(conninfo)
    if has_db is None:
        out.append(
            finding(
                ctx,
                "CDC058",
                "info",
                "primary_conninfo",
                "primary_conninfo could not be read, so its dbname was not checked",
                "primary_conninfo is visible only to superusers and members of pg_read_all_settings"
                ", and it contains the replication password; this tool never prints it.",
                "Run the standby checks as a role that can read it, or check by hand that the "
                "string has dbname=<database>.",
            )
        )
    else:
        report(
            "CDC058",
            not has_db,
            "primary_conninfo",
            "primary_conninfo has no dbname",
            "The slot synchronization worker connects to a database on the primary, so "
            "primary_conninfo must contain dbname (documentation: Logical Replication "
            "Failover). The connection string itself is not printed here because it holds a "
            "password.",
            "On the standby: ALTER SYSTEM SET primary_conninfo = '<current string> "
            "dbname=<database>'; SELECT pg_reload_conf();",
            good_title="primary_conninfo has a dbname",
        )

    if failover_slots:
        rows = {
            r["slot_name"]: r
            for r in sdb.query(
                "SELECT slot_name::text AS slot_name, synced, temporary,"
                " invalidation_reason::text AS invalidation_reason,"
                " (synced AND NOT temporary AND invalidation_reason IS NULL) AS failover_ready"
                " FROM pg_replication_slots"
            )
        }
        not_ready = 0
        for slot in failover_slots:
            name = slot["slot_name"]
            row = rows.get(name)
            if row is None:
                state = "it does not exist on the standby"
            elif row["failover_ready"]:
                continue
            elif not row["synced"]:
                state = "it exists on the standby but synced = false (a local slot, not a copy)"
            elif row["temporary"]:
                state = "the synchronized copy is still temporary (the standby has not caught up)"
            else:
                state = f"the synchronized copy is invalidated ({row['invalidation_reason']})"
            not_ready += 1
            out.append(
                finding(
                    ctx,
                    "CDC059",
                    "warn",
                    name,
                    "failover slot is not ready to promote",
                    f"Slot '{name}' has failover = true on the primary but {state}. Promoting "
                    "this standby now would leave the consumer without its slot. Readiness is "
                    "(synced AND NOT temporary AND invalidation_reason IS NULL) in "
                    "pg_replication_slots on the standby, as in the documentation.",
                    "Fix CDC055-CDC058 so the slot synchronizes, wait until failover_ready is true "
                    "(or call pg_sync_replication_slots() on the standby once), then promote.",
                )
            )
        if not not_ready:
            out.append(
                finding(
                    ctx,
                    "CDC059",
                    "ok",
                    f"{len(failover_slots)} slots",
                    f"all {len(failover_slots)} failover slot(s) are ready to promote",
                )
            )
    return out
