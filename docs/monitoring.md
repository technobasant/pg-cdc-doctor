# Monitoring with --format prometheus

`pg-cdc-doctor check --format prometheus` prints the Prometheus text exposition format. Run it on a schedule, hand the output to the node_exporter textfile collector or to a Pushgateway, and alert on it. Each run is a point-in-time snapshot, not a stream: with a 5-minute schedule a slot that fills in 2 minutes may be seen only once. For continuous slot telemetry use a PostgreSQL exporter next to this; what this adds is the judgement (which findings exist, for which consumer) and the slot figures at the moment of each run.

## Metrics

| Metric | Labels | Meaning |
|---|---|---|
| `pgcdc_findings` | `severity` (`fail`, `warn`, `info`, `ok`) | Number of findings of each severity in this run. |
| `pgcdc_findings_ignored` | | Findings dropped by `--ignore`. |
| `pgcdc_check` | `id`, `severity`, `subject` | `1` for every fail, warn and info finding. Findings with severity `ok` are counted in `pgcdc_findings` but not listed, so the series count follows the problems, not the number of checks. |
| `pgcdc_slot_retained_bytes` | `slot` | WAL the slot keeps on the server. |
| `pgcdc_slot_xmin_age` | `slot` | Age of the slot's `xmin`, in transactions. |
| `pgcdc_slot_catalog_xmin_age` | `slot` | Age of the slot's `catalog_xmin`, in transactions. |
| `pgcdc_slot_spill_bytes` | `slot` | Bytes the slot's decoding has spilled to disk since the statistics were last reset. |
| `pgcdc_slot_inactive_seconds` | `slot` | Seconds the slot has been inactive. |
| `pgcdc_info` | `version`, `server_version` | Always `1`; carries the tool and server versions. |
| `pgcdc_run_timestamp_seconds` | | Unix time of the run. |

The `pgcdc_slot_*` series come from the runtime checks. A figure that the server version does not report, or that is `NULL` for a slot, is left out for that slot, and without runtime figures only the finding metrics are written. A failed run (exit code 2) prints no metrics at all, so a stale file is the signal: alert on the file's age (below).

`--ignore` applies before the metrics are written: an ignored finding has no `pgcdc_check` series.

## Cron and the textfile collector

node_exporter reads `*.prom` files from the directory named by `--collector.textfile.directory`. Write the file to a temporary name and rename it, so the collector never reads half a file. Exit code 1 only means findings exist; 2 means the check failed and the old file should stay.

```sh
#!/bin/sh
# /usr/local/bin/pgcdc-textfile.sh  (cron: */5 * * * *)
set -u
dir=/var/lib/node_exporter/textfile_collector
tmp=$(mktemp "$dir/pgcdc.prom.XXXXXX")
trap 'rm -f "$tmp"' EXIT
pg-cdc-doctor check --format prometheus --consumer debezium \
  --publication cdc_pub --slot cdc_slot > "$tmp"
code=$?
if [ "$code" -le 1 ]; then
  chmod 644 "$tmp"
  mv "$tmp" "$dir/pgcdc.prom"
else
  exit "$code"
fi
```

Connection settings come from the libpq environment (`PGHOST`, `PGUSER`, `PGPASSFILE` or `~/.pgpass`) of the cron user, so no password appears on the command line. Pin the version (`uvx pg-cdc-doctor@0.2.1 check ...`) if the cron host should not follow new releases.

Two files from two clusters in one textfile directory define the same series (`pgcdc_findings{severity="fail"}`) and node_exporter reports an error for the duplicates. Give each cluster its own host or node_exporter, or use the Pushgateway below, which keeps groups apart.

## Kubernetes CronJob with a Pushgateway

A CronJob has no node_exporter next to it, so it pushes. The Pushgateway keeps one group per `job` and `instance`, which also separates clusters. The connection comes from a Secret holding the libpq variables.

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: pg-cdc-doctor
spec:
  schedule: "*/10 * * * *"
  concurrencyPolicy: Forbid
  successfulJobsHistoryLimit: 1
  failedJobsHistoryLimit: 3
  jobTemplate:
    spec:
      backoffLimit: 0
      activeDeadlineSeconds: 120
      template:
        spec:
          restartPolicy: Never
          containers:
            - name: pg-cdc-doctor
              image: ghcr.io/astral-sh/uv:0.13.9-python3.13-bookworm-slim
              envFrom:
                - secretRef:
                    name: orders-db-libpq # PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE
              env:
                - name: PUSHGATEWAY
                  value: http://pushgateway.monitoring:9091
              command: ["/bin/sh", "-c"]
              args:
                - |
                  uvx pg-cdc-doctor@0.2.1 check --format prometheus \
                    --consumer debezium --publication cdc_pub --slot cdc_slot > /tmp/pgcdc.prom
                  code=$?
                  [ "$code" -le 1 ] || exit "$code"
                  uv run --no-project python - <<'PY'
                  import os, urllib.request
                  body = open("/tmp/pgcdc.prom", "rb").read()
                  url = os.environ["PUSHGATEWAY"] + "/metrics/job/pg_cdc_doctor/instance/orders-db"
                  urllib.request.urlopen(urllib.request.Request(url, data=body, method="PUT"), timeout=10)
                  PY
```

The pod's Job fails when the check cannot run or the push fails, and the Pushgateway then keeps the last pushed values, which is why the stale-run alert below matters more here than on a textfile host.

## Alert rules

Starting points, not measured limits: size them to your disk and your consumer's longest planned downtime. Retention is the figure that fills a disk; the `xmin` ages matter because a slot that holds back `xmin` or `catalog_xmin` may keep vacuum from removing dead rows and from freezing old transaction IDs.

```yaml
groups:
  - name: pg-cdc-doctor
    rules:
      - alert: CdcSlotRetainsTooMuchWal
        expr: pgcdc_slot_retained_bytes > 5 * 1024^3
        for: 15m
        labels: {severity: warning}
        annotations:
          summary: "Slot {{ $labels.slot }} keeps {{ $value | humanize1024 }}B of WAL"
      - alert: CdcSlotRetainsWalCritical
        expr: pgcdc_slot_retained_bytes > 50 * 1024^3
        for: 5m
        labels: {severity: critical}
        annotations:
          summary: "Slot {{ $labels.slot }} keeps {{ $value | humanize1024 }}B of WAL"
      - alert: CdcSlotXminAge
        expr: pgcdc_slot_xmin_age > 200e6 or pgcdc_slot_catalog_xmin_age > 200e6
        for: 30m
        labels: {severity: warning}
        annotations:
          summary: "Slot {{ $labels.slot }} holds back xmin or catalog_xmin by over 200 million transactions"
      - alert: CdcSlotInactive
        expr: pgcdc_slot_inactive_seconds > 3600
        labels: {severity: warning}
        annotations:
          summary: "Slot {{ $labels.slot }} has had no consumer for over an hour"
      - alert: CdcFindingFail
        expr: pgcdc_findings{severity="fail"} > 0
        for: 10m
        labels: {severity: warning}
        annotations:
          summary: "pg-cdc-doctor reports a fail finding; see the pgcdc_check series for which"
      - alert: CdcDoctorStale
        expr: time() - pgcdc_run_timestamp_seconds > 3 * 600
        labels: {severity: warning}
        annotations:
          summary: "pg-cdc-doctor has not completed a run for 30 minutes"
```

Set the staleness window to three times the schedule. With the textfile collector, `time() - node_textfile_mtime_seconds{file=~".*pgcdc.prom"}` says the same and also works when a bug stops the file from being written. The 200 million figure is the default of `autovacuum_freeze_max_age`; change it if you changed that setting. `pgcdc_check` carries the ID and subject, so an alert can link straight to `pg-cdc-doctor explain CDC0xx` for the meaning of a finding.
