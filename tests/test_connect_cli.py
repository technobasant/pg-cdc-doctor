"""`--connect-url` and `--connector` on the command line: wiring only, no network.

The REST client has its own tests (test_connect_rest.py); the checks have theirs (test_kconnect.py,
test_debezium_extras.py). Here `cli.run_check` is run with fake connections to see what it hands on.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fakes import FakeDb

from pg_cdc_doctor import cli
from pg_cdc_doctor.connect_rest import ConnectorView, ConnectSession
from pg_cdc_doctor.model import Context, Options

PG_CLASS = "io.debezium.connector.postgresql.PostgresConnector"


class Handle:
    def __init__(self, dbname="appdb"):
        self.conn = SimpleNamespace(
            info=SimpleNamespace(user="u", host="h", port=5432, dbname=dbname)
        )

    def close(self):
        pass


@pytest.fixture
def wired(monkeypatch):
    w = SimpleNamespace(connected=[], opened=[], contexts=[], kwargs=[], session=None)

    def connect(dsn, timeout_ms=None):
        w.connected.append(dsn)
        return Handle()

    def build_context(db, opts, **kwargs):
        w.kwargs.append(kwargs)
        ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
        ctx.scope = {"mode": "all-user-tables", "description": "all user tables: 0 table(s)"}
        w.contexts.append(ctx)
        return ctx

    def open_session(url, wanted, dbname):
        w.opened.append((url, wanted, dbname))
        view = ConnectorView(
            "orders",
            {"connector.class": PG_CLASS, "slot.name": "s", "lsn.flush.mode": "manual"},
            {},
        )
        w.session = ConnectSession(
            client=None, url=url, wanted=wanted, dbname=dbname, selected=[view],
            all_connectors={"orders": view},
        )  # fmt: skip
        return w.session

    monkeypatch.setattr(cli, "connect", connect)
    monkeypatch.setattr(cli, "build_context", build_context)
    monkeypatch.setattr(cli, "run_checks", lambda ctx: [])
    monkeypatch.setattr(cli.connect_rest, "open_session", open_session)
    return w


def test_connector_without_connect_url_is_a_usage_error_before_any_connection(wired, capsys):
    assert cli.main(["check", "--dsn", "d", "--connector", "orders"]) == 2
    assert "--connector needs --connect-url" in capsys.readouterr().err
    assert wired.connected == [] and wired.opened == []


def test_without_connect_url_no_session_is_built(wired):
    assert cli.main(["check", "--dsn", "d"]) == 0
    assert wired.opened == []
    assert wired.contexts[0].connect is None
    assert wired.kwargs[0]["debezium"] is None


def test_connect_url_opens_a_session_for_the_connected_database(wired):
    code = cli.main(
        ["check", "--dsn", "d", "--connect-url", "http://c:8083", "--connector", "orders"]
    )
    assert code == 0
    assert wired.opened == [("http://c:8083", "orders", "appdb")]
    assert wired.contexts[0].connect is wired.session


def test_the_live_config_feeds_the_debezium_checks(wired):
    cli.main(["check", "--dsn", "d", "--connect-url", "http://c:8083"])
    cfg = wired.kwargs[0]["debezium"]
    assert cfg is not None and cfg.source == "connect:orders"
    assert cfg.lsn_flush_mode == "manual"


def test_a_debezium_file_wins_over_the_live_config(wired, tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"connector.class": PG_CLASS, "slot.name": "from_file"}))
    cli.main(["check", "--dsn", "d", "--debezium", str(path), "--connect-url", "http://c:8083"])
    cfg = wired.kwargs[0]["debezium"]
    assert cfg.slot_name == "from_file" and cfg.source == "c.json"
    assert wired.contexts[0].connect is wired.session  # CDC080-083 still run


def test_a_url_with_credentials_is_reported_by_cdc080_and_never_printed(monkeypatch, capsys):
    # the real open_session: it refuses the URL without touching the network
    monkeypatch.setattr(cli, "connect", lambda dsn, timeout_ms=None: Handle())
    seen = []

    def build_context(db, opts, **kwargs):
        ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
        ctx.scope = {"mode": "all-user-tables", "description": "all user tables: 0 table(s)"}
        seen.append(ctx)
        return ctx

    monkeypatch.setattr(cli, "build_context", build_context)
    monkeypatch.setattr(cli, "run_checks", lambda ctx: [])
    code = cli.main(["check", "--dsn", "d", "--connect-url", "http://ops:pw-9911@c:8083"])
    out = capsys.readouterr()
    assert code == 0
    assert "pw-9911" not in out.out + out.err
    assert seen[0].connect is not None and not seen[0].connect.reachable
    assert "credentials" in seen[0].connect.error


def test_connect_scenarios_are_kept_apart_from_the_plain_ones():
    """The normal scenario jobs must never start a Kafka stack: load_scenarios() leaves the
    Connect scenarios out, load_scenarios(connect=True) returns only those."""
    import harness

    plain = {s.name for s in harness.load_scenarios()}
    connect = {s.name for s in harness.load_scenarios(connect=True)}
    assert plain and connect
    assert not plain & connect
    assert all(s.expect.get("connect") for s in harness.load_scenarios(connect=True))
    assert not any(s.expect.get("connect") for s in harness.load_scenarios())
    # the scenarios that prove CDC080-083 against a real worker are all in the Connect set
    for name in (
        "cdc080_connector_not_found",
        "cdc081_task_failed",
        "cdc082_offset_matches_slot",
        "cdc082_slot_recreated_gap",
        "cdc083_orphan_slot",
    ):
        assert name in connect
    assert "cdc080_connect_unreachable" in plain
