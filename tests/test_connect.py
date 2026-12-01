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
