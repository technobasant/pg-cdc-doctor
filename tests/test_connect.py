"""DSN masking and the statement guard. No database needed."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import pg_cdc_doctor
from pg_cdc_doctor import connect as connect_module
from pg_cdc_doctor.connect import (
    Db,
    ReadOnlyViolation,
    called_names,
    check_sql,
    known_passwords,
    mask_dsn,
    scrub,
)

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
        "SELECT current_setting('wal_level')",
        "SELECT has_table_privilege(current_user, 't', 'SELECT')",
        "SELECT slot_name, wal_status FROM pg_replication_slots",
        "SELECT pg_is_in_recovery()",
        "SELECT pg_catalog.count(*) FROM pg_replication_slots",
        "SELECT CASE WHEN count(*) > 0 THEN 1 ELSE 0 END, coalesce(max(1), 0) FROM pg_roles",
        "SELECT n FROM unnest(ARRAY[1, 2]) AS n WHERE n = ANY(ARRAY[1]) AND n IN (1, 2)",
        "SELECT count(*) FILTER (WHERE true), cast(1 AS bigint), nullif(1, 2), greatest(1, 2)"
        " FROM (VALUES (1)) AS v",
    ],
)
def test_db_guard_allows_read_only_functions(sql):
    conn = _FakeConn()
    assert Db(conn).query(sql) == [{"x": 1}]  # type: ignore[arg-type]


# Every name the task listed as state-changing, written as a call a caller might send. The
# allowlist refuses all of them (and anything else that is not on it); the deny-list is a second
# layer, so each one is also checked against the deny-list on its own below.
DENIED = [
    "pg_sync_replication_slots()",
    "pg_try_advisory_lock(1)",
    "pg_try_advisory_xact_lock(1)",
    "pg_try_advisory_lock_shared(1)",
    "pg_advisory_lock(1)",
    "pg_advisory_xact_lock(1)",
    "pg_advisory_unlock(1)",
    "pg_advisory_unlock_all()",
    "pg_stat_statements_reset()",
    "pg_stat_reset()",
    "pg_stat_reset_shared('bgwriter')",
    "pg_stat_reset_slru('CommitTs')",
    "pg_stat_reset_single_table_counters(1)",
    "pg_stat_reset_replication_slot('s')",
    "pg_log_standby_snapshot()",
    "brin_summarize_new_values('i')",
    "brin_summarize_range('i', 1)",
    "brin_desummarize_range('i', 1)",
    "gin_clean_pending_list('i')",
    "lo_import('/etc/passwd')",
    "lo_export(1, '/tmp/x')",
    "lo_create(1)",
    "lo_creat(-1)",
    "lo_unlink(1)",
    "lo_open(1, 131072)",
    "lo_from_bytea(0, 'x')",
    "lo_put(1, 0, 'x')",
    "pg_import_system_collations('public')",
    "pg_file_write('f', 'x', true)",
    "pg_file_unlink('f')",
    "pg_file_rename('a', 'b')",
    "pg_notify('c', 'p')",
    "query_to_xml('select 1', true, true, '')",
    "query_to_xmlschema('select 1', true, true, '')",
    "query_to_xml_and_xmlschema('select 1', true, true, '')",
    "cursor_to_xml('c', 1, true, true, '')",
    "cursor_to_xmlschema('c', true, true, '')",
    "table_to_xml('t', true, true, '')",
    "table_to_xmlschema('t', true, true, '')",
    "table_to_xml_and_xmlschema('t', true, true, '')",
    "dblink('host=x', 'select 1')",
    "dblink_exec('host=x', 'drop table t')",
    "dblink_connect('host=x')",
    "pg_logical_slot_get_changes('s', NULL, NULL)",
    "pg_logical_slot_get_binary_changes('s', NULL, NULL)",
    "pg_logical_slot_peek_changes('s', NULL, NULL)",
    "pg_logical_slot_peek_binary_changes('s', NULL, NULL)",
    "pg_replication_slot_advance('s', '0/0')",
    "pg_copy_logical_replication_slot('a', 'b')",
    "pg_copy_physical_replication_slot('a', 'b')",
    "pg_replication_origin_create('o')",
    "pg_replication_origin_drop('o')",
    "pg_replication_origin_advance('o', '0/0')",
    "pg_replication_origin_session_setup('o')",
    "pg_replication_origin_xact_setup('0/0', now())",
    "pg_logical_emit_message(true, 'p', 'x')",
    "pg_switch_wal()",
    "pg_promote()",
    "pg_wal_replay_pause()",
    "pg_wal_replay_resume()",
    "setval('seq', 1)",
    "nextval('seq')",
    "pg_cancel_backend(1)",
    "pg_terminate_backend(1)",
    "pg_rotate_logfile()",
    "pg_reload_conf()",
    "set_config('default_transaction_read_only', 'off', false)",
    "pg_create_logical_replication_slot('s', 'pgoutput')",
    "pg_create_physical_replication_slot('s')",
    "pg_create_restore_point('r')",
    "pg_drop_replication_slot('s')",
    "pg_backup_start('l')",
    "pg_backup_stop()",
    "pg_current_xact_id()",
    "txid_current()",
]


@pytest.mark.parametrize("call", DENIED)
def test_every_listed_state_changing_function_is_refused(call):
    conn = _FakeConn()
    for sql in (f"SELECT {call}", f"SELECT * FROM {call}", f"SELECT pg_catalog.{call}"):
        with pytest.raises(ReadOnlyViolation):
            Db(conn).query(sql)  # type: ignore[arg-type]
    assert conn.log == []


@pytest.mark.parametrize("call", DENIED)
def test_the_deny_list_alone_also_catches_it(call):
    """Layer 2 on its own: the names are on the deny-list, not only absent from the allowlist."""
    assert connect_module._SIDE_EFFECT_FUNCTIONS.search(f"SELECT {call}"), call


@pytest.mark.parametrize(
    "sql",
    [
        # a function that no deny-list knows: refused because it is not on the allowlist
        "SELECT pg_sleep(1)",
        "SELECT txid_current_snapshot()",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_ls_dir('/')",
        "SELECT * FROM some_new_extension_function(1)",
        "SELECT public.count(*) FROM pg_roles",
        "SELECT myschema.pg_is_in_recovery()",
        "SELECT pg_is_in_recovery  \n  ()  , made_up ()",
        # forms that hide a call from a name scan
        "SELECT query_to_xml('select pg_switch' || '_wal()', true, true, '')",
        'SELECT U&"pg\\005fswitch_wal"()',
        "SELECT U&'x'",
        'SELECT u&"x"',
        'SELECT "pg_switch_wal"()',
        'SELECT pg_catalog."pg_switch_wal" ()',
        'SELECT "count"(*) FROM pg_roles',
        "SELECT pg_switch_wal/**/()",
        "SELECT pg_switch_wal -- hidden\n()",
        "SELECT E'\\x41'",
        "SELECT e'a'",
    ],
)
def test_db_guard_refuses_what_is_not_on_the_allowlist_or_hides_a_call(sql):
    conn = _FakeConn()
    with pytest.raises(ReadOnlyViolation):
        Db(conn).query(sql)  # type: ignore[arg-type]
    assert conn.log == []


def test_called_names_reads_qualified_and_spaced_calls():
    assert called_names("SELECT pg_catalog.Count (*), max(x), a.b.c(1) FROM t") == [
        "pg_catalog.count",
        "max",
        "a.b.c",
    ]
    assert called_names("SELECT x::text, y FROM t WHERE z = 'a'") == []


def _sql_literals_of_the_package() -> list[str]:
    """Every SQL string in the checks, as the source spells it. f-string fields become 'x'."""
    root = Path(pg_cdc_doctor.__file__).parent / "checks"
    found = []
    for path in sorted(root.glob("*.py")):
        if path.name in ("catalog.py", "_base.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            text = None
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
            elif isinstance(node, ast.JoinedStr):
                text = "".join(v.value if isinstance(v, ast.Constant) else "x" for v in node.values)
            if text is not None and text.lstrip().upper().startswith(("SELECT ", "SHOW ")):
                found.append(text)
            if text is not None and text.startswith("pg_") and text.endswith("()"):
                found.append(f"SELECT {text}")  # lsn_fn in slots.py is spliced into a query
    return found


def test_every_sql_string_in_the_package_passes_the_guard():
    """What the tool sends must pass the guard, or a check would fail on a real server. The
    scenario matrix proves it per branch; this covers every literal, including branches no
    scenario reaches."""
    literals = _sql_literals_of_the_package()
    assert len(literals) >= 40  # the scan found the queries, not an empty list
    for sql in literals:
        check_sql(sql)
