# Phase 1.6 plan: an engineer-grade quantum layer on MENOS

Status: **awaiting approval.** No Phase 1.6 feature code has been written. This plan builds on `docs/STATE_OF_THE_PLATFORM.md`; finding ids F1–F15 and D1–D9 refer to that document. There are no AI features in this phase.

## Decisions already made (2026-10-23)
- **Qiskit re-pinned to 2.5.2** everywhere, to match `menos[qiskit]==1.2.0`. It's one image and one `uv.lock`. A dry run passed: 339 tests, and the golden IR is identical.
- **The code-first library is its own package in this repo:** `backend/qstudio_sdk`, distribution and module `qstudio`. MENOS is never modified.
- **Runs MENOS can't take fall back to Aer automatically,** and the run shows MENOS's reason and the engine that actually ran.

## Where this plan departs from the phase prompt, and why
Each departure follows from what MENOS 1.2.0 actually does, measured in `bench/state/results/menos_probe.json` and stated in its own docs. Approving the plan approves these:

| prompt says | reality | plan |
|---|---|---|
| "VQC/VQE/QAOA loops currently send every iteration through the job queue" | They don't: the whole optimizer already runs inside one worker (`runner.py:270`, `variational.py:34`) | M3 adds what is actually missing: transpile once and bind, MENOS primitives, live per-iteration events, pause/resume/cancel with checkpoints, caps and more optimizers. The benchmark compares today's in-stage loop with the new executor. There is no queue path to compare against, and none will be invented |
| MENOS gives "MPS-based approximate resynthesis" and approximate state prep | MENOS has no accuracy policy: "Python runs are always exact" | Approximate MPS compression and loading are **ours** (NumPy, bond truncation). MENOS *verifies* them exactly |
| Budgets per run through MENOS | Time and memory budgets exist **only in the native API** (`menos.run` + `RunOptions`), not through `MENOSBackend` | The MENOS backend runs through the native API (`menos.from_qasm3` → `menos.run`); the Qiskit primitives are used where no budget is needed (loops) |
| `MENOSSampler` | It exists in 1.2.0 and works, although the docs' Limitations page says it doesn't | It's used. The docs mismatch goes into `docs/menos_issues.md` |
| Estimator with parameters, transpile once | `MENOSEstimator` refuses unbound parameters | Transpile once with symbolic parameters, then `assign_parameters` on every iteration (a cheap bind, no re-transpile) |
| MENOS as the default simulator for everything | Measurements must be terminal: no reset, no mid-circuit measurement, no classical control; unitary gates ≤ 5 qubits | Those circuits (`dynamic_feedforward`, and anything with feed-forward) fall back to Aer, visibly. Unitaries wider than 5 qubits are decomposed first |
| MENOS noise models | Its `noise` extra pins `qiskit-aer==0.17.2`; we use 0.18.0 | Noisy and calibrated runs stay on our Aer backends |

## Decisions I need from you at approval
1. **How the file and the canvas stay in sync (§5):**
   - **Recommended: a `qstudio sync <file>` CLI command** plus server-side workflow documents. The CLI watches the file and pushes changes; the open canvas receives them over its WebSocket; canvas edits are written back to the file. It works in every browser and from any editor.
     `[NEW]` server-side workflow documents. **Persona:** developer and researcher. **Metric:** retention (a graph lives in Git and survives across devices). **Why it's real:** two-way sync needs a shared copy that both sides can see change; today workflows live only in each browser's `localStorage`.
   - **Alternative:** the browser's File System Access API. It works in Chromium only, so it would fail the prompt's cross-browser stance.
2. **Playwright as a pinned dev dependency** (1.58.0), with a CI job that runs the Q-Orbs visual snapshots in Chromium, Firefox and WebKit. This adds about 3 minutes to CI.
3. **A third-party synthesis-platform adapter.** Dropped from the product entirely (user decision, 2026-11-04).
4. **New pinned dependencies** (exact pins, checked against the lock in M2 and M7):
   - `menos[qiskit]==1.2.0`
   - `qiskit==2.5.2`
   - `pytket==2.18.5`
   - `pytket-qiskit==0.79.0`
   - `pyarrow==26.0.0` (sweep Parquet export and classical arrays)
   - `ruamel.yaml==0.19.1` (stable key order and comments in `.qgraph.yaml`)
   - `@playwright/test` (dev only)

Note: `menos[qiskit]` pulls in `twine` as a runtime dependency, which is a MENOS packaging bug. It's harmless, recorded for upstream, and not patched here.

---

## M1: fix-before items, UI clean-up, Q-Orbs

### Fixes
These are the "fix before" list from the state document, in this order:
1. **F9:** the tunnel is locked in code. `POST /v1/instances/{id}/tunnel` answers 423 unless `docs/SECURITY_SIGNOFF.md` exists and names a reviewer and a date (parsed, not just present). The Settings panel says why, honestly.
2. **F1:** Compare preselects at most the plan's concurrency limit. Over the limit, it explains the exact limit; the message no longer says "wait".
3. **F4:** single-click opens the node inspector; the context menu stays.
4. **F6:** "Try it" follows a 202 by polling `Location` until the job finishes, and says that the call became a job and why (`sync_timeout_s` on this size).
5. **D4:** new run events:
   - `queued {position}`
   - `running`
   - `phase {stage, phase}`, where phase is one of `building | compiling | routing | simulating | measuring | verifying`

   They're emitted from `runs.py` and `runner.py` (around the compile and run calls already there). The frontend `RunEvent` type gains them.
6. **F2:** library save defaults to the most private visibility the plan allows.
7. **F3:** a "New team or class…" entry in the user menu, using the existing `POST /orgs`. The seat limit is shown before creating.
8. **F8:** `sandbox.py` uses the Docker SDK, with the same client fallback as `instances/drivers.py`. M9's escape tests need a working sandbox.
9. **AI leftovers:**
   - remove the `--assistant-*` tokens and the Tailwind keys;
   - remove the stale comments;
   - replace the `Sparkles` fallback icon with a neutral one;
   - add `frontend/src/plugins/README.md` plus an empty `PluginSlot` component and registry. It's documented as the future AI extension point and renders nothing.
10. **Small fixes:**
    - **F5:** a non-modal "Downloaded …" line in the status bar;
    - **F7:** budget `step="any"`;
    - **F14:** the legend "TVD: 0 = identical … 1 = disjoint";
    - **F15:** one product name in the UI (which name: confirm at approval; decided 2026-11-09: **Qaulium Studio**, see `docs/release/NAMING.md`).

### Q-Orbs (`packages/q-orbs`)
**Layout**
- A package at the repo root, TypeScript, with no runtime dependencies:
  - `src/core/`: clock, engine, theme;
  - `src/states/<state>.ts`: one file per state, three tuned designs each;
  - `src/react.tsx`: the React wrapper.
- The frontend depends on it through `"@qstudio/q-orbs": "file:../packages/q-orbs"`, so no monorepo tooling is needed.

**Originality guard**
- No `thinking-orbs` source is read or installed.
- `scripts/check_mocks.py` gains a check that fails if `thinking-orbs` appears in any `package.json`, lock file or source file.

**Rendering**
- Plain 2D canvas: no WebGL and no filters. The device pixel ratio is capped at 2.
- Each state module exports `{20, 40, 64}` designs. Each design has its own dot count, radius and speed, and a pure `layout(t, i) → {x, y, r, alpha}` function.
- The shared clock is one `requestAnimationFrame` loop for all instances. It skips offscreen instances (`IntersectionObserver`) and hidden tabs (`visibilitychange`), and resumes in phase because `t` comes from the shared clock.
- **Transitions:** on a state change, each dot interpolates from its last position to the new layout over 450 ms with an ease. When the dot counts differ, extra dots fade in or out.
- **Theme:** ink and accent come from CSS custom properties (`--orb-ink`, `--orb-accent`) on the nearest themed ancestor, with a fallback to `prefers-color-scheme`. A `matchMedia` listener plus a `MutationObserver` on `<html>` (class and `data-*`) update it live. Plan cosmetics set `--orb-accent`.
- **End states:** success, failure and warning are a final frame plus a text label, never colour alone.
- **Reduced motion:** a representative static frame per state; the label and progress still update.
- **Accessibility:**
  - `role="img"`, with a default `aria-label` per state ("Compiling circuit…"), overridable;
  - the run panel's existing `aria-live` region announces stage changes.

**Event → state mapping**
`orbStateFor(event, stageInfo)` is a pure function and the only place the mapping lives:

| platform event | orb state |
|---|---|
| `phase: building` | `building` |
| `phase: compiling` (incl. compression) | `compiling` |
| `phase: routing` (layout and routing passes) | `routing` |
| `queued` | `queued` (position shown when known) |
| `phase: simulating`, stage contains Grover, QFT, IQFT or QPE nodes | `interfering` |
| `phase: simulating`, stage composes ≥ 2 multi-qubit blocks | `entangling` |
| `phase: simulating`, otherwise | `superposing` |
| `phase: measuring` | `measuring` |
| `iteration` (M3) | `optimizing`, one step per real iteration |
| `sweep_point` (M8) | `sweeping`, cells fill as real points complete |
| `phase: verifying` (M4) | `verifying` (lock on pass, split on fail) |
| instance `building` / `deploying` | `deploying` (a pulse when it goes live) |
| instance `waking` | `waking` |
| `cache_hit` | `cached` (one spark, no loop) |

The "interfering" and "entangling" labels say what kind of circuit is being simulated in that real stage. The simulation itself is one MENOS call; the orb doesn't pretend to show its internal steps.

**Where the orbs appear**
- a 40 px orb on the executing canvas node;
- a 64 px orb in the run panel, with the stage name and the live log line;
- `deploying` and `waking` on instance cards;
- 20 px orbs in buttons ("Verifying…"), table rows and the status line.

Empty states show one static frame only.

**Demo page**
- `frontend/dev/q-orbs.html`, a Vite dev-only entry that isn't built into production, served at `/dev/q-orbs`.
- It shows every state at every size, in both themes, with reduced motion, and the state transitions.
- `?t=<ms>` freezes the clock, for snapshots.

**Tests**
- **Visual snapshots** (Playwright): state × size × theme, in Chromium, Firefox and WebKit, at frozen `t`.
- **Mapping:** vitest checks that every `RunEvent` type and status, and every instance status, maps to exactly one orb state or explicitly to none.
- **No orb without a live job:** a vitest on the pure `useRunOrb` selector, which returns `null` with no live run.
- **Performance:** a Playwright page with 50 visible 40 px orbs measures frame intervals and per-instance draw time (`performance.now` around each draw). Pass: < 0.5 ms per instance per frame and a 60 fps median. Results go in `docs/BENCHMARKS.md`.

---

## M2: MENOS as the default simulator
- **Pins:** `qiskit==2.5.2` in `qstudio_compile` and `deploy/sandbox/Dockerfile`; `menos[qiskit]==1.2.0` in `qstudio_exec`. `uv lock`, and the golden IR stays unchanged (already checked).
- **Backend** (`qstudio_exec/menos_backend.py`, entry point `menos`). It implements the existing `Backend` protocol:
  - **`run`:** compile with the existing adapter, export with `qiskit.qasm3.dumps`, then `menos.from_qasm3`, then `menos.run(RunOptions(shots, seed, time_budget_seconds, memory_budget_bytes, max_threads, want_statevector))`. Hex-keyed counts are converted to the platform's bitstrings.
  - **`expectation`:** `MENOSEstimator` on bound circuits. If the native API's observables (from `menos._core`) turn out stable enough, the native path with budgets is used instead; that is decided after reading the API reference in M2.
- **Fallback.** A pre-check finds reset, mid-circuit measurement, classical control and unitaries wider than 5 qubits (those get decomposed), and `UnsupportedFeatureError` is also caught. The stage then runs on `aer_shots` or `aer_statevector`, and an `engine_fallback {stage, reason, engine}` event is emitted. The stage result records `engine: "aer"` and `fallback_reason`.
- **The plan.** `explain()` text is parsed into:
  - `{candidates: [{strategy, feasible, winner, reason, peak_bytes, work_units, est_seconds}], estimated, actual, replans}`

  It's stored per stage and shown as a **Plan** panel in Run (after the run) and in Results: the chosen engine and why, why the others lost, and estimated vs actual. Since MENOS's own docs say its MPS time estimates can be 42–1,167× optimistic, both numbers are always shown side by side.

  Infeasible jobs show MENOS's reason and a concrete suggestion: fewer qubits, counts instead of a statevector, a larger budget, or an Aer fallback.
- **Output type** per run: `counts | statevector | expectation`, in `ConditionSet`. The UI explains that a statevector needs 16·2ⁿ bytes and that MPS cannot produce one.
- **Budgets:**
  - `time_budget_seconds` and `memory_budget_bytes` per run in the Run view, and per instance size in `config/instances.yaml`;
  - a battery cap turns into a time budget through `batteries.yaml`'s seconds-per-battery, and is shown.
- **Threads:** `max_threads` comes from the cgroup CPU quota of the worker (or the instance), and `OPENBLAS_NUM_THREADS=1` is set in the worker, instance and compose environments.
- **First-call cost:** a cold MENOS call cost 0.57 s, against 0.3 ms of execution. Workers warm MENOS once at start.
- **Defaults:** `RunConfig` uses `["menos"]`; the frontend default backend and the instance default backend move from `aer_shots` to `menos`. The Aer backends stay selectable.
- **GPU:** `deploy/worker-gpu.Dockerfile` builds MENOS from source at a pinned commit with CUDA. It's a compose profile `gpu`, and the worker uses it only when `nvidia-smi` is present (`QSTUDIO_GPU=auto`). It's built and tested on this laptop's RTX 3050; the default setup stays CPU.
- **Aer cross-check in CI.** Every template runs on MENOS and on Aer with the same seed and 8,192 shots. The total-variation distance must be below a bound derived from the shot count (stated in the test); expectations must be within 3 standard errors.
- **Upstream issues** go in `docs/menos_issues.md`, each with a minimal reproduction:
  - `twine` declared as a runtime dependency;
  - the SamplerV2 docs mismatch;
  - the misleading "Try transpile first" hint on reset;
  - the uint64 "overflow" text as an infeasibility reason;
  - the first-call setup cost.

## M3: the variational loop executor
- **Executor:** `qstudio_exec/loop.py`, `LoopExecutor`, used by the Loop, VQE, QAOA and VQC hybrid nodes. Each iteration:
  - the ansatz is transpiled **once**, with symbolic `Parameter`s, through the M7 compiler interface (M2 uses the existing compile path until then);
  - each iteration only binds (`assign_parameters`);
  - evaluation uses `MENOSEstimator` / `MENOSSampler` locally;
  - on IBM hardware, `EstimatorV2` / `SamplerV2` run inside **one `Session`** for the whole loop.
- **Optimizers:**
  - SciPy COBYLA and L-BFGS-B (gradient by parameter shift where the gates allow it, otherwise finite differences — the UI states which);
  - SPSA;
  - Adam (parameter shift).
- **Stopping criteria:** max iterations, tolerance, battery cap, time cap. The cap that ended the loop is reported.
- **Events:** `iteration {stage, i, cost, param_norm, drained, elapsed_ms}`, throttled to at most 10 per second, with the final iteration always sent. The run panel shows a live cost curve and the battery drain.
- **Control:**
  - `POST /runs/{id}/pause`, `/resume` and `/cancel`;
  - a checkpoint `{θ, optimizer state, RNG state, i, history}` is written to the store every N iterations and on pause or cancel;
  - `resume` continues from it.

  SPSA and Adam resume exactly. SciPy COBYLA and L-BFGS-B don't expose their internal state, so they restart from the checkpointed θ and history; the UI says so.
- **Worker pool:** loops run in a `loop` worker pool with its own concurrency limit (§11).
- **Benchmark,** in `docs/BENCHMARKS.md`, for VQE H₂ and a 4-qubit VQC:
  - today's in-stage loop on Aer, vs the executor on MENOS, vs the executor on Aer (to separate the engine effect from the executor effect);
  - median of 5, with time per iteration and total time.

This executor is the quantum–classical boundary model for Phase 2. M6 defines how a classical node runs inside it.

## M4: proof that it's correct
- **Package:** `backend/qstudio_verify`.
- **Exact equivalence (≤ 12 qubits):** `Operator.equiv` up to global phase, against a declared spec: a matrix, a reference circuit, or a truth table for oracles (built as a diagonal phase oracle).
- **Transpilation check on every compile:** the compiled circuit is compared with the pre-transpile circuit using the transpiler's `initial_layout` / `final_layout`:
  - exact up to 12 qubits;
  - above that, k random product input states are simulated on MENOS (MPS where possible), with the confidence stated.

  The result is cached with the compiled artifact.
- **Statistical tests:** chi-squared and total-variation distance against an expected distribution, with the confidence level stated in the result.
- **Assertion nodes,** in a new manifest family `assert`:
  - `assert_classical(qubits)`
  - `assert_uniform(register)`
  - `assert_probability(bitstring, op, p)`
  - `assert_expectation(pauli, low, high)`

  They're checked on the simulator: the prefix before the assertion is simulated, while the run's circuit itself is left alone. A failure fails the run with a clear message naming the node. On a QPU run, assertions are checked in a simulator pre-pass, and the run says so.
- **Verification store:** a `verifications` table keyed by `(node version hash, spec hash)`. Canvas badges show verified, not verified or failed. **Promoting a block to a Subroutine** (library save as a subroutine) requires a passing verification.
- **Templates:** every template ships a verification spec, run in CI. A deliberately wrong oracle must fail; it's a test of its own.

## M5: code first, in sync with the canvas
- **Package:** `backend/qstudio_sdk`, distribution and module `qstudio`.
  - `Graph`, `edges`, and one class per node manifest, generated from the manifests so they never drift: `Grover`, `VQC`, `CircuitBlock`, …
  - `Graph.build()`, `.run(backend="menos")` and `.verify()` run locally, without a server.
  - `Graph.save("x.qgraph.yaml")` / `Graph.load(...)`.
- **The `.qgraph.yaml` format:** `ruamel.yaml`, stable key order, one block per node, edges grouped by kind, and positions in a separate `layout:` section so code edits don't move it.

  ```yaml
  schema: qstudio-graph/v0.3
  name: VQC to Grover
  nodes:
    vqc:    {type: vqc, params: {n: 4, max_iters: 150}}
    c2o:    {type: classifier_to_oracle, params: {n: 4}}
    search: {type: grover, params: {n: 4}}
  edges:
    dataflow: [vqc.weights -> c2o.weights, c2o.num_solutions -> search.num_solutions]
    invoke:   [c2o.oracle -> search.oracle]
  layout:
    vqc: [0, 0]
    c2o: [260, 0]
    search: [520, 0]
  ```
- **Two-way sync** (decision 1): `qstudio sync <file>` plus server-side workflow documents (`/workflows` CRUD, versioned, and a WebSocket for changes). The canvas opens it as a normal tab.
- **CLI,** working on local files (`validate`, `build`, `run`, `verify` need no server; `deploy` uses the configured API):
  - `qstudio validate`
  - `qstudio build`
  - `qstudio run`
  - `qstudio verify`
  - `qstudio deploy`
  - `qstudio sync`
- **GitHub template:** `templates/github/qstudio.yml` (validate + verify + test on pull requests).
- **Tests:**
  - canvas → file → canvas gives an identical graph;
  - file → IR is deterministic (hash-stable);
  - a Python → YAML → canvas edit → YAML round trip gives a minimal, line-local diff (acceptance 6).

## M6: classical contract and IR v0.3
**`docs/CLASSICAL_CONTRACT.md`** defines the `ClassicalNode` interface:
- typed inputs and outputs: `dtype`, `shape`, `unit`;
- resources: CPU, GPU, memory in MB;
- the container `image`, or `in-process`;
- `deterministic`;
- `loop_safe` (whether it may run inside a Variational Loop).

It also covers the three boundaries:

| boundary | format | size limit | where it runs |
|---|---|---|---|
| classical dataflow | JSON for scalars and small lists; `.npy` for arrays; Arrow for tables | 1 MB inline, larger through the object store | same worker if in-process, otherwise a separate container |
| measure → classical | counts as JSON; arrays of shots as `.npy` | same | same worker |
| loop feedback | float64 `.npy` vectors | 64 KB per iteration | same worker, inside the M3 executor |

**IR v0.3** (approving this plan approves the IR change):
- **nodes:** an optional `classical` object (the contract above);
- **edges:** an optional `boundary: {type, format, max_bytes}`;
- **stages:** `engine: "classical"` stages carry the `classical` contract and actually execute (today they pass values through, D2);
- **node families:** `assert` (M4) and `data_loader` (M10), as node types, without further schema changes.

The graph schema becomes `qstudio-graph/v0.3`: `compile` options per graph and per node (M7), plus the `layout` section.

**Migration**
- `upgrade_graph` v0.2 → v0.3 adds defaults.
- `upgrade_ir` v0.2 → v0.3 lets stored runs be re-run.
- They are written once in `qstudio_build`; the native factory is generated from it at build time (correction to D5), and the swap conformance test checks both.
- Golden files are regenerated in the same commit, with the diff reviewed.

**Reference node:** `bitstring_to_int`, a decoder, in-process, `.npy`/JSON. It runs as a real classical stage end to end. Nothing more classical is built in this phase.

## M7: a swappable compiler
- **Interface:** `qstudio_compile/compilers/`, a `Compiler` protocol: `compile(circuit, target, options) → Compiled{circuit, metrics, layout}`. Implementations:
  - `QiskitPreset(level 0–3)`;
  - `Pytket(passes)`;
  - (a third-party synthesis-platform adapter: dropped, user decision 2026-11-04)
- **All 7 transpile call sites route through it** (D1).
- **Compiled-artifact cache:** key `sha256(stage IR hash, compiler, options, target, versions)`; QPY in the object store; the index in Postgres. A hit skips both the compile and the transpilation check.
- **Compare compilers,** a new workflow tab. For the same graph and target it shows depth, total and 2-qubit gate count, estimated fidelity (Π(1 − εᵍ) from the target's error rates where available, otherwise "—") and compile time. The user picks one; the choice is saved to the graph or node `compile` section.
- **Every compiled result passes the transpilation check** (M4).

## M8: parameter sweeps
- **The `sweep` field,** in `POST /runs` and in an instance's `POST /v1/jobs`:
  - `{params: {name: {grid|list|range}}, sample: {n, seed}}`
- **Execution:** compile once and bind many, using MENOS `run_batch` locally or batched primitives on hardware. Each point is cached by `sha256(ir_hash, bindings, config, seed)`, so an overlapping sweep only computes new points.
- **Cost up front:** shown before the start, as points × the per-point estimate, labelled "~".
- **Results:** a table, a 1-D line, a 2-D heatmap, and CSV and Parquet export.
- **Instance sweep jobs** persist their results to the control plane, so they survive sleep and restarts (D6).
- **Worker pool:** a `sweep` pool with its own limit.

## M9: security gate
- **`docs/THREAT_MODEL.md`:** assets, trust boundaries, attackers (other tenants, API callers, malicious uploaded code).
- **Tests:**
  - **Auth bypass:** every OpenAPI route without and with a wrong token.
  - **Key scoping and rate limits.**
  - **Tenant isolation:** generated from the OpenAPI document, user A against B's graphs, runs, keys and variables.
  - **Secrets never in logs or responses:** captured logs and responses are grepped.
  - **Sandbox escape attempts:** network, filesystem, fork bomb, memory and CPU exhaustion.
  - **Scans:** `pip-audit`, `npm audit`, and a container scan with a pinned `aquasec/trivy` image.
- **The tunnel stays locked** (from M1) until `docs/SECURITY_SIGNOFF.md` names a human reviewer and a date. The UI explains this.

## M10: compression, Data Loader nodes, competitive benchmarks
**Compression,** in the M7 compiler:
- Qiskit `approximation_degree`;
- pytket optimisation passes;
- our approximate MPS resynthesis, with a fidelity tolerance set by the user.

The UI always shows the gate-count saving **and** the fidelity cost, measured on MENOS.

**Data Loader nodes**
- **Kinds:** `angle`, `amplitude` (exact state preparation) and `mps` (approximate, sequential MPS layers).
- **Control:** a depth vs fidelity slider (bond dimension).
- **Shown:** the resulting depth and the loading fidelity, measured on MENOS.

**`bench/competitive/`**
- **Workloads:**
  - kicked-Ising Floquet dynamics (1-D, 20–60 qubits);
  - QAOA MaxCut (12 and 20 nodes);
  - a data-loading task.
- **Recorded:** depth, 2-qubit gates, accuracy vs exact, runtime and battery cost, on MENOS on this laptop.
- **`docs/COMPETITIVE_SCORECARD.md`:**
  - internal only;
  - the other company's column cites public sources only;
  - "real-hardware error mitigation" is a "not yet" row.

Nothing about that company appears in the UI unless you approve a measured, fair and reproducible comparison.

## M11: benchmarks and load test
**`docs/BENCHMARKS.md`**
- MENOS vs Aer on every template, GHZ-50 (stabilizer or MPS, whichever the planner picks, reported as such) and the 60-qubit low-entanglement MPS circuit;
- the M3 loop comparison;
- Q-Orbs performance;
- compile-cache hit rates.

All of it is on this laptop, with the hardware stated.

**Load test:** re-run the Phase 1.5 load test (`bench/load/load.py`) and record before and after in `docs/SCALE.md`.

**Metrics** into the existing OpenTelemetry setup:
- loop iteration latency;
- queue wait per pool;
- compile-cache hit rate;
- sweep points per second;
- battery drain per feature.

**Polling:** replace UI polling with pushed events where a page is open (D7).

## §11 requirements, applied in every milestone
- **No per-request compilation on hot paths:** the M7 cache.
- **Separate worker pools:** `sim`, `qpu`, `loop`, `sweep`, each with its own concurrency (`QSTUDIO_POOL_<NAME>`), so long jobs never starve short runs.
- **Long jobs resume from checkpoints:** loops (M3) and sweeps (point cache, M8).
- **Every new feature records latency, queue wait, cache hit and drain metrics.**

## Acceptance criteria → where they are proved
| # | criterion | milestone | proof |
|---|---|---|---|
| 1 | state and plan docs approved; fix-before items done | M0, M1 | this approval; a test per F-item |
| 2 | no AI in the UI or API | M1 | `check_mocks` rule against AI terms; plugin slot renders nothing |
| 3 | MENOS default, plan shown, infeasible reasons, Aer cross-check | M2 | cross-check test over all templates; UI snapshot of the Plan panel |
| 4 | VQE H₂ in one worker, transpiled once, speed-up recorded, pause/resume/cancel | M3 | executor tests (compile count = 1); `BENCHMARKS.md` |
| 5 | Verify, assertions, wrong oracle fails, every compile checked | M4, M7 | verify tests; transpilation-check test over all templates |
| 6 | Python → YAML → canvas → YAML gives a clean diff; CLI on local files | M5 | round-trip and diff tests; CLI tests on tmp files |
| 7 | IR v0.3 with the contract; reference classical node works | M6 | migration tests in both factories; end-to-end decoder test |
| 8 | Compare compilers with real Qiskit and pytket metrics on all templates | M7 | compiler tests; UI snapshot |
| 9 | GHZ-50 and 60-qubit MPS through MENOS here; benchmarks recorded | M2, M11 | `BENCHMARKS.md` |
| 10 | 100-point sweep compiles once, cache on re-run, cost up front | M8 | sweep test (compile count, cache hits); UI check |
| 11 | security tests pass; tunnel locked until sign-off | M1, M9 | security suite; tunnel lock test |
| 12 | scorecard measured; "must win" rows delivered; compression and loaders measured | M10 | `bench/competitive` results; `COMPETITIVE_SCORECARD.md` |
| 13 | Q-Orbs original, event-driven, 3 sizes, transitions, themes, reduced motion, accessible, 50-orb perf; no `thinking-orbs` | M1 | snapshot, mapping, no-orb-without-job and perf tests; dependency guard |

## How each milestone ends
1. `pytest`, `vitest`, `tsc`, `biome`, `export_schemas --check`, `gen_docs --check` and `check_mocks` are green.
2. The milestone's own tests pass, and the UI is verified in a browser.
3. Docs are updated, and the numbers come from result files.
4. A summary goes to you; it's committed and pushed only with your go-ahead.

## Deviations made while building (M1–M11)
Recorded as they happened. None changes an acceptance criterion.

| milestone | planned | built | why |
|---|---|---|---|
| M1 | one file per Q-Orb state | the 14 states in three files (build and compile; simulation; progress and lifecycle), each state its own `defineState` | the same structure with less boilerplate; each state is still one self-contained definition |
| M2 | `MENOSSampler` might be missing | used where useful; it exists in 1.2.0 | the docs were out of date (`docs/menos_issues.md` #2) |
| M3 | benchmark against "the old per-iteration queue path" | compared with the actual pre-1.6 and M2 code (git worktrees of `8c05025`, `60ca5f5`) | there was no queue path; the speed-up is modest and reported as such |
| M4 | exact transpilation check up to 12 qubits | exact up to 10, random states (following the layout) up to 20 | 12-qubit operators are 256 MiB each and the check runs on every compile; the per-run cost stays under a second |
| M5 | `ruamel.yaml` to keep comments | PyYAML (already a dependency) | stable output without a new dependency; comments are not kept when a tool rewrites a file, and the docs say so |
| M5 | sync through a WebSocket in the CLI | the CLI polls every 0.5 s; the canvas follows through a WebSocket | simpler and enough for a person editing a file |
| M6 | large boundary values offloaded to object storage | refused with their size above 1 MB | offload belongs with Phase 2's classical nodes; nothing today produces such values |
| M7 | a third-party synthesis-platform adapter | dropped from the product entirely (user decision, 2026-11-04) | — |
| M7 | compile-cache index in Postgres | content-addressed keys in the object store (`compile/<sha256>.qpy` + `.json`), an in-memory LRU in front | the key is the address, so an index adds a write and a lookup without telling us anything new |
| M7 | pytket for every stage | pytket for circuits with bound parameters only; loops keep Qiskit | pytket-qiskit 0.79 cannot convert symbolic parameters (it raises on any `ParameterExpression`); a pytket choice on a loop fails with that reason |
| M7 | pytket compiles end to end | TKET's passes, then Qiskit maps to the target at level 0 (and unrolls a controlled subroutine first, which pytket-qiskit cannot convert) | device routing needs our layout record for the compile check; TKET passes above 2,000 gates run in a child process with a 60 s limit, because some (Shor's 35k-gate stage) take minutes and cannot be interrupted in-process |
| M7 | the compile check compares unitaries | it also requires every qubit to be measured into the same bit, and accepts phases just before a full measurement ("equal as measured", V·U† diagonal) | TKET legitimately drops such phases; the strict comparison failed correct compiles. The measurement map was not checked before at all |
| M8 | MENOS `run_batch` for sweep points | each point runs with `menos.run` and the run's seed; IBM points go as one Sampler job | `run_batch` results depend on a circuit's position in its batch (`docs/menos_issues.md` #9), so cached points would not match recomputed ones; it was also not faster in our measurement. A point now equals a single run with its values |
| M8 | per-point key `sha256(ir_hash, bindings, config, seed)` | the same, plus stage, backend, resolved conditions and package versions | a point computed by other software versions or on another backend must not be reused |
| M8 | sweep over any parameter | over circuit symbols (`node.symbol[i]`); one stage, with no later stage using its results | "compile once, bind many" is only true for symbols; a node parameter changes the circuit. Downstream per-point stages are left for Phase 2's classical nodes |
| M9 | tenant-isolation tests generated from the OpenAPI document | generated from the application's own route table (the same routes, plus which ones need a principal) | the route table also says which dependency guards each route, so a new unguarded route fails the suite |
| M9 | fail on every `npm audit` finding | fail on high and critical, unless reviewed in `config/security-accepted.yaml` with a reason and a review date; moderate and low are reported | three findings sit in build-time or dev-server tooling with no fix short of a major migration (tailwindcss 4, vitepress 2 alpha); they are recorded, not hidden |
| M10 | Qiskit `approximation_degree` as a plain compile option | only through `approximate` (MPS resynthesis or Qiskit approximate synthesis), which measures the fidelity on MENOS and refuses a result below its target | on QAOA, degree 0.95 silently changed the expected cut from 9.94 to 9.00; an approximation must never pass as exact |
| M10 | approximate MPS synthesis inside MENOS | ours (`qstudio_nodes/mps.py`, Ran 2020), verified exactly on MENOS | MENOS 1.2.0 has no accuracy policy (see the first table); limited to 20 qubits because it starts from the exact state |
| M10 | — | the compile check judges near-equality by process fidelity (≤ 1e-6 infidelity) as well as entries (≤ 1e-6) | TKET drops near-identity rotations (entries differ by 7.7e-5, infidelity ~1e-9) and Qiskit's XX decomposer is off by 2e-5 with `cp` in the basis; a dropped gate or sign is ≥ 1e-3 away and still fails |
| M10 | — | exact state preparation falls back to our own uniformly controlled rotations | Qiskit 2.5.2's `StatePreparation` fails ("not unitary") on some 8-qubit Gaussian and Lévy vectors on this laptop (not on the CI machine: it depends on the numerics); the fallback is exact (tested to 1e-12) |
| M11 | pushed events published where rows change | one `GET /events` stream per open page compares the org's row fingerprint once a second (indexed reads) and pushes a topic only on a change; pages keep a 60 s fallback refresh | instance rows change in ~15 places across the API, gateway and threads; a published event missed in one of them would leave a page stale. Same model as the M5 workflow watch |
| M11 | the load test re-run, no code change expected | it found a failure (5,155 errors at 1,000 clients: the Redis pool raised at 100 connections) and fixed it with blocking pools; per-run cost is ~17 ms higher than Phase 1.5 | reported in [Scale](/SCALE), with what was and was not measured |
| M0 | D5: "two factories kept in step by hand" | corrected: the native factory is generated from the same source at build time | the M0 finding was wrong |
