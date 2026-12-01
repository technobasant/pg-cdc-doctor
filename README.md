# pg-cdc-doctor

A read-only checker that tells you whether a PostgreSQL database is ready for
logical-replication CDC (Debezium or any pgoutput consumer), and what will break.

Status: pre-release (phase 1: server, role, slot, table and publication checks).

## Install from source

```sh
git clone <this repository>
cd pg-cdc-doctor
uv sync
```

## Example

```sh
uv run pg-cdc-doctor check --dsn postgresql://user@host/db --publication my_pub --slot my_slot
```

The tool connects with `default_transaction_read_only = on`, runs only `SELECT` and `SHOW`
against catalogs and statistics views, and never prints a password. Exit code 0 means nothing at or
above `--fail-on` (default `fail`), 1 means findings at or above it, 2 means a usage or connection
error. Each check is documented in [docs/checks.md](docs/checks.md); the scenario corpus and its
results across PostgreSQL 13-18 are in `tests/scenarios/` and `results/`.

## License

Apache-2.0.
