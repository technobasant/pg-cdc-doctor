"""Regressions for the 0.2 pre-release review: names in comments, translated ALTER SYSTEM under a
note, credentials in --connect-url, JSON secrets in remote text, quote_ident and a newline."""

from __future__ import annotations

from fakes import FakeDb

from pg_cdc_doctor import fixsql
from pg_cdc_doctor.checks import service
from pg_cdc_doctor.connect_rest import ConnectorView, open_session, redact, strip_userinfo
from pg_cdc_doctor.model import ON_TARGET, Context, Finding, Options
from pg_cdc_doctor.util import quote_ident


def ctx(svc=None):
    c = Context(FakeDb([]), 170007, "17.7", Options(), {})
    c.service = svc
    return c


def active_lines(text):
    return [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("--")]


def test_a_subject_with_a_newline_stays_inside_its_comment():
    sub = "s1\nDROP TABLE accounts;"
    f = Finding(
        "CDC078", "warn", "t", subject=sub, fix_sql=(f"{ON_TARGET}\nSELECT 1;",), fix_kind="online"
    )
    out = fixsql.render([f], ctx(), where="target")
    assert active_lines(out) == ["SELECT 1;"]


def test_alter_system_under_a_note_is_still_translated():
    stmt = (
        "-- CDC027: a note above the statement\nALTER SYSTEM SET max_slot_wal_keep_size = '50GB';"
    )
    out = service.translate_fix(ctx("rds"), stmt)
    assert active_lines(out) == []
    assert out.splitlines()[0] == "-- CDC027: a note above the statement"
    assert "instead of: ALTER SYSTEM SET max_slot_wal_keep_size = '50GB';" in out


def test_alter_system_under_a_note_is_left_alone_without_a_service():
    stmt = "-- note\nALTER SYSTEM SET wal_level = 'logical';"
    assert service.translate_fix(ctx(None), stmt) == stmt


def test_credentials_in_the_connect_url_never_reach_the_session_url():
    s = open_session("http://user:hunter2@connect.example:8083/", None, "app")
    assert not s.reachable
    assert "hunter2" not in s.url and "user" not in s.url
    assert "hunter2" not in (s.error or "")


def test_strip_userinfo():
    assert strip_userinfo("https://u:p@h:8083/x?q=1") == "https://h:8083/x"
    assert strip_userinfo("http://h:8083") == "http://h:8083"


def test_redact_hides_json_and_key_value_secrets():
    text = '{"database.password":"a b\\"c","x":1} password=abc, token: t1'
    out = redact(text)
    assert "a b" not in out and "abc" not in out and "t1" not in out
    assert '"x":1' in out


def test_connector_view_repr_has_no_config():
    v = ConnectorView("c", {"database.password": "hunter2"}, {})
    assert "hunter2" not in repr(v)


def test_quote_ident_quotes_a_trailing_newline():
    assert quote_ident("foo\n") == '"foo\n"'
    assert quote_ident("foo") == "foo"
