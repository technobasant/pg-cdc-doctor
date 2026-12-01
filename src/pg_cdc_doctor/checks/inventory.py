"""Table inventory checks: CDC038, CDC077 (workstream WS3).

Empty in the foundation. Runs after tables.py, so ctx.scope_tables is known."""

from __future__ import annotations

from ..model import Context, Finding


def run(ctx: Context) -> list[Finding]:
    return []
