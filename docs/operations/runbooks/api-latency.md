# API reads slow

Alerts: `api-read-latency`
Last exercised: not exercised (needs staging): a metrics alert (needs the metrics store). Laptop read p95 under load is in `docs/release/LOAD_AND_SOAK.md`.

## Symptoms

- API GET p95 above 300 ms (the owner's read target) for 15 minutes (`qstudio.http.duration`, method `GET`).
- The app feels slow; lists take seconds to load.

## Checks

1. Which routes are slow:

   ```bash
   curl -s "$QSTUDIO_METRICS_URL/api/v1/query" --data-urlencode \
     'query=histogram_quantile(0.95, sum by (le, http_route) (rate({__name__="qstudio.http.duration_bucket", http_request_method="GET"}[5m])))'
   ```

   File downloads (`/runs/{id}/result`, dataset and artifact downloads) are outside the target; a slow download
   route alone is not this alert's problem.
2. Load: request rate (`sum(rate({__name__="qstudio.http.duration_count"}[5m]))`), CPU and memory of `api` and
   `Postgres` in Railway's metrics. Memory near the limit (KI-OPS-1) slows everything.
3. The database: long queries now

   ```sql
   SELECT pid, now() - query_start AS age, state, left(query, 120) FROM pg_stat_activity
   WHERE state <> 'idle' ORDER BY age DESC LIMIT 10;
   ```

4. Measure as the SLO report does: `uv run python scripts/slo_report.py --help` (from metrics, or a load run).

## Fix

- One query stuck: `SELECT pg_cancel_backend(<pid>);` (cancel, not terminate, first).
- `api` CPU pinned: add a replica (Railway `numReplicas`), or `WEB_CONCURRENCY=2`, and redeploy.
- Memory near the limit: `railway redeploy --service api` (restarts it), then raise the limit.
- A slow route after a release: [bad-deploy.md](bad-deploy.md).

## Verify

The p95 query under 300 ms for 15 minutes; `qstudio alerts check --only api-read-latency` shows `ok`.

## Escalate

Persistent (a day) with normal load: the owner; it is a go/no-go item for the read target.
