"""The catalogue, the generated docs, and the finding IDs the code can emit."""

from __future__ import annotations

import re
import types
from pathlib import Path

import pytest

from pg_cdc_doctor import model
from pg_cdc_doctor.checks import (
    catalog,
    catalog_connect,
    catalog_native,
    catalog_profiles,
    catalog_runtime,
    catalog_service,
)
from pg_cdc_doctor.checks.catalog import CHECKS, docs_url, render_checks_md
from pg_cdc_doctor.checks.server import detect_managed

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("area", "severity", "name", "what", "why", "fix", "versions")
AREAS = {key for key, _ in model.AREAS}

# The checks of the 0.1 release (the README table lists exactly these).
RELEASED_0_1 = (
    [f"CDC00{i}" for i in range(1, 10)]
    + ["CDC010"]
    + [f"CDC02{i}" for i in range(0, 4)]
    + [f"CDC03{i}" for i in range(0, 6)]
    + [f"CDC04{i}" for i in range(0, 6)]
    + [f"CDC05{i}" for i in (0, 1, 2, 3, 5, 6, 7, 8, 9)]
    + [f"CDC06{i}" for i in range(0, 7)]
)

# The checks added in 0.2 by area: the allocation table of DESIGN-0.2.md, one module each.
NEW_BY_MODULE = {
    catalog_profiles: ["CDC016", "CDC017", "CDC036", "CDC037", "CDC039", "CDC046", "CDC047"],
    catalog_runtime: ["CDC014", "CDC024", "CDC025", "CDC026", "CDC027", "CDC029"],
    catalog_service: ["CDC011", "CDC012", "CDC013", "CDC038", "CDC077"],
    catalog_connect: ["CDC067", "CDC068", "CDC069", "CDC080", "CDC081", "CDC082", "CDC083"],
    catalog_native: [f"CDC07{i}" for i in (0, 1, 2, 3, 4, 5, 8, 9)],
}
NEW_IDS = sorted(cid for ids in NEW_BY_MODULE.values() for cid in ids)


def ids_in_code() -> set[str]:
    """Quoted check IDs in the source, leaving out the catalogue files themselves."""
    src = (ROOT / "src" / "pg_cdc_doctor").rglob("*.py")
    return {
        m
        for p in src
        if not p.name.startswith("catalog")
        for m in re.findall(r'"(CDC\d{3})"', p.read_text())
    }


def test_ids_are_the_specified_ones():
    assert sorted(CHECKS) == sorted(RELEASED_0_1 + NEW_IDS)


def test_the_ids_are_sorted_and_the_new_ones_come_from_their_modules():
    assert list(CHECKS) == sorted(CHECKS)
    for module, ids in NEW_BY_MODULE.items():
        assert sorted(module.CHECKS) == ids, module.__name__


def test_no_id_is_defined_in_two_catalogue_modules():
    seen: dict[str, str] = {}
    for module in NEW_BY_MODULE:
        for cid in module.CHECKS:
            assert cid not in seen, f"{cid} is in {seen[cid]} and {module.__name__}"
            seen[cid] = module.__name__


def test_merging_refuses_a_duplicate_id():
    with pytest.raises(RuntimeError, match="CDC016 is defined twice"):
        catalog.merge_catalogs(CHECKS)  # CHECKS already holds every sub-catalogue entry
    base = {"CDC001": CHECKS["CDC001"]}
    clash = types.SimpleNamespace(CHECKS={"CDC001": CHECKS["CDC001"]}, __name__="clash")
    with pytest.raises(RuntimeError, match="CDC001 is defined twice \\(again in clash\\)"):
        catalog.merge_catalogs(base, (clash,))


def test_merging_sorts_the_ids():
    a = types.SimpleNamespace(CHECKS={"CDC090": {}, "CDC002": {}}, __name__="a")
    b = types.SimpleNamespace(CHECKS={"CDC050": {}}, __name__="b")
    assert list(catalog.merge_catalogs({"CDC070": {}}, (a, b))) == [
        "CDC002",
        "CDC050",
        "CDC070",
        "CDC090",
    ]


@pytest.mark.parametrize("cid", sorted(CHECKS))
def test_every_check_is_fully_documented(cid):
    entry = CHECKS[cid]
    for key in REQUIRED:
        assert entry.get(key), f"{cid} is missing {key}"
    assert entry["area"] in AREAS
    if cid in ids_in_code():  # a placeholder entry may still have no documentation page
        assert entry.get("page") or entry.get("debezium"), f"{cid} links to no documentation"
    page = entry.get("page", "")
    if page:
        assert page.startswith("https://") or page.endswith(".html") or ".html#" in page
    if entry["area"] == "debezium":
        assert entry.get("debezium"), f"{cid} has no Debezium documentation anchor"
        assert entry["debezium"].startswith("postgresql-")


@pytest.mark.parametrize("cid", NEW_IDS)
def test_new_entries_have_the_full_shape_and_the_versions_of_the_design(cid):
    entry = CHECKS[cid]
    assert {"area", "severity", "name", "what", "why", "fix", "versions"} <= set(entry)
    expected = {"CDC014": "18-19", "CDC078": "17-19", "CDC026": "14-19"}
    if entry["area"] == "debezium":
        assert entry["versions"] == "Debezium 3.7; PostgreSQL 13-19"
    else:
        assert entry["versions"] == expected.get(cid, "13-19")


def test_every_area_has_a_check_and_the_report_uses_the_same_areas():
    from pg_cdc_doctor import report

    assert {c["area"] for c in CHECKS.values()} == AREAS
    assert report.AREAS is model.AREAS


def test_docs_url_copes_with_an_empty_page_and_with_a_full_url(monkeypatch):
    monkeypatch.setitem(CHECKS["CDC011"], "page", "")  # WS3 gave CDC011 a page; test the empty case
    assert docs_url("CDC011", 17) == ""
    assert docs_url("CDC011") == ""
    assert docs_url("CDC080", 17) == CHECKS["CDC080"]["page"]
    assert docs_url("CDC080", 17).startswith("https://")
    assert docs_url("CDC080", 17) == docs_url("CDC080", 18) == docs_url("CDC080")


def test_docs_url_without_a_major_points_at_the_current_docs():
    assert docs_url("CDC001").startswith("https://www.postgresql.org/docs/current/")
    assert docs_url("CDC045").endswith("logical-replication-gencols.html")  # the 18 page
    assert docs_url("CDC067").startswith("https://debezium.io/")


def test_checks_md_lists_the_new_entries_and_every_area():
    text = render_checks_md()
    for cid in NEW_IDS:
        assert f"### {cid}: {CHECKS[cid]['name']}" in text
    for _, heading in model.AREAS:
        assert f"## {heading}\n" in text
    assert "- **Documentation:** <https://kafka.apache.org/documentation/#connect_rest>" in text
    assert "<https://www.postgresql.org/docs/current/>" not in text  # an empty page prints no link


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


def readme_rows() -> list[str]:
    readme = (ROOT / "README.md").read_text()
    return re.findall(r"^\| (CDC\d{3}) \|", readme, re.MULTILINE)


def test_readme_lists_every_released_check_once():
    # The README is rewritten when 0.2 is released; until then it describes the 0.1 checks.
    readme = (ROOT / "README.md").read_text()
    assert sorted(readme_rows()) == sorted(RELEASED_0_1), "the README table and 0.1 differ"
    assert f"{len(RELEASED_0_1)} checks" in readme


@pytest.mark.xfail(reason="the README table is rewritten at the 0.2 release", strict=False)
def test_readme_lists_every_check_at_release():
    assert sorted(readme_rows()) == sorted(CHECKS)


def test_every_id_used_in_code_is_in_the_catalogue():
    used = ids_in_code()
    assert used, "no check IDs found in the code"
    assert used <= set(CHECKS), sorted(used - set(CHECKS))
    # every 0.1 check is still emitted; the 0.2 IDs appear as their workstreams implement them
    assert set(RELEASED_0_1) <= used, sorted(set(RELEASED_0_1) - used)


@pytest.mark.xfail(reason="the 0.2 checks are implemented by their workstreams", strict=False)
def test_every_catalogue_id_is_emitted():
    assert set(CHECKS) <= ids_in_code(), sorted(set(CHECKS) - ids_in_code())


def test_every_check_has_a_scenario_except_cdc010():
    scen = Path(__file__).parent / "scenarios"
    names = " ".join(p.name for p in scen.iterdir())
    emitted = ids_in_code()
    for cid in CHECKS:
        if cid == "CDC010" or cid not in emitted:  # a placeholder has no scenario yet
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
