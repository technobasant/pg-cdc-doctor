"""Small parsing and formatting helpers."""

from __future__ import annotations

import re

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
