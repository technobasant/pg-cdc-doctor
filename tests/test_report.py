from __future__ import annotations

import json

import pytest

from pg_cdc_doctor.model import Finding
from pg_cdc_doctor.report import (
    Report,
    parse_ignore,
    render_json,
    render_text,
    split_ignored,
)


def f(cid, sev, subject="", area="tables", title="t", detail="d", fix="x"):
    return Finding(cid, sev, title, detail, fix, "https://example.test/doc", subject, area)


def make(*findings):
    return Report(
        server_version="16.4",
        scope={"mode": "all-user-tables", "description": "all user tables: 2 table(s)"},
        findings=list(findings),
        target="u@h:5432/db",
    )


def test_summary_counts_ignore_ok():
    r = make(f("CDC001", "ok"), f("CDC030", "fail"), f("CDC004", "warn"), f("CDC032", "info"))
    assert r.summary() == {"fail": 1, "warn": 1, "info": 1}


@pytest.mark.parametrize(
    ("findings", "fail_on", "code"),
    [
        ([], "fail", 0),
        ([f("A", "ok")], "warn", 0),
        ([f("A", "info")], "warn", 0),
        ([f("A", "warn")], "fail", 0),
        ([f("A", "warn")], "warn", 1),
        ([f("A", "fail")], "fail", 1),
        ([f("A", "fail")], "warn", 1),
        ([f("A", "info"), f("B", "warn"), f("C", "fail")], "fail", 1),
    ],
)
def test_exit_code(findings, fail_on, code):
    assert make(*findings).exit_code(fail_on) == code


def test_json_shape():
    r = make(
        f("CDC030", "fail", "public.t"), f("CDC004", "warn", "max_slot_wal_keep_size", "server")
    )
    data = json.loads(render_json(r))
    assert list(data) == [
        "version",
        "server_version",
        "scope",
        "findings",
        "summary",
        "ignored",
    ]
    assert data["ignored"] == []
    assert data["server_version"] == "16.4"
    assert data["summary"] == {"fail": 1, "warn": 1, "info": 0}
    assert set(data["findings"][0]) == {
        "id", "severity", "area", "subject", "title", "detail", "fix", "docs_url",
        "fix_sql", "fix_kind",
    }  # fmt: skip
    # server area is listed before tables, then by severity
    assert [x["id"] for x in data["findings"]] == ["CDC004", "CDC030"]


def test_text_has_one_line_per_finding_and_a_summary():
    r = make(
        f("CDC030", "fail", "public.t", title="no primary key"),
        f("CDC032", "info", "public.u", title="identity full"),
        f("CDC001", "ok", "wal_level", "server", title="wal_level is logical"),
    )
    text = render_text(r)
    assert "PostgreSQL 16.4" in text
    assert "target: u@h:5432/db" in text
    assert "FAIL  CDC030  public.t  no primary key" in text
    assert "INFO  CDC032  public.u  identity full" in text
    assert "ok    CDC001  wal_level  wal_level is logical" in text
    assert text.rstrip().endswith("summary: 1 fail, 0 warn, 1 info")
    assert "fix: x" in text
    assert "detail:" not in text


def test_text_verbose_adds_detail_but_not_for_ok():
    r = make(
        f("CDC030", "fail", "public.t", detail="UPDATE fails"), f("CDC001", "ok", area="server")
    )
    text = render_text(r, verbose=True)
    assert "detail: UPDATE fails" in text
    assert text.count("detail:") == 1


def test_text_notes_the_scope_note():
    r = make()
    r.scope["publication_note"] = "no publication found"
    assert "note:   no publication found" in render_text(r)


def test_finding_rejects_unknown_severity():
    with pytest.raises(ValueError):
        Finding("X", "critical", "t")


# ------------------------------------------------------------------------------------- --ignore


def test_parse_ignore():
    assert parse_ignore("CDC030") == ("CDC030", None)
    assert parse_ignore("cdc030") == ("CDC030", None)
    assert parse_ignore("CDC030:public.t") == ("CDC030", "public.t")
    assert parse_ignore("CDC041:pub:insert") == ("CDC041", "pub:insert")  # the subject keeps colons


def test_split_ignored_by_id_and_by_exact_subject():
    items = [
        f("CDC030", "fail", "public.a"),
        f("CDC030", "fail", "public.b"),
        f("CDC004", "warn", "max_slot_wal_keep_size"),
    ]
    kept, dropped = split_ignored(items, ("CDC004",))
    assert [x.id for x in kept] == ["CDC030", "CDC030"] and [x.id for x in dropped] == ["CDC004"]
    kept, dropped = split_ignored(items, ("CDC030:public.a",))
    assert [x.subject for x in dropped] == ["public.a"]
    assert [x.subject for x in kept] == ["public.b", "max_slot_wal_keep_size"]
    kept, dropped = split_ignored(items, ("CDC030:public",))  # exact match, not a prefix
    assert dropped == [] and len(kept) == 3
    kept, dropped = split_ignored(items, ())
    assert kept == items and dropped == []


def test_ignored_findings_are_listed_in_json_and_leave_the_summary():
    r = make(f("CDC030", "fail", "public.t"))
    r.ignored = [f("CDC004", "warn", "max_slot_wal_keep_size", "server")]
    data = json.loads(render_json(r))
    assert data["ignored"] == [
        {"id": "CDC004", "subject": "max_slot_wal_keep_size", "severity": "warn"}
    ]
    assert data["summary"] == {"fail": 1, "warn": 0, "info": 0}


def test_text_counts_the_ignored_findings_only_when_there_are_some():
    r = make(f("CDC030", "fail", "public.t"))
    assert "ignored by --ignore" not in render_text(r)
    r.ignored = [f("CDC004", "warn"), f("CDC005", "warn")]
    text = render_text(r)
    assert "2 finding(s) ignored by --ignore" in text
    assert text.rstrip().endswith("summary: 1 fail, 0 warn, 0 info")
    assert text.index("ignored by --ignore") < text.index("summary:")
