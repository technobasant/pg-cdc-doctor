"""Catalogue entries for the Debezium extras and Kafka Connect (WS4).

Provisional wording: the owning workstream rewrites each entry when it implements the check.
Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC067": {
        "area": "debezium",
        "severity": "warn",
        "name": "heartbeat.action.query table missing or not writable/published",
        "what": "With --debezium: heartbeat.action.query names a table that is missing, not "
        "writable by the connector's role, or not in the publication.",
        "why": "The heartbeat statement fails or its change never reaches the connector, so the "
        "slot does not advance on a quiet database.",
        "fix": "Create the heartbeat table, grant the connector's role write access and add it to "
        "the publication.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-property-heartbeat-action-query",
    },
    "CDC068": {
        "area": "debezium",
        "severity": "fail",
        "name": "signal.data.collection table wrong (missing, columns, not captured)",
        "what": "With --debezium: signal.data.collection names a table that is missing, lacks the "
        "id, type and data columns, or is not captured.",
        "why": "Signals (ad hoc and incremental snapshots) never reach the connector, or are "
        "rejected.",
        "fix": "Create the signal table with the id, type and data columns and include it in the "
        "captured tables.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-property-signal-data-collection",
    },
    "CDC069": {
        "area": "debezium",
        "severity": "warn (per table)",
        "name": "incremental snapshot needs a primary key or surrogate key",
        "what": "With --debezium: a captured table has no primary key and no message.key.columns "
        "surrogate key.",
        "why": "Incremental snapshots chunk a table by its key and cannot run without one.",
        "fix": "Add a primary key, or set the connector's message.key.columns for the table.",
        "versions": "Debezium 3.7; PostgreSQL 13-19",
        "debezium": "postgresql-incremental-snapshots",
    },
    "CDC080": {
        "area": "connect",
        "severity": "fail",
        "name": "Kafka Connect unreachable or connector not found",
        "what": "With --connect-url: the Connect REST API does not answer, or --connector names no "
        "connector.",
        "why": "Nothing else about the running connector can be checked, and the pipeline may be "
        "down.",
        "fix": "Check the URL, the Connect cluster's health and the connector name.",
        "versions": "13-19",
        "page": "https://kafka.apache.org/documentation/#connect_rest",
    },
    "CDC081": {
        "area": "connect",
        "severity": "fail/warn",
        "name": "connector or task not RUNNING",
        "what": "The connector or one of its tasks is in the FAILED, PAUSED or UNASSIGNED state.",
        "why": "A connector that is not running does not read its slot, so WAL accumulates on the "
        "server.",
        "fix": "Read the task's trace on the Connect REST API, fix the cause and restart the task.",
        "versions": "13-19",
        "page": "https://kafka.apache.org/documentation/#connect_rest",
    },
    "CDC082": {
        "area": "connect",
        "severity": "fail",
        "name": "committed offset is behind the slot (gap) / slot missing with offsets",
        "what": "The connector's committed offset is older than the slot's position, or the slot "
        "is gone while offsets exist.",
        "why": "Changes between the offset and the slot's position are lost: the topic has a "
        "silent gap.",
        "fix": "Re-snapshot the affected tables, and stop the slot being recreated outside the "
        "connector.",
        "versions": "13-19",
        "page": "https://kafka.apache.org/documentation/#connect_rest",
    },
    "CDC083": {
        "area": "connect",
        "severity": "warn/info",
        "name": "slot shared, orphaned, or consumed by no connector",
        "what": "A logical slot is used by more than one connector, or by none of the connectors "
        "on the Connect cluster.",
        "why": "A shared slot loses changes between its readers; an orphaned slot retains WAL for "
        "nobody.",
        "fix": "Give each connector its own slot, and drop slots no connector reads.",
        "versions": "13-19",
        "page": "https://kafka.apache.org/documentation/#connect_rest",
    },
}
