"""Catalogue entries for the native logical replication subscriber (WS5).

Provisional wording: the owning workstream rewrites each entry when it implements the check.
Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC070": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscriber worker and origin capacity",
        "what": "The subscriber's max_logical_replication_workers, "
        "max_sync_workers_per_subscription or max_replication_slots is too low for its "
        "subscriptions.",
        "why": "Subscriptions and table syncs wait for a free worker and stall.",
        "fix": "Raise the subscriber's worker and replication origin settings.",
        "versions": "13-19",
        "page": "logical-replication-config.html",
    },
    "CDC071": {
        "area": "native",
        "severity": "fail (per table)",
        "name": "published table or column missing on the subscriber",
        "what": "A table or column the publication sends does not exist on the subscriber.",
        "why": "Apply fails with a missing relation or column error and the subscription retries "
        "forever.",
        "fix": "Create the missing table or column on the subscriber.",
        "versions": "13-19",
        "page": "logical-replication-subscription.html",
    },
    "CDC072": {
        "area": "native",
        "severity": "warn (per table)",
        "name": "subscriber table lacks the replica identity key",
        "what": "A subscriber table has no primary key or replica identity matching the "
        "publisher's.",
        "why": "The apply worker cannot find the row to update or delete.",
        "fix": "Give the subscriber table a primary key or a matching replica identity.",
        "versions": "13-19",
        "page": "logical-replication-subscription.html",
    },
    "CDC073": {
        "area": "native",
        "severity": "warn/info",
        "name": "sequences not synchronized",
        "what": "Sequences on the subscriber are behind those on the publisher.",
        "why": "Logical replication does not carry sequence values before PostgreSQL 19, so "
        "inserts after a cutover collide.",
        "fix": "Synchronize the sequences before the cutover (PostgreSQL 19: ALTER SUBSCRIPTION "
        "... REFRESH SEQUENCES).",
        "versions": "13-19",
        "page": "logical-replication-restrictions.html",
    },
    "CDC074": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscription state, apply/sync errors, conflicts",
        "what": "A subscription is disabled, has failed apply or sync workers, or has logged "
        "conflicts.",
        "why": "The subscriber is not catching up and the publisher's slot retains WAL.",
        "fix": "Read the subscription's error in pg_stat_subscription_stats and the subscriber's "
        "log, then fix the cause.",
        "versions": "13-19",
        "page": "monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION",
    },
    "CDC075": {
        "area": "native",
        "severity": "fail/warn",
        "name": "subscription's slot on the publisher",
        "what": "The slot a subscription names is missing, inactive or invalidated on the "
        "publisher.",
        "why": "A subscription without its slot cannot stream and must be recreated.",
        "fix": "Recreate the slot or the subscription and re-sync.",
        "versions": "13-19",
        "page": "logical-replication-subscription.html#LOGICAL-REPLICATION-SUBSCRIPTION-SLOT",
    },
    "CDC078": {
        "area": "native",
        "severity": "warn",
        "name": "subscription failover vs publisher standby (17+)",
        "what": "A subscription's failover option does not match whether the publisher has a "
        "physical standby.",
        "why": "After a publisher failover a subscription without failover finds no slot on the "
        "new primary.",
        "fix": "Enable failover on the subscription and set synchronized_standby_slots on the "
        "publisher.",
        "versions": "17-19",
        "page": "logical-replication-failover.html",
    },
    "CDC079": {
        "area": "native",
        "severity": "ok/fail",
        "name": "cutover readiness summary",
        "what": "A summary of whether the subscriber is caught up and ready for a cutover.",
        "why": "A cutover while the subscriber lags, or with unsynchronized sequences, loses or "
        "duplicates data.",
        "fix": "Resolve the findings above, then repeat the check immediately before the cutover.",
        "versions": "13-19",
        "page": "logical-replication-upgrade.html",
    },
}
