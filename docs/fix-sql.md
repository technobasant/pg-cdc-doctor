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

The header says how to run the file. Without `ALTER SYSTEM` or a `SUBSCRIPTION` command it is `psql -v ON_ERROR_STOP=1 -1 -f fix.sql`: one transaction, so a failing statement leaves nothing half applied. With either it is `psql -v ON_ERROR_STOP=1 -f fix.sql` without `-1`, because PostgreSQL refuses `ALTER SYSTEM`, `ALTER SUBSCRIPTION ... REFRESH`, `ALTER SUBSCRIPTION ... SET (failover = ...)`, and `CREATE` or `DROP SUBSCRIPTION` when they create or drop a slot, inside a transaction block (the tool drops `-1` for every `SUBSCRIPTION` command rather than tell the cases apart); psql then runs each statement on its own and stops at the first error.

## The subscriber's script

With `--target-dsn`, the native logical replication checks (CDC070 to CDC079) can suggest statements that belong on the subscriber: worker settings, `ALTER SUBSCRIPTION ... REFRESH PUBLICATION`, sequence values, the `DISABLE`, `SET (failover = true)`, `ENABLE` sequence of CDC078. They are never written to `fix.sql`, which you run against the publisher. They go to a second file next to it, `fix.target.sql` (the name with `.target` before the extension), whose header says to run it against the subscriber; `fix.sql` names that file in its own header. Each of these statements also starts with the comment `-- run on the TARGET (the subscriber), not on the publisher`. The tool refuses to run when either file already exists, and it does not translate the subscriber's statements for a managed service: the service it detects is the publisher's.

If no finding has a statement to offer, the file says so and points at each finding's own fix text.

## What it never contains

- **Anything it cannot make deterministic.** A table without a primary key gets a `REPLICA IDENTITY FULL` statement with a comment that a primary key is the better fix, because choosing the key is your decision. A publication is created only when the tables are known (named with `--tables` or taken from `--debezium`); otherwise the finding's text says what to decide. Consumer configuration, connector settings, parameter groups and `postgresql.conf` edits are text in the finding, not SQL in the file.
- **Passwords or secrets.** Statements name roles and objects only.
- **A live destructive statement.** Dropping a slot is written commented out, with the check's warning. Dropping a slot that a consumer will resume from loses its position; the connector then needs a new snapshot or a gap check, which is why the file will not do it for you.
- **Statements for checks that passed.** Only findings of the run, after `--ignore` was applied, contribute.

The tool does not check that a statement succeeds on your server: they are generated from what it read, and the server may have changed since. Read each one, and run the script on a staging copy when the change is not trivial.

## Service translations

On a managed service `ALTER SYSTEM` is not how a server setting is changed: on RDS and Aurora the setting belongs to the parameter group, on Cloud SQL and AlloyDB it is a database flag, on Azure a server parameter. When the run detects a managed service (finding CDC011), or `--service NAME` names one, every `ALTER SYSTEM SET` or `RESET` in the script is written as a comment that says what to change on that service instead, and keeps the original statement for reference:

```sql
-- Amazon RDS for PostgreSQL: set rds.logical_replication = 1 in the custom DB parameter group (it turns on wal_level = logical), then reboot (instead of: ALTER SYSTEM SET wal_level = 'logical';)
```

Every other statement (`ALTER TABLE ... REPLICA IDENTITY`, `ALTER PUBLICATION`, `GRANT`, the commented-out drops) is written as it is, because it runs the same way on the service. When the documentation read for a service names no way to change a setting, the comment says so rather than guessing. On a plain PostgreSQL server nothing is translated.

Detection reads names the vendors document (a role, a setting, a function, an extension) and has not been checked on live services. Crunchy Bridge, DigitalOcean and Timescale document no such name, so they are never detected: pass `--service crunchy`, `--service digitalocean` or `--service timescale`. `--service none` switches detection off.

## Reviewing the script

- Read the sections in order; run the restart section only in a maintenance window.
- Replace placeholders such as `<unique not-null index>` before running: a script that still contains `<...>` is not ready.
- Keep the file with the change request. The header records which version and server produced it.
