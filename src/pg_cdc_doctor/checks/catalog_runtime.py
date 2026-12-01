"""Catalogue entries for the runtime health checks (WS2: CDC014, CDC024-027, CDC029).

Merged into CHECKS at the bottom of catalog.py. The thresholds named here are this tool's
judgment unless a source is given; the code constants are in checks/runtime.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC014": {
        "area": "runtime",
        "severity": "warn",
        "name": "idle_replication_slot_timeout can invalidate the consumer's slot (18+)",
        "what": "idle_replication_slot_timeout is above 0 but shorter than the outage the "
        "consumer must survive: the consumer's documented minimum, or 24 hours when the profile "
        "states none. Slots that are inactive now are listed with the time they have left.",
        "why": "From PostgreSQL 18 a slot that stays inactive for longer than the timeout is "
        "invalidated at the next checkpoint, and the consumer has to re-snapshot. Slots "
        "synchronized to a standby are exempt. The 24 hour default is this tool's judgment, not "
        "a PostgreSQL rule. Source: "
        "https://www.postgresql.org/docs/18/runtime-config-replication.html"
        "#GUC-IDLE-REPLICATION-SLOT-TIMEOUT",
        "fix": "Set idle_replication_slot_timeout to 0, or to more than the consumer's longest "
        "outage. The fix SQL sets the smallest value this check accepts.",
        "versions": "18-19",
        "page": "runtime-config-replication.html#GUC-IDLE-REPLICATION-SLOT-TIMEOUT",
    },
    "CDC024": {
        "area": "runtime",
        "severity": "fail (per slot)",
        "name": "slot invalidated or conflicting",
        "what": "A logical slot is unusable: wal_status is lost (13-16), conflicting is true "
        "(16+), or invalidation_reason is set (17+: wal_removed, rows_removed, "
        "wal_level_insufficient, and idle_timeout from 18).",
        "why": "An invalidated slot cannot be read again: the consumer has lost its position and "
        "has to re-snapshot. CDC020 reports the WAL status; this check names the reason and the "
        "cause to remove. Source: "
        "https://www.postgresql.org/docs/current/view-pg-replication-slots.html",
        "fix": "Drop the slot (the fix SQL has it commented out), let the consumer create a new "
        "slot and re-snapshot, and remove the cause the finding names.",
        "versions": "13-19",
        "page": "view-pg-replication-slots.html",
    },
    "CDC025": {
        "area": "runtime",
        "severity": "warn/fail (per slot)",
        "name": "slot pins xmin/catalog_xmin (vacuum and wraparound)",
        "what": "The age of a logical slot's xmin or catalog_xmin is above "
        "autovacuum_freeze_max_age (warn) or above vacuum_failsafe_age (fail; 1.6 billion on 13, "
        "which has no such setting).",
        "why": "A slot holds back the oldest transaction VACUUM may clean up to: dead rows and "
        "dead catalog rows newer than it stay, relfrozenxid cannot advance past it, and a stuck "
        "slot moves the cluster toward transaction ID wraparound. Sources: "
        "https://www.postgresql.org/docs/current/view-pg-replication-slots.html and "
        "https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND",
        "fix": "Get the consumer confirming changes again, or drop the slot if nobody needs it "
        "(the fix SQL for an inactive slot has the drop commented out).",
        "versions": "13-19",
        "page": "view-pg-replication-slots.html",
    },
    "CDC026": {
        "area": "runtime",
        "severity": "warn/info (per slot)",
        "name": "decoding spills to disk",
        "what": "pg_stat_replication_slots shows decoded data spilled to disk: warn when at least "
        "20% of a slot's decoded bytes and at least 100 MB were spilled since its statistics "
        "were reset, info for a smaller spill.",
        "why": "A transaction that outgrows logical_decoding_work_mem (64 MB by default) is "
        "written to files under pg_replslot and read back: decoding slows down and the primary "
        "uses disk. The 20% and 100 MB thresholds are this tool's judgment. Sources: "
        "https://www.postgresql.org/docs/current/monitoring-stats.html"
        "#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW and "
        "https://www.postgresql.org/docs/current/runtime-config-resource.html"
        "#GUC-LOGICAL-DECODING-WORK-MEM",
        "fix": "Raise logical_decoding_work_mem (each decoding slot may use that much memory) or "
        "split the large transactions. A consumer that speaks pgoutput protocol version 2 or "
        "later can ask for streaming of in-progress transactions.",
        "versions": "14-19",
        "page": "monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW",
    },
    "CDC027": {
        "area": "runtime",
        "severity": "info/warn",
        "name": "WAL retention budget in hours vs the consumer",
        "what": "max_slot_wal_keep_size divided by the measured WAL rate retains fewer hours of "
        "WAL than the consumer's documented downtime (1 hour when the profile states none), or "
        "is -1 where the consumer's documentation advises against that. The finding gives the "
        "hours and says where the rate came from.",
        "why": "A slot whose consumer is offline longer than the budget loses its WAL and is "
        "invalidated. The rate is pg_stat_wal.wal_bytes since its statistics were reset (14+) or "
        "two readings taken with --sample SECONDS; an average hides peaks. Source: "
        "https://www.postgresql.org/docs/current/runtime-config-replication.html"
        "#GUC-MAX-SLOT-WAL-KEEP-SIZE. A consumer's own number cites the vendor's page.",
        "fix": "Set max_slot_wal_keep_size to the WAL written during the longest tolerated "
        "outage. The fix SQL sizes it to the required hours at the measured average; add "
        "headroom for peaks.",
        "versions": "13-19",
        "page": "runtime-config-replication.html#GUC-MAX-SLOT-WAL-KEEP-SIZE",
    },
    "CDC029": {
        "area": "runtime",
        "severity": "fail/warn/info",
        "name": "decoding from a standby",
        "what": "--dsn is a standby (the server is in recovery) and a logical consumer would "
        "decode from it. That needs PostgreSQL 16 or later, a consumer that supports it, "
        "hot_standby_feedback = on and, as the documentation highly recommends, a physical slot "
        "on the primary (primary_slot_name).",
        "why": "Without hot_standby_feedback the primary may remove catalog rows the slot needs "
        "and the slot is invalidated; without a physical slot the feedback is lost when the "
        "connection drops. Slot creation and progress also wait for activity on the primary. "
        "Source: https://www.postgresql.org/docs/16/logicaldecoding-explanation.html",
        "fix": "Decode from the primary, or meet the standby requirements: PostgreSQL 16+, "
        "hot_standby_feedback = on, primary_slot_name set, and call pg_log_standby_snapshot() on "
        "the primary to speed up slot creation.",
        "versions": "13-19",
        "page": "logicaldecoding-explanation.html",
    },
}
