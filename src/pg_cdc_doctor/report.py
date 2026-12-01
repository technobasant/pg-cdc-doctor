"""Text, JSON, Markdown and Prometheus rendering."""

from __future__ import annotations

import json
import math
import re
import textwrap
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ._version import __version__
from .model import AREAS, RANK, SEVERITIES, Finding

_LABEL = {"fail": "FAIL", "warn": "WARN", "info": "INFO", "ok": "ok"}
_SORT = {"fail": 0, "warn": 1, "info": 2, "ok": 3}


@dataclass
class Report:
    server_version: str
    scope: dict[str, Any]
    findings: list[Finding]
    target: str = ""
    standby_target: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    # Findings dropped by --ignore before the summary and exit code were computed.
    ignored: list[Finding] = field(default_factory=list)
    # The SQL script rendered for --fix-sql (None without the flag). Only main() writes it.
    fix_script: str | None = None
    # The subscriber's script (fixsql.target_path of --fix-sql), when a finding has one.
    fix_script_target: str | None = None
    # Run facts the Prometheus output reads but the findings do not carry. The CLI fills
    # "runtime_slots" from ctx.facts (see render_prometheus for the shape); empty otherwise.
    metrics: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, int]:
        return {
            s: sum(1 for f in self.findings if f.severity == s) for s in ("fail", "warn", "info")
        }

    def exit_code(self, fail_on: str) -> int:
        threshold = RANK[fail_on]
        return 1 if any(RANK[f.severity] >= threshold for f in self.findings) else 0

    def to_dict(self) -> dict[str, Any]:
        ordered = sorted(
            self.findings,
            key=lambda f: (_area_index(f.area), _SORT[f.severity], f.id, f.subject),
        )
        return {
            "version": __version__,
            "server_version": self.server_version,
            "scope": self.scope,
            "findings": [f.to_dict() for f in ordered],
            "summary": self.summary(),
            "ignored": [
                {"id": f.id, "subject": f.subject, "severity": f.severity} for f in self.ignored
            ],
        }


def parse_ignore(spec: str) -> tuple[str, str | None]:
    """'CDC030' -> ('CDC030', None); 'CDC030:public.t' -> ('CDC030', 'public.t').

    The subject is everything after the first colon, so a subject may itself contain colons.
    """
    cid, sep, subject = spec.partition(":")
    return cid.strip().upper(), (subject if sep else None)


def split_ignored(
    findings: list[Finding], specs: tuple[str, ...]
) -> tuple[list[Finding], list[Finding]]:
    """Split findings into (kept, ignored) by --ignore specs (ID, or ID:SUBJECT, exact subject)."""
    patterns = [parse_ignore(spec) for spec in specs]
    kept: list[Finding] = []
    ignored: list[Finding] = []
    for f in findings:
        hit = any(
            f.id == cid and (subject is None or f.subject == subject) for cid, subject in patterns
        )
        (ignored if hit else kept).append(f)
    return kept, ignored


def _area_index(area: str) -> int:
    for i, (key, _) in enumerate(AREAS):
        if key == area:
            return i
    return len(AREAS)


def render_json(report: Report) -> str:
    return json.dumps(report.to_dict(), indent=2, sort_keys=False)


def render_text(report: Report, verbose: bool = False, width: int = 100) -> str:
    lines = [f"pg-cdc-doctor {__version__}: PostgreSQL {report.server_version}"]
    if report.target:
        lines.append(f"target: {report.target}")
    if report.standby_target:
        lines.append(f"standby: {report.standby_target}")
    lines.append(f"scope:  {report.scope.get('description', '')}")
    note = report.scope.get("publication_note")
    if note:
        lines.append(f"note:   {note}")
    for key, heading in AREAS:
        items = sorted(
            (f for f in report.findings if f.area == key),
            key=lambda f: (_SORT[f.severity], f.id, f.subject),
        )
        if not items:
            continue
        lines += ["", heading]
        for f in items:
            subject = f"  {f.subject}" if f.subject else ""
            lines.append(f"  {_LABEL[f.severity]:<4}  {f.id}{subject}  {f.title}")
            if verbose and f.detail and f.severity != "ok":
                lines += _wrap(f"detail: {f.detail}", width)
            if f.fix and f.severity != "ok":
                lines += _wrap(f"fix: {f.fix}", width)
    if report.ignored:
        lines += ["", f"{len(report.ignored)} finding(s) ignored by --ignore"]
    s = report.summary()
    lines += ["", f"summary: {s['fail']} fail, {s['warn']} warn, {s['info']} info"]
    return "\n".join(lines)


def _wrap(text: str, width: int) -> list[str]:
    return (
        textwrap.wrap(text, width=width, initial_indent=" " * 8, subsequent_indent=" " * 14) or []
    )


# ------------------------------------------------------------------------------------ Markdown

_MD_ESCAPE = re.compile(r"([\\`*_\[\]<>|&~#])")


def _md(text: str) -> str:
    """Text for a paragraph or table cell: one line, Markdown and HTML characters escaped."""
    return _MD_ESCAPE.sub(r"\\\1", " ".join(str(text).split()))


def _md_code(text: str) -> str:
    """An inline code span; the delimiter is longer than any backtick run inside the text."""
    text = " ".join(str(text).split())
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _md_block(text: str, lang: str) -> list[str]:
    """A fenced code block; the fence is longer than any backtick run inside the text."""
    longest = max((len(run) for run in re.findall(r"`{3,}", text)), default=2)
    fence = "`" * (longest + 1)
    return [f"{fence}{lang}", *text.rstrip("\n").splitlines(), fence]


def _md_link(label: str, url: str) -> str:
    if not re.match(r"https?://", url or ""):
        return label
    safe = url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    return f"[{label}]({safe})"


def _md_fix_sql(f: Finding) -> list[str]:
    """The finding's SQL as a block. A destructive statement is commented out, as in --fix-sql."""
    if not f.fix_sql:
        return []
    statements = [s.strip() for s in f.fix_sql if s.strip()]
    if f.fix_kind == "destructive":
        label = "Fix SQL (destructive, written commented out; check before uncommenting):"
        statements = [
            "\n".join(f"-- {ln}" if ln else "--" for ln in stmt.splitlines()) for stmt in statements
        ]
    else:
        label = f"Fix SQL ({f.fix_kind}):"
    return ["", f"_{label}_", "", *_md_block("\n".join(statements), "sql")]


def render_markdown(report: Report, verbose: bool = False, width: int = 92) -> str:
    """GitHub-flavoured Markdown for $GITHUB_STEP_SUMMARY, PR comments and issues.

    A severity table, then every fail, warn and info finding grouped by area (detail for fail and
    warn, and for info with `verbose`; the fix text and the fix SQL in code blocks), then the
    checks that passed in a collapsed list.
    """
    s = report.summary()
    passed = [f for f in report.findings if f.severity == "ok"]
    lines = [
        f"## pg-cdc-doctor {__version__}: {s['fail']} fail, {s['warn']} warn, {s['info']} info"
    ]
    facts = [f"PostgreSQL {_md(report.server_version)}"]
    if report.target:
        facts.append(f"target {_md_code(report.target)}")
    if report.standby_target:
        facts.append(f"standby {_md_code(report.standby_target)}")
    if report.scope.get("description"):
        facts.append(f"scope: {_md(report.scope['description'])}")
    lines += ["", " · ".join(facts)]
    note = report.scope.get("publication_note")
    if note:
        lines += ["", f"Note: {_md(note)}"]
    lines += [
        "",
        "| Severity | Findings |",
        "| --- | ---: |",
        f"| fail | {s['fail']} |",
        f"| warn | {s['warn']} |",
        f"| info | {s['info']} |",
        f"| ok | {len(passed)} |",
    ]
    if report.ignored:
        lines += ["", f"{len(report.ignored)} finding(s) ignored by `--ignore`."]

    shown = False
    for key, heading in AREAS:
        items = sorted(
            (f for f in report.findings if f.area == key and f.severity != "ok"),
            key=lambda f: (_SORT[f.severity], f.id, f.subject),
        )
        if not items:
            continue
        shown = True
        lines += ["", f"### {heading}"]
        for f in items:
            lines += ["", _md_finding_line(f)]
            if f.detail and (f.severity in ("fail", "warn") or verbose):
                lines += ["", _md(f.detail)]
            if f.fix:
                lines += [
                    "",
                    *_md_block(
                        textwrap.fill(
                            f.fix, width=width, break_on_hyphens=False, break_long_words=False
                        ),
                        "text",
                    ),
                ]
            lines += _md_fix_sql(f)
    if not shown:
        lines += ["", "No fail, warn or info findings."]

    if passed:
        lines += ["", "<details>", f"<summary>{len(passed)} check(s) passed</summary>", ""]
        for key, _ in AREAS:
            rows = sorted((f for f in passed if f.area == key), key=lambda f: (f.id, f.subject))
            lines += [_md_passed_line(f) for f in rows]
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


def _md_finding_line(f: Finding) -> str:
    parts = [f"**{_LABEL[f.severity]}**", _md_link(f"`{f.id}`", f.docs_url)]
    if f.subject:
        parts.append(_md_code(f.subject))
    return " ".join(parts) + f": {_md(f.title)}"


def _md_passed_line(f: Finding) -> str:
    subject = f" {_md_code(f.subject)}" if f.subject else ""
    return f"- `{f.id}`{subject}: {_md(f.title)}"


# ------------------------------------------------------------------------------- Prometheus

# Per-slot gauges from report.metrics["runtime_slots"]: a list of dicts with a "slot_name" and
# any of these keys (a missing or None value is left out). Published by checks/runtime.py as
# ctx.facts["runtime_slots"].
SLOT_METRICS: tuple[tuple[str, str, str], ...] = (
    ("retained_bytes", "pgcdc_slot_retained_bytes", "WAL the slot keeps on the server, in bytes."),
    ("xmin_age", "pgcdc_slot_xmin_age", "Age of the slot's xmin, in transactions."),
    (
        "catalog_xmin_age",
        "pgcdc_slot_catalog_xmin_age",
        "Age of the slot's catalog_xmin, in transactions.",
    ),
    (
        "spill_bytes",
        "pgcdc_slot_spill_bytes",
        "Bytes the slot's decoding has spilled to disk since the statistics were last reset.",
    ),
    (
        "inactive_seconds",
        "pgcdc_slot_inactive_seconds",
        "Seconds the slot has been inactive.",
    ),
)


def _prom_label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _prom_labels(**labels: str) -> str:
    return "{" + ",".join(f'{k}="{_prom_label(v)}"' for k, v in labels.items()) + "}"


def _prom_number(value: Any) -> str | None:
    """The sample value as text, or None when it is not a finite number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return format(value, "f")
    return repr(value)


def render_prometheus(report: Report, now: float | None = None) -> str:
    """Prometheus text exposition format, for the node_exporter textfile collector or Pushgateway.

    pgcdc_findings{severity}       count of findings per severity (fail, warn, info, ok)
    pgcdc_findings_ignored         findings dropped by --ignore
    pgcdc_check{id,severity,subject} 1 for every fail, warn or info finding (not for ok)
    pgcdc_slot_*{slot}             per-slot gauges, when report.metrics["runtime_slots"] exists
    pgcdc_info{version,server_version} 1, and pgcdc_run_timestamp_seconds
    """
    out: list[str] = []

    def family(name: str, help_text: str, samples: list[str], kind: str = "gauge") -> None:
        if not samples:
            return
        out.extend([f"# HELP {name} {help_text}", f"# TYPE {name} {kind}", *samples])

    count = {s: sum(1 for f in report.findings if f.severity == s) for s in SEVERITIES}
    family(
        "pgcdc_findings",
        "Findings of the last pg-cdc-doctor run, by severity.",
        [f"pgcdc_findings{_prom_labels(severity=s)} {count[s]}" for s in SEVERITIES],
    )
    family(
        "pgcdc_findings_ignored",
        "Findings dropped by --ignore in the last run.",
        [f"pgcdc_findings_ignored {len(report.ignored)}"],
    )
    keys = sorted(
        {(f.id, f.severity, f.subject) for f in report.findings if f.severity != "ok"},
        key=lambda k: (k[0], _SORT[k[1]], k[2]),
    )
    family(
        "pgcdc_check",
        "One series per fail, warn or info finding; 1 while the finding exists.",
        [
            f"pgcdc_check{_prom_labels(id=cid, severity=sev, subject=subject)} 1"
            for cid, sev, subject in keys
        ],
    )

    slots = report.metrics.get("runtime_slots")
    slots = [s for s in slots if isinstance(s, dict) and s.get("slot_name")] if slots else []
    slots = sorted(slots, key=lambda s: str(s["slot_name"]))
    for fact, name, help_text in SLOT_METRICS:
        samples = []
        for slot in slots:
            value = _prom_number(slot.get(fact))
            if value is not None:
                samples.append(f"{name}{_prom_labels(slot=str(slot['slot_name']))} {value}")
        family(name, help_text, samples)

    family(
        "pgcdc_info",
        "pg-cdc-doctor version and the PostgreSQL version it checked.",
        [f"pgcdc_info{_prom_labels(version=__version__, server_version=report.server_version)} 1"],
    )
    stamp = time.time() if now is None else now
    family(
        "pgcdc_run_timestamp_seconds",
        "Unix time of the last pg-cdc-doctor run.",
        [f"pgcdc_run_timestamp_seconds {int(stamp)}"],
    )
    return "\n".join(out) + "\n"
