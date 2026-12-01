from __future__ import annotations

import json

import pytest

from pg_cdc_doctor.model import Finding
from pg_cdc_doctor.report import Report, render_json, render_text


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
    assert list(data) == ["version", "server_version", "scope", "findings", "summary"]
    assert data["server_version"] == "16.4"
    assert data["summary"] == {"fail": 1, "warn": 1, "info": 0}
    assert set(data["findings"][0]) == {
        "id", "severity", "area", "subject", "title", "detail", "fix", "docs_url",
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
