# Spend spike (QPU, compute)

Alerts: `qpu-spend-spike`, `compute-spend-spike`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: three finished `hardware_jobs` rows, 4,500 QPU s in the last hour. Seen: the QPU SQL (SQLite form) listed the org; `qstudio alerts check --only qpu-spend-spike` breaching 4500; webhook `[FIRING] [critical] qpu-spend-spike`. Fix: `PUT /admin/hardware/kill-switch` answered 403 for a non-admin and 200 `kill: true` for an account in `QSTUDIO_ADMINS`; turned off again; rows removed; webhook `[RESOLVED]`. A restart while firing sent no second page. Model and compute spikes: probes unit-tested only; real IBM not exercised.

## Symptoms

- `qpu-spend-spike`: QPU seconds of hardware jobs finished in the last hour exceed 3,600 (25 % of the platform's
  daily cap `qpu_seconds_global_per_day` in `config/hardware.yaml`). This is real money at IBM.
- `compute-spend-spike`: Batteries drained (charged, or metered while charging is off in the beta) in the last hour
  exceed 5 Batteries.

## Checks

QPU, by org and user, last hour:

```sql
SELECT org_id, user_id, count(*) AS jobs, sum(coalesce(seconds, est_seconds)) AS qpu_s
FROM hardware_jobs WHERE created > extract(epoch FROM now()) - 3600
GROUP BY org_id, user_id ORDER BY qpu_s DESC LIMIT 10;
SELECT id, org_id, user_id, created, consumed, executed FROM hardware_approvals
WHERE created > extract(epoch FROM now()) - 86400 ORDER BY created DESC LIMIT 20;
```

Every hardware run needs an approval row; a QPU job with no approval for its run is a security incident
(MON-10, [key-compromise.md](key-compromise.md)).

Batteries drained, by org, last hour (the metered amount is in `meta` while charging is off):

```sql
SELECT org_id, count(*) AS rows, sum(-delta) AS charged, sum(coalesce((meta::json->>'would_charge')::bigint, 0)) AS metered
FROM battery_ledger WHERE reason = 'drain' AND ts > extract(epoch FROM now()) - 3600
GROUP BY org_id ORDER BY metered DESC, charged DESC LIMIT 10;
```

`qstudio alerts check --only qpu-spend-spike` (and the other two) prints the current values.

## Fix

- **QPU, stop now:** the platform kill switch (`ADMIN_TOKEN`: a signed-in token of an account whose email is in
  `QSTUDIO_ADMINS` on `api`; any other token gets 403 "platform admins only"):

  ```bash
  curl -s -X PUT https://<studio domain>/api/admin/hardware/kill-switch \
    -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
    -d '{"on": true, "reason": "INC-<n> spend spike"}'
  ```

  New hardware runs are refused; running ones stop at their next provider job, which is cancelled. One org only:
  `PUT /admin/orgs/<org id>/hardware/kill-switch` with the same body. Without the API: set
  `QSTUDIO_HARDWARE_KILL=on` on `api` and `worker-qpu` and redeploy, or scale `worker-qpu` to 0. Also check the IBM
  account's own usage page (jobs Studio does not know about: MON-1).
- **Model API:** one org: Aiden off for it in its Aiden settings, or suspend abuse in Qaulium Admin. Everyone:
  `QSTUDIO_AIDEN=off` on `api` (the kill switch), redeploy; Studio works without Aiden.
- **Compute:** a script submitting runs: the runs rate limit already applies per IP and principal; suspend the
  account in Qaulium Admin if it is abuse; lower the plan's caps (`config/plans.yaml`) for a plan-wide problem.

## Verify

The queries above show the rate back to normal; `qstudio alerts check` shows the spend alerts `ok` an hour later;
`qstudio ledger check` passes. Turn the kill switch off again (`"on": false`) only after the cause is known.

## Escalate

QPU spend: the owner at once (money). A spike traced to a stolen key or account: [key-compromise.md](key-compromise.md).
