# Scheduler down or a loop stalled

Alerts: `health-alerts-present`, `scheduler-loop-stalled`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: the `all` process killed with SIGKILL (the leader lock left to expire), then the API alone (`start api`) on the same database. Seen: `/health` `data_safety.scheduler` `leader: expired`, `alert: scheduler_down` 62 s after the lock expired (`data_safety.alerts: ["scheduler_down"]`, what the external keyword check alerts on); the `leader:scheduler` SQL showed the dead holder. Fix: start the scheduler again (`start all` here; `railway redeploy` on Railway); verify: `/readyz` 200, `data_safety.alerts: []`, `qstudio alerts check` without `breaching`. `scheduler-loop-stalled` (one loop stalled inside a live process) is covered by unit tests only (needs staging).

## Symptoms

- `health-alerts-present` (outside check): `GET /api/health` has a non-empty `data_safety.alerts`. Possible
  values: `scheduler_down` (the leader lock `leader:scheduler` expired more than 60 s ago, or the `ops-alerts` loop
  has not evaluated for 5 minutes), `backup_stale`, `ledger_drift`, `ledger_check_stale`, `alerts_not_delivered`.
  For `backup_stale` and the ledger ones go to [backup-stale.md](backup-stale.md) or [ledger-drift.md](ledger-drift.md).
  `alerts_not_delivered` (critical; `data_safety.alert_delivery`): `QSTUDIO_ALLOW_NO_ALERTS=yes` is set somewhere,
  or the scheduler recorded no `QSTUDIO_ALERT_WEBHOOK_URL` (or `QSTUDIO_ALERTS=off`): every other alert reaches
  nobody. Fix: set the webhook on the scheduler, remove the override from every service, redeploy, `qstudio alerts
  test` (docs/release/OWNER_ACTIONS.md §5).
- `scheduler-loop-stalled` (from the scheduler itself): one loop has not finished a pass for 2 x its interval + 60 s;
  the leader's `/readyz` answers 503 and names it.
- What stops while the scheduler is down: Batteries recharge, retention and Trash sweeps, **backups**, the ledger
  check, the queue reaper (jobs of dead workers wait), the hardware reaper, account policy, and these alerts (only
  the outside checks still work). The API keeps serving; workers keep running queued jobs.

## Checks

```bash
curl -s https://<studio domain>/api/health | python -m json.tool     # data_safety.scheduler, data_safety.alerts
railway status
railway logs --service scheduler | tail -n 200
```

In the `scheduler` shell:

```bash
curl -s localhost:$PORT/healthz        # "leader": true on the leader
curl -s localhost:$PORT/readyz         # 503 names the stale loop ("loops")
qstudio alerts check --only scheduler-loop-stalled
```

Who holds the lock, and until when (`expires` is Unix seconds):

```sql
SELECT value FROM meta WHERE key = 'leader:scheduler';
SELECT extract(epoch FROM now()) AS now;
```

Logs to look for: exit status 75 (a leader that found its lock taken restarts as standby: normal once),
`a background loop failed to start`, a traceback in one loop (`backup scheduler pass failed`, `queue reaper
failed`, `ledger reconciliation failed`), the settings refusal at start (exit 2; production refuses the scheduler
without `QSTUDIO_BACKUP_*`, and without `QSTUDIO_ALERT_WEBHOOK_URL` unless `QSTUDIO_ALLOW_NO_ALERTS=yes`).

## Fix

- **Process down or crash looping:** fix what the start log names, then `railway redeploy --service scheduler`.
- **One loop stalled, process up:** a pass that never ends (a hung database or bucket call). Redeploy the scheduler
  (`railway redeploy --service scheduler`): SIGTERM drains, releases the lock, the new process takes it at once.
- **Lock held by a dead process:** it expires by itself within 30 s; nothing to delete. Only if the value is
  unreadable and nothing takes over after a minute: `DELETE FROM meta WHERE key = 'leader:scheduler';` and redeploy.
- **Two replicas:** fine (one is standby, `"leader": false`); not a fix for a stall.
- After a long outage: run what was missed by hand in the `scheduler` shell:
  `qstudio backup run` (if `backup_stale`), `qstudio ledger check`, `qstudio retention run --dry-run` then
  `qstudio retention run`.

## Verify

`/readyz` on the scheduler 200 with `"leader": true`; `/api/health` `data_safety.alerts` is `[]`;
`qstudio alerts check` shows no `breaching` row; `qstudio queue status` shows dead workers' jobs gone (the reaper
ran).

## Escalate

The owner when the scheduler has been down longer than the backup interval (6 h: the RPO is at risk), or when a
loop stalls again after a redeploy (a code fault: open a bug with the loop name and the log lines).
