"""The Kafka Connect REST client: GET only, credentials from the environment, bounded, redacted.

A local HTTP server stands in for a Connect worker; every request it receives is recorded, so the
tests can say exactly what the client sent.
"""

from __future__ import annotations

import json
import ssl
import threading
import time
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pg_cdc_doctor import connect_rest
from pg_cdc_doctor.connect_rest import (
    PASSWORD_ENV,
    USER_ENV,
    ConnectClient,
    ConnectorView,
    ConnectSession,
    RestError,
    int_to_lsn,
    lsn_to_int,
    open_session,
    parse_offsets,
    redact,
)

PG_CLASS = "io.debezium.connector.postgresql.PostgresConnector"


class FakeWorker:
    """routes: path (with query) -> (status, body, headers) or a callable returning that."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.routes: dict[str, object] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence the test output
                pass

            def _serve(self) -> None:
                outer.requests.append((self.command, self.path, dict(self.headers)))
                route = outer.routes.get(self.path)
                if route is None:
                    status, body, headers = 404, {"message": "not found"}, {}
                else:
                    status, body, headers = route() if callable(route) else route
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._serve()

            do_POST = do_PUT = do_DELETE = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def worker():
    w = FakeWorker()
    yield w
    w.stop()


# ------------------------------------------------------------------------------ the transport


def test_only_get_requests_are_sent(worker):
    worker.routes["/"] = (200, {"version": "4.3.1"}, {})
    worker.routes["/connectors?expand=status&expand=info"] = (200, {}, {})
    worker.routes["/connectors/a%20b/offsets"] = (200, {"offsets": []}, {})
    client = ConnectClient(worker.url)
    client.root()
    client.connectors()
    client.offsets("a b")
    assert [m for m, _, _ in worker.requests] == ["GET", "GET", "GET"]
    assert worker.requests[2][1] == "/connectors/a%20b/offsets"  # the name is quoted


def test_the_client_has_no_way_to_write():
    public = {n for n in dir(ConnectClient) if not n.startswith("_")}
    assert public == {"connectors", "from_env", "offsets", "root"}


def test_basic_auth_comes_from_the_environment_only(worker):
    worker.routes["/"] = (200, {"version": "4.3.1"}, {})
    env = {USER_ENV: "ops", PASSWORD_ENV: "s3cret-pw"}
    ConnectClient.from_env(worker.url, env).root()
    expected = "Basic " + b64encode(b"ops:s3cret-pw").decode()
    assert worker.requests[-1][2]["Authorization"] == expected
    ConnectClient.from_env(worker.url, {}).root()
    assert "Authorization" not in worker.requests[-1][2]


def test_user_without_password_is_refused_without_naming_either():
    with pytest.raises(RestError) as err:
        ConnectClient.from_env("http://h:8083", {USER_ENV: "ops"})
    assert "both" in str(err.value)
    assert "ops" not in str(err.value).replace("PGCDC_CONNECT_USER", "")


@pytest.mark.parametrize(
    "url",
    [
        "http://ops:s3cret-pw@host:8083",
        "https://ops@host:8083/",
        "http://:s3cret-pw@host",
    ],
)
def test_credentials_in_the_url_are_refused_and_not_echoed(url):
    with pytest.raises(RestError) as err:
        ConnectClient(url)
    assert "credentials" in str(err.value)
    assert "s3cret-pw" not in str(err.value)
    assert "ops" not in str(err.value).replace("PGCDC_CONNECT_USER", "")


@pytest.mark.parametrize("url", ["host:8083", "ftp://host", "http://", "file:///etc/passwd"])
def test_only_http_and_https_urls_are_accepted(url):
    with pytest.raises(RestError, match="http:// or https://"):
        ConnectClient(url)


def test_the_base_url_is_normalised_without_user_information():
    assert ConnectClient("http://host:8083/").base == "http://host:8083"
    assert ConnectClient("https://host/connect/").base == "https://host/connect"
    assert ConnectClient("http://[::1]:8083").base == "http://[::1]:8083"


def test_repr_never_shows_the_credentials():
    client = ConnectClient("http://h:1", "ops", "s3cret-pw")
    text = repr(client)
    assert "s3cret-pw" not in text
    assert "ops" not in text
    assert "auth=yes" in text


def test_a_401_names_the_variables_not_the_secret(worker):
    worker.routes["/"] = (401, {"message": "Unauthorized"}, {})
    client = ConnectClient(worker.url, "ops", "s3cret-pw")
    with pytest.raises(RestError) as err:
        client.root()
    text = str(err.value)
    assert err.value.status == 401
    assert USER_ENV in text and PASSWORD_ENV in text
    assert "s3cret-pw" not in text


def test_a_secret_in_a_server_error_message_is_redacted(worker):
    worker.routes["/"] = (500, {"message": "bad config password=hunter2 for x"}, {})
    with pytest.raises(RestError) as err:
        ConnectClient(worker.url).root()
    assert "hunter2" not in str(err.value)
    assert "password=***" in str(err.value)


def test_redact_hides_values_after_secretish_keys():
    assert redact("password=abc user=x") == "password=*** user=x"
    assert redact("token: xyz") == "token: ***"
    assert redact("nothing here") == "nothing here"


def test_a_redirect_is_not_followed(worker):
    worker.routes["/"] = (302, b"", {"Location": "/elsewhere"})
    worker.routes["/elsewhere"] = (200, {"version": "x"}, {})
    with pytest.raises(RestError, match="redirect") as err:
        ConnectClient(worker.url, "ops", "pw").root()
    assert err.value.status == 302
    assert [p for _, p, _ in worker.requests] == ["/"]  # the Location was never requested


def test_a_body_that_is_not_json_is_an_error(worker):
    worker.routes["/"] = (200, b"<html>not json</html>", {})
    with pytest.raises(RestError, match="did not answer with JSON"):
        ConnectClient(worker.url).root()


def test_a_binary_body_is_an_error_not_a_crash(worker):
    worker.routes["/"] = (200, b"\xff\xfe\x00", {})
    with pytest.raises(RestError, match="JSON"):
        ConnectClient(worker.url).root()


def test_the_response_size_is_capped(worker, monkeypatch):
    monkeypatch.setattr(connect_rest, "MAX_BYTES", 100)
    worker.routes["/"] = (200, b'{"x": "' + b"a" * 500 + b'"}', {})
    with pytest.raises(RestError, match="larger than"):
        ConnectClient(worker.url).root()


def test_a_closed_port_is_unreachable_not_a_traceback():
    with pytest.raises(RestError, match="cannot reach Kafka Connect"):
        ConnectClient("http://127.0.0.1:1", timeout=2).root()


def test_a_slow_worker_times_out(worker):
    def slow():
        time.sleep(1.5)
        return 200, {}, {}

    worker.routes["/"] = slow
    started = time.monotonic()
    with pytest.raises(RestError, match="cannot reach Kafka Connect"):
        ConnectClient(worker.url, timeout=0.3).root()
    assert time.monotonic() - started < 1.4


def test_tls_certificates_and_host_names_are_verified():
    client = ConnectClient("https://example.invalid")
    https = [h for h in client._opener.handlers if h.__class__.__name__ == "HTTPSHandler"]
    assert https
    context = https[0]._context  # type: ignore[attr-defined]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_connectors_must_be_an_object(worker):
    worker.routes["/connectors?expand=status&expand=info"] = (200, ["a", "b"], {})
    with pytest.raises(RestError, match="did not return an object"):
        ConnectClient(worker.url).connectors()


# --------------------------------------------------------------------------------- the offsets

# What Debezium 3.7.1.Final answered on a real worker (tests/harness_connect.py asserts it).
STREAMING = {
    "offsets": [
        {
            "partition": {"server": "app"},
            "offset": {
                "lsn_proc": 26526832,
                "lsn_events_processed": 1,
                "messageType": "UPDATE",
                "lsn_commit": 26526800,
                "lsn": 26526832,
                "txId": 748,
                "ts_usec": 1796138740887691,
            },
        }
    ]
}
SNAPSHOT_ONLY = {
    "offsets": [
        {
            "partition": {"server": "app"},
            "offset": {
                "last_snapshot_record": True,
                "lsn": 26824040,
                "txId": 763,
                "ts_usec": 1796138786222400,
                "snapshot": "INITIAL",
                "snapshot_completed": True,
            },
        }
    ]
}


def test_parse_offsets_reads_the_streaming_shape():
    (entry,) = parse_offsets(STREAMING)
    assert entry.partition == {"server": "app"}
    assert entry.lsn == 26526832  # the largest of lsn_commit, lsn_proc and lsn


def test_parse_offsets_without_lsn_commit_uses_the_others():
    payload = {"offsets": [{"partition": {"server": "a"}, "offset": {"lsn_proc": 10, "lsn": 12}}]}
    assert parse_offsets(payload)[0].lsn == 12


def test_parse_offsets_of_a_snapshot_only_connector():
    assert parse_offsets(SNAPSHOT_ONLY)[0].lsn == 26824040


def test_an_empty_list_and_an_offset_without_lsn():
    assert parse_offsets({"offsets": []}) == []
    (entry,) = parse_offsets({"offsets": [{"partition": {}, "offset": {"x": "y"}}]})
    assert entry.lsn is None


@pytest.mark.parametrize("payload", [None, [], {"offsets": None}, {"nope": []}, "x"])
def test_parse_offsets_rejects_other_shapes(payload):
    with pytest.raises(RestError, match="no 'offsets' list"):
        parse_offsets(payload)


def test_parse_offsets_skips_malformed_entries():
    payload = {"offsets": ["x", {"offset": None}, {"partition": 1, "offset": {"lsn": 5}}]}
    (entry,) = parse_offsets(payload)
    assert entry.partition == {} and entry.lsn == 5


def test_lsn_conversion_round_trips_pg_lsn_text():
    assert lsn_to_int("0/16B3748") == 0x16B3748
    assert lsn_to_int("16/B374D848") == (0x16 << 32) | 0xB374D848
    assert int_to_lsn(lsn_to_int("16/B374D848")) == "16/B374D848"
    assert int_to_lsn(0) == "0/0"


@pytest.mark.parametrize("text", [None, "", "nonsense", "1/zz", "zz/1"])
def test_lsn_to_int_gives_none_for_unusable_text(text):
    assert lsn_to_int(text) is None


# --------------------------------------------------------------------------------- the session


def listing(**connectors):
    """GET /connectors?expand=status&expand=info for {name: (config, state)}."""
    return {
        name: {
            "info": {"type": "source", "config": config},
            "status": {
                "connector": {"state": state},
                "tasks": [{"id": 0, "state": state}],
            },
        }
        for name, (config, state) in connectors.items()
    }


def pg_config(dbname="app", **extra):
    return {
        "connector.class": PG_CLASS,
        "database.dbname": dbname,
        "topic.prefix": extra.pop("prefix", "app"),
        "database.password": "********",
        **extra,
    }


def serve_cluster(worker, **connectors):
    worker.routes["/"] = (200, {"version": "4.3.1", "kafka_cluster_id": "x"}, {})
    worker.routes["/connectors?expand=status&expand=info"] = (200, listing(**connectors), {})


def test_open_session_selects_the_connectors_of_this_database(worker):
    serve_cluster(
        worker,
        orders=(pg_config("app"), "RUNNING"),
        other=(pg_config("other"), "RUNNING"),
        sink=({"connector.class": "io.confluent.JdbcSinkConnector"}, "RUNNING"),
    )
    s = open_session(worker.url, None, "app")
    assert s.reachable
    assert s.version["version"] == "4.3.1"
    assert [c.name for c in s.selected] == ["orders"]
    assert sorted(s.all_connectors) == ["orders", "other", "sink"]
    assert [c.name for c in s.postgres_connectors] == ["orders", "other"]
    assert s.client is not None and s.url == s.client.base


def test_open_session_with_a_name_selects_that_connector_only(worker):
    serve_cluster(
        worker, orders=(pg_config("app"), "RUNNING"), other=(pg_config("other"), "RUNNING")
    )
    assert [c.name for c in open_session(worker.url, "other", "app").selected] == ["other"]
    assert open_session(worker.url, "nope", "app").selected == []


def test_a_connector_without_database_dbname_is_in_scope(worker):
    serve_cluster(worker, a=({"connector.class": PG_CLASS}, "RUNNING"))
    assert [c.name for c in open_session(worker.url, None, "app").selected] == ["a"]


def test_open_session_never_raises_for_an_unreachable_worker():
    s = open_session("http://127.0.0.1:1", None, "app")
    assert not s.reachable
    assert "cannot reach Kafka Connect" in (s.error or "")


def test_open_session_reports_a_bad_url_as_an_error():
    s = open_session("http://u:p@host:8083", None, "app")
    assert not s.reachable
    assert "credentials" in (s.error or "")
    assert "p@" not in (s.error or "")


def test_a_worker_without_the_root_endpoint_is_still_usable(worker):
    worker.routes["/connectors?expand=status&expand=info"] = (
        200,
        listing(a=(pg_config(), "RUNNING")),
        {},
    )
    s = open_session(worker.url, None, "app")  # GET / answers 404 here
    assert s.reachable and s.version == {}
    assert [c.name for c in s.selected] == ["a"]


def test_a_401_on_the_listing_is_an_error(worker):
    worker.routes["/"] = (401, {"message": "no"}, {})
    worker.routes["/connectors?expand=status&expand=info"] = (401, {"message": "no"}, {})
    s = open_session(worker.url, None, "app")
    assert not s.reachable and "HTTP 401" in (s.error or "")


def test_the_live_config_becomes_a_debezium_config_without_secrets(worker):
    serve_cluster(
        worker,
        orders=(
            pg_config(
                "app",
                **{
                    "slot.name": "orders_slot",
                    "lsn.flush.mode": "manual",
                    "heartbeat.interval.ms": 0,
                },
            ),
            "RUNNING",
        ),
    )
    s = open_session(worker.url, None, "app")
    cfg = s.config()
    assert cfg is not None
    assert cfg.source == "connect:orders"
    assert cfg.slot_name == "orders_slot"
    assert cfg.lsn_flush_mode == "manual"
    assert "database.password" not in cfg.props  # dropped: it is a secret key
    assert "********" not in repr(cfg)


def test_config_is_none_for_zero_or_several_selected_connectors(worker):
    serve_cluster(worker, a=(pg_config(), "RUNNING"), b=(pg_config(prefix="b"), "RUNNING"))
    s = open_session(worker.url, None, "app")
    assert len(s.selected) == 2 and s.config() is None
    assert open_session(worker.url, "nope", "app").config() is None


def test_an_invalid_live_config_is_reported_not_raised(worker):
    serve_cluster(worker, a=(pg_config(**{"lsn.flush.mode": "sometimes"}), "RUNNING"))
    s = open_session(worker.url, None, "app")
    assert s.config() is None
    assert "lsn.flush.mode" in (s.config_error or "")
    assert s.config_error.startswith("a: ")


def test_session_offsets_go_through_the_client(worker):
    serve_cluster(worker, a=(pg_config(), "RUNNING"))
    worker.routes["/connectors/a/offsets"] = (200, STREAMING, {})
    s = open_session(worker.url, None, "app")
    assert s.offsets("a")[0].lsn == 26526832
    with pytest.raises(RestError):
        ConnectSession(client=None, url="u").offsets("a")


def test_connector_view_properties():
    v = ConnectorView(
        "x",
        {"connector.class": PG_CLASS, "slot.name": " s1 ", "database.dbname": "app"},
        {"connector": {"state": "PAUSED"}, "tasks": [{"id": 0, "state": "RUNNING"}, "junk"]},
    )
    assert v.is_postgres and v.slot == "s1" and v.dbname == "app"
    assert v.connector_state == "PAUSED"
    assert v.tasks == [{"id": 0, "state": "RUNNING"}]
    other = ConnectorView("y", {"connector.class": "x.Other"}, {})
    assert not other.is_postgres and other.slot == "debezium" and other.dbname is None
    assert other.connector_state == "UNKNOWN"
