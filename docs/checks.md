# Checks

Every check has a stable ID. `fail` means the consumer will not start or the product's writes will break; `warn` means a risk to the consumer's health; `info` is something to know; `ok` lines are shown in the text report for checks that passed.

This file is generated from `src/pg_cdc_doctor/checks/catalog.py` (`uv run python scripts/gen_checks_doc.py`); a test fails if it is out of date. Links go to the PostgreSQL documentation for the server's major version.

Scope: the *captured tables* are the tables listed with `--tables`, else the publication's tables with `--publication` (a `FOR ALL TABLES` publication means all user tables), else all user tables in non-system schemas (extension-owned and temporary tables are left out). When both are given, the publication is checked against the listed tables (CDC044). Partitioned parents are checked as tables only when the publication publishes via the partition root; otherwise the leaf partitions are.

## Server

### CDC001: wal_level is not logical

- **Severity:** fail
- **What it means:** The server setting wal_level is 'replica' or 'minimal'.
- **Why it matters for CDC:** Logical decoding needs wal_level = logical. Without it a logical slot cannot be created and no CDC consumer can start.
- **Fix:** Set wal_level = logical and restart PostgreSQL. On managed services the knob is different: rds.logical_replication = 1 in the parameter group (RDS, Aurora), the cloudsql.logical_decoding flag (Cloud SQL), wal_level in the server parameters (Azure Flexible Server). Managed-service detection is best-effort: it looks for the role rds_superuser or the setting rds.extensions, the setting cloudsql.logical_decoding, and the setting azure.extensions.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-WAL-LEVEL>

### CDC002: no free replication slots

- **Severity:** fail (0 free) / warn (1 free)
- **What it means:** max_replication_slots minus the slots that exist (physical and logical) is 0 or 1.
- **Why it matters for CDC:** A CDC connector creates a slot on first start. With no free slot it cannot start; with one free slot a second consumer or a re-snapshot under a new slot name cannot.
- **Fix:** Raise max_replication_slots (restart required) or drop slots nobody uses with pg_drop_replication_slot().
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-REPLICATION-SLOTS>

### CDC003: no free WAL sender processes

- **Severity:** fail
- **What it means:** max_wal_senders minus the rows in pg_stat_replication is 0.
- **Why it matters for CDC:** Every streaming consumer, logical or physical, holds one WAL sender. With none free the connector's replication connection is refused.
- **Fix:** Raise max_wal_senders (restart required). Keep it at least as large as max_replication_slots plus the number of physical standbys and base-backup clients.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-WAL-SENDERS>

### CDC004: max_slot_wal_keep_size is unbounded

- **Severity:** warn
- **What it means:** max_slot_wal_keep_size = -1, so a replication slot may hold back WAL without limit.
- **Why it matters for CDC:** A stalled or abandoned CDC consumer keeps its slot, and the primary keeps every WAL segment since the slot's restart_lsn until the disk fills and the database stops.
- **Fix:** Set max_slot_wal_keep_size to a cap sized to your disk (it can be changed with a reload) and alert on pg_replication_slots.wal_status. The price of the cap is that a slot past it is invalidated and the consumer must re-snapshot.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE>

### CDC005: wal_sender_timeout is 0

- **Severity:** warn
- **What it means:** wal_sender_timeout = 0 disables the timeout that terminates stalled replication connections.
- **Why it matters for CDC:** A consumer that vanished without closing its connection (network partition, frozen process) keeps its WAL sender and its slot marked active indefinitely, so the stall is not cleared and a restarted consumer cannot take the slot over.
- **Fix:** Leave wal_sender_timeout at a positive value (the default is 60s).
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-WAL-SENDER-TIMEOUT>

### CDC008: prepared transactions exist

- **Severity:** warn
- **What it means:** pg_prepared_xacts has rows.
- **Why it matters for CDC:** Creating a logical replication slot waits for every transaction that was running when it started, prepared transactions included, and a prepared transaction stays running until someone commits or rolls it back. Slot creation (and so connector first start) hangs, and the prepared transaction also holds back vacuum.
- **Fix:** COMMIT PREPARED or ROLLBACK PREPARED the stuck transactions (find them in pg_prepared_xacts), then fix whatever is not finishing them.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-prepare-transaction.html>

### CDC009: long-running transactions

- **Severity:** warn (info when other sessions are not visible)
- **What it means:** Client transactions open longer than --long-xact-minutes (default 15) in pg_stat_activity. Only the count and the oldest age are reported, never query text or user names.
- **Why it matters for CDC:** Slot creation and the consistent snapshot wait for transactions that were open when they started, so one long transaction delays or stalls connector first start. A role that is not superuser and not in pg_read_all_stats cannot see other sessions' transactions: the check then reports that it could not look, as info.
- **Fix:** Wait for or end the long transactions before creating the slot; investigate why they stay open.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW>

### CDC010: server version

- **Severity:** info (fail below 13)
- **What it means:** Reports the server version. Below 13 the tool refuses to continue.
- **Why it matters for CDC:** The checks rely on catalog columns that exist from 13 on (for example pg_replication_slots.wal_status and max_slot_wal_keep_size), and 12 and older are out of community support.
- **Fix:** Upgrade to a supported major version.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/release.html>

## Role

### CDC006: connecting role cannot replicate

- **Severity:** fail
- **What it means:** The role used for the check has neither the REPLICATION attribute nor superuser, nor (on RDS) membership in rds_replication.
- **Why it matters for CDC:** pgoutput consumers connect with the replication protocol, which requires the REPLICATION attribute.
- **Fix:** ALTER ROLE <role> REPLICATION; on RDS and Aurora GRANT rds_replication TO <role>. This tool checks the role it connects as: run it as the role the connector will use.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/role-attributes.html>

### CDC007: role lacks SELECT on a captured table

- **Severity:** fail (per table)
- **What it means:** has_table_privilege(current_user, table, 'SELECT') is false for a captured table.
- **Why it matters for CDC:** The connector's initial snapshot reads each captured table with SELECT. Without the privilege the snapshot fails, and so does the connector start.
- **Fix:** GRANT SELECT ON <table> TO <role>, or GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO <role>.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-grant.html>

## Replication slots

### CDC020: slot WAL status

- **Severity:** fail (lost, unreserved) / warn (extended)
- **What it means:** pg_replication_slots.wal_status is 'lost' (WAL the slot needs has been removed), 'unreserved' (it is past max_slot_wal_keep_size and is lost at the next checkpoint) or 'extended' (it holds more WAL than max_wal_size, kept only because of max_slot_wal_keep_size or wal_keep_size).
- **Why it matters for CDC:** A lost slot can never be resumed: the consumer has missed changes and must re-snapshot. Unreserved is the last warning before that. Extended means the consumer is far behind and WAL is accumulating.
- **Fix:** Get the consumer reading again now. For a lost slot, drop it and re-snapshot; then size max_slot_wal_keep_size and alert on wal_status before it gets here.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC021: inactive logical slot

- **Severity:** warn
- **What it means:** A logical slot has active = false. The finding states how much WAL it retains (pg_wal_lsn_diff(current LSN, restart_lsn)).
- **Why it matters for CDC:** Nothing is consuming the slot, so the primary keeps WAL for it and the retained amount only grows.
- **Fix:** Restart the consumer, or drop the slot if the consumer is gone: SELECT pg_drop_replication_slot('<slot>').
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC022: slot retains more WAL than the limit

- **Severity:** warn
- **What it means:** Retained WAL of a logical slot is above --max-retained-wal (default 5GB).
- **Why it matters for CDC:** Retained WAL occupies the primary's disk until the consumer catches up.
- **Fix:** Find out why the consumer lags (stopped, slow sink, a very large transaction) and fix that; cap the exposure with max_slot_wal_keep_size.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC023: named slot

- **Severity:** warn (other plugin) / info (slot absent)
- **What it means:** With --slot: the slot exists but is not a logical slot using pgoutput (warn), or it does not exist (info).
- **Why it matters for CDC:** A pgoutput consumer cannot use a slot created with another output plugin; a missing slot is normal before first start, because the consumer creates it.
- **Fix:** Drop the slot and let the consumer create it with pgoutput, or point the consumer at a different slot name.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

## Tables

### CDC030: no primary key and replica identity DEFAULT

- **Severity:** fail (per table)
- **What it means:** A captured table has no primary key and relreplident = 'd'.
- **Why it matters for CDC:** Once the table is in a publication that publishes updates or deletes, UPDATE and DELETE on it fail in the application with 'cannot update table "t" because it does not have a replica identity and publishes updates'. This breaks the product's writes, not only CDC. INSERT keeps working, which is why it surfaces late.
- **Fix:** Add a primary key, or ALTER TABLE <t> REPLICA IDENTITY USING INDEX <unique, not-null index>, or as a last resort ALTER TABLE <t> REPLICA IDENTITY FULL.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-publication.html>

### CDC031: replica identity NOTHING

- **Severity:** fail (per table)
- **What it means:** A captured table has relreplident = 'n'.
- **Why it matters for CDC:** Same consequence as CDC030: UPDATE and DELETE on a table in a publication that publishes them fail in the application.
- **Fix:** ALTER TABLE <t> REPLICA IDENTITY DEFAULT (needs a primary key), USING INDEX, or FULL.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY>

### CDC032: replica identity FULL

- **Severity:** info (per table)
- **What it means:** A captured table has relreplident = 'f'.
- **Why it matters for CDC:** Every UPDATE and DELETE logs the complete old row, so WAL volume grows and the publisher does more work, but consumers get complete before-images.
- **Fix:** None needed if the cost is acceptable. A primary key with the default identity is cheaper if consumers do not need full before-images.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY>

### CDC033: TOASTed values omitted on UPDATE

- **Severity:** info (per table)
- **What it means:** A captured table has replica identity DEFAULT or INDEX and columns of a type that can be TOASTed (pg_type.typstorage <> 'p': text, varchar, jsonb, bytea, numeric, arrays and so on).
- **Why it matters for CDC:** When an UPDATE leaves a TOASTed value unchanged, PostgreSQL does not write it to WAL, so the change event carries no value for that column (Debezium emits a placeholder for it).
- **Fix:** If consumers need the value on every update, use REPLICA IDENTITY FULL, or have the consumer merge with the previous state.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/storage-toast.html>

### CDC034: unlogged table

- **Severity:** fail (per table)
- **What it means:** A table in scope has relpersistence = 'u'. Temporary tables are excluded from scope.
- **Why it matters for CDC:** Unlogged tables are not WAL-logged, so they are never replicated: no events will arrive for them.
- **Fix:** ALTER TABLE <t> SET LOGGED (rewrites the table), or leave the table out of the captured set.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createtable.html#SQL-CREATETABLE-UNLOGGED>

### CDC035: partitioned table published by leaf partition

- **Severity:** warn (per table)
- **What it means:** A partitioned table is covered by the publication and pg_publication.pubviaroot is false.
- **Why it matters for CDC:** Changes are published under the leaf partitions' names, not the parent's, so consumers see one topic or table per partition and new partitions appear as new streams.
- **Fix:** ALTER PUBLICATION <p> SET (publish_via_partition_root = true) if consumers want events under the parent's name.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC045: generated columns

- **Severity:** info (per table)
- **What it means:** A captured table has generated columns. Before PostgreSQL 18 they are never published. On 18 the publication's publish_generated_columns setting decides (the check reads pg_publication.pubgencols when that column exists).
- **Why it matters for CDC:** Consumers do not see unpublished generated columns in change events.
- **Fix:** Compute the value downstream, or on PostgreSQL 18 set publish_generated_columns = stored on the publication.
- **PostgreSQL versions:** 13-18 (publish_generated_columns: 18)
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/ddl-generated-columns.html>

## Publication

### CDC040: publication does not exist

- **Severity:** fail
- **What it means:** --publication names a publication that is not in this database.
- **Why it matters for CDC:** A pgoutput consumer started with a missing publication fails (or streams nothing). Debezium can create the publication itself only if its role is allowed to.
- **Fix:** CREATE PUBLICATION <p> FOR TABLE ... as a suitably privileged role, or fix the name.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC041: publication does not publish an action

- **Severity:** warn (per missing action)
- **What it means:** pubinsert, pubupdate or pubdelete is false for the publication.
- **Why it matters for CDC:** Events for that action never reach consumers: the downstream copy drifts silently.
- **Fix:** ALTER PUBLICATION <p> SET (publish = 'insert, update, delete, truncate').
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC042: column list omits a replica identity column

- **Severity:** fail (per table)
- **What it means:** A published table's column list leaves out a column of its replica identity while the publication publishes updates or deletes.
- **Why it matters for CDC:** PostgreSQL rejects UPDATE and DELETE on that table in the application ('cannot update table ... because ... column list ... does not cover the replica identity').
- **Fix:** Add the identity columns to the column list, or change the replica identity.
- **PostgreSQL versions:** 15-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-col-lists.html>

### CDC043: row filter uses a column outside the replica identity

- **Severity:** fail (per table)
- **What it means:** A published table's row filter references a column that is not part of its replica identity while the publication publishes updates or deletes.
- **Why it matters for CDC:** PostgreSQL rejects UPDATE and DELETE on that table in the application ('cannot update table ... Column used in the publication WHERE expression is not part of the replica identity').
- **Fix:** Filter only on identity columns, or use REPLICA IDENTITY FULL.
- **PostgreSQL versions:** 15-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-row-filter.html>

### CDC044: listed table is not in the publication

- **Severity:** fail (per table)
- **What it means:** A table given with --tables is not published by the publication.
- **Why it matters for CDC:** No change events will arrive for it.
- **Fix:** ALTER PUBLICATION <p> ADD TABLE <t>.
- **PostgreSQL versions:** 13-18
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-alterpublication.html>

## Version notes

- Column lists and row filters in publications exist from PostgreSQL 15. CDC042 and CDC043 are not evaluated on 13 and 14, and their scenarios are `n/a` there (results/matrix.md).
- Generated columns: before PostgreSQL 18 a stored generated column is never published, so CDC045 is informational. PostgreSQL 18 adds the publication option `publish_generated_columns` (`none` or `stored`); CDC045 reads it from `pg_publication.pubgencols` and names the value. The two PG18 scenarios cover both values.
- The UPDATE and DELETE errors that CDC030 describes (`cannot update table ... because it does not have a replica identity and publishes updates`, and the delete form) are word for word the same on 13 to 18; the harness runs them on each version and the finding quotes them.
- A read-only session (`default_transaction_read_only = on`) makes the server refuse data and schema writes with SQLSTATE 25006 on 13 to 18, but it does not stop `SELECT pg_create_logical_replication_slot(...)` or `ALTER SYSTEM`; the tool's statement guard refuses state-changing functions for that reason. Both behaviours are tests in `tests/test_pg.py`.
