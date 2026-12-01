"""A read-only client for the Kafka Connect REST API (`--connect-url`).

Only GET requests are ever made: `_get` builds the request with method GET and asserts it before
sending, and nothing in this module can issue another verb. The standard library (`urllib`) does the
transport: a timeout on every call, TLS certificate and host name verification on for https, no
redirects followed (a redirect would carry the credentials to another host), and a cap on the
size of a response.

Credentials: HTTP basic authentication from the environment variables PGCDC_CONNECT_USER and
PGCDC_CONNECT_PASSWORD only. A URL that contains credentials is refused, no message and no
exception text ever contains the user, the password or the Authorization header, and the base URL
is shown without any user information.

The endpoints used (Apache Kafka documentation, "Kafka Connect REST API"):
  GET /                                          worker version
  GET /connectors?expand=status&expand=info      every connector with its status and its config
  GET /connectors/{name}/offsets                 committed source offsets, Kafka 3.6 and later
                                                 (KIP-875)
"""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64encode
from dataclasses import dataclass, field
from typing import Any

from . import debezium

USER_ENV = "PGCDC_CONNECT_USER"
PASSWORD_ENV = "PGCDC_CONNECT_PASSWORD"
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 8 * 1024 * 1024
POSTGRES_CLASS = "io.debezium.connector.postgresql.PostgresConnector"

# key=value, key: value and JSON "key": "value" (the quote after the key and around the value).
_SECRETISH = re.compile(
    r"(?i)\b(pass(?:word|wd)?|secret|token)\b(\"?\s*[=:]\s*)(\"(?:[^\"\\]|\\.)*\"|[^\s,}]+)"
)


class RestError(Exception):
    """The Connect REST API could not be used. The message never contains a credential."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def strip_userinfo(url: str) -> str:
    """The URL without any user:password@ part; "--connect-url" when it cannot be parsed."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc.rpartition("@")[2]
        return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return "--connect-url"


def redact(text: str) -> str:
    """Hide `password=...` style values in text that came from a remote server."""
    return _SECRETISH.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise RestError(f"Connect answered with a redirect (HTTP {code}); not followed", code)


def _clean_base(url: str) -> str:
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RestError("--connect-url must be an http:// or https:// URL")
    if parts.username is not None or parts.password is not None:
        raise RestError(
            f"--connect-url must not contain credentials; set {USER_ENV} and {PASSWORD_ENV}"
        )
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        raise RestError("--connect-url has an invalid port") from None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{port}{parts.path.rstrip('/')}"


class ConnectClient:
    """GET-only access to one Kafka Connect worker."""

    def __init__(
        self,
        base_url: str,
        user: str | None = None,
        password: str | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ):
        self.base = _clean_base(base_url)
        if (user is None) != (password is None):
            raise RestError(f"set both {USER_ENV} and {PASSWORD_ENV}, or neither")
        self._auth = (
            "Basic " + b64encode(f"{user}:{password}".encode()).decode()
            if user is not None and password is not None
            else None
        )
        self.timeout = timeout
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _NoRedirect(),
        )

    @classmethod
    def from_env(cls, base_url: str, env: dict[str, str] | None = None) -> ConnectClient:
        env = os.environ if env is None else env
        return cls(base_url, env.get(USER_ENV) or None, env.get(PASSWORD_ENV) or None)

    def __repr__(self) -> str:
        return f"ConnectClient({self.base!r}, auth={'yes' if self._auth else 'no'})"

    def _get(self, path: str) -> Any:
        req = urllib.request.Request(self.base + path, method="GET")
        req.add_header("Accept", "application/json")
        if self._auth:
            req.add_header("Authorization", self._auth)
        assert req.get_method() == "GET"  # this client never changes anything on the cluster
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(MAX_BYTES + 1)
        except RestError:
            raise
        except urllib.error.HTTPError as exc:
            raise RestError(_http_message(exc), exc.code) from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            detail = reason if isinstance(reason, str) else f"{type(reason).__name__}: {reason}"
            raise RestError(
                f"cannot reach Kafka Connect at {self.base}: {redact(detail)}"
            ) from None
        except (TimeoutError, OSError) as exc:
            raise RestError(
                f"cannot reach Kafka Connect at {self.base}: {type(exc).__name__}"
            ) from None
        if len(body) > MAX_BYTES:
            raise RestError("the Connect response is larger than 8 MiB; refusing to read it")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RestError(f"{self.base}{path.split('?')[0]} did not answer with JSON") from None

    def root(self) -> dict[str, Any]:
        data = self._get("/")
        return data if isinstance(data, dict) else {}

    def connectors(self) -> dict[str, dict[str, Any]]:
        data = self._get("/connectors?expand=status&expand=info")
        if not isinstance(data, dict):
            raise RestError("GET /connectors?expand=... did not return an object (Connect 2.3+)")
        return {str(k): v for k, v in data.items() if isinstance(v, dict)}

    def offsets(self, name: str) -> Any:
        return self._get(f"/connectors/{urllib.parse.quote(name, safe='')}/offsets")


def _http_message(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        body = json.loads(exc.read(4096).decode("utf-8", "replace"))
        if isinstance(body, dict) and body.get("message"):
            detail = f": {body['message']}"
    except (ValueError, OSError):
        pass
    if exc.code in (401, 403):
        detail += f" (check {USER_ENV} and {PASSWORD_ENV})"
    return redact(f"Kafka Connect answered HTTP {exc.code}{detail}")[:400]


# ------------------------------------------------------------------------------------- offsets

# The offsets of a Debezium PostgreSQL connector, as GET /connectors/{name}/offsets returns them.
# Observed on quay.io/debezium/connect:3.7.1.Final (Kafka Connect 4.3.1) by
# tests/harness_connect.py, whose check_offsets_shape step asserts it on every run:
#
#   {"offsets": [{"partition": {"server": "<topic.prefix>"},
#                 "offset": {"lsn_proc": <int>, "lsn_events_processed": 1,
#                            "messageType": "UPDATE", "lsn_commit": <int>, "lsn": <int>,
#                            "txId": <int>, "ts_usec": <int>}}]}
#
# - The LSN keys are 64-bit integers (the high 32 bits are the part before the slash in pg_lsn
#   text).
# - `lsn_commit` is not always there: it was absent in offsets recorded after plain inserts and
#   after a stop, present after an UPDATE; `lsn_proc` and `lsn` were always there. `messageType`
#   is the type of the last event.
# - After the initial snapshot only (no streamed change yet) the offset is
#   {"last_snapshot_record": true, "lsn": <int>, "txId": <int>, "ts_usec": <int>,
#    "snapshot": "INITIAL", "snapshot_completed": true}: `lsn` is the only LSN key.
# - The list is empty until the connector has flushed its first offset (the worker flushes every
#   offset.flush.interval.ms, 60 s by default), and one entry exists per topic.prefix.
# - Measured relation to the slot: right after a flush confirmed_flush_lsn equals `lsn_commit`,
#   later it is 0 to a few hundred bytes behind the largest LSN the offset holds (with no
#   `lsn_commit` in the offset it equalled `lsn`). It was never ahead of max(lsn_commit,
#   lsn_proc, lsn) while the connector and its slot were intact, which is why a slot ahead of
#   the offset (a slot that was recreated, or moved by another reader) is a finding.
LSN_KEYS = ("lsn_commit", "lsn_proc", "lsn")


@dataclass(frozen=True)
class OffsetEntry:
    partition: dict[str, Any]
    offset: dict[str, Any]

    @property
    def lsn(self) -> int | None:
        """The furthest position the offset records, or None when it has no LSN."""
        values = [v for k in LSN_KEYS if isinstance(v := self.offset.get(k), int)]
        return max(values) if values else None


def parse_offsets(payload: Any) -> list[OffsetEntry]:
    """The entries of a GET /connectors/{name}/offsets response; [] when there are none."""
    if not isinstance(payload, dict) or not isinstance(payload.get("offsets"), list):
        raise RestError("the offsets response has no 'offsets' list")
    out = []
    for item in payload["offsets"]:
        if isinstance(item, dict) and isinstance(item.get("offset"), dict):
            part = item.get("partition")
            out.append(OffsetEntry(part if isinstance(part, dict) else {}, item["offset"]))
    return out


def lsn_to_int(text: str | None) -> int | None:
    """pg_lsn text ('16/B374D848') as the 64-bit integer Debezium stores; None if unusable."""
    if not text:
        return None
    hi, sep, lo = text.partition("/")
    try:
        return (int(hi, 16) << 32) | int(lo, 16) if sep else None
    except ValueError:
        return None


def int_to_lsn(value: int) -> str:
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}"


# ------------------------------------------------------------------------------------ a session


@dataclass
class ConnectorView:
    """One connector of the cluster: its live config and status."""

    name: str
    config: dict[str, str] = field(repr=False)  # may hold secrets: never in a repr or traceback
    status: dict[str, Any]
    kind: str = ""  # "source" / "sink"

    @property
    def klass(self) -> str:
        return self.config.get("connector.class", "")

    @property
    def is_postgres(self) -> bool:
        return self.klass == POSTGRES_CLASS or self.klass.endswith(".PostgresConnector")

    def debezium(self) -> debezium.DebeziumConfig:
        return debezium.from_connect(self.name, self.config)

    @property
    def dbname(self) -> str | None:
        return (self.config.get("database.dbname") or "").strip() or None

    @property
    def slot(self) -> str:
        return (self.config.get("slot.name") or "").strip() or debezium.DEFAULT_SLOT

    @property
    def connector_state(self) -> str:
        return str((self.status.get("connector") or {}).get("state", "UNKNOWN"))

    @property
    def tasks(self) -> list[dict[str, Any]]:
        return [t for t in self.status.get("tasks") or [] if isinstance(t, dict)]


@dataclass
class ConnectSession:
    """What --connect-url found, built once before the checks run (they only read it)."""

    client: ConnectClient | None
    url: str
    wanted: str | None = None  # --connector
    dbname: str = ""  # the database this run is connected to
    version: dict[str, Any] = field(default_factory=dict)
    error: str | None = None  # the cluster could not be read
    all_connectors: dict[str, ConnectorView] = field(default_factory=dict)
    selected: list[ConnectorView] = field(default_factory=list)
    config_error: str | None = None  # the selected connector's config could not be loaded
    _offsets: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def reachable(self) -> bool:
        return self.error is None

    @property
    def postgres_connectors(self) -> list[ConnectorView]:
        return [c for c in self.all_connectors.values() if c.is_postgres]

    def offsets(self, name: str) -> list[OffsetEntry]:
        """Offsets of `name`, fetched when asked (the caller reads the slot first)."""
        if self.client is None:
            raise RestError("no Connect client")
        return parse_offsets(self.client.offsets(name))

    def config(self) -> debezium.DebeziumConfig | None:
        """The live config to run CDC060-069 on: the one selected connector, if it loads."""
        if len(self.selected) != 1:
            return None
        try:
            return self.selected[0].debezium()
        except debezium.ConfigError as exc:
            self.config_error = f"{self.selected[0].name}: {exc}"
            return None


def _views(raw: dict[str, dict[str, Any]]) -> dict[str, ConnectorView]:
    out: dict[str, ConnectorView] = {}
    for name, item in raw.items():
        info = item.get("info") if isinstance(item.get("info"), dict) else {}
        config = info.get("config") if isinstance(info.get("config"), dict) else {}
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        out[name] = ConnectorView(
            name,
            {str(k): "" if v is None else str(v) for k, v in config.items()},
            status,
            str(info.get("type", "")),
        )
    return out


def open_session(url: str, wanted: str | None, dbname: str) -> ConnectSession:
    """Read the cluster and decide which connectors are in scope. Never raises: a cluster that
    cannot be read is `session.error`, which CDC080 reports."""
    session = ConnectSession(client=None, url=url, wanted=wanted, dbname=dbname)
    try:
        session.client = ConnectClient.from_env(url)
        session.url = session.client.base
        try:
            session.version = session.client.root()
        except RestError as exc:
            if exc.status is None:
                raise  # unreachable: do not try again
        session.all_connectors = _views(session.client.connectors())
    except RestError as exc:
        session.error = str(exc)
        if session.client is None:  # refused before the URL was cleaned: never show it raw
            session.url = strip_userinfo(url)
        return session
    if wanted is not None:
        view = session.all_connectors.get(wanted)
        session.selected = [view] if view is not None else []
    else:
        session.selected = [c for c in session.postgres_connectors if c.dbname in (None, dbname)]
    return session
