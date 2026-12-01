"""CDC080-CDC083 against a scripted Connect cluster and scripted slots.

tests/scenarios/cdc08* run the same checks against Debezium on a real Connect worker
(tests/harness_connect.py); here the cluster and the slots are fakes so every branch is reached.
"""

from __future__ import annotations

from typing import Any

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import kconnect
from pg_cdc_doctor.connect_rest import ConnectorView, ConnectSession, RestError, int_to_lsn
from pg_cdc_doctor.model import Context, Options

PG_CLASS = "io.debezium.connector.postgresql.PostgresConnector"
URL = "http://connect:8083"


class FakeClient:
    def __init__(self, offsets: dict[str, Any], log: list[str]):
        self.offsets_by_name, self.log = offsets, log

    def offsets(self, name: str) -> Any:
        self.log.append(f"offsets:{name}")
        value = self.offsets_by_name.get(name, {"offsets": []})
        if isinstance(value, Exception):
            raise value
        return value


def lsn(text: str) -> int:
    hi, lo = text.split("/")
    return (int(hi, 16) << 32) | int(lo, 16)


def offset(position: str, prefix: str = "app", key: str = "lsn_proc") -> dict[str, Any]:
    return {"offsets": [{"partition": {"server": prefix}, "offset": {key: lsn(position)}}]}


def view(name="orders", state="RUNNING", dbname="app", tasks=None, **config) -> ConnectorView:
    cfg = {
        "connector.class": PG_CLASS,
        "database.dbname": dbname,
        "topic.prefix": name,
        "slot.name": f"{name}_slot",
        **{k: str(v) for k, v in config.items()},
    }
    task_list = [{"id": 0, "state": state}] if tasks is None else tasks
    return ConnectorView(name, cfg, {"connector": {"state": state}, "tasks": task_list})


def slot(name, flush="0/1000", active=True, database="app", temporary=False, retained=2048):
    return {
        "slot_name": name, "plugin": "pgoutput", "database": database, "active": active,
        "temporary": temporary, "confirmed_flush_lsn": flush, "restart_lsn": "0/F00",
        "retained": retained,
    }  # fmt: skip


class Run:
    def __init__(self, views, slots=(), offsets=None, **session_kwargs):
        self.log: list[str] = []
        rows = list(slots)

        def slot_rows(params):
            self.log.append("slots")
            return rows

        self.db = FakeDb(
            [("pg_replication_slots", slot_rows), ("current_database", [{"d": "app"}])]
        )
        by_name = {v.name: v for v in views}
        selected = session_kwargs.pop("selected", [v for v in views if v.is_postgres])
        self.session = ConnectSession(
            client=FakeClient(offsets or {}, self.log),  # type: ignore[arg-type]
            url=URL,
            dbname="app",
            all_connectors=by_name,
            selected=selected,
            **session_kwargs,
        )
        self.ctx = Context(self.db, 170007, "17.7", Options(), {})
        self.ctx.connect = self.session

    def run(self, cid=None):
        found = kconnect.run(self.ctx)
        return [f for f in found if cid is None or f.id == cid]


# ------------------------------------------------------------------------------- CDC080


def test_nothing_is_checked_without_a_session():
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    assert kconnect.run(ctx) == []


def test_an_unreachable_worker_is_one_fail_and_no_query_runs():
    r = Run([], error="cannot reach Kafka Connect at http://connect:8083: URLError")
    found = r.run()
    assert [(f.id, f.severity) for f in found] == [("CDC080", "fail")]
    assert "cannot reach Kafka Connect" in found[0].detail
    assert r.db.queries == [] and r.log == []


def test_a_named_connector_that_does_not_exist_fails_and_lists_the_others():
    r = Run([view("orders")], wanted="nope", selected=[])
    (f,) = r.run("CDC080")
    assert f.severity == "fail" and f.subject == "nope"
    assert "is not on the Connect cluster" in f.title and "orders" in f.detail


def test_a_named_connector_of_another_class_fails():
    sink = ConnectorView("sink", {"connector.class": "io.confluent.JdbcSinkConnector"}, {})
    r = Run([sink], wanted="sink", selected=[sink])
    (f,) = r.run("CDC080")
    assert f.severity == "fail" and "not a Debezium PostgreSQL connector" in f.title
    assert "JdbcSinkConnector" in f.detail
    assert r.run("CDC081") == []


def test_no_connector_for_this_database_is_a_warn_that_names_the_others():
    r = Run([view("other", dbname="elsewhere")], selected=[])
    (f,) = r.run("CDC080")
    assert f.severity == "warn" and "captures database 'app'" in f.title
    assert "other: elsewhere" in f.detail


def test_a_live_config_that_cannot_be_checked_is_a_warn_and_the_rest_still_runs():
    r = Run([view("orders")], slots=[slot("orders_slot")], config_error="orders: bad value")
    findings = r.run()
    cdc080 = [f for f in findings if f.id == "CDC080"]
    assert [f.severity for f in cdc080] == ["warn"]
    assert "CDC060-CDC069 are skipped" in cdc080[0].detail
    assert any(f.id == "CDC081" for f in findings)


def test_several_connectors_without_a_name_are_an_info():
    r = Run([view("a"), view("b")], slots=[slot("a_slot"), slot("b_slot")])
    (f,) = r.run("CDC080")
    assert f.severity == "info" and "2 connectors capture" in f.title


def test_a_healthy_cluster_is_ok_and_names_what_was_checked():
    orders = view("orders")
    r = Run(
        [orders, view("other", dbname="elsewhere")],
        slots=[slot("orders_slot")],
        selected=[orders],
    )
    (f,) = r.run("CDC080")
    assert f.severity == "ok" and "2 connector(s), 1 checked: orders" in f.title


def test_the_worker_version_is_in_the_ok_title():
    r = Run([view("orders")], slots=[slot("orders_slot")], version={"version": "4.3.1"})
    assert "Kafka Connect 4.3.1 at" in r.run("CDC080")[0].title


# ------------------------------------------------------------------------------- CDC081


def test_running_connector_and_tasks_are_ok():
    r = Run([view("orders", tasks=[{"id": 0, "state": "RUNNING"}, {"id": 1, "state": "RUNNING"}])],
            slots=[slot("orders_slot")])  # fmt: skip
    (f,) = r.run("CDC081")
    assert f.severity == "ok" and "2 task(s) are RUNNING" in f.title


def test_a_failed_task_fails_with_the_first_line_of_its_trace_and_the_retained_wal():
    trace = "io.debezium.DebeziumException: boom password=hunter2\n\tat a.b.C(D.java:1)\n"
    v = view("orders", state="RUNNING", tasks=[{"id": 0, "state": "FAILED", "trace": trace}])
    r = Run([v], slots=[slot("orders_slot", active=False, retained=5 * 1024**3)])
    (f,) = r.run("CDC081")
    assert f.severity == "fail" and "task 0 is FAILED" in f.title
    assert "io.debezium.DebeziumException: boom" in f.detail
    assert "hunter2" not in f.detail and "D.java" not in f.detail
    assert "is not being read and holds 5.0 GB" in f.detail
    assert "tasks/<id>/restart" in f.fix


@pytest.mark.parametrize("state", ["PAUSED", "STOPPED", "UNASSIGNED", "RESTARTING"])
def test_other_states_are_a_warn(state):
    r = Run([view("orders", state=state)], slots=[slot("orders_slot")])
    (f,) = r.run("CDC081")
    assert f.severity == "warn" and state in f.title


def test_a_running_connector_without_tasks_is_a_warn():
    r = Run([view("orders", tasks=[])], slots=[slot("orders_slot")])
    (f,) = r.run("CDC081")
    assert f.severity == "warn" and "no tasks" in f.title


def test_connectors_of_another_database_are_not_judged():
    r = Run([view("a"), view("other", dbname="elsewhere", state="FAILED")],
            slots=[slot("a_slot")])  # fmt: skip
    assert [f.subject for f in r.run("CDC081")] == ["a"]


# ------------------------------------------------------------------------------- CDC082


def test_a_slot_behind_the_offset_is_ok():
    r = Run([view()], [slot("orders_slot", "0/1000")], {"orders": offset("0/1100", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "ok" and "at or behind" in f.title and "(256 B)" in f.title


def test_a_slot_at_the_offset_is_ok():
    r = Run([view()], [slot("orders_slot", "0/1000")], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "ok" and "(" not in f.title


def test_the_largest_lsn_key_of_the_offset_counts():
    payload = {"offsets": [{"partition": {"server": "orders"},
                            "offset": {"lsn": lsn("0/900"), "lsn_proc": lsn("0/1000"),
                                       "lsn_commit": lsn("0/800")}}]}  # fmt: skip
    r = Run([view()], [slot("orders_slot", "0/1000")], {"orders": payload})
    assert r.run("CDC082")[0].severity == "ok"


def test_a_slot_ahead_of_the_offset_fails_and_says_what_happens_next():
    r = Run([view()], [slot("orders_slot", "0/2000")], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "fail" and f.subject == "orders_slot"
    assert "4.0 KB ahead of connector 'orders's offset" in f.title
    assert "confirms 0/2000" in f.detail and int_to_lsn(lsn("0/1000")) in f.detail
    # measured on Debezium 3.7.1: the outcome depends on the offset the connector holds
    assert "FAILS" in f.detail and "silent gap" in f.detail
    assert "snapshot only" in f.detail
    assert f.fix.startswith("Re-snapshot")


def test_connector_and_driver_mode_makes_a_slot_ahead_an_info():
    v = view(**{"lsn.flush.mode": "connector_and_driver"})
    r = Run([v], [slot("orders_slot", "0/2000")], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "info" and "keep-alive positions" in f.detail


def test_the_deprecated_flush_switch_is_not_treated_as_driver_mode():
    v = view(**{"flush.lsn.source": "false"})
    r = Run([v], [slot("orders_slot", "0/2000")], {"orders": offset("0/1000", "orders")})
    assert r.run("CDC082")[0].severity == "fail"


def test_a_missing_slot_with_offsets_fails():
    r = Run([view()], [], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "fail" and "is gone" in f.title
    assert "no longer available on the server" in f.detail


def test_a_missing_slot_is_an_info_when_snapshot_mode_is_always():
    r = Run([view(**{"snapshot.mode": "always"})], [], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "info" and "closes the gap" in f.detail


def test_no_offset_yet_is_ok():
    r = Run([view()], [slot("orders_slot")], {"orders": {"offsets": []}})
    (f,) = r.run("CDC082")
    assert f.severity == "ok" and "no offset yet" in f.title


def test_a_slot_without_a_position_is_not_compared():
    r = Run([view()], [slot("orders_slot", flush=None)], {"orders": offset("0/1000", "orders")})
    (f,) = r.run("CDC082")
    assert f.severity == "info" and "no confirmed_flush_lsn" in f.title


def test_only_the_offset_of_this_connectors_topic_prefix_counts():
    payload = {"offsets": [
        {"partition": {"server": "someone-else"}, "offset": {"lsn": lsn("0/9000")}},
        {"partition": {"server": "orders"}, "offset": {"lsn": lsn("0/1000")}},
    ]}  # fmt: skip
    r = Run([view()], [slot("orders_slot", "0/1000")], {"orders": payload})
    assert r.run("CDC082")[0].severity == "ok"


@pytest.mark.parametrize("status", [404, 501, 500])
def test_an_offsets_endpoint_that_fails_is_an_info_not_a_crash(status):
    r = Run([view()], [slot("orders_slot")], {"orders": RestError("HTTP trouble", status)})
    (f,) = r.run("CDC082")
    assert f.severity == "info" and "could not be read" in f.title
    assert ("KIP-875" in f.detail) == (status in (404, 501))


def test_the_slots_are_read_before_the_offsets():
    r = Run([view()], [slot("orders_slot")], {"orders": offset("0/1000", "orders")})
    r.run()
    assert r.log.index("slots") < r.log.index("offsets:orders")


# ------------------------------------------------------------------------------- CDC083


def test_two_connectors_on_one_slot_fail():
    a = view("a", **{"slot.name": "shared", "database.hostname": "db"})
    b = view("b", **{"slot.name": "shared", "database.hostname": "db"})
    r = Run([a, b], [slot("shared")])
    (f,) = r.run("CDC083")
    assert f.severity == "fail" and f.subject == "shared"
    assert "used by 2 connectors: a, b" in f.title and "db:5432" in f.detail


def test_the_same_slot_name_on_two_servers_is_not_shared():
    a = view("a", **{"slot.name": "dbz", "database.hostname": "one"})
    b = view("b", **{"slot.name": "dbz", "database.hostname": "two"})
    r = Run([a, b], [slot("dbz")])
    assert [f.severity for f in r.run("CDC083")] == ["ok"]


def test_an_inactive_slot_nobody_uses_is_an_orphan_with_its_wal():
    r = Run([view()], [slot("orders_slot"), slot("old_slot", active=False, retained=3 * 1024**3)])
    (f,) = r.run("CDC083")
    assert f.severity == "warn" and f.subject == "old_slot"
    assert "holds 3.0 GB" in f.title and "pg_drop_replication_slot('old_slot')" in f.fix


@pytest.mark.parametrize(
    "extra",
    [
        slot("x", active=True),
        slot("x", active=False, temporary=True),
        slot("x", active=False, database="elsewhere"),
    ],
)
def test_active_temporary_and_foreign_database_slots_are_not_orphans(extra):
    r = Run([view()], [slot("orders_slot"), extra])
    assert [f.severity for f in r.run("CDC083")] == ["ok"]


def test_a_slot_of_a_connector_on_another_database_is_not_an_orphan():
    other = view("other", dbname="elsewhere")
    r = Run([view(), other], [slot("orders_slot"), slot("other_slot", active=False)])
    assert [f.severity for f in r.run("CDC083")] == ["ok"]


def test_a_connector_slot_that_does_not_exist_yet_is_an_info_while_not_running():
    r = Run([view(state="UNASSIGNED")], [])
    (f,) = r.run("CDC083")
    assert f.severity == "info" and "does not exist yet" in f.title


def test_a_running_connector_without_a_slot_is_not_flagged_by_cdc083():
    r = Run([view()], [])
    assert [f.severity for f in r.run("CDC083")] == ["ok"]


def test_slots_are_cached_for_the_other_checks():
    r = Run([view()], [slot("orders_slot")])
    r.run()
    assert r.log.count("slots") == 1
    assert "connect_slots" in r.ctx.facts and r.ctx.facts["connect_db"] == "app"


def test_a_standby_reads_the_replay_position_for_the_retained_wal():
    r = Run([view()], [slot("orders_slot")])
    r.ctx.in_recovery = True
    r.run()
    assert "pg_last_wal_replay_lsn()" in r.db.queries[0]
