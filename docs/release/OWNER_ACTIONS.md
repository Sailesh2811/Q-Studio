# Owner actions before launch

Things only the owner can do: they happen outside Studio (an uptime service, Railway's dashboard, the Groq,
Google, Supabase, GitHub and IBM consoles, a password manager, a person to sign). Nothing in this repository can
do them or prove they were done. Each section says **exactly what to do** and **what "working" looks like**, and
has a status line the owner fills in (`not started`, `in progress`, `done <date>`, `n/a <why>`).

Written 2026-11-10 (Phase 2.5, owner decision 3). Release go/no-go reads the table below.

## Status

| # | Action | Who | Status | Date | Notes |
|---|---|---|---|---|---|
| 1 | Outside uptime check on `/api/readyz` (`uptime`) | owner | not started | | |
| 2 | Keyword check: `/api/health` reports no alerts (`health-keyword`) | owner | not started | | |
| 3 | Certificate-expiry check (`tls`) | owner | not started | | |
| 4 | Railway usage alerts and volume graphs (`railway-usage`) | owner | not started | | |
| 5 | The on-call webhook, and a person who receives it (`on-call-webhook`) | owner | not started | | |
| 6 | Key-rotation dates in `QSTUDIO_KEY_ROTATED_ON` (`key-rotation`) | owner | not started | | |
| 7 | Metrics alerts verified on staging (`qstudio alerts verify-metrics`) | owner + Claude | not started | | go/no-go |
| 8 | Revoke the exposed Groq key, then run the verify script | owner, then Claude | not started | | register F19 |
| 9 | GitHub Actions billing, before **2026-11-23** | owner | not started | | release CI is blocked |
| 10 | Terms of Service and Privacy Policy URLs | owner | not started | | sign-up stays closed until then |
| 11 | Google OAuth client in Supabase | owner | not started | | |
| 12 | Staging project (DEPLOY_TO_RAILWAY.md §15) | owner | not started | | |
| 13 | Backup provider and bucket, and two key holders | owner | not started | | DAT-5 |
| 14 | IBM live smoke test | owner | not started | | spends IBM time |
| 15 | Security reviewer and date | owner | not started | | `docs/SECURITY_SIGNOFF.md` |

## How Studio knows which outside checks are confirmed

Rows 1 to 6 are the **outside checks**, each with an id in backticks. Once one is set up **and seen working** (the
"working" line of its section), add its id to `QSTUDIO_OUTSIDE_CHECKS_CONFIRMED` on the **api** service, a comma
list, and redeploy the api:

```bash
railway variables --service api --set "QSTUDIO_OUTSIDE_CHECKS_CONFIRMED=uptime,health-keyword,tls,railway-usage,on-call-webhook,key-rotation"
```

- `/api/health` then lists them under `outside_checks.confirmed`; the others are under `outside_checks.unconfirmed`.
- `qstudio verify-deploy <url>` reports the unconfirmed ones as **WARN** (step `outside-checks`): a warning, never
  a failure. The one outside rule that **fails** is the alert webhook (row 5's code side): without
  `QSTUDIO_ALERT_WEBHOOK_URL` the scheduler refuses to start in production, and with the override
  `QSTUDIO_ALLOW_NO_ALERTS=yes` (staging and one-off use only) `/api/health` shows the critical alert
  `alerts_not_delivered` and both `qstudio doctor --cloud` and `qstudio verify-deploy` fail (owner decision 1).
- An unknown id in the list is a settings warning at start (`qstudio doctor --cloud` shows it).
- The variable is a statement by the owner, not a measurement: Studio cannot see the outside service. Remove an id
  if that check is ever turned off.

## 1. Outside uptime check on `/api/readyz` — `uptime`

Alert `api-down` (critical; runbook `docs/operations/runbooks/api-down.md`).

1. In any uptime service outside Railway (UptimeRobot, Better Stack, Pingdom, a cron on another host), add an HTTPS
   check of `https://<studio domain>/api/readyz`, every **60 s**, timeout **10 s**, expecting HTTP **200**.
2. Alert after **2 consecutive failures**, to the on-call person's phone and email (and the on-call channel).
3. Optionally the same for `https://<studio domain>/healthz` (the web service itself).
4. Keep its history: the availability target (99.5% a month) is computed from it
   (`scripts/slo_report.py --uptime uptime.jsonl`).

**Working looks like:** on staging, pause the `api` service for 3 minutes: the phone gets the alert within about 2
minutes, and a "recovered" message after the api is back. Then add `uptime` to `QSTUDIO_OUTSIDE_CHECKS_CONFIRMED`.

## 2. Keyword check: `/api/health` reports no alerts — `health-keyword`

Alert `health-alerts-present` (critical; runbook `docs/operations/runbooks/scheduler-down.md`). The dead man's
switch for the scheduler, which evaluates every other alert.

1. In the same uptime service add a **keyword** check of `https://<studio domain>/api/health` every **5 minutes**.
2. Keyword: `"alerts":[]` exactly: **no space** after the colon (the API answers compact JSON; with a space the
   check never matches and alerts for ever). Alert when the body does **not** contain it, after 10 minutes.
3. It catches `backup_stale`, `ledger_drift`, `ledger_check_stale`, `scheduler_down` and `alerts_not_delivered`.

**Working looks like:** a healthy deploy shows the check green; on staging, stop the `scheduler` for 10 minutes:
the check alerts (`scheduler_down`) and clears after the scheduler is back. Then add `health-keyword`.

## 3. Certificate-expiry check — `tls`

Alert `tls-certificate-expiry` (warning; runbook `docs/operations/runbooks/tls-certificate.md`).

1. Turn on the uptime service's TLS/certificate monitoring for `https://<studio domain>`.
2. Alert **14 days** before expiry. Railway issues and renews the certificate; this catches a broken renewal or a
   DNS change.

**Working looks like:** the uptime service shows the certificate's expiry date and issuer for the domain (most
services also offer a "test notification": send one and see it arrive). Then add `tls`.

## 4. Railway usage alerts and volume graphs — `railway-usage`

Alert `volume-usage` (warning; runbook `docs/operations/runbooks/disk-full.md`).

1. Railway dashboard → workspace **Settings → Usage**: set a **soft limit** (an email alert) and a **hard limit**
   (spending stops) for the production project; staging's hard limit is $10 (DEPLOY_TO_RAILWAY.md §15).
2. Turn on deploy-failure and crash notifications in the workspace settings, if offered.
3. Weekly: look at the volume graphs of Postgres, `metrics` and `logs`, and `qstudio alerts check --only
   database-size`. Railway has no per-volume alert we can configure from code.

**Working looks like:** the usage page shows both limits; a deploy that fails sends a notification. Then add
`railway-usage`.

## 5. The on-call webhook, and a person who receives it — `on-call-webhook`

Every probe and metrics alert (`config/alerts.yaml`) is delivered to one webhook. **Required in production**:
without it the scheduler refuses to start (owner decision 1).

1. Create an incoming webhook in the on-call channel (Slack, Discord, or any HTTPS receiver that accepts JSON;
   the body has a `text` field).
2. Generate a signing secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. Set `QSTUDIO_ALERT_WEBHOOK_URL` and `QSTUDIO_ALERT_WEBHOOK_SECRET` on the **scheduler** service; redeploy it.
   Never leave `QSTUDIO_ALLOW_NO_ALERTS` set in production.
4. `railway run --service scheduler qstudio alerts test`.
5. Write down who is on call (for the beta: you) and how an alert reaches you (register A40).

**Working looks like:** the channel shows `[TEST] … test-notification`; a person saw it on their phone;
`qstudio verify-deploy` shows `alert-delivery pass`; `/api/health` has no `alerts_not_delivered`. Then add
`on-call-webhook`.

## 6. Key-rotation dates — `key-rotation`

Alert `key-rotation-due` (warning, 76 days after a rotation; runbook `docs/operations/runbooks/key-rotation.md`).

1. On the **scheduler** service set `QSTUDIO_KEY_ROTATED_ON` to the date each key or provider token was last
   created or rotated, e.g.
   `QSTUDIO_SECRET_KEY=2026-11-12,QSTUDIO_BACKUP_KEY=2026-11-12,QSTUDIO_WORKLOAD_SECRET=2026-11-12,GROQ_API_KEY=2026-11-12,QSTUDIO_ALERT_WEBHOOK_SECRET=2026-11-12`.
2. Update the date in the same change as every rotation (`docs/release/SECRETS_ROTATION.md`).

**Working looks like:** `railway run --service scheduler qstudio alerts check --only key-rotation-due` shows `ok`
with a value (days since the oldest rotation), not `no_data`. Then add `key-rotation`.

## 7. Metrics alerts verified on staging (go/no-go)

Six alerts read series from the metrics store (`api-error-spike`, `api-read-latency`, `worker-lease-reaps`,
`provider-breaker-open`, `auth-failure-spike`, `rate-limit-spike`). Their series names were written from the OpenTelemetry names and
never checked against a live VictoriaMetrics. Until checked they report **`unverified`** (never `ok`), and
`/api/health` counts them in `data_safety.alerts_unverified` (owner decision 4).

1. On staging, after the deploy, let it warm up: run `qstudio verify-deploy` once (a run, reads, a sign-in), and
   produce one sign-in failure and one rate-limited request so their counters exist.
2. Through a temporary TCP proxy on the `metrics` service (removed afterwards), or inside the scheduler's shell:

   ```bash
   railway run --service scheduler qstudio alerts verify-metrics --metrics-url http://metrics.railway.internal:8428 --warmup-s 120
   ```

3. It prints pass or FAIL per alert (every series and label it reads exists; the query runs), records the result
   in the database (`meta` key `ops:alerts:metrics_verified`), and exits 1 if any fails.

**Working looks like:** every line `pass`, exit 0, and `/api/health` shows `"alerts_unverified":0`. **Any alert still
unverified after the first staging run is a go/no-go item**: fix its expression in `config/alerts.yaml` (the
command's detail names the missing series or label), redeploy, run it again. A series that cannot exist yet
(`qstudio.queue.reaped` before any worker died) can be produced on staging by killing a `worker-sim` mid-run.

## 8. Revoke the exposed Groq key, then verify

Register F19; `docs/release/INCIDENT_EXPOSED_KEY.md`. A Groq key was committed in `c74b312` (`backend/qroq.api`)
and is in the history of every branch since.

1. Groq console → API Keys → revoke the key ending `…dvJf`.
2. Create new keys, **one per environment** (development, staging, production), each with a spending limit, and
   set them only as `GROQ_API_KEY` variables.
3. Tell Claude (or run it yourself): `scripts/verify_key_revoked.sh`. It reads the old key from history into
   memory, never prints it, and makes one free call to the models list.

**Working looks like:** the script prints `Revoked: the old key is refused (HTTP 401)` (or 403) and exits 0.
Then mark the incident closed in INCIDENT_EXPOSED_KEY.md.

## 9. GitHub Actions billing, before 2026-11-23

The release workflow and CI on GitHub are blocked by billing; 10 accepted security findings in
`config/security-accepted.yaml` expire on **2026-11-23** (register F22), after which the security scan fails
until they are re-reviewed.

1. GitHub → Settings → Billing and plans: fix the payment method or the spending limit for Actions.
2. Re-run the latest CI workflow on the release branch.
3. Before 2026-11-23: re-review the 10 acceptances (or have the fixes merged) with the security reviewer (row 15).

**Working looks like:** the CI workflow runs to green on GitHub (not "skipped: billing"), and
`uv run python scripts/security_scan.py` shows no expired acceptance.

## 10. Terms of Service and Privacy Policy URLs

`docs/release/LEGAL_INPUTS.md`; CLOUD_CONFIG_CHECKLIST.md §3a.

1. Publish both pages at https URLs (and the contact mailboxes they name must exist).
2. Set `TERMS_URL` and `PRIVACY_URL` on the **api** service. Production refuses sign-up without them; with them,
   every new account accepts both before it is created (`terms_accepted` is recorded).

**Working looks like:** a new staging account reaches "One more step" with both links, and opening them shows
the pages; `qstudio doctor --cloud` has no `TERMS_URL`/`PRIVACY_URL` problem.

## 11. Google OAuth client in Supabase

CLOUD_CONFIG_CHECKLIST.md §3a ("Google sign-in and sign-up").

1. Google Cloud console → APIs & Services → OAuth consent screen ("Qaulium Studio", support email, the Terms and
   Privacy URLs of row 10).
2. Credentials → Create OAuth client ID (Web application), with Supabase's callback URL as the redirect URI.
3. Supabase → Authentication → Sign In / Providers → **Google: on**, paste the client ID and secret. One client per
   Supabase project (staging and production separately).

**Working looks like:** on staging, "Continue with Google" with a fresh Google account reaches the consent step,
then Studio; `qstudio doctor --cloud` lists Google among the providers.

## 12. Staging project (DEPLOY_TO_RAILWAY.md §15)

1. Create `qaulium-studio-staging` in Railway with a **$10 hard usage limit** before deploying anything.
2. A separate Supabase project with one auto-confirmed test account.
3. New secrets (never production's); deploy in §7's order; `qstudio doctor --cloud`; `qstudio verify-deploy`.
4. On staging also: rows 1–7 (the outside checks and the metrics verification), and the nominal-load test
   (`docs/release/SLO_RESULTS.md`, "Staging procedure").
5. Pause or delete staging when done.

**Working looks like:** `qstudio verify-deploy https://<staging host>` exits 0 (warnings allowed only for outside
checks not yet confirmed), recorded with the commit and image digests in the release checklist.

## 13. Backup provider and bucket, and two key holders

`docs/release/BACKUP_RESTORE.md`; register DAT-5. Production refuses to start the scheduler without them.

1. Choose a provider **other than** the one holding Studio's own bucket (or at least a second bucket), create the
   backup bucket with versioning if offered, and a key limited to that bucket.
2. Set `QSTUDIO_BACKUP_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY`, `_SECRET_KEY` (and `_REGION`) and
   `QSTUDIO_BACKUP_KEY` (32 random bytes, base64, not `QSTUDIO_SECRET_KEY`) on the scheduler.
3. Store `QSTUDIO_BACKUP_KEY` and `QSTUDIO_SECRET_KEY` in the password manager with **two named key holders**
   (without the backup key no backup can be read). Write the two names here.
4. The first backup is taken at the scheduler's start; a fresh deploy waits 30 minutes before `backup-stale`
   fires (owner decision 6).

**Working looks like:** within minutes of the first deploy, `railway run --service scheduler qstudio backup
status` shows a backup a few minutes old; the restore drill (BACKUP_RESTORE.md §5) passes on staging; two people
can each open the password-manager entry.

## 14. IBM live smoke test

`docs/release/LIVE_SMOKE_IBM.md`. Spends a little real IBM Quantum time (1 circuit, 100 shots, at most 60 s).

```bash
read -rs QISKIT_IBM_TOKEN && export QISKIT_IBM_TOKEN
QSTUDIO_LIVE_SMOKE_APPROVED=yes QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS=1 QSTUDIO_LIVE_SMOKE_MAX_SHOTS=100 \
QSTUDIO_LIVE_SMOKE_MAX_SECONDS=60 uv run python scripts/live_smoke_ibm.py
unset QISKIT_IBM_TOKEN
```

**Working looks like:** the script reports the job finished at IBM with counts, and exits 0.

## 15. Security reviewer and date

`docs/release/SECURITY_SIGNOFF_PACKAGE.md`; CLOUD_CONFIG_CHECKLIST.md §16. The reviewer and the date are pending.

1. Choose the external security reviewer and agree a date before any public URL.
2. Give them the package at the commit under review.
3. The reviewer creates `docs/SECURITY_SIGNOFF.md` with `Reviewer: <name>`, `Date: <YYYY-MM-DD>`,
   `Scope: <what, at which commit>`.

**Working looks like:** the file exists, signed, for the commit being released, and the security gate reads it.
