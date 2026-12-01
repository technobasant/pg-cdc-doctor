"""Scenario corpus against real PostgreSQL servers (Docker). Run with: pytest -m pg

PG_VERSIONS (default "13 14 15 16 17 18 19") picks the plain postgres:<major> images. Every scenario
in tests/scenarios runs against every version it applies to; the results are computed once per
session by harness.run_matrix and each (version, scenario) pair is asserted separately.
"""

from __future__ import annotations

import json
import time

import harness
import psycopg
import pytest
from psycopg import errors

from pg_cdc_doctor.connect import ReadOnlyViolation, connect

pytestmark = pytest.mark.pg

VERSIONS = harness.versions()
SCENARIOS = [s.name for s in harness.load_scenarios()]


@pytest.fixture(scope="session")
def matrix():
    if not harness.docker_available():
        pytest.skip("docker is not available")
    return harness.run_matrix(VERSIONS)


@pytest.mark.parametrize("name", SCENARIOS)
@pytest.mark.parametrize("version", VERSIONS)
def test_scenario(matrix, version, name):
    entry = matrix[version]["results"][name]
    if entry["status"] == "n/a":
        pytest.skip(f"{name} does not apply to PostgreSQL {version}")
    assert entry["status"] == "pass", "\n".join(entry["problems"])


CLEAN = [n for n in SCENARIOS if n == "clean" or n.startswith("clean_")]


@pytest.mark.parametrize("name", CLEAN)
@pytest.mark.parametrize("version", VERSIONS)
def test_clean_scenarios_have_no_fail_and_no_warn(matrix, version, name):
    entry = matrix[version]["results"][name]
    if entry["status"] == "n/a":
        pytest.skip(f"{name} does not apply to PostgreSQL {version}")
    assert entry["counts"]["fail"] == 0
    assert entry["counts"]["warn"] == 0


@pytest.mark.parametrize("version", VERSIONS)
def test_cdc030_consequence_is_real(matrix, version):
    """A table without a primary key in a publication: the UPDATE fails in the application, and
    the finding explains it with the same message PostgreSQL gave."""
    entry = matrix[version]["results"]["cdc030_no_pk_default"]
    update = next(c for c in entry["consequences"] if c["sql"].startswith("UPDATE no_pk"))
    assert update["error"] is not None
    assert "does not have a replica identity and publishes updates" in update["error"]
    delete = next(c for c in entry["consequences"] if c["sql"].startswith("DELETE FROM no_pk"))
    assert "does not have a replica identity and publishes deletes" in delete["error"]
    finding = next(f for f in entry["report"]["findings"] if f["id"] == "CDC030")
    assert finding["severity"] == "fail"
    assert finding["subject"] == "public.no_pk"
    # PostgreSQL's message has a HINT line after the first one; the finding quotes the message.
    assert update["error"].splitlines()[0] in finding["detail"]
    assert delete["error"].splitlines()[0] in finding["detail"]


@pytest.fixture(scope="module", params=VERSIONS)
def container(request):
    if not harness.docker_available():
        pytest.skip("docker is not available")
    c = harness.Container(request.param, dict(harness.BASE_SETTINGS))
    c.start()
    with c.connect("postgres") as admin:
        admin.execute("CREATE TABLE guarded (id int PRIMARY KEY, v text)")
        admin.execute("INSERT INTO guarded VALUES (1, 'original')")
    yield c
    c.stop()


def _dsn(c: harness.Container) -> str:
    return f"host=127.0.0.1 port={c.port} dbname=postgres user=postgres password={harness.SUPER_PW}"


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO guarded VALUES (2, 'x')",
        "UPDATE guarded SET v = 'changed'",
        "DELETE FROM guarded",
        "CREATE TABLE sneaky (a int)",
        "DROP TABLE guarded",
        "TRUNCATE guarded",
        "CREATE ROLE sneaky_role",
        "CREATE PUBLICATION sneaky_pub FOR ALL TABLES",
        "CREATE TABLE sneaky_ctas AS SELECT 1 AS a",
        "SELECT * INTO sneaky_into FROM guarded",
        "SELECT * FROM guarded FOR UPDATE",
        "COMMENT ON TABLE guarded IS 'changed'",
        "GRANT ALL ON guarded TO PUBLIC",
    ],
)
def test_write_through_the_tools_connection_fails(container, sql):
    """Data and schema writes are refused by the server itself, not by the tool's good manners."""
    db = connect(_dsn(container))
    try:
        with pytest.raises(errors.ReadOnlySqlTransaction) as exc:
            db.conn.execute(sql)
        assert exc.value.sqlstate == "25006"
        assert "read-only transaction" in str(exc.value)
    finally:
        db.close()
    with container.connect("postgres") as admin:
        rows = admin.execute("SELECT id, v FROM guarded ORDER BY id").fetchall()
        assert rows == [(1, "original")]
        assert not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = 'sneaky_role'").fetchone()
        assert not admin.execute("SELECT 1 FROM pg_publication").fetchone()
        n = admin.execute("SELECT count(*) FROM pg_class WHERE relname LIKE 'sneaky%'").fetchone()
        assert n == (0,)


def test_server_side_read_only_does_not_cover_state_changing_functions(container):
    """What the server does NOT guard, recorded as evidence: a read-only session can still create
    a replication slot and run ALTER SYSTEM. That is why Db.query has its own function guard and
    why the tool never sends either. Both probes are undone here."""
    db = connect(_dsn(container))
    try:
        db.conn.execute("SELECT pg_create_logical_replication_slot('probe_slot', 'pgoutput')")
        db.conn.execute("ALTER SYSTEM SET work_mem = '8MB'")
        db.conn.execute("ALTER SYSTEM RESET work_mem")
        assert db.one("SELECT count(*)::int AS n FROM pg_replication_slots")["n"] == 1
        db.conn.execute("SELECT pg_drop_replication_slot('probe_slot')")
        assert db.one("SELECT count(*)::int AS n FROM pg_replication_slots")["n"] == 0
        with pytest.raises(ReadOnlyViolation):
            db.query("SELECT pg_create_logical_replication_slot('blocked', 'pgoutput')")
        with pytest.raises(ReadOnlyViolation):
            db.query("ALTER SYSTEM SET work_mem = '8MB'")
    finally:
        db.close()


def test_session_is_read_only_and_bounded(container):
    db = connect(_dsn(container), statement_timeout_ms=2500)
    try:
        row = db.one(
            "SELECT current_setting('default_transaction_read_only') AS ro,"
            " current_setting('statement_timeout') AS st,"
            " current_setting('application_name') AS app"
        )
        assert row == {"ro": "on", "st": "2500ms", "app": "pg-cdc-doctor"}
        # pg_sleep is not on the guard's allowlist, so this goes around Db.query on purpose: the
        # point is that the server cancels anything that runs past the statement timeout.
        with pytest.raises(errors.QueryCanceled):
            db.conn.execute("SELECT pg_sleep(10)")
        with pytest.raises(ReadOnlyViolation):
            db.query("SELECT pg_sleep(10)")
    finally:
        db.close()


def test_query_guard_refuses_a_write_before_it_reaches_the_server(container):
    db = connect(_dsn(container))
    try:
        with pytest.raises(ReadOnlyViolation):
            db.query("DELETE FROM guarded")
    finally:
        db.close()
    with container.connect("postgres") as admin:
        assert admin.execute("SELECT count(*) FROM guarded").fetchone()[0] == 1


def _snapshot(c: harness.Container) -> dict[str, list]:
    """Everything the tool could plausibly change, read as superuser. Replication connections are
    compared by identity, not by position, because a live standby's LSNs move on their own; for the
    same reason a physical slot's restart_lsn is left out: the standby's feedback moves it when
    the primary logs a record of its own, tool or no tool (seen once on 19, a 64-byte step
    between two snapshots a few seconds apart)."""
    queries = {
        "write counters": (
            "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del, n_tup_hot_upd"
            " FROM pg_stat_user_tables ORDER BY relname"
        ),
        "slots": (
            "SELECT slot_name, plugin, slot_type, database, temporary, active,"
            " CASE WHEN slot_type = 'physical' THEN NULL ELSE restart_lsn::text END,"
            " confirmed_flush_lsn::text, catalog_xmin::text, wal_status"
            " FROM pg_replication_slots ORDER BY slot_name"
        ),
        "replication connections": (
            "SELECT application_name, state, sync_state FROM pg_stat_replication"
            " ORDER BY application_name"
        ),
        "publications": (
            "SELECT pubname, puballtables, pubinsert, pubupdate, pubdelete, pubtruncate"
            " FROM pg_publication ORDER BY pubname"
        ),
        "publication tables": (
            "SELECT pubname, schemaname, tablename FROM pg_publication_tables ORDER BY 1, 2, 3"
        ),
        "postgresql.auto.conf": (
            "SELECT name, setting FROM pg_file_settings"
            " WHERE sourcefile LIKE '%postgresql.auto.conf' ORDER BY name"
        ),
    }
    with c.connect("postgres") as admin:
        return {k: admin.execute(q).fetchall() for k, q in queries.items()}


def _standby_slots(standby: harness.Container) -> list:
    with standby.connect("postgres") as admin:
        cols = "slot_name, slot_type, synced, failover"
        return admin.execute(
            f"SELECT {cols} FROM pg_replication_slots ORDER BY slot_name"
        ).fetchall()


def _prepare_cdc_objects(c: harness.Container, tmp_path, failover: bool = False) -> str:
    """A second table, a publication over both tables, an existing logical slot with a known
    position, and a Debezium connector file naming them. Returns the connector file path."""
    with c.connect("postgres") as admin:
        admin.execute("CREATE TABLE wc_orders (id int PRIMARY KEY, total numeric)")
        admin.execute("INSERT INTO wc_orders VALUES (1, 10)")
        admin.execute("CREATE PUBLICATION wc_pub FOR TABLE guarded, wc_orders")
        if failover:
            admin.execute(
                "SELECT pg_create_logical_replication_slot("
                "'wc_slot', 'pgoutput', false, false, true)"
            )
        else:
            admin.execute("SELECT pg_create_logical_replication_slot('wc_slot', 'pgoutput')")
        admin.execute("INSERT INTO wc_orders VALUES (2, 20)")  # WAL after the slot's position
    path = tmp_path / "connector.json"
    path.write_text(
        json.dumps(
            {
                "name": "wc",
                "config": {
                    "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
                    "plugin.name": "pgoutput",
                    "database.hostname": "db.internal.example",
                    "database.user": "postgres",
                    "database.password": "wc-secret",
                    "database.dbname": "postgres",
                    "topic.prefix": "wc",
                    "slot.name": "wc_slot",
                    "publication.name": "wc_pub",
                    "publication.autocreate.mode": "disabled",
                    "table.include.list": "public\\.(guarded|wc_orders)",
                    "heartbeat.interval.ms": "10000",
                },
            }
        )
    )
    return str(path)


def _drop_cdc_objects(c: harness.Container) -> None:
    with c.connect("postgres") as admin:
        admin.execute("DROP PUBLICATION IF EXISTS wc_pub")
        admin.execute("DROP TABLE IF EXISTS wc_orders")
        for (slot,) in admin.execute("SELECT slot_name FROM pg_replication_slots").fetchall():
            admin.execute("SELECT pg_drop_replication_slot(%s)", (slot,))


def _check_runs(c: harness.Container, connector: str, standby_dsn: str | None = None):
    """The invocations a user would make: explicit options, and a Debezium file. The second one
    also adds the standby when there is one."""
    from pg_cdc_doctor import cli

    base = ["check", "--dsn", _dsn(c), "--format", "json"]
    options = ["--publication", "wc_pub", "--slot", "wc_slot", "--tables"]
    runs = [
        [*base, *options, "public.guarded,public.wc_orders"],
        [*base, "--debezium", connector],
    ]
    if standby_dsn:
        runs.append([*base, "--debezium", connector, "--standby-dsn", standby_dsn])
    for argv in runs:
        assert cli.main(argv) in (0, 1), argv


def test_a_full_check_run_changes_nothing(container, tmp_path, capfd):
    """Run the tool with every option that reads more of the server (--publication, --slot,
    --tables, --debezium) and compare, before and after: the per-table write counters, the slot
    list with each slot's restart_lsn and confirmed_flush_lsn, the walsender connections, the
    publication list and membership, and the entries in postgresql.auto.conf."""
    connector = _prepare_cdc_objects(container, tmp_path)
    try:
        time.sleep(1.5)  # let the stats of the setup statements settle before the first read
        before = _snapshot(container)
        assert [r for r in before["slots"] if r[0] == "wc_slot"], "the slot to compare is missing"
        _check_runs(container, connector)
        capfd.readouterr()
        after = _snapshot(container)
        for key in before:
            assert after[key] == before[key], f"{key} changed during a check run"
    finally:
        _drop_cdc_objects(container)
    with container.connect("postgres") as admin:
        assert admin.execute("SELECT count(*) FROM pg_replication_slots").fetchone()[0] == 0


@pytest.fixture
def pair(request, tmp_path):
    version = request.param
    if int(version) < 17:
        pytest.skip("the standby checks need PostgreSQL 17 or later")
    if not harness.docker_available():
        pytest.skip("docker is not available")
    p = harness.Pair(version, dict(harness.BASE_SETTINGS), [])
    p.start()
    try:
        yield p
    finally:
        p.stop()


@pytest.mark.parametrize("pair", VERSIONS, indirect=True)
def test_a_check_run_with_a_standby_changes_nothing_on_either_server(pair, tmp_path, capfd):
    primary, standby = pair.primary, pair.standby
    with primary.connect("postgres") as admin:
        admin.execute("CREATE TABLE guarded (id int PRIMARY KEY, v text)")
    connector = _prepare_cdc_objects(primary, tmp_path, failover=True)
    # A slot nobody reads does not sync (its restart_lsn stays behind the standby's WAL), so a
    # consumer drains it until the standby has the slot, then goes away and leaves it idle.
    held: list = []
    spec = {"type": "recvlogical", "slot": "wc_slot", "publication": "wc_pub"}
    harness._start_background(primary, "postgres", [spec], held)
    harness._wait_synced(primary, standby, ["wc_slot"])
    primary.scalar(
        "postgres",
        "SELECT pg_terminate_backend(active_pid) FROM pg_replication_slots"
        " WHERE slot_name = 'wc_slot'",
    )
    harness._wait(
        lambda: (
            not primary.scalar(
                "postgres", "SELECT active FROM pg_replication_slots WHERE slot_name = 'wc_slot'"
            )
        ),
        15,
        "the slot to go idle",
    )
    standby_dsn = (
        f"host=127.0.0.1 port={standby.port} dbname=postgres user=postgres"
        f" password={harness.SUPER_PW}"
    )
    time.sleep(1.5)
    before, before_standby = _snapshot(primary), _standby_slots(standby)
    assert [r for r in before["slots"] if r[0] == "wc_slot" and r[5] is False]
    assert before["replication connections"], "the standby is not streaming"
    _check_runs(primary, connector, standby_dsn)
    capfd.readouterr()
    after = _snapshot(primary)
    for key in before:
        assert after[key] == before[key], f"{key} changed on the primary during a check run"
    assert _standby_slots(standby) == before_standby


def test_unreachable_server_is_exit_2():
    from pg_cdc_doctor import cli

    assert cli.main(["check", "--dsn", "host=127.0.0.1 port=1 connect_timeout=2"]) == 2


def test_psycopg_is_v3():
    assert psycopg.__version__.startswith("3.")
