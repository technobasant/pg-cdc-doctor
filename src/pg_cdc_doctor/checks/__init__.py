"""Check orchestration: build the context (version, settings, publication, scope), run the areas."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import psycopg

from .. import profiles
from ..connect import Db
from ..model import Context, Finding, Options, PubInfo, TableInfo
from . import (
    consumer,
    debezium,
    failover,
    inventory,
    kconnect,
    native,
    publication,
    role,
    runtime,
    server,
    service,
    slots,
    tables,
)

if TYPE_CHECKING:
    from ..debezium import DebeziumConfig

_ALL_TABLES_SQL = """
SELECT c.oid::bigint AS oid,
       n.nspname::text AS schema,
       c.relname::text AS name,
       c.relkind::text AS relkind,
       c.relpersistence::text AS persistence,
       c.relreplident::text AS replident,
       c.relispartition AS ispartition,
       EXISTS (SELECT 1 FROM pg_index i
               WHERE i.indrelid = c.oid AND i.indisprimary) AS has_pk,
       EXISTS (SELECT 1 FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
               WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                 AND t.typstorage <> 'p') AS toastable,
       EXISTS (SELECT 1 FROM pg_attribute a
               WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                 AND a.attgenerated <> '') AS has_generated,
       EXISTS (SELECT 1 FROM pg_index i
               WHERE i.indrelid = c.oid AND i.indisreplident) AS has_replident_index,
       has_table_privilege(c.oid, 'SELECT') AS can_select,
       ARRAY(SELECT a::oid::bigint FROM pg_partition_ancestors(c.oid) AS a
             WHERE a::oid <> c.oid) AS ancestors
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p')
  AND c.relpersistence <> 't'
  AND n.nspname <> 'information_schema'
  AND left(n.nspname, 3) <> 'pg_'
  AND NOT EXISTS (SELECT 1 FROM pg_depend d
                  WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
ORDER BY n.nspname, c.relname
"""


class UsageError(Exception):
    """Bad input that is only detectable against the database (exit code 2)."""


def _table(row: dict[str, Any]) -> TableInfo:
    return TableInfo(
        oid=row["oid"],
        schema=row["schema"],
        name=row["name"],
        relkind=row["relkind"],
        persistence=row["persistence"],
        replident=row["replident"],
        ispartition=row["ispartition"],
        has_pk=row["has_pk"],
        toastable=row["toastable"],
        has_generated=row["has_generated"],
        can_select=row["can_select"],
        has_replident_index=row["has_replident_index"],
        ancestors=tuple(row["ancestors"] or ()),
    )


def _load_publication(db: Db, name: str | None) -> tuple[PubInfo | None, str | None, str | None]:
    """Return (publication, missing_name, note)."""
    cols = {
        r["attname"]
        for r in db.query(
            "SELECT attname::text AS attname FROM pg_attribute"
            " WHERE attrelid = 'pg_publication'::regclass AND attnum > 0 AND NOT attisdropped"
        )
    }
    gen = "pubgencols::text" if "pubgencols" in cols else "NULL::text"
    base = (
        "SELECT oid::bigint AS oid, pubname::text AS name, puballtables, pubinsert, pubupdate,"
        f" pubdelete, pubtruncate, pubviaroot, {gen} AS gencols FROM pg_publication"
    )
    if name is not None:
        rows = db.query(base + " WHERE pubname = %s", (name,))
        if not rows:
            return None, name, None
    else:
        rows = db.query(base + " ORDER BY pubname")
        if len(rows) != 1:
            note = (
                "no publication exists in this database"
                if not rows
                else f"{len(rows)} publications exist ({', '.join(r['name'] for r in rows)}); "
                "pass --publication to check one"
            )
            return None, None, note
    r = rows[0]
    return (
        PubInfo(
            oid=r["oid"],
            name=r["name"],
            alltables=r["puballtables"],
            insert=r["pubinsert"],
            update=r["pubupdate"],
            delete=r["pubdelete"],
            truncate=r["pubtruncate"],
            viaroot=r["pubviaroot"],
            gencols=r["gencols"],
        ),
        None,
        None,
    )


def _system_identifier(db: Db) -> str | None:
    try:
        return db.one("SELECT system_identifier::text AS s FROM pg_control_system()")["s"]
    except psycopg.Error:
        return None


def _attach_standby(ctx: Context, standby: Db, target: str) -> None:
    if not standby.one("SELECT pg_is_in_recovery() AS r")["r"]:
        raise UsageError(
            "--standby-dsn: that server is not in recovery, so it is not a standby "
            "(did --dsn and --standby-dsn get swapped?)"
        )
    major = standby.one("SELECT current_setting('server_version_num')::int AS n")["n"] // 10000
    if major < 17:
        raise UsageError(
            f"--standby-dsn: that standby runs PostgreSQL {major}; the standby checks need "
            "PostgreSQL 17 or later (failover slots and slot synchronization do not exist before)"
        )
    mine, theirs = _system_identifier(ctx.db), _system_identifier(standby)
    if mine and theirs and mine != theirs:
        raise UsageError(
            "--standby-dsn: that server has a different system identifier than --dsn, so it is "
            "not a physical standby of that primary"
        )
    ctx.standby, ctx.standby_target = standby, target


def _apply_debezium_options(opts: Options, cfg: DebeziumConfig) -> Options:
    """--debezium decides tables, publication and slot; flags may only repeat what the file says."""
    if opts.tables is not None:
        raise UsageError(
            "--tables cannot be combined with --debezium: the connector's table.include.list, "
            "table.exclude.list and schema filters already say which tables are captured"
        )
    for flag, given, effective, prop in (
        ("--publication", opts.publication, cfg.publication_name, "publication.name"),
        ("--slot", opts.slot, cfg.slot_name, "slot.name"),
    ):
        if given is not None and given != effective:
            raise UsageError(
                f"{flag} {given!r} differs from {prop} in the connector file ({effective!r}); "
                f"drop {flag} or correct the file"
            )
    # CDC023 checks a slot named with --slot; with --debezium CDC064 owns the slot.
    pub = cfg.publication_name if cfg.plugin == "pgoutput" else None
    return replace(opts, publication=pub, slot=None)


def _select_profile(opts: Options, cfg: DebeziumConfig | None) -> profiles.ConsumerProfile:
    """--consumer decides; with --debezium and no --consumer, the debezium profile if it exists."""
    name = opts.consumer
    if cfg is not None and name == "generic" and "debezium" in profiles.PROFILES:
        name = "debezium"
    try:
        return profiles.get(name)
    except KeyError as exc:
        raise UsageError(f"--consumer: {exc.args[0]}") from None


def build_context(
    db: Db,
    opts: Options,
    standby: Db | None = None,
    debezium: DebeziumConfig | None = None,
    standby_target: str = "",
    target: Db | None = None,
) -> Context:
    ver = db.one("SELECT current_setting('server_version_num')::int AS n, version() AS full")
    ver_str = db.one("SHOW server_version")["server_version"].split(" ")[0]
    if debezium is not None:
        opts = _apply_debezium_options(opts, debezium)
    ctx = Context(db=db, ver_num=ver["n"], ver_str=ver_str, opts=opts, settings={})
    ctx.debezium = debezium
    ctx.profile = _select_profile(opts, debezium)
    ctx.target = target
    ctx.in_recovery = bool(db.one("SELECT pg_is_in_recovery() AS r")["r"])
    if ctx.ver_num < 130000:
        ctx.unsupported = True
        ctx.scope = {"mode": "none", "description": "not evaluated: unsupported server version"}
        return ctx
    if standby is not None:
        _attach_standby(ctx, standby, standby_target)
    ctx.settings = {
        r["name"]: r["setting"] for r in db.query("SELECT name, setting FROM pg_settings")
    }
    ctx.service = service.detect(ctx)
    if opts.service:  # --service wins over detection; "none" switches the service checks off
        ctx.service = None if opts.service == "none" else opts.service
        ctx.facts["service_forced"] = True
    ctx.all_tables = [_table(r) for r in db.query(_ALL_TABLES_SQL)]
    by_name = {t.qname: t for t in ctx.all_tables}

    pgoutput = debezium is None or debezium.plugin == "pgoutput"
    if pgoutput:
        pub, missing, note = _load_publication(db, opts.publication)
    else:
        pub, missing, note = None, None, None
    if debezium is not None and missing is not None:
        # The connector decides what a missing publication means (CDC062), not CDC040.
        ctx.facts["deb_publication_missing"] = missing
        missing = None
    ctx.publication, ctx.pub_missing = pub, missing
    if pub is not None:
        if pub.alltables:
            ctx.pub_table_oids = {t.oid for t in ctx.all_tables}
        else:
            ctx.pub_table_oids = {
                by_name[f"{r['schemaname']}.{r['tablename']}"].oid
                for r in db.query(
                    "SELECT schemaname::text AS schemaname, tablename::text AS tablename"
                    " FROM pg_publication_tables WHERE pubname = %s",
                    (pub.name,),
                )
                if f"{r['schemaname']}.{r['tablename']}" in by_name
            }

    scope: dict[str, Any]
    if debezium is not None:
        ctx.scope_tables = debezium.resolve(ctx.all_tables)
        how = f"tables captured by {debezium.source} (Debezium schema and table filters)"
        scope = {
            "mode": "debezium",
            "publication": opts.publication,
            "connector": debezium.source,
        }
    elif opts.tables is None and opts.publication is not None and pub is not None:
        if pub.alltables:
            ctx.scope_tables = list(ctx.all_tables)
            how = f"publication '{pub.name}' (FOR ALL TABLES: all user tables)"
        else:
            ctx.scope_tables = [t for t in ctx.all_tables if t.oid in ctx.pub_table_oids]
            how = f"tables of publication '{pub.name}'"
        scope = {"mode": "publication", "publication": pub.name}
    elif opts.tables is not None:
        wanted = [f"{s}.{t}" for s, t in opts.tables]
        unknown = [w for w in wanted if w not in by_name]
        if unknown:
            raise UsageError(
                "table(s) given with --tables not found (or not a plain/partitioned table): "
                + ", ".join(unknown)
            )
        ctx.scope_tables = [by_name[w] for w in dict.fromkeys(wanted)]
        how = "tables listed with --tables"
        scope = {"mode": "tables", "publication": opts.publication}
    else:
        ctx.scope_tables = list(ctx.all_tables)
        how = "all user tables in non-system schemas (neither --publication nor --tables given)"
        scope = {"mode": "all-user-tables", "publication": None}
    if debezium is None and opts.publication is not None and pub is None:
        how += f"; publication '{opts.publication}' was not found, see CDC040"
        if opts.tables is None:
            ctx.scope_tables = list(ctx.all_tables)
            scope["mode"] = "all-user-tables"
    scope["publication_checked"] = pub.name if pub else None
    if debezium is not None and not pgoutput:
        scope["publication_note"] = (
            f"publication checks skipped: plugin.name is {debezium.plugin}, not pgoutput"
        )
    elif pub is None and opts.publication is None and note:
        scope["publication_note"] = f"publication checks skipped: {note}"
    scope["description"] = f"{how}: {len(ctx.scope_tables)} table(s)"
    scope["tables"] = [t.qname for t in ctx.scope_tables]
    ctx.scope = scope
    return ctx


# Area by area, in the order the text report prints them. The workstream modules sit where their
# area is: service after server, runtime after slots, consumer after tables and inventory.
RUN_ORDER = (
    server,
    service,
    role,
    slots,
    runtime,
    tables,
    inventory,
    consumer,
    publication,
    failover,
    debezium,
    kconnect,
    native,
)


def run_checks(ctx: Context) -> list[Finding]:
    if ctx.unsupported:
        return server.version_findings(ctx)
    out: list[Finding] = []
    for module in RUN_ORDER:
        out.extend(module.run(ctx))
    return out


__all__ = ["UsageError", "build_context", "run_checks"]
