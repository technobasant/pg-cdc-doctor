"""Command line interface."""

from __future__ import annotations

import argparse
import sys

import psycopg

from . import debezium
from ._version import __version__
from .checks import UsageError, build_context, run_checks
from .connect import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    ConnectError,
    ReadOnlyViolation,
    connect,
    describe_target,
    mask_dsn,
    scrub,
)
from .model import Options
from .report import Report, render_json, render_text
from .util import parse_duration_ms, parse_size


def _size(text: str) -> int:
    try:
        return parse_size(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _duration(text: str) -> int:
    try:
        return parse_duration_ms(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def parse_tables(text: str) -> tuple[tuple[str, str], ...]:
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if '"' in part:
            raise argparse.ArgumentTypeError("quoted identifiers are not supported in --tables")
        schema, dot, name = part.partition(".")
        if not dot:
            schema, name = "public", part
        if not schema or not name or "." in name:
            raise argparse.ArgumentTypeError(f"expected schema.table, got {part!r}")
        out.append((schema, name))
    if not out:
        raise argparse.ArgumentTypeError("--tables is empty")
    return tuple(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pg-cdc-doctor",
        description="Read-only check of whether a PostgreSQL database is ready for "
        "logical-replication CDC (Debezium or any pgoutput consumer).",
    )
    p.add_argument("--version", action="version", version=f"pg-cdc-doctor {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser(
        "check",
        help="run the checks",
        description="Connects read-only (default_transaction_read_only = on) and only runs "
        "SELECT and SHOW against catalogs and statistics views.",
    )
    c.add_argument(
        "--dsn",
        help="connection string; when omitted the libpq PG* environment variables are used. "
        "Passwords are never printed.",
    )
    c.add_argument(
        "--standby-dsn",
        metavar="DSN",
        help="connection string of a physical standby of --dsn (PostgreSQL 17 or later): adds the "
        "slot-synchronization checks CDC055-CDC059. Same read-only rules, password never printed.",
    )
    c.add_argument(
        "--debezium",
        metavar="FILE",
        help="Debezium PostgreSQL connector configuration (Kafka Connect JSON, flat JSON or "
        ".properties): adds the checks CDC060-CDC066 and takes the tables, publication and slot "
        "from it. database.password and any other key containing 'password' or 'secret' are "
        "never printed.",
    )
    c.add_argument("--publication", metavar="NAME", help="publication the consumer will use")
    c.add_argument(
        "--tables",
        type=parse_tables,
        metavar="schema.t1,schema.t2",
        help="tables the consumer captures; with --publication each is also checked to be in it "
        "(CDC044). Cannot be combined with --debezium.",
    )
    c.add_argument("--slot", metavar="NAME", help="replication slot the consumer will use")
    c.add_argument("--format", choices=["text", "json"], default="text")
    c.add_argument(
        "--fail-on",
        choices=["fail", "warn"],
        default="fail",
        help="exit 1 when a finding at or above this severity exists (default: fail)",
    )
    c.add_argument(
        "--max-retained-wal",
        type=_size,
        default=5 * 1024**3,
        metavar="SIZE",
        help="CDC022 threshold for WAL retained by a slot (default: 5GB)",
    )
    c.add_argument(
        "--long-xact-minutes",
        type=float,
        default=15.0,
        metavar="MIN",
        help="CDC009 threshold for open transactions (default: 15)",
    )
    c.add_argument(
        "--statement-timeout",
        type=_duration,
        default=DEFAULT_STATEMENT_TIMEOUT_MS,
        metavar="DURATION",
        help="per-statement timeout, e.g. 10s or 500ms (default: 10s)",
    )
    c.add_argument("-v", "--verbose", action="store_true", help="text format: also print details")
    return p


def run_check(args: argparse.Namespace) -> tuple[Report, int]:
    opts = Options(
        publication=args.publication,
        tables=args.tables,
        slot=args.slot,
        max_retained_wal=args.max_retained_wal,
        long_xact_minutes=args.long_xact_minutes,
    )
    cfg = debezium.load(args.debezium) if args.debezium else None  # fail before connecting
    db = connect(args.dsn, args.statement_timeout)
    standby = None
    try:
        standby_target = ""
        if args.standby_dsn:
            try:
                standby = connect(args.standby_dsn, args.statement_timeout)
            except ConnectError as exc:
                raise ConnectError(f"--standby-dsn: {exc}") from None
            standby_target = describe_target(standby)
        ctx = build_context(db, opts, standby=standby, debezium=cfg, standby_target=standby_target)
        findings = run_checks(ctx)
        report = Report(
            server_version=ctx.ver_str,
            scope=ctx.scope,
            findings=findings,
            target=describe_target(db),
            standby_target=standby_target,
        )
    finally:
        db.close()
        if standby is not None:
            standby.close()
    return report, report.exit_code(args.fail_on)


def _scrub_all(text: str, args: argparse.Namespace) -> str:
    return scrub(scrub(text, args.dsn), args.standby_dsn)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)  # argparse exits with 2 on usage errors
    try:
        report, code = run_check(args)
    except ConnectError as exc:
        print(f"error: could not connect: {_scrub_all(str(exc), args)}", file=sys.stderr)
        return 2
    except (UsageError, debezium.ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except psycopg.errors.QueryCanceled:
        print(
            "error: a query hit the statement timeout; raise --statement-timeout",
            file=sys.stderr,
        )
        return 2
    except psycopg.Error as exc:
        print(f"error: {_scrub_all(str(exc).strip(), args)}", file=sys.stderr)
        return 2
    except ReadOnlyViolation as exc:  # pragma: no cover - a bug guard
        print(f"internal error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(render_json(report))
    else:
        print(render_text(report, verbose=args.verbose))
    return code


__all__ = ["build_parser", "main", "mask_dsn", "run_check"]
