"""Managed-service checks (WS3): detection, fix translation, CDC011, CDC012, CDC013."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fakes import FakeDb

from pg_cdc_doctor.checks import service
from pg_cdc_doctor.connect import check_sql
from pg_cdc_doctor.model import Context, Options


def make_ctx(
    rows=(),
    settings=None,
    version=170000,
    svc=None,
    in_recovery=False,
    host=None,
    port=None,
):
    db = FakeDb([("UNION ALL", list(rows))])
    if host is not None:
        db.conn = SimpleNamespace(info=SimpleNamespace(host=host, port=port))
    ctx = Context(db, version, f"{version // 10000}.{version % 10000}", Options(), settings or {})
    ctx.service = svc
    ctx.in_recovery = in_recovery
    return ctx


def row(kind, name):
    return {"kind": kind, "name": name}


def ids(findings):
    return {(f.id, f.subject) for f in findings}


# --- the markers ------------------------------------------------------------------------------


def test_every_marker_has_a_public_source_and_none_is_marked_live_verified():
    seen = set()
    for m in service.MARKERS:
        assert m.source.startswith("https://"), m
        assert m.service in service.LABELS, m
        assert m.kind in {"setting", "role", "function", "extension"}, m
        assert m.verified_live is False, m
        assert (m.kind, m.name) not in seen
        seen.add((m.kind, m.name))


def test_the_detection_query_passes_the_read_only_guard():
    check_sql(service._DETECT_SQL)


def test_the_detection_query_sends_only_the_documented_names():
    seen = []

    def rows(params):
        seen.append(params)
        return []

    ctx = make_ctx()
    ctx.db.handlers = [("UNION ALL", rows)]
    service.detect(ctx)
    ((settings, roles, functions, extensions),) = seen
    documented = {(m.kind, m.name) for m in service.MARKERS}
    sent = (
        {("setting", n) for n in settings}
        | {("role", n) for n in roles}
        | {("function", n) for n in functions}
        | {("extension", n) for n in extensions}
    )
    assert sent == documented


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([], None),
        ([row("setting", "rds.extensions")], "rds"),
        ([row("role", "rds_superuser")], "rds"),
        ([row("function", "aurora_version"), row("role", "rds_superuser")], "aurora"),
        ([row("setting", "cloudsql.logical_decoding")], "cloudsql"),
        ([row("setting", "alloydb.logical_decoding")], "alloydb"),
        ([row("setting", "azure.extensions")], "azure"),
        ([row("role", "azure_pg_admin")], "azure"),
        ([row("role", "supabase_admin")], "supabase"),
        ([row("role", "neon_superuser")], "neon"),
        ([row("extension", "aiven_extras")], "aiven"),
        # several services: the first of PRIORITY wins
        (
            [row("setting", "azure.extensions"), row("setting", "cloudsql.logical_decoding")],
            "cloudsql",
        ),
    ],
)
def test_detect(rows, expected):
    assert service.detect(make_ctx(rows)) == expected


def test_detect_passes_the_marker_names_as_four_lists_and_records_the_matches():
    ctx = make_ctx([row("function", "aurora_version"), row("setting", "rds.extensions")])
    assert service.detect(ctx) == "aurora"
    hits = ctx.facts["service_markers"]
    assert set(hits) == {"aurora"}  # the RDS markers are folded into Aurora
    assert {m.name for m in hits["aurora"]} == {"aurora_version", "rds.extensions"}


def test_detect_without_a_match_records_an_empty_dict():
    ctx = make_ctx([])
    assert service.detect(ctx) is None
    assert ctx.facts["service_markers"] == {}


# --- translate_fix ----------------------------------------------------------------------------


def test_translate_fix_is_the_identity_without_a_service():
    stmt = "ALTER SYSTEM SET wal_level = 'logical';"
    assert service.translate_fix(make_ctx(), stmt) == stmt


@pytest.mark.parametrize(
    ("svc", "stmt", "contains"),
    [
        (
            "rds",
            "ALTER SYSTEM SET wal_level = 'logical';",
            ["rds.logical_replication = 1", "reboot"],
        ),
        ("aurora", "ALTER SYSTEM SET wal_level = 'logical';", ["DB cluster parameter group"]),
        (
            "rds",
            "ALTER SYSTEM SET max_wal_senders = 20;",
            ["set max_wal_senders to 20", "DB parameter"],
        ),
        ("cloudsql", "ALTER SYSTEM SET wal_level = 'logical';", ["cloudsql.logical_decoding = on"]),
        ("alloydb", "ALTER SYSTEM SET wal_level = 'logical';", ["alloydb.logical_decoding = on"]),
        (
            "azure",
            "ALTER SYSTEM SET wal_level = 'logical';",
            ["server parameter wal_level", "restart"],
        ),
        (
            "supabase",
            "ALTER SYSTEM SET max_replication_slots = 20;",
            ["supabase postgres-config update --config max_replication_slots=20"],
        ),
        ("neon", "ALTER SYSTEM SET wal_level = 'logical';", ["Neon console or API"]),
        ("aiven", "ALTER SYSTEM SET max_slot_wal_keep_size = '10GB';", ["names no setting"]),
        ("rds", "ALTER SYSTEM RESET max_wal_senders;", ["reset max_wal_senders in the custom"]),
        ("rds", "ALTER SYSTEM RESET ALL;", ["reset the parameters you changed"]),
    ],
)
def test_translate_fix_names_the_services_knob_in_a_comment(svc, stmt, contains):
    out = service.translate_fix(make_ctx(svc=svc), stmt)
    assert out.startswith("-- ")
    assert "\n" not in out
    assert stmt in out  # the original statement stays visible
    for text in contains:
        assert text in out


@pytest.mark.parametrize(
    "stmt",
    [
        "ALTER ROLE app WITH REPLICATION;",
        "SELECT pg_reload_conf();",
        "CREATE PUBLICATION p FOR ALL TABLES;",
    ],
)
def test_translate_fix_leaves_other_statements_alone(stmt):
    assert service.translate_fix(make_ctx(svc="rds"), stmt) == stmt


# --- CDC011 -----------------------------------------------------------------------------------


def test_cdc011_names_the_service_and_the_marker_with_its_source():
    ctx = make_ctx([row("setting", "rds.extensions")])
    ctx.service = service.detect(ctx)
    (f,) = [x for x in service.run(ctx) if x.id == "CDC011"]
    assert (f.id, f.severity, f.subject) == ("CDC011", "info", "rds")
    assert "Amazon RDS for PostgreSQL" in f.title
    assert "setting rds.extensions" in f.detail
    assert "not been checked on a live" in f.detail
    assert f.docs_url == service.RDS_EXTENSIONS


def test_cdc011_mentions_the_other_services_that_matched():
    ctx = make_ctx(
        [row("setting", "azure.extensions"), row("setting", "cloudsql.logical_decoding")]
    )
    ctx.service = service.detect(ctx)
    f = service.run(ctx)[0]
    assert "Azure Database for PostgreSQL were found too" in f.detail


def test_nothing_is_reported_for_a_plain_server():
    ctx = make_ctx([], host="db.example.com", port=5432)
    ctx.service = service.detect(ctx)
    assert service.run(ctx) == []


# --- CDC012 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("svc", ["rds", "aurora", "cloudsql", "azure", "supabase"])
def test_cdc012_unread_slot_risk_needs_an_unlimited_keep_size(svc):
    unlimited = service.run(make_ctx(svc=svc, settings={"max_slot_wal_keep_size": "-1"}))
    assert ("CDC012", "unread_slot_fills_storage") in ids(unlimited)
    limited = service.run(make_ctx(svc=svc, settings={"max_slot_wal_keep_size": "5120"}))
    assert ("CDC012", "unread_slot_fills_storage") not in ids(limited)


def test_cdc012_findings_carry_the_vendor_url_and_the_wording_is_sourced():
    got = [f for f in service.run(make_ctx(svc="rds", settings={})) if f.id == "CDC012"]
    (f,) = got
    assert f.severity == "warn"
    assert f.docs_url == service.RDS_LOGICAL
    assert f"Source: {service.RDS_LOGICAL}" in f.detail
    assert "may" in f.title


def test_every_risk_has_a_public_source_and_a_known_service():
    for r in service.RISKS:
        assert r.source.startswith("https://"), r
        assert r.service in service.LABELS, r


@pytest.mark.parametrize(
    ("version", "settings", "present"),
    [
        (160000, {"max_slot_wal_keep_size": "1"}, True),
        (
            160000,
            {"max_slot_wal_keep_size": "1", "shared_preload_libraries": "pg_failover_slots"},
            False,
        ),
        (170000, {"max_slot_wal_keep_size": "1"}, True),
        (170000, {"max_slot_wal_keep_size": "1", "sync_replication_slots": "on"}, False),
    ],
)
def test_cdc012_azure_failover_slots_depends_on_version_and_settings(version, settings, present):
    got = ids(service.run(make_ctx(svc="azure", version=version, settings=settings)))
    assert (("CDC012", "failover_slots") in got) is present


@pytest.mark.parametrize(
    ("svc", "version", "in_recovery", "key", "present"),
    [
        ("aurora", 160000, True, "reader_decoding", True),
        ("aurora", 150000, True, "reader_decoding", False),
        ("aurora", 160000, False, "reader_decoding", False),
        ("cloudsql", 150000, True, "replica_publisher", True),
        ("cloudsql", 160000, True, "replica_publisher", False),
        ("cloudsql", 150000, False, "replica_publisher", False),
    ],
)
def test_cdc012_replica_risks_need_a_standby_and_the_right_version(
    svc, version, in_recovery, key, present
):
    ctx = make_ctx(
        svc=svc, version=version, in_recovery=in_recovery, settings={"max_slot_wal_keep_size": "1"}
    )
    assert (("CDC012", key) in ids(service.run(ctx))) is present


@pytest.mark.parametrize(
    ("svc", "key"), [("neon", "inactive_slot_dropped"), ("aiven", "slots_lost_on_upgrade")]
)
def test_cdc012_documented_service_behaviour_is_always_reported(svc, key):
    assert ("CDC012", key) in ids(service.run(make_ctx(svc=svc)))


def test_no_cdc011_or_cdc012_without_a_detected_service():
    got = service.run(
        make_ctx(settings={"max_slot_wal_keep_size": "-1"}, host="db.example.com", port=5432)
    )
    assert got == []


# --- CDC013 -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "port", "source"),
    [
        ("ep-cool-darkness-123456-pooler.us-east-2.aws.neon.tech", 5432, service.NEON_LOGICAL),
        ("aws-0-us-east-1.pooler.supabase.com", 6543, service.SUPABASE_ROLES),
        ("localhost", 6432, service.PGBOUNCER_CONFIG),
        ("db1.example.com,ep-x-pooler.neon.tech", 5432, service.NEON_LOGICAL),
    ],
)
def test_cdc013_flags_a_pooler_looking_dsn(host, port, source):
    (f,) = service.run(make_ctx(host=host, port=port))
    assert (f.id, f.severity, f.subject) == ("CDC013", "warn", "dsn")
    assert f.docs_url == source
    assert host in f.title
    assert "direct connection string" in f.fix


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("db.example.com", 5432),
        ("ep-cool-darkness-123456.us-east-2.aws.neon.tech", 5432),
        ("db.abcdefgh.supabase.co", 5432),
        ("127.0.0.1", 54321),
        ("", None),
    ],
)
def test_cdc013_stays_quiet_on_a_direct_host(host, port):
    assert service.run(make_ctx(host=host, port=port)) == []


def test_cdc013_copes_with_a_connection_without_host_info():
    assert service.run(make_ctx()) == []
