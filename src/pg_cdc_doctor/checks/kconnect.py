"""Kafka Connect checks: CDC080-CDC083 (only with --connect-url).

The connectors of the cluster come from the Connect REST API (read once by
`connect_rest.open_session` and kept in `ctx.connect`); the slots come from the database. CDC082,
the headline check, compares the position a connector has committed with the position of its slot.
Named kconnect, not connect, so it does not shadow the top-level connect module.

Direction of the comparison (measured on Debezium 3.7.1 in tests/harness_connect.py): the connector
confirms a position to the slot only after it has committed the same position as its offset, so a
healthy slot is at or behind the committed offset. A slot AHEAD of the offset (dropped and created
again) loses the changes in between: with an offset from streaming the restarted task FAILS ('no
longer available on the server'), with an offset left by the initial snapshot only it resumes
RUNNING and the topic has a silent gap. No slot at all while offsets exist makes the task fail at
its next start.
"""

from __future__ import annotations

from typing import Any

from ..connect_rest import (
    ConnectorView,
    ConnectSession,
    RestError,
    int_to_lsn,
    lsn_to_int,
    redact,
)
from ..model import Context, Finding
from ..util import format_size
from ._base import finding

_SLOTS_SQL = (
    "SELECT slot_name::text AS slot_name, plugin::text AS plugin, database::text AS database,"
    " active, temporary, confirmed_flush_lsn::text AS confirmed_flush_lsn,"
    " restart_lsn::text AS restart_lsn,"
    " pg_wal_lsn_diff({head}, restart_lsn)::bigint AS retained"
    " FROM pg_replication_slots WHERE slot_type = 'logical'"
)


def run(ctx: Context) -> list[Finding]:
    session: ConnectSession | None = ctx.connect
    if session is None:
        return []
    out = _reachable(ctx, session)
    if not session.reachable:
        return out
    # Slots are read before any offset is fetched: offsets only move forward, so a slot read
    # earlier than its offset can never look ahead of it by a race.
    slots = _slots(ctx)
    db = _database(ctx)
    connectors = [c for c in session.selected if c.is_postgres and c.dbname in (None, db)]
    out += _states(ctx, connectors, slots)
    out += _offsets(ctx, session, connectors, slots)
    out += _slot_usage(ctx, session, connectors, slots)
    return out


def _slots(ctx: Context) -> dict[str, dict[str, Any]]:
    if "connect_slots" not in ctx.facts:
        head = "pg_last_wal_replay_lsn()" if ctx.in_recovery else "pg_current_wal_lsn()"
        rows = ctx.db.query(_SLOTS_SQL.format(head=head))
        ctx.facts["connect_slots"] = {r["slot_name"]: r for r in rows}
    return ctx.facts["connect_slots"]


def _database(ctx: Context) -> str:
    if "connect_db" not in ctx.facts:
        ctx.facts["connect_db"] = ctx.db.one("SELECT current_database()::text AS d")["d"]
    return ctx.facts["connect_db"]


# ------------------------------------------------------------------------------------ CDC080


def _reachable(ctx: Context, s: ConnectSession) -> list[Finding]:
    if not s.reachable:
        return [
            finding(
                ctx,
                "CDC080",
                "fail",
                s.url,
                "Kafka Connect does not answer",
                f"{s.error}. Nothing about the running connector (state, offsets, slot owner) "
                "can be checked, and the pipeline may be down.",
                "Check --connect-url (the REST port of a Connect worker, 8083 by default), that "
                "the worker is up, and the credentials in PGCDC_CONNECT_USER and "
                "PGCDC_CONNECT_PASSWORD if the REST API needs them.",
            )
        ]
    version = s.version.get("version")
    cluster = f"Kafka Connect {version} at {s.url}" if version else f"Kafka Connect at {s.url}"
    pg = s.postgres_connectors
    if s.wanted is not None:
        view = s.all_connectors.get(s.wanted)
        if view is None:
            names = ", ".join(sorted(s.all_connectors)) or "none"
            return [
                finding(
                    ctx,
                    "CDC080",
                    "fail",
                    s.wanted,
                    f"connector '{s.wanted}' is not on the Connect cluster",
                    f"{cluster} has {len(s.all_connectors)} connector(s): {names}.",
                    "Correct --connector (names are case sensitive), or create the connector.",
                )
            ]
        if not view.is_postgres:
            return [
                finding(
                    ctx,
                    "CDC080",
                    "fail",
                    s.wanted,
                    f"connector '{s.wanted}' is not a Debezium PostgreSQL connector",
                    f"Its connector.class is '{view.klass or 'not set'}'; this tool checks "
                    "io.debezium.connector.postgresql.PostgresConnector.",
                    "Name a PostgreSQL connector, or leave --connector out to check the ones "
                    "that capture this database.",
                )
            ]
    elif not s.selected:
        return [
            finding(
                ctx,
                "CDC080",
                "warn",
                s.dbname,
                f"no Debezium PostgreSQL connector captures database '{s.dbname}'",
                f"{cluster} has {len(s.all_connectors)} connector(s), {len(pg)} of them "
                "PostgreSQL ("
                + (", ".join(f"{c.name}: {c.dbname or 'no database.dbname'}" for c in pg) or "none")
                + "). Slots in this database that no connector reads are listed by CDC083.",
                "Name the connector with --connector, or check the database.dbname of the "
                "connectors.",
            )
        ]
    out: list[Finding] = []
    if s.config_error:
        out.append(
            finding(
                ctx,
                "CDC080",
                "warn",
                s.selected[0].name,
                "the live connector configuration cannot be checked against the database",
                f"{s.config_error}. CDC060-CDC069 are skipped for this connector; its state, "
                "offsets and slot are still checked.",
                "Fix the configuration the message names (it is the one Kafka Connect holds).",
            )
        )
    if len(s.selected) > 1 and s.wanted is None:
        names = ", ".join(c.name for c in s.selected)
        out.append(
            finding(
                ctx,
                "CDC080",
                "info",
                s.dbname,
                f"{len(s.selected)} connectors capture database '{s.dbname}'",
                f"{names}. Their state, offsets and slots are all checked below; their "
                "configuration (CDC060-CDC069) is checked for one connector at a time.",
                "Pass --connector NAME to run CDC060-CDC069 on one of them.",
            )
        )
    if not out:
        out.append(
            finding(
                ctx,
                "CDC080",
                "ok",
                s.url,
                f"{cluster}: {len(s.all_connectors)} connector(s), "
                f"{len(s.selected)} checked: {', '.join(c.name for c in s.selected)}",
            )
        )
    return out


# ------------------------------------------------------------------------------------ CDC081


def _first_line(trace: str) -> str:
    line = next((ln.strip() for ln in trace.splitlines() if ln.strip()), "")
    return redact(line)[:300]


def _states(
    ctx: Context, connectors: list[ConnectorView], slots: dict[str, dict[str, Any]]
) -> list[Finding]:
    out: list[Finding] = []
    for c in connectors:
        problems: list[tuple[str, str, str]] = []  # (severity, what, trace line)
        state = c.connector_state
        if state != "RUNNING":
            problems.append(
                ("fail" if state == "FAILED" else "warn", f"connector is {state}",
                 _first_line(str((c.status.get("connector") or {}).get("trace", ""))))
            )  # fmt: skip
        for t in c.tasks:
            tstate = str(t.get("state", "UNKNOWN"))
            if tstate != "RUNNING":
                problems.append(
                    ("fail" if tstate == "FAILED" else "warn", f"task {t.get('id')} is {tstate}",
                     _first_line(str(t.get("trace", ""))))
                )  # fmt: skip
        if state == "RUNNING" and not c.tasks:
            problems.append(("warn", "connector has no tasks", ""))
        if not problems:
            out.append(
                finding(
                    ctx,
                    "CDC081",
                    "ok",
                    c.name,
                    f"connector '{c.name}' and its {len(c.tasks)} task(s) are RUNNING",
                )
            )
            continue
        severity = "fail" if any(p[0] == "fail" for p in problems) else "warn"
        slot = slots.get(c.slot)
        retains = ""
        if slot is not None and not slot["active"]:
            size = format_size(slot["retained"]) if slot["retained"] is not None else "WAL"
            retains = (
                f" Slot '{c.slot}' is not being read and holds {size}; WAL piles up on the "
                "server until the connector runs again."
            )
        what = "; ".join(p[1] for p in problems)
        traces = " ".join(f"[{p[1]}] {p[2]}" for p in problems if p[2])
        out.append(
            finding(
                ctx,
                "CDC081",
                severity,
                c.name,
                f"connector '{c.name}': {what}",
                (f"Trace (first line): {traces}." if traces else "No error trace was reported.")
                + retains,
                f"Read the full trace with GET /connectors/{c.name}/status, fix the cause, then "
                f"restart the task (POST /connectors/{c.name}/tasks/<id>/restart) or the connector "
                f"(POST /connectors/{c.name}/restart?includeTasks=true&onlyFailed=true). A "
                "PAUSED or STOPPED connector is resumed with PUT /connectors/<name>/resume.",
            )
        )
    return out


# ------------------------------------------------------------------------------------ CDC082

_NO_ENDPOINT = (400, 404, 405, 501)


def _offset_lsn(c: ConnectorView, entries) -> int | None:
    prefix = c.config.get("topic.prefix")
    mine = [e for e in entries if prefix is None or e.partition.get("server") in (None, prefix)]
    values = [e.lsn for e in mine if e.lsn is not None]
    return max(values) if values else None


def _offsets(
    ctx: Context,
    s: ConnectSession,
    connectors: list[ConnectorView],
    slots: dict[str, dict[str, Any]],
) -> list[Finding]:
    out: list[Finding] = []
    for c in connectors:
        slot = slots.get(c.slot)
        try:
            entries = s.offsets(c.name)
        except RestError as exc:
            note = (
                " Connect serves GET /connectors/{name}/offsets from Kafka 3.6 (KIP-875)."
                if exc.status in _NO_ENDPOINT
                else ""
            )
            out.append(
                finding(
                    ctx,
                    "CDC082",
                    "info",
                    c.name,
                    f"connector '{c.name}': the committed offsets could not be read",
                    f"{exc}.{note} The offset against slot comparison is skipped.",
                )
            )
            continue
        offset = _offset_lsn(c, entries)
        if offset is None:
            out.append(
                finding(
                    ctx,
                    "CDC082",
                    "ok",
                    c.name,
                    f"connector '{c.name}' has committed no offset yet; nothing to compare",
                )
            )
            continue
        out += _compare(ctx, c, slot, offset)
    return out


def _compare(
    ctx: Context, c: ConnectorView, slot: dict[str, Any] | None, offset: int
) -> list[Finding]:
    mode = (c.config.get("snapshot.mode") or "initial").lower()
    flush = (c.config.get("lsn.flush.mode") or "connector").lower()
    if (
        c.config.get("flush.lsn.source") or ""
    ).lower() == "false" and "lsn.flush.mode" not in c.config:
        flush = "manual"
    at = f"offset {int_to_lsn(offset)}"
    if slot is None:
        closed = mode == "always"
        return [
            finding(
                ctx,
                "CDC082",
                "info" if closed else "fail",
                c.slot,
                f"connector '{c.name}' has committed offsets but slot '{c.slot}' is gone",
                f"The connector's last committed position is {at}, and the slot it reads does not "
                "exist. Debezium 3.7.1 then fails the task at its next start ('The connector is "
                "trying to read change stream starting at ... but this is no longer available on "
                "the server'). If something creates a slot with that name first, the outcome is "
                "the one of a slot ahead of the offset: the changes in between are lost, and "
                "after an initial snapshot only the connector resumes without an error."
                + (
                    " snapshot.mode is 'always', so the connector reads every table again at "
                    "start, which closes the gap."
                    if closed
                    else ""
                ),
                "Do not restart the connector as it is. Re-snapshot the captured tables "
                "(snapshot.mode = always for one start, or an incremental snapshot signal), and "
                "find out what dropped the slot (a manual pg_drop_replication_slot, a failover "
                "to a standby without the slot, slot.drop.on.stop = true).",
            )
        ]
    flushed = lsn_to_int(slot["confirmed_flush_lsn"])
    if flushed is None:
        return [
            finding(
                ctx,
                "CDC082",
                "info",
                c.slot,
                f"slot '{c.slot}' has no confirmed_flush_lsn; not compared",
                "The slot reports no confirmed position (it may be invalidated).",
            )
        ]
    if flushed > offset:
        ahead = flushed - offset
        driver = flush == "connector_and_driver"
        return [
            finding(
                ctx,
                "CDC082",
                "info" if driver else "fail",
                c.slot,
                f"slot '{c.slot}' is {format_size(ahead)} ahead of connector '{c.name}'s offset",
                f"The slot confirms {slot['confirmed_flush_lsn']} to the server, the connector has "
                f"committed only {int_to_lsn(offset)}. The connector resumes from its offset, but "
                "the server starts a slot at its confirmed position, so the changes between the "
                f"two ({format_size(ahead)} of WAL) are never delivered. Measured on Debezium "
                "3.7.1: with an offset written while streaming the restarted task FAILS ('The "
                "connector is trying to read change stream starting at ... no longer available "
                "on the server'); with an offset left by the initial snapshot only it resumes "
                "RUNNING and the topic has a silent gap."
                + (
                    " lsn.flush.mode is connector_and_driver: the JDBC driver also confirms "
                    "keep-alive positions that cover WAL of no captured table, so a slot ahead of "
                    "the offset is not proof of a gap in this mode."
                    if driver
                    else ""
                ),
                "Re-snapshot the captured tables (an incremental snapshot signal, or "
                "snapshot.mode = always for one start). Find out why the slot moved without the "
                "connector (the slot was recreated, pg_replication_slot_advance, a consumer other "
                "than this connector).",
            )
        ]
    behind = offset - flushed
    return [
        finding(
            ctx,
            "CDC082",
            "ok",
            c.name,
            f"slot '{c.slot}' is at or behind connector '{c.name}'s committed offset"
            + (f" ({format_size(behind)})" if behind else ""),
        )
    ]


# ------------------------------------------------------------------------------------ CDC083


def _slot_usage(
    ctx: Context,
    s: ConnectSession,
    connectors: list[ConnectorView],
    slots: dict[str, dict[str, Any]],
) -> list[Finding]:
    db = _database(ctx)
    out: list[Finding] = []
    groups: dict[tuple[str, str, str, str], list[str]] = {}
    for c in s.postgres_connectors:
        if c.dbname != db:
            continue
        cfg_host = (c.config.get("database.hostname", ""), c.config.get("database.port", "5432"))
        groups.setdefault((db, *cfg_host, c.slot), []).append(c.name)
    for (_, host, port, slot), names in sorted(groups.items()):
        if len(names) > 1:
            out.append(
                finding(
                    ctx,
                    "CDC083",
                    "fail",
                    slot,
                    f"slot '{slot}' is used by {len(names)} connectors: {', '.join(sorted(names))}",
                    f"They all name slot.name '{slot}' on {host}:{port}, database '{db}'. A slot "
                    "can have one reader at a time, and a changing reader means each takes some "
                    "of the changes: the others never see them.",
                    "Give every connector its own slot.name (and delete the connectors you do "
                    "not need), then re-snapshot the tables whose events were split.",
                )
            )
    used = {c.slot for c in s.postgres_connectors}
    for c in connectors:
        if c.slot not in slots and c.connector_state != "RUNNING":
            out.append(
                finding(
                    ctx,
                    "CDC083",
                    "info",
                    c.slot,
                    f"slot '{c.slot}' of connector '{c.name}' does not exist yet",
                    "The connector creates it at its first start. Offsets, if the connector has "
                    "any, are judged by CDC082.",
                )
            )
    orphans = [
        r
        for r in slots.values()
        if r["database"] == db
        and not r["temporary"]
        and not r["active"]
        and r["slot_name"] not in used
    ]
    for r in sorted(orphans, key=lambda r: r["slot_name"]):
        size = (
            format_size(r["retained"]) if r["retained"] is not None else "an unknown amount of WAL"
        )
        out.append(
            finding(
                ctx,
                "CDC083",
                "warn",
                r["slot_name"],
                f"slot '{r['slot_name']}' is read by no connector and holds {size}",
                f"None of the {len(s.postgres_connectors)} Debezium PostgreSQL connector(s) on "
                f"{s.url} uses it, and nothing is reading it now. An inactive slot keeps all WAL "
                "since its restart_lsn, so the disk fills until it is dropped or read. (It may "
                "belong to a consumer outside this Connect cluster.)",
                f"If nothing needs it: SELECT pg_drop_replication_slot('{r['slot_name']}'); "
                "(this tool never runs it).",
            )
        )
    if not out:
        out.append(
            finding(
                ctx,
                "CDC083",
                "ok",
                "slots",
                "every logical slot in this database belongs to one connector; none is shared",
            )
        )
    return out
