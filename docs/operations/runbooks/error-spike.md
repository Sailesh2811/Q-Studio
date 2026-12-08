# API error spike

Alerts: `api-error-spike`
Last exercised: not exercised (needs staging): a metrics alert (needs the metrics store). The laptop load run had no 5xx (`docs/release/LOAD_AND_SOAK.md`).

## Symptoms

- More than 5 % of API requests answered 5xx over 5 minutes (`qstudio.http.duration` count by
  `http.response.status_code`).
- Users report "something went wrong"; the API is up (`/api/readyz` 200) or flapping.

There is no error tracker: the errors are in the JSON logs of `api` (level `error`, field `exc`).

## Checks

1. Which routes fail (MetricsQL against `QSTUDIO_METRICS_URL`, from the `api` or `scheduler` shell):

   ```bash
   curl -s "$QSTUDIO_METRICS_URL/api/v1/query" --data-urlencode \
     'query=sum by (http_route) (rate({__name__="qstudio.http.duration_count", http_response_status_code=~"5.."}[5m]))'
   ```

2. The errors themselves:

   ```bash
   railway logs --service api | grep '"level": "error"' | tail -n 50
   ```

   Each line has `request_id`; pick one and follow it (`grep <request id>`) through `api` and the workers.
3. Did it start with a deploy? Compare the time with the services' *Deployments* tab.
4. A dependency? `curl -s https://<studio domain>/api/readyz`; `qstudio alerts check --only provider-breaker-open`;
   [provider-outage.md](provider-outage.md) if Supabase or Groq.

## Fix

- Started with a deploy: [bad-deploy.md](bad-deploy.md).
- One route failing on bad data (a traceback naming one table or record): turn the feature off with its switch if
  one exists (`FEATURE_FLAGS.md`), fix forward.
- Database errors (`too many connections`, timeouts): check `Postgres` metrics in Railway; restart the busiest
  service; see [api-latency.md](api-latency.md).
- Redis errors: the `Redis` service; rate limits count per process while it is down (AV-10), runs cannot be queued.

## Verify

The 5xx rate query above falls under 0.05; `qstudio alerts check --only api-error-spike` shows `ok`; the alert's
`resolved` notification arrives.

## Escalate

A data-damaging error (wrong results written, ledger rows wrong): stop the writers and follow
[disaster-recovery.md](disaster-recovery.md). Otherwise the owner when it lasts over 30 minutes.
