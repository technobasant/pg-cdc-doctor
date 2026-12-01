"""Data model shared by the checks and the report."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .util import quote_ident

if TYPE_CHECKING:
    from .connect import Db
    from .debezium import DebeziumConfig

SEVERITIES = ("fail", "warn", "info", "ok")
RANK = {"ok": 0, "info": 1, "warn": 2, "fail": 3}


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str  # fail | warn | info | ok
    title: str
    detail: str = ""
    fix: str = ""
    docs_url: str = ""
    subject: str = ""  # table, slot, publication or setting the finding is about
    area: str = ""  # server | role | slots | tables | publication | failover | debezium

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"bad severity {self.severity!r}")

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
        }


@dataclass(frozen=True)
class Options:
    publication: str | None = None
    tables: tuple[tuple[str, str], ...] | None = None  # (schema, table) pairs from --tables
    slot: str | None = None
    max_retained_wal: int = 5 * 1024**3
    long_xact_minutes: float = 15.0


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
