"""Scenario corpus against real PostgreSQL servers (Docker). Run with: pytest -m pg

PG_VERSIONS (default "13 14 15 16 17 18") picks the plain postgres:<major> images. Every scenario
in tests/scenarios runs against every version it applies to; the results are computed once per
session by harness.run_matrix and each (version, scenario) pair is asserted separately.
"""

from __future__ import annotations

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


def test_a_full_check_run_changes_nothing(container):
    """Run the whole tool, then compare the databases' write counters before and after."""
    from pg_cdc_doctor import cli

    def counters():
        with container.connect("postgres") as admin:
            return admin.execute(
                "SELECT n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables"
                " WHERE relname = 'guarded'"
            ).fetchone()

    before = counters()
    code = cli.main(["check", "--dsn", _dsn(container), "--format", "json"])
    assert code in (0, 1)
    assert counters() == before
    with container.connect("postgres") as admin:
        assert admin.execute("SELECT count(*) FROM pg_replication_slots").fetchone()[0] == 0


def test_unreachable_server_is_exit_2():
    from pg_cdc_doctor import cli

    assert cli.main(["check", "--dsn", "host=127.0.0.1 port=1 connect_timeout=2"]) == 2


def test_psycopg_is_v3():
    assert psycopg.__version__.startswith("3.")
