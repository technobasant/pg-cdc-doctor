# Checks

Every check has a stable ID. `fail` means the consumer will not start or the product's writes will break; `warn` means a risk to the consumer's health; `info` is something to know; `ok` lines are shown in the text report for checks that passed.

This file is generated from `src/pg_cdc_doctor/checks/catalog.py` (`uv run python scripts/gen_checks_doc.py`); a test fails if it is out of date. Links go to the PostgreSQL documentation for the server's major version, and to the Debezium 3.7 documentation for the Debezium checks.

Scope: the *captured tables* are the tables listed with `--tables`, else the publication's tables with `--publication` (a `FOR ALL TABLES` publication means all user tables), else all user tables in non-system schemas (extension-owned and temporary tables are left out). When both are given, the publication is checked against the listed tables (CDC044). Partitioned parents are checked as tables only when the publication publishes via the partition root; otherwise the leaf partitions are.

Precedence with `--debezium FILE`: the connector file decides. The captured tables are the database's tables that its schema and table filters match, the publication is its effective `publication.name` (default `dbz_publication`) and the slot is its effective `slot.name` (default `debezium`). `--tables` cannot be combined with `--debezium` (exit 2). `--publication` and `--slot` are accepted only when they equal the file's effective value (otherwise exit 2). With `--debezium` a missing publication is judged by CDC062 and not by CDC040, and the slot by CDC064 and not by CDC023.

Exit codes of the optional inputs: `--standby-dsn` must point to a server that is in recovery, runs PostgreSQL 17 or later and has the same system identifier as `--dsn`, else exit 2. The `--debezium` file must parse and be a PostgreSQL connector, else exit 2. Neither the standby's password nor `database.password` (nor any key containing `password` or `secret`) is ever printed.

## Server

### CDC001: wal_level is not logical

- **Severity:** fail (warn on PostgreSQL 19 when wal_level is replica)
- **What it means:** The server setting wal_level is 'replica' or 'minimal'. On PostgreSQL 19 with 'replica' the read-only setting effective_wal_level shows whether logical decoding is on at this moment; the finding quotes it.
- **Why it matters for CDC:** Up to PostgreSQL 18, logical decoding needs wal_level = logical. Without it a logical slot cannot be created and no CDC consumer can start. PostgreSQL 19 can create a logical slot with wal_level = replica: creating the first logical slot switches logical decoding on, and dropping or invalidating the last one switches it off again, asynchronously, which invalidates logical slots on standbys. A connector or tool that checks wal_level itself may refuse to start; connector documentation lists wal_level = logical as a prerequisite. That is why 'replica' is a warn on 19, not a fail. 'minimal' is a fail on every version: replication slots need 'replica' or higher.
- **Fix:** Set wal_level = logical and restart PostgreSQL. On 19 this makes logical decoding permanent, whether or not a logical slot exists. On managed services the knob is different: rds.logical_replication = 1 in the parameter group (RDS, Aurora), the cloudsql.logical_decoding flag (Cloud SQL), wal_level in the server parameters (Azure Flexible Server). Managed-service detection is best-effort: it looks for the role rds_superuser or the setting rds.extensions, the setting cloudsql.logical_decoding, and the setting azure.extensions.
- **Versions:** 13-19 (19: replica is a warn)
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-WAL-LEVEL>

### CDC002: no free replication slots

- **Severity:** fail (0 free) / warn (1 free)
- **What it means:** max_replication_slots minus the slots that exist (physical and logical) is 0 or 1.
- **Why it matters for CDC:** A CDC connector creates a slot on first start. With no free slot it cannot start; with one free slot a second consumer or a re-snapshot under a new slot name cannot.
- **Fix:** Raise max_replication_slots (restart required) or drop slots nobody uses with pg_drop_replication_slot().
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-REPLICATION-SLOTS>

### CDC003: no free WAL sender processes

- **Severity:** fail
- **What it means:** max_wal_senders minus the rows in pg_stat_replication is 0.
- **Why it matters for CDC:** Every streaming consumer, logical or physical, holds one WAL sender. With none free the connector's replication connection is refused.
- **Fix:** Raise max_wal_senders (restart required). It has to cover every walsender connection that can be open at the same time: the CDC consumers, the physical standbys and every pg_basebackup run. It is not derived from max_replication_slots, because a slot can exist without a connection.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-WAL-SENDERS>

### CDC004: max_slot_wal_keep_size is unbounded

- **Severity:** warn
- **What it means:** max_slot_wal_keep_size = -1, so a replication slot may hold back WAL without limit.
- **Why it matters for CDC:** A stalled or abandoned CDC consumer keeps its slot, and the primary keeps every WAL segment since the slot's restart_lsn until the disk fills and the database stops.
- **Fix:** Set max_slot_wal_keep_size to a cap sized to your disk (it can be changed with a reload) and alert on pg_replication_slots.wal_status. The price of the cap is that a slot past it is invalidated and the consumer must re-snapshot.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE>

### CDC005: wal_sender_timeout is 0

- **Severity:** warn
- **What it means:** wal_sender_timeout = 0 disables the timeout that terminates stalled replication connections.
- **Why it matters for CDC:** A consumer that vanished without closing its connection (network partition, frozen process) keeps its WAL sender and its slot marked active indefinitely, so the stall is not cleared and a restarted consumer cannot take the slot over.
- **Fix:** Leave wal_sender_timeout at a positive value (the default is 60s).
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-WAL-SENDER-TIMEOUT>

### CDC008: prepared transactions exist

- **Severity:** warn
- **What it means:** pg_prepared_xacts has rows.
- **Why it matters for CDC:** Creating a logical replication slot waits for every transaction that was running when it started, prepared transactions included, and a prepared transaction stays running until someone commits or rolls it back. Slot creation (and so connector first start) hangs, and the prepared transaction also holds back vacuum.
- **Fix:** COMMIT PREPARED or ROLLBACK PREPARED the stuck transactions (find them in pg_prepared_xacts), then fix whatever is not finishing them.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-prepare-transaction.html>

### CDC009: long-running transactions

- **Severity:** warn (info when other sessions are not visible)
- **What it means:** Transactions that have been assigned a transaction ID (backend_xid in pg_stat_activity) and have been open longer than --long-xact-minutes (default 15). Only the count and the oldest age are reported, never query text or user names.
- **Why it matters for CDC:** Slot creation and its consistent snapshot wait for every transaction that has an ID and was open when they started, so one that has written something and stays open delays or stalls connector first start. A transaction that has only read has no ID: a scenario on 13-19 leaves `BEGIN; SELECT 1;` open past the threshold and pg_create_logical_replication_slot returns at once, so it is not counted. A role that is not superuser and not in pg_read_all_stats cannot see other sessions' transactions: the tool still warns about the ones it can see (sessions of its own role or of roles it is a member of) and adds an info finding that it could not look at the rest.
- **Fix:** Wait for or end the long transactions before creating the slot; investigate why they stay open.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW>

### CDC010: server version

- **Severity:** info (fail below 13)
- **What it means:** Reports the server version. Below 13 the tool refuses to continue.
- **Why it matters for CDC:** The checks rely on catalog columns that exist from 13 on (for example pg_replication_slots.wal_status and max_slot_wal_keep_size), and 12 and older are out of community support. PostgreSQL 13 (end of life November 2025) and 14 (end of life November 2026) are out of community support too, but the tool still checks them; the finding stays info and says so.
- **Fix:** Upgrade to a supported major version.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/release.html>

## Role

### CDC006: connecting role cannot replicate

- **Severity:** fail
- **What it means:** The role used for the check has neither the REPLICATION attribute nor superuser, nor (on RDS) membership in rds_replication.
- **Why it matters for CDC:** pgoutput consumers connect with the replication protocol, which requires the REPLICATION attribute.
- **Fix:** ALTER ROLE <role> REPLICATION; on RDS and Aurora GRANT rds_replication TO <role>. This tool checks the role it connects as: run it as the role the connector will use.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/role-attributes.html>

### CDC007: role lacks SELECT on a captured table

- **Severity:** fail (per table)
- **What it means:** has_table_privilege(current_user, table, 'SELECT') is false for a captured table.
- **Why it matters for CDC:** The connector's initial snapshot reads each captured table with SELECT. Without the privilege the snapshot fails, and so does the connector start.
- **Fix:** GRANT SELECT ON <table> TO <role>, or GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO <role>.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-grant.html>

## Replication slots

### CDC020: slot WAL status

- **Severity:** fail (lost, unreserved) / warn (extended)
- **What it means:** pg_replication_slots.wal_status is 'lost' (WAL the slot needs has been removed), 'unreserved' (it is past max_slot_wal_keep_size and is lost at the next checkpoint) or 'extended' (it holds more WAL than max_wal_size, kept only because of max_slot_wal_keep_size or wal_keep_size).
- **Why it matters for CDC:** A lost slot can never be resumed: the consumer has missed changes and must re-snapshot. Unreserved is the last warning before that. Extended means the consumer is far behind and WAL is accumulating.
- **Fix:** Get the consumer reading again now. For a lost slot, drop it and re-snapshot; then size max_slot_wal_keep_size and alert on wal_status before it gets here.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC021: inactive logical slot

- **Severity:** warn
- **What it means:** A logical slot has active = false. The finding states how much WAL it retains (pg_wal_lsn_diff(current LSN, restart_lsn)). A slot synchronized to a standby (synced = true, PostgreSQL 17 and later) is never read there by design and is not flagged.
- **Why it matters for CDC:** Nothing is consuming the slot, so the primary keeps WAL for it and the retained amount only grows.
- **Fix:** Restart the consumer, or drop the slot if the consumer is gone: SELECT pg_drop_replication_slot('<slot>').
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC022: slot retains more WAL than the limit

- **Severity:** warn
- **What it means:** Retained WAL of a logical slot is above --max-retained-wal (default 5GB).
- **Why it matters for CDC:** Retained WAL occupies the primary's disk until the consumer catches up.
- **Fix:** Find out why the consumer lags (stopped, slow sink, a very large transaction) and fix that; cap the exposure with max_slot_wal_keep_size.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC023: named slot

- **Severity:** warn (other plugin) / info (slot absent)
- **What it means:** With --slot: the slot exists but is not a logical slot using pgoutput (warn), or it does not exist (info).
- **Why it matters for CDC:** A pgoutput consumer cannot use a slot created with another output plugin; a missing slot is normal before first start, because the consumer creates it.
- **Fix:** Drop the slot and let the consumer create it with pgoutput, or point the consumer at a different slot name.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

## Tables

### CDC030: no primary key and replica identity DEFAULT

- **Severity:** fail (per table)
- **What it means:** A captured table has no primary key and relreplident = 'd'.
- **Why it matters for CDC:** Once the table is in a publication that publishes updates or deletes, UPDATE and DELETE on it fail in the application with 'cannot update table "t" because it does not have a replica identity and publishes updates'. This breaks the product's writes, not only CDC. INSERT keeps working, which is why it surfaces late.
- **Fix:** Add a primary key, or ALTER TABLE <t> REPLICA IDENTITY USING INDEX <unique, not-null index>, or as a last resort ALTER TABLE <t> REPLICA IDENTITY FULL.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-publication.html>

### CDC031: replica identity NOTHING, or USING INDEX with the index gone

- **Severity:** fail (per table)
- **What it means:** A captured table has relreplident = 'n', or relreplident = 'i' while no index of the table is marked indisreplident (REPLICA IDENTITY USING INDEX, then the index was dropped).
- **Why it matters for CDC:** Same consequence as CDC030: UPDATE and DELETE on a table in a publication that publishes them fail in the application. The dropped-index case keeps relreplident = 'i' and behaves exactly like NOTHING (measured on PostgreSQL 13 to 19, scenario cdc031_replica_identity_index_dropped).
- **Fix:** ALTER TABLE <t> REPLICA IDENTITY DEFAULT (needs a primary key), USING INDEX, or FULL.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY>

### CDC032: replica identity FULL

- **Severity:** info (per table)
- **What it means:** A captured table has relreplident = 'f'.
- **Why it matters for CDC:** Every UPDATE and DELETE logs the complete old row, so WAL volume grows and the publisher does more work, but consumers get complete before-images.
- **Fix:** None needed if the cost is acceptable. A primary key with the default identity is cheaper if consumers do not need full before-images.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY>

### CDC033: TOASTed values omitted on UPDATE

- **Severity:** info (per table)
- **What it means:** A captured table has replica identity DEFAULT or INDEX and columns of a type that can be TOASTed (pg_type.typstorage <> 'p': text, varchar, jsonb, bytea, numeric, arrays and so on).
- **Why it matters for CDC:** When an UPDATE leaves a TOASTed value unchanged, PostgreSQL does not write it to WAL, so the change event carries no value for that column (Debezium emits a placeholder for it).
- **Fix:** If consumers need the value on every update, use REPLICA IDENTITY FULL, or have the consumer merge with the previous state.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/storage-toast.html>

### CDC034: unlogged table

- **Severity:** fail (per table)
- **What it means:** A table in scope has relpersistence = 'u'. Temporary tables are excluded from scope.
- **Why it matters for CDC:** Unlogged tables are not WAL-logged, so they are never replicated: no events will arrive for them.
- **Fix:** ALTER TABLE <t> SET LOGGED (rewrites the table), or leave the table out of the captured set.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createtable.html#SQL-CREATETABLE-UNLOGGED>

### CDC035: partitioned table published by leaf partition

- **Severity:** warn (per table)
- **What it means:** A partitioned table is covered by the publication and pg_publication.pubviaroot is false.
- **Why it matters for CDC:** Changes are published under the leaf partitions' names, not the parent's, so consumers see one topic or table per partition and new partitions appear as new streams.
- **Fix:** ALTER PUBLICATION <p> SET (publish_via_partition_root = true) if consumers want events under the parent's name.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC045: generated columns

- **Severity:** info (per table)
- **What it means:** A captured table has generated columns. Before PostgreSQL 18 they are never published. On 18 the publication's publish_generated_columns setting decides (the check reads pg_publication.pubgencols when that column exists), unless the table has a column list: then the list decides, and a stored generated column it names is published whatever the setting says.
- **Why it matters for CDC:** Consumers do not see unpublished generated columns in change events.
- **Fix:** Compute the value downstream, or on PostgreSQL 18 set publish_generated_columns = stored on the publication.
- **Versions:** 13-19 (publish_generated_columns: 18)
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/ddl-generated-columns.html>

## Publication

### CDC040: publication does not exist

- **Severity:** fail
- **What it means:** --publication names a publication that is not in this database.
- **Why it matters for CDC:** A pgoutput consumer started with a missing publication fails (or streams nothing). Debezium can create the publication itself only if its role is allowed to.
- **Fix:** CREATE PUBLICATION <p> FOR TABLE ... as a suitably privileged role, or fix the name.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC041: publication does not publish an action

- **Severity:** warn (per missing action)
- **What it means:** pubinsert, pubupdate or pubdelete is false for the publication.
- **Why it matters for CDC:** Events for that action never reach consumers: the downstream copy drifts silently.
- **Fix:** ALTER PUBLICATION <p> SET (publish = 'insert, update, delete, truncate').
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC042: column list does not cover the replica identity

- **Severity:** fail (per table)
- **What it means:** A published table's column list leaves out a column of its replica identity while the publication publishes updates or deletes. Also any column list on a table with REPLICA IDENTITY FULL, even one that names every column.
- **Why it matters for CDC:** PostgreSQL rejects UPDATE and DELETE on that table in the application ('cannot update table ... Column list used by the publication does not cover the replica identity'). With REPLICA IDENTITY FULL this happens with any column list, also one naming every column and also on a table with a primary key (measured on PostgreSQL 15, 16, 17, 18 and 19).
- **Fix:** Add the identity columns to the column list, or change the replica identity. For a FULL table, publish it without a column list or give it a primary key or unique not-null index as its replica identity; FULL does not help, it fails with any column list.
- **Versions:** 15-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-col-lists.html>

### CDC043: row filter uses a column outside the replica identity

- **Severity:** fail (per table)
- **What it means:** A published table's row filter references a column that is not part of its replica identity while the publication publishes updates or deletes.
- **Why it matters for CDC:** PostgreSQL rejects UPDATE and DELETE on that table in the application ('cannot update table ... Column used in the publication WHERE expression is not part of the replica identity').
- **Fix:** Filter only on identity columns, or use REPLICA IDENTITY FULL.
- **Versions:** 15-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-row-filter.html>

### CDC044: listed table is not in the publication

- **Severity:** fail (per table)
- **What it means:** A table given with --tables is not published by the publication.
- **Why it matters for CDC:** No change events will arrive for it.
- **Fix:** ALTER PUBLICATION <p> ADD TABLE <t>.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-alterpublication.html>

## Failover and standby

### CDC050: logical slots are not carried to a standby before PostgreSQL 17

- **Severity:** warn (ok when pg_failover_slots is preloaded)
- **What it means:** The server is PostgreSQL 13 to 16 and has a physical standby: a physical WAL sender in pg_stat_replication (not pg_basebackup or pg_receivewal), or a non-temporary physical replication slot.
- **Why it matters for CDC:** Before 17 a logical slot exists only on the server that created it. After the standby is promoted there is no slot, so the consumer has to take a new snapshot, and changes between its last position and the promotion are lost to it. PostgreSQL 17 added failover of logical slots. The PostgreSQL 13 to 16 documentation has no sentence that says slots are not carried; the rule rests on the PostgreSQL 17 release notes ('Enable the failover of logical slots') and on the 17 documentation of the feature.
- **Fix:** Upgrade to PostgreSQL 17 or later and create the slot with failover = true; or plan a re-snapshot after every failover; or copy slots to standbys with an extension (pg_failover_slots, named in shared_preload_libraries, turns this finding into ok; the check cannot verify that extension's own settings).
- **Versions:** 13-16
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logicaldecoding-explanation.html#LOGICALDECODING-REPLICATION-SLOTS>
- **See also:** [PostgreSQL 17 release notes](https://www.postgresql.org/docs/release/17.0/)

### CDC051: logical slot is not failover-enabled but a standby exists

- **Severity:** warn (per slot)
- **What it means:** A non-temporary logical slot has failover = false while the primary has a physical standby.
- **Why it matters for CDC:** Only failover = true slots are synchronized to standbys. After a promotion this slot does not exist on the new primary.
- **Fix:** Enable failover on the existing slot, which keeps its position: on PostgreSQL 17 and later, over a replication connection and while no consumer holds the slot, psql "dbname=<db> replication=database" -c 'ALTER_REPLICATION_SLOT <slot> ( FAILOVER true )' (measured on 17 and 18: failover becomes true, restart_lsn and confirmed_flush_lsn do not change). For a subscription, disable it and run ALTER SUBSCRIPTION ... SET (failover = true). Recreating the slot with failover = true (pg_create_logical_replication_slot(..., failover => true), slot.failover = true in Debezium) is the last resort: the new slot has no position.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-failover.html>
- **See also:** [pg_replication_slots](https://www.postgresql.org/docs/17/view-pg-replication-slots.html)

### CDC052: failover slots exist but synchronized_standby_slots is empty

- **Severity:** warn
- **What it means:** At least one logical slot has failover = true and the setting synchronized_standby_slots is empty.
- **Why it matters for CDC:** Slot synchronization copies asynchronously. The documentation says the standby must be ahead of the consumer for a failover to succeed and that this is achieved with synchronized_standby_slots; without it a consumer can read past what the standby has, and the promoted standby is behind the consumer.
- **Fix:** ALTER SYSTEM SET synchronized_standby_slots = '<physical slot of the standby>'; SELECT pg_reload_conf(); (the setting is reloadable).
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-SYNCHRONIZED-STANDBY-SLOTS>
- **See also:** [Logical Replication Failover](https://www.postgresql.org/docs/17/logical-replication-failover.html)

### CDC053: synchronized_standby_slots names a slot that cannot confirm WAL

- **Severity:** fail (per slot)
- **What it means:** A slot named in synchronized_standby_slots does not exist, is not a physical slot, is invalidated, or is inactive (no standby attached).
- **Why it matters for CDC:** The logical WAL sender waits until every named physical slot has confirmed the WAL before it sends it to the consumer. The documentation says logical replication does not proceed when a named slot does not exist or is invalidated. If the named slot can never confirm, the consumer stops receiving changes while the primary keeps running and accepting writes. The documentation does not cover the other cases; measured on PostgreSQL 17 to 19 (see the version notes), a logical slot in the list and a physical slot with no standby attached, once new WAL is written, block the same way.
- **Fix:** Attach the standby to that slot, or correct the list to existing physical slots of live standbys (reloadable), or empty it.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-SYNCHRONIZED-STANDBY-SLOTS>

### CDC055: sync_replication_slots is off on the standby

- **Severity:** fail (info when no failover slot exists)
- **What it means:** With --standby-dsn: sync_replication_slots = off on the standby while the primary has failover slots.
- **Why it matters for CDC:** The standby does not synchronize the slots, so they are missing after a promotion.
- **Fix:** On the standby: ALTER SYSTEM SET sync_replication_slots = on; SELECT pg_reload_conf();
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-SYNC-REPLICATION-SLOTS>

### CDC056: hot_standby_feedback is off on the standby

- **Severity:** fail (info when no failover slot and no sync)
- **What it means:** With --standby-dsn: hot_standby_feedback = off on the standby.
- **Why it matters for CDC:** Slot synchronization requires hot_standby_feedback = on on the standby. Without it the primary may remove rows the synchronized slots still need and the standby's copy is invalidated.
- **Fix:** On the standby: ALTER SYSTEM SET hot_standby_feedback = on; SELECT pg_reload_conf();
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-HOT-STANDBY-FEEDBACK>
- **See also:** [Logical Replication Failover](https://www.postgresql.org/docs/17/logical-replication-failover.html)

### CDC057: primary_slot_name is empty on the standby

- **Severity:** fail (info when no failover slot and no sync)
- **What it means:** With --standby-dsn: the standby streams without a physical replication slot.
- **Why it matters for CDC:** Slot synchronization needs a physical slot between standby and primary so the primary keeps the WAL and catalog rows the synchronized slots need.
- **Fix:** Create a physical slot on the primary, set primary_slot_name on the standby, and name the slot in synchronized_standby_slots on the primary.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-PRIMARY-SLOT-NAME>

### CDC058: primary_conninfo has no dbname on the standby

- **Severity:** fail (info when no failover slot and no sync, or when unreadable)
- **What it means:** With --standby-dsn: the standby's primary_conninfo has no dbname. The string holds a password, so it is parsed and never printed; a role that cannot read it gets an info finding.
- **Why it matters for CDC:** The slot synchronization worker connects to a database on the primary and needs dbname in primary_conninfo.
- **Fix:** On the standby: add dbname=<database> to primary_conninfo and reload.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-PRIMARY-CONNINFO>
- **See also:** [Logical Replication Failover](https://www.postgresql.org/docs/17/logical-replication-failover.html)

### CDC059: failover slot is not ready to promote

- **Severity:** warn (per slot)
- **What it means:** With --standby-dsn: a failover slot of the primary is missing on the standby, or exists there with synced = false, or is temporary or invalidated. The readiness expression is the documentation's: synced AND NOT temporary AND invalidation_reason IS NULL.
- **Why it matters for CDC:** Promoting now would leave the consumer without its slot.
- **Fix:** Fix CDC055 to CDC058, then wait for the slot to show failover_ready on the standby, or call pg_sync_replication_slots() on the standby once.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-failover.html>

## Debezium config

### CDC060: plugin.name is not pgoutput

- **Severity:** warn
- **What it means:** With --debezium: the effective plugin.name (default decoderbufs) is not pgoutput.
- **Why it matters for CDC:** pgoutput ships with PostgreSQL; other plugins must be installed as a library on the server, which many managed services do not offer. The publication checks apply to pgoutput only and are skipped otherwise.
- **Fix:** Set plugin.name to pgoutput. An existing slot keeps its plugin (CDC064).
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-plugin-name>

### CDC061: database.dbname differs from the connected database

- **Severity:** fail
- **What it means:** With --debezium: database.dbname is not set, or is not the database this tool is connected to.
- **Why it matters for CDC:** Publications, slots and tables are per database; every other result describes the connected database, not the one the connector would capture.
- **Fix:** Point --dsn at the connector's database, or fix database.dbname.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-database-dbname>

### CDC062: publication prerequisites of publication.autocreate.mode are not met

- **Severity:** fail
- **What it means:** With --debezium and pgoutput: the publication is missing and publication.autocreate.mode is disabled; or it is missing in all_tables mode and the role is not a superuser; or, in filtered mode, the publication is FOR ALL TABLES, or the role does not own the existing publication, or cannot create it, or does not own a captured table. The role is the connector's database.user when that role exists, else the role this tool connected as.
- **Why it matters for CDC:** all_tables runs CREATE PUBLICATION ... FOR ALL TABLES (superuser only); filtered runs CREATE PUBLICATION ... FOR TABLE or ALTER PUBLICATION ... SET TABLE, which need the CREATE privilege on the database, ownership of the publication and ownership of every table in the list (measured, also for tables already published); disabled never creates. PostgreSQL rejects adding or dropping tables of a FOR ALL TABLES publication.
- **Fix:** Create the publication yourself as a suitably privileged role and use publication.autocreate.mode = disabled, or run the connector as the owner.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-publication-autocreate-mode>
- **See also:** [ALTER PUBLICATION](https://www.postgresql.org/docs/current/sql-alterpublication.html)

### CDC063: captured tables versus the publication

- **Severity:** fail (per table) / warn / info
- **What it means:** With --debezium and pgoutput: the connector's schema and table include or exclude lists are resolved against the database's tables (comma separated regular expressions, full match against schema.table, case insensitive; the schema filter and the table filter both apply). A matched table missing from an existing publication is a fail (info in filtered mode, where the connector adds it at start). Published tables that the filters exclude are one info finding. Filters that match no table are a warn.
- **Why it matters for CDC:** A pgoutput consumer only receives changes of published tables: a captured table that is not published never produces an event.
- **Fix:** ALTER PUBLICATION <p> ADD TABLE <t>, or fix the filters.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-alterpublication.html>
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-table-include-list>

### CDC064: the connector's slot exists with another plugin, or is in use

- **Severity:** fail (warn when the slot is only active)
- **What it means:** With --debezium: slot.name (default debezium) exists as a physical slot, with a plugin other than plugin.name, in another database, or is active.
- **Why it matters for CDC:** A slot keeps the plugin it was created with and belongs to one database, and only one consumer can stream from it. The connector cannot start in any of these cases. An active slot is only a warning, because it is expected when the connector in this very file is the one running.
- **Fix:** Choose another slot.name, or drop the slot and let the connector create it (that means a new snapshot or a gap). For an active slot: nothing to do if the connector in the file is the one running, otherwise stop the other consumer.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logicaldecoding-explanation.html#LOGICALDECODING-REPLICATION-SLOTS>
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-slot-name>

### CDC065: slot.failover does not match the server

- **Severity:** warn
- **What it means:** With --debezium: slot.failover is true on a server before PostgreSQL 17; or the server is 17 or later and has a physical standby while slot.failover is not true; or slot.failover is true and the slot already exists with failover = false.
- **Why it matters for CDC:** The Debezium documentation says the connector does not create a failover slot when the primary runs PostgreSQL 16 or earlier, and that slot.failover decides whether it creates one (it does not alter an existing slot). Without a failover slot the connector has no slot on the new primary after a failover.
- **Fix:** Upgrade the server for slot.failover; set slot.failover = true and synchronized_standby_slots; for an existing slot, enable failover in place with ALTER_REPLICATION_SLOT <slot> ( FAILOVER true ) on PostgreSQL 17 and later, and recreate the slot only as a last resort.
- **Versions:** Debezium 3.7; PostgreSQL 13-19 (failover slots: 17)
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-failover.html>
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-slot-failover>

### CDC066: no heartbeat

- **Severity:** warn
- **What it means:** With --debezium: heartbeat.interval.ms is 0 or absent (the default is 0).
- **Why it matters for CDC:** The Debezium documentation: when many updates happen in the tracked database but few concern the captured tables, the connector rarely emits events and never sends the latest LSN back, so the server keeps WAL that was already processed. Heartbeats let it acknowledge positions.
- **Fix:** Set heartbeat.interval.ms to a positive value, for example 10000.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-heartbeat-interval-ms>

## Version notes

- Column lists and row filters in publications exist from PostgreSQL 15. CDC042 and CDC043 are not evaluated on 13 and 14, and their scenarios are `n/a` there (results/matrix.md).
- Generated columns: before PostgreSQL 18 a stored generated column is never published, so CDC045 is informational. PostgreSQL 18 adds the publication option `publish_generated_columns` (`none` or `stored`); CDC045 reads it from `pg_publication.pubgencols` and names the value. The two PG18 scenarios cover both values; PostgreSQL 19 keeps the same two values and the same scenarios pass on it.
- PostgreSQL 19 and wal_level. With wal_level = replica a logical slot can be created and decodes: `effective_wal_level` (read-only) is `replica` with no logical slot and `logical` from the moment the first one exists, and it falls back to `replica` soon after the last one is dropped (measured on 19.0: within 50 ms on an idle server; the documentation says the checkpointer does it asynchronously). With wal_level = minimal slot creation is refused. CDC001 is therefore a fail for `minimal` on every version, a fail for `replica` on 13 to 18, and a warn for `replica` on 19; its scenarios are `cdc001_pg19_replica_slot` and `cdc001_pg19_replica_noslot`. No check reads `pg_stat_subscription_stats` or `pg_stat_replication_slots`, the two views whose columns changed on 19, and the columns the checks read from `pg_replication_slots` are unchanged.
- The UPDATE and DELETE errors that CDC030 describes (`cannot update table ... because it does not have a replica identity and publishes updates`, and the delete form) are word for word the same on 13 to 19; the harness runs them on each version and the finding quotes them.
- Failover slots exist from PostgreSQL 17. CDC051 to CDC059 are evaluated on 17 to 19 and their scenarios are `n/a` on 13 to 16; CDC050 is the reverse, evaluated on 13 to 16 only. On 17 to 19 the five settings involved (`synchronized_standby_slots`, `sync_replication_slots`, `hot_standby_feedback`, `primary_slot_name`, `primary_conninfo`) are all reloadable, which is how the scenarios break a running standby without a restart.
- CDC053, measured. The documentation of `synchronized_standby_slots` says logical replication does not proceed when a named slot does not exist or is invalidated. On PostgreSQL 17 to 19 the scenarios measured more: a named slot that does not exist, a named *logical* slot, and a named physical slot with no standby attached (once new WAL is written beyond what the slot has confirmed) each block the logical WAL sender. While blocked its wait event in `pg_stat_activity` is `WaitForStandbyConfirmation` and the server log repeats `replication slot "X" specified in parameter "synchronized_standby_slots" does not exist` (or `cannot specify logical replication slot ...`, or `... does not have active_pid`); one bad name in a list is enough, and emptying the setting unblocks it. Only the first case is in the documentation.
- CDC050 rests on the PostgreSQL 17 release notes ('Enable the failover of logical slots'); the PostgreSQL 13 to 16 documentation has no sentence that says logical slots are not carried to a standby.
- Debezium: property names and defaults are those of the 3.7 PostgreSQL connector page (`plugin.name` defaults to decoderbufs, `slot.name` to debezium, `publication.name` to dbz_publication, `publication.autocreate.mode` to all_tables, `slot.failover` to false, `heartbeat.interval.ms` to 0). `slot.failover = true` on PostgreSQL 16 or earlier is a warn (CDC065), not a fail, because the 3.7 page says the connector then simply does not create a failover slot. In `filtered` mode the connector runs `ALTER PUBLICATION ... SET TABLE` at every start, so captured tables missing from the publication are info there (CDC063) and the privilege rules of CDC062 apply instead.
- A read-only session (`default_transaction_read_only = on`) makes the server refuse data and schema writes with SQLSTATE 25006 on 13 to 18, but it does not stop `SELECT pg_create_logical_replication_slot(...)` or `ALTER SYSTEM`; the tool's statement guard therefore accepts a statement only if every function it calls is on an allowlist and none is on a deny-list of state-changing functions, and it refuses constructs that could hide a call (comments, quoted function names, dollar quoting, `U&` and `E''` strings). Both behaviours are tests in `tests/test_pg.py` and `tests/test_connect.py`.

## Documentation read for the failover and Debezium checks

- PostgreSQL 19, read 2026-12-01: [Logical decoding explanation](https://www.postgresql.org/docs/19/logicaldecoding-explanation.html) (logical decoding is switched on by the first logical slot when wal_level is replica, off after the last one, and standbys' slots are invalidated); [Preset options](https://www.postgresql.org/docs/19/runtime-config-preset.html#GUC-EFFECTIVE-WAL-LEVEL) (`effective_wal_level`); [release notes 19.0](https://www.postgresql.org/docs/release/19.0/).
- PostgreSQL 17 and 18, read 2026-12-01: [Logical Replication Failover](https://www.postgresql.org/docs/17/logical-replication-failover.html) (and the 18 page); [Replication settings](https://www.postgresql.org/docs/17/runtime-config-replication.html) (`synchronized_standby_slots`, `sync_replication_slots`, `hot_standby_feedback`, `primary_slot_name`, `primary_conninfo`; 18 page); [Replication slot synchronization](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html#LOGICALDECODING-REPLICATION-SLOTS-SYNCHRONIZATION); [pg_replication_slots](https://www.postgresql.org/docs/17/view-pg-replication-slots.html) (`failover`, `synced`, `temporary`, `invalidation_reason`); [release notes 17.0](https://www.postgresql.org/docs/release/17.0/).
- PostgreSQL 13 to 18 publication privileges, read 2026-12-01: [CREATE PUBLICATION](https://www.postgresql.org/docs/current/sql-createpublication.html) (CREATE on the database; FOR ALL TABLES needs a superuser; FOR TABLE needs table ownership) and [ALTER PUBLICATION](https://www.postgresql.org/docs/current/sql-alterpublication.html) (ownership of the publication and of the tables added), checked on the 13, 17 and 18 pages. The pages say ownership is needed for the tables added; measured on 13, 16, 17 and 18, ALTER PUBLICATION ... SET TABLE needs ownership of every table in the new list, also tables the publication already holds, and the check follows the measurement.
- Debezium, read 2026-12-01: the PostgreSQL connector page of version 3.7 (3.7.1.Final, marked 'latest stable'; 3.8 was in development): <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html>. The include and exclude list semantics (comma separated regular expressions, `\,` for a literal comma, full match against `schema.table`, case insensitive, schema and table filters both applied) were also confirmed in the Debezium source (`Selectors`, `RelationalTableFilters`, `Strings.listOfRegex`). The tool matches with Python's `re`, which approximates Java regular expressions: an exotic pattern could match differently.
