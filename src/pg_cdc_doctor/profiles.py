"""Consumer profiles: what each CDC consumer needs from the PostgreSQL server, with its source.

A profile is data, not code. Every rule is a `Rule(value, source, note)`: the value is what the
consumer requires, `source` is the vendor page the rule comes from (a full https URL: principle 2,
every consumer rule cites where it comes from) and `note` is an optional caveat. A field that is
`None` means "the consumer states no rule": the checks then fall back to the generic
expectations of a pgoutput consumer.

Value shapes (the checks in checks/consumer.py and the profile-aware parts of checks/server.py,
slots.py and runtime.py read exactly these; `PROFILES` is filled by the workstream that owns
profiles, this module only fixes the shapes):

    plugins                  tuple[str, ...]  decoding plugins the consumer can read, in order of
                             preference, e.g. ("pgoutput",) or ("test_decoding", "pgoutput").
    min_pg, max_pg           int              oldest and newest PostgreSQL major the consumer
                             supports (inclusive), e.g. 13 and 18. Either may be absent.
    needs_publication        bool             the consumer reads a publication (pgoutput) and does
                             not create one itself.
    replica_identity         dict             the REPLICA IDENTITY settings (relreplident codes:
                             "d" default, "f" full, "i" index, "n" nothing) the consumer works
                             with. Keys, all optional: "allowed" (any table), "with_pk" and
                             "without_pk" (override "allowed" for tables that have / lack a primary
                             key) and "plugin_excludes" ({plugin: frozenset of codes}: codes that do
                             not work with that decoding plugin, e.g. FULL with pglogical).
                             Conditions that are their own fields: full_identity_max_columns and
                             toast_needs_full.
    needs_pk                 str              "all": every captured table needs a primary key
                             (a table without one is accepted only when its replica identity is in
                             replica_identity["without_pk"]); "update_delete": the same, but only
                             while the publication publishes updates or deletes.
    wal_sender_timeout       dict             {"zero_ok": bool, "min_ms": int | None,
                             "max_ms": int | None}: whether wal_sender_timeout = 0 is acceptable
                             and the allowed range in milliseconds (None = no bound).
    standby                  dict             {"forbidden": bool, "min_pg": int | None}: whether
                             the consumer may decode from a standby, and from which major on.
    via_root                 str              "required" or "forbidden": the publication's
                             publish_via_partition_root must be true / false.
    alltables_ok             bool             FOR ALL TABLES and TABLES IN SCHEMA publications
                             are acceptable to the consumer.
    truncate                 str              what the consumer does with TRUNCATE messages:
                             "error" (stops), "ignored" (skipped) or "replicated" (applied).
    heartbeat                str              "required" or "recommended": the consumer needs
                             heartbeat traffic to advance its slot on a quiet database.
    min_retention_hours      float            hours of WAL the slot must be able to retain while
                             the consumer is down (vendor's stated downtime tolerance).
    unbounded_keep_ok        bool             max_slot_wal_keep_size = -1 is acceptable (the
                             consumer cannot re-snapshot after an invalidated slot).
    idle_slot_timeout_min_s  int              smallest acceptable non-zero
                             idle_replication_slot_timeout in seconds (PostgreSQL 18+); 0 or this
                             value or larger is fine.
    wal_senders_per_slot     int              max_wal_senders the vendor asks for per logical
                             replication slot (1 for most; Fivetran asks for 2).
    workers                  dict             {setting_name: spec}: the minimum of that
                             PostgreSQL setting. spec has one of "min" (an integer), "sum_of" (a
                             tuple of other setting names: at least the sum of their values; the
                             AWS DMS max_worker_processes rule), "ge" (at least the value of
                             another setting) or "gt" (more than the value of another setting).
                             max_wal_senders is also judged against wal_senders_per_slot.
    full_identity_max_columns int             tables with REPLICA IDENTITY FULL and more columns
                             than this are flagged (the consumer's documented limit).
    toast_needs_full         bool             the consumer cannot rebuild unchanged TOASTed values,
                             so tables with TOAST-able columns need REPLICA IDENTITY FULL.

ConsumerProfile.docs is not a Rule: the vendor pages worth reading for this consumer as a whole.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Rule:
    value: Any
    source: str  # vendor page the rule comes from (full https URL)
    note: str = ""


@dataclass(frozen=True)
class ConsumerProfile:
    name: str
    title: str
    docs: tuple[str, ...] = ()
    plugins: Rule | None = None
    min_pg: Rule | None = None
    max_pg: Rule | None = None
    needs_publication: Rule | None = None
    replica_identity: Rule | None = None
    needs_pk: Rule | None = None
    wal_sender_timeout: Rule | None = None
    standby: Rule | None = None
    via_root: Rule | None = None
    alltables_ok: Rule | None = None
    truncate: Rule | None = None
    heartbeat: Rule | None = None
    min_retention_hours: Rule | None = None
    unbounded_keep_ok: Rule | None = None
    idle_slot_timeout_min_s: Rule | None = None
    wal_senders_per_slot: Rule | None = None
    workers: Rule | None = None
    full_identity_max_columns: Rule | None = None
    toast_needs_full: Rule | None = None


GENERIC = ConsumerProfile(name="generic", title="Generic pgoutput consumer")

_DEBEZIUM = "https://debezium.io/documentation/reference/stable/connectors/postgresql.html"
_CONFLUENT = (
    "https://docs.confluent.io/cloud/current/connectors/cc-postgresql-cdc-source-v2-debezium/"
    "cc-postgresql-cdc-source-v2-debezium.html"
)
_DMS = "https://docs.aws.amazon.com/dms/latest/userguide/CHAP_Source.PostgreSQL.html"
_DMS_SOURCES = "https://docs.aws.amazon.com/dms/latest/userguide/CHAP_Introduction.Sources.html"
_DS = "https://docs.cloud.google.com/datastream/docs"
_DS_SETUP = f"{_DS}/configure-your-source-postgresql-database"
_DS_SOURCE = f"{_DS}/sources-postgresql"
_DS_WAL = f"{_DS}/work-with-postgresql-database-wal-log-files"
_AIRBYTE = "https://docs.airbyte.com/integrations/sources/postgres"
_FIVETRAN = "https://fivetran.com/docs/connectors/databases/postgresql"
_FIVETRAN_SETUP = "https://fivetran.com/docs/connectors/databases/postgresql/setup-guide"
_CP = "https://clickhouse.com/docs/integrations/clickpipes/postgres"
_CP_FAQ = "https://clickhouse.com/docs/integrations/clickpipes/postgres/faq"
_MZ = "https://materialize.com/docs/ingest-data/postgres/"
_OPENFLOW = (
    "https://docs.snowflake.com/en/user-guide/data-integration/openflow/connectors/postgres/setup"
)
_LAKEFLOW = "https://docs.databricks.com/aws/en/ingestion/lakeflow-connect/postgresql-source-setup"
_REDPANDA = "https://docs.redpanda.com/redpanda-connect/components/inputs/postgres_cdc/"
_ESTUARY = "https://docs.estuary.dev/reference/Connectors/capture-connectors/PostgreSQL/"
_RISINGWAVE = "https://docs.risingwave.com/ingestion/sources/postgresql/pg-cdc"
_STRIIM = "https://www.striim.com/docs/en/configuring-postgresql-to-use-postgresql-reader.html"
_PG_LR = "https://www.postgresql.org/docs/current/logical-replication.html"

PROFILES: dict[str, ConsumerProfile] = {
    "generic": GENERIC,
    "debezium": ConsumerProfile(
        name="debezium",
        title="Debezium PostgreSQL connector",
        docs=(_DEBEZIUM,),
        plugins=Rule(("pgoutput", "decoderbufs"), _DEBEZIUM, "decoderbufs needs its library"),
    ),
    "confluent": ConsumerProfile(
        name="confluent",
        title="Confluent Cloud PostgreSQL CDC Source V2 (Debezium)",
        docs=(_CONFLUENT,),
        plugins=Rule(("pgoutput",), _CONFLUENT),
        min_pg=Rule(12, _CONFLUENT),
        max_pg=Rule(18, _CONFLUENT, "the page lists 12 to 18"),
        needs_publication=Rule(True, _CONFLUENT),
        standby=Rule(
            {"forbidden": False, "min_pg": 16},
            _CONFLUENT,
            "changelog: support for PostgreSQL 16 along with logical replication from standby",
        ),
    ),
    "dms": ConsumerProfile(
        name="dms",
        title="AWS DMS (PostgreSQL source)",
        docs=(_DMS, _DMS_SOURCES),
        plugins=Rule(
            ("pglogical", "test_decoding"), _DMS, "pglogical when installed, else test_decoding"
        ),
        max_pg=Rule(18, _DMS_SOURCES, "the page lists up to 18.x"),
        needs_publication=Rule(False, _DMS, "DMS reads through test_decoding or pglogical"),
        replica_identity=Rule(
            {"allowed": frozenset("dfi"), "plugin_excludes": {"pglogical": frozenset("f")}},
            _DMS,
            "FULL is supported with a logical decoding plugin, not with pglogical; "
            "NOTHING leaves no before image",
        ),
        needs_pk=Rule("all", _DMS, "no primary key: DMS ignores UPDATE and DELETE for the table"),
        wal_sender_timeout=Rule(
            {"zero_ok": True, "min_ms": 10000, "max_ms": 300000},
            _DMS,
            "0 is valid; a non-zero value below 10000 ms fails the task; keep it under 5 minutes",
        ),
        standby=Rule(
            {"forbidden": False, "min_pg": 16},
            _DMS,
            "RDS for PostgreSQL 16 and later read replicas with DMS 3.6.1 and later; "
            "Aurora read replicas are not supported",
        ),
        truncate=Rule("replicated", _DMS, "PostgreSQL 11 and later, DMS 3.5 and later"),
        heartbeat=Rule("recommended", _DMS, "HeartbeatEnable is off by default"),
        workers=Rule(
            {
                "max_worker_processes": {
                    "sum_of": (
                        "max_logical_replication_workers",
                        "autovacuum_max_workers",
                        "max_parallel_workers",
                    )
                },
                "max_replication_slots": {"min": 2},
                "max_wal_senders": {"min": 2},
            },
            _DMS,
        ),
    ),
    "datastream": ConsumerProfile(
        name="datastream",
        title="Google Datastream (PostgreSQL source)",
        docs=(_DS_SETUP, _DS_SOURCE, _DS_WAL),
        plugins=Rule(("pgoutput",), _DS_SOURCE),
        min_pg=Rule(10, _DS_SOURCE),
        needs_publication=Rule(True, _DS_SETUP),
        replica_identity=Rule(
            {"with_pk": frozenset("d"), "without_pk": frozenset("fi")},
            _DS_SETUP,
            "with a primary key the identity must be DEFAULT, not FULL or NOTHING; without one "
            "it must be FULL or USING INDEX, otherwise only INSERT events are replicated",
        ),
        needs_pk=Rule("all", _DS_SETUP, "a table without a primary key needs FULL or USING INDEX"),
        wal_sender_timeout=Rule(
            {"zero_ok": True, "min_ms": 600000, "max_ms": None}, _DS_WAL, "0 or at least 10 minutes"
        ),
        standby=Rule({"forbidden": False, "min_pg": 16}, _DS_SOURCE, "read replicas: 16 and later"),
        alltables_ok=Rule(True, _DS_SETUP, "allowed, with more load on source and Datastream"),
        truncate=Rule("ignored", _DS_SOURCE),
        full_identity_max_columns=Rule(
            16,
            _DS_SETUP,
            "more than 16 columns exceeds the BigQuery limit for primary keys in MERGE",
        ),
        workers=Rule({"max_wal_senders": {"gt": "max_replication_slots"}}, _DS_WAL),
    ),
    "airbyte": ConsumerProfile(
        name="airbyte",
        title="Airbyte Postgres source (CDC)",
        docs=(_AIRBYTE,),
        plugins=Rule(("pgoutput",), _AIRBYTE),
        min_pg=Rule(14, _AIRBYTE, "CDC requires PostgreSQL 14 or later (Debezium 3.4)"),
        needs_publication=Rule(True, _AIRBYTE),
        needs_pk=Rule(
            "all", _AIRBYTE, "incremental sync is only supported for tables with a primary key"
        ),
        standby=Rule({"forbidden": False, "min_pg": 16}, _AIRBYTE, "16.1 and connector 3.6.21"),
        truncate=Rule("ignored", _AIRBYTE, "TRUNCATE and ALTER do not appear in the logs"),
        heartbeat=Rule(
            "recommended", _AIRBYTE, "low-activity databases, connector 3.8.10 and later"
        ),
        wal_senders_per_slot=Rule(1, _AIRBYTE),
    ),
    "fivetran": ConsumerProfile(
        name="fivetran",
        title="Fivetran PostgreSQL connector (logical replication)",
        docs=(_FIVETRAN, _FIVETRAN_SETUP),
        plugins=Rule(("pgoutput",), _FIVETRAN_SETUP),
        max_pg=Rule(18, _FIVETRAN, "the page lists 10 to 18"),
        needs_publication=Rule(True, _FIVETRAN_SETUP),
        wal_sender_timeout=Rule(
            {"zero_ok": True, "min_ms": None, "max_ms": 0}, _FIVETRAN_SETUP, "only 0"
        ),
        standby=Rule({"forbidden": False, "min_pg": 16}, _FIVETRAN, "Aurora standby unsupported"),
        idle_slot_timeout_min_s=Rule(86400, _FIVETRAN_SETUP, "0, or at least 24 hours"),
        wal_senders_per_slot=Rule(2, _FIVETRAN_SETUP, "at least twice the number of logical slots"),
    ),
    "clickpipes": ConsumerProfile(
        name="clickpipes",
        title="ClickHouse ClickPipes for Postgres",
        docs=(_CP, _CP_FAQ),
        min_pg=Rule(12, _CP),
        needs_publication=Rule(True, _CP),
        replica_identity=Rule(
            {"allowed": frozenset("dfi"), "without_pk": frozenset("fi")},
            _CP_FAQ,
            "with a primary key DEFAULT is fine; without one FULL or USING INDEX",
        ),
        needs_pk=Rule("all", _CP_FAQ, "a table without a primary key needs FULL or USING INDEX"),
        truncate=Rule("ignored", _CP_FAQ),
        min_retention_hours=Rule(48, _CP_FAQ, "retain at least two days' worth of WAL"),
        workers=Rule({"max_replication_slots": {"min": 4}, "max_wal_senders": {"min": 2}}, _CP),
    ),
    "materialize": ConsumerProfile(
        name="materialize",
        title="Materialize PostgreSQL source",
        docs=(_MZ,),
        min_pg=Rule(11, _MZ),
        needs_publication=Rule(True, _MZ),
        replica_identity=Rule(
            {"allowed": frozenset("f")},
            _MZ,
            "a replica identity other than FULL later puts the source into an error state",
        ),
        via_root=Rule("forbidden", _MZ, "ingests one table per partition"),
        alltables_ok=Rule(True, _MZ),
        truncate=Rule("error", _MZ, "TRUNCATE puts the source into an error state"),
        unbounded_keep_ok=Rule(False, _MZ, "recommends a reasonable max_slot_wal_keep_size (13+)"),
    ),
    "openflow": ConsumerProfile(
        name="openflow",
        title="Snowflake Openflow Connector for PostgreSQL",
        docs=(_OPENFLOW,),
        needs_publication=Rule(True, _OPENFLOW),
        replica_identity=Rule(
            {"with_pk": frozenset("d"), "without_pk": frozenset("i")},
            _OPENFLOW,
            "primary key: DEFAULT; without one a unique index with REPLICA IDENTITY USING INDEX",
        ),
        needs_pk=Rule("all", _OPENFLOW, "a table without a primary key needs a unique index"),
        via_root=Rule("required", _OPENFLOW, "partitioned tables, PostgreSQL 15 and later"),
        min_retention_hours=Rule(72, _OPENFLOW, "hold at least 72 hours of WAL at peak"),
        wal_senders_per_slot=Rule(1, _OPENFLOW),
    ),
    "lakeflow": ConsumerProfile(
        name="lakeflow",
        title="Databricks Lakeflow Connect (PostgreSQL)",
        docs=(_LAKEFLOW,),
        plugins=Rule(("pgoutput",), _LAKEFLOW),
        min_pg=Rule(13, _LAKEFLOW),
        needs_publication=Rule(True, _LAKEFLOW),
        replica_identity=Rule(
            {"with_pk": frozenset("df"), "without_pk": frozenset("f")},
            _LAKEFLOW,
            "no primary key: FULL; primary key with TOASTable columns: FULL",
        ),
        toast_needs_full=Rule(True, _LAKEFLOW, "primary key with large variable-length columns"),
        unbounded_keep_ok=Rule(
            False, _LAKEFLOW, "max_slot_wal_keep_size = -1 allows unbounded WAL"
        ),
        wal_senders_per_slot=Rule(1, _LAKEFLOW, "max_wal_senders at least the slots in use"),
    ),
    "redpanda": ConsumerProfile(
        name="redpanda",
        title="Redpanda Connect postgres_cdc",
        docs=(_REDPANDA,),
        min_pg=Rule(14, _REDPANDA),
        standby=Rule(
            {"forbidden": True, "min_pg": None},
            _REDPANDA,
            "primary only, no read replica or standby",
        ),
        alltables_ok=Rule(
            False,
            _REDPANDA,
            "with a tables list set, a FOR ALL TABLES or FOR TABLES IN SCHEMA publication fails "
            "to start",
        ),
        workers=Rule({"max_wal_senders": {"ge": "max_replication_slots"}}, _REDPANDA),
    ),
    "estuary": ConsumerProfile(
        name="estuary",
        title="Estuary Flow source-postgres",
        docs=(_ESTUARY,),
        min_pg=Rule(10, _ESTUARY),
        needs_publication=Rule(True, _ESTUARY),
        heartbeat=Rule("recommended", _ESTUARY, "a heartbeat table for read-only captures"),
    ),
    "risingwave": ConsumerProfile(
        name="risingwave",
        title="RisingWave postgres-cdc",
        docs=(_RISINGWAVE,),
        min_pg=Rule(10, _RISINGWAVE),
        max_pg=Rule(18, _RISINGWAVE, "the page lists 10 through 18"),
        needs_publication=Rule(True, _RISINGWAVE),
    ),
    "striim": ConsumerProfile(
        name="striim",
        title="Striim PostgreSQL Reader",
        docs=(_STRIIM,),
        plugins=Rule(("wal2json",), _STRIIM, "wal2json only; format 1 or 2"),
        needs_publication=Rule(False, _STRIIM, "wal2json reads without a publication"),
        replica_identity=Rule(
            {"allowed": frozenset("dfi"), "without_pk": frozenset("f")},
            _STRIIM,
            "tables need a primary key or REPLICA IDENTITY FULL",
        ),
        needs_pk=Rule("all", _STRIIM, "a table without a primary key needs REPLICA IDENTITY FULL"),
        standby=Rule({"forbidden": True, "min_pg": None}, _STRIIM, "the slot is on the primary"),
    ),
    "native": ConsumerProfile(
        name="native",
        title="Native logical replication (CREATE SUBSCRIPTION)",
        docs=(_PG_LR,),
        plugins=Rule(("pgoutput",), _PG_LR),
        needs_publication=Rule(True, _PG_LR),
        alltables_ok=Rule(True, _PG_LR),
        truncate=Rule("replicated", _PG_LR, "applied on the subscriber"),
        standby=Rule(
            {"forbidden": False, "min_pg": 16},
            "https://www.postgresql.org/docs/current/logicaldecoding-explanation.html",
            "logical decoding on a standby needs PostgreSQL 16",
        ),
    ),
}


def names() -> list[str]:
    return sorted(PROFILES)


def get(name: str) -> ConsumerProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise KeyError(
            f"unknown consumer profile {name!r}; known profiles: {', '.join(names())}"
        ) from None
