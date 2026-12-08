# API down

Alerts: `api-down`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: the API process killed. Seen: `curl /readyz` no answer (exit 7), which is what the external check alerts on; restart as in Fix; verify `/healthz` and `/readyz` 200. The external uptime service itself and Railway commands not exercised (owner sets it up; needs staging).

## Symptoms

- The outside uptime check of `https://<studio domain>/api/readyz` failed twice in a row (non-200 or no answer in
  10 s).
- Users see the app load but every action fails (502 from `web`), or nothing loads at all (`web` down).

## Checks

1. Which layer is down:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://<studio domain>/healthz        # web (Caddy) itself
   curl -s -o /dev/null -w '%{http_code}\n' https://<studio domain>/api/healthz    # the api process lives
   curl -s https://<studio domain>/api/readyz                                       # 503 lists the failing checks
   ```

   - `/healthz` fails: `web` is down or the domain/DNS is wrong (see [tls-certificate.md](tls-certificate.md) for DNS).
   - `/healthz` 200, `/api/healthz` 502: `api` is not running or not reachable from `web`.
   - `/api/healthz` 200, `/api/readyz` 503: the API runs but a dependency fails; the body names it
     (`database`, `schema`, `redis`, `objects`, `draining`).
2. Railway: `railway status`, then the `api` service's *Deployments* tab (crashed? restarting? a deploy in
   progress?) and its logs:

   ```bash
   railway logs --service api | tail -n 200
   ```

   Look for: the settings refusal at start (exit 2, one message listing each problem), `SchemaBehindError` /
   `SchemaAheadError` (exit 3), out-of-memory kills, a traceback at import.
3. Dependencies: Railway's own status page and the `Postgres` and `Redis` services' status. In the `scheduler`
   shell: `qstudio doctor --cloud` (database, queue, bucket, sign-in keys).

## Fix

- **Crash loop after a deploy:** [bad-deploy.md](bad-deploy.md) (redeploy the previous deployment).
- **Settings refusal (exit 2):** fix the named variable on the service (`railway variables --service api`), redeploy.
- **Schema behind (exit 3):** the pre-deploy `qstudio migrate` did not run or failed: read the `api` deployment's
  pre-deploy log; `qstudio migrate --check` in the `api` shell; [bad-deploy.md](bad-deploy.md).
- **Database, Redis or bucket failing in `/readyz`:** that service's own status; restart it from Railway if it is
  stuck; a lost database or bucket is [disaster-recovery.md](disaster-recovery.md) §1/§2.
- **Out of memory:** the API grows about 19 MB/h under soak (KI-OPS-1); redeploy `api` (`railway redeploy --service
  api`) to recover, and raise its memory limit in Railway.
- **`web` down:** redeploy `web`; check its Caddyfile change in the last release.

## Verify

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<studio domain>/api/readyz   # 200
uv run qstudio verify-deploy https://<studio domain>                          # golden path
```

The uptime check reports up; `qstudio alerts check` shows `api-error-spike` ok.

## Escalate

Railway incident (their status page): wait and tell users; nothing else to do. Database or bucket lost: the owner
and [disaster-recovery.md](disaster-recovery.md). Down longer than 30 minutes: tell the owner (availability target
99.5 %/month is about 3.6 h of downtime a month).
