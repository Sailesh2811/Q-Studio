# Deploy Qaulium Studio to Railway

Status: **complete for `v0.9.0-beta.1` (Phase 1.12 M5)**, not yet run against a live Railway project. This
guide takes you from an empty Railway project to a working Studio: the services, the variables of each one,
the order to start them, migrations as the pre-deploy step, how to check everything with
`qstudio doctor --cloud`, and how to roll back. Nothing in this repository has been deployed to Railway; you
apply it yourself, with your own account and credentials. No credential is stored in the repository.

How this page is tested: every command that can run without Railway is marked for `scripts/doc_tests.py`.
The secret generators run in the backend CI job (`offline`). The local rehearsal in section 11 runs, command
by command, against the **production-like** compose profile in the CI `production-like` job (`prodlike`),
after the cloud smoke test. Commands that need a Railway project or token are marked `skip`, with the
reason. `docs/release/CLOUD_CONFIG_CHECKLIST.md` is the same procedure as a tick-box list for launch day,
with the accounts, DNS, email, backups and monitoring around it. The two pages agree; if they ever differ,
the checklist is the one to fix.

::: v-pre

## 1. What runs where

One repository, eight Railway services built from `deploy/railway/` (or pulled as release images), and three
managed pieces. The Python services share one image recipe and differ only in their **role**
(`QSTUDIO_ROLE`).

| Service | Dockerfile (`RAILWAY_DOCKERFILE_PATH`) | Release image | What it does | Volume | Public domain |
|---|---|---|---|---|---|
| `web` | `deploy/railway/web.Dockerfile` | `ghcr.io/<owner>/qstudio-web` | Caddy: the canvas and the docs (static), proxies `/api` to `api` over the private network | — | yes, **only after the security sign-off** (section 9) |
| `api` | `deploy/railway/api.Dockerfile` | `ghcr.io/<owner>/qstudio-api` | the HTTP API, stateless; scales to N replicas; its pre-deploy command migrates | — | no |
| `scheduler` | `deploy/railway/scheduler.Dockerfile` | `ghcr.io/<owner>/qstudio-scheduler` | every background loop (Batteries recharge, instance ticks, reconciler, events, retention and Trash sweeps, catalog sync, Monitor's log shipping, scrapes and alarms) | — | no |
| `worker-sim` | `deploy/railway/worker-sim.Dockerfile` | `ghcr.io/<owner>/qstudio-worker-sim` | runs simulations (`sim`, `loop`, `sweep` queues; MENOS, Aer; CPU, linux/amd64) | — | no |
| `worker-qpu` | `deploy/railway/worker-qpu.Dockerfile` | `ghcr.io/<owner>/qstudio-worker-qpu` | submits and follows QPU jobs (`qpu` queue) | — | no |
| `metrics` | `deploy/railway/metrics.Dockerfile` | `ghcr.io/<owner>/qstudio-metrics` | Monitor's metrics store (VictoriaMetrics) | `/storage` | no |
| `logs` | `deploy/railway/logs.Dockerfile` | `ghcr.io/<owner>/qstudio-logs` | Monitor's log store (VictoriaLogs) | `/storage` | no |
| `otel-collector` | `deploy/railway/otel-collector.Dockerfile` | `ghcr.io/<owner>/qstudio-otel-collector` | receives OTLP from the services and instances; metrics to `metrics`, traces to the API | — | no |
| `Postgres` | Railway's PostgreSQL template | — | the platform database | managed | no |
| `Redis` | Railway's Redis template | — | run queues, the event bus, rate-limit counters | managed | no |
| bucket `objects` | a Railway bucket | — | results, datasets and artifacts (S3-compatible) | managed | Railway buckets are on the public network |

`deploy/railway/instance.Dockerfile` builds a ninth image, `ghcr.io/<owner>/qstudio-instance`. It is not a
service you create: it is the runtime the `railway` instances driver starts for each deployed workflow
(`QSTUDIO_RAILWAY_RUNTIME_IMAGE`, section 10).

No build-worker service exists: the Build Factory compiles inside the API and the workers (register X03).
Off in the beta production profile (`config/platform.production.yaml`, `FEATURE_FLAGS.md`): Storage, Databases,
Functions and Compute (they need the Docker socket), the code sandbox, the agent panel, the Kubernetes drivers,
and deployments of customer workflows until you turn on the `railway` driver (section 10). **Monitor is on**,
with its three services above.

## 2. Before you start

- A Railway workspace on a plan that allows the replicas you want and volumes (Hobby or Pro). Set its soft and
  hard spend limits first (`CLOUD_CONFIG_CHECKLIST.md` step 1).
- The Railway CLI on your machine, logged in (`railway login`), only if you use section 4's config-as-code
  route or `railway run`.
- A checkout of the release tag, `v0.9.0-beta.1`, with `uv sync` done (the commands below run from it).
- A hosted Supabase project for sign-in, with its URL and **publishable** key (`CLOUD_CONFIG_CHECKLIST.md`
  step 3a). Production accepts no other sign-in: generic OIDC is not in this release for production.
- If you deploy **images** instead of building from the repository (section 4, route B): the release
  workflow (`.github/workflows/release.yml`) pushed them to GitHub Container Registry and attached
  `images-0.9.0-beta.1.txt` (one line per image: name, tag, `sha256` digest) to the GitHub Release. Packages
  pushed for the first time are **private**: in GitHub, open each `qstudio-*` package, *Package settings*,
  *Change visibility*, **Public**, once. Railway then pulls them on any plan without registry credentials.

## 3. Step 1: the project, the environment and the managed pieces

1. Create one Railway project with one environment, `production`. Choose **one region** for every service and
   the bucket (`railway.ts` uses `iad`) and write it down: it is your data residency.
2. Add Railway's **PostgreSQL** template and name the service `Postgres`. Turn on its volume backups (daily).
3. Add Railway's **Redis** template and name the service `Redis` (it requires a password; keep it so).
4. Create a bucket named `objects` in the same region. Its Credentials tab shows `ENDPOINT`, `BUCKET`,
   `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY` and `REGION`, and whether it uses virtual-hosted (new buckets) or
   path-style (older buckets) addressing.

Railway buckets are S3-compatible, reachable on the **public** network only, and have **no automatic backups,
versioning or object lock**: Studio's scheduled backup copies it, encrypted, to a separate backup bucket (`BACKUP_RESTORE.md` §1, Phase 2.5 M6).

**Success:** `Postgres` and `Redis` are running and list `DATABASE_URL` and `REDIS_URL` among their variables;
the bucket's Credentials tab shows the five values.

## 4. Step 2: the eight services

Create each service from section 1's table, with **no domain**. Two routes give the same result:

**Route A, build from the repository (the default).** *New service, GitHub repo*, the release branch
`release/phase1`, **automatic deploys off** for the first push. **Root directory** `/` (the Dockerfiles copy
`backend/`, `config/`, `templates/`, `frontend/`, `docs/`, `deploy/` from the root), **Builder** Dockerfile,
`RAILWAY_DOCKERFILE_PATH` as in the table below. `deploy/railway/.railway/railway.ts` declares the same
services, settings, volumes and variables; it is applied only through the CLI and has not been checked against
a live project, so read the plan before applying it:

<!-- doctest: skip reason="needs a Railway project and your token (railway.ts was type-checked offline against railway@3.16.0, not applied)" -->
```bash
cd deploy/railway
railway link
railway config plan
railway config apply
```

**Route B, release images (pinned).** *New service, Docker image*, the image from `images-0.9.0-beta.1.txt`
**with its digest**, for example `ghcr.io/<owner>/qstudio-api:0.9.0-beta.1@sha256:<digest>`. The images carry
their start command; set the pre-deploy command, healthcheck, replicas and draining as below. An upgrade is a
new image reference per service.

| Service | Start command (image default) | Healthcheck path / timeout | Pre-deploy command | Replicas | Draining seconds | Memory limit (start) |
|---|---|---|---|---|---|---|
| `web` | `caddy run --config /etc/caddy/Caddyfile` | `/healthz` / 120 s | — | 1 | 15 | 256 MB |
| `api` | `python -m qstudio_api.start api` | `/readyz` / 300 s | `python -m qstudio_api.migrate` | 1 (more later; stateless) | 30 | 1.5 GB |
| `scheduler` | `python -m qstudio_api.start scheduler` | `/readyz` / 300 s | — | **exactly 1** | 30 | 1 GB |
| `worker-sim` | `python -m qstudio_api.start worker --kinds sim,loop,sweep` | `/readyz` / 300 s | — | 1–N | 120 | 2 GB |
| `worker-qpu` | `python -m qstudio_api.start worker --kinds qpu` | `/readyz` / 300 s | — | 1 | 60 | 768 MB |
| `metrics` | `start.sh metrics_days … -storageDataPath=/storage` | `/health` / 120 s | — | **exactly 1** (volume) | 0 | 384 MB |
| `logs` | `start.sh logs_days … -storageDataPath=/storage` | `/health` / 120 s | — | **exactly 1** (volume) | 0 | 192 MB |
| `otel-collector` | `--config=/etc/otelcol/config.yaml` | `/` / 120 s (its `health_check` extension on `PORT` 13133) | — | 1 | 0 | 128 MB |

Then, for `metrics` and `logs`: **add a volume** mounted at `/storage` (one per service; Railway allows no
replicas with a volume) and turn on its backups. Restart policy ON_FAILURE with 10 retries (Railway's default)
on every service. Memory limits are the production-like profile's (`docker-compose.production-like.yml`).

Why these values:

* **Pre-deploy on `api` only.** Railway runs the pre-deploy command once per deploy in a separate container,
  between build and start, with the private network and the variables (no volumes). A non-zero exit stops the
  deploy. `qstudio migrate` takes a PostgreSQL advisory lock, so even two overlapping deploys never race. The
  API, scheduler and workers **never migrate on start** in production: with a schema behind the code they
  refuse to start (`/readyz` answers 503 and names it).
* **Healthchecks** run only while a deploy starts (Railway does not poll them afterwards). `/readyz` checks the
  database, the schema, Redis and the bucket and answers 503 with the reasons; `/healthz` checks only the
  process. On the workers `/readyz` also checks the lease heartbeat; on the scheduler's leader, that every
  background loop finished a pass recently (Phase 2.5 M5). The collector answers on its `health_check`
  extension. Requests come from `healthcheck.railway.app`; no host check refuses them. After the deploy, the
  external uptime check and `qstudio verify-deploy` (section 9) watch the public ones.
* **Draining seconds** (`RAILWAY_DEPLOYMENT_DRAINING_SECONDS`): Railway sends SIGTERM, waits this long, then
  SIGKILL; the default is 0. The API finishes in-flight requests within it. A worker takes no new run and gives
  the one in hand `QSTUDIO_WORKER_DRAIN_S` to finish (105 s on `worker-sim`, 50 s on `worker-qpu`, set in
  section 6; default: the draining time less 10 s); a run still going then is **handed back** at once: a
  simulator, loop or sweep run is delivered again to another worker, a hardware run that started is failed
  ("Worker shut down", never resubmitted; its provider jobs are reconciled). The scheduler starts no new loop
  pass and waits up to `QSTUDIO_SCHEDULER_DRAIN_S` for the passes in progress, then gives up its leader lock.
  Only a SIGKILL before the hand-back (an out-of-memory kill) falls back to the lease: it expires and the queue
  reaper applies the same rule (KI-RUN-1, fixed in Phase 2.5 M1). Roll every worker to the same version: a worker
  from before Phase 2.5 M1 holds no lease, so its running runs would be taken as orphans.
* **One scheduler.** Run one replica. A leader lock in the database keeps the loops in one process: a second
  replica (for example during a deploy) stays on standby and takes over when the first one's lock expires (register X11).
* **PORT.** Every Studio HTTP service listens on `[::]:$PORT` (IPv4 and IPv6; private networks created before
  2025-10-16 are IPv6-only); the stores listen on their own ports with `-enableTCP6`. Set `PORT` per service
  as in section 6 so the private addresses below are right.

**Success:** eight services in one project, environment and region, each with its source and the settings
above, two volumes (`metrics`, `logs`), no domains, automatic deploys off. Nothing deployed yet.

## 5. Step 3: the secrets

Generate each value on your machine, keep it in a password manager first, then create it in Railway as a
**shared variable** (project settings, Shared variables). Never reuse one value for two settings.

<!-- doctest: offline -->
```bash
# QSTUDIO_SECRET_KEY: 32 random bytes, base64. Keep an offline copy: losing it makes sealed secrets unreadable.
python3 -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
# QSTUDIO_WORKLOAD_SECRET: signs the credentials of deployed workflows (must differ from the key above).
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
# QSTUDIO_MONITOR_INGEST_TOKEN: the collector presents it to the API's span ingest.
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

| Shared variable | Value |
|---|---|
| `QSTUDIO_SECRET_KEY` | the first command's output |
| `QSTUDIO_WORKLOAD_SECRET` | the second command's output |
| `QSTUDIO_MONITOR_INGEST_TOKEN` | the third command's output |
| `QSTUDIO_SUPABASE_URL` | the Supabase project URL (`https://<project-ref>.supabase.co`) |
| `QSTUDIO_SUPABASE_PUBLISHABLE_KEY` | the project's publishable key (never the secret or service-role key) |
| `QSTUDIO_PUBLIC_URL` | `https://<the hostname you will give the web service>` |
| `QSTUDIO_ADMINS` | the platform admins' emails, exactly as the provider sends them |

PostgreSQL, Redis and bucket credentials are generated by Railway and **referenced**, never copied. Rotation
of every secret: `SECRETS_ROTATION.md`.

**Success:** the seven shared variables exist; the three generated values are different and were generated,
not typed.

## 6. Step 4: variables per service

Every variable is declared in `backend/qstudio_api/qstudio_api/settings.py` and listed, with its default and the
services that read it, in `ENVIRONMENT.md`. The images already set `QSTUDIO_ENV=production`,
`QSTUDIO_PLATFORM_CONFIG=/app/config/platform.production.yaml`,
`QSTUDIO_INSTANCES_CONFIG=/app/config/instances.production.yaml`, `QSTUDIO_SANDBOX=off`, `HOME=/tmp` and the role.

### `api`, `scheduler`, `worker-sim`, `worker-qpu` (the same block on each)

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

* If the bucket is path-style, use `QSTUDIO_S3_ADDRESSING=path`. The bucket reference names
  (`${{objects.ENDPOINT}}` …) are not verified on Railway (register X15): if one stays empty, paste the value
  from the bucket's Credentials tab instead.
* `DATABASE_URL` and `REDIS_URL` (Railway's own names) are accepted too when the `QSTUDIO_` ones are not set.
* `QSTUDIO_SIGNUP_ENABLED=off` until the Terms of Service and Privacy Policy are published (then set `TERMS_URL`
  and `PRIVACY_URL`, both https, and remove it). The web service needs `QSTUDIO_SUPABASE_URL` too (CSP).
* Optional: `GROQ_API_KEY` on `api` (assistant), `QSTUDIO_ERROR_TRACKING_DSN` (validated only: no SDK is wired in
  this release; errors are in the JSON logs).
* On `scheduler` (Phase 2.5 M7, operations alerts): `QSTUDIO_ALERT_WEBHOOK_URL` (https incoming webhook of the
  on-call channel) and `QSTUDIO_ALERT_WEBHOOK_SECRET` (signs it). Without them production starts and warns, and
  alerts reach only the logs (`event=alert.firing`). Check delivery with `railway run --service scheduler qstudio
  alerts test`; list and evaluate with `qstudio alerts list` / `qstudio alerts check`
  (`docs/operations/runbooks/README.md`, `CLOUD_CONFIG_CHECKLIST.md` §14 for the external uptime and TLS checks).
* **Not in this release** in production, refused at start-up if set: `QSTUDIO_SMTP_URL`/`QSTUDIO_SMTP_FROM` (alarm
  email; alarms use webhooks), `QSTUDIO_CLAMD` (ClamAV upload scanning), `QSTUDIO_AUTH=oidc`,
  `QSTUDIO_INSTANCES=on` before section 10's condition is met.
* Never set: `QSTUDIO_DB`, `QSTUDIO_OBJECTS_DIR`, `QSTUDIO_DEV_AUTH_SECRET`, `QSTUDIO_IBM_FAKE_BACKEND`,
  `QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION`, `QSTUDIO_MONITOR_PRIVATE_TARGETS`, `QSTUDIO_STORAGE_WEBHOOK_PRIVATE`,
  `QSTUDIO_EXPERIMENTAL_KUBERNETES`. Production refuses them (section 12).

### `web`

```text
PORT=8080
QSTUDIO_API_UPSTREAM=${{api.RAILWAY_PRIVATE_DOMAIN}}:${{api.PORT}}
```

### `metrics`, `logs`

```text
PORT=8428        # metrics
PORT=9428        # logs
```

`PORT` here only tells Railway's healthcheck where the store listens (the collector: its `health_check`
extension on 13133; OTLP stays on 4318, which the private network reaches without `PORT`); retention comes from
`config/platform.production.yaml` inside the image (`retention.metrics_days`, `retention.logs_days`), and Monitor's
status page compares it with the running store.

### `otel-collector`

```text
PORT=13133
QSTUDIO_METRICS_URL=http://metrics.railway.internal:8428
QSTUDIO_API_URL=http://api.railway.internal:8080
QSTUDIO_MONITOR_INGEST_TOKEN=${{shared.QSTUDIO_MONITOR_INGEST_TOKEN}}
```

On `worker-sim` add `QSTUDIO_WORKER_DRAIN_S=105`, on `worker-qpu` `QSTUDIO_WORKER_DRAIN_S=50` (each under its
draining seconds, so the run in hand is handed back before Railway's SIGKILL; production warns otherwise).

**Success:** each Python service shows the 25 variables of its block (26 on the workers), references resolved (Railway shows the
value on hover); `web` shows 2, `metrics` and `logs` 1, `otel-collector` 4. No value contains `example`,
`localhost` or a plain `http://` other than the `*.railway.internal` addresses.

## 7. Step 5: deploy, in this order

1. **Data:** `Postgres`, `Redis` and the bucket are already running (step 1).
2. **Monitor's stores:** deploy `metrics` and `logs`; wait for their healthchecks (`/health`). Then
   `otel-collector`.
3. **`api`:** deploy it. Its pre-deploy command, `python -m qstudio_api.migrate`, migrates the empty database
   (section 8); then the service starts and its healthcheck (`/readyz`) turns green when the database, schema,
   Redis and bucket all answer.
4. **`scheduler`**, then **`worker-sim`** and **`worker-qpu`**.
5. **`web`** last.

If a Python service refuses to start, read its log: production prints **one** message listing every missing or
invalid setting with its fix. Fix the variables and redeploy.

**Success:** all eight services are Active with green healthchecks (`web`, `api`, `scheduler`, both workers,
`metrics`, `logs`, `otel-collector`); the workers' logs show them waiting on their queues; the `api` deploy log
shows the pre-deploy step exiting 0 before the service started.

## 8. Migrations as the pre-deploy step

```text
qstudio migrate            # apply every missing step, under the database lock
qstudio migrate --check    # change nothing; exit 1 if the schema is behind
```

`python -m qstudio_api.migrate` is the same command. It is the release step, and only that:

* **Once per deploy, on `api` only.** It is the `api` service's pre-deploy command (`railway.ts`; no other
  service has one, `tests/unit/test_railway_files.py` keeps it so). Railway runs it in one separate container
  before any new replica starts; a non-zero exit stops the deploy and the old deployment keeps serving.
* **Never racing.** PostgreSQL: `pg_advisory_lock` (key `0x71737475646D6967`) around every step, so two
  overlapping deploys (or an operator's `qstudio migrate` during a deploy) run one after the other; the second
  finds the schema at head. SQLite: a lock file next to the database. Tested with three concurrent migrators
  against PostgreSQL in CI (`test_two_concurrent_migrators_postgres`).
* **Settings first.** In production it checks every setting like the services do and exits 2 with one message
  (Phase 2.5 M5): it never migrates a stray SQLite file because `QSTUDIO_DATABASE_URL` was missing.
* **A backup first** (Phase 2.5 M1, KI-DB-3): with steps pending it dumps the database before changing it
  (`pg_dump -Fc` into `QSTUDIO_MIGRATE_BACKUP_DIR`, or the bucket under `backups/pre-migrate/`), and in production
  refuses to migrate (exit 4) when the backup fails or would be lost. Nothing pending: no backup, exit 0.
* **Services never migrate** in production: with a schema behind the code they refuse to start (exit 3) and
  `/readyz` names it. Development still migrates when the API starts.

Steps are append-only and forward-safe (`COMPATIBILITY.md`). Exit codes: 0 at head, 1 still behind, 2 bad
settings or no database, 3 lock timeout, 4 backup refused, 5 the database is newer than this code.

**Rolling back a migration.** There is no down-migration. Code only (no step in the release): redeploy the
previous deployments; the previous code runs on the same schema. With a step: restore the pre-migrate dump the
release step wrote (its path or object is in the `api` pre-deploy log, `backup …`) into a recreated database,
then redeploy the previous deployments (`ROLLBACK.md`, `BACKUP_RESTORE.md`). A database newer than the code
(exit 5, `SchemaAheadError`) is refused rather than run against old code.

## 9. Step 6: check it, then sign off, then the domain

In the `api` service's shell (Railway dashboard, *Shell*):

```text
qstudio migrate --check
qstudio doctor --cloud
```

`doctor --cloud` checks the settings, the database, schema and migration lock, Redis, the bucket (it writes,
reads and deletes a temporary object), the key against the database's key check, the Supabase signing keys,
the instances driver and Monitor's stores. It changes nothing else, and exits 1 on any failure.
From your machine instead, the private hostnames (`*.railway.internal`) do not resolve, so point
`QSTUDIO_DATABASE_URL` and `QSTUDIO_REDIS_URL` at temporary public TCP proxies for that one run:

<!-- doctest: skip reason="needs a Railway project and token; the same doctor --cloud runs inside the api container in section 11 and in tests/integration/test_cloud_smoke.py" -->
```bash
railway run --service api uv run qstudio doctor --cloud
```

**Success:** both commands exit 0; every check is `pass` (a `warn` for the error-tracking DSN is expected
when it is unset); `monitor_stores` is `pass`.

**Security sign-off, then the domain.** A person reviews and signs `docs/SECURITY_SIGNOFF.md`
(`docs/deploy/operators/signoff.md`, `CLOUD_CONFIG_CHECKLIST.md` step 16). Only then add the custom domain to
`web` (and to no other service), add the DNS record Railway shows, wait for the certificate, and check from your
machine:

<!-- doctest: skip reason="needs the public domain of a deployed Studio; section 11 runs the same check against the production-like web service" -->
```bash
uv run qstudio doctor --cloud --url https://<hostname>
```

It checks HTTPS, web `/healthz`, `/api/healthz` and `/api/readyz` with its reasons.

### Verify the deploy: `qstudio verify-deploy` (required before a release is marked live)

`doctor --cloud` checks the configuration; `verify-deploy` walks the **golden path** as a person would, against
the public URL: web and API health and readiness, sign-in with a test account, a new project, a template run
on the simulator (the GHZ state) waited for to the end, its artifacts, the run's entry in the Battery ledger,
and (optional) the admin app seeing the account. Each step prints pass, FAIL or skip with a fix; the exit code
is 0 only when every required step passed. **A release is never marked live until `verify-deploy` passes
against it** (staging first, then production).

<!-- doctest: skip reason="needs a deployed Studio and its test account; tests/unit/test_verify_deploy.py runs the same steps against the in-process API" -->
```bash
export QSTUDIO_VERIFY_EMAIL=<test account email>      # an already-verified Supabase account of this deployment
export QSTUDIO_VERIFY_PASSWORD=<its password>         # from your password manager; never on the command line
uv run qstudio verify-deploy https://<hostname>
```

* The test account is created once by the owner in that deployment's Supabase project (Authentication, Users,
  *Add user*, auto-confirm), in its own personal workspace with a few Batteries; it is never a real person's.
  Email verification by inbox is the owner's staging test inbox; `verify-deploy` does not sign up.
* Optional admin step: `QSTUDIO_VERIFY_ADMIN_URL`, `QSTUDIO_VERIFY_ADMIN_TOKEN` (a staff token) and
  `QSTUDIO_VERIFY_ADMIN_LOOKUP` (the admin app's account lookup path, `{email}` filled in).
* The scheduler, workers and collector are on the private network: reported as skipped (their Railway health
  checks gated the deploy); `--service worker-sim=<url>` probes one through a tunnel.
* **Not checked, by design:** the client-IP echo for risk AV-1 (the API has none, and none is added: it would be
  a debug endpoint), and instances (closed in production). The run drains a few Batteries from the test account;
  the project is moved to Trash at the end (`--keep` keeps it).
* CI: *Actions, Verify deploy, Run workflow* with the URL (`.github/workflows/verify-deploy.yml`; secrets
  `QSTUDIO_VERIFY_EMAIL`, `QSTUDIO_VERIFY_PASSWORD` per GitHub environment, by name). Its JSON report is kept as
  an artifact.

### How a signed `SECURITY_SIGNOFF.md` would reach the Railway API image (register X07)

The in-app lock (`backend/qstudio_api/qstudio_api/security_gate.py`) reads `docs/SECURITY_SIGNOFF.md` next to the
code, or the file named by `QSTUDIO_SECURITY_SIGNOFF`. The Railway API image copies no `docs/`, and its
filesystem is read-only and ephemeral, so on Railway the lock stays locked whatever is signed. That is safe for
the beta: what it unlocks (the public tunnel, public Compute, Functions and Database endpoints) is off or
unsupported on Railway, and the `web` domain is a manual step no code can gate. If a later release needs the
in-app lock open on Railway, these are the ways a signed file could get there; **none is applied in this
release, and the lock is unchanged**. It is a decision for the user and the security reviewer:

| Way | How | For | Against |
|---|---|---|---|
| Build-time copy (recommended) | Commit the signed file on the release branch; the API Dockerfile adds `COPY docs/SECURITY_SIGNOFF.md /app/SECURITY_SIGNOFF.md` and `ENV QSTUDIO_SECURITY_SIGNOFF=/app/SECURITY_SIGNOFF.md` | the signature is part of the reviewed commit and of the image digest; an unsigned commit cannot build the image (the `COPY` fails) | every image needs a signed file, also for staging; re-signing means a new build |
| Build argument | `ARG SIGNOFF_FILE` with a conditional copy (e.g. `COPY docs/SECURITY_SIGNOFF.m[d] /app/` so a missing file is allowed) and the same `ENV` | one Dockerfile builds signed and unsigned images | whether an image is signed depends on the build input, not only on the commit; easy to get wrong |
| Mounted file | a Railway volume on `api` holding the file, `QSTUDIO_SECURITY_SIGNOFF=/data/SECURITY_SIGNOFF.md` | no rebuild | Railway allows **no replicas** with a volume, and a file changed by hand is outside review |
| A variable holding the text | — | — | not possible today: the lock reads a file only; reading a variable would be a code change (a feature, not in this release) |

## 10. Step 7 (later): deployments of customer workflows

**Not in this release** in production: instances are closed (`QSTUDIO_INSTANCES=off`, the production default;
every instance route answers 404 `not_in_this_release`, and the UI and CLI hide deploying). They open only after
`verify-deploy` passes on **staging** with the `railway` driver. Then set `QSTUDIO_INSTANCES=on` and the `railway`
driver on `api` and `scheduler` with the variables in `RAILWAY_DRIVER.md` (production accepts no other driver;
`local-docker` is refused). Its runtime image
is the release's instance image, pinned by digest from `images-0.9.0-beta.1.txt`:

```text
QSTUDIO_INSTANCES=on
QSTUDIO_INSTANCES_DRIVER=railway
QSTUDIO_RAILWAY_RUNTIME_IMAGE=ghcr.io/<owner>/qstudio-instance:0.9.0-beta.1@sha256:<digest>
QSTUDIO_RAILWAY_TOKEN=<a project token; RAILWAY_DRIVER.md>
QSTUDIO_RAILWAY_PROJECT_ID=<this project's id>
QSTUDIO_RAILWAY_ENVIRONMENT_ID=<the production environment's id>
```

The driver refuses `:latest` and untagged images. The live driver test has not been run (register X15).

## 11. Rehearse it locally: the production-like profile

`docker-compose.production-like.yml` runs the same eight services from the same Dockerfiles with
`QSTUDIO_ENV=production`, no Docker socket, read-only root filesystems with a tmpfs `/tmp`, a different `PORT`
per service, memory limits, `<service>.railway.internal` network aliases, Railway's `DATABASE_URL`/`REDIS_URL`
names, one volume for each Monitor store, and `migrate` as a one-shot release step before the API starts. The
commands below are this guide's steps 1 to 6 on it, in the same order, and CI runs them as they are written.

Generate random test secrets (written to `.env.production-like`, git-ignored, never used anywhere else) and build
the images:

<!-- doctest: prodlike timeout="3600" -->
```bash
uv run python scripts/production_like_env.py
PL="docker compose -f docker-compose.production-like.yml --env-file .env.production-like"
$PL build
```

Step 1 and the start of step 5: the data services (PostgreSQL, Redis, a RustFS standing in for the bucket, a
Supabase stand-in) and Monitor's stores, then the collector. This starts from empty volumes:

<!-- doctest: prodlike timeout="600" -->
```bash
$PL down -v --remove-orphans
$PL up -d --wait postgres redis bucket supabase metrics logs
$PL up -d otel-collector
```

Section 8: the release step, once, before the API:

<!-- doctest: prodlike timeout="600" expect="migrated" -->
```bash
$PL run --rm migrate
```

Step 5: `api`, then `scheduler` and the workers, then `web`:

<!-- doctest: prodlike timeout="900" -->
```bash
$PL up -d --wait api
$PL up -d --wait scheduler worker-sim worker-qpu
$PL up -d --wait web
```

Step 6: the checks, inside the `api` container and from your machine through `web`:

<!-- doctest: prodlike timeout="600" expect="monitor_stores" -->
```bash
$PL exec -T api qstudio migrate --check
$PL exec -T api qstudio doctor --cloud --json
uv run qstudio doctor --cloud --url "http://127.0.0.1:${PL_WEB_PORT:-19080}"
```

The `--url` check warns that the local URL is not https (Railway's edge terminates TLS); every other check must
pass.

A code-only rollback is a redeploy of the previous deployment (`ROLLBACK.md`); locally, recreate the API and
check that it is ready again without migrating:

<!-- doctest: prodlike timeout="600" expect="database, schema, queue and bucket are ready" -->
```bash
$PL up -d --wait --no-deps --force-recreate api
uv run qstudio doctor --cloud --url "http://127.0.0.1:${PL_WEB_PORT:-19080}"
```

Stop it and remove its volumes:

<!-- doctest: prodlike timeout="300" -->
```bash
$PL down -v --remove-orphans
```

`tests/integration/test_cloud_smoke.py` runs the full path on the same profile (refusals of development settings
and of an unmigrated schema, the release step, Supabase sign-in, a project, a workflow, a run on `worker-sim`, its
artifacts in the bucket, headers, CORS, JSON logs without secrets, the read-only filesystem, Monitor ready with
the configured retention, `doctor --cloud`, and a deploy refused with 404 `not_in_this_release`):

<!-- doctest: skip reason="the CI production-like job runs this test itself, right before these doc tests" -->
```bash
QSTUDIO_IT_CLOUD=1 uv run pytest -m integration -rs -s tests/integration/test_cloud_smoke.py
```

What the profile does **not** simulate: TLS (Railway's edge terminates it); a Railway bucket (RustFS stands in,
path-style, on the private network; Railway buckets are public-network and virtual-hosted); hosted Supabase
(`tests/integration/supabase_standin.py` plays the project's JWKS and `/auth/v1/user` endpoints with a test key,
http on the private network, which production allows only for `*.railway.internal` hosts); deployments
(instances are closed in production for this release); Railway's healthcheck host,
replicas, volume backups and the draining timer.

## 12. What production refuses

With `QSTUDIO_ENV=production` the API, the scheduler and the workers check every setting first and refuse to start
with **one** message that lists each missing or invalid setting and its fix: no database URL or SQLite, no Redis,
no bucket or a local object directory, a missing, malformed or non-random `QSTUDIO_SECRET_KEY`, a weak
`QSTUDIO_WORKLOAD_SECRET`, `QSTUDIO_AUTH` other than `supabase`, a dev auth secret, values copied from `.env.example`
or the docs (example passwords and admin addresses), `localhost` or plain-`http` public URLs and origins, the
Docker socket (`QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION`), on the scheduler no alert webhook (`QSTUDIO_ALERT_WEBHOOK_URL`)
or `QSTUDIO_ALERTS=off` unless `QSTUDIO_ALLOW_NO_ALERTS=yes` (staging and one-off use only; then `/api/health` shows
the critical alert `alerts_not_delivered` and doctor and verify-deploy fail), features that are not in this release switched on (Storage,
Compute, Databases, Functions, instances other than through the `railway` driver, alarm email, ClamAV, the native
Build Factory), development switches (IBM fake backend, private-address webhooks and uptime
checks, the code sandbox), and a database holding `qstudio seed-dev` demo data. `QSTUDIO_ENV=staging` logs the
same list as warnings.

Each Python image also starts only as its own role (`QSTUDIO_IMAGE`, set in the image): leave the **Custom Start
Command** empty on `scheduler`, `worker-sim` and `worker-qpu`. A worker service carrying the api's start command
(`python -m qstudio_api.start api`, copied with "Duplicate service") would otherwise serve a second API while every
run waits; it now exits with a message naming the setting to clear.

### The api crashes with "the database schema … is at step N, this code needs step N+1"

Production never migrates on start by default: the api's **pre-deploy command** (`python -m qstudio_api.migrate`)
does it once per deployment, and its line (`database postgres: migrated …; backup …`) is the first in the deploy log.
If that line is missing, the step did not run. If it says `no backup could be taken`, the image's `pg_dump` must be
at least the server's major (the images install `postgresql-client-18`). Where the pre-deploy step cannot be relied
on, set `QSTUDIO_MIGRATE_ON_START=yes` on the **api** service only: it runs the same migration (lock, backup and its
refusal) before serving, in the deploy log; replicas wait for the lock. Workers never migrate: restart them after.

### Runs stay queued ("Waiting for a worker")

The API only queues runs; `worker-sim` executes them. `GET /api/health` shows `"workers": {"sim": N, …}`: `0`
means no worker with a fresh heartbeat. Check, on `worker-sim`: its logs show the worker taking jobs, not
`Uvicorn running`; the Dockerfile path is `deploy/railway/worker-sim.Dockerfile`; the Custom Start Command is empty;
`QSTUDIO_REDIS_URL` is the API's exact value (another Redis is another queue).

## 13. Roll back

The full procedure, with the tested backup and restore, is `ROLLBACK.md`. In short:

* **Code only** (the release added no migration step): redeploy the previous successful deployment of each
  service that changed, `api` first (Railway: the service's *Deployments*, *Redeploy*; route B: the previous
  image digest). Migrations are append-only, so the previous code runs on the same schema.
* **With a schema change:** the release step took a pre-migrate backup (section 8; its path or object is in the
  `api` pre-deploy log); taking your own as well before deploying costs little. To roll back, stop `scheduler`
  and the workers, restore that dump into a recreated database, redeploy the previous deployments, and check with `qstudio migrate --check` and `qstudio doctor --cloud`.
* **Never** change `QSTUDIO_SECRET_KEY` as a rollback: a changed key without rotation stops every service (fail
  closed).
* **Take the site off the internet:** remove the custom domain from `web`; Studio keeps running privately.

## 14. Not verified on Railway

* That containers have no Docker socket and no privileged mode (not documented; treated as a constraint).
* The bucket reference variable names in `railway.ts` and in section 6 (`${{objects.ENDPOINT}}` etc.).
* `drainingSeconds` / `restartPolicyType` and the `volumeMounts` of `metrics` and `logs` through
  `railway config apply` (the SDK's types accept them; `railway.ts` type-checks against `railway@3.16.0`).
* Whether Railway's edge forwards `X-Forwarded-For` in a form the API should trust (`QSTUDIO_TRUSTED_PROXIES`,
  KI-SEC-4).
* Image build time and size on Railway's builders (the Python image is about 2 GB); route B avoids the build.
* That the Monitor stores' private addresses work on an IPv6-only private network (`-enableTCP6` and the
  collector's `[::]` listener are set for it; the production-like profile runs on IPv4).
* The `metrics` alerts of `config/alerts.yaml` (error spike, read latency, lease reaps, breaker, auth failures,
  rate limits) assume VictoriaMetrics stores the OTLP series as `qstudio.http.duration_bucket` with labels
  `http_request_method` etc. Check once on staging (`curl "$QSTUDIO_METRICS_URL/api/v1/label/__name__/values"`) and
  adjust the expressions if the names differ. Until `qstudio alerts verify-metrics --metrics-url <URL>` has
  confirmed them they report `unverified` (never `ok`) and `/api/health` counts them in
  `data_safety.alerts_unverified`; any still unverified after the first staging run is a go/no-go item
  (OWNER_ACTIONS.md §7).
* The queue cap (`config/slo.yaml` `queue.cap`, 8) was derived from a **laptop** throughput measurement
  (SLO_RESULTS.md); re-derive it on staging with the planned number of `worker-sim` replicas.

## 15. Staging first, verify, then tear down

Every release goes to a **staging** Railway project before production, and is verified there. Staging is a
second Railway project built from this same page; only the following differs.

1. **Project and cap.** Create a project named `qaulium-studio-staging` (Railway: *New project*, *Empty project*).
   In the Railway dashboard set the **usage limit to $10** for it (*Workspace settings*, *Usage*, *Usage limits*:
   hard limit `$10`) **before** deploying anything. Add **no paid add-ons** (no extra replicas, no larger plans);
   the managed Postgres, Redis and one bucket are enough.
2. **Sign-in.** A separate Supabase project for staging (never production's), with asymmetric signing keys on,
   and one test account (Authentication, Users, *Add user*, auto-confirm) for `verify-deploy`.
3. **Variables.** Section 5's secrets, **new values** (never production's), and section 6's blocks. Staging uses
   `QSTUDIO_ENV=production` like production (the images set it), so every production rule applies.
   `numReplicas` is 1 everywhere outside the `production` environment (`railway.ts`).
4. **Migrate and deploy** in section 7's order; the `api` pre-deploy runs `qstudio migrate` once (section 8).
   Check the `api` deploy log: `migrated core …; backup …`.
5. **Check:** `qstudio doctor --cloud` in the `api` shell (section 9), then from your machine:
   `qstudio verify-deploy https://<staging hostname>` with the staging test account, or the CI job with
   environment `staging`. It must exit 0 (`outside-checks` may WARN; `alert-delivery` must pass, so staging needs
   the webhook too, or it fails while `QSTUDIO_ALLOW_NO_ALERTS=yes` is set).
   Then, on staging only: `qstudio alerts verify-metrics` (OWNER_ACTIONS.md §7) and the nominal-load test
   (SLO_RESULTS.md, "Staging procedure").
6. **Record** the commit, the image digests and the `verify-deploy` report in the release checklist. Only then
   deploy the same commit to production, run `verify-deploy` there, and mark the release live.
7. **Pause or tear down** staging when done, so it spends nothing: remove every service's deployment (*Settings*,
   *Remove* … or *Pause* on each service), or delete the project (*Settings*, *Danger*, *Delete project*) when no
   further release is near. A deleted project loses its database and bucket: there is nothing in staging to keep.

### The production canary (scheduled `verify-deploy`, off until you enable it)

`.github/workflows/verify-deploy.yml` carries a commented-out `schedule` (every 6 hours) that runs
`verify-deploy` against production with the production test account (`vars.QSTUDIO_CANARY_URL`, secrets in the
GitHub `production` environment). It stays off until the owner enables it: uncomment the `schedule` block once
production is live and the canary account exists. Each run creates one project (moved to Trash) and one small
simulator run that drains a few Batteries from the canary account; a failed run fails the workflow, which
GitHub notifies. It complements, not replaces, the external uptime check on `/healthz` and `/api/readyz`
(`CLOUD_CONFIG_CHECKLIST.md` §14, risk AV-11).

:::
