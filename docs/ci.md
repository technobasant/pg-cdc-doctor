# Running pg-cdc-doctor in CI

`pg-cdc-doctor check` exits 0 when no finding is at or above `--fail-on` (default `fail`), 1 when one is, and 2 when the check could not run (bad arguments, connection failure, a query that hit the statement timeout). Every format uses the same exit codes, so any CI system can gate on them. The tool only reads: it opens the session read-only and runs `SELECT` and `SHOW`.

## GitHub Action

The repository root holds a composite action. It installs uv, runs `uvx pg-cdc-doctor@<version> check ... --format markdown` once, writes the Markdown report to the job summary and the JSON report to a file, and fails the step with the tool's exit code.

```yaml
name: cdc-readiness
on:
  pull_request:
  schedule:
    - cron: "17 6 * * 1-5"

permissions:
  contents: read

jobs:
  pg-cdc-doctor:
    runs-on: ubuntu-latest
    steps:
      - uses: technobasant/pg-cdc-doctor@<full commit SHA> # v0.2.0
        with:
          dsn: ${{ secrets.PG_CDC_DSN }}
          version: "0.2.0"
          args: --publication cdc_pub --slot cdc_slot --consumer debezium
          fail-on: fail
```

Pin the action to a full commit SHA, as for any third-party action, and pin `version` so a new release cannot change the result of a pull request. The action does not need `actions/checkout` unless you use `package: .`.

| Input | Default | Meaning |
|---|---|---|
| `dsn` | empty | Connection string. Pass it from a secret. Without it the job's libpq `PG*` environment variables are used. The action masks the whole string and its password on its own in the log, and does the same for a `--target-dsn` or `--standby-dsn` in `args`. |
| `args` | empty | Extra arguments for `check`, split like a shell would (quotes work, nothing is executed). Do not pass `--dsn`, `--format`, `--json-out` or `--fail-on`. |
| `version` | `latest` | pg-cdc-doctor version from PyPI. |
| `fail-on` | `fail` | `fail` fails the step on a fail finding; `warn` also fails it on a warn finding. |
| `package` | empty | A pip requirement, path or URL installed instead of the PyPI release (this repository's own CI uses `.`). Overrides `version`. |
| `uv-version` | `0.13.9` | uv version installed by `astral-sh/setup-uv`. |

| Output | Meaning |
|---|---|
| `exit-code` | `0`, `1` or `2`, as above. |
| `json-file` | Path of the JSON report; empty when the check could not run. |
| `markdown-file` | Path of the Markdown report, the same text the job summary shows. |

The step fails when `exit-code` is not 0. To read the outputs after a failure, give the step an `id` and `continue-on-error: true`, as `.github/workflows/ci.yml` does for the action's own test.

### What the runner must reach

The DSN has to be reachable from the runner. A GitHub-hosted runner has a public address, so a database on a private network needs a self-hosted runner in that network or a tunnel opened in an earlier step. Some checks judge the connecting role (CDC006, CDC007): use the role the consumer will use if you want those answers to be about the consumer.

### A comment on the pull request

The Markdown report is also what a pull request comment can show. GitHub limits a comment to 65,536 characters; a report with many tables may be longer, so comment a short pointer and keep the full report in the job summary if that matters. A pull request from a fork does not get the secret, so the check cannot run for it.

```yaml
      - id: doctor
        uses: technobasant/pg-cdc-doctor@<full commit SHA> # v0.2.0
        continue-on-error: true
        with:
          dsn: ${{ secrets.PG_CDC_DSN }}
          version: "0.2.0"
      - if: github.event_name == 'pull_request' && steps.doctor.outputs.markdown-file != ''
        env:
          GH_TOKEN: ${{ github.token }}
          REPORT: ${{ steps.doctor.outputs.markdown-file }}
          PR: ${{ github.event.pull_request.number }}
        run: gh pr comment "$PR" --body-file "$REPORT"
      - if: steps.doctor.outcome == 'failure'
        run: exit 1
```

The comment step needs `permissions: pull-requests: write` on the job.

## Any other CI

Install the tool, run it, keep the JSON as an artifact, and let the exit code decide. In GitLab CI:

```yaml
cdc-readiness:
  image: ghcr.io/astral-sh/uv:python3.13-bookworm-slim
  script:
    - uvx pg-cdc-doctor@0.2.0 check --dsn "$PG_CDC_DSN" --consumer debezium --format markdown --json-out report.json > report.md
  artifacts:
    when: always
    paths: [report.json, report.md]
```

`PG_CDC_DSN` is a masked, protected CI/CD variable. The same command works in Jenkins, Buildkite, CircleCI or a cron job: install with `pip install pg-cdc-doctor` (or run it with `uvx`) and call `check`. `--json-out FILE` writes the JSON report next to whatever `--format` prints, so one run gives both a readable report and a machine-readable one. It replaces an existing file; `--fix-sql` never does.

Exit code 2 means the check did not run: do not treat it as "no findings". Most CI systems fail the job on any non-zero exit, which is the safe default.

## Baselines with `--ignore`

A first run on an existing system usually reports findings that are known and accepted. `--ignore` drops them before the summary and the exit code, so the job passes on today's state and fails on anything new:

```sh
pg-cdc-doctor check --dsn "$PG_CDC_DSN" \
  --ignore CDC004 \
  --ignore CDC033:public.audit_log
```

- `CDC004` ignores every finding of that check; `CDC033:public.audit_log` ignores it for one subject only. The subject is matched exactly, as the report prints it, and may itself contain colons.
- An unknown ID is a usage error (exit 2), so a typo cannot silently baseline nothing.
- Nothing is hidden: the text report ends with "N finding(s) ignored by --ignore", the Markdown report says the same, JSON lists them under `ignored` with ID, subject and severity, and Prometheus exports `pgcdc_findings_ignored`.

An ignore is a decision. Keep the reason next to it (a comment in the workflow, or the commit message that added it), prefer `ID:SUBJECT` over a whole check, and remove it when the underlying finding is fixed. To adopt gradually, start with the default `--fail-on fail`, baseline the warnings you accept, then switch to `--fail-on warn`.
