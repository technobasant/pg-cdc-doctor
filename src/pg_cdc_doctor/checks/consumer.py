"""Consumer-profile checks: CDC016, CDC017, CDC036, CDC037, CDC039, CDC046, CDC047.

They read the rules in ctx.profile (see profiles.py). The generic profile states none, so these
checks stay silent unless --consumer names a profile with rules. A rule that holds produces an ok
finding, so the report shows which rules were applied; every violated rule cites the vendor page
it comes from in the finding's detail."""

from __future__ import annotations

from ..model import Context, Finding, TableInfo
from ..profiles import Rule
from ._base import finding

_IDENTITY = {"d": "DEFAULT", "f": "FULL", "i": "USING INDEX", "n": "NOTHING"}
_ORDER = "dfin"
# pglogical's decoding plugin is registered as pglogical_output; vendors call it pglogical.
_PLUGIN_ALIAS = {"pglogical_output": "pglogical"}


def _src(rule: Rule) -> str:
    return f" Source: {rule.source}"


def _names(codes: frozenset[str]) -> str:
    return " or ".join(_IDENTITY[c] for c in _ORDER if c in codes)


def _alter_pub(name: str) -> str:
    from ..util import quote_ident

    return f"ALTER PUBLICATION {quote_ident(name)}"


def run(ctx: Context) -> list[Finding]:
    if ctx.profile.name == "generic":
        return []
    out: list[Finding] = []
    out.extend(_version(ctx))
    out.extend(_workers(ctx))
    out.extend(_tables(ctx))
    out.extend(_publication_rules(ctx))
    return out


# --- CDC017 -----------------------------------------------------------------------------------


def _version(ctx: Context) -> list[Finding]:
    p = ctx.profile
    lo, hi = p.min_pg, p.max_pg
    if lo is None and hi is None:
        return []
    subject = "server_version"
    if lo is not None and ctx.major < lo.value:
        return [
            finding(
                ctx,
                "CDC017",
                "fail",
                subject,
                f"PostgreSQL {ctx.major} is older than {p.title} supports (from {lo.value})",
                f"The documentation of {p.title} supports PostgreSQL {lo.value} and later; this "
                f"server runs {ctx.ver_str}. {lo.note}".rstrip()
                + "."
                + _src(lo),
                f"Upgrade PostgreSQL to {lo.value} or later, or use a consumer release that "
                "supports this version.",
            )
        ]
    if hi is not None and ctx.major > hi.value:
        # Not a fail: a newer major is "not documented", which is not the same as "broken".
        return [
            finding(
                ctx,
                "CDC017",
                "warn",
                subject,
                f"PostgreSQL {ctx.major} is newer than the newest version {p.title} documents "
                f"({hi.value})",
                f"{p.title} documents PostgreSQL up to {hi.value}; this server runs "
                f"{ctx.ver_str}. The consumer may work, but the vendor does not list this "
                "version as supported." + _src(hi),
                "Check the vendor's current supported-version list before relying on this "
                "combination.",
            )
        ]
    span = f"{lo.value if lo else ''}-{hi.value if hi else ''}" if lo and hi else None
    rule = lo or hi
    assert rule is not None
    return [
        finding(
            ctx,
            "CDC017",
            "ok",
            subject,
            f"PostgreSQL {ctx.major} is within what {p.title} documents"
            + (f" ({span})" if span else ""),
        )
    ]


# --- CDC016 -----------------------------------------------------------------------------------


def _int_setting(ctx: Context, name: str) -> int | None:
    raw = ctx.setting(name)
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def _workers(ctx: Context) -> list[Finding]:
    p = ctx.profile
    if p.workers is None and p.wal_senders_per_slot is None:
        return []
    # setting -> (needed, why, rule)
    needs: dict[str, tuple[int, str, Rule]] = {}

    def want(name: str, needed: int, why: str, rule: Rule) -> None:
        if name not in needs or needs[name][0] < needed:
            needs[name] = (needed, why, rule)

    if p.workers is not None:
        for name, spec in p.workers.value.items():
            if "min" in spec:
                want(name, spec["min"], f"at least {spec['min']}", p.workers)
            elif "sum_of" in spec:
                parts = {n: _int_setting(ctx, n) for n in spec["sum_of"]}
                if any(v is None for v in parts.values()):
                    continue
                shown = " + ".join(f"{n} ({v})" for n, v in parts.items())
                want(name, sum(parts.values()), f"at least {shown}", p.workers)  # type: ignore[arg-type]
            elif "ge" in spec or "gt" in spec:
                other = spec.get("ge") or spec["gt"]
                v = _int_setting(ctx, other)
                if v is None:
                    continue
                strict = "gt" in spec
                want(
                    name,
                    v + 1 if strict else v,
                    f"{'more than' if strict else 'at least'} {other} ({v})",
                    p.workers,
                )
    if p.wal_senders_per_slot is not None and ctx.setting("max_wal_senders") is not None:
        n = ctx.db.one(
            "SELECT count(*)::int AS n FROM pg_replication_slots WHERE slot_type = 'logical'"
        )["n"]
        per = p.wal_senders_per_slot.value
        n = max(n, 1)
        want(
            "max_wal_senders",
            per * n,
            f"{per} per logical replication slot ({n} slot{'s' if n != 1 else ''} counting this "
            "consumer's)",
            p.wal_senders_per_slot,
        )

    out: list[Finding] = []
    for name, (needed, why, rule) in sorted(needs.items()):
        have = _int_setting(ctx, name)
        if have is None or have >= needed:
            continue
        out.append(
            finding(
                ctx,
                "CDC016",
                "warn",
                name,
                f"{name} is {have}, {p.title} asks for at least {needed}",
                f"{p.title} documents {name} as {why}; this server has {have}."
                + (f" {rule.note}." if rule.note else "")
                + _src(rule),
                f"Raise {name} to at least {needed} (restart required).",
                fix_sql=(f"ALTER SYSTEM SET {name} = {needed};",),
                fix_kind="restart",
            )
        )
    if not out and needs:
        out.append(
            finding(
                ctx,
                "CDC016",
                "ok",
                "workers",
                f"worker settings meet {p.title}'s documented rule ({', '.join(sorted(needs))})",
            )
        )
    return out


# --- CDC036 / CDC037 --------------------------------------------------------------------------


def _effective_plugin(ctx: Context) -> str | None:
    """The plugin the consumer will use: the named slot's, else pglogical when it is installed."""
    if ctx.opts.slot:
        rows = ctx.db.query(
            "SELECT plugin::text AS plugin FROM pg_replication_slots WHERE slot_name = %s",
            (ctx.opts.slot,),
        )
        if rows and rows[0]["plugin"]:
            return _PLUGIN_ALIAS.get(rows[0]["plugin"], rows[0]["plugin"])
    if ctx.db.query("SELECT 1 AS x FROM pg_extension WHERE extname = 'pglogical'"):
        return "pglogical"
    return None


def _column_counts(ctx: Context, tables: list[TableInfo]) -> dict[int, int]:
    if not tables:
        return {}
    rows = ctx.db.query(
        "SELECT attrelid::bigint AS oid, count(*)::int AS n FROM pg_attribute"
        " WHERE attrelid = ANY(%s) AND attnum > 0 AND NOT attisdropped GROUP BY attrelid",
        ([t.oid for t in tables],),
    )
    return {r["oid"]: r["n"] for r in rows}


def _identity_fix(t: TableInfo, allowed: frozenset[str]) -> tuple[tuple[str, ...], str]:
    """A deterministic ALTER TABLE, when the accepted set names one: DEFAULT on a table with a
    primary key, else FULL. USING INDEX needs an index name the tool cannot choose."""
    if t.has_pk and "d" in allowed:
        target = "DEFAULT"
    elif "f" in allowed:
        target = "FULL"
    else:
        return (), ""
    return (f"ALTER TABLE {t.sql_name} REPLICA IDENTITY {target};",), "online"


def _tables(ctx: Context) -> list[Finding]:
    p = ctx.profile
    ri = p.replica_identity.value if p.replica_identity else None
    need_pk = p.needs_pk
    fmax = p.full_identity_max_columns
    if ri is None and need_pk is None and fmax is None:
        return []
    tables = ctx.checkable_tables
    if not tables:
        return []
    pub = ctx.publication
    plugin = _effective_plugin(ctx) if ri and ri.get("plugin_excludes") else None
    counts = _column_counts(ctx, tables) if fmax is not None else {}
    out: list[Finding] = []
    bad36 = bad37 = False
    for t in tables:
        ident = _IDENTITY[t.replident]
        alt = frozenset((ri or {}).get("without_pk", ()))
        if not t.has_pk and need_pk is not None:
            skip = (
                need_pk.value == "update_delete"
                and pub is not None
                and not (pub.update or pub.delete)
            )
            if not skip and t.replident not in alt:
                bad37 = True
                accepts = f" or REPLICA IDENTITY {_names(alt)} (set on the table)" if alt else ""
                fix_sql, kind = _identity_fix(t, alt)
                if fix_sql and fmax is not None and counts.get(t.oid, 0) > fmax.value:
                    fix_sql, kind = (), ""
                out.append(
                    finding(
                        ctx,
                        "CDC037",
                        "fail",
                        t.qname,
                        f"{t.qname} has no primary key and REPLICA IDENTITY {ident}: "
                        f"{p.title} cannot replicate its updates and deletes",
                        f"{p.title} needs a primary key{accepts}. {need_pk.note}.".replace(
                            "..", "."
                        )
                        + _src(need_pk),
                        f"Add a primary key to {t.sql_name}"
                        + (
                            f", or set REPLICA IDENTITY {_names(alt)} (FULL writes every old "
                            "column value to the WAL)"
                            if alt
                            else ""
                        )
                        + ".",
                        fix_sql=fix_sql,
                        fix_kind=kind,
                    )
                )
        elif ri is not None:
            allowed = ri.get("with_pk" if t.has_pk else "without_pk") or ri.get("allowed")
            if allowed is not None:
                allowed = frozenset(allowed)
                why = p.replica_identity.note  # type: ignore[union-attr]
                toast = p.toast_needs_full
                if toast is not None and toast.value and t.toastable and t.has_pk:
                    allowed = frozenset("f")
                    why = toast.note or why
                if plugin and plugin in ri.get("plugin_excludes", {}):
                    allowed = allowed - frozenset(ri["plugin_excludes"][plugin])
                if t.replident not in allowed:
                    bad36 = True
                    fix_sql, kind = _identity_fix(t, allowed)
                    out.append(
                        finding(
                            ctx,
                            "CDC036",
                            "fail",
                            t.qname,
                            f"{t.qname} has REPLICA IDENTITY {ident}; {p.title} needs "
                            f"{_names(allowed)}",
                            f"{p.title} works with REPLICA IDENTITY {_names(allowed)} on this "
                            f"table ({'with' if t.has_pk else 'without'} a primary key"
                            + (f", decoding plugin {plugin}" if plugin else "")
                            + f"). {why}.".replace("..", ".")
                            + _src(p.replica_identity),  # type: ignore[arg-type]
                            f"ALTER TABLE {t.sql_name} REPLICA IDENTITY "
                            + (
                                _names(allowed)
                                if len(allowed) == 1
                                else "to one of: " + _names(allowed)
                            )
                            + (
                                " (the index named in USING INDEX has to exist)"
                                if "i" in allowed
                                else ""
                            )
                            + ".",
                            fix_sql=fix_sql,
                            fix_kind=kind,
                        )
                    )
        if fmax is not None and t.replident == "f" and counts.get(t.oid, 0) > fmax.value:
            bad36 = True
            out.append(
                finding(
                    ctx,
                    "CDC036",
                    "fail",
                    t.qname,
                    f"{t.qname} has REPLICA IDENTITY FULL and {counts[t.oid]} columns; "
                    f"{p.title} allows {fmax.value}",
                    f"{p.title} treats the identity columns as the key. {fmax.note}." + _src(fmax),
                    "Give the table a primary key (REPLICA IDENTITY DEFAULT) or a unique index "
                    "with fewer columns (REPLICA IDENTITY USING INDEX).",
                )
            )
    if ri is not None and not bad36:
        out.append(
            finding(
                ctx,
                "CDC036",
                "ok",
                "tables",
                f"replica identity of {len(tables)} table(s) meets {p.title}",
            )
        )
    if need_pk is not None and not bad37:
        out.append(
            finding(
                ctx,
                "CDC037",
                "ok",
                "tables",
                f"every table has a primary key or an identity {p.title} accepts",
            )
        )
    return out


# --- CDC039 / CDC046 / CDC047 -----------------------------------------------------------------


def _publication_rules(ctx: Context) -> list[Finding]:
    p = ctx.profile
    pub = ctx.publication
    if pub is None:
        return []
    if p.needs_publication is not None and p.needs_publication.value is False:
        return []
    out: list[Finding] = []
    out.extend(_truncate(ctx))
    out.extend(_via_root(ctx))
    out.extend(_all_tables(ctx))
    return out


def _truncate(ctx: Context) -> list[Finding]:
    p, pub = ctx.profile, ctx.publication
    rule = p.truncate
    assert pub is not None
    if rule is None or rule.value not in ("error", "ignored"):
        return []
    if not pub.truncate:
        return [
            finding(
                ctx,
                "CDC039",
                "ok",
                pub.name,
                f"publication '{pub.name}' does not publish TRUNCATE, which {p.title} "
                + ("stops on" if rule.value == "error" else "ignores"),
            )
        ]
    actions = [
        a for a, f in (("insert", pub.insert), ("update", pub.update), ("delete", pub.delete)) if f
    ]
    fix_sql: tuple[str, ...] = ()
    kind = ""
    if actions and rule.value == "error":
        fix_sql = (f"{_alter_pub(pub.name)} SET (publish = '{', '.join(actions)}');",)
        kind = "online"
    if rule.value == "error":
        return [
            finding(
                ctx,
                "CDC039",
                "warn",
                pub.name,
                f"publication '{pub.name}' publishes TRUNCATE and {p.title} errors on it",
                f"{p.title} stops on a TRUNCATE message ({rule.note or 'error state'}), so one "
                "TRUNCATE on a published table halts replication until the source is rebuilt."
                + _src(rule),
                "Remove truncate from the publication's publish list, and use an unqualified "
                "DELETE where the table has to be emptied.",
                fix_sql=fix_sql,
                fix_kind=kind,
            )
        ]
    return [
        finding(
            ctx,
            "CDC039",
            "info",
            pub.name,
            f"publication '{pub.name}' publishes TRUNCATE and {p.title} ignores it",
            f"{p.title} skips TRUNCATE messages silently ({rule.note or 'not replicated'}): "
            "after a TRUNCATE the destination keeps the rows the source deleted." + _src(rule),
            "Handle TRUNCATE downstream (re-sync the table), or avoid TRUNCATE on published "
            "tables. Removing truncate from the publish list does not change what the consumer "
            "does with it.",
        )
    ]


def _via_root(ctx: Context) -> list[Finding]:
    p, pub = ctx.profile, ctx.publication
    rule = p.via_root
    assert pub is not None
    if rule is None:
        return []
    if rule.value == "forbidden":
        if pub.viaroot:
            return [
                finding(
                    ctx,
                    "CDC046",
                    "fail",
                    pub.name,
                    f"publication '{pub.name}' publishes via the partition root; {p.title} "
                    "does not support that",
                    f"{p.title} cannot ingest from a publication with publish_via_partition_root "
                    f"= true ({rule.note or 'unsupported'})." + _src(rule),
                    "Set publish_via_partition_root = false.",
                    fix_sql=(f"{_alter_pub(pub.name)} SET (publish_via_partition_root = false);",),
                    fix_kind="online",
                )
            ]
        return [
            finding(
                ctx,
                "CDC046",
                "ok",
                pub.name,
                f"publication '{pub.name}' does not publish via the root",
            )
        ]
    # "required": only matters when partitioned tables are in scope.
    if not any(t.relkind == "p" or t.ispartition for t in ctx.scope_tables):
        return []
    if pub.viaroot:
        return [
            finding(
                ctx,
                "CDC046",
                "ok",
                pub.name,
                f"publication '{pub.name}' publishes via the partition root, as {p.title} requires",
            )
        ]
    return [
        finding(
            ctx,
            "CDC046",
            "fail",
            pub.name,
            f"publication '{pub.name}' has partitioned tables but not publish_via_partition_root",
            f"{p.title} requires publish_via_partition_root = true for partitioned tables "
            f"({rule.note or 'required'}). Without it changes arrive under the partition names."
            + _src(rule),
            "Set publish_via_partition_root = true.",
            fix_sql=(f"{_alter_pub(pub.name)} SET (publish_via_partition_root = true);",),
            fix_kind="online",
        )
    ]


def _all_tables(ctx: Context) -> list[Finding]:
    p, pub = ctx.profile, ctx.publication
    rule = p.alltables_ok
    assert pub is not None
    if rule is None or rule.value:
        return []
    schemas = 0
    if ctx.major >= 15 and not pub.alltables:
        schemas = ctx.db.one(
            "SELECT count(*)::int AS n FROM pg_publication_namespace WHERE pnpubid = %s",
            (pub.oid,),
        )["n"]
    if pub.alltables or schemas:
        kind = "FOR ALL TABLES" if pub.alltables else "FOR TABLES IN SCHEMA"
        return [
            finding(
                ctx,
                "CDC047",
                "fail",
                pub.name,
                f"publication '{pub.name}' is {kind}; {p.title} needs an explicit table list",
                f"{p.title}: {rule.note or 'only FOR TABLE publications are accepted'}."
                + _src(rule),
                "Create a publication with FOR TABLE listing the tables to capture, and point "
                "the consumer at it.",
            )
        ]
    return [
        finding(
            ctx, "CDC047", "ok", pub.name, f"publication '{pub.name}' lists its tables explicitly"
        )
    ]
