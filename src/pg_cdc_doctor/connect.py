"""Connection handling. The tool never writes: this module is where that is enforced."""

from __future__ import annotations

import os
import re
from typing import Any

import psycopg
from psycopg.rows import dict_row

APPLICATION_NAME = "pg-cdc-doctor"
DEFAULT_STATEMENT_TIMEOUT_MS = 10_000


class ConnectError(Exception):
    """Could not connect (exit code 2). The message never contains the password."""


class ReadOnlyViolation(Exception):
    """A statement other than SELECT or SHOW was about to be sent. This is a bug in the tool."""


_URL_USERINFO = re.compile(r"^(\s*postgres(?:ql)?://)([^/?#]*)@", re.IGNORECASE)
_URL_PARAM = re.compile(r"([?&](?:password|sslpassword)=)[^&#\s]*", re.IGNORECASE)
_KV_PASSWORD = re.compile(
    r"""(\b(?:password|sslpassword)\s*=\s*)('(?:\\.|[^'\\])*'|\S+)""", re.IGNORECASE
)


def mask_dsn(dsn: str) -> str:
    """Return the DSN with every password replaced by '***'. Works for URL and key=value forms."""
    if re.match(r"^\s*postgres(?:ql)?://", dsn, re.IGNORECASE):

        def _userinfo(m: re.Match[str]) -> str:
            user, sep, _ = m.group(2).partition(":")
            return f"{m.group(1)}{user}{':***' if sep else ''}@"

        return _URL_PARAM.sub(r"\1***", _URL_USERINFO.sub(_userinfo, dsn))
    return _KV_PASSWORD.sub(r"\1***", dsn)


def known_passwords(dsn: str | None) -> list[str]:
    """Passwords that could appear in an error message: the one in the DSN and PGPASSWORD."""
    found: list[str] = []
    if dsn:
        try:
            parsed = psycopg.conninfo.conninfo_to_dict(dsn)
            found += [str(parsed[k]) for k in ("password", "sslpassword") if parsed.get(k)]
        except psycopg.Error:
            pass
    if os.environ.get("PGPASSWORD"):
        found.append(os.environ["PGPASSWORD"])
    return [p for p in found if p]


def scrub(text: str, dsn: str | None) -> str:
    """Remove any known password and mask any DSN echoed inside an error message."""
    for pw in known_passwords(dsn):
        text = text.replace(pw, "***")
    return text


_ALLOWED_SQL = re.compile(r"^\s*(select|show)\b", re.IGNORECASE)

# A read-only transaction stops data and schema writes (SQLSTATE 25006) but PostgreSQL does not
# stop SELECT from calling functions that change cluster state: creating or dropping slots,
# ALTER SYSTEM's pg_reload_conf, terminating backends, assigning xids, and so on. The tool sends a
# fixed set of catalog queries and none of them call these; this list makes sure a future query
# cannot start to without a test failing.
_SIDE_EFFECT_FUNCTIONS = re.compile(
    r"""\b(
        pg_create_\w+ | pg_drop_\w+ | pg_copy_\w+ | pg_replication_slot_advance
        | pg_replication_origin_(?:create|drop|advance|session_\w+|xact_\w+)
        | pg_logical_emit_message | pg_logical_slot_(?:get|peek)_\w+
        | pg_terminate_backend | pg_cancel_backend | pg_reload_conf | pg_rotate_logfile
        | pg_switch_wal | pg_backup_(?:start|stop) | pg_(?:start|stop)_backup | pg_promote
        | pg_wal_replay_(?:pause|resume) | pg_stat_reset\w* | pg_advisory_\w*lock\w*
        | pg_current_xact_id | txid_current | nextval | setval | set_config
        | lo_(?:import|export|create|unlink|from_bytea|put) | lowrite | dblink\w*
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)


def check_sql(sql: str) -> str:
    """Return the statement without a trailing semicolon, or raise ReadOnlyViolation."""
    stripped = sql.strip().rstrip(";")
    if not _ALLOWED_SQL.match(stripped) or ";" in stripped:
        raise ReadOnlyViolation(f"refusing to run non-SELECT/SHOW statement: {sql[:60]!r}")
    hit = _SIDE_EFFECT_FUNCTIONS.search(stripped)
    if hit:
        raise ReadOnlyViolation(f"refusing to call {hit.group(1)}(): it changes server state")
    return stripped


class Db:
    """Thin wrapper that only sends a single SELECT or SHOW, and no state-changing function."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self.conn = conn

    def query(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        stripped = check_sql(sql)
        with self.conn.cursor() as cur:
            cur.execute(stripped, params)
            return list(cur.fetchall())

    def one(self, sql: str, params: Any = None) -> dict[str, Any]:
        rows = self.query(sql, params)
        return rows[0] if rows else {}

    def close(self) -> None:
        self.conn.close()


def connect(dsn: str | None = None, statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS) -> Db:
    """Connect from a DSN, or from the libpq PG* environment variables when dsn is empty.

    The session is made read-only before any check runs: default_transaction_read_only = on, so
    every transaction the session opens, including each autocommit statement, is read-only and
    PostgreSQL itself rejects data and schema writes with SQLSTATE 25006. A statement_timeout
    bounds every query. Functions that change cluster state without writing a table (slot
    creation, ALTER SYSTEM, ...) are not covered by that setting, so Db.query refuses them.
    """
    try:
        conn = psycopg.connect(
            dsn or "",
            application_name=APPLICATION_NAME,
            connect_timeout=10,
            autocommit=True,
            row_factory=dict_row,
        )
    except psycopg.Error as exc:
        raise ConnectError(scrub(str(exc).strip(), dsn)) from None
    try:
        with conn.cursor() as cur:
            # set_config is a plain SELECT, so the session setup is itself read-only.
            cur.execute(
                "SELECT set_config('default_transaction_read_only', 'on', false),"
                " set_config('statement_timeout', %s, false),"
                " set_config('lock_timeout', %s, false),"
                " set_config('application_name', %s, false)",
                (str(statement_timeout_ms), str(statement_timeout_ms), APPLICATION_NAME),
            )
            cur.execute("SHOW default_transaction_read_only")
            row = cur.fetchone()
            if row is None or row["default_transaction_read_only"] != "on":
                raise ConnectError("could not put the session into read-only mode; refusing to run")
    except psycopg.Error as exc:
        conn.close()
        raise ConnectError(scrub(str(exc).strip(), dsn)) from None
    return Db(conn)


def describe_target(db: Db) -> str:
    """user@host:port/dbname from the live connection. Never includes a password."""
    info = db.conn.info
    return f"{info.user}@{info.host}:{info.port}/{info.dbname}"
