# Services in the production profile

Phase 2.5, milestone M5. Written 2026-11-09 on branch `rh-docs` (same tree as `release-hardening` at `2681daa`)
as M5's input; updated by M5 on branch `rh-services` (health and readiness on every service, draining with
hand-back, the scheduler's loop heartbeat, fail-fast release step, breakers and timeouts, `qstudio
verify-deploy`). It describes every service as the repository defines it **today**. Where something is
missing, it says so (the last section); M7 writes the runbooks.

**Sources.** The Railway definition `deploy/railway/.railway/railway.ts` (there is no `railway.json` or
`railway.toml`), the Dockerfiles in `deploy/railway/`, the production-like compose profile
`docker-compose.production-like.yml` (a local rehearsal of the Railway layout), and the code that starts each
process (`backend/qstudio_api/qstudio_api/start.py`, `lifecycle.py`, `worker.py`, `scheduler.py`). Paths below
without a directory are under `backend/qstudio_api/qstudio_api/`.

**Not verified on Railway.** `railway.ts` says itself (lines 11-14) that it has not been applied to a live
project. In particular, whether `drainingSeconds` and `restartPolicyType` are honoured, and the bucket `ref()`
calls, are unverified.

## Summary

| Service | Purpose | Built from | Port | Replicas (Railway) | Health today | Public |
|---|---|---|---|---|---|---|
| `web` | Caddy: the app, the docs, `/api` proxy, security headers | `deploy/railway/web.Dockerfile` | 8080 | 1 | `/healthz` (static) | only after the sign-off (see `SECURITY_SIGNOFF_PACKAGE.md`) |
| `api` | Studio's HTTP API, WebSockets, Aiden (in process) | `deploy/railway/api.Dockerfile` | 8080 | 2 in production, else 1 | `/healthz` (liveness), `/readyz` (readiness) | no (behind `web`) |
| `scheduler` | every background loop (recharge, sweepers, reconciler, catalog sync, account policy, queue and hardware reapers) | `deploy/railway/scheduler.Dockerfile` | 8080 | 1 (a second replica stays on standby: leader lock) | `/healthz`, `/readyz` (with the loop heartbeat on the leader); Railway check `/readyz` | no |
| `worker-sim` | runs simulator, loop and sweep jobs | `deploy/railway/worker-sim.Dockerfile` | 8080 (health only) | 2 in production, else 1 | `/healthz`, `/readyz` (queue, heartbeat, database, schema, bucket); Railway check `/readyz` | no |
| `worker-qpu` | runs hardware (IBM) jobs | `deploy/railway/worker-qpu.Dockerfile` | 8080 (health only) | 1 | as `worker-sim`; Railway check `/readyz` | no |
| `Postgres` | the platform database | Railway managed plugin | 5432 | 1 | Railway's own | no |
| `Redis` (Valkey-compatible) | run queues, event bus, rate-limit counters, cancel flags | Railway managed plugin | 6379 | 1 | Railway's own | no |
| `objects` (bucket) | results, datasets, artifacts | Railway bucket, region `iad` | S3 HTTPS | n/a | none | Railway buckets sit on the public network (credentials required) |
| `metrics` | Monitor's metrics store (VictoriaMetrics) | `deploy/railway/metrics.Dockerfile` | 8428 | 1, one volume | `/health` | no |
| `logs` | Monitor's log store (VictoriaLogs) | `deploy/railway/logs.Dockerfile` | 9428 | 1, one volume | `/health` | no |
| `otel-collector` | OTLP collector: metrics to `metrics`, traces to the API | `deploy/railway/otel-collector.Dockerfile` | 4318 (OTLP), 13133 (health, `PORT`) | 1 | `health_check` extension `/`; Railway check `/` | no |
| `migrate` | release step, not a long-running service | the `api` image, `python -m qstudio_api.migrate` | none | pre-deploy command of `api` | exit code (settings checked first, backup before changing) | no |

**Aiden has no service of its own.** The assistant and its model gateway run inside the `api` process
(`main.py:489`, `main.py:549-587` mount the Aiden and assistant routers; `aiden/gateway.py` is an in-process
class). The only outbound party is the Groq model API. There is no Aiden gateway service in `railway.ts` or in
any compose file.

**MCP: none.** No MCP server, package or route exists in this release (no dependency in `pyproject.toml` or
`uv.lock`; the `/mcp` route described in an old plan was never built). Node Forge and QEC do not exist either
(`FEATURE_DISPOSITION.md` §B6).

## What every Studio Python service shares

The `api`, `scheduler`, `worker-sim` and `worker-qpu` images are identical up to the `# -- service --` line
(`tests/unit/test_railway_files.py` enforces it).

- **Base image:** `python:3.12.15-slim`, pinned by digest, `linux/amd64`; built with `uv` 0.11.32 in a
  separate stage, so the installer is not in the final image.
- **Runs as** uid 10001. Root filesystem read-only in the production-like profile, `/tmp` a 512 MB tmpfs
  (`x-app` anchor, compose lines 58-62). `HOME=/tmp`.
- **Image environment:** `QSTUDIO_ENV=production`, `QSTUDIO_PLATFORM_CONFIG=/app/config/platform.production.yaml`,
  `QSTUDIO_INSTANCES_CONFIG=/app/config/instances.production.yaml`, `QSTUDIO_SANDBOX=off`, plus
  `QSTUDIO_ROLE` per service.
- **Role:** `python -m qstudio_api.start <role>` takes the role from its argument, else `QSTUDIO_ROLE`
  (`start.py:66`; roles in `settings.py:48`).
- **Fail-fast settings.** With `QSTUDIO_ENV=production` every process checks its settings first and refuses to
  start with one message that lists each problem and its fix (`settings.py:618-823`; exit 2 from
  `start.py:76-80`). Examples: no PostgreSQL, Redis or bucket; weak or missing keys; `QSTUDIO_AUTH` not
  `supabase` (generic OIDC is closed in production); a Supabase service-role key present; development switches on; `billing.beta: false` (no payment
  provider). A schema behind the code stops the start with exit 3 (`start.py:81-88`): production never migrates
  at start.
- **Restart policy (Railway):** `ON_FAILURE`, at most 10 retries, for every service in `railway.ts`.
- **CPU and memory on Railway:** **not set in code.** `railway.ts` has no CPU or memory keys. The only limits
  are the compose `mem_limit` values below, which are the sizes we rehearse with, not measured needs. Set the
  Railway limits by hand (`CLOUD_CONFIG_CHECKLIST.md` §15).
- **Environment variables:** the shared block is `studioEnv` (`railway.ts:28-55`) and
  `DEPLOY_TO_RAILWAY.md` §6. Every variable, with its production rule, is in `ENVIRONMENT.md`.

**Sign-in.** `railway.ts` sets `QSTUDIO_AUTH: "supabase"` and production refuses `oidc`, `dev` and `off`
(`settings.py`, the owner's decision: hosted Supabase only; closed before M5).

**Outbound calls (Phase 2.5 M5).** Every call to another party has a timeout: Supabase JWKS and Auth server
10 s, the OIDC key client 10 s, Groq 60 s (connect 10 s), the bucket connect 5 s and read 60 s, IBM jobs a
result deadline (M3). Retries only where the call is idempotent: the JWKS `GET` (twice, backoff with jitter) and
the bucket (botocore `standard` mode, at most 3 attempts, backoff with jitter). Circuit breakers
(`resilience.py`): the model API (5 failures in a row open it for 30 s: Aiden answers "paused briefly" without
sending) and Supabase's Auth server lookup (5 failures, 30 s, answers 503 at once). Per process. Requests that
move Batteries take an `Idempotency-Key` (runs since M3; gifts and boosts since M5).

---

## web (Caddy)

| | |
|---|---|
| Purpose | Serves the built app and the docs site; proxies `/api/*` (prefix stripped), `/i/*`, `/s/*`, `/s3*` to the API; sets security headers (CSP from `deploy/csp.json`, HSTS, frame and referrer policy); writes the access log with tokens redacted |
| Image | `deploy/railway/web.Dockerfile`: Node 24 build stages, runtime `caddy:2.11.7-alpine` (digest-pinned), user 10002 |
| Config | `deploy/railway/Caddyfile`: `admin off`, `auto_https off` (Railway terminates TLS), listens on `:{$PORT:8080}`, `trusted_proxies` from `QSTUDIO_EDGE_TRUSTED_PROXIES` (2.5 change, risk AV-1, unverified on Railway) |
| Ports | 8080 (Railway); 8090 in the production-like profile, published on `127.0.0.1:19080` |
| Environment | `QSTUDIO_API_UPSTREAM` (`api.railway.internal:8080`), `QSTUDIO_SUPABASE_URL` (added to the CSP `connect-src`), edge limits. See `ENVIRONMENT.md`, group *Web, URLs and the edge* |
| Depends on | `api` (proxy target). Starts without it; proxied routes then answer 502 |
| Resources | compose `mem_limit: 256m`; Railway: not set; real need not measured |
| Scaling | one replica; stateless, so more replicas are possible but untested |
| Health today | `GET /healthz` answers `{"ok":true,"role":"web"}` from Caddy itself (`Caddyfile:50-53`). It does **not** check the API. Railway `healthcheckPath: /healthz`, timeout 120 s |
| Failure behaviour | Down: the whole product is unreachable. API down: static app loads, every API call gets 502 |
| Draining | Railway `drainingSeconds: 15` |
| Runbook | `docs/operations/runbooks/api-down.md` (the edge or the API unreachable), `docs/operations/runbooks/tls-certificate.md`, `docs/operations/runbooks/bad-deploy.md` |

## api

| | |
|---|---|
| Purpose | Studio's HTTP API and WebSockets: sign-in checks, projects, workflows, runs (admission, estimate, battery check), datasets, marketplace, Monitor queries, instances control plane (driver `none` in production), Aiden chat and tools |
| Image | `deploy/railway/api.Dockerfile` (`QSTUDIO_ROLE=api`, `EXPOSE 8080`, `CMD python -m qstudio_api.start api`) |
| Ports | 8080 |
| Environment | the shared block plus sign-in (`QSTUDIO_AUTH`, `QSTUDIO_SUPABASE_URL`, `QSTUDIO_SUPABASE_PUBLISHABLE_KEY`, `QSTUDIO_SOCIAL_PROVIDERS`, `TERMS_URL`, `PRIVACY_URL`, `QSTUDIO_SIGNUP_ENABLED`), `GROQ_API_KEY`, contacts. `ENVIRONMENT.md` groups: *Platform database*, *Queue and event bus*, *Object store (bucket)*, *Keys*, *Sign-in*, *Web, URLs and the edge*, *Email*, *Monitor and telemetry*, *Limits and hardening*, *Assistant (Aiden)* |
| Depends on | Postgres, Redis, the bucket (required at start); Supabase JWKS (`enforce_identity`, `main.py:92`, signing keys must be reachable at start); Groq (optional: Aiden says "not available" without it); `metrics`, `logs`, `otel-collector` (Monitor queries and telemetry, optional) |
| Release step | Railway `preDeployCommand: python -m qstudio_api.migrate`, timeout 600 s, on `api` only (`railway.ts`); checks every setting first (exit 2), takes a PostgreSQL advisory lock, and with steps pending a pre-migrate backup (M1; exit 4 when it fails in production). `DEPLOY_TO_RAILWAY.md` §8 has the exit codes and the rollback |
| Resources | compose `mem_limit: 1536m`; Railway: not set. Memory grows about 19 MB/h under soak (KI-OPS-1, risk AV-6). CPU need not measured |
| Scaling | Railway `numReplicas: 2` in production. Stateless across replicas: rate-limit counters and the event bus live in Redis. **Exception:** Aiden's daily token ledger is in process memory, so each replica counts separately and a restart clears it (risk MON-11). `WEB_CONCURRENCY` uvicorn processes per replica (default 1) |
| Health today | `GET /healthz` (`main.py:750-753`): liveness, touches no dependency. `GET /readyz` (`main.py:756-762`, `lifecycle.py:63-84`): database `SELECT 1`, schema at head, Redis `PING`, bucket `HEAD`, and "draining" after SIGTERM; 503 with the list of checks. Through `web` they are `/api/healthz` and `/api/readyz`. `GET /health` is an information page (auth mode, store kind, contacts), not a check. None needs a token. Railway `healthcheckPath: /readyz`, timeout 300 s |
| Graceful shutdown | SIGTERM sets "draining" (`/readyz` turns 503), uvicorn stops accepting and finishes in-flight requests within `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` (30 s; `start.py:104`, `main.py:765-772`) |
| Failure behaviour | Database or schema problem: refuses to start (exit 3), or `/readyz` 503 when it happens later. Redis down: runs cannot be queued; rate limits **fail open** (risk AV-10). Bucket down: large results and datasets fail. Supabase down: new sign-ins fail; tokens already verified keep working until they expire (600 s, keys cached 600 s; risk AV-8); after 5 failed Auth-server lookups they fail at once for 30 s instead of each waiting 10 s. Groq down: Aiden answers "not available", the rest of Studio works (`test_a_provider_that_is_down_gives_a_plain_message`); after 5 failures in a row the breaker stops sending for 30 s (`test_model_api_breaker_stops_sending_after_repeated_timeouts`). Redis down: rate limits count per process (AV-10, fixed in M5) |
| Runbook | `docs/operations/runbooks/api-down.md`, `docs/operations/runbooks/error-spike.md`, `docs/operations/runbooks/api-latency.md`, `docs/operations/runbooks/auth-anomaly.md`; the release step: `docs/operations/runbooks/bad-deploy.md` |

## scheduler

| | |
|---|---|
| Purpose | All background loops (`lifecycle.py`, `main.py`; table below). HTTP serves only the two health routes, so it is never a second public API (`scheduler.py:1-6`, docs/openapi off) |
| Image | `deploy/railway/scheduler.Dockerfile` (`QSTUDIO_ROLE=scheduler`, `CMD python -m qstudio_api.start scheduler`) |
| Ports | 8080 (health only); 8081 in the production-like profile |
| Environment | the shared block; `QSTUDIO_RECHARGE_INTERVAL`, `QSTUDIO_RETENTION_INTERVAL`, `QSTUDIO_TRASH_INTERVAL`, `QSTUDIO_TRASH_DAYS`, `QSTUDIO_RETAIN_*_DAYS`, `QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS`, `QSTUDIO_ACCOUNT_POLICY_INTERVAL`, `QSTUDIO_PLATFORM_LOOPS`, and **only here** the backup variables (`QSTUDIO_BACKUP_KEY`, `QSTUDIO_BACKUP_S3_*`; production refuses to start the scheduler without them) and the alert webhook (`QSTUDIO_ALERT_WEBHOOK_URL`, `QSTUDIO_ALERT_WEBHOOK_SECRET`; production refuses to start the scheduler without the URL unless `QSTUDIO_ALLOW_NO_ALERTS=yes`, staging and one-off use only, which `/api/health` reports as the critical alert `alerts_not_delivered`). `ENVIRONMENT.md` groups *Process and core behaviour*, *Platform database*, *Queue and event bus*, *Object store (bucket)*, *Keys*, *Backups*, *Email* |
| Depends on | Postgres, Redis, the bucket, **the backup bucket** (M6), `pg_dump` 17+ in the image (`postgresql-client`) |
| Resources | compose `mem_limit: 1g`; Railway: not set; not measured. A backup streams objects through a temporary directory one at a time (the largest object's size on local disk) and writes the database dump there first (the dump's size) |
| Scaling | One replica. **Leader lock (Phase 2.5 M1, BT-16):** the process that runs the loops first takes `leader:scheduler` in the `meta` table (a compare-and-set row, 30 s TTL, renewed every 10 s; `leader.py`). Only the holder starts the loops; a second replica (a double deploy, a replica count of 2) stays on standby, looks every 10 s, and starts the loops when the leader's lock expires (≤ 30 s after the leader dies; at once after a clean shutdown, which releases it). A leader that finds its lock taken (it stalled past the TTL) exits with status 75 and restarts as a standby. `/healthz` reports `"leader": true/false`. Role `all` (laptop) takes the same lock |
| Health today | `GET /healthz` (`"leader": true/false`), `GET /readyz`: the API's checks and, on the leader, **the loop heartbeat** (M5): every loop (`queue-reaper`, `hardware-reconcile`, `recharge`, `instances`, `artifact-retention`, `trash-purge`, `account-policy`) beats per pass (`lifecycle.LoopBeats`); one with no pass for 2 × its interval + 60 s makes `/readyz` 503 and names it. Railway `healthcheckPath: /readyz` |
| Graceful shutdown | SIGTERM: "draining" (`/readyz` 503), no loop starts a new pass, the passes in progress get `QSTUDIO_SCHEDULER_DRAIN_S` (default Railway's window less 5 s) to finish, then the leader lock is released so a standby takes over at once; Railway `drainingSeconds: 30` |
| Failure behaviour | Down: no recharge, no retention or Trash sweeps, **no backups** (after 8 h the API's `/health` shows `data_safety.alerts: ["backup_stale"]`; on a fresh deploy that never backed up, after the 30-minute startup grace), no ledger check, suspended accounts' runs are not stopped by the policy loop (sign-in refusal still works in the API), no reconciliation. The API keeps serving |
| Runbook | `docs/operations/runbooks/scheduler-down.md`; stale or failed backups: `docs/operations/runbooks/backup-stale.md`, `docs/operations/runbooks/backup-failed.md`, `docs/operations/runbooks/disaster-recovery.md`; `docs/operations/runbooks/ledger-drift.md` |

The scheduler's jobs (all on the leader only; thread names as `test_scheduler_leader.py` checks them):

| Job | Thread | Every | What | Audit / signal |
|---|---|---|---|---|
| Batteries recharge | `qstudio-recharge` | `QSTUDIO_RECHARGE_INTERVAL` (300 s) | opens billing periods (recharge, rollover cap, storage) | ledger rows |
| Instances | `qstudio-instances` | `QSTUDIO_INSTANCE_TICK` (30 s) | instance schedules (Instances are closed in production) | — |
| Retention jobs (M6) | `qstudio-retention` | `QSTUDIO_RETENTION_INTERVAL` (3600 s) | artifact policies; expired Aiden episodes; runs, run logs, Aiden chats, caches (each off until its `QSTUDIO_RETAIN_*_DAYS` is set) (`retention.py`) | `platform_audit` `retention.<job>` when something is removed or a job fails; `qstudio.retention.deleted` |
| Trash purge | `trash-purge` | `QSTUDIO_TRASH_INTERVAL` (3600 s) | projects and workflows in the Trash longer than `QSTUDIO_TRASH_DAYS` (30) | `retention.trash` |
| Backups (M6) | `qstudio-backup` | the first backup at start once the leader's readiness is good (owner decision 6); then looks every 5 min; backs up every `QSTUDIO_BACKUP_INTERVAL_HOURS` (6 h), then prunes | encrypted database + objects to the backup bucket (`backup.py`, `BACKUP_RESTORE.md`) | `meta` `backup:last_success`; `qstudio.backup.*`; `/health` `data_safety.backup`; `event=backup.stale` |
| Ledger check (M6) | `qstudio-ledger-check` | looks every 10 min; runs every `QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS` (24 h) | Batteries ledger reconciliation (`ledger_check.py`) | `qstudio.ledger.drift`; `/health` `data_safety.ledger`; `event=ledger.drift` |
| Account policy | `account-enforcer` | `QSTUDIO_ACCOUNT_POLICY_INTERVAL` (10 s); purge every 10th pass | stops runs of suspended accounts; purges accounts past their deletion date | `platform_audit` `account.purge` (M6) |
| Queue reaper | `qstudio-queue-reaper` | `QSTUDIO_QUEUE_REAP_INTERVAL` (15 s) | expired worker leases | — |
| Hardware reaper | `qstudio-hardware-reconcile` | `QSTUDIO_HARDWARE_RECONCILE_INTERVAL` (300 s) | provider jobs of dead runs | ledger `reconciled` rows |
| Platform reconciler, event relay, Storage, Monitor, Functions | platform threads | their own | the platform services (off in production unless enabled) | `platform_audit` |
| Catalog sync | `marketplace-seed-sync` | once at start | curated templates and datasets | — |

## worker-sim

| | |
|---|---|
| Purpose | Runs simulator work: kinds `sim`, `loop` (hybrid loops on simulators) and `sweep` |
| Image | `deploy/railway/worker-sim.Dockerfile` (`QSTUDIO_ROLE=worker`, `OMP_NUM_THREADS=1`, `RAYON_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `QISKIT_PARALLEL=FALSE`; `CMD … start worker --kinds sim,loop,sweep`; no `EXPOSE`) |
| Ports | answers `/healthz` on `PORT` (8080 from `studioEnv`); 8082 in the production-like profile |
| Environment | the shared block; simulation limits (`QSTUDIO_MENOS_MEMORY_MB`, `QSTUDIO_MENOS_TIME_BUDGET_S`, `QSTUDIO_MAX_SIM_QUBITS`, `QSTUDIO_SWEEP_MAX_POINTS`). `ENVIRONMENT.md` groups *Simulation engines*, *Limits and hardening*, *Queue and event bus*, *Platform database*, *Object store (bucket)*, *Keys* |
| Depends on | Redis (required: exit 2 without `QSTUDIO_REDIS_URL`), Postgres, the bucket |
| How it takes work | **Reliable delivery (Phase 2.5 M1, BT-04):** `LMOVE` from `qstudio:queue:<kind>[:priority]` (priority queues first, each looked at every 0.2 s, 2 s per take) onto the worker's own `qstudio:processing:<worker id>`, atomically. Taking a job sets the run's lease `qstudio:lease:<run>` (= the worker id) and the worker's liveness record `qstudio:worker:<worker id>` (JSON: kinds, run in hand, last beat, host, pid), both expiring after `QSTUDIO_QUEUE_LEASE_S` (120 s, the owner's choice). A heartbeat thread renews both every lease/3 (40 s). When the run ends the worker acknowledges it (`LREM` from its processing list, lease deleted). A worker whose lease was taken meanwhile (it stalled past it) stops the run and writes nothing. One run at a time per process. Routing by `runs.worker_kind()` |
| Resources | compose `mem_limit: 2g`; Railway: not set. Per-run sizes are bounded by plan simulation caps (`config/plans.yaml`); real peak need not measured (risk AV-7) |
| Scaling | Railway `numReplicas: 2` in production. Throughput = replicas × 1 run. Scale by replica count (operator) |
| Health today | `/healthz` (the process lives) and `/readyz` on `PORT`: Redis answers `PING`, the heartbeat beat within one lease, not draining, and (M5) the database answers, the schema is at head and the bucket answers (`worker.readiness`). The liveness record `qstudio:worker:<id>` in Redis is the heartbeat others see. Railway `healthcheckPath: /readyz` |
| Graceful shutdown | SIGTERM or SIGINT: take no new run; the run in hand has `QSTUDIO_WORKER_DRAIN_S` (105 s here; Railway `drainingSeconds: 120`) to finish, then it is **handed back** (`worker.Drain`, `RunService.hand_back`): marked lost locally (it writes nothing), taken off this worker's processing list, its lease dropped, and delivered again at once (attempt + 1). A job taken in the moment SIGTERM arrived is handed back unstarted |
| Failure behaviour | Crash, kill or out of memory mid-run (AV-7): the job stays on the dead worker's processing list; its lease expires within `QSTUDIO_QUEUE_LEASE_S`. The **queue reaper** (`RunService.reap_expired_leases`: the scheduler every `QSTUDIO_QUEUE_REAP_INTERVAL` s, 15 s by default, and every worker at start) then applies **the rule** (`runs.py` `recover`): a run that already ended is dropped; a run that never started (still `queued`) is delivered again; a run that started on a simulator, loop or sweep worker is delivered again (simulators are deterministic; loops resume from their last checkpoint; stages already metered are metered again when recomputed); a run that started on real hardware (qpu queue, or any `hardware_jobs` record) is **never resubmitted**: it fails with "Worker stopped … not resubmitted automatically" and the hardware reaper settles its provider jobs from their records. A job delivered `QSTUDIO_QUEUE_MAX_ATTEMPTS` times (3) goes to `qstudio:queue:dead` and the run fails. A running row with no lease and no processing entry gets the same rule. Cancel of a run no live lease holds ends it at once. Failing or cancelling frees its concurrent-run slot. Requires every worker on this version: a worker without leases would have its runs taken as orphans |
| Runbook | `docs/operations/runbooks/worker-stuck.md`, `docs/operations/runbooks/queue-backlog.md` |

## worker-qpu

| | |
|---|---|
| Purpose | Runs hardware jobs (kind `qpu`) on IBM Quantum |
| Image | `deploy/railway/worker-qpu.Dockerfile` (`QSTUDIO_ROLE=worker`, `CMD … start worker --kinds qpu`) |
| Ports | `/healthz` on `PORT`; 8083 in the production-like profile |
| Environment | the shared block; `ENVIRONMENT.md` group *Quantum hardware providers*. **Owner decision:** each org brings its own IBM key (stored as an org secret); no platform hardware credential in production. **Today** the worker still falls back to `QISKIT_IBM_TOKEN` / `IBM_QUANTUM_API` from its environment when the org has none (`qstudio_exec/ibm.py:100-107`, risk MON-1), and production does not refuse that variable. Until M3 lands, do not set either variable on this service |
| Depends on | Redis, Postgres, the bucket, IBM Quantum (internet) |
| Resources | compose `mem_limit: 768m`; Railway: not set; not measured |
| Scaling | one replica. One run per process, and `job.result()` blocks with no timeout (`qstudio_exec/ibm.py:211`), so one long IBM queue blocks every other hardware run (risk AV-2) |
| Hardware off by default | **Owner decision:** hardware stays off in production until the owner's capped live smoke test passes. **Today there is no switch** (risk MON-8): hardware is reachable when an org has an IBM secret and its plan has the QPU perk (`config/plans.yaml`). Until M3 adds `QSTUDIO_QPU=off`, the practical off switch is running zero `worker-qpu` replicas (queued hardware runs then wait) |
| Health today | as `worker-sim`; Railway `healthcheckPath: /readyz` |
| Graceful shutdown | as `worker-sim`, `QSTUDIO_WORKER_DRAIN_S` 50 s (Railway `drainingSeconds: 60`). A hardware run still in hand then is **failed** ("Worker shut down", never resubmitted) and its provider jobs reconciled from `hardware_jobs` (cancelled at IBM if unfinished; M3) |
| Failure behaviour | Crash mid-job: the lease expires and the queue reaper fails the run ("Worker stopped"); it is never resubmitted (a run still `queued` that never started is delivered again). Its provider jobs are in `hardware_jobs` (the key before sending, the job id at acceptance), so the hardware reaper charges the finished ones and cancels the rest at IBM (`hardware.py` `reconcile`; run right after the queue reaper fails a hardware run, at worker start and on the scheduler) |
| Runbook | `docs/operations/runbooks/worker-stuck.md`, `docs/operations/runbooks/provider-outage.md` (IBM), `docs/operations/runbooks/spend-spike.md` (QPU seconds) |

## Postgres

| | |
|---|---|
| Purpose | The platform database: orgs, members, projects, workflows, runs, datasets metadata, battery ledger, sealed secrets, audit, Aiden memory, the `admin_contract` schema read by Qaulium Admin |
| Image | Railway managed plugin `postgres("Postgres")` (`railway.ts:23`). Production-like: `postgres:17.11-alpine`, digest-pinned |
| Ports | 5432, private network only |
| Environment | Railway's `DATABASE_URL`, mapped to `QSTUDIO_DATABASE_URL` (`railway.ts:29`, `settings.py:503-513`). `ENVIRONMENT.md` group *Platform database* |
| Depends on | its volume |
| Resources | compose `mem_limit: 512m`; Railway plan; size not measured (risk DAT-12) |
| Scaling | one instance, no replica, no failover (risk AV-4) |
| Health today | Railway's own. Production-like: `pg_isready` every 2 s. Studio checks it through the API's and the scheduler's `/readyz` |
| Backups | Procedure: `BACKUP_RESTORE.md`. **Owner target:** RPO 6 h (a backup every 6 h, alert when the last success is older than 8 h), RTO 4 h. Scheduled every 6 h by the scheduler since M6 (`backup.py`); alerts `backup-stale` and `backup-failed` since M7 |
| Failure behaviour | Down: API and scheduler `/readyz` 503, workers fail their runs; nothing is served except static pages |
| Runbook | `docs/operations/runbooks/disk-full.md`, `docs/operations/runbooks/disaster-recovery.md` (data loss, restore) |

## Redis (Valkey-compatible)

| | |
|---|---|
| Purpose | Run queues, run cancel flags, the platform event stream, rate-limit counters, WebSocket tickets |
| Image | Railway managed plugin `redis("Redis")` (`railway.ts:24`). Production-like: `valkey/valkey:8.1.11-alpine`, digest-pinned, `--requirepass`, `--appendonly yes` |
| Ports | 6379, private network only |
| Environment | `REDIS_URL` mapped to `QSTUDIO_REDIS_URL` (`railway.ts:30`). `ENVIRONMENT.md` group *Queue and event bus* |
| Resources | compose `mem_limit: 256m`; not measured |
| Scaling | one instance (risk AV-4) |
| Health today | Railway's own; production-like `valkey-cli ping` every 2 s; the API's `/readyz` pings it |
| Failure behaviour | Queued runs are lost if Redis loses data (no persistence guarantee is verified on Railway); new runs cannot be queued; rate limits fail open (AV-10) |
| Runbook | `docs/operations/runbooks/api-down.md` (`/readyz` names `redis`), `docs/operations/runbooks/queue-backlog.md`, `docs/operations/runbooks/worker-stuck.md` |

## objects (bucket)

| | |
|---|---|
| Purpose | Large run results, dataset blobs, artifacts, frames |
| Image | Railway bucket `bucket("objects", { region: "iad" })` (`railway.ts:25`), virtual-hosted addressing. Production-like stand-in: `rustfs/rustfs:1.0.4`, digest-pinned, port 9000 |
| Environment | `QSTUDIO_S3_ENDPOINT`, `QSTUDIO_S3_BUCKET`, `QSTUDIO_S3_ACCESS_KEY`, `QSTUDIO_S3_SECRET_KEY`, `QSTUDIO_S3_REGION`, `QSTUDIO_S3_ADDRESSING`. `ENVIRONMENT.md` group *Object store (bucket)* |
| Resources | storage per plan caps (`config/plans.yaml` `storage_limit_gb`); total not measured |
| Health today | no healthcheck of its own (none in compose either); the API's `/readyz` does `HEAD` on the bucket |
| Backups | none on Railway (no versioning or snapshots); `bucket-sync` to a second provider is documented, not scheduled (risk DAT-3) |
| Failure behaviour | Datasets and large results cannot be read or written; small inline results still work |
| Runbook | `docs/operations/runbooks/disk-full.md`, `docs/operations/runbooks/disaster-recovery.md` |

## metrics (VictoriaMetrics)

| | |
|---|---|
| Purpose | Monitor's metrics store |
| Image | `deploy/railway/metrics.Dockerfile`: `victoriametrics/victoria-metrics:v1.155.0`, digest-pinned; retention from `config/platform.production.yaml` via `deploy/monitor/start.sh` (30 days) |
| Ports | 8428, private network |
| Environment | `QSTUDIO_PLATFORM_YAML`; consumers use `QSTUDIO_METRICS_URL`. `ENVIRONMENT.md` group *Monitor and telemetry* |
| Resources | `-memory.allowedBytes=192MiB`; compose `mem_limit: 384m`; volume `metrics-data` at `/storage`, size not measured |
| Scaling | one replica, one volume |
| Health today | `GET /health`; Railway `healthcheckPath: /health`, timeout 120 s |
| Failure behaviour | Monitor metric queries answer 503 `store_unavailable`; Studio itself keeps working |
| Runbook | `docs/operations/runbooks/disk-full.md` (its volume); otherwise a telemetry gap: the `metrics` alerts show `no_data` in `qstudio alerts check`, Studio keeps working |

## logs (VictoriaLogs)

| | |
|---|---|
| Purpose | Monitor's log store |
| Image | `deploy/railway/logs.Dockerfile`: `victoriametrics/victoria-logs:v1.53.0` on `busybox`, both digest-pinned; retention 7 days from the platform file |
| Ports | 9428, private network |
| Environment | consumers use `QSTUDIO_LOGS_URL`. `ENVIRONMENT.md` group *Monitor and telemetry* |
| Resources | `-memory.allowedBytes=96MiB`; compose `mem_limit: 192m`; volume `logs-data` at `/storage` |
| Health today | `GET /health`; Railway `healthcheckPath: /health` |
| Failure behaviour | Monitor log queries answer 503; Railway's own log view still has the services' stdout |
| Runbook | `docs/operations/runbooks/disk-full.md` (its volume); otherwise a log-search gap: Railway's own log view still has stdout |

## otel-collector

| | |
|---|---|
| Purpose | Receives OTLP over HTTP from the API, scheduler and workers; sends metrics to `metrics` and traces to the API's ingest route with a bearer token. No logs pipeline (`deploy/railway/otel-collector.yaml:7-8`) |
| Image | `deploy/railway/otel-collector.Dockerfile`: `otel/opentelemetry-collector:0.164.0`, digest-pinned |
| Ports | 4318, private network |
| Environment | `QSTUDIO_METRICS_URL`, `QSTUDIO_API_URL`, `QSTUDIO_MONITOR_INGEST_TOKEN` (secret). `ENVIRONMENT.md` group *Monitor and telemetry* |
| Resources | memory limiter 96 MiB plus 24 MiB spike; compose `mem_limit: 128m` |
| Health today | the collector's `health_check` extension on `[::]:$PORT` (13133; `otel-collector.yaml`), Railway `healthcheckPath: /` (M5). No compose healthcheck: the image has no shell or HTTP client to probe with. Unverified on Railway that the pinned core image ships the extension; if not, the collector refuses its config at start, which the deploy shows |
| Failure behaviour | Telemetry gap; the services keep working (export is best effort) |
| Runbook | none of its own: a telemetry gap (the `metrics` alerts show `no_data`); redeploy it |

## Outside the production profile

| Thing | Status |
|---|---|
| Qaulium Admin | a separate repository and a separate Railway service with its own database and its own staff Supabase project; it reaches Studio's database only as the `qaulium_admin_contract` role (admin contract 2.0.0). It is **locked** (unexposed) until `docs/SECURITY_SIGNOFF.md` is signed. Its services document belongs to the admin repository (M10) |
| Instances (deployed workflows) | `QSTUDIO_INSTANCES_DRIVER=none` in `railway.ts`: deploys are refused with a reason |
| Storage gateway, Compute, Databases, Functions, the code sandbox | off in `config/platform.production.yaml` (`FEATURE_FLAGS.md`) |
| GPU worker (`deploy/worker-gpu.Dockerfile`) | not in the production profile |
| Aiden gateway, MCP server, Node Forge | no separate service (Aiden is in `api`); MCP and Node Forge do not exist |

## Targets these services are measured against (owner, internal, not a public SLA)

| Target | Value | Measured today? |
|---|---|---|
| Availability | 99.5% | no: the external uptime check is the owner's step (`CLOUD_CONFIG_CHECKLIST.md` §14, alert `api-down`); `scripts/slo_report.py --uptime` computes it from the check's records |
| Read latency | p95 < 300 ms | not on staging. Metric `qstudio.http.duration` (GET); alert `api-read-latency`; laptop numbers in `LOAD_AND_SOAK.md` (not evidence) |
| Simulator run start | p95 ≤ 10 s, with cold or warm worker and queue wait reported separately | not on staging. Metrics `qstudio.run.start_latency` (`start=cold|warm`) and `qstudio.queue.wait` (M7); `scripts/slo_report.py` |
| Queue wait under load | bounded by the **queue cap**: at most `queue.cap` runs wait on the platform (8: laptop throughput 46.5 runs/min × 10 s), one org at most half of what the others leave; full answers 429 `queue_full` with `Retry-After` | the cap is derived from a laptop measurement; re-derive on staging (`SLO_RESULTS.md`); alert `queue-near-full` at 80% |
| Nominal load | 25 users, reads at 10 req/s for 10 min, 2 runs in the queue, one API instance, 100 accounts / 10,000 runs / 50,000 artifacts; plus a 3× burst for 1 min (p95 < 1 s, no errors) | config/slo.yaml; measured on a laptop only (`SLO_RESULTS.md`); the staging run is the evidence |
| Database recovery point (RPO) | 6 h: backups every 6 h, alert when the last success is older than 8 h | scheduled (M6); alerts `backup-stale`, `backup-failed` (M7) |
| Recovery time (RTO) | 4 h | not rehearsed on Railway (OPS-5); `qstudio backup drill` |

## Metrics and alerts per service (Phase 2.5 M7)

Logs: JSON on stdout in production; every line of a request carries `request_id` (the `X-Request-Id` the API
answers), every line of a run `run_id`, and the worker's lines for a run carry the request id of the click that
started it (`telemetry.py`). Metrics: OpenTelemetry, exported to `otel-collector` → `metrics` when
`OTEL_EXPORTER_OTLP_ENDPOINT` is set. Alerts: `config/alerts.yaml`, evaluated on the scheduler's leader
(`ops.py`) and delivered to `QSTUDIO_ALERT_WEBHOOK_URL`; `external` ones are the owner's uptime service.

| Service | Golden signals (metric) | Other metrics | Alerts (`config/alerts.yaml`) |
|---|---|---|---|
| `web` | none of its own (Caddy access log on stdout) | — | `api-down`, `tls-certificate-expiry` (external) |
| `api` | rate, errors, latency: `qstudio.http.duration` (histogram by route, method, status) | `qstudio.auth.failures`, `qstudio.ratelimit.hits`, `qstudio.breaker.state`/`.opened`, `qstudio.aiden.requests`/`.tokens`, `qstudio.approvals` (hardware, Aiden), `qstudio.runs` (cache hits) | `api-down`, `health-alerts-present` (external); `api-error-spike`, `api-read-latency`, `auth-failure-spike`, `rate-limit-spike`, `provider-breaker-open` (metrics); `model-spend-spike` (probe) |
| `scheduler` | loop heartbeat: `qstudio.scheduler.loop_age` (per loop) | queue gauges it reads for everyone: `qstudio.queue.depth`, `qstudio.queue.oldest_age`, `qstudio.queue.dead_letters`, `qstudio.workers` (busy/idle = saturation); `qstudio.queue.reaped`, `qstudio.backup.*`, `qstudio.ledger.drift`, `qstudio.retention.deleted` | `scheduler-loop-stalled`, `backup-stale`, `backup-failed`, `ledger-drift`, `ledger-check-stale`, `database-size`, `key-rotation-due` (probes); `health-alerts-present` (external, catches the scheduler itself being down) |
| `worker-sim` | `qstudio.run.start_latency` (cold/warm), `qstudio.queue.wait` (per pool), `qstudio.runs` (status, cause), `qstudio.stage.duration` | `qstudio.compile.cache`, `qstudio.sweep.points`, `qstudio.batteries.metered`/`.drained` (spend per feature) | `queue-backlog`, `queue-oldest-job`, `workers-absent`, `dead-letters`, `compute-spend-spike` (probes); `worker-lease-reaps` (metrics) |
| `worker-qpu` | as `worker-sim` | `qstudio.hardware.qpu_seconds`, `qstudio.hardware.jobs` (status) | `qpu-spend-spike`, `hardware-provider-errors` (probes) |
| Postgres, Redis, bucket | through the services' `/readyz` | — | `api-down` (readiness), `database-size` (probe), `volume-usage` (external) |
| `metrics`, `logs`, `otel-collector` | their own `/health` | — | none: a gap shows as `no_data` in `qstudio alerts check`; `volume-usage` (external) |

Sandbox kills: not applicable (the code sandbox is closed in production). Cache hit rates: `qstudio.compile.cache`
(hit/miss), `qstudio.runs{cached}`, `qstudio.sweep.points{source}`.

## Gaps M5 closed

| Gap (as listed before M5) | Services | Risk | Now |
|---|---|---|---|
| No Railway health check on workers or the collector | worker-sim, worker-qpu, otel-collector | AV-11 | `/readyz` on both workers, the collector's `health_check` extension; scheduler moved from `/healthz` to `/readyz`; compose probes `/readyz` on every Python service (`test_railway_files.py`) |
| No loop heartbeat on the scheduler | scheduler | AV-4 | `lifecycle.LoopBeats`; the leader's `/readyz` names a stopped loop (`test_scheduler_loops_health.py`) |
| A run longer than the draining window was killed and waited for its lease | workers | AV-3 | drain, then hand-back within `QSTUDIO_WORKER_DRAIN_S` (`test_worker_drain.py`) |
| The release step migrated a stray SQLite file when `QSTUDIO_DATABASE_URL` was missing | api release step | AV-9 | settings checked first, exit 2 (`test_fail_fast_roles.py`) |
| Worker `/readyz` checked only Redis and the heartbeat | workers | AV-3 | also database, schema, bucket |
| No breaker on the model API or Supabase's Auth server; 30–60 s default timeouts on the OIDC key client and the bucket | api, workers | AV-8 | breakers, retries with jitter on idempotent reads, explicit timeouts (`test_resilience.py`) |
| A retried gift or boost moved Batteries twice | api | money | `Idempotency-Key` (`test_resilience.py`) |
| The account-status cache grew with every user who signed in | api | AV-6 | bounded at 10,000 entries |
| Rate limits fail open when Redis is down | api | AV-10 | counted per process instead |
| `railway.ts` set `QSTUDIO_AUTH=oidc` | api | identity | already `supabase` before M5; production refuses `oidc` |
| `migrate` took no backup | api release step | DAT-1 | closed in M1 (pre-migrate backup; exit 4 when it fails in production) |
| No hardware off switch; environment IBM token accepted; `job.result()` without a deadline | worker-qpu | MON-8, MON-1, AV-2 | closed in M3 |

Every Python service checks its settings at start (`start.py` for api, scheduler, worker and all;
`python -m qstudio_api.worker`; the release step) and exits 2 with one message. Every image passes
`scripts/production_gate.py --only images` (no Docker socket, dev dependencies, demo seed, local paths or
`.env`; non-root Studio images with `QSTUDIO_ENV=production`, `HOME=/tmp`, started through `qstudio_api.start`,
which binds `PORT`). After a deploy, `qstudio verify-deploy` walks the golden path (`DEPLOY_TO_RAILWAY.md` §9).

## What remains (honest list)

| Gap | Services | Risk | Why not in M5 |
|---|---|---|---|
| No CPU or memory limits in `railway.ts`; real needs not measured | all | AV-6, AV-7, MON-12 | needs measurement on Railway (owner, staging) |
| No scheduled backups or last-success alert for the 6-hour RPO | Postgres, bucket | DAT-2, DAT-3 | M6 |
| Aiden's daily token ledger is per process | api | MON-11 | needs a shared store; not a liveness item |
| Circuit breakers and the rate-limit fallback are per process | api | AV-8, AV-10 | acceptable for 1–2 replicas; shared state would depend on the thing that failed |
| The bucket has no health check in the rehearsal profile; the collector none in compose | bucket, otel-collector | AV-11 | their images have no shell or HTTP client; `/readyz` covers the bucket through the API and workers |
| `metrics` and `logs` run as root (their base images) | metrics, logs | security | Railway volumes are root-owned; changing the user needs a staging test (owner) |
| `verify-deploy` has not run against any deployment | all | AV-9 | no staging project yet; the owner runs it (`DEPLOY_TO_RAILWAY.md` §15) |
| Client-IP check (AV-1) | web, api | AV-1 | no safe echo endpoint exists and none is added; hand check on Railway |
| No `Idempotency-Key` on dataset uploads (a repeat opens a second upload session, which expires; `complete` drops the parts, so a repeat of it fails with `parts_missing`), marketplace add (a repeat ingests the same bytes again, deduplicated, and counts the add twice; no spend), hardware approvals (each starts at most one run, which has its own key), Aiden approvals (one-shot, server-recorded) | api | — | a duplicate moves no Batteries and starts no work twice; instance deploys are closed in production |
| Railway health checks, draining and `config apply` behaviour unverified on a live project | all | — | `railway.ts` is parsed offline (type stripping), not applied |
