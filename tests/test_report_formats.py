"""--format markdown and --format prometheus, --json-out: renderers and end to end, faked."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fakes import FakeDb

from pg_cdc_doctor import cli
from pg_cdc_doctor._version import __version__
from pg_cdc_doctor.model import Context, Finding, Options
from pg_cdc_doctor.report import Report, render_markdown, render_prometheus


def fnd(
    cid="CDC030",
    severity="fail",
    subject="public.orders",
    title=None,
    area="tables",
    detail="",
    fix="",
    sql=(),
    kind="",
    url="",
):
    return Finding(
        cid,
        severity,
        title or f"{cid} title",
        detail=detail,
        fix=fix,
        docs_url=url,
        subject=subject,
        area=area,
        fix_sql=tuple(sql),
        fix_kind=kind,
    )


def report(findings, **kw):
    kw.setdefault("scope", {"description": "all user tables: 2 table(s)"})
    return Report("17.7", findings=findings, target="u@h:5432/db", **kw)


# -------------------------------------------------------------------------------------- Markdown


def test_markdown_has_the_summary_table_and_the_counts():
    md = render_markdown(
        report([fnd(), fnd("CDC004", "warn", "x", area="server"), fnd("CDC033", "info")])
    )
    assert md.startswith(f"## pg-cdc-doctor {__version__}: 1 fail, 1 warn, 1 info\n")
    assert "| Severity | Findings |\n| --- | ---: |\n| fail | 1 |\n| warn | 1 |" in md
    assert "| info | 1 |\n| ok | 0 |" in md
    assert "PostgreSQL 17.7" in md and "scope: all user tables: 2 table(s)" in md
    assert md.endswith("\n") and not md.endswith("\n\n")


def test_markdown_groups_by_area_in_report_order_and_severity_within():
    md = render_markdown(
        report(
            [
                fnd("CDC033", "info", "b"),
                fnd("CDC030", "fail", "a"),
                fnd("CDC004", "warn", "m", area="server"),
            ]
        )
    )
    assert md.index("### Server") < md.index("### Tables")
    assert md.index("**FAIL** `CDC030`") < md.index("**INFO** `CDC033`")


def test_markdown_puts_fix_text_and_sql_in_code_blocks():
    f = fnd(
        fix="Add a primary key, or ALTER TABLE public.orders REPLICA IDENTITY FULL.",
        sql=["ALTER TABLE public.orders REPLICA IDENTITY FULL;"],
        kind="online",
    )
    md = render_markdown(report([f]))
    assert (
        "```text\nAdd a primary key, or ALTER TABLE public.orders REPLICA IDENTITY FULL.\n```" in md
    )
    assert (
        "_Fix SQL (online):_\n\n```sql\nALTER TABLE public.orders REPLICA IDENTITY FULL;\n```" in md
    )


def test_markdown_fix_text_is_wrapped_to_the_width():
    f = fnd(fix="word " * 60)
    block = re.search(r"```text\n(.*?)\n```", render_markdown(report([f]), width=40), re.S).group(1)
    assert all(len(line) <= 40 for line in block.splitlines()) and len(block.splitlines()) > 3


def test_markdown_comments_out_destructive_sql():
    f = fnd(
        "CDC020",
        "warn",
        "old_slot",
        area="slots",
        sql=["-- the slot is lost\nSELECT pg_drop_replication_slot('old_slot');"],
        kind="destructive",
    )
    md = render_markdown(report([f]))
    assert "destructive, written commented out" in md
    assert "-- -- the slot is lost\n-- SELECT pg_drop_replication_slot('old_slot');" in md
    assert "\nSELECT pg_drop_replication_slot" not in md


def test_markdown_fences_grow_past_backticks_in_the_text():
    f = fnd(fix="run ```this``` first", sql=["SELECT '````';"], kind="online")
    md = render_markdown(report([f]))
    assert "````text\nrun ```this``` first\n````" in md
    assert "`````sql\nSELECT '````';\n`````" in md


def test_markdown_detail_for_fail_and_warn_but_info_only_when_verbose():
    findings = [
        fnd("CDC030", "fail", "a", detail="fail detail"),
        fnd("CDC031", "warn", "b", detail="warn detail"),
        fnd("CDC033", "info", "c", detail="info detail"),
    ]
    quiet = render_markdown(report(findings))
    assert "fail detail" in quiet and "warn detail" in quiet and "info detail" not in quiet
    assert "info detail" in render_markdown(report(findings), verbose=True)


def test_markdown_escapes_markup_in_titles_and_subjects():
    f = fnd(
        subject="public.we`ird|<b>",
        title="a|b <script>alert(1)</script> *bold* [x](y) _u_\nsecond line",
    )
    md = render_markdown(report([f]))
    line = next(ln for ln in md.splitlines() if ln.startswith("**FAIL**"))
    assert "<script>" not in line and "\\<script\\>" in line
    assert "a\\|b" in line and "\\*bold\\*" in line and "\\[x\\]" in line and "\\_u\\_" in line
    assert "second line" in line  # newlines folded into one line
    assert "``public.we`ird|<b>``" in line  # code span grows past the inner backtick


def test_markdown_links_the_id_to_its_docs_only_for_http_urls():
    a = fnd(url="https://www.postgresql.org/docs/17/x.html#a(b)")
    b = fnd("CDC031", url="javascript:alert(1)")
    md = render_markdown(report([a, b]))
    assert "[`CDC030`](https://www.postgresql.org/docs/17/x.html#a%28b%29)" in md
    assert "javascript" not in md and "**FAIL** `CDC031`" in md


def test_markdown_lists_passed_checks_in_a_collapsed_block_and_counts_them():
    ok = [fnd("CDC001", "ok", "wal_level", "wal_level is logical", area="server")]
    md = render_markdown(report([*ok, fnd()]))
    assert "| ok | 1 |" in md
    assert "<details>\n<summary>1 check(s) passed</summary>\n" in md
    assert "- `CDC001` `wal_level`: wal\\_level is logical" in md
    assert md.rstrip().endswith("</details>")
    assert "**OK**" not in md and "**ok**" not in md  # not listed as findings


def test_markdown_for_a_clean_report_says_so_and_has_no_empty_sections():
    md = render_markdown(report([fnd("CDC001", "ok", "wal_level", area="server")]))
    assert "No fail, warn or info findings." in md
    assert "###" not in md


def test_markdown_for_no_findings_at_all():
    md = render_markdown(report([]))
    assert "0 fail, 0 warn, 0 info" in md and "<details>" not in md


def test_markdown_counts_ignored_findings():
    md = render_markdown(report([fnd()], ignored=[fnd("CDC004", "warn", "m")]))
    assert "1 finding(s) ignored by `--ignore`." in md


def test_markdown_shows_standby_and_publication_note():
    r = report([fnd()], standby_target="u@s:5432/db")
    r.scope["publication_note"] = "publication 'p' was not found"
    md = render_markdown(r)
    assert "standby `u@s:5432/db`" in md
    assert "Note: publication 'p' was not found" in md


# ------------------------------------------------------------------------------------ Prometheus

SLOTS = [
    {
        "slot_name": "b_slot",
        "retained_bytes": 123456,
        "xmin_age": 77,
        "catalog_xmin_age": None,
        "spill_bytes": 0,
        "inactive_seconds": 12.5,
    },
    {"slot_name": "a_slot", "retained_bytes": 1},
]


def samples(text):
    return [ln for ln in text.splitlines() if ln and not ln.startswith("#")]


def test_prometheus_counts_findings_per_severity_and_lists_non_ok_checks():
    r = report(
        [
            fnd(),
            fnd("CDC004", "warn", "max_slot_wal_keep_size", area="server"),
            fnd("CDC033", "info", "public.orders"),
            fnd("CDC001", "ok", "wal_level", area="server"),
        ],
        ignored=[fnd("CDC031", "warn", "z")],
    )
    out = samples(render_prometheus(r, now=1700000000))
    assert 'pgcdc_findings{severity="fail"} 1' in out
    assert 'pgcdc_findings{severity="warn"} 1' in out
    assert 'pgcdc_findings{severity="info"} 1' in out
    assert 'pgcdc_findings{severity="ok"} 1' in out
    assert "pgcdc_findings_ignored 1" in out
    assert 'pgcdc_check{id="CDC030",severity="fail",subject="public.orders"} 1' in out
    assert 'pgcdc_check{id="CDC004",severity="warn",subject="max_slot_wal_keep_size"} 1' in out
    assert not any('id="CDC001"' in ln for ln in out)  # ok findings are counted, not listed
    assert f'pgcdc_info{{version="{__version__}",server_version="17.7"}} 1' in out
    assert "pgcdc_run_timestamp_seconds 1700000000" in out


def test_prometheus_has_help_and_type_once_per_family_and_ends_with_newline():
    text = render_prometheus(report([fnd(), fnd("CDC031", "fail", "b")]), now=1)
    for name in ("pgcdc_findings", "pgcdc_check", "pgcdc_info"):
        assert text.count(f"# HELP {name} ") == 1 and text.count(f"# TYPE {name} gauge") == 1
    assert text.endswith("\n") and not text.endswith("\n\n")
    # a sample line never precedes its family's HELP and TYPE lines
    seen = set()
    for ln in text.splitlines():
        if ln.startswith("# HELP "):
            seen.add(ln.split()[2])
        elif not ln.startswith("#"):
            assert re.match(r"[a-z_]+", ln).group(0) in seen


def test_prometheus_a_duplicate_finding_is_one_series():
    out = samples(render_prometheus(report([fnd(), fnd()]), now=1))
    assert sum(1 for ln in out if ln.startswith("pgcdc_check{")) == 1


def test_prometheus_escapes_label_values():
    f = fnd(subject='we"ird\\name\nnext')
    out = samples(render_prometheus(report([f]), now=1))
    assert 'subject="we\\"ird\\\\name\\nnext"' in "\n".join(out)
    assert all("\n" not in ln for ln in out)


def test_prometheus_per_slot_gauges_from_the_runtime_facts():
    out = samples(render_prometheus(report([fnd()], metrics={"runtime_slots": SLOTS}), now=1))
    assert 'pgcdc_slot_retained_bytes{slot="b_slot"} 123456' in out
    assert 'pgcdc_slot_retained_bytes{slot="a_slot"} 1' in out
    assert 'pgcdc_slot_xmin_age{slot="b_slot"} 77' in out
    assert 'pgcdc_slot_spill_bytes{slot="b_slot"} 0' in out
    assert 'pgcdc_slot_inactive_seconds{slot="b_slot"} 12.5' in out
    # a None or missing value gives no sample for that slot
    assert not any(ln.startswith("pgcdc_slot_catalog_xmin_age") for ln in out)
    assert out.index('pgcdc_slot_retained_bytes{slot="a_slot"} 1') < out.index(
        'pgcdc_slot_retained_bytes{slot="b_slot"} 123456'
    )


def test_prometheus_without_runtime_facts_emits_only_finding_metrics():
    for metrics in ({}, {"runtime_slots": []}, {"runtime_slots": None}):
        text = render_prometheus(report([fnd()], metrics=metrics), now=1)
        assert "pgcdc_slot_" not in text and "pgcdc_findings{" in text


def test_prometheus_tolerates_malformed_slot_facts():
    bad = [
        "not a dict",
        {"retained_bytes": 5},  # no slot name
        {"slot_name": "", "retained_bytes": 5},
        {"slot_name": "ok_slot", "retained_bytes": "lots", "xmin_age": float("nan")},
        {"slot_name": "ok_slot", "spill_bytes": True},
        {"slot_name": "dec_slot", "retained_bytes": __import__("decimal").Decimal("42")},
    ]
    out = samples(render_prometheus(report([fnd()], metrics={"runtime_slots": bad}), now=1))
    slot_lines = [ln for ln in out if ln.startswith("pgcdc_slot_")]
    assert slot_lines == ['pgcdc_slot_retained_bytes{slot="dec_slot"} 42']


def test_prometheus_for_an_empty_report():
    out = samples(render_prometheus(report([]), now=5))
    assert 'pgcdc_findings{severity="fail"} 0' in out
    assert not any(ln.startswith("pgcdc_check{") for ln in out)


# ------------------------------------------------------------------------- CLI, end to end faked


class FakeConn:
    info = SimpleNamespace(user="u", host="h", port=5432, dbname="db")


class FakeHandle:
    def __init__(self):
        self.conn = FakeConn()

    def close(self):
        pass


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(findings=[], facts={})

    def build_context(db, opts, **kwargs):
        ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
        ctx.scope = {"mode": "all-user-tables", "description": "all user tables: 1 table(s)"}
        ctx.facts.update(w.facts)
        return ctx

    monkeypatch.setattr(cli, "connect", lambda dsn, timeout_ms=None: FakeHandle())
    monkeypatch.setattr(cli, "build_context", build_context)
    monkeypatch.setattr(cli, "run_checks", lambda ctx: list(w.findings))
    return w


def test_cli_markdown_prints_the_report_and_keeps_the_exit_code(world, capsys):
    world.findings = [fnd(fix="Add a key.")]
    assert cli.main(["check", "--dsn", "d", "--format", "markdown"]) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"## pg-cdc-doctor {__version__}: 1 fail, 0 warn, 0 info")
    assert "```text\nAdd a key.\n```" in out


def test_cli_markdown_with_fail_on_warn(world, capsys):
    world.findings = [fnd("CDC004", "warn", "m", area="server")]
    assert cli.main(["check", "--dsn", "d", "--format", "markdown"]) == 0
    assert cli.main(["check", "--dsn", "d", "--format", "markdown", "--fail-on", "warn"]) == 1


def test_cli_prometheus_prints_findings_and_slot_gauges(world, capsys):
    world.findings = [fnd()]
    world.facts = {"runtime_slots": SLOTS}
    assert cli.main(["check", "--dsn", "d", "--format", "prometheus"]) == 1
    out = capsys.readouterr().out
    assert 'pgcdc_check{id="CDC030",severity="fail",subject="public.orders"} 1' in out
    assert 'pgcdc_slot_retained_bytes{slot="b_slot"} 123456' in out
    assert out.endswith("\n") and not out.endswith("\n\n")


def test_cli_prometheus_without_runtime_facts(world, capsys):
    assert cli.main(["check", "--dsn", "d", "--format", "prometheus"]) == 0
    out = capsys.readouterr().out
    assert "pgcdc_findings{" in out and "pgcdc_slot_" not in out


def test_cli_ignore_applies_to_markdown_and_prometheus(world, capsys):
    world.findings = [fnd(), fnd("CDC004", "warn", "m", area="server")]
    argv = ["check", "--dsn", "d", "--ignore", "CDC030"]
    assert cli.main([*argv, "--format", "markdown"]) == 0
    md = capsys.readouterr().out
    assert "CDC030" not in md and "1 finding(s) ignored" in md
    assert cli.main([*argv, "--format", "prometheus"]) == 0
    prom = capsys.readouterr().out
    assert 'id="CDC030"' not in prom and "pgcdc_findings_ignored 1" in prom


def test_json_out_writes_the_json_report_next_to_another_format(world, tmp_path, capsys):
    world.findings = [fnd()]
    path = tmp_path / "report.json"
    assert cli.main(["check", "--dsn", "d", "--format", "markdown", "--json-out", str(path)]) == 1
    assert capsys.readouterr().out.startswith("## pg-cdc-doctor")
    data = json.loads(path.read_text())
    assert [f["id"] for f in data["findings"]] == ["CDC030"]
    assert data["summary"] == {"fail": 1, "warn": 0, "info": 0}


def test_json_out_matches_format_json_and_replaces_an_existing_file(world, tmp_path, capsys):
    world.findings = [fnd()]
    path = tmp_path / "report.json"
    path.write_text("old")
    assert cli.main(["check", "--dsn", "d", "--format", "json", "--json-out", str(path)]) == 1
    assert json.loads(path.read_text()) == json.loads(capsys.readouterr().out)


def test_json_out_to_an_unwritable_path_exits_2(world, tmp_path, capsys):
    path = tmp_path / "no_such_dir" / "report.json"
    assert cli.main(["check", "--dsn", "d", "--json-out", str(path)]) == 2
    assert "error: --json-out: cannot write" in capsys.readouterr().err


def test_json_out_is_not_written_when_the_run_fails(world, tmp_path, monkeypatch, capsys):
    from pg_cdc_doctor.connect import ConnectError

    def refuse(*a, **k):
        raise ConnectError("no route")

    monkeypatch.setattr(cli, "connect", refuse)
    path = tmp_path / "report.json"
    assert cli.main(["check", "--dsn", "d", "--json-out", str(path)]) == 2
    assert not path.exists()
