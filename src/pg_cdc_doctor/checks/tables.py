"""Table checks: CDC030-CDC035, CDC045."""

from __future__ import annotations

from ..model import Context, Finding, TableInfo
from ..util import quote_ident
from ._base import finding

_CONSEQUENCE = (
    "once the table is in a publication that publishes updates or deletes, UPDATE and DELETE on "
    'it fail in the application with: cannot update table "{t}" because it does not have a '
    'replica identity and publishes updates, and cannot delete from table "{t}" because it does '
    "not have a replica identity and publishes deletes. INSERT keeps working. This breaks the "
    "product's writes, not only CDC."
)


def _identity_full(sql_name: str) -> str:
    return (
        "-- A primary key is the better fix: FULL writes the whole old row to WAL on every UPDATE "
        "and DELETE.\n"
        f"ALTER TABLE {sql_name} REPLICA IDENTITY FULL;"
    )


def _identity_repair(t: TableInfo) -> str:
    """The statement for a table whose identity is NOTHING or points at a dropped index."""
    if t.has_pk:
        return f"ALTER TABLE {t.sql_name} REPLICA IDENTITY DEFAULT;"
    return _identity_full(t.sql_name)


def run(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    tabs = ctx.checkable_tables
    bad_identity = 0
    for t in tabs:
        q = t.qname
        sq = t.sql_name  # for SQL snippets
        if t.replident == "d" and not t.has_pk:
            bad_identity += 1
            out.append(
                finding(
                    ctx,
                    "CDC030",
                    "fail",
                    q,
                    "no primary key and replica identity DEFAULT: UPDATE and DELETE will fail "
                    "once published",
                    f"{q} has no primary key and its replica identity is DEFAULT, so "
                    + _CONSEQUENCE.format(t=t.name),
                    f"Add a primary key, or ALTER TABLE {sq} REPLICA IDENTITY USING INDEX "
                    "<unique not-null index>, or as a last resort "
                    f"ALTER TABLE {sq} REPLICA IDENTITY FULL.",
                    fix_sql=(_identity_full(sq),),
                    fix_kind="online",
                )
            )
        elif t.replident == "n":
            bad_identity += 1
            out.append(
                finding(
                    ctx,
                    "CDC031",
                    "fail",
                    q,
                    "replica identity NOTHING: UPDATE and DELETE will fail once published",
                    f"{q} has REPLICA IDENTITY NOTHING, so " + _CONSEQUENCE.format(t=t.name),
                    f"ALTER TABLE {sq} REPLICA IDENTITY DEFAULT (needs a primary key), "
                    "USING INDEX <index>, or FULL.",
                    fix_sql=(_identity_repair(t),),
                    fix_kind="online",
                )
            )
        elif t.replident == "i" and not t.has_replident_index:
            # REPLICA IDENTITY USING INDEX, then the index was dropped: relreplident stays 'i' but
            # no index has indisreplident, and the table behaves like NOTHING (measured on 13-18).
            bad_identity += 1
            out.append(
                finding(
                    ctx,
                    "CDC031",
                    "fail",
                    q,
                    "replica identity USING INDEX, but the index is gone: behaves like NOTHING",
                    f"{q} has REPLICA IDENTITY USING INDEX, but no index is marked as its replica "
                    "identity any more (the index was dropped). It behaves like REPLICA IDENTITY "
                    "NOTHING, so " + _CONSEQUENCE.format(t=t.name),
                    f"ALTER TABLE {sq} REPLICA IDENTITY DEFAULT (needs a primary key), "
                    "USING INDEX <index>, or FULL.",
                    fix_sql=(_identity_repair(t),),
                    fix_kind="online",
                )
            )
        elif t.replident == "f":
            out.append(
                finding(
                    ctx,
                    "CDC032",
                    "info",
                    q,
                    "replica identity FULL: larger WAL, complete before-images",
                    "Every UPDATE and DELETE logs the whole old row, which raises WAL volume; "
                    "consumers receive complete before-images.",
                    "Nothing to do if the cost is acceptable; a primary key with the default "
                    "identity is cheaper when consumers do not need full before-images.",
                )
            )
        if t.replident in ("d", "i") and t.toastable:
            out.append(
                finding(
                    ctx,
                    "CDC033",
                    "info",
                    q,
                    "unchanged TOASTed values arrive without their value on UPDATE",
                    f"{q} has columns of TOAST-able types (text, jsonb, bytea, ...) and replica "
                    "identity DEFAULT/INDEX: when an UPDATE leaves such a value unchanged it is "
                    "not written to WAL, so the change event has no value for the column "
                    "(Debezium emits a placeholder).",
                    f"If consumers need the value on every update: ALTER TABLE {sq} REPLICA "
                    "IDENTITY FULL, or merge with the previous state downstream.",
                )
            )
        if t.persistence == "u":
            out.append(
                finding(
                    ctx,
                    "CDC034",
                    "fail",
                    q,
                    "unlogged table: never replicated",
                    f"{q} is UNLOGGED. Unlogged tables are not WAL-logged, so no change events "
                    "will ever arrive for it.",
                    f"ALTER TABLE {sq} SET LOGGED (rewrites the table), or leave it out of the "
                    "captured set.",
                    fix_sql=(
                        "-- Rewrites the whole table and holds an ACCESS EXCLUSIVE lock while it "
                        "does.\n"
                        f"ALTER TABLE {sq} SET LOGGED;",
                    ),
                    fix_kind="online",
                )
            )
    if not bad_identity:
        out.append(
            finding(
                ctx,
                "CDC030",
                "ok",
                f"{len(tabs)} tables",
                "every captured table has a usable replica identity",
            )
        )
    if not any(t.persistence == "u" for t in tabs):
        out.append(
            finding(ctx, "CDC034", "ok", f"{len(tabs)} tables", "no unlogged table in scope")
        )

    out.extend(_partitioned(ctx))
    out.extend(_generated(ctx))
    return out


def _partitioned(ctx: Context) -> list[Finding]:
    pub = ctx.publication
    if pub is None or pub.viaroot:
        return []
    roots = [t for t in ctx.all_tables if t.relkind == "p" and not t.ispartition]
    if ctx.opts.tables is not None:
        listed = {f"{s}.{n}" for s, n in ctx.opts.tables}
        roots = [t for t in roots if t.qname in listed]
    if not pub.alltables:
        covered = {
            r["relid"]
            for r in ctx.db.query(
                "SELECT prrelid::bigint AS relid FROM pg_publication_rel WHERE prpubid = %s",
                (pub.oid,),
            )
        }
        if ctx.major >= 15:
            ns = {
                r["nsp"]
                for r in ctx.db.query(
                    "SELECT pnnspid::bigint AS nsp FROM pg_publication_namespace"
                    " WHERE pnpubid = %s",
                    (pub.oid,),
                )
            }
            if ns:
                for r in ctx.db.query(
                    "SELECT c.oid::bigint AS oid FROM pg_class c"
                    " WHERE c.relkind = 'p' AND c.relnamespace::bigint = ANY(%s)",
                    (list(ns),),
                ):
                    covered.add(r["oid"])
        roots = [t for t in roots if t.oid in covered]
    return [
        finding(
            ctx,
            "CDC035",
            "warn",
            t.qname,
            "partitioned table is published under its leaf partitions' names",
            f"{t.qname} is partitioned and publication '{pub.name}' has publish_via_partition_root"
            " = false, so changes arrive under the leaf partitions' names, not the parent's, and "
            "new partitions show up as new streams.",
            f"ALTER PUBLICATION {quote_ident(pub.name)} SET (publish_via_partition_root = true) "
            "if consumers want events under the parent's name.",
        )
        for t in roots
    ]


def _generated(ctx: Context) -> list[Finding]:
    pub = ctx.publication
    out = []
    for t in ctx.checkable_tables:
        if not t.has_generated:
            continue
        if ctx.major < 18:
            detail = (
                f"{t.qname} has generated columns. PostgreSQL {ctx.major} does not publish "
                "generated columns, so they are absent from change events."
            )
            fix = (
                "Compute the value downstream, or upgrade to 18 and publish stored generated "
                "columns."
            )
        else:
            has_list, listed = _column_list_state(ctx, t) if pub is not None else (False, [])
            if pub is not None and pub.gencols is not None and has_list:
                # With a column list the list alone decides: a stored generated column that it
                # names is published whatever publish_generated_columns says, and one it does not
                # name is not published even with publish_generated_columns = stored.
                setting = {"n": "none", "s": "stored"}.get(pub.gencols, pub.gencols)
                detail = (
                    f"{t.qname} has generated columns. Publication '{pub.name}' has a column list "
                    "for this table, so the list decides, not publish_generated_columns (now "
                    f"{setting}): "
                    + (
                        f"it names the stored generated column(s) {', '.join(listed)}, which "
                        "are published regardless of publish_generated_columns."
                        if listed
                        else "it names no stored generated column, so none is published, even "
                        "with publish_generated_columns = stored."
                    )
                    + " Virtual generated columns are never published."
                )
                fix = (
                    "Nothing to do if the list is what consumers expect; add or remove the "
                    "generated column in the column list of "
                    f"{t.sql_name} to change it."
                )
            elif pub is not None and pub.gencols is not None:
                setting = {"n": "none", "s": "stored"}.get(pub.gencols, pub.gencols)
                detail = (
                    f"{t.qname} has generated columns. Publication '{pub.name}' has "
                    f"publish_generated_columns = {setting}: "
                    + (
                        "stored generated columns are published."
                        if setting == "stored"
                        else "generated columns are not published and are absent from change "
                        "events."
                    )
                    + " Virtual generated columns are never published."
                )
                fix = (
                    "Nothing to do."
                    if setting == "stored"
                    else f"ALTER PUBLICATION {quote_ident(pub.name)} SET "
                    "(publish_generated_columns = stored) if consumers need stored generated "
                    "columns."
                )
            else:
                detail = (
                    f"{t.qname} has generated columns. On PostgreSQL 18 the publication's "
                    "publish_generated_columns setting decides whether stored generated columns "
                    "are published (default none); no publication was checked here."
                )
                fix = "Check publish_generated_columns on the publication the consumer uses."
        out.append(
            finding(
                ctx,
                "CDC045",
                "info",
                t.qname,
                "generated columns in a captured table",
                detail,
                fix,
            )
        )
    return out


def _column_list_state(ctx: Context, t) -> tuple[bool, list[str]]:
    """(the publication has a column list for this table, the stored generated columns it names).
    A partition can be published through an ancestor, so the ancestors' entries count too."""
    pub = ctx.publication
    rows = ctx.db.query(
        "SELECT ARRAY(SELECT a.attname::text FROM pg_attribute a"
        "             WHERE a.attrelid = pr.prrelid AND a.attnum = ANY(pr.prattrs)"
        "               AND a.attgenerated = 's' ORDER BY a.attnum) AS stored"
        " FROM pg_publication_rel pr"
        " WHERE pr.prpubid = %s AND pr.prrelid::bigint = ANY(%s) AND pr.prattrs IS NOT NULL",
        (pub.oid, [t.oid, *t.ancestors]),
    )
    return bool(rows), sorted({c for r in rows for c in r["stored"]})
