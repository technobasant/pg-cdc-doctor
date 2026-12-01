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
- **What it means:** wal_sender_timeout = 0 disables the timeout that terminates stalled replication connections. With --consumer, the consumer's own rule replaces that reading: AWS DMS and Datastream accept 0, DMS fails a task with 1 to 9999 ms, Datastream wants 0 or at least 10 minutes, and Fivetran wants exactly 0.
- **Why it matters for CDC:** A consumer that vanished without closing its connection (network partition, frozen process) keeps its WAL sender and its slot marked active indefinitely, so the stall is not cleared and a restarted consumer cannot take the slot over.
- **Fix:** Leave wal_sender_timeout at a positive value (the default is 60s), or at the value the selected --consumer documents.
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

## Managed service

### CDC011: managed service detected

- **Severity:** info
- **What it means:** The server shows a setting, role, function or extension that a managed PostgreSQL service's documentation mentions (RDS, Aurora, Cloud SQL, AlloyDB, Azure, Supabase, Neon or Aiven). The finding names the service and the marker that matched.
- **Why it matters for CDC:** Managed services change how the CDC prerequisites are set: ALTER SYSTEM is often unavailable and the knob is a parameter group, a flag or a console setting. The markers come from the vendors' documentation and have not been checked on live services, so detection is best-effort. Crunchy Bridge, DigitalOcean and Timescale document no SQL marker and are not detected.
- **Fix:** Change settings through the service's own knobs. ALTER SYSTEM statements in the generated fix SQL are turned into a comment that names the service's setting.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication.html>
- **See also:** [RDS](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.FeatureSupport.LogicalReplication.html), [Aurora](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraPostgreSQL.Replication.Logical.html), [Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/replication/configure-logical-replication), [AlloyDB](https://docs.cloud.google.com/alloydb/docs/reference/alloydb-flags), [Azure](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/concepts-logical), [Supabase](https://supabase.com/docs/guides/database/custom-postgres-config), [Neon](https://neon.com/docs/guides/logical-replication-neon), [Aiven](https://aiven.io/docs/products/postgresql/howto/setup-logical-replication)

### CDC012: managed-service CDC risk

- **Severity:** warn (per risk)
- **What it means:** A CDC risk that the detected service's own documentation describes applies to this server's version or settings. Each finding names the risk and links the vendor page it comes from. The risks covered: an unread slot filling the storage (RDS, Aurora, Cloud SQL, Azure, Supabase, when max_slot_wal_keep_size is unlimited), slots lost on a high-availability failover (Azure), logical decoding from a replica (Aurora, Cloud SQL 15 and earlier), slots removed or not recovered (Neon, Aiven).
- **Why it matters for CDC:** The managed services restrict slot handling, failover and replicas in ways the community documentation does not mention, and a stalled or lost slot breaks the consumer.
- **Fix:** Follow the fix in the finding; it names the service's own setting where the vendor documents one.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logicaldecoding-explanation.html>

### CDC013: DSN goes through a connection pooler

- **Severity:** warn
- **What it means:** The host or port of the DSN looks like a connection pooler: a Neon -pooler host, a Supabase pooler host, or port 6432 (PgBouncer's default).
- **Why it matters for CDC:** A logical consumer opens a replication connection and keeps it open; Neon documents that this is not compatible with a pooler. This tool only runs SELECT and SHOW, which work through a pooler, so the check is about the DSN the consumer uses. It is a guess from the host name and port.
- **Fix:** Connect the consumer to the database's direct connection string, not the pooled one.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/protocol-replication.html>
- **See also:** [Neon](https://neon.com/docs/guides/logical-replication-neon), [PgBouncer config](https://www.pgbouncer.org/config.html)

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
- **What it means:** With --slot: the slot exists but is not a logical slot using pgoutput (warn), or it does not exist (info). With --consumer, the plugins the consumer documents replace pgoutput (DMS: pglogical or test_decoding; Debezium: pgoutput or decoderbufs; Striim: wal2json).
- **Why it matters for CDC:** A pgoutput consumer cannot use a slot created with another output plugin; a missing slot is normal before first start, because the consumer creates it.
- **Fix:** Drop the slot and let the consumer create it with pgoutput, or point the consumer at a different slot name.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

## Runtime health

### CDC014: idle_replication_slot_timeout can invalidate the consumer's slot (18+)

- **Severity:** warn
- **What it means:** idle_replication_slot_timeout is above 0 but shorter than the outage the consumer must survive: the consumer's documented minimum, or 24 hours when the profile states none. Slots that are inactive now are listed with the time they have left.
- **Why it matters for CDC:** From PostgreSQL 18 a slot that stays inactive for longer than the timeout is invalidated at the next checkpoint, and the consumer has to re-snapshot. Slots synchronized to a standby are exempt. The 24 hour default is this tool's judgment, not a PostgreSQL rule. Source: https://www.postgresql.org/docs/18/runtime-config-replication.html#GUC-IDLE-REPLICATION-SLOT-TIMEOUT
- **Fix:** Set idle_replication_slot_timeout to 0, or to more than the consumer's longest outage. The fix SQL sets the smallest value this check accepts.
- **Versions:** 18-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-IDLE-REPLICATION-SLOT-TIMEOUT>

### CDC024: slot invalidated or conflicting

- **Severity:** fail (per slot)
- **What it means:** A logical slot is unusable: wal_status is lost (13-16), conflicting is true (16+), or invalidation_reason is set (17+: wal_removed, rows_removed, wal_level_insufficient, and idle_timeout from 18).
- **Why it matters for CDC:** An invalidated slot cannot be read again: the consumer has lost its position and has to re-snapshot. CDC020 reports the WAL status; this check names the reason and the cause to remove. Source: https://www.postgresql.org/docs/current/view-pg-replication-slots.html
- **Fix:** Drop the slot (the fix SQL has it commented out), let the consumer create a new slot and re-snapshot, and remove the cause the finding names.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC025: slot pins xmin/catalog_xmin (vacuum and wraparound)

- **Severity:** warn/fail (per slot)
- **What it means:** The age of a logical slot's xmin or catalog_xmin is above autovacuum_freeze_max_age (warn) or above vacuum_failsafe_age (fail; 1.6 billion on 13, which has no such setting).
- **Why it matters for CDC:** A slot holds back the oldest transaction VACUUM may clean up to: dead rows and dead catalog rows newer than it stay, relfrozenxid cannot advance past it, and a stuck slot moves the cluster toward transaction ID wraparound. Sources: https://www.postgresql.org/docs/current/view-pg-replication-slots.html and https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND
- **Fix:** Get the consumer confirming changes again, or drop the slot if nobody needs it (the fix SQL for an inactive slot has the drop commented out).
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/view-pg-replication-slots.html>

### CDC026: decoding spills to disk

- **Severity:** warn/info (per slot)
- **What it means:** pg_stat_replication_slots shows decoded data spilled to disk: warn when at least 20% of a slot's decoded bytes and at least 100 MB were spilled since its statistics were reset, info for a smaller spill.
- **Why it matters for CDC:** A transaction that outgrows logical_decoding_work_mem (64 MB by default) is written to files under pg_replslot and read back: decoding slows down and the primary uses disk. The 20% and 100 MB thresholds are this tool's judgment. Sources: https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW and https://www.postgresql.org/docs/current/runtime-config-resource.html#GUC-LOGICAL-DECODING-WORK-MEM
- **Fix:** Raise logical_decoding_work_mem (each decoding slot may use that much memory) or split the large transactions. A consumer that speaks pgoutput protocol version 2 or later can ask for streaming of in-progress transactions.
- **Versions:** 14-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW>

### CDC027: WAL retention budget in hours vs the consumer

- **Severity:** info/warn
- **What it means:** max_slot_wal_keep_size divided by the measured WAL rate retains fewer hours of WAL than the consumer's documented downtime (1 hour when the profile states none), or is -1 where the consumer's documentation advises against that. The finding gives the hours and says where the rate came from.
- **Why it matters for CDC:** A slot whose consumer is offline longer than the budget loses its WAL and is invalidated. The rate is pg_stat_wal.wal_bytes since its statistics were reset (14+) or two readings taken with --sample SECONDS; an average hides peaks. Source: https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE. A consumer's own number cites the vendor's page.
- **Fix:** Set max_slot_wal_keep_size to the WAL written during the longest tolerated outage. The fix SQL sizes it to the required hours at the measured average; add headroom for peaks.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE>

### CDC029: decoding from a standby

- **Severity:** fail/warn/info
- **What it means:** --dsn is a standby (the server is in recovery) and a logical consumer would decode from it. That needs PostgreSQL 16 or later, a consumer that supports it, hot_standby_feedback = on and, as the documentation highly recommends, a physical slot on the primary (primary_slot_name).
- **Why it matters for CDC:** Without hot_standby_feedback the primary may remove catalog rows the slot needs and the slot is invalidated; without a physical slot the feedback is lost when the connection drops. Slot creation and progress also wait for activity on the primary. Source: https://www.postgresql.org/docs/16/logicaldecoding-explanation.html
- **Fix:** Decode from the primary, or meet the standby requirements: PostgreSQL 16+, hot_standby_feedback = on, primary_slot_name set, and call pg_log_standby_snapshot() on the primary to speed up slot creation.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logicaldecoding-explanation.html>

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

### CDC038: initial snapshot size

- **Severity:** info
- **What it means:** The tables in scope hold this much data on disk (table plus TOAST, no indexes, unlogged tables left out), which the consumer's initial snapshot has to read. Partitions are counted once.
- **Why it matters for CDC:** The size drives how long the snapshot takes and how much WAL piles up behind the slot while it runs. The figure includes dead space, so the snapshot may read less.
- **Fix:** Plan the snapshot window and the slot's WAL budget for this volume, and compare it with max_slot_wal_keep_size.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADMIN-DBSIZE>

### CDC045: generated columns

- **Severity:** info (per table)
- **What it means:** A captured table has generated columns. Before PostgreSQL 18 they are never published. On 18 the publication's publish_generated_columns setting decides (the check reads pg_publication.pubgencols when that column exists), unless the table has a column list: then the list decides, and a stored generated column it names is published whatever the setting says.
- **Why it matters for CDC:** Consumers do not see unpublished generated columns in change events.
- **Fix:** Compute the value downstream, or on PostgreSQL 18 set publish_generated_columns = stored on the publication.
- **Versions:** 13-19 (publish_generated_columns: 18)
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/ddl-generated-columns.html>

### CDC077: large objects are not replicated

- **Severity:** warn (per table)
- **What it means:** A table in scope has a column of type lo, or of type oid when the database has large objects (also through a domain over those types).
- **Why it matters for CDC:** Logical replication does not carry large objects: the subscriber receives the oid values, not the contents. A column of type oid can hold any OID, so it is flagged only where large objects exist.
- **Fix:** Store the data in bytea columns, or move the large objects to the target by another route.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-restrictions.html>

## Consumer fit

### CDC016: worker settings below the consumer's rule

- **Severity:** warn
- **What it means:** With --consumer: max_worker_processes, max_replication_slots or max_wal_senders is below what the consumer's documentation asks for. Some rules are fixed numbers (AWS DMS: at least 2 slots and 2 WAL senders), some are relations between settings (DMS: max_worker_processes at least the sum of max_logical_replication_workers, autovacuum_max_workers and max_parallel_workers; Datastream: max_wal_senders greater than max_replication_slots), and some scale with the logical slots (Fivetran: two WAL senders per slot).
- **Why it matters for CDC:** Below its documented size the consumer cannot get a slot or a WAL sender, or the server cannot start the workers the consumer relies on, and the task fails to start or stalls. All three settings need a restart to change.
- **Fix:** Raise the setting named in the finding to the number in it, and restart the server in the next maintenance window.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/runtime-config-replication.html#GUC-MAX-WAL-SENDERS>

### CDC017: consumer does not support this PostgreSQL version

- **Severity:** fail (below the range) / warn (above it)
- **What it means:** With --consumer: the server's major version is below the oldest version the consumer's documentation supports (fail), or above the newest one it lists (warn). A profile with no documented bound for a side does not test that side.
- **Why it matters for CDC:** Below the range the consumer may fail to connect or decode. Above it the vendor has not published support: the combination may work, but is not one you can raise with the vendor.
- **Fix:** Use a PostgreSQL major the consumer supports, or a consumer release that supports this one. For a version above the range, check the vendor's current list first.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication.html>

### CDC036: replica identity does not meet the consumer

- **Severity:** fail (per table)
- **What it means:** With --consumer: a captured table's REPLICA IDENTITY is not one the consumer works with. The accepted set depends on the consumer, on whether the table has a primary key, and for AWS DMS on the decoding plugin (pglogical does not accept FULL). Lakeflow Connect needs FULL on tables with TOAST columns, Datastream limits FULL to 16 columns, and Materialize accepts only FULL. A table with no primary key is judged by CDC037 when the consumer requires one.
- **Why it matters for CDC:** The consumer cannot build correct update and delete events without the identity it requires: it drops them, writes them wrongly, or stops.
- **Fix:** Set the table's replica identity to one the consumer accepts (ALTER TABLE ... REPLICA IDENTITY ...). FULL writes every old column value to the WAL on each update and delete.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-altertable.html#SQL-ALTERTABLE-REPLICA-IDENTITY>

### CDC037: consumer needs a primary key

- **Severity:** fail (per table)
- **What it means:** With --consumer: a captured table has no primary key, the consumer requires one, and the table's replica identity is not one the consumer accepts instead (for example Datastream and ClickPipes accept FULL or USING INDEX, Striim accepts FULL, Snowflake Openflow accepts USING INDEX, and Airbyte accepts nothing in place of a primary key).
- **Why it matters for CDC:** The consumer uses the key to apply updates and deletes. Without one it ignores them (AWS DMS), skips the table, or fails the sync.
- **Fix:** Add a primary key to the table, or set a replica identity the consumer accepts when the finding offers one.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-PRIMARY-KEYS>

### CDC039: TRUNCATE handling of the consumer

- **Severity:** warn (consumer errors on TRUNCATE) / info (consumer ignores it)
- **What it means:** With --consumer: the publication publishes TRUNCATE and the consumer either stops on it (Materialize: warn) or skips it (Datastream, Airbyte, ClickPipes: info; the target keeps rows the source deleted). A consumer that replicates TRUNCATE gets no finding.
- **Why it matters for CDC:** A consumer that stops on TRUNCATE halts replication on one statement. One that skips it leaves the target out of step with the source without any error.
- **Fix:** Remove truncate from the publication's publish list (ALTER PUBLICATION ... SET (publish = ...)), or handle TRUNCATE downstream by re-syncing the table.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC046: publish_via_partition_root vs the consumer

- **Severity:** fail
- **What it means:** With --consumer: publish_via_partition_root contradicts the consumer. Materialize does not support it (fail when true). Snowflake Openflow requires it for partitioned tables (fail when false and a partitioned table is in scope).
- **Why it matters for CDC:** With the setting on, changes arrive under the partitioned table's name; off, under each partition's. A consumer that expects the other one maps the changes to the wrong table or cannot ingest the publication.
- **Fix:** Set publish_via_partition_root as the consumer requires (ALTER PUBLICATION ... SET (publish_via_partition_root = ...)).
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

### CDC047: FOR ALL TABLES / TABLES IN SCHEMA vs the consumer

- **Severity:** fail
- **What it means:** With --consumer: the publication is FOR ALL TABLES or FOR TABLES IN SCHEMA and the consumer's documentation requires an explicit table list (Redpanda Connect).
- **Why it matters for CDC:** The consumer cannot work from a publication that does not list its tables, or captures tables it should not.
- **Fix:** Create a publication FOR TABLE with the tables to capture, and point the consumer at it.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/sql-createpublication.html>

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
- **Why it matters for CDC:** Before 17 a logical slot exists only on the server that created it. After the standby is promoted there is no slot, so the consumer has to take a new snapshot, and changes between its last position and the promotion are lost to it. PostgreSQL 17 added failover of logical slots. Measured on 13, 14, 15 and 16: after the standby was promoted the slot did not exist on it; on 17 a slot created with failover = true was there and decoded (tests/measure_cdc050.py). The 13 to 16 documentation has no sentence that says so.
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

### CDC066: no heartbeat, or the connector never advances the slot

- **Severity:** warn
- **What it means:** With --debezium (or --connect-url): heartbeat.interval.ms is 0 or absent (the default is 0), or lsn.flush.mode is 'manual', which stops the connector confirming positions to the slot at all. The deprecated flush.lsn.source = false means the same.
- **Why it matters for CDC:** The Debezium documentation: when many updates happen in the tracked database but few concern the captured tables, the connector rarely emits events and never sends the latest LSN back, so the server keeps WAL that was already processed. Heartbeats let it acknowledge positions. With lsn.flush.mode = manual the connector never confirms a position, whatever the heartbeat: the slot's confirmed_flush_lsn stays where it was and the server keeps all WAL from there until something else advances the slot.
- **Fix:** Set heartbeat.interval.ms to a positive value, for example 10000. Leave lsn.flush.mode at connector (the default) unless another process advances the slot on purpose.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-heartbeat-interval-ms>

### CDC067: heartbeat.action.query table is missing, not writable or not published

- **Severity:** fail (table missing or not writable) / warn
- **What it means:** With --debezium (or --connect-url): heartbeat.action.query writes to a table that does not exist (fail), that the connector's role cannot write (fail), or that the publication does not contain (warn). It is also a warn when heartbeat.interval.ms is not positive, because then the query never runs.
- **Why it matters for CDC:** The connector runs the query on every heartbeat. A statement that fails does not stop the connector: measured on Debezium 3.7.1, the worker logs 'Could not execute heartbeat action query' (a missing table) or '... heartbeat action' (permission denied) every interval while the task stays RUNNING, so the broken heartbeat shows in no connector state. A heartbeat write that is not published produces no change event for the connector to see, so it does not move the slot forward when the captured tables are quiet and the heartbeat is useless for exactly the case it exists for.
- **Fix:** Create the heartbeat table, grant the connector's role INSERT, UPDATE and DELETE on it as the query needs, and add it to the publication. The output carries the GRANT and the ALTER PUBLICATION ... ADD TABLE statements when they can be written without guessing.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-heartbeat-action-query>

### CDC068: signal.data.collection table is missing, has wrong columns or is not published

- **Severity:** fail (table missing, wrong columns, not published) / warn
- **What it means:** With --debezium (or --connect-url): signal.data.collection (schema.table, case sensitive) names a table that does not exist, lacks the character columns id, type and data, or is not in the publication. A warn when a varchar column is narrower than Debezium's own signal table (id 42, type 32, data 2048), or when signal.enabled.channels has no source channel.
- **Why it matters for CDC:** The source channel reads signals from the stream of changes to this table, so a row has to be published to be seen: an unpublished signal table accepts the insert and nothing happens. Wrong column names or types make the connector reject the signal or fail to read it. Incremental and ad hoc snapshots are started through this table.
- **Fix:** Create the table as CREATE TABLE <schema>.<table> (id VARCHAR(42) PRIMARY KEY, type VARCHAR(32) NOT NULL, data VARCHAR(2048) NULL), add it to the publication, and list 'source' in signal.enabled.channels.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-property-signal-data-collection>

### CDC069: incremental snapshot: a captured table has no primary key and no surrogate key

- **Severity:** warn (per table)
- **What it means:** With --debezium (or --connect-url), when signal.data.collection is set: a table the connector captures has no primary key and no message.key.columns entry for it.
- **Why it matters for CDC:** An incremental snapshot reads a table in chunks ordered by its key. Without a primary key it has nothing to chunk by: a signal for that table either fails or needs a surrogate-key field in the signal itself. Naming the key in message.key.columns also makes it the key of the change events.
- **Fix:** Add a primary key, or list the table's unique columns in message.key.columns (schema.table:col1,col2), or pass surrogate-key in the signal data.
- **Versions:** Debezium 3.7; PostgreSQL 13-19
- **Debezium docs:** <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html#postgresql-incremental-snapshots>

## Kafka Connect

### CDC080: Kafka Connect does not answer, or the connector is not on it

- **Severity:** fail (unreachable, connector missing) / warn / info
- **What it means:** With --connect-url: the Connect REST API does not answer (fail), --connector names no connector or one that is not a PostgreSQL connector (fail), no PostgreSQL connector captures this database (warn), or the live configuration of the connector cannot be loaded (warn). Several matching connectors without --connector is an info.
- **Why it matters for CDC:** The state of the running connector, its committed offsets and the owner of its slot all come from the REST API. If it cannot be read, nothing about the pipeline can be said, and the connector may be down.
- **Fix:** Check --connect-url (the REST port of a Connect worker, 8083 by default), the worker's health, the connector name (case sensitive) and, if the REST API needs credentials, PGCDC_CONNECT_USER and PGCDC_CONNECT_PASSWORD. The URL must not contain credentials.
- **Versions:** 13-19
- **Documentation:** <https://kafka.apache.org/documentation/#connect_rest>

### CDC081: connector or task is not RUNNING

- **Severity:** fail (FAILED) / warn
- **What it means:** With --connect-url: the connector or one of its tasks is FAILED (fail), or PAUSED, UNASSIGNED, STOPPED, RESTARTING or has no tasks (warn). The finding quotes the first line of the task's error trace and says how much WAL the slot holds.
- **Why it matters for CDC:** A connector that does not run does not read its slot, so the server keeps every WAL segment since the slot's restart_lsn until it runs again, and the topic gets no changes meanwhile. A FAILED task never restarts by itself.
- **Fix:** Read the full trace with GET /connectors/<name>/status, fix the cause, then POST /connectors/<name>/tasks/<id>/restart (or the connector's restart with includeTasks=true&onlyFailed=true). Resume a PAUSED or STOPPED connector with PUT /connectors/<name>/resume.
- **Versions:** 13-19
- **Documentation:** <https://kafka.apache.org/documentation/#connect_rest>

### CDC082: the slot is ahead of the connector's committed offset, or gone

- **Severity:** fail (gap, slot missing) / info
- **What it means:** With --connect-url: the slot's confirmed_flush_lsn is ahead of the position the connector last committed (GET /connectors/<name>/offsets, the largest of lsn_commit, lsn_proc and lsn), or the slot does not exist while the connector has committed offsets. It is an info, not a fail, when snapshot.mode is always (the connector reads all tables again at start) or lsn.flush.mode is connector_and_driver (the driver also confirms keep-alive positions). The slot is read before the offsets.
- **Why it matters for CDC:** A connector resumes from its committed offset, but a logical slot starts sending at the position it has confirmed. A slot that moved past the offset (it was dropped and created again, or advanced by another process) skips the changes in between. Measured on Debezium 3.7.1 after the slot was dropped and created again: with an offset written while streaming the restarted task FAILS ('The connector is trying to read change stream starting at ... but this is no longer available on the server'); with an offset left by the initial snapshot only (snapshot.mode initial or when_needed) the connector goes back to RUNNING and the changes in between never reach the topic, with no error anywhere. When the slot is simply gone, the task fails at restart with the same message, and a slot created by something else before the connector starts becomes one of the two cases above.
- **Fix:** Do not just restart the connector. Re-snapshot the captured tables (an incremental snapshot signal, or snapshot.mode = always for one start) and find out what dropped or moved the slot.
- **Versions:** 13-19
- **Documentation:** <https://cwiki.apache.org/confluence/display/KAFKA/KIP-875%3A+First-class+offsets+support+in+Kafka+Connect>

### CDC083: a slot is shared by connectors, or read by no connector

- **Severity:** fail (shared slot) / warn (orphan slot) / info
- **What it means:** With --connect-url: two or more PostgreSQL connectors name the same slot.name on the same database (fail), or a logical slot in this database is inactive and no connector on the cluster uses it (warn, with the WAL it retains). A connector whose slot does not exist yet is an info.
- **Why it matters for CDC:** A slot has one reader at a time, so connectors that share it take turns and each receives only part of the changes, with no error. An inactive slot nobody reads holds all WAL since its restart_lsn, so the disk fills until it is dropped.
- **Fix:** Give every connector its own slot.name and re-snapshot what the sharing split. Drop a slot nothing needs with pg_drop_replication_slot() (this tool never does).
- **Versions:** 13-19
- **Documentation:** <https://kafka.apache.org/documentation/#connect_rest>

## Native logical replication

### CDC070: subscriber worker and origin capacity

- **Severity:** fail/warn
- **What it means:** The subscriber's max_logical_replication_workers, max_worker_processes, max_sync_workers_per_subscription or origin limit (max_replication_slots up to 17, max_active_replication_origins from 18) is too low for its subscriptions and for the tables still being copied.
- **Why it matters for CDC:** Each enabled subscription needs an apply worker and each table being copied a table synchronization worker, all taken from max_logical_replication_workers, which in turn comes out of max_worker_processes. Every subscription also keeps a replication origin. With too few of any of them a subscription never starts, or its tables stay in state i and are never copied, and nothing in the subscriber's SQL says why. https://www.postgresql.org/docs/17/logical-replication-config.html (subscribers); https://www.postgresql.org/docs/18/runtime-config-replication.html (max_active_replication_origins, new in 18).
- **Fix:** Raise the setting on the subscriber to the value in the finding. max_logical_replication_workers, max_worker_processes and the origin limit need a restart; max_sync_workers_per_subscription only a reload. The fix script runs on the TARGET.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-config.html>

### CDC071: published table or column missing on the subscriber

- **Severity:** fail (missing) / warn (type differs)
- **What it means:** A table the publication sends does not exist on the subscriber, is not a table there, lacks a published column (a column list is respected from 15), has a NOT NULL column without a default that is not published, or has a published column of another type.
- **Why it matters for CDC:** The schema is not replicated. Tables are matched by qualified name and columns by name; the apply worker stops with a missing relation or column error and retries forever. A column the subscriber has extra gets its default, so a NOT NULL one without a default fails every INSERT. Types need not match as long as the text form of the value converts, so a different type is a warn; with binary = true the types must match. https://www.postgresql.org/docs/17/logical-replication-subscription.html; https://www.postgresql.org/docs/17/logical-replication-restrictions.html (only tables are replicated).
- **Fix:** Create the table on the subscriber with the published columns (pg_dump --schema-only -t TABLE on the publisher prints the definition).
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-subscription.html>

### CDC072: subscriber table lacks the replica identity key

- **Severity:** fail / warn (per table)
- **What it means:** When the publication sends UPDATE or DELETE: the subscriber table has no primary key or replica identity index (fail), has one on columns the publisher's replica identity does not send (fail), or the publisher uses REPLICA IDENTITY FULL and the subscriber has no index the apply worker can use (warn: every change scans the table).
- **Why it matters for CDC:** The apply worker finds the row to change by the subscriber table's primary key or replica identity index, whose columns must be among those the publisher sends; without one, the first UPDATE or DELETE stops the subscription with an error. With REPLICA IDENTITY FULL on the publisher the subscriber looks for an index of its own and falls back to a sequential scan of the table for every changed row; from PostgreSQL 16 a non-partial B-tree index whose first column is a plain column qualifies, before 16 only the primary key or replica identity index. https://www.postgresql.org/docs/17/logical-replication-publication.html (replica identity); https://www.postgresql.org/docs/16/logical-replication-publication.html. The rule is encoded permissively: the tool also accepts a hash index, so on a server that cannot use one it stays silent where the table is still scanned.
- **Fix:** Add a primary key, or ALTER TABLE ... REPLICA IDENTITY USING INDEX, on the subscriber table, on the columns of the publisher's identity; for REPLICA IDENTITY FULL create an index on the columns the rows are found by.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-publication.html>

### CDC073: sequences not synchronized

- **Severity:** warn
- **What it means:** Before PostgreSQL 19: a sequence owned by a published table is behind the publisher's on the subscriber. On 19 with a FOR ALL SEQUENCES publication: a sequence of the subscription is not in state ready, was synchronized at an earlier page LSN than the publisher's pg_get_sequence_data() reports, or differs in value.
- **Why it matters for CDC:** Logical replication does not carry sequence values before PostgreSQL 19, so the subscriber's sequences stay where they were and, after a cutover, its first INSERTs reuse ids the publisher already handed out. On 19 a sequence is copied only by CREATE SUBSCRIPTION, REFRESH PUBLICATION and REFRESH SEQUENCES, never continuously, and the LSN recorded for it moves only about every 32 values, so the tool compares the values as well. https://www.postgresql.org/docs/17/logical-replication-restrictions.html (sequences are not replicated); https://www.postgresql.org/docs/19/logical-replication-sequences.html; https://www.postgresql.org/docs/19/sql-altersubscription.html (REFRESH SEQUENCES).
- **Fix:** Stop writes on the publisher, then on 19 run ALTER SUBSCRIPTION ... REFRESH SEQUENCES; before 19 read each sequence on the publisher and SELECT setval(...) the same value on the subscriber. The fix script runs on the TARGET.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-restrictions.html>

### CDC074: subscription state, apply/sync errors, conflicts

- **Severity:** fail/warn
- **What it means:** A subscription is disabled, is enabled with no apply worker, names a publication the publisher does not have, has tables not in state r (ready), or pg_stat_subscription_stats counts apply or sync errors (15 and later) or conflicts (confl_* columns, 18 and later).
- **Why it matters for CDC:** A subscription in any of these states is not catching up, and the publisher's slot keeps the WAL it has not confirmed. The counters are cumulative since the statistics were last reset, so they point at the subscriber's log rather than prove a current failure. Every query on the view is version-aware: it does not exist before 15; 18 adds the confl_* columns; 19 splits the sync errors into sync_seq_error_count and sync_table_error_count and adds confl_update_deleted. https://www.postgresql.org/docs/17/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS; https://www.postgresql.org/docs/18/logical-replication-conflicts.html; https://www.postgresql.org/docs/19/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS.
- **Fix:** Read the subscriber's log for the error and fix its cause (a missing table, column or key, a conflicting row, a privilege), then ALTER SUBSCRIPTION ... ENABLE if the subscription was disabled.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION>

### CDC075: subscription's slot on the publisher

- **Severity:** fail/warn
- **What it means:** The slot a subscription names does not exist on the publisher, has lost its WAL, has no walsender attached, or retains more WAL than --max-retained-wal.
- **Why it matters for CDC:** A subscription whose slot is missing cannot stream and logs an error on every retry; an inactive slot makes the publisher keep WAL for a subscriber that is not reading it. The subscription's connection string is readable by superusers only, so the tool matches the slot by name (--slot) and by the publication (--publication) and does not prove that --dsn is the subscription's publisher. https://www.postgresql.org/docs/17/logical-replication-subscription.html#LOGICAL-REPLICATION-SUBSCRIPTION-SLOT; https://www.postgresql.org/docs/17/view-pg-replication-slots.html.
- **Fix:** Find out why the subscriber is not consuming (CDC074 and the subscriber's log); recreate the subscription when its slot is gone.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-subscription.html#LOGICAL-REPLICATION-SUBSCRIPTION-SLOT>

### CDC078: subscription failover vs publisher standby (17+)

- **Severity:** warn
- **What it means:** The publisher has a physical standby and the subscription's failover option is off.
- **Why it matters for CDC:** A slot that is not marked failover is not synchronized to the standby, so after the standby is promoted the subscription finds no slot and must be recreated and copied again. The option cannot be changed on an enabled subscription or inside a transaction block (measured on 19: both are refused), so the fix is three separate statements: DISABLE, SET (failover = true), ENABLE. https://www.postgresql.org/docs/17/logical-replication-failover.html; https://www.postgresql.org/docs/17/sql-altersubscription.html.
- **Fix:** On the subscriber run ALTER SUBSCRIPTION ... DISABLE; ALTER SUBSCRIPTION ... SET (failover = true); ALTER SUBSCRIPTION ... ENABLE, one at a time and not with psql -1; also set synchronized_standby_slots on the publisher (CDC053) and sync_replication_slots on the standby.
- **Versions:** 17-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-failover.html>

### CDC079: cutover readiness summary

- **Severity:** ok/fail
- **What it means:** Whether a subscription is ready for a cutover: every table ready, no errors or conflicts, the slot within 16 MB of the publisher, the sequences handled, and no fail from CDC070 to CDC075. It is a fail that lists the blockers, otherwise ok.
- **Why it matters for CDC:** A cutover while the subscriber lags, a table is still copying or the sequences are behind loses or duplicates data. The 16 MB lag limit is the tool's own number (one WAL segment), not a documented one; the readiness list follows the upgrade procedure of https://www.postgresql.org/docs/17/logical-replication-upgrade.html.
- **Fix:** Clear each blocker (the findings above say how), then run the check again immediately before the cutover, with writes to the publisher stopped.
- **Versions:** 13-19
- **PostgreSQL docs:** <https://www.postgresql.org/docs/current/logical-replication-upgrade.html>

## Version notes

- Column lists and row filters in publications exist from PostgreSQL 15. CDC042 and CDC043 are not evaluated on 13 and 14, and their scenarios are `n/a` there (results/matrix.md).
- Generated columns: before PostgreSQL 18 a stored generated column is never published, so CDC045 is informational. PostgreSQL 18 adds the publication option `publish_generated_columns` (`none` or `stored`); CDC045 reads it from `pg_publication.pubgencols` and names the value. The two PG18 scenarios cover both values; PostgreSQL 19 keeps the same two values and the same scenarios pass on it.
- PostgreSQL 19 and wal_level. With wal_level = replica a logical slot can be created and decodes: `effective_wal_level` (read-only) is `replica` with no logical slot and `logical` from the moment the first one exists, and it falls back to `replica` soon after the last one is dropped (measured on 19.0: within 50 ms on an idle server; the documentation says the checkpointer does it asynchronously). With wal_level = minimal slot creation is refused. CDC001 is therefore a fail for `minimal` on every version, a fail for `replica` on 13 to 18, and a warn for `replica` on 19; its scenarios are `cdc001_pg19_replica_slot` and `cdc001_pg19_replica_noslot`. Two views changed columns on 19. `pg_stat_subscription_stats` splits `sync_error_count` into `sync_seq_error_count` and `sync_table_error_count` and adds `confl_update_deleted`; CDC074 reads the columns each version has (apply and sync errors from 15, the `confl_*` conflict counts from 18) and sums the two sync counts on 19. CDC026 reads the spill columns of `pg_stat_replication_slots`, which are unchanged. The columns the checks read from `pg_replication_slots` are unchanged.
- The UPDATE and DELETE errors that CDC030 describes (`cannot update table ... because it does not have a replica identity and publishes updates`, and the delete form) are word for word the same on 13 to 19; the harness runs them on each version and the finding quotes them.
- Failover slots exist from PostgreSQL 17. CDC051 to CDC059 are evaluated on 17 to 19 and their scenarios are `n/a` on 13 to 16; CDC050 is the reverse, evaluated on 13 to 16 only. On 17 to 19 the five settings involved (`synchronized_standby_slots`, `sync_replication_slots`, `hot_standby_feedback`, `primary_slot_name`, `primary_conninfo`) are all reloadable, which is how the scenarios break a running standby without a restart.
- CDC053, measured. The documentation of `synchronized_standby_slots` says logical replication does not proceed when a named slot does not exist or is invalidated. On PostgreSQL 17 to 19 the scenarios measured more: a named slot that does not exist, a named *logical* slot, and a named physical slot with no standby attached (once new WAL is written beyond what the slot has confirmed) each block the logical WAL sender. While blocked its wait event in `pg_stat_activity` is `WaitForStandbyConfirmation` and the server log repeats `replication slot "X" specified in parameter "synchronized_standby_slots" does not exist` (or `cannot specify logical replication slot ...`, or `... does not have active_pid`); one bad name in a list is enough, and emptying the setting unblocks it. Only the first case is in the documentation.
- CDC050 is measured: after a promotion on 13 to 16 the logical slot was gone, on 17 a failover slot survived (tests/measure_cdc050.py); the 13 to 16 documentation has no sentence that says logical slots are not carried to a standby.
- Debezium: property names and defaults are those of the 3.7 PostgreSQL connector page (`plugin.name` defaults to decoderbufs, `slot.name` to debezium, `publication.name` to dbz_publication, `publication.autocreate.mode` to all_tables, `slot.failover` to false, `heartbeat.interval.ms` to 0). `slot.failover = true` on PostgreSQL 16 or earlier is a warn (CDC065), not a fail, because the 3.7 page says the connector then simply does not create a failover slot. In `filtered` mode the connector runs `ALTER PUBLICATION ... SET TABLE` at every start, so captured tables missing from the publication are info there (CDC063) and the privilege rules of CDC062 apply instead.
- A read-only session (`default_transaction_read_only = on`) makes the server refuse data and schema writes with SQLSTATE 25006 on 13 to 19, but it does not stop `SELECT pg_create_logical_replication_slot(...)` or `ALTER SYSTEM`; the tool's statement guard therefore accepts a statement only if every function it calls is on an allowlist and none is on a deny-list of state-changing functions, and it refuses constructs that could hide a call (comments, quoted function names, dollar quoting, `U&` and `E''` strings). Both behaviours are tests in `tests/test_pg.py` and `tests/test_connect.py`.

## Documentation read for the failover and Debezium checks

- PostgreSQL 19, read 2026-12-01: [Logical decoding explanation](https://www.postgresql.org/docs/19/logicaldecoding-explanation.html) (logical decoding is switched on by the first logical slot when wal_level is replica, off after the last one, and standbys' slots are invalidated); [Preset options](https://www.postgresql.org/docs/19/runtime-config-preset.html#GUC-EFFECTIVE-WAL-LEVEL) (`effective_wal_level`); [release notes 19.0](https://www.postgresql.org/docs/release/19.0/).
- PostgreSQL 17 and 18, read 2026-12-01: [Logical Replication Failover](https://www.postgresql.org/docs/17/logical-replication-failover.html) (and the 18 page); [Replication settings](https://www.postgresql.org/docs/17/runtime-config-replication.html) (`synchronized_standby_slots`, `sync_replication_slots`, `hot_standby_feedback`, `primary_slot_name`, `primary_conninfo`; 18 page); [Replication slot synchronization](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html#LOGICALDECODING-REPLICATION-SLOTS-SYNCHRONIZATION); [pg_replication_slots](https://www.postgresql.org/docs/17/view-pg-replication-slots.html) (`failover`, `synced`, `temporary`, `invalidation_reason`); [release notes 17.0](https://www.postgresql.org/docs/release/17.0/).
- PostgreSQL 13 to 18 publication privileges, read 2026-12-01: [CREATE PUBLICATION](https://www.postgresql.org/docs/current/sql-createpublication.html) (CREATE on the database; FOR ALL TABLES needs a superuser; FOR TABLE needs table ownership) and [ALTER PUBLICATION](https://www.postgresql.org/docs/current/sql-alterpublication.html) (ownership of the publication and of the tables added), checked on the 13, 17 and 18 pages. The pages say ownership is needed for the tables added; measured on 13, 16, 17 and 18, ALTER PUBLICATION ... SET TABLE needs ownership of every table in the new list, also tables the publication already holds, and the check follows the measurement.
- Debezium, read 2026-12-01: the PostgreSQL connector page of version 3.7 (3.7.1.Final, marked 'latest stable'; 3.8 was in development): <https://debezium.io/documentation/reference/3.7/connectors/postgresql.html>. The include and exclude list semantics (comma separated regular expressions, `\,` for a literal comma, full match against `schema.table`, case insensitive, schema and table filters both applied) were also confirmed in the Debezium source (`Selectors`, `RelationalTableFilters`, `Strings.listOfRegex`). The tool matches with Python's `re`, which approximates Java regular expressions: an exotic pattern could match differently.
