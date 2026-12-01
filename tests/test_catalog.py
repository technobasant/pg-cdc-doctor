"""The catalogue, the generated docs, and the finding IDs the code can emit."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pg_cdc_doctor.checks import catalog
from pg_cdc_doctor.checks.catalog import CHECKS, docs_url, render_checks_md
from pg_cdc_doctor.checks.server import detect_managed

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("area", "severity", "name", "what", "why", "fix", "versions", "page")


def test_ids_are_the_specified_ones():
    expected = (
        [f"CDC00{i}" for i in range(1, 10)]
        + ["CDC010"]
        + [f"CDC02{i}" for i in range(0, 4)]
        + [f"CDC03{i}" for i in range(0, 6)]
        + [f"CDC04{i}" for i in range(0, 6)]
    )
    assert sorted(CHECKS) == sorted(expected)


@pytest.mark.parametrize("cid", sorted(CHECKS))
def test_every_check_is_fully_documented(cid):
    entry = CHECKS[cid]
    for key in REQUIRED:
        assert entry.get(key), f"{cid} is missing {key}"
    assert entry["area"] in {"server", "role", "slots", "tables", "publication"}
    assert entry["page"].endswith(".html") or ".html#" in entry["page"]


def test_docs_url_uses_the_servers_major():
    assert docs_url("CDC001", 16).startswith("https://www.postgresql.org/docs/16/")
    assert docs_url("CDC045", 18).endswith("logical-replication-gencols.html")
    assert docs_url("CDC045", 17).endswith("ddl-generated-columns.html")


def test_checks_md_is_up_to_date():
    path = ROOT / "docs" / "checks.md"
    assert path.exists(), "run: uv run python scripts/gen_checks_doc.py"
    assert path.read_text() == render_checks_md(), (
        "docs/checks.md is out of date: run uv run python scripts/gen_checks_doc.py"
    )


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
