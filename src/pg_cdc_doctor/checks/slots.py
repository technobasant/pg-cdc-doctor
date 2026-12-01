"""Replication slot checks: CDC020-CDC023."""

from __future__ import annotations

from ..model import Context, Finding
from ..util import format_age, format_size, quote_literal
from ._base import finding


def _plugin_name(plugin: str | None) -> str | None:
    """The name vendors use: pglogical's output plugin is registered as pglogical_output."""
    return "pglogical" if plugin == "pglogical_output" else plugin


def run(ctx: Context) -> list[Finding]:
    db = ctx.db
    named = ctx.opts.slot
    in_recovery = db.one("SELECT pg_is_in_recovery() AS r")["r"]
    lsn_fn = "pg_last_wal_replay_lsn()" if in_recovery else "pg_current_wal_lsn()"
    has_synced = db.one(
        "SELECT count(*)::int AS n FROM pg_attribute"
        " WHERE attrelid = 'pg_replication_slots'::regclass AND attname = 'synced'"
    )["n"]
    # inactive_since arrived in PostgreSQL 17, in the same release as synced.
    inactive = (
        "extract(epoch FROM clock_timestamp() - inactive_since)::float8"
        if has_synced
        else "NULL::float8"
    )
    rows = db.query(
        "SELECT slot_name::text AS slot_name, slot_type::text AS slot_type,"
        " plugin::text AS plugin, database::text AS database, active,"
        f" {'coalesce(synced, false)' if has_synced else 'false'} AS synced,"
        f" {inactive} AS inactive_seconds,"
        " wal_status::text AS wal_status,"
        f" pg_wal_lsn_diff({lsn_fn}, restart_lsn)::bigint AS retained"
        " FROM pg_replication_slots ORDER BY slot_name"
    )
    out: list[Finding] = []
    logical = [r for r in rows if r["slot_type"] == "logical"]
    limit = ctx.opts.max_retained_wal
    flagged = False
    for r in logical:
        slot = r["slot_name"]
        status = r["wal_status"]
        if status in ("lost", "unreserved", "extended"):
            flagged = True
            sev = "warn" if status == "extended" else "fail"
            explain = {
                "lost": "WAL the slot needs has been removed: the consumer has missed changes "
                "and cannot resume. It has to re-snapshot.",
                "unreserved": "The slot no longer retains all the WAL it needs, and some of it "
                "will be removed at the next checkpoint. It can still go back to reserved or "
                "extended if the consumer catches up before that checkpoint; after the WAL is "
                "gone the consumer cannot resume.",
                "extended": "max_wal_size is exceeded, but the files are still retained, by this "
                "slot or by wal_keep_size. The consumer is behind and WAL is accumulating; "
                "nothing has been lost yet.",
            }[status]
            fix = (
                f"Drop the slot (SELECT pg_drop_replication_slot('{slot}')) and re-snapshot, "
                "then size max_slot_wal_keep_size and alert on wal_status."
                if status == "lost"
                else "Get the consumer reading again now; size max_slot_wal_keep_size and alert "
                "on wal_status."
            )
            out.append(
                finding(
                    ctx,
                    "CDC020",
                    sev,
                    slot,
                    f"slot wal_status is '{status}'",
                    explain,
                    fix,
                )
            )
        retained = r["retained"]
        # A slot synchronized from the primary (PostgreSQL 17+, synced = true) is never read on
        # the standby by design; it becomes live when the standby is promoted.
        if not r["active"] and not r["synced"]:
            flagged = True
            amount = (
                format_size(retained)
                if retained is not None
                else "unknown (the slot is invalidated)"
            )
            idle = r.get("inactive_seconds")
            out.append(
                finding(
                    ctx,
                    "CDC021",
                    "warn",
                    slot,
                    f"logical slot is inactive; retained WAL {amount}",
                    "Nothing is consuming the slot, so the primary keeps WAL for it and the "
                    "amount only grows. Retained WAL = pg_wal_lsn_diff(current LSN, restart_lsn)."
                    + (f" Inactive for {format_age(idle)}." if idle is not None else ""),
                    f"Restart the consumer, or drop the slot if it is gone: "
                    f"SELECT pg_drop_replication_slot('{slot}');",
                    fix_sql=(
                        "-- Only if no consumer will ever read this slot again: the slot's "
                        "position is lost.\n"
                        f"SELECT pg_drop_replication_slot({quote_literal(slot)});",
                    ),
                    fix_kind="destructive",
                )
            )
        if retained is not None and retained > limit:
            flagged = True
            out.append(
                finding(
                    ctx,
                    "CDC022",
                    "warn",
                    slot,
                    f"slot retains {format_size(retained)} of WAL, above the "
                    f"{format_size(limit)} limit",
                    "Retained WAL occupies the primary's disk until the consumer catches up.",
                    "Find out why the consumer lags and fix that; cap the exposure with "
                    "max_slot_wal_keep_size.",
                )
            )
    if not flagged:
        out.append(
            finding(
                ctx,
                "CDC020",
                "ok",
                f"{len(logical)} slots",
                f"{len(logical)} logical slot(s), none inactive, lost or over the retention limit",
            )
        )

    if named:
        allowed = tuple(ctx.profile.plugins.value) if ctx.profile.plugins else ("pgoutput",)
        match = [r for r in rows if r["slot_name"] == named]
        if not match:
            out.append(
                finding(
                    ctx,
                    "CDC023",
                    "info",
                    named,
                    f"slot '{named}' does not exist yet",
                    "The consumer creates it on first start (that needs REPLICATION, a free "
                    "slot and wal_level = logical).",
                )
            )
        elif match[0]["slot_type"] != "logical" or _plugin_name(match[0]["plugin"]) not in allowed:
            plugin = match[0]["plugin"] or "none (a physical slot)"
            wanted = " or ".join(allowed)
            rule = ctx.profile.plugins
            out.append(
                finding(
                    ctx,
                    "CDC023",
                    "warn",
                    named,
                    f"slot '{named}' uses plugin {plugin}, not {wanted}",
                    f"{ctx.profile.title if rule else 'A pgoutput consumer'} cannot use a slot "
                    "created with another plugin." + (f" Source: {rule.source}" if rule else ""),
                    f"Drop the slot (SELECT pg_drop_replication_slot('{named}')) and let the "
                    "consumer create it, or use another slot name.",
                )
            )
        else:
            out.append(
                finding(
                    ctx,
                    "CDC023",
                    "ok",
                    named,
                    f"slot '{named}' exists and uses {_plugin_name(match[0]['plugin'])}",
                )
            )
    return out
