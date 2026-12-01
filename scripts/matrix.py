"""Run every scenario against every PostgreSQL version and write the evidence.

    uv run python scripts/matrix.py                  # all versions in PG_VERSIONS
    uv run python scripts/matrix.py --versions 16    # one version, no files written unless --write
    uv run python scripts/matrix.py --only cdc030_no_pk_default,clean

Writes results/matrix.json and results/matrix.md (a scenario x version table). Needs Docker.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

import harness  # noqa: E402

CELL = {"pass": "PASS", "fail": "FAIL", "error": "ERROR", "n/a": "n/a"}


def counts_text(entry: dict) -> str:
    c = entry.get("counts")
    if not c:
        return ""
    return f"{c['fail']}/{c['warn']}/{c['info']}"


def render_markdown(data: dict, vers: list[str], scenarios: list[harness.Scenario]) -> str:
    lines = [
        "# Scenario matrix",
        "",
        f"Generated {data['generated']} by `scripts/matrix.py`. Each cell is the verdict "
        "against the scenario's `expect.json`, then the finding counts as fail/warn/info. "
        "`n/a` means the scenario does not apply to that PostgreSQL version (it needs a newer one, "
        "or it is about servers older than 17).",
        "",
        "Servers (plain `postgres:<major>` images):",
        "",
    ]
    for v in vers:
        lines.append(f"- {v}: {data['versions'][v]['pg_version']}")
    lines += ["", "| scenario | " + " | ".join(f"PG {v}" for v in vers) + " |"]
    lines.append("|---|" + "---|" * len(vers))
    totals = {v: [0, 0] for v in vers}
    for sc in scenarios:
        row = [f"`{sc.name}`"]
        for v in vers:
            e = data["versions"][v]["results"].get(sc.name, {"status": "error"})
            cell = CELL[e["status"]]
            if e["status"] in ("pass", "fail"):
                totals[v][1] += 1
                totals[v][0] += e["status"] == "pass"
                cell += f" {counts_text(e)}"
            row.append(cell)
        lines.append("| " + " | ".join(row) + " |")
    lines.append("| **passed** | " + " | ".join(f"**{a}/{b}**" for a, b in totals.values()) + " |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--versions", help="space or comma separated majors (default: PG_VERSIONS)")
    ap.add_argument("--only", help="comma separated scenario names")
    ap.add_argument("--write", action="store_true", help="write results even for a partial run")
    args = ap.parse_args(argv)

    vers = args.versions.replace(",", " ").split() if args.versions else harness.versions()
    scenarios = harness.load_scenarios()
    partial = bool(args.only) or args.versions is not None
    if args.only:
        wanted = set(args.only.split(","))
        scenarios = [s for s in scenarios if s.name in wanted]

    if not harness.docker_available():
        print("docker is not available", file=sys.stderr)
        return 2

    raw = harness.run_matrix(vers, scenarios, log=lambda m: print(m, flush=True))
    data = {"generated": date.today().isoformat(), "tool": "pg-cdc-doctor", "versions": {}}
    for v in vers:
        res = raw[v]
        data["versions"][v] = {
            "pg_version": res["pg_version"],
            "server_version": res["server_version"],
            "results": {
                name: {k: val for k, val in e.items() if k not in ("report", "consequences")}
                | ({"consequences": e["consequences"]} if e.get("consequences") else {})
                for name, e in res["results"].items()
            },
        }

    bad = 0
    for v in vers:
        for name, e in data["versions"][v]["results"].items():
            if e["status"] in ("fail", "error"):
                bad += 1
                print(f"PG{v} {name}: {e['status']}")
                for p in e["problems"]:
                    print(f"    {p}")
    summary = {
        v: {
            s: sum(1 for e in data["versions"][v]["results"].values() if e["status"] == s)
            for s in ("pass", "fail", "error", "n/a")
        }
        for v in vers
    }
    print(json.dumps(summary))

    if not partial or args.write:
        out = ROOT / "results"
        out.mkdir(exist_ok=True)
        (out / "matrix.json").write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")
        (out / "matrix.md").write_text(render_markdown(data, vers, scenarios))
        print(f"wrote {out / 'matrix.json'} and {out / 'matrix.md'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
