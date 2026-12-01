"""Managed-service checks: CDC011, CDC012, CDC013 (workstream WS3).

Empty in the foundation, except for the two hooks the rest of the tool calls:

- detect(ctx) runs once in build_context, after the settings are loaded, and returns the service
  name ("rds", "aurora", "cloudsql", ...) or None. Result: ctx.service.
- translate_fix(ctx, stmt) rewrites a fix_sql statement for the detected service, because some
  statements do not exist there (ALTER SYSTEM on RDS: the knob is a parameter group). The
  identity until WS3 fills it in; fixsql.render calls it for every statement.
"""

from __future__ import annotations

from ..model import Context, Finding


def detect(ctx: Context) -> str | None:
    return None


def translate_fix(ctx: Context, stmt: str) -> str:
    return stmt


def run(ctx: Context) -> list[Finding]:
    return []
