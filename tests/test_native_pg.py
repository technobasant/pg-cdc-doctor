"""Native logical replication scenarios against real servers (Docker). Run with: pytest -m pg

Each scenario in tests/scenarios with a "native" key runs on a publisher and a subscriber that share
a docker network (tests/harness_subscriber.py); the subscriber is the tool's --target-dsn.
PG_NATIVE_VERSIONS (default "13 16 17 19") picks the postgres:<major> images; the scenario's own
"native.versions" narrows it further (sequence sync is 19 only, failover is 17 and later).

The subscriber scenarios are not part of the tool's CI job: a full run starts two servers per
topology and takes several minutes (PostgreSQL 13 runs under emulation on an Apple Silicon host).
"""

from __future__ import annotations

import os
import time

import harness
import harness_subscriber as hs
import pytest

pytestmark = pytest.mark.pg

VERSIONS = os.environ.get("PG_NATIVE_VERSIONS", " ".join(map(str, hs.NATIVE_VERSIONS))).split()
SCENARIOS = [s.name for s in hs.native_scenarios()]


@pytest.fixture(scope="session")
def matrix():
    if not harness.docker_available():
        pytest.skip("docker is not available")
    return hs.run_matrix(VERSIONS)


@pytest.mark.parametrize("name", SCENARIOS)
@pytest.mark.parametrize("version", VERSIONS)
def test_native_scenario(matrix, version, name):
    entry = matrix[version]["results"][name]
    if entry["status"] == "n/a":
        pytest.skip(f"{name} does not apply to PostgreSQL {version}")
    assert entry["status"] == "pass", "\n".join(entry["problems"])


def test_every_native_scenario_applies_to_some_version():
    for sc in hs.native_scenarios():
        assert any(hs.applies(sc, str(v)) for v in hs.NATIVE_VERSIONS), sc.name


def _snapshot(top: hs.Topology, db: str) -> dict[str, list]:
    """What a check run could change on either server, read as superuser. The subscription's
    connection string is not read; a logical slot's position is left out because an idle
    subscription's keepalives can move it on their own."""
    sub_queries = {
        "subscriptions": (
            "SELECT subname, subenabled, subslotname, subpublications::text FROM pg_subscription"
            " ORDER BY subname"
        ),
        "table states": (
            "SELECT srrelid::regclass::text, srsubstate, srsublsn::text FROM pg_subscription_rel"
            " ORDER BY 1"
        ),
        "write counters": (
            "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables"
            " ORDER BY relname"
        ),
        "sequences": (
            "SELECT schemaname, sequencename, last_value FROM pg_sequences ORDER BY 1, 2"
        ),
        "settings": (
            "SELECT name, setting FROM pg_file_settings"
            " WHERE sourcefile LIKE '%postgresql.auto.conf' ORDER BY name"
        ),
    }
    pub_queries = {
        "slots": (
            "SELECT slot_name, slot_type, database, temporary FROM pg_replication_slots"
            " ORDER BY slot_name"
        ),
        "publications": "SELECT pubname, puballtables FROM pg_publication ORDER BY pubname",
        "write counters": (
            "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables"
            " ORDER BY relname"
        ),
    }
    out: dict[str, list] = {}
    with top.subscriber.connect(db) as conn:
        out.update({f"subscriber {k}": conn.execute(q).fetchall() for k, q in sub_queries.items()})
    with top.publisher.connect(db) as conn:
        out.update({f"publisher {k}": conn.execute(q).fetchall() for k, q in pub_queries.items()})
    return out


@pytest.mark.parametrize("version", VERSIONS)
def test_a_native_check_run_changes_nothing_on_either_server(version):
    """Run the tool with --target-dsn against a live subscription and compare both servers before
    and after: the subscription list and table states, the write counters, the sequence values,
    the slots and publications, and postgresql.auto.conf."""
    if not harness.docker_available():
        pytest.skip("docker is not available")
    sc = next(s for s in hs.native_scenarios() if s.name == "cdc073_sequence_behind_pre19")
    if int(version) >= 19:
        sc = next(s for s in hs.native_scenarios() if s.name == "cdc073_sequence_refresh_19")
    db = "sc_" + sc.name
    top = hs.Topology(version, hs._group_key(sc))
    top.start()
    try:
        for c in (top.publisher, top.subscriber):
            with c.connect("postgres") as admin:
                admin.execute(f'CREATE DATABASE "{db}"')
        top.publisher.psql(db, sc.setup)
        sub_sql = (sc.dir / "subscriber.sql").read_text()
        top.subscriber.psql(
            db,
            sub_sql.replace("{pub_host}", top.publisher.name)
            .replace("{super_pw}", harness.SUPER_PW)
            .replace("{db}", db),
        )
        hs._wait_ready(top, db)
        hs._run_steps(top, db, hs._native(sc).get("steps", []))
        time.sleep(2)  # let the statistics of the setup settle before the first read
        before = _snapshot(top, db)
        assert before["subscriber subscriptions"], "the subscription to compare is missing"
        _code, report, stderr, _ = hs._tool(top, sc, db)
        assert report is not None, stderr
        assert any(f["id"] == "CDC073" and f["severity"] == "warn" for f in report["findings"])
        after = _snapshot(top, db)
        for key in before:
            assert after[key] == before[key], f"{key} changed during a check run"
    finally:
        hs._cleanup(top, db)
        top.stop()
