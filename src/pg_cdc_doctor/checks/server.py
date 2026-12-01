"""Server-level checks: CDC001-CDC005, CDC008-CDC010."""

from __future__ import annotations

from ..model import Context, Finding
from ..profiles import Rule
from ..util import format_age
from ._base import finding

AREA = "server"


_EOL = {13: "November 2025", 14: "November 2026"}  # community end-of-life, major -> month

MANAGED_PROBES = ("rds.extensions", "cloudsql.logical_decoding", "azure.extensions")


def detect_managed(settings: dict[str, str], has_rds_superuser: bool) -> list[str]:
    """Best-effort detection of managed PostgreSQL services from role and setting names."""
    found = []
    if has_rds_superuser or "rds.extensions" in settings:
        found.append("rds")
    if "cloudsql.logical_decoding" in settings:
        found.append("cloudsql")
    if "azure.extensions" in settings:
        found.append("azure")
    return found


_MANAGED_FIX = {
    "rds": "RDS/Aurora (detected): set rds.logical_replication = 1 in the DB parameter group "
    "and reboot.",
    "cloudsql": "Cloud SQL (detected): set the cloudsql.logical_decoding flag to on (restarts "
    "the instance).",
    "azure": "Azure Database for PostgreSQL Flexible Server (detected): set the wal_level server "
    "parameter to LOGICAL and restart.",
}


def _managed_fix_suffix(ctx: Context) -> str:
    """The managed-service part of the CDC001 fix: what was detected, or the list of knobs."""
    db = ctx.db
    has_rds = bool(db.query("SELECT 1 FROM pg_roles WHERE rolname = 'rds_superuser'"))
    # current_setting(name, true) also sees settings pg_settings does not list.
    probed = {
        r["name"]: r["val"]
        for r in db.query(
            "SELECT n AS name, current_setting(n, true) AS val FROM unnest(%s::text[]) AS n",
            (list(MANAGED_PROBES),),
        )
        if r["val"] is not None
    }
    managed = detect_managed({**ctx.settings, **probed}, has_rds)
    hints = " ".join(_MANAGED_FIX[m] for m in managed)
    if hints:
        return " " + hints + " Managed-service detection is best-effort."
    return (
        " On managed services the knob differs (RDS/Aurora: rds.logical_replication = 1; "
        "Cloud SQL: cloudsql.logical_decoding; Azure Flexible: wal_level parameter); "
        "none was detected here."
    )


def _replica_on_19(ctx: Context) -> Finding:
    """wal_level = replica on PostgreSQL 19: decoding is on only while a logical slot exists.

    Measured on 19.0: effective_wal_level reads 'replica' with no logical slot and 'logical' from
    the moment pg_create_logical_replication_slot() returns; a pgoutput slot decodes; after the
    last logical slot is dropped it falls back to 'replica' within milliseconds on an idle server.
    """
    effective = ctx.settings.get("effective_wal_level", "")
    if effective == "logical":
        state = (
            "effective_wal_level is 'logical' right now, because a logical replication slot exists."
        )
    elif effective:
        state = (
            f"effective_wal_level is '{effective}' right now: no logical replication slot "
            "exists, so logical decoding is off and the server writes no logical-level WAL."
        )
    else:
        state = "effective_wal_level could not be read."
    detail = (
        f"wal_level = 'replica'. {state} PostgreSQL 19 switches logical decoding on when the "
        "first logical slot is created, so a connector can still create its slot. It switches "
        "logical decoding off again, asynchronously, after the last logical slot is dropped or "
        "invalidated, and that invalidates logical slots on standbys. A connector or tool that "
        "checks wal_level itself may refuse to start; connector documentation lists "
        "wal_level = logical as a prerequisite."
    )
    fix = (
        "Set wal_level = logical (ALTER SYSTEM SET wal_level = 'logical', or in "
        "postgresql.conf) and restart PostgreSQL, so logical decoding stays on whether or not a "
        "logical slot exists." + _managed_fix_suffix(ctx)
    )
    return finding(
        ctx,
        "CDC001",
        "warn",
        "wal_level",
        "wal_level is replica: logical decoding runs only while a logical slot exists",
        detail,
        fix,
    )


def wal_level_finding(ctx: Context) -> Finding:
    """CDC001. PostgreSQL 19 no longer needs wal_level = logical to decode: see _replica_on_19."""
    wal_level = ctx.settings.get("wal_level", "")
    if wal_level == "logical":
        return finding(ctx, "CDC001", "ok", "wal_level", "wal_level is logical")
    if ctx.major >= 19 and wal_level == "replica":
        return _replica_on_19(ctx)
    fix = (
        "Set wal_level = logical (ALTER SYSTEM SET wal_level = 'logical', or in "
        "postgresql.conf) and restart PostgreSQL." + _managed_fix_suffix(ctx)
    )
    if ctx.major >= 19:  # only 'minimal' is left on 19
        detail = (
            "A replication slot needs wal_level = replica or higher; with 'minimal' a logical "
            "replication slot cannot be created and no CDC consumer can start. "
            "wal_level = logical is the setting that keeps logical decoding on permanently. "
            "Changing it needs a restart."
        )
    else:
        detail = (
            "Logical decoding needs wal_level = logical; a logical replication slot cannot "
            "be created and no CDC consumer can start. Changing it needs a restart."
        )
    return finding(
        ctx,
        "CDC001",
        "fail",
        "wal_level",
        f"wal_level is '{wal_level}', not 'logical'",
        detail,
        fix,
    )


def version_findings(ctx: Context) -> list[Finding]:
    if ctx.ver_num < 130000:
        return [
            finding(
                ctx,
                "CDC010",
                "fail",
                "server_version",
                f"PostgreSQL {ctx.ver_str} is not supported by this tool (13 or newer needed)",
                "The checks use catalog columns that exist from PostgreSQL 13. No other check was "
                "run against this server.",
                "Upgrade to a supported major version, then run the check again.",
            )
        ]
    detail = f"server_version_num = {ctx.ver_num}"
    eol = _EOL.get(ctx.ver_num // 10000)
    if eol:
        detail += (
            f". PostgreSQL {ctx.ver_num // 10000} reached end of life in {eol}: it is out of "
            "community support and gets no more fixes. The checks still run against it."
        )
    return [finding(ctx, "CDC010", "info", "server_version", f"PostgreSQL {ctx.ver_str}", detail)]


def run(ctx: Context) -> list[Finding]:
    db, s = ctx.db, ctx.settings
    out = version_findings(ctx)

    # CDC001
    out.append(wal_level_finding(ctx))

    # CDC002
    max_slots = int(s["max_replication_slots"])
    used = db.one("SELECT count(*)::int AS n FROM pg_replication_slots")["n"]
    free = max_slots - used
    if free <= 0:
        sev, title = "fail", f"no free replication slots ({used} of {max_slots} in use)"
    elif free == 1:
        sev, title = "warn", f"only one free replication slot ({used} of {max_slots} in use)"
    else:
        sev, title = "ok", f"{free} free replication slots ({used} of {max_slots} in use)"
    out.append(
        finding(
            ctx,
            "CDC002",
            sev,
            "max_replication_slots",
            title,
            "A CDC connector creates its slot on first start; the slot count includes physical "
            "and logical slots and slots that are inactive."
            if sev != "ok"
            else "",
            "Raise max_replication_slots (restart required) or drop slots nobody uses with "
            "pg_drop_replication_slot()."
            if sev != "ok"
            else "",
            fix_sql=(
                f"-- {used} of {max_slots} slots are in use: this leaves two free.\n"
                f"ALTER SYSTEM SET max_replication_slots = {used + 2};",
            )
            if sev != "ok"
            else (),
            fix_kind="restart" if sev != "ok" else "",
        )
    )

    # CDC003
    max_senders = int(s["max_wal_senders"])
    active = db.one("SELECT count(*)::int AS n FROM pg_stat_replication")["n"]
    free_s = max_senders - active
    if free_s <= 0:
        out.append(
            finding(
                ctx,
                "CDC003",
                "fail",
                "max_wal_senders",
                f"no free WAL senders ({active} of {max_senders} in use)",
                "Each streaming consumer, logical or physical, holds one WAL sender for as long "
                "as it is connected; a new consumer's replication connection is refused.",
                "Raise max_wal_senders (restart required). It has to cover every walsender "
                "connection that can be open at the same time: the CDC consumers, the physical "
                "standbys and every pg_basebackup run. It is not derived from "
                "max_replication_slots, because a slot can exist without a connection.",
                fix_sql=(
                    f"-- {active} of {max_senders} WAL senders are in use: this leaves two free.\n"
                    f"ALTER SYSTEM SET max_wal_senders = {active + 2};",
                ),
                fix_kind="restart",
            )
        )
    else:
        out.append(
            finding(
                ctx,
                "CDC003",
                "ok",
                "max_wal_senders",
                f"{free_s} free WAL senders ({active} of {max_senders} in use)",
            )
        )

    # CDC004
    if s.get("max_slot_wal_keep_size") == "-1":
        out.append(
            finding(
                ctx,
                "CDC004",
                "warn",
                "max_slot_wal_keep_size",
                "max_slot_wal_keep_size is -1: a stalled slot can fill the disk",
                "With no cap the primary keeps all WAL since the oldest slot's restart_lsn, "
                "however long the consumer is gone, until the disk is full.",
                "Set max_slot_wal_keep_size to a cap sized to your disk (a reload is enough) and "
                "alert on pg_replication_slots.wal_status.",
            )
        )
    else:
        out.append(
            finding(
                ctx,
                "CDC004",
                "ok",
                "max_slot_wal_keep_size",
                f"max_slot_wal_keep_size is bounded ({_size_setting(s)})",
            )
        )

    # CDC005
    rule = ctx.profile.wal_sender_timeout
    if rule is not None and s.get("wal_sender_timeout") is not None:
        out.append(_sender_timeout_for_profile(ctx, rule))
    elif s.get("wal_sender_timeout") == "0":
        out.append(
            finding(
                ctx,
                "CDC005",
                "warn",
                "wal_sender_timeout",
                "wal_sender_timeout is 0: dead consumers are never timed out",
                "A consumer that disappeared without closing its connection keeps its WAL sender "
                "and its slot stays marked active, so a restarted consumer cannot take it over.",
                "Set wal_sender_timeout to a positive value (the default is 60s).",
            )
        )
    else:
        out.append(
            finding(ctx, "CDC005", "ok", "wal_sender_timeout", "wal_sender_timeout is positive")
        )

    out.extend(_prepared_xacts(ctx))
    out.extend(_long_xacts(ctx))
    return out


def _sender_timeout_for_profile(ctx: Context, rule: Rule) -> Finding:
    """CDC005 when --consumer names a profile with a wal_sender_timeout rule: that rule replaces
    the generic "0 is bad" reading (DMS and Datastream accept 0, Fivetran accepts only 0)."""
    spec = rule.value
    lo, hi, zero_ok = spec.get("min_ms"), spec.get("max_ms"), spec["zero_ok"]
    try:
        t = int(ctx.settings["wal_sender_timeout"])
    except ValueError:
        return finding(
            ctx, "CDC005", "ok", "wal_sender_timeout", "wal_sender_timeout could not be read"
        )
    title = ctx.profile.title
    in_range = (lo is None or t >= lo) and (hi is None or t <= hi)
    if zero_ok if t == 0 else in_range:
        return finding(
            ctx,
            "CDC005",
            "ok",
            "wal_sender_timeout",
            f"wal_sender_timeout is {t} ms, within what {title} documents",
        )
    parts = []
    if zero_ok:
        parts.append("0")
    if lo is not None or hi is not None:
        if hi == 0:
            pass  # "only 0": the zero branch above says it all
        elif lo is not None and hi is not None:
            parts.append(f"{lo} to {hi} ms")
        elif lo is not None:
            parts.append(f"at least {lo} ms")
        else:
            parts.append(f"at most {hi} ms")
    want = " or ".join(parts) if parts else "a non-zero value"
    if t == 0 or (hi is not None and t > hi):
        target = hi if (hi is not None and t > hi) else (lo or 60000)
    else:
        target = lo
    note = f" ({rule.note})" if rule.note else ""
    return finding(
        ctx,
        "CDC005",
        "warn",
        "wal_sender_timeout",
        f"wal_sender_timeout is {t} ms, {title} documents {want}",
        f"{title} expects wal_sender_timeout of {want}{note}; this server has {t} ms. "
        f"Source: {rule.source}",
        f"Set wal_sender_timeout to {target} ms"
        + (" (reload is enough)." if target is not None else "."),
        fix_sql=(
            f"ALTER SYSTEM SET wal_sender_timeout = '{target}ms';",
            "-- no restart needed\nSELECT pg_reload_conf();",
        )
        if target is not None
        else (),
        fix_kind="online" if target is not None else "",
    )


def _size_setting(s: dict[str, str]) -> str:
    return f"{s.get('max_slot_wal_keep_size')} MB"


def _prepared_xacts(ctx: Context) -> list[Finding]:
    row = ctx.db.one(
        "SELECT count(*)::int AS n,"
        " max(extract(epoch FROM clock_timestamp() - prepared))::float8 AS oldest_s"
        " FROM pg_prepared_xacts"
    )
    if row["n"]:
        return [
            finding(
                ctx,
                "CDC008",
                "warn",
                "pg_prepared_xacts",
                f"{row['n']} prepared transaction(s), oldest {format_age(row['oldest_s'])}",
                "Creating a logical replication slot waits for every running transaction, "
                "prepared ones included, and a prepared transaction stays running until it is "
                "committed or rolled back: slot creation (connector first start) hangs.",
                "COMMIT PREPARED or ROLLBACK PREPARED the transactions listed in "
                "pg_prepared_xacts, and fix whatever left them open.",
            )
        ]
    return [finding(ctx, "CDC008", "ok", "pg_prepared_xacts", "no prepared transactions")]


def _long_xacts(ctx: Context) -> list[Finding]:
    can_see = ctx.db.one(
        "SELECT (rolsuper OR pg_has_role(current_user, 'pg_read_all_stats', 'member')) AS ok"
        " FROM pg_roles WHERE rolname = current_user"
    )["ok"]
    minutes = ctx.opts.long_xact_minutes
    # Only sessions that have been assigned a transaction ID (backend_xid) are counted: creating a
    # logical slot waits for the transactions listed in the running-transactions record, and a
    # transaction that has only read (BEGIN; SELECT 1) has no ID and is not in it (measured on 13
    # to 18, scenario cdc009_read_only_xact_not_flagged). No backend_type filter: an XID held by
    # a logical replication apply worker delays slot creation exactly like a client session does,
    # and autovacuum and the other background processes hold none while they run.
    row = ctx.db.one(
        "SELECT count(*) FILTER (WHERE clock_timestamp() - xact_start"
        "                         > make_interval(secs => %s::float8))::int AS n_long,"
        " max(extract(epoch FROM clock_timestamp() - xact_start))::float8 AS oldest_s"
        " FROM pg_stat_activity"
        " WHERE backend_xid IS NOT NULL AND pid <> pg_backend_pid()"
        " AND xact_start IS NOT NULL",
        (minutes * 60.0,),
    )
    out: list[Finding] = []
    if row["n_long"]:
        out.append(
            finding(
                ctx,
                "CDC009",
                "warn",
                "pg_stat_activity",
                f"{row['n_long']} transaction(s) with a transaction ID open longer than "
                f"{minutes:g} min; oldest {format_age(row['oldest_s'])}",
                "Creating a logical slot and its consistent snapshot wait for every transaction "
                "that has been assigned a transaction ID and was open when they started, so one "
                "that has written something and stays open delays or stalls first start. A "
                "transaction that has only read has no ID, does not delay slot creation and is "
                "not counted. Only the count and the oldest age are reported.",
                "Wait for or end the long transactions before the connector first starts, and "
                "find out why they stay open.",
            )
        )
    elif can_see:
        out.append(
            finding(
                ctx,
                "CDC009",
                "ok",
                "pg_stat_activity",
                f"no transaction with an ID open longer than {minutes:g} min",
            )
        )
    if not can_see:
        out.append(
            finding(
                ctx,
                "CDC009",
                "info",
                "visibility",
                "cannot see other sessions' transactions with this role",
                "pg_stat_activity hides other sessions' xact_start and backend_xid from roles that "
                "are neither superuser nor members of pg_read_all_stats (sessions of the same "
                "role or of roles it is a member of stay visible and are still counted), so long "
                "transactions of other sessions may be missing from this check.",
                "Run the check as a role with pg_read_all_stats.",
            )
        )
    return out
