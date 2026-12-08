# Cloud configuration checklist (first push to Railway)

Phase 1.12 M6, written 2026-10-29 for `v0.9.0-beta.1`. Work through the steps in order and tick each box. Each step
ends with **Success looks like**: do not go on until it holds. Nothing in this repository has been deployed to
Railway. You run every step yourself, with your own accounts and credentials. Nothing here is stored in the
repository.

This checklist covers the setup steps. `docs/release/DEPLOY_TO_RAILWAY.md` explains the service layout and the
reasons behind it. `docs/release/NOT_COVERED_REGISTER.md` lists what this release does not cover; rows are
cited below as `A…`, `F…` and `X…`. `scripts/check_register.py` (CI) checks three things in this file: every
`QSTUDIO_*` variable named here is declared in `backend/qstudio_api/qstudio_api/settings.py`, every
`qstudio …` command exists, and every file cited exists.

Shell commands run from a checkout of the release tag on your machine, after `uv sync`, unless a step says
"in the `api` service's shell". `railway …` is the Railway CLI, logged in to your account.

`docs/SECURITY_SIGNOFF.md` does not exist yet: a person creates it in step 16.
<!-- check_register: absent-ok docs/SECURITY_SIGNOFF.md -->

::: v-pre

## What the beta runs on Railway

| Railway service | From | Public |
|---|---|---|
| `web` | `deploy/railway/web.Dockerfile` (Caddy: the app, the docs, `/api` proxy) | only after step 16 |
| `api` | `deploy/railway/api.Dockerfile` | no |
| `scheduler` | `deploy/railway/scheduler.Dockerfile` | no |
| `worker-sim` | `deploy/railway/worker-sim.Dockerfile` | no |
| `worker-qpu` | `deploy/railway/worker-qpu.Dockerfile` | no |
| `metrics` | `deploy/railway/metrics.Dockerfile` (Monitor's metrics store; one volume) | no |
| `logs` | `deploy/railway/logs.Dockerfile` (Monitor's log store; one volume) | no |
| `otel-collector` | `deploy/railway/otel-collector.Dockerfile` (OTLP collector) | no |
| `Postgres`, `Redis` | Railway templates | no |
| `objects` | a Railway bucket | Railway buckets are on the public network |

**Not in this release** in production (closed in Phase 2.5; `config/platform.production.yaml`,
`docs/release/FEATURE_FLAGS.md`): Storage, Databases, Functions and Compute, the code sandbox, the Kubernetes
drivers, generic OIDC sign-in, alarm email (`QSTUDIO_SMTP_URL`), ClamAV upload scanning (`QSTUDIO_CLAMD`), and
deployments of customer workflows (instances: `QSTUDIO_INSTANCES=off`, the production default; they open only
after `verify-deploy` passes on staging with the `railway` driver). Production refuses to start when one of them
is turned on.

## 1. Accounts and billing limits

- [ ] Create, or choose, the Railway workspace that will own Studio. Use a plan that allows the replicas and
  memory below; the Python image is about 2 GB.
- [ ] Turn on two-factor sign-in for every account in this checklist: Railway, GitHub, the domain registrar,
  the identity provider, the email provider and the backup storage provider.
- [ ] On the workspace **Usage** page, set a **soft limit** (an email alert) and a **hard limit**. The hard
  limit takes workloads offline when it is reached; Railway's minimum is $10. Start low: about twice the
  expected monthly cost.
- [ ] Open the accounts for steps 3, 4 and 13 (identity provider, email provider, a second S3-compatible
  provider for backups) and set a spending cap or budget alert wherever the provider offers one.
- [ ] Put every credential below in a password manager shared with no one else. None goes into the
  repository, an issue or a chat.

**Success looks like:** the Usage page shows both limits; every account has two-factor sign-in; the password
manager has one entry per account.

## 2. Domain and DNS (nothing points at Railway yet)

- [ ] Buy the domain, or choose a subdomain of one you own: for example `studio.<your-domain>`. Write down the
  exact hostname. It becomes `QSTUDIO_PUBLIC_URL=https://<hostname>` in step 8, before the domain is live.
- [ ] Decide whether a CDN or WAF proxy sits in front of Railway (register A30); the beta can go without one.
- [ ] Do **not** add a domain to any Railway service yet, and do not generate a Railway domain. The public-URL
  lock (`docs/deploy/operators/signoff.md`) comes first (steps 16 and 17).

**Success looks like:** you control the DNS zone of the hostname, and no DNS record points anywhere yet.

## 3. Identity provider (OIDC): not in this release for production

**Not in this release.** Production signs users in with hosted Supabase only (step 3a, `QSTUDIO_AUTH=supabase`);
`oidc`, `off` and `dev` are refused at start. Generic OIDC stays in the code for development and is kept here
for reference only; skip this step for the first push.

<details><summary>Generic OIDC (development only)</summary>

Studio checks RS256 or ES256 tokens against the issuer's published keys (`backend/qstudio_api/qstudio_api/auth.py`).
It needs two values: the issuer URL and the audience.

- [ ] Create an application (client) at your OIDC provider. Write down the **issuer**, exactly as the
  provider's `/.well-known/openid-configuration` shows it, and the **audience** (`aud`) that its tokens
  carry for this application.
- [ ] Make sure the tokens carry `sub`, `exp` and `iss`, plus `email` (or `preferred_username`) and `name`.
  Studio names users and matches `QSTUDIO_ADMINS` by the `email` claim.
- [ ] Turn on MFA at the provider (register A18) and **close self-service sign-up** (invite-only) for the beta.
  Anyone who can get a token can use Studio.
- [ ] Find out how a user gets a token to paste. Studio's browser sign-in asks for a pasted ID or access token
  (no redirect flow yet, register X01). Many providers show one in a test or "try it" page. Write the steps
  down for your beta users.

**Success looks like:** `curl -fsS <issuer>/.well-known/openid-configuration` returns JSON whose `issuer` equals
your issuer byte for byte, and you can obtain a token for your own account whose `aud` is your audience.

</details>

## 3a. Supabase sign-in (Phase 2.2; the production identity mode)

Studio verifies Supabase access tokens locally against the project's signing keys
(`backend/qstudio_api/qstudio_api/supabase_auth.py`). The browser signs in with Supabase's auth client. Supabase
holds the passwords.

- [ ] Create the **customer** Supabase project. Write down the project URL and the **publishable** key. The
  secret (service-role) key never goes to a Studio service.
- [ ] Authentication → JWT signing keys: **asymmetric (ES256)**. Studio refuses to start if the JWKS has no
  ES256/RS256 key. A legacy shared-secret project works only with `QSTUDIO_SUPABASE_JWT_MODE=legacy-hs256`,
  and doctor warns about it.
- [ ] Authentication → Sign In / Providers → Email: **Confirm email: on**. Doctor fails when it is off.
- [ ] JWT expiry: **600 seconds**. An access token cannot be revoked before it expires.
- [ ] URL configuration:
  - **Site URL** = `QSTUDIO_PUBLIC_URL`;
  - **Redirect URLs:** `https://<hostname>/auth/callback`;
  - only on a development project, also `http://localhost:3000/**`.
- [ ] Custom SMTP (step 4's provider). The built-in mailer reaches only the project's team, 2 per hour.
- [ ] Email templates: paste the six files of `supabase/templates/` (see `supabase/README.md` for the mapping).
- [ ] Social providers (optional): enable each one in Supabase, then list it in `QSTUDIO_SOCIAL_PROVIDERS`.
  Doctor fails if a listed provider is not enabled, and production refuses a name the sign-in screen does not
  know (google, github, gitlab, azure, apple, bitbucket).
- [ ] **Google sign-in and sign-up** (Phase 2.5; the sign-in screen leads with "Continue with Google"):
  1. Google Cloud console → APIs & Services → **OAuth consent screen**: app name "Qaulium Studio", the support
     email (`SUPPORT_EMAIL`), the authorised domain `qauliumai.com`, the Terms and Privacy URLs below; scopes
     `openid`, `email`, `profile` only.
  2. **Credentials → Create OAuth client ID → Web application.** Authorised JavaScript origin:
     `QSTUDIO_PUBLIC_URL`. Authorised redirect URI: **`https://<project-ref>.supabase.co/auth/v1/callback`**
     (Supabase shows it under Authentication → Sign In / Providers → Google).
  3. Supabase → Authentication → Sign In / Providers → **Google: on**, paste the client ID and secret. The
     secret lives only in Supabase, never on a Studio service.
  4. `QSTUDIO_SOCIAL_PROVIDERS=google` on the **api** service.
  5. Check: a new Google account reaches "One more step" (consent), then Studio; `qstudio doctor --cloud`
     passes "Supabase Auth settings". Google sign-in does not exist in the local `dev`/`off` sign-in modes
     (there is no identity provider there).
- [ ] **Terms of Service and Privacy Policy (mailbox and pages must exist before launch).** Set `TERMS_URL`
  and `PRIVACY_URL` (https) on the **api** service. Every new account (email or Google) must accept the
  documents in force: the server refuses to create an account whose identity has not recorded consent to
  exactly these URLs (`consent_required`). **Production refuses to start with sign-up on
  (`QSTUDIO_SIGNUP_ENABLED`, default on) unless both URLs are set**; `QSTUDIO_SIGNUP_ENABLED=off` closes
  sign-up (existing accounts still sign in).
- [ ] On the **api** service: `QSTUDIO_AUTH=supabase`, `QSTUDIO_SUPABASE_URL`, `QSTUDIO_SUPABASE_PUBLISHABLE_KEY`.
  On the **web** service: `QSTUDIO_SUPABASE_URL` too. Caddy puts that exact origin into the CSP's `connect-src`,
  and without it the browser cannot reach Supabase.
- [ ] Never set `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_SECRET_KEY` or `QSTUDIO_E2E_SUPABASE_SERVICE_KEY` on a
  Studio service: production refuses to start with them.
- [ ] Optional MFA for customers needs nothing more: TOTP is on by default in Supabase projects. Check
  Authentication → Multi-Factor.

**Success looks like:** `qstudio doctor --cloud` shows "Supabase signing keys" passing and "Supabase Auth
settings" with email confirmation on; a test account can sign up, verify, sign in, and sign out everywhere.

## 3b. The admin contract role (Phase 2.2)

The admin app reads and writes Studio's data only through the `admin_contract` schema
(`docs/architecture/ADMIN_CONTRACT.md`).

- [ ] After the first `qstudio migrate` (step 10), generate a password of 24 or more random characters and keep
  it in the password manager as `QSTUDIO_ADMIN_CONTRACT_PASSWORD`.
- [ ] Run `qstudio admin-contract enable-login` once with that variable set, against the production database, for
  example `railway run --service api` with the variable added for that one command only.
- [ ] Run `qstudio admin-contract status`: contract 2.0.0, role `qaulium_admin_contract`, login yes, superuser no, **grants outside
  admin_contract: 0**.

## 4. Email provider, with SPF, DKIM and DMARC

Studio itself sends no email in production in this release: alarm email (`QSTUDIO_SMTP_URL`,
`QSTUDIO_SMTP_FROM`) is **not in this release** (untested; production refuses those settings), so alarms use
webhooks. The SMTP account below is for Supabase's custom SMTP (sign-up confirmation, password reset; step 3a).
Invitations by email are not built (register A37).

- [ ] Create an account with a transactional email provider that offers SMTP. Verify a sending domain, for
  example `alerts.<your-domain>`.
- [ ] Add the DNS records the provider gives you:
  - **SPF**: a TXT record on the sending domain that includes the provider.
  - **DKIM**: the provider's selector records (TXT or CNAME).
  - **DMARC**: TXT on `_dmarc.<sending domain>`. Start with `v=DMARC1; p=none; rua=mailto:<your address>`, and
    move to `p=quarantine` once the reports are clean.
- [ ] Create SMTP credentials and note the URL form Studio expects:
  `smtps://<user>:<password>@<host>:465` (or `smtp+starttls://…:587`).

**Success looks like:** the provider shows the domain verified with SPF and DKIM passing; a test message from
the provider to a Gmail address shows `spf=pass`, `dkim=pass` and `dmarc=pass` under "Show original".

### 4a. Contact mailboxes (mailbox must exist before launch)

Studio shows these addresses to users; the code holds none, so an unset variable shows no address at all.
Only `qauliumai.com` is ours: never use a look-alike domain.

- [ ] `QSTUDIO_SUPPORT_EMAIL`, for example `support@qauliumai.com`: shown when an account is suspended or
  scheduled for deletion, and in `GET /health` (`contacts.support`). **Mailbox must exist before launch.**
- [ ] `QSTUDIO_SECURITY_CONTACT_EMAIL`, for example `security@qauliumai.com`: where security reports go
  (`GET /health`, `contacts.security`). **Mailbox must exist before launch.**
- [ ] Send a test message to each from an outside address and see it arrive.

## 5. Railway project and services

- [ ] Create one Railway project with one environment, `production`. Choose **one region** for every service
  and the bucket (`deploy/railway/.railway/railway.ts` uses `iad`), and write it down: it is your data
  residency (register A49).
- [ ] Connect the GitHub repository and choose the release branch, `release/phase1`. **Turn automatic deploys
  off** for the first push (register A42).
- [ ] Create the eight services from the repository (or from the release images pinned by digest:
  `docs/release/DEPLOY_TO_RAILWAY.md` section 4, route B). For each, set **Root directory** `/`, **Builder**
  Dockerfile, and these settings in the dashboard. The `.railway/railway.ts` file describes the same services,
  but it is applied only through the CLI (`cd deploy/railway && railway link && railway config plan`, then
  `railway config apply`) and is not verified against a live project. Check the plan output, or set the
  values by hand.

| Service | `RAILWAY_DOCKERFILE_PATH` | Start command | Healthcheck path / timeout | Pre-deploy | Replicas | Draining (s) |
|---|---|---|---|---|---|---|
| `web` | `deploy/railway/web.Dockerfile` | image default | `/healthz` / 120 | — | 1 | 15 |
| `api` | `deploy/railway/api.Dockerfile` | `python -m qstudio_api.start api` | `/readyz` / 300 | `python -m qstudio_api.migrate` | 1 (more later) | 30 |
| `scheduler` | `deploy/railway/scheduler.Dockerfile` | `python -m qstudio_api.start scheduler` | `/readyz` / 300 | — | **exactly 1** (register X11) | 30 |
| `worker-sim` | `deploy/railway/worker-sim.Dockerfile` | `python -m qstudio_api.start worker --kinds sim,loop,sweep` | `/readyz` / 300 | — | 1 | 120 (`QSTUDIO_WORKER_DRAIN_S=105`; register X05) |
| `worker-qpu` | `deploy/railway/worker-qpu.Dockerfile` | `python -m qstudio_api.start worker --kinds qpu` | `/readyz` / 300 | — | 1 | 60 (`QSTUDIO_WORKER_DRAIN_S=50`) |
| `metrics` | `deploy/railway/metrics.Dockerfile` | image default | `/health` / 120 | — | **exactly 1** (volume) | 0 |
| `logs` | `deploy/railway/logs.Dockerfile` | image default | `/health` / 120 | — | **exactly 1** (volume) | 0 |
| `otel-collector` | `deploy/railway/otel-collector.Dockerfile` | image default | `/` / 120 (`PORT=13133`) | — | 1 | 0 |

- [ ] Add one volume to `metrics` and one to `logs`, each mounted at `/storage`, with backups on.

- [ ] Restart policy: ON_FAILURE with 10 retries (Railway's default) on every service.
- [ ] Do not deploy yet.

**Success looks like:** eight services in one project, one environment and one region, each with its Dockerfile
path (or image digest) and settings as in the table, two volumes (`metrics`, `logs`), no domains, and automatic
deploys off.

## 6. Managed PostgreSQL and Redis (Valkey-compatible)

- [ ] Add Railway's **PostgreSQL** template and name the service `Postgres`. Turn on its volume backups
  (daily, with the longest retention your plan allows).
- [ ] Add Railway's **Redis** template and name the service `Redis`. It must require a password; Railway's
  template does, and production warns without one.
- [ ] Do not give either one a public TCP proxy, unless you need it for step 11's laptop check. If you add
  one, remove it afterwards.

**Success looks like:** both services are running and expose `DATABASE_URL` and `REDIS_URL` among their
variables; the Postgres volume shows a backup schedule.

## 7. The bucket for Studio's own objects, and its backup destination

Run results, datasets and artifacts go to an S3-compatible bucket (`QSTUDIO_S3_*`). **Railway buckets have no
automatic backups, snapshots, versioning or object lock.** Since Phase 2.5 M6 the `scheduler` backs the database
and this bucket up every 6 hours, encrypted, to a **separate backup bucket** (`docs/release/BACKUP_RESTORE.md` §1,
register A34). Production refuses to start the scheduler without it, and refuses Studio's own bucket or keys.

- [ ] Create a Railway bucket named `objects` in the same region. Note from its Credentials tab:
  `ENDPOINT`, `BUCKET`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY`, `REGION`, and whether it is virtual-hosted (new
  buckets) or path-style (older ones).
- [ ] At a second S3-compatible provider, create the **backup bucket** (for example `studio-backups`). Turn on
  versioning or object lock there if it is offered. Create keys that can read, write and delete only that bucket.
  Do not add a lifecycle rule that deletes faster than 9 weeks: Studio prunes it itself (48 h all, 14 days daily,
  8 weeks weekly).
- [ ] Put the backup bucket's endpoint, name and keys **only on the `scheduler` service** (step 9) and in the
  password manager.
- [ ] Optional: a plain mirror with `bucket-sync` (rclone) to a copy bucket (`BACKUP_RESTORE.md` §7); its keys stay
  off Railway, where the sync runs.

**Success looks like:** the Railway bucket's Credentials tab shows the five values; the backup bucket exists at
the second provider and its keys can list it (`aws s3 ls s3://studio-backups --endpoint-url <endpoint>` with those
keys).

## 8. Secrets: generate and store

Generate each value on your machine and paste it into the password manager first, then into Railway.

| Secret | How to generate | Where it goes | Notes |
|---|---|---|---|
| `QSTUDIO_SECRET_KEY` | `python3 -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` | shared variable | Seals every stored secret. **Keep an offline copy**: losing it makes sealed secrets unreadable. Rotation: `qstudio keys rotate` (`docs/deploy/operators/secret-key-rotation.md`) |
| `QSTUDIO_WORKLOAD_SECRET` | `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` | shared variable | Must differ from the key above. Rotating it means redeploying instances (`docs/release/SECRETS_ROTATION.md`) |
| Postgres and Redis passwords | generated by the Railway templates | referenced, never copied | rotate in Railway (`docs/release/SECRETS_ROTATION.md`) |
| Bucket credentials | generated by Railway (step 7) | referenced | — |
| SMTP credentials | the email provider (step 4) | Supabase custom SMTP only (step 3a) | never on a Studio service: alarm email is not in this release |
| `GROQ_API_KEY` | a **new** key in the Groq console | `api` | optional (assistant). Never the key once committed as backend/qroq.api (commit `c74b312`; `docs/release/INCIDENT_EXPOSED_KEY.md`): revoke that one first (register F19) |
| `QSTUDIO_BACKUP_KEY` | `python3 -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` | `scheduler` only | Encrypts every backup. **Not** the same value as `QSTUDIO_SECRET_KEY` (refused). **Two offline copies with two named holders**: without it no backup can be read. Rotation: new key here, old in `QSTUDIO_BACKUP_KEY_PREVIOUS` (`BACKUP_RESTORE.md` §1) |
| Backup bucket keys (`QSTUDIO_BACKUP_S3_ACCESS_KEY`, `_SECRET_KEY`) | the backup provider (step 7) | `scheduler` only | not the Studio bucket's keys (refused) |
| Second-provider keys (`RCLONE_CONFIG_DST_*`) | the mirror provider (optional, step 7) | only where the bucket sync runs | never on Railway |
| `QSTUDIO_RAILWAY_TOKEN` | Railway project settings, Tokens (a project token) | `api` and `scheduler`, later | only when you turn on deployments of customer workflows (`docs/release/RAILWAY_DRIVER.md`); not for the first push |
| `QSTUDIO_MONITOR_INGEST_TOKEN` | `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` | shared variable | the collector presents it to the API's span ingest (Monitor's services, step 5) |

Studio itself needs no identity secret: it verifies Supabase tokens with the project's public signing keys and
holds only the publishable key (step 3a).

**Success looks like:** the password manager holds `QSTUDIO_SECRET_KEY` (plus an offline copy, for example
printed and locked away) and `QSTUDIO_WORKLOAD_SECRET`; the two Studio secrets are different and
were generated, not typed.

## 9. Environment variables per service

Variables come from `backend/qstudio_api/qstudio_api/settings.py` (every one is declared there) and
`.env.example`. The images already set `QSTUDIO_ENV=production`, the production config files,
`QSTUDIO_SANDBOX=off`, `HOME=/tmp` and the role (`deploy/railway/api.Dockerfile`).

**Shared variables** (Project settings, Shared variables):

```text
QSTUDIO_SECRET_KEY=<step 8>
QSTUDIO_WORKLOAD_SECRET=<step 8>
QSTUDIO_SUPABASE_URL=<step 3a project URL, https://<project-ref>.supabase.co>
QSTUDIO_SUPABASE_PUBLISHABLE_KEY=<step 3a publishable key>
QSTUDIO_PUBLIC_URL=https://<step 2 hostname>
QSTUDIO_ADMINS=<your email, exactly as the identity provider sends it>
QSTUDIO_MONITOR_INGEST_TOKEN=<step 8>
```

**`api`, `scheduler`, `worker-sim`, `worker-qpu`** (the same block on each):

```text
QSTUDIO_DATABASE_URL=${{Postgres.DATABASE_URL}}
QSTUDIO_REDIS_URL=${{Redis.REDIS_URL}}
QSTUDIO_S3_ENDPOINT=${{objects.ENDPOINT}}
QSTUDIO_S3_BUCKET=${{objects.BUCKET}}
QSTUDIO_S3_ACCESS_KEY=${{objects.ACCESS_KEY_ID}}
QSTUDIO_S3_SECRET_KEY=${{objects.SECRET_ACCESS_KEY}}
QSTUDIO_S3_REGION=${{objects.REGION}}
QSTUDIO_S3_ADDRESSING=virtual
QSTUDIO_SECRET_KEY=${{shared.QSTUDIO_SECRET_KEY}}
QSTUDIO_WORKLOAD_SECRET=${{shared.QSTUDIO_WORKLOAD_SECRET}}
QSTUDIO_AUTH=supabase
QSTUDIO_SUPABASE_URL=${{shared.QSTUDIO_SUPABASE_URL}}
QSTUDIO_SUPABASE_PUBLISHABLE_KEY=${{shared.QSTUDIO_SUPABASE_PUBLISHABLE_KEY}}
QSTUDIO_SIGNUP_ENABLED=off
QSTUDIO_PUBLIC_URL=${{shared.QSTUDIO_PUBLIC_URL}}
QSTUDIO_CORS_ORIGINS=${{shared.QSTUDIO_PUBLIC_URL}}
QSTUDIO_ADMINS=${{shared.QSTUDIO_ADMINS}}
QSTUDIO_INSTANCES=off
QSTUDIO_INSTANCES_DRIVER=none
QSTUDIO_COMPUTE_DRIVER=none
QSTUDIO_DATABASE_DRIVER=none
QSTUDIO_FUNCTIONS_DRIVER=none
QSTUDIO_METRICS_URL=http://metrics.railway.internal:8428
QSTUDIO_LOGS_URL=http://logs.railway.internal:9428
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector.railway.internal:4318
QSTUDIO_MONITOR_INGEST_TOKEN=${{shared.QSTUDIO_MONITOR_INGEST_TOKEN}}
PORT=8080
```

**`scheduler` only**, in addition (backups, Phase 2.5 M6; `BACKUP_RESTORE.md` §1):

```text
QSTUDIO_BACKUP_KEY=<from the password manager>
QSTUDIO_BACKUP_S3_ENDPOINT=https://<backup provider endpoint>
QSTUDIO_BACKUP_S3_BUCKET=studio-backups
QSTUDIO_BACKUP_S3_ACCESS_KEY=<backup bucket key id>
QSTUDIO_BACKUP_S3_SECRET_KEY=<backup bucket secret>
QSTUDIO_BACKUP_S3_REGION=<region>
```

  Defaults: every 6 h (`QSTUDIO_BACKUP_INTERVAL_HOURS`, at most 6 in production), alert after 8 h
  (`QSTUDIO_BACKUP_ALERT_HOURS`), retention 48 h / 14 days / 8 weeks. The retention jobs for runs, run logs, Aiden
  chats and caches stay off (keep) until the owner approves periods (`QSTUDIO_RETAIN_RUNS_DAYS` and the others;
  `LEGAL_INPUTS.md` §4).

**`scheduler` only**, in addition (operations alerts, Phase 2.5 M7; §14 and `docs/operations/runbooks/README.md`):

```text
QSTUDIO_ALERT_WEBHOOK_URL=https://<on-call channel's incoming webhook>
QSTUDIO_ALERT_WEBHOOK_SECRET=<python3 -c "import secrets; print(secrets.token_urlsafe(48))">
QSTUDIO_KEY_ROTATED_ON=QSTUDIO_SECRET_KEY=<YYYY-MM-DD>,QSTUDIO_BACKUP_KEY=<YYYY-MM-DD>,GROQ_API_KEY=<YYYY-MM-DD>
```

  Production starts without the webhook but warns (`QSTUDIO_ALERT_WEBHOOK_URL is not set`): alerts are then only in
  the logs (`event=alert.firing`). A non-https URL is refused. `QSTUDIO_KEY_ROTATED_ON` is optional: without it the
  `key-rotation-due` alert has no data. Thresholds: `QSTUDIO_ALERT_THRESHOLDS=id=value,…` (ids in `config/alerts.yaml`).

- [ ] If the bucket's tab says path-style, use `QSTUDIO_S3_ADDRESSING=path`. The bucket reference names
  (`${{objects.ENDPOINT}}` …) are not verified on Railway (register X15). If a reference stays empty, paste
  the values from the Credentials tab instead.
- [ ] On `api`: `QSTUDIO_SUPPORT_EMAIL` and `QSTUDIO_SECURITY_CONTACT_EMAIL` (step 4a; production warns while
  they are unset).
- [ ] `QSTUDIO_SIGNUP_ENABLED=off` until the Terms of Service and Privacy Policy are published; then set
  `TERMS_URL` and `PRIVACY_URL` (both https) and remove it (production refuses sign-up without them).
- [ ] On `api`, optionally: `GROQ_API_KEY`. Do **not** set `QSTUDIO_SMTP_URL`, `QSTUDIO_SMTP_FROM` or
  `QSTUDIO_CLAMD`: alarm email and ClamAV scanning are not in this release, and production refuses them
  (uploads are unscanned by ClamAV in the beta, register F12).
- [ ] Leave `QSTUDIO_ERROR_TRACKING_DSN` unset (no SDK is wired; step 12).

**`web`:**

```text
PORT=8080
QSTUDIO_API_UPSTREAM=${{api.RAILWAY_PRIVATE_DOMAIN}}:${{api.PORT}}
```

**`worker-sim`:** add `QSTUDIO_WORKER_DRAIN_S=105`. **`worker-qpu`:** add `QSTUDIO_WORKER_DRAIN_S=50`.
**`metrics`:** `PORT=8428`. **`logs`:** `PORT=9428`. **`otel-collector`** (`PORT` is its health check; OTLP
stays on 4318):

```text
PORT=13133
QSTUDIO_METRICS_URL=http://metrics.railway.internal:8428
QSTUDIO_API_URL=http://api.railway.internal:8080
QSTUDIO_MONITOR_INGEST_TOKEN=${{shared.QSTUDIO_MONITOR_INGEST_TOKEN}}
```

- [ ] Never set these on Railway: `QSTUDIO_DB`, `QSTUDIO_OBJECTS_DIR`, `QSTUDIO_DEV_AUTH_SECRET`,
  `QSTUDIO_IBM_FAKE_BACKEND`, `QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION`, `QSTUDIO_MONITOR_PRIVATE_TARGETS`,
  `QSTUDIO_STORAGE_WEBHOOK_PRIVATE`, `QSTUDIO_EXPERIMENTAL_KUBERNETES`, or the unused provider variables
  from `.env.example` (register F21). Production refuses most of them.

**Success looks like:** each Python service shows the 25 variables above (26 on the workers), with references resolved (Railway
shows the resolved value on hover). `web` shows 2, `metrics` and `logs` 1, `otel-collector` 4. No value contains `example`, `localhost` or a plain `http://` other than the `*.railway.internal` addresses
(the same check as `DEPLOY_TO_RAILWAY.md` section 6).

## 10. Migrations as the pre-deploy step

The `api` service's pre-deploy command, `python -m qstudio_api.migrate`, runs `qstudio migrate`: every
missing migration step, once per deploy, under a PostgreSQL advisory lock. It runs before any replica starts.
The other services never migrate in production; with a schema behind the code, they refuse to become ready.
It checks every setting first (exit 2) and, with steps pending, takes a pre-migrate backup and refuses to
migrate when that fails (exit 4; Phase 2.5 M1). Rollback of a migration: `DEPLOY_TO_RAILWAY.md` section 8.

- [ ] Confirm the pre-deploy command on `api` (step 5). It is not set on the other services.

**Success looks like:** on the first deploy (step 11), the `api` deploy log shows the pre-deploy step finishing
with exit 0 before the service starts. Later, in the `api` service's shell, `qstudio migrate --check` exits 0.

## 11. First deploy, in order, and `qstudio doctor --cloud`

- [ ] Deploy `metrics` and `logs` and wait for their healthchecks, then `otel-collector`.
- [ ] Deploy `api`. The pre-deploy step migrates the empty database. Its healthcheck (`/readyz`) turns green
  when the database, schema, Redis and bucket all answer.
- [ ] Deploy `scheduler`, then `worker-sim` and `worker-qpu`, then `web`.
- [ ] If a service refuses to start, read its log: production prints **one** message listing every missing
  or invalid setting with its fix (`tests/unit/test_cloud_settings.py::test_one_message_lists_every_problem_with_its_fix`).
  Fix the variables, then redeploy.
- [ ] In the `api` service's shell (Railway dashboard), run:

```bash
qstudio doctor --cloud
```

It checks the settings, the database, schema and migration lock, Redis, the bucket (it writes, reads and
deletes a temporary object), the key against the database's key check, the Supabase signing keys, the instances
driver, and Monitor's stores (`backend/qstudio_api/qstudio_api/doctor_cloud.py`). It changes nothing else. To run it from
your machine instead (`railway run --service api uv run qstudio doctor --cloud`), the private hostnames
(`*.railway.internal`) do not resolve there. Point `QSTUDIO_DATABASE_URL` and `QSTUDIO_REDIS_URL` at the
public TCP proxies for that one run, then remove the proxies.

**Success looks like:** all eight services are "Active" with green healthchecks (`web`, `api`, `scheduler`,
`metrics`, `logs`); the
workers' logs show them waiting on their queues; `qstudio doctor --cloud` exits 0 with every check `pass` (a
`warn` for the error-tracking DSN is expected when it is unset).

## 12. Error tracking

No error-tracking SDK is wired in this release (register A38). Errors go to the JSON logs on stdout of each
service, with secrets and tokens redacted
(`tests/unit/test_cloud_settings.py::test_json_logs_are_the_production_default_and_redact_secrets`).

- [ ] Decide whether the beta needs one now; adding it is engineering work (Phase 2).
- [ ] Until then, use Railway's log search on each service. Save the searches `"level": "ERROR"` and
  `"status": 500` (or the equivalent filter) for `api`, `scheduler` and the workers.

**Success looks like:** a deliberate bad request (for example `GET /api/v1/does-not-exist` once the domain is
live) appears in the `api` logs as one JSON line with a `request_id`, and no line contains a bearer token.

## 13. Backups and a restore drill

Since Phase 2.5 M6 the `scheduler` takes the backups itself (`docs/release/BACKUP_RESTORE.md` §1): nothing to
schedule by hand. Check them, then drill.

- [ ] After the first deploy, within 10 minutes: a first backup exists and verifies (the scheduler takes it at start;
  `backup-stale` waits a 30-minute startup grace on a fresh deploy, then fires if no backup succeeded) (from the `scheduler` service's
  shell, or your machine with the scheduler's variables):

```bash
qstudio backup status
qstudio backup list
qstudio backup verify latest --sample all
```

- [ ] `GET https://<hostname>/api/health` shows `data_safety.backup.configured: true`, `stale: false`, and
  `data_safety.alerts: []`.
- [ ] **Restore drill on staging, before launch and then monthly**, timed with the RTO worksheet of
  `BACKUP_RESTORE.md` §5 (target: 4 hours from declaring the incident to serving again; backup age at the incident
  at most 6 hours). Restore into scratch, with a scratch PostgreSQL database for the dump:

```bash
qstudio backup drill
qstudio backup restore latest --into /tmp/drill-restore --pg-scratch-url "$SCRATCH_PGURL"
```

- [ ] Optional: Railway volume backups on `Postgres` (daily + weekly), and the manual tools of
  `BACKUP_RESTORE.md` §6-§7 (`platform_backup.py`, `bucket-sync`).
- [ ] Read the [disaster recovery runbook](../operations/runbooks/disaster-recovery.md) and fill in its Roles table.

**Success looks like:** `qstudio backup status` exits 0; `verify` and `restore` print every check `ok`; the drill
worksheet is filled in, with its total under 4 hours, and kept with the release evidence.

## 14. Monitoring and alerts

Monitor is on in the production profile, with its stores (`metrics`, `logs`) and collector (`otel-collector`) as
their own services (step 5; register X02). Its alarms and uptime checks run inside the system they watch, so add
an external check too:

- [ ] In Studio, open Monitor and check its status: both stores answer, with the configured retention
  (`config/platform.production.yaml`, `retention.metrics_days` and `logs_days`).

- [ ] Use Railway's per-service metrics (CPU, memory, network) and logs, and turn on whatever deploy-failure
  and crash notifications your Railway workspace offers (check its settings; not verified in this phase).
- [ ] Add an **external** uptime check (any uptime service) on `https://<hostname>/healthz` and
  `https://<hostname>/api/readyz` every minute, alerting your phone and email. Add it right after step 17.
- [ ] Alert on **data safety and the scheduler** too: point the external check at `https://<hostname>/api/health`
  every 5 minutes as a keyword check, alerting when the body does not contain `"alerts":[]` (no space: the API answers compact JSON; alert
  `health-alerts-present`: `backup_stale`, `ledger_drift`, `ledger_check_stale`, `scheduler_down`). This is the
  dead man's switch for the scheduler, which evaluates every other alert.
- [ ] Turn on the uptime service's **TLS certificate** check for `https://<hostname>` (alert 14 days before expiry,
  `tls-certificate-expiry`). Railway issues and renews the certificate; the check catches a broken renewal or DNS.
- [ ] **Operations alerts (M7).** Create an incoming webhook in the on-call channel (Slack, Discord, or any HTTPS
  receiver that accepts JSON; the body has a `text` field), set `QSTUDIO_ALERT_WEBHOOK_URL` and
  `QSTUDIO_ALERT_WEBHOOK_SECRET` on `scheduler` (§9), redeploy it, then run
  `railway run --service scheduler qstudio alerts test`: the channel shows "test-notification". The receiver may
  check `X-Qstudio-Signature` (`t=<unix>,v1=<HMAC-SHA256 of "<t>.<body>">`). The catalogue is `config/alerts.yaml`
  (27 alerts; `qstudio alerts list`); each names its runbook in `docs/operations/runbooks/`.
- [ ] Turn on Railway's usage alerts (soft limit) and look at the volume graphs of Postgres, `metrics` and `logs`
  (alert `volume-usage`, external: Railway has no per-volume alert we can configure from code).
- [x] Owner decision (2026-11-10): production **refuses** to start the scheduler without
  `QSTUDIO_ALERT_WEBHOOK_URL` (or with `QSTUDIO_ALERTS=off`). `QSTUDIO_ALLOW_NO_ALERTS=yes` starts it anyway for
  staging and one-off use only: logged at start, the critical alert `alerts_not_delivered` in `/api/health`, and
  `qstudio doctor --cloud` and `qstudio verify-deploy` fail. Never leave it set in production.
- [ ] Every outside check above, with exact steps and what "working" looks like, is in
  [OWNER_ACTIONS.md](OWNER_ACTIONS.md). When one is confirmed, add its id to `QSTUDIO_OUTSIDE_CHECKS_CONFIRMED`
  on `api` (`uptime`, `health-keyword`, `tls`, `railway-usage`, `on-call-webhook`, `key-rotation`);
  `verify-deploy` warns about the rest.
- [ ] On staging, after warm-up: `qstudio alerts verify-metrics --metrics-url <metrics URL>` (OWNER_ACTIONS.md
  §7). A metrics alert still `unverified` after the first staging run is a **go/no-go** item.
- [ ] Write down who is on call (for the beta, you) and how an alert reaches you (register A40).

**Success looks like:** stopping `api` for a minute (or a failed deploy) produces an alert at your phone
within 5 minutes, and the alert clears when it is back; `qstudio alerts test` reaches the on-call channel; stopping
`scheduler` for 10 minutes makes the `/api/health` keyword check alert (`scheduler_down`).

## 15. Spend caps and hard usage limits

- [ ] Railway, per service: set the per-replica CPU and memory limits. Starting points from the
  production-like profile (`docker-compose.production-like.yml`): `api` 1.5 GB, `scheduler` 1 GB, `worker-sim` 2 GB, `worker-qpu` 768 MB, `web` 256 MB, `metrics` 384 MB, `logs` 192 MB, `otel-collector` 128 MB.
- [ ] Replicas: `scheduler`, `metrics` and `logs` exactly 1; `worker-sim` 1 until you see queue waits.
- [ ] Studio's own caps (already in the release; change them only on purpose): instances, replicas and sizes
  in `config/instances.production.yaml`, runs per org, uploads and simulation sizes (`sim_*`) in `config/plans.yaml`, resource quotas in
  `config/platform.production.yaml`, simulator limits (`QSTUDIO_MENOS_MEMORY_MB`, `QSTUDIO_MENOS_TIME_BUDGET_S`,
  `QSTUDIO_MAX_SIM_QUBITS`, `QSTUDIO_SWEEP_MAX_POINTS`). Usage takes batteries at the beta prices
  (`billing.charge: true` since 2026-11-06), so an empty battery or a used-up budget stops runs as well as the plan
  limits; no money is charged (there is no payment provider).
- [ ] Check the workspace soft and hard limits from step 1 again against the first day's usage.

**Success looks like:** every service shows a memory limit; the Usage page projects a month under the soft
limit.

## 16. Security sign-off before any public URL

The Phase 1.6 procedure (`docs/deploy/operators/signoff.md`, evidence in `docs/THREAT_MODEL.md`). A person
does this, never a tool.

- [ ] The reviewer reads `docs/THREAT_MODEL.md` (including "Open items for the reviewer"),
  `docs/release/HARDENING.md`, `docs/release/KNOWN_ISSUES.md` and `docs/release/NOT_COVERED_REGISTER.md`.
- [ ] The reviewer runs, on the commit being deployed:

```bash
uv run pytest -m "not slow" -q
uv run python scripts/security_scan.py
```

  plus the integration tests against a compose stack, as in the procedure. The scan must show no unaccepted high
  or critical finding, and no acceptance in `config/security-accepted.yaml` may expire before launch day
  (10 expire on 2026-11-23, register F22).
- [ ] Before the repository or any image becomes public: the Groq key once committed as backend/qroq.api (`docs/release/INCIDENT_EXPOSED_KEY.md`) is revoked and
  removed (register F19).
- [ ] The reviewer creates `docs/SECURITY_SIGNOFF.md` with `Reviewer: <name>`, `Date: <YYYY-MM-DD>` and
  `Scope: <what was reviewed, at which commit>`. On Railway that file does not reach the API image
  (register X07). For the beta, the signed file is the gate for step 17, which you do by hand. The in-app
  exposures it unlocks stay off on Railway.

**Success looks like:** `docs/SECURITY_SIGNOFF.md` exists with a named reviewer and a date, and on a checkout
`uv run python -c "from qstudio_api.security_gate import signoff; print(signoff())"` prints `'signed': True`.

## 17. Public domain, DNS and TLS on `web`

- [ ] Only now: in the `web` service's settings, add the custom domain from step 2. Add **no** domain to any
  other service, and generate no Railway domain.
- [ ] At your DNS provider, add the record Railway shows (a CNAME, plus the verification TXT if it is asked
  for). Wait until Railway shows the certificate as issued.
- [ ] `QSTUDIO_PUBLIC_URL` (step 9) must equal `https://<hostname>` exactly.

**Success looks like:** `curl -sI https://<hostname>/healthz` answers `200` with a `strict-transport-security`
header. `curl -sI http://<hostname>/` should redirect to https (Railway's edge; check it, it was not verified
in this phase).

## 18. Smoke tests after deploy

- [ ] From your machine:

```bash
uv run qstudio doctor --cloud --url https://<hostname>
```

  This checks web `/healthz`, `/api/healthz` and `/api/readyz` with its reasons.
- [ ] The cloud smoke test (`tests/integration/test_cloud_smoke.py`) runs against the local **production-like**
  profile, not against Railway. Run it on the release commit before the push, as in
  `docs/release/DEPLOY_TO_RAILWAY.md`:

```bash
uv run python scripts/production_like_env.py
docker compose -f docker-compose.production-like.yml --env-file .env.production-like build
QSTUDIO_IT_CLOUD=1 uv run pytest -m integration -rs -s tests/integration/test_cloud_smoke.py
```

- [ ] On Railway, run the golden path with `qstudio verify-deploy https://<hostname>` and the deployment's test
  account (`QSTUDIO_VERIFY_EMAIL`, `QSTUDIO_VERIFY_PASSWORD`; `DEPLOY_TO_RAILWAY.md` section 9): health and
  readiness, sign-in, a project, a template run on the simulator, its artifacts, the Battery ledger. Or the CI
  job *Verify deploy*. Staging first (`DEPLOY_TO_RAILWAY.md` section 15).

**Success looks like:** `doctor --cloud --url` exits 0; the smoke test passes locally; `verify-deploy` exits 0
against the deployment. **A release is not marked live until it does.**

## 19. Admin account bootstrap

Users are created on first sign-in. A user is a platform admin when their token's `email` claim is listed in
`QSTUDIO_ADMINS` (`backend/qstudio_api/qstudio_api/batteries.py`). Each user is admin of their own personal org.

- [ ] Open `https://<hostname>` and sign in with your Supabase account (step 3a). Copy the session's access
  token from the browser (or `qstudio login --url https://<hostname>/api`) into `$TOKEN`.
- [ ] Check it from the CLI:

```bash
uv run qstudio login --url https://<hostname>/api
curl -fsS https://<hostname>/api/me -H "Authorization: Bearer $TOKEN"
```

**Success looks like:** `/api/me` shows your email with `"auth": "supabase"` and `"platform_admin": true`.
Another user's token gets `"platform_admin": false`. Plans and batteries are managed in Qaulium Admin: the
in-Studio `/api/admin/orgs` routes answer 404 `not_in_this_release` in production.

## 19a. The admin app (separate repository, separate service)

The staff dashboard lives in a separate admin repository and has its own deployment guide
(its DEPLOY guide, in that repository's docs folder). In short:

::: v-pre
- [ ] Create a **second** Supabase project for staff: public sign-up off, TOTP on, asymmetric signing keys,
  custom SMTP, and the invite template's link set to `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=invite`.
:::
- [ ] Create its own Railway service from that repository. Its variables are listed in its `.env.example`:
  `ADMIN_DATABASE_URL`, `ADMIN_CONTRACT_DATABASE_URL` (Studio's database as `qaulium_admin_contract`, admin contract 2.0.0), the staff
  project's keys, and the **customer** project's secret key. That is the only place the customer project's
  secret key exists.
- [ ] Keep it **unexposed** until the security sign-off (step 16). Use `ADMIN_IP_ALLOWLIST` if it needs a domain
  earlier.
- [ ] Bootstrap the first super admin once:
  `ADMIN_BOOTSTRAP_EMAIL=<you> python -m scripts.bootstrap_super_admin`. No default password, no seed account.
- [ ] Back up the admin database. The audit log is append-only, so export it before any restore.

**Success looks like:** the admin app starts (it refuses on a contract-version mismatch); the first super admin
signs in with an authenticator code; a test suspension in the admin app makes Studio refuse that account
within 5 seconds.

## 20. Rollback plan

Write this down before launch and keep it next to the alert phone.
The full procedure, for Railway and for a Compose host, is `docs/release/ROLLBACK.md`; the summary:

- [ ] **Code only (no schema change in the release):** in the Railway dashboard, redeploy the previous
  successful deployment of each service that changed, `api` first. Migrations are append-only and forward-safe
  (`docs/release/COMPATIBILITY.md`), so the previous code runs on the same schema.
- [ ] **Release with a schema change:** the release step writes a pre-migrate backup (Phase 2.5 M1; its path or
  object is in the `api` pre-deploy log); a hand-taken one (step 13) before deploying is a second copy. To roll
  back: stop `scheduler` and the workers, restore that dump, then redeploy the previous deployments:

```bash
uv run python scripts/platform_backup.py restore --db "$PGURL" --in backups/platform-<time>.dump --recreate
```

- [ ] **Secret key:** never change `QSTUDIO_SECRET_KEY` as a rollback. A changed key without rotation stops
  every service (fail closed). Use `qstudio keys rotate` as documented.
- [ ] **Bucket:** restore the objects of a backup into a new bucket (`docs/operations/runbooks/disaster-recovery.md`
  §2), or from a `bucket-sync` mirror by swapping its remotes (`docs/release/BACKUP_RESTORE.md` §7), then point
  `QSTUDIO_S3_*` at the restored bucket.
- [ ] **Take the site off the internet:** remove the custom domain from `web`. Studio keeps running privately.

**Success looks like:** the plan is written down with the exact dump to use, and a rehearsal shows that
redeploying the previous `api` deployment brings `/api/readyz` back to 200.

## 21. Launch-day verification

- [ ] `uv run qstudio doctor --cloud --url https://<hostname>` exits 0.
- [ ] `uv run qstudio verify-deploy https://<hostname>` exits 0 (production test account).
- [ ] In the `api` service's shell: `qstudio doctor --cloud` exits 0 and `qstudio migrate --check` exits 0.
- [ ] Every service is Active, with one replica of `scheduler`.
- [ ] The response headers of `https://<hostname>/` include `content-security-policy`,
  `strict-transport-security`, `x-frame-options: DENY` and `x-content-type-options: nosniff`.
- [ ] A cross-origin request from another origin is refused by CORS (only `QSTUDIO_PUBLIC_URL` is allowed).
- [ ] **Client IP check (register X15):** from two different networks, make a request and look for the
  client IPs the `api` logs record. If every request shows the same address (Railway's edge), clients share
  the per-IP rate limits (for example 60 failed credentials per 5 minutes for everyone together). Then either
  set `QSTUDIO_TRUSTED_PROXIES` once Railway's forwarding is verified, or raise the per-IP limits
  (`QSTUDIO_RATE_LIMIT_AUTH`, `QSTUDIO_RATE_LIMIT_AUTH_FAILURES`) for the beta.
- [ ] Sign-in works for the admin and for one non-admin beta user; the non-admin cannot see `/api/admin/orgs`.
- [ ] A template workflow runs on `worker-sim` and its artifact downloads.
- [ ] Off as planned: `/api/v1/platform/config` shows Storage, Databases, Functions and Compute off; the
  agent panel is not shown; deploying a workflow answers that deployments are not configured
  (`QSTUDIO_INSTANCES_DRIVER=none`).
- [ ] Today's database backup and bucket copy exist, and the restore drill is on record (step 13).
- [ ] The external uptime check is green and a test alert reached you (step 14).
- [ ] The soft and hard spend limits are set (steps 1 and 15).
- [ ] `docs/SECURITY_SIGNOFF.md` is signed (step 16), and the Groq key once committed as backend/qroq.api (`docs/release/INCIDENT_EXPOSED_KEY.md`) is revoked
  (register F19).
- [ ] The scan acceptances in `config/security-accepted.yaml` expire after the next review date you have
  planned (register F22).
- [ ] Beta users have the sign-in instructions (step 3) and know the beta's limits: no payments (no money is
  charged), usage spends batteries at beta prices, English only, and the items in `docs/release/NOT_COVERED_REGISTER.md`.

**Success looks like:** every box above is ticked on launch day, with the date and your name at the bottom of
your copy.

:::
