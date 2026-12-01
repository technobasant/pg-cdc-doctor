"""How --debezium and --standby-dsn combine with the other options, and the CLI around them."""

from __future__ import annotations

import pytest
from fakes import FakeDb

from pg_cdc_doctor import checks, cli
from pg_cdc_doctor.checks import UsageError
from pg_cdc_doctor.debezium import DebeziumConfig
from pg_cdc_doctor.model import Context, Options
from pg_cdc_doctor.report import Report

SECRET = "DBZ-SECRET-9f3a71"


def cfg(**props: str) -> DebeziumConfig:
    return DebeziumConfig(props=props, source="c.json")


# -------------------------------------------------------------------- --debezium with the flags


def test_tables_and_debezium_conflict():
    with pytest.raises(UsageError, match="--tables cannot be combined"):
        checks._apply_debezium_options(Options(tables=(("public", "t"),)), cfg())


def test_publication_flag_must_agree_with_the_file():
    c = cfg(**{"publication.name": "my_pub"})
    with pytest.raises(UsageError, match="--publication 'other' differs"):
        checks._apply_debezium_options(Options(publication="other"), c)
    out = checks._apply_debezium_options(Options(publication="my_pub"), c)
    assert out.publication is None or out.publication == "my_pub"


def test_slot_flag_must_agree_with_the_file():
    c = cfg(**{"slot.name": "dbz"})
    with pytest.raises(UsageError, match="--slot 'x' differs"):
        checks._apply_debezium_options(Options(slot="x"), c)
    assert checks._apply_debezium_options(Options(slot="dbz"), c).slot is None


def test_defaults_are_the_effective_values_when_the_file_is_silent():
    with pytest.raises(UsageError, match="'dbz_publication'"):
        checks._apply_debezium_options(Options(publication="x"), cfg())
    with pytest.raises(UsageError, match="'debezium'"):
        checks._apply_debezium_options(Options(slot="x"), cfg())


def test_the_file_decides_the_publication_for_pgoutput_only():
    pg = cfg(**{"plugin.name": "pgoutput", "publication.name": "p1"})
    assert checks._apply_debezium_options(Options(), pg).publication == "p1"
    other = cfg(**{"plugin.name": "decoderbufs", "publication.name": "p1"})
    assert checks._apply_debezium_options(Options(), other).publication is None
    assert checks._apply_debezium_options(Options(), cfg()).publication is None  # default plugin


# ---------------------------------------------------------------------------- --standby-dsn


def primary_ctx(sysid="111"):
    db = FakeDb([("pg_control_system", [{"s": sysid}])])
    return Context(db, 170007, "17.7", Options(), {})


def standby(*, recovery=True, version=170007, sysid="111"):
    return FakeDb(
        [
            ("pg_is_in_recovery", [{"r": recovery}]),
            ("server_version_num", [{"n": version}]),
            ("pg_control_system", [{"s": sysid}]),
        ]
    )


def test_a_matching_standby_is_attached():
    ctx = primary_ctx()
    sb = standby()
    checks._attach_standby(ctx, sb, "u@standby:5432/postgres")
    assert ctx.standby is sb and ctx.standby_target == "u@standby:5432/postgres"


def test_a_server_that_is_not_in_recovery_is_refused():
    ctx = primary_ctx()
    with pytest.raises(UsageError, match="not in recovery"):
        checks._attach_standby(ctx, standby(recovery=False), "t")
    assert ctx.standby is None


def test_a_standby_before_17_is_refused():
    with pytest.raises(UsageError, match="PostgreSQL 16"):
        checks._attach_standby(primary_ctx(), standby(version=160004), "t")


def test_a_different_system_identifier_is_refused():
    with pytest.raises(UsageError, match="different system identifier"):
        checks._attach_standby(primary_ctx("111"), standby(sysid="222"), "t")


def test_an_unreadable_system_identifier_does_not_block():
    import psycopg

    def boom(_params):
        raise psycopg.errors.InsufficientPrivilege("denied")

    ctx = primary_ctx()
    ctx.db = FakeDb([("pg_control_system", boom)])
    checks._attach_standby(ctx, standby(), "t")
    assert ctx.standby is not None


# ------------------------------------------------------------------------------------ CLI


def test_a_bad_debezium_file_exits_2_before_connecting(tmp_path, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "connect", lambda *a, **k: called.append(a))
    bad = tmp_path / "c.json"
    bad.write_text('{"database.password": "' + SECRET + '", "slot.name": ')
    assert cli.main(["check", "--debezium", str(bad)]) == 2
    captured = capsys.readouterr()
    assert called == []
    assert SECRET not in captured.err + captured.out
    assert "not valid JSON" in captured.err


def test_a_missing_debezium_file_exits_2(tmp_path, capsys):
    assert cli.main(["check", "--debezium", str(tmp_path / "nope.json")]) == 2
    assert "cannot read --debezium file" in capsys.readouterr().err


def test_a_usage_error_from_the_checks_exits_2(monkeypatch, capsys):
    def boom(args):
        raise UsageError("--standby-dsn: that server is not in recovery")

    monkeypatch.setattr(cli, "run_check", boom)
    assert cli.main(["check", "--standby-dsn", "host=h"]) == 2
    assert "not in recovery" in capsys.readouterr().err


def test_unreachable_standby_never_prints_either_password(monkeypatch, capsys):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    standby_secret = "standby-pw-5521"
    monkeypatch.setattr(cli, "connect", _first_ok_then_refuse)
    code = cli.main(
        [
            "check",
            "--dsn",
            f"postgresql://cdc:{SECRET}@127.0.0.1:1/app",
            "--standby-dsn",
            f"host=127.0.0.1 port=1 user=cdc password={standby_secret}",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert standby_secret not in captured.err + captured.out
    assert SECRET not in captured.err + captured.out
    assert "--standby-dsn" in captured.err


class _Closeable:
    def close(self):
        pass


_calls = {"n": 0}


def _first_ok_then_refuse(dsn, timeout):
    from pg_cdc_doctor.connect import ConnectError

    _calls["n"] += 1
    if _calls["n"] % 2 == 1:
        return _Closeable()
    raise ConnectError(f"connection to {dsn} refused")


def test_report_names_the_standby(monkeypatch, capsys):
    report = Report(
        server_version="17.7",
        scope={"description": "scope"},
        findings=[],
        target="u@primary:5432/db",
        standby_target="u@standby:5432/postgres",
    )
    monkeypatch.setattr(cli, "run_check", lambda args: (report, 0))
    assert cli.main(["check", "--standby-dsn", "host=h"]) == 0
    assert "standby: u@standby:5432/postgres" in capsys.readouterr().out
