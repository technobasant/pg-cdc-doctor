"""Consumer-profile checks (CDC016, 017, 036, 037, 039, 046, 047) and the profile-aware CDC005,
CDC023 and publication entry point, against scripted catalogs."""

from __future__ import annotations

import dataclasses

import pytest
from fakes import FakeDb

from pg_cdc_doctor import profiles
from pg_cdc_doctor.checks import consumer, publication, server, slots
from pg_cdc_doctor.model import Context, Options, PubInfo, TableInfo
from pg_cdc_doctor.profiles import GENERIC, Rule


def table(
    name="t",
    *,
    ident="d",
    pk=True,
    toast=False,
    relkind="r",
    part=False,
    oid=None,
):
    return TableInfo(
        oid=oid or abs(hash(name)) % 100000 + 16384,
        schema="public",
        name=name,
        relkind=relkind,
        persistence="p",
        replident=ident,
        ispartition=part,
        has_pk=pk,
        toastable=toast,
        has_generated=False,
        can_select=True,
    )


def pub(*, truncate=True, update=True, delete=True, viaroot=False, alltables=False):
    return PubInfo(
        oid=1,
        name="p",
        alltables=alltables,
        insert=True,
        update=update,
        delete=delete,
        truncate=truncate,
        viaroot=viaroot,
        gencols=None,
    )


def ctx(
    consumer_name,
    *,
    tables=(),
    publication_=None,
    settings=None,
    version=170000,
    slot=None,
    logical_slots=1,
    slot_plugin=None,
    pglogical=False,
    columns=None,
    schemas=0,
    profile=None,
):
    handlers = [
        ("slot_type = 'logical'", [{"n": logical_slots}]),
        (
            "slot_name = %s",
            [{"plugin": slot_plugin}] if slot_plugin else [],
        ),
        ("pg_extension", [{"x": 1}] if pglogical else []),
        (
            "FROM pg_attribute",
            lambda params: [{"oid": o, "n": (columns or {}).get(o, 3)} for o in params[0]],
        ),
        ("pg_publication_namespace", [{"n": schemas}]),
    ]
    c = Context(
        FakeDb(handlers),
        version,
        f"{version // 10000}.{version % 10000}",
        Options(slot=slot, consumer=consumer_name),
        dict(settings or {}),
    )
    c.profile = profile or profiles.get(consumer_name)
    c.scope_tables = list(tables)
    c.publication = publication_
    return c


def by_id(findings):
    out: dict[str, list] = {}
    for f in findings:
        out.setdefault(f.id, []).append(f)
    return out


def sev(findings, cid):
    return [f.severity for f in by_id(findings).get(cid, [])]


def test_the_generic_profile_states_no_rule_so_nothing_is_reported():
    c = ctx("generic", tables=[table(ident="n", pk=False)], publication_=pub(), version=130000)
    assert consumer.run(c) == []


# --------------------------------------------------------------------------------------- CDC017


def test_cdc017_fails_below_the_documented_range():
    got = consumer.run(ctx("airbyte", version=130005))
    f = by_id(got)["CDC017"][0]
    assert f.severity == "fail"
    assert "14" in f.title and profiles.get("airbyte").min_pg.source in f.detail


def test_cdc017_warns_above_the_documented_range_but_does_not_fail():
    got = consumer.run(ctx("fivetran", version=190000))
    assert sev(got, "CDC017") == ["warn"]
    assert "newer than" in by_id(got)["CDC017"][0].title


def test_cdc017_is_ok_inside_the_range_and_silent_without_bounds():
    assert sev(consumer.run(ctx("airbyte", version=170000)), "CDC017") == ["ok"]
    assert "CDC017" not in by_id(consumer.run(ctx("debezium", version=130000)))


# --------------------------------------------------------------------------------------- CDC016


def test_cdc016_dms_max_worker_processes_is_the_sum_of_three_settings():
    settings = {
        "max_worker_processes": "8",
        "max_logical_replication_workers": "4",
        "autovacuum_max_workers": "3",
        "max_parallel_workers": "8",
        "max_replication_slots": "10",
        "max_wal_senders": "10",
    }
    got = consumer.run(ctx("dms", settings=settings, version=170000))
    f = by_id(got)["CDC016"][0]
    assert (f.severity, f.subject, f.fix_kind) == ("warn", "max_worker_processes", "restart")
    assert f.fix_sql == ("ALTER SYSTEM SET max_worker_processes = 15;",)
    assert "max_logical_replication_workers (4)" in f.detail
    settings["max_worker_processes"] = "15"
    assert sev(consumer.run(ctx("dms", settings=settings)), "CDC016") == ["ok"]


def test_cdc016_dms_fixed_minimums_for_slots_and_senders():
    settings = {"max_replication_slots": "1", "max_wal_senders": "1"}
    got = consumer.run(ctx("dms", settings=settings))
    assert sorted(f.subject for f in by_id(got)["CDC016"]) == [
        "max_replication_slots",
        "max_wal_senders",
    ]


def test_cdc016_datastream_needs_more_senders_than_slots():
    settings = {"max_replication_slots": "10", "max_wal_senders": "10"}
    f = by_id(consumer.run(ctx("datastream", settings=settings)))["CDC016"][0]
    assert f.subject == "max_wal_senders" and "at least 11" in f.title
    assert f.fix_sql == ("ALTER SYSTEM SET max_wal_senders = 11;",)


def test_cdc016_fivetran_asks_two_senders_per_logical_slot():
    settings = {"max_wal_senders": "3"}
    got = consumer.run(ctx("fivetran", settings=settings, logical_slots=2))
    f = by_id(got)["CDC016"][0]
    assert (f.subject, f.fix_sql) == ("max_wal_senders", ("ALTER SYSTEM SET max_wal_senders = 4;",))


# --------------------------------------------------------------------------------------- CDC036


def test_cdc036_materialize_accepts_only_full():
    tables = [table("a"), table("b", ident="f")]
    got = by_id(consumer.run(ctx("materialize", tables=tables, publication_=pub())))["CDC036"]
    assert [(f.severity, f.subject) for f in got] == [("fail", "public.a")]
    assert got[0].fix_sql == ("ALTER TABLE public.a REPLICA IDENTITY FULL;",)
    assert got[0].fix_kind == "online"


def test_cdc036_lakeflow_needs_full_on_toast_tables_with_a_primary_key():
    tables = [table("doc", toast=True), table("plain")]
    got = by_id(consumer.run(ctx("lakeflow", tables=tables, publication_=pub())))["CDC036"]
    assert [f.subject for f in got if f.severity == "fail"] == ["public.doc"]


def test_cdc036_dms_with_pglogical_does_not_accept_full():
    tables = [table("t", ident="f")]
    plain = consumer.run(ctx("dms", tables=tables))
    assert sev(plain, "CDC036") == ["ok"]
    got = consumer.run(
        ctx("dms", tables=tables, slot="s", slot_plugin="pglogical_output", pglogical=True)
    )
    f = by_id(got)["CDC036"][0]
    assert f.severity == "fail" and "pglogical" in f.detail


def test_cdc036_datastream_full_identity_is_limited_to_16_columns():
    t = table("wide", ident="f", pk=False)  # FULL is what Datastream accepts without a key
    got = consumer.run(ctx("datastream", tables=[t], columns={t.oid: 20}))
    f = next(f for f in by_id(got)["CDC036"] if f.severity == "fail")
    assert "20 columns" in f.title and "16" in f.title
    assert sev(consumer.run(ctx("datastream", tables=[t], columns={t.oid: 16})), "CDC036") == ["ok"]


# --------------------------------------------------------------------------------------- CDC037


def test_cdc037_airbyte_without_a_primary_key_fails_and_offers_no_identity():
    got = consumer.run(ctx("airbyte", tables=[table("n", pk=False)], publication_=pub()))
    f = by_id(got)["CDC037"][0]
    assert (f.severity, f.subject, f.fix_sql) == ("fail", "public.n", ())
    assert "CDC036" not in {x.id for x in got if x.severity == "fail"}


def test_cdc037_datastream_accepts_full_without_a_key_and_fails_default():
    ok = consumer.run(ctx("datastream", tables=[table("n", pk=False, ident="f")]))
    assert sev(ok, "CDC037") == ["ok"] and sev(ok, "CDC036") == ["ok"]
    bad = by_id(consumer.run(ctx("datastream", tables=[table("n", pk=False)])))["CDC037"][0]
    assert bad.severity == "fail"
    assert bad.fix_sql == ("ALTER TABLE public.n REPLICA IDENTITY FULL;",)


def test_cdc037_update_delete_rule_is_skipped_for_an_insert_only_publication():
    rule = Rule("update_delete", "https://example.com/rule")
    p = dataclasses.replace(GENERIC, name="x", title="X", needs_pk=rule)
    tables = [table("n", pk=False)]
    insert_only = pub(update=False, delete=False)
    assert sev(
        consumer.run(ctx("x", tables=tables, publication_=insert_only, profile=p)), "CDC037"
    ) == ["ok"]
    assert sev(consumer.run(ctx("x", tables=tables, publication_=pub(), profile=p)), "CDC037") == [
        "fail"
    ]


# --------------------------------------------------------------------------------------- CDC039


def test_cdc039_warns_when_the_consumer_errors_on_truncate():
    f = by_id(consumer.run(ctx("materialize", publication_=pub())))["CDC039"][0]
    assert f.severity == "warn"
    assert f.fix_sql == ("ALTER PUBLICATION p SET (publish = 'insert, update, delete');",)


def test_cdc039_is_info_when_the_consumer_ignores_truncate_and_ok_when_not_published():
    assert sev(consumer.run(ctx("datastream", publication_=pub())), "CDC039") == ["info"]
    assert sev(consumer.run(ctx("materialize", publication_=pub(truncate=False))), "CDC039") == [
        "ok"
    ]


def test_cdc039_is_silent_for_a_consumer_that_replicates_truncate():
    assert "CDC039" not in by_id(consumer.run(ctx("dms", publication_=pub())))


# --------------------------------------------------------------------------------------- CDC046


def test_cdc046_materialize_forbids_publishing_via_the_root():
    bad = by_id(consumer.run(ctx("materialize", publication_=pub(viaroot=True))))["CDC046"][0]
    assert bad.severity == "fail"
    assert bad.fix_sql == ("ALTER PUBLICATION p SET (publish_via_partition_root = false);",)
    assert sev(consumer.run(ctx("materialize", publication_=pub())), "CDC046") == ["ok"]


def test_cdc046_openflow_requires_the_root_for_partitioned_tables_only():
    parent = table("events", relkind="p")
    leaf = table("events_1", part=True)
    got = consumer.run(ctx("openflow", tables=[parent, leaf], publication_=pub()))
    assert by_id(got)["CDC046"][0].fix_sql == (
        "ALTER PUBLICATION p SET (publish_via_partition_root = true);",
    )
    got = consumer.run(ctx("openflow", tables=[parent, leaf], publication_=pub(viaroot=True)))
    assert sev(got, "CDC046") == ["ok"]
    assert "CDC046" not in by_id(
        consumer.run(ctx("openflow", tables=[table()], publication_=pub()))
    )


# --------------------------------------------------------------------------------------- CDC047


def test_cdc047_redpanda_needs_an_explicit_table_list():
    got = consumer.run(ctx("redpanda", publication_=pub(alltables=True)))
    assert sev(got, "CDC047") == ["fail"] and "FOR ALL TABLES" in by_id(got)["CDC047"][0].title
    got = consumer.run(ctx("redpanda", publication_=pub(), schemas=1, version=170000))
    assert "TABLES IN SCHEMA" in by_id(got)["CDC047"][0].title
    assert sev(consumer.run(ctx("redpanda", publication_=pub(), version=140000)), "CDC047") == [
        "ok"
    ]


def test_cdc047_is_silent_for_a_consumer_that_accepts_all_tables():
    got = consumer.run(ctx("datastream", publication_=pub(alltables=True)))
    assert "CDC047" not in by_id(got)


# ------------------------------------------------------------ consumers that read no publication


def test_publication_checks_are_skipped_when_the_consumer_reads_no_publication():
    c = ctx("dms")
    c.pub_missing = "p"
    assert publication.run(c) == []
    # the consumer-fit checks that do not need a publication still run (Striim reads tables)
    got = consumer.run(ctx("striim", tables=[table("n", pk=False)], publication_=pub()))
    assert sev(got, "CDC037") == ["fail"] and "CDC039" not in by_id(got)


def test_publication_checks_still_run_for_a_consumer_that_reads_one():
    c = ctx("debezium")
    c.pub_missing = "p"
    assert sev(publication.run(c), "CDC040") == ["fail"]


# ------------------------------------------------------------------------- CDC005 and CDC023


@pytest.mark.parametrize(
    ("name", "timeout", "severity"),
    [
        ("dms", "0", "ok"),
        ("dms", "5000", "warn"),
        ("dms", "60000", "ok"),
        ("dms", "600000", "warn"),
        ("datastream", "60000", "warn"),
        ("datastream", "600000", "ok"),
        ("datastream", "0", "ok"),
        ("fivetran", "0", "ok"),
        ("fivetran", "60000", "warn"),
    ],
)
def test_cdc005_follows_the_consumers_rule(name, timeout, severity):
    c = ctx(name, settings={"wal_sender_timeout": timeout})
    f = server._sender_timeout_for_profile(c, c.profile.wal_sender_timeout)
    assert f.severity == severity
    if severity == "warn":
        assert f.fix_kind == "online" and f.fix_sql[0].startswith("ALTER SYSTEM SET wal_sender_")


def test_cdc023_treats_pglogical_output_as_pglogical():
    assert slots._plugin_name("pglogical_output") == "pglogical"
    assert slots._plugin_name("pgoutput") == "pgoutput"
    assert slots._plugin_name(None) is None
    assert "pglogical" in profiles.get("dms").plugins.value
