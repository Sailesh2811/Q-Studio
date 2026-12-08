# Stabilization report (Phase 1.12 M1)

Date: 2026-10-29. Start: `main` at `4ed4814` (Phase 1.11 merged with origin/main), whose GitHub CI run
`40832601976` failed in five jobs. Everything below was run on the development laptop unless it says CI.

**Machine:** AMD Ryzen 7 170 (16 threads), 14 GiB RAM, Linux 7.0.0-38, Docker Engine 29.9.2, uv 0.11.32,
Node 24.18, Python 3.12. Playwright's default config ran in CI's own image (`mcr.microsoft.com/playwright:v1.58.0-noble`).
The laptop was **not idle**: the user's browser and dev server used 1–1.5 cores throughout, and suites often ran
side by side. Timing numbers are therefore upper bounds; flakes that appeared only under that load are called out.

**Test stack:** compose project `qs-r1` (own `.env` in the scratch directory, ports 15432/16379/19000/18080/18428/19428,
`QSTUDIO_ADMINS=doctest@example.com`, `QSTUDIO_MONITOR_PRIVATE_TARGETS=on`, `QSTUDIO_AUTH=dev`), images built from
this tree. Docker was driven with a throw-away `DOCKER_CONFIG` (the user's `~/.docker` was not touched).

## 1. The five red CI jobs: root causes and fixes

| Job | Symptom | Root cause | Fix | Commit |
|---|---|---|---|---|
| Security scans | 1 failing finding | **Not** util-linux: CVE-2026-76642 & co. have no fixed Debian package, so they only report. The failing one was CVE-2026-116587, go-jose 4.1.5 inside Caddy 2.11.7 (the latest Caddy; fix in go-jose 4.1.6) | Accepted in `config/security-accepted.yaml` with reason and `review_by: 2026-11-23` (same treatment as the Caddy Go stdlib CVEs). Also: `deploy/web.Dockerfile` no longer hides a failed `apk upgrade` behind `\|\| true` (a local build shipped the vulnerable curl that way) | `f70db4c` |
| Frontend (vitest) | theme-tokens: 12 hits in CI, 0 locally | Vitest 5's on-disk module cache (`fsModuleCache`, default on) keyed the test by its own text, so its `import.meta.glob` list stayed stale locally; the hits were real (`text-white` in the merged agent panel/dialog) | `fsModuleCache: false` in `vitest.config.ts`; the panel uses tokens (fixed violet only where the test allows it); the unused dialog got the same minimal change | `f70db4c`, `a97fc32` |
| Fresh account and accessibility | 3 axe tests time out in `waitForFunction`; matrix: `runbar.agent` not in the inventory | Little Fire (the mascot, on the sign-in screen) redrew every frame even under reduced motion; the app's reduced-motion CSS gives *every* element a 0.01 ms transition, so each redraw started a transition and `getAnimations()` never settled. (The agent panel's endless pulses would have done the same.) The inventory failure was the new toggle | Still sprite under reduced motion (redrawn only when its expression changes); panel without endless animations; `runbar.agent` and `agent.*` in `controls.ts` with `e2e-prod/agent.spec.ts`; the a11y suite runs axe on the open panel; contrast issues axe then found in the panel fixed | `f70db4c`, `a97fc32` |
| Platform | `psql` to `pooler.main.database.internal:6432`: connection refused | Race: the database became Ready as soon as the PgBouncer container *started*, before it listened | The controller probes `pg_isready` through the pooler from the primary and stays Provisioning (requeue 2 s) until it answers, failing after the health timeout; unit tests for both paths | `f70db4c` |
| Kubernetes on kind | `assert not True`; "appendonlydir" | Decision 9: not release-ready. Two real driver bugs: PVC deletion is asynchronous; a `network=False` helper pod reached the internet | Job runs only on `workflow_dispatch`; both in `KNOWN_ISSUES.md` (KI-K8S-1/2) with reproduction | `f70db4c` |

A sixth failure was hidden behind the platform one: once past the pooler, every stack test that signs in (storage,
deploy, monitor, doc tests) would fail, because origin/main changed `.env.example` to `QSTUDIO_AUTH=off`
(`56fd1eb`). CI's stack now sets `QSTUDIO_AUTH=dev` explicitly (`6ee454f`), reproduced and verified on `qs-r1`.

## 2. Quantum AI Agent (merged from origin/main without tests)

`a97fc32`. `QSTUDIO_AGENT` (on in the laptop profile; off with `QSTUDIO_ENV=production`; off → status `enabled:false`,
generate 503, no panel or toggle). Honesty fixes from plan §3.3, each tested: without a key the mode is
"Templates (not AI)" and `available` is false; an xAI key is never sent (it went to Groq's endpoint); `"op" + "enai"`
is gone (allow-listed instead); drafts carry `source`/`note` and the Build Factory's real `check`; no invented gate or
qubit counts; the loading row no longer ticks fake steps; "Run" became "Apply and open Run". `.env.example` and compose
mark `IBM_QUANTUM_TOKEN`, `AWS_BRAKET_*`, `IONQ_API_KEY`, `RIGETTI_API_KEY`, `GEMINI_API_KEY` (and OpenAI/Anthropic
outside `scripts/q_agent.py`) as "not read yet". `quantum-agent-dialog.tsx` is kept and listed (KI-AGENT-1).
Tests: `tests/unit/test_agent.py` 25 (provider HTTP through `httpx.MockTransport`, no network),
`src/components/agent/__tests__/quantum-agent-panel.test.tsx` 5, `e2e-prod/agent.spec.ts` 1 + axe on the panel.

**Later (2026-10-30):** the separate Quantum AI agent was merged into Aiden (user decision 2026-10-30) and its code deleted; its no-key starter templates are now Aiden's (`docs/TRUTH_AUDIT.md` H15).

## 3. Suites

| Suite | Command | Result | Wall time |
|---|---|---|---|
| Backend unit + conformance (CI's `-m "not slow"`, which also runs the Docker-backed Functions file when Docker is up) | `uv run pytest -m "not slow"` | baseline at `4ed4814`: 1424 passed, 93 skipped. After M1, random order seed 2024: **1456 passed**, 93 skipped, 0 failed | 10–11 min |
| Acceptance (simulators) | `uv run pytest -m slow` | **74 passed** | 3 min 44 s |
| Each test file alone (catches import-order dependencies) | per file, 4 in parallel | 81 files, **all passed** (after the CLI import fix) | — |
| Integration (CI's platform step) | `pytest -m integration tests/integration` on `qs-r1` | **34 passed**, 74 skipped (gated: K8s 7, failure injection 10, storage 49 and SSE/webhook, deploy, monitor; run separately below) | 9 min 45 s |
| Sandbox | `pytest tests/unit/test_sandbox.py` (image built) | 9 passed | 40 s |
| Functions quantum template (needs `qstudio-api:dev`) | `-k quantum_template` | 1 passed | 4 min 52 s |
| Storage through the S3 gateway | `test_storage_s3.py test_storage_compat.py` | 47 passed, 2 skipped (SSE, webhook-to-host: need extra stack settings) — after the order fixes; 10 random orders pass | 13 s |
| Deployed instances | `test_deploy.py` | 2 passed | 6 min 43 s |
| Deploy smoke (build, deploy, call, logs, scale, rollback, destroy) | `test_deploy_smoke.py` | 1 passed | 1 min 57 s |
| Monitor | `test_monitor_stack.py` | 5 passed | 4 min 9 s |
| Network isolation (3 tests CI never ran) | `pytest -m integration tests/unit/test_platform_network.py -k "not kubernetes"` | 3 passed | 10 s |
| **Failure injection** (CI never runs it) | `QSTUDIO_IT_FAILURE=… QSTUDIO_IT_COMPOSE_PROJECT=qs-r1` | **10 passed** | 12 min 27 s |
| Doc tests offline + plan | `scripts/doc_tests.py` | pass (5 marked skip with reasons) | — |
| Doc tests against the stack | `scripts/doc_tests.py --mode stack` | 1 failure on a fresh stack (`compute.md:77`, a 500 from a race, fixed in `a8d5b6a`; the compute page then 7/7). A second full run on the same stack: 58 passed, 7 failed with 409 "name is taken until …" (deleted names are held 24 h by design; KI-TEST-1), 25 skipped | 12 min |
| Kubernetes integration | — | not run (decision 9: no kind/kubectl) | — |
| vitest | `npm test` | **276 passed** (42 files) | 5 s |
| Playwright default (CI's container) | `npx playwright test --repeat-each=3` | **162 passed**, 72 skipped (by design per browser), 0 failed | 6 min 50 s |
| Playwright prod (production build + API, axe) | `npm run test:prod -- --repeat-each=3` | **57 passed** (19 × 3) | 6 min 24 s |
| Playwright live (deploy VQC→Grover through the UI) | `QSTUDIO_LIVE_URL=http://127.0.0.1:18080 … -c playwright.live.config.ts` | 1 passed | 47 s |
| Security scan (images built here) | `scripts/security_scan.py` | 0 failing, 8 accepted, 88 with no fix released, 282 moderate/low | — |
| Production gate | `scripts/production_gate.py` | `db: ok`, `strings: ok`, `dist: ok` | — |
| Mock markers | `scripts/check_mocks.py --check` | no mock markers (6 allow-list entries with reasons) | — |
| Docs site | `npx vitepress build` | 126 pages, links and anchors OK | — |
| Migrations | §6 | pass | — |
| Clean clone | §5 | **passed** (exit 0) | 10 min 28 s |

## 4. Flake hunt

Method: `pytest-repeat` 0.9.4 and `pytest-randomly` 5.0.0 added as pinned dev dependencies (random order is now the
default for every pytest run, seed in the header); unit suite in random order with seeds 1012 and 2024 and with
`--count 3` (seed 777); every test file alone; integration in random order (seeds 31, 32; the Docker-driver files 3 more
times, seeds 41–43); storage files in 10 random orders; vitest `--sequence.shuffle` with seeds 101–103; Playwright
`--repeat-each=3` for both configs (5 for the flamebot spec). No retries were added anywhere.

| Flake | Found by | Root cause | Fix |
|---|---|---|---|
| `test_every_compile_is_checked_and_passes[qft_roundtrip-menos]` | random order (seed 1012) | `test_a_broken_compile_is_caught` left its broken compile in the in-memory compile cache | the test clears the cache (`4161695`); confirmed: fails in that order before, passes after |
| `test_compute_api::test_cli_service_volume_job_commands` | file alone | imported `qstudio_cli.compute` before `qstudio_cli.main` (a circular import the full suite's order hid) | import order in the test (`a8d5b6a`) |
| `test_storage_compat` pagination, ListObjects v1, versioning ops (skipped silently) | random order | cases read objects/buckets other cases made | each case makes what it reads; one shared versioned bucket (`6ee454f`, `a8d5b6a`); 10 orders pass |
| `e2e/flamebot.spec.ts` | Playwright in CI's container (3 of 9 runs, also with the pre-M1 sprite code) | fixed sleeps (200/400/500 ms, 8 s) against a frame-driven clock | polls each condition (`6ee454f`); 15/15 |
| Compute logs 500 during a rollback | stack doc test `compute.md:77` | Docker 409 for a replica removed between listing and reading | the driver returns no lines for it (`a8d5b6a`); page re-run: 7/7 |
| `test_functions_docker` (two different tests, once each) | full random runs while other suites and image builds ran | not found; an invocation answered with a function error/timeout under heavy load | assertion now prints the error header and body; 0 failures in 3 further random runs of the Docker-driver files on a quieter machine (75/75). KNOWN_ISSUES KI-FN-1 |
| Unit `--count 3` (one process, seed 777) | `pytest -m "not slow and not integration" --count 3` | 61 of 4,308 runs failed in 30 tests, almost all in the 1st/2nd repetition: shared session database (capacity, caches, immutable names). Not flakes of a normal run: the same tests pass in three independent full random-order runs (1012 after its fix, 2024, 777: 1436 passed) and each file alone. KNOWN_ISSUES KI-TEST-2 | — |
| vitest shuffled ×3 | — | 276/276 each time | — |

## 5. Clean-clone test

`scripts/clean_clone_test.sh` (+ `scripts/clean_clone_check.py`): `git clone` → `uv sync --locked` →
`scripts/setup_env.py` → `docker compose up -d --build --wait` → `qstudio doctor` → account → project → a workflow
built from nodes → run (MENOS, checks) → deploy that workflow → call it with a key (and without: 401) → second version →
rollback (serves v1 again) → destroy. Its own compose project and port; it removes what it made.

Run 2026-10-29 17:07 on commit `7b4d649` (cloned from the local repository; the user's Docker config untouched):
clone + `uv sync --locked` 4 s, `docker compose up -d --build --wait` 8 min 26 s (images partly cached), doctor all
green except a warning about Docker address pools (KI-TEST-3), then the user path in 93.7 s: account 0.0 s
(`QSTUDIO_AUTH=off`, the single local user), project 0.0 s, workflow 0.0 s, run 3.1 s, deploy 41.6 s, keyed call 4.6 s,
second version + rollback 42.8 s, destroy 1.6 s; total 628 s, exit 0. The same checker passed against `qs-r1` with
dev sign-in (92.1 s). Not run in CI yet (it needs Docker and ~10 minutes; candidate for M7).

Manual steps the docs needed or got wrong, found while scripting it: the quickstart and the self-host guide said the
default sign-in is `QSTUDIO_AUTH=dev`; it has been `off` since `56fd1eb` (fixed in `c02757b`). Nothing else beyond
what README and `docs/deploy/quickstart.md` say (Docker, uv, and your user in the `docker` group).

## 6. Migrations

| Check | Result |
|---|---|
| Empty SQLite | product schema 0 → 18; 93 tables; 10 platform namespaces at step 1 |
| Empty Postgres (`postgres:17.11-alpine`) | `qstudio_schema` 18; 94 tables; the same 10 namespaces |
| Previous version (`c74b312`, schema 17, no platform tables), SQLite | data made through c74b312's API (account, project, 2 workflows, folder, setting, 2 secrets, snippet, 2 succeeded runs, artifacts, 2 datasets, an instance and a deployment); current code: 17 → 18, all 45 previous tables with identical row counts, 48 new tables, spot-checked through the current API |
| Previous version, Postgres | the same without the instance: 46 previous tables unchanged, 17 → 18 |
| Copy of the user's `~/.qstudio/runs.db` (original untouched, `cmp` identical) | starts cleanly; the `platform_event_cursors … since` crash is **gone** (a copy of the pre-cleanup backup still shows it); every row count unchanged; the file is at schema **19** with a `blender_jobs` table this repository never created (KI-DB-2) |
| Rollback | SQLite: restore the copy → byte-identical, v17, c74b312 starts on it. Postgres: `pg_dump -Fc` → migrate → `pg_restore` into a new database → c74b312 starts. `pg_restore --clean` into the migrated database leaves the 48 new tables, so the guide now says to recreate the database first (`docs/deploy/operators/upgrades.md`) |
| Bug found | SQLite migration steps were not atomic (sqlite3 opens a transaction only before DML, so DDL and `PRAGMA user_version` committed one by one); fixed with an explicit `BEGIN` (`6662a53`) |
| Tests | `tests/unit/test_migrations_upgrade.py` (5, run by CI): upgrade keeps every row of a committed c74b312 snapshot (`tests/fixtures/db/c74b312.sqlite`, throwaway key), idempotent restart, rollback by restore, failed store/platform steps leave no partial schema |
| Open | the product store has no "database newer than this code" refusal (KI-DB-1, needs a decision) |

## 7. Performance against the budgets that exist

| Budget (where it is set) | Budget | Measured in M1 | Earlier | Gate |
|---|---|---|---|---|
| Q-Orbs, drawing per orb per frame (`docs/BENCHMARKS.md`, `e2e/q-orbs.spec.ts`) | < 0.5 ms | **0.032 ms**; 59.9 fps median, frame p95 19.9 ms (CI's container, 50 orbs) | 0.019 ms | yes, in CI (`orbs` job) |
| Marketplace search p95 (`test_marketplace.py`) | < 300 ms | **p95 40.9 ms**, p50 25.9 ms (2,008 listings) | p95 25.4–25.8 ms | yes (unit test) |
| Checks overhead (`bench/checks/overhead.py`) | none set (numbers only) | cold 17.1 / 4.5 / 3.3 ms, cached 1.9 / 3.9 / 1.9 ms (Grover / VQC / QAOA) | cold 10.6 / 2.8 / 2.4, cached 1.7 / 2.8 / 1.7 | **new**: `--check` in CI's backend job, fails above max(25 ms, 4 × recorded) |
| API latency (`docs/BENCHMARKS.md` Phase 1.11 M9, `scripts/reliability.py load --target api`, 30 s) | none set (numbers only) | 1 client 139.9 req/s, p50/p95/p99 5.4/12.8/26.8 ms; 16 clients 145.7 req/s, 103/332/518 ms; 64 clients 143.2 req/s, 426/869/1098 ms; 0 errors | 1 client 322.6 req/s, 2.8/4.5/12.9 ms; 16 clients 351.2 req/s, 45.6/94.5/198.7 ms | none. **About 2.3× lower throughput than M9**, measured while the user's browser used ~1.3 cores and with Monitor/OTel export on; not confirmed on an idle machine (KI-PERF-2) |
| Little Fire frame time | **none exists** (Aiden's budgets were for the retired fireball) | not measured | — | KI-PERF-1 |
| UI scroll (`bench/ui/scroll.mjs`) | none set | not re-measured in M1 (needs a seeded production stack; no budget to compare) | — | — |

## 8. Reproducible builds

| Check | Result |
|---|---|
| Python | `uv sync --locked` uses `uv.lock` (189 packages); the API image installs `--locked --no-dev --no-editable`: no pytest, mypy, pytest-* in `/opt/venv` (checked in the built image) |
| npm | `npm ci` from `frontend/package-lock.json` and `docs/package-lock.json` in CI and in the web image |
| Web image | ships only `dist` (no `/srv/dev`, no `node_modules`); dev pages are never built |
| Base images | pinned by exact tag (`python:3.12.15-slim`, `node:24.22.1-alpine`, `caddy:2.11.7-alpine`), not digest, which matches the repository's practice for Dockerfiles (digests only for the kind node image and actions) — KI-BUILD-1 |
| Fixed | `apk upgrade … \|\| true` could ship old packages silently (now fails the build) |

## 9. Truth audit

`docs/TRUTH_AUDIT.md` section H (Phases 1.8–1.12): 14 rows with file references; production gate and mock check pass;
stale rows A–G corrected (E4 done, allow-list count, CI job list, projects on the backend).

## 10. What is still open

See `KNOWN_ISSUES.md`. None blocks the code release; **KI-SEC-1** (a Groq key committed in `backend/qroq.api`) needs the
user before anything is made public.

## 11. Fixed after M1 (Phase 1.12 M2)

| Was | Fix | Test |
|---|---|---|
| KI-RW-1: with the `railway` driver (no sleep/wake) an idle instance, or one whose batteries ran out, kept running because the scheduler's sleep failed quietly every tick | The scheduler asks the driver's capabilities; where it cannot sleep, the instance is **stopped** (`driver.stop`, status `stopped`, no uptime drain; the gateway answers 503 saying why; deploying or rolling back starts it again). A failing attempt is now logged, not swallowed | `tests/unit/test_instances.py::test_a_driver_that_cannot_sleep_stops_idle_and_empty_instances` |
