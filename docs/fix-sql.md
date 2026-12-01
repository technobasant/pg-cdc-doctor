# --fix-sql: the SQL behind the findings

```sh
pg-cdc-doctor check --dsn "$DSN" --publication cdc_pub --fix-sql fix.sql
```

writes the SQL that would fix the findings of this run to `fix.sql`. pg-cdc-doctor never runs it: the file is for a person to read, edit and run with `psql`. The report still goes to stdout in the chosen `--format`; the path of the script is printed on stderr. The tool refuses to overwrite an existing file (exit code 2, before it connects), so a reviewed script is never replaced by a newer run.

## What the file contains

A header with the tool version, the server version and the time, then up to three sections, in this order:

| Section | For | Notes |
|---|---|---|
| Online changes | `REPLICA IDENTITY` changes, `CREATE` and `ALTER PUBLICATION`, `GRANT SELECT` and similar | No restart. |
| Settings that need a restart | `ALTER SYSTEM` for `wal_level` and the other settings that only change at server start | Run it, then restart PostgreSQL. |
| Destructive: uncomment only after checking | Statements that drop something, for example a lost replication slot | Every line is written commented out. |

Each statement has a `-- CDCxxx subject: title` line above it, so you can map it back to the finding (`pg-cdc-doctor explain CDCxxx` says what the check means). Identical statements from several findings are written once. When an `ALTER SYSTEM` statement is in the online section, the file adds `SELECT pg_reload_conf();` after it.

The header says how to run the file. Without `ALTER SYSTEM` it is `psql -v ON_ERROR_STOP=1 -1 -f fix.sql`: one transaction, so a failing statement leaves nothing half applied. With `ALTER SYSTEM` it is `psql -v ON_ERROR_STOP=1 -f fix.sql` without `-1`, because `ALTER SYSTEM` cannot run inside a transaction block.

If no finding has a statement to offer, the file says so and points at each finding's own fix text.

## What it never contains

- **Anything it cannot make deterministic.** A table without a primary key gets a `REPLICA IDENTITY FULL` statement with a comment that a primary key is the better fix, because choosing the key is your decision. A publication is created only when the tables are known (named with `--tables` or taken from `--debezium`); otherwise the finding's text says what to decide. Consumer configuration, connector settings, parameter groups and `postgresql.conf` edits are text in the finding, not SQL in the file.
- **Passwords or secrets.** Statements name roles and objects only.
- **A live destructive statement.** Dropping a slot is written commented out, with the check's warning. Dropping a slot that a consumer will resume from loses its position; the connector then needs a new snapshot or a gap check, which is why the file will not do it for you.
- **Statements for checks that passed.** Only findings of the run, after `--ignore` was applied, contribute.

The tool does not check that a statement succeeds on your server: they are generated from what it read, and the server may have changed since. Read each one, and run the script on a staging copy when the change is not trivial.

## Service translations

Some statements do not exist on a managed service: on RDS and Aurora, for example, `ALTER SYSTEM` is not how a server setting is changed, because the setting belongs to the parameter group. When the run detects a managed service (finding CDC011), every statement passes through a per-service translation before it is written, so the file does not offer SQL the service will reject. Which statements are rewritten, and to what, depends on the service; the finding for the service (CDC012) and `docs/checks.md` list the managed-service rules, each with the vendor page it comes from. On a plain PostgreSQL server nothing is translated.

## Reviewing the script

- Read the sections in order; run the restart section only in a maintenance window.
- Replace placeholders such as `<unique not-null index>` before running: a script that still contains `<...>` is not ready.
- Keep the file with the change request. The header records which version and server produced it.
