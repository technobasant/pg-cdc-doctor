"""Catalogue entries for the consumer profiles (WS1): CDC016, CDC017, CDC036, CDC037, CDC039,
CDC046 and CDC047. They apply only with --consumer naming a profile (see docs/profiles.md): the
generic profile states no rules, so these checks stay silent without it.

Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC016": {
        "area": "consumer",
        "severity": "warn",
        "name": "worker settings below the consumer's rule",
        "what": "With --consumer: max_worker_processes, max_replication_slots or max_wal_senders "
        "is below what the consumer's documentation asks for. Some rules are fixed numbers (AWS "
        "DMS: at least 2 slots and 2 WAL senders), some are relations between settings (DMS: "
        "max_worker_processes at least the sum of max_logical_replication_workers, "
        "autovacuum_max_workers and max_parallel_workers; Datastream: max_wal_senders greater "
        "than max_replication_slots), and some scale with the logical slots (Fivetran: two WAL "
        "senders per slot).",
        "why": "Below its documented size the consumer cannot get a slot or a WAL sender, or the "
        "server cannot start the workers the consumer relies on, and the task fails to start or "
        "stalls. All three settings need a restart to change.",
        "fix": "Raise the setting named in the finding to the number in it, and restart the "
        "server in the next maintenance window.",
        "versions": "13-19",
        "page": "runtime-config-replication.html#GUC-MAX-WAL-SENDERS",
    },
    "CDC017": {
        "area": "consumer",
        "severity": "fail (below the range) / warn (above it)",
        "name": "consumer does not support this PostgreSQL version",
        "what": "With --consumer: the server's major version is below the oldest version the "
        "consumer's documentation supports (fail), or above the newest one it lists (warn). "
        "A profile with no documented bound for a side does not test that side.",
        "why": "Below the range the consumer may fail to connect or decode. Above it the vendor "
        "has not published support: the combination may work, but is not one you can raise "
        "with the vendor.",
        "fix": "Use a PostgreSQL major the consumer supports, or a consumer release that "
        "supports this one. For a version above the range, check the vendor's current list "
        "first.",
        "versions": "13-19",
        "page": "logical-replication.html",
    },
    "CDC036": {
        "area": "consumer",
        "severity": "fail (per table)",
        "name": "replica identity does not meet the consumer",
        "what": "With --consumer: a captured table's REPLICA IDENTITY is not one the consumer "
        "works with. The accepted set depends on the consumer, on whether the table has a "
        "primary key, and for AWS DMS on the decoding plugin (pglogical does not accept FULL). "
        "Lakeflow Connect needs FULL on tables with TOAST columns, Datastream limits FULL to 16 "
        "columns, and Materialize accepts only FULL. A table with no primary key is judged by "
        "CDC037 when the consumer requires one.",
        "why": "The consumer cannot build correct update and delete events without the identity "
        "it requires: it drops them, writes them wrongly, or stops.",
        "fix": "Set the table's replica identity to one the consumer accepts "
        "(ALTER TABLE ... REPLICA IDENTITY ...). FULL writes every old column value to the WAL "
        "on each update and delete.",
        "versions": "13-19",
        "page": "sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY",
    },
    "CDC037": {
        "area": "consumer",
        "severity": "fail (per table)",
        "name": "consumer needs a primary key",
        "what": "With --consumer: a captured table has no primary key, the consumer requires one, "
        "and the table's replica identity is not one the consumer accepts instead (for "
        "example Datastream and ClickPipes accept FULL or USING INDEX, Striim accepts FULL, "
        "Snowflake Openflow accepts USING INDEX, and Airbyte accepts nothing in place of a "
        "primary key).",
        "why": "The consumer uses the key to apply updates and deletes. Without one it ignores "
        "them (AWS DMS), skips the table, or fails the sync.",
        "fix": "Add a primary key to the table, or set a replica identity the consumer accepts "
        "when the finding offers one.",
        "versions": "13-19",
        "page": "ddl-constraints.html#DDL-CONSTRAINTS-PRIMARY-KEYS",
    },
    "CDC039": {
        "area": "consumer",
        "severity": "warn (consumer errors on TRUNCATE) / info (consumer ignores it)",
        "name": "TRUNCATE handling of the consumer",
        "what": "With --consumer: the publication publishes TRUNCATE and the consumer either "
        "stops on it (Materialize: warn) or skips it (Datastream, Airbyte, ClickPipes: info; the "
        "target keeps rows the source deleted). A consumer that replicates TRUNCATE gets no "
        "finding.",
        "why": "A consumer that stops on TRUNCATE halts replication on one statement. One that "
        "skips it leaves the target out of step with the source without any error.",
        "fix": "Remove truncate from the publication's publish list "
        "(ALTER PUBLICATION ... SET (publish = ...)), or handle TRUNCATE downstream by "
        "re-syncing the table.",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
    "CDC046": {
        "area": "consumer",
        "severity": "fail",
        "name": "publish_via_partition_root vs the consumer",
        "what": "With --consumer: publish_via_partition_root contradicts the consumer. "
        "Materialize does not support it (fail when true). Snowflake Openflow requires it for "
        "partitioned tables (fail when false and a partitioned table is in scope).",
        "why": "With the setting on, changes arrive under the partitioned table's name; off, "
        "under each partition's. A consumer that expects the other one maps the changes to the "
        "wrong table or cannot ingest the publication.",
        "fix": "Set publish_via_partition_root as the consumer requires "
        "(ALTER PUBLICATION ... SET (publish_via_partition_root = ...)).",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
    "CDC047": {
        "area": "consumer",
        "severity": "fail",
        "name": "FOR ALL TABLES / TABLES IN SCHEMA vs the consumer",
        "what": "With --consumer: the publication is FOR ALL TABLES or FOR TABLES IN SCHEMA and "
        "the consumer's documentation requires an explicit table list (Redpanda Connect).",
        "why": "The consumer cannot work from a publication that does not list its tables, or "
        "captures tables it should not.",
        "fix": "Create a publication FOR TABLE with the tables to capture, and point the "
        "consumer at it.",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
}
