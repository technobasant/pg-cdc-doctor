"""The consumer profiles as data: every rule has a vendor source, every value has a shape the
checks understand, and docs/profiles.md is the generated rendering of them."""

from __future__ import annotations

import dataclasses
import importlib.util
from pathlib import Path

import pytest

from pg_cdc_doctor import profiles

ROOT = Path(__file__).resolve().parent.parent
NAMES = [n for n in profiles.names() if n != "generic"]
EXPECTED = {
    "airbyte", "clickpipes", "confluent", "datastream", "debezium", "dms", "estuary",
    "fivetran", "lakeflow", "materialize", "native", "openflow", "redpanda", "risingwave",
    "striim",
}  # fmt: skip
FIELDS = [
    f.name
    for f in dataclasses.fields(profiles.ConsumerProfile)
    if f.name not in ("name", "title", "docs")
]


def rules(p):
    return [(f, getattr(p, f)) for f in FIELDS if getattr(p, f) is not None]


def test_the_profiles_are_the_specified_ones():
    assert set(NAMES) == EXPECTED
    assert profiles.get("generic") is profiles.GENERIC
    assert all(getattr(profiles.GENERIC, f) is None for f in FIELDS)


@pytest.mark.parametrize("name", NAMES)
def test_every_rule_cites_a_vendor_page(name):
    p = profiles.get(name)
    assert p.docs and all(u.startswith("https://") for u in p.docs)
    assert rules(p), f"{name} states no rule"
    for field, rule in rules(p):
        assert rule.source.startswith("https://"), f"{name}.{field} has no source URL"


@pytest.mark.parametrize("name", NAMES)
def test_rule_values_have_the_shape_the_checks_read(name):
    p = profiles.get(name)
    for field, rule in rules(p):
        v = rule.value
        if field == "plugins":
            assert isinstance(v, tuple) and v and all(isinstance(x, str) for x in v)
        elif field in ("min_pg", "max_pg", "min_retention_hours", "idle_slot_timeout_min_s"):
            assert isinstance(v, int) and not isinstance(v, bool)
        elif field in ("wal_senders_per_slot", "full_identity_max_columns"):
            assert isinstance(v, int) and v > 0
        elif field in (
            "needs_publication",
            "alltables_ok",
            "unbounded_keep_ok",
            "toast_needs_full",
        ):
            assert isinstance(v, bool)
        elif field == "needs_pk":
            assert v in ("all", "update_delete")
        elif field == "via_root":
            assert v in ("required", "forbidden")
        elif field == "truncate":
            assert v in ("replicated", "ignored", "error")
        elif field == "heartbeat":
            assert v in ("recommended", "required")
        elif field == "replica_identity":
            assert set(v) <= {"allowed", "with_pk", "without_pk", "plugin_excludes"}
            for key in ("allowed", "with_pk", "without_pk"):
                assert set(v.get(key, ())) <= set("dfin")
            for letters in v.get("plugin_excludes", {}).values():
                assert set(letters) <= set("dfin")
        elif field == "wal_sender_timeout":
            assert set(v) == {"zero_ok", "min_ms", "max_ms"} and isinstance(v["zero_ok"], bool)
        elif field == "standby":
            assert set(v) == {"forbidden", "min_pg"}
        elif field == "workers":
            for setting, spec in v.items():
                assert setting.startswith("max_")
                assert len(spec) == 1 and next(iter(spec)) in ("min", "sum_of", "ge", "gt")
        else:
            raise AssertionError(f"{name}.{field} is not covered by this test")


def test_ranges_are_ordered():
    for name in NAMES:
        p = profiles.get(name)
        if p.min_pg and p.max_pg:
            assert p.min_pg.value <= p.max_pg.value


def test_docs_profiles_md_is_the_generated_file():
    spec = importlib.util.spec_from_file_location(
        "gen_profiles_doc", ROOT / "scripts/gen_profiles_doc.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--check"]) == 0, "run: uv run python scripts/gen_profiles_doc.py"
    text = (ROOT / "docs" / "profiles.md").read_text()
    for name in NAMES:
        assert f"## `{name}`" in text
