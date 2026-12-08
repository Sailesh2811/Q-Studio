# Benchmarks

Measured on one laptop, on 2026-10-23:
- AMD Ryzen 7 170 (16 hardware threads), 14 GiB RAM;
- Linux 7.0, Python 3.12, Qiskit 2.5.2, Qiskit Aer 0.18.0, MENOS 1.2.0 (CPU wheel).

Every number comes from the result file named in its section. Re-run the script to check it. Nothing here is extrapolated.

## MENOS vs Aer (Phase 1.6, M2)
**Script:** `bench/menos/compare.py`, which writes `bench/menos/results.json`.

**Method:**
- Each template runs through the platform's runner (compile + simulate) with seed 7.
- Each figure is the median of 5 runs after a warm-up run.
- MENOS used all cores; Aer used its defaults.

| case | MENOS ms | engine MENOS chose | Aer (`aer_shots`) ms |
|---|---|---|---|
| grover_builtin | 9.8 | MPS | 63.4 |
| custom_oracle_grover | 13.3 | dense | 67.0 |
| nested_composites | 8.9 | MPS | 63.7 |
| qft_roundtrip | 9.0 | dense | 62.3 |
| qpe_t_gate | 10.6 | dense | 64.0 |
| two_stage_bridge | 16.8 | dense, MPS | 133.0 |
| shor_iqft_composite | 209.5 | dense | 171.0 |
| shor_nested_composites | 207.3 | dense | 171.0 |
| dynamic_feedforward | 136.7 | **Aer** (fallback: classical control) | 187.0 |
| vqe_demo (hybrid loop) | 303.3 | — | 369.7 |
| qaoa_maxcut (hybrid loop) | 402.6 | — | 490.1 |
| vqc_grover (hybrid loop + Grover) | 2,435.9 | dense | 5,999.2 |
| GHZ-50, 1,024 shots (backend only) | **3.0** | MPS | 78.0 (Aer MPS) |
| 60-qubit brickwork, depth 9, 1,024 shots (backend only) | **28.6** | MPS | 103.2 (Aer MPS) |

### How to read these numbers
- **The small templates measure compile more than simulation.** The platform compiles a MENOS stage to MENOS's gate set, but compiles an Aer stage against the `AerSimulator` target, and that transpile takes about 55 ms of Aer's ~63 ms (`docs/STATE_OF_THE_PLATFORM.md` §3). The gap there is mostly compile. It is not a claim that MENOS simulates 3-qubit Grover 6× faster.
- **Shor is slower on MENOS** (dense, 209 ms vs 171 ms).
- **The large circuits are the engine comparison.** GHZ-50 and the 60-qubit circuit time only the backend's `run` on the same compiled circuit. MENOS's planner picks MPS for both, at 26× and 3.6× faster than Aer's MPS method here.
- **Hybrid loops** (VQE, QAOA, VQC) evaluate many small circuits. Each MENOS call is a separately planned run, so per-call overhead matters. M3 batches a small circuit's Pauli terms into one simulated state (see the next section).
- **Correctness:** every template agrees with Aer within shot noise. `tests/unit/test_menos.py` requires TVD < 0.05 at 8,192 shots, and optimised energies within 0.05.

## MENOS vs Aer again, after M3–M10 (Phase 1.6, M11)
**Script:** `uv run python bench/menos/compare.py --out bench/menos/results-m11.json`.

**Method:** the same as M2, with nothing else running on the machine. The M2 table above stays as it was measured. Each case now has two figures:
- **first run:** the compile cache emptied first, so compile is included;
- **repeat:** the median of 5 runs after it. Since M7, a repeat compiles from the compile cache.

| case | MENOS first run ms | MENOS repeat ms | engine MENOS chose | Aer first run ms | Aer repeat ms |
|---|---|---|---|---|---|
| custom_oracle_grover | 1,437.9 | 10.3 | dense | 81.0 | 14.0 |
| dynamic_feedforward | 135.7 | 136.3 | automatic | 186.2 | 136.0 |
| grover_builtin | 15.7 | 7.3 | mps | 59.8 | 13.1 |
| nested_composites | 12.0 | 6.9 | mps | 63.1 | 12.0 |
| qaoa_maxcut | 202.7 | 182.3 | — | 473.1 | 436.5 |
| qft_roundtrip | 16.1 | 7.8 | dense | 69.8 | 21.2 |
| qpe_t_gate | 18.1 | 9.0 | dense | 79.7 | 15.0 |
| shor_iqft_composite | 964.1 | 194.3 | dense | 816.8 | 110.5 |
| shor_nested_composites | 213.6 | 195.9 | dense | 172.0 | 117.6 |
| two_stage_bridge | 26.5 | 13.7 | dense, mps | 131.5 | 26.7 |
| vqc_grover | 2,499.7 | 2,540.1 | dense | 6,896.9 | 6,475.2 |
| vqe_demo | 272.3 | 268.1 | — | 662.6 | 389.7 |
| GHZ-50 (1024 shots) | — | 2.8 | mps | — | 76.0 |
| brickwork-60, depth 9 (1024 shots) | — | 27.4 | mps | — | 102.0 |

### How to read these numbers
- **The compile cache is the gap between the two columns.** For the small templates, a repeat on MENOS takes 7–10 ms against 12–18 ms the first time. On Aer, 12–21 ms against 60–80 ms, because Aer's target transpile was most of its time (see M2). Shor's first run on MENOS is 964 ms against 194 ms repeated.
- **`custom_oracle_grover` is the first case, so its MENOS first run (1.4 s) includes MENOS's one-time calibration** (`docs/menos_issues.md` #7). Workers pay that at start-up (`warm()`), not on a user's run.
- **Loops** (QAOA, VQE, VQC) compile once per loop either way, so the two columns barely differ. On MENOS they are faster than in M2: QAOA 182 vs 403 ms and VQE 268 vs 303 ms, from M3's single-state Pauli evaluation. VQC is about the same (2,540 vs 2,436 ms).
- **GHZ-50 and the 60-qubit circuit** time the backend alone, as in M2: 2.8 and 27.4 ms on MENOS (MPS) against 76 and 102 ms on Aer's MPS method.
- **A first measurement of this was wrong.** It ran while tests were running on the same machine and showed QAOA on Aer at 2.5 s. It was re-run on an idle machine (above), and the file was replaced.

## Load test, before and after Phase 1.6
See [Scale](/SCALE): the Phase 1.5 load test was re-run on the Phase 1.6 platform.

## Variational loops (Phase 1.6, M3)
**Script:** `bench/loops/compare.py`, which writes `bench/loops/results.json`.

**Method:**
- The same script runs on each version of the code; the "before" rows come from git worktrees of the older commits.
- Each case runs COBYLA with seed 7 for a fixed number of iterations.
- Each figure is the median of 5 runs after a warm-up run.

| path | VQE H₂ (2 qubits, 100 iterations) | per iteration | VQC (4 qubits, 16 samples, 60 iterations) | per iteration |
|---|---|---|---|---|
| before Phase 1.6 (`8c05025`): in-stage loop, Aer statevector | 183.9 ms | 1.84 ms | 1,057.6 ms | 17.6 ms |
| M2 (`60ca5f5`): in-stage loop, one MENOS run per Pauli term | 162.1 ms | 1.62 ms | 888.3 ms | 14.8 ms |
| **M3 executor, MENOS** | **127.6 ms** | **1.28 ms** | **898.3 ms** | **15.0 ms** |
| M3 executor, Aer statevector | 187.0 ms | 1.87 ms | 1,081.9 ms | 18.0 ms |

All four reach the same optimum: H₂ E = −1.857275 Ha, the exact ground state. On VQC, MENOS and Aer differ in the 3rd decimal of the loss, as their compiled circuits differ.

### How to read these numbers
- **There was no per-iteration queue path to beat.** The phase prompt assumed every iteration went through the job queue. It didn't: loops already ran inside one worker, with the circuit compiled once per stage (`docs/STATE_OF_THE_PLATFORM.md`). So the speed-up is modest.
- **Against the pre-1.6 path:** H₂ is 1.44× faster and VQC 1.18×. VQC uses a single observable, so it gains only from the MENOS engine and is level with M2 (898 vs 888 ms, within noise).
- **Where H₂'s gain comes from:** reading all Pauli terms of the Hamiltonian from one MENOS state per iteration, instead of one planned run per term. That alone is 1.27× over M2.
- **The executor itself costs nothing measurable.** On Aer it runs at the old speed (187.0 vs 183.9 ms), while adding:
  - live iteration events;
  - checkpoints every 10 iterations;
  - pause, resume and cancel;
  - time and battery caps;
  - L-BFGS-B and Adam.
- **Compiled once:** `test_loops.py` checks that a 40-iteration loop compiles its circuit exactly once.

## Q-Orbs (Phase 1.6, M1)
**Test:** `frontend/e2e/q-orbs.spec.ts` ("50 orbs keep 60 fps…"), which writes `bench/q-orbs/results.json`.

**Setup:**
- 50 orbs at 40 px, cycling through every state except the one-shot `cached`.
- Headless Chromium (Playwright 1.58.0), device pixel ratio 2.
- 220 frames measured after a 20-frame warm-up.

| measure | result | budget |
|---|---|---|
| main-thread drawing per orb per frame | **0.019 ms** | < 0.5 ms |
| frame interval, median / p95 | 16.7 / 17.2 ms | — |
| frames per second, median | **59.9** | ≥ 60 (display-limited) |

All orbs share one `requestAnimationFrame` loop. An orb that is offscreen, in a hidden tab, paused, or in reduced-motion mode draws nothing until it changes.

## Aiden mascot (Phase 1.9 M7)

> **Retired (2026-10-26).** These numbers are for the canvas fireball, which has been replaced by Little Fire (`packages/q-flamebot`). Its spec (`e2e/q-mascot.spec.ts`) and dev page are gone; `bench/q-mascot/*.json` are kept as the record of what was measured. Little Fire's aura runs through the same flash limiter (at most 3 flashes a second; none in photosensitive-safe mode), which is unit-tested in `src/lib/__tests__/flamebot.test.ts`. It has not been benchmarked yet.
**Test:** `frontend/e2e/q-mascot.spec.ts` ("performance: hero at Overdrive", "performance: companion at Overdrive"), which load `/dev/q-mascot?bench=hero` and `?bench=companion` and write `bench/q-mascot/{hero,companion}.json`.

**Setup:**
- One mascot per page at Overdrive (tier 4, `superposing`), dark theme, fixed quality Q4 (adaptive quality off), photosensitive-safe off: every effect on (4 aura layers, crackle, speed lines, rings, floor cracks, debris, full ember pool).
- Hero 224 px, companion 40 px; device pixel ratio 2.
- Headless Chromium (Playwright 1.58.0) on an AMD Ryzen 7 170 (16 threads).
- 300 frames measured after a 60-frame warm-up. The cost is the engine's own: the 120 Hz simulation steps plus the drawing, timed with `performance.now()` around each frame.

| measure | hero | companion | budget |
|---|---|---|---|
| main-thread cost per frame, mean (4 runs) | **0.46–0.49 ms** | **0.34–0.40 ms** | hero ≤ 1.5 ms, companion ≤ 0.5 ms |
| per-frame cost, median / p95 | 0.4–0.5 / 0.6 ms | 0.3–0.4 / 0.5 ms | — |
| frame interval, median / p95 | 16.7 / 17.3 ms | 16.7 / 17.2 ms | — |
| frames per second, median | **59.9** | **59.9–60.2** | ≥ 60 (display-limited) |

### How to read these numbers
- **The medians and p95 are coarse.** Chromium rounds `performance.now()` to 0.1 ms, so per-frame values land on 0.1 ms steps; the mean over 300 frames is the reliable figure.
- **The companion is closer to its budget than the hero** (about 70 % against 31 %). Most of its cost is fixed per frame (the flame paths and sprite stamps), not its size. Adaptive quality would step it down on a slower machine: it drops a level when the 60-frame average goes over budget.
- **Calm costs less.** These are the worst case: at Calm there is no aura, crackle or debris. A mascot that is offscreen, in a hidden tab, paused or in reduced motion draws nothing (reduced motion draws one still frame per change).

### Flash safety (same spec, "flash safety…")
The page steps the engine by hand at 60 fps for 5.5 s: idle, the Overdrive entry, then a release every 200 ms for 3 s. Each frame is read back and reduced to a 16 × 16 grid of relative luminance (WCAG), composited over the page background. The test counts a flash event when cells completing a pair of opposing luminance changes (≥ 0.1, the darker side < 0.8) cover at least 5 % of the canvas, and frames within 4 of each other count as one event. Results are in `bench/q-mascot/flash-*.json`.

| mode | flashes the limiter granted / refused | flash events in the worst 1 s (5 % area) | at 2 % area | largest area changing at once | saturated red |
|---|---|---|---|---|---|
| default | 10 / 6 | **2** | 5 | 6.6 % | none |
| photosensitive-safe | 0 / 16 | **0** | 1 | 4.3 % | none |

Limits: at most 3 per second, at most 25 % of the canvas, no red. The 2 % column counts the face cross-fading between happy and neutral at the test's 5 state changes per second; the test asserts the 5 % figure. Chromium and Firefox give the same counts.

## Dataset Marketplace search (Phase 1.9 M5)
**Test:** `tests/unit/test_marketplace.py::test_search_latency_with_2000_listings` (it asserts p95 < 300 ms; run with `-s` to print the figures).

**Setup:**
- SQLite test database: the 8 curated seeds plus 2,000 synthetic listings, which the test inserts and then deletes. They are test rows only, never shipped.
- 100 requests to `GET /v1/marketplace` through FastAPI's in-process test client, cycling 6 queries: no filter, a text term, a task, "fits 8 qubits", sort by downloads, and a two-term query sorted by newest.
- AMD Ryzen 7 170, Python 3.12.

| measure (3 runs) | result | target |
|---|---|---|
| first page of results, median | **16.3–17.5 ms** | — |
| first page of results, p95 | **25.4–25.8 ms** | < 300 ms |

### How to read these numbers
- **This is server time plus the in-process client, with no network.** A browser on the same machine adds the HTTP round trip.
- **Search is a LIKE scan over a lowercase search text, ranked in Python**, not a full-text index. That is well inside the target at this size. FTS5 (SQLite) or `tsvector` (Postgres) is the next step if catalogs grow by orders of magnitude.

## Automated checks before a run (Phase 1.9 M3, measured in M9)
**Script:** `bench/checks/overhead.py` writes `bench/checks/results.json`.

**Setup:**
- Each template run three ways, 5 times each, on MENOS (seed 11), in a throwaway SQLite database, on an AMD Ryzen 7 170:
  - no checks (`checks: false`);
  - checks cold (the checks cache emptied first);
  - checks cached (the same request again).
- **Checks** is submit → start of execution, from the pipeline's own timestamps. **Total** is the run record's created → finished.
- Identical runs are served from the stage cache, so the totals isolate what the checks add: they are not run times.

| template | no checks: total | checks cold: checks / total | checks cached: checks / total |
|---|---|---|---|
| Grover Search | 0.2 ms | 10.6 / 11.5 ms | 1.7 / 3.0 ms |
| QML · VQC on Iris | 0.9 ms | 2.8 / 5.8 ms | 2.8 / 4.7 ms |
| QAOA · MaxCut | 0.5 ms | 2.4 / 3.7 ms | 1.7 / 3.7 ms |

(medians of 5)

### How to read these numbers
- **The checks add ~2–11 ms cold and ~2–3 ms cached to a run.** Grover's cold checks are the slowest of the three; this breakdown does not show which check costs most (the checks report lists each stage's time).
- **Verification of a node runs once per node hash** and is cached separately from the checks cache. A first run of an unverified spec costs more than this table shows.
- **Regression gate (Phase 1.12 M1):** CI's backend job runs `bench/checks/overhead.py --check`, which measures again
  and fails when a template's median checks time exceeds max(25 ms, 4 × the figure above). Re-measured 2026-10-29
  (busy laptop): cold 17.1 / 4.5 / 3.3 ms, cached 1.9 / 3.9 / 1.9 ms (Grover / VQC / QAOA), all within the gate.

## UI responsiveness (Phase 1.9 M9)
**Script:** `bench/ui/scroll.mjs` writes `bench/ui/results.json`.

**Setup:**
- A production build (`vite preview`) and an API whose database `seed-dev` filled with 1 project of 500 workflows and 5,000 artifacts.
- Headless Chromium (Playwright 1.58.0), 1440 × 900, device pixel ratio 1, AMD Ryzen 7 170.
- Frame intervals come from `requestAnimationFrame` while each list scrolls top to bottom by a fixed step per frame.

| measure | result |
|---|---|
| Project panel, 500 workflows: frame interval median / p95 / max | **16.7 / 17.9 / 67.8 ms**; 3 of 225 frames over 20 ms |
| Artifacts, 5,000 artifacts: frame interval median / p95 / max | **16.6 / 22.1 / 240 ms**; 2,703 of 8,926 frames over 20 ms |
| Artifacts filter: keystroke → matching list | **~255 ms** median (includes the deliberate 200 ms pause after typing; ~55 ms is the query and redraw) |
| Welcome screen first contentful paint (4 cold loads) | 268–556 ms |

### How to read these numbers
- **The Project panel scrolls at the display rate.**
- **The Artifacts list is the one that drops frames.** A CPU profile of a scroll with nothing left to load shows the main thread 63% idle and script at ~15%. The slow frames are rasterising and compositing a 357,000 px list in headless Chromium's software renderer, not JavaScript. It has not been measured on a GPU browser yet, and lighter row markup is the obvious next step if it shows there too.
- **First paint varies run to run** on a busy machine. The welcome screen loads no image and paints the system font until Chivo arrives.

## Deployment platform: load and soak (Phase 1.11 M9)
**Script:** `scripts/reliability.py` (`load`, `soak`, `summarize`); the full write-up, with the failure-injection results, is [Reliability](/deploy/RELIABILITY).

**Setup:**
- 2026-10-29, AMD Ryzen 7 170 (16 threads), 14.4 GiB RAM, Linux 7.0.0-38, Docker Engine 29.9.2.
- The whole platform from `docker compose` (API with 2 workers, PostgreSQL, Valkey, RustFS, the Monitor stores, Caddy); the clients on the same laptop; another compose stack running alongside.
- Each load row: N clients back to back for 30 s. The functions rows are after the concurrency-recount fix found by this run.

| target | clients | requests/s | p50 / p95 / p99 ms | errors |
|---|---|---|---|---|
| API (`/health` and an authenticated list, alternating) | 1 | 322.6 | 2.8 / 4.5 / 12.9 | 0 of 9,678 |
| API | 16 | 351.2 | 45.6 / 94.5 / 198.7 | 0 of 10,549 |
| API | 64 | 331.4 | 198.8 / 375.2 / 466.8 | 0 of 9,972 |
| Storage, S3 gateway (4 KiB put and get, alternating) | 1 | 108.1 | 9.9 / 12.3 / 16.9 | 0 of 3,244 |
| Storage | 16 | 188.0 | 82.0 / 125.2 / 222.7 | 0 of 5,649 |
| Storage | 32 | 180.3 | 170.5 / 292.5 / 357.6 | 0 of 5,427 |
| Functions, synchronous invoke (warm Python) | 1 | 57.8 | 16.5 / 19.2 / 34.1 | 0 of 1,735 |
| Functions | 8 | 89.7 | 78.4 / 144.0 / 218.9 | 0 of 2,697 |
| Functions | 16 | 84.5 | 163.4 / 302.6 / 453.3 | 0 of 2,553 |

| soak, 126 minutes of mixed work | result |
|---|---|
| requests (invokes, gateway calls, uploads and downloads, SQL inserts, lists, deploys, backups) | 7,718, **0 errors** |
| per-minute p95, median over the run: invoke / gateway call / upload / SQL insert | 25.4 / 15.6 / 16.3 / 41.6 ms |
| rows, objects and backups at the end vs acknowledged | 1,260 / 300 / 8, all as expected |
| containers, volumes, networks, open files (API) | back to where they started; 93 → 94 files |
| API memory | 236 → 282 MB, rising steadily (~19 MB/h) |

### How to read these numbers
- **Throughput flattens early and errors stay at zero:** more clients add queueing, which shows in p95, not in failures. The S3 gateway and the function invoker run inside the API, so its 2 worker processes are the shared limit.
- **The functions maxima (1.3–2.3 s) are cold starts** of the extra workers each step adds.
- **The API's memory growth is unexplained so far.** Two hours do not separate a leak from caches that fill slowly; a longer soak with allocation snapshots is the next step ([Reliability](/deploy/RELIABILITY#how-to-read-the-soak)).

## Multiphysics solver (Phase 2.0 M9)
**Script:** `bench/multiphysics/solver.py` (`mlups`, `steady`, `sweep`, `memory`). It writes `bench/multiphysics/m9_mlups.json`, `m9_steady.json`, `m9_sweep_point.json` and `m9_memory.json`.

**Setup:**
- 2026-11-01, AMD Ryzen 7 170 (16 hardware threads), 14.4 GiB RAM, Linux 7.0.0-38;
- Python 3.12.13, NumPy 2.5.4, solver `qstudio-physics/lbm-d2q9-d2q5/0.4.0`, regularized collision (the default);
- one process, one simulation at a time, the user's desktop (Firefox) open on the same machine.

**Method:**
- **MLUPS** (million lattice-node updates per second, every node of the grid counted, solid ones included): `step()` only on the process's main thread, a 20-step warm-up, then the median of 5 blocks of 200 steps.
  - The square scenarios are built in the script: a lid-driven box (`lbm_flow`), a side-heated box at Ra = 10⁴ (`lbm_thermal_flow`) and a walled channel with a split-concentration inlet (`lbm_species`).
  - Each row was measured in two fresh processes. **default** uses glibc's heap settings. **worker** applies `qstudio_physics.allocator.tune_allocator()`, which the sim worker applies since M9 (below).
- **Time to steady state:** the lid-driven cavity at the template's Re = 100 on n = 128 (130 × 129 nodes), one grid, the default lattice velocity, through `cases.run_level` (the residual is checked every 100 steps; tolerance 10⁻⁸). One run, worker heap settings.
- **One sweep point:** one placement of `mp-heater-placement` (n = 16, Ra = 10⁴, heaters on sites 0, 5 and 10), the median of 3 runs. Batteries = wall seconds × `rates.simulator_second` (0.01, `config/batteries.yaml`).
- **Memory:** peak resident set (`ru_maxrss`) of one run in a fresh process, with frames recorded into an in-memory field store. Worker heap settings.

| node | grid | MLUPS, default heap | MLUPS, worker heap | ms per step, worker heap |
|---|---|---|---|---|
| `lbm_flow` | 64² | 4.38 | 8.54 | 0.48 |
| `lbm_flow` | 128² | 5.45 | **14.02** | 1.17 |
| `lbm_thermal_flow` | 64² | 4.63 | 4.51 | 0.91 |
| `lbm_thermal_flow` | 128² | 5.47 | **5.86** | 2.80 |
| `lbm_species` | 64² | 5.44 | 5.53 | 0.74 |
| `lbm_species` | 128² | 8.35 | **8.60** | 1.91 |
| control: periodic 128² box (the M1 case) | 128² | 5.92 | 16.33 | 1.00 |

| measure | result |
|---|---|
| 128² lid-driven cavity, Re = 100 (U_lat = 0.05, τ = 0.692): time to steady state | **88.9 s**, 69,800 steps, converged (13.2 MLUPS over the whole run) |
| one heater-placement sweep point (n = 16, three heaters) | **18.6 s** median (18.3 / 18.6 / 19.0), 39,000 steps; **0.186 Batteries** |

| node | grid | frames | peak RSS | of which the run (above the 42–43 MiB after import) | stored frame bytes |
|---|---|---|---|---|---|
| `lbm_flow` | 128² / 256² / 512² | 100 | 110.5 / 159.2 / 195.8 MiB | 66.6 / 116.7 / 153.2 MiB | 1.4 / 4.1 / 7.7 MB |
| `lbm_thermal_flow` | 128² / 256² / 512² | 100 | 126.1 / 189.6 / 284.8 MiB | 83.8 / 147.2 / 242.0 MiB | 1.8 / 5.4 / 14.2 MB |
| `lbm_species` | 128² / 256² / 512² | 100 | 118.6 / 185.7 / 334.7 MiB | 76.0 / 143.0 / 292.3 MiB | 1.8 / 5.7 / 15.0 MB |
| `lbm_flow` | 512² | 1,000 (the most a scenario may ask for) | **475.9 MiB** | 433.4 MiB | 131.0 MB |
| `lbm_thermal_flow` | 512² | 1,000 | **677.2 MiB** | 634.4 MiB | 154.0 MB |
| `lbm_species` | 512² | 1,000 | **804.6 MiB** | 762.1 MiB | 172.9 MB |

### How to read these numbers
- **The heap settings are the largest effect measured.** The NumPy solver allocates and frees a few dozen grid-sized temporaries every step. On a process's main thread, glibc returned the freed top of the heap to the kernel and took it back on the next step, so every step paid fresh page faults: `lbm_flow` ran at 5.45 MLUPS at 128² instead of 14.02.
  - The M1 note in [the verification record](/multiphysics/VERIFICATION) ("Performance (MLUPS at 128²)") measured the periodic box at about 16 MLUPS. On the same machine the same case now gave 5.92 with the default heap. The M1 code, exported from its commit and run on the same machine, still gave 16 MLUPS, and its code path is unchanged. The difference is the process's heap history, not the solver.
  - `tune_allocator` (mmap threshold 32 MiB, trim threshold 64 MiB) brings the control back to 16.33. The sim worker applies it when it takes `sim` or `sweep` runs, because it runs them on its main thread. The in-process runner uses a thread pool and is left alone.
- **The coupled solvers gain little from it** (4.5–8.6 MLUPS either way). Their step adds the D2Q5 scalar, its boundaries and, for thermal flow, the Guo force (`forcing.guo_shape` is the largest single cost in a profile). That work is element-wise NumPy, not allocation.
- **128² flow reaches steady state in 89 s on one CPU**, which meets the plan's target of "seconds to minutes" (PLAN.md §19).
- **A sweep point is small-grid work.** At n = 16 a step takes 0.48 ms (18.6 s / 39,000 steps), so the cost is per-call overhead, not lattice updates. The M7 template's first run, 298 simulations, took 5,788 s (VERIFICATION.md, M7). This is where a compiled kernel would help most (see the Numba decision in PLAN.md, "M9 as built").
- **Memory is set by the frames.** With 100 frames, a 512² run peaks at 196–335 MiB. With 1,000 frames, the stored frames (131–173 MB) are held in memory when the run ends, and the peak reaches 476–805 MiB. The physics manifests declare 512 / 768 / 1,024 MB for flow / thermal / species: the 1,000-frame peak at 512² (the server's cell cap), rounded up to the next 256 MB.
- **The 60 fps renderer figure is not repeated here.** It was measured in M5, in Chromium and Firefox (VERIFICATION.md, "Frame rate"): the median is 58.5–60.1 fps in every scene.
