"""Kafka Connect checks: CDC080-083 (workstream WS4).

Empty in the foundation. Runs only when --connect-url is given (ctx.opts.connect_url). Named
kconnect, not connect, so it does not shadow the top-level connect module."""

from __future__ import annotations

from ..model import Context, Finding


def run(ctx: Context) -> list[Finding]:
    return []
