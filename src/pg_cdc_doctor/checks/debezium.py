"""Debezium cross-check: CDC060-CDC069 (with --debezium FILE or the live config of --connect-url).

The connector file says what Debezium will do at start: which output plugin, which slot, which
publication, which tables, whether it creates the publication. These checks compare that with what
the server actually has. Property names, defaults and the table-filter semantics come from the
Debezium PostgreSQL connector documentation (see docs/checks.md for the version read).
"""

from __future__ import annotations

import re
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
    out += _heartbeat_action(ctx, cfg)
    out += _signal_table(ctx, cfg)
    out += _incremental_snapshot_keys(ctx, cfg)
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
    if cfg.lsn_flush_mode == "manual":
        return [
            finding(
                ctx,
                "CDC066",
                "warn",
                "lsn.flush.mode",
                "lsn.flush.mode is manual: the connector never advances the slot",
                "The Debezium documentation: in manual mode LSN flushing is managed externally "
                "and the connector does not flush the LSN; without an external mechanism WAL "
                "accumulates on the server until the disk is full. A heartbeat does not change "
                "that, because the connector does not confirm the LSN it reads."
                + (
                    ""
                    if cfg.get("lsn.flush.mode")
                    else " (The setting comes from the deprecated flush.lsn.source = false.)"
                ),
                'Set "lsn.flush.mode": "connector" (the default) unless something else confirms '
                "the slot's position, and watch that process (CDC026 and the retained WAL of the "
                "slot show whether it works).",
            )
        ]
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


# ------------------------------------------------------------------------------------ CDC067

_IDENT = r'(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)'
_ACTION = re.compile(
    rf"^\s*(?P<verb>insert\s+into|update|delete\s+from)\s+(?:only\s+)?"
    rf"(?P<name>{_IDENT}(?:\s*\.\s*{_IDENT})?)",
    re.IGNORECASE,
)
_VERB_PRIVILEGE = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE"}


def _unquote(ident: str) -> str:
    """A SQL identifier as PostgreSQL reads it: quoted verbatim, unquoted folded to lower case."""
    if ident.startswith('"'):
        return ident[1:-1].replace('""', '"')
    return ident.lower()


def parse_action_query(sql: str) -> tuple[str, str | None, str] | None:
    """(verb, schema or None, table) of an INSERT, UPDATE or DELETE statement, else None."""
    m = _ACTION.match(sql)
    if not m:
        return None
    parts = [_unquote(p) for p in re.findall(_IDENT, m.group("name"))]
    verb = m.group("verb").split()[0].lower()
    return (verb, parts[0], parts[1]) if len(parts) == 2 else (verb, None, parts[0])


def _table_row(ctx: Context, role: str, schema: str, name: str) -> dict[str, Any]:
    rows = ctx.db.query(
        "SELECT c.oid::bigint AS oid, n.nspname::text AS schema, c.relname::text AS name,"
        " has_table_privilege(%s::name, c.oid, 'INSERT') AS can_insert,"
        " has_table_privilege(%s::name, c.oid, 'UPDATE') AS can_update,"
        " has_table_privilege(%s::name, c.oid, 'DELETE') AS can_delete"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')",
        (role, role, role, schema, name),
    )
    return rows[0] if rows else {}


def _in_publication(ctx: Context, cfg, oid: int, qname: str) -> tuple[bool | None, str]:
    """Whether pgoutput will send changes of this table: (True/False, why) or (None, why) when
    this tool cannot tell. Only meaningful for pgoutput."""
    mode, name = cfg.autocreate_mode, cfg.publication_name
    pub = ctx.publication
    if pub is not None:
        if mode == "filtered":
            # the connector rewrites the publication from its table filters at every start
            captured = any(t.oid == oid for t in ctx.scope_tables)
            return captured, (
                f"publication.autocreate.mode is filtered, so '{name}' is rebuilt from "
                "table.include.list at every start"
            )
        member = pub.alltables or oid in ctx.pub_table_oids
        return member, f"publication '{name}' ({'FOR ALL TABLES' if pub.alltables else 'listed'})"
    if mode == "all_tables":
        return True, f"the connector creates '{name}' FOR ALL TABLES"
    if mode == "filtered":
        captured = any(t.oid == oid for t in ctx.scope_tables)
        return captured, "filtered mode creates the publication from table.include.list"
    if mode == "no_tables":
        return False, f"no_tables creates '{name}' empty"
    return None, f"publication '{name}' does not exist (CDC062)"


def _heartbeat_action(ctx: Context, cfg) -> list[Finding]:
    query = cfg.heartbeat_action_query
    if query is None:
        return []
    subject = "heartbeat.action.query"
    parsed = parse_action_query(query)
    if parsed is None:
        return [
            finding(
                ctx,
                "CDC067",
                "info",
                subject,
                "heartbeat.action.query is not an INSERT, UPDATE or DELETE on one table; "
                "not checked",
                "This tool reads the target table from INSERT INTO, UPDATE and DELETE FROM "
                "statements only (the Debezium documentation's example is an INSERT into a "
                "heartbeat table).",
            )
        ]
    verb, schema, table = parsed
    qualified = f"{schema or 'public'}.{table}"
    role = _role(ctx, cfg)
    who, note = role["name"], role["note"]
    row = _table_row(ctx, who, schema or "public", table)
    findings: list[Finding] = []
    if not row:
        where = "" if schema else " (a name without a schema is looked up in public)"
        return [
            finding(
                ctx,
                "CDC067",
                "fail",
                qualified,
                f"the heartbeat table {qualified} does not exist",
                f"heartbeat.action.query runs '{verb}' on {qualified}{where}. The table is not in "
                "this database, so the statement fails each time the heartbeat runs. Debezium "
                "3.7.1 logs 'Could not execute heartbeat action query' and the task stays "
                "RUNNING, so the heartbeat silently does nothing." + note,
                f"Create the table (a heartbeat table needs one writable column), grant "
                f"'{who}' write access and publish it, or correct the name in the query.",
            )
        ]
    priv = _VERB_PRIVILEGE[verb]
    writable = row[f"can_{verb}"]
    sql_name = f"{quote_ident(row['schema'])}.{quote_ident(row['name'])}"
    if not writable:
        findings.append(
            finding(
                ctx,
                "CDC067",
                "fail",
                qualified,
                f"role '{who}' lacks the {priv} privilege on the heartbeat table {qualified}",
                f"heartbeat.action.query runs '{verb}' on it with the connector's role, so the "
                "statement fails each time the heartbeat runs. Debezium 3.7.1 logs 'Could not "
                "execute heartbeat action' (permission denied) and the task stays RUNNING, so "
                "the heartbeat silently does nothing." + note,
                f"GRANT {priv} ON TABLE {sql_name} TO {quote_ident(who)}; (as the table's owner).",
                fix_sql=(f"GRANT {priv} ON TABLE {sql_name} TO {quote_ident(who)};",),
                fix_kind="online",
            )
        )
    if cfg.heartbeat_ms <= 0:
        findings.append(
            finding(
                ctx,
                "CDC067",
                "warn",
                "heartbeat.interval.ms",
                "heartbeat.action.query is set but heartbeat.interval.ms is not positive",
                "The query runs when the connector sends a heartbeat message; with the interval "
                "at 0 or unset no heartbeat is sent and the query never runs.",
                'Set "heartbeat.interval.ms" to a positive value such as 10000.',
            )
        )
    if cfg.plugin == "pgoutput":
        published, why = _in_publication(ctx, cfg, row["oid"], qualified)
        if published is False:
            name = cfg.publication_name
            pub_missing = ctx.publication is None
            findings.append(
                finding(
                    ctx,
                    "CDC067",
                    "warn",
                    qualified,
                    f"the heartbeat table {qualified} is not published",
                    f"{why}. With pgoutput the server sends only the changes of published tables, "
                    "so the heartbeat statement's change never reaches the connector and the slot "
                    "does not advance on a database whose captured tables are quiet.",
                    (
                        f"Add {qualified} to table.include.list so the connector publishes it."
                        if cfg.autocreate_mode == "filtered"
                        else f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE {sql_name};"
                    ),
                    fix_sql=(
                        ()
                        if cfg.autocreate_mode == "filtered" or pub_missing
                        else (f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE {sql_name};",)
                    ),
                    fix_kind="" if cfg.autocreate_mode == "filtered" or pub_missing else "online",
                )
            )
    if not findings:
        findings.append(
            finding(
                ctx,
                "CDC067",
                "ok",
                qualified,
                f"heartbeat table {qualified} exists, '{who}' can {verb} it"
                + (" and it is published" if cfg.plugin == "pgoutput" else ""),
            )
        )
    return findings


# ------------------------------------------------------------------------------------ CDC068

# The signalling table of the Debezium documentation: id VARCHAR(42), type VARCHAR(32),
# data VARCHAR(2048).
_SIGNAL_COLUMNS = {"id": 42, "type": 32, "data": 2048}
_TEXT_TYPES = ("varchar", "text", "bpchar")


def _signal_target(value: str) -> tuple[str, str] | None:
    parts = [p.strip().strip('"') for p in value.split(".")]
    return (parts[-2], parts[-1]) if len(parts) >= 2 and all(parts[-2:]) else None


def _signal_table(ctx: Context, cfg) -> list[Finding]:
    value = cfg.signal_data_collection
    if value is None:
        return []
    subject = "signal.data.collection"
    target = _signal_target(value)
    if target is None:
        return [
            finding(
                ctx,
                "CDC068",
                "fail",
                subject,
                f"signal.data.collection '{value}' is not schema.table",
                "The Debezium documentation: the fully-qualified name of the signalling table, "
                "<schemaName>.<tableName>, case sensitive.",
                'Set "signal.data.collection": "public.debezium_signal" (or your schema and '
                "table).",
            )
        ]
    schema, table = target
    qualified = f"{schema}.{table}"
    row = ctx.db.query(
        "SELECT c.oid::bigint AS oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')",
        (schema, table),
    )
    if not row:
        return [
            finding(
                ctx,
                "CDC068",
                "fail",
                qualified,
                f"the signal table {qualified} does not exist",
                "signal.data.collection names a table that is not in this database (the name is "
                "case sensitive). Debezium does not create it, so ad hoc and incremental "
                "snapshots cannot be started.",
                f"CREATE TABLE {quote_ident(schema)}.{quote_ident(table)} (id VARCHAR(42) PRIMARY "
                "KEY, type VARCHAR(32) NOT NULL, data VARCHAR(2048) NULL);",
            )
        ]
    oid = row[0]["oid"]
    cols = {
        r["name"]: r
        for r in ctx.db.query(
            "SELECT a.attname::text AS name, t.typname::text AS typ, a.atttypmod::int AS typmod"
            " FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid"
            " WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped",
            (oid,),
        )
    }
    findings: list[Finding] = []
    missing = [c for c in _SIGNAL_COLUMNS if c not in cols]
    wrong = [c for c in _SIGNAL_COLUMNS if c in cols and cols[c]["typ"] not in _TEXT_TYPES]
    short = [
        f"{c} is varchar({cols[c]['typmod'] - 4}), the documentation uses varchar({n})"
        for c, n in _SIGNAL_COLUMNS.items()
        if c in cols and cols[c]["typ"] == "varchar" and 0 < cols[c]["typmod"] - 4 < n
    ]
    if missing or wrong:
        bits = [f"missing column(s): {', '.join(missing)}"] if missing else []
        bits += [f"column(s) not character types: {', '.join(wrong)}"] if wrong else []
        findings.append(
            finding(
                ctx,
                "CDC068",
                "fail",
                qualified,
                f"the signal table {qualified} does not have the id, type and data columns",
                "The Debezium signalling table has three character columns named id, type and "
                f"data. Found: {', '.join(sorted(cols)) or 'none'}; " + "; ".join(bits) + ".",
                "Recreate it as (id VARCHAR(42) PRIMARY KEY, type VARCHAR(32) NOT NULL, data "
                "VARCHAR(2048) NULL).",
            )
        )
    elif short:
        findings.append(
            finding(
                ctx,
                "CDC068",
                "warn",
                qualified,
                f"the signal table {qualified} has narrower columns than the documentation",
                "; ".join(short) + ". A longer id, type or data value is rejected by PostgreSQL "
                "when it is inserted.",
                "ALTER TABLE ... ALTER COLUMN ... TYPE varchar(n) with the documented sizes "
                "(id 42, type 32, data 2048).",
            )
        )
    if "source" not in cfg.signal_channels:
        findings.append(
            finding(
                ctx,
                "CDC068",
                "warn",
                "signal.enabled.channels",
                "signal.data.collection is set but the source channel is not enabled",
                f"signal.enabled.channels is '{','.join(cfg.signal_channels)}'. The table is read "
                "through the 'source' channel, so rows inserted into it are ignored.",
                'Add "source" to signal.enabled.channels (it is the default).',
            )
        )
    if cfg.plugin == "pgoutput":
        published, why = _in_publication(ctx, cfg, oid, qualified)
        if published is False and cfg.autocreate_mode != "filtered":
            name = cfg.publication_name
            sql_name = f"{quote_ident(schema)}.{quote_ident(table)}"
            can_fix = ctx.publication is not None
            findings.append(
                finding(
                    ctx,
                    "CDC068",
                    "fail",
                    qualified,
                    f"the signal table {qualified} is not published",
                    f"{why}. The connector reads signals from the change stream, and with pgoutput "
                    "that carries only published tables, so no signal is ever received.",
                    f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE {sql_name};",
                    fix_sql=(f"ALTER PUBLICATION {quote_ident(name)} ADD TABLE {sql_name};",)
                    if can_fix
                    else (),
                    fix_kind="online" if can_fix else "",
                )
            )
    if not findings:
        findings.append(
            finding(
                ctx,
                "CDC068",
                "ok",
                qualified,
                f"signal table {qualified} exists with id, type and data"
                + (" and is published" if cfg.plugin == "pgoutput" else ""),
            )
        )
    return findings


# ------------------------------------------------------------------------------------ CDC069


def _incremental_snapshot_keys(ctx: Context, cfg) -> list[Finding]:
    if cfg.signal_data_collection is None:
        return []
    keyless = [
        t
        for t in ctx.scope_tables
        if t.relkind in ("r", "p") and not t.has_pk and not cfg.has_surrogate_key(t)
    ]
    if not keyless:
        return [
            finding(
                ctx,
                "CDC069",
                "ok",
                "signal.data.collection",
                "every captured table has a primary key or a message.key.columns entry",
            )
        ]
    return [
        finding(
            ctx,
            "CDC069",
            "warn",
            t.qname,
            f"{t.qname} has no primary key and no message.key.columns entry",
            "The Debezium documentation: an incremental snapshot sorts each table by its primary "
            "key and reads it in chunks. Signals are configured for this connector, so an "
            f"incremental snapshot of {t.qname} has no key to chunk on unless one is named.",
            "Add a primary key, set message.key.columns for the table (for example "
            f'"{t.qname}:id"), or name the column in the surrogate-key field of the '
            "execute-snapshot signal.",
        )
        for t in keyless
    ]
