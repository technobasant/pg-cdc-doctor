"""Consumer profiles: what each CDC consumer needs from the PostgreSQL server, with its source.

A profile is data, not code. Every rule is a `Rule(value, source, note)`: the value is what the
consumer requires, `source` is the vendor page the rule comes from (a full https URL: principle 2,
every consumer rule cites where it comes from) and `note` is an optional caveat. A field that is
`None` means "the consumer states no rule": the checks then fall back to the generic
expectations of a pgoutput consumer.

Value shapes (the checks in checks/consumer.py and the profile-aware parts of checks/server.py,
slots.py and runtime.py read exactly these; `PROFILES` is filled by the workstream that owns
profiles, this module only fixes the shapes):

    plugins                  tuple[str, ...]  decoding plugins the consumer can read, in order of
                             preference, e.g. ("pgoutput",) or ("test_decoding", "pgoutput").
    min_pg, max_pg           int              oldest and newest PostgreSQL major the consumer
                             supports (inclusive), e.g. 13 and 18. Either may be absent.
    needs_publication        bool             the consumer reads a publication (pgoutput) and does
                             not create one itself.
    replica_identity         dict             {"allowed": frozenset of "d", "f", "i", "n"}: the
                             REPLICA IDENTITY settings (relreplident codes: default, full, index,
                             nothing) the consumer works with. Conditions that are their own
                             fields: full_identity_max_columns and toast_needs_full.
    needs_pk                 str              "all": every captured table needs a primary key;
                             "update_delete": only tables that publish updates or deletes.
    wal_sender_timeout       dict             {"zero_ok": bool, "min_ms": int | None,
                             "max_ms": int | None}: whether wal_sender_timeout = 0 is acceptable
                             and the allowed range in milliseconds (None = no bound).
    standby                  dict             {"forbidden": bool, "min_pg": int | None}: whether
                             the consumer may decode from a standby, and from which major on.
    via_root                 str              "required" or "forbidden": the publication's
                             publish_via_partition_root must be true / false.
    alltables_ok             bool             FOR ALL TABLES and TABLES IN SCHEMA publications
                             are acceptable to the consumer.
    truncate                 str              what the consumer does with TRUNCATE messages:
                             "error" (stops), "ignored" (skipped) or "replicated" (applied).
    heartbeat                str              "required" or "recommended": the consumer needs
                             heartbeat traffic to advance its slot on a quiet database.
    min_retention_hours      float            hours of WAL the slot must be able to retain while
                             the consumer is down (vendor's stated downtime tolerance).
    unbounded_keep_ok        bool             max_slot_wal_keep_size = -1 is acceptable (the
                             consumer cannot re-snapshot after an invalidated slot).
    idle_slot_timeout_min_s  int              smallest acceptable non-zero
                             idle_replication_slot_timeout in seconds (PostgreSQL 18+); 0 or this
                             value or larger is fine.
    wal_senders_per_slot     int              WAL sender connections the consumer holds per slot
                             (1 for most; more for parallel readers).
    workers                  dict             {setting_name: {"base": int, "per_consumer": int}}:
                             minimum of that PostgreSQL setting as base + per_consumer x number of
                             consumers, e.g. the AWS DMS rule for max_replication_slots,
                             max_wal_senders and max_worker_processes.
    full_identity_max_columns int             tables with REPLICA IDENTITY FULL and more columns
                             than this are flagged (the consumer's documented limit).
    toast_needs_full         bool             the consumer cannot rebuild unchanged TOASTed values,
                             so tables with TOAST-able columns need REPLICA IDENTITY FULL.

ConsumerProfile.docs is not a Rule: the vendor pages worth reading for this consumer as a whole.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Rule:
    value: Any
    source: str  # vendor page the rule comes from (full https URL)
    note: str = ""


@dataclass(frozen=True)
class ConsumerProfile:
    name: str
    title: str
    docs: tuple[str, ...] = ()
    plugins: Rule | None = None
    min_pg: Rule | None = None
    max_pg: Rule | None = None
    needs_publication: Rule | None = None
    replica_identity: Rule | None = None
    needs_pk: Rule | None = None
    wal_sender_timeout: Rule | None = None
    standby: Rule | None = None
    via_root: Rule | None = None
    alltables_ok: Rule | None = None
    truncate: Rule | None = None
    heartbeat: Rule | None = None
    min_retention_hours: Rule | None = None
    unbounded_keep_ok: Rule | None = None
    idle_slot_timeout_min_s: Rule | None = None
    wal_senders_per_slot: Rule | None = None
    workers: Rule | None = None
    full_identity_max_columns: Rule | None = None
    toast_needs_full: Rule | None = None


GENERIC = ConsumerProfile(name="generic", title="Generic pgoutput consumer")

PROFILES: dict[str, ConsumerProfile] = {"generic": GENERIC}


def names() -> list[str]:
    return sorted(PROFILES)


def get(name: str) -> ConsumerProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise KeyError(
            f"unknown consumer profile {name!r}; known profiles: {', '.join(names())}"
        ) from None
