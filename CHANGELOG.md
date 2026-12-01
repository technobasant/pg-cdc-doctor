# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project follows [Semantic Versioning](https://semver.org/).

## Unreleased: 0.1.0

First release. Not published yet (`__version__` is still `0.1.0.dev0`).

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
  that accepts one `SELECT` or `SHOW` and refuses state-changing functions), with tests. The
  measured gap is recorded as a test: a read-only session still allows
  `SELECT pg_create_logical_replication_slot(...)` and `ALTER SYSTEM` on PostgreSQL 13 to 18.
- Passwords are never printed. `--dsn` and `--standby-dsn` values are masked in errors, and
  `database.password` and any Debezium key containing `password` or `secret` are redacted.
- A scenario corpus (68 scenarios in `tests/scenarios/`) and a Docker harness that run every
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
