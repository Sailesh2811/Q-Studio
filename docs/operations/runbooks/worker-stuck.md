# Worker stuck, missing or crashing

Alerts: `workers-absent`, `worker-lease-reaps`, `dead-letters`
Last exercised: not exercised (needs staging): needs Redis and separate workers (none on this laptop: no Docker). The probes (`workers-absent`, `dead-letters`), the reaper and dead-lettering are unit-tested with the in-memory Redis stand-in (`tests/unit/test_ops_alerts.py`, `test_run_queue_reliability.py`).

## Symptoms

- `workers-absent`: no live worker takes the sim queue: no simulator worker has a fresh heartbeat
  (`qstudio:worker:<id>` expired), so no `worker-sim` replica is alive. It fires whether or not runs are queued.
- `worker-lease-reaps`: the queue reaper took back more than 3 jobs from dead workers in 15 minutes
  (`qstudio.queue.reaped`): workers are dying mid-run (out of memory, crash, forced restarts).
- `dead-letters`: a job was delivered `QSTUDIO_QUEUE_MAX_ATTEMPTS` times (3) and went to `qstudio:queue:dead`; its
  run failed ("delivered 3 attempt(s), the most allowed"). Usually one run that kills its worker every time.
- Users: runs stay "Queued", or fail with "Worker stopped: …".

## Checks

```bash
qstudio queue status          # depth and oldest job per queue, live workers (kinds, run in hand, beat age), dead letters
qstudio queue dead --limit 20 # run id, kind, attempt, reason, when
railway status
railway logs --service worker-sim | tail -n 200
```

- Out of memory: Railway shows the replica restarted / OOM-killed; the run that was in hand is in the
  worker's last `worker: run <id> (attempt n)` line.
- The run behind a dead letter:

  ```sql
  SELECT id, org_id, user_id, status, error, created, started, finished FROM runs WHERE id = '<run id>';
  ```

- Hardware: a `worker-qpu` that died mid-run fails the run (never resubmitted) and the hardware reaper settles its
  provider jobs: `SELECT key, status, provider_job_id, seconds, error FROM hardware_jobs WHERE run_id = '<run id>';`

## Fix

- **No worker alive:** `railway redeploy --service worker-sim` (or `worker-qpu`); check its start log for the
  settings refusal (exit 2) or schema refusal (exit 3). Jobs left on a dead worker's processing list are requeued
  by the reaper (scheduler every 15 s, and every worker at start).
- **Repeated reaps from out of memory:** raise the worker's memory limit in Railway; find the run size causing it
  (qubits, grid size in the run's `config`) and lower the plan's simulation caps (`config/plans.yaml`) if needed.
- **Dead letter:** the run is already failed and its concurrency slot freed. Tell the user the run cannot be
  executed as is (attach the reason); nothing is requeued automatically, by design. If the cause was a platform
  fault now fixed, the user re-runs it.
- **A worker alive but stuck on one run** (beat fresh, the same run in hand for far longer than its limit): redeploy
  that worker; SIGTERM drains it and hands the run back after `QSTUDIO_WORKER_DRAIN_S` (simulator runs are
  delivered again, hardware runs fail).

## Verify

`qstudio queue status` shows live workers for every kind and the oldest job age falling;
`qstudio alerts check --only workers-absent` shows `ok`; a test run from the app finishes.

## Escalate

The same run dead-lettering after a fix, or reaps continuing after a memory raise: a code fault; open a bug with
the run id, the worker logs (`grep <run id>`) and the request id.
