"""Catalogue entries for the Debezium extras and Kafka Connect (WS4).

CDC067-CDC069 read the connector configuration (--debezium or --connect-url); CDC080-CDC083 read
the Kafka Connect REST API (--connect-url). Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CONNECT_REST = "https://kafka.apache.org/documentation/#connect_rest"
KIP_875 = (
    "https://cwiki.apache.org/confluence/display/KAFKA/"
    "KIP-875%3A+First-class+offsets+support+in+Kafka+Connect"
)

CHECKS: dict[str, dict[str, str]] = {
    "CDC067": {
        "area": "debezium",
        "severity": "fail (table missing or not writable) / warn",
        "name": "heartbeat.action.query table is missing, not writable or not published",
        "what": "With --debezium (or --connect-url): heartbeat.action.query writes to a table "
        "that does not exist (fail), that the connector's role cannot write (fail), or that the "
        "publication does not contain (warn). It is also a warn when heartbeat.interval.ms is "
        "not positive, because then the query never runs.",
        "why": "The connector runs the query on every heartbeat. A statement that fails does "
        "not stop the connector: measured on Debezium 3.7.1, the worker logs 'Could not execute "
        "heartbeat action query' (a missing table) or '... heartbeat action' (permission "
        "denied) every interval while the task stays RUNNING, so the broken heartbeat shows in "
        "no connector state. A heartbeat write that is not published produces no change event "
        "for the connector to see, so it does not move the slot forward when the captured "
        "tables are quiet and the heartbeat is useless for exactly the case it exists for.",
        "fix": "Create the heartbeat table, grant the connector's role INSERT, UPDATE and "
        "DELETE on it as the query needs, and add it to the publication. The output carries the "
        "GRANT and the ALTER PUBLICATION ... ADD TABLE statements when they can be written "
        "without guessing.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-property-heartbeat-action-query",
    },
    "CDC068": {
        "area": "debezium",
        "severity": "fail (table missing, wrong columns, not published) / warn",
        "name": "signal.data.collection table is missing, has wrong columns or is not published",
        "what": "With --debezium (or --connect-url): signal.data.collection (schema.table, case "
        "sensitive) names a table that does not exist, lacks the character columns id, type and "
        "data, or is not in the publication. A warn when a varchar column is narrower than "
        "Debezium's own signal table (id 42, type 32, data 2048), or when signal.enabled.channels "
        "has no source channel.",
        "why": "The source channel reads signals from the stream of changes to this table, so a "
        "row has to be published to be seen: an unpublished signal table accepts the insert and "
        "nothing happens. Wrong column names or types make the connector reject the signal or "
        "fail to read it. Incremental and ad hoc snapshots are started through this table.",
        "fix": "Create the table as CREATE TABLE <schema>.<table> (id VARCHAR(42) PRIMARY KEY, "
        "type VARCHAR(32) NOT NULL, data VARCHAR(2048) NULL), add it to the publication, and "
        "list 'source' in signal.enabled.channels.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-property-signal-data-collection",
    },
    "CDC069": {
        "area": "debezium",
        "severity": "warn (per table)",
        "name": "incremental snapshot: a captured table has no primary key and no surrogate key",
        "what": "With --debezium (or --connect-url), when signal.data.collection is set: a table "
        "the connector captures has no primary key and no message.key.columns entry for it.",
        "why": "An incremental snapshot reads a table in chunks ordered by its key. Without a "
        "primary key it has nothing to chunk by: a signal for that table either fails or needs "
        "a surrogate-key field in the signal itself. Naming the key in message.key.columns "
        "also makes it the key of the change events.",
        "fix": "Add a primary key, or list the table's unique columns in message.key.columns "
        "(schema.table:col1,col2), or pass surrogate-key in the signal data.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-incremental-snapshots",
    },
    "CDC080": {
        "area": "connect",
        "severity": "fail (unreachable, connector missing) / warn / info",
        "name": "Kafka Connect does not answer, or the connector is not on it",
        "what": "With --connect-url: the Connect REST API does not answer (fail), --connector "
        "names no connector or one that is not a PostgreSQL connector (fail), no PostgreSQL "
        "connector captures this database (warn), or the live configuration of the connector "
        "cannot be loaded (warn). Several matching connectors without --connector is an info.",
        "why": "The state of the running connector, its committed offsets and the owner of its "
        "slot all come from the REST API. If it cannot be read, nothing about the pipeline can "
        "be said, and the connector may be down.",
        "fix": "Check --connect-url (the REST port of a Connect worker, 8083 by default), the "
        "worker's health, the connector name (case sensitive) and, if the REST API needs "
        "credentials, PGCDC_CONNECT_USER and PGCDC_CONNECT_PASSWORD. The URL must not contain "
        "credentials.",
        "versions": "13-19",
        "page": CONNECT_REST,
    },
    "CDC081": {
        "area": "connect",
        "severity": "fail (FAILED) / warn",
        "name": "connector or task is not RUNNING",
        "what": "With --connect-url: the connector or one of its tasks is FAILED (fail), or "
        "PAUSED, UNASSIGNED, STOPPED, RESTARTING or has no tasks (warn). The finding quotes the "
        "first line of the task's error trace and says how much WAL the slot holds.",
        "why": "A connector that does not run does not read its slot, so the server keeps every "
        "WAL segment since the slot's restart_lsn until it runs again, and the topic gets no "
        "changes meanwhile. A FAILED task never restarts by itself.",
        "fix": "Read the full trace with GET /connectors/<name>/status, fix the cause, then "
        "POST /connectors/<name>/tasks/<id>/restart (or the connector's restart with "
        "includeTasks=true&onlyFailed=true). Resume a PAUSED or STOPPED connector with "
        "PUT /connectors/<name>/resume.",
        "versions": "13-19",
        "page": CONNECT_REST,
    },
    "CDC082": {
        "area": "connect",
        "severity": "fail (gap, slot missing) / info",
        "name": "the slot is ahead of the connector's committed offset, or gone",
        "what": "With --connect-url: the slot's confirmed_flush_lsn is ahead of the position the "
        "connector last committed (GET /connectors/<name>/offsets, the largest of lsn_commit, "
        "lsn_proc and lsn), or the slot does not exist while the connector has committed "
        "offsets. It is an info, not a fail, when snapshot.mode is always (the connector reads "
        "all tables again at start) or lsn.flush.mode is connector_and_driver (the driver also "
        "confirms keep-alive positions). The slot is read before the offsets.",
        "why": "A connector resumes from its committed offset, but a logical slot starts "
        "sending at the position it has confirmed. A slot that moved past the offset (it was "
        "dropped and created again, or advanced by another process) skips the changes in "
        "between. Measured on Debezium 3.7.1 after the slot was dropped and created again: "
        "with an offset written while streaming the restarted task FAILS ('The connector is "
        "trying to read change stream starting at ... but this is no longer available on the "
        "server'); with an offset left by the initial snapshot only (snapshot.mode initial or "
        "when_needed) the connector goes back to RUNNING and the changes in between never "
        "reach the topic, with no error anywhere. When the slot is simply gone, the task "
        "fails at restart with the same message, and a slot created by something else before "
        "the connector starts becomes one of the two cases above.",
        "fix": "Do not just restart the connector. Re-snapshot the captured tables (an "
        "incremental snapshot signal, or snapshot.mode = always for one start) and find out "
        "what dropped or moved the slot.",
        "versions": "13-19",
        "page": KIP_875,
    },
    "CDC083": {
        "area": "connect",
        "severity": "fail (shared slot) / warn (orphan slot) / info",
        "name": "a slot is shared by connectors, or read by no connector",
        "what": "With --connect-url: two or more PostgreSQL connectors name the same slot.name "
        "on the same database (fail), or a logical slot in this database is inactive and no "
        "connector on the cluster uses it (warn, with the WAL it retains). A connector whose slot "
        "does not exist yet is an info.",
        "why": "A slot has one reader at a time, so connectors that share it take turns and "
        "each receives only part of the changes, with no error. An inactive slot nobody reads "
        "holds all WAL since its restart_lsn, so the disk fills until it is dropped.",
        "fix": "Give every connector its own slot.name and re-snapshot what the sharing split. "
        "Drop a slot nothing needs with pg_drop_replication_slot() (this tool never does).",
        "versions": "13-19",
        "page": CONNECT_REST,
    },
}
