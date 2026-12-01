"""Small parsing and formatting helpers."""

from __future__ import annotations

import re

# Words PostgreSQL's quote_ident() always quotes: the reserved, type-or-function and column-name
# keywords of Appendix C that could plausibly be a table, role or publication name.
_QUOTE_TEXT = """\
    all analyse analyze and any array as asc asymmetric authorization between bigint binary bit
    boolean both case cast char character check coalesce collate collation column
    concurrently constraint create cross current_catalog current_date current_role
    current_schema current_time current_timestamp current_user dec decimal default
    deferrable desc distinct do else end except exists extract false fetch float for foreign
    freeze from full grant greatest group grouping having ilike in initially inner inout int
    integer intersect interval into is isnull join lateral leading least left like limit
    localtime localtimestamp national natural nchar none normalize not notnull null nullif
    numeric offset on only or order out outer overlaps overlay placing position precision
    primary real references returning right row select session_user setof similar smallint
    some substring symmetric system_user table tablesample then time timestamp to trailing
    treat trim true union unique user using values varchar variadic verbose when where
    window with xmlattributes xmlconcat xmlelement xmlexists xmlforest xmlnamespaces
    xmlparse xmlpi xmlroot xmlserialize xmltable"""
_QUOTE_WORDS = frozenset(_QUOTE_TEXT.split())
_PLAIN_IDENT = re.compile(r"[a-z_][a-z0-9_$]*")


def quote_ident(name: str) -> str:
    """Quote a name for use in SQL the way quote_ident() does: leave it bare only when it is
    lower-case letters, digits, underscore or dollar and not a keyword; otherwise wrap it in double
    quotes and double any embedded double quote."""
    if _PLAIN_IDENT.fullmatch(name) and name not in _QUOTE_WORDS:
        return name
    return '"' + name.replace('"', '""') + '"'


def quote_literal(text: str) -> str:
    """Quote a string for use in SQL the way quote_literal() does: single quotes, embedded quotes
    doubled, and the E'' form when a backslash is present (so it is read literally)."""
    body = text.replace("'", "''")
    if "\\" in text:
        return "E'" + body.replace("\\", "\\\\") + "'"
    return "'" + body + "'"


_SIZE_UNITS = {
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1024**4,
    "tib": 1024**4,
}
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$")


def parse_size(text: str) -> int:
    """Parse '5GB', '500 MB', '1.5GiB' or a plain byte count. Units are binary, as in PostgreSQL."""
    m = _SIZE_RE.match(str(text))
    if not m:
        raise ValueError(f"not a size: {text!r} (examples: 500MB, 5GB, 1.5GiB, 1048576)")
    unit = (m.group(2) or "b").lower()
    if unit not in _SIZE_UNITS:
        raise ValueError(f"unknown size unit {m.group(2)!r} in {text!r}")
    return int(float(m.group(1)) * _SIZE_UNITS[unit])


def format_size(n: float | int | None) -> str:
    """Human-format a byte count with binary units, labelled KB/MB/GB/TB like PostgreSQL does."""
    if n is None:
        return "unknown"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def parse_duration_ms(text: str) -> int:
    """Parse '10s', '500ms', '2m' or a plain number of seconds into milliseconds."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|min)?\s*$", str(text))
    if not m:
        raise ValueError(f"not a duration: {text!r} (examples: 10s, 500ms, 2m)")
    scale = {"ms": 1, None: 1000, "s": 1000, "m": 60000, "min": 60000}[m.group(2)]
    ms = int(float(m.group(1)) * scale)
    if ms <= 0:
        raise ValueError("duration must be positive")
    return ms


def format_age(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    s = int(seconds)
    if s < 120:
        return f"{s}s"
    if s < 7200:
        return f"{s // 60}m"
    if s < 172800:
        return f"{s // 3600}h {(s % 3600) // 60}m"
    return f"{s // 86400}d {(s % 86400) // 3600}h"
