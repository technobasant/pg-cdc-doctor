# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project follows [Semantic Versioning](https://semver.org/).

## 0.2.1 - 2026-12-01

Documentation and package metadata only; the checks and their output are the same as in 0.2.0.

### Changed

- The README starts with the failures the tool looks for, each with a public write-up or a
  measurement and the checks that report it, and with when to run it (before a consumer is
  connected, in CI, on a schedule, before a failover or cutover). "Related tools" now separates
  readiness checks that belong to one pipeline from slot monitoring, and adds pg_easy_replicate
  and check_postgres.
- The package description and keywords name Kafka Connect, the CDC services and failover.

## 0.2.0 - 2026-12-01

Consumer profiles, runtime health, managed services, Kafka Connect, native logical replication,
PostgreSQL 19, and SQL and report outputs. 75 checks (33 new).

### Added

- Consumer profiles. `--consumer NAME` judges the findings by the rules a consumer's own
  documentation states: `airbyte`, `clickpipes`, `confluent`, `datastream`, `debezium`, `dms`,
  `estuary`, `fivetran`, `lakeflow`, `materialize`, `native`, `openflow`, `redpanda`, `risingwave`
  and `striim`; `generic` (the default) applies no consumer rule. Every rule cites the vendor page
  it was read from (`docs/profiles.md`, generated from `src/pg_cdc_doctor/profiles.py`). New
  checks: CDC016 (worker settings below the consumer's rule), CDC017 (PostgreSQL version outside
  the consumer's range), CDC036 (replica identity the consumer does not accept), CDC037 (consumer
  needs a primary key), CDC039 (TRUNCATE handling), CDC046 (`publish_via_partition_root`), CDC047
  (`FOR ALL TABLES` and `TABLES IN SCHEMA`). CDC040 to CDC044 are skipped for a consumer that reads
  no publication.
- Runtime health: CDC014 (`idle_replication_slot_timeout` can invalidate the slot, 18 and later),
  CDC024 (slot invalidated or conflicting), CDC025 (slot pins `xmin` or `catalog_xmin`), CDC026
  (decoding spills to disk), CDC027 (WAL retention budget in hours against the consumer's need),
  CDC029 (decoding from a standby). `--sample SECONDS` takes two WAL position readings for the rate
  CDC027 uses; without it the rate comes from `pg_stat_wal` (14 and later). A `pg_stat_wal` window
  shorter than ten minutes is counted as ten minutes.
- Managed services. `--service NAME` sets the service when detection misses it (`aiven`, `alloydb`,
  `aurora`, `azure`, `cloudsql`, `crunchy`, `digitalocean`, `neon`, `rds`, `supabase`,
  `timescale`; `none` switches detection off). New checks: CDC011 (service detected), CDC012
  (CDC risks the service's documentation describes), CDC013 (DSN looks like a connection pooler).
  Detection reads names from the vendors' documentation, each with its source URL, and has not been
  checked on a live service. Crunchy Bridge, DigitalOcean and Timescale document no SQL marker and
  are reached only with `--service`. CDC038 (initial snapshot size) and CDC077 (large objects are
  not replicated) arrived in the same change.
- Debezium and Kafka Connect. CDC067 (`heartbeat.action.query` table exists, is writable and is
  published), CDC068 (`signal.data.collection` is published and has the right columns), CDC069
  (incremental snapshot needs a key). `--connect-url URL [--connector NAME]` reads the Kafka
  Connect REST API with GET requests only (timeouts, TLS verified, no redirects, a URL with
  credentials refused, basic authentication only from `PGCDC_CONNECT_USER` and
  `PGCDC_CONNECT_PASSWORD`). The connector's live configuration feeds CDC060 to CDC069 unless
  `--debezium` gives a file. New checks: CDC080 (cluster unreachable or connector not found),
  CDC081 (connector or task not `RUNNING`), CDC082 (slot ahead of the connector's committed offset,
  or gone), CDC083 (slot shared by connectors, or read by none). `tests/harness_connect.py` runs
  the scenarios against Kafka 4.0.0 (KRaft) and Debezium Connect 3.7.1.Final; CI runs them on
  PostgreSQL 17.
- Native logical replication. `--target-dsn DSN` opens a second read-only connection to the
  subscriber. New checks: CDC070 (worker, origin and sync-slot capacity), CDC071 (published table
  or column missing on the subscriber), CDC072 (an index the apply worker can use for UPDATE and
  DELETE), CDC073 (sequences not synchronized), CDC074 (subscription state, apply and sync errors,
  conflicts), CDC075 (the subscription's slot on the publisher), CDC078 (subscription `failover`
  against a publisher standby, 17 and later), CDC079 (cutover readiness). The checks match a
  subscription to the publisher by publication and slot name. `tests/harness_subscriber.py` runs
  the scenarios on PostgreSQL 13, 16, 17 and 19; CI runs them on 16 and 17.
- PostgreSQL 19: supported, with scenarios, CI and a scenario matrix for 13 to 19. CDC073 reads
  `pg_subscription_rel` and `pg_get_sequence_data()` there, because 19 synchronizes sequences
  through subscriptions.
- `--fix-sql FILE` writes the SQL behind the findings to a file for review: online changes,
  settings that need a restart, and destructive statements written commented out, each labelled
  with its check. It never runs the SQL, refuses to overwrite an existing file, and with
  `--target-dsn` writes the subscriber's statements to `FILE.target.sql`. On a detected or named
  service, `ALTER SYSTEM` statements become a comment naming that service's setting. The `psql`
  command in the header drops `-1` when the script holds `ALTER SYSTEM` or a `SUBSCRIPTION`
  command. See `docs/fix-sql.md`.
- `pg-cdc-doctor explain CDCxxx` prints a check's name, area, severity, versions, meaning, reason,
  fix and documentation link, without connecting.
- `--format markdown` (job summary, pull request comment) and `--format prometheus` (node_exporter
  textfile collector, Pushgateway; per-slot gauges from the runtime checks), and `--json-out FILE`,
  which writes the JSON report next to any format. The JSON report gains `fix_sql`, `fix_kind` and
  `ignored`. See `docs/monitoring.md`.
- A composite GitHub Action (`action.yml`: inputs `dsn`, `args`, `version`, `fail-on`, `package`,
  `uv-version`; outputs `exit-code`, `json-file`, `markdown-file`) that runs one check, writes the
  Markdown report to the job summary and masks every DSN and its password. CI runs it against a
  PostgreSQL 17 service. See `docs/ci.md`.
- `--ignore ID[:SUBJECT]` drops the findings of a check, or of one subject, before the summary and
  the exit code. The reports count what was dropped, and an ID that is not a check exits 2.
- The function allowlist of the statement guard gains `age`, `pg_table_size` and
  `pg_get_sequence_data`, each with a test.

### Changed

- CDC001 on PostgreSQL 19: `wal_level = replica` is a warn (it quotes `effective_wal_level`), not a
  fail; on 13 to 18 it is still a fail and `minimal` is a fail on every version. CDC001 now emits
  `ALTER SYSTEM SET wal_level = 'logical'` for `--fix-sql` and names the setting of the detected
  service.
- CDC005 (`wal_sender_timeout`) and CDC023 (output plugin of the named slot) follow the consumer
  profile when `--consumer` is given.
- CDC021 states how long the slot has been inactive, where the server reports it (PostgreSQL 17
  and later).
- CDC060 to CDC066 also run on the live connector configuration from `--connect-url`. CDC066 also
  covers `lsn.flush.mode=manual` and the deprecated `flush.lsn.source=false`.
- CDC050 is measured with a promote on 13 to 16 and a 17 failover-slot control
  (`tests/measure_cdc050.py`).

### Fixed

- A name that ends in a newline is quoted in fix text (`quote_ident`); before, a trailing newline
  passed as a plain identifier.

### Measured

- CDC082, Debezium 3.7.1.Final: after the slot is dropped and created again, a connector with a
  streaming offset fails at resume ("no longer available on the server") and the gap rows never
  reach Kafka; a connector whose offset came from the initial snapshot only resumes as `RUNNING`
  and the gap rows are lost without an error. CDC082 fails in both cases.
- CDC067, Debezium 3.7.1.Final: a failing `heartbeat.action.query` (missing table, permission
  denied) does not fail the task; it stays `RUNNING` and only the worker log shows the error.
- CDC066, Debezium 3.7.1.Final: with `lsn.flush.mode=manual` the slot's `confirmed_flush_lsn` does
  not move and WAL is retained without bound.
- CDC068, Debezium 3.7.1.Final: the signal table works when it is in the publication, whatever
  `table.include.list` says; in `table.include.list` but not published, it does nothing.
- CDC050: on PostgreSQL 13.23 to 16.15 a logical slot is absent on the standby after a promote; on
  17.12 a failover slot survives the promote once it is synchronized.
- CDC078, PostgreSQL 19: `ALTER SUBSCRIPTION ... SET (failover = true)` is refused on an enabled
  subscription and inside a transaction block; the fix is `DISABLE`, `SET`, `ENABLE` as three
  separate statements.
- PostgreSQL 19.0: with `wal_level = replica` the first logical slot turns logical decoding on
  (`effective_wal_level` becomes `logical`) and it falls back within about 50 ms after the last one
  is dropped on an idle server (CDC001); 19 also synchronizes sequences through subscriptions
  (CDC073).

## 0.1.0 - 2026-12-01

First release.

### Added

- `pg-cdc-doctor check`: a read-only checker for PostgreSQL 13 to 18 that reports whether a
  database is ready for logical-replication CDC. Text and JSON output (`--format`), exit codes 0, 1
  and 2, `--fail-on fail|warn`, `--publication`, `--tables`, `--slot`, `--max-retained-wal`,
  `--long-xact-minutes`, `--statement-timeout`, `-v`.
- 42 checks with stable IDs, documented in `docs/checks.md` (generated from the catalogue):
  - CDC001 to CDC010: server settings, connecting role, prepared and long transactions, version.
  - CDC020 to CDC023: replication slots (WAL status, inactive, retained WAL, named slot).
  - CDC030 to CDC035: replica identity, TOAST, unlogged and partitioned tables.
  - CDC040 to CDC045: publication existence, published actions, column lists, row filters, table
    membership, generated columns.
  - CDC050 to CDC053: failover. Before PostgreSQL 17 a logical slot is not carried to a standby
    (CDC050). From 17: slots without `failover` (CDC051), `synchronized_standby_slots` empty
    (CDC052) or naming a slot that cannot confirm WAL (CDC053).
  - CDC055 to CDC059, with `--standby-dsn`: `sync_replication_slots`, `hot_standby_feedback`,
    `primary_slot_name`, `dbname` in `primary_conninfo`, and slots not ready to promote on the
    standby. The standby must be in recovery, run PostgreSQL 17 or later and share the primary's
    system identifier.
  - CDC060 to CDC066, with `--debezium FILE` (Kafka Connect JSON, flat JSON or `.properties`):
    plugin, database name, publication prerequisites for each `publication.autocreate.mode`,
    captured tables versus the publication, the connector's slot, `slot.failover`, heartbeat.
    Property names and defaults are those of the Debezium 3.7 documentation. The connector file
    decides tables, publication and slot; `--tables` cannot be combined with it.
- Read-only enforcement in two layers (`default_transaction_read_only = on`, and a statement guard
  that accepts one `SELECT` or `SHOW`, only calls functions on an allowlist, refuses a deny-list of
  state-changing functions and refuses constructs that could hide a call), with tests. The
  measured gap is recorded as a test: a read-only session still allows
  `SELECT pg_create_logical_replication_slot(...)` and `ALTER SYSTEM` on PostgreSQL 13 to 18.
- Findings measured on real servers, each with a scenario: CDC009 counts only transactions that
  have been assigned a transaction ID (a read-only `BEGIN; SELECT 1` does not delay slot creation);
  CDC031 also covers `REPLICA IDENTITY USING INDEX` after the index was dropped, which behaves like
  `NOTHING`; CDC042 also covers any column list on a `REPLICA IDENTITY FULL` table, which fails on
  15 to 18 even when the list names every column; CDC045 reads column lists on 18; CDC064 reports an
  active slot as a warning, because it is expected when the connector in the file is the one
  running; CDC051 and CDC065 name `ALTER_REPLICATION_SLOT ... ( FAILOVER true )` (PostgreSQL 17
  and later, measured on 17 and 18: `failover` becomes true, `restart_lsn` and
  `confirmed_flush_lsn` stay) before recreating the slot; CDC021 skips slots synchronized to a
  standby; CDC010 says PostgreSQL 13 and 14 are past community end of life.
- Names in the fix SQL (schema, table, role, publication) are quoted, so a mixed-case table or a
  role like `app@corp` gives a statement that can be pasted into psql.
- Passwords are never printed. `--dsn` and `--standby-dsn` values are masked in errors, and
  `database.password` and any Debezium key containing `password` or `secret` are redacted.
- A scenario corpus (78 scenarios in `tests/scenarios/`) and a Docker harness that run every
  scenario on PostgreSQL 13, 14, 15, 16, 17 and 18, including a primary with a streaming standby for
  the failover checks. Results are in `results/matrix.md` and `results/matrix.json`
  (`scripts/matrix.py`).
- CI (`.github/workflows/ci.yml`): lint, unit tests on Python 3.10 to 3.13 (Linux) and 3.13
  (macOS), the scenario suite on PostgreSQL 13 to 18, and a package build check.
- Release workflow (`.github/workflows/release.yml`): a `v*` tag that matches `__version__` builds
  once, publishes to PyPI with trusted publishing, and creates a GitHub release with a build
  provenance attestation. Dependabot for GitHub Actions and `uv`.

### Known limits

- No run against a managed service; managed-service detection is simulated in the scenarios.
- CDC050 rests on the PostgreSQL 17 release notes.
- Debezium table filters use Python's `re`, an approximation of Java regular expressions.
- The `ALTER SUBSCRIPTION ... SET (failover = true)` alternative named in CDC051 rests on the
  PostgreSQL documentation and was not run; `ALTER_REPLICATION_SLOT` was run on 17 and 18.
- Identifier quoting follows `quote_ident()` for plain names, and quotes a longer keyword list
  than the server needs, which is harmless.
