"""The 0.2 foundation: model fields, consumer profiles, context building and the run order."""

from __future__ import annotations

import dataclasses
import re

import pytest
from fakes import FakeDb

from pg_cdc_doctor import checks, profiles
from pg_cdc_doctor.checks import UsageError, _base, build_context, service
from pg_cdc_doctor.debezium import DebeziumConfig
from pg_cdc_doctor.model import FIX_KINDS, Context, Finding, Options

# ------------------------------------------------------------------------------------- Finding


def test_a_finding_has_no_sql_by_default():
    f = Finding("CDC030", "fail", "t")
    assert f.fix_sql == () and f.fix_kind == ""
    d = f.to_dict()
    assert d["fix_sql"] == [] and d["fix_kind"] == ""


@pytest.mark.parametrize("kind", ["online", "restart", "destructive"])
def test_a_finding_takes_sql_with_a_known_kind(kind):
    f = Finding("CDC030", "fail", "t", fix_sql=("SELECT 1;",), fix_kind=kind)
    assert f.fix_kind == kind
    assert f.to_dict()["fix_sql"] == ["SELECT 1;"]
    assert f.to_dict()["fix_kind"] == kind


def test_the_fix_kinds_are_the_four_documented_ones():
    assert FIX_KINDS == ("", "online", "restart", "destructive")


def test_an_unknown_fix_kind_is_refused():
    with pytest.raises(ValueError, match="bad fix_kind 'sometimes'"):
        Finding("CDC030", "fail", "t", fix_kind="sometimes")


def test_sql_without_a_kind_is_refused():
    with pytest.raises(ValueError, match="needs a fix_kind"):
        Finding("CDC030", "fail", "t", fix_sql=("SELECT 1;",))


def test_a_bare_string_is_not_a_statement_list():
    with pytest.raises(TypeError, match="tuple of statements"):
        Finding("CDC030", "fail", "t", fix_sql="SELECT 1;", fix_kind="online")  # type: ignore[arg-type]


def test_a_list_of_statements_is_stored_as_a_tuple():
    f = Finding("CDC030", "fail", "t", fix_sql=["SELECT 1;", "SELECT 2;"], fix_kind="online")  # type: ignore[arg-type]
    assert f.fix_sql == ("SELECT 1;", "SELECT 2;")
    hash(f)  # the finding stays hashable


def test_the_severity_is_still_validated():
    with pytest.raises(ValueError, match="bad severity"):
        Finding("CDC030", "critical", "t")


def test_finding_helper_passes_the_sql_through():
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    f = _base.finding(
        ctx, "CDC006", "fail", "app", "t", fix_sql=("ALTER ROLE app WITH REPLICATION;",),
        fix_kind="online",
    )  # fmt: skip
    assert f.fix_sql == ("ALTER ROLE app WITH REPLICATION;",) and f.fix_kind == "online"
    plain = _base.finding(ctx, "CDC006", "ok", "app", "t")
    assert plain.fix_sql == () and plain.fix_kind == ""


# ---------------------------------------------------------------------------- Options, Context


def test_option_defaults_of_the_new_fields():
    o = Options()
    assert o.consumer == "generic"
    assert o.ignore == ()
    assert o.sample_seconds == 0.0
    assert o.connect_url is None and o.connector is None


def test_context_defaults_of_the_new_fields():
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    assert ctx.profile is profiles.GENERIC
    assert ctx.service is None and ctx.target is None and ctx.connect is None
    assert ctx.in_recovery is False


def test_the_old_positional_context_arguments_are_unchanged():
    names = [f.name for f in dataclasses.fields(Context)]
    assert names[:5] == ["db", "ver_num", "ver_str", "opts", "settings"]
    assert names[-5:] == ["profile", "service", "target", "connect", "in_recovery"]


# ------------------------------------------------------------------------------------ profiles


def test_the_generic_profile_states_no_rule():
    g = profiles.get("generic")
    assert g is profiles.GENERIC and g.name == "generic"
    rules = [
        getattr(g, f.name) for f in dataclasses.fields(g) if f.name not in ("name", "title", "docs")
    ]
    assert rules and all(r is None for r in rules)


def test_get_names_the_known_profiles_when_the_name_is_wrong():
    known = re.escape(", ".join(profiles.names()))
    with pytest.raises(
        KeyError, match=rf"unknown consumer profile 'nope'; known profiles: {known}"
    ):
        profiles.get("nope")
    assert "generic" in profiles.names()


def test_names_are_sorted_and_follow_the_registry(monkeypatch):
    before = profiles.names()
    assert before == sorted(before)
    other = dataclasses.replace(profiles.GENERIC, name="alpha", title="Alpha")
    monkeypatch.setitem(profiles.PROFILES, "alpha", other)
    assert profiles.names() == sorted([*before, "alpha"])
    assert profiles.get("alpha") is other
    with pytest.raises(KeyError, match="alpha, "):
        profiles.get("zeta")


def test_a_rule_carries_its_source():
    r = profiles.Rule(("pgoutput",), "https://example.test/doc", "note")
    assert (r.value, r.source, r.note) == (("pgoutput",), "https://example.test/doc", "note")
    assert profiles.Rule(1, "https://example.test/doc").note == ""
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.value = 2  # type: ignore[misc]


# ------------------------------------------------------------------------------ build_context


def scripted(*, recovery=False, version=170007):
    return FakeDb(
        [
            ("server_version_num')::int AS n, version()", [{"n": version, "full": "PostgreSQL"}]),
            ("SHOW server_version", [{"server_version": f"{version // 10000}.1 (Debian)"}]),
            ("pg_is_in_recovery", [{"r": recovery}]),
            (
                "FROM pg_settings",
                [{"name": "wal_level", "setting": "logical"}],
            ),
            ("FROM pg_class c", []),
            ("'pg_publication'::regclass", [{"attname": "pubname"}]),
            ("FROM pg_publication", []),
            ("UNION ALL", []),  # the service detection query: no markers
        ]
    )


def test_build_context_records_recovery_profile_and_target():
    target = FakeDb([])
    ctx = build_context(scripted(recovery=True), Options(), target=target)
    assert ctx.in_recovery is True
    assert ctx.profile is profiles.GENERIC
    assert ctx.target is target
    assert ctx.service is None


def test_build_context_reads_a_primary_as_not_in_recovery():
    assert build_context(scripted(), Options()).in_recovery is False


def test_service_detection_runs_after_the_settings_are_loaded(monkeypatch):
    seen = {}

    def detect(ctx):
        seen["settings"] = dict(ctx.settings)
        return "fakecloud"

    monkeypatch.setattr(service, "detect", detect)
    ctx = build_context(scripted(), Options())
    assert seen["settings"] == {"wal_level": "logical"}
    assert ctx.service == "fakecloud"


def test_an_unknown_consumer_is_a_usage_error_naming_the_profiles():
    with pytest.raises(UsageError, match=r"--consumer: unknown consumer profile 'nope'.*generic"):
        build_context(scripted(), Options(consumer="nope"))


def test_a_named_consumer_selects_its_profile(monkeypatch):
    other = dataclasses.replace(profiles.GENERIC, name="alpha", title="Alpha")
    monkeypatch.setitem(profiles.PROFILES, "alpha", other)
    assert build_context(scripted(), Options(consumer="alpha")).profile is other


def cfg():
    return DebeziumConfig(props={}, source="c.json")


def test_debezium_selects_the_debezium_profile_by_default():
    assert "debezium" in profiles.PROFILES
    ctx = build_context(scripted(), Options(), debezium=cfg())
    assert ctx.profile is profiles.PROFILES["debezium"]
    assert build_context(scripted(), Options()).profile is profiles.GENERIC


def test_debezium_selects_the_debezium_profile_when_it_exists(monkeypatch):
    deb = dataclasses.replace(profiles.GENERIC, name="debezium", title="Debezium")
    monkeypatch.setitem(profiles.PROFILES, "debezium", deb)
    assert build_context(scripted(), Options(), debezium=cfg()).profile is deb
    # an explicit --consumer wins over the default
    other = dataclasses.replace(profiles.GENERIC, name="alpha", title="Alpha")
    monkeypatch.setitem(profiles.PROFILES, "alpha", other)
    assert build_context(scripted(), Options(consumer="alpha"), debezium=cfg()).profile is other
    # without --debezium the default stays generic
    assert build_context(scripted(), Options()).profile is profiles.GENERIC


def test_an_unsupported_server_still_gets_a_context_with_the_new_fields():
    ctx = build_context(scripted(version=120012), Options())
    assert ctx.unsupported and ctx.in_recovery is False and ctx.profile is profiles.GENERIC


# ----------------------------------------------------------------------------------- run order


EXPECTED_ORDER = [
    "server",
    "service",
    "role",
    "slots",
    "runtime",
    "tables",
    "inventory",
    "consumer",
    "publication",
    "failover",
    "debezium",
    "kconnect",
    "native",
]


def test_the_check_modules_run_in_the_documented_order():
    assert [m.__name__.rsplit(".", 1)[1] for m in checks.RUN_ORDER] == EXPECTED_ORDER


def test_run_checks_calls_every_module_once_in_order(monkeypatch):
    calls = []
    for module in checks.RUN_ORDER:
        name = module.__name__.rsplit(".", 1)[1]
        monkeypatch.setattr(module, "run", lambda ctx, name=name: calls.append(name) or [])
    ctx = Context(FakeDb([]), 170007, "17.7", Options(), {})
    assert checks.run_checks(ctx) == []
    assert calls == EXPECTED_ORDER


def test_an_unsupported_server_runs_only_the_version_finding():
    ctx = Context(FakeDb([]), 120012, "12.12", Options(), {})
    ctx.unsupported = True
    assert [f.id for f in checks.run_checks(ctx)] == ["CDC010"]


@pytest.mark.parametrize("name", ["runtime", "inventory", "consumer", "kconnect", "native"])
def test_the_stub_modules_find_nothing_yet(name):
    module = getattr(checks, name)
    assert module.run(Context(FakeDb([]), 170007, "17.7", Options(), {})) == []


def test_the_service_hooks_are_neutral_on_a_plain_server():
    ctx = Context(FakeDb([("UNION ALL", [])]), 170007, "17.7", Options(), {})
    assert service.detect(ctx) is None
    assert service.translate_fix(ctx, "SELECT 1;") == "SELECT 1;"
    assert service.run(ctx) == []
