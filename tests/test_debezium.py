"""The Debezium connector file: formats, secrets, defaults, validation and table filters."""

from __future__ import annotations

import json

import pytest

from pg_cdc_doctor import debezium
from pg_cdc_doctor.debezium import ConfigError, DebeziumConfig
from pg_cdc_doctor.model import TableInfo

SECRET = "s3cr3t-value-123"


def table(schema: str, name: str) -> TableInfo:
    return TableInfo(
        oid=hash((schema, name)) % 100000, schema=schema, name=name, relkind="r", persistence="p",
        replident="d", ispartition=False, has_pk=True, toastable=False, has_generated=False,
        can_select=True,
    )  # fmt: skip


TABLES = [
    table("public", "customers"),
    table("public", "orders"),
    table("public", "Order_Items"),
    table("audit", "orders"),
    table("audit", "log"),
]


def cfg(**props: str) -> DebeziumConfig:
    return DebeziumConfig(props=props, source="t.json")


def names(tables: list[TableInfo]) -> list[str]:
    return [t.qname for t in tables]


# ------------------------------------------------------------------------------- file formats


def test_kafka_connect_json_uses_the_config_object():
    text = json.dumps({"name": "c", "config": {"plugin.name": "pgoutput", "slot.name": "s"}})
    assert debezium.parse_json(text) == {"plugin.name": "pgoutput", "slot.name": "s"}


def test_flat_json_and_value_coercion():
    text = json.dumps({"heartbeat.interval.ms": 5000, "slot.failover": True, "x": None})
    props = debezium.parse_json(text)
    assert props == {"heartbeat.interval.ms": "5000", "slot.failover": "true", "x": ""}


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", '{"config": {"a": {"b": 1}}}'])
def test_bad_json_is_a_config_error(text):
    with pytest.raises(ConfigError):
        debezium.parse_json(text)


def test_properties_format():
    text = (
        "# a comment\n"
        "! another comment\n"
        "\n"
        "plugin.name = pgoutput\n"
        "slot.name:dbz_slot\n"
        "table.include.list=public\\\\.orders,\\\n"
        "    public\\\\.customers\n"
        "topic.prefix   app\n"
        "uni=caf\\u00e9\n"
    )
    props = debezium.parse_properties(text)
    assert props["plugin.name"] == "pgoutput"
    assert props["slot.name"] == "dbz_slot"
    assert props["table.include.list"] == "public\\.orders,public\\.customers"
    assert props["topic.prefix"] == "app"
    assert props["uni"] == "café"


def test_properties_drops_a_backslash_before_an_ordinary_character():
    # java.util.Properties: "\," is ",", so a regex dot must be written "\\." in a .properties file
    assert debezium.parse_properties("a=x\\,y\nb=public\\.t\n") == {"a": "x,y", "b": "public.t"}


def test_load_reads_both_formats(tmp_path):
    j = tmp_path / "c.json"
    j.write_text(json.dumps({"name": "c", "config": {"plugin.name": "pgoutput"}}))
    p = tmp_path / "c.properties"
    p.write_text("plugin.name=decoderbufs\n")
    assert debezium.load(str(j)).plugin == "pgoutput"
    assert debezium.load(str(p)).plugin == "decoderbufs"
    assert debezium.load(str(j)).source == "c.json"


def test_load_errors_do_not_leak_content(tmp_path):
    missing = tmp_path / "nope.json"
    with pytest.raises(ConfigError, match="cannot read"):
        debezium.load(str(missing))
    empty = tmp_path / "empty.properties"
    empty.write_text("# nothing\n")
    with pytest.raises(ConfigError, match="no properties"):
        debezium.load(str(empty))
    bad = tmp_path / "bad.json"
    bad.write_text('{"database.password": "' + SECRET + '", oops')
    with pytest.raises(ConfigError) as exc:
        debezium.load(str(bad))
    assert SECRET not in str(exc.value)


# ----------------------------------------------------------------------------------- secrets


@pytest.mark.parametrize(
    "key",
    ["database.password", "PASSWORD", "ssl.key.password", "sasl.secret", "client.Secret.key"],
)
def test_secret_keys(key):
    assert debezium.is_secret_key(key)


@pytest.mark.parametrize("key", ["database.user", "slot.name", "plugin.name", "topic.prefix"])
def test_plain_keys(key):
    assert not debezium.is_secret_key(key)


def test_secrets_are_not_readable_or_printable():
    c = cfg(**{"database.password": SECRET, "client.secret": SECRET, "slot.name": "s"})
    with pytest.raises(KeyError):
        c.get("database.password")
    with pytest.raises(KeyError):
        c.get("client.secret")
    assert SECRET not in repr(c)
    assert SECRET not in str(c)
    assert SECRET not in json.dumps(c.redacted())
    assert c.redacted()["database.password"] == "***"
    assert c.redacted()["slot.name"] == "s"
    assert SECRET not in f"{c!r} {c.redacted()!r}"


# ------------------------------------------------------------------------------------ defaults


def test_documented_defaults():
    c = cfg()
    assert c.plugin == "decoderbufs" and not c.plugin_set
    assert c.slot_name == "debezium"
    assert c.publication_name == "dbz_publication"
    assert c.autocreate_mode == "all_tables"
    assert c.dbname is None
    assert c.slot_failover is False
    assert c.heartbeat_ms == 0


def test_explicit_values_win_and_blank_means_unset():
    c = cfg(**{"plugin.name": " PgOutput ", "slot.name": "  ", "slot.failover": "TRUE",
               "heartbeat.interval.ms": "250"})  # fmt: skip
    assert c.plugin == "pgoutput" and c.plugin_set
    assert c.slot_name == "debezium"
    assert c.slot_failover is True
    assert c.heartbeat_ms == 250


# ----------------------------------------------------------------------------------- validate


def test_include_and_exclude_are_mutually_exclusive():
    with pytest.raises(ConfigError, match="mutually exclusive"):
        cfg(**{"table.include.list": "a", "table.exclude.list": "b"}).validate()
    with pytest.raises(ConfigError, match="mutually exclusive"):
        cfg(**{"schema.include.list": "a", "schema.exclude.list": "b"}).validate()
    cfg(**{"schema.include.list": "a", "table.exclude.list": "b"}).validate()  # different kinds


def test_validate_rejects_other_connectors_and_bad_values():
    with pytest.raises(ConfigError, match=r"connector\.class"):
        cfg(**{"connector.class": "io.debezium.connector.mysql.MySqlConnector"}).validate()
    with pytest.raises(ConfigError, match="autocreate"):
        cfg(**{"publication.autocreate.mode": "sometimes"}).validate()
    with pytest.raises(ConfigError, match="not an integer"):
        cfg(**{"heartbeat.interval.ms": "soon"}).validate()
    with pytest.raises(ConfigError, match="regular expression"):
        cfg(**{"table.include.list": "public\\.(orders"}).validate()
    cfg(**{"connector.class": "io.debezium.connector.postgresql.PostgresConnector"}).validate()


# --------------------------------------------------------------------------------- the filters


def test_split_regex_list():
    assert debezium.split_regex_list(None) is None
    assert debezium.split_regex_list("  ") is None
    assert debezium.split_regex_list("a, b ,c") == ["a", "b", "c"]
    assert debezium.split_regex_list("a\\,b,c") == ["a,b", "c"]
    assert debezium.split_regex_list("a,,b,") == ["a", "b"]


def test_no_filters_captures_everything():
    assert len(cfg().resolve(TABLES)) == len(TABLES)


def test_table_include_is_a_full_match_on_schema_dot_table():
    got = cfg(**{"table.include.list": "public\\.orders"}).resolve(TABLES)
    assert names(got) == ["public.orders"]
    # a partial pattern matches nothing, as in Debezium (it is not a search)
    assert cfg(**{"table.include.list": "orders"}).resolve(TABLES) == []
    assert names(cfg(**{"table.include.list": ".*\\.orders"}).resolve(TABLES)) == [
        "public.orders",
        "audit.orders",
    ]


def test_matching_ignores_case():
    got = cfg(**{"table.include.list": "PUBLIC\\.order_items"}).resolve(TABLES)
    assert names(got) == ["public.Order_Items"]


def test_table_exclude():
    got = cfg(**{"table.exclude.list": "audit\\..*,public\\.customers"}).resolve(TABLES)
    assert names(got) == ["public.orders", "public.Order_Items"]


def test_schema_filter_and_table_filter_both_apply():
    c = cfg(**{"schema.include.list": "public", "table.include.list": ".*\\.orders"})
    assert names(c.resolve(TABLES)) == ["public.orders"]
    c = cfg(**{"schema.exclude.list": "audit", "table.include.list": ".*\\.(orders|log)"})
    assert names(c.resolve(TABLES)) == ["public.orders"]


def test_literal_comma_in_a_pattern():
    odd = [table("public", "a,b"), table("public", "c")]
    got = cfg(**{"table.include.list": "public\\.a\\,b"}).resolve(odd)
    assert names(got) == ["public.a,b"]
