from __future__ import annotations

import argparse
import json

import pytest

from pg_cdc_doctor import cli
from pg_cdc_doctor.connect import ConnectError
from pg_cdc_doctor.model import Finding
from pg_cdc_doctor.report import Report

SECRET = "hunter2-very-secret"


def test_parse_tables():
    assert cli.parse_tables("a.b, c.d") == (("a", "b"), ("c", "d"))
    assert cli.parse_tables("orders") == (("public", "orders"),)
    assert cli.parse_tables("a.b,,c.d") == (("a", "b"), ("c", "d"))


@pytest.mark.parametrize("text", ["", ",", '"A".b', "a.b.c", ".t", "s."])
def test_parse_tables_rejects(text):
    with pytest.raises(argparse.ArgumentTypeError):
        cli.parse_tables(text)


def test_parser_defaults():
    a = cli.build_parser().parse_args(["check"])
    assert a.format == "text"
    assert a.fail_on == "fail"
    assert a.max_retained_wal == 5 * 1024**3
    assert a.long_xact_minutes == 15.0
    assert a.statement_timeout == 10_000
    assert a.dsn is None and a.publication is None and a.tables is None and a.slot is None


def test_parser_values():
    a = cli.build_parser().parse_args(
        ["check", "--max-retained-wal", "500MB", "--statement-timeout", "2s", "--tables", "s.t"]
    )
    assert a.max_retained_wal == 500 * 1024**2
    assert a.statement_timeout == 2000
    assert a.tables == (("s", "t"),)


@pytest.mark.parametrize(
    "argv",
    [[], ["check", "--format", "xml"], ["check", "--max-retained-wal", "lots"], ["bogus"]],
)
def test_usage_errors_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


def fake_run(findings, fail_on="fail"):
    report = Report(
        server_version="16.4",
        scope={"description": "scope"},
        findings=findings,
        target="u@h:5432/db",
    )
    return lambda args: (report, report.exit_code(args.fail_on))


def test_main_exit_codes(monkeypatch, capsys):
    warn = Finding("CDC004", "warn", "unbounded", area="server")
    monkeypatch.setattr(cli, "run_check", fake_run([warn]))
    assert cli.main(["check"]) == 0
    assert cli.main(["check", "--fail-on", "warn"]) == 1
    monkeypatch.setattr(cli, "run_check", fake_run([Finding("CDC030", "fail", "no pk")]))
    assert cli.main(["check"]) == 1
    monkeypatch.setattr(cli, "run_check", fake_run([]))
    assert cli.main(["check", "--fail-on", "warn"]) == 0


def test_main_json_output(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_check", fake_run([Finding("CDC030", "fail", "no pk")]))
    assert cli.main(["check", "--format", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"] == {"fail": 1, "warn": 0, "info": 0}


def test_connect_error_is_exit_2(monkeypatch, capsys):
    def boom(args):
        raise ConnectError("connection refused")

    monkeypatch.setattr(cli, "run_check", boom)
    assert cli.main(["check"]) == 2
    assert "connection refused" in capsys.readouterr().err


def test_unreachable_server_exits_2_and_never_prints_the_password(capsys, monkeypatch):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    code = cli.main(["check", "--dsn", f"postgresql://cdc:{SECRET}@127.0.0.1:1/app"])
    captured = capsys.readouterr()
    assert code == 2
    assert SECRET not in captured.err
    assert SECRET not in captured.out
    assert "could not connect" in captured.err


def test_key_value_dsn_password_not_printed_either(capsys, monkeypatch):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    code = cli.main(["check", "--dsn", f"host=127.0.0.1 port=1 user=cdc password={SECRET}"])
    captured = capsys.readouterr()
    assert code == 2
    assert SECRET not in captured.err + captured.out
