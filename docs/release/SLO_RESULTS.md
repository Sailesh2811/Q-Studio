# SLO results: the queue cap and the nominal load test

> **Laptop, not staging. Not evidence for the SLOs.** Every number on this page was measured on one shared laptop
> (below). It shows that the tests run, what they measure and how the verdict is reached; the owner's targets are
> judged on staging, with the procedure at the end. Phase 2.5, owner decisions 2 and 5, 2026-11-10, branch `rh-ops2`.

The numbers the tests use are in `config/slo.yaml`: the targets, the queue cap and its
measurement, the nominal load, the burst, and what `--quick` shortens.

## Machine

| | |
|---|---|
| Machine | AMD Ryzen 7 170 (16 hardware threads), 14 GiB RAM (about 5 GiB available), Linux 7.0.0-42, Python 3.12.13 |
| Shared | yes: another agent's work (frontend) ran on the same machine; every process here ran under `nice -n 10`, `OMP_NUM_THREADS=2` |
| Server | `python -m qstudio_api.start all` on 127.0.0.1 (ports 8950, 8951): **one process** with the API, every scheduler loop and the in-process run pool (**2 run threads**, `LocalJobs`), `WEB_CONCURRENCY` 1, `QSTUDIO_AUTH=dev` |
| Not like production | no Redis (no separate `worker-sim` replicas), SQLite (not PostgreSQL), local objects, no Caddy, no OTLP export, the load generator on the same machine |
| Data | throwaway databases under `~/.qstudio-rh/tmp/ops2/` only |

## Queue cap (owner decision 2)

**Rule** (`backend/qstudio_api/qstudio_api/backpressure.py`): the platform holds at most `cap` queued runs; one org
at most `max(per_org_floor, floor(share × (cap − queued by the other orgs)))`, with `per_org_floor` 2 and `share`
0.5. Full: 429 `queue_full` with `Retry-After: 10`. Alert `queue-near-full` at 80% of the cap.

**Derivation.** cap = measured worker throughput × the accepted p95 queue wait. The wait accepted is the run-start
target, **10 s** (`targets.run_start_p95_s`): by Little's law the newest of `cap` waiting runs starts after about
`cap / throughput`, so a cap of throughput × 10 s keeps a full queue's newest run within the target (the checks and
the run itself come on top; the cap bounds the queue's share).

**Measurement** (laptop, 2026-11-10): `tests/load/driver.py --scenario throughput --users 8 --spawn-rate 4
--duration 180 --no-cache` against a fresh throwaway database, with `QSTUDIO_QUEUE_CAP=off` (so the queue never
refuses) and `QSTUDIO_RATE_LIMITS=off` (so the run-submission limit does not shape it), Batteries off. Eight users
start simulator runs back to back (the template workflows of at most 8 qubits with a simulator backend, the load
mix's set), so the two run threads never idle; `scripts/slo_report.py --load thr.jsonl --throughput`.

| | Measured |
|---|---|
| Runs | 148 started, **140 succeeded** in the window, 0 failed; 8 still queued or running when the load stopped |
| Window (first to last finish) | 179.4 s |
| **Worker throughput** | **46.5 runs/minute** (2 run threads in one process) |
| Run time (started → finished) | median 0.37 s, longest 23.1 s |
| Queue wait under saturation (no cap) | median 3.3 s, p95 17.4 s |
| **Cap** | 46.5 / 60 × 10 = 7.75 → **8** (`config/slo.yaml` `queue.cap`) |

With 8: an org alone may hold 4 queued runs, two orgs flooding 2 or 3 each (the floor), and a ninth queued run on
the platform answers 429. **This is a laptop number.** Staging's `worker-sim` replicas take one run each, so its
throughput differs (likely lower per replica, higher with more replicas): re-derive the cap on staging (procedure
below) before launch, and again whenever the worker count changes (`docs/operations/runbooks/queue-full.md`).

## Nominal load (owner decision 5)

**Result on the laptop: FAIL** (reads p95 at nominal 1,060 ms against < 300 ms; burst p95 1,689 ms against
< 1,000 ms). No error, no refusal, and runs started within the target. Laptop, full durations (no `--quick`),
2026-11-10.

Commands:

```bash
QSTUDIO_DB=$T/nom/load.db python scripts/seed_load_dataset.py --db $T/nom/load.db      # 1.1 s
# server: QSTUDIO_DB=$T/nom/load.db PORT=8951 QSTUDIO_AUTH=dev QSTUDIO_BATTERIES=on QSTUDIO_SEED_CATALOG=off \
#         nice -n 10 python -m qstudio_api.start all     (queue cap on: 8; rate limits on: development defaults)
python tests/load/driver.py --base http://127.0.0.1:8951 --scenario nominal --spawn-rate 5 --watch api=<pid> --out nominal.jsonl
python scripts/slo_report.py --load nominal.jsonl --config config/slo.yaml --label "laptop, not staging"   # exit 1
```

| | |
|---|---|
| Data | 100 accounts (`load-seed-000..099@example.com`, each with its org and 2 projects), 10,000 runs, 50,000 artifact records: valid rows the API lists (`scripts/seed_load_dataset.py`; 52 MB SQLite) |
| Load | 25 users = the first 25 seeded accounts (dev sign-in); the read mix `READ_MIX` (`GET /runs` 25, `/runs/{id}` 20, `/v1/artifacts?run_id` 15, `/v1/projects` 15, `/me` 10, `/v1/marketplace` 10, `/backends` 5), paced open-loop to 10 req/s in all; a keeper account holding 2 simulator runs queued or running throughout (no cache); 600 s, then the burst at 3 × for 60 s |
| Excluded | the first request of the test (the cold one; the readiness probes that waited for the server came before it); no download is in the mix |

| Criterion | Target | Measured | Verdict |
|---|---|---|---|
| Nominal: reads p95 | < 300 ms | 1,059.7 ms | **FAIL** |
| Nominal: errors (5xx, 429, connection) | 0% | 0.00% (8,219 requests, all 200) | PASS |
| Nominal: run start p95 | ≤ 10 s | 1.13 s (queue wait p95 0.15 s; 552 runs succeeded) | PASS |
| Burst 3×: reads p95 | < 1,000 ms | 1,689.0 ms | **FAIL** |
| Burst 3×: errors | 0 | 0 (1,737 requests) | PASS |

| Phase | Reads | Reads/s achieved | p50 | p95 | p99 |
|---|---|---|---|---|---|
| nominal (600 s) | 6,043 | 10.0 | 112 ms | 1,060 ms | 2,396 ms |
| burst (60 s) | 1,533 | **25.4** (of 30 offered: each user waits for its answer) | 159 ms | 1,689 ms | 2,687 ms |

p95 per route at nominal: `/backends` 80 ms, `/v1/marketplace` 681, `/v1/projects` 758, `/v1/artifacts?run_id` 887,
`/me` 994, `/runs/{id}` 1,213, `/runs` 1,387 ms. Even `/me` (no data) is slow at p95: the medians are 80–180 ms, the
tail comes from the one process sharing its GIL between the API, the scheduler loops and the two simulator threads
(the keeper's runs), on a shared, niced laptop with the load generator on the same machine. Memory of the server
process: 272 MB at start, 631 MB at the end (46 samples).

**What it means.** On this layout the read target is missed by about 3.5×. It is not evidence about staging, where
the API runs without the run threads and the scheduler (separate services) and on PostgreSQL, but it is the first
warning that the read target is not met with room to spare: the staging run below decides. If staging also fails,
first suspects: `GET /runs` (`store.list` over the org's runs, JSON columns decoded per row) and the auth lookup on
every request (`/me` itself is slow at p95).

An earlier full run the same evening used closed-loop pacing (a user waited its interval after the answer, so the
offered rate fell to 9.2 req/s nominal and 20.7 req/s in the burst): reads p95 915 ms nominal, 1,299 ms burst, also
FAIL. The driver was changed to open-loop pacing and the run repeated; the table above is the repeat.

## Staging procedure (the measured result)

On the staging project (DEPLOY_TO_RAILWAY.md §15), at the planned production service sizes, one `api` replica
(`numReplicas` 1 outside production), the load generator on a machine **outside** Railway:

1. **Accounts.** In staging's Supabase create 25 test users (auto-confirmed); have each sign in to Studio once (its
   user and org are created); collect their access tokens into `QSTUDIO_LOAD_TOKENS` (comma list; they expire after
   an hour: collect them just before step 4).
2. **Data.** Seed the staging database to nominal size, the test accounts' orgs first (schema migrated; never
   production's database):

   ```bash
   uv run python scripts/seed_load_dataset.py --database-url "$STAGING_DATABASE_URL" --existing-orgs 25 --i-know-this-is-not-production
   ```

   (the PostgreSQL path of the script has not been run yet: no PostgreSQL in this repository's tests).
3. **Throughput and the cap.** With `QSTUDIO_QUEUE_CAP=off` and the run-submission rate limit raised on `api`
   for the measurement only:

   ```bash
   python tests/load/driver.py --base https://<staging>/api --auth-bearer --scenario throughput --users 8 --duration 300 --no-cache --out thr.jsonl
   python scripts/slo_report.py --load thr.jsonl --throughput --label "staging, N worker-sim replicas"
   ```

   Put the printed `queue_cap` and throughput into `config/slo.yaml` (`queue.cap`, `queue.measured`), restore the
   variables, redeploy.
4. **Nominal load** (full durations, never `--quick`):

   ```bash
   python tests/load/driver.py --base https://<staging>/api --auth-bearer --scenario nominal --out nominal.jsonl
   python scripts/slo_report.py --load nominal.jsonl --config config/slo.yaml --label "staging, <date>, <commit>"
   ```

   The report prints PASS or FAIL per criterion and exits 1 on FAIL. Watch the `api` service's CPU and memory in
   Railway while it runs.
5. Record the report here, under a "Staging" heading, with the commit, the date and the service sizes. **A FAIL is a
   go/no-go item.**
