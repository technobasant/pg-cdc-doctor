"""Debezium connector configuration: loading, redaction and the table-filter semantics.

Property names and defaults are those of the Debezium PostgreSQL connector documentation, version
3.7 (see docs/checks.md for the exact page and date). The include/exclude list semantics were
confirmed in the Debezium source (Selectors, RelationalTableFilters, Strings.listOfRegex), not only
in the documentation: comma separated regular expressions, a comma written as `\\,`, each entry
trimmed, a full match, case insensitive, against `schema.table` (tables) or the schema name
(schemas); the schema filter and the table filter are both applied.

Secrets: a value whose key contains "password" or "secret" is never printed, logged or returned
by `redacted()`, and `repr()` of the config redacts them too.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import TableInfo

_SECRET_KEY = re.compile(r"password|secret", re.IGNORECASE)

DEFAULT_PLUGIN = "decoderbufs"
DEFAULT_SLOT = "debezium"
DEFAULT_PUBLICATION = "dbz_publication"
DEFAULT_AUTOCREATE = "all_tables"
AUTOCREATE_MODES = ("all_tables", "disabled", "filtered", "no_tables")


class ConfigError(ValueError):
    """The --debezium file cannot be used (exit code 2). The message never contains a secret."""


def is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY.search(key))


# ---------------------------------------------------------------------------------- file formats


def _coerce(value: object, key: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        raise ConfigError(f"property {key!r} must be a string, number or boolean")
    return str(value)


def parse_json(text: str) -> dict[str, str]:
    """Kafka Connect JSON ({"name": ..., "config": {...}}) or a flat JSON object."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from None
    if not isinstance(data, dict):
        raise ConfigError("JSON connector file must be an object")
    if isinstance(data.get("config"), dict):
        data = data["config"]
    return {str(k): _coerce(v, str(k)) for k, v in data.items()}


_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "f": "\f"}


def _unescape(text: str) -> str:
    """java.util.Properties escapes: \\t \\n \\r \\f \\uXXXX, and a backslash before any other
    character is dropped (so `\\,` is `,` and `\\\\` is `\\`)."""
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2 : i + 6]):
                out.append(chr(int(text[i + 2 : i + 6], 16)))
                i += 6
                continue
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _logical_lines(text: str):
    buf = ""
    for raw in text.splitlines():
        line = raw.lstrip(" \t\f")
        if not buf and (not line or line[0] in "#!"):
            continue
        trailing = len(line) - len(line.rstrip("\\"))
        if trailing % 2 == 1:
            buf += line[:-1]
            continue
        yield buf + line
        buf = ""
    if buf:
        yield buf


def _split_key_value(line: str) -> tuple[str, str]:
    i, n = 0, len(line)
    while i < n:
        if line[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if line[i] in "=: \t\f":
            break
        i += 1
    key = line[:i]
    while i < n and line[i] in " \t\f":
        i += 1
    if i < n and line[i] in "=:":
        i += 1
    while i < n and line[i] in " \t\f":
        i += 1
    return key, line[i:]


def parse_properties(text: str) -> dict[str, str]:
    """A Java .properties file, as used by Kafka Connect standalone and Debezium Server."""
    props: dict[str, str] = {}
    for line in _logical_lines(text):
        key, value = _split_key_value(line)
        if key:
            props[_unescape(key)] = _unescape(value)
    return props


# ------------------------------------------------------------------------------- the connector


def split_regex_list(value: str | None) -> list[str] | None:
    """Debezium's list of regular expressions: split on commas, `\\,` is a literal comma."""
    if value is None or not value.strip():
        return None
    parts = [p.replace("\\,", ",").strip() for p in re.split(r"(?<!\\),", value)]
    return [p for p in parts if p] or None


def _compile(patterns: list[str] | None, prop: str) -> list[re.Pattern[str]] | None:
    if patterns is None:
        return None
    out = []
    for p in patterns:
        try:
            out.append(re.compile(p, re.IGNORECASE))
        except re.error as exc:
            raise ConfigError(
                f"{prop}: cannot compile {p!r} as a regular expression ({exc.msg}); this tool "
                "uses Python's re module as an approximation of Java's"
            ) from None
    return out


@dataclass(frozen=True)
class DebeziumConfig:
    props: dict[str, str] = field(repr=False)
    source: str = ""

    def __repr__(self) -> str:  # never leak a secret through a debug print or a traceback
        return f"DebeziumConfig(source={self.source!r}, props={self.redacted()!r})"

    def redacted(self) -> dict[str, str]:
        return {k: ("***" if is_secret_key(k) else v) for k, v in self.props.items()}

    def get(self, key: str) -> str | None:
        """A non-secret property, stripped; None when absent or blank. Secrets are refused."""
        if is_secret_key(key):
            raise KeyError(f"{key} is a secret and is not readable through get()")
        value = self.props.get(key)
        if value is None or not value.strip():
            return None
        return value.strip()

    # Effective values, with the documented defaults.
    @property
    def plugin_set(self) -> bool:
        return self.get("plugin.name") is not None

    @property
    def plugin(self) -> str:
        return (self.get("plugin.name") or DEFAULT_PLUGIN).lower()

    @property
    def slot_name(self) -> str:
        return self.get("slot.name") or DEFAULT_SLOT

    @property
    def publication_name(self) -> str:
        return self.get("publication.name") or DEFAULT_PUBLICATION

    @property
    def autocreate_mode(self) -> str:
        return (self.get("publication.autocreate.mode") or DEFAULT_AUTOCREATE).lower()

    @property
    def dbname(self) -> str | None:
        return self.get("database.dbname")

    @property
    def slot_failover(self) -> bool:
        return (self.get("slot.failover") or "false").lower() == "true"

    @property
    def heartbeat_ms(self) -> int:
        raw = self.get("heartbeat.interval.ms")
        if raw is None:
            return 0
        try:
            return int(raw)
        except ValueError:
            raise ConfigError(f"heartbeat.interval.ms is not an integer: {raw!r}") from None

    def validate(self) -> None:
        """Reject files that cannot be a Debezium PostgreSQL connector, and unusable filters."""
        cls = self.get("connector.class")
        if cls and "postgres" not in cls.lower():
            raise ConfigError(f"connector.class is {cls!r}, not the Debezium PostgreSQL connector")
        if self.autocreate_mode not in AUTOCREATE_MODES:
            raise ConfigError(
                f"publication.autocreate.mode is {self.autocreate_mode!r}; "
                f"valid values: {', '.join(AUTOCREATE_MODES)}"
            )
        _ = self.heartbeat_ms
        for kind in ("schema", "table"):
            inc, exc = self.get(f"{kind}.include.list"), self.get(f"{kind}.exclude.list")
            if inc and exc:
                raise ConfigError(
                    f"{kind}.include.list and {kind}.exclude.list are mutually exclusive in "
                    "Debezium; set only one"
                )
            for prop in (f"{kind}.include.list", f"{kind}.exclude.list"):
                _compile(split_regex_list(self.get(prop)), prop)

    # Table selection.
    def resolve(self, tables: list[TableInfo]) -> list[TableInfo]:
        """Captured tables: schema filter AND table filter, full match, any case."""
        s_inc = _compile(split_regex_list(self.get("schema.include.list")), "schema.include.list")
        s_exc = _compile(split_regex_list(self.get("schema.exclude.list")), "schema.exclude.list")
        t_inc = _compile(split_regex_list(self.get("table.include.list")), "table.include.list")
        t_exc = _compile(split_regex_list(self.get("table.exclude.list")), "table.exclude.list")

        def hit(patterns: list[re.Pattern[str]], text: str) -> bool:
            return any(p.fullmatch(text) for p in patterns)

        out = []
        for t in tables:
            if s_inc is not None and not hit(s_inc, t.schema):
                continue
            if s_exc is not None and hit(s_exc, t.schema):
                continue
            if t_inc is not None and not hit(t_inc, t.qname):
                continue
            if t_exc is not None and hit(t_exc, t.qname):
                continue
            out.append(t)
        return out


def load(path: str) -> DebeziumConfig:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else "not UTF-8 text"
        raise ConfigError(f"cannot read --debezium file {path}: {reason}") from None
    props = parse_json(text) if text.lstrip().startswith("{") else parse_properties(text)
    if not props:
        raise ConfigError(f"--debezium file {path} has no properties")
    cfg = DebeziumConfig(props=props, source=p.name)
    cfg.validate()
    return cfg
