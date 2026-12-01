"""Debezium cross-check: CDC060-CDC066 (only with --debezium FILE).

The connector file says what Debezium will do at start: which output plugin, which slot, which
publication, which tables, whether it creates the publication. These checks compare that with what
the server actually has. Property names, defaults and the table-filter semantics come from the
Debezium PostgreSQL connector documentation (see docs/checks.md for the version read).
"""

from __future__ import annotations

from typing import Any

from ..model import Context, Finding, TableInfo
from ..util import quote_ident
from . import failover
from ._base import finding

_MAX_LISTED = 8


def run(ctx: Context) -> list[Finding]:
    cfg = ctx.debezium
    if cfg is None:
        return []
    out: list[Finding] = []
    out += _plugin(ctx, cfg)
    out += _database(ctx, cfg)
    if cfg.plugin == "pgoutput":
        out += _publication_privileges(ctx, cfg)
        out += _publication_tables(ctx, cfg)
    else:
        for cid in ("CDC062", "CDC063"):
            out.append(
                finding(
                    ctx,
                    cid,
                    "info",
                    "plugin.name",
                    f"skipped: plugin.name is '{cfg.plugin}'; only pgoutput uses publications",
                )
            )
    out += _slot(ctx, cfg)
    out += _failover_setting(ctx, cfg)
    out += _heartbeat(ctx, cfg)
    return out


def _listed(names: list[str]) -> str:
    shown = ", ".join(names[:_MAX_LISTED])
    return shown + (f" and {len(names) - _MAX_LISTED} more" if len(names) > _MAX_LISTED else "")


# ------------------------------------------------------------------------------------ CDC060


def _plugin(ctx: Context, cfg) -> list[Finding]:
    if cfg.plugin == "pgoutput":
        return [finding(ctx, "CDC060", "ok", "plugin.name", "plugin.name is pgoutput")]
    origin = (
        "the Debezium default (plugin.name is not set)" if not cfg.plugin_set else "set explicitly"
    )
    return [
        finding(
            ctx,
            "CDC060",
            "warn",
            "plugin.name",
            f"plugin.name is '{cfg.plugin}', not pgoutput",
            f"The connector will use the output plugin '{cfg.plugin}' ({origin}). pgoutput is "
            "built into PostgreSQL 10 and later and needs nothing installed; any other plugin must "
            "be installed on the server as a library, and many managed services do not offer it. "
            "The publication checks (CDC062, CDC063) apply to pgoutput only and are skipped.",
            'Set "plugin.name": "pgoutput" (and let the connector create a new slot: an existing '
            "slot keeps the plugin it was created with, see CDC064).",
        )
    ]


# ------------------------------------------------------------------------------------ CDC061


def _database(ctx: Context, cfg) -> list[Finding]:
    connected = ctx.db.one("SELECT current_database()::text AS d")["d"]
    want = cfg.dbname
    if want is None:
        return [
            finding(
                ctx,
                "CDC061",
                "fail",
                "database.dbname",
                "database.dbname is not set",
                "The connector has no default for it and cannot start without it. This tool is "
                f"connected to database '{connected}'.",
                f'Set "database.dbname": "{connected}" if that is the database to capture.',
            )
        ]
    if want != connected:
        return [
            finding(
                ctx,
                "CDC061",
                "fail",
                "database.dbname",
                f"database.dbname is '{want}' but this check ran against '{connected}'",
                "Every other result in this report describes database "
                f"'{connected}'. A publication, slot or table in one database is not visible from "
                "another, so the connector would capture a different database than the one "
                "checked here.",
                f"Run the check with --dsn pointing at database '{want}', or correct "
                "database.dbname.",
            )
        ]
    return [finding(ctx, "CDC061", "ok", "database.dbname", f"database.dbname is '{connected}'")]


# ------------------------------------------------------------------------------------ CDC062


def _role(ctx: Context, cfg) -> dict[str, Any]:
    """The role whose privileges matter: the connector's database.user if it exists, else ours."""
    if "deb_role" in ctx.facts:
        return ctx.facts["deb_role"]
    db = ctx.db
    configured = cfg.get("database.user")
    row = None
    if configured:
        row = db.one(
            "SELECT oid::bigint AS oid, rolname::text AS name, rolsuper AS super"
            " FROM pg_roles WHERE rolname = %s",
            (configured,),
        )
    note = ""
    if not row:
        row = db.one(
            "SELECT oid::bigint AS oid, rolname::text AS name, rolsuper AS super"
            " FROM pg_roles WHERE rolname = current_user"
        )
        if configured:
            note = (
                f" database.user '{configured}' does not exist on this server, so the privileges "
                f"of the role this tool connected as ('{row['name']}') were used."
            )
    elif configured != db.one("SELECT current_user::text AS u")["u"]:
        note = f" Privileges were evaluated for database.user '{configured}'."
    can_create = db.one(
        "SELECT has_database_privilege(%s::name, current_database(), 'CREATE') AS c", (row["name"],)
    )["c"]
    out = {**row, "can_create": can_create, "note": note}
    ctx.facts["deb_role"] = out
    return out


def _not_owned(ctx: Context, role: str, tables: list[TableInfo]) -> list[str]:
    if not tables:
        return []
    rows = ctx.db.query(
        "SELECT c.oid::bigint AS oid, pg_has_role(%s::name, c.relowner, 'USAGE') AS owns"
        " FROM pg_class c WHERE c.oid::bigint = ANY(%s)",
        (role, [t.oid for t in tables]),
    )
    owns = {r["oid"]: r["owns"] for r in rows}
    return [t.qname for t in tables if not owns.get(t.oid, False)]


def _publication_privileges(ctx: Context, cfg) -> list[Finding]:
    mode, name = cfg.autocreate_mode, cfg.publication_name
    pub = ctx.publication
    role = _role(ctx, cfg)
    who, note = role["name"], role["note"]
    exists = pub is not None
    ok_title = ""
    problems: list[tuple[str, str]] = []  # (short title, explanation)
    fixes: list[str] = []

    if mode == "disabled":
        if not exists:
            problems.append(
                (
                    f"publication '{name}' does not exist and autocreate is disabled",
                    "publication.autocreate.mode is 'disabled', so the connector does not create "
                    "the publication and stops with an error at start.",
                )
            )
            fixes.append(
                f"CREATE PUBLICATION {quote_ident(name)} FOR TABLE ...; as a suitably privileged "
                "role, or set publication.autocreate.mode to all_tables, filtered or no_tables."
            )
        else:
            ok_title = f"publication '{name}' exists; autocreate is disabled, so it is used as is"
    elif mode == "all_tables":
        if exists:
            ok_title = f"publication '{name}' exists; all_tables only creates it when missing"
        elif role["super"]:
            ok_title = f"publication '{name}' will be created FOR ALL TABLES by superuser '{who}'"
        else:
            problems.append(
                (
                    f"publication '{name}' is missing and role '{who}' is not a superuser",
                    "all_tables mode runs CREATE PUBLICATION ... FOR ALL TABLES when the "
                    "publication is missing, and PostgreSQL allows that to superusers only.",
                )
            )
            fixes.append(
                "Create the publication once as a superuser (CREATE PUBLICATION "
                f"{quote_ident(name)} FOR ALL "
                "TABLES, or FOR TABLE ...), or use publication.autocreate.mode = filtered with a "
                "role that owns the captured tables."
            )
    elif mode == "no_tables":
        if exists:
            ok_title = f"publication '{name}' exists; no_tables only creates it when missing"
        elif role["super"] or role["can_create"]:
            ok_title = f"publication '{name}' will be created empty by '{who}'"
        else:
            problems.append(
                (
                    f"publication '{name}' is missing and role '{who}' cannot create it",
                    "CREATE PUBLICATION needs the CREATE privilege on the database.",
                )
            )
            fixes.append(
                f"GRANT CREATE ON DATABASE <db> TO {quote_ident(who)}; or create the publication."
            )
    else:  # filtered
        if exists and pub.alltables:
            problems.append(
                (
                    f"publication '{name}' is FOR ALL TABLES and filtered mode must alter it",
                    f"filtered mode runs ALTER PUBLICATION {quote_ident(name)} SET TABLE ... at "
                    "start, which PostgreSQL refuses for a FOR ALL TABLES publication.",
                )
            )
            fixes.append(
                f"Use another publication.name, drop '{name}' and let the connector recreate it, "
                "or set publication.autocreate.mode to all_tables or disabled."
            )
        else:
            if exists:
                owns_pub = ctx.db.one(
                    "SELECT pg_has_role(%s::name, pubowner, 'USAGE') AS o"
                    " FROM pg_publication WHERE oid = %s",
                    (who, pub.oid),
                )["o"]
                if not (role["super"] or owns_pub):
                    problems.append(
                        (
                            f"role '{who}' does not own publication '{name}'",
                            "filtered mode runs ALTER PUBLICATION ... SET TABLE at every start, "
                            "and ALTER PUBLICATION requires owning the publication.",
                        )
                    )
                    fixes.append(
                        f"ALTER PUBLICATION {quote_ident(name)} OWNER TO {quote_ident(who)}; "
                        "as a superuser."
                    )
            elif not (role["super"] or role["can_create"]):
                problems.append(
                    (
                        f"publication '{name}' is missing and role '{who}' cannot create it",
                        "CREATE PUBLICATION needs the CREATE privilege on the database.",
                    )
                )
                fixes.append(f"GRANT CREATE ON DATABASE <db> TO {quote_ident(who)};")
            if not role["super"]:
                # Measured on PostgreSQL 13, 16, 17 and 18: ALTER PUBLICATION ... SET TABLE needs
                # ownership of every table in the new list, also those already published.
                foreign = _not_owned(ctx, who, ctx.checkable_tables)
                if foreign:
                    problems.append(
                        (
                            f"role '{who}' does not own {len(foreign)} captured table(s)",
                            f"Not owned: {_listed(foreign)}. CREATE PUBLICATION ... FOR TABLE and "
                            "ALTER PUBLICATION ... SET TABLE both require owning every table in "
                            "the list, and filtered mode runs one of them at every start.",
                        )
                    )
                    fixes.append(
                        "Run the connector as the owner of the captured tables, or create the "
                        "publication yourself and use publication.autocreate.mode = disabled."
                    )
            if not problems:
                verb = "alter" if exists else "create"
                ok_title = f"filtered mode can {verb} publication '{name}' as '{who}'"

    if problems:
        title = (
            problems[0][0]
            if len(problems) == 1
            else f"{len(problems)} publication prerequisites are not met"
        )
        detail = " ".join(f"{t}: {d}" for t, d in problems) if len(problems) > 1 else problems[0][1]
        return [finding(ctx, "CDC062", "fail", name, title, detail + note, " ".join(fixes))]
    return [finding(ctx, "CDC062", "ok", name, ok_title)]


# ------------------------------------------------------------------------------------ CDC063


def _publication_tables(ctx: Context, cfg) -> list[Finding]:
    mode, name = cfg.autocreate_mode, cfg.publication_name
    pub = ctx.publication
    captured = ctx.scope_tables
    out: list[Finding] = []
    if not captured:
        return [
            finding(
                ctx,
                "CDC063",
                "warn",
                "table.include.list",
                "the connector's schema/table filters match no table in this database",
                "Resolved with the Debezium rules (comma separated regular expressions, full "
                "match against schema.table, case insensitive; schema filter and table filter "
                "both apply). Nothing would be captured.",
                "Check table.include.list, table.exclude.list, schema.include.list and "
                "schema.exclude.list against \\dt output; remember the pattern matches the whole "
                "'schema.table' name.",
            )
        ]
    if pub is None:
        if mode == "no_tables":
            return [
                finding(
                    ctx,
                    "CDC063",
                    "fail",
                    name,
                    f"no_tables creates '{name}' empty: {len(captured)} captured table(s) are "
                    "not published",
                    "Debezium creates the publication without tables in no_tables mode and does "
                    "not add any, so the connector receives no change events.",
                    f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE ...; after it is created, "
                    "or use filtered mode.",
                )
            ]
        if mode == "disabled":
            return [
                finding(
                    ctx,
                    "CDC063",
                    "info",
                    name,
                    f"publication '{name}' does not exist, so there is nothing to compare "
                    "(see CDC062)",
                )
            ]
        return [
            finding(
                ctx,
                "CDC063",
                "ok",
                name,
                f"the connector creates '{name}' for {len(captured)} captured table(s) at start",
            )
        ]

    oids = ctx.pub_table_oids
    missing = [
        t
        for t in ctx.checkable_tables
        if not (t.oid in oids or (pub.viaroot and any(a in oids for a in t.ancestors)))
    ]
    if missing:
        names = [t.qname for t in missing]
        if mode == "filtered":
            out.append(
                finding(
                    ctx,
                    "CDC063",
                    "info",
                    name,
                    f"{len(missing)} captured table(s) are not in '{name}' yet; filtered mode "
                    "adds them at start",
                    f"Not in the publication: {_listed(names)}. publication.autocreate.mode = "
                    "filtered runs ALTER PUBLICATION ... SET TABLE with the captured tables each "
                    "time the connector starts, so this resolves itself if CDC062 passes.",
                )
            )
        else:
            for t in missing:
                out.append(
                    finding(
                        ctx,
                        "CDC063",
                        "fail",
                        t.qname,
                        f"{t.qname} matches the connector filters but is not in publication "
                        f"'{name}'",
                        f"publication.autocreate.mode = {mode} never changes an existing "
                        "publication, and a pgoutput consumer only receives changes of published "
                        "tables, so no change event for this table will ever arrive.",
                        f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE {t.sql_name};",
                    )
                )
    captured_oids = {t.oid for t in captured}
    if not pub.alltables:
        extra = [
            t.qname
            for t in ctx.all_tables
            if t.oid in oids and t.oid not in captured_oids and t.relkind == "r"
        ]
        if extra:
            tail = (
                "Filtered mode removes them at start (SET TABLE)."
                if mode == "filtered"
                else "The server still sends their changes and the connector drops them."
            )
            out.append(
                finding(
                    ctx,
                    "CDC063",
                    "info",
                    name,
                    f"{len(extra)} table(s) in '{name}' are excluded by the connector filters",
                    f"{_listed(extra)}. {tail}",
                )
            )
    if not out:
        out.append(
            finding(
                ctx,
                "CDC063",
                "ok",
                name,
                f"all {len(captured)} captured table(s) are in publication '{name}'",
            )
        )
    return out


# ------------------------------------------------------------------------------------ CDC064


def _slot(ctx: Context, cfg) -> list[Finding]:
    name, plugin = cfg.slot_name, cfg.plugin
    connected = ctx.db.one("SELECT current_database()::text AS d")["d"]
    by_name = {s["slot_name"]: s for s in failover.facts(ctx)["slots"]}
    s = by_name.get(name)
    if s is None:
        return [
            finding(
                ctx,
                "CDC064",
                "ok",
                name,
                f"slot '{name}' does not exist yet; the connector creates it with plugin {plugin}",
            )
        ]
    if s["slot_type"] != "logical" or s["plugin"] != plugin:
        have = s["plugin"] or "none (it is a physical slot)"
        return [
            finding(
                ctx,
                "CDC064",
                "fail",
                name,
                f"slot '{name}' exists with plugin {have}, the connector wants {plugin}",
                "A slot keeps the output plugin it was created with. The connector does not "
                "change it and stops with an error when the plugin differs.",
                f"Choose another slot.name, or drop the slot (SELECT "
                f"pg_drop_replication_slot('{name}')) and let the connector create it; a new "
                "slot means a new snapshot or a gap in the change stream.",
            )
        ]
    findings: list[Finding] = []
    if s.get("database") not in (None, connected):
        findings.append(
            finding(
                ctx,
                "CDC064",
                "fail",
                name,
                f"slot '{name}' belongs to database '{s['database']}', not '{connected}'",
                "A logical slot is bound to the database it was created in and can be read only "
                "from that database.",
                "Choose another slot.name for this database.",
            )
        )
    if s["active"]:
        findings.append(
            finding(
                ctx,
                "CDC064",
                "warn",
                name,
                f"slot '{name}' is active: a process is streaming from it",
                "A slot can have one consumer at a time. If the connector in this file is the "
                "one running now, that is expected and nothing is wrong. If it is not, a second "
                "connector or a leftover session holds the slot and this connector's start "
                "fails with 'replication slot is active'.",
                "Nothing to do if the connector in this file is the one running. Otherwise stop "
                "the other consumer, or choose another slot.name for this connector.",
            )
        )
    if not findings:
        findings.append(
            finding(
                ctx,
                "CDC064",
                "ok",
                name,
                f"slot '{name}' exists, uses {plugin} and is free to use",
            )
        )
    return findings


# ------------------------------------------------------------------------------------ CDC065


def _failover_setting(ctx: Context, cfg) -> list[Finding]:
    want = cfg.slot_failover
    f = failover.facts(ctx)
    if ctx.major < 17:
        if want:
            return [
                finding(
                    ctx,
                    "CDC065",
                    "warn",
                    "slot.failover",
                    f"slot.failover is true but the server is PostgreSQL {ctx.ver_str}",
                    "Failover slots exist from PostgreSQL 17. The Debezium documentation says "
                    "the connector does not create a failover slot when the primary runs "
                    "PostgreSQL 16 or earlier, so the setting does nothing here and a failover "
                    "will not carry the slot.",
                    "Upgrade the server to PostgreSQL 17 or later, or remove slot.failover so the "
                    "file does not promise what the server cannot do.",
                )
            ]
        return [
            finding(
                ctx,
                "CDC065",
                "ok",
                "slot.failover",
                f"slot.failover is not set and PostgreSQL {ctx.ver_str} has no failover slots",
            )
        ]
    slot = next((s for s in f["slots"] if s["slot_name"] == cfg.slot_name), None)
    if want and slot is not None and slot["slot_type"] == "logical" and not slot["failover"]:
        return [
            finding(
                ctx,
                "CDC065",
                "warn",
                cfg.slot_name,
                f"slot.failover is true but slot '{cfg.slot_name}' already exists with "
                "failover = false",
                "slot.failover tells the connector whether to create the slot as a failover "
                "slot; it does not alter a slot that exists, so this one is not synchronized to "
                "standbys.",
                failover.enable_in_place_fix(cfg.slot_name)
                + f" Dropping slot '{cfg.slot_name}' and letting the connector recreate it with "
                "slot.failover = true is the last resort (new snapshot or a gap).",
            )
        ]
    if f["has_standbys"] and not want:
        return [
            finding(
                ctx,
                "CDC065",
                "warn",
                "slot.failover",
                "slot.failover is not true but the primary has a physical standby",
                f"The primary has {f['walsenders']} physical replication client(s) and "
                f"{len(f['physical_slots'])} physical slot(s). Without slot.failover the "
                "connector creates an ordinary slot that is not synchronized to the standby, so "
                "after a failover the connector has no slot on the new primary.",
                'Set "slot.failover": "true" (takes effect when the connector creates the slot), '
                "and name the standby's physical slot in synchronized_standby_slots (CDC052).",
            )
        ]
    return [
        finding(
            ctx,
            "CDC065",
            "ok",
            "slot.failover",
            "slot.failover is true" if want else "slot.failover is not set and no standby exists",
        )
    ]


# ------------------------------------------------------------------------------------ CDC066


def _heartbeat(ctx: Context, cfg) -> list[Finding]:
    ms = cfg.heartbeat_ms
    if ms > 0:
        return [finding(ctx, "CDC066", "ok", "heartbeat.interval.ms", f"heartbeat every {ms} ms")]
    return [
        finding(
            ctx,
            "CDC066",
            "warn",
            "heartbeat.interval.ms",
            "heartbeat.interval.ms is "
            + ("0" if cfg.get("heartbeat.interval.ms") else "not set")
            + ": no heartbeat messages",
            "The Debezium documentation: heartbeat messages are needed when many updates happen "
            "in the tracked database but few relate to the captured tables; the connector then "
            "rarely emits events, never sends the latest LSN back, and the server keeps WAL that "
            "was already processed. The default is 0 (no heartbeat).",
            'Set "heartbeat.interval.ms" to a positive value such as 10000.',
        )
    ]
