from __future__ import annotations

from ..model import Context, Finding
from .catalog import docs_url


def finding(
    ctx: Context,
    cid: str,
    severity: str,
    subject: str,
    title: str,
    detail: str = "",
    fix: str = "",
    area: str = "",
) -> Finding:
    from .catalog import CHECKS

    return Finding(
        id=cid,
        severity=severity,
        title=title,
        detail=detail,
        fix=fix,
        docs_url=docs_url(cid, ctx.major),
        subject=subject,
        area=area or CHECKS[cid]["area"],
    )
