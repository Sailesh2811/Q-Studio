# Scale: load test results

Measured on 2026-10-22 against the docker-compose platform on one laptop.
Every number below is copied from a summary file in `bench/load/results/`
(the per-run samples are in the matching `.raw.json`, kept locally). Nothing
is extrapolated.

## Setup

| | |
|---|---|
| machine | AMD Ryzen 7 170 (16 hardware threads), 14.4 GiB RAM, Linux 7.0, Docker 29.9.2 |
| platform | `docker compose up` (this repository): Caddy → API → Redis queue → workers, Postgres 17, Redis 8, RustFS; Batteries on (dev accounts, Free plan) |
| load generator | `bench/load/load.py` on the same machine (so it competes for the same CPUs) |
| workload | Grover search, 3 qubits, `aer_shots`, 2048 shots — one compile + one simulation per run |

Each level runs N **closed-loop clients** for 45 s: a client submits a run
(`POST /runs`), follows its log over the WebSocket the canvas uses until the
final status, reads the record, and submits the next. Clients are spread over
N/2 accounts, because a Free workspace allows 2 runs at once — so 1,000
clients is 500 tenants with metering, not one user.

- **submit** — time for `POST /runs` to answer (admission, plan and battery checks, enqueue)
- **end to end** — submit until the final status arrives on the WebSocket
- **queue wait** — the run's `started − created`, from the server's record
- **exec** — `finished − started` (compile + simulate + write the result and ledger rows)

`cache` scenario: every run is the same seeded run, so after a tenant's first
run it is served from that tenant's cache.

## Results

### Default stack: 1 API process, 2 workers

| clients | completed | errors | runs/s | submit p50 / p95 ms | end to end p50 / p95 ms | queue wait p50 / p95 ms | exec p50 ms |
|---|---|---|---|---|---|---|---|
| 10 | 852 | 0 | 18.72 | 14.4 / 25.4 | 515 / 576 | 401 / 451 | 101.9 |
| 50 | 888 | 0 | 18.85 | 66.6 / 414.7 | 2,563 / 3,108 | 2,073 / 2,381 | 100.2 |
| 100 | 936 | 0 | 18.81 | 110.7 / 1,040 | 5,048 / 6,568 | 3,956 / 4,771 | 99.9 |
| 250 | 1,057 | 0 | 18.49 | 418.5 / 3,068 | 12,634 / 15,194 | 8,529 / 11,529 | 100.7 |
| 500 | 1,187 | 0 | 17.64 | 966 / 9,686 | 25,200 / 33,860 | 15,733 / 23,071 | 104.5 |
| 1,000 | 1,525 | 0 | 16.98 | 12,526 / 26,774 | 43,284 / 78,083 | 27,685 / 42,521 | 101.6 |

Two workers execute ~19 runs per second (≈100 ms each); every client beyond
that waits in the queue, and end-to-end time grows linearly with the queue.
Nothing failed up to 1,000 concurrent clients — after the file-limit fix
below (the first 1,000-client run had 3,642 errors).

### Scaled on the same machine: 4 API processes, 12 workers, one thread each

`QSTUDIO_API_WORKERS=4 QSTUDIO_WORKERS=12 docker compose up -d`; the load
generator ran in 8 processes.

| clients | completed | errors | runs/s | submit p50 / p95 ms | end to end p50 / p95 ms | queue wait p50 / p95 ms | exec p50 ms |
|---|---|---|---|---|---|---|---|
| 10 | 2,132 | 0 | 47.05 | 22.1 / 32.8 | 194 / 243 | 3.7 / 6.4 | 170.7 |
| 100 | 1,861 | 0 | 39.40 | 138.4 / 528.8 | 2,404 / 2,766 | 1,932 / 2,173 | 285.0 |
| 500 | 2,348 | 0 | 44.24 | 195.0 / 5,368 | 10,282 / 14,733 | 7,479 / 8,711 | 242.6 |
| 1,000 | 2,880 | 1 | 48.01 | 1,669 / 8,152 | 18,770 / 27,610 | 13,547 / 17,121 | 231.4 |

The one error at 1,000 clients was a `502` on submit (Caddy could not reach
the API for that request). Throughput levels off at **40–50 runs/s** — the
machine's CPUs are shared by 12 workers, 4 API processes, Postgres and the
8 load-generator processes, and a run's execution time rises from 171 ms
(10 clients) to 230–285 ms under that contention.

### Cache hits

| clients | completed | of which cache hits | errors | runs/s | end to end p50 / p95 ms |
|---|---|---|---|---|---|
| 100 | 10,048 | 9,948 | 0 | 221.24 | 261 / 394 |
| 1,000 | 6,849 | 5,897 | 0 | 142.14 | 4,078 / 18,703 |

The cache is per workspace: each of the 50 (resp. 500) tenants computed its
first run, every later identical run was answered without a worker and
drained 0 batteries. At 100 clients that is **4.7×** the uncached throughput
on the same stack; at 1,000 clients the API (admission, metering, the
WebSockets) becomes the limit.

## Phase 1.6: the same test, before and after (M11)
The default stack (1 API process, 2 workers) and the same workload, re-run on the Phase 1.6 platform with the generator in 8 processes. Files:
- before: `1792666349-runs-api1_workers2.json` and `1792666752-runs-api1_workers2_nofile65536.json`;
- after: `1792735644-runs-phase_1.6_(M11)_api1_workers2_redis-pool.json`.

| clients | | completed | errors | runs/s | submit p50 / p95 ms | end to end p50 / p95 ms | exec p50 ms |
|---|---|---|---|---|---|---|---|
| 10 | before | 852 | 0 | 18.72 | 14.4 / 25.4 | 515 / 576 | 101.9 |
| 10 | after | 707 | 0 | 15.49 | 15.2 / 21.1 | 595 / 682 | 116.9 |
| 100 | before | 936 | 0 | 18.81 | 110.7 / 1,040 | 5,048 / 6,568 | 99.9 |
| 100 | after | 818 | 0 | 15.98 | 17.3 / 1,186 | 6,096 / 6,288 | 118.1 |
| 1,000 | before | 1,525 | 0 | 16.98 | 12,526 / 26,774 | 43,284 / 78,083 | 101.6 |
| 1,000 | after | 1,636 | 0 | 15.14 | 7,207 / 12,478 | 55,101 / 62,833 | 121.9 |

**What it found:**
- **The first after-run failed at 1,000 clients: 5,155 errors** (`1792735128-runs-phase_1.6_(M11)_api1_workers2.json`). The API's Redis client ran out of connections ("Too many connections": redis-py's default pool raises at 100), and each failure dropped a run's live log. Every open run log holds a connection while its read waits, and 8 generator processes keep far more of them open at once than the 1-process run of Phase 1.5 did.
- **The fix:** blocking connection pools, so a caller waits for a free connection instead of failing. The event-loop client is sized for many sockets: 1,024 by default, `QSTUDIO_REDIS_MAX_CONNECTIONS`. The re-run had no errors.
- **Each run now costs ~17 ms more** (exec p50 117–122 ms against 100–102 ms), so throughput on the 2-worker stack is ~11–17% lower (15–16 against 17–19 runs/s). Phase 1.6 added per-run work:
  - the compile check (M4), measured at ~3 ms for this circuit;
  - two compile-cache writes to object storage (M7: every run here has a fresh seed, so none is a cache hit);
  - more phase events for the orbs (M1);
  - the drain record's feature.

  Only the check was timed on its own. Skipping cache writes for seeds that never repeat, or writing them off the run's path, is a possible next step, not done.
- **Waits at 1,000 clients:** the p50 is longer (55 s against 43 s) because more runs completed and queued behind two workers. The p95 is shorter (63 s against 78 s), and submit is faster (7.2 s against 12.5 s p50).

## What the load test found, and what changed

| finding | evidence | fix |
|---|---|---|
| Concurrent first sign-ins each generated a dev signing key; the last one won, so earlier tokens failed ("Signature verification failed") | first smoke run: 240 of 326 requests rejected | first writer wins (`meta_setdefault`), regression test with 8 concurrent first logins |
| `POST /runs` re-scanned installed-package metadata (entry points, versions) several times per request | 10 clients: submit p50 **1,082 ms**; profile: ~70 % in `importlib.metadata` | cached per process (they cannot change while it runs): submit p50 **13 ms**, throughput 7.4 → 17.9 runs/s |
| At 1,000 clients the API ran out of file descriptors (`Too many open files`; one per connection and WebSocket, Docker's default limit 1024) | 3,642 errors (502s, 500s, refused WebSockets) | `nofile` 65,536 for API, workers and Caddy; Postgres `max_connections` 400: **0 errors** at 1,000 |
| 12 workers barely beat 2 (33 runs/s, exec 100 → 340 ms): Aer's OpenMP and the transpiler each start a thread per core in every worker | `api=4 workers=12` run | one thread per worker (`OMP_NUM_THREADS`, `RAYON_NUM_THREADS`, `QISKIT_PARALLEL`): **47–50 runs/s**, queue wait ~4 ms at 10 clients |
| The single-process load generator saturated a core near 500 clients and became the bottleneck | `top`: client at 100 % CPU, API containers ~30 % | the generator runs in several processes (`--procs`) |
| The WebSocket relay held a thread per open socket while waiting on Redis | code review during the test | reads use the asyncio Redis client; no measurable change here (the client was the limit at the time), kept because it removes a per-socket thread |
| Transpiler passes were logged at INFO in JSON mode (hundreds of lines per run) | worker logs | `qiskit`, `httpx` loggers at WARNING |

## Did it reach 1,000 concurrent runs?

**Yes, without errors on the default stack and with 1 error in 2,881 on the
scaled one — but not quickly.** 1,000 clients were connected and served;
the machine completes about 17 (2 workers) to 48 (12 workers) uncached runs
per second of this circuit, so with 1,000 runs outstanding each waits in the
queue for 14–28 s (median). The target in the plan was concurrency, and the
honest throughput figure is the one above. More throughput needs more CPU:
the workers scale out (they share nothing but Redis and Postgres), on more
machines.

## Run it yourself

```bash
docker compose up -d --build                         # or QSTUDIO_API_WORKERS=4 QSTUDIO_WORKERS=12 ...
uv run python bench/load/load.py --levels 10,100,1000 --seconds 45 --procs 8 --label "my machine"
uv run python bench/load/load.py --levels 100 --scenario cache --procs 8
```

Results land in `bench/load/results/`.
