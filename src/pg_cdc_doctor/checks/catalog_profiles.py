"""Catalogue entries for the consumer profiles (WS1).

Provisional wording: the owning workstream rewrites each entry when it implements the check.
Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC016": {
        "area": "consumer",
        "severity": "warn",
        "name": "worker settings below the consumer's rule",
        "what": "A worker-related server setting (max_replication_slots, max_wal_senders, "
        "max_worker_processes) is below what the selected --consumer profile requires.",
        "why": "Some consumers (for example AWS DMS) document a minimum for these settings and "
        "fail or stall below it.",
        "fix": "Raise the setting named in the finding to the consumer's documented minimum.",
        "versions": "13-19",
        "page": "runtime-config-replication.html#GUC-MAX-WAL-SENDERS",
    },
    "CDC017": {
        "area": "consumer",
        "severity": "fail",
        "name": "consumer does not support this PostgreSQL version",
        "what": "The server's major version is outside the range the selected --consumer profile "
        "supports.",
        "why": "A consumer outside its supported range may fail to connect or decode, or run "
        "unsupported.",
        "fix": "Use a PostgreSQL major the consumer supports, or a consumer release that supports "
        "this one.",
        "versions": "13-19",
        "page": "logical-replication.html",
    },
    "CDC036": {
        "area": "consumer",
        "severity": "fail (per table)",
        "name": "replica identity does not meet the consumer",
        "what": "A captured table's REPLICA IDENTITY is not one the selected --consumer profile "
        "works with.",
        "why": "The consumer cannot build correct update and delete events without the identity it "
        "requires.",
        "fix": "Change the table's replica identity to one the consumer accepts.",
        "versions": "13-19",
        "page": "sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY",
    },
    "CDC037": {
        "area": "consumer",
        "severity": "fail (per table)",
        "name": "consumer needs a primary key",
        "what": "A captured table has no primary key and the selected --consumer profile requires "
        "one.",
        "why": "The consumer uses the primary key to apply changes and cannot replicate the table "
        "without it.",
        "fix": "Add a primary key to the table.",
        "versions": "13-19",
        "page": "ddl-constraints.html#DDL-CONSTRAINTS-PRIMARY-KEYS",
    },
    "CDC039": {
        "area": "consumer",
        "severity": "warn",
        "name": "TRUNCATE handling of the consumer",
        "what": "The publication publishes TRUNCATE and the selected --consumer profile errors on "
        "it or ignores it.",
        "why": "A consumer that stops on, or silently skips, TRUNCATE leaves the target out of "
        "step with the source.",
        "fix": "Remove truncate from the publication's publish list, or handle TRUNCATE "
        "downstream.",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
    "CDC046": {
        "area": "consumer",
        "severity": "fail",
        "name": "publish_via_partition_root vs the consumer",
        "what": "The publication's publish_via_partition_root setting contradicts what the "
        "selected --consumer profile requires.",
        "why": "The consumer receives changes under the wrong table names and cannot map them to "
        "its target.",
        "fix": "Set publish_via_partition_root as the consumer requires.",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
    "CDC047": {
        "area": "consumer",
        "severity": "fail",
        "name": "FOR ALL TABLES / TABLES IN SCHEMA vs the consumer",
        "what": "The publication is FOR ALL TABLES or FOR TABLES IN SCHEMA and the selected "
        "--consumer profile does not accept that.",
        "why": "The consumer needs an explicit table list and fails or captures tables it should "
        "not.",
        "fix": "Publish an explicit list of tables with FOR TABLE.",
        "versions": "13-19",
        "page": "sql-createpublication.html",
    },
}
