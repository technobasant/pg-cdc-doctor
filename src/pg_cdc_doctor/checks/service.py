"""Managed-service checks: CDC011, CDC012, CDC013 (workstream WS3).

- detect(ctx) runs once in build_context, after the settings are loaded, and returns the service
  key ("rds", "aurora", "cloudsql", ...) or None. Result: ctx.service. The markers it looks for
  are only names that a vendor's public documentation mentions, each with its source URL
  (MARKERS). No marker has been seen on a live service by the author: they are read from the
  documentation, so a miss or a false match is possible. ctx.facts["service_markers"] holds every
  marker that matched, by service, for the checks that want more than the winner.
- translate_fix(ctx, stmt) rewrites an ALTER SYSTEM statement of a fix_sql for the detected
  service into a comment that names the service's own setting; fixsql.render calls it for every
  statement.
- CDC011 says which service was detected and by what; CDC012 lists documented risks of that
  service that apply to this server's version or settings (each with its source); CDC013 flags a
  DSN host or port that looks like a connection pooler.

Crunchy Bridge, DigitalOcean and Timescale have no documented SQL marker, so they cannot be
detected from inside the database; --service NAME names them (or any other service) by hand, and
build_context then sets ctx.service and ctx.facts["service_forced"] = True.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from dataclasses import dataclass

from ..model import Context, Finding
from ._base import finding

_AWS = "https://docs.aws.amazon.com/AmazonRDS/latest"
RDS_LOGICAL = f"{_AWS}/UserGuide/PostgreSQL.Concepts.General.FeatureSupport.LogicalReplication.html"
RDS_EXTENSIONS = f"{_AWS}/UserGuide/PostgreSQL.Concepts.General.FeatureSupport.Extensions.html"
RDS_ROLES = f"{_AWS}/UserGuide/Appendix.PostgreSQL.CommonDBATasks.Roles.html"
AURORA_VERSION = f"{_AWS}/AuroraUserGuide/AuroraPostgreSQL.Updates.html"
AURORA_LOGICAL = f"{_AWS}/AuroraUserGuide/AuroraPostgreSQL.Replication.Logical.html"
CLOUDSQL_LOGICAL = (
    "https://docs.cloud.google.com/sql/docs/postgres/replication/configure-logical-replication"
)
CLOUDSQL_FLAGS = "https://docs.cloud.google.com/sql/docs/postgres/flags"
ALLOYDB_FLAGS = "https://docs.cloud.google.com/alloydb/docs/reference/alloydb-flags"
_AZ = "https://learn.microsoft.com/en-us/azure/postgresql"
AZURE_LOGICAL = f"{_AZ}/configure-maintain/concepts-logical"
AZURE_ROLES = f"{_AZ}/security/security-access-control"
SUPABASE_ROLES = "https://supabase.com/docs/guides/database/postgres/roles"
SUPABASE_CONFIG = "https://supabase.com/docs/guides/database/custom-postgres-config"
SUPABASE_MANUAL = "https://supabase.com/docs/guides/database/replication/manual-replication-setup"
NEON_LOGICAL = "https://neon.com/docs/guides/logical-replication-neon"
NEON_CONCEPTS = "https://neon.com/docs/guides/logical-replication-concepts"
AIVEN_HOWTO = "https://aiven.io/docs/products/postgresql/howto/setup-logical-replication"
AIVEN_FAILOVER = "https://aiven.io/docs/products/postgresql/concepts/upgrade-failover"
PGBOUNCER_CONFIG = "https://www.pgbouncer.org/config.html"
CRUNCHY_LOGICAL = "https://docs.crunchybridge.com/how-to/logical-replication"
DO_CONFIG = "https://docs.digitalocean.com/reference/api/reference/databases/"
TIMESCALE_DEBEZIUM = "https://www.tigerdata.com/docs/integrate/data-engineering-etl/debezium"

LABELS = {
    "aurora": "Amazon Aurora PostgreSQL",
    "rds": "Amazon RDS for PostgreSQL",
    "cloudsql": "Google Cloud SQL for PostgreSQL",
    "alloydb": "Google AlloyDB for PostgreSQL",
    "azure": "Azure Database for PostgreSQL",
    "supabase": "Supabase",
    "neon": "Neon",
    "aiven": "Aiven for PostgreSQL",
}
# When several services match, the first of these wins (Aurora also carries every RDS marker).
PRIORITY = tuple(LABELS)
# No SQL marker is documented for these: only --service names them.
MANUAL_LABELS = {
    "crunchy": "Crunchy Bridge",
    "digitalocean": "DigitalOcean Managed PostgreSQL",
    "timescale": "Timescale (Tiger) Cloud",
}
LABELS.update(MANUAL_LABELS)


@dataclass(frozen=True)
class Marker:
    """A name a vendor's documentation mentions, and where. verified_live stays False: none has
    been checked on a running service."""

    service: str
    kind: str  # setting | role | function | extension
    name: str
    source: str
    verified_live: bool = False


MARKERS: tuple[Marker, ...] = (
    # `SHOW rds.extensions;` and `SELECT aurora_version();` are shown in the AWS documentation.
    Marker("aurora", "function", "aurora_version", AURORA_VERSION),
    Marker("rds", "setting", "rds.extensions", RDS_EXTENSIONS),
    Marker("rds", "setting", "rds.logical_replication", RDS_LOGICAL),
    Marker("rds", "role", "rds_superuser", RDS_ROLES),
    Marker("rds", "role", "rds_replication", RDS_LOGICAL),
    Marker("cloudsql", "setting", "cloudsql.logical_decoding", CLOUDSQL_FLAGS),
    Marker("cloudsql", "setting", "cloudsql.enable_pglogical", CLOUDSQL_FLAGS),
    Marker("cloudsql", "role", "cloudsqlsuperuser", CLOUDSQL_LOGICAL),
    Marker("alloydb", "setting", "alloydb.logical_decoding", ALLOYDB_FLAGS),
    Marker("alloydb", "setting", "alloydb.enable_pglogical", ALLOYDB_FLAGS),
    Marker("azure", "setting", "azure.extensions", AZURE_LOGICAL),
    Marker("azure", "role", "azure_pg_admin", AZURE_ROLES),
    Marker("supabase", "role", "supabase_admin", SUPABASE_ROLES),
    Marker("supabase", "role", "supabase_etl_admin", SUPABASE_ROLES),
    Marker("neon", "role", "neon_superuser", NEON_LOGICAL),
    Marker("aiven", "extension", "aiven_extras", AIVEN_HOWTO),
)

# One read-only query for all four kinds. current_setting(name, true) also sees placeholder
# settings that pg_settings does not list, and an empty value still counts as present.
_DETECT_SQL = """
SELECT 'setting' AS kind, n AS name FROM unnest(%s::text[]) AS n
 WHERE current_setting(n, true) IS NOT NULL
UNION ALL
SELECT 'role', rolname::text FROM pg_roles WHERE rolname = ANY(%s::text[])
UNION ALL
SELECT 'function', proname::text FROM pg_proc WHERE proname = ANY(%s::text[])
UNION ALL
SELECT 'extension', name::text FROM pg_available_extensions WHERE name = ANY(%s::text[])
"""


def detect(ctx: Context) -> str | None:
    kinds = {k: sorted({m.name for m in MARKERS if m.kind == k}) for k in
             ("setting", "role", "function", "extension")}  # fmt: skip
    rows = ctx.db.query(
        _DETECT_SQL, [kinds["setting"], kinds["role"], kinds["function"], kinds["extension"]]
    )
    found = {(r["kind"], r["name"]) for r in rows}
    hits: dict[str, list[Marker]] = {}
    for m in MARKERS:
        if (m.kind, m.name) in found:
            hits.setdefault(m.service, []).append(m)
    if "aurora" in hits:  # an Aurora cluster also shows the RDS markers
        hits["aurora"] += hits.pop("rds", [])
    ctx.facts["service_markers"] = hits
    for service in PRIORITY:
        if service in hits:
            return service
    return None


# ----------------------------------------------------------------------------------------------
# translate_fix


_ALTER_SYSTEM = re.compile(
    r"^\s*ALTER\s+SYSTEM\s+(SET|RESET)\s+([A-Za-z_][\w.]*)\s*(?:(?:=|TO)\s*(.*?))?\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)


def _instruction(service: str, name: str, value: str | None, reset: bool) -> str:
    """What to do on the service instead of ALTER SYSTEM, from what the vendor documents."""
    verb = "reset" if reset else "set"
    to = "" if reset or not value else f" to {value}"
    if name.lower() == "all":
        return "reset the parameters you changed in the service's own settings"
    if service in ("rds", "aurora"):
        group = "DB cluster parameter group" if service == "aurora" else "DB parameter group"
        if name == "wal_level":
            return (
                f"set rds.logical_replication = 1 in the custom {group} (it turns on "
                "wal_level = logical), then reboot"
            )
        return f"{verb} {name}{to} in the custom {group}"
    if service == "cloudsql":
        if name == "wal_level":
            return "set the database flag cloudsql.logical_decoding = on (the instance restarts)"
        return f"{verb} the database flag {name}{to}"
    if service == "alloydb":
        if name == "wal_level":
            return "set the database flag alloydb.logical_decoding = on (the instance restarts)"
        return f"{verb} the database flag {name}{to}"
    if service == "azure":
        extra = " and restart the server" if name == "wal_level" else ""
        return f"{verb} the server parameter {name}{to} on the parameters page{extra}"
    if service == "supabase":
        if name in ("max_replication_slots", "max_wal_senders", "max_slot_wal_keep_size"):
            return (
                f"run supabase postgres-config update --config {name}={value or '<value>'} "
                "(CLI only; it restarts the database when the parameter needs a restart)"
            )
        return f"see {SUPABASE_CONFIG} for the parameters the Supabase CLI accepts"
    if service == "neon":
        if name == "wal_level":
            return (
                "enable logical replication in the Neon console or API (this restarts the "
                "computes and cannot be undone)"
            )
        return f"the Neon documentation names no way to change {name}"
    if service == "crunchy" and name == "wal_level":
        return (
            "the Crunchy Bridge documentation gives wal_level = logical as the default and names "
            "no other knob; ask Crunchy support if it reads otherwise"
        )
    if service == "digitalocean" and name in (
        "max_replication_slots",
        "max_slot_wal_keep_size",
        "max_wal_senders",
        "max_logical_replication_workers",
    ):
        extra = " (it cannot be lowered again once increased)" if name == "max_wal_senders" else ""
        return f"{verb} {name}{to} in the cluster's advanced configuration (API or console){extra}"
    label = LABELS.get(service, service)
    return f"the {label} documentation read for this check names no setting for {name}"


def translate_fix(ctx: Context, stmt: str) -> str:
    """Turn ALTER SYSTEM into a comment naming the detected service's knob; leave every other
    statement, and every statement on an unrecognised server, as it is."""
    if not ctx.service:
        return stmt
    # Leading "--" lines (a check's note above its statement) are kept; the rest is matched.
    lines = stmt.strip().splitlines()
    lead = []
    while lines and lines[0].lstrip().startswith("--"):
        lead.append(lines.pop(0))
    body = "\n".join(lines)
    m = _ALTER_SYSTEM.match(body)
    if not m:
        return stmt
    verb, name, value = m.group(1).upper(), m.group(2), m.group(3)
    value = value.strip().strip("'") if value else None
    label = LABELS.get(ctx.service, ctx.service)
    how = _instruction(ctx.service, name, value, verb == "RESET")
    instead = " ".join(body.split())
    return "\n".join([*lead, f"-- {label}: {how} (instead of: {instead})"])


# ----------------------------------------------------------------------------------------------
# CDC011


def _cdc011(ctx: Context) -> Finding:
    service = ctx.service or ""
    label = LABELS.get(service, service)
    hits = ctx.facts.get("service_markers", {})
    markers: list[Marker] = hits.get(service, [])
    seen = ", ".join(f"{m.kind} {m.name}" for m in markers) or "no marker recorded"
    others = [LABELS[s] for s in PRIORITY if s in hits and s != service]
    if ctx.facts.get("service_forced"):
        detail = f"Set with --service {service}, not detected from the database."
        if markers:
            detail += f" Markers seen: {seen}."
    else:
        detail = (
            f"Matched: {seen}. The names come from the vendor's public documentation and have "
            f"not been checked on a live {label} service, so a wrong match or a miss is possible."
        )
    if others:
        detail += f" Markers of {', '.join(others)} were found too; {label} was picked first."
    f = finding(
        ctx,
        "CDC011",
        "info",
        service,
        f"Managed service detected: {label}",
        detail,
        "Change settings through the service's own knobs: ALTER SYSTEM statements in the fix SQL "
        "are turned into a comment that names them, and the other findings name the service's "
        "setting where it is documented.",
    )
    return dataclasses.replace(f, docs_url=markers[0].source) if markers else f


# ----------------------------------------------------------------------------------------------
# CDC012


@dataclass(frozen=True)
class Risk:
    key: str
    service: str
    applies: Callable[[Context], bool]
    title: str
    detail: str
    fix: str
    source: str


def _unlimited(ctx: Context) -> bool:
    """max_slot_wal_keep_size is -1 (a stalled slot may keep WAL without a limit)."""
    return ctx.settings.get("max_slot_wal_keep_size", "-1") == "-1"


_KEEP = "max_slot_wal_keep_size is -1, so a stalled slot has no limit. "
_WATCH = (
    "Keep a consumer reading from every logical slot, alert on slot lag, and set a finite "
    "max_slot_wal_keep_size where the service lets you."
)

RISKS: tuple[Risk, ...] = (
    Risk(
        "unread_slot_fills_storage",
        "rds",
        _unlimited,
        "RDS: a logical slot that is not read may fill the instance storage",
        _KEEP + "The AWS documentation says that if you set up a logical replication slot and "
        "don't read from it, data can be written and quickly fill up your DB instance's storage.",
        _WATCH,
        RDS_LOGICAL,
    ),
    Risk(
        "unread_slot_fills_storage",
        "aurora",
        _unlimited,
        "Aurora: an inactive logical slot may hold back vacuum",
        _KEEP + "The AWS documentation says that leaving a logical replication slot inactive "
        "prevents the vacuum from removing obsolete tuples from tables, and recommends "
        "monitoring slots and removing inactive ones.",
        _WATCH,
        AURORA_LOGICAL,
    ),
    Risk(
        "unread_slot_fills_storage",
        "cloudsql",
        _unlimited,
        "Cloud SQL: a slot that is not used may keep WAL indefinitely",
        _KEEP + "The Cloud SQL documentation says that a slot that is not actively used to "
        "track data causes PostgreSQL to hold onto WAL segments indefinitely, so the disk space "
        "grows indefinitely.",
        _WATCH,
        CLOUDSQL_LOGICAL,
    ),
    Risk(
        "unread_slot_fills_storage",
        "azure",
        _unlimited,
        "Azure: a slot whose subscriber is gone may fill the storage and make the server read-only",
        _KEEP + "The Azure documentation says WAL files accumulate on the primary when the "
        "subscriber no longer exists, that the server switches to read-only mode when storage "
        "usage reaches 95 percent or less than 5 GiB is free, and that an unused slot may be "
        "dropped automatically once a storage threshold is exceeded.",
        "Drop the slot of a subscriber that no longer exists. " + _WATCH,
        AZURE_LOGICAL,
    ),
    Risk(
        "unread_slot_fills_storage",
        "supabase",
        _unlimited,
        "Supabase: the slot retention limit is not sized",
        _KEEP + "The Supabase documentation says you still need to size max_slot_wal_keep_size "
        "for your write rate and expected replication lag, then monitor the slot.",
        "Set it with supabase postgres-config update --config max_slot_wal_keep_size=<size> (the "
        "custom config page lists it as CLI only, no restart), and monitor the slot.",
        SUPABASE_MANUAL,
    ),
    Risk(
        "failover_slots",
        "azure",
        lambda c: (
            c.major <= 16
            and "pg_failover_slots" not in c.settings.get("shared_preload_libraries", "")
        ),
        "Azure: logical slots may not survive a high-availability failover",
        "On PostgreSQL 16 and earlier the Azure documentation says logical replication slots "
        "are not preserved during failover on servers with high availability, and points to the "
        "pg_failover_slots extension with hot_standby_feedback = on. pg_failover_slots is not in "
        "shared_preload_libraries here.",
        "If the server uses high availability, add pg_failover_slots to shared_preload_libraries "
        "and set hot_standby_feedback = on, or move to PostgreSQL 17 or later.",
        AZURE_LOGICAL,
    ),
    Risk(
        "failover_slots",
        "azure",
        lambda c: c.major >= 17 and c.settings.get("sync_replication_slots", "off") != "on",
        "Azure: logical slots may not survive a high-availability failover",
        "From PostgreSQL 17 the Azure documentation says slot synchronization is supported "
        "natively, and slots are preserved after a failover when sync_replication_slots and "
        "hot_standby_feedback are set. sync_replication_slots is off here, and only slots "
        "created with the failover option are synchronized.",
        "If the server uses high availability, set sync_replication_slots and "
        "hot_standby_feedback on, and create the consumer's slot with the failover option.",
        AZURE_LOGICAL,
    ),
    Risk(
        "reader_decoding",
        "aurora",
        lambda c: c.in_recovery and c.major >= 16,
        "Aurora: logical decoding from a reader is not supported",
        "This server is in recovery, so the DSN may point at a reader. The AWS documentation "
        "says that PostgreSQL 16 added logical decoding from read replicas and that this "
        "feature isn't supported on Aurora PostgreSQL.",
        "Connect the consumer to the writer instance.",
        AURORA_LOGICAL,
    ),
    Risk(
        "replica_publisher",
        "cloudsql",
        lambda c: c.in_recovery and c.major <= 15,
        "Cloud SQL: a read replica cannot publish on this version",
        "This server is in recovery, so the DSN may point at a read replica. The Cloud SQL "
        "documentation says that for versions 15 and earlier read replicas can't act as "
        "publishers, because PostgreSQL does not support logical decoding on read replicas "
        "there.",
        "Connect the consumer to the primary instance.",
        CLOUDSQL_LOGICAL,
    ),
    Risk(
        "inactive_slot_dropped",
        "neon",
        lambda c: True,
        "Neon: an inactive slot is removed after about 40 hours",
        "The Neon documentation says Neon automatically removes an inactive replication slot "
        "after approximately 40 hours, where inactive means flush_lsn has not moved for that "
        "long. A consumer that is stopped or that acknowledges less often loses its slot.",
        "Keep the consumer running, or make it acknowledge progress at least every 40 hours; "
        "plan to take a new snapshot if the slot is lost.",
        NEON_CONCEPTS,
    ),
    Risk(
        "slots_lost_on_upgrade",
        "aiven",
        lambda c: True,
        "Aiven: slots are not recovered after a major version upgrade or a power cycle",
        "The Aiven documentation says replication slots are recreated on the new primary after "
        "a failover or switchover, but are not recreated during power-on or power-off events "
        "and are not recovered after major version upgrades.",
        "After a major upgrade or a power cycle, create the slot again and take a new snapshot.",
        AIVEN_FAILOVER,
    ),
    Risk(
        "failover_slots",
        "crunchy",
        lambda c: c.major <= 16,
        "Crunchy Bridge: logical replication does not survive a failover before PostgreSQL 17",
        "The Crunchy Bridge documentation supports logical replication failover only when the "
        "publisher is a primary cluster on PostgreSQL 17 or later, with subscriptions created or "
        "altered with failover = true; this server is older.",
        "Plan to re-create the slot and take a new snapshot after a failover, or move to "
        "PostgreSQL 17 or later and use failover = true.",
        CRUNCHY_LOGICAL,
    ),
)


def _cdc012(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    for r in RISKS:
        if r.service != ctx.service or not r.applies(ctx):
            continue
        f = finding(ctx, "CDC012", "warn", r.key, r.title, f"{r.detail} Source: {r.source}", r.fix)
        out.append(dataclasses.replace(f, docs_url=r.source))
    return out


# ----------------------------------------------------------------------------------------------
# CDC013


def pooler_hint(host: str, port: int | None) -> tuple[str, str] | None:
    """(why, source) when the host or port looks like a pooler the vendor documents, else None."""
    for h in (x.strip().lower() for x in (host or "").split(",")):
        if h.split(".")[0].endswith("-pooler"):
            return (
                f"the host {h} has the -pooler suffix that Neon puts on its pooled connection "
                "string; Neon says logical replication is not compatible with connection poolers",
                NEON_LOGICAL,
            )
        if h.endswith(".pooler.supabase.com"):
            return (
                f"the host {h} is a Supabase pooler endpoint (the form of the pooled connection "
                "string in the Supabase documentation); a third-party guide says to use the "
                "direct connection string because PgBouncer does not support logical replication",
                SUPABASE_ROLES,
            )
    if port == 6432:
        return (
            "port 6432 is PgBouncer's default listen_port, so this may be a PgBouncer pooler",
            PGBOUNCER_CONFIG,
        )
    return None


def _cdc013(ctx: Context) -> list[Finding]:
    info = getattr(getattr(ctx.db, "conn", None), "info", None)
    host = getattr(info, "host", "") or ""
    port = getattr(info, "port", None)
    hint = pooler_hint(host, port)
    if hint is None:
        return []
    why, source = hint
    f = finding(
        ctx,
        "CDC013",
        "warn",
        "dsn",
        f"The connection to {host}:{port} looks like a connection pooler",
        f"It matches because {why}. This tool only runs SELECT and SHOW, which work through a "
        "pooler, so its own checks are unaffected; what matters is the DSN the consumer uses. "
        "A pooler may not carry the replication connection a logical consumer opens and keeps "
        f"open. Source: {source}",
        "Point the consumer at the database's direct connection string and keep the pooled one "
        "for application traffic.",
    )
    return [dataclasses.replace(f, docs_url=source)]


def run(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    if ctx.service:
        out.append(_cdc011(ctx))
        out.extend(_cdc012(ctx))
    out.extend(_cdc013(ctx))
    return out
