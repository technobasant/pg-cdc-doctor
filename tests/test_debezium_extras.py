"""CDC066 (manual flush), CDC067, CDC068, CDC069 and the connector settings they read.

The checks run against scripted catalog answers (FakeDb); tests/scenarios/cdc06[6-9]_* run the
same checks on real servers.
"""

from __future__ import annotations

import pytest
from fakes import FakeDb

from pg_cdc_doctor import debezium
from pg_cdc_doctor.checks import debezium as checks
from pg_cdc_doctor.debezium import ConfigError, DebeziumConfig
from pg_cdc_doctor.model import Context, Options, PubInfo, TableInfo

PG_CLASS = "io.debezium.connector.postgresql.PostgresConnector"


def cfg(**props: str) -> DebeziumConfig:
    return DebeziumConfig(props={"plugin.name": "pgoutput", **props}, source="t.json")


def table(name="orders", schema="public", oid=100, has_pk=True, relkind="r") -> TableInfo:
    return TableInfo(
        oid=oid, schema=schema, name=name, relkind=relkind, persistence="p", replident="d",
        ispartition=False, has_pk=has_pk, toastable=False, has_generated=False, can_select=True,
    )  # fmt: skip


def pub(name="dbz_publication", alltables=False) -> PubInfo:
    return PubInfo(1, name, alltables, True, True, True, True, False, None)


def ctx_for(c, db=None, tables=(), publication=None, member_oids=(), role="dbz") -> Context:
    ctx = Context(db or FakeDb([]), 170007, "17.7", Options(), {})
    ctx.debezium = c
    ctx.scope_tables = ctx.all_tables = list(tables)
    ctx.publication = publication
    ctx.pub_table_oids = set(member_oids)
    ctx.facts["deb_role"] = {"oid": 5, "name": role, "super": False, "can_create": True, "note": ""}
    return ctx


def priv_row(insert=True, update=True, delete=True, oid=500, schema="public", name="hb"):
    return {
        "oid": oid, "schema": schema, "name": name,
        "can_insert": insert, "can_update": update, "can_delete": delete,
    }  # fmt: skip


def only(findings, cid):
    return [f for f in findings if f.id == cid]


# ------------------------------------------------------------------------ the settings


def test_lsn_flush_mode_defaults_and_the_deprecated_switch():
    assert cfg().lsn_flush_mode == "connector"
    assert cfg(**{"lsn.flush.mode": "Manual"}).lsn_flush_mode == "manual"
    assert cfg(**{"flush.lsn.source": "false"}).lsn_flush_mode == "manual"
    assert cfg(**{"flush.lsn.source": "true"}).lsn_flush_mode == "connector"
    both = cfg(**{"flush.lsn.source": "false", "lsn.flush.mode": "connector_and_driver"})
    assert both.lsn_flush_mode == "connector_and_driver"  # the new property wins


def test_validate_rejects_an_unknown_lsn_flush_mode():
    with pytest.raises(ConfigError, match=r"lsn\.flush\.mode is 'sometimes'"):
        cfg(**{"connector.class": PG_CLASS, "lsn.flush.mode": "sometimes"}).validate()


def test_signal_channels_default_and_list():
    assert cfg().signal_channels == ("source",)
    assert cfg(**{"signal.enabled.channels": "Kafka, jmx"}).signal_channels == ("kafka", "jmx")


def test_simple_accessors():
    c = cfg(
        **{
            "snapshot.mode": "When_Needed",
            "slot.drop.on.stop": "TRUE",
            "topic.prefix": "app",
            "database.hostname": "db",
            "database.port": "6432",
            "heartbeat.action.query": "UPDATE hb SET ts = now()",
            "signal.data.collection": "public.sig",
        }
    )
    assert c.snapshot_mode == "when_needed" and c.slot_drop_on_stop
    assert c.topic_prefix == "app" and c.host_port == ("db", "6432")
    assert c.heartbeat_action_query == "UPDATE hb SET ts = now()"
    assert c.signal_data_collection == "public.sig"
    d = cfg()
    assert d.snapshot_mode == "initial" and not d.slot_drop_on_stop
    assert d.host_port == ("", "5432") and d.heartbeat_action_query is None


def test_message_key_columns_parse_and_skip_bad_entries():
    c = cfg(
        **{
            "message.key.columns": "public.orders:id,tenant; audit\\..*:log_id;broken;:x;a.b:;"
            "(unclosed:id"
        }
    )
    parsed = c.message_key_columns()
    assert [cols for _, cols in parsed] == [["id", "tenant"], ["log_id"]]
    assert parsed[0][0].fullmatch("PUBLIC.ORDERS")  # matched in any case
    assert cfg().message_key_columns() == []


def test_has_surrogate_key_matches_schema_table_and_database_prefix():
    c = cfg(**{"database.dbname": "app", "message.key.columns": "app.public.orders:id"})
    assert c.has_surrogate_key(table("orders"))
    assert not c.has_surrogate_key(table("customers"))
    plain = cfg(**{"message.key.columns": "public.orders:id"})
    assert plain.has_surrogate_key(table("orders"))
    assert not plain.has_surrogate_key(table("orders", schema="audit"))


def test_from_connect_names_the_source_and_drops_secrets():
    c = debezium.from_connect(
        "orders",
        {
            "connector.class": PG_CLASS,
            "database.password": "********",
            "heartbeat.interval.ms": 1000,
            "slot.drop.on.stop": False,
        },
    )
    assert c.source == "connect:orders"
    assert "database.password" not in c.props
    assert c.heartbeat_ms == 1000 and not c.slot_drop_on_stop


def test_from_connect_rejects_what_a_file_would_be_rejected_for():
    with pytest.raises(ConfigError):
        debezium.from_connect("x", {"connector.class": "io.other.Connector"})
    with pytest.raises(ConfigError, match=r"lsn\.flush\.mode"):
        debezium.from_connect("x", {"connector.class": PG_CLASS, "lsn.flush.mode": "x"})


# ---------------------------------------------------------------- CDC066: the manual mode


def test_cdc066_manual_mode_warns_that_the_slot_never_advances():
    c = cfg(**{"lsn.flush.mode": "manual", "heartbeat.interval.ms": "5000"})
    (f,) = checks._heartbeat(ctx_for(c), c)
    assert (f.id, f.severity, f.subject) == ("CDC066", "warn", "lsn.flush.mode")
    assert "manual" in f.title and "deprecated" not in f.detail
    assert 'Set "lsn.flush.mode": "connector"' in f.fix


def test_cdc066_deprecated_switch_says_where_the_setting_came_from():
    c = cfg(**{"flush.lsn.source": "false", "heartbeat.interval.ms": "5000"})
    (f,) = checks._heartbeat(ctx_for(c), c)
    assert f.severity == "warn" and "deprecated flush.lsn.source = false" in f.detail


def test_cdc066_connector_mode_with_a_heartbeat_is_ok_and_without_warns():
    on = cfg(**{"heartbeat.interval.ms": "5000"})
    assert checks._heartbeat(ctx_for(on), on)[0].severity == "ok"
    off = cfg()
    f = checks._heartbeat(ctx_for(off), off)[0]
    assert f.severity == "warn" and f.subject == "heartbeat.interval.ms"


# ------------------------------------------------------------------------------- CDC067


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("INSERT INTO hb (id) VALUES (1)", ("insert", None, "hb")),
        ("insert into public.hb(id, ts) values (1, now())", ("insert", "public", "hb")),
        ('UPDATE "Sch"."My Hb" SET ts = now()', ("update", "Sch", "My Hb")),
        ("DELETE FROM only s.hb WHERE id < 5", ("delete", "s", "hb")),
        ("  Update HB set x = 1", ("update", None, "hb")),
        ("SELECT 1", None),
        ("WITH x AS (SELECT 1) INSERT INTO hb SELECT * FROM x", None),
    ],
)
def test_parse_action_query(sql, expected):
    assert checks.parse_action_query(sql) == expected


HB = {
    "heartbeat.interval.ms": "1000",
    "heartbeat.action.query": "INSERT INTO public.hb (id) VALUES (1)",
}


def heartbeat_ctx(c, row, **kw):
    return ctx_for(c, FakeDb([("has_table_privilege", [row] if row else [])]), **kw)


def test_cdc067_without_an_action_query_there_is_nothing_to_say():
    c = cfg()
    assert checks._heartbeat_action(ctx_for(c), c) == []


def test_cdc067_a_query_that_is_not_dml_is_info_only():
    c = cfg(**{"heartbeat.action.query": "SELECT pg_logical_emit_message(true, 'hb', 'x')"})
    (f,) = checks._heartbeat_action(ctx_for(c), c)
    assert (f.severity, f.id) == ("info", "CDC067")


def test_cdc067_missing_table_is_a_fail_with_the_measured_behaviour():
    c = cfg(**HB)
    (f,) = checks._heartbeat_action(heartbeat_ctx(c, None), c)
    assert (f.severity, f.subject) == ("fail", "public.hb")
    assert "does not exist" in f.title
    assert "Could not execute heartbeat action query" in f.detail
    assert "RUNNING" in f.detail and not f.fix_sql


def test_cdc067_unwritable_table_fails_and_offers_the_exact_grant():
    c = cfg(**HB)
    ctx = heartbeat_ctx(c, priv_row(insert=False), publication=pub(), member_oids=[500])
    (f,) = checks._heartbeat_action(ctx, c)
    assert f.severity == "fail" and "lacks the INSERT privilege" in f.title
    assert f.fix_sql == ("GRANT INSERT ON TABLE public.hb TO dbz;",)
    assert f.fix_kind == "online"


def test_cdc067_the_privilege_checked_follows_the_statement():
    c = cfg(**{**HB, "heartbeat.action.query": "UPDATE public.hb SET ts = now()"})
    ctx = heartbeat_ctx(
        c, priv_row(insert=True, update=False), publication=pub(), member_oids=[500]
    )
    (f,) = checks._heartbeat_action(ctx, c)
    assert "UPDATE privilege" in f.title and f.fix_sql == (
        "GRANT UPDATE ON TABLE public.hb TO dbz;",
    )


def test_cdc067_quotes_odd_names_in_the_grant():
    c = cfg(**{**HB, "heartbeat.action.query": 'INSERT INTO "Beat"."Hb 1" (id) VALUES (1)'})
    row = priv_row(insert=False, schema="Beat", name="Hb 1")
    ctx = heartbeat_ctx(c, row, publication=pub(), member_oids=[500])
    (f,) = checks._heartbeat_action(ctx, c)
    assert f.fix_sql == ('GRANT INSERT ON TABLE "Beat"."Hb 1" TO dbz;',)


def test_cdc067_zero_interval_warns_that_the_query_never_runs():
    c = cfg(**{**HB, "heartbeat.interval.ms": "0"})
    found = checks._heartbeat_action(
        heartbeat_ctx(c, priv_row(), publication=pub(), member_oids=[500]), c
    )
    assert [(f.severity, f.subject) for f in found] == [("warn", "heartbeat.interval.ms")]


def test_cdc067_unpublished_table_warns_with_the_alter_publication():
    c = cfg(**{**HB, "publication.autocreate.mode": "disabled"})
    (f,) = checks._heartbeat_action(heartbeat_ctx(c, priv_row(), publication=pub()), c)
    assert (f.severity, f.subject) == ("warn", "public.hb")
    assert f.fix_sql == ("ALTER PUBLICATION dbz_publication ADD TABLE public.hb;",)


def test_cdc067_filtered_mode_points_at_the_include_list_and_offers_no_sql():
    c = cfg(**{**HB, "publication.autocreate.mode": "filtered"})
    (f,) = checks._heartbeat_action(
        heartbeat_ctx(c, priv_row(), publication=pub(), tables=[table("orders")]), c
    )
    assert f.severity == "warn" and "table.include.list" in f.fix and not f.fix_sql


def test_cdc067_a_table_in_the_include_list_is_published_in_filtered_mode():
    c = cfg(**{**HB, "publication.autocreate.mode": "filtered"})
    hb = table("hb", oid=500)
    (f,) = checks._heartbeat_action(heartbeat_ctx(c, priv_row(), publication=pub(), tables=[hb]), c)
    assert f.severity == "ok" and "published" in f.title


def test_cdc067_for_all_tables_publication_counts_as_published():
    c = cfg(**{**HB, "publication.autocreate.mode": "disabled"})
    ctx = heartbeat_ctx(c, priv_row(), publication=pub(alltables=True))
    assert checks._heartbeat_action(ctx, c)[0].severity == "ok"


def test_cdc067_without_a_publication_the_creation_mode_decides():
    no_tables = cfg(**{**HB, "publication.autocreate.mode": "no_tables"})
    (f,) = checks._heartbeat_action(heartbeat_ctx(no_tables, priv_row()), no_tables)
    assert f.severity == "warn" and not f.fix_sql  # no publication to alter yet
    all_tables = cfg(**{**HB, "publication.autocreate.mode": "all_tables"})
    assert (
        checks._heartbeat_action(heartbeat_ctx(all_tables, priv_row()), all_tables)[0].severity
        == "ok"
    )
    disabled = cfg(**{**HB, "publication.autocreate.mode": "disabled"})
    assert (
        checks._heartbeat_action(heartbeat_ctx(disabled, priv_row()), disabled)[0].severity == "ok"
    )  # CDC062 reports the missing publication; this check cannot tell


def test_cdc067_other_plugins_have_no_publication_to_check():
    c = cfg(**{**HB, "plugin.name": "decoderbufs"})
    (f,) = checks._heartbeat_action(heartbeat_ctx(c, priv_row()), c)
    assert f.severity == "ok" and "published" not in f.title


def test_cdc067_ok_names_the_role_and_the_statement():
    c = cfg(**{**HB, "publication.autocreate.mode": "all_tables"})
    (f,) = checks._heartbeat_action(heartbeat_ctx(c, priv_row()), c)
    assert f.severity == "ok" and "'dbz' can insert it" in f.title


# ------------------------------------------------------------------------------- CDC068

SIG = {"signal.data.collection": "public.dbz_signal"}


def sig_columns(**types):
    base = {"id": ("varchar", 46), "type": ("varchar", 36), "data": ("varchar", 2052)}
    base.update(types)
    return [{"name": n, "typ": t, "typmod": m} for n, (t, m) in base.items() if t is not None]


def signal_ctx(c, exists=True, cols=None, **kw):
    handlers = [
        ("FROM pg_attribute", cols if cols is not None else sig_columns()),
        ("FROM pg_class c JOIN pg_namespace", [{"oid": 700}] if exists else []),
    ]
    return ctx_for(c, FakeDb(handlers), **kw)


def test_cdc068_without_signal_data_collection_there_is_nothing_to_say():
    c = cfg()
    assert checks._signal_table(ctx_for(c), c) == []


@pytest.mark.parametrize("value", ["dbz_signal", ".sig", "public."])
def test_cdc068_a_name_that_is_not_schema_table_fails(value):
    c = cfg(**{"signal.data.collection": value})
    (f,) = checks._signal_table(ctx_for(c), c)
    assert f.severity == "fail" and "is not schema.table" in f.title


def test_cdc068_database_prefix_is_ignored():
    c = cfg(
        **{
            "signal.data.collection": "app.public.dbz_signal",
            "publication.autocreate.mode": "all_tables",
        }
    )
    (f,) = checks._signal_table(signal_ctx(c), c)
    assert f.severity == "ok" and f.subject == "public.dbz_signal"


def test_cdc068_missing_table_fails_with_the_create_statement():
    c = cfg(**SIG)
    (f,) = checks._signal_table(signal_ctx(c, exists=False), c)
    assert f.severity == "fail" and "does not exist" in f.title
    assert "CREATE TABLE public.dbz_signal (id VARCHAR(42) PRIMARY KEY" in f.fix


def test_cdc068_wrong_or_missing_columns_fail():
    c = cfg(**SIG)
    (f,) = checks._signal_table(signal_ctx(c, cols=sig_columns(data=(None, 0))), c)
    assert f.severity == "fail" and "missing column(s): data" in f.detail
    (g,) = checks._signal_table(signal_ctx(c, cols=sig_columns(id=("int4", -1))), c)
    assert g.severity == "fail" and "not character types: id" in g.detail


def test_cdc068_text_columns_are_accepted_and_narrow_varchars_warn():
    c = cfg(**{**SIG, "publication.autocreate.mode": "all_tables"})
    ok = sig_columns(id=("text", -1), type=("bpchar", 36), data=("text", -1))
    assert checks._signal_table(signal_ctx(c, cols=ok), c)[0].severity == "ok"
    (f,) = checks._signal_table(signal_ctx(c, cols=sig_columns(id=("varchar", 24))), c)
    assert f.severity == "warn" and "id is varchar(20)" in f.detail


def test_cdc068_without_the_source_channel_signals_are_ignored():
    c = cfg(
        **{**SIG, "signal.enabled.channels": "kafka", "publication.autocreate.mode": "all_tables"}
    )
    (f,) = checks._signal_table(signal_ctx(c), c)
    assert (f.severity, f.subject) == ("warn", "signal.enabled.channels")


def test_cdc068_unpublished_table_fails_and_offers_the_alter_publication():
    c = cfg(**{**SIG, "publication.autocreate.mode": "disabled"})
    (f,) = checks._signal_table(signal_ctx(c, publication=pub()), c)
    assert f.severity == "fail" and "is not published" in f.title
    assert f.fix_sql == ("ALTER PUBLICATION dbz_publication ADD TABLE public.dbz_signal;",)


def test_cdc068_published_table_passes_whether_or_not_it_is_in_the_include_list():
    # measured on Debezium 3.7.1: a published signal table is read even outside table.include.list
    c = cfg(
        **{
            **SIG,
            "publication.autocreate.mode": "disabled",
            "table.include.list": "public\\.orders",
        }
    )
    ctx = signal_ctx(c, publication=pub(), member_oids=[700], tables=[table("orders")])
    (f,) = checks._signal_table(ctx, c)
    assert f.severity == "ok" and "is published" in f.title


def test_cdc068_filtered_mode_adds_no_publication_finding():
    c = cfg(**{**SIG, "publication.autocreate.mode": "filtered"})
    (f,) = checks._signal_table(signal_ctx(c, publication=pub()), c)
    assert f.severity == "ok"


# ------------------------------------------------------------------------------- CDC069


def test_cdc069_needs_signals_to_be_configured():
    c = cfg()
    assert checks._incremental_snapshot_keys(ctx_for(c, tables=[table(has_pk=False)]), c) == []


def test_cdc069_warns_per_keyless_table():
    c = cfg(**SIG)
    tabs = [table("a", has_pk=False), table("b", has_pk=True), table("c", has_pk=False, oid=3)]
    found = checks._incremental_snapshot_keys(ctx_for(c, tables=tabs), c)
    assert [(f.severity, f.subject) for f in found] == [
        ("warn", "public.a"),
        ("warn", "public.c"),
    ]
    assert "public.a:id" in found[0].fix


def test_cdc069_a_message_key_entry_counts_as_a_key():
    c = cfg(**{**SIG, "message.key.columns": "public.a:id;public\\.c:x,y"})
    tabs = [table("a", has_pk=False), table("c", has_pk=False, oid=3)]
    (f,) = checks._incremental_snapshot_keys(ctx_for(c, tables=tabs), c)
    assert f.severity == "ok" and f.subject == "signal.data.collection"


def test_cdc069_views_are_not_judged_here():
    c = cfg(**SIG)
    found = checks._incremental_snapshot_keys(
        ctx_for(c, tables=[table("v", has_pk=False, relkind="v")]), c
    )
    assert found[0].severity == "ok"


# ---------------------------------------------------------------- the whole check run


def test_run_without_a_debezium_config_is_empty():
    assert checks.run(ctx_for(None)) == []


def test_every_new_finding_id_is_in_the_catalogue_with_its_area():
    from pg_cdc_doctor.checks.catalog import CHECKS

    for cid in ("CDC067", "CDC068", "CDC069"):
        assert CHECKS[cid]["area"] == "debezium"
        assert CHECKS[cid]["versions"] == "Debezium 3.7; PostgreSQL 13-19"
