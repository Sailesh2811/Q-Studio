# Runbooks

Phase 2.5 M7. One runbook per operations alert and per common incident. The alerts themselves are code:
`config/alerts.yaml` (id, severity, condition, threshold, for-duration,
runbook). `tests/unit/test_ops_alerts.py` checks that every alert names a runbook that exists here and that every
runbook names its alerts back.

**Honest limits.** There is one on-call person and no paging service: alerts reach a chat or incident channel
through one webhook. There is no error tracker (errors are in the JSON logs only). TLS is Railway's. External
checks (uptime, TLS, volume usage) are set up by the owner outside Studio and are not tested by anything in this
repository. None of these runbooks has been followed on Railway yet; each says where it was exercised.

## Index

| Runbook | Alerts it covers | Severity |
|---|---|---|
| [api-down.md](api-down.md) | `api-down` | critical |
| [error-spike.md](error-spike.md) | `api-error-spike` | critical |
| [api-latency.md](api-latency.md) | `api-read-latency` | warning |
| [scheduler-down.md](scheduler-down.md) | `health-alerts-present`, `scheduler-loop-stalled` | critical |
| [worker-stuck.md](worker-stuck.md) | `workers-absent`, `worker-lease-reaps`, `dead-letters` | critical / warning |
| [queue-backlog.md](queue-backlog.md) | `queue-backlog`, `queue-oldest-job` | warning / critical |
| [queue-full.md](queue-full.md) | `queue-near-full` (the queue cap; 429 `queue_full`) | warning |
| [spend-spike.md](spend-spike.md) | `qpu-spend-spike`, `compute-spend-spike` | critical / warning |
| [ledger-drift.md](ledger-drift.md) | `ledger-drift`, `ledger-check-stale` | critical / warning |
| [backup-stale.md](backup-stale.md) | `backup-stale` | critical |
| [backup-failed.md](backup-failed.md) | `backup-failed` | warning |
| [provider-outage.md](provider-outage.md) | `provider-breaker-open`, `hardware-provider-errors` | warning |
| [auth-anomaly.md](auth-anomaly.md) | `auth-failure-spike`, `rate-limit-spike` | warning / info |
| [disk-full.md](disk-full.md) | `database-size`, `volume-usage` | warning |
| [tls-certificate.md](tls-certificate.md) | `tls-certificate-expiry` | warning |
| [key-rotation.md](key-rotation.md) | `key-rotation-due` | warning |
| [bad-deploy.md](bad-deploy.md) | none (incident runbook) | — |
| [key-compromise.md](key-compromise.md) | none (incident runbook) | — |
| [disaster-recovery.md](disaster-recovery.md) | none (loss of the database, bucket, identity provider; compromise) | — |

Severity: **critical** act now; **warning** act today; **info** next working day.

## How alerts reach someone

- **Probe and metrics alerts** are evaluated by the scheduler's `ops-alerts` loop every `QSTUDIO_ALERT_EVAL_S`
  seconds (60). When an alert's condition has held for its `for_s`, the scheduler POSTs a JSON notification to
  `QSTUDIO_ALERT_WEBHOOK_URL` (state `firing`), and again when it clears (state `resolved`). The body carries `id`,
  `alert`, `severity`, `state`, `value`, `threshold`, `summary`, `runbook` and a one-line `text`. It is signed:
  `X-Qstudio-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<body>">` with `QSTUDIO_ALERT_WEBHOOK_SECRET`.
  Without the URL nothing is delivered (production logs a warning at start). Alarm email is not in this release
  for production.
- **Metrics alerts** need `QSTUDIO_METRICS_URL` (VictoriaMetrics); without it they report `no_data` and never fire.
- **External alerts** (`api-down`, `health-alerts-present`, `tls-certificate-expiry`, `volume-usage`) come from the
  owner's outside uptime service and Railway's usage alerts. The scheduler cannot report its own death: the
  uptime check on `/api/health` (`data_safety.alerts` must be `[]`) is the dead man's switch.
- Thresholds can be changed without a release: `QSTUDIO_ALERT_THRESHOLDS="queue-backlog=100,api-read-latency=400"`
  on the `scheduler` service.

## Where the commands run

- `qstudio …` commands need the production variables: run them in the **`scheduler` service's shell** (Railway
  dashboard → `scheduler` → *Shell*), or on an operator's machine with this checkout (`uv sync`) and the
  `scheduler` service's variables exported, with `QSTUDIO_DATABASE_URL` set to the database's `DATABASE_PUBLIC_URL`
  (a temporary TCP proxy, `BACKUP_RESTORE.md`).
- `railway …` is the Railway CLI, logged in and linked to the project (`railway link`). Flags differ between CLI
  versions; check `railway <command> --help` if one is refused.
- SQL: `psql "$PGURL"` with `PGURL` the `DATABASE_PUBLIC_URL`, or `railway connect Postgres`. Read-only unless the
  runbook says otherwise. Times in the tables are Unix seconds (`created`, `ts`, …).
- Follow one request: every API response carries `X-Request-Id`; JSON log lines carry `request_id` (and `run_id`
  once a run exists), on the `api` and on the worker that ran it:
  `railway logs --service api | grep <request id>`, then `railway logs --service worker-sim | grep <request id>`.

## On-call first steps (any alert)

1. Read the notification: alert id, value, threshold, runbook link.
2. Look from outside: `curl -s -o /dev/null -w '%{http_code}\n' https://<studio domain>/api/readyz` and
   `curl -s https://<studio domain>/api/health | python -m json.tool` (`data_safety.alerts`).
3. Run `qstudio alerts check` in the `scheduler` shell: every alert's current state in one table (exit 1 when one
   is breaching).
4. Open the runbook, start a timeline (UTC), follow it. If data may be getting worse, go to
   [disaster-recovery.md](disaster-recovery.md) "the first ten minutes".
5. Afterwards: a short report, and update the runbook (its "Last exercised" line too).
