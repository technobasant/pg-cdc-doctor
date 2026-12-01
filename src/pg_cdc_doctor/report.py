"""Text and JSON rendering."""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass, field
from typing import Any

from ._version import __version__
from .model import AREAS, RANK, Finding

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
