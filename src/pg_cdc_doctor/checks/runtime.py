"""Runtime health checks: CDC014, CDC024-027, CDC029 (workstream WS2).

These checks look at what the server is doing now: whether a slot is still usable, what it pins,
whether decoding spills to disk, how many hours of WAL the slot may retain, and whether the server
behind --dsn can decode at all. A check here is a single SELECT or SHOW through ctx.db; nothing
waits unless ctx.opts.sample_seconds > 0 (--sample), which takes two pg_current_wal_lsn() readings.

Numbers published for other modules (the Prometheus output reads these; every key is always
present, None when the server does not report it):

ctx.facts["runtime_slots"]: list of dicts, one per logical slot, ordered by slot_name:
    slot_name              str
    database               str | None
    active                 bool
    synced                 bool         a slot synchronized to a standby (17+), else False
    wal_status             str | None   reserved, extended, unreserved or lost
    retained_bytes         int | None   WAL kept for the slot: current LSN minus restart_lsn
    safe_wal_size_bytes    int | None   bytes that can still be written before the slot is at risk
    xmin_age               int | None   age(xmin) in transactions
    catalog_xmin_age       int | None   age(catalog_xmin) in transactions
    inactive_seconds       float | None seconds since the slot became inactive (17+)
    conflicting            bool | None  16+
    invalidation_reason    str | None   17+: wal_removed, rows_removed, wal_level_insufficient,
                                        idle_timeout (18+)
    spill_txns, spill_count, spill_bytes      int | None  14+ pg_stat_replication_slots
    stream_txns, stream_count, stream_bytes   int | None  14+
    total_txns, total_bytes                   int | None  14+
    stats_reset_age_seconds                   float | None  seconds since that slot's stats_reset
    mem_exceeded_count                        int | None  19+

ctx.facts["runtime_wal"]: dict, once per run
    keep_size_bytes        int | None   max_slot_wal_keep_size in bytes; None when unbounded (-1)
    unbounded              bool
    rate_bytes_per_s       float | None average WAL written per second; a pg_stat_wal window
                                        under ten minutes (a fresh server: the startup burst
                                        dominates it) is counted as ten minutes, so the rate is
                                        then a floor and retention_hours a ceiling
    rate_source            str | None   "pg_stat_wal" (14+, since the statistics were reset),
                                        "sample" (--sample SECONDS) or None (not measured)
    window_seconds         float | None how long the rate was measured over
    retention_hours        float | None keep_size_bytes / rate: hours of WAL the slots may retain

ctx.facts["runtime_standby"]: dict, only when the server behind --dsn is a standby
    hot_standby_feedback   bool
    primary_slot_name      str | None
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..model import Context, Finding
from ..util import format_age, format_size, quote_literal
from ._base import finding

# Thresholds that are this tool's judgment, not PostgreSQL rules. A profile's documented number
# replaces the retention and idle-timeout ones; the catalogue entries say the same.
SPILL_WARN_SHARE = 0.20  # warn when at least this share of the decoded bytes was spilled ...
SPILL_WARN_MIN_BYTES = 100 * 1024**2  # ... and at least this much
GENERIC_MIN_RETENTION_HOURS = 1.0  # CDC027 warns below this when no profile states a number
GENERIC_IDLE_TIMEOUT_MIN_S = 24 * 3600  # CDC014 warns below this when no profile states a number
FAILSAFE_DEFAULT_AGE = 1_600_000_000  # vacuum_failsafe_age default; fixed in the code on 13
FREEZE_DEFAULT_AGE = 200_000_000  # autovacuum_freeze_max_age default
SHORT_WINDOW_S = 600  # a WAL rate over less than this is flagged as unrepresentative

_POSITION_SQL = (
    "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0'::pg_lsn)::float8 AS pos,"
    " extract(epoch FROM clock_timestamp())::float8 AS t"
)
_WAL_STATS_SQL = (
    "SELECT wal_bytes::float8 AS wal_bytes,"
    " extract(epoch FROM clock_timestamp() - stats_reset)::float8 AS window_seconds"
    " FROM pg_stat_wal"
)

_REASONS = {
    "wal_removed": "the WAL the slot needed was removed",
    "rows_removed": "rows the slot needed were removed by vacuum",
    "wal_level_insufficient": "the primary's wal_level fell below logical",
    "idle_timeout": "the slot stayed inactive longer than idle_replication_slot_timeout",
}
_CAUSE_FIX = {
    "wal_removed": "size max_slot_wal_keep_size for the longest outage (CDC027) and alert on "
    "wal_status before it reaches lost",
    "rows_removed": "set hot_standby_feedback = on on the standby and give it a physical slot "
    "(CDC029)",
    "wal_level_insufficient": "keep wal_level = logical on the primary",
    "idle_timeout": "raise or disable idle_replication_slot_timeout (CDC014) and restart the "
    "consumer sooner",
}
_CONFLICT_CAUSE = (
    "set hot_standby_feedback = on on the standby and give it a physical slot (CDC029)"
)


def drop_slot_sql(slot: str) -> str:
    """The destructive fix statement. Same text as CDC021 so that fix-sql keeps it once."""
    return (
        "-- Only if no consumer will ever read this slot again: the slot's position is lost.\n"
        f"SELECT pg_drop_replication_slot({quote_literal(slot)});"
    )


def _int(raw: Any, default: int | None = None) -> int | None:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _columns(db: Any, relation: str) -> set[str]:
    rows = db.query(
        "SELECT attname::text AS attname FROM pg_attribute"
        f" WHERE attrelid = '{relation}'::regclass AND attnum > 0 AND NOT attisdropped"
    )
    return {r["attname"] for r in rows}


def _span(seconds: int) -> str:
    """A configured duration the way it is written in postgresql.conf: 24 h, 2 d, 90 min."""
    if seconds % 3600 == 0 and seconds <= 72 * 3600:
        return f"{seconds // 3600} h"
    if seconds % 86400 == 0:
        return f"{seconds // 86400} d"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    if seconds % 60 == 0:
        return f"{seconds // 60} min"
    return f"{seconds} s"


def _hours(h: float) -> str:
    return f"{h:.0f} h" if h >= 100 else f"{h:.1f} h"


def _rate_per_hour(rate_bytes_per_s: float) -> str:
    return f"{format_size(rate_bytes_per_s * 3600)} per hour"


# ---------------------------------------------------------------------------------------------
# Gathering: the only code that talks to the server. The checks below read plain dicts.
# ---------------------------------------------------------------------------------------------


def _gather_slots(ctx: Context) -> list[dict[str, Any]]:
    cols = _columns(ctx.db, "pg_replication_slots")
    lsn_fn = "pg_last_wal_replay_lsn()" if ctx.in_recovery else "pg_current_wal_lsn()"
    safe = "safe_wal_size::bigint" if "safe_wal_size" in cols else "NULL::bigint"
    conflicting = "conflicting" if "conflicting" in cols else "NULL::boolean"
    reason = "invalidation_reason::text" if "invalidation_reason" in cols else "NULL::text"
    synced = "coalesce(synced, false)" if "synced" in cols else "false"
    inactive = (
        "extract(epoch FROM clock_timestamp() - inactive_since)::float8"
        if "inactive_since" in cols
        else "NULL::float8"
    )
    rows = ctx.db.query(
        "SELECT slot_name::text AS slot_name, database::text AS database, active,"
        " wal_status::text AS wal_status,"
        f" pg_wal_lsn_diff({lsn_fn}, restart_lsn)::bigint AS retained,"
        f" {safe} AS safe_wal_size,"
        " age(xmin)::bigint AS xmin_age, age(catalog_xmin)::bigint AS catalog_xmin_age,"
        f" {conflicting} AS conflicting, {reason} AS invalidation_reason, {synced} AS synced,"
        f" {inactive} AS inactive_seconds"
        " FROM pg_replication_slots WHERE slot_type = 'logical' ORDER BY slot_name"
    )
    stats: dict[str, dict[str, Any]] = {}
    if ctx.major >= 14:
        scols = _columns(ctx.db, "pg_stat_replication_slots")
        mem = "mem_exceeded_count::bigint" if "mem_exceeded_count" in scols else "NULL::bigint"
        stats = {
            r["slot_name"]: r
            for r in ctx.db.query(
                "SELECT slot_name::text AS slot_name, spill_txns::bigint AS spill_txns,"
                " spill_count::bigint AS spill_count, spill_bytes::bigint AS spill_bytes,"
                " stream_txns::bigint AS stream_txns, stream_count::bigint AS stream_count,"
                " stream_bytes::bigint AS stream_bytes, total_txns::bigint AS total_txns,"
                " total_bytes::bigint AS total_bytes,"
                " extract(epoch FROM clock_timestamp() - stats_reset)::float8 AS reset_age,"
                f" {mem} AS mem_exceeded_count FROM pg_stat_replication_slots"
            )
        }
    out = []
    for r in rows:
        s = stats.get(r["slot_name"], {})
        out.append(
            {
                "slot_name": r["slot_name"],
                "database": r.get("database"),
                "active": bool(r.get("active")),
                "synced": bool(r.get("synced")),
                "wal_status": r.get("wal_status"),
                "retained_bytes": r.get("retained"),
                "safe_wal_size_bytes": r.get("safe_wal_size"),
                "xmin_age": r.get("xmin_age"),
                "catalog_xmin_age": r.get("catalog_xmin_age"),
                "inactive_seconds": r.get("inactive_seconds"),
                "conflicting": r.get("conflicting"),
                "invalidation_reason": r.get("invalidation_reason"),
                "spill_txns": s.get("spill_txns"),
                "spill_count": s.get("spill_count"),
                "spill_bytes": s.get("spill_bytes"),
                "stream_txns": s.get("stream_txns"),
                "stream_count": s.get("stream_count"),
                "stream_bytes": s.get("stream_bytes"),
                "total_txns": s.get("total_txns"),
                "total_bytes": s.get("total_bytes"),
                "stats_reset_age_seconds": s.get("reset_age"),
                "mem_exceeded_count": s.get("mem_exceeded_count"),
            }
        )
    return out


def _gather_wal(ctx: Context) -> dict[str, Any]:
    keep_mb = _int(ctx.setting("max_slot_wal_keep_size"))
    wal: dict[str, Any] = {
        "keep_size_bytes": None if keep_mb is None or keep_mb < 0 else keep_mb * 1024 * 1024,
        "unbounded": keep_mb == -1,
        "rate_bytes_per_s": None,
        "rate_source": None,
        "window_seconds": None,
        "retention_hours": None,
    }
    if ctx.in_recovery:  # a standby writes no WAL of its own: the rate lives on the primary
        return wal
    rate: float | None = None
    if ctx.opts.sample_seconds > 0:
        first = ctx.db.one(_POSITION_SQL)
        time.sleep(ctx.opts.sample_seconds)
        second = ctx.db.one(_POSITION_SQL)
        seconds = second["t"] - first["t"]
        if seconds > 0:
            rate = (second["pos"] - first["pos"]) / seconds
            wal["rate_source"], wal["window_seconds"] = "sample", seconds
    if rate is None and ctx.major >= 14:
        rows = ctx.db.query(_WAL_STATS_SQL)
        row = rows[0] if rows else {}
        if row.get("window_seconds") and row["window_seconds"] > 0:
            rate = row["wal_bytes"] / max(row["window_seconds"], SHORT_WINDOW_S)
            wal["rate_source"], wal["window_seconds"] = "pg_stat_wal", row["window_seconds"]
    wal["rate_bytes_per_s"] = rate
    if rate and wal["keep_size_bytes"] is not None:
        wal["retention_hours"] = wal["keep_size_bytes"] / rate / 3600
    return wal


# ---------------------------------------------------------------------------------------------
# CDC014: idle_replication_slot_timeout (18+)
# ---------------------------------------------------------------------------------------------


def _cdc014(ctx: Context, slots: list[dict[str, Any]]) -> list[Finding]:
    timeout = _int(ctx.setting("idle_replication_slot_timeout")) if ctx.major >= 18 else None
    if timeout is None:
        return []
    subject = "idle_replication_slot_timeout"
    if timeout == 0:
        return [
            finding(
                ctx,
                "CDC014",
                "ok",
                subject,
                "idle_replication_slot_timeout is 0: an idle slot is never invalidated for age",
            )
        ]
    rule = ctx.profile.idle_slot_timeout_min_s
    floor = int(rule.value) if rule else GENERIC_IDLE_TIMEOUT_MIN_S
    if timeout >= floor:
        return [
            finding(
                ctx,
                "CDC014",
                "ok",
                subject,
                f"idle_replication_slot_timeout is {_span(timeout)}, at least {_span(floor)}",
            )
        ]
    if rule:
        why = (
            f"{ctx.profile.title} documents that it needs at least {_span(floor)} "
            f"({rule.source}).{' ' + rule.note if rule.note else ''}"
        )
    else:
        why = (
            f"This tool warns below {_span(floor)} by default: that is a judgment about how "
            "long a consumer may be down (a deploy, an outage, a weekend), not a PostgreSQL rule."
        )
    waiting = []
    for s in slots:
        secs = s["inactive_seconds"]
        if s["active"] or s["synced"] or secs is None:
            continue
        left = timeout - secs
        state = (
            "it is invalidated at the next checkpoint" if left <= 0 else f"{format_age(left)} left"
        )
        waiting.append(f"slot '{s['slot_name']}' has been inactive for {format_age(secs)}: {state}")
    detail = (
        f"A slot that stays inactive for longer than {_span(timeout)} is invalidated at the "
        "next checkpoint (slots synchronized to a standby are exempt). A consumer that is offline "
        f"that long has to re-snapshot. {why}"
        + (" Now: " + "; ".join(waiting) + "." if waiting else "")
    )
    return [
        finding(
            ctx,
            "CDC014",
            "warn",
            subject,
            f"idle_replication_slot_timeout is {_span(timeout)}, below the "
            f"{_span(floor)} an outage may need",
            detail,
            f"Set idle_replication_slot_timeout to 0, or to at least {_span(floor)}.",
            fix_sql=(
                "-- Smallest value this check accepts; 0 disables the timeout.\n"
                f"ALTER SYSTEM SET idle_replication_slot_timeout = '{floor}s';",
            ),
            fix_kind="online",
        )
    ]


# ---------------------------------------------------------------------------------------------
# CDC024: slot invalidated or conflicting
# ---------------------------------------------------------------------------------------------


def _invalid_reason(s: dict[str, Any]) -> str | None:
    """The reason a slot is unusable, "conflicting" when only that is known, None when usable."""
    if s["invalidation_reason"]:
        return str(s["invalidation_reason"])
    if s["wal_status"] == "lost":
        return "wal_removed"  # before 17 a lost slot does not name the reason
    if s["conflicting"]:
        return "conflicting"
    return None


def _cdc024(ctx: Context, slots: list[dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for s in slots:
        reason = _invalid_reason(s)
        if reason is None:
            continue
        slot = s["slot_name"]
        if reason == "conflicting":
            what = (
                "the slot conflicted with recovery on this standby (PostgreSQL 16 does not "
                "record which: rows removed on the primary, or a lower wal_level)"
            )
            cause = _CONFLICT_CAUSE
        else:
            what = _REASONS.get(reason, f"of reason {reason}")
            cause = _CAUSE_FIX.get(reason, "find out why the server invalidated it")
        synced = (
            " The slot is a synchronized copy on a standby, so after a failover the consumer "
            "would find it invalidated."
            if s["synced"]
            else ""
        )
        out.append(
            finding(
                ctx,
                "CDC024",
                "fail",
                slot,
                f"slot is unusable: {reason}",
                f"The server invalidated the slot because {what}. A consumer cannot read it "
                f"again: its position is gone and it has to re-snapshot.{synced}",
                f"Drop the slot, let the consumer create a new one and re-snapshot; then {cause}.",
                fix_sql=(drop_slot_sql(slot),),
                fix_kind="destructive",
            )
        )
    if not out and slots:
        out.append(
            finding(
                ctx,
                "CDC024",
                "ok",
                f"{len(slots)} slots",
                f"{len(slots)} logical slot(s), none invalidated or conflicting",
            )
        )
    return out


# ---------------------------------------------------------------------------------------------
# CDC025: slot xmin / catalog_xmin age
# ---------------------------------------------------------------------------------------------


def _xid_thresholds(ctx: Context) -> tuple[int, int]:
    warn_age = _int(ctx.setting("autovacuum_freeze_max_age"), FREEZE_DEFAULT_AGE) or 1
    failsafe = _int(ctx.setting("vacuum_failsafe_age"), FAILSAFE_DEFAULT_AGE)
    if not failsafe:  # 13 has no such setting; 0 disables it on 14+
        failsafe = FAILSAFE_DEFAULT_AGE
    # VACUUM never lets its failsafe trigger below 105% of autovacuum_freeze_max_age.
    return warn_age, max(failsafe, int(warn_age * 1.05))


def _cdc025(ctx: Context, slots: list[dict[str, Any]]) -> list[Finding]:
    warn_age, fail_age = _xid_thresholds(ctx)
    out: list[Finding] = []
    worst = 0
    seen = 0
    for s in slots:
        known = {
            k: v
            for k, v in (("xmin", s["xmin_age"]), ("catalog_xmin", s["catalog_xmin_age"]))
            if v is not None
        }
        if not known:
            continue
        seen += 1
        top = max(known.values())
        worst = max(worst, top)
        if top <= warn_age:
            continue
        slot = s["slot_name"]
        sev = "fail" if top > fail_age else "warn"
        which = max(known, key=lambda k: known[k])
        listed = ", ".join(f"{k} is {v:,} transactions old" for k, v in known.items())
        inactive = not s["active"] and not s["synced"]
        limits = (
            f"autovacuum_freeze_max_age is {warn_age:,}; vacuum's failsafe starts at {fail_age:,}"
        )
        out.append(
            finding(
                ctx,
                "CDC025",
                sev,
                slot,
                f"slot {which} is {known[which]:,} transactions old",
                f"The slot's {listed} ({limits}). VACUUM cannot remove dead rows (xmin) or dead "
                "system catalog rows (catalog_xmin) newer than the slot's value, and "
                "relfrozenxid cannot advance past it: tables and catalogs bloat and the cluster "
                "moves toward transaction ID wraparound. The value only moves forward while the "
                "consumer confirms changes."
                + ("" if inactive else " This consumer is connected but not confirming."),
                (
                    "Restart the consumer so that it advances the slot; drop the slot if nobody "
                    "needs it."
                    if inactive
                    else "Find out why the connected consumer does not confirm changes (a long "
                    "transaction it is decoding, or a stalled consumer)."
                ),
                fix_sql=(drop_slot_sql(slot),) if inactive else (),
                fix_kind="destructive" if inactive else "",
            )
        )
    if not out and seen:
        out.append(
            finding(
                ctx,
                "CDC025",
                "ok",
                f"{seen} slots",
                f"slot xmin and catalog_xmin are at most {worst:,} "
                f"{'transaction' if worst == 1 else 'transactions'} old "
                f"(autovacuum_freeze_max_age is {warn_age:,})",
            )
        )
    return out


# ---------------------------------------------------------------------------------------------
# CDC026: decoding spills to disk (14+)
# ---------------------------------------------------------------------------------------------


def _work_mem(ctx: Context) -> str:
    kb = _int(ctx.setting("logical_decoding_work_mem"))
    if kb is None:
        return "logical_decoding_work_mem"
    if kb == -1:
        return "logical_decoding_work_mem (-1: maintenance_work_mem)"
    return f"logical_decoding_work_mem ({format_size(kb * 1024)})"


def _cdc026(ctx: Context, slots: list[dict[str, Any]]) -> list[Finding]:
    measured = [s for s in slots if s["spill_bytes"] is not None]
    out: list[Finding] = []
    for s in measured:
        spill = s["spill_bytes"] or 0
        if spill <= 0:
            continue
        total = s["total_bytes"] or 0
        share = spill / total if total > 0 else 1.0
        sev = "warn" if spill >= SPILL_WARN_MIN_BYTES and share >= SPILL_WARN_SHARE else "info"
        age = s["stats_reset_age_seconds"]
        since = (
            f"in the {format_age(age)} since the slot's statistics were reset"
            if age is not None
            else "since the slot was created"
        )
        streamed = s["stream_bytes"] or 0
        mem = s["mem_exceeded_count"]
        out.append(
            finding(
                ctx,
                "CDC026",
                sev,
                s["slot_name"],
                f"{format_size(spill)} of {format_size(total)} decoded data spilled to disk "
                f"({share:.0%})",
                f"{s['spill_txns']} transaction(s) outgrew {_work_mem(ctx)} and were written to "
                f"files under pg_replslot/ and read back, {since} "
                f"({s['spill_count']} spill writes)."
                + (f" {format_size(streamed)} was streamed instead." if streamed else "")
                + (
                    f" pg_stat_replication_slots counts {mem} time(s) the limit was exceeded."
                    if mem
                    else ""
                )
                + " Spilling slows decoding and uses disk on the primary. This tool warns when "
                f"at least {SPILL_WARN_SHARE:.0%} of the decoded bytes and at least "
                f"{format_size(SPILL_WARN_MIN_BYTES)} were spilled.",
                "Raise logical_decoding_work_mem (each decoding slot may use that much memory), "
                "or split the large transactions. A consumer that speaks pgoutput protocol "
                "version 2 or later can ask for streaming of in-progress transactions (a native "
                "subscription: ALTER SUBSCRIPTION ... SET (streaming = on)).",
            )
        )
    if not out and measured:
        total_all = sum(s["total_bytes"] or 0 for s in measured)
        out.append(
            finding(
                ctx,
                "CDC026",
                "ok",
                f"{len(measured)} slots",
                f"no decoded data spilled to disk ({format_size(total_all)} decoded in total)",
            )
        )
    return out


# ---------------------------------------------------------------------------------------------
# CDC027: WAL retention budget in hours
# ---------------------------------------------------------------------------------------------


def _cdc027(ctx: Context, wal: dict[str, Any]) -> list[Finding]:
    if ctx.in_recovery:
        return []
    subject = "max_slot_wal_keep_size"
    rate, source, window = wal["rate_bytes_per_s"], wal["rate_source"], wal["window_seconds"]
    rule = ctx.profile.min_retention_hours
    required = float(rule.value) if rule else GENERIC_MIN_RETENTION_HOURS
    if rule:
        ask = (
            f"{ctx.profile.title} documents {required:g} hours of tolerated downtime "
            f"({rule.source}).{' ' + rule.note if rule.note else ''}"
        )
    else:
        ask = (
            f"This tool warns below {required:g} hour by default; a consumer with a longer "
            "maintenance window needs more (--consumer picks a vendor's documented number)."
        )
    if rate is None:
        how = "not measured (PostgreSQL 13 has no pg_stat_wal; pass --sample SECONDS)"
    elif source == "sample":
        how = f"sampled over {format_age(window)}"
    elif window is not None and window < SHORT_WINDOW_S:
        how = (
            f"pg_stat_wal, the {format_age(window)} since its statistics were reset, "
            f"counted as {format_age(SHORT_WINDOW_S)}"
        )
    else:
        how = f"pg_stat_wal, averaged over the {format_age(window)} since its statistics were reset"
    caveat = ""
    if window is not None and window < SHORT_WINDOW_S:
        caveat = (
            f" The window is short ({format_age(window)}), so the rate may not be a normal day's."
            if source == "sample"
            else " The statistics were reset only a short while ago, so their WAL volume is "
            f"counted as if spread over {format_age(SHORT_WINDOW_S)}: the real rate is at least "
            "this high and the retention at most this long. Run again later, or pass --sample."
        )
    sized = ""
    fix_sql: tuple[str, ...] = ()
    if rate:
        gb = max(1, math.ceil(required * 3600 * rate / 1024**3))
        sized = f"max_slot_wal_keep_size = '{gb}GB' keeps {required:g} h at the measured average"
        fix_sql = (
            f"-- {required:g} h of WAL at the measured average of {_rate_per_hour(rate)}; "
            "add headroom for peaks.\n"
            f"ALTER SYSTEM SET max_slot_wal_keep_size = '{gb}GB';",
        )

    if wal["unbounded"]:
        unbounded_rule = ctx.profile.unbounded_keep_ok
        unbounded_note = f" {unbounded_rule.note}" if unbounded_rule and unbounded_rule.note else ""
        per_day = (
            f" At the measured rate WAL grows {format_size(rate * 86400)} a day." if rate else ""
        )
        if unbounded_rule is not None and not unbounded_rule.value:
            return [
                finding(
                    ctx,
                    "CDC027",
                    "warn",
                    subject,
                    f"max_slot_wal_keep_size is -1 (unbounded), which {ctx.profile.title} "
                    "advises against",
                    "A slot that falls behind keeps WAL without limit until the disk is full "
                    f"({unbounded_rule.source}).{unbounded_note}{per_day} {ask}",
                    "Set max_slot_wal_keep_size to the WAL written during the longest tolerated "
                    "outage" + (f" ({sized})." if sized else "."),
                    fix_sql=fix_sql,
                    fix_kind="online" if fix_sql else "",
                )
            ]
        return [
            finding(
                ctx,
                "CDC027",
                "info",
                subject,
                "max_slot_wal_keep_size is -1: no WAL budget, the free disk is the limit",
                "A slot that falls behind keeps WAL without limit, so it is never invalidated "
                f"for lack of WAL but can fill the disk.{per_day}",
            )
        ]

    keep = wal["keep_size_bytes"]
    if keep is None:
        return []
    if rate is None:
        return [
            finding(
                ctx,
                "CDC027",
                "info",
                subject,
                f"max_slot_wal_keep_size is {format_size(keep)}; hours of WAL not known",
                f"The WAL rate was {how}, so the budget cannot be expressed in hours. {ask}",
            )
        ]
    if rate <= 0:
        return [
            finding(
                ctx,
                "CDC027",
                "info",
                subject,
                f"max_slot_wal_keep_size is {format_size(keep)}; no WAL was written in the window",
                f"The rate is 0 ({how}).{caveat}",
            )
        ]
    hours = keep / rate / 3600
    base = (
        f"max_slot_wal_keep_size is {format_size(keep)}. At the average of "
        f"{_rate_per_hour(rate)} ({how}) that retains about {_hours(hours)} of WAL; a consumer "
        "offline longer than that loses its slot (wal_status lost) and has to re-snapshot."
    )
    if hours < required:
        return [
            finding(
                ctx,
                "CDC027",
                "warn",
                subject,
                f"max_slot_wal_keep_size retains about {_hours(hours)} of WAL, below "
                f"{required:g} h",
                f"{base} {ask}{caveat}",
                f"Raise max_slot_wal_keep_size ({sized}), or accept the shorter outage window.",
                fix_sql=fix_sql,
                fix_kind="online",
            )
        ]
    return [
        finding(
            ctx,
            "CDC027",
            "info",
            subject,
            f"max_slot_wal_keep_size retains about {_hours(hours)} of WAL",
            f"{base} {ask}{caveat}",
        )
    ]


# ---------------------------------------------------------------------------------------------
# CDC029: decoding from a standby
# ---------------------------------------------------------------------------------------------


def _cdc029(ctx: Context) -> list[Finding]:
    if not ctx.in_recovery:
        return []
    feedback = ctx.setting("hot_standby_feedback") == "on"
    slot_name = (ctx.setting("primary_slot_name") or "").strip() or None
    ctx.facts["runtime_standby"] = {
        "hot_standby_feedback": feedback,
        "primary_slot_name": slot_name,
    }
    if ctx.major < 16:
        return [
            finding(
                ctx,
                "CDC029",
                "fail",
                "server",
                f"PostgreSQL {ctx.major} cannot decode from a standby",
                "--dsn is a standby (the server is in recovery). Logical slots can be created on "
                "a standby from PostgreSQL 16; before that only on the primary.",
                "Point the consumer at the primary, or upgrade the standby to 16 or later.",
            )
        ]
    out: list[Finding] = []
    rule = ctx.profile.standby
    if rule is not None:
        forbidden = bool(rule.value.get("forbidden"))
        min_pg = rule.value.get("min_pg")
        if forbidden or (min_pg is not None and ctx.major < int(min_pg)):
            title = (
                f"{ctx.profile.title} does not read from a standby"
                if forbidden
                else f"{ctx.profile.title} reads from a standby only on PostgreSQL {min_pg}+"
            )
            out.append(
                finding(
                    ctx,
                    "CDC029",
                    "fail",
                    ctx.profile.name,
                    title,
                    "--dsn is a standby, and the consumer's documentation rules that out "
                    f"({rule.source}).{' ' + rule.note if rule.note else ''}",
                    "Point the consumer at the primary (the writer endpoint).",
                )
            )
    if not feedback:
        out.append(
            finding(
                ctx,
                "CDC029",
                "fail",
                "hot_standby_feedback",
                "hot_standby_feedback is off on a standby that would decode",
                "The PostgreSQL documentation says hot_standby_feedback should be on for a "
                "logical slot on a standby: without it vacuum on the primary may remove catalog "
                "rows the slot needs, and the slot is then invalidated (CDC024).",
                "Set hot_standby_feedback = on on the standby. It makes the standby's oldest "
                "query hold back vacuum on the primary.",
                fix_sql=("ALTER SYSTEM SET hot_standby_feedback = 'on';",),
                fix_kind="online",
            )
        )
    if slot_name is None:
        out.append(
            finding(
                ctx,
                "CDC029",
                "warn",
                "primary_slot_name",
                "the standby has no physical slot on the primary (primary_slot_name is empty)",
                "The PostgreSQL documentation highly recommends a physical slot between the "
                "primary and a standby that decodes: without it hot_standby_feedback only works "
                "while the connection is alive, and a restart of either node may let the primary "
                "remove catalog rows the logical slot needs.",
                "Create a physical slot on the primary (SELECT "
                "pg_create_physical_replication_slot('standby1')) and set primary_slot_name on "
                "the standby.",
            )
        )
    if not out:
        out.append(
            finding(
                ctx,
                "CDC029",
                "info",
                "standby",
                "decoding from a standby: PostgreSQL 16+, hot_standby_feedback on, physical "
                "slot set",
                "Creating a logical slot on a standby needs the running-transactions record "
                "from the primary, and slot progress needs WAL: on an idle primary both may "
                "wait. Call pg_log_standby_snapshot() on the primary to speed up slot creation, "
                "and keep a heartbeat writing on the primary.",
            )
        )
    return out


def run(ctx: Context) -> list[Finding]:
    slots = _gather_slots(ctx)
    wal = _gather_wal(ctx)
    ctx.facts["runtime_slots"] = slots
    ctx.facts["runtime_wal"] = wal
    out: list[Finding] = []
    out += _cdc014(ctx, slots)
    out += _cdc024(ctx, slots)
    out += _cdc025(ctx, slots)
    out += _cdc026(ctx, slots)
    out += _cdc027(ctx, wal)
    out += _cdc029(ctx)
    return out
