"""Native logical replication checks: CDC070-075, CDC078, CDC079 (workstream WS5).

They run when --target-dsn names the subscriber. ctx.target is a read-only connection that goes
through the same single-SELECT guard as --dsn, so nothing here can change the subscriber. The
publisher is the server behind --dsn. The tool does not read pg_subscription.subconninfo (it is
superuser-only), so it cannot prove that a subscription points at the --dsn server; it matches a
subscription to the publisher by publication name (--publication) and by slot name (--slot).

Everything on the subscriber is keyed to the subscriber's own major version (it can differ from the
publisher's), everything on the publisher to ctx.major.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..model import ON_TARGET, Context, Finding
from ..util import format_size, quote_ident, quote_literal
from . import failover as failover_checks
from ._base import finding

# CDC079 treats a subscription as caught up when its slot is within one WAL segment of the
# publisher's current position. There is no documented limit; this is the tool's own number.
CUTOVER_LAG_BYTES = 16 * 1024**2

_STATE_NAMES = {
    "i": "initialize",
    "d": "copying data",
    "f": "copy finished",
    "s": "synchronized",
    "r": "ready",
}
_ON_TARGET = ON_TARGET
_SETTINGS = (
    "max_logical_replication_workers",
    "max_worker_processes",
    "max_sync_workers_per_subscription",
    "max_replication_slots",
    "max_active_replication_origins",
)


def _lsn(text: str | None) -> int | None:
    if not text:
        return None
    hi, _, lo = text.partition("/")
    return (int(hi, 16) << 32) | int(lo, 16)


def _qname(schema: str, name: str) -> str:
    return f"{schema}.{name}"


def _sql_name(schema: str, name: str) -> str:
    return f"{quote_ident(schema)}.{quote_ident(name)}"


def _worst(severities: list[str]) -> str:
    return "fail" if "fail" in severities else "warn" if "warn" in severities else "info"


def _size(n: int | None) -> str:
    return "unknown" if n is None else format_size(n)


# --------------------------------------------------------------------------------------- facts


def _stats_columns(tmajor: int) -> list[str]:
    """The pg_stat_subscription_stats columns the subscriber's version has (none before 15).

    15-17: apply_error_count, sync_error_count. 18 adds the confl_* counters. 19 splits the sync
    errors into sync_seq_error_count and sync_table_error_count and adds confl_update_deleted.
    """
    if tmajor < 15:
        return []
    cols = ["apply_error_count"]
    cols += (
        ["sync_seq_error_count", "sync_table_error_count"] if tmajor >= 19 else ["sync_error_count"]
    )
    if tmajor >= 18:
        cols += ["confl_insert_exists", "confl_update_origin_differs", "confl_update_exists"]
        if tmajor >= 19:
            cols.append("confl_update_deleted")
        cols += [
            "confl_update_missing",
            "confl_delete_origin_differs",
            "confl_delete_missing",
            "confl_multiple_unique_conflicts",
        ]
    return cols


def _identity_arrays(alias: str) -> str:
    """Columns of the primary key and of the replica identity index of the table `alias`."""

    def cols(flag: str) -> str:
        return (
            "array(SELECT a.attname::text FROM pg_index i JOIN pg_attribute a"
            " ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey::int2[])"
            f" WHERE i.indrelid = {alias}.oid AND i.{flag} ORDER BY a.attnum)"
        )

    return f"{cols('indisprimary')} AS pk, {cols('indisreplident')} AS ri"


def _subscriptions(ctx: Context, tmajor: int) -> list[dict[str, Any]]:
    """Every subscription of the subscriber's cluster. Columns are listed one by one:
    subconninfo is readable by superusers only, so SELECT * would fail for anyone else."""
    assert ctx.target is not None
    return ctx.target.query(
        "SELECT s.oid AS subid, s.subname::text AS name, s.subenabled AS enabled,"
        " s.subslotname::text AS slot, s.subpublications::text[] AS publications,"
        f" {'s.subbinary' if tmajor >= 14 else 'false'} AS binary,"
        f" {'s.subfailover' if tmajor >= 17 else 'false'} AS failover,"
        " (s.subdbid = (SELECT oid FROM pg_database WHERE datname = current_database())) AS here"
        " FROM pg_subscription s ORDER BY s.subname"
    )


def _select(
    ctx: Context, subs: list[dict[str, Any]], slots: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """The subscriptions under test: those of the subscriber's current database that read the
    publication (--publication) and use the slot (--slot) when those are given; with neither,
    those whose slot exists on the publisher, or all of them when none does."""
    pub = ctx.opts.publication or (ctx.publication.name if ctx.publication else None)
    chosen = [s for s in subs if s["here"]]
    if pub:
        chosen = [s for s in chosen if pub in (s["publications"] or [])]
    if ctx.opts.slot:
        chosen = [s for s in chosen if s["slot"] == ctx.opts.slot]
    if not pub and not ctx.opts.slot:
        chosen = [s for s in chosen if s["slot"] in slots] or chosen
    return chosen


def _gather(ctx: Context) -> dict[str, Any]:
    if "native" in ctx.facts:
        return ctx.facts["native"]
    tg = ctx.target
    assert tg is not None
    tmajor = int(tg.one("SELECT current_setting('server_version_num')::int AS v")["v"]) // 10000
    lsn_fn = "pg_last_wal_replay_lsn()" if ctx.in_recovery else "pg_current_wal_lsn()"
    failover_col = "failover" if ctx.major >= 17 else "NULL::boolean"
    slots = {
        r["slot_name"]: r
        for r in ctx.db.query(
            "SELECT slot_name::text AS slot_name, active, wal_status::text AS wal_status,"
            f" {failover_col} AS failover,"
            f" pg_wal_lsn_diff({lsn_fn}, restart_lsn)::bigint AS retained,"
            f" pg_wal_lsn_diff({lsn_fn}, confirmed_flush_lsn)::bigint AS lag"
            " FROM pg_replication_slots WHERE slot_type = 'logical'"
        )
    }
    all_subs = _subscriptions(ctx, tmajor)
    subs = _select(ctx, all_subs, slots)
    pub_name = ctx.opts.publication or (ctx.publication.name if ctx.publication else None)
    # One scope per subscription, or one preflight scope for the publication when the subscriber
    # has no subscription for it yet.
    scopes: list[dict[str, Any]] = [
        {"name": s["name"], "sub": s, "pubs": list(s["publications"] or [])} for s in subs
    ]
    if not scopes and pub_name:
        scopes = [{"name": None, "sub": None, "pubs": [pub_name]}]
    pub_names = sorted({p for sc in scopes for p in sc["pubs"]})

    seq_col = "puballsequences" if ctx.major >= 19 else "false"
    columns = (
        "pt.attnames::text[]"
        if ctx.major >= 15
        else "array(SELECT a.attname::text FROM pg_attribute a WHERE a.attrelid = c.oid"
        " AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = '' ORDER BY a.attnum)"
    )
    pubs: dict[str, dict[str, Any]] = {}
    pubtabs: list[dict[str, Any]] = []
    if pub_names:
        pubs = {
            r["pubname"]: r
            for r in ctx.db.query(
                "SELECT pubname::text AS pubname, pubupdate, pubdelete,"
                f" {seq_col} AS allsequences FROM pg_publication WHERE pubname = ANY(%s)",
                (pub_names,),
            )
        }
        pubtabs = ctx.db.query(
            "SELECT pt.pubname::text AS pubname, pt.schemaname::text AS schema,"
            " pt.tablename::text AS name, c.oid AS oid, c.relreplident::text AS replident,"
            f" {columns} AS columns, {_identity_arrays('c')}"
            " FROM pg_publication_tables pt JOIN pg_namespace n ON n.nspname = pt.schemaname"
            " JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = pt.tablename"
            " WHERE pt.pubname = ANY(%s) ORDER BY 2, 3",
            (pub_names,),
        )
        if ctx.opts.tables:
            wanted = set(ctx.opts.tables)
            pubtabs = [t for t in pubtabs if (t["schema"], t["name"]) in wanted]

    rows = tg.query(
        "SELECT name::text AS name, setting::text AS setting FROM pg_settings WHERE name = ANY(%s)",
        (list(_SETTINGS),),
    )
    rels: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in tg.query(
        "SELECT r.srsubid AS subid, n.nspname::text AS schema, c.relname::text AS name,"
        " c.relkind::text AS relkind, r.srsubstate::text AS state, r.srsublsn::text AS lsn"
        " FROM pg_subscription_rel r JOIN pg_class c ON c.oid = r.srrelid"
        " JOIN pg_namespace n ON n.oid = c.relnamespace ORDER BY 2, 3"
    ):
        rels[r["subid"]].append(r)
    stat_cols = _stats_columns(tmajor)
    stats = (
        {
            r["subid"]: r
            for r in tg.query(
                f"SELECT subid, {', '.join(stat_cols)} FROM pg_stat_subscription_stats"
            )
        }
        if stat_cols
        else {}
    )
    leader = " AND leader_pid IS NULL" if tmajor >= 16 else ""
    workers = {
        r["subid"]: r
        for r in tg.query(
            "SELECT subid,"
            f" (count(*) FILTER (WHERE relid IS NULL AND pid IS NOT NULL{leader}))::int AS apply,"
            " (count(*) FILTER (WHERE relid IS NOT NULL AND pid IS NOT NULL))::int AS sync"
            " FROM pg_stat_subscription GROUP BY subid"
        )
    }
    g: dict[str, Any] = {
        "tmajor": tmajor,
        "slots": slots,
        "all_subs": all_subs,
        "scopes": scopes,
        "pubs": pubs,
        "pubtabs": pubtabs,
        "settings": {r["name"]: int(r["setting"]) for r in rows},
        "rels": rels,
        "stats": stats,
        "workers": workers,
        "blockers": defaultdict(list),
        "target_tables": _target_tables(ctx, pubtabs),
        "pub_types": {},
    }
    ctx.facts["native"] = g
    return g


def _target_tables(ctx: Context, pubtabs: list[dict[str, Any]]) -> dict[tuple[str, str], Any]:
    """The published tables as the subscriber has them: columns, key columns and indexes."""
    assert ctx.target is not None
    names = sorted({(t["schema"], t["name"]) for t in pubtabs})
    if not names:
        return {}
    rows = ctx.target.query(
        "SELECT c.oid AS oid, n.nspname::text AS schema, c.relname::text AS name,"
        f" c.relkind::text AS relkind, c.relreplident::text AS replident, {_identity_arrays('c')}"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE (n.nspname, c.relname) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
        ([n[0] for n in names], [n[1] for n in names]),
    )
    out = {(r["schema"], r["name"]): {**r, "columns": {}, "indexes": []} for r in rows}
    by_oid = {r["oid"]: out[(r["schema"], r["name"])] for r in rows}
    if not by_oid:
        return out
    oids = list(by_oid)
    for a in ctx.target.query(
        "SELECT a.attrelid AS oid, a.attname::text AS name, tn.nspname::text || '.' ||"
        " t.typname::text AS type, a.attnotnull AS notnull, a.atthasdef AS hasdef,"
        " a.attidentity::text AS identity, a.attgenerated::text AS generated"
        " FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid"
        " JOIN pg_namespace tn ON tn.oid = t.typnamespace"
        " WHERE a.attrelid = ANY(%s::oid[]) AND a.attnum > 0 AND NOT a.attisdropped",
        (oids,),
    ):
        by_oid[a["oid"]]["columns"][a["name"]] = a
    for i in ctx.target.query(
        "SELECT i.indrelid AS oid, am.amname::text AS am, (i.indpred IS NOT NULL) AS partial,"
        " i.indisvalid AS valid, (i.indkey[0] <> 0) AS leading_column"
        " FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid"
        " JOIN pg_am am ON am.oid = ic.relam WHERE i.indrelid = ANY(%s::oid[])",
        (oids,),
    ):
        by_oid[i["oid"]]["indexes"].append(i)
    return out


def _scope_tables(g: dict[str, Any], sc: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[int] = set()
    out = []
    for t in g["pubtabs"]:
        if t["pubname"] in sc["pubs"] and t["oid"] not in seen:
            seen.add(t["oid"])
            out.append(t)
    return out


# ------------------------------------------------------------------------------- CDC070 capacity


def _pending_tables(g: dict[str, Any]) -> int:
    """Tables still waiting for their initial copy; every published table before the first
    subscription exists."""
    n = 0
    for sc in g["scopes"]:
        if sc["sub"] is None:
            n += len({(t["schema"], t["name"]) for t in _scope_tables(g, sc)})
        else:
            n += sum(
                1
                for r in g["rels"].get(sc["sub"]["subid"], [])
                if r["relkind"] != "S" and r["state"] != "r"
            )
    return n


def _capacity(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    if not g["scopes"]:
        return []
    s, tmajor = g["settings"], g["tmajor"]
    origin = "max_active_replication_origins" if tmajor >= 18 else "max_replication_slots"
    planned = sum(1 for sc in g["scopes"] if sc["sub"] is None)
    n_subs = len(g["all_subs"]) + planned
    n_enabled = sum(1 for x in g["all_subs"] if x["enabled"]) + planned
    pending = _pending_tables(g)
    workers, processes = s["max_logical_replication_workers"], s["max_worker_processes"]
    sync_w, origins = s["max_sync_workers_per_subscription"], s[origin]
    spare = max(1, min(sync_w, pending)) if pending else 0
    # (severity, setting, title, detail)
    problems: list[tuple[str, str, str, str]] = []
    pool = (
        "Each enabled subscription needs an apply worker and each table being copied needs a "
        "table synchronization worker, all taken from max_logical_replication_workers."
    )
    if workers < n_enabled:
        problems.append(
            (
                "fail",
                "max_logical_replication_workers",
                f"max_logical_replication_workers is {workers} for {n_enabled} enabled "
                "subscription(s)",
                f"{pool} {n_enabled - workers} subscription(s) can never start an apply worker.",
            )
        )
    elif pending and sync_w == 0:
        problems.append(
            (
                "fail",
                "max_sync_workers_per_subscription",
                f"max_sync_workers_per_subscription is 0 with {pending} table(s) still to copy",
                "No table synchronization worker can start, so the tables stay in state i "
                "(initialize) and the initial copy never begins.",
            )
        )
    elif pending and workers - n_enabled < 1:
        problems.append(
            (
                "warn",
                "max_logical_replication_workers",
                f"max_logical_replication_workers is {workers}, all taken by the apply workers "
                f"of {n_enabled} subscription(s)",
                f"{pool} No worker is left to copy the {pending} table(s) that are not ready.",
            )
        )
    if processes < workers + 1:
        problems.append(
            (
                "warn",
                "max_worker_processes",
                f"max_worker_processes is {processes}, below max_logical_replication_workers + 1 "
                f"({workers + 1})",
                "Logical replication workers are background workers and are taken from "
                "max_worker_processes; the documentation asks for at least "
                "max_logical_replication_workers + 1, and more when the server runs parallel "
                "queries or extensions that start workers.",
            )
        )
    before18 = " Before PostgreSQL 18 the origins come from max_replication_slots."
    if origins < n_subs:
        problems.append(
            (
                "fail",
                origin,
                f"{origin} is {origins} for {n_subs} subscription(s)",
                "Every subscription keeps a replication origin, so the subscriber cannot run "
                "more subscriptions than it has origins." + (before18 if tmajor < 18 else ""),
            )
        )
    elif pending and origins - n_subs < 1:
        problems.append(
            (
                "warn",
                origin,
                f"{origin} is {origins}, all taken by {n_subs} subscription(s)",
                f"Each table copy also needs an origin of its own; none is left for the "
                f"{pending} table(s) that are not ready." + (before18 if tmajor < 18 else ""),
            )
        )

    need_workers = n_enabled + spare
    targets = {
        "max_logical_replication_workers": need_workers,
        "max_worker_processes": max(processes, max(workers, need_workers) + 1),
        origin: n_subs + spare,
        "max_sync_workers_per_subscription": max(sync_w, 2),
    }
    out: list[Finding] = []
    for sev, setting, title, detail in problems:
        value = targets[setting]
        restart = setting != "max_sync_workers_per_subscription"
        sql = (f"{_ON_TARGET}\nALTER SYSTEM SET {setting} = {value};",)
        if not restart:
            sql += (f"{_ON_TARGET}; a reload is enough, no restart\nSELECT pg_reload_conf();",)
        out.append(
            finding(
                ctx,
                "CDC070",
                sev,
                setting,
                title,
                detail,
                f"On the subscriber raise {setting} to at least {value}"
                + (" and restart it." if restart else " and reload the configuration."),
                fix_sql=sql,
                fix_kind="restart" if restart else "online",
            )
        )
    if not problems:
        out.append(
            finding(
                ctx,
                "CDC070",
                "ok",
                "subscriber",
                f"the subscriber has room for {n_enabled} subscription(s) and their table syncs",
                f"max_logical_replication_workers {workers}, max_worker_processes {processes}, "
                f"max_sync_workers_per_subscription {sync_w}, {origin} {origins}.",
            )
        )
    for sc in g["scopes"]:
        g["blockers"][sc["name"]] += [p[2] for p in problems if p[0] == "fail"]
    return out


# ----------------------------------------------------------------- CDC071 and CDC072 the tables


def _table_problems(t: dict[str, Any], tt: dict[str, Any] | None) -> list[str]:
    """What makes the subscriber unable to receive this table at all (CDC071, fail)."""
    qn = _qname(t["schema"], t["name"])
    if tt is None:
        return [f"{qn} does not exist on the subscriber"]
    if tt["relkind"] not in ("r", "p"):
        kind = {"v": "a view", "m": "a materialized view", "f": "a foreign table"}.get(
            tt["relkind"], f"relation kind {tt['relkind']}"
        )
        return [f"{qn} is {kind} on the subscriber; only tables can receive changes"]
    out: list[str] = []
    published = list(t["columns"] or [])
    have = tt["columns"]
    missing = [c for c in published if c not in have]
    if missing:
        out.append(f"column(s) {', '.join(missing)} are missing on the subscriber")
    stuck = [
        c
        for c, a in have.items()
        if c not in published
        and a["notnull"]
        and not a["hasdef"]
        and not a["identity"]
        and not a["generated"]
    ]
    if stuck:
        out.append(
            f"column(s) {', '.join(stuck)} are NOT NULL without a default on the subscriber "
            "and are not published, so every INSERT fails"
        )
    return out


def _type_differences(
    ctx: Context, g: dict[str, Any], t: dict[str, Any], tt: dict[str, Any]
) -> list[str]:
    """Published columns whose type differs by name (CDC071, warn); the publisher's types are
    read once per table."""
    pub_types = g["pub_types"]
    if t["oid"] not in pub_types:
        pub_types[t["oid"]] = {
            r["name"]: r["type"]
            for r in ctx.db.query(
                "SELECT a.attname::text AS name, tn.nspname::text || '.' || ty.typname::text"
                " AS type FROM pg_attribute a JOIN pg_type ty ON ty.oid = a.atttypid"
                " JOIN pg_namespace tn ON tn.oid = ty.typnamespace"
                " WHERE a.attrelid = %s::oid AND a.attnum > 0 AND NOT a.attisdropped",
                (t["oid"],),
            )
        }
    out = []
    for c in t["columns"] or []:
        mine, theirs = tt["columns"].get(c), pub_types[t["oid"]].get(c)
        if mine and theirs and mine["type"] != theirs:
            out.append(f"{c} is {theirs} on the publisher and {mine['type']} on the subscriber")
    return out


def _identity_problem(
    t: dict[str, Any], tt: dict[str, Any], tmajor: int, pub: dict[str, Any]
) -> tuple[str, str] | None:
    """CDC072 for one table, or None. It matters only when the publication sends UPDATE or
    DELETE."""
    qn = _qname(t["schema"], t["name"])
    if not (pub.get("pubupdate") or pub.get("pubdelete")):
        return None
    # The subscriber's own key: its replica identity index, else its primary key. The apply
    # worker falls back to the primary key on every supported version (logicalrep_rel_open:
    # "fallback to PK if no replica identity"), also when the replica identity is FULL or
    # NOTHING; 16 adds other usable indexes for a FULL publisher table (below).
    own = {"d": tt["pk"], "i": tt["ri"]}.get(tt["replident"], []) or tt["pk"]
    if t["replident"] == "f":
        if own:
            return None
        # 16 documents B-tree candidates; 17 adds hash ("must be btree or hash").
        ams = ("btree", "hash") if tmajor >= 17 else ("btree",)
        usable = any(
            i["valid"] and not i["partial"] and i["leading_column"] and i["am"] in ams
            for i in tt["indexes"]
        )
        if tmajor >= 16 and usable:
            return None
        return (
            "warn",
            f"{qn} has no index the apply worker can use: every UPDATE and DELETE scans the whole "
            "table on the subscriber",
        )
    pub_key = {"d": t["pk"], "i": t["ri"]}.get(t["replident"], [])
    if not pub_key:
        return None  # the publisher has no identity either; CDC030 reports that
    sub_key = own
    if not sub_key:
        return (
            "fail",
            f"{qn} has no primary key or replica identity index on the subscriber: the first "
            "UPDATE or DELETE stops the subscription",
        )
    outside = [c for c in sub_key if c not in pub_key]
    if outside:
        return (
            "fail",
            f"{qn} identifies rows on the subscriber by {', '.join(sub_key)}, which includes "
            f"{', '.join(outside)}; the publisher's replica identity ({', '.join(pub_key)}) does "
            "not send it, so the first UPDATE or DELETE stops the subscription",
        )
    return None


def _tables(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    seen: set[str] = set()
    n71 = n72 = 0
    bad71 = bad72 = False
    for sc in g["scopes"]:
        binary = bool(sc["sub"] and sc["sub"]["binary"])
        for t in _scope_tables(g, sc):
            qn = _qname(t["schema"], t["name"])
            tt = g["target_tables"].get((t["schema"], t["name"]))
            first = qn not in seen  # several subscriptions may read the same table
            seen.add(qn)
            n71 += first
            problems = _table_problems(t, tt)
            diffs = [] if problems or tt is None else _type_differences(ctx, g, t, tt)
            if problems or diffs:
                sev = "fail" if problems or binary else "warn"
                lines = problems + diffs
                if diffs:
                    lines.append(
                        "this subscription uses binary = true, which needs identical types"
                        if binary
                        else "a text-format subscription converts a value when its text parses "
                        "in the subscriber's type"
                    )
                if first:
                    bad71 = True
                    out.append(
                        finding(
                            ctx,
                            "CDC071",
                            sev,
                            qn,
                            problems[0] if problems else f"{qn}: column types differ",
                            "; ".join(lines) + ".",
                            "Create the table on the subscriber with the published columns "
                            f"(pg_dump --schema-only -t {_sql_name(t['schema'], t['name'])} on "
                            "the publisher prints the definition); the schema is not replicated.",
                        )
                    )
                if sev == "fail":
                    g["blockers"][sc["name"]].append(f"{qn}: {lines[0]}")
            if tt is None or problems:
                continue
            n72 += first
            ident = _identity_problem(t, tt, g["tmajor"], g["pubs"].get(t["pubname"], {}))
            if not ident:
                continue
            sev, text = ident
            if first:
                bad72 = True
                full = t["replident"] == "f"
                out.append(
                    finding(
                        ctx,
                        "CDC072",
                        sev,
                        qn,
                        text,
                        "The subscriber finds the row to change by the table's primary key or "
                        "replica identity index; the publisher's replica identity decides which "
                        "columns arrive. "
                        + (
                            "With REPLICA IDENTITY FULL on the publisher the subscriber may use "
                            "another index: from PostgreSQL 16 a non-partial B-tree (17: or hash) "
                            "index whose first column is a plain column; without one it scans "
                            "the table for every row."
                            if full
                            else "With a replica identity other than FULL on the publisher, the "
                            "subscriber's table needs a replica identity on the same or fewer "
                            "columns."
                        ),
                        "Create an index on the columns the rows are found by on the "
                        "subscriber table (a primary key is the simplest)."
                        if full
                        else "Add a primary key (or ALTER TABLE ... REPLICA IDENTITY USING "
                        "INDEX) on the subscriber table, on the columns of the publisher's "
                        "identity.",
                    )
                )
            if sev == "fail":
                g["blockers"][sc["name"]].append(text)
    if n71 and not bad71:
        out.append(
            finding(
                ctx,
                "CDC071",
                "ok",
                "published tables",
                f"all {n71} published table(s) exist on the subscriber with their columns",
            )
        )
    if n72 and not bad72:
        out.append(
            finding(
                ctx,
                "CDC072",
                "ok",
                "published tables",
                f"all {n72} subscriber table(s) can find the rows UPDATE and DELETE change",
            )
        )
    return out


# --------------------------------------------------------------------------- CDC073 sequences


def _shown(value: int | None) -> str:
    return "not used yet" if value is None else str(value)


def _behind(pub_value: int | None, sub_value: int | None, increment: int) -> bool:
    if pub_value is None:
        return False
    if sub_value is None:
        return True
    return sub_value < pub_value if increment > 0 else sub_value > pub_value


def _owned_sequences(ctx: Context, oids: list[int]) -> list[dict[str, Any]]:
    """Sequences owned by (or an identity column of) the given tables, with the publisher's
    last_value. pg_sequences shows last_value NULL both for a sequence never used (skipped) and
    for one this role may not read (kept, readable false)."""
    return ctx.db.query(
        "SELECT DISTINCT sq.schemaname::text AS schema, sq.sequencename::text AS name,"
        " sq.last_value::bigint AS last_value, sq.increment_by::bigint AS increment_by,"
        " has_sequence_privilege(s.oid, 'SELECT,USAGE') AS readable"
        " FROM pg_depend d JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S'"
        " JOIN pg_namespace n ON n.oid = s.relnamespace"
        " JOIN pg_sequences sq ON sq.schemaname = n.nspname AND sq.sequencename = s.relname"
        " WHERE d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass"
        " AND d.deptype IN ('a', 'i') AND d.refobjid = ANY(%s::oid[])"
        " AND (sq.last_value IS NOT NULL OR NOT has_sequence_privilege(s.oid, 'SELECT,USAGE'))"
        " ORDER BY 1, 2",
        (oids,),
    )


def _sequences_before_19(ctx: Context, g: dict[str, Any], sc: dict[str, Any]) -> list[Finding]:
    assert ctx.target is not None
    oids = [t["oid"] for t in _scope_tables(g, sc)]
    owned = _owned_sequences(ctx, oids) if oids else []
    if not owned:
        return []
    seqs = [s for s in owned if s.get("readable", True)]
    unreadable = [
        f"{_qname(s['schema'], s['name'])} (publisher)"
        for s in owned
        if not s.get("readable", True)
    ]
    rows = (
        ctx.target.query(
            "SELECT sq.schemaname::text AS schema, sq.sequencename::text AS name,"
            " sq.last_value::bigint AS last_value,"
            " has_sequence_privilege(c.oid, 'SELECT,USAGE') AS readable"
            " FROM pg_sequences sq JOIN pg_namespace n ON n.nspname = sq.schemaname"
            " JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = sq.sequencename"
            " WHERE (sq.schemaname, sq.sequencename) IN"
            " (SELECT * FROM unnest(%s::text[], %s::text[]))",
            ([s["schema"] for s in seqs], [s["name"] for s in seqs]),
        )
        if seqs
        else []
    )
    mine = {(r["schema"], r["name"]): r["last_value"] for r in rows if r.get("readable", True)}
    # A NULL the role may not read is unknown, not "behind": no setval that could lower it.
    unreadable += [
        f"{_qname(r['schema'], r['name'])} (subscriber)"
        for r in rows
        if not r.get("readable", True)
    ]
    note = (
        f" {len(unreadable)} sequence(s) could not be read by this role (no SELECT or USAGE "
        f"privilege), compare them by hand: {', '.join(unreadable[:10])}"
        + (f" and {len(unreadable) - 10} more" if len(unreadable) > 10 else "")
        + "."
        if unreadable
        else ""
    )
    behind = [
        s
        for s in seqs
        if (s["schema"], s["name"]) in mine
        and _behind(s["last_value"], mine[(s["schema"], s["name"])], s["increment_by"])
    ]
    subject = sc["name"] or "sequences"
    if not behind:
        if unreadable:
            return [
                finding(
                    ctx,
                    "CDC073",
                    "info",
                    subject,
                    f"{len(unreadable)} sequence(s) of the published tables could not be compared",
                    f"No readable sequence is behind the publisher.{note}",
                    "Grant SELECT on the sequences to the checking role, or compare last_value "
                    "on both sides as a role that can read them.",
                )
            ]
        return [
            finding(
                ctx,
                "CDC073",
                "ok",
                subject,
                f"the {len(seqs)} sequence(s) of the published tables are not behind the publisher",
            )
        ]
    lines = [
        f"{_qname(s['schema'], s['name'])}: publisher {s['last_value']}, subscriber "
        f"{_shown(mine[(s['schema'], s['name'])])}"
        for s in behind[:10]
    ]
    more = f" (and {len(behind) - 10} more)" if len(behind) > 10 else ""
    sql = tuple(
        f"{_ON_TARGET}, once writes to the publisher have stopped\n"
        f"SELECT setval({quote_literal(_sql_name(s['schema'], s['name']))}, "
        f"{s['last_value']}, true);"
        for s in behind
    )
    g["blockers"][sc["name"]].append(f"{len(behind)} sequence(s) behind the publisher")
    return [
        finding(
            ctx,
            "CDC073",
            "warn",
            subject,
            f"{len(behind)} sequence(s) on the subscriber are behind the publisher; sequences "
            "are not replicated, set them before cutover",
            "Logical replication does not carry sequence values before PostgreSQL 19, so the "
            "subscriber's sequences stay where they were: after cutover its first INSERTs would "
            "reuse ids the publisher already handed out. " + "; ".join(lines) + more + "." + note,
            "Stop writes on the publisher, read each sequence again, and set the same value on "
            "the subscriber with setval (the statements in the fix script run on the TARGET).",
            fix_sql=sql,
            fix_kind="online",
        )
    ]


def _sequences_19(ctx: Context, g: dict[str, Any], sc: dict[str, Any]) -> list[Finding]:
    assert ctx.target is not None
    sub = sc["sub"]
    subject = sub["name"]
    seq_rels = [r for r in g["rels"].get(sub["subid"], []) if r["relkind"] == "S"]
    refresh = f"ALTER SUBSCRIPTION {quote_ident(subject)} REFRESH"
    if not seq_rels:
        g["blockers"][subject].append("no sequence is listed for the subscription yet")
        return [
            finding(
                ctx,
                "CDC073",
                "warn",
                subject,
                "the subscription has no sequence entries although its publication publishes "
                "all sequences",
                "pg_subscription_rel lists no sequence for this subscription, so sequence "
                "synchronization has not run (the subscription was created before the "
                "publication included sequences, or it was not refreshed).",
                "Run ALTER SUBSCRIPTION ... REFRESH PUBLICATION, then REFRESH SEQUENCES, on the "
                "subscriber.",
                fix_sql=(
                    f"{_ON_TARGET}\n{refresh} PUBLICATION;",
                    f"{_ON_TARGET}\n{refresh} SEQUENCES;",
                ),
                fix_kind="online",
            )
        ]
    names = ([r["schema"] for r in seq_rels], [r["name"] for r in seq_rels])
    seq_sql = (
        "SELECT n.nspname::text AS schema, c.relname::text AS name, d.last_value::bigint"
        " AS last_value, d.page_lsn::text AS page_lsn, sq.increment_by::bigint AS increment_by"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_sequences sq ON sq.schemaname = n.nspname AND sq.sequencename = c.relname,"
        " LATERAL pg_get_sequence_data(c.oid) AS d"
        " WHERE c.relkind = 'S'"
        " AND (n.nspname, c.relname) IN (SELECT * FROM unnest(%s::text[], %s::text[]))"
    )
    pub_rows = {(r["schema"], r["name"]): r for r in ctx.db.query(seq_sql, names)}
    sub_rows = {(r["schema"], r["name"]): r for r in ctx.target.query(seq_sql, names)}
    stale: list[str] = []
    drift: list[str] = []
    unsynced: list[str] = []
    for r in seq_rels:
        key = (r["schema"], r["name"])
        qn = _qname(*key)
        if r["state"] != "r":
            unsynced.append(f"{qn} (state {_STATE_NAMES.get(r['state'], r['state'])})")
            continue
        p, s = pub_rows.get(key), sub_rows.get(key)
        if p is None:
            continue
        have, now = _lsn(r["lsn"]), _lsn(p["page_lsn"])
        if have is not None and now is not None and have < now:
            stale.append(f"{qn} (synchronized at {r['lsn']}, publisher page LSN {p['page_lsn']})")
        elif s is not None and _behind(p["last_value"], s["last_value"], p["increment_by"]):
            seen = _shown(s["last_value"])
            drift.append(f"{qn} (publisher {p['last_value']}, subscriber {seen})")
    bad = unsynced + stale + drift
    if not bad:
        return [
            finding(
                ctx,
                "CDC073",
                "ok",
                subject,
                f"all {len(seq_rels)} sequence(s) are synchronized and match the publisher",
            )
        ]
    parts = []
    if unsynced:
        parts.append("not synchronized yet: " + ", ".join(unsynced[:10]))
    if stale:
        parts.append("changed on the publisher since the last sync: " + ", ".join(stale[:10]))
    if drift:
        parts.append(
            "same page LSN but a different value (the LSN moves only about every 32 values, so "
            "a small drift is invisible to it): " + ", ".join(drift[:10])
        )
    g["blockers"][subject].append(f"{len(bad)} sequence(s) not synchronized with the publisher")
    return [
        finding(
            ctx,
            "CDC073",
            "warn",
            subject,
            f"{len(bad)} sequence(s) are not in sync with the publisher; run REFRESH SEQUENCES "
            "once writes have stopped",
            "Sequence values are copied only by CREATE SUBSCRIPTION, REFRESH PUBLICATION and "
            "REFRESH SEQUENCES, never continuously. " + "; ".join(parts) + ".",
            "Stop writes on the publisher, then run ALTER SUBSCRIPTION ... REFRESH SEQUENCES on "
            "the subscriber and check again.",
            fix_sql=(
                f"{_ON_TARGET}, once writes to the publisher have stopped\n{refresh} SEQUENCES;",
            ),
            fix_kind="online",
        )
    ]


def _sequences(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    for sc in g["scopes"]:
        allseq = (
            g["tmajor"] >= 19
            and ctx.major >= 19
            and sc["sub"] is not None
            and any(g["pubs"].get(p, {}).get("allsequences") for p in sc["pubs"])
        )
        out += _sequences_19(ctx, g, sc) if allseq else _sequences_before_19(ctx, g, sc)
    return out


# ------------------------------------------------------------------ CDC074 subscription state


def _states(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    if not g["scopes"]:
        return [
            finding(
                ctx,
                "CDC074",
                "warn",
                "subscriptions",
                "the subscriber has no subscription in this database",
                "No pg_subscription row exists for the subscriber's current database, and no "
                "publication was named (--publication) to preflight the other checks against.",
                "Create the subscription, or name the publication with --publication.",
            )
        ]
    out: list[Finding] = []
    stat_cols = _stats_columns(g["tmajor"])
    for sc in g["scopes"]:
        sub = sc["sub"]
        if sub is None:
            pub = sc["pubs"][0]
            out.append(
                finding(
                    ctx,
                    "CDC074",
                    "warn",
                    pub,
                    f"no subscription on the subscriber reads publication {pub}",
                    "The subscriber has no subscription for this publication in its current "
                    "database; the table, key and capacity checks assume one is created next.",
                    f"Create it on the subscriber: CREATE SUBSCRIPTION ... PUBLICATION "
                    f"{quote_ident(pub)}.",
                )
            )
            continue
        name = sub["name"]
        problems: list[tuple[str, str]] = []
        missing_pubs = [p for p in sc["pubs"] if p not in g["pubs"]]
        if missing_pubs:
            problems.append(
                (
                    "fail",
                    f"publication {', '.join(missing_pubs)} does not exist on the publisher "
                    "(the server behind --dsn), so the walsender refuses the subscription",
                )
            )
        if not sub["enabled"]:
            problems.append(("warn", "the subscription is disabled"))
        elif not g["workers"].get(sub["subid"], {}).get("apply"):
            problems.append(
                (
                    "fail",
                    "the subscription is enabled but no apply worker is running (too few "
                    "workers, see CDC070, or it keeps stopping on an error: read the "
                    "subscriber's log)",
                )
            )
        tabs = [r for r in g["rels"].get(sub["subid"], []) if r["relkind"] != "S"]
        notready = [r for r in tabs if r["state"] != "r"]
        if notready:
            counts: dict[str, int] = defaultdict(int)
            for r in notready:
                counts[r["state"]] += 1
            states = ", ".join(f"{n} {_STATE_NAMES.get(s, s)}" for s, n in sorted(counts.items()))
            problems.append(
                ("warn", f"{len(notready)} of {len(tabs)} table(s) not ready: {states}")
            )
        st = g["stats"].get(sub["subid"])
        if st:
            sync_err = sum(st[c] for c in stat_cols if c.startswith("sync_"))
            if st["apply_error_count"] or sync_err:
                problems.append(
                    (
                        "warn",
                        f"{st['apply_error_count']} apply error(s) and {sync_err} "
                        "synchronization error(s) since the statistics were last reset",
                    )
                )
            hit = {c.removeprefix("confl_"): st[c] for c in stat_cols if c.startswith("confl_")}
            hit = {k: v for k, v in hit.items() if v}
            if hit:
                problems.append(
                    (
                        "warn",
                        "conflicts detected: " + ", ".join(f"{k} {v}" for k, v in hit.items()),
                    )
                )
        if not problems:
            out.append(
                finding(
                    ctx,
                    "CDC074",
                    "ok",
                    name,
                    f"subscription {name} is enabled, its apply worker runs and {len(tabs)} "
                    "table(s) are ready",
                )
            )
            continue
        g["blockers"][name] += [text for _, text in problems]
        out.append(
            finding(
                ctx,
                "CDC074",
                _worst([p[0] for p in problems]),
                name,
                problems[0][1]
                if len(problems) == 1
                else f"{len(problems)} problems, first: {problems[0][1]}",
                "; ".join(p[1] for p in problems) + ". The error and conflict counters are "
                "cumulative since the statistics were last reset, so a non-zero count points at "
                "the subscriber's log, not at a current failure.",
                "Read the subscriber's log for the error behind a stopped or failing "
                "subscription and fix it there (a missing table, column or key, a conflicting "
                "row, a privilege), then ALTER SUBSCRIPTION ... ENABLE if it was disabled.",
            )
        )
    return out


# ------------------------------------------------------------------------- CDC075 the slot


def _slots(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    limit = ctx.opts.max_retained_wal
    for sc in g["scopes"]:
        sub = sc["sub"]
        if sub is None or not sub["slot"]:
            continue
        name, slot_name = sub["name"], sub["slot"]
        slot = g["slots"].get(slot_name)
        if slot is None:
            g["blockers"][name].append(f"slot {slot_name} is missing on the publisher")
            out.append(
                finding(
                    ctx,
                    "CDC075",
                    "fail",
                    name,
                    f"the subscription's slot {slot_name} does not exist on the publisher",
                    "There is no logical slot with this name on the server behind --dsn, so the "
                    "subscription cannot stream and logs an error on every retry. Either the "
                    "slot was dropped or --dsn is not the subscription's publisher.",
                    "Recreate the subscription (create_slot = true), or point it at a slot that "
                    "exists with ALTER SUBSCRIPTION ... SET (slot_name = ...) when the data is "
                    "already copied; never create the slot by hand at a position the "
                    "subscriber has not reached.",
                )
            )
            continue
        problems: list[tuple[str, str]] = []
        if slot["wal_status"] == "lost":
            problems.append(("fail", "the WAL the slot needs has been removed (wal_status lost)"))
        elif slot["wal_status"] in ("unreserved", "extended"):
            problems.append(
                ("warn", f"wal_status is {slot['wal_status']}: the slot is past max_wal_size")
            )
        if not slot["active"]:
            problems.append(
                (
                    "fail" if sub["enabled"] else "warn",
                    "no walsender is connected to the slot"
                    + ("" if sub["enabled"] else " (the subscription is disabled)")
                    + ", so WAL piles up on the publisher",
                )
            )
        retained, lag = slot["retained"], slot["lag"]
        if retained is not None and retained > limit:
            problems.append(
                (
                    "warn",
                    f"the slot retains {format_size(retained)} of WAL, above the "
                    f"{format_size(limit)} limit",
                )
            )
        if lag is not None and lag > CUTOVER_LAG_BYTES:
            g["blockers"][name].append(
                f"the subscription is {format_size(lag)} behind the publisher "
                f"(limit {format_size(CUTOVER_LAG_BYTES)})"
            )
        g["blockers"][name] += [text for sev, text in problems if sev == "fail"]
        if problems:
            out.append(
                finding(
                    ctx,
                    "CDC075",
                    _worst([p[0] for p in problems]),
                    name,
                    f"slot {slot_name}: {problems[0][1]}",
                    "; ".join(p[1] for p in problems)
                    + f". Retained WAL {_size(retained)}, lag {_size(lag)}.",
                    "Find out why the subscriber is not consuming (CDC074 and the subscriber's "
                    "log) and fix that; the publisher releases WAL only when the subscriber "
                    "confirms it.",
                )
            )
        else:
            out.append(
                finding(
                    ctx,
                    "CDC075",
                    "ok",
                    name,
                    f"slot {slot_name} is active, retains {_size(retained)} of WAL and is "
                    f"{_size(lag)} behind",
                )
            )
    return out


# --------------------------------------------------------------------- CDC078 failover


def _failover(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    if g["tmajor"] < 17 or ctx.major < 17:
        return []
    out: list[Finding] = []
    has_standby: bool | None = None
    for sc in g["scopes"]:
        sub = sc["sub"]
        if sub is None:
            continue
        name = sub["name"]
        if sub["failover"]:
            out.append(finding(ctx, "CDC078", "ok", name, f"subscription {name} has failover on"))
            continue
        if has_standby is None:
            has_standby = bool(failover_checks.facts(ctx)["has_standbys"])
        if not has_standby:
            continue
        q = quote_ident(name)
        run = f"{_ON_TARGET}; run the three statements one at a time, outside a transaction block"
        out.append(
            finding(
                ctx,
                "CDC078",
                "warn",
                name,
                f"subscription {name} has failover off but the publisher has a standby",
                "The subscription's slot is not marked failover, so it is never synchronized to "
                "the publisher's standby: after a failover the subscription finds no slot and "
                "has to be recreated and copied again. PostgreSQL refuses to change the option "
                "on an enabled subscription and inside a transaction block, so the "
                "subscription is disabled, altered and enabled again, each statement on its "
                "own.",
                "On the subscriber run three statements, one at a time and not inside a "
                "transaction (so not with psql -1): ALTER SUBSCRIPTION ... DISABLE; ALTER "
                "SUBSCRIPTION ... SET (failover = true); ALTER SUBSCRIPTION ... ENABLE. "
                "Replication pauses between DISABLE and ENABLE and then resumes where it "
                "stopped.",
                fix_sql=(
                    f"{run}\nALTER SUBSCRIPTION {q} DISABLE;",
                    f"{_ON_TARGET}; outside a transaction block\n"
                    f"ALTER SUBSCRIPTION {q} SET (failover = true);",
                    f"{_ON_TARGET}\nALTER SUBSCRIPTION {q} ENABLE;",
                ),
                fix_kind="online",
            )
        )
    return out


# -------------------------------------------------------------------- CDC079 cutover readiness


def _cutover(ctx: Context, g: dict[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    for sc in g["scopes"]:
        sub = sc["sub"]
        if sub is None:
            continue
        name = sub["name"]
        blockers = list(dict.fromkeys(g["blockers"].get(name, [])))
        if not blockers:
            out.append(
                finding(
                    ctx,
                    "CDC079",
                    "ok",
                    name,
                    f"subscription {name} is ready for cutover",
                    "Every table is ready, there are no errors or conflicts, the slot is within "
                    f"{format_size(CUTOVER_LAG_BYTES)} of the publisher and the sequences are "
                    "handled. Stop writes on the publisher and let the lag drain to zero before "
                    "switching.",
                )
            )
        else:
            out.append(
                finding(
                    ctx,
                    "CDC079",
                    "fail",
                    name,
                    f"subscription {name} is not ready for cutover: {len(blockers)} blocker(s)",
                    "; ".join(blockers) + ".",
                    "Clear each blocker (the findings above say how), then run this check again.",
                )
            )
    return out


def run(ctx: Context) -> list[Finding]:
    if ctx.target is None:
        return []
    g = _gather(ctx)
    out: list[Finding] = []
    for part in (_capacity, _tables, _sequences, _states, _slots, _failover, _cutover):
        out += part(ctx, g)
    return out
