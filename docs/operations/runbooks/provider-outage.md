# Provider outage (IBM Quantum, Groq, Supabase)

Alerts: `provider-breaker-open`, `hardware-provider-errors`
Last exercised: not exercised (needs staging): `provider-breaker-open` is a metrics alert; real IBM, Groq and Supabase were not called. Breakers are unit-tested (`test_resilience.py`, `test_correlation_and_metrics.py`).

## Symptoms

- `provider-breaker-open`: a circuit breaker has been open for 2 minutes in some API replica
  (`qstudio.breaker.state` = 2, label `breaker`: `model API` for Groq, `Supabase Auth` for the sign-in server).
  Breakers are per process: one replica may be open while another is not.
- `hardware-provider-errors`: more than 3 hardware jobs failed in the last hour (`hardware_jobs.status`).
- Users: Aiden says "Groq is not answering … paused briefly"; sign-in fails with 503 `auth_unavailable`; hardware
  runs fail or wait.

First look at the provider's own status page: IBM Quantum (quantum.cloud.ibm.com status), Groq (groqstatus.com),
Supabase (status.supabase.com).

## Checks

### IBM Quantum

```sql
SELECT status, count(*), max(error) FROM hardware_jobs WHERE created > extract(epoch FROM now()) - 3600 GROUP BY status;
SELECT key, run_id, org_id, backend, status, error FROM hardware_jobs WHERE status IN ('error', 'submit_failed') ORDER BY created DESC LIMIT 10;
```

```bash
qstudio queue status          # the qpu queue grows while worker-qpu waits on IBM
railway logs --service worker-qpu | grep hardware.
```

Errors naming one org's token ("token invalid", 401): that org's key, not an outage; the org replaces its secret.

### Groq (Aiden)

`railway logs --service api | grep -i 'circuit model API'`, then:

```sql
SELECT outcome, count(*) FROM aiden_usage WHERE ts > extract(epoch FROM now()) - 900 GROUP BY outcome;
```

### Supabase (sign-in)

`railway logs --service api | grep -i -E 'Supabase|circuit'`; `curl -s https://<project-ref>.supabase.co/auth/v1/health`.
Tokens already verified keep working until they expire (about 10 minutes); new sign-ins fail.

## Fix

- **IBM Quantum:** nothing to repair on our side. If IBM is down for long, stop new hardware runs with the kill
  switch (`PUT /admin/hardware/kill-switch` `{"on": true}`, [spend-spike.md](spend-spike.md)) so users get a clear
  refusal instead of failures; the hardware reaper settles jobs from `hardware_jobs` once IBM answers.
- **Groq:** nothing; the breaker retries one request every `QSTUDIO_AIDEN_BREAKER_RESET_S` (30 s). The rest of
  Studio works without Aiden. A 401 from Groq means the key (`GROQ_API_KEY`) was revoked:
  [key-rotation.md](key-rotation.md). A daily quota used up (429 with "quota") is not an outage
  ([spend-spike.md](spend-spike.md)).
- **Supabase:** wait for Supabase; a paused or lost project is [disaster-recovery.md](disaster-recovery.md) §3.
  Never switch `QSTUDIO_AUTH` away from `supabase` (production refuses it).

## Verify

`qstudio alerts check --only provider-breaker-open` and `--only hardware-provider-errors` show `ok`; a sign-in,
an Aiden question and (if hardware is on) a small approved hardware run work.

## Escalate

Tell users when an outage lasts more than 15 minutes. The owner for a lost Supabase project or a revoked key.
