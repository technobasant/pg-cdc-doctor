"""CDC001 builds on checks/service.detect: the fix names the detected (or --service) knob and the
fix SQL's ALTER SYSTEM is translated for that service."""

from __future__ import annotations

from fakes import FakeDb

from pg_cdc_doctor import fixsql
from pg_cdc_doctor.checks import server
from pg_cdc_doctor.model import Context, Options


def ctx_for(service=None, markers=(), forced=False, version=170000):
    ctx = Context(FakeDb([]), version, "17.0", Options(), {"wal_level": "replica"})
    ctx.service = service
    ctx.facts["service_markers"] = {m: [] for m in markers}
    if forced:
        ctx.facts["service_forced"] = True
    return ctx


def test_no_service_lists_the_usual_knobs():
    f = server.wal_level_finding(ctx_for())
    assert f.severity == "fail"
    assert "none was detected here" in f.fix
    assert f.fix_sql == ("ALTER SYSTEM SET wal_level = 'logical';",)
    assert f.fix_kind == "restart"


def test_detected_rds_names_the_parameter_group():
    f = server.wal_level_finding(ctx_for("rds", ["rds"]))
    assert "Amazon RDS for PostgreSQL: set rds.logical_replication = 1" in f.fix
    assert "best-effort" in f.fix
    assert "none was detected" not in f.fix


def test_other_matched_services_follow_the_detected_one():
    f = server.wal_level_finding(ctx_for("rds", ["rds", "cloudsql", "azure"]))
    rds = f.fix.index("rds.logical_replication")
    assert rds < f.fix.index("cloudsql.logical_decoding")
    assert "Azure Database for PostgreSQL" in f.fix


def test_forced_service_is_not_called_best_effort():
    f = server.wal_level_finding(ctx_for("crunchy", forced=True))
    assert "Crunchy Bridge:" in f.fix
    assert "best-effort" not in f.fix


def test_fix_sql_is_translated_for_the_service():
    ctx = ctx_for("cloudsql", ["cloudsql"])
    script = fixsql.render([server.wal_level_finding(ctx)], ctx)
    assert "cloudsql.logical_decoding = on" in script
    assert "\nALTER SYSTEM SET wal_level" not in script


def test_fix_sql_is_plain_without_a_service():
    ctx = ctx_for()
    script = fixsql.render([server.wal_level_finding(ctx)], ctx)
    assert "ALTER SYSTEM SET wal_level = 'logical';" in script
