"""Native logical replication checks: CDC070-075, CDC078, CDC079 (workstream WS5).

Empty in the foundation. These look at the subscriber (--target-dsn, ctx.target) and at the
subscriptions that read from the publisher."""

from __future__ import annotations

from ..model import Context, Finding


def run(ctx: Context) -> list[Finding]:
    return []
