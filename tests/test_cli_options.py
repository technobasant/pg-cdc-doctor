"""The 0.2 command line: new flags and errors, `explain`, --ignore and --fix-sql end to end."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fakes import FakeDb

from pg_cdc_doctor import cli, profiles
from pg_cdc_doctor.checks.catalog import CHECKS, docs_url
from pg_cdc_doctor.connect import ConnectError
from pg_cdc_doctor.connect_rest import ConnectSession
from pg_cdc_doctor.model import ON_TARGET, Context, Finding, Options

SECRET = "hunter2-very-secret"


def parse(*argv):
    return cli.build_parser().parse_args(["check", *argv])


# ------------------------------------------------------------------------------ parser values


def test_new_flag_defaults():
    a = parse()
    assert a.target_dsn is None
    assert a.consumer == "generic"
    assert a.connect_url is None and a.connector is None
    assert a.ignore == []
    assert a.fix_sql is None
    assert a.sample == 0.0
    assert a.format == "text"


def test_new_flag_values():
    a = parse(
        "--target-dsn", "postgresql://u@t/db",
        "--consumer", "generic",
        "--connect-url", "http://connect:8083",
        "--connector", "orders-cdc",
        "--fix-sql", "out.sql",
        "--sample", "2.5",
        "--format", "json",
    )  # fmt: skip
    assert a.target_dsn == "postgresql://u@t/db"
    assert a.connect_url == "http://connect:8083" and a.connector == "orders-cdc"
    assert a.fix_sql == "out.sql"
    assert a.sample == 2.5
    assert a.format == "json"


def test_format_offers_all_four_names():
    for name in ("text", "json", "markdown", "prometheus"):
        assert parse("--format", name).format == name


def test_ignore_is_repeatable_and_normalised():
    a = parse("--ignore", "CDC030", "--ignore", "cdc004:max_slot_wal_keep_size")
    assert a.ignore == ["CDC030", "CDC004:max_slot_wal_keep_size"]


def test_an_ignore_subject_may_contain_colons():
    assert parse("--ignore", "CDC041:pub:insert").ignore == ["CDC041:pub:insert"]


def test_consumer_choices_follow_the_profile_registry(monkeypatch):
    import dataclasses

    monkeypatch.setitem(
        profiles.PROFILES, "alpha", dataclasses.replace(profiles.GENERIC, name="alpha")
    )
    assert parse("--consumer", "alpha").consumer == "alpha"


# ----------------------------------------------------------------------------- parser errors


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--ignore", "banana"], "expected ID or ID:SUBJECT"),
        (["--ignore", "CDC30"], "expected ID or ID:SUBJECT"),
        (["--ignore", "CDC999"], "CDC999 is not a check ID"),
        (["--ignore", "CDC030:"], "the subject after ':' is empty"),
        (["--ignore", ""], "expected ID or ID:SUBJECT"),
        (["--sample", "abc"], "not a number of seconds"),
        (["--sample=-1"], "must be 0 or more seconds"),
        (["--sample", "nan"], "must be 0 or more seconds"),
        (["--consumer", "nope"], "invalid choice"),
    ],
)
def test_bad_values_are_usage_errors(argv, message, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["check", *argv])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_sample_zero_is_the_point_in_time_check():
    assert parse("--sample", "0").sample == 0.0


# ------------------------------------------------------------------------------------ explain


@pytest.fixture
def no_connect(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("explain must not connect")

    monkeypatch.setattr(cli, "connect", refuse)


def test_explain_prints_the_catalog_entry(no_connect, capsys):
    assert cli.main(["explain", "CDC030"]) == 0
    out = capsys.readouterr().out.splitlines()
    entry = CHECKS["CDC030"]
    assert out[0] == f"CDC030: {entry['name']}"
    for label in ("area", "severity", "versions", "what", "why", "fix"):
        key = label
        assert f"{label}: {entry[key]}" in out
    assert f"docs: {docs_url('CDC030')}" in out


def test_explain_accepts_lower_case_and_spaces(no_connect, capsys):
    assert cli.main(["explain", " cdc030 "]) == 0
    assert capsys.readouterr().out.startswith("CDC030: ")


def test_explain_unknown_id_exits_2_on_stderr(no_connect, capsys):
    assert cli.main(["explain", "CDC999"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "'CDC999' is not a check ID" in captured.err


def test_explain_without_an_id_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["explain"])
    assert exc.value.code == 2


@pytest.mark.parametrize("cid", sorted(CHECKS))
def test_explain_works_for_every_catalog_entry(cid, capsys):
    assert cli.main(["explain", cid]) == 0
    assert capsys.readouterr().out.startswith(f"{cid}: ")


def test_explain_leaves_the_docs_line_out_when_there_is_no_page(monkeypatch, capsys):
    monkeypatch.setattr(cli, "docs_url", lambda cid: "")
    assert cli.main(["explain", "CDC030"]) == 0
    assert "docs:" not in capsys.readouterr().out


# ------------------------------------------------------------------------- end to end, faked


class FakeConn:
    info = SimpleNamespace(user="u", host="h", port=5432, dbname="db")


class FakeHandle:
    """What cli.connect returns: closable, with the .conn.info describe_target reads."""

    def __init__(self, dsn=""):
        self.dsn = dsn
        self.conn = FakeConn()
        self.closed = False

    def close(self):
        self.closed = True


def make_context():
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    ctx.scope = {"mode": "all-user-tables", "description": "all user tables: 1 table(s)"}
    return ctx


def fnd(cid, severity, subject="", sql=(), kind="", title=None):
    return Finding(
        cid,
        severity,
        title or f"{cid} title",
        subject=subject,
        area="tables",
        fix_sql=tuple(sql),
        fix_kind=kind,
    )


@pytest.fixture
def world(monkeypatch):
    """Fake connections, context and checks; returns a namespace to inspect what was used."""
    w = SimpleNamespace(
        opened=[], handles=[], findings=[], seen_opts=None, seen_kwargs=None, connect_error=None
    )

    def connect(dsn, timeout_ms=None):
        if w.connect_error and w.connect_error[0] == dsn:
            raise ConnectError(w.connect_error[1])
        h = FakeHandle(dsn)
        w.opened.append((dsn, timeout_ms))
        w.handles.append(h)
        return h

    def build_context(db, opts, **kwargs):
        w.seen_opts, w.seen_kwargs = opts, kwargs
        return make_context()

    monkeypatch.setattr(cli, "connect", connect)
    monkeypatch.setattr(cli, "build_context", build_context)
    monkeypatch.setattr(cli, "run_checks", lambda ctx: list(w.findings))
    # --connect-url would open a real HTTP connection: hand back an unreachable session instead
    monkeypatch.setattr(
        cli.connect_rest,
        "open_session",
        lambda url, wanted, dbname: ConnectSession(
            client=None, url=url, wanted=wanted, dbname=dbname, error="stub"
        ),
    )
    return w


def test_the_new_options_reach_build_context(world):
    code = cli.main(
        [
            "check", "--dsn", "d", "--consumer", "generic", "--ignore", "CDC004",
            "--sample", "1.5", "--connect-url", "http://c:8083", "--connector", "x",
        ]
    )  # fmt: skip
    assert code == 0
    o = world.seen_opts
    assert o.consumer == "generic"
    assert o.ignore == ("CDC004",)
    assert o.sample_seconds == 1.5
    assert o.connect_url == "http://c:8083" and o.connector == "x"


def test_ignore_drops_a_check_before_the_summary_and_exit_code(world, capsys):
    world.findings = [fnd("CDC030", "fail", "public.a"), fnd("CDC004", "warn", "max_slot")]
    assert cli.main(["check", "--dsn", "d"]) == 1
    capsys.readouterr()
    assert cli.main(["check", "--dsn", "d", "--ignore", "CDC030"]) == 0
    out = capsys.readouterr().out
    assert "CDC030" not in out
    assert "1 finding(s) ignored by --ignore" in out
    assert out.rstrip().endswith("summary: 0 fail, 1 warn, 0 info")


def test_ignore_with_a_subject_drops_only_that_subject(world, capsys):
    world.findings = [fnd("CDC030", "fail", "public.a"), fnd("CDC030", "fail", "public.b")]
    assert cli.main(["check", "--dsn", "d", "--ignore", "CDC030:public.a"]) == 1
    out = capsys.readouterr().out
    assert "public.a" not in out and "public.b" in out
    assert "summary: 1 fail" in out


def test_ignoring_everything_exits_0(world, capsys):
    world.findings = [fnd("CDC030", "fail", "public.a")]
    assert cli.main(["check", "--dsn", "d", "--ignore", "CDC030:public.a"]) == 0


def test_ignore_is_listed_in_json_and_the_summary_excludes_it(world, capsys):
    world.findings = [fnd("CDC030", "fail", "public.a"), fnd("CDC004", "warn", "max_slot")]
    assert cli.main(["check", "--dsn", "d", "--format", "json", "--ignore", "CDC004"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ignored"] == [{"id": "CDC004", "subject": "max_slot", "severity": "warn"}]
    assert data["summary"] == {"fail": 1, "warn": 0, "info": 0}
    assert [f["id"] for f in data["findings"]] == ["CDC030"]


def test_json_ignored_is_an_empty_list_without_the_flag(world, capsys):
    world.findings = [fnd("CDC030", "fail", "public.a")]
    cli.main(["check", "--dsn", "d", "--format", "json"])
    assert json.loads(capsys.readouterr().out)["ignored"] == []


def test_a_repeated_ignore_applies_every_spec(world, capsys):
    world.findings = [fnd("CDC030", "fail", "a"), fnd("CDC004", "warn"), fnd("CDC031", "warn")]
    cli.main(["check", "--dsn", "d", "--ignore", "CDC030", "--ignore", "CDC004"])
    out = capsys.readouterr().out
    assert "2 finding(s) ignored" in out and "CDC031" in out


# ------------------------------------------------------------------------------- --target-dsn


def test_target_dsn_is_opened_like_standby_dsn_and_closed(world):
    code = cli.main(
        [
            "check", "--dsn", "src", "--standby-dsn", "stby", "--target-dsn", "tgt",
            "--statement-timeout", "3s",
        ]
    )  # fmt: skip
    assert code == 0
    assert world.opened == [("src", 3000), ("stby", 3000), ("tgt", 3000)]
    assert all(h.closed for h in world.handles)
    assert world.seen_kwargs["target"] is world.handles[2]
    assert world.seen_kwargs["standby"] is world.handles[1]


def test_without_target_dsn_no_target_is_passed(world):
    cli.main(["check", "--dsn", "src"])
    assert world.seen_kwargs["target"] is None
    assert len(world.opened) == 1


def test_a_target_connection_failure_names_the_flag_and_hides_the_password(world, capsys):
    tgt = f"postgresql://cdc:{SECRET}@tgt:5432/app"
    world.connect_error = (tgt, f"connection to tgt refused for {SECRET}")
    assert cli.main(["check", "--dsn", "src", "--target-dsn", tgt]) == 2
    err = capsys.readouterr().err
    assert "could not connect: --target-dsn: " in err
    assert SECRET not in err
    assert world.handles[0].closed  # the primary connection is closed on the way out


def test_a_standby_connection_failure_still_names_its_flag(world, capsys):
    world.connect_error = ("stby", "nope")
    assert cli.main(["check", "--dsn", "src", "--standby-dsn", "stby"]) == 2
    assert "--standby-dsn: nope" in capsys.readouterr().err


# --------------------------------------------------------------------------------- --fix-sql


def test_fix_sql_writes_the_script_and_reports_the_path_on_stderr(world, tmp_path, capsys):
    path = tmp_path / "fix.sql"
    world.findings = [
        fnd("CDC030", "fail", "public.a", ["ALTER TABLE public.a REPLICA IDENTITY FULL;"], "online")
    ]
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 1
    captured = capsys.readouterr()
    script = path.read_text()
    assert "ALTER TABLE public.a REPLICA IDENTITY FULL;" in script
    assert f"-f {path}" in script or f"-f '{path}'" in script
    assert f"fix script written to {path}" in captured.err
    assert "fix script written" not in captured.out


def test_fix_sql_leaves_stdout_the_report_only(world, tmp_path, capsys):
    world.findings = [fnd("CDC030", "fail", "a", ["SELECT 1;"], "online")]
    cli.main(["check", "--dsn", "d", "--format", "json", "--fix-sql", str(tmp_path / "f.sql")])
    json.loads(capsys.readouterr().out)  # still pure JSON


def test_fix_sql_refuses_an_existing_file_before_connecting(world, tmp_path, capsys):
    path = tmp_path / "fix.sql"
    path.write_text("keep me")
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 2
    assert "already exists; not overwriting" in capsys.readouterr().err
    assert path.read_text() == "keep me"
    assert world.opened == []


def test_fix_sql_writes_subscriber_statements_to_a_second_file(world, tmp_path, capsys):
    path = tmp_path / "fix.sql"
    sub = f"{ON_TARGET}\nALTER SUBSCRIPTION s ENABLE;"
    world.findings = [
        fnd("CDC030", "fail", "a", ["ALTER TABLE public.a REPLICA IDENTITY FULL;"], "online"),
        fnd("CDC078", "warn", "s", [sub], "online"),
    ]
    cli.main(["check", "--dsn", "d", "--target-dsn", "t", "--fix-sql", str(path)])
    err = capsys.readouterr().err
    second = tmp_path / "fix.target.sql"
    assert "ALTER SUBSCRIPTION" not in path.read_text()
    assert "ALTER SUBSCRIPTION s ENABLE;" in second.read_text()
    assert f"subscriber fix script written to {second}" in err


def test_fix_sql_refuses_an_existing_subscriber_file_before_connecting(world, tmp_path, capsys):
    path = tmp_path / "fix.sql"
    (tmp_path / "fix.target.sql").write_text("keep me")
    assert cli.main(["check", "--dsn", "d", "--target-dsn", "t", "--fix-sql", str(path)]) == 2
    assert "fix.target.sql already exists" in capsys.readouterr().err
    assert world.opened == []
    assert not path.exists()


def test_fix_sql_refuses_a_dangling_symlink(world, tmp_path, capsys):
    link = tmp_path / "fix.sql"
    link.symlink_to(tmp_path / "elsewhere.sql")
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(link)]) == 2
    assert not (tmp_path / "elsewhere.sql").exists()


def test_fix_sql_race_does_not_overwrite(world, tmp_path, monkeypatch, capsys):
    """The file appears between the pre-check and the write: mode 'x' still refuses."""
    path = tmp_path / "fix.sql"
    real = cli.run_check

    def run_then_create(args):
        out = real(args)
        path.write_text("someone else's file")
        return out

    monkeypatch.setattr(cli, "run_check", run_then_create)
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 2
    assert "already exists; not overwriting" in capsys.readouterr().err
    assert path.read_text() == "someone else's file"


def test_fix_sql_in_a_missing_directory_exits_2_with_the_reason(world, tmp_path, capsys):
    path = tmp_path / "no" / "such" / "fix.sql"
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 2
    assert "cannot write" in capsys.readouterr().err


def test_the_script_has_no_sql_of_ignored_findings(world, tmp_path):
    path = tmp_path / "fix.sql"
    world.findings = [
        fnd(
            "CDC030", "fail", "public.a", ["ALTER TABLE public.a REPLICA IDENTITY FULL;"], "online"
        ),
        fnd(
            "CDC031", "warn", "public.b", ["ALTER TABLE public.b REPLICA IDENTITY FULL;"], "online"
        ),
    ]
    cli.main(["check", "--dsn", "d", "--ignore", "CDC031", "--fix-sql", str(path)])
    script = path.read_text()
    assert "public.a" in script and "public.b" not in script


def test_a_run_without_sql_still_writes_the_nothing_to_run_script(world, tmp_path):
    path = tmp_path / "fix.sql"
    world.findings = [fnd("CDC004", "warn", "max_slot")]
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 0
    assert "-- Nothing to run" in path.read_text()


def test_no_fix_sql_flag_means_no_script_is_rendered(world, monkeypatch):
    monkeypatch.setattr(
        cli.fixsql, "render", lambda *a, **k: pytest.fail("render must not run without --fix-sql")
    )
    world.findings = [fnd("CDC030", "fail", "a", ["SELECT 1;"], "online")]
    assert cli.main(["check", "--dsn", "d"]) == 1


def test_no_script_file_when_the_connection_fails(tmp_path, monkeypatch, capsys):
    def boom(*a, **k):
        raise ConnectError("refused")

    monkeypatch.setattr(cli, "connect", boom)
    path = tmp_path / "fix.sql"
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(path)]) == 2
    assert not path.exists()


def test_the_exit_code_is_the_report_code_when_the_script_is_written(world, tmp_path):
    world.findings = [fnd("CDC004", "warn", "max_slot")]
    assert cli.main(["check", "--dsn", "d", "--fix-sql", str(tmp_path / "a.sql")]) == 0
    assert (
        cli.main(["check", "--dsn", "d", "--fail-on", "warn", "--fix-sql", str(tmp_path / "b.sql")])
        == 1
    )
