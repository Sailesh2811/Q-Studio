# Phase 1.12 plan: seal Phase 1 as a beta, make it Railway-ready, write down what is not covered

Status: **M0 (this file)**. Written 2026-10-29 on `main` at `4ed4814`. The user approved the plan in advance
("you may seal it"). It still follows the phase rules below, and every milestone stops at its acceptance checks.

Inputs read for this plan: the phase prompt, a read-only audit of the repository (file:line references below
come from it and were re-checked where marked), the Railway documentation and a live introspection of the
Railway GraphQL schema (2026-10-29, no token, nothing created; "railway-notes §n" below), and
`docs/deploy/PLAN_1_11.md`, `docs/TRUTH_AUDIT.md`, `docs/STATE_OF_THE_PLATFORM.md`, `docs/deploy/DEPLOY_DIAGNOSIS.md`,
`docs/deploy/RELIABILITY.md`, `docs/THREAT_MODEL.md`.

**State since the audit** (taken as facts):

| Change | Effect on this plan |
|---|---|
| 10 commits from origin/main merged and pushed (`4ed4814`): Quantum AI Agent panel (`frontend/src/components/agent/*`), `backend/qstudio_api/qstudio_api/agent.py` (`/v1/agent/status`, `/v1/agent/generate`, sign-in required: `main.py:354` `dependencies=[Depends(current)]`), provider/QPU key variables in `.env.example` and `docker-compose.yml:33-50`, `QSTUDIO_AUTH` default `off` (`.env.example:39`, `docker-compose.yml:12`), python-dotenv autoload (`main.py:34-36`), Windows fixes | New component in §2; new truth-audit findings in §3.3 |
| First GitHub CI run of Phase 1.11 code: run for `4ed4814` was **in progress** when this was written; the two previous origin/main runs (`1afcd01`, `e7c3fd4`) **failed** (backend, platform, frontend and e2e jobs; `gh run view`) | M1 starts from the CI result, not from "it passed on the laptop" |
| Decision 3 done: `~/.qstudio/runs.db` backed up; the 37 Phase 1.11 draft tables dropped with the user's approval | The start-up crash `table platform_event_cursors has no column named since` should be gone; **re-verified in M1** (§3.2 step 1) |

## 1. Scope and rules

| Rule | What it means in practice |
|---|---|
| No new features | Bug fixes, tests, configuration, docs, packaging, removal of dead or fake things. Where a decision would need a feature (e.g. Monitor "light mode", decision 6 writer), it goes to `NOT_COVERED_REGISTER.md` and to the questions in §12.3 |
| Flag off, never delete | A component that is built but not release-ready is switched off by an existing mechanism (`config/platform.yaml` `features.*`, a `QSTUDIO_*_DRIVER` value, or a config file chosen by `QSTUDIO_PLATFORM_CONFIG` / `QSTUDIO_INSTANCES_CONFIG`), listed in `FEATURE_FLAGS.md`, and kept. Dead code (unreferenced, e.g. `quantum-agent-dialog.tsx`, §3.3) may be removed |
| No credentials stored | Railway, Groq, IBM and other tokens come only from environment variables; never committed, logged or returned. Tests use fixtures; the live Railway test reads `RAILWAY_TEST_TOKEN` at run time. A test asserts the token never appears in logs, DB rows or API responses |
| No cloud push | Nothing is deployed to Railway or any cloud by this phase. `deploy/railway/` and `DEPLOY_TO_RAILWAY.md` are for the user to apply |
| Public-URL lock untouched | `api/security_gate.py:25-48` and every caller stay as they are; `test_public_url_gate_is_locked_on_every_path` must keep passing. The `railway` driver never calls `serviceDomainCreate` / `customDomainCreate` (§5.6) |
| Ask before undecided choices | Only the questions in §12.3 are open |

Branching (prompt §1): stabilize on `main`; at M7 create `release/phase1` and tag `v0.9.0-beta.1`; new work on
`phase2`. `docs-release.yml:19-22` requires the tag to equal `"v" + pyproject version`, so M5 sets
`version = "0.9.0-beta.1"` in `pyproject.toml` (PEP 440 normalises it to `0.9.0b1` in wheel metadata; the
docs check compares the literal string) and the same version in every workspace package and `frontend/package.json`
(all `0.1.0` today). `FastAPI(version="0.1.0")` (`main.py:63`) is read from the package version instead.

## 2. What is built and what is flagged

Profiles: **laptop** = `qstudio serve` or `docker compose up` on one machine (Docker available). **production** = the
Railway layout of §4 (no Docker socket, assumed: railway-notes §5 item 3, treated as a constraint). Production
defaults come from two committed files selected by existing variables: `config/platform.production.yaml`
(`QSTUDIO_PLATFORM_CONFIG`) and `config/instances.production.yaml` (`QSTUDIO_INSTANCES_CONFIG`), plus the
service variables in `deploy/railway/`. The settings validator (§8.1) refuses combinations that cannot work there.

| Component | Built (code) | Tested (suites; counts collected 2026-10-29) | Proposed release-ready? | Flag | Laptop default | Production default | Why |
|---|---|---|---|---|---|---|---|
| Canvas, graph format, Build Factory (Python) | `backend/qstudio_build` | test_build 18, test_pipeline 12, conformance test_golden 12 | Yes | none | on | on | Core; CI `backend` job |
| Build Factory native (mypyc) | `backend/qstudio_build_native` | test_swap 1, **skipped in CI** (`test_swap.py:19`, CI never syncs `--extra native`) | No | `QSTUDIO_BUILD_FACTORY` | `python` | `python` | Swap test never runs in CI |
| Runs, MENOS, Aer, sweeps, loops, verification | `qstudio_exec`, `qstudio_verify` | test_menos 19, test_determinism 11, test_sweeps 15, test_verify 36, acceptance M1–M4 (`-m slow`) | Yes | none | on | on (worker services) | No Docker needed (audit §4h) |
| Real QPU adapters (IBM, Braket) | `qstudio_exec/ibm.py`, `braket.py` | test_qpu_adapters (fake backends); `qpu` marker declared, 0 uses | No (not verified on hardware) | needs credentials; vendor prices `null` (`config/batteries.yaml`) | off unless credentials | off unless credentials; metered orgs refused | Honest refusal already exists |
| Notebooks, code-first | api notebook, `frontend/src/components/notebook` | test_notebook 71, test_code_first 29, vitest notebook-* 63, e2e-prod notebook-matrix 9 | Yes | none | on | on | Code import needs the sandbox (next row) |
| Code sandbox (code import) | `api/sandbox.py` | test_sandbox 9 (needs image) | Laptop yes; production no | `QSTUDIO_SANDBOX` | `auto` | `off` → 503 with reason (`sandbox.py:46-47,65`) | Needs Docker |
| Datasets, artifacts, marketplace | api datasets/artifacts/marketplace | test_datasets 22, test_dataset_nodes 13, test_artifacts 15, test_marketplace 19, vitest datasets-upload 6 | Yes | `QSTUDIO_CLAMD` (AV, optional) | on | on; AV scan only if a ClamAV service is configured (§12.3 Q10) | |
| Projects, accounts, orgs | api | test_projects, test_accounts 13, test_security 335 | Yes | `QSTUDIO_AUTH` | `off` (`.env.example:39`) | **`oidc` required** (§8.1) | `off`/`dev` are single-user / test modes (THREAT_MODEL open items) |
| Batteries ledger | `batteries.py`, `platform/meter.py` | test_batteries 21, vitest batteries 3 | Yes with decision 1 | `QSTUDIO_BATTERIES`, new `charge` switch (§7) | on, charge 0 | on, charge 0 | Beta: meter, do not charge |
| Little Fire assistant | `api/assistant/` | test_assistant_api 22, _think 9, vitest flamebot 19, playwright flamebot 1×3 | Yes | `GROQ_API_KEY` presence | on if key | on if key; `.env` file fallback (`assistant/llm.py:68-80`) disabled in production | |
| **Quantum AI Agent panel** (new) | `agent.py` (449 lines), `quantum-agent-panel.tsx` (388), `quantum-agent-dialog.tsx` (331, unreferenced), `scripts/q_agent.py` | **none** (no backend, vitest or Playwright test references it) | **No** | new `QSTUDIO_AGENT` (on/off); off → `/v1/agent/status` answers `available: false` and the panel is not rendered | on (proposed, §12.3 Q4) | **off** | No tests; truth-audit findings §3.3 |
| Phase 1.5 instances (deploy, keys, sleep/wake) | `instances/` | test_instances 22, test_deploy_m0 17, integration test_deploy 2, test_deploy_smoke 1, playwright deployment-area 11×3 | Laptop yes | `driver:` in instances config; new env override `QSTUDIO_INSTANCES_DRIVER` (same pattern as the three platform drivers) | `local-docker` | `railway` once its contract tests pass (M3), else `none` (`NoDriver`, `instances/drivers.py:470-488`) | `local-docker` needs the socket (`drivers.py:135`) |
| Instance tunnel (cloudflared) | `instances/drivers.py:426` | test_instances (locked path) | Locked | public-URL lock | locked | locked; reported unsupported by `railway` driver | Needs Docker and sign-off |
| Platform control plane (resources, plan/apply, keys, variables, events, audit) | `platform/*.py` | test_platform_core 15, _api 6, _events_keys 8, _network 5, _reconciler 9, test_m9_fixes 16, test_m9_security 5; integration test_platform 7, _control_plane 2 | Yes | on when any `features.*` is on (`pricing.py:73`) | on | on (Monitor on) | |
| Storage (buckets, S3 gateway) | `platform/services/storage/` | gateway 12, lifecycle 10, sigv4 13; integration storage_s3 12, storage_compat 37; vitest 8 | Laptop yes; Railway unverified | `features.storage` | on | **off** (proposed; §12.3 Q6) | No Docker needed, but the engine on Railway is undecided: RustFS as a service (one volume, no replicas, railway-notes §4) or the Railway bucket (no versioning/SSE/lifecycle/object lock) |
| Databases | `platform/services/databases/` | api 7, backups 10, controller 10, engines 9; integration databases_docker 6; vitest 4 | Laptop yes | `features.databases`, `QSTUDIO_DATABASE_DRIVER` | on | **off** | Needs Docker (`drivers/docker/databases.py`) |
| Functions | `platform/services/functions/` | core 47, api 2; integration functions_docker 14; vitest 4 | Laptop yes | `features.functions`, `QSTUDIO_FUNCTIONS_DRIVER` | on | **off** | Needs Docker |
| Compute (services, volumes, jobs) | `platform/services/compute/` | api 10, adoption 6, autoscale 8, jobs 7, rollout 17, volumes 8, workflow 2; integration compute_docker 5; vitest 5 | Laptop yes | `features.compute`, `QSTUDIO_COMPUTE_DRIVER` | on | **off** | Needs Docker |
| Monitor (alarms, dashboards, uptime, queries) | `platform/services/monitor/` | api 23, core 35; integration monitor_stack 5; vitest 13 | Yes with stores | `features.monitor`, `QSTUDIO_METRICS_URL`/`_LOGS_URL` | on, stores **opt-in** (decision 4) | **on**, stores as Railway services; container-telemetry collector off (`QSTUDIO_COMPUTE_DRIVER=none`, `monitor/service.py:107,111`) | Decision 4; container telemetry needs Docker |
| Kubernetes drivers | `platform/drivers/kubernetes/` (compute, db, functions, network, volumes, telemetry); instances driver is a stub (`drivers.py:454-465`) | test_kubernetes_driver_contracts 43 (fake API); integration test_kubernetes_drivers 7 **never run** | **No ("not release-ready")** | `QSTUDIO_*_DRIVER=kubernetes` | refused unless `QSTUDIO_EXPERIMENTAL_KUBERNETES=on` | refused | Decision 9; `docs/deploy/KUBERNETES.md:3-9` |
| Dev seed content | `api/seed_dev.py`, `scripts/seed_dev.py`, CLI `qstudio seed-dev` | test_seed_dev 2 | Dev only | `QSTUDIO_ENV` | allowed | refused (`seed_dev.py:35`) and the validator refuses a DB that contains seed rows | |

**Per-service decision for the Docker-socket services on Railway.** Railway runs each service from an image or a
Dockerfile build; nothing documents a Docker socket or privileged mode (railway-notes §4 "Docker socket", §5 item 3).
Running Docker-in-Docker would need privileged mode, which we must assume is unavailable. Hence:

| Service | Production decision | Reason |
|---|---|---|
| Phase 1.5 instances | routed through the new `railway` driver (§5): each instance becomes a Railway service built from our published runtime image | The only path that keeps the deploy → call → rollback flow without a socket; the driver interface already exists (`instances/drivers.py:49-84`) |
| Compute, Databases, Functions | flagged off (`features.* = false` in `platform.production.yaml`) | Their drivers create containers, networks and volumes through Docker; a Railway driver for them would be a feature (register, Phase 2) |
| Monitor collectors (container telemetry) | off; Monitor itself on | Stores and OTLP ingestion need no socket; instance telemetry arrives by OTLP (`QSTUDIO_INSTANCE_OTLP_ENDPOINT`, `instances/control.py:340`) |
| Code sandbox | off (503 with reason) | A sandbox outside Docker (gVisor, microVM) is a feature (register) |
| `qstudio doctor` local checks | not used; `doctor --cloud` (§8.6) | Local checks are Docker-centric (`api/doctor.py:73-165`) |

## 3. Test inventory and stabilization

### 3.1 Inventory (collected, not run, 2026-10-29)

| Suite | Count | Runs in CI today | Gate |
|---|---|---|---|
| pytest default (`addopts = -m 'not integration'`, `pyproject.toml:51`) | 1477 | `backend` job (`-m "not slow"`, then `-m slow`) | — |
| pytest integration (`tests/integration`, 12 files) | 108 (+4 in `tests/unit/test_platform_network.py`) | `platform` job, only the ungated ones; failure_injection 10, kubernetes 7, SSE/webhook-host cases, 3 network-isolation tests never run (audit 2.6) | env vars per file (audit 2.1 table) |
| pytest total (`-m ""`) | 1589 in 97 files | — | — |
| Agent (new) | 0 | — | — |
| vitest | 249 in 41 files | `frontend` job | — |
| Playwright default | 78 (26 × 3 browsers) | `orbs` job | — |
| Playwright prod (`playwright.prod.config.ts`) | 18 | `e2e` job | — |
| Playwright live (`e2e-live/deploy-vqc-grover`) | 1 | no | `QSTUDIO_LIVE_URL` |
| Doc tests (`scripts/doc_tests.py --list`) | 114 marked: 4 offline, 8 plan, 90 stack, 12 skip | offline/plan in `backend`, stack in `platform` | — |
| Repo checks | check_mocks, export_schemas, gen_docs, template_metadata, production_gate, security_scan, check_links | yes | `doctor --offline \|\| true` never fails (`ci.yml:110`) |
| Benchmarks and budgets | `bench/*` (UI scroll, check overhead, load, MENOS, loops, competitive); only the 50-orb frame test is in CI (`frontend/e2e/q-orbs.spec.ts:57`); `bench/q-mascot/*.json` has no producer in the repo | no | none |
| Earlier acceptance criteria → tests | Phase 1, 1.5, 1.6, 1.7, 1.8, 1.9, 1.11 mapped in audit 2.4; manual ones: Phase 1.5 #9 load, 1.6 #4/#9/#12, 1.11 M9 failure injection/soak/load | partly | — |

### 3.2 Stabilization plan (M1, recorded in `docs/release/STABILIZATION_REPORT.md`)

1. **Start state.** Record the CI result of `4ed4814` per job. Start the API against the user's real `~/.qstudio/runs.db`
   read-only copy and against an empty DB; confirm the `platform_event_cursors` crash is gone. Add the regression
   test the audit asks for: a platform migration step may never be edited after release (hash of each step's SQL
   committed in `contracts/`; §6).
2. **Run everything**: default suite, `-m slow`, every integration file with its gate set (compose stack, failure
   injection with `QSTUDIO_IT_FAILURE`, SSE and webhook-host cases, the 3 network-isolation tests, native swap with
   `uv sync --extra native`), vitest, all three Playwright configs, doc tests in every mode, `e2e-live` once
   against compose. Kubernetes integration is **not** run (decision 9: no kind, no kubectl).
3. **Flake detection.** No automatic reruns anywhere (a rerun hides a flake; the prompt calls a sometimes-failing
   test a bug).

   | Suite | Method | Repeats in M1 |
   |---|---|---|
   | pytest unit + conformance | `pytest-repeat` (`--count`) plus `pytest-randomly` (random order, seed printed), both dev-only dependencies | 10 per test |
   | pytest slow + integration | whole-file repeats under `--count` | 3 |
   | vitest | `vitest run --sequence.shuffle` in a loop | 10 |
   | Playwright | `--repeat-each` | 5 (default config), 3 (prod) |

   Budget: M1 measures wall time per suite and records it; repeat counts are lowered for a suite only if it
   would exceed the time the user accepts, and the report says so. Each flaky test gets a root cause and a fix,
   or a `KNOWN_ISSUES.md` entry with severity; none are skipped silently.
4. **CI additions from M1:** random order on every PR run (seed in the log); a scheduled nightly job running the
   repeat matrix above; a job that fails if any test is marked skip/xfail without a reason string.
5. **Truth audit re-run** (new dated section in `docs/TRUTH_AUDIT.md`): check_mocks, production_gate, visible
   strings, dead controls on the Phase 1.8–1.11 screens and the agent panel; fix the stale rows (audit 9.2: E4
   done but unmarked, section G allowlist text, CI list, `qstudio.projects.v1` line).
6. **Dependencies:** lockfiles exist (`uv.lock`, `frontend/package-lock.json`, `docs/package-lock.json`); verify a
   build from a clean clone with `uv sync --locked` and `npm ci`; confirm no dev dependency ships
   (`deploy/api.Dockerfile:12` uses `--no-dev`; the web image ships only `dist`). python-dotenv is only transitive
   (`uv.lock:2787`, via uvicorn); production does not autoload `.env` (§8.1).
7. **Clean-clone test:** fresh container, `git clone`, `docker compose up`, then create account → project →
   workflow → run → deploy → call API → rollback, scripted as `scripts/clean_clone.sh` and run in CI (new job).
8. **Migrations:** from empty (SQLite and Postgres) and from a snapshot of the previous version (§6.7).
9. **Performance numbers** against the budgets that exist (API latency `docs/SCALE.md`, check overhead
   `bench/checks/overhead.py`, UI scroll, orb frame time). Recorded with machine details as in RELIABILITY.md.
   A regression gate is added only for the orb test (already in CI) and the check-overhead script (deterministic
   enough to compare); the rest stay manual with recorded numbers. No new budgets are invented.

### 3.3 New findings in the merged agent code (for M1/M2)

**Later (2026-10-30):** the separate Quantum AI agent was merged into Aiden (user decision 2026-10-30) and its code deleted (`docs/TRUTH_AUDIT.md` H15).

| Finding | Where | Action |
|---|---|---|
| Endpoint string split as `"op" + "enai"`, which keeps `check_mocks.py` (`ai-feature` rule) from seeing it | `agent.py:349` | Write it plainly; add an allowlist entry with a reason, as for E7 |
| Without a key the "Built-in Synthesizer" returns canned graphs picked by keywords in the prompt, and `/v1/agent/status` always says `available: True` | `agent.py:190-343`, `:393-403` | Truth audit: label it as templates (not AI) or ask; §12.3 Q4 |
| An xAI key is sent to the Groq endpoint, with `"provider": "Groq LPU"` in the response | `agent.py:49-53`, `:349`, response `:440` | Bug fix |
| Generated graphs use `qstudio-graph/v0.1` | `agent.py:199` | Fine (legacy graph schema upgrades, `migrate.py:25-32`); test it |
| `quantum-agent-dialog.tsx` is never imported | grep: only the panel is used by `workflow-editor.tsx:30` | Dead code: remove |
| Panel opens by default | `workflow-editor.tsx:585` `useState(true)` | Follows the flag |
| `.env.example` lists `IBM_QUANTUM_TOKEN`, `AWS_BRAKET_ACCESS_KEY/SECRET_KEY/REGION`; no code reads them (Braket uses the AWS chain, `braket.py:7`) | `.env.example:100-109`, `docker-compose.yml:48-50` | Remove or document as unused (dead config) |
| `scripts/q_agent.py` reads `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`; `scripts/` is outside check_mocks' scan roots | `scripts/q_agent.py:60-74` | List in the truth audit; decide with Q4 |

## 4. Railway constraints (verified 2026-10-29) and how `deploy/railway/` handles them

### 4.1 Constraints

| Topic | Verified fact | Source | What we do |
|---|---|---|---|
| Port | Railway injects `PORT`; healthchecks use it | railway-notes §4 | Every HTTP service listens on `$PORT` (today hard-coded `--port 8000`, `deploy/api.Dockerfile:29`; Caddy `{$QSTUDIO_SITE::80}`, `deploy/Caddyfile:3`) |
| Bind address | `0.0.0.0` or `::`; private networks in environments created before 2025-10-16 are IPv6-only | §4 | Bind `::` (dual stack) |
| Healthcheck | Polled until any 2xx at deploy start only, not continuous; default timeout 300 s; requests come from host `healthcheck.railway.app` | §4 | `healthcheckPath=/readyz`; the host is allowed by any host check; continuous liveness is our own concern (Monitor uptime check) |
| Shutdown | SIGTERM then SIGKILL; draining default **0 s**; `drainingSeconds` / `RAILWAY_DEPLOYMENT_DRAINING_SECONDS`; no other signals | §4 | Lifespan shutdown in the API, existing SIGTERM handling in the worker (`api/worker.py:69-78`); draining set per service (value from compose `stop_grace_period: 60s` for workers) |
| Release step | `preDeployCommand` runs in a separate container between build and deploy; private network and variables available, volumes not mounted; non-zero exit fails the deploy, not retried; timeout 1–3600 s | §4 | `qstudio migrate` as the API service's pre-deploy command (§6.7) |
| Volumes | One volume per service; **replicas cannot be used with volumes**; mounted at start, as root; one active deployment → brief downtime on redeploy | §4 | Studio services are stateless (Postgres, Valkey, bucket); only metrics/logs stores and (if Q6 says so) RustFS carry a volume, one replica each |
| Buckets | S3-compatible (Tigris); **public network only**; no versioning/SSE/object lock/lifecycle; **no automatic backups**; virtual-hosted URL style (older buckets path-style) | §4 | Studio's object store = a Railway bucket via `QSTUDIO_S3_*`; addressing style made configurable (today forced `path`, `api/objects.py:125`); bucket backup procedure is ours (§9.4) |
| Private networking | `<service>.railway.internal`, per project+environment, runtime only (not at build), plain `http://` | §4 | All internal URLs use reference variables (§4.3); nothing internal at build time |
| Ephemeral filesystem | 1 GB Free / 100 GB paid per deployment; lost on redeploy | §4 | Production refuses SQLite and local object dirs (§8.1) |
| Restart policy | default ON_FAILURE, max 10 | §4 | Kept |
| Railway-initiated redeploys | host maintenance redeploys services | §4 | Another reason for draining and idempotent start-up |
| Cron services | `cronSchedule`, ≥ 5 min apart, must exit | §4 | Not used: our scheduler is a long-running loop process (§8.5) |
| API rate limits | Free 100, Hobby 1,000, Pro 10,000 requests/hour; Hobby 10, Pro 50 requests/second; 429 + `Retry-After`; `X-RateLimit-*` headers | §2 | Driver budget (§5.4) |
| Tokens | account and workspace tokens: `Authorization: Bearer`; project token: `Project-Access-Token` header, one environment only; OAuth 1 h | §1 | Driver auth (§5.3) |
| Errors | execution and auth errors in HTTP **200** with `errors[]`; parse/validation HTTP 400; `traceId` at the error's top level (docs put it in `extensions`) | §2 | Always inspect `errors`; read both places |
| Idempotency | No idempotency keys; mutations "generally converge" but not exactly-once; `serviceCreate` not documented idempotent | §2 | Read-before-write (§5.4) |
| Public edge | Requests ≤ 15 min with data flowing, 5 min idle; bodies must upload within 5 min; 32 KB headers | §4 | Upload chunk size (`QSTUDIO_UPLOAD_CHUNK_MB`, 8) fits; long runs are async jobs already (`sync_timeout_s: 30`, `config/instances.yaml`) |
| Spend limits | Soft alert + hard limit (min $10) on the workspace Usage page or `usageLimitSet`; a hard limit takes workloads offline | §4 | CLOUD_CONFIG_CHECKLIST step (user) |
| **Config as Code** | `railway.json`/`railway.toml` **deprecated**: new services cannot opt in; existing files stop being read **2026-12-01**. Replacement: `.railway/railway.ts` (GA), applied only by the CLI (`railway config plan\|apply`); Railway does not read `.railway/` during deploys | §0 headline, §4 Build/config | §4.2 |

### 4.2 How `deploy/railway/` handles config (decision)

**Chosen:** per-service Dockerfiles + one `deploy/railway/.railway/railway.ts` + a settings table in
`DEPLOY_TO_RAILWAY.md`. **No `railway.json`.**

- Why not `railway.json`: new services cannot use it, and it stops being read on 2026-12-01 (railway-notes §0).
  Writing one would ship a file that does nothing for the user's first deploy.
- Why `.railway/railway.ts`: it is the documented replacement and its reference documents the keys we need
  (`service(name, {source: image()|github(...,{rootDirectory}), build, start, healthcheck, healthcheckTimeout,
  preDeploy, replicas, env, volumeMounts, domains})`, `postgres()`, `redis()`, `volume()`, `bucket()`,
  `ctx.shared.X`; railway-notes §4 Build/config). **Validation:** M3 type-checks the file offline with the pinned
  `railway` npm package (`tsc --noEmit`, isolated directory, no token). If the package cannot be type-checked
  without a login, the file is dropped and the settings table becomes the only source, and the report says so.
  `domains` is **never** used (public-URL lock; the user adds the web domain by hand after sign-off).
- What IaC cannot express (railway-notes §4: restart policy, draining/overlap, cron, sleep, dockerfilePath,
  single-region placement) and what needs the dashboard or API anyway:

| Set by the user (dashboard or `railway` CLI), listed in DEPLOY_TO_RAILWAY.md | Per service |
|---|---|
| `RAILWAY_DOCKERFILE_PATH` (e.g. `deploy/railway/api.Dockerfile`), or the image reference if images are used (Q2) | all |
| Draining seconds, overlap seconds | api, web, workers, scheduler |
| Restart policy (kept default ON_FAILURE) | all |
| Region | all (one region) |
| Per-replica CPU/memory limits (`serviceInstanceLimitsUpdate` or dashboard) | all |
| Replicas (scheduler, metrics, logs: exactly 1) | all |
| Volume backups schedule | metrics, logs (and RustFS if Q6) |
| Spend soft/hard limit | workspace |
| Project/account tokens (creation and revocation are dashboard-only for revocation) | — |
| Public domain on `web` only, after `docs/SECURITY_SIGNOFF.md` exists | web |

**Services** (prompt §4a; worker kinds exist today, `api/worker.py`, `docker-compose.yml` worker services):

| Railway service | Dockerfile | Start | Health | Notes |
|---|---|---|---|---|
| `web` | `deploy/railway/web.Dockerfile` (Caddy, static `dist`, reverse proxy `/api` → `api.railway.internal`) | Caddy on `:$PORT` | `/healthz` | The only service that may get a public domain |
| `api` | `deploy/railway/api.Dockerfile` | `QSTUDIO_ROLE=api`, uvicorn on `[::]:$PORT` | `/readyz` | pre-deploy `qstudio migrate`; replicas allowed (stateless) |
| `worker-sim` | api image | `python -m qstudio_api.worker --kinds sim,loop,sweep` | none (no HTTP) | MENOS, CPU, Linux x86-64 |
| `worker-qpu` | api image | `--kinds qpu` | none | QPU submit |
| `scheduler` | api image | `QSTUDIO_ROLE=scheduler` | `/healthz` | exactly 1 replica (§8.5) |
| `metrics`, `logs`, `otel-collector` | pinned images (as compose) | — | — | Monitor stores (decision 4); volume each for the stores |
| Postgres, Redis (Valkey-compatible), bucket | Railway templates / bucket | — | — | managed |
| build workers | **not created** | — | — | No out-of-process build exists today: Build Factory compiles in the API/worker; instance images are not built on Railway (the driver uses a published runtime image, §5.1). Recorded in the register |

### 4.3 Variable references

::: v-pre
Studio variables point at Railway's with references, e.g. `QSTUDIO_DATABASE_URL=${{Postgres.DATABASE_URL}}`,
`QSTUDIO_REDIS_URL=${{Redis.REDIS_URL}}`, `QSTUDIO_S3_ENDPOINT=${{bucket.ENDPOINT}}`, shared secrets as
`${{ shared.QSTUDIO_SECRET_KEY }}` (syntax: railway-notes §3 Variables). We keep our `QSTUDIO_*` names; Railway's
`DATABASE_URL`/`REDIS_URL` are not read directly (no second name for the same setting). `ENV` is not read;
`QSTUDIO_ENV=production` is.
:::

## 5. The `railway` deployment driver (M3)

Lives in `backend/qstudio_api/qstudio_api/instances/railway.py`, implements `DeploymentDriver`
(`instances/drivers.py:49-84`), selected by `driver: railway` or `QSTUDIO_INSTANCES_DRIVER=railway`. Plain `httpx`
(already a dependency). Pinned operations and their exact signatures go into `docs/release/RAILWAY_DRIVER.md`,
copied from introspection, with the schema snapshot committed as `tests/fixtures/railway/schema.json`.

### 5.1 Resource mapping

| Ours | Railway | Operation (signature as introspected, railway-notes §3) |
|---|---|---|
| Studio deployment target | one project + one environment (`QSTUDIO_RAILWAY_PROJECT_ID`, `QSTUDIO_RAILWAY_ENVIRONMENT_ID`) | `project(id)`, `environment(id, projectId)` |
| Workflow instance | service `qsi-<instance_id>` from the runtime image | lookup `project(id){ services }`; create `serviceCreate(input:{projectId, name, source:{image}, environmentId})` |
| Instance version (bundle) | service variables + a new deployment | `variableCollectionUpsert(input:{projectId, environmentId, serviceId, variables, replace:true, skipDeploys:true})`, then `serviceInstanceDeployV2(environmentId, serviceId)` → deployment id |
| Size, replicas, health | service instance settings and limits | `serviceInstanceUpdate(environmentId, serviceId, input:{numReplicas, healthcheckPath:"/readyz", healthcheckTimeout, restartPolicyType, drainingSeconds, source})`; `serviceInstanceLimitsUpdate(input:{environmentId, serviceId, memoryGB, vCPUs})` |
| Region | service instance `region` | `serviceInstanceUpdate(... region)`; allowed values from `regions(projectId)` |
| Deploy status | deployment | `deployment(id){ status canRollback }`, `deployments(input:{projectId, environmentId, serviceId, status:{in:[...]}})` |
| Rollback | redeploy of the previous version's variables and image (not `deploymentRollback`) | as deploy; `deploymentRollback(id)` is not used because it returns `Boolean!` only and works inside the image-retention window (24–360 h by plan, §3 Rollback) |
| Stop / destroy | deployment stop; service delete | `deploymentStop(id)`; `serviceDelete(id, environmentId)` (semantics without `environmentId` unverified, §5 item 5: always pass it) |
| Logs | deployment logs | `deploymentLogs(deploymentId, limit, startDate)` polled; subscriptions not used (transport undocumented, §5 item 8) |
| Endpoints | private DNS | `http://qsi-<id>.railway.internal:8000` (`PORT=8000` set as a service variable so the address is fixed) |
| Variables, references | Railway variables | same upsert; secret values sent only at deploy, never logged |
| Volumes | not used by instances | — |

**Bundle delivery.** The local driver bakes `bundle.json` into an image (`drivers.py:229-246`, needs Docker). On
Railway the service runs the published runtime image (the API image, `QSTUDIO_INSTANCE_BASE`) and the bundle
arrives as a service variable `QSTUDIO_INSTANCE_BUNDLE_B64` (gzip + base64) with its SHA-256 in
`QSTUDIO_INSTANCE_BUNDLE_SHA256`. The runtime today reads a file path (`runtime.py:86`); M3 adds the variable as a
second source (bug-level change, tested). Railway's maximum variable size is **not documented in the pages read**;
the live test measures it and the driver refuses a bundle above the measured limit with a clear message
(reported in the capability matrix), never truncating.

**Reachability.** The API gateway proxies to instance replicas (`instances/gateway.py`). Without a public domain
(lock) it can reach them only over the private network, so instances must live in **the same project and
environment as the Studio `api` service**. This fits a project token (one environment). §12.3 Q3 confirms it.

### 5.2 Capability matrix (in RAILWAY_DRIVER.md and returned by `available()` / `capacity()`)

| Driver method (`drivers.py`) | Railway | Status |
|---|---|---|
| `available` | probe token kind + `project(id)` read | supported |
| `build` | returns the runtime image reference plus the encoded bundle; no image build | supported (no per-instance image) |
| `deploy`, `scale`, `rollback`, `stop`, `destroy` | as §5.1 | supported |
| `endpoints`, `running` | private DNS; count of SUCCESS deployments of `qsi-*` services | supported |
| `logs` (tail) | `deploymentLogs` | supported; `follow=True` by polling at the rate budget |
| `metrics` | no metrics query in the pages read | **unsupported, reported** (empty with reason; Monitor uses OTLP) |
| `capacity` | plan limits are Railway's | **reported as "managed by Railway"**, not invented |
| `sleep` / `wake` | Railway's serverless sleep differs (no outbound traffic for ≥ 5 min; first request may 502; applies only at next deployment, §4 Serverless) | **unsupported, reported**; `sleep_after_minutes` is ignored with a visible notice |
| `tunnel` | would need a public domain | **unsupported** (lock) |
| Queue-depth or metric autoscaling | not documented (§4 Scaling) | **unsupported, reported** |
| `probe(url)` | HTTP from the API over the private network | supported |

### 5.3 Auth

| Setting | Meaning |
|---|---|
| `QSTUDIO_RAILWAY_TOKEN` | the token; read per request from the environment, never stored in the DB, never logged (log filter + test) |
| `QSTUDIO_RAILWAY_TOKEN_KIND` | `project` (header `Project-Access-Token`), `account` or `workspace` (header `Authorization: Bearer`), or `auto` |

`auto` probes: `query { projectToken { projectId environmentId } }` with the project header; on `Project Token not
found` it tries `query { me { id } }` with Bearer (account); a workspace token needs `QSTUDIO_RAILWAY_WORKSPACE_ID`
and `workspace(workspaceId)`. Messages: `Not Authorized` / `Project Token not found` (observed, HTTP 200,
railway-notes §1) map to "the token is not a project (or account, or workspace) token, or is sent with the wrong header; set
QSTUDIO_RAILWAY_TOKEN_KIND". A project token whose `projectId`/`environmentId` differ from the configured ones is
refused at start. Which mutations a project token may perform is **unverified** (railway-notes §5 item 2): the
live test records it and `RAILWAY_DRIVER.md` states the result.

### 5.4 Errors, rate limits, retries, idempotent re-apply

- Every response: parse `errors[]` regardless of status; HTTP 400 = our bug (validation), raised with the message
  and `traceId` (read top level and `extensions`); HTTP 200 + errors = execution/auth failure.
- Rate limits: read `X-RateLimit-Remaining`/`-Reset`, `RateLimit-Policy`; on 429 wait `Retry-After` seconds; the
  driver keeps one client-side token bucket per token so the API's own loops cannot exhaust the plan's hourly budget.
- Retries: queries retry with exponential backoff and jitter on network errors, 429 and 5xx. A mutation is retried
  only when **no response was received**; after any ambiguous failure the driver re-reads state first.
- Idempotent re-apply without idempotency keys (**read-before-write**): look up the service by its deterministic
  name before `serviceCreate`; compare service-instance settings before `serviceInstanceUpdate`; variables use
  `variableCollectionUpsert(replace:true)` scoped to the instance service, which converges by name; a deployment is
  created only if the latest deployment does not already carry the target version (version stored as a variable
  and compared). A crash between steps resumes from what exists, as the reconciler does locally.
- Partial failure: each step is recorded in the instance's deploy log; a failure leaves the previous deployment
  serving (Railway keeps the old deployment until the new one is healthy) and the instance shows the step and
  Railway's message.

### 5.5 Tests

| Test | How | Network |
|---|---|---|
| Contract tests `tests/unit/test_railway_driver.py` | an `httpx.MockTransport` serving fixtures from `tests/fixtures/railway/*.json`; covers create, re-apply (no duplicate service), rollback, 200-with-errors, 400, 429 + `Retry-After`, ambiguous mutation failure, token-kind errors, public-domain alarm, oversize bundle | none |
| Query validation | every query string the driver sends is validated against the committed introspection snapshot with `graphql-core` (dev-only dependency) | none |
| Token hygiene | the token never appears in captured logs, DB rows, API responses or exceptions | none |
| Live test `tests/integration/test_railway_live.py` | runs only if `RAILWAY_TEST_TOKEN` and `RAILWAY_TEST_PROJECT_ID` (and `RAILWAY_TEST_ENVIRONMENT_ID`) are set; creates `qsi-test-<random>`, deploys the runtime image with a tiny bundle, checks status, logs, rollback, then deletes it in a `finally`; can write redacted fixtures with `--record` | Railway |

### 5.6 Public-domain check after create

Whether `serviceCreate` with an image source auto-generates a public domain is unverified (railway-notes §5 item 4).
After every create and every deploy the driver reads `domains(environmentId, projectId, serviceId)`. If any
service or custom domain exists, it deletes it with `serviceDomainDelete`, writes an audit row, and fails the
deploy if the delete fails. It never creates one. A contract test covers it; the live test reports what Railway does.

## 6. Freeze list (M4)

Each contract gets a committed snapshot under `contracts/` and a CI job `contracts` running
`scripts/contracts.py check`. "Breaking" is classified, not "any diff": a non-breaking diff only needs the snapshot
regenerated (`scripts/contracts.py update`); a breaking diff fails unless `contracts/accepted-breaks.yaml` has an
entry with the change, reason, reviewer and the release it ships in. The existing regenerate-and-compare guards
(`export_schemas.py --check`, `gen_docs.py --check`) stay.

| # | Contract | Snapshot and how it is produced | Breaking = |
|---|---|---|---|
| 6.1 | Control-plane REST API (OpenAPI 3.1; 268 paths / 340 operations / 63 schemas measured by the audit before the agent merge added `/v1/agent/*`) | `contracts/openapi-control.json` = `app.openapi()` with sorted keys, built with a temporary `QSTUDIO_DB` and `HOME` (never the user's); `info.version` from the package | path or method removed; parameter or field removed or renamed; new required request field; type narrowed; enum value removed; response status removed; auth requirement added to an open route |
| 6.1b | Routes outside OpenAPI | WebSockets `/runs/{run_id}/log`, `/workflows/{wf_id}/watch` and the 8 `include_in_schema=False` routes (`instances/api.py`) listed in `contracts/routes-extra.json` from the router table; S3 gateway pinned by its conformance results (`scripts/s3_conformance.py`, decision 2) | route removed; message shape changed (tested by existing tests) |
| 6.2 | Instance runtime API | `contracts/openapi-instance.json` = `create_app(<fixture bundle>).openapi()` (`runtime.py:479-628`) with `WorkflowInputs`/`WorkflowOutputs` replaced by placeholders; fixture bundle in `tests/fixtures/` | as 6.1, on the envelope (`RunBody`, `JobResult`, open paths `runtime.py:502`) |
| 6.3 | Workflow IR `qstudio-ir/v0.4` | `schemas/qstudio-ir-v0.4.json` hash pinned in `contracts/hashes.json`; any change needs a new schema version | any edit to a released schema file |
| 6.3b | IR migrations | fixtures per version: v0.2 exists (`tests/fixtures/ir/two_stage_bridge.v0.2.json`, `test_classical.py:93-105`); **add v0.3**; every fixture must upgrade to v0.4 and run | an earlier fixture that stops upgrading |
| 6.3c | IR v0.1 | **Decision: document as unsupported, not migrated.** IR is a build output; graphs v0.1 still upgrade (`types.py:13`, `test_classical.py:108-112`) and rebuild to the current IR. M1 counts (read-only) stored v0.1 IR documents in the user's DB; if any real row depends on reading one, it becomes a bug fix (add v0.1 to `LEGACY_IR_SCHEMAS`). Stale version strings fixed: `migrate.py:1`, `docs/reference/ir.md:1,18`, `scripts/build_docs_pdf.py:776,1003` | — |
| 6.4 | Graph format `qstudio-graph/v0.3` | `schemas/graph-v0.3.json` hash pinned; **new test** validates every `tests/fixtures/graphs/*` and template graph against it (none does today) | schema edit; a fixture that stops validating |
| 6.5 | `.qgraph.yaml` (`qstudio-workflow/v1`) | golden files generated once from the templates with `qgraph.dumps` into `tests/fixtures/qgraph/`; test: `dumps(loads(x)) == x` byte for byte (no `.qgraph.yaml` exists in the repo today) | golden that no longer round-trips |
| 6.6 | Node manifests | existing `frontend/src/data/generated/node-manifests.json`; classifier on top | port removed or retyped; param removed or narrowed; manifest removed |
| 6.7 | `qstudio.deploy.yaml` (`version: 1`) | `contracts/deploy-file.schema.json` = `DeployFile.model_json_schema()` + each `SPECS[kind].model_json_schema()` (`platform/iac.py:50-62`, `resources.py:605-616`). Generated **after** decision 7b adds `aliases` (additive) | field removed; new required field; type narrowed; kind removed; `extra="forbid"` means a removed field breaks files |
| 6.8 | CLI surface (93 leaf commands) | `contracts/cli.json` from the same walk as `gen_docs.py:311-341` (command path → params, types, required, defaults); `docs/reference/cli.md` stays the human view. Generated after `qstudio migrate`, `qstudio keys rotate`, `qstudio doctor --cloud` exist | command removed or renamed; option removed; option made required; default changed |
| 6.9 | DB schema: product store | `contracts/db-schema.sqlite.sql` and `contracts/db-schema.postgres.sql`: schema dump after migrating an empty DB; `len(MIGRATIONS) == SCHEMA_VERSION == 18` (`store.py:43,86-383`); per-step SQL hash pinned | edit of a released step; column/table drop without a documented expand/contract |
| 6.10 | DB schema: platform namespaces | same dump per namespace (`resources`, `audit`, `events`, `keys`, `storage`, `compute`, `databases`, `monitor`, `functions`; `platform/migrations.py`); per-step hash pinned (the `platform_event_cursors` incident was a step edited in place) | as 6.9 |
| 6.11 | Config keys | key sets of `config/*.yaml` (values like prices stay beta) | key removed or renamed |

**Migrations as an explicit release step (6.12).**

| Item | Plan |
|---|---|
| Command | `qstudio migrate [--check] [--dry-run]`: applies `store.MIGRATIONS` and every platform namespace; `--check` exits non-zero if anything is pending |
| Lock | Postgres `pg_advisory_lock` on a fixed key around the whole run; SQLite `BEGIN IMMEDIATE`. Two concurrent runs: one waits, then finds nothing to do (test) |
| Start-up | `QSTUDIO_MIGRATE_ON_START`: `on` for laptop (today's behaviour, `store.py:422-424`), `off` in production; there the API, workers and scheduler refuse to become ready while the schema is behind or ahead (core gets the ahead-of-code guard that platform namespaces have, `migrations.py:51-52`) |
| Railway | `preDeployCommand: qstudio migrate` on the `api` service only |
| Down path | **No down-migrations are written** (none exist except `compute_adoption.down`, `adopt.py:150-169`). Rollback = `qstudio migrate` takes a pre-migration backup (pg_dump to the bucket, §9.4) and refuses to run if the backup fails; rolling back a release = restore that backup + previous image. Future migrations follow expand/contract so release N-1 code runs on schema N. Tested: migrate → restore → previous code starts |
| Tests | from empty (SQLite, Postgres); from a committed snapshot of the previous version's DB (taken at M4 from a fresh DB populated by the acceptance suite, no user data); the user's real DB copy once in M1 (not committed) |

## 7. The nine decisions: where each is implemented

| # | Decision | Today (audit) | Implementation (files, config keys) | Tests |
|---|---|---|---|---|
| 1 | Prices in config, labelled beta; meter everything; charge zero | placeholders, no beta label, no charge-zero switch; `QSTUDIO_BATTERIES=off` stops metering too (`batteries.py:124-130`) | `config/platform.yaml` and `config/batteries.yaml` get `beta: true` and `billing.charge: false`; switch in the single write point `Batteries.write` (`batteries.py:228`): negative deltas become 0, the priced amount goes to `meta.would_charge`; UI shows "beta price, not charged". Plan limits (`platform/control.py:128-140`) still apply. `log_gb` gets a meter call in Monitor ingestion (`monitor/collect.py:215`, `service.py:448`), which today never records it | ledger rows for every metered path carry `would_charge` and `delta = 0`; level never drops; plan limits still 429 |
| 2 | ceph s3-tests in an isolated container, not vendored | runner exists, never run (`scripts/s3_conformance.py:1-12`) | run it in M2 against the local gateway in a throwaway container; write pass rate and unsupported operations into `docs/deploy/S3_COMPATIBILITY.md` | the published numbers come from the run's output file |
| 3 | Draft tables | **done** (backup + 37 tables dropped, user-approved) | M1 re-verifies start-up against that DB | §3.2 step 1 |
| 4 | Observability off on laptop, on in production | compose runs collector/metrics/logs unconditionally (`docker-compose.yml:256,270,290`); no light mode (Monitor answers 503 `store_unavailable` without stores, `monitor/config.py:84-85`) | compose `profiles: [observability]` on those three services and the two URLs only set when the profile is chosen (`scripts/setup_env.py --observability`); production: stores as Railway services, `features.monitor: true`. **"Light mode" (logs and basic metrics in the platform DB) is not built; building it is a feature → register, Q5** | compose config test; Monitor 503 message test exists (`test_monitor_api.py`) |
| 5 | Log storage free allowance, billed beyond it (not in beta); warm workers not billed; keep-warm is a paid option | `log_gb` priced, never metered; warm/reserved workers already not billed (`functions/invoker.py:722-723`, `pricing.py:135-137`) | `free.log_gb` allowance key next to the price (value chosen by the user, `null` until then; no invented number); meter call as in 1. Keep-warm (`concurrency.reserved`) gets a price unit `warm_worker_hour` with value `null` → preview says "price not set" | allowance math; reserved workers still produce no charge rows |
| 6 | Workflow results to a database by reference at deploy time; no graph/IR change | not built (`DATABASES.md:308-310`) | Injection already works: a `source: workflow` service's `env` can reference a database output (`platform/refs.py`), resolved at deploy. The **writer** (runtime storing each result in that DB) is new behaviour → register as Partial, Q7. Databases are off in production anyway | ref resolution test for a workflow service env (existing refs tests extended) |
| 7a | Auto minor DB upgrades only in a maintenance window, after a snapshot | `auto_minor_upgrade` defaults `True` (`resources.py:345`); no window → applied immediately (`databases/controller.py:11-13,225-230`) | without `maintenance_window` an available minor upgrade is shown as pending, not applied; inside the window the controller first takes an on-demand backup (`databases/backups.py`) and aborts the upgrade if it fails | test_databases_controller: no window → no upgrade; window → backup then upgrade; failed backup → no upgrade |
| 7b | Function aliases in `qstudio.deploy.yaml`; weights stay runtime | runtime-only (`functions/schema.py:9,44-51`; `invoker.py:129-166`); no `aliases` field (`FunctionSpec`, `resources.py:243`) | `FunctionSpec.aliases: dict[str, int \| "latest"]` (optional, additive); apply sets alias → version; traffic weights remain `set_alias` runtime state and are not exported | plan/apply/export round trip (`test_platform_api.py:148`); weights survive an apply |
| 7c | First failed revision: retry only transient infra errors, max 3 with backoff | not retried; exception path sets `retry=True` without cap or classification (`compute/services.py:8-12,394-418`, `rollout.py:12`) | classify `DriverError`s from the Docker daemon/network (pull timeouts, daemon 5xx, connection refused) as transient; container exit codes and health failures are never transient; counter on the revision, backoff from the reconciler's | test_compute_rollout: transient ×3 then Failed; exit code → Failed at once |
| 7d | Access keys scoped to one project by default; org-wide only by admins | `AccessKeyRequest.project: str \| None = None` = org-wide (`platform/api.py:64-67`); any member may create (`:148-151`) | `project` required unless `org_wide: true`, which needs `who.role_in(org) == "admin"` (`auth.py:51`); existing keys unchanged | member creating org-wide → 403; default request without project → 422; admin org-wide → 201 |
| 7e | `QSTUDIO_SECRET_KEY` rotation by key IDs, old+new accepted, `qstudio keys rotate`, fail closed on change | no key IDs; vault prefix `v1:` is a format version; derived HMACs fall back to per-DB secrets (every use in the audit's `QSTUDIO_SECRET_KEY` table) | key ID = first 8 hex chars of SHA-256 of the key (no extra setting); new ciphertext prefix `v2:<kid>:`, `v1:` still read; `QSTUDIO_SECRET_KEYS_PREVIOUS` (comma list) accepted for reading and HMAC verification during rotation; a key-check value per kid stored in DB meta, checked at start: no configured key matches → **refuse to start** naming the problem and the command; `qstudio keys rotate` re-seals every vault ciphertext (org/project secrets, instance env vars, platform key copies, variables, outputs, DB credentials) and records the new check; production requires `QSTUDIO_SECRET_KEY` and `QSTUDIO_WORKLOAD_SECRET` (no per-DB fallback). Webhook receivers and running instances that hold derived secrets are listed in the rotation doc | start with changed key → clear error; rotate → every sealed value readable with the new key only; old+new period works |
| 8 | Image scan gates CI for critical/high with a fix; the rest on an allowlist with reason and expiry | `security` job fails on high/critical unless accepted (`scripts/security_scan.py:118-129`, `config/security-accepted.yaml` has `review_by`); `--engines` not in CI; no "fix available" filter | filter on `FixedVersion` present; images of the production profile gate; engine images (`--engines`) run in CI too and gate only for features on in production, others reported; every allowlist entry needs `reason` and `expires` (expired → fail) | scan script unit test with a canned trivy report |
| 9 | Kubernetes: interface and stub only; no kind/kubectl; not release-ready | full drivers exist; CI job would install kind (`ci.yml:285-347`) | code kept; selecting `kubernetes` needs `QSTUDIO_EXPERIMENTAL_KUBERNETES=on`, refused in production; the CI job becomes `workflow_dispatch` only (not deleted); flag table says "not release-ready" | contract tests (43) keep running on the fake API |

## 8. Cloud mode (M3)

### 8.1 Central settings validation

New `backend/qstudio_api/qstudio_api/settings.py`: one declared list of every variable (name, type, default,
required in production, refused development values, where used). Called first in `main.py`, the worker and the
scheduler. Modules keep reading `os.environ` (no refactor of 62 files); a test fails if code reads a `QSTUDIO_*`
name that is not declared.

| In production (`QSTUDIO_ENV=production`) | Rule |
|---|---|
| `QSTUDIO_DATABASE_URL` | required, PostgreSQL; SQLite refused |
| `QSTUDIO_REDIS_URL` | required |
| `QSTUDIO_S3_ENDPOINT/_BUCKET/_ACCESS_KEY/_SECRET_KEY` | required; local object dir refused |
| `QSTUDIO_SECRET_KEY` | required, 32 bytes base64, not a known example value, matches the DB key check |
| `QSTUDIO_WORKLOAD_SECRET` | required (no DB fallback) |
| `QSTUDIO_AUTH` | `oidc` only; `QSTUDIO_OIDC_ISSUER`/`_AUDIENCE` required; `QSTUDIO_DEV_AUTH_SECRET` refused |
| `QSTUDIO_PUBLIC_URL`, `QSTUDIO_CORS_ORIGINS` | required, `https://`, no `localhost` |
| drivers | `QSTUDIO_INSTANCES_DRIVER` in `railway`/`none`; any `local-docker` or `kubernetes` driver with its feature on refused |
| dev switches | `QSTUDIO_IBM_FAKE_BACKEND`, `QSTUDIO_MONITOR_PRIVATE_TARGETS=on`, `QSTUDIO_STORAGE_WEBHOOK_PRIVATE=on`, `QSTUDIO_SANDBOX` not `off`, seed rows present → refused |
| `.env` | no `load_dotenv()` (`main.py:34-36`) and no assistant `.env` fallback |
| optional | `QSTUDIO_SMTP_URL`/`_FROM` (alarm email only, `monitor/config.py:88-89`), `GROQ_API_KEY` |

One error at start lists **every** problem with the fix for each, then exits non-zero. `staging` reports the same
list as warnings. `playwright.prod.config.ts:97-104` (which uses `QSTUDIO_ENV=production` with `QSTUDIO_AUTH=dev`
and SQLite) moves to `staging`; `scripts/production_gate.py:49` generates a valid temporary key and settings.
Separate tests prove production refuses each rule.

### 8.2 Health

| Endpoint | Where | Checks |
|---|---|---|
| `/healthz` | API, scheduler, instance runtime, web (Caddy static) | process alive; no dependencies |
| `/readyz` | API, instance runtime | DB reachable, schema at code version, Redis ping, bucket head; 503 while draining |
| `/health` (`main.py:480-490`), `/v1/health` (runtime) | unchanged (frozen API) | — |

### 8.3 Logs

JSON on stdout by default in production (`QSTUDIO_LOG_JSON`, `telemetry.py:83-97`), with `request_id` and
`trace_id`; a redaction filter for `Authorization`, `Project-Access-Token`, `token=` query values and declared
secret variables; test with each.

### 8.4 Graceful shutdown

FastAPI lifespan: on SIGTERM `/readyz` turns 503, background loops stop, in-flight requests finish within
uvicorn's `--timeout-graceful-shutdown` (set from `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` when present). Worker keeps
its handler. Test: SIGTERM during a request completes it; during a run the worker finishes it.

### 8.5 Separate processes for scheduler and workers (no new features)

Today the API process runs every loop (`main.py:75,79,102-103,115-163,203,256,358`). New `QSTUDIO_ROLE`:

| Role | Serves HTTP | Loops |
|---|---|---|
| `all` (laptop default) | yes | all, as today |
| `api` | yes | none |
| `scheduler` | `/healthz` only | all |

Same functions, same code paths, chosen by one variable; existing env switches (`QSTUDIO_PLATFORM_LOOPS` etc.) keep
working. Batteries recharge, sweepers and catalog sync have no leader election (audit 4e), so the `scheduler` runs
exactly one replica (documented; the reconciler's leases and the instances leader logic tolerate more).

### 8.6 `qstudio doctor --cloud`

Read-only checks, each pass/fail with a fix: settings validation; DB connect, schema version, migration lock free;
Redis ping; bucket put/get/delete of a temporary object; secret key strength and DB key check; OIDC discovery
fetch; `QSTUDIO_PUBLIC_URL`/CORS https; instances driver (with `railway`: token kind probe and `project(id)` read,
no mutation); Monitor stores reachable if Monitor is on; SMTP connect if set. Exit code non-zero on any failure.
Gating in the production-like CI job; the laptop `doctor --offline || true` step stays as it is.

### 8.7 `production-like` compose profile

`docker compose --profile production-like up`: services `web`, `api`, `worker-sim`, `worker-qpu`, `scheduler` built
from `deploy/railway/*.Dockerfile`, with **no Docker socket**, `read_only: true` + tmpfs (ephemeral filesystem), a
different `PORT` per service, memory limits, network aliases `postgres.railway.internal`, `redis.railway.internal`,
`api.railway.internal`, a RustFS standing in for the bucket (virtual-hosted addressing where RustFS supports it; if
not, the difference is recorded), `QSTUDIO_ENV=production`, and a test-only OIDC issuer (`tests/support/`). Smoke
test `tests/integration/test_cloud_smoke.py` (gated by `QSTUDIO_IT_CLOUD`): sign in → project → workflow → run on
the worker → result; `qstudio migrate` as a separate step; `doctor --cloud` passes. Deploy in this profile uses
`driver: none` (refusal checked); the `railway` path is covered by §5.5.

## 9. Hardening (M3–M4; configuration, tests, docs)

| Item | Today | Plan |
|---|---|---|
| Security headers | Caddy sets nosniff, referrer policy, removes `Server` (`deploy/Caddyfile:66-70`); no CSP/HSTS/frame/permissions | Caddy adds HSTS (production), `frame-ancestors 'none'` + `X-Frame-Options DENY`, Permissions-Policy, and a CSP derived from the production build; CSP ships report-only first in the e2e-prod run, then enforced once that run is clean |
| CORS | origins from `QSTUDIO_CORS_ORIGINS`, methods/headers `*`, no credentials (`main.py:65-70`) | origins required and validated (§8.1); methods and headers narrowed to what the frontend sends |
| Tokens and cookies | bearer token in `localStorage`; `?token=` on WebSocket/SSE/download URLs (`frontend/src/lib/auth.ts:22-38`, `api/auth.py:170-176`, `client.ts:1867,2231`); only cookie is the Compute sticky cookie (`compute/gateway.py:187`, no `secure`) | Moving auth to HttpOnly cookies is a feature → register. Now: `token=` redacted in API and Caddy access logs (test); sticky cookie gets `secure` behind HTTPS; strict CSP limits XSS exposure of `localStorage` |
| CSRF | none; not needed while auth is a bearer header | test that no cookie authenticates a state-changing request; documented |
| Body size, timeouts | no global limit (per-feature limits listed in audit §5) | Caddy `request_body max_size` from config (above the upload chunk size), uvicorn `--timeout-keep-alive` and `--limit-concurrency` from config; Railway's 15 min / 5 min edge limits documented |
| Rate limits | per-key only on instance gateway (`instances/gateway.py:101-102`); none per IP/user | small ASGI middleware with a Redis fixed window, per IP and per principal, limits from config, 429 + `Retry-After`; client IP taken from the proxy chain only when the request came through our Caddy (Railway's forwarded-header behaviour is unverified; the live check is in DEPLOY_TO_RAILWAY.md) |
| Secrets | encrypted at rest (vault), redaction tests exist (`test_security.py`) | re-run; `docs/release/SECRETS_ROTATION.md`: every secret (`QSTUDIO_SECRET_KEY` via §7e, `QSTUDIO_WORKLOAD_SECRET`, OIDC client, Postgres and Redis passwords, bucket credentials via `bucketCredentialsReset`, RustFS SSE key, Groq key, Railway tokens: revocation dashboard-only) with order and impact |
| Tenant isolation | `test_security.py`, `test_m9_security.py` | re-run against the production-like profile |
| Backups (9.4) | customer DB backups exist; no platform DB backup; buckets on Railway have no automatic backups (railway-notes §4) | `scripts/platform_backup.py` (pg_dump/pg_restore, SQLite `.backup`) documented in `docs/release/BACKUP_RESTORE.md`; CI job: back up a populated Postgres, restore into a fresh one, `qstudio migrate --check`, row counts equal. Bucket procedure: periodic copy to a second S3 provider chosen by the user (who must act: user) |
| Cost safety | instance cap and replicas from `config/instances.yaml`; plan limits | production values in the production config files; Railway per-replica limits and spend limits in the checklist |
| SBOM | none | CycloneDX per shipped image with trivy (`--format cyclonedx`, already used by the security job), attached to the release |
| Licence report | `docs/deploy/LICENSE_REVIEW.md` (Phase 1.11 components); no `NOTICE`, no `LICENSE` at the repo root | `NOTICE` generated from trivy's licence scan of the shipped images, grouped by licence; copyleft components listed with how they are used (linked, separate process, base OS); the product's own licence is Q8 |
| Scan gate | §7 row 8 | as there |

## 10. Release engineering (M5)

| Item | Plan |
|---|---|
| CI additions | `contracts` (freeze checks), `clean-clone`, `production-like` (smoke + `doctor --cloud`), `backup-restore`, `railway-contract` (inside `backend`), nightly flake matrix, settings/env-table drift check, scan gate with `--engines`; `kubernetes` job manual-only |
| Release workflow | on tag `v*`: build `api`, `web` images tagged by version and pushed by digest to the registry chosen in Q2; SBOM + NOTICE + licence report + scan report as release assets; docs build (existing `docs-release.yml`) |
| `CHANGELOG.md` | new, Keep a Changelog format; first entry `0.9.0-beta.1` summarising Phases 1–1.11 from the phase docs |
| Release notes, upgrade notes, rollback | `docs/release/RELEASE_NOTES_0.9.0-beta.1.md` with upgrade steps (`qstudio migrate`) and the rollback procedure (§6.12) |
| Compatibility | `docs/release/COMPATIBILITY.md`: what minor/patch may change (additive per §6 classifier), announcement of breaks (CHANGELOG + accepted-breaks entry, one minor release of deprecation), support window for `release/phase1` |
| Known issues | `docs/release/KNOWN_ISSUES.md` from M1 (severity, reproduction, workaround) |
| Environment variables | `.env.example` regenerated complete (no values) and `docs/release/ENVIRONMENT.md` (name, required, default, where used) generated from `settings.py`, drift-checked in CI |
| Feature flags | `docs/release/FEATURE_FLAGS.md` (flag, default per profile, controls, test status) from §2 |
| `docs/release/DEPLOY_TO_RAILWAY.md` | empty project → services (§4.2 table) → Postgres, Redis, bucket → secrets (how to generate each) → variables per service → pre-deploy migrate → start order (data services, `api`, `scheduler`, workers, `web`) → `qstudio doctor --cloud` → security sign-off → domain on `web` → rollback. Every command run in the production-like profile where possible; Railway-only steps marked as such |

## 11. M6 deliverables

| Document | Outline | Verified against the repo by |
|---|---|---|
| `docs/release/NOT_COVERED_REGISTER.md` | every Appendix A item plus findings (§3.3, Docker-only services, light mode, decision 6 writer, cookie auth, build workers, error tracking, ClamAV in cloud, bucket backups, licence, `scripts/q_agent.py`) with status (Done / Partial / Not built / Flagged off / Needs decision or legal review), what exists, what is missing, who must act, where it will be configured or built | `scripts/check_register.py` (CI): every cited path exists; every "Done" row cites a test that `pytest --collect-only` finds or a file; every Appendix A item has a row; audit §11 is the starting evidence |
| `docs/release/CLOUD_CONFIG_CHECKLIST.md` | ordered steps (accounts and spend limits, domain/DNS/TLS, Railway project and services, Postgres/Redis/bucket, secrets with generation commands, variables per service, migrations, admin bootstrap, email, error tracking, backups, monitoring/alerts, security sign-off before any public URL, smoke tests, rollback, launch-day list), each with "success looks like" | same script: every variable named is declared in `settings.py`; every command exists in the CLI snapshot; every service exists in `deploy/railway/` |

## 12. Milestones, risks, questions

### 12.1 Milestones

| M | Work | Acceptance checks |
|---|---|---|
| M0 | This plan | file exists; docs site builds |
| M1 | Stabilization (§3.2), agent fixes (§3.3), truth audit re-run | CI green on `main` (all jobs except manual `kubernetes`); flake matrix clean or each flake in KNOWN_ISSUES with severity; STABILIZATION_REPORT.md; clean-clone script passes; start-up on the user's DB copy works |
| M2 | Decisions 1–9 (§7), flags (§2), production config files, s3-tests run | FEATURE_FLAGS.md matches §2 and the config files (test); each decision's tests pass; S3_COMPATIBILITY.md has the real pass rate; no working code deleted (diff review) |
| M3 | Settings validation, health, logs, shutdown, roles, `qstudio migrate`, `doctor --cloud`, production-like profile, `deploy/railway/`, `railway` driver | production refuses each dev setting with one message (tests); smoke test passes on production-like; driver contract + query-validation + token-hygiene tests pass; `.railway/railway.ts` type-checks or is dropped with the reason recorded; live test passes if the user provides a token |
| M4 | Hardening (§9), freeze snapshots and classifier (§6) | `contracts` job fails on a deliberate breaking change and passes after an accepted-breaks entry (tested on a branch); backup-restore job green; isolation tests pass on production-like; headers asserted by test |
| M5 | Release engineering (§10) | release workflow dry run on a test tag in a fork or with `workflow_dispatch` (no push to a registry without the user); CHANGELOG, notes, COMPATIBILITY, ENVIRONMENT, DEPLOY_TO_RAILWAY complete; SBOM, NOTICE, scan report produced |
| M6 | Register and checklist (§11) | `check_register.py` passes; every Appendix A item present |
| M7 | Final clean-clone verification, tag, branches | all acceptance criteria of the prompt §8 ticked with evidence; `release/phase1` + tag `v0.9.0-beta.1` created locally; `phase2` created; pushing the tag and branches only with the user's go-ahead |

### 12.2 Risks

| Risk | Effect | Mitigation |
|---|---|---|
| CI was red on origin/main before the merge | M1 is larger than "fix flakes" | Start M1 from the job list of the `4ed4814` run |
| Railway assumptions unverified: no Docker socket, project-token permissions, auto-created domains, variable size, forwarded headers, `serviceDelete` without environment (railway-notes §5) | driver or layout adjustments after the user's first live run | Live test reports each; driver fails closed on each unknown; DEPLOY_TO_RAILWAY.md marks them |
| IaC file cannot be validated offline | settings must be entered by hand | Settings table is complete on its own |
| Production on Railway has no Databases, Functions, Compute, code sandbox (and Storage until Q6) | the cloud beta is narrower than the laptop | Stated in FEATURE_FLAGS.md, release notes and the register |
| Moving e2e-prod to `staging` | the production refusal is tested separately, not by that suite | Dedicated refusal tests (§8.1) |
| Bucket addressing (virtual-hosted vs path) and RustFS behaviour in the production-like profile | smoke passes locally, fails on Railway | Configurable addressing; DEPLOY_TO_RAILWAY.md check with `doctor --cloud` bucket test |
| Contract snapshots taken before decision 7b / new CLI commands | false "breaking" alarms | Snapshots generated at M4, after M2/M3 |
| Secret-key rotation touches every sealed value and HMAC | missed use → unreadable value | Test enumerates every `seal`/HMAC call site via grep and requires each in the rotation test |
| Agent panel is the newest, untested code | regressions in the editor | Flagged off in production; tests in M1 |

### 12.3 Questions for the user

| # | Question | Default if not answered |
|---|---|---|
| Q1 | Cloud sign-in needs `QSTUDIO_AUTH=oidc` and an identity provider (`off`/`dev` are refused). Which provider and issuer? (Password reset and MFA then belong to it.) | Plan and checklist written for a generic OIDC issuer; production cannot start until one is set |
| Q2 | Where should release images live (registry, public or private)? Railway accepts private registry credentials only on the Pro plan (railway-notes §3), and the `railway` driver needs the runtime image from a registry. Which Railway plan will you use? | Studio services build from the GitHub repo with `RAILWAY_DOCKERFILE_PATH`; the driver's runtime image reference is a required setting with no default |
| Q3 | Customer instances deployed by the `railway` driver must live in the same Railway project and environment as Studio's `api` to be reachable without a public domain. Agree? Which token kind will you give it (project token preferred)? | Same project/environment; `QSTUDIO_RAILWAY_TOKEN_KIND=auto` |
| Q4 | Quantum AI Agent: proposed laptop on, production off. Without a key it returns canned graphs as "Built-in Synthesizer". Keep that path labelled as templates (not AI), or hide it so the panel only works with a key? | Laptop on, label it "templates, not AI", production off |
| Q5 | Decision 4's laptop "light mode" (logs and basic metrics in the platform DB) is not built. Build it in 1.12 (a feature) or record it in the register? | Register; laptop Monitor shows "store not running" until the `observability` profile is started |
| Q6 | Storage (customer buckets) on Railway: off for the beta, or on with RustFS as a Railway service (one volume, one replica), or on the Railway bucket (no versioning, SSE, lifecycle)? | Off in production; Studio's own objects use the Railway bucket directly |
| Q7 | Decision 6: injection by reference works; the runtime writing each result into the bound database is not built. Build the writer now (feature) or register it? | Register |
| Q8 | The repository has no `LICENSE` file. Which licence does Qaulium Studio ship under (needed for `NOTICE` and the copyleft review)? | NOTICE lists third-party licences; product licence marked "needs decision" in the register |
| Q9 | Error tracking is not built. Add one SDK (which provider), or register only? | Register; JSON logs only |
| Q10 | ClamAV for dataset uploads in the cloud (a Railway service running `clamd`), or accept unscanned uploads in the beta? | Unscanned, stated in the register and the checklist |
| Q11 | `qstudio keys` is today the instance API-key group; the prompt asks for `qstudio keys rotate` for the master secret key. Keep that exact name (help text explains), or use `qstudio secret-key rotate`? | `qstudio keys rotate` as the prompt says |

#### Answers (user, 2026-10-29)

| # | Answer |
|---|---|
| Q8 | **Proprietary.** `LICENSE` states all rights reserved; `NOTICE` lists third-party licences and how each is used in the shipped images. |
| Q6 | **Storage off for the beta** in the production profile; Studio's own datasets and artifacts use the configured S3-compatible bucket directly (backed up by our procedure, since Railway buckets have no backups). |
| Q5 | **Register.** Observability is off by default in the laptop profile (stack opt-in); the DB-backed light mode goes to `NOT_COVERED_REGISTER.md` for Phase 2. |
| Q2/Q3 | **Same Railway project and environment as Studio's API; images on GitHub Container Registry, public.** No private-registry credentials are needed, so this works on any Railway plan. |
| Q1, Q4, Q7, Q9, Q10, Q11 | Not asked separately: the defaults in the table above apply. |
