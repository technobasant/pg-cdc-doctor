"""Table inventory checks: CDC038, CDC077 (workstream WS3).

Runs after tables.py, so ctx.scope_tables is known. Both checks are single read-only SELECTs."""

from __future__ import annotations

from ..model import Context, Finding, TableInfo
from ..util import format_size
from ._base import finding

# pg_table_size is the table plus its TOAST data, free space map and visibility map, without
# indexes: what a snapshot reads. (pg_total_relation_size would add the indexes, which a snapshot
# does not read.) A partitioned parent has no storage of its own, so leaves are measured.
_SIZE_SQL = """
SELECT c.oid::bigint AS oid, pg_table_size(c.oid) AS bytes
  FROM pg_class c
 WHERE c.oid::bigint = ANY(%s::bigint[])
"""

_LO_COLUMNS_SQL = """
SELECT a.attrelid::bigint AS relid, a.attname::text AS col,
       t.typname::text AS typ, b.typname::text AS base
  FROM pg_attribute a
  JOIN pg_type t ON t.oid = a.atttypid
  LEFT JOIN pg_type b ON t.typtype = 'd' AND b.oid = t.typbasetype
 WHERE a.attrelid::bigint = ANY(%s::bigint[]) AND a.attnum > 0 AND NOT a.attisdropped
   AND (t.typname IN ('oid', 'lo') OR b.typname IN ('oid', 'lo'))
 ORDER BY a.attrelid, a.attnum
"""

_HAS_LO_SQL = "SELECT EXISTS (SELECT 1 FROM pg_largeobject_metadata) AS has_lo"


def _leaves(ctx: Context) -> tuple[list[TableInfo], list[TableInfo]]:
    """(scope tables that are published by their own storage, the leaves holding their data)."""
    scope = [t for t in ctx.scope_tables if t.persistence != "u"]
    scope_oids = {t.oid for t in scope}
    everything = {t.oid: t for t in [*ctx.all_tables, *scope]}
    leaves = [
        t
        for t in everything.values()
        if t.relkind == "r"
        and t.persistence == "p"
        and (t.oid in scope_oids or scope_oids & set(t.ancestors))
    ]
    return scope, leaves


def snapshot_size(ctx: Context) -> list[Finding]:
    """CDC038: how much data the consumer's initial snapshot has to read."""
    scope, leaves = _leaves(ctx)
    if not scope:
        return []
    sizes: dict[int, int] = {}
    if leaves:
        rows = ctx.db.query(_SIZE_SQL, [sorted(t.oid for t in leaves)])
        sizes = {int(r["oid"]): int(r["bytes"]) for r in rows}
    total = sum(sizes.get(t.oid, 0) for t in leaves)  # each leaf once, even under a parent

    def size_of(t: TableInfo) -> int:
        if t.relkind == "p":
            return sum(sizes.get(x.oid, 0) for x in leaves if t.oid in x.ancestors)
        return sizes.get(t.oid, 0)

    biggest = sorted(((size_of(t), t) for t in scope), key=lambda p: (-p[0], p[1].qname))[:5]
    listing = ", ".join(
        f"{t.qname} {format_size(n)}" + (" (with its partitions)" if t.relkind == "p" else "")
        for n, t in biggest
    )
    keep = ctx.settings.get("max_slot_wal_keep_size")
    keep_text = (
        ""
        if keep is None
        else (
            " max_slot_wal_keep_size is unlimited here."
            if keep == "-1"
            else f" max_slot_wal_keep_size is {keep} MB here."
        )
    )
    detail = (
        f"Largest: {listing}. The figure is the table plus TOAST data on disk (pg_table_size, "
        "no indexes) and includes dead space, so a snapshot may read less. Unlogged tables, "
        "which are not published, are not counted."
    )
    return [
        finding(
            ctx,
            "CDC038",
            "info",
            "scope",
            f"Initial snapshot: about {format_size(total)} across {len(scope)} "
            f"table{'s' if len(scope) != 1 else ''}",
            detail,
            "Plan the snapshot window and the slot's WAL budget for this volume." + keep_text,
        )
    ]


def large_objects(ctx: Context) -> list[Finding]:
    """CDC077: columns that point to large objects, whose contents logical replication skips."""
    scope_oids = {t.oid for t in ctx.scope_tables}
    # A partition under a scope parent is covered by the parent's finding.
    tables = [t for t in ctx.scope_tables if not scope_oids & set(t.ancestors)]
    if not tables:
        return []
    cols: dict[int, list[tuple[str, str, bool]]] = {}  # relid -> (column, type, is lo)
    for r in ctx.db.query(_LO_COLUMNS_SQL, [sorted(t.oid for t in tables)]):
        is_lo = "lo" in (r["typ"], r["base"])
        shown = r["typ"] if r["base"] is None else f"{r['typ']} over {r['base']}"
        cols.setdefault(int(r["relid"]), []).append((r["col"], shown, is_lo))
    if not cols:
        return []
    needs_check = any(not is_lo for c in cols.values() for _, _, is_lo in c)
    has_lo = bool(ctx.db.one(_HAS_LO_SQL).get("has_lo")) if needs_check else False
    out = []
    for t in sorted(tables, key=lambda x: x.qname):
        # an oid column can hold any OID: only flag it where large objects exist in the database
        hits = [(n, ty) for n, ty, is_lo in cols.get(t.oid, []) if is_lo or has_lo]
        if not hits:
            continue
        listing = ", ".join(f"{n} ({ty})" for n, ty in hits)
        out.append(
            finding(
                ctx,
                "CDC077",
                "warn",
                t.qname,
                f"{t.qname} has {len(hits)} column{'s' if len(hits) != 1 else ''} that may "
                "point to large objects",
                f"Columns: {listing}. The PostgreSQL documentation lists large objects under the "
                "restrictions of logical replication: they are not replicated, so a subscriber "
                "receives the oid values but not the contents. A column of type oid can hold "
                "any OID; it is flagged because this database has large objects. A column of "
                "type lo is always flagged.",
                "Store the data in bytea columns (the contents must be copied once), or move "
                "the large objects to the target by another route.",
            )
        )
    return out


def run(ctx: Context) -> list[Finding]:
    return [*snapshot_size(ctx), *large_objects(ctx)]
