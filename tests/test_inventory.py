"""Inventory checks (WS3): CDC038 snapshot size, CDC077 large objects."""

from __future__ import annotations

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import inventory
from pg_cdc_doctor.connect import ReadOnlyViolation, check_sql
from pg_cdc_doctor.model import Context, Options, TableInfo

GB = 1024**3


def tbl(oid, name, relkind="r", persistence="p", ancestors=(), schema="public"):
    return TableInfo(
        oid, schema, name, relkind, persistence, "d", bool(ancestors), True, False, False, True,
        tuple(ancestors),
    )  # fmt: skip


def make_ctx(db, scope, all_tables=None, settings=None):
    ctx = Context(db, 170000, "17.0", Options(), settings or {})
    ctx.scope_tables = scope
    ctx.all_tables = all_tables if all_tables is not None else list(scope)
    return ctx


# --- the read-only guard ----------------------------------------------------------------------


def test_the_allowlist_has_pg_table_size_and_not_the_total_relation_size():
    check_sql("SELECT pg_table_size(1)")
    with pytest.raises(ReadOnlyViolation):
        check_sql("SELECT pg_total_relation_size(1)")


@pytest.mark.parametrize(
    "sql", [inventory._SIZE_SQL, inventory._LO_COLUMNS_SQL, inventory._HAS_LO_SQL]
)
def test_the_inventory_queries_pass_the_read_only_guard(sql):
    check_sql(sql)


# --- CDC038 -----------------------------------------------------------------------------------


def test_cdc038_sums_the_sizes_and_lists_the_largest():
    db = FakeDb([("pg_table_size", [{"oid": 1, "bytes": GB}, {"oid": 2, "bytes": 2 * 1024**2}])])
    ctx = make_ctx(
        db, [tbl(1, "big"), tbl(2, "small")], settings={"max_slot_wal_keep_size": "5120"}
    )
    (f,) = inventory.snapshot_size(ctx)
    assert (f.id, f.severity, f.subject) == ("CDC038", "info", "scope")
    assert f.title == "Initial snapshot: about 1.0 GB across 2 tables"
    assert f.detail.index("public.big 1.0 GB") < f.detail.index("public.small 2.0 MB")
    assert "5120 MB" in f.fix


def test_cdc038_says_unlimited_when_the_keep_size_is_minus_one():
    db = FakeDb([("pg_table_size", [{"oid": 1, "bytes": 10}])])
    (f,) = inventory.snapshot_size(
        make_ctx(db, [tbl(1, "t")], settings={"max_slot_wal_keep_size": "-1"})
    )
    assert f.title == "Initial snapshot: about 10 B across 1 table"
    assert "unlimited" in f.fix


def test_cdc038_measures_the_leaves_and_rolls_them_up_under_a_partitioned_parent():
    parent = tbl(10, "events", relkind="p")
    leaves = [tbl(11, "events_a", ancestors=(10,)), tbl(12, "events_b", ancestors=(10,))]
    db = FakeDb([("pg_table_size", [{"oid": 11, "bytes": 100}, {"oid": 12, "bytes": 50}])])
    ctx = make_ctx(db, [parent], all_tables=[parent, *leaves])
    (f,) = inventory.snapshot_size(ctx)
    assert "about 150 B across 1 table" in f.title
    assert "public.events 150 B (with its partitions)" in f.detail


def test_cdc038_counts_a_leaf_once_when_parent_and_leaf_are_both_in_scope():
    parent = tbl(10, "events", relkind="p")
    leaf = tbl(11, "events_a", ancestors=(10,))
    seen = []

    def size_rows(params):
        seen.append(params)
        return [{"oid": 11, "bytes": 100}]

    ctx = make_ctx(FakeDb([("pg_table_size", size_rows)]), [parent, leaf])
    (f,) = inventory.snapshot_size(ctx)
    assert "about 100 B across 2 tables" in f.title
    assert seen == [[[11]]]  # only the leaf is measured, once


def test_cdc038_leaves_out_unlogged_tables_and_sends_no_query_without_tables():
    db = FakeDb([])
    assert inventory.snapshot_size(make_ctx(db, [tbl(5, "u", persistence="u")])) == []
    assert inventory.snapshot_size(make_ctx(db, [])) == []
    assert db.queries == []


# --- CDC077 -----------------------------------------------------------------------------------


def lo_rows(*items):
    return [{"relid": r, "col": c, "typ": t, "base": b} for r, c, t, b in items]


def test_cdc077_flags_oid_columns_when_the_database_has_large_objects():
    db = FakeDb(
        [
            ("FROM pg_attribute", lo_rows((1, "body", "oid", None), (2, "pic", "lo", "oid"))),
            ("pg_largeobject_metadata", [{"has_lo": True}]),
        ]
    )
    ctx = make_ctx(db, [tbl(1, "docs"), tbl(2, "images"), tbl(3, "plain")])
    got = inventory.large_objects(ctx)
    assert [(f.id, f.severity, f.subject) for f in got] == [
        ("CDC077", "warn", "public.docs"),
        ("CDC077", "warn", "public.images"),
    ]
    assert "body (oid)" in got[0].detail
    assert "pic (lo over oid)" in got[1].detail
    assert "not replicated" in got[0].detail


def test_cdc077_skips_a_plain_oid_column_when_there_are_no_large_objects():
    db = FakeDb(
        [
            ("FROM pg_attribute", lo_rows((1, "ref", "oid", None), (1, "dom", "myoid", "oid"))),
            ("pg_largeobject_metadata", [{"has_lo": False}]),
        ]
    )
    assert inventory.large_objects(make_ctx(db, [tbl(1, "t")])) == []


def test_cdc077_always_flags_an_lo_column_and_then_does_not_need_the_large_object_query():
    db = FakeDb([("FROM pg_attribute", lo_rows((1, "pic", "lo", "oid")))])
    (f,) = inventory.large_objects(make_ctx(db, [tbl(1, "images")]))
    assert f.subject == "public.images"
    assert all("pg_largeobject_metadata" not in q for q in db.queries)


def test_cdc077_is_quiet_without_matching_columns_and_covers_a_partition_through_its_parent():
    seen = []

    def attr_rows(params):
        seen.append(params)
        return []

    parent = tbl(10, "events", relkind="p")
    leaf = tbl(11, "events_a", ancestors=(10,))
    ctx = make_ctx(FakeDb([("FROM pg_attribute", attr_rows)]), [parent, leaf])
    assert inventory.large_objects(ctx) == []
    assert seen == [[[10]]]  # the leaf is covered by its parent
