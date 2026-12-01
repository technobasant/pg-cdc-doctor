"""Regenerate docs/checks.md from the check catalogue.

uv run python scripts/gen_checks_doc.py          # write docs/checks.md
uv run python scripts/gen_checks_doc.py --check  # exit 1 if the file is out of date
"""

from __future__ import annotations

import sys
from pathlib import Path

from pg_cdc_doctor.checks.catalog import render_checks_md

TARGET = Path(__file__).resolve().parent.parent / "docs" / "checks.md"


def main(argv: list[str]) -> int:
    text = render_checks_md()
    if "--check" in argv:
        return 0 if TARGET.exists() and TARGET.read_text() == text else 1
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(text)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
