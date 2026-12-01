"""Consumer-profile checks: CDC016, CDC017, CDC036, CDC037, CDC039, CDC046, CDC047 (WS1).

Empty in the foundation. Reads the rules in ctx.profile (see profiles.py); the generic profile
states none, so these checks stay silent unless --consumer names a profile with rules."""

from __future__ import annotations

from ..model import Context, Finding


def run(ctx: Context) -> list[Finding]:
    return []
