"""Catalogue entries for the native logical replication subscriber (WS5).

These checks run when --target-dsn names the subscriber. Each entry names the documentation page
the rule comes from; `page` is resolved against the server's major version (catalog.docs_url), and
a rule that rests on another page cites it as a full URL in `why`.
"""

from __future__ import annotations

_DOCS = "https://www.postgresql.org/docs"

CHECKS: dict[str, dict[str, str]] = {
    "CDC070": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscriber worker and origin capacity",
        "what": "The subscriber's max_logical_replication_workers, max_worker_processes, "
        "max_sync_workers_per_subscription or origin limit (max_replication_slots up to 17, "
        "max_active_replication_origins from 18) is too low for its subscriptions and for the "
        "tables still being copied.",
        "why": "Each enabled subscription needs an apply worker and each table being copied a "
        "table synchronization worker, all taken from max_logical_replication_workers, which "
        "in turn comes out of max_worker_processes. Every subscription also keeps a replication "
        "origin. With too few of any of them a subscription never starts, or its tables stay "
        "in state i and are never copied, and nothing in the subscriber's SQL says why. "
        f"{_DOCS}/17/logical-replication-config.html (subscribers); "
        f"{_DOCS}/18/runtime-config-replication.html (max_active_replication_origins, new in 18).",
        "fix": "Raise the setting on the subscriber to the value in the finding. "
        "max_logical_replication_workers, max_worker_processes and the origin limit need a "
        "restart; max_sync_workers_per_subscription only a reload. The fix script runs on the "
        "TARGET.",
        "versions": "13-19",
        "page": "logical-replication-config.html",
    },
    "CDC071": {
        "area": "native",
        "severity": "fail (missing) / warn (type differs)",
        "name": "published table or column missing on the subscriber",
        "what": "A table the publication sends does not exist on the subscriber, is not a table "
        "there, lacks a published column (a column list is respected from 15), has a NOT NULL "
        "column without a default that is not published, or has a published column of another "
        "type.",
        "why": "The schema is not replicated. Tables are matched by qualified name and columns by "
        "name; the apply worker stops with a missing relation or column error and retries "
        "forever. A column the subscriber has extra gets its default, so a NOT NULL one without "
        "a default fails every INSERT. Types need not match as long as the text form of the "
        "value converts, so a different type is a warn; with binary = true the types must "
        f"match. {_DOCS}/17/logical-replication-subscription.html; "
        f"{_DOCS}/17/logical-replication-restrictions.html (only tables are replicated).",
        "fix": "Create the table on the subscriber with the published columns (pg_dump "
        "--schema-only -t TABLE on the publisher prints the definition).",
        "versions": "13-19",
        "page": "logical-replication-subscription.html",
    },
    "CDC072": {
        "area": "native",
        "severity": "fail / warn (per table)",
        "name": "subscriber table lacks the replica identity key",
        "what": "When the publication sends UPDATE or DELETE: the subscriber table has no primary "
        "key or replica identity index (fail), has one on columns the publisher's replica "
        "identity does not send (fail), or the publisher uses REPLICA IDENTITY FULL and the "
        "subscriber has no index the apply worker can use (warn: every change scans the "
        "table).",
        "why": "The apply worker finds the row to change by the subscriber table's primary key or "
        "replica identity index, whose columns must be among those the publisher sends; "
        "without one, the first UPDATE or DELETE stops the subscription with an error. With "
        "REPLICA IDENTITY FULL on the publisher the subscriber looks for an index of its own "
        "and falls back to a sequential scan of the table for every changed row; from "
        "PostgreSQL 16 a non-partial B-tree index whose first column is a plain column "
        "qualifies, before 16 only the primary key or replica identity index. "
        f"{_DOCS}/17/logical-replication-publication.html (replica identity); "
        f"{_DOCS}/16/logical-replication-publication.html. The rule is encoded permissively: "
        "the tool also accepts a hash index, so on a server that cannot use one it stays "
        "silent where the table is still scanned.",
        "fix": "Add a primary key, or ALTER TABLE ... REPLICA IDENTITY USING INDEX, on the "
        "subscriber table, on the columns of the publisher's identity; for REPLICA IDENTITY "
        "FULL create an index on the columns the rows are found by.",
        "versions": "13-19",
        "page": "logical-replication-publication.html",
    },
    "CDC073": {
        "area": "native",
        "severity": "warn",
        "name": "sequences not synchronized",
        "what": "Before PostgreSQL 19: a sequence owned by a published table is behind the "
        "publisher's on the subscriber. On 19 with a FOR ALL SEQUENCES publication: a "
        "sequence of the subscription is not in state ready, was synchronized at an earlier "
        "page LSN than the publisher's pg_get_sequence_data() reports, or differs in value.",
        "why": "Logical replication does not carry sequence values before PostgreSQL 19, so the "
        "subscriber's sequences stay where they were and, after a cutover, its first INSERTs "
        "reuse ids the publisher already handed out. On 19 a sequence is copied only by "
        "CREATE SUBSCRIPTION, REFRESH PUBLICATION and REFRESH SEQUENCES, never continuously, "
        "and the LSN recorded for it moves only about every 32 values, so the tool compares "
        "the values as well. "
        f"{_DOCS}/17/logical-replication-restrictions.html (sequences are not replicated); "
        f"{_DOCS}/19/logical-replication-sequences.html; "
        f"{_DOCS}/19/sql-altersubscription.html (REFRESH SEQUENCES).",
        "fix": "Stop writes on the publisher, then on 19 run ALTER SUBSCRIPTION ... REFRESH "
        "SEQUENCES; before 19 read each sequence on the publisher and SELECT setval(...) the "
        "same value on the subscriber. The fix script runs on the TARGET.",
        "versions": "13-19",
        "page": "logical-replication-restrictions.html",
    },
    "CDC074": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscription state, apply/sync errors, conflicts",
        "what": "A subscription is disabled, is enabled with no apply worker, names a publication "
        "the publisher does not have, has tables not in state r (ready), or "
        "pg_stat_subscription_stats counts apply or sync errors (15 and later) or conflicts "
        "(confl_* columns, 18 and later).",
        "why": "A subscription in any of these states is not catching up, and the publisher's "
        "slot keeps the WAL it has not confirmed. The counters are cumulative since the "
        "statistics were last reset, so they point at the subscriber's log rather than prove "
        "a current failure. Every query on the view is version-aware: it does not exist "
        "before 15; 18 adds the confl_* columns; 19 splits the sync errors into "
        "sync_seq_error_count and sync_table_error_count and adds confl_update_deleted. "
        f"{_DOCS}/17/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS; "
        f"{_DOCS}/18/logical-replication-conflicts.html; "
        f"{_DOCS}/19/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS.",
        "fix": "Read the subscriber's log for the error and fix its cause (a missing table, "
        "column or key, a conflicting row, a privilege), then ALTER SUBSCRIPTION ... ENABLE if "
        "the subscription was disabled.",
        "versions": "13-19",
        "page": "monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION",
    },
    "CDC075": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscription's slot on the publisher",
        "what": "The slot a subscription names does not exist on the publisher, has lost its WAL, "
        "has no walsender attached, or retains more WAL than --max-retained-wal.",
        "why": "A subscription whose slot is missing cannot stream and logs an error on every "
        "retry; an inactive slot makes the publisher keep WAL for a subscriber that is not "
        "reading it. The subscription's connection string is readable by superusers only, so "
        "the tool matches the slot by name (--slot) and by the publication (--publication) and "
        "does not prove that --dsn is the subscription's publisher. "
        f"{_DOCS}/17/logical-replication-subscription.html#LOGICAL-REPLICATION-SUBSCRIPTION-SLOT; "
        f"{_DOCS}/17/view-pg-replication-slots.html.",
        "fix": "Find out why the subscriber is not consuming (CDC074 and the subscriber's log); "
        "recreate the subscription when its slot is gone.",
        "versions": "13-19",
        "page": "logical-replication-subscription.html#LOGICAL-REPLICATION-SUBSCRIPTION-SLOT",
    },
    "CDC078": {
        "area": "native",
        "severity": "warn",
        "name": "subscription failover vs publisher standby (17+)",
        "what": "The publisher has a physical standby and the subscription's failover option is "
        "off.",
        "why": "A slot that is not marked failover is not synchronized to the standby, so after "
        "the standby is promoted the subscription finds no slot and must be recreated and "
        "copied again. The option cannot be changed on an enabled subscription or inside a "
        "transaction block (measured on 19: both are refused), so the fix is three separate "
        "statements: DISABLE, SET (failover = true), ENABLE. "
        f"{_DOCS}/17/logical-replication-failover.html; "
        f"{_DOCS}/17/sql-altersubscription.html.",
        "fix": "On the subscriber run ALTER SUBSCRIPTION ... DISABLE; ALTER SUBSCRIPTION ... SET "
        "(failover = true); ALTER SUBSCRIPTION ... ENABLE, one at a time and not with "
        "psql -1; also set synchronized_standby_slots on the publisher (CDC053) and "
        "sync_replication_slots on the standby.",
        "versions": "17-19",
        "page": "logical-replication-failover.html",
    },
    "CDC079": {
        "area": "native",
        "severity": "ok/fail",
        "name": "cutover readiness summary",
        "what": "Whether a subscription is ready for a cutover: every table ready, no errors or "
        "conflicts, the slot within 16 MB of the publisher, the sequences handled, and no "
        "fail from CDC070 to CDC075. It is a fail that lists the blockers, otherwise ok.",
        "why": "A cutover while the subscriber lags, a table is still copying or the sequences "
        "are behind loses or duplicates data. The 16 MB lag limit is the tool's own number "
        "(one WAL segment), not a documented one; the readiness list follows the upgrade "
        "procedure of "
        f"{_DOCS}/17/logical-replication-upgrade.html.",
        "fix": "Clear each blocker (the findings above say how), then run the check again "
        "immediately before the cutover, with writes to the publisher stopped.",
        "versions": "13-19",
        "page": "logical-replication-upgrade.html",
    },
}
