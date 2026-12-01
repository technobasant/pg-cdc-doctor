"""Publication checks: CDC040-CDC044."""

from __future__ import annotations

import re

from ..model import Context, Finding
from ..util import quote_ident
from ._base import finding

_VARATTNO = re.compile(r":varattno (\d+)")


def _publish_list(truncate: bool) -> str:
    """The full publish list for CDC041: insert, update and delete, and truncate only when the
    publication already publishes it (the fix must not switch TRUNCATE on, see CDC039)."""
    return "insert, update, delete" + (", truncate" if truncate else "")


def _create_publication(ctx: Context, name: str) -> tuple[str, ...]:
    """CREATE PUBLICATION for CDC040, only when the tables are known: they were named with
    --tables. Without that the scope is every user table, which is not a list to publish."""
    if ctx.opts.tables is None or not ctx.scope_tables:
        return ()
    tables = ", ".join(t.sql_name for t in ctx.scope_tables)
    return (f"CREATE PUBLICATION {quote_ident(name)} FOR TABLE {tables};",)


def run(ctx: Context) -> list[Finding]:
    needs = ctx.profile.needs_publication
    if needs is not None and needs.value is False:
        # The consumer does not read a publication (DMS with pglogical or test_decoding, Striim
        # with wal2json): CDC040-CDC044 would fail a setup that is correct for it.
        return []
    out: list[Finding] = []
    if ctx.pub_missing is not None:
        out.append(
            finding(
                ctx,
                "CDC040",
                "fail",
                ctx.pub_missing,
                f"publication '{ctx.pub_missing}' does not exist",
                "A pgoutput consumer started with a missing publication fails or streams nothing.",
                f"CREATE PUBLICATION {quote_ident(ctx.pub_missing)} FOR TABLE ... as a suitably "
                "privileged role, or fix the publication name.",
                fix_sql=_create_publication(ctx, ctx.pub_missing),
                fix_kind="online" if _create_publication(ctx, ctx.pub_missing) else "",
            )
        )
        return out
    pub = ctx.publication
    if pub is None:
        return out

    for action, flag in (("insert", pub.insert), ("update", pub.update), ("delete", pub.delete)):
        if not flag:
            out.append(
                finding(
                    ctx,
                    "CDC041",
                    "warn",
                    f"{pub.name}:{action}",
                    f"publication '{pub.name}' does not publish {action}",
                    f"{action.upper()} changes never reach consumers of this publication, so a "
                    "downstream copy drifts silently.",
                    f"ALTER PUBLICATION {quote_ident(pub.name)} SET (publish = "
                    "'insert, update, delete, truncate');",
                    fix_sql=(
                        f"ALTER PUBLICATION {quote_ident(pub.name)} SET (publish = "
                        f"'{_publish_list(pub.truncate)}');",
                    ),
                    fix_kind="online",
                )
            )

    if ctx.opts.tables is not None:
        for t in ctx.scope_tables:
            covered = t.oid in ctx.pub_table_oids or (
                pub.viaroot and any(a in ctx.pub_table_oids for a in t.ancestors)
            )
            if not covered:
                out.append(
                    finding(
                        ctx,
                        "CDC044",
                        "fail",
                        t.qname,
                        f"{t.qname} is not in publication '{pub.name}'",
                        "No change events will arrive for it from this publication.",
                        f"ALTER PUBLICATION {quote_ident(pub.name)} ADD TABLE {t.sql_name};",
                        fix_sql=(
                            f"ALTER PUBLICATION {quote_ident(pub.name)} ADD TABLE {t.sql_name};",
                        ),
                        fix_kind="online",
                    )
                )

    if ctx.major >= 15 and (pub.update or pub.delete):
        out.extend(_column_lists_and_filters(ctx))
    return out


def _identity_attnums(ctx: Context, oid: int, replident: str, all_cols: dict[int, str]) -> set[int]:
    if replident == "f":
        return set(all_cols)
    if replident == "n":
        return set()
    flag = "indisreplident" if replident == "i" else "indisprimary"
    rows = ctx.db.query(
        f"SELECT indkey::int2[] AS cols FROM pg_index WHERE indrelid = %s AND {flag}", (oid,)
    )
    return {c for r in rows for c in r["cols"]} if rows else set()


def _column_lists_and_filters(ctx: Context) -> list[Finding]:
    pub = ctx.publication
    assert pub is not None
    scope = {t.oid: t for t in ctx.scope_tables}
    out: list[Finding] = []
    rows = ctx.db.query(
        "SELECT prrelid::bigint AS relid, prattrs::int2[] AS cols, prqual::text AS qual"
        " FROM pg_publication_rel WHERE prpubid = %s"
        " AND (prattrs IS NOT NULL OR prqual IS NOT NULL)",
        (pub.oid,),
    )
    for r in rows:
        t = scope.get(r["relid"])
        if t is None:
            continue
        names = {
            a["attnum"]: a["attname"]
            for a in ctx.db.query(
                "SELECT attnum::int AS attnum, attname::text AS attname FROM pg_attribute"
                " WHERE attrelid = %s AND attnum > 0 AND NOT attisdropped",
                (t.oid,),
            )
        }
        ident = _identity_attnums(ctx, t.oid, t.replident, names)
        if not ident:
            continue  # no usable identity: CDC030/CDC031 already says UPDATE/DELETE fail
        if r["cols"] is not None and t.replident == "f":
            # Measured on PostgreSQL 15, 16, 17 and 18: with REPLICA IDENTITY FULL any column list
            # makes UPDATE and DELETE fail, also a list that names every column and also on a table
            # with a primary key, so FULL is not a remedy here.
            out.append(
                finding(
                    ctx,
                    "CDC042",
                    "fail",
                    t.qname,
                    "column list on a REPLICA IDENTITY FULL table: UPDATE and DELETE will fail",
                    f"{t.qname} has REPLICA IDENTITY FULL and publication '{pub.name}' gives it a "
                    "column list while publishing updates or deletes. PostgreSQL 15 to 18 reject "
                    "UPDATE and DELETE on such a table in the application, even when the list "
                    "names every column ('Column list used by the publication does not cover the "
                    "replica identity').",
                    f"Publish the table without a column list, or give {t.sql_name} a primary key "
                    "or a unique not-null index as its replica identity (REPLICA IDENTITY DEFAULT "
                    "or USING INDEX) and name those columns in the list. REPLICA IDENTITY FULL "
                    "does not help: it fails with any column list.",
                )
            )
        elif r["cols"] is not None:
            missing = sorted(names[a] for a in ident - set(r["cols"]) if a in names)
            if missing:
                out.append(
                    finding(
                        ctx,
                        "CDC042",
                        "fail",
                        t.qname,
                        "column list omits replica identity column(s): " + ", ".join(missing),
                        f"The column list of {t.qname} in publication '{pub.name}' leaves out "
                        f"{', '.join(missing)}, which are part of the replica identity, and the "
                        "publication publishes updates or deletes. PostgreSQL rejects UPDATE and "
                        "DELETE on the table in the application.",
                        f"Add {', '.join(missing)} to the column list, or change the replica "
                        "identity.",
                    )
                )
        if r["qual"]:
            used = {int(a) for a in _VARATTNO.findall(r["qual"])}
            outside = sorted(names[a] for a in used - ident if a in names)
            if outside:
                out.append(
                    finding(
                        ctx,
                        "CDC043",
                        "fail",
                        t.qname,
                        "row filter uses column(s) outside the replica identity: "
                        + ", ".join(outside),
                        f"The row filter of {t.qname} in publication '{pub.name}' references "
                        f"{', '.join(outside)}, which are not part of the replica identity, and "
                        "the publication publishes updates or deletes. PostgreSQL rejects UPDATE "
                        "and DELETE on the table in the application.",
                        "Filter only on replica identity columns, or use REPLICA IDENTITY FULL.",
                    )
                )
    return out
