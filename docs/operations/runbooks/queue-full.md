# Queue full (the platform's queue cap)

Alerts: `queue-near-full`
Last exercised: 2026-11-10, unit tests only (`tests/unit/test_queue_cap.py`: the alert at 8 of 10 queued, 429 `queue_full` at the cap, recovery when the queue drains), not on a running server and not on staging.

## Symptoms

- `queue-near-full`: the runs waiting in the queue (status `queued`, every org) reached 80% of the platform's
  queue cap (`config/slo.yaml` `queue.cap`, or `QSTUDIO_QUEUE_CAP`) for a minute.
- At 100%, or when one org holds its fair share, new runs answer **429 `queue_full`** with `Retry-After: 10`
  and the message "Studio's run queue is full right now …" (scope `platform`) or "Your organization already
  has N run(s) waiting, its fair share …" (scope `org`). Nothing is queued or charged.
- `qstudio.ratelimit.hits` does not count these (they are not rate limits); the API's access log shows the 429s
  on `POST /runs`.

## Checks

```bash
qstudio queue status
qstudio alerts check --only queue-near-full
```

```sql
-- who holds the queue
SELECT org_id, count(*) FROM runs WHERE status = 'queued' GROUP BY org_id ORDER BY 2 DESC LIMIT 10;
```

- Workers alive but all busy: capacity (one run per worker process). No worker alive: [worker-stuck.md](worker-stuck.md).
- One org near half the queue: the fair share is working as designed (it may hold at most half of what the
  other orgs leave); see whether it is abuse ([auth-anomaly.md](auth-anomaly.md)).
- The rule and the numbers: `backend/qstudio_api/qstudio_api/backpressure.py`, `docs/release/SLO_RESULTS.md`
  ("Queue cap").

## Fix

- **Capacity:** raise `worker-sim` replicas in Railway, redeploy; the queue drains and admissions resume by
  themselves (no restart of the API needed). Lower the replicas again afterwards (cost).
- **The cap is too low for the workers you now have:** the cap is throughput × 10 s. With more workers,
  re-measure (`tests/load/driver.py --scenario throughput`, SLO_RESULTS.md) and raise `queue.cap` in
  `config/slo.yaml` (a release), or set `QSTUDIO_QUEUE_CAP` on the `api` service (every replica) as a stopgap.
  Raising it without more workers only lengthens the wait past the 10-second target.
- **Abuse:** suspend the account in Qaulium Admin.
- Never turn the cap off in production (`QSTUDIO_QUEUE_CAP=off`): the queue then grows without bound under load
  (LOAD_AND_SOAK.md measured a 40 s wait without it).

## Verify

`qstudio queue status` depth under 80% of the cap; `qstudio alerts check --only queue-near-full` shows `ok`;
`POST /runs` answers 200 again.

## Escalate

The owner when more `worker-sim` replicas are needed for longer than a day (cost), or to change the cap's
derivation (the 10-second wait target).
