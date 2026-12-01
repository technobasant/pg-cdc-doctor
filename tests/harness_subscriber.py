"""Docker harness for the subscriber-side checks (CDC070-079, workstream WS5).

A native scenario needs a publisher, a subscriber and a CREATE SUBSCRIPTION between them, which the
shared harness (harness.py, one server per scenario) does not model. It lives here and reuses the
shared pieces: Container, Pair, run_tool, run_consequences and evaluate.

A native scenario is an ordinary directory under tests/scenarios with
  setup.sql        runs on the PUBLISHER in database sc_NAME (tables, publication)
  subscriber.sql   runs on the SUBSCRIBER in database sc_NAME; {pub_host}, {super_pw} and {db} are
                   filled in (CREATE SUBSCRIPTION ... CONNECTION 'host={pub_host} dbname={db} ...')
  expect.json      the shared keys (must, must_not, severity, max_fail, max_warn, exit_code,
                   title_contains, detail_contains, fix_contains, args, consequence) plus
                   "min_version": 99, which keeps the scenario out of the shared harness (it shows
                   as n/a there), and a "native" object:
    versions        PostgreSQL majors to run on (default 13 16 17 19)
    min_version / max_version   narrow that list
    publisher_standby   true: the publisher is a primary with a streaming standby (harness.Pair)
    subscriber_args / publisher_args   postgres "-c name=value" settings; scenarios with the same
                   settings share their servers
    wait_ready      default true: wait until every pg_subscription_rel row is 'r'
    steps           run after the wait, in order, each {"on": "publisher"|"subscriber", ...} with
                   "sql" (optional error_contains, ok), "sleep" seconds, "query"+"contains",
                   "log": "publisher"|"subscriber" + "contains" or "contains_any" (a list; the
                   container's log), or
                   "wait": a query that must return a true first column (optional "seconds")
    must_ok         IDs that must appear with severity ok
    apply_fix       {"CDC073": "subscriber"}: run the fix_sql of those findings on that server, one
                   statement at a time in autocommit, then run the tool again
    fix_wait        seconds to wait after applying a fix (default 3)
    after_fix       expectations (must, must_not, must_ok, consequence...) for the second run
  args may contain {target_dsn} and {dir}; the tool always gets --consumer native and --target-dsn.

Run by hand:  python tests/harness_subscriber.py --versions 17 19 --only cdc078
Run by pytest: tests/test_native_pg.py (marked pg). No CI job runs it yet.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import harness
from harness import SUPER_PW, Container, Pair, Scenario

NATIVE_VERSIONS = (13, 16, 17, 19)


def native_scenarios() -> list[Scenario]:
    return [s for s in harness.load_scenarios() if "native" in s.expect]


def _native(sc: Scenario) -> dict[str, Any]:
    return sc.expect["native"]


def applies(sc: Scenario, version: str) -> bool:
    n = _native(sc)
    v = int(version)
    return v in n.get("versions", NATIVE_VERSIONS) and n.get("min_version", 13) <= v <= n.get(
        "max_version", 99
    )


def _settings(items: list[str]) -> dict[str, str]:
    merged = dict(harness.BASE_SETTINGS)
    for item in items:
        key, _, value = item.partition("=")
        merged[key] = value
    return merged


def _group_key(sc: Scenario) -> tuple[Any, ...]:
    n = _native(sc)
    return (
        tuple(sorted(_settings(n.get("publisher_args", [])).items())),
        tuple(sorted(_settings(n.get("subscriber_args", [])).items())),
        bool(n.get("publisher_standby", False)),
    )


class Topology:
    """A publisher (alone or with a standby) and a subscriber on one docker network."""

    def __init__(self, version: str, key: tuple[Any, ...]):
        pub_settings, sub_settings, standby = dict(key[0]), dict(key[1]), key[2]
        self.version = version
        self.pair: Pair | None = None
        if standby:
            self.pair = Pair(version, pub_settings, [])
            self.network = self.pair.network
            self.publisher = self.pair.primary
        else:
            self.network = f"pgcdc-nat-{uuid.uuid4().hex[:8]}"
            self.publisher = Container(version, pub_settings, network=self.network)
        self.subscriber = Container(version, sub_settings, network=self.network)

    def start(self) -> None:
        if self.pair is not None:
            self.pair.start()
        else:
            subprocess.run(
                ["docker", "network", "create", self.network], check=True, capture_output=True
            )
            self.publisher.start()
        self.subscriber.start()

    def stop(self) -> None:
        self.subscriber.stop()
        if self.pair is not None:
            self.pair.stop()
            return
        self.publisher.stop()
        for _ in range(20):
            if (
                subprocess.run(
                    ["docker", "network", "rm", self.network], capture_output=True
                ).returncode
                == 0
            ):
                return
            time.sleep(0.5)

    def dsn(self, db: str) -> str:
        return (
            f"host=127.0.0.1 port={self.subscriber.port} dbname={db} user=postgres"
            f" password={SUPER_PW}"
        )

    def server(self, which: str) -> Container:
        return self.subscriber if which == "subscriber" else self.publisher


def _log_of(c: Container) -> str:
    r = subprocess.run(["docker", "logs", c.name], capture_output=True, text=True)
    return r.stdout + r.stderr


def _run_steps(top: Topology, db: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Steps and consequences: SQL and queries go through the shared run_consequences."""
    out: list[dict[str, Any]] = []
    for item in items:
        c = top.server(item.get("on", "publisher"))
        if "wait" in item:
            seconds = float(item.get("seconds", 60))
            deadline = time.time() + seconds
            ok = False
            while time.time() < deadline and not ok:
                ok = bool(c.scalar(db, item["wait"]))
                if not ok:
                    time.sleep(0.5)
            out.append({"sql": item["wait"], "problem": "" if ok else f"timed out: {item['wait']}"})
        elif "log" in item:
            text = _log_of(top.server(item["log"]))
            # "contains_any" is for a message that was reworded between versions
            needles = item.get("contains_any") or [item["contains"]]
            line = next((x for x in text.splitlines() if any(n in x for n in needles)), "")
            problem = ""
            if not line:
                errors = [x.strip() for x in text.splitlines() if "ERROR" in x or "DETAIL" in x]
                problem = (
                    f"log of the {item['log']} lacks {' or '.join(map(repr, needles))}; "
                    "last errors: " + " | ".join(errors[-6:])
                )
            out.append(
                {"sql": f"log of the {item['log']}", "problem": problem, "value": line.strip()}
            )
        else:
            out += harness.run_consequences(c, db, [item])
    return out


def _wait_ready(top: Topology, db: str) -> None:
    sub = top.subscriber
    harness._wait(
        lambda: sub.scalar(
            db,
            "SELECT (SELECT count(*) FROM pg_subscription) > 0 AND NOT EXISTS"
            " (SELECT 1 FROM pg_subscription_rel WHERE srsubstate <> 'r')",
        ),
        120,
        "every subscribed table to be ready",
    )
    harness._wait(
        lambda: top.publisher.scalar(
            db,
            "SELECT coalesce(bool_and(pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)"
            " < 1048576), true) FROM pg_replication_slots WHERE slot_type = 'logical'"
            " AND database = current_database()",
        ),
        60,
        "the subscriber to catch up",
    )


def _substitute(args: list[str], sc: Scenario, top: Topology, db: str) -> list[str]:
    mapping = {"{dir}": str(sc.dir), "{target_dsn}": top.dsn(db)}
    out = []
    for arg in args:
        for key, value in mapping.items():
            arg = arg.replace(key, value)
        out.append(arg)
    return out


def _tool(top: Topology, sc: Scenario, db: str) -> tuple[int, Any, str, str]:
    args = ["--consumer", "native", "--target-dsn", top.dsn(db)]
    args += _substitute(sc.expect.get("args", []), sc, top, db)
    return harness.run_tool(top.publisher, db, "postgres", SUPER_PW, args)


def _must_ok(report: dict[str, Any] | None, ids: list[str]) -> list[str]:
    if report is None:
        return []
    return [
        f"{cid} is not reported as ok"
        for cid in ids
        if not any(f["id"] == cid and f["severity"] == "ok" for f in report["findings"])
    ]


def _apply_fix(top: Topology, db: str, report: dict[str, Any], plan: dict[str, str]) -> list[str]:
    """Run the fix_sql of the findings in `plan` where it says, one statement at a time."""
    problems: list[str] = []
    for f in report["findings"]:
        where = plan.get(f["id"])
        if not where or f["severity"] == "ok" or not f["fix_sql"]:
            continue
        with top.server(where).connect(db) as conn:  # autocommit: no transaction block
            for statement in f["fix_sql"]:
                try:
                    conn.execute(statement)
                except Exception as exc:  # a fix that does not run is a finding of its own
                    problems.append(f"{f['id']} fix failed on the {where}: {exc}".strip())
    return problems


def _cleanup(top: Topology, db: str) -> None:
    sub, pub = top.subscriber, top.publisher
    with contextlib.suppress(Exception), sub.connect(db) as conn:
        for (name,) in conn.execute("SELECT subname FROM pg_subscription").fetchall():
            ident = '"' + name.replace('"', '""') + '"'
            for stmt in (
                f"ALTER SUBSCRIPTION {ident} DISABLE",
                f"ALTER SUBSCRIPTION {ident} SET (slot_name = NONE)",
                f"DROP SUBSCRIPTION {ident}",
            ):
                with contextlib.suppress(Exception):
                    conn.execute(stmt)
    with contextlib.suppress(Exception), sub.connect("postgres") as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    with contextlib.suppress(Exception), pub.connect("postgres") as admin:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE datname = %s OR backend_type = 'walsender' AND pid IN"
            " (SELECT active_pid FROM pg_replication_slots WHERE database = %s)",
            (db, db),
        )
        slots = [
            r[0]
            for r in admin.execute(
                "SELECT slot_name FROM pg_replication_slots WHERE database = %s", (db,)
            ).fetchall()
        ]
        for slot in slots:
            harness._wait(
                lambda s=slot: (
                    not admin.execute(
                        "SELECT active FROM pg_replication_slots WHERE slot_name = %s", (s,)
                    ).fetchone()[0]
                ),
                15,
                f"slot {slot} to become inactive",
            )
            admin.execute("SELECT pg_drop_replication_slot(%s)", (slot,))
        admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')


def run_scenario(top: Topology, sc: Scenario) -> dict[str, Any]:
    db = "sc_" + sc.name
    n = _native(sc)
    started = time.time()
    result: dict[str, Any] = {"status": "error", "problems": [], "counts": None, "findings": []}
    assert sc.dir is not None
    sub_sql = (sc.dir / "subscriber.sql").read_text()
    try:
        for c in (top.publisher, top.subscriber):
            with c.connect("postgres") as admin:
                admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
                admin.execute(f'CREATE DATABASE "{db}"')
        top.publisher.psql(db, sc.setup)
        top.subscriber.psql(
            db, sub_sql.replace("{pub_host}", top.publisher.name)
            .replace("{super_pw}", SUPER_PW).replace("{db}", db),
        )  # fmt: skip
        if n.get("wait_ready", True):
            _wait_ready(top, db)
        steps = _run_steps(top, db, n.get("steps", []))
        code, report, stderr, _stdout = _tool(top, sc, db)
        consequences = steps + _run_steps(top, db, sc.expect.get("consequence", []))
        problems = harness.evaluate(sc, code, report, consequences)
        problems += _must_ok(report, n.get("must_ok", []))
        if report is None:
            problems.append(f"stderr: {stderr.strip()[:400]}")
        after: dict[str, Any] | None = None
        if n.get("apply_fix") and report is not None:
            problems += _apply_fix(top, db, report, n["apply_fix"])
            time.sleep(float(n.get("fix_wait", 3)))
            code2, after, stderr2, _ = _tool(top, sc, db)
            second = Scenario(sc.name, "", n.get("after_fix", {}), sc.dir)
            cons2 = _run_steps(top, db, second.expect.get("consequence", []))
            problems += [
                "after the fix: " + p for p in harness.evaluate(second, code2, after, cons2)
            ]
            problems += [
                "after the fix: " + p for p in _must_ok(after, second.expect.get("must_ok", []))
            ]
            if after is None:
                problems.append(f"after the fix, stderr: {stderr2.strip()[:400]}")
        result.update(
            status="fail" if problems else "pass",
            problems=problems,
            exit_code=code,
            server_version=report["server_version"] if report else None,
            counts=report["summary"] if report else None,
            findings=[
                f"{f['id']}:{f['subject']}={f['severity']}"
                for f in (report["findings"] if report else [])
                if f["severity"] != "ok"
            ],
            consequences=consequences,
            report=report,
            after_fix=after,
        )
    except Exception as exc:  # a setup or harness failure is reported, not hidden
        result["problems"] = [f"{type(exc).__name__}: {exc}"]
    finally:
        _cleanup(top, db)
    result["seconds"] = round(time.time() - started, 1)
    return result


def run_version(version: str, scenarios: list[Scenario], log=None) -> dict[str, Any]:
    results: dict[str, Any] = {}
    groups: dict[Any, list[Scenario]] = defaultdict(list)
    for sc in scenarios:
        if applies(sc, version):
            groups[_group_key(sc)].append(sc)
        else:
            results[sc.name] = {"status": "n/a", "counts": None, "problems": []}
    for key, group in groups.items():
        top = Topology(version, key)
        try:
            top.start()
            for sc in group:
                results[sc.name] = run_scenario(top, sc)
                if log:
                    log(f"PG{version} {sc.name}: {results[sc.name]['status']}")
        except Exception as exc:  # servers that do not come up are an error, not a pass
            for sc in group:
                results.setdefault(
                    sc.name,
                    {
                        "status": "error",
                        "counts": None,
                        "problems": [f"topology: {type(exc).__name__}: {exc}"],
                    },
                )
        finally:
            top.stop()
    return {"results": results}


def run_matrix(vers: list[str], scenarios: list[Scenario] | None = None, log=None) -> dict:
    scenarios = scenarios if scenarios is not None else native_scenarios()
    with ThreadPoolExecutor(max_workers=max(1, len(vers))) as pool:
        futures = {v: pool.submit(run_version, v, scenarios, log) for v in vers}
        return {v: f.result() for v, f in futures.items()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--versions", nargs="*", default=[str(v) for v in NATIVE_VERSIONS])
    ap.add_argument("--only", default="", help="run scenarios whose name contains this")
    ap.add_argument("--json", type=Path, help="write the full results here")
    args = ap.parse_args()
    if not harness.docker_available():
        print("docker is not available", file=sys.stderr)
        return 2
    chosen = [s for s in native_scenarios() if args.only in s.name]
    matrix = run_matrix(args.versions, chosen, log=print)
    bad = 0
    for v, res in matrix.items():
        for name, r in sorted(res["results"].items()):
            if r["status"] in ("fail", "error"):
                bad += 1
                print(f"PG{v} {name}: {r['status'].upper()}")
                for p in r["problems"]:
                    print(f"    {p}")
    if args.json:
        args.json.write_text(json.dumps(matrix, indent=1, default=str))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
