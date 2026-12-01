"""The SQL the checks attach to their findings (fix_sql, fix_kind), against scripted catalogs.

The tool never runs this SQL; these tests pin what it offers a person to review.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fakes import FakeDb

from pg_cdc_doctor import fixsql
from pg_cdc_doctor.checks import failover, publication, role, server, slots, tables
from pg_cdc_doctor.model import Context, Options, PubInfo, TableInfo

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def table(name="orders", schema="public", oid=1, **kw):
    base = dict(
        relkind="r",
        persistence="p",
        replident="d",
        ispartition=False,
        has_pk=True,
        toastable=False,
        has_generated=False,
        can_select=True,
    )
    base.update(kw)
    return TableInfo(oid=oid, schema=schema, name=name, **base)


def table_ctx(*tabs, version=170007, opts=None, db=None):
    ctx = Context(db or FakeDb([]), version, f"{version // 10000}.1", opts or Options(), {})
    ctx.all_tables = list(tabs)
    ctx.scope_tables = list(tabs)
    return ctx


def of(findings, cid, severity=None):
    return [f for f in findings if f.id == cid and (severity is None or f.severity == severity)]


def statements(f):
    """The fix_sql statements with their comment lines removed."""
    return [
        "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("--")).strip()
        for s in f.fix_sql
    ]


def check_shape(f, kind):
    assert f.fix_kind == kind
    assert f.fix_sql, "expected SQL"
    for stmt in statements(f):
        assert stmt.endswith(";"), stmt
        assert "\n" not in stmt  # one statement per entry, comments aside


# ----------------------------------------------------------------------- CDC002 and CDC003

SETTINGS = {
    "wal_level": "logical",
    "max_replication_slots": "10",
    "max_wal_senders": "10",
    "max_slot_wal_keep_size": "1024",
    "wal_sender_timeout": "60000",
}


def server_ctx(*, slots_used=0, senders=0, **settings):
    db = FakeDb(
        [
            ("FROM pg_replication_slots", [{"n": slots_used}]),
            ("FROM pg_stat_replication", [{"n": senders}]),
            ("FROM pg_prepared_xacts", [{"n": 0, "oldest_s": None}]),
            ("pg_read_all_stats", [{"ok": True}]),
            ("FROM pg_stat_activity", [{"n_long": 0, "oldest_s": None}]),
        ]
    )
    return Context(db, 170007, "17.7", Options(), {**SETTINGS, **settings})


def test_cdc002_no_free_slot_offers_two_more_after_a_restart():
    (f,) = of(server.run(server_ctx(slots_used=10)), "CDC002")
    assert f.severity == "fail"
    check_shape(f, "restart")
    assert statements(f) == ["ALTER SYSTEM SET max_replication_slots = 12;"]
    assert "10 of 10 slots are in use" in f.fix_sql[0]


def test_cdc002_one_free_slot_is_a_warning_with_the_same_kind_of_fix():
    (f,) = of(server.run(server_ctx(slots_used=9)), "CDC002")
    assert f.severity == "warn"
    check_shape(f, "restart")
    assert statements(f) == ["ALTER SYSTEM SET max_replication_slots = 11;"]


def test_cdc002_ok_has_no_sql():
    (f,) = of(server.run(server_ctx(slots_used=2)), "CDC002")
    assert f.severity == "ok" and f.fix_sql == () and f.fix_kind == ""


def test_cdc003_no_free_sender_offers_two_more_after_a_restart():
    (f,) = of(server.run(server_ctx(senders=10)), "CDC003")
    assert f.severity == "fail"
    check_shape(f, "restart")
    assert statements(f) == ["ALTER SYSTEM SET max_wal_senders = 12;"]
    assert "10 of 10 WAL senders are in use" in f.fix_sql[0]


def test_cdc003_ok_has_no_sql():
    (f,) = of(server.run(server_ctx(senders=1)), "CDC003")
    assert f.severity == "ok" and f.fix_sql == ()


def test_the_server_checks_without_a_fix_offer_none():
    got = server.run(server_ctx(wal_sender_timeout="0", max_slot_wal_keep_size="-1"))
    for cid in ("CDC004", "CDC005"):
        assert [f.fix_sql for f in of(got, cid)] == [()]


def test_a_restart_only_script_runs_without_the_transaction_flag():
    got = server.run(server_ctx(slots_used=10, senders=10))
    script = fixsql.render(got, server_ctx(), now=NOW)
    assert "-f FILE" in script and "ON_ERROR_STOP=1 -1" not in script
    assert fixsql.RESTART_HEADING in script
    assert "max_replication_slots = 12;" in script and "max_wal_senders = 12;" in script


# ----------------------------------------------------------------------- CDC006 and CDC007


def role_ctx(name="app", *, replication=False, tabs=()):
    db = FakeDb(
        [
            (
                "FROM pg_roles r",
                [
                    {
                        "name": name,
                        "rolsuper": False,
                        "rolreplication": replication,
                        "rds_member": False,
                    }
                ],
            )
        ]
    )
    return table_ctx(*tabs, db=db)


def test_cdc006_grants_the_replication_attribute_to_the_connected_role():
    (f,) = of(role.run(role_ctx("cdc_reader")), "CDC006")
    assert f.severity == "fail"
    check_shape(f, "online")
    assert statements(f) == ["ALTER ROLE cdc_reader WITH REPLICATION;"]
    assert "connector's role" in f.fix_sql[0]  # the comment says it may be another role


def test_cdc006_quotes_an_odd_role_name():
    (f,) = of(role.run(role_ctx('Weird "Role"')), "CDC006")
    assert statements(f) == ['ALTER ROLE "Weird ""Role""" WITH REPLICATION;']


def test_cdc006_ok_has_no_sql():
    (f,) = of(role.run(role_ctx(replication=True)), "CDC006")
    assert f.severity == "ok" and f.fix_sql == () and f.fix_kind == ""


def test_cdc007_grants_select_on_each_table_the_role_cannot_read():
    a = table("a", can_select=False, oid=1)
    b = table("Order Items", "Sales", can_select=False, oid=2)
    c = table("c", oid=3)
    got = of(role.run(role_ctx("app", tabs=(a, b, c))), "CDC007", "fail")
    assert [f.subject for f in got] == ["public.a", "Sales.Order Items"]
    for f in got:
        check_shape(f, "online")
    assert statements(got[0]) == ["GRANT SELECT ON public.a TO app;"]
    assert statements(got[1]) == ['GRANT SELECT ON "Sales"."Order Items" TO app;']


def test_cdc007_ok_has_no_sql():
    got = of(role.run(role_ctx(tabs=(table(),))), "CDC007")
    assert [(f.severity, f.fix_sql) for f in got] == [("ok", ())]


# ------------------------------------------------------------------------------------ CDC021


def slot_row(name, *, active, synced=False, retained=1024):
    return {
        "slot_name": name,
        "slot_type": "logical",
        "plugin": "pgoutput",
        "database": "app",
        "active": active,
        "synced": synced,
        "wal_status": "reserved",
        "retained": retained,
    }


def run_slots(rows):
    db = FakeDb(
        [
            ("pg_is_in_recovery", [{"r": False}]),
            ("FROM pg_attribute", [{"n": 1}]),
            ("FROM pg_replication_slots", rows),
        ]
    )
    return slots.run(Context(db, 170007, "17.7", Options(), {}))


def test_cdc021_offers_to_drop_an_inactive_slot_as_destructive_sql():
    (f,) = of(run_slots([slot_row("dbz", active=False)]), "CDC021")
    check_shape(f, "destructive")
    assert statements(f) == ["SELECT pg_drop_replication_slot('dbz');"]
    assert "position is lost" in f.fix_sql[0]


def test_cdc021_quotes_a_slot_name_as_a_literal():
    (f,) = of(run_slots([slot_row("o'brien", active=False)]), "CDC021")
    assert statements(f) == ["SELECT pg_drop_replication_slot('o''brien');"]


def test_cdc021_script_has_the_drop_commented_out():
    f = of(run_slots([slot_row("dbz", active=False)]), "CDC021")
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    script = fixsql.render(f, ctx, now=NOW)
    assert "\n-- SELECT pg_drop_replication_slot('dbz');\n" in script
    assert "\nSELECT pg_drop_replication_slot" not in script


def test_cdc021_gives_no_sql_for_an_active_or_synchronized_slot():
    got = run_slots([slot_row("a", active=True), slot_row("b", active=False, synced=True)])
    assert of(got, "CDC021") == []
    assert all(f.fix_sql == () for f in got)


# ------------------------------------------------------------------ CDC030, CDC031 and CDC034


def test_cdc030_without_a_primary_key_offers_replica_identity_full():
    t = table("events", has_pk=False)
    (f,) = of(tables.run(table_ctx(t)), "CDC030", "fail")
    check_shape(f, "online")
    assert statements(f) == ["ALTER TABLE public.events REPLICA IDENTITY FULL;"]
    assert "A primary key is the better fix" in f.fix_sql[0]


def test_cdc030_quotes_the_table_name():
    t = table("Order Items", "Sales", has_pk=False)
    (f,) = of(tables.run(table_ctx(t)), "CDC030", "fail")
    assert statements(f) == ['ALTER TABLE "Sales"."Order Items" REPLICA IDENTITY FULL;']


def test_cdc030_ok_when_the_table_has_a_key():
    got = tables.run(table_ctx(table()))
    assert [(f.severity, f.fix_sql) for f in of(got, "CDC030")] == [("ok", ())]


def test_cdc031_nothing_with_a_primary_key_goes_back_to_default():
    t = table("t", replident="n", has_pk=True)
    (f,) = of(tables.run(table_ctx(t)), "CDC031", "fail")
    check_shape(f, "online")
    assert statements(f) == ["ALTER TABLE public.t REPLICA IDENTITY DEFAULT;"]


def test_cdc031_nothing_without_a_primary_key_needs_full():
    t = table("t", replident="n", has_pk=False)
    (f,) = of(tables.run(table_ctx(t)), "CDC031", "fail")
    check_shape(f, "online")
    assert statements(f) == ["ALTER TABLE public.t REPLICA IDENTITY FULL;"]
    assert "A primary key is the better fix" in f.fix_sql[0]


@pytest.mark.parametrize(
    ("has_pk", "expected"),
    [(True, "DEFAULT"), (False, "FULL")],
)
def test_cdc031_for_a_dropped_replica_identity_index(has_pk, expected):
    t = table("t", replident="i", has_pk=has_pk, has_replident_index=False)
    (f,) = of(tables.run(table_ctx(t)), "CDC031", "fail")
    check_shape(f, "online")
    assert statements(f) == [f"ALTER TABLE public.t REPLICA IDENTITY {expected};"]


def test_cdc031_gives_no_sql_for_a_working_index_identity():
    got = tables.run(table_ctx(table("t", replident="i", has_replident_index=True)))
    assert of(got, "CDC031") == []


def test_cdc032_and_cdc033_are_information_only():
    got = tables.run(table_ctx(table("t", replident="f", toastable=True)))
    assert of(got, "CDC032") and all(f.fix_sql == () for f in of(got, "CDC032"))
    got = tables.run(table_ctx(table("t", toastable=True)))
    assert of(got, "CDC033") and all(f.fix_sql == () for f in of(got, "CDC033"))


def test_cdc034_unlogged_table_offers_set_logged_with_a_lock_warning():
    t = table("scratch", persistence="u")
    (f,) = of(tables.run(table_ctx(t)), "CDC034", "fail")
    check_shape(f, "online")
    assert statements(f) == ["ALTER TABLE public.scratch SET LOGGED;"]
    assert "ACCESS EXCLUSIVE" in f.fix_sql[0]


def test_cdc034_ok_has_no_sql():
    (f,) = of(tables.run(table_ctx(table())), "CDC034", "ok")
    assert f.fix_sql == ()


def test_several_tables_each_get_their_own_statement_and_the_script_lists_all():
    tabs = (table("a", oid=1, has_pk=False), table("b", oid=2, has_pk=False))
    got = tables.run(table_ctx(*tabs))
    ctx = table_ctx(*tabs)
    script = fixsql.render(got, ctx, now=NOW)
    assert "ALTER TABLE public.a REPLICA IDENTITY FULL;" in script
    assert "ALTER TABLE public.b REPLICA IDENTITY FULL;" in script
    assert "ON_ERROR_STOP=1 -1 -f FILE" in script  # no ALTER SYSTEM: one transaction is fine


# ------------------------------------------------------------------------ CDC040 to CDC044


def pub(name="p", *, insert=True, update=True, delete=True, truncate=False, oid=7):
    return PubInfo(
        oid=oid,
        name=name,
        alltables=False,
        insert=insert,
        update=update,
        delete=delete,
        truncate=truncate,
        viaroot=False,
        gencols=None,
    )


def pub_ctx(*tabs, publication_=None, missing=None, named=None, covered=()):
    db = FakeDb([("FROM pg_publication_rel", [])])
    opts = Options(tables=named)
    ctx = table_ctx(*tabs, opts=opts, db=db)
    ctx.publication = publication_
    ctx.pub_missing = missing
    ctx.pub_table_oids = set(covered)
    return ctx


def test_cdc040_offers_create_publication_when_the_tables_were_named():
    t = table("orders")
    ctx = pub_ctx(t, missing="cdc_pub", named=(("public", "orders"),))
    (f,) = of(publication.run(ctx), "CDC040")
    check_shape(f, "online")
    assert statements(f) == ["CREATE PUBLICATION cdc_pub FOR TABLE public.orders;"]


def test_cdc040_lists_every_named_table_and_quotes_names():
    a, b = table("a", oid=1), table("Order Items", "Sales", oid=2)
    ctx = pub_ctx(a, b, missing="MyPub", named=(("public", "a"), ("Sales", "Order Items")))
    (f,) = of(publication.run(ctx), "CDC040")
    assert statements(f) == [
        'CREATE PUBLICATION "MyPub" FOR TABLE public.a, "Sales"."Order Items";'
    ]


def test_cdc040_has_no_sql_without_tables_because_all_user_tables_is_not_a_list_to_publish():
    ctx = pub_ctx(table(), missing="cdc_pub", named=None)
    (f,) = of(publication.run(ctx), "CDC040")
    assert f.fix_sql == () and f.fix_kind == ""


def test_cdc040_has_no_sql_when_the_named_tables_resolved_to_nothing():
    ctx = pub_ctx(missing="cdc_pub", named=(("public", "nope"),))
    (f,) = of(publication.run(ctx), "CDC040")
    assert f.fix_sql == () and f.fix_kind == ""


def test_cdc041_offers_the_full_publish_list():
    ctx = pub_ctx(publication_=pub(insert=False))
    (f,) = of(publication.run(ctx), "CDC041")
    check_shape(f, "online")
    assert statements(f) == ["ALTER PUBLICATION p SET (publish = 'insert, update, delete');"]


def test_cdc041_keeps_truncate_when_the_publication_already_publishes_it():
    ctx = pub_ctx(publication_=pub(delete=False, truncate=True))
    (f,) = of(publication.run(ctx), "CDC041")
    assert statements(f) == [
        "ALTER PUBLICATION p SET (publish = 'insert, update, delete, truncate');"
    ]


def test_cdc041_never_switches_truncate_on():
    ctx = pub_ctx(publication_=pub(update=False, delete=False, truncate=False))
    got = of(publication.run(ctx), "CDC041")
    assert len(got) == 2
    for f in got:
        assert "truncate" not in f.fix_sql[0]


def test_cdc041_one_statement_in_the_script_however_many_actions_are_missing():
    ctx = pub_ctx(publication_=pub(update=False, delete=False))
    got = publication.run(ctx)
    assert len(of(got, "CDC041")) == 2
    script = fixsql.render(got, ctx, now=NOW)
    assert script.count("ALTER PUBLICATION p SET (publish = 'insert, update, delete');") == 1


def test_cdc041_quotes_the_publication_name():
    ctx = pub_ctx(publication_=pub("My Pub", insert=False))
    (f,) = of(publication.run(ctx), "CDC041")
    assert statements(f) == [
        "ALTER PUBLICATION \"My Pub\" SET (publish = 'insert, update, delete');"
    ]


def test_cdc041_ok_publication_has_no_finding_at_all():
    assert of(publication.run(pub_ctx(publication_=pub())), "CDC041") == []


def test_cdc044_offers_add_table_for_a_named_table_missing_from_the_publication():
    a, b = table("a", oid=1), table("b", oid=2)
    ctx = pub_ctx(a, b, publication_=pub(), named=(("public", "a"), ("public", "b")), covered={1})
    (f,) = of(publication.run(ctx), "CDC044")
    assert f.subject == "public.b"
    check_shape(f, "online")
    assert statements(f) == ["ALTER PUBLICATION p ADD TABLE public.b;"]


def test_cdc044_is_silent_without_named_tables():
    ctx = pub_ctx(table(), publication_=pub(), named=None, covered=set())
    assert of(publication.run(ctx), "CDC044") == []


def test_the_cdc042_and_cdc043_findings_offer_no_sql():
    # their remedy depends on a choice only the owner can make (list, key or filter)
    t = table("t", replident="f", oid=1)
    db = FakeDb(
        [
            ("FROM pg_publication_rel", [{"relid": 1, "cols": [1], "qual": None}]),
            ("FROM pg_attribute", [{"attnum": 1, "attname": "id"}]),
        ]
    )
    ctx = table_ctx(t, db=db)
    ctx.publication = pub()
    got = of(publication.run(ctx), "CDC042")
    assert got and all(f.fix_sql == () and f.fix_kind == "" for f in got)


# ------------------------------------------------------------------------------------ CDC052


def fo_slot(name, kind="logical", *, failover_=False, active=True):
    return {
        "slot_name": name,
        "slot_type": kind,
        "plugin": "pgoutput" if kind == "logical" else None,
        "database": "app" if kind == "logical" else None,
        "active": active,
        "temporary": False,
        "failover": failover_,
        "synced": False,
        "invalidation_reason": None,
    }


def failover_ctx(slot_rows, standby_slot=None, *, with_standby=True, settings=None):
    db = FakeDb(
        [
            ("FROM pg_replication_slots", slot_rows),
            ("FROM pg_stat_replication", [{"n": 1}]),
        ]
    )
    ctx = Context(db, 170007, "17.7", Options(), dict(settings or {}))
    if with_standby:
        ctx.standby = FakeDb(
            [
                (
                    "FROM pg_settings",
                    [
                        {"name": "primary_slot_name", "setting": standby_slot or ""},
                        {"name": "sync_replication_slots", "setting": "on"},
                        {"name": "hot_standby_feedback", "setting": "on"},
                        {"name": "primary_conninfo", "setting": "host=p dbname=app"},
                    ],
                ),
                ("FROM pg_replication_slots", []),
            ]
        )
    return ctx


FAILOVER_SLOTS = [fo_slot("dbz", failover_=True), fo_slot("standby_1", "physical")]


def test_cdc052_names_the_standbys_physical_slot_when_it_is_known():
    ctx = failover_ctx(FAILOVER_SLOTS, "standby_1")
    (f,) = of(failover.run(ctx), "CDC052", "warn")
    check_shape(f, "online")
    assert statements(f) == ["ALTER SYSTEM SET synchronized_standby_slots = 'standby_1';"]


def test_cdc052_quotes_the_slot_name_as_a_literal():
    rows = [fo_slot("dbz", failover_=True), fo_slot("o'x", "physical")]
    (f,) = of(failover.run(failover_ctx(rows, "o'x")), "CDC052", "warn")
    assert statements(f) == ["ALTER SYSTEM SET synchronized_standby_slots = 'o''x';"]


def test_cdc052_has_no_sql_without_a_standby_connection():
    ctx = failover_ctx(FAILOVER_SLOTS, with_standby=False)
    (f,) = of(failover.run(ctx), "CDC052", "warn")
    assert f.fix_sql == () and f.fix_kind == ""


def test_cdc052_has_no_sql_when_the_standby_names_no_slot():
    (f,) = of(failover.run(failover_ctx(FAILOVER_SLOTS, "")), "CDC052", "warn")
    assert f.fix_sql == () and f.fix_kind == ""


def test_cdc052_has_no_sql_when_the_named_slot_is_not_a_physical_slot_on_the_primary():
    (f,) = of(failover.run(failover_ctx(FAILOVER_SLOTS, "not_there")), "CDC052", "warn")
    assert f.fix_sql == ()
    logical_only = [fo_slot("dbz", failover_=True), fo_slot("standby_1")]  # same name, logical
    (g,) = of(failover.run(failover_ctx(logical_only, "standby_1")), "CDC052", "warn")
    assert g.fix_sql == ()


def test_cdc052_ok_has_no_sql():
    ctx = failover_ctx(
        FAILOVER_SLOTS, "standby_1", settings={"synchronized_standby_slots": "standby_1"}
    )
    (f,) = of(failover.run(ctx), "CDC052")
    assert f.severity == "ok" and f.fix_sql == ()


def test_cdc052_script_reloads_after_the_online_alter_system():
    ctx = failover_ctx(FAILOVER_SLOTS, "standby_1")
    got = failover.run(ctx)
    script = fixsql.render(got, ctx, now=NOW)
    assert "ON_ERROR_STOP=1 -f FILE" in script and "-1" not in script.split("\n")[2]
    assert script.index("synchronized_standby_slots = 'standby_1';") < script.index(
        "SELECT pg_reload_conf();"
    )


def test_reading_the_standby_for_the_fix_only_issues_selects():
    ctx = failover_ctx(FAILOVER_SLOTS, "standby_1")
    failover.run(ctx)
    for db in (ctx.db, ctx.standby):
        assert all(q.lstrip().upper().startswith(("SELECT", "SHOW")) for q in db.queries)


# -------------------------------------------------------------------------------------- shape


def test_no_finding_in_these_runs_carries_sql_without_a_kind_or_the_reverse():
    ctxs = [
        (tables, table_ctx(table("a", has_pk=False), table("b", persistence="u", oid=2))),
        (role, role_ctx("r")),
        (server, server_ctx(slots_used=10, senders=10)),
    ]
    for module, ctx in ctxs:
        for f in module.run(ctx):
            assert bool(f.fix_sql) == bool(f.fix_kind), (f.id, f.subject)
