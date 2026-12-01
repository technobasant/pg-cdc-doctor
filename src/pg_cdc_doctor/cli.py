"""Command line interface."""

from __future__ import annotations

import argparse
import os
import re
import sys

import psycopg

from . import connect_rest, debezium, fixsql, profiles
from ._version import __version__
from .checks import UsageError, build_context, run_checks, service
from .checks.catalog import CHECKS, docs_url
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
from .report import (
    Report,
    parse_ignore,
    render_json,
    render_markdown,
    render_prometheus,
    render_text,
    split_ignored,
)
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


def _ignore_spec(text: str) -> str:
    cid, subject = parse_ignore(text)
    if not re.fullmatch(r"CDC\d{3}", cid):
        raise argparse.ArgumentTypeError(f"expected ID or ID:SUBJECT (e.g. CDC030), got {text!r}")
    if cid not in CHECKS:
        raise argparse.ArgumentTypeError(f"{cid} is not a check ID (see docs/checks.md)")
    if subject is not None and not subject:
        raise argparse.ArgumentTypeError(f"{text!r}: the subject after ':' is empty")
    return f"{cid}:{subject}" if subject is not None else cid


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}") from None
    if not value >= 0:  # also rejects nan
        raise argparse.ArgumentTypeError(f"must be 0 or more seconds, got {text!r}")
    return value


FORMATS = ("text", "json", "markdown", "prometheus")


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
    c.add_argument(
        "--target-dsn",
        metavar="DSN",
        help="connection string of the subscriber (native logical replication): a second read-only "
        "connection, opened like --dsn. Password never printed.",
    )
    c.add_argument(
        "--consumer",
        metavar="NAME",
        choices=profiles.names(),
        default="generic",
        help="the CDC consumer the findings are judged for: "
        + ", ".join(profiles.names())
        + " (default: generic)",
    )
    c.add_argument(
        "--service",
        metavar="NAME",
        choices=[*sorted(service.LABELS), "none"],
        help="the managed service the server runs on, when detection misses it or is wrong: "
        + ", ".join(sorted(service.LABELS))
        + ", or none (detection is best-effort; Crunchy Bridge, DigitalOcean and Timescale "
        "cannot be detected)",
    )
    c.add_argument(
        "--connect-url",
        metavar="URL",
        help="Kafka Connect REST base URL: adds the connector checks CDC080-CDC083.",
    )
    c.add_argument(
        "--connector",
        metavar="NAME",
        help="connector name on the Kafka Connect cluster (with --connect-url)",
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
    c.add_argument(
        "--format",
        choices=list(FORMATS),
        default="text",
        help="report format: text, json, markdown (GitHub step summary, PR comment) or "
        "prometheus (node_exporter textfile collector, Pushgateway) (default: text)",
    )
    c.add_argument(
        "--json-out",
        metavar="FILE",
        help="also write the JSON report to FILE (replaces an existing file), whatever --format is",
    )
    c.add_argument(
        "--ignore",
        action="append",
        type=_ignore_spec,
        default=[],
        metavar="ID[:SUBJECT]",
        help="drop the findings of a check (CDC030) or only those about one subject "
        "(CDC030:public.orders) before the summary and exit code; repeatable. The report counts "
        "what was dropped.",
    )
    c.add_argument(
        "--fix-sql",
        metavar="FILE",
        help="write the SQL behind the findings to FILE for review (never run by this tool; "
        "refuses to overwrite an existing file)",
    )
    c.add_argument(
        "--sample",
        type=_seconds,
        default=0.0,
        metavar="SECONDS",
        help="watch slots for this long and report rates (default: 0, a point-in-time check)",
    )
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
    e = sub.add_parser(
        "explain",
        help="print what a check means",
        description="Print the name, area, severity, versions, meaning, reason and fix of a "
        "check, and its documentation link. Does not connect to a database.",
    )
    e.add_argument("check_id", metavar="CDCxxx", help="a check ID, e.g. CDC030")
    return p


def _open(dsn: str, flag: str, timeout_ms: int):
    """A second read-only connection; its errors name the flag."""
    try:
        return connect(dsn, timeout_ms)
    except ConnectError as exc:
        raise ConnectError(f"{flag}: {exc}") from None


def run_check(args: argparse.Namespace) -> tuple[Report, int]:
    opts = Options(
        publication=args.publication,
        tables=args.tables,
        slot=args.slot,
        max_retained_wal=args.max_retained_wal,
        long_xact_minutes=args.long_xact_minutes,
        consumer=args.consumer,
        ignore=tuple(args.ignore),
        sample_seconds=args.sample,
        connect_url=args.connect_url,
        connector=args.connector,
        service=args.service,
    )
    if args.connector and not args.connect_url:
        raise UsageError("--connector needs --connect-url")
    cfg = debezium.load(args.debezium) if args.debezium else None  # fail before connecting
    db = connect(args.dsn, args.statement_timeout)
    standby = None
    target = None
    try:
        standby_target = ""
        if args.standby_dsn:
            standby = _open(args.standby_dsn, "--standby-dsn", args.statement_timeout)
            standby_target = describe_target(standby)
        if args.target_dsn:
            target = _open(args.target_dsn, "--target-dsn", args.statement_timeout)
        session = None
        if args.connect_url:
            # The live connector config (source "connect:<name>") feeds CDC060-069 unless a
            # --debezium file was given; the session itself feeds CDC080-083.
            session = connect_rest.open_session(
                args.connect_url, args.connector, db.conn.info.dbname or ""
            )
            if cfg is None:
                cfg = session.config()
        ctx = build_context(
            db, opts, standby=standby, debezium=cfg, standby_target=standby_target, target=target
        )
        ctx.connect = session
        kept, ignored = split_ignored(run_checks(ctx), opts.ignore)
        report = Report(
            server_version=ctx.ver_str,
            scope=ctx.scope,
            findings=kept,
            target=describe_target(db),
            standby_target=standby_target,
            ignored=ignored,
        )
        slots = ctx.facts.get("runtime_slots")
        if slots:
            report.metrics["runtime_slots"] = list(slots)
        if args.fix_sql:
            report.fix_script = fixsql.render(kept, ctx, filename=args.fix_sql)
            if fixsql.has_target(kept):
                report.fix_script_target = fixsql.render(
                    kept, ctx, filename=fixsql.target_path(args.fix_sql), where="target"
                )
    finally:
        db.close()
        if standby is not None:
            standby.close()
        if target is not None:
            target.close()
    return report, report.exit_code(args.fail_on)


def _scrub_all(text: str, args: argparse.Namespace) -> str:
    for dsn in (args.dsn, args.standby_dsn, args.target_dsn):
        text = scrub(text, dsn)
    return text


def explain(check_id: str) -> int:
    cid = check_id.strip().upper()
    entry = CHECKS.get(cid)
    if entry is None:
        print(f"error: {check_id!r} is not a check ID (see docs/checks.md)", file=sys.stderr)
        return 2
    print(f"{cid}: {entry['name']}")
    for label, key in (
        ("area", "area"),
        ("severity", "severity"),
        ("versions", "versions"),
        ("what", "what"),
        ("why", "why"),
        ("fix", "fix"),
    ):
        print(f"{label}: {entry[key]}")
    url = docs_url(cid)
    if url:
        print(f"docs: {url}")
    return 0


def _write_fix_script(path: str, script: str) -> None:
    """Create the file, never overwrite one (mode "x" fails if it exists, even in a race)."""
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(script)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)  # argparse exits with 2 on usage errors
    if args.command == "explain":
        return explain(args.check_id)
    if args.fix_sql:
        # The subscriber's script only exists with --target-dsn (only native checks write one).
        paths = [args.fix_sql] + ([fixsql.target_path(args.fix_sql)] if args.target_dsn else [])
        for path in paths:
            if os.path.lexists(path):
                print(f"error: --fix-sql: {path} already exists; not overwriting", file=sys.stderr)
                return 2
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
    elif args.format == "markdown":
        sys.stdout.write(render_markdown(report, verbose=args.verbose))
    elif args.format == "prometheus":
        sys.stdout.write(render_prometheus(report))
    else:
        print(render_text(report, verbose=args.verbose))
    if args.json_out:
        try:
            with open(args.json_out, "w", encoding="utf-8") as fh:
                fh.write(render_json(report) + "\n")
        except OSError as exc:
            print(
                f"error: --json-out: cannot write {args.json_out}: {exc.strerror}", file=sys.stderr
            )
            return 2
    scripts = [(args.fix_sql, report.fix_script, "fix script")]
    if report.fix_script_target is not None:
        scripts.append(
            (fixsql.target_path(args.fix_sql), report.fix_script_target, "subscriber fix script")
        )
    for path, text, what in scripts:
        if text is None:
            continue
        try:
            _write_fix_script(path, text)
        except FileExistsError:
            print(f"error: --fix-sql: {path} already exists; not overwriting", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"error: --fix-sql: cannot write {path}: {exc.strerror}", file=sys.stderr)
            return 2
        print(f"{what} written to {path}", file=sys.stderr)
    return code


__all__ = ["build_parser", "main", "mask_dsn", "run_check"]
