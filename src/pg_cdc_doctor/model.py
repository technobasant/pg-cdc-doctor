"""Data model shared by the checks and the report."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .profiles import GENERIC, ConsumerProfile
from .util import quote_ident

if TYPE_CHECKING:
    from .connect import Db
    from .debezium import DebeziumConfig

SEVERITIES = ("fail", "warn", "info", "ok")
RANK = {"ok": 0, "info": 1, "warn": 2, "fail": 3}

# Report areas in the order the text report prints them (key, heading). Every catalogue entry's
# "area" is one of these keys. The run order of the check modules is in checks/__init__.py.
AREAS: tuple[tuple[str, str], ...] = (
    ("server", "Server"),
    ("service", "Managed service"),
    ("role", "Role"),
    ("slots", "Replication slots"),
    ("runtime", "Runtime health"),
    ("tables", "Tables"),
    ("consumer", "Consumer fit"),
    ("publication", "Publication"),
    ("failover", "Failover and standby"),
    ("debezium", "Debezium config"),
    ("connect", "Kafka Connect"),
    ("native", "Native logical replication"),
)

# How a fix_sql statement is applied: online (no restart), restart (needs a server restart to take
# effect), destructive (drops something; written commented out). "" means no SQL is offered.
FIX_KINDS = ("", "online", "restart", "destructive")

# First line of a fix_sql statement that belongs on the subscriber (--target-dsn), not on the
# server behind --dsn. fixsql routes such statements to a second script.
ON_TARGET = "-- run on the TARGET (the subscriber), not on the publisher"


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str  # fail | warn | info | ok
    title: str
    detail: str = ""
    fix: str = ""
    docs_url: str = ""
    subject: str = ""  # table, slot, publication or setting the finding is about
    area: str = ""  # one of the AREAS keys
    # SQL the operator can review and run to fix this finding. The tool never executes it:
    # fixsql.render writes it to a file (--fix-sql). Each item is one statement, ending in ";",
    # and may start with "--" comment lines.
    fix_sql: tuple[str, ...] = ()
    fix_kind: str = ""  # "" | online | restart | destructive, see FIX_KINDS

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"bad severity {self.severity!r}")
        if self.fix_kind not in FIX_KINDS:
            raise ValueError(f"bad fix_kind {self.fix_kind!r} (allowed: {', '.join(FIX_KINDS)})")
        if isinstance(self.fix_sql, str):
            raise TypeError("fix_sql is a tuple of statements, not one string")
        object.__setattr__(self, "fix_sql", tuple(self.fix_sql))
        if self.fix_sql and not self.fix_kind:
            raise ValueError("fix_sql needs a fix_kind (online, restart or destructive)")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "area": self.area,
            "subject": self.subject,
            "title": self.title,
            "detail": self.detail,
            "fix": self.fix,
            "docs_url": self.docs_url,
            "fix_sql": list(self.fix_sql),
            "fix_kind": self.fix_kind,
        }


@dataclass(frozen=True)
class Options:
    publication: str | None = None
    tables: tuple[tuple[str, str], ...] | None = None  # (schema, table) pairs from --tables
    slot: str | None = None
    max_retained_wal: int = 5 * 1024**3
    long_xact_minutes: float = 15.0
    consumer: str = "generic"  # --consumer: a key of profiles.PROFILES
    ignore: tuple[str, ...] = ()  # --ignore ID or ID:SUBJECT, applied to the findings by the CLI
    sample_seconds: float = 0.0  # --sample: the only thing that waits; 0 = point in time
    connect_url: str | None = None  # --connect-url: Kafka Connect REST base URL
    connector: str | None = None  # --connector: connector name on that Connect cluster
    service: str | None = None  # --service: a key of checks.service.LABELS, or "none"


@dataclass(frozen=True)
class TableInfo:
    oid: int
    schema: str
    name: str
    relkind: str  # r | p
    persistence: str  # p permanent | u unlogged
    replident: str  # d default | n nothing | f full | i index
    ispartition: bool
    has_pk: bool
    toastable: bool
    has_generated: bool
    can_select: bool
    ancestors: tuple[int, ...] = ()
    has_replident_index: bool = True  # an index with indisreplident (only meaningful for 'i')

    @property
    def qname(self) -> str:
        """schema.table for subjects and titles. Not for SQL: use sql_name."""
        return f"{self.schema}.{self.name}"

    @property
    def sql_name(self) -> str:
        """schema.table quoted so that the text can be pasted into psql."""
        return f"{quote_ident(self.schema)}.{quote_ident(self.name)}"


@dataclass(frozen=True)
class PubInfo:
    oid: int
    name: str
    alltables: bool
    insert: bool
    update: bool
    delete: bool
    truncate: bool
    viaroot: bool
    gencols: str | None  # pg_publication.pubgencols when the column exists (PG18+), else None


@dataclass
class Context:
    db: Db
    ver_num: int
    ver_str: str
    opts: Options
    settings: dict[str, str]
    all_tables: list[TableInfo] = field(default_factory=list)
    scope_tables: list[TableInfo] = field(default_factory=list)
    scope: dict[str, Any] = field(default_factory=dict)
    publication: PubInfo | None = None
    pub_missing: str | None = None
    pub_table_oids: set[int] = field(default_factory=set)
    unsupported: bool = False
    standby: Db | None = None  # --standby-dsn, a connection to a server in recovery
    standby_target: str = ""
    debezium: DebeziumConfig | None = None  # --debezium
    facts: dict[str, Any] = field(default_factory=dict)  # query results shared between checks
    profile: ConsumerProfile = GENERIC  # the consumer's rules (--consumer)
    service: str | None = None  # managed service detected by checks/service.detect, else None
    target: Db | None = None  # --target-dsn: the subscriber, a read-only connection
    connect: Any | None = None  # Kafka Connect REST client (--connect-url)
    in_recovery: bool = False  # the server behind --dsn is a standby

    @property
    def major(self) -> int:
        return self.ver_num // 10000

    def setting(self, name: str) -> str | None:
        return self.settings.get(name)

    @property
    def checkable_tables(self) -> list[TableInfo]:
        """Scope tables whose own replica identity and privileges matter.

        Partitioned parents only matter when the publication publishes via the root, and the
        leaves of such a publication are then not published under their own names.
        """
        via_root = bool(self.publication and self.publication.viaroot)
        out = []
        for t in self.scope_tables:
            if t.relkind == "p" and not via_root:
                continue
            if t.ispartition and via_root:
                continue
            out.append(t)
        return out
