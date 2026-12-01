"""The catalogue, the generated docs, and the finding IDs the code can emit."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pg_cdc_doctor.checks import catalog
from pg_cdc_doctor.checks.catalog import CHECKS, docs_url, render_checks_md
from pg_cdc_doctor.checks.server import detect_managed

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("area", "severity", "name", "what", "why", "fix", "versions")
AREAS = {"server", "role", "slots", "tables", "publication", "failover", "debezium"}


def test_ids_are_the_specified_ones():
    expected = (
        [f"CDC00{i}" for i in range(1, 10)]
        + ["CDC010"]
        + [f"CDC02{i}" for i in range(0, 4)]
        + [f"CDC03{i}" for i in range(0, 6)]
        + [f"CDC04{i}" for i in range(0, 6)]
        + [f"CDC05{i}" for i in (0, 1, 2, 3, 5, 6, 7, 8, 9)]
        + [f"CDC06{i}" for i in range(0, 7)]
    )
    assert sorted(CHECKS) == sorted(expected)


@pytest.mark.parametrize("cid", sorted(CHECKS))
def test_every_check_is_fully_documented(cid):
    entry = CHECKS[cid]
    for key in REQUIRED:
        assert entry.get(key), f"{cid} is missing {key}"
    assert entry["area"] in AREAS
    assert entry.get("page") or entry.get("debezium"), f"{cid} links to no documentation"
    if entry.get("page"):
        assert entry["page"].endswith(".html") or ".html#" in entry["page"]
    if entry["area"] == "debezium":
        assert entry.get("debezium"), f"{cid} has no Debezium documentation anchor"
        assert entry["debezium"].startswith("postgresql-")


def test_docs_url_uses_the_servers_major():
    assert docs_url("CDC001", 16).startswith("https://www.postgresql.org/docs/16/")
    assert docs_url("CDC045", 18).endswith("logical-replication-gencols.html")
    assert docs_url("CDC045", 17).endswith("ddl-generated-columns.html")


def test_failover_checks_link_to_the_servers_major_docs():
    assert docs_url("CDC053", 17).startswith("https://www.postgresql.org/docs/17/")
    assert docs_url("CDC053", 18).startswith("https://www.postgresql.org/docs/18/")
    assert "runtime-config-replication.html" in docs_url("CDC053", 18)


@pytest.mark.parametrize("cid", [c for c in sorted(CHECKS) if CHECKS[c]["area"] == "debezium"])
def test_debezium_checks_link_to_the_pinned_debezium_page(cid):
    url = docs_url(cid, 16)
    assert url.startswith("https://debezium.io/documentation/reference/3.7/connectors/")
    assert url == docs_url(cid, 18)  # the Debezium page does not depend on the server version
    assert "#postgresql-" in url


def test_checks_md_is_up_to_date():
    path = ROOT / "docs" / "checks.md"
    assert path.exists(), "run: uv run python scripts/gen_checks_doc.py"
    assert path.read_text() == render_checks_md(), (
        "docs/checks.md is out of date: run uv run python scripts/gen_checks_doc.py"
    )


def test_readme_lists_every_check_once():
    readme = (ROOT / "README.md").read_text()
    rows = re.findall(r"^\| (CDC\d{3}) \|", readme, re.MULTILINE)
    assert sorted(rows) == sorted(CHECKS), "the README check table and the catalogue differ"
    assert f"{len(CHECKS)} checks" in readme


def test_every_id_used_in_code_is_in_the_catalogue():
    src = (ROOT / "src" / "pg_cdc_doctor").rglob("*.py")
    used = {
        m for p in src if p.name != "catalog.py" for m in re.findall(r'"(CDC\d{3})"', p.read_text())
    }
    assert used, "no check IDs found in the code"
    assert used <= set(CHECKS), sorted(used - set(CHECKS))
    assert set(CHECKS) <= used, sorted(set(CHECKS) - used)


def test_every_check_has_a_scenario_except_cdc010():
    scen = Path(__file__).parent / "scenarios"
    names = " ".join(p.name for p in scen.iterdir())
    for cid in CHECKS:
        if cid == "CDC010":
            continue
        assert cid.lower() in names, f"no scenario for {cid}"


def test_version_notes_are_rendered():
    text = render_checks_md()
    assert "## Version notes" in text
    for note in catalog.VERSION_NOTES:
        assert note in text


@pytest.mark.parametrize(
    ("settings", "rds", "expected"),
    [
        ({}, False, []),
        ({}, True, ["rds"]),
        ({"rds.extensions": "x"}, False, ["rds"]),
        ({"cloudsql.logical_decoding": "off"}, False, ["cloudsql"]),
        ({"azure.extensions": ""}, False, ["azure"]),
        (
            {"azure.extensions": "", "cloudsql.logical_decoding": "on"},
            True,
            ["rds", "cloudsql", "azure"],
        ),
    ],
)
def test_detect_managed(settings, rds, expected):
    assert detect_managed(settings, rds) == expected
