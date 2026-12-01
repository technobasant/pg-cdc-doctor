"""Measure what CDC050 claims: before PostgreSQL 17 a logical slot is not on a promoted standby.

CDC050's catalog entry says the PostgreSQL 13 to 16 documentation has no sentence that logical
slots stay behind, so the rule needs a measurement. For each version this script starts a primary
with a streaming standby (the harness Pair), creates a logical slot on the primary, promotes the
standby and reports what the promoted server has. A control on PostgreSQL 17 repeats the steps
with a failover slot, which the standby does carry.

Run by hand (Docker needed, about a minute per version):

    uv run python tests/measure_cdc050.py                    # 13 14 15 16 and the 17 control
    uv run python tests/measure_cdc050.py --versions 13 16 --out /tmp/cdc050.json

The results of the last run are committed as tests/measure_cdc050_results.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness
from harness import BASE_SETTINGS, Pair

SLOT = "measure_cdc050"
RESULTS = Path(__file__).resolve().parent / "measure_cdc050_results.json"


def _run(c: harness.Container, sql: str) -> None:
    with c.connect("postgres") as conn:
        conn.execute(sql)


def _slots(c: harness.Container) -> list[dict[str, Any]]:
    """The slots of a server. failover and synced exist from 17 only."""
    with c.connect("postgres") as conn:
        cols = "slot_name, slot_type, active, temporary"
        newer = conn.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'pg_replication_slots' AND column_name = 'failover'"
        ).fetchone()[0]
        if newer:
            cols += ", failover, synced"
        cur = conn.execute(f"SELECT {cols} FROM pg_replication_slots ORDER BY slot_name")
        names = [d.name for d in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def measure(version: str, *, failover_slot: bool = False) -> dict[str, Any]:
    pair = Pair(version, dict(BASE_SETTINGS), [])
    out: dict[str, Any] = {"version": version, "failover_slot": failover_slot}
    try:
        pair.start()
        primary, standby = pair.primary, pair.standby
        out["server_version"] = primary.scalar("postgres", "SHOW server_version")
        _run(primary, "CREATE TABLE measure (id int PRIMARY KEY)")
        args = "'test_decoding', false, false, true" if failover_slot else "'test_decoding'"
        _run(primary, f"SELECT pg_create_logical_replication_slot('{SLOT}', {args})")
        _run(primary, "INSERT INTO measure VALUES (1)")

        def replayed() -> bool:
            try:  # the table itself may not have reached a slow standby yet
                return standby.scalar("postgres", "SELECT count(*) FROM measure") == 1
            except psycopg.errors.UndefinedTable:
                return False

        harness._wait(replayed, 120, "the standby to replay the row")
        out["primary_slots_before"] = _slots(primary)
        out["standby_slots_before_promote"] = _slots(standby)
        if failover_slot:
            # The sync worker creates the standby's copy as temporary and persists it only when
            # the primary's slot has caught up with the standby's catalog_xmin. A slot nobody
            # consumes never does, so the loop plays the subscriber: write, consume, log a
            # running-xacts record. A promotion before the copy is persisted drops the slot.
            counter = iter(range(2, 10_000))

            def persisted() -> bool:
                _run(primary, f"INSERT INTO measure VALUES ({next(counter)})")
                _run(
                    primary,
                    f"SELECT count(*) FROM pg_logical_slot_get_changes('{SLOT}', NULL, NULL)",
                )
                _run(primary, "SELECT pg_log_standby_snapshot()")
                return any(
                    s["slot_name"] == SLOT and s["synced"] and not s["temporary"]
                    for s in _slots(standby)
                )

            harness._wait(persisted, 120, "the slot sync to persist the slot")
            out["standby_slots_after_sync"] = _slots(standby)
        started = time.time()
        standby.scalar("postgres", "SELECT pg_promote(true, 60)")
        harness._wait(
            lambda: standby.scalar("postgres", "SELECT NOT pg_is_in_recovery()"),
            60,
            "the promotion",
        )
        out["promote_seconds"] = round(time.time() - started, 1)
        out["promoted_slots"] = _slots(standby)
        out["promoted_has_the_slot"] = any(s["slot_name"] == SLOT for s in out["promoted_slots"])
        try:
            standby.scalar(
                "postgres",
                f"SELECT count(*) FROM pg_logical_slot_peek_changes('{SLOT}', NULL, NULL)",
            )
            out["decode_on_promoted"] = "worked"
        except Exception as exc:
            out["decode_on_promoted"] = str(exc).strip().splitlines()[0]
    finally:
        pair.stop()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--versions", nargs="*", default=["13", "14", "15", "16"])
    ap.add_argument("--control", default="17", help="version for the failover-slot control, or ''")
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args()
    results = []
    for v in args.versions:
        r = measure(v)
        results.append(r)
        print(f"PG{v}: promoted node has the slot: {r['promoted_has_the_slot']}; "
              f"{r['decode_on_promoted']}")  # fmt: skip
    if args.control:
        r = measure(args.control, failover_slot=True)
        results.append(r)
        print(f"PG{args.control} control (failover slot): promoted node has the slot: "
              f"{r['promoted_has_the_slot']}")  # fmt: skip
    if args.out.exists():  # a run of a few versions keeps the others from the last full run
        fresh = {(n["version"], n["failover_slot"]) for n in results}
        kept = [
            r
            for r in json.loads(args.out.read_text())
            if (r["version"], r["failover_slot"]) not in fresh
        ]
        results = sorted(kept + results, key=lambda r: (r["failover_slot"], int(r["version"])))
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    print(f"wrote {args.out}")
    # the claim holds when plain logical slots are gone and the failover-slot control survives
    return 0 if all(r["promoted_has_the_slot"] == r["failover_slot"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
