"""Runtime health checks: CDC014, CDC024-027, CDC029 (workstream WS2).

Empty in the foundation. A check here is a single SELECT or SHOW through ctx.db; nothing waits
unless ctx.opts.sample_seconds > 0."""

from __future__ import annotations

from ..model import Context, Finding


def run(ctx: Context) -> list[Finding]:
    return []
