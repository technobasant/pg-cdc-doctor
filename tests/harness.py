"""Docker-backed scenario harness, shared by pytest and scripts/matrix.py.

A scenario is tests/scenarios/NAME/setup.sql plus expect.json. Setup runs as superuser through
psql inside the container, never through the tool. The tool is then run as a subprocess against
the scenario's own fresh database and its JSON output is compared with the expectations.

A scenario with "pair": true gets a fresh primary and a streaming physical standby of its own on a
private docker network (the standby is taken with pg_basebackup -R, like a real one). The standby
runs with slot synchronization configured when the server is 17 or newer. An optional
standby.sql in the scenario directory runs on the standby after wait_synced; use it to break the
standby's configuration once its slots have synced.

expect.json keys (all optional except must):
  description     one line
  must            ["CDC030:public.no_pk", "CDC004"]  findings that must be present
                  (ID or ID:subject)
  must_not        findings that must be absent
  severity        {"CDC002": "warn"}  severity the matching finding must have
  max_fail/max_warn  upper bounds on the counts
  exit_code       expected process exit code
  min_version     first PostgreSQL major the scenario applies to
  max_version     last PostgreSQL major the scenario applies to
  args            extra arguments for `pg-cdc-doctor check`; "{dir}" is replaced by the scenario
                  directory (connector files live there) and "{standby_dsn}" by a DSN of the standby
  pair            true: run against a primary plus a standby (see above)
  connect         true: a Kafka Connect scenario; this harness skips it, harness_connect.py runs it
  standby_args    pair only: standby settings written to its postgresql.auto.conf as "name=value";
                  "-name" removes one. Defaults on 17+: sync_replication_slots=on,
                  hot_standby_feedback=on, primary_slot_name=pgcdc_standby, primary_conninfo with
                  dbname=postgres
  wait_synced     pair only: slot names that must be synced on the standby before the tool runs
  forbid_output   strings that must appear nowhere in the tool's output (JSON and text format);
                  used to prove that secrets from a connector file are never printed
  server_args     extra postgres -c settings; scenarios with the same settings share a container.
                  "-name" drops a base setting (base: wal_level=logical,
                  max_prepared_transactions=5, max_slot_wal_keep_size=5GB)
  run_as          role the tool connects as (password "pw"); created by setup.sql
  roles           roles setup.sql creates, dropped at teardown (roles are cluster-wide)
  background      sessions kept open while the tool runs: recvlogical, receivewal, session
                  (session: "sql", "open_xact", "assign_xid": false for BEGIN; SELECT 1 without a
                  transaction ID, "user" to connect as a role from setup.sql, "hold_seconds")
  consequence     statements run as superuser after the tool: {"sql", "error_contains" | "ok",
                  optional "max_seconds"};
                  {"sleep": seconds}; {"query": "SELECT ...", "contains": "text"} checks the first
                  column of the first row on the primary
  title_contains/detail_contains/fix_contains  {"CDC001": "text" | ["a", "b"]}
                  substring(s) required in a finding with that ID
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_DIR = ROOT / "tests" / "scenarios"
SUPER_PW = "pgcdc-test"
ROLE_PW = "pw"
BASE_SETTINGS = {
    "wal_level": "logical",
    "max_prepared_transactions": "5",
    "max_slot_wal_keep_size": "5GB",
}
DEFAULT_VERSIONS = "13 14 15 16 17 18 19"


def versions() -> list[str]:
    return os.environ.get("PG_VERSIONS", DEFAULT_VERSIONS).split()


def docker_available() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@dataclass
class Scenario:
    name: str
    setup: str
    expect: dict[str, Any]
    dir: Path | None = None
    standby_setup: str = ""

    @property
    def min_version(self) -> int:
        return int(self.expect.get("min_version", 13))

    @property
    def max_version(self) -> int:
        return int(self.expect.get("max_version", 99))

    @property
    def pair(self) -> bool:
        return bool(self.expect.get("pair", False))

    def applies_to(self, version: str) -> bool:
        return self.min_version <= int(version) <= self.max_version

    @property
    def settings(self) -> dict[str, str]:
        merged = dict(BASE_SETTINGS)
        for item in self.expect.get("server_args", []):
            if item.startswith("-"):  # "-name" drops a base setting so ALTER SYSTEM can set it
                merged.pop(item[1:], None)
                continue
            key, _, value = item.partition("=")
            merged[key] = value
        return merged

    @property
    def group_key(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(self.settings.items()))


def load_scenarios(connect: bool = False) -> list[Scenario]:
    """The scenarios of this harness; with connect=True only the Kafka Connect ones
    ("connect": true in expect.json, run by harness_connect.py), otherwise all but those."""
    out = []
    for d in sorted(p for p in SCENARIOS_DIR.iterdir() if p.is_dir()):
        standby_sql = d / "standby.sql"
        expect = json.loads((d / "expect.json").read_text())
        if bool(expect.get("connect")) != connect:
            continue
        out.append(
            Scenario(
                name=d.name,
                setup=(d / "setup.sql").read_text(),
                expect=expect,
                dir=d,
                standby_setup=standby_sql.read_text() if standby_sql.exists() else "",
            )
        )
    return out


class Container:
    def __init__(self, version: str, settings: dict[str, str], network: str | None = None):
        self.version = version
        self.settings = settings
        self.network = network
        self.name = f"pgcdc-{os.getpid()}-{version}-{uuid.uuid4().hex[:6]}"
        self.port = 0

    def _run_container(self, *image_args: str, entrypoint: str | None = None) -> None:
        cmd = ["docker", "run", "-d", "--rm", "--name", self.name, "-p", "127.0.0.1::5432"]
        if self.network:
            cmd += ["--network", self.network]
        if entrypoint:
            cmd += ["--entrypoint", entrypoint]
        else:
            cmd += ["-e", f"POSTGRES_PASSWORD={SUPER_PW}"]
        cmd += [f"postgres:{self.version}", *image_args]
        subprocess.run(cmd, check=True, capture_output=True)
        out = subprocess.run(
            ["docker", "port", self.name, "5432/tcp"], check=True, capture_output=True, text=True
        ).stdout.split()[0]
        self.port = int(out.rsplit(":", 1)[1])

    def start(self) -> None:
        args: list[str] = []
        for k, v in self.settings.items():
            args += ["-c", f"{k}={v}"]
        self._run_container(*args)
        self._wait_ready()

    def _wait_ready(self) -> None:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                self.connect("postgres").close()
                return
            except psycopg.OperationalError:
                time.sleep(0.5)
        raise RuntimeError(f"postgres:{self.version} did not become ready")

    def stop(self) -> None:
        subprocess.run(["docker", "stop", "-t", "1", self.name], capture_output=True)

    def connect(self, dbname: str, user: str = "postgres", password: str = SUPER_PW,
                autocommit: bool = True) -> psycopg.Connection[Any]:  # fmt: skip
        return psycopg.connect(
            host="127.0.0.1", port=self.port, dbname=dbname, user=user, password=password,
            autocommit=autocommit, connect_timeout=5,
        )  # fmt: skip

    def psql(self, dbname: str, sql: str) -> None:
        r = subprocess.run(
            ["docker", "exec", "-i", self.name, "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
             "-U", "postgres", "-d", dbname],
            input=sql, capture_output=True, text=True,
        )  # fmt: skip
        if r.returncode != 0:
            raise RuntimeError(f"setup.sql failed: {r.stderr.strip()[:600]}")

    def exec_detached(self, *args: str) -> None:
        subprocess.run(["docker", "exec", "-d", self.name, *args], check=True, capture_output=True)

    def scalar(self, dbname: str, sql: str, params: Any = None) -> Any:
        with self.connect(dbname) as conn:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None


STANDBY_SLOT = "pgcdc_standby"
# Settings the standby must not have lower than the primary (it refuses to start otherwise).
STANDBY_MIRRORED = (
    "wal_level",
    "max_prepared_transactions",
    "max_connections",
    "max_wal_senders",
    "max_worker_processes",
    "max_locks_per_transaction",
)


class Standby(Container):
    """A hot standby taken with pg_basebackup -R from `primary_host` on the same docker network.

    The image's own entrypoint would run initdb, so the container idles and postgres is started by
    hand. Settings that can change at reload live in postgresql.auto.conf, where ALTER SYSTEM (as
    used by a scenario's standby.sql) overrides them; a command-line -c would win over it.
    """

    def __init__(self, version: str, settings: dict[str, str], network: str, primary_host: str,
                 auto_conf: dict[str, str | None]):  # fmt: skip
        super().__init__(version, settings, network)
        self.primary_host = primary_host
        self.auto_conf = auto_conf

    def _sh(self, script: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "exec", "-i", "-u", "postgres", self.name, "bash", "-c", script],
            input=stdin, capture_output=True, text=True,
        )  # fmt: skip

    def start(self) -> None:
        self._run_container("infinity", entrypoint="sleep")
        r = self._sh(
            f"PGPASSWORD={SUPER_PW} pg_basebackup -D $PGDATA -R -C -S {STANDBY_SLOT} -X stream"
            f" -d 'host={self.primary_host} user=postgres dbname=postgres'"
            " && chmod 700 $PGDATA"  # the image creates PGDATA as 1777; postgres refuses that
        )
        if r.returncode != 0:
            raise RuntimeError(f"pg_basebackup failed: {r.stderr.strip()[:400]}")
        keys = "|".join(self.auto_conf)
        lines = "".join(
            "{} = '{}'\n".format(k, v.replace("'", "''"))
            for k, v in self.auto_conf.items()
            if v is not None
        )
        r = self._sh(
            f'grep -Ev "^({keys}) *=" $PGDATA/postgresql.auto.conf > /tmp/auto.conf;'
            " cat /tmp/auto.conf > $PGDATA/postgresql.auto.conf;"
            " cat >> $PGDATA/postgresql.auto.conf",
            stdin=lines,
        )
        if r.returncode != 0:
            raise RuntimeError(f"cannot write postgresql.auto.conf: {r.stderr.strip()[:300]}")
        flags = " ".join(f"-c {k}={v}" for k, v in self.settings.items())
        subprocess.run(
            ["docker", "exec", "-d", "-u", "postgres", self.name, "bash", "-c",
             f"exec postgres -D $PGDATA -c hot_standby=on {flags} > /tmp/standby.log 2>&1"],
            check=True, capture_output=True,
        )  # fmt: skip
        try:
            self._wait_ready()
        except RuntimeError:
            tail = subprocess.run(
                ["docker", "exec", self.name, "tail", "-n", "8", "/tmp/standby.log"],
                capture_output=True, text=True,
            ).stdout  # fmt: skip
            raise RuntimeError(f"standby did not become ready: {tail.strip()[-500:]}") from None


class Pair:
    """A primary and a streaming standby, one pair per scenario."""

    def __init__(self, version: str, settings: dict[str, str], standby_args: list[str]):
        self.version = version
        self.network = f"pgcdc-net-{os.getpid()}-{version}-{uuid.uuid4().hex[:6]}"
        self.primary = Container(version, settings, network=self.network)
        auto: dict[str, str | None] = {
            "primary_slot_name": STANDBY_SLOT,
            "primary_conninfo": (
                f"host={self.primary.name} port=5432 user=postgres password={SUPER_PW}"
                " dbname=postgres"
            ),
        }
        if int(version) >= 17:
            auto["sync_replication_slots"] = "on"
            auto["hot_standby_feedback"] = "on"
        for item in standby_args:
            if item.startswith("-"):
                auto[item[1:]] = None
            else:
                key, _, value = item.partition("=")
                auto[key] = value
        mirrored = {k: v for k, v in settings.items() if k in STANDBY_MIRRORED}
        self.standby = Standby(version, mirrored, self.network, self.primary.name, auto)

    def start(self) -> None:
        subprocess.run(["docker", "network", "create", self.network], check=True,
                       capture_output=True)  # fmt: skip
        self.primary.start()
        # Replication connections need their own pg_hba line; the image only trusts localhost.
        # PostgreSQL 13 stores md5 password hashes, which scram-sha-256 cannot check.
        method = "md5" if int(self.version) < 14 else "scram-sha-256"
        subprocess.run(
            ["docker", "exec", self.primary.name, "bash", "-c",
             f'echo "host replication all all {method}" >> $PGDATA/pg_hba.conf'],
            check=True, capture_output=True,
        )  # fmt: skip
        self.primary.scalar("postgres", "SELECT pg_reload_conf()")
        self.standby.start()
        _wait(
            lambda: (
                self.primary.scalar(
                    "postgres", "SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'"
                )
                >= 1
            ),
            30,
            "the standby to stream from the primary",
        )

    def stop(self) -> None:
        self.standby.stop()
        self.primary.stop()
        for _ in range(20):
            r = subprocess.run(["docker", "network", "rm", self.network], capture_output=True)
            if r.returncode == 0:
                return
            time.sleep(0.5)


def _wait(cond, seconds: float, what: str) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.3)
    raise RuntimeError(f"timed out waiting for {what}")


def _start_background(c: Container, db: str, specs: list[dict[str, Any]], held: list[Any]) -> None:
    for spec in specs:
        kind = spec["type"]
        if kind == "recvlogical":
            slot, pub = spec["slot"], spec["publication"]
            c.exec_detached(
                "pg_recvlogical", "-d", db, "-U", "postgres", "-S", slot, "--start", "-n",
                "-o", "proto_version=1", "-o", f"publication_names={pub}", "-f", "/dev/null",
            )  # fmt: skip
            _wait(
                lambda s=slot: c.scalar(
                    db, "SELECT active FROM pg_replication_slots WHERE slot_name = %s", (s,)
                ),
                20,
                f"slot {slot} to become active",
            )
        elif kind == "receivewal":
            c.exec_detached(
                "bash", "-c",
                "mkdir -p /tmp/rw && exec pg_receivewal -D /tmp/rw -U postgres --no-password -n",
            )  # fmt: skip
            _wait(
                lambda: c.scalar(db, "SELECT count(*) FROM pg_stat_replication") >= 1,
                20,
                "a walsender row in pg_stat_replication",
            )
        elif kind == "session":
            as_user = spec.get("user")
            conn = c.connect(
                db,
                user=as_user or "postgres",
                password=ROLE_PW if as_user else SUPER_PW,
                autocommit=not spec.get("open_xact", False),
            )
            held.append(conn)
            if spec.get("sql"):
                conn.execute(spec["sql"])
            if spec.get("open_xact"):
                # BEGIN; SELECT 1 holds a transaction open without a transaction ID; asking for
                # the ID (the default) is what makes slot creation wait for it.
                conn.execute(
                    "SELECT txid_current()" if spec.get("assign_xid", True) else "SELECT 1"
                )
            time.sleep(float(spec.get("hold_seconds", 0)))
        else:
            raise RuntimeError(f"unknown background type {kind}")


def _teardown(c: Container, db: str, held: list[Any], roles: list[str]) -> None:
    for conn in held:
        with contextlib.suppress(Exception):
            conn.close()
    with c.connect("postgres") as admin:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE pid <> pg_backend_pid() AND (datname = %s OR backend_type = 'walsender')",
            (db,),
        )
        _wait(
            lambda: (
                admin.execute("SELECT count(*) FROM pg_replication_slots WHERE active").fetchone()[
                    0
                ]
                == 0
            ),
            15,
            "slots to become inactive",
        )
        for (slot,) in admin.execute("SELECT slot_name FROM pg_replication_slots").fetchall():
            admin.execute("SELECT pg_drop_replication_slot(%s)", (slot,))
    with c.connect(db) as conn:
        for (gid,) in conn.execute(
            "SELECT gid FROM pg_prepared_xacts WHERE database = %s", (db,)
        ).fetchall():
            conn.execute(f"ROLLBACK PREPARED '{gid}'")
    with c.connect("postgres") as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        for role in roles:
            admin.execute(f'DROP ROLE IF EXISTS "{role}"')


def _key_matches(entry: str, f: dict[str, Any]) -> bool:
    cid, _, subject = entry.partition(":")
    return f["id"] == cid and (not subject or f["subject"] == subject)


def evaluate(
    sc: Scenario, exit_code: int, report: dict[str, Any] | None, consequences: list[dict[str, Any]]
) -> list[str]:
    exp = sc.expect
    problems: list[str] = []
    if report is None:
        return [f"tool produced no JSON report (exit code {exit_code})"]
    findings = [f for f in report["findings"] if f["severity"] != "ok"]
    for entry in exp.get("must", []):
        hits = [f for f in findings if _key_matches(entry, f)]
        if not hits:
            problems.append(f"missing expected finding {entry}")
            continue
        want = {k: v for k, v in exp.get("severity", {}).items() if k == entry}
        for k, sev in want.items():
            if not any(f["severity"] == sev for f in hits):
                problems.append(
                    f"{k}: expected severity {sev}, got {[f['severity'] for f in hits]}"
                )
    for entry in exp.get("must_not", []):
        hits = [f for f in findings if _key_matches(entry, f)]
        if hits:
            problems.append(
                f"unexpected finding {entry} ({hits[0]['severity']}: {hits[0]['title']})"
            )
    summary = report["summary"]
    for key in ("fail", "warn"):
        if f"max_{key}" in exp and summary[key] > exp[f"max_{key}"]:
            bad = [f"{f['id']}:{f['subject']}" for f in findings if f["severity"] == key]
            problems.append(f"{summary[key]} {key} finding(s), at most {exp[f'max_{key}']}: {bad}")
    if "exit_code" in exp and exit_code != exp["exit_code"]:
        problems.append(f"exit code {exit_code}, expected {exp['exit_code']}")
    for field_name in ("title", "detail", "fix"):
        for cid, texts in exp.get(f"{field_name}_contains", {}).items():
            for text in [texts] if isinstance(texts, str) else texts:
                if not any(f["id"] == cid and text in f[field_name] for f in report["findings"]):
                    problems.append(f"no {cid} finding with {field_name} containing {text!r}")
    for c in consequences:
        if c["problem"]:
            problems.append(c["problem"])
    return problems


def run_tool(
    c: Container, db: str, user: str, password: str, args: list[str], fmt: str = "json"
) -> tuple[int, Any, str, str]:
    """(exit code, parsed JSON or None, stderr, stdout)."""
    env = dict(os.environ)
    env.update(PGHOST="127.0.0.1", PGPORT=str(c.port), PGUSER=user, PGPASSWORD=password,
               PGDATABASE=db)  # fmt: skip
    r = subprocess.run(
        [sys.executable, "-m", "pg_cdc_doctor", "check", "--format", fmt, *args],
        capture_output=True, text=True, env=env, timeout=120,
    )  # fmt: skip
    try:
        report = json.loads(r.stdout) if fmt == "json" else None
    except json.JSONDecodeError:
        report = None
    return r.returncode, report, r.stderr, r.stdout


def run_consequences(c: Container, db: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    with c.connect(db) as conn:
        for item in items:
            if "sleep" in item:
                time.sleep(float(item["sleep"]))
                continue
            if "query" in item:
                value = conn.execute(item["query"]).fetchone()
                text = "" if not value or value[0] is None else str(value[0])
                problem = ""
                if item["contains"] not in text:
                    problem = (
                        f"query {item['query']!r} returned {text!r}, expected {item['contains']!r}"
                    )
                out.append({"sql": item["query"], "error": None, "problem": problem, "value": text})
                continue
            error = None
            started = time.time()
            try:
                conn.execute(item["sql"])
            except psycopg.Error as exc:
                error = str(exc).strip()
            elapsed = time.time() - started
            problem = ""
            if "max_seconds" in item and elapsed > item["max_seconds"]:
                problem = f"{item['sql']} took {elapsed:.1f} s, more than {item['max_seconds']} s"
            if "error_contains" in item:
                if error is None:
                    problem = f"consequence did not fail: {item['sql']}"
                elif item["error_contains"] not in error:
                    problem = f"consequence error {error!r} lacks {item['error_contains']!r}"
            elif error is not None:
                problem = f"consequence should have succeeded: {item['sql']} -> {error}"
            out.append(
                {
                    "sql": item["sql"],
                    "error": error,
                    "problem": problem,
                    "seconds": round(elapsed, 2),
                }
            )
    return out


def _substitute(args: list[str], sc: Scenario, standby: Standby | None) -> list[str]:
    mapping = {"{dir}": str(sc.dir)}
    if standby is not None:
        mapping["{standby_dsn}"] = (
            f"host=127.0.0.1 port={standby.port} dbname=postgres user=postgres password={SUPER_PW}"
        )
    out = []
    for arg in args:
        for key, value in mapping.items():
            arg = arg.replace(key, value)
        out.append(arg)
    return out


@contextlib.contextmanager
def _nudging(c: Container):
    """Log a running-xacts record on the primary every second (PostgreSQL 16+). A slot is created
    or synchronized on a standby only after it replays one, and an idle primary logs one only
    every 15 seconds."""
    stop = threading.Event()

    def nudge() -> None:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                c.scalar("postgres", "SELECT pg_log_standby_snapshot()")
            stop.wait(1)

    t = threading.Thread(target=nudge, daemon=True)
    if int(c.version) >= 16:
        t.start()
    try:
        yield
    finally:
        stop.set()


def _wait_synced(c: Container, standby: Standby, slots: list[str]) -> None:
    with _nudging(c):
        for slot in slots:
            _wait(
                lambda s=slot: standby.scalar(
                    "postgres",
                    "SELECT count(*) FROM pg_replication_slots"
                    " WHERE slot_name = %s AND synced AND NOT temporary",
                    (s,),
                ),
                90,
                f"slot {slot} to be synced to the standby",
            )


def _run_standby_setup(c: Container, standby: Standby, sql: str) -> None:
    """standby.sql, with {primary_host} and {super_pw} filled in."""
    sql = sql.replace("{primary_host}", c.name).replace("{super_pw}", SUPER_PW)
    with _nudging(c):
        standby.psql("postgres", sql)


def _leaks(sc: Scenario, outputs: list[tuple[str, str]]) -> list[str]:
    return [
        f"{label} contains forbidden text {needle!r}"
        for needle in sc.expect.get("forbid_output", [])
        for label, text in outputs
        if needle in text
    ]


def run_scenario(c: Container, sc: Scenario, standby: Standby | None = None) -> dict[str, Any]:
    """Run one scenario on `c`. With `standby`, the container is that scenario's own primary and
    the caller stops the pair; without it the shared container is cleaned up here."""
    db = "sc_" + sc.name
    exp = sc.expect
    held: list[Any] = []
    started = time.time()
    result: dict[str, Any] = {"status": "error", "problems": [], "counts": None, "findings": []}
    with c.connect("postgres") as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{db}"')
    try:
        c.psql(db, sc.setup)
        _start_background(c, db, exp.get("background", []), held)
        if standby is not None:
            _wait_synced(c, standby, exp.get("wait_synced", []))
            if sc.standby_setup:
                _run_standby_setup(c, standby, sc.standby_setup)
        user = exp.get("run_as", "postgres")
        password = ROLE_PW if "run_as" in exp else SUPER_PW
        args = _substitute(exp.get("args", []), sc, standby)
        code, report, stderr, stdout = run_tool(c, db, user, password, args)
        consequences = run_consequences(c, db, exp.get("consequence", []))
        problems = evaluate(sc, code, report, consequences)
        if report is None:
            problems.append(f"stderr: {stderr.strip()[:300]}")
        if exp.get("forbid_output"):
            _, _, text_err, text_out = run_tool(c, db, user, password, args, fmt="text")
            problems += _leaks(
                sc,
                [("json stdout", stdout), ("json stderr", stderr),
                 ("text stdout", text_out), ("text stderr", text_err)],
            )  # fmt: skip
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
        )
    except Exception as exc:  # setup or harness failure is reported, not hidden
        result["problems"] = [f"{type(exc).__name__}: {exc}"]
    finally:
        try:
            if standby is None:
                _teardown(c, db, held, exp.get("roles", []))
            else:
                for conn in held:
                    with contextlib.suppress(Exception):
                        conn.close()
        except Exception as exc:
            result["problems"].append(f"teardown: {exc}")
            result["status"] = "error"
    result["seconds"] = round(time.time() - started, 1)
    return result


def run_version(version: str, scenarios: list[Scenario], log=None) -> dict[str, Any]:
    results: dict[str, Any] = {}
    groups: dict[Any, list[Scenario]] = defaultdict(list)
    pairs: list[Scenario] = []
    for sc in scenarios:
        if not sc.applies_to(version):
            results[sc.name] = {"status": "n/a", "counts": None, "problems": []}
        elif sc.pair:
            pairs.append(sc)
        else:
            groups[sc.group_key].append(sc)
    pg_version = None
    short = None
    for key, group in groups.items():
        c = Container(version, dict(key))
        c.start()
        try:
            if pg_version is None:
                pg_version = c.scalar("postgres", "SELECT version()")
                short = c.scalar("postgres", "SHOW server_version")
            for sc in group:
                results[sc.name] = run_scenario(c, sc)
                if log:
                    log(f"PG{version} {sc.name}: {results[sc.name]['status']}")
        finally:
            c.stop()
    for sc in pairs:
        pair = Pair(version, sc.settings, sc.expect.get("standby_args", []))
        try:
            pair.start()
            if pg_version is None:
                pg_version = pair.primary.scalar("postgres", "SELECT version()")
                short = pair.primary.scalar("postgres", "SHOW server_version")
            results[sc.name] = run_scenario(pair.primary, sc, pair.standby)
        except Exception as exc:  # a pair that does not come up is an error, not a pass
            results[sc.name] = {
                "status": "error",
                "counts": None,
                "problems": [f"pair setup: {type(exc).__name__}: {exc}"],
            }
        finally:
            pair.stop()
        if log:
            log(f"PG{version} {sc.name}: {results[sc.name]['status']}")
    return {"pg_version": pg_version, "server_version": short, "results": results}


def run_matrix(
    vers: list[str], scenarios: list[Scenario] | None = None, log=None
) -> dict[str, Any]:
    scenarios = scenarios or load_scenarios()
    lock = threading.Lock()

    def _log(msg: str) -> None:
        if log:
            with lock:
                log(msg)

    with ThreadPoolExecutor(max_workers=len(vers)) as pool:
        futures = {v: pool.submit(run_version, v, scenarios, _log) for v in vers}
        return {v: f.result() for v, f in futures.items()}


def short_name(entry: str) -> str:
    return re.sub(r"\s+", " ", entry)
