# Load and soak (Phase 2.5 M7)

> **Laptop, not staging. Not evidence for the SLOs.** These runs check that the tooling works, that nothing
> breaks or leaks under a small load, and what the single-process laptop layout does when it is saturated.
> The owner's targets are measured on staging (how: the last section).

Run on 2026-11-09, branch `rh-observe`, by the M7 work.

## Machine and settings

| | |
|---|---|
| Machine | AMD Ryzen 7 170 (`nproc` 16), 14.4 GiB RAM (about 6.7 GiB available at the start), Linux 7.0.0-42, Python 3.12.13 |
| Shared | yes: other worktrees' test runs were on the same machine; every process here ran under `nice -n 10` |
| Server | `python -m qstudio_api.start all` on 127.0.0.1:8931: **one process** with the API, every scheduler loop and the in-process run pool (2 run threads, `LocalJobs`), `WEB_CONCURRENCY` 1, `OMP_NUM_THREADS=2` |
| Not like production | no Redis (no separate workers, no Redis queues), SQLite (not PostgreSQL), the local object store, no Caddy in front, no OTLP export. Production runs API, scheduler and workers as separate services, 2 API replicas, 2 `worker-sim` replicas (`SERVICES.md`) |
| Auth | `QSTUDIO_AUTH=dev`: every simulated user signs in with its own email, so it has its own org (Free plan: 2 runs at once) |
| Batteries | on (development default), charging off |
| Rate limits | on (development defaults; all users came from one address) |
| Tool | `tests/load/driver.py` (the stdlib + httpx fallback: Locust is not installed and there is no network to install it). `tests/load/locustfile.py` has the same mix for staging |
| Mix | per action: 70 % reads (`GET /v1/projects`, `/v1/marketplace?kind=template`, `/runs?limit=20`, `/backends`, `/me`), 15 % (soak 10 %) a run start (`POST /runs` with checks, a template workflow of at most 8 qubits on its first simulator backend, `no_cache`), polled with `GET /runs/{id}` every second until it ends; think 0.5–2 s (soak 2–6 s) |
| Templates | the 57 of `templates/workflows/` that have a simulator backend and at most 8 qubits |

## Load: 20 users, 2 minutes

`driver.py --users 20 --spawn-rate 2 --duration 110 --no-cache` (122 s in all).

| | Measured |
|---|---|
| Requests | 1,731, every one answered 200 (no 5xx, no connection error, no 429) |
| Reads (457) | p50 87 ms, **p95 665 ms**, p99 1,693 ms |
| Polls `GET /runs/{id}` (1,183) | p50 222 ms, p95 1,069 ms |
| `POST /runs` (71) | p50 132 ms, p95 1,015 ms |
| Runs | 71 started: 63 succeeded, 0 failed; 8 still checking, queued or running when the load stopped |
| Run start (created → execution starts) | first run 0.04 s; later runs p50 12.7 s, **p95 44.2 s** |
| of which queue wait (queued → taken) | p50 9.2 s, **p95 39.5 s** |
| of which checks (created → queued) | p95 7.1 s |

What it shows: the laptop process has two run threads. Twenty users each with their own org (each allowed 2 runs at
once) can queue more runs than two threads execute, so runs wait in the queue (39.5 s at p95), and the
simulations share the process (and its GIL) with the API, so reads slow down too (665 ms at p95). Nothing failed
and nothing was refused: the per-org caps were never reached (one run per user at a time). On Railway the API and
the workers are separate services, so this coupling does not exist there; the queue wait does, per worker replica.

(The memory sampler of this run was pointed at the wrong process id: no RSS numbers for the load run. The soak
below sampled the right process.)

## Soak: 5 users, 9 minutes

`driver.py --profile soak --users 5 --spawn-rate 1 --duration 540 --no-cache --watch api+worker=<pid> --sample-s 15`
(545 s).

| | Measured |
|---|---|
| Requests | 827, every one 200 |
| Reads (563) | p50 4.3 ms, p95 49.1 ms, p99 112 ms |
| Runs | 63 started, 63 succeeded |
| Run start | first 0.02 s; later p50 0.04 s, p95 0.47 s; queue wait p95 0.03 s; checks p95 0.47 s |
| RSS of the server process (38 samples, every 15 s) | 605 MB at the start, 611 MB at the end, highest 627 MB; least-squares trend +8 MB/h over 9 minutes (within the noise of a 9-minute window; KI-OPS-1 measured about 19 MB/h on the API over a longer soak) |

No growth that a 9-minute window can show. A soak long enough to see a slow leak (hours) belongs on staging
(the last section).

## Backpressure

| Check | Result |
|---|---|
| 8 `POST /runs` at once from one account (Free plan: 2 at once), with checks | all answered 200 (the checks run first); 2 ran, **6 ended `blocked`**: "2 run(s) already queued or running; the Free plan allows 2 at once. Wait for one to finish." Nothing was queued past the cap |
| The same without checks | 429 `concurrency` for every start over the cap, no queued row written (`tests/unit/test_backpressure_and_degradation.py`) |
| 70 requests with a bad token from one address | 60 × 401, then 429 (failed-credential limit 60 per 300 s); counted in `qstudio.auth.failures` / `qstudio.ratelimit.hits` |
| Rate limit on run submission | 429 with `Retry-After` (`tests/unit/test_hardening.py`) |
| Many orgs at once | (2026-11-09) **no global limit**: under the load above the queue grew to a 40 s wait. **Since 2026-11-10 (owner decision 2):** a platform-wide queue cap with a fair share per org (`backpressure.py`, `config/slo.yaml`; 8 queued runs, derived from a laptop throughput measurement in SLO_RESULTS.md); full answers 429 `queue_full` with `Retry-After`; alert `queue-near-full` at 80% |

## Graceful degradation

| Dependency off or down | Result | Held by |
|---|---|---|
| Aiden off (`QSTUDIO_AIDEN=off`) | runs, previews and backends work; Aiden says it is off | `tests/unit/test_aiden_hardening.py::test_the_studio_works_with_aiden_off` |
| Aiden's model API down (breaker open) | runs and reads work | `tests/unit/test_backpressure_and_degradation.py` |
| Hardware off (`QSTUDIO_HARDWARE_ENABLED=off`) | simulator runs work; QPU submissions answer 503 `hardware_disabled` | `test_backpressure_and_degradation.py`, `tests/unit/test_hardware.py` |
| Scheduler down | the API keeps serving; `/health` reports `scheduler_down` | exercised on the laptop (`docs/operations/runbooks/scheduler-down.md`) |

## How to measure the SLOs on staging

**Since 2026-11-10 (owner decision 5)** "nominal" is defined and measured: `config/slo.yaml` holds the numbers,
`tests/load/driver.py --scenario nominal` runs it, `scripts/slo_report.py --config config/slo.yaml` judges it, and
[SLO_RESULTS.md](SLO_RESULTS.md) has the laptop result and the staging procedure (which replaces step 2 below for
the nominal-load verdict). The steps below remain for the month-long numbers (availability, metrics store).

1. Set up the external uptime check (`CLOUD_CONFIG_CHECKLIST.md` §14) and keep its records for the month.
2. With staging at its production size, run Locust from a machine outside Railway, at nominal load (the owner sets
   "nominal"; start with 20 users):

   ```bash
   QSTUDIO_LOAD_AUTH=bearer QSTUDIO_LOAD_TOKEN=<test account's access token> QSTUDIO_LOAD_RUNS=staging-runs.jsonl \
     locust -f tests/load/locustfile.py --host https://<staging domain>/api --headless -u 20 -r 2 -t 15m --csv staging
   ```

   (`QSTUDIO_LOAD_AUTH=dev` works only if staging runs `QSTUDIO_AUTH=dev`, which production refuses.) A one-hour
   soak: `QSTUDIO_LOAD_PROFILE=soak … -u 5 -r 1 -t 60m`, watching memory in Railway's service metrics.
3. Report: `python scripts/slo_report.py --load staging-runs.jsonl --uptime uptime.jsonl` for the run start and
   success numbers, and `python scripts/slo_report.py --metrics-url <metrics store URL> --window 30d --uptime
   uptime.jsonl` for reads p95, run start p95 cold and warm and the queue wait over the month. The metrics store is
   on Railway's private network and `scripts/` is not in the service images: reach it from a laptop through a
   temporary TCP proxy on the `metrics` service (removed afterwards), an owner step not yet tried. A run start p95 above 10 s, a read
   p95 at or above 300 ms, or availability under 99.5 % is a go/no-go item.

The metrics query names are not yet checked against a live VictoriaMetrics (`DEPLOY_TO_RAILWAY.md` §14).
