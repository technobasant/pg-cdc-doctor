"""Catalogue entries for the runtime health (WS2).

Provisional wording: the owning workstream rewrites each entry when it implements the check.
Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC014": {
        "area": "runtime",
        "severity": "warn",
        "name": "idle_replication_slot_timeout can invalidate the consumer's slot (18+)",
        "what": "idle_replication_slot_timeout is set to a value shorter than the consumer may "
        "stay offline.",
        "why": "A slot idle for longer than the timeout is invalidated and the consumer must "
        "re-snapshot.",
        "fix": "Set idle_replication_slot_timeout to 0 or to more than the consumer's longest "
        "planned downtime.",
        "versions": "18-19",
        "page": "runtime-config-replication.html#GUC-IDLE-REPLICATION-SLOT-TIMEOUT",
    },
    "CDC024": {
        "area": "runtime",
        "severity": "fail (per slot)",
        "name": "slot invalidated or conflicting",
        "what": "A logical slot has an invalidation_reason or is conflicting.",
        "why": "An invalidated slot cannot be read again: the consumer has lost its position.",
        "fix": "Drop the slot, let the consumer create a new one and re-snapshot, and remove the "
        "cause.",
        "versions": "13-19",
        "page": "view-pg-replication-slots.html",
    },
    "CDC025": {
        "area": "runtime",
        "severity": "warn/fail (per slot)",
        "name": "slot pins xmin/catalog_xmin (vacuum and wraparound)",
        "what": "A slot's xmin or catalog_xmin is old, which holds back vacuum.",
        "why": "A pinned xmin stops cleanup of dead rows and catalog rows and can lead to "
        "transaction ID wraparound.",
        "fix": "Get the consumer reading again, or drop the slot if nobody needs it.",
        "versions": "13-19",
        "page": "view-pg-replication-slots.html",
    },
    "CDC026": {
        "area": "runtime",
        "severity": "warn/info (per slot)",
        "name": "decoding spills to disk",
        "what": "A slot's pg_stat_replication_slots counters show decoded transactions spilled to "
        "disk.",
        "why": "Spilling slows decoding and means transactions exceed logical_decoding_work_mem.",
        "fix": "Raise logical_decoding_work_mem or split large transactions.",
        "versions": "13-19",
        "page": "view-pg-stat-replication-slots.html",
    },
    "CDC027": {
        "area": "runtime",
        "severity": "info/warn",
        "name": "WAL retention budget in hours vs the consumer",
        "what": "The WAL the slot can retain (max_slot_wal_keep_size) covers fewer hours of writes "
        "than the consumer's tolerated downtime.",
        "why": "If the consumer is down longer than the budget allows, its slot is invalidated.",
        "fix": "Size max_slot_wal_keep_size to the WAL written during the longest tolerated "
        "downtime.",
        "versions": "13-19",
        "page": "runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE",
    },
    "CDC029": {
        "area": "runtime",
        "severity": "fail/warn",
        "name": "decoding from a standby",
        "what": "--dsn points at a standby (the server is in recovery) and a logical consumer "
        "would decode from it.",
        "why": "Logical decoding on a standby needs PostgreSQL 16 or later, hot_standby_feedback "
        "and a primary that can serve it.",
        "fix": "Decode from the primary, or meet the standby requirements and check the consumer "
        "supports it.",
        "versions": "16-19",
        "page": "logicaldecoding-explanation.html",
    },
}
