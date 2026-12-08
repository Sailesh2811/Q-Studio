# Authentication anomaly and rate-limit spike

Alerts: `auth-failure-spike`, `rate-limit-spike`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: 70 requests with an invalid bearer token from one address. Seen: 60 × 401 then 429 (the failed-credential limit, 60 per 300 s per IP); the api log grep in Checks finds all 70 access lines with their `request_id`. The `auth-failure-spike` and `rate-limit-spike` alerts are metrics alerts: not evaluated (no metrics store on the laptop; needs staging).

## Symptoms

- `auth-failure-spike`: more than 50 failed sign-ins or rejected credentials in 5 minutes across API replicas
  (`qstudio.auth.failures`, by `reason`). Credential stuffing, a leaked token being tried, or a broken client.
- `rate-limit-spike`: more than 200 requests answered 429 in 5 minutes (`qstudio.ratelimit.hits`, by `class`:
  auth, cli, runs, deploy, assistant, multiphysics, auth_failures). A script or an attack; or a limit set too tight.
- A burst of 401s right after a Supabase key change is a configuration problem, not an attack.

## Checks

```bash
curl -s "$QSTUDIO_METRICS_URL/api/v1/query" --data-urlencode 'query=sum by (reason) (increase({__name__="qstudio.auth.failures"}[15m]))'
curl -s "$QSTUDIO_METRICS_URL/api/v1/query" --data-urlencode 'query=sum by (class) (increase({__name__="qstudio.ratelimit.hits"}[15m]))'
railway logs --service web | grep -E '" 401 |" 429 ' | tail -n 100      # client addresses (Caddy access log)
railway logs --service api | grep -E 'HTTP/1\.1\\" (401|403|429)' | tail -n 100   # uvicorn access lines (JSON), with request_id
```

- One address or a few: an attack or a script. Many addresses, one account: credential stuffing against that
  account.
- 401s for every user at once: Supabase signing keys or `QSTUDIO_SUPABASE_URL` wrong
  ([provider-outage.md](provider-outage.md)).
- 429s for normal users: the client IP is wrong (every user behind one proxy address, risk AV-1: check
  `QSTUDIO_EDGE_TRUSTED_PROXIES` / `QSTUDIO_TRUSTED_PROXIES`) or a limit is too low.

Recent sign-ins and admin actions: Qaulium Admin's audit log; Studio's `platform_audit`:

```sql
SELECT ts, actor, org_id, action, result FROM platform_audit WHERE ts > extract(epoch FROM now()) - 3600 ORDER BY ts DESC LIMIT 50;
```

## Fix

- Attack from a few addresses: the per-IP limits already answer 429 (`QSTUDIO_RATE_LIMIT_AUTH_FAILURES`, default
  60 failures per 5 minutes per IP). Railway has no IP block list in front of Studio (no WAF, register A30); block at
  a proxy only if one is added.
- A targeted account: suspend it in Qaulium Admin and force its sign-out; ask the person to reset the password and
  enrol MFA.
- A leaked token or key being used: [key-compromise.md](key-compromise.md).
- Limits too tight for normal use: raise the class's variable (`QSTUDIO_RATE_LIMIT_<CLASS>`, `HARDENING.md`) on
  `api`, redeploy.

## Verify

The two queries fall back to their usual level; `qstudio alerts check --only auth-failure-spike` shows `ok`.

## Escalate

A confirmed account takeover or a staff account involved: the owner, and [key-compromise.md](key-compromise.md).
