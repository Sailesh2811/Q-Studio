# Targets and status

> **Status: historical record.** This page records the targets of Phase 1 to 1.6 and how each was met. It is not
> the current status. For what is in the release candidate of Phase 2.5 (Shipped, Beta, Not in this release), read
> [Feature disposition](/release/FEATURE_DISPOSITION) and the [release notes draft](/release/RELEASE_NOTES_rc1_DRAFT).
> Some rows below are out of date: Amazon Braket is not in this release, and IBM hardware is off by default in
> production.

What this phase set out to build, and where each target stands. "Verified by" names the test or check that proves it.

## The five things a user must be able to do

| # | target | status | verified by |
|---|---|---|---|
| 1 | Connect quantum nodes directly to quantum nodes with real data/qubit connections | ✅ done | typed ports; `tests/unit/test_build.py`, `frontend/src/lib/__tests__/ports.test.ts` |
| 2 | Bridge large algorithms (VQC → Grover; QFT inside Shor) | ✅ done | acceptance tests 1 and 2 |
| 3 | Attach circuit blocks to an algorithm's slots (custom oracle, diffuser, ansatz…) | ✅ done | acceptance test 3; slot ports on Grover, VQC, VQE, QPE, Shor |
| 4 | Edit a Circuit Block in a gate-level composer; the circuit becomes its behaviour | ✅ done | acceptance test 3; composer unit tests; browser-driven checks |
| 5 | Run the workflow through the Build Factory on a simulator or QPU | ✅ done (QPU: see below) | end-to-end tests on Aer, PennyLane, and IBM's fake device |

## The pipeline

| stage | target | status |
|---|---|---|
| Graph → DAG | expand composites, resolve slots, reject cycles, topological order, mark boundaries | ✅ |
| DAG → JSON IR | versioned `qstudio-ir/v0.2`, deterministic, content hash | ✅ ([IR](/reference/ir)) |
| Validate / route | qubit fit, support, availability; choose a backend per stage | ✅ |
| Transpiler → raw code | Qiskit primary; PennyLane adapter; inspectable QASM 3 + Python | ✅ (Cirq adapter — *optional in the spec* — **not built**) |
| Router → backends | Aer (statevector, shots, noise), PennyLane (default, lightning), IBM Runtime, Braket | ✅ IBM on fake devices only; **Braket is a stub** |
| Results back along classical edges | per-stage logs, raw code, timings in the UI | ✅ |

## Node model

| target | status |
|---|---|
| Port types `QReg[n]`, `Params[k]`, `Bitstrings`/`Counts`, `Expectation`, `Oracle`/`Unitary` | ✅ (plus `Values` and `Any`) |
| Coherent edges compose into one circuit; classical edges are explicit boundaries | ✅ |
| Algorithms: VQC, VQE, QAOA, Grover, Shor, QFT/IQFT, QPE, Amplitude Estimation, Bernstein–Vazirani, Deutsch–Jozsa | ✅ — Shor is **N = 15 only** |
| CircuitBlock, Composite (any depth), Measure, StatePrep | ✅ |
| Loop node keeping the graph acyclic | ✅ (Variational Loop and the training stages inside VQE/QAOA/VQC) |
| Manifest + Python class per node; new algorithms need no compiler change | ✅ ([extending](/architecture/extending)) |

## Composer

| target | status |
|---|---|
| Gate palette (H X Y Z S T RX RY RZ U CX CZ SWAP CCX, controlled-custom, barrier, measure, θ symbols) | ✅ |
| Qubit count bound to the block's `QReg[n]` | ✅ |
| Two-way sync with OpenQASM 3 | ✅ |
| Live depth, gate counts and probability preview (≤ 12 qubits) | ✅ |
| Import from OpenQASM 3 / Qiskit / PennyLane code | ✅ (Python read, not executed) |

## Build Factory modularity

| target | status |
|---|---|
| Own package behind a stable interface; implementation chosen by config | ✅ |
| Pure-Python reference implementation | ✅ |
| Benchmarks on 10 / 100 / 1k / 10k nodes and deep nesting | ✅ ([benchmarks](/build_factory_benchmarks)) |
| Native build, kept only if ≥ 2× faster | ✅ built; **measured ≈ 1.2×, so it is opt-in, not the default** |
| Both implementations pass the same golden-IR conformance suite | ✅ |
| Transpiler and backends in separate packages | ✅ |

## Acceptance tests

| # | test | result | where |
|---|---|---|---|
| 1 | VQC trains; Grover amplifies its positives above chance | ✅ | `tests/acceptance/test_m2_acceptance.py` |
| 2 | Shor factors 15 with an IQFT composite in its slot | ✅ | same file |
| 3 | Oracle built in the composer finds the marked item | ✅ | `tests/acceptance/test_m3_acceptance.py` |
| 4 | Composite inside composite inside an algorithm compiles correctly | ✅ | `test_m2_acceptance.py` |
| 5 | `Counts → QReg` and cycles are rejected with clear messages | ✅ | `tests/unit/test_build.py` |
| 6 | Same graph → identical IR hash (also order- and position-independent, and across processes) | ✅ | `tests/unit/test_determinism.py` |
| 7 | Tests 1–3 match statistically on Aer and PennyLane (TVD < 0.05) | ✅ | `tests/acceptance/test_m4_parity.py` |
| 8 | Switching `build_factory` between python and native changes no outputs | ✅ when the native extra is installed (reported *skipped* otherwise) | `tests/conformance/test_swap.py` |

Run everything: [Develop and test](/project/development). Current totals: about 165 backend tests and 55 frontend tests, plus browser-driven checks of the UI.

## Milestones

| milestone | scope |
|---|---|
| M1 | node model, IR schema, Python Build Factory, Qiskit end to end, typed canvas, live run/results, per-block code panes |
| M2 | variational loops, VQC→Grover, the algorithm library, dynamic circuits, composite UI |
| M3 | micro composer, OpenQASM 3 sync, code import |
| M4 | PennyLane adapter and backends, IBM Runtime, Braket stub, SDK parity |
| M5 | benchmarks, native build, swap test |

Out of scope for this phase (by design): classical solvers, multiphysics, a package registry, AI nodes.

## Phase 1.5

Plan: [PLAN_1_5](/PLAN_1_5) · audit: [TRUTH_AUDIT](/TRUTH_AUDIT) · personas: [CUSTOMERS](/CUSTOMERS).

| milestone | scope | status |
|---|---|---|
| — | Save / Open / autosave of workflows | ✅ done |
| M1 | truth cleanup (nothing fake in the UI), projects in this browser, mock-marker check, CI | ✅ done |
| M2 | three node types, four edge kinds with modifiers and qubit maps, IR v0.2 + migration, live checks with fixes, resource estimates | ✅ done — `tests/unit/test_semantics.py` (one test per rule, plus QPE physics checks of every modifier) |
| M3 | persistent run history, re-run exactly, diff, pre-run preview, backend compare (incl. calibration-snapshot noise), step debugger | ✅ done — `tests/unit/test_runs.py` (preview = executed metrics on 5 backends; seeded re-run reproduces results) |
| M4 | accounts and orgs (off / dev / OIDC), tenancy on every stored row, library with versions and visibility, read-only share + fork, CI-run templates (incl. H₂ VQE, Bernstein–Vazirani), export to Qiskit / PennyLane / QASM 3 / notebook, command palette | ✅ done — `test_accounts.py` (share + fork across two accounts), `tests/acceptance/test_templates.py` (12 templates × Aer, PennyLane), `test_export.py` (exports executed) |
| M5 | docker-compose platform (API, workers, Postgres, Redis, S3, Caddy, optional OTel collector), Redis queue + streamed run log, content-addressed result cache shown in the UI, results > 1 MiB in S3, per-org encrypted secrets injected per run, cancel, code sandbox, OpenTelemetry + JSON logs | ✅ done — `test_scale.py` (cache hit, `X-Cache`, secrets write-only and per org, cancel, offload), `test_sandbox.py` (no network, read-only, uid, time and memory limits), `tests/integration` (Postgres, Redis, S3), compose end-to-end through Caddy |
| M6 | Batteries: append-only ledger, levels derived from it, monthly recharge with rollover cap and storage charge, per-stage drains (simulator time; vendor-priced QPU), cache hits drain 0, plans and perks enforced by the API, cosmetics, boosts, gifts, budgets, alerts, QPU confirmation, admin-assigned plans; top-bar battery, usage page, perk showcase, live drain | ✅ done — `test_batteries.py` (criterion 7: ledger, recharge/rollover/storage, live drain = ledger = record, cache 0, every perk, caps, budgets, alerts, gifts, boosts, exact QPU confirmation), Postgres ledger in `tests/integration`, browser-driven checks |
| M7 | deployed instances: `DeploymentDriver` (local-docker built, kubernetes stub), per-version images, `*.localhost` and `/i/<id>/` through an API gateway (keys, rate limits, wake on request, load balancing), generated instance API with OpenAPI docs, sync run, jobs with SSE, cancel, HMAC webhooks, metering per call, rollback, diff, environments and promote, encrypted variables, sleep when idle, replica cap, uptime drain, logs and metrics from Docker, opt-in public tunnel, `qstudio` CLI, Deployments board and instance pages | ✅ done — `test_instances.py` (criteria 12–15 against the real control plane, gateway and runtime), `tests/integration/test_deploy.py` (criteria 11–15 with real containers: URL, docs, key, SSE, cancel, webhook to the host, limits and memory vs `docker stats`, sleep/wake, rollback, promote, installed CLI), browser-driven checks |
| M8 | load test (`bench/load/`, [SCALE](/SCALE)): 1,000 concurrent clients over 500 metered tenants, measured on this laptop, six bottlenecks found and fixed; interactive docs (API playground with live runs, circuit lab, node and port explorer, cost calculator, live widgets in tutorials), hostable with `npm run dev` / `dev:host` / `serve` and served by the platform at `/docs/`; generated CLI reference | ✅ done — `docs/SCALE.md` quotes `bench/load/results/*.json`; docs build in CI; browser-driven checks of the interactive pages |

## Phase 1.6

State of the platform: [STATE_OF_THE_PLATFORM](/STATE_OF_THE_PLATFORM) · plan: [PLAN_1_6](/PLAN_1_6) · [benchmarks](/BENCHMARKS) · [MENOS issues found](/menos_issues).

| milestone | scope | status |
|---|---|---|
| M0 | analysis by running it (inventory of 107 API checks, every CLI command, five persona walkthroughs in a browser, measurements), ranked fix list, plan | ✅ done — `bench/state/` scripts and results |
| M1 | fix-before items (Compare refusal, click opens parameters, Try it follows jobs, queue/phase events, library default visibility, new team or class, sandbox through the Docker SDK, public URL locked until a human security sign-off, non-modal download notice), AI leftovers removed with an empty plugin slot, one product name, Q-Orbs (`packages/q-orbs`: 14 states × 3 tuned sizes, morphs, themes, reduced motion, accessible labels) on the run panel, canvas nodes, deployments and compare | ✅ done — `test_instances.py` (tunnel lock), `test_runs.py` (event sequence), `test_batteries.py` (compare limit), `test_sandbox.py`, `test_mock_markers.py` (AI and `thinking-orbs` guards), `orb-state.test.ts` (every event and status maps once; no orb without a live job), `q-orbs-engine.test.ts` (morph, determinism, real-step progress, DPR cap), `e2e/q-orbs.spec.ts` (visual snapshots in Chromium, Firefox and WebKit, 50-orb frame budget) |
| M2 | MENOS 1.2.0 as the default simulator (Qiskit re-pinned to 2.5.2): native API with time and memory budgets, the plan from `explain()` shown per stage, infeasible jobs with reasons and advice, visible Aer fallback for dynamic circuits and noise, per-size budgets for instances, warm workers, optional CUDA worker image (built and verified to link CUDA; running it on the GPU needs the NVIDIA container toolkit, not installed on this laptop) | ✅ done — `test_menos.py` (every template agrees with Aer, plan parsing, fallback, infeasible advice), `bench/menos/compare.py` |
| M3 | variational loops in one worker: optimizer framework (COBYLA, L-BFGS-B, SPSA, Adam; finite-difference or parameter-shift gradients), stopping by iterations, tolerance, time cap and battery cap; live iteration events and loop chart; pause, resume and cancel with checkpoints (exact resume for SPSA and Adam); a separate `loop` worker pool; IBM loops in one runtime session, transpiled once per basis; MENOS reads every Pauli term from one state | ✅ done — `test_loops.py` (one compile per loop, exact pause/resume, cancel and resume, caps, every optimizer reaches the H₂ ground state, IBM session on a fake device), `bench/loops/compare.py` ([benchmarks](/BENCHMARKS)) |
| M4 | Verify (exact unitary equivalence against a truth table, reference circuit or matrix, ≤ 12 qubits) with badges per block version and promotion gated on a pass; a check of every compile (exact ≤ 10 qubits, random states following the device layout up to 20); chi-squared/TVD tests; assertion nodes (classical, uniform, probability, expectation) checked on the exact state; verification of every template in CI | ✅ done — `test_verify.py` (a deliberately wrong oracle fails, a broken compile is caught), `tests/acceptance/test_template_verification.py` |
| M5 | the `qstudio` Python library (one class per node, generated from manifests), `.qgraph.yaml` (stable, grouped, layout apart), `qstudio validate / build / run / verify / sync`, server-side workflow documents with versions and conflicts, two-way sync between a file and the open canvas, a GitHub workflow template | ✅ done — `test_code_first.py` (canvas → file → canvas for every template, deterministic IR, a one-line diff for a move, CLI on local files, sync push/pull/conflict) |
| M6 | the classical contract and IR v0.3: contract on classical nodes, a boundary on every stage-to-stage binding (JSON, `.npy`, Arrow; size-limited), graph v0.3 with `compile` options, migrations of graphs and stored IR, the reference `bitstring_to_int` node | ✅ done — `test_classical.py` (end to end, contract violations fail the run, a real v0.2 IR upgrades and re-runs); [Classical contract](/CLASSICAL_CONTRACT) |
| M7 | swappable compiler: Qiskit preset levels 0–3 and pytket (TKET passes) behind one interface, every transpile in the platform through it; a compile cache (in memory and QPY in object storage) keyed by circuit, compiler, options, target and versions, which also skips the repeated check; graph and node `compile` sections carried into the IR stage; the Compilers view (depth, gates, 2-qubit gates, ~fidelity from the target's error rates, compile time, check) where a choice is saved per workflow or per stage; the compile check now also checks the measurement map | ✅ done — `test_compilers.py` (every compiler × level on every template graph checked, cache and object store, choices in IR and runs, clear refusals), browser check of the view and a run using the choice |
| M8 | parameter sweeps: `sweep` on `POST /runs` and an instance's `POST /v1/jobs` (grid, range, zipped lists, seeded sampling); compiled and checked once, bound per point, one Sampler job per sweep on IBM; per-point cache per org (an overlapping sweep computes only new points); pause/resume between chunks with checkpointed points; cost up front from a point measured now; `sweep_point` progress and the sweeping orb; a sweep worker pool; line, heatmap and table in Results; CSV and Parquet export; instance sweep jobs kept by the platform through sleep and restarts; `g.run(sweep=…)` and `qstudio run --sweep` | ✅ done — `test_sweeps.py` (one compile, theory at every point, a point equals a single run, overlap, pause/resume, one hardware job, estimate, exports, caches), `test_instances.py` (a sweep job outlives a restart, interrupted jobs, resubmission computes nothing), browser check; [Sweeps](/guide/sweeps) |
| M9 | security gate: `docs/THREAT_MODEL.md` (assets, boundaries, attackers, every threat with the test that holds it, open items for the reviewer); auth on every route (a reviewed public list; every protected route refused with no, garbage, forged and expired tokens; sockets close); tenant isolation over every route with a resource id; instance key scoping and gateway bypass; a canary secret grepped from responses, stored runs and logs; sandbox escape attempts (kernel-enforced CPU, pids, memory, capabilities; fork bomb; CPU exhaustion); `scripts/security_scan.py` (pip-audit, npm audit, trivy by digest) in CI; the public URL stays locked until a person signs `docs/SECURITY_SIGNOFF.md` | ✅ done — `test_security.py`, `test_sandbox.py`, `test_instances.py`; scan: 0 failing; 8 accepted with reasons and review dates (frontend build tooling, the docs dev server, Caddy's Go until a fixed release); 88 base-image packages with no fix released, reported. **Sign-off: waiting for a human reviewer** |
| M10 | compression and data loading: approximate compiles (MPS resynthesis to a target fidelity, Qiskit approximate synthesis) with the fidelity measured on MENOS and the target mapping checked exactly; the Compilers view shows gates saved next to the measured fidelity; the Data Loader node (angle, exact amplitude, MPS layers with a depth ↔ fidelity slider and a MENOS-measured preview); `bench/competitive/` (kicked Ising 20–60 qubits, QAOA MaxCut 12 and 20 nodes, data loading 8–12 qubits); `docs/COMPETITIVE_SCORECARD.md` (internal, not published; the competitor column from public papers only; hardware error mitigation "not yet") | ✅ done — `test_compression.py` (MPS layers vs Qiskit, loader kinds, preview, approximate compiles on MENOS and a device, refusal below target, compare), browser check; results in `bench/competitive/results/` |
| M11 | benchmarks and load: MENOS vs Aer re-run with first-run and repeat times (compile cache), GHZ-50 and the 60-qubit circuit; the Phase 1.5 load test re-run before/after (it found and fixed a Redis pool exhaustion at 1,000 clients); metrics for loop iteration latency, queue wait per pool, compile-cache hits, sweep points and points/s, drain per feature; UI polling replaced by a pushed change stream (`/events`) | ✅ done — `test_telemetry.py` (every new metric recorded), `test_events.py`, `bench/menos/results-m11.json`, `bench/load/results/*M11*`; [Benchmarks](/BENCHMARKS), [Scale](/SCALE) |
