# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project follows [Semantic Versioning](https://semver.org/).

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
