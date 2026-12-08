# Self-host the platform: one machine with Docker Compose

> **Status: Shipped for one machine** (a laptop or your own server). Hosted Qaulium Studio runs on Railway instead: see [Deploy to Railway](/deploy/operators/railway).

One machine, one command: the canvas, the API, run workers, Postgres, Valkey,
S3-compatible object storage and the monitoring stores, behind Caddy. This page
is the operator guide for running it on one machine, from a laptop to a
production server: sizing, TLS and domains, backups, upgrades and monitoring of
the platform itself. For a single user on a laptop you don't need any of this:
`uv run uvicorn qstudio_api.main:app` with SQLite and in-process runs is the same
canvas ([Getting started](/guide/getting-started)), and `qstudio serve` adds
deployments ([Workflow instances](/guide/deploy#without-docker-compose)).

Related operator pages: [Security hardening](/deploy/operators/security) ·
[Network layout](/deploy/operators/network) · [Backup and disaster recovery](/deploy/operators/backup-dr) ·
[Upgrades and rollback](/deploy/operators/upgrades) · [Capacity planning](/deploy/operators/capacity) ·
[Production readiness](/deploy/operators/readiness).

## Start it

You need Docker Engine with the compose plugin.

<!-- doctest: skip reason="the stack under test is started by CI before the doc tests run" -->
```bash
uv run python scripts/setup_env.py   # .env with generated passwords, secret key and DOCKER_GID
docker compose up -d --build --wait
```

Open <http://localhost:8080>. Every port is published on **127.0.0.1 only**;
nothing is reachable from other machines unless you change that yourself.
`docker compose ps` should show `api` as healthy, and the health endpoint
reports what is in use:

<!-- doctest: stack expect="postgres" -->
```bash
curl -fsS "${QSTUDIO_WEB:-http://localhost:8080}/api/health"
```

```json
{"ok": true, "auth": "dev", "store": "postgres", "jobs": "redis", "objects": "bucket"}
```

(`"objects": "bucket"`: run results and dataset/artifact blobs are in Storage's
system bucket; `"s3"` with `features.storage` off. Buckets of your own are at
`/s3`; see [Storage](/deploy/STORAGE).)

| service | what it does |
|---|---|
| `web` | Caddy: serves the canvas and proxies `/api` (including the run-log WebSocket) to the API |
| `api` | FastAPI: builds graphs, records runs, serves history; stateless, so it can be replicated |
| `worker` ×`QSTUDIO_WORKERS` (2) | take runs from Valkey and execute them; `sim` and `qpu` queues |
| `worker-loop`, `worker-sweep` | variational loops and parameter sweeps, in their own pools |
| `postgres` | runs, accounts, library, shares, secrets, the result cache index |
| `redis` | Valkey 8 (Redis protocol, BSD licensed): run queues, live run events (one stream per run), cancel flags. Upgrading from a Redis-based stack: Valkey starts on a new `valkey` volume; the old `redis` volume held only transient queues and can be removed after in-flight runs finish (`docker volume rm <project>_redis`) |
| `s3` | [RustFS](https://github.com/rustfs/rustfs) 1.0.4: Storage's engine (your buckets, run results, datasets, artifacts, database backups, volume snapshots) |
| `otel-collector` | OpenTelemetry Collector: receives traces and metrics (Monitor; [docs/deploy/MONITOR.md](../deploy/MONITOR.md)). Opt-in: `observability` profile |
| `metrics` | VictoriaMetrics: metric series, kept `retention.metrics_days` (config/platform.yaml). Opt-in: `observability` profile |
| `logs` | VictoriaLogs: log records (redacted), kept `retention.logs_days`. Opt-in: `observability` profile |

The last three are off by default (`scripts/setup_env.py --observability` turns them on).

More workers: `QSTUDIO_WORKERS=6 docker compose up -d`. A worker serving only
hardware jobs: run the image with `--kinds qpu`.

## Signing in

`.env.example` sets `QSTUDIO_AUTH=off`: no sign-in, one local user, for your own
machine only. `QSTUDIO_AUTH=dev` lets anyone who reaches the page sign in with any
email (local multi-user trials). For a team, use
`QSTUDIO_AUTH=supabase` (a Supabase project), or `QSTUDIO_AUTH=oidc` with your identity
provider (`QSTUDIO_OIDC_ISSUER`, `QSTUDIO_OIDC_AUDIENCE`). Generic OIDC is **not in this
release** for a production server (`QSTUDIO_ENV=production` refuses it); the browser does not
do the OIDC redirect yet, and the welcome screen accepts a pasted token ([Limits](/project/limits)).

## Deployments

The `api` service mounts the Docker socket so it can build and run
[instances](/guide/deploy) as containers. **Access to that socket is control
of Docker on this machine** — this is why every port is published on
127.0.0.1 only. Set `DOCKER_GID` in `.env` to the socket's group
(`getent group docker | cut -d: -f3`). To run the platform without
deployments, delete the `volumes` and `group_add` lines of `api`.

Instances run on the `qstudio-instances` network. `docker compose down`
does not remove them; remove instances from the UI or `qstudio instances rm`
first, or clean up by label: `docker rm -f $(docker ps -aq --filter label=qstudio.instance)`.

## Batteries and plans

With accounts on, usage is metered in [Batteries](/guide/batteries). Set
`QSTUDIO_ADMINS` (emails) to say who assigns plans and grants batteries — there
are no payments. Rates and plans are `config/batteries.yaml` and
`config/plans.yaml`, copied into the image; mount your own over `/app/config`
to change them. Enter the vendor's QPU price there before running real hardware.

## Secrets (IBM tokens and the like)

An org admin stores secrets with the API; they are encrypted with AES-256-GCM
under `QSTUDIO_SECRET_KEY`, bound to the org and name, and never returned:

<!-- doctest: stack -->
```bash
export QSTUDIO_URL=${QSTUDIO_URL:-http://localhost:8080/api}
TOKEN=$(python3 -c 'import json, os; print(json.load(open(os.environ.get("QSTUDIO_CLI_CONFIG") or os.path.expanduser("~/.qstudio/cli.json")))["token"])')
curl -fsS -X PUT "$QSTUDIO_URL/secrets/EXAMPLE_TOKEN" \
  -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d '{"value": "not-a-real-token"}' > /dev/null
curl -fsS "$QSTUDIO_URL/secrets" -H "Authorization: Bearer $TOKEN"   # names and dates only
```

(`$TOKEN` is your sign-in token; the CLI keeps it in `~/.qstudio/cli.json` after
`qstudio login`.)

Each run receives its own org's secrets in memory when it executes; they are
not stored with the run or put on the queue. `QISKIT_IBM_TOKEN`,
`QISKIT_IBM_INSTANCE`, `QISKIT_IBM_BACKEND` (and `QSTUDIO_IBM_FAKE_BACKEND`)
set this way override the server-wide environment for that org. Keep a copy of
`QSTUDIO_SECRET_KEY`: without it stored secrets cannot be read. Without the key
set, the secrets API answers 503 and nothing is stored.

## Result cache

A run is cached when it is **deterministic**: every backend is a simulator and
every condition set has a seed (the default). The key is a SHA-256 of the IR
hash, backends and stage pins, the resolved conditions (shots, noise,
optimisation level, seed) and the SDK and package versions. An identical run
in the same org is then answered from the cache: it gets its own run id,
says **Served from cache** in the Run view, the log and History, and points
at the run that computed the result. `POST /runs` reports it in the `X-Cache`
header (`hit`, `miss`, `bypass`, `uncacheable`). **Re-run** and **Recompute
anyway** (`"no_cache": true`) always compute. Hardware runs are never cached.

## Code sandbox

> **Status: Not in this release** on hosted (production) Studio: it needs the Docker socket, so production requires `QSTUDIO_SANDBOX=off` and `GET /api/sandbox` answers 404 `not_in_this_release`. Code import there parses source and never runs it.

Qiskit code the importer cannot read statically can be imported by running it
in a throwaway container: no network, no capabilities, read-only filesystem,
user `nobody`, 1 CPU, 512 MB, 128 processes, 20 s. Build the image once:

<!-- doctest: skip reason="builds an image on the host; CI builds it in the platform job's sandbox step" -->
```bash
docker build -t qstudio-sandbox:latest deploy/sandbox
```

The API needs to reach Docker for this. The compose `api` container has the
Docker socket (it runs deployments), so the sandbox works there once the image
exists; an API on the host (`uv run uvicorn ...`) uses your Docker. `GET
/api/sandbox` says whether it is available.

## Telemetry and logs

API and workers write one JSON object per log line (`QSTUDIO_LOG_JSON=1`),
with trace ids. With the opt-in `observability` profile
(`scripts/setup_env.py --observability`) they export traces and metrics to the
collector (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`; set it empty in
`.env` to stop); without it they export nothing. With `features.monitor` on, Monitor stores and serves them
(metrics, logs, alarms, uptime checks, traces): see
[docs/deploy/MONITOR.md](../deploy/MONITOR.md). The collector forwards traces
to the API with `QSTUDIO_MONITOR_INGEST_TOKEN` (generated by
`scripts/setup_env.py`).

Spans: one per API request, run (`qstudio.run`) and stage (`qstudio.stage`).
Metrics:

| metric | what | attributes |
|---|---|---|
| `qstudio.http.duration` | API request time (ms) | method, route, status |
| `qstudio.stage.duration` | stage compile and execute time (ms) | phase, backend |
| `qstudio.queue.wait` | time a run waited for a worker (ms) | pool: `sim`, `qpu`, `loop`, `sweep` |
| `qstudio.loop.iteration.duration` | time per variational-loop iteration (ms) | backend |
| `qstudio.compile.cache` | stage compiles | result: `hit` or `miss`; compiler |
| `qstudio.sweep.points` | sweep points | source: `computed`, `cached`, `resumed`; backend |
| `qstudio.sweep.points_per_second` | computed points per second of simulation, per sweep | backend |
| `qstudio.batteries.drained` | batteries drained (millionths) | feature: `simulation`, `loop`, `sweep`, `qpu`, `instance` |
| `qstudio.runs` | runs finished | status, cached |

Graph contents, results and secrets are never put in telemetry. The bundled collector config prints what it
receives; point it at your own backend.

## Hardware sizing

Measured on the development laptop (16 CPUs, 14 GiB) with `docker stats`, the
stack idle after a few trial deployments, one simulator worker (`QSTUDIO_WORKERS=1`; each extra worker adds about 140 MiB): about **1.2 GiB** of
memory in all (API 241 MiB, the three workers 140 to 151 MiB each, RustFS 171 MiB,
VictoriaMetrics 208 MiB, Postgres 85 MiB, the collector 38 MiB, VictoriaLogs
19 MiB, Caddy 15 MiB, Valkey 4 MiB). Images: `qstudio-api:dev` 2.2 GB (instances
and the quantum function runtime are built from it), `qstudio-web:dev` 120 MB.

Then add what you deploy, by size (`config/platform.yaml`): a `small` replica,
database node or function worker reserves 0.5 CPU and 768 MB; the capacity
governor keeps 1 CPU, 2 GB of memory and 10 GB of disk free and refuses what
would cut into it. As a starting point:

| use | CPUs | memory | disk |
|---|---|---|---|
| one person trying it | 4 | 8 GB | 30 GB |
| a small team: a few services, databases and functions | 8 | 16 GB | 100 GB plus your data |
| more | measure first ([Capacity planning](/deploy/operators/capacity)) | | |

These are starting points, not measured limits: plan from the reservations of
what you will run.

## Public URL, domains and TLS

Off by default, and the platform's own public exposure features (public
services and function URLs, custom domains, the instance tunnel) stay locked
until the [security sign-off](/deploy/operators/signoff).

To serve the platform itself on a domain: point its DNS at the machine, set
`QSTUDIO_SITE=studio.example.com` and `QSTUDIO_PUBLIC_URL=https://studio.example.com`
in `.env`, and publish ports 80 and 443 for `web` (edit its `ports:` line).
Caddy then obtains and renews the certificate itself (it needs ports 80/443
reachable from the internet for the ACME challenge). Do this only with
`QSTUDIO_AUTH=oidc` and after working through [Security hardening](/deploy/operators/security).
Custom domains of services: after the sign-off, `GET
/api/v1/platform/compute/caddy` prints their site blocks to import into
`deploy/Caddyfile` (on-demand TLS with an `ask` endpoint); reload Caddy after.

## Backups

Everything durable is in Docker volumes plus your `.env`: the `postgres` volume
(the platform's database), the `s3` volume (Storage: buckets, run results,
datasets, database backups and WAL, volume snapshots), the volumes of databases
and Compute volumes the platform created, and `caddy` (certificates). Losing
`QSTUDIO_SECRET_KEY` or `S3_SSE_MASTER_KEY` makes sealed secrets or encrypted
objects unreadable: back them up separately. The procedures, with restore steps:
[Backup and disaster recovery](/deploy/operators/backup-dr).

## Upgrades

Back up, check out the new version, `docker compose build`, `docker compose up -d
--wait`, then `qstudio doctor`. Migrations run when the API starts. Details and
rollback: [Upgrades and rollback](/deploy/operators/upgrades).

## Monitoring the platform itself

| what | how |
|---|---|
| health | `GET /api/health` (store, jobs, objects in use); `docker compose ps` (every service has a healthcheck) |
| deploy readiness | `qstudio doctor --url http://localhost:8080/api` (exit 1 on a failing check) |
| Monitor's own state | `qstudio monitor status`: stores, retention configured vs running, OTLP export, email |
| platform logs | `qstudio monitor logs --system --level error` (platform admins: emails in `QSTUDIO_ADMINS`) |
| the API's request metrics | `qstudio.http.duration` and the other series below, `system: true` in a metrics query |
| from outside | an uptime check (or your own monitor) on `https://<your domain>/api/health` |

## One platform per Docker host

The compose file attaches the API (as `api`) and the collector to the external
network `qstudio-instances`, which every compose project on the host shares.
Two platforms on one host make deployed instances call whichever `api` answers
([Troubleshooting](/deploy/troubleshooting#two-platforms-on-one-host)). Run one
per host.

## Integration tests

With the stack up, the Postgres, Redis and S3 implementations are tested
against the real services (use a Redis database the workers don't serve):

<!-- doctest: skip reason="the integration suite itself; CI runs it in the platform job's own step" -->
```bash
QSTUDIO_IT_DATABASE_URL=postgresql://qstudio:$POSTGRES_PASSWORD@127.0.0.1:5432/qstudio \
QSTUDIO_IT_REDIS_URL=redis://:$REDIS_PASSWORD@127.0.0.1:6379/1 \
QSTUDIO_IT_S3_ENDPOINT=http://127.0.0.1:9000 \
QSTUDIO_IT_S3_ACCESS_KEY=$S3_ACCESS_KEY QSTUDIO_IT_S3_SECRET_KEY=$S3_SECRET_KEY \
uv run pytest -m integration
```

## GPU worker (optional)

MENOS's PyPI wheels are CPU-only. For an NVIDIA GPU, build a worker whose MENOS is compiled with CUDA:

<!-- doctest: skip reason="needs an NVIDIA GPU and its container toolkit" -->
```bash
QSTUDIO_CUDA_ARCH=86 docker compose --profile gpu up -d --build worker-gpu
```

- `QSTUDIO_CUDA_ARCH` is your GPU's compute capability without the dot (`nvidia-smi --query-gpu=compute_cap --format=csv`). The default is 86, the only one MENOS has verified.
- The host needs the NVIDIA driver and the NVIDIA Container Toolkit, so that Docker can give the container the GPU.
- The worker takes simulator jobs from the same queue. MENOS uses the GPU only when its planner expects that to be faster: dense circuits above about 12 qubits.
- The build takes a few minutes and produces a ~5 GB image.
