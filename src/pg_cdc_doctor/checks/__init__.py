"""Check orchestration: build the context (version, settings, publication, scope), run the areas."""

from __future__ import annotations

from typing import Any

from ..connect import Db
from ..model import Context, Finding, Options, PubInfo, TableInfo
from . import publication, role, server, slots, tables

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


def build_context(db: Db, opts: Options) -> Context:
    ver = db.one("SELECT current_setting('server_version_num')::int AS n, version() AS full")
    ver_str = db.one("SHOW server_version")["server_version"].split(" ")[0]
    ctx = Context(db=db, ver_num=ver["n"], ver_str=ver_str, opts=opts, settings={})
    if ctx.ver_num < 130000:
        ctx.unsupported = True
        ctx.scope = {"mode": "none", "description": "not evaluated: unsupported server version"}
        return ctx
    ctx.settings = {
        r["name"]: r["setting"] for r in db.query("SELECT name, setting FROM pg_settings")
    }
    ctx.all_tables = [_table(r) for r in db.query(_ALL_TABLES_SQL)]
    by_name = {t.qname: t for t in ctx.all_tables}

    pub, missing, note = _load_publication(db, opts.publication)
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
    if opts.tables is None and opts.publication is not None and pub is not None:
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
    if opts.publication is not None and pub is None:
        how += f"; publication '{opts.publication}' was not found, see CDC040"
        if opts.tables is None:
            ctx.scope_tables = list(ctx.all_tables)
            scope["mode"] = "all-user-tables"
    scope["publication_checked"] = pub.name if pub else None
    if pub is None and opts.publication is None and note:
        scope["publication_note"] = f"publication checks skipped: {note}"
    scope["description"] = f"{how}: {len(ctx.scope_tables)} table(s)"
    scope["tables"] = [t.qname for t in ctx.scope_tables]
    ctx.scope = scope
    return ctx


def run_checks(ctx: Context) -> list[Finding]:
    if ctx.unsupported:
        return server.version_findings(ctx)
    out: list[Finding] = []
    for module in (server, role, slots, tables, publication):
        out.extend(module.run(ctx))
    return out


__all__ = ["UsageError", "build_context", "run_checks"]
