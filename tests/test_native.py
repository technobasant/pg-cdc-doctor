"""Native logical replication checks (CDC070-075, 078, 079) on scripted facts. No database.

The unit tests build the gathered facts by hand; the end-to-end tests at the bottom script both
servers and send every query through the read-only guard, for every combination of publisher and
subscriber major version that matters (the stats columns differ per version).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import native
from pg_cdc_doctor.checks.catalog import CHECKS
from pg_cdc_doctor.connect import ReadOnlyViolation, check_sql
from pg_cdc_doctor.model import Context, Options

# ---------------------------------------------------------------------------------------- builders


def ctx_for(major: int = 17, *, db: Any = None, target: Any = None, **opts: Any) -> Context:
    ctx = Context(db or FakeDb([]), major * 10000, f"{major}.0", Options(**opts), {})
    ctx.target = target if target is not None else FakeDb([])
    return ctx


def sub(
    name: str = "sub1",
    *,
    subid: int = 1,
    enabled: bool = True,
    slot: str | None = "sub1",
    pubs: tuple[str, ...] = ("p",),
    failover: bool = False,
    binary: bool = False,
) -> dict[str, Any]:
    return {
        "subid": subid,
        "name": name,
        "enabled": enabled,
        "slot": slot,
        "publications": list(pubs),
        "binary": binary,
        "failover": failover,
        "here": True,
    }


def scope(s: dict[str, Any] | None, pubs: tuple[str, ...] = ("p",)) -> dict[str, Any]:
    if s is None:
        return {"name": None, "sub": None, "pubs": list(pubs)}
    return {"name": s["name"], "sub": s, "pubs": list(s["publications"])}


def col(type_: str = "pg_catalog.int4", *, notnull: bool = False, hasdef: bool = False,
        identity: str = "", generated: str = "") -> dict[str, Any]:  # fmt: skip
    return {
        "type": type_,
        "notnull": notnull,
        "hasdef": hasdef,
        "identity": identity,
        "generated": generated,
    }


def ptable(
    name: str = "orders",
    *,
    oid: int = 1,
    replident: str = "d",
    pk: tuple[str, ...] = ("id",),
    ri: tuple[str, ...] = (),
    columns: tuple[str, ...] = ("id", "v"),
    pubname: str = "p",
) -> dict[str, Any]:
    return {
        "pubname": pubname,
        "schema": "public",
        "name": name,
        "oid": oid,
        "replident": replident,
        "columns": list(columns),
        "pk": list(pk),
        "ri": list(ri),
    }


def index(am: str = "btree", *, partial: bool = False, valid: bool = True,
          leading_column: bool = True) -> dict[str, Any]:  # fmt: skip
    return {"am": am, "partial": partial, "valid": valid, "leading_column": leading_column}


def stable(
    name: str = "orders",
    *,
    relkind: str = "r",
    replident: str = "d",
    pk: tuple[str, ...] = ("id",),
    ri: tuple[str, ...] = (),
    columns: dict[str, dict[str, Any]] | None = None,
    indexes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "oid": 100,
        "schema": "public",
        "name": name,
        "relkind": relkind,
        "replident": replident,
        "pk": list(pk),
        "ri": list(ri),
        "columns": columns if columns is not None else {"id": col(), "v": col("pg_catalog.text")},
        "indexes": indexes or [],
    }


def facts(
    *,
    tmajor: int = 17,
    subs: list[dict[str, Any]] | None = None,
    scopes: list[dict[str, Any]] | None = None,
    pubtabs: list[dict[str, Any]] | None = None,
    target_tables: list[dict[str, Any]] | None = None,
    pubs: dict[str, dict[str, Any]] | None = None,
    settings: dict[str, int] | None = None,
    rels: dict[int, list[dict[str, Any]]] | None = None,
    stats: dict[int, dict[str, Any]] | None = None,
    workers: dict[int, dict[str, Any]] | None = None,
    slots: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    subs = subs if subs is not None else [sub()]
    return {
        "tmajor": tmajor,
        "slots": slots if slots is not None else {},
        "all_subs": subs,
        "scopes": scopes if scopes is not None else [scope(s) for s in subs],
        "pubs": pubs
        if pubs is not None
        else {"p": {"pubname": "p", "pubupdate": True, "pubdelete": True, "allsequences": False}},
        "pubtabs": pubtabs if pubtabs is not None else [ptable()],
        "settings": {
            "max_logical_replication_workers": 4,
            "max_worker_processes": 8,
            "max_sync_workers_per_subscription": 2,
            "max_replication_slots": 10,
            "max_active_replication_origins": 10,
            **(settings or {}),
        },
        "rels": defaultdict(list, rels or {1: [rel("orders", "r")]}),
        "stats": stats or {},
        "workers": workers if workers is not None else {1: {"subid": 1, "apply": 1, "sync": 0}},
        "blockers": defaultdict(list),
        "target_tables": {
            (t["schema"], t["name"]): t
            for t in (target_tables if target_tables is not None else [stable()])
        },
        "pub_types": {1: {"id": "pg_catalog.int4", "v": "pg_catalog.text"}},
    }


def rel(name: str, state: str, relkind: str = "r", lsn: str | None = None) -> dict[str, Any]:
    return {"schema": "public", "name": name, "relkind": relkind, "state": state, "lsn": lsn}


def of(findings, cid):
    return [f for f in findings if f.id == cid]


def sevs(findings, cid):
    return [f.severity for f in of(findings, cid)]


# ------------------------------------------------------------------------------------- the catalog


def test_catalog_entries_cite_documentation_urls():
    for cid in ("CDC070", "CDC071", "CDC072", "CDC073", "CDC074", "CDC075", "CDC078", "CDC079"):
        entry = CHECKS[cid]
        assert "https://www.postgresql.org/docs/" in entry["why"], cid
        assert entry["area"] == "native"


def test_failover_check_is_listed_for_17_and_later_only():
    assert CHECKS["CDC078"]["versions"] == "17-19"
    assert all(CHECKS[c]["versions"] == "13-19" for c in ("CDC070", "CDC073", "CDC079"))


# -------------------------------------------------------------------------------- the read guard


def test_pg_get_sequence_data_is_allowed_and_its_neighbours_are_not():
    sql = (
        "SELECT d.last_value, d.page_lsn::text FROM pg_class c,"
        " LATERAL pg_get_sequence_data(c.oid) AS d WHERE c.relkind = 'S'"
    )
    assert check_sql(sql)
    for bad in ("pg_sequence_last_value", "pg_get_serial_sequence", "pg_sequence_parameters"):
        with pytest.raises(ReadOnlyViolation):
            check_sql(f"SELECT {bad}(1)")
    for bad in ("nextval", "setval", "lastval"):
        with pytest.raises(ReadOnlyViolation):
            check_sql(f"SELECT {bad}('s')")


# ------------------------------------------------------------------------- stats columns by version


@pytest.mark.parametrize(
    ("tmajor", "expected", "absent"),
    [
        (13, [], []),
        (14, [], []),
        (15, ["apply_error_count", "sync_error_count"], ["confl_insert_exists"]),
        (16, ["apply_error_count", "sync_error_count"], ["confl_insert_exists"]),
        (17, ["apply_error_count", "sync_error_count"], ["confl_insert_exists"]),
        (
            18,
            ["apply_error_count", "sync_error_count", "confl_insert_exists",
             "confl_delete_missing"],
            ["confl_update_deleted", "sync_seq_error_count"],
        ),
        (
            19,
            ["apply_error_count", "sync_seq_error_count", "sync_table_error_count",
             "confl_update_deleted", "confl_insert_exists"],
            ["sync_error_count"],
        ),
    ],
)  # fmt: skip
def test_stats_columns_follow_the_subscribers_version(tmajor, expected, absent):
    cols = native._stats_columns(tmajor)
    for c in expected:
        assert c in cols
    for c in absent:
        assert c not in cols
    assert len(cols) == len(set(cols))


# ---------------------------------------------------------------------------------------- CDC070


def test_cdc070_ok_with_room():
    ctx = ctx_for()
    out = native._capacity(ctx, facts())
    assert sevs(out, "CDC070") == ["ok"]
    assert not out[0].fix_sql


def test_cdc070_fails_when_workers_are_fewer_than_enabled_subscriptions():
    s1, s2 = sub("a", subid=1), sub("b", subid=2, slot="b")
    g = facts(
        subs=[s1, s2],
        settings={"max_logical_replication_workers": 1},
        rels={1: [rel("orders", "r")], 2: [rel("orders", "r")]},
    )
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["fail"]
    f = out[0]
    assert f.subject == "max_logical_replication_workers"
    assert "ALTER SYSTEM SET max_logical_replication_workers = 2;" in f.fix_sql[0]
    assert f.fix_kind == "restart"
    assert all("TARGET" in s.splitlines()[0] for s in f.fix_sql)
    assert g["blockers"]["a"] and g["blockers"]["b"]


def test_cdc070_fails_when_no_sync_worker_can_copy_a_pending_table():
    g = facts(
        settings={"max_sync_workers_per_subscription": 0},
        rels={1: [rel("orders", "i")]},
    )
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["fail"]
    f = out[0]
    assert f.subject == "max_sync_workers_per_subscription"
    assert f.fix_kind == "online"
    assert any("pg_reload_conf" in s for s in f.fix_sql)
    assert "max_sync_workers_per_subscription = 2;" in f.fix_sql[0]


def test_cdc070_warns_when_the_apply_worker_takes_the_only_worker_and_tables_wait():
    g = facts(settings={"max_logical_replication_workers": 1}, rels={1: [rel("orders", "d")]})
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["warn"]
    assert "ALTER SYSTEM SET max_logical_replication_workers = 2;" in out[0].fix_sql[0]
    assert not g["blockers"]["sub1"]


def test_cdc070_warns_on_too_few_worker_processes():
    g = facts(settings={"max_worker_processes": 4, "max_logical_replication_workers": 4})
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["warn"]
    assert out[0].subject == "max_worker_processes"
    assert "= 5;" in out[0].fix_sql[0]


@pytest.mark.parametrize(
    ("tmajor", "setting"),
    [(16, "max_replication_slots"), (17, "max_replication_slots"),
     (18, "max_active_replication_origins"), (19, "max_active_replication_origins")],
)  # fmt: skip
def test_cdc070_names_the_origin_limit_of_the_subscribers_version(tmajor, setting):
    g = facts(tmajor=tmajor, settings={setting: 0})
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["fail"]
    assert out[0].subject == setting


def test_cdc070_counts_a_planned_subscription_for_a_publication_without_one():
    g = facts(subs=[], scopes=[scope(None)], settings={"max_logical_replication_workers": 0})
    out = native._capacity(ctx_for(), g)
    assert sevs(out, "CDC070") == ["fail"]


def test_cdc070_is_silent_without_any_scope():
    assert native._capacity(ctx_for(), facts(subs=[], scopes=[])) == []


# ---------------------------------------------------------------------------------------- CDC071


def tables(g, ctx=None):
    return native._tables(ctx or ctx_for(), g)


def test_cdc071_ok_when_the_table_matches():
    out = tables(facts())
    assert sevs(out, "CDC071") == ["ok"]
    assert sevs(out, "CDC072") == ["ok"]


def test_cdc071_fails_for_a_missing_table():
    g = facts(target_tables=[])
    out = tables(g)
    assert sevs(out, "CDC071") == ["fail"]
    assert "does not exist on the subscriber" in out[0].title
    assert g["blockers"]["sub1"]
    assert not of(out, "CDC072")


def test_cdc071_fails_when_the_subscriber_relation_is_a_view():
    out = tables(facts(target_tables=[stable(relkind="v")]))
    assert sevs(out, "CDC071") == ["fail"]
    assert "a view" in out[0].title


def test_cdc071_fails_for_a_missing_published_column():
    out = tables(facts(target_tables=[stable(columns={"id": col()})]))
    assert sevs(out, "CDC071") == ["fail"]
    assert "v are missing" in out[0].detail


def test_cdc071_respects_a_column_list():
    g = facts(
        pubtabs=[ptable(columns=("id",))],
        target_tables=[stable(columns={"id": col()})],
    )
    assert sevs(tables(g), "CDC071") == ["ok"]


def test_cdc071_fails_for_an_unpublished_not_null_column_without_a_default():
    columns = {"id": col(), "extra": col("pg_catalog.text", notnull=True)}
    g = facts(pubtabs=[ptable(columns=("id",))], target_tables=[stable(columns=columns)])
    out = tables(g)
    assert sevs(out, "CDC071") == ["fail"]
    assert "extra" in out[0].detail


@pytest.mark.parametrize(
    "extra",
    [
        col("pg_catalog.text", notnull=True, hasdef=True),
        col("pg_catalog.int4", notnull=True, identity="a"),
        col("pg_catalog.int4", notnull=True, generated="s"),
        col("pg_catalog.text", notnull=False),
    ],
)
def test_cdc071_allows_extra_columns_that_fill_themselves(extra):
    columns = {"id": col(), "extra": extra}
    g = facts(pubtabs=[ptable(columns=("id",))], target_tables=[stable(columns=columns)])
    assert sevs(tables(g), "CDC071") == ["ok"]


def test_cdc071_warns_when_a_type_differs():
    g = facts(target_tables=[stable(columns={"id": col(), "v": col("pg_catalog.int4")})])
    out = tables(g)
    assert sevs(out, "CDC071") == ["warn"]
    assert "v is pg_catalog.text on the publisher and pg_catalog.int4" in out[0].detail
    assert not g["blockers"]["sub1"]


def test_cdc071_fails_for_a_type_difference_with_binary():
    g = facts(
        subs=[sub(binary=True)],
        target_tables=[stable(columns={"id": col(), "v": col("pg_catalog.int4")})],
    )
    assert sevs(tables(g), "CDC071") == ["fail"]


# ---------------------------------------------------------------------------------------- CDC072


def ident(pt, tt, tmajor=17, pub=None):
    return native._identity_problem(pt, tt, tmajor, pub or {"pubupdate": True, "pubdelete": True})


def test_cdc072_fails_without_a_key_on_the_subscriber():
    got = ident(ptable(), stable(pk=()))
    assert got and got[0] == "fail"
    assert "first UPDATE or DELETE stops the subscription" in got[1]


def test_cdc072_fails_when_the_subscriber_key_is_not_sent():
    got = ident(ptable(pk=("id",)), stable(pk=("v",)))
    assert got and got[0] == "fail"
    assert "includes v" in got[1]


def test_cdc072_accepts_a_subscriber_key_inside_the_publishers_identity():
    assert ident(ptable(pk=("id", "v")), stable(pk=("id",))) is None


def test_cdc072_uses_the_replica_identity_index_when_set():
    same = ptable(replident="i", pk=(), ri=("id",))
    assert ident(same, stable(replident="i", pk=(), ri=("id",))) is None
    got = ident(ptable(replident="i", pk=(), ri=("id",)), stable(replident="d", pk=()))
    assert got and got[0] == "fail"


def test_cdc072_is_silent_when_the_publisher_has_no_identity():
    assert ident(ptable(pk=()), stable(pk=())) is None


def test_cdc072_is_silent_when_the_publication_sends_no_update_or_delete():
    pub = {"pubupdate": False, "pubdelete": False}
    assert ident(ptable(), stable(pk=()), pub=pub) is None


def test_cdc072_full_without_any_index_warns():
    got = ident(ptable(replident="f", pk=()), stable(pk=()))
    assert got and got[0] == "warn"


def test_cdc072_full_with_a_key_is_fine_on_any_version():
    assert ident(ptable(replident="f", pk=()), stable(pk=("id",)), tmajor=13) is None


@pytest.mark.parametrize(
    ("tmajor", "idx", "silent"),
    [
        (15, index(), False),
        (16, index(), True),
        (17, index(), True),
        (16, index("hash"), False),
        (17, index("hash"), True),
        (16, index(partial=True), False),
        (16, index(valid=False), False),
        (16, index(leading_column=False), False),
        (16, index("gin"), False),
    ],
)
def test_cdc072_full_with_a_plain_index_depends_on_the_subscribers_version(tmajor, idx, silent):
    got = ident(ptable(replident="f", pk=()), stable(pk=(), indexes=[idx]), tmajor=tmajor)
    assert (got is None) is silent
    if got:
        assert got[0] == "warn"


def test_cdc072_is_reported_once_for_a_table_read_by_two_subscriptions():
    s1, s2 = sub("a", subid=1), sub("b", subid=2, slot="b")
    g = facts(
        subs=[s1, s2],
        target_tables=[stable(pk=())],
        rels={1: [rel("orders", "r")], 2: [rel("orders", "r")]},
    )
    out = tables(g)
    assert sevs(out, "CDC072") == ["fail"]
    assert g["blockers"]["a"] and g["blockers"]["b"]


# ---------------------------------------------------------------------------------------- CDC073


def seq_ctx(pub_rows, sub_rows, *, major=17, tmajor=17):
    db = FakeDb([("FROM pg_depend d", pub_rows)])
    target = FakeDb([("FROM pg_sequences", sub_rows)])
    return ctx_for(major, db=db, target=target)


def seq(name="orders_id_seq", last=50, inc=1):
    return {"schema": "public", "name": name, "last_value": last, "increment_by": inc}


def test_cdc073_before_19_warns_and_sets_the_value_on_the_target():
    ctx = seq_ctx([seq(last=50)], [seq(last=1)])
    g = facts()
    out = native._sequences(ctx, g)
    assert sevs(out, "CDC073") == ["warn"]
    f = out[0]
    assert "setval('public.orders_id_seq', 50, true)" in f.fix_sql[0]
    assert "TARGET" in f.fix_sql[0].splitlines()[0]
    assert "sequences are not replicated" in f.title
    assert f.fix_kind == "online"
    assert g["blockers"]["sub1"]


def test_cdc073_before_19_is_ok_when_the_subscriber_is_not_behind():
    ctx = seq_ctx([seq(last=50)], [seq(last=50)])
    assert sevs(native._sequences(ctx, facts()), "CDC073") == ["ok"]
    ctx = seq_ctx([seq(last=50)], [seq(last=900)])
    assert sevs(native._sequences(ctx, facts()), "CDC073") == ["ok"]


def test_cdc073_a_descending_sequence_is_behind_when_the_subscriber_is_higher():
    ctx = seq_ctx([seq(last=-5, inc=-1)], [seq(last=0, inc=-1)])
    assert sevs(native._sequences(ctx, facts()), "CDC073") == ["warn"]


def test_cdc073_treats_a_sequence_missing_on_the_subscriber_as_not_checkable():
    ctx = seq_ctx([seq(last=50)], [])
    assert sevs(native._sequences(ctx, facts()), "CDC073") == ["ok"]


def test_cdc073_is_silent_without_owned_sequences():
    ctx = seq_ctx([], [])
    assert native._sequences(ctx, facts()) == []


PAGE_SQL = "pg_get_sequence_data"


def seq19(last, lsn, inc=1, name="orders_id_seq"):
    return {"schema": "public", "name": name, "last_value": last, "page_lsn": lsn,
            "increment_by": inc}  # fmt: skip


def g19(state="r", lsn="0/3000000", *, allsequences=True):
    return facts(
        tmajor=19,
        pubs={"p": {"pubname": "p", "pubupdate": True, "pubdelete": True,
                    "allsequences": allsequences}},
        rels={1: [rel("orders", "r"), rel("orders_id_seq", state, "S", lsn)]},
    )  # fmt: skip


def ctx19(pub_row, sub_row):
    return ctx_for(
        19,
        db=FakeDb([(PAGE_SQL, [pub_row] if pub_row else [])]),
        target=FakeDb([(PAGE_SQL, [sub_row] if sub_row else [])]),
    )


def test_cdc073_19_ok_when_synchronized_and_equal():
    ctx = ctx19(seq19(50, "0/3000000"), seq19(50, "0/3000000"))
    out = native._sequences(ctx, g19())
    assert sevs(out, "CDC073") == ["ok"]


def test_cdc073_19_warns_for_a_sequence_that_is_not_ready():
    ctx = ctx19(seq19(50, "0/3000000"), seq19(1, "0/0"))
    g = g19(state="i", lsn=None)
    out = native._sequences(ctx, g)
    assert sevs(out, "CDC073") == ["warn"]
    assert "not synchronized yet" in out[0].detail
    assert "REFRESH SEQUENCES;" in out[0].fix_sql[0]
    assert "TARGET" in out[0].fix_sql[0].splitlines()[0]
    assert g["blockers"]["sub1"]


def test_cdc073_19_warns_when_the_page_lsn_moved_since_the_sync():
    ctx = ctx19(seq19(90, "0/3000100"), seq19(50, "0/3000000"))
    out = native._sequences(ctx, g19())
    assert sevs(out, "CDC073") == ["warn"]
    assert "changed on the publisher since the last sync" in out[0].detail


def test_cdc073_19_warns_for_drift_the_lsn_does_not_show():
    ctx = ctx19(seq19(48, "0/3000000"), seq19(45, "0/3000000"))
    out = native._sequences(ctx, g19())
    assert sevs(out, "CDC073") == ["warn"]
    assert "same page LSN but a different value" in out[0].detail


def test_cdc073_19_without_sequence_entries_suggests_refresh_publication_first():
    g = g19()
    g["rels"][1] = [rel("orders", "r")]
    out = native._sequences(ctx19(None, None), g)
    assert sevs(out, "CDC073") == ["warn"]
    assert "REFRESH PUBLICATION;" in out[0].fix_sql[0]
    assert "REFRESH SEQUENCES;" in out[1].fix_sql[0] if len(out) > 1 else True
    assert len(out[0].fix_sql) == 2


def test_cdc073_uses_the_value_comparison_when_the_publisher_is_older_than_19():
    """A 19 subscriber of an 18 publisher cannot use the sequence states."""
    ctx = seq_ctx([seq(last=50)], [seq(last=1)], major=18)
    g = g19()
    assert sevs(native._sequences(ctx, g), "CDC073") == ["warn"]
    assert "setval" in native._sequences(ctx, g19())[0].fix_sql[0]


# ---------------------------------------------------------------------------------------- CDC074


def states(g, ctx=None):
    return native._states(ctx or ctx_for(), g)


def test_cdc074_warns_without_a_subscription():
    out = states(facts(subs=[], scopes=[]))
    assert sevs(out, "CDC074") == ["warn"]
    assert out[0].subject == "subscriptions"


def test_cdc074_preflight_for_a_publication_without_a_subscription():
    out = states(facts(subs=[], scopes=[scope(None)]))
    assert sevs(out, "CDC074") == ["warn"]
    assert "CREATE SUBSCRIPTION" in out[0].fix


def test_cdc074_ok_when_everything_runs():
    out = states(facts())
    assert sevs(out, "CDC074") == ["ok"]


def test_cdc074_fails_when_the_publication_is_missing_on_the_publisher():
    out = states(facts(pubs={}))
    assert sevs(out, "CDC074") == ["fail"]
    assert "does not exist on the publisher" in out[0].title


def test_cdc074_warns_for_a_disabled_subscription_and_blocks_cutover():
    g = facts(subs=[sub(enabled=False)], workers={})
    out = states(g)
    assert sevs(out, "CDC074") == ["warn"]
    assert "disabled" in out[0].title
    assert g["blockers"]["sub1"]


def test_cdc074_fails_when_enabled_without_an_apply_worker():
    out = states(facts(workers={}))
    assert sevs(out, "CDC074") == ["fail"]
    assert "no apply worker" in out[0].title


def test_cdc074_reports_tables_that_are_not_ready_but_ignores_sequences():
    g = facts(rels={1: [rel("a", "d"), rel("b", "r"), rel("s", "i", "S")]})
    out = states(g)
    assert sevs(out, "CDC074") == ["warn"]
    assert "1 of 2 table(s) not ready: 1 copying data" in out[0].title


def stats_row(tmajor, **kw):
    """A pg_stat_subscription_stats row with every column the subscriber's version has."""
    row = {"subid": 1, **{c: 0 for c in native._stats_columns(tmajor)}}
    row.update(kw)
    return row


def test_cdc074_counts_apply_and_sync_errors_on_15_to_17():
    row = stats_row(16, apply_error_count=3, sync_error_count=1)
    out = states(facts(tmajor=16, stats={1: row}))
    assert sevs(out, "CDC074") == ["warn"]
    assert "3 apply error(s) and 1 synchronization error(s)" in out[0].title


def test_cdc074_sums_the_split_sync_columns_on_19():
    row = stats_row(19, sync_seq_error_count=2, sync_table_error_count=3)
    out = states(facts(tmajor=19, stats={1: row}))
    assert sevs(out, "CDC074") == ["warn"]
    assert "5 synchronization error(s)" in out[0].title


def test_cdc074_names_the_conflicts_on_18_and_later():
    out = states(facts(tmajor=18, stats={1: stats_row(18, confl_insert_exists=4)}))
    assert sevs(out, "CDC074") == ["warn"]
    assert "insert_exists 4" in out[0].title or "insert_exists 4" in out[0].detail


def test_cdc074_is_ok_when_every_counter_is_zero():
    for tmajor in (15, 17, 18, 19):
        assert sevs(states(facts(tmajor=tmajor, stats={1: stats_row(tmajor)})), "CDC074") == ["ok"]


def test_cdc074_on_13_has_no_error_counters_and_still_reports_state():
    out = states(facts(tmajor=13))
    assert sevs(out, "CDC074") == ["ok"]


# ---------------------------------------------------------------------------------------- CDC075


def slot(**kw):
    base = {"slot_name": "sub1", "active": True, "wal_status": "reserved", "failover": False,
            "retained": 100, "lag": 0}  # fmt: skip
    base.update(kw)
    return base


def slots(g, ctx=None):
    return native._slots(ctx or ctx_for(), g)


def test_cdc075_ok_for_a_healthy_slot():
    out = slots(facts(slots={"sub1": slot()}))
    assert sevs(out, "CDC075") == ["ok"]


def test_cdc075_fails_when_the_slot_does_not_exist():
    g = facts(slots={})
    out = slots(g)
    assert sevs(out, "CDC075") == ["fail"]
    assert g["blockers"]["sub1"]


def test_cdc075_fails_for_an_inactive_slot_of_an_enabled_subscription():
    out = slots(facts(slots={"sub1": slot(active=False)}))
    assert sevs(out, "CDC075") == ["fail"]


def test_cdc075_warns_for_an_inactive_slot_of_a_disabled_subscription():
    out = slots(facts(subs=[sub(enabled=False)], slots={"sub1": slot(active=False)}))
    assert sevs(out, "CDC075") == ["warn"]
    assert "disabled" in out[0].detail


def test_cdc075_fails_for_a_lost_slot_and_warns_for_unreserved():
    assert sevs(slots(facts(slots={"sub1": slot(wal_status="lost")})), "CDC075") == ["fail"]
    assert sevs(slots(facts(slots={"sub1": slot(wal_status="unreserved")})), "CDC075") == ["warn"]
    assert sevs(slots(facts(slots={"sub1": slot(wal_status="extended")})), "CDC075") == ["warn"]


def test_cdc075_warns_when_retained_wal_exceeds_the_limit():
    ctx = ctx_for(max_retained_wal=1024)
    out = slots(facts(slots={"sub1": slot(retained=4096)}), ctx)
    assert sevs(out, "CDC075") == ["warn"]
    assert "above the" in out[0].detail


def test_cdc075_lag_over_a_segment_blocks_cutover_without_a_finding():
    g = facts(slots={"sub1": slot(lag=native.CUTOVER_LAG_BYTES + 1)})
    out = slots(g)
    assert sevs(out, "CDC075") == ["ok"]
    assert any("behind the publisher" in b for b in g["blockers"]["sub1"])


def test_cdc075_skips_a_subscription_without_a_slot_name_and_a_preflight_scope():
    g = facts(subs=[sub(slot=None)])
    assert slots(g) == []
    assert slots(facts(subs=[], scopes=[scope(None)])) == []


# ---------------------------------------------------------------------------------------- CDC078


def failover_ctx(major=17, standby=True):
    ctx = ctx_for(major)
    ctx.facts["failover"] = {"has_standbys": standby}
    return ctx


def test_cdc078_warns_with_a_three_statement_fix_on_the_target():
    out = native._failover(failover_ctx(), facts())
    assert sevs(out, "CDC078") == ["warn"]
    f = out[0]
    assert len(f.fix_sql) == 3
    assert "DISABLE;" in f.fix_sql[0]
    assert "SET (failover = true);" in f.fix_sql[1]
    assert "ENABLE;" in f.fix_sql[2]
    assert all("TARGET" in s.splitlines()[0] for s in f.fix_sql)
    assert "outside a transaction block" in f.fix_sql[1].splitlines()[0]
    assert f.fix_kind == "online"
    assert "not with psql -1" in f.fix


def test_cdc078_ok_when_failover_is_on():
    out = native._failover(failover_ctx(), facts(subs=[sub(failover=True)]))
    assert sevs(out, "CDC078") == ["ok"]


def test_cdc078_is_silent_without_a_standby():
    assert native._failover(failover_ctx(standby=False), facts()) == []


@pytest.mark.parametrize(("pmajor", "tmajor"), [(16, 17), (17, 16), (13, 13), (16, 16)])
def test_cdc078_is_silent_when_either_side_is_before_17(pmajor, tmajor):
    assert native._failover(failover_ctx(pmajor), facts(tmajor=tmajor)) == []


def test_cdc078_quotes_the_subscription_name():
    out = native._failover(failover_ctx(), facts(subs=[sub('My "Sub"')]))
    assert 'ALTER SUBSCRIPTION "My ""Sub"""' in out[0].fix_sql[0]


# ---------------------------------------------------------------------------------------- CDC079


def test_cdc079_ok_without_blockers():
    out = native._cutover(ctx_for(), facts())
    assert sevs(out, "CDC079") == ["ok"]


def test_cdc079_fails_and_lists_each_blocker_once():
    g = facts()
    g["blockers"]["sub1"] += ["a", "b", "a"]
    out = native._cutover(ctx_for(), g)
    assert sevs(out, "CDC079") == ["fail"]
    assert "2 blocker(s)" in out[0].title
    assert out[0].detail == "a; b."


def test_cdc079_is_per_subscription_and_skips_preflight_scopes():
    s1, s2 = sub("a", subid=1), sub("b", subid=2, slot="b")
    g = facts(subs=[s1, s2], scopes=[scope(s1), scope(s2), scope(None)])
    g["blockers"]["b"].append("x")
    out = native._cutover(ctx_for(), g)
    assert [(f.subject, f.severity) for f in out] == [("a", "ok"), ("b", "fail")]


# ----------------------------------------------------------------------------- run and end to end


def test_run_is_silent_without_a_target():
    ctx = Context(FakeDb([]), 170000, "17.0", Options(), {})
    assert native.run(ctx) == []


class GuardedDb(FakeDb):
    """A FakeDb that sends every statement through the read-only guard first."""

    def query(self, sql, params=None):
        check_sql(sql)
        return super().query(sql, params)


def _raise(message):
    def handler(params):
        raise AssertionError(message)

    return handler


def e2e_ctx(pmajor: int, tmajor: int, *, seq_rows: tuple | None = None) -> tuple[Context, Any, Any]:
    pub_slot = {"slot_name": "sub1", "active": True, "wal_status": "reserved", "failover": False,
                "retained": 100, "lag": 0}  # fmt: skip
    pub = GuardedDb(
        [
            ("FROM pg_replication_slots WHERE slot_type = 'logical'", [pub_slot]),
            ("FROM pg_publication WHERE pubname",
             [{"pubname": "p", "pubupdate": True, "pubdelete": True, "allsequences": False}]),
            ("FROM pg_publication_tables pt", [
                {"pubname": "p", "schema": "public", "name": "orders", "oid": 1,
                 "replident": "d", "columns": ["id", "v"], "pk": ["id"], "ri": []}]),
            ("JOIN pg_type ty", [{"name": "id", "type": "pg_catalog.int4"},
                                 {"name": "v", "type": "pg_catalog.text"}]),
            ("FROM pg_depend d", []),
        ]
    )  # fmt: skip
    stats_handler = (
        (
            "pg_stat_subscription_stats",
            [{"subid": 1, **{c: 0 for c in native._stats_columns(tmajor)}}],
        )
        if tmajor >= 15
        else ("pg_stat_subscription_stats", _raise("no stats view before 15"))
    )
    tgt = GuardedDb(
        [
            ("server_version_num", [{"v": tmajor * 10000}]),
            ("FROM pg_subscription s",
             [{"subid": 1, "name": "sub1", "enabled": True, "slot": "sub1",
               "publications": ["p"], "binary": False, "failover": False, "here": True}]),
            ("FROM pg_settings", [
                {"name": "max_logical_replication_workers", "setting": "4"},
                {"name": "max_worker_processes", "setting": "8"},
                {"name": "max_sync_workers_per_subscription", "setting": "2"},
                {"name": "max_replication_slots", "setting": "10"},
                {"name": "max_active_replication_origins", "setting": "10"}]),
            ("FROM pg_subscription_rel r", [
                {"subid": 1, "schema": "public", "name": "orders", "relkind": "r",
                 "state": "r", "lsn": "0/1000000"}]),
            stats_handler,
            ("GROUP BY subid", [{"subid": 1, "apply": 1, "sync": 0}]),
            ("JOIN pg_type t ON t.oid", [
                {"oid": 100, "name": "id", "type": "pg_catalog.int4", "notnull": True,
                 "hasdef": False, "identity": "", "generated": ""},
                {"oid": 100, "name": "v", "type": "pg_catalog.text", "notnull": False,
                 "hasdef": False, "identity": "", "generated": ""}]),
            ("FROM pg_index i JOIN pg_class ic", []),
            ("c.relreplident::text AS replident", [
                {"oid": 100, "schema": "public", "name": "orders", "relkind": "r",
                 "replident": "d", "pk": ["id"], "ri": []}]),
        ]
    )  # fmt: skip
    ctx = Context(pub, pmajor * 10000, f"{pmajor}.0", Options(), {})
    ctx.target = tgt
    ctx.facts["failover"] = {"has_standbys": False}
    return ctx, pub, tgt


@pytest.mark.parametrize("pmajor", [13, 16, 17, 19])
@pytest.mark.parametrize("tmajor", [13, 14, 16, 17, 18, 19])
def test_end_to_end_every_query_passes_the_guard_and_a_healthy_pair_is_ok(pmajor, tmajor):
    ctx, _, tgt = e2e_ctx(pmajor, tmajor)
    out = native.run(ctx)
    got = {(f.id, f.severity) for f in out}
    assert got == {
        ("CDC070", "ok"),
        ("CDC071", "ok"),
        ("CDC072", "ok"),
        ("CDC074", "ok"),
        ("CDC075", "ok"),
        ("CDC079", "ok"),
    }
    assert not [f for f in out if f.severity in ("fail", "warn")]
    sql = " ".join(tgt.queries)
    assert "subconninfo" not in sql
    assert "SELECT *" not in sql.replace("SELECT * FROM unnest", "")


@pytest.mark.parametrize(
    ("tmajor", "present", "absent"),
    [
        (13, [], ["pg_stat_subscription_stats"]),
        (14, [], ["pg_stat_subscription_stats"]),
        (15, ["apply_error_count", "sync_error_count"], ["confl_", "sync_seq_error_count"]),
        (17, ["apply_error_count", "sync_error_count"], ["confl_", "sync_seq_error_count"]),
        (18, ["confl_insert_exists", "sync_error_count"], ["confl_update_deleted",
                                                           "sync_seq_error_count"]),
        (19, ["sync_seq_error_count", "sync_table_error_count", "confl_update_deleted"],
         [", sync_error_count"]),
    ],
)  # fmt: skip
def test_the_stats_query_is_built_for_the_subscribers_version(tmajor, present, absent):
    ctx, _, tgt = e2e_ctx(17, tmajor)
    native.run(ctx)
    stats_sql = " ".join(q for q in tgt.queries if "pg_stat_subscription_stats" in q)
    for text in present:
        assert text in stats_sql
    for text in absent:
        assert text not in stats_sql


def test_the_subscriptions_query_lists_columns_and_never_reads_the_connection_string():
    ctx, _, tgt = e2e_ctx(17, 17)
    native.run(ctx)
    q = next(q for q in tgt.queries if "FROM pg_subscription s" in q)
    assert "subconninfo" not in q
    assert "s.*" not in q
    assert "s.subfailover" in q


@pytest.mark.parametrize("tmajor", [13, 16])
def test_the_subscriptions_query_leaves_out_columns_the_subscriber_lacks(tmajor):
    ctx, _, tgt = e2e_ctx(17, tmajor)
    native.run(ctx)
    q = next(q for q in tgt.queries if "FROM pg_subscription s" in q)
    assert "s.subfailover" not in q
    assert ("s.subbinary" in q) is (tmajor >= 14)
