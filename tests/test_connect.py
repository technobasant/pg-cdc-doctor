"""DSN masking and the statement guard. No database needed."""

from __future__ import annotations

import pytest

from pg_cdc_doctor.connect import Db, ReadOnlyViolation, known_passwords, mask_dsn, scrub

SECRET = "s3cr3t-Pw"


@pytest.mark.parametrize(
    "dsn",
    [
        f"postgresql://cdc:{SECRET}@db.example.com:5432/app",
        f"postgres://cdc:{SECRET}@db.example.com/app?sslmode=require",
        f"postgresql://cdc@db.example.com/app?password={SECRET}&sslmode=require",
        f"postgresql://db.example.com/app?user=cdc&sslpassword={SECRET}",
        f"host=db.example.com user=cdc password={SECRET} dbname=app",
        f"host=db.example.com user=cdc password = {SECRET} dbname=app",
        f"host=db.example.com user=cdc password='{SECRET}' dbname=app",
        f"host=db.example.com user=cdc sslpassword={SECRET} dbname=app",
        f"HOST=db.example.com PASSWORD={SECRET}",
    ],
)
def test_mask_dsn_hides_the_password(dsn):
    masked = mask_dsn(dsn)
    assert SECRET not in masked
    assert "***" in masked
    assert "db.example.com" in masked


def test_mask_dsn_keeps_everything_else():
    assert (
        mask_dsn("postgresql://cdc:pw@h:5432/app?sslmode=require")
        == "postgresql://cdc:***@h:5432/app?sslmode=require"
    )
    assert mask_dsn("host=h user=cdc dbname=app") == "host=h user=cdc dbname=app"
    assert mask_dsn("postgresql://cdc@h/app") == "postgresql://cdc@h/app"


def test_mask_dsn_quoted_value_with_spaces():
    assert mask_dsn("host=h password='two words' dbname=d") == "host=h password=*** dbname=d"


def test_known_passwords_and_scrub(monkeypatch):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    dsn = f"host=h user=u password={SECRET} dbname=d"
    assert known_passwords(dsn) == [SECRET]
    out = scrub(f'connection failed: password authentication failed ("{SECRET}")', dsn)
    assert SECRET not in out


def test_scrub_uses_pgpassword(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", SECRET)
    assert SECRET not in scrub(f"oops {SECRET}", None)


def test_known_passwords_with_unparseable_dsn(monkeypatch):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    assert known_passwords("this is = not a dsn ===") == []


class _FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append(sql)

    def fetchall(self):
        return [{"x": 1}]


class _FakeConn:
    def __init__(self):
        self.log: list[str] = []

    def cursor(self):
        return _FakeCursor(self.log)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 1",
        "DELETE FROM t",
        "DROP TABLE t",
        "CREATE TABLE t (a int)",
        "ALTER SYSTEM SET wal_level = 'logical'",
        "SELECT 1; DROP TABLE t",
        "  \n truncate t",
        "SET default_transaction_read_only = off",
        "WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x",
        "COPY t TO PROGRAM 'id'",
        "CALL p()",
    ],
)
def test_db_guard_refuses_anything_but_select_and_show(sql):
    conn = _FakeConn()
    with pytest.raises(ReadOnlyViolation):
        Db(conn).query(sql)  # type: ignore[arg-type]
    assert conn.log == []


@pytest.mark.parametrize("sql", ["SELECT 1", "  select 1;", "SHOW wal_level", "show all"])
def test_db_guard_allows_select_and_show(sql):
    conn = _FakeConn()
    assert Db(conn).query(sql) == [{"x": 1}]  # type: ignore[arg-type]
    assert len(conn.log) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_create_logical_replication_slot('s', 'pgoutput')",
        "SELECT pg_create_physical_replication_slot('s')",
        "SELECT pg_drop_replication_slot('s')",
        "SELECT * FROM pg_copy_logical_replication_slot('a', 'b')",
        "SELECT pg_replication_slot_advance('s', pg_current_wal_lsn())",
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity",
        "SELECT PG_CANCEL_BACKEND(1)",
        "SELECT pg_reload_conf()",
        "SELECT pg_switch_wal()",
        "SELECT pg_promote()",
        "SELECT pg_stat_reset()",
        "SELECT pg_logical_emit_message(true, 'p', 'x')",
        "SELECT * FROM pg_logical_slot_get_changes('s', NULL, NULL)",
        "SELECT txid_current()",
        "SELECT pg_current_xact_id()",
        "SELECT nextval('seq')",
        "SELECT setval('seq', 1)",
        "SELECT set_config('default_transaction_read_only', 'off', false)",
        "SELECT lo_import('/etc/passwd')",
        "SELECT pg_advisory_lock(1)",
    ],
)
def test_db_guard_refuses_state_changing_functions(sql):
    conn = _FakeConn()
    with pytest.raises(ReadOnlyViolation):
        Db(conn).query(sql)  # type: ignore[arg-type]
    assert conn.log == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_current_wal_lsn()",
        "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) FROM pg_replication_slots",
        "SELECT txid_current_snapshot()",
        "SELECT current_setting('wal_level')",
        "SELECT has_table_privilege(current_user, 't', 'SELECT')",
        "SELECT slot_name, wal_status FROM pg_replication_slots",
        "SELECT pg_is_in_recovery()",
    ],
)
def test_db_guard_allows_read_only_functions(sql):
    conn = _FakeConn()
    assert Db(conn).query(sql) == [{"x": 1}]  # type: ignore[arg-type]
