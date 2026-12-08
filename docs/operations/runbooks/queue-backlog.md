# Queue backlog

Alerts: `queue-backlog`, `queue-oldest-job`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: 60 `queued` rows 700 s old (no Redis here, so `qstudio queue status` reads the database: `source: database`). Seen: `qstudio queue status` depth 60, oldest 700 s; `qstudio alerts check` `queue-backlog` and `queue-oldest-job` breaching; after its 120 s for-duration, webhook `[FIRING] [critical] queue-oldest-job`; rows removed, webhook `[RESOLVED]`. `queue-backlog` was not left for its 600 s. Redis queues, workers and the Railway fixes not exercised (needs staging).

## Symptoms

- `queue-backlog`: more than 50 jobs wait in one queue (`qstudio:queue:<kind>` plus its `:priority` list).
- `queue-oldest-job`: the oldest waiting job in a simulator queue (sim, loop, sweep) has waited more than 10
  minutes. The run-start target is p95 ≤ 10 s, so this is far past it.
- Users: runs stay "Queued: N run(s) ahead".

## Checks

```bash
qstudio queue status
```

- Workers alive but all busy (every worker has a run in hand): capacity. One run per worker process.
- No worker alive for that kind: [worker-stuck.md](worker-stuck.md).
- One org filling the queue: who queued them

  ```sql
  SELECT org_id, count(*) FROM runs WHERE status = 'queued' GROUP BY org_id ORDER BY 2 DESC LIMIT 10;
  ```

- The `qpu` queue: hardware runs wait for the one `worker-qpu` while it waits on IBM (a result deadline per job,
  `result_timeout_seconds` in `config/hardware.yaml`); a long `qpu` queue is expected when IBM is slow
  ([provider-outage.md](provider-outage.md)).
- Metrics: `qstudio.queue.depth`, `qstudio.queue.oldest_age`, `qstudio.queue.wait` (per pool),
  `qstudio.workers` (busy vs idle).

## Fix

- **Capacity:** raise `worker-sim` replicas in Railway (each replica takes one run at a time), redeploy. Lower it
  again afterwards (cost).
- **One org flooding:** its plan's concurrency limit already caps its running and queued runs; if it is abuse,
  suspend the account in Qaulium Admin ([auth-anomaly.md](auth-anomaly.md)). Lower `QSTUDIO_RATE_LIMIT_RUNS` for
  everyone only as a last resort.
- **Stuck workers:** [worker-stuck.md](worker-stuck.md).
- Do not delete queue keys in Redis: the runs would stay `queued` in the database forever.

## Verify

`qstudio queue status`: depth falling, oldest job age under a minute; `qstudio alerts check --only queue-oldest-job`
shows `ok`.

## Escalate

The owner when more replicas are needed for longer than a day (cost decision).
