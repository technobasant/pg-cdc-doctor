"""Kafka Connect scenarios: Debezium on a real Connect worker against a real PostgreSQL server.

Run with `python tests/harness_connect.py [VERSION ...]` (default: harness.versions(); the CI job
"Connect scenarios" runs PG 17 only; CONNECT_SCENARIOS="a b" runs just those scenarios). One stack
per PostgreSQL version, all on a private docker network with random names and ports, removed at
the end:

  postgres:<version>                 the database (wal_level = logical)
  apache/kafka:4.0.0                 one broker in KRaft mode (no ZooKeeper)
  quay.io/debezium/connect:3.7.1.Final   a Connect worker with the PostgreSQL connector

The scenarios are the directories of tests/scenarios with `"connect": true` in expect.json (the
plain harness skips them). A scenario is setup.sql, a connector.json and expect.json, where

  steps   what happens before the tool runs, in order:
    {"register": "connector.json"}              POST it (placeholders {pg_host}, {db}, {password});
                                                waits for RUNNING, or {"until": "FAILED"}
    {"wait": NAME, "state": "RUNNING"}          a connector (STOPPED/PAUSED) or task state
    {"sql": "..."}                              run as superuser in the scenario database
    {"stop": NAME} / {"resume": NAME} / {"delete": NAME}
    {"sleep": SECONDS}
    {"wait_offsets": NAME}                      the connector has committed an offset with an lsn
    {"wait_settled": NAME}                      its offset stopped moving (it processed all writes)
    {"wait_slot_idle": SLOT}                    the slot has no walsender (a stopped task may still
                                                hold it for a moment)
    {"check_offsets_shape": NAME}               assert the offsets JSON has the observed shape:
                                                partition.server, lsn, lsn_proc, txId, ts_usec,
                                                messageType, and maybe lsn_commit
    {"check_topic": TOPIC, "has_ids": [..], "lacks_ids": [..]}   which row ids reached Kafka
    {"check_task_trace": NAME, "contains": "text"}              the task's error trace
    register and resume take {"until": "FAILED"} (or "none" to register without waiting)
  after   steps run once the tool has finished (a failed assertion there fails the scenario):
          what the connector does with the state the tool reported
  args    the tool's arguments; {connect_url} and {dir} are substituted

The tool itself only ever sends GET requests; this harness uses POST, PUT and DELETE to drive the
connector, because that is how a scenario is built.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

import harness
from harness import SUPER_PW, Container, Scenario, _teardown, _wait

KAFKA_IMAGE = "apache/kafka:4.0.0"
CONNECT_IMAGE = "quay.io/debezium/connect:3.7.1.Final"
STEP_TIMEOUT = 120


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True)


class Stack:
    """Postgres, Kafka and Kafka Connect on one private network."""

    def __init__(self, version: str):
        tag = f"{os.getpid()}-{version}-{uuid.uuid4().hex[:6]}"
        self.network = f"pgcdc-cnet-{tag}"
        self.pg = Container(version, dict(harness.BASE_SETTINGS), network=self.network)
        self.kafka = f"pgcdc-kafka-{tag}"
        self.worker = f"pgcdc-connect-{tag}"
        self.port = 0  # the worker's REST port on 127.0.0.1

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        subprocess.run(["docker", "network", "create", self.network], check=True,
                       capture_output=True)  # fmt: skip
        self.pg.start()
        voters = f"1@{self.kafka}:9093"
        kafka_env = {
            "KAFKA_NODE_ID": "1",
            "KAFKA_PROCESS_ROLES": "broker,controller",
            "KAFKA_LISTENERS": "PLAINTEXT://:9092,CONTROLLER://:9093",
            "KAFKA_ADVERTISED_LISTENERS": f"PLAINTEXT://{self.kafka}:9092",
            "KAFKA_CONTROLLER_LISTENER_NAMES": "CONTROLLER",
            "KAFKA_LISTENER_SECURITY_PROTOCOL_MAP": "CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT",
            "KAFKA_CONTROLLER_QUORUM_VOTERS": voters,
            "KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR": "1",
            "KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR": "1",
            "KAFKA_TRANSACTION_STATE_LOG_MIN_ISR": "1",
            "KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS": "0",
        }
        cmd = ["run", "-d", "--rm", "--name", self.kafka, "--network", self.network]
        for k, v in kafka_env.items():
            cmd += ["-e", f"{k}={v}"]
        r = _docker(*cmd, KAFKA_IMAGE)
        if r.returncode:
            raise RuntimeError(f"kafka did not start: {r.stderr.strip()[:300]}")
        _wait(
            lambda: _docker(
                "exec", self.kafka, "/opt/kafka/bin/kafka-broker-api-versions.sh",
                "--bootstrap-server", "localhost:9092",
            ).returncode == 0,
            120, "the Kafka broker",
        )  # fmt: skip
        worker_env = {
            "BOOTSTRAP_SERVERS": f"{self.kafka}:9092",
            "GROUP_ID": "pgcdc-connect",
            "CONFIG_STORAGE_TOPIC": "pgcdc_configs",
            "OFFSET_STORAGE_TOPIC": "pgcdc_offsets",
            "STATUS_STORAGE_TOPIC": "pgcdc_statuses",
            "CONFIG_STORAGE_REPLICATION_FACTOR": "1",
            "OFFSET_STORAGE_REPLICATION_FACTOR": "1",
            "STATUS_STORAGE_REPLICATION_FACTOR": "1",
            "OFFSET_FLUSH_INTERVAL_MS": "1000",
        }
        cmd = ["run", "-d", "--rm", "--name", self.worker, "--network", self.network,
               "-p", "127.0.0.1::8083"]  # fmt: skip
        for k, v in worker_env.items():
            cmd += ["-e", f"{k}={v}"]
        r = _docker(*cmd, CONNECT_IMAGE)
        if r.returncode:
            raise RuntimeError(f"connect did not start: {r.stderr.strip()[:300]}")
        out = _docker("port", self.worker, "8083/tcp").stdout.split()[0]
        self.port = int(out.rsplit(":", 1)[1])
        _wait(self._worker_ready, 180, "the Connect worker")

    def _worker_ready(self) -> bool:
        try:
            status, body = self.rest("GET", "/connector-plugins")
        except (OSError, urllib.error.URLError):
            return False
        return status == 200 and any("PostgresConnector" in p.get("class", "") for p in body)

    def rest(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        try:
            return status, json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return status, raw.decode("utf-8", "replace")

    def logs(self, tail: int = 40) -> str:
        r = _docker("logs", "--tail", str(tail), self.worker)
        return (r.stdout + r.stderr)[-4000:]

    def stop(self) -> None:
        for name in (self.worker, self.kafka):
            _docker("stop", "-t", "1", name)
        self.pg.stop()
        for _ in range(20):
            if _docker("network", "rm", self.network).returncode == 0:
                return
            time.sleep(0.5)


# ------------------------------------------------------------------------------------- the steps


class ScenarioRun:
    def __init__(self, stack: Stack, sc: Scenario):
        self.stack, self.sc = stack, sc
        self.db = "sc_" + sc.name
        self.names: list[str] = []  # connectors this scenario registered
        self.notes: dict[str, Any] = {}

    def status(self, name: str) -> dict[str, Any]:
        code, body = self.stack.rest("GET", f"/connectors/{name}/status")
        return body if code == 200 and isinstance(body, dict) else {}

    def state_of(self, name: str, want: str) -> bool:
        st = self.status(name)
        if want == "STOPPED" or want == "PAUSED":
            return st.get("connector", {}).get("state") == want
        tasks = st.get("tasks", [])
        return bool(tasks) and all(t.get("state") == want for t in tasks)

    def offsets(self, name: str) -> list[dict[str, Any]]:
        code, body = self.stack.rest("GET", f"/connectors/{name}/offsets")
        if code != 200 or not isinstance(body, dict):
            return []
        return body.get("offsets", [])

    @staticmethod
    def top(entries: list[dict[str, Any]]) -> int | None:
        keys = ("lsn_commit", "lsn_proc", "lsn")
        values = [e["offset"][k] for e in entries for k in keys if k in e.get("offset", {})]
        return max(values) if values else None

    def slot_row(self, slot: str) -> tuple[Any, ...] | None:
        with self.stack.pg.connect(self.db) as conn:
            return conn.execute(
                "SELECT confirmed_flush_lsn::text, active FROM pg_replication_slots"
                " WHERE slot_name = %s",
                (slot,),
            ).fetchone()

    def register(self, step: dict[str, Any]) -> None:
        text = (self.sc.dir / step["register"]).read_text()
        text = (
            text.replace("{pg_host}", self.stack.pg.name)
            .replace("{db}", self.db)
            .replace("{password}", SUPER_PW)
        )
        spec = json.loads(text)
        name = spec["name"]
        code, body = self.stack.rest("POST", "/connectors", spec)
        if code not in (200, 201):
            raise RuntimeError(f"POST /connectors answered {code}: {body}")
        self.names.append(name)
        want = step.get("until", "RUNNING")
        if want != "none":
            _wait(lambda: self.state_of(name, want), STEP_TIMEOUT, f"{name} to be {want}")

    def step(self, step: dict[str, Any]) -> None:
        rest = self.stack.rest
        if "register" in step:
            self.register(step)
        elif "wait" in step:
            name, state = step["wait"], step["state"]
            _wait(lambda: self.state_of(name, state), STEP_TIMEOUT, f"{name} to be {state}")
        elif "sql" in step:
            self.stack.pg.psql(self.db, step["sql"])
        elif "stop" in step:
            code, body = rest("PUT", f"/connectors/{step['stop']}/stop")
            if code not in (200, 202, 204):
                raise RuntimeError(f"PUT stop answered {code}: {body}")
            name = step["stop"]
            _wait(lambda: self.state_of(name, "STOPPED"), STEP_TIMEOUT, f"{name} to stop")
        elif "resume" in step:
            code, body = rest("PUT", f"/connectors/{step['resume']}/resume")
            if code not in (200, 202, 204):
                raise RuntimeError(f"PUT resume answered {code}: {body}")
            name, want = step["resume"], step.get("until", "RUNNING")
            _wait(lambda: self.state_of(name, want), STEP_TIMEOUT, f"{name} to be {want}")
        elif "delete" in step:
            rest("DELETE", f"/connectors/{step['delete']}")
            self.names = [n for n in self.names if n != step["delete"]]
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "wait_offsets" in step:
            name = step["wait_offsets"]
            _wait(lambda: self.top(self.offsets(name)) is not None, STEP_TIMEOUT,
                  f"{name} to commit an offset")  # fmt: skip
        elif "wait_settled" in step:
            self.wait_settled(step["wait_settled"])
        elif "check_topic" in step:
            self.check_topic(step)
        elif "check_task_trace" in step:
            name = step["check_task_trace"]
            traces = " ".join(str(t.get("trace", "")) for t in self.status(name).get("tasks", []))
            assert step["contains"] in traces, (
                f"{name}: no {step['contains']!r} in {traces[:300]!r}"
            )
        elif "wait_slot_idle" in step:
            slot = step["wait_slot_idle"]
            _wait(lambda: (self.slot_row(slot) or (None, False))[1] is False, STEP_TIMEOUT,
                  f"slot {slot} to be idle")  # fmt: skip
        elif "check_offsets_shape" in step:
            self.check_shape(step["check_offsets_shape"])
        else:
            raise RuntimeError(f"unknown step {step}")

    def wait_settled(self, name: str) -> None:
        """The committed offset has not moved for four seconds (heartbeats excluded: the scenarios
        that use this have no heartbeat)."""
        last, since = None, time.time()
        deadline = time.time() + STEP_TIMEOUT
        while time.time() < deadline:
            cur = self.top(self.offsets(name))
            if cur != last:
                last, since = cur, time.time()
            elif cur is not None and time.time() - since >= 4:
                return
            time.sleep(0.5)
        raise RuntimeError(f"the offset of {name} never settled")

    def topic_ids(self, topic: str, seconds: int = 8) -> set[int]:
        """The ids of every change event on the topic (read from the beginning)."""
        r = _docker(
            "exec", self.stack.kafka, "/opt/kafka/bin/kafka-console-consumer.sh",
            "--bootstrap-server", "localhost:9092", "--topic", topic, "--from-beginning",
            "--timeout-ms", str(seconds * 1000),
        )  # fmt: skip
        return {int(m) for m in re.findall(r'"after":\{"id":(\d+),', r.stdout)}

    def check_topic(self, step: dict[str, Any]) -> None:
        """{"check_topic": TOPIC, "has_ids": [...], "lacks_ids": [...]}: what reached Kafka."""
        ids = self.topic_ids(step["check_topic"])
        missing = [i for i in step.get("has_ids", []) if i not in ids]
        present = [i for i in step.get("lacks_ids", []) if i in ids]
        assert not missing and not present, (
            f"{step['check_topic']}: expected ids {missing} are missing, "
            f"ids {present} are there but should not be (topic has {sorted(ids)})"
        )

    def check_shape(self, name: str) -> None:
        """Assert the offsets JSON the parser in connect_rest.py reads (observed on 3.7.1.Final)."""
        code, body = self.stack.rest("GET", f"/connectors/{name}/offsets")
        assert code == 200, f"GET /connectors/{name}/offsets answered {code}: {body}"
        assert set(body) == {"offsets"}, body
        entries = body["offsets"]
        assert len(entries) == 1, body
        assert set(entries[0]) == {"partition", "offset"}, entries[0]
        part, off = entries[0]["partition"], entries[0]["offset"]
        prefix = json.loads((self.sc.dir / "connector.json").read_text().replace("{pg_host}", "x"))[
            "config"
        ]["topic.prefix"]
        assert part == {"server": prefix}, part
        required = {"lsn", "lsn_proc", "txId", "ts_usec", "messageType"}
        optional = {"lsn_commit", "lsn_events_processed"}
        assert required <= set(off) <= required | optional, sorted(off)
        for key in ("lsn", "lsn_proc", "lsn_commit"):
            assert off.get(key, 0) >= 0 and isinstance(off.get(key, 0), int), (key, off)
        assert isinstance(off["messageType"], str), off
        self.notes["offsets_shape"] = body

    def cleanup(self) -> None:
        for name in self.names:
            with contextlib.suppress(Exception):
                self.stack.rest("DELETE", f"/connectors/{name}")
        for name in self.names:
            with contextlib.suppress(Exception):
                _wait(self.gone(name), 30, f"{name} to be gone")

    def gone(self, name: str):
        return lambda: self.stack.rest("GET", f"/connectors/{name}/status")[0] == 404


def run_scenario(stack: Stack, sc: Scenario) -> dict[str, Any]:
    run = ScenarioRun(stack, sc)
    exp = sc.expect
    started = time.time()
    result: dict[str, Any] = {"status": "error", "problems": [], "counts": None, "findings": []}
    c = stack.pg
    with c.connect("postgres") as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{run.db}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{run.db}"')
    try:
        c.psql(run.db, sc.setup)
        for step in exp.get("steps", []):
            run.step(step)
        args = [
            a.replace("{dir}", str(sc.dir)).replace("{connect_url}", stack.url)
            for a in exp.get("args", [])
        ]
        code, report, stderr, stdout = harness.run_tool(c, run.db, "postgres", SUPER_PW, args)
        problems = harness.evaluate(sc, code, report, [])
        if report is None:
            problems.append(f"stderr: {stderr.strip()[:300]}")
        for step in exp.get("after", []):  # what the connector does once the tool has run
            try:
                run.step(step)
            except AssertionError as exc:
                problems.append(f"after {next(iter(step))}: {exc}")
        for needle in exp.get("forbid_output", []):
            if needle in stdout or needle in stderr:
                problems.append(f"output contains forbidden text {needle!r}")
        result.update(
            status="fail" if problems else "pass",
            problems=problems,
            exit_code=code,
            counts=report["summary"] if report else None,
            findings=[
                f"{f['id']}:{f['subject']}={f['severity']}"
                for f in (report["findings"] if report else [])
                if f["severity"] != "ok"
            ],
            report=report,
            notes=run.notes,
        )
    except Exception as exc:  # a step that does not work is an error, never a pass
        result["problems"] = [f"{type(exc).__name__}: {exc}"]
        result["worker_log"] = stack.logs()
    finally:
        run.cleanup()
        try:
            _teardown(c, run.db, [], exp.get("roles", []))
        except Exception as exc:
            result["problems"].append(f"teardown: {exc}")
            result["status"] = "error"
    result["seconds"] = round(time.time() - started, 1)
    return result


def run_version(version: str, scenarios: list[Scenario] | None = None, log=None) -> dict[str, Any]:
    scenarios = scenarios if scenarios is not None else harness.load_scenarios(connect=True)
    stack = Stack(version)
    results: dict[str, Any] = {}
    try:
        stack.start()
        for sc in scenarios:
            if not sc.applies_to(version):
                results[sc.name] = {"status": "n/a", "counts": None, "problems": []}
                continue
            results[sc.name] = run_scenario(stack, sc)
            if log:
                log(f"PG{version} {sc.name}: {results[sc.name]['status']}")
    finally:
        stack.stop()
    return results


def main(argv: list[str]) -> int:
    vers = argv or harness.versions()
    names = os.environ.get("CONNECT_SCENARIOS", "").split()
    scenarios = [s for s in harness.load_scenarios(connect=True) if not names or s.name in names]
    bad = 0
    for v in vers:
        results = run_version(v, scenarios, log=print)
        for name, r in results.items():
            if r["status"] not in ("pass", "n/a"):
                bad += 1
                print(f"--- PG{v} {name}: {r['status']}")
                for p in r["problems"]:
                    print("   ", p)
                print("    findings:", r.get("findings"))
                if r.get("worker_log"):
                    print("    worker log tail:\n", r["worker_log"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
