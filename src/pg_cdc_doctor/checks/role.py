"""Role checks: CDC006, CDC007."""

from __future__ import annotations

from ..model import Context, Finding
from ..util import quote_ident
from ._base import finding


def run(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    row = ctx.db.one(
        "SELECT r.rolname::text AS name, r.rolsuper, r.rolreplication,"
        " CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rds_replication')"
        "      THEN pg_has_role(current_user, 'rds_replication', 'member') ELSE false END"
        " AS rds_member"
        " FROM pg_roles r WHERE r.rolname = current_user"
    )
    name = row["name"]
    if row["rolsuper"] or row["rolreplication"] or row["rds_member"]:
        via = (
            "superuser"
            if row["rolsuper"]
            else "REPLICATION attribute"
            if row["rolreplication"]
            else "membership in rds_replication"
        )
        out.append(finding(ctx, "CDC006", "ok", name, f"role '{name}' can replicate ({via})"))
    else:
        out.append(
            finding(
                ctx,
                "CDC006",
                "fail",
                name,
                f"role '{name}' lacks the REPLICATION attribute",
                "pgoutput consumers connect over the replication protocol, which needs the "
                "REPLICATION attribute (or superuser, or rds_replication on RDS/Aurora). This "
                "check looks at the role it connected as.",
                f"ALTER ROLE {quote_ident(name)} REPLICATION; (RDS/Aurora: GRANT rds_replication "
                f"TO {quote_ident(name)};) and run this tool as the role the connector will use.",
                fix_sql=(
                    "-- This is the role pg-cdc-doctor connected as: use the connector's role "
                    "if it is another one.\n"
                    f"ALTER ROLE {quote_ident(name)} WITH REPLICATION;",
                ),
                fix_kind="online",
            )
        )

    denied = [t for t in ctx.checkable_tables if not t.can_select]
    for t in denied:
        out.append(
            finding(
                ctx,
                "CDC007",
                "fail",
                t.qname,
                f"role '{name}' has no SELECT on {t.qname}",
                "The connector's initial snapshot reads every captured table with SELECT; "
                "without the privilege the snapshot, and so the connector start, fails.",
                f"GRANT SELECT ON {t.sql_name} TO {quote_ident(name)};",
                fix_sql=(f"GRANT SELECT ON {t.sql_name} TO {quote_ident(name)};",),
                fix_kind="online",
            )
        )
    if not denied:
        out.append(
            finding(
                ctx,
                "CDC007",
                "ok",
                f"{len(ctx.checkable_tables)} tables",
                f"role '{name}' can SELECT from every captured table",
            )
        )
    return out
