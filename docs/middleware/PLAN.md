# Phase 2.3 plan: the Studio Middleware, the Auto Pipeline, and a measured Aiden

> **Design record (Phase 2.3).** In this release only S7 enforces; S0 and S1 warn; S2, S3 and S5 are observe-only and never acted on the shipped templates. User guide: [Runs and the automated pipeline](/guide/pipeline).

Status: **approved 2026-11-04 with conditions C1–C5 and answers Q1–Q11 (§15).** Building milestone by milestone, stopping after each. Branch `phase2-3`, cut from `phase2-2` at `ec9dad9`.
Not pushed. The evidence for every idea is in `docs/middleware/EVIDENCE_LEDGER.md` in the repository (not on the docs site, since it names what it rejects; classes A–E, sources
checked 2026-11-04 against the pinned versions).

## 0. Assumptions to confirm (brief, end)

| # | Assumption | My reading |
|---|---|---|
| 1 | The dossiers are in `docs/research/` | **They are not.** I searched the whole home directory on 2026-11-04. The plan rests on your §1 notes and on primary sources (Q1) |
| 2 | No pulse-level control or hardware auto-calibration; Device Profiles from provider-reported data only | Agreed. Qiskit Pulse is removed in 2.x anyway (ledger 1a) |
| 3 | Aiden's "teams" are gateway capabilities, not persistent agents | Agreed. They are capabilities behind `AidenGateway` (Phase 2.1) |
| 4 | Chemistry first; Tier-3 references only where a reference method is integrated | Agreed. The only integrated reference is exact diagonalization (PennyLane `qchem` Hamiltonian, then numpy, in the particle-number sector). FCI/CASCI from a chemistry package report **"not available"** |
| 5 | Real hardware needs your approval and a cap | Agreed. Everything is tested on recorded fixtures and simulators |

## 1. What exists (audit, 2026-11-04) and how the middleware reuses it

About half of the middleware already exists as a **fixed** six-stage pipeline: `backend/qstudio_api/qstudio_api/pipeline.py`, Phase 1.9. It runs Build → Validate → Debug checks → Compile (fidelity target, compiler comparison) → Cost gate → Execute. It has a cache of checks reports, `Blocked` with action options, and a stepper on the Run page (`checks-report.tsx` `PIPELINE_STAGES`).

| Planned stage | Today | Missing |
|---|---|---|
| S0 Spec lock | `aiden/proposals.NEVER` (keys Aiden may not change) | Everything |
| S1 Verification | `pipeline._debug_checks`: static checks, stored Verify results, assertion nodes (statevector), transpile equivalence (`compile_check`) | Tiers 2–4, domain checks, the drift-injection suite |
| S2 Data loading | `DataLoader` node (angle / amplitude / MPS), preview endpoint with measured fidelity | It is a node, not a stage; no automatic choice |
| S3 Compression | The `approximate` compiler option, offered only when a fidelity target fails; fidelity measured afterwards | Spec-tolerance-driven use |
| S4 Error-aware compile | `pipeline._compile` + `compare.compare` (12 candidates), `estimated_fidelity` (gate errors only) | Layout cost with readout; profile-driven recipes |
| S5 Error suppression | **Nothing** (no DD, readout mitigation, twirling or ZNE anywhere) | All |
| S6 Bounds + cost gate | `pipeline._cost`, `preview_cost`, `Batteries.check_start`; fidelity is a point estimate | An interval, readout and idle terms, mitigation overhead in cost |
| S7 Execute | `RunService` → `Runner` (stage cache, result cache, IBM `Sampler` via `executor_sampler`, no `EstimatorV2`) | Provider options, primitives for expectation values |
| S8 Post-process | Per-node `postprocess(counts)` only | Mitigation, uncertainty, Tier-4 |
| S9 Provenance | Per-artifact lineage (`artifacts/recorder.context`), "re-run exactly", the `runs.checks` report | A per-run bundle; server-side stale marking |

**Also found:**
- `/runs/{id}/rerun`, the CLI and `checks: false` requests **bypass** the pipeline. The middleware closes that gap (§3.5).
- There are **no** recorded IBM response fixtures. Tests use `FakeManilaV2` and stubs.
- Pipeline stages emit no OpenTelemetry spans.
- No cache key includes calibration data.
- Stale marking exists only in the notebook frontend.

## 2. Architecture

```
workflow ──► S0 spec ─► S1 gates ─► S2 load ─► S3 compress ─► S4 compile ─► S5 suppress ─► S6 bounds+cost ─► S7 execute ─► S8 post ─► S9 provenance
             (locks)    (tiers 1-3)                             (profile)    (recipe)        (gate)             (runner)     (tier 4)   (bundle)
                 ▲ RunPolicy (config + project): per stage mode observe | warn | enforce, recipes, weights, thresholds
                 ▲ DeviceProfile snapshot (content-hashed) ─────────────────────────────┘
Aiden (optional) ─► proposals (change cards) ─► approved config ─► same stages, same gates
```

- **New workspace package `backend/qstudio_middleware/`.** It holds `stage.py` (contract), `policy.py` (RunPolicy), `spec/` (engine + packs), `gates/` (tiers), `profiles/` (DeviceProfile, noise, drift), `control/` (layout cost, DD, readout, twirling, ZNE, capability matrix), `bounds.py`, `provenance.py`, and `rehearse.py` (A/B and rehearsals).
- **`pipeline.py` becomes a thin host.** Its six stages are re-expressed as stage objects, with the same behaviour and the same report shape (`CHECKS_VERSION` 3, readable as 2). The middleware's S0–S9 run in order, and existing tests stay green.
- **The runner's execute and post-process** (`run_quantum`, `postprocess`) get two hooks: one applies the S5 recipe at lowering, the other runs S8 on the counts or expectation values. Everything else in `runner.py` is unchanged.

### 2.1 Stage contract

```python
class Stage(Protocol):
    id: str                 # "s0_spec" … "s9_provenance"
    requires: tuple[str, ...]   # context keys it reads (pre-conditions)
    provides: tuple[str, ...]   # keys it writes (post-conditions)
    def applies(self, ctx: RunContext, policy: RunPolicy) -> Skip | None   # an explicit reason when skipped
    def key(self, ctx: RunContext) -> str                                # content hash of its inputs
    def run(self, ctx: RunContext, policy: RunPolicy) -> StageResult

@dataclass
class StageResult:
    status: Literal["passed", "warned", "failed", "skipped"]
    reason: str | None            # required unless passed
    report: dict                  # structured: items[{check, tier?, status, message, node?, field?, expected?, actual?, fix?}]
    outputs: dict                 # what it provides
    ms: float; cached: bool; key: str
```

- **No silent skip.** `skipped` requires a reason. A property test checks every stage under random contexts: pre-conditions hold, post-conditions hold, the stage is idempotent, and the same key gives the same result.
- **Cache by content hash.** The key covers spec version, IR hash, profile snapshot hash, recipe hash, policy hash, tenant (org) and library versions. Results are stored in `middleware_cache` (org-scoped). Each cached hit is marked in the report.
- **Spans:** `qstudio.middleware.<stage>`, with the stage, status and cached as attributes.
- **Modes per stage:** `observe` (record only, never blocks), `warn` (shown, never blocks), `enforce` (a failure blocks with `Blocked`). **New stages default to `observe`.** The existing Phase 1.9 blocks (validation errors, failing assertions, a failed transpile equivalence, the cost gate) keep their current blocking behaviour (Q5).
- **Failure routing:** a failing gate names the responsible node and field. It marks that node and every downstream result **stale** (§3.4), returns a deterministic fix where one exists, and stops. Aiden may add a proposal, but it is not required.

### 2.2 RunPolicy

It comes from `config/middleware.yaml` (defaults), then project settings, then run options. It is content-hashed and recorded in provenance.

```yaml
version: 1
stages: {s0_spec: observe, s1_gates: observe, s2_load: observe, s3_compress: observe, s4_compile: observe,
         s5_suppress: observe, s6_bounds: observe, s7_execute: enforce, s8_post: observe, s9_provenance: enforce}
backend_classes:
  simulator_ideal:  {recipe: none}
  simulator_noisy:  {recipe: noisy_default}           # profile noise model; mitigation rehearsals
  ibm_hardware:     {recipe: hardware_default}
recipes:
  hardware_default: {layout: error_aware, optimization_level: 3, dd: {enable: auto, sequence: XY4},
                     readout: {sampler: tensored, estimator: provider_trex}, twirling: off, zne: off}
  noisy_default:    {layout: error_aware, optimization_level: 3, dd: off_simulator_unsupported, readout: tensored,
                     twirling: off, zne: off}
cost_weights: {depth: 1, two_qubit: 3, est_error: 10, est_runtime: 1, est_variance: 1}
thresholds: {fidelity_target: null, drift_flag_rel: 0.25, readout_cal_max_age_h: 24}
```

### 2.3 Run paths

- `POST /runs` (UI, `checks: true`) runs every stage.
- `POST /runs` with `checks: false`, the CLI and `/runs/{id}/rerun` also run the middleware. Re-run reuses the **bundle's** recorded configuration (§9).
- The modes decide what can block. In `observe`, nothing new blocks, so existing callers are unaffected (Q6).

## 3. S0: the Scientific Specification Engine

- **`ScientificSpec`:** a versioned, content-hashed JSON document attached to a workflow. Tables `specs` and `spec_versions` (org-scoped; versions immutable).

  ```json
  {"pack": "chemistry", "pack_version": "1.0", "system": {...}, "locked": ["system.electrons", "system.active_space", ...],
   "tolerances": {...}, "methods": {...}, "references": [...], "backend_constraints": {...}, "acceptance": [...]}
  ```

- **Domain packs**, each a JSON Schema plus a validator module, data-driven, with no hard-coded system:

  | Pack | Fields (lockable) | Auto-derived from the workflow |
  |---|---|---|
  | chemistry | total electrons, active space (orbitals, electrons), charge, multiplicity, frozen-core flag, basis, geometry fingerprint (sha256 of canonical coordinates), fixed-distance constraints | qubits from `chemistry_ansatz`/`vqe`, electrons from the ansatz params, the Hamiltonian hash |
  | optimization | instance hash, objective sense, constraints, approximation-ratio target | QUBO / graph hash from `qubo_builder`/`qaoa_problem` |
  | hamiltonian | Hamiltonian hash, lattice, time step, Trotter order, observables and tolerances | from `trotter_evolution`/`vqe` params |
  | multiphysics | dimensionless numbers, boundary conditions, grid, convergence criteria | from the Phase 2.0 scenario record |

- **Locks.** Every node and gate declares the spec fields it depends on (a `spec_fields` map per node type, kept beside the manifests). A mismatch fails with the exact field, expected value, actual value and node.
- **Changing a locked field** needs an explicit approval. The dialog shows the **invalidation tree**, computed from lineage: compiled circuits, check reports, runs and artifacts that become stale. The change creates a new version; nothing is edited in place. Aiden and automated stages are **read-only** on locked fields: the API refuses their writes (a test covers this).
- **Auto-derivation:** a draft spec is built deterministically from the workflow and shown for approval, not typed from scratch.

### 3.4 Server-side stale marking (new)

`stale_marks(entity, id, reason, cause_spec_version|cause_snapshot|cause_node, at)` covers runs, artifacts, check reports and compile cache entries. The cause is a spec version change, a Device Profile drift past its threshold, or a gate failure at a node. The UI shows stale badges, and lineage shows the cause.

## 4. S1/S8: four-tier verification gates

| Tier | Checks (as applicable to the pack) | Builds on |
|---|---|---|
| 1 Structural | register widths vs ports; qubit count vs spec; active-space indices valid; electrons and orbitals vs spec; parameter binding complete; Hamiltonian dimensions | Build factory validation, `static_checks` |
| 2 Invariants | Hermiticity of Hamiltonians and observables; unitarity of declared unitaries; **particle-number conservation** and **spin symmetry** where the ansatz or problem claims them (exact checks on small sizes: the generator commutes with N and S_z); declared symmetries commute | `qstudio_verify` (exact operators) |
| 3 Numerical | exact diagonalization up to a size limit (default 14 qubits; reported as "not available" above it); convergence tests; property assertions; comparison with the spec's reference; existing Verify/assertions | MENOS / numpy |
| 4 Experimental (after execution) | shot-variance estimate (binomial/multinomial CI); repeat-run consistency (two seeds); noise sensitivity on the profile noise model; mitigation sanity (the mitigated rehearsal agrees with ideal within its stated uncertainty, else the mitigation is flagged) | S8 |

- **Gates are code.** Aiden's critiques become proposals; once accepted, they become deterministic tests stored with the spec (`acceptance`).
- **Drift-injection suite** (`tests/middleware/test_drift_injection.py`). Each fault class is injected into a corpus of workflows:
  - frozen-core flag flipped;
  - an electron dropped;
  - a geometry coordinate or fingerprint changed;
  - Hamiltonian terms swapped or a sign flipped;
  - symmetry broken (a non-conserving gate in a conserving ansatz);
  - the wrong parameter count bound;
  - a locked constraint silently changed;
  - the Trotter order or time step changed;
  - the objective sense flipped (optimization).

  Catch rate per class goes to `docs/middleware/VERIFICATION.md`. **Target: 100 %. Any miss is listed and the gate is fixed, never hidden.**

## 5. S9: provenance bundles

- **`ProvenanceBundle`:** a `manifest.json` with SHA-256 of the spec version, workflow/IR, generated code, compiled circuits (QPY), the profile snapshot, recipe and RunPolicy, backend job metadata (**no secrets**: credentials are removed by type, and a test scans bundles), raw results, mitigated results, diagnostics, gate reports, Aiden proposals and approvals, library and model versions, and seeds.
- **Storage:** content-addressed objects plus a `provenance` row per run. Hashes are verified on every read, and tampering is reported (a test flips one byte).
- **Export:** one archive (`.qsbundle`, zip plus manifest). There is an optional detached **Ed25519** signature with a project key from `QSTUDIO_PROVENANCE_SIGNING_KEY` (never stored; the procedure is documented); `cryptography` is already locked.
- **Re-run exactly** reproduces from the bundle. Simulators with seeds must match bit for bit. Hardware states what is compared instead: distributions within a CI, and the same compiled circuit hash.

## 6. Device Profiles

- **Snapshot:** per backend, `{source, fetched_at, calibration_date, qubits[{T1, T2, readout_error, prob_meas0_prep1, prob_meas1_prep0, frequency?}], gates[{name, qubits, error, duration}], coupling_map, basis_gates, dt, timing_constraints, unavailable: [fields]}`. It is content-hashed, versioned and org-scoped where the backend is org-specific. Absent fields go in `unavailable`, never guessed.
- **Sources:**
  - **Recorded:** the 69 `qiskit_ibm_runtime.fake_provider` devices (IBM's recorded calibrations, ledger row 10), recorded into `tests/fixtures/device_profiles/`. These are IBM-published data, not our guesses.
  - **Live:** `IBMBackend.target` / `properties()` reads. These need your IBM token and approval (Q4). Reading calibration costs no QPU time.
- **Noise model:** built from the snapshot with `NoiseModel.from_backend`'s semantics: depolarizing plus thermal relaxation, delay relaxation and single-qubit readout. The UI and docs **state what it omits**: crosstalk/ZZ, coherent errors, leakage, correlated readout and drift (ledger row 11).
- **Drift:** consecutive snapshots are diffed. The relative change per field is flagged past `thresholds.drift_flag_rel`. Dependent compile, prediction and check caches are invalidated (stale marks), because cache keys now include the snapshot hash. Charts show only the real snapshots.
- **Scores:** "prediction vs real" scores are shown **only** from real comparisons. Until those exist, the page says "no comparison data yet".
- **Extension point:** `PulseData` is an empty, documented interface for future pulse-level partners. It is not implemented.

## 7. S4–S6, S8: error-aware compile and error control (circuit level)

### 7.1 Recipes and the capability matrix

| Technique | Simulator (ideal) | Simulator (profile noise) | IBM hardware (runtime 0.50.0) | Evidence |
|---|---|---|---|---|
| Error-aware layout (our cost: Σ readout error on measured qubits + Σ 2q error on mapped edges + routing SWAPs × 2q error), compared with `VF2PostLayout` and SABRE | n/a | ✓ (ours) | ✓ (ours, transpile before submit) | A (3) |
| Gate optimization | ✓ (level 1–3) | ✓ | ✓ | A |
| Dynamical decoupling | n/a | **unsupported: no benefit is modelled** (noise model lacks coherent/ZZ noise; ledger 11) | ✓ provider-native (`options.dynamical_decoupling`), our `PadDynamicalDecoupling` pass as a cross-check when durations exist | A (2, 2a, 9) |
| Readout mitigation: distributions | n/a | ✓ ours (tensored local calibration; M3-style subspace solve for larger registers) | ✓ ours (Sampler has no resilience options) | A (5, 9) |
| Readout mitigation: expectation values | n/a | ✓ ours | ✓ provider TREX (`resilience.measure_mitigation`) | A (6, 9) |
| Pauli twirling (optional) | n/a | ✓ ours (`pauli_twirl_2q_gates`, seeded) | ✓ provider (`options.twirling`) | A (8) |
| ZNE (optional) | n/a | ✓ ours (global and local gate folding, Richardson / linear) | ✓ provider (Estimator `zne`) | A (7) |
| Pulse-level control | ✗ out of scope | ✗ | ✗ | ledger §3 |

- **Defaults** (Auto, no AI): error-aware layout, level-3 optimization, readout mitigation on noisy and hardware classes, and DD on hardware when timing data exist. Twirling and ZNE are **off**, and enabled only by recipe or by an approved proposal. Their overhead is shown in shots and Batteries.
- **Calibration shots** for our readout mitigation are metered and shown in the cost gate.

### 7.2 S6: predictive bounds

- **Point estimate.** P̂ = Π_g (1 − ε_g) · Π_q∈measured (1 − ε_ro,q) · Π_q exp(−t_idle,q / T1,q) · exp(−t_idle,q / T2,q). Errors come from the snapshot; idle times come from the scheduled circuit when durations exist (else that term is "not available").
- **Stated assumption:** independent, Markovian errors.
- **Interval.** An **empirical** interval from the predictor's measured residuals: P̂ against the density-matrix fidelity under the profile noise model, on a calibration corpus (benchmark circuits ≤ 12 qubits, plus Hellinger fidelity of distributions). It widens once real comparisons exist.
- **Warning shown:** "correlated and non-Markovian errors make real results deviate". The predictor's measured calibration error is published in `BENCHMARKS.md`.
- **Uses:** warn or block when the target is unreachable (mode-dependent); choose among recipes; feed the cost gate.

### 7.3 Multi-objective cost

Score = Σ wᵢ · termᵢ over depth, two-qubit count, estimated error (1 − P̂), estimated runtime/queue cost, and estimated variance (shots needed for the target precision, including the mitigation overhead). Weights come from the RunPolicy. The comparison table shows every term for every candidate.

Approximate compression uses the constraint form: minimize cost **subject to** the observable's error ≤ the spec tolerance, verified on the simulator. It is never silent, and its error figure goes into the spec and provenance.

### 7.4 Honest limits (docs and UI)

- No pulse access.
- Mitigation trades bias for variance and shots.
- Gains are workload-dependent.
- DD and twirling gains are not demonstrable on the simulator.
- Every improvement claim comes from **our** raw-vs-mitigated-vs-ideal rehearsals on the same circuit; no external number is ever quoted.

## 8. S2/S3 gaps and the transpile cache

- **Reuse** the DataLoader and the `approximate` compiler. **Add:**
  - the S2 stage's automatic choice among angle / amplitude / MPS loading, with a depth-vs-fidelity table measured on MENOS;
  - S3 driven by the spec tolerance;
  - every approximation's verified error in spec and provenance.
- **Template-level transpile cache.** Hash static sub-circuits (the parameter-free blocks of a fragment) together with the target and snapshot. Cache their transpiled forms across runs and parameter updates. Correctness test: a cached block equals a fresh transpile up to global phase and layout (`Operator.equiv`). Measure the speed-up on the variational templates.

## 9. Aiden: awareness, enhancements, honesty

- **Awareness pack** (`agents/middleware/`): stage, spec-pack, tier, recipe, profile-field and capability-matrix descriptions as JSON, plus an **agent guide** with the answer contract:
  - cite the run, spec version and provenance hash for every number;
  - report the verification status;
  - label estimates as estimates;
  - say "not supported" or "not available";
  - never edit locked fields.

  No competitor names. Loaded **only** on middleware questions (by retrieval), so the Phase 2.1 budgets hold.
- **Capabilities behind the gateway:**
  - spec drafting (a draft for approval);
  - verification support (proposed assertions and tests; plain-language failure explanation plus a fix proposal from the structured failure);
  - recipe tailoring (from profile, rehearsals and similar past runs; each card shows evidence, Δcost and Δquality with uncertainty);
  - the existing shots and optimizer cards;
  - grounded result explanation (the Phase 2.1 numeric guard).

  All of it goes through change cards and approval. No auto-apply on hardware.
- **A/B harness** (`evals/middleware/`). The benchmark set:
  - VQE H₂ (chemistry pack, ED reference);
  - QAOA MaxCut (n ≤ 10, brute-force optimum);
  - Grover (n = 4–5);
  - a Trotterized 4-site TFIM evolution (expm reference);
  - QFT-based phase estimation.

  For each, Auto versus Aiden-enhanced on the profile noise models of recorded snapshots. Measured: estimated cost, executions and shots, error vs exact, compiled depth and two-qubit count, and proposal acceptance. Results go to `AIDEN_VS_AUTO.md`, including the losses.
- **Enabling rule:** a proposal type is enabled for a workflow class only if it **beats Auto by the stated margin** (Q9). Otherwise it is disabled, and the card never shows for that class.
- **Budgets:** the Phase 2.1 request and token budgets are kept, and this phase's tasks are added to `evals/aiden` and enforced in CI.
- **Refusals:** pulse control and hardware recalibration are refused, citing the capability matrix.

## 10. UI (minimal, honest)

- **Run page:** the stepper shows S0–S9 with real status, ms and cache hits. It replaces the six-stage stepper; Build, Validate and Debug checks map to S0/S1 (Q7).
  - The Checks report gains tiers 1–4, spec lock status and exact-field failures.
  - A new **Error Control** panel shows the recipe, each technique's overhead and estimated benefit, P̂ with its interval and assumptions, and, after execution, raw vs mitigated with uncertainty.
- **Specification panel** in the workflow: lock state, version history and diff, pack form plus JSON view, locked-field badges on nodes, and the approval dialog with the invalidation tree.
- **Device Profiles page:** snapshots per backend, real drift charts, the noise-model summary with its omissions, and "no data" states.
- **Provenance tab** per run: the manifest, hash verification status and export.
- **Aiden:** proposal cards, the grounded explanation in the Checks report, and the settings page. Nothing else.
- **Both themes, keyboard-only.** An end-to-end matrix asserts there are no dead controls.
- **Competitor-name CI check** (`scripts/check_banned_names.py`). It scans every text file in the repository, so frontend strings, API errors, Aiden's prompts, tools and knowledge pack, emails and the published docs. The names are in `config/banned_names.yaml`; exemptions, each with a reason, are in `config/banned_names_exemptions.yaml`, and an exempt doc must be excluded from the docs site.

## 11. Metering, security, reliability

- **Metering:** overheads (calibration shots, twirling randomizations, ZNE noise factors) go into the Battery estimate and the ledger, and the cost gate shows them.
- **Security:**
  - no secrets in specs, profiles, bundles or logs (a scanner test);
  - org isolation for specs, profiles, bundles and caches (keys include the org);
  - provider adapters get retries, cancellation, a capability matrix and recorded-fixture contract tests.
- **Failure injection:** kill a stage mid-run, corrupt a cache entry (hash mismatch, then recompute), use a stale snapshot (refused or flagged). Each must show clean recovery.
- **Performance budget (to approve, Q3):** Auto's added latency before execution is at most **1.5 s p95** for circuits up to 20 qubits on simulators with a cold cache (excluding Tier-3 exact diagonalization above 10 qubits, which is reported separately), and at most **200 ms p95** on a warm cache. Measured and recorded in `BENCHMARKS.md`.

## 12. Test plan

| Area | Tests |
|---|---|
| Stage contract | Property tests (pre- and post-conditions, idempotence, cache keys), no silent skips, modes (observe never blocks; enforce blocks) |
| Spec | Lock, version, refuse in-place edits, refuse Aiden or automated writes, invalidation tree vs lineage, pack schemas, auto-derivation |
| Gates | Each tier on positive and negative cases; **the drift-injection suite with published catch rates** |
| Profiles | Ingest from fixtures, unavailable fields, noise-model build, drift and cache invalidation |
| Control | Layout cost vs VF2PostLayout; DD pass requires timing; readout mitigation unbiasing on the noise model (raw vs mitigated vs ideal); twirling and ZNE overhead accounting; provider-option mapping against runtime 0.50.0's option classes (recorded) |
| Bounds | Predictor residuals on the calibration corpus; interval coverage |
| Provenance | Completeness, tamper detection, export and import, exact re-run (seeded simulator), signature verify |
| Aiden | Awareness retrieval, proposals through approval, A/B report generation, disabled-type enforcement, budgets |
| UI | Stepper states, panels, empty states, keyboard and themes; e2e "no dead controls" |
| Regression | All earlier acceptance, production gate and security tests; golden IR unchanged |

## 13. Milestones

M0 is this plan, the ledger and approval. Then M1 to M10:

| M | Content | Exit |
|---|---|---|
| M1 | Stage framework, RunPolicy, modes, spans, failure routing, server-side stale marks; `pipeline.py` re-hosted; all run paths through it | Contract tests; Phase 1.9 behaviour unchanged |
| M2 | Spec engine and four packs, locks, versions, approval with the invalidation tree | Lock tests |
| M3 | Tiers 1–4 and the drift-injection suite | `VERIFICATION.md` with catch rates |
| M4 | Provenance bundles, export, signing, exact re-run | Tamper and re-run tests |
| M5 | Device Profiles from recorded fixtures, noise models, drift | Fixture tests |
| M6 | Error-aware layout, readout mitigation, DD (hardware), optional twirling and ZNE, capability matrix | Rehearsal tests |
| M7 | Predictive bounds, multi-objective cost, rehearsal benchmarks | `BENCHMARKS.md` |
| M8 | S2/S3 gaps, transpile cache | Correctness and speed-up |
| M9 | Aiden awareness, proposals, A/B harness | `AIDEN_VS_AUTO.md` |
| M10 | UI, metering, hardening, docs | E2E matrix, failure injection |

Priorities as briefed: P0 is M1, M2, M3 and M4 with the Run-page stepper; P1 is M5, M6 and M7; P2 is M8; P3 is M9. P4 is optional (e.g. information-gain shot allocation), only after classical allocation baselines exist.

## 14. Questions

- **Q1:** The dossiers are not in `docs/research/`. Please add the two dossiers there. Until then the ledger rests on your §1 notes and primary sources. Nothing depends on the dossiers' claims.
- **Q2:** Readout mitigation. My recommendation is **Studio's own implementation** (tensored local calibration, and an M3-style subspace solve, both from the published papers), with no new dependency. The alternative is to add `mthree` 3.0.0 (Apache-2.0, untested on Qiskit 2.5.2; adds cython, runningman, orjson, psutil) as the implementation or as a dev-only cross-check. Which?
- **Q3:** Approve the performance budget: ≤ 1.5 s p95 cold, ≤ 200 ms p95 warm, excluding large exact diagonalization.
- **Q4:** Device Profiles. May I record **live calibration data** (`target` / `properties()`, no QPU time, no cost) from IBM with your token, once, for fixtures? Otherwise I use only the IBM-published `fake_provider` snapshots.
- **Q5:** Modes. New stages default to `observe`. The existing Phase 1.9 blocks (validation, assertions, transpile equivalence, cost) keep blocking as today. Confirm.
- **Q6:** Run paths. `checks: false`, the CLI and `/rerun` will go through the middleware. In `observe` nothing new blocks them. Confirm.
- **Q7:** The Run page's six-stage stepper becomes S0–S9 (Build, Validate and Debug checks fold into S0/S1). Confirm.
- **Q8:** The competitor-name check list. I propose the two companies' names and their product names as they appear in the brief and the ledger (now kept in `config/banned_names.yaml`). Add any others.
- **Q9:** The A/B "stated margin" to enable a proposal type. I propose ≥ 5 % relative improvement in the class's primary metric (error vs exact, or cost at equal error), with non-overlapping 95 % CIs across ≥ 5 seeds, and no cost increase unless the card says so. Confirm or set yours.
- **Q10:** Legal review. The techniques in the ledger §4 stay **off by default** until a lawyer looks at them. This is not legal advice. Confirm.
- **Q11:** Signing. An optional Ed25519 detached signature with `QSTUDIO_PROVENANCE_SIGNING_KEY` from the environment. Confirm the algorithm and the variable name.

## 15. Decisions (2026-11-04)

The plan is approved with these conditions and answers. Where one conflicts with the brief, the stricter rule wins.

**Conditions for everything**

- **C1, migrate safely.** The old six-stage pipeline keeps working behind its own flag (`QSTUDIO_PIPELINE=legacy`). Golden-run equivalence tests run every template and a replay of past runs through both; the build output, compile output, check verdicts and results must be identical. Stages migrate one per commit, each revertable by a flag. Old code is deleted only after two consecutive green milestones and approval.
- **C2, promotion** (observe → warn → enforce, per stage, only with approval). All tests pass; zero false positives on the template suite and a replay of at least the 200 most recent past runs (or all, if fewer); overhead within Q3; for verification tiers, a published drift-injection catch rate that meets the tier's target; one stage per commit with a one-line revert.
- **C3, test data.** Calibration snapshots shipped with the SDK's fake backends, labelled "snapshot shipped with the SDK, not live". Live-captured fixtures only under Q4. Every fixture records source, date and sanitization, and never holds credentials or account identifiers.
- **C4, honest benefits.** Where the simulator cannot show a benefit (DD, twirling), the UI and docs say "benefit not measured in Studio; supported by published literature" and show no number. Correctness (meaning unchanged) is still tested on the simulator.
- **C5, bugs.** Each milestone ends with full CI green, a runnable demo script, a short known-issues report, and no open P0/P1.

**Answers**

| Q | Decision |
|---|---|
| Q1 | The user adds the dossiers later; don't wait. When they arrive, check them against the ledger and add new findings as ledger rows. No claim in them is a fact |
| Q2 | Own readout mitigation, no new dependency: per-qubit confusion matrices combined as a tensored model; matrix-free constrained least squares (non-negative, normalized) over observed bitstrings; propagated uncertainty and stated assumptions; a correlated-readout warning; defined behaviour at the qubit limits. `mthree` only as a dev-only cross-check, if it installs cleanly and its licence is verified |
| Q3 | At most 1.5 s added before a simulator run starts (0.2 s cached), p95 over the template suite on the development laptop. Never skip a check to meet it: show progress and record the overhead. Size-limited checks say "skipped: system too large (limit N qubits)". No budget for real hardware. Numbers in `BENCHMARKS.md`; regressions fail CI |
| Q4 | Yes, once: one read-only calibration/target call for at most three backends, no jobs, no QPU time (confirmed from current provider docs first). Token only via the SDK's documented env var, set for that one command. Stored as a sanitized fixture. Otherwise, SDK snapshots only |
| Q5 | New stages start in `observe`; existing checks keep blocking exactly as today |
| Q6 | Re-runs, CLI and checks-off runs go through the pipeline. Checks-off runs record their check stages as "skipped by user setting", are never labelled "Verified", cannot use verification-dependent Aiden proposals, and say so in provenance. Real-hardware runs always run the Tier-1 and Tier-2 checks |
| Q7 | Ten stages, grouped Prepare (S0–S1) · Optimize (S2–S6) · Execute (S7–S8) · Record (S9); narrow screens show the groups, expandable. Real status, timing and cache hit; nothing shows "done" without having run |
| Q8 | Banned in user-visible text (case-insensitive, word boundary): a list kept in `config/banned_names.yaml`, with one reviewed exemptions list (research docs, the ledger, internal plans, test fixtures). Academic citations allowed in reference lists, product names not in prose |
| Q9 | Defaults in config, to confirm after measuring variance: ≥ 10 % relative improvement with a paired 95 % bootstrap CI excluding zero; never violates the spec tolerance; worse than baseline in ≤ 5 % of paired runs; ≥ 30 paired runs per workflow class; re-evaluated on profile, model or recipe change. All results in `AIDEN_VS_AUTO.md` |
| Q10 | Flagged techniques off by default and excluded from release builds until legal review; each listed in the gap register; the Auto Pipeline's value verified without them |
| Q11 | Ed25519 via `cryptography`; `QSTUDIO_PROVENANCE_SIGNING_KEY` (base64 private key), `QSTUDIO_PROVENANCE_SIGNING_KEY_ID`, `QSTUDIO_PROVENANCE_VERIFY_KEYS` (JSON key id → public key). RFC 8785 canonical manifest, sign its hash, record key id, algorithm and time. Unsigned bundles say "unsigned"; verification fails closed |

**Also decided:** ZNE is Studio's own, optional and off by default, with a simulator test under a known noise-scaling model reported honestly; Pauli twirling optional and off; chemistry references are exact diagonalization only (FCI, HF or CCSD from a package report "not available").

## 16. As built (M1–M10, 2026-11-04)

The user asked for every milestone to be built without stopping between them. Each section below states what was built and how it was verified, and the known issues follow. Nothing was promoted from observe, no legacy code was deleted, and no hardware, credential or live calibration was used.

| M | Built | Verified by |
|---|---|---|
| M1 | `qstudio_middleware` (stage contract, RunPolicy from `config/middleware.yaml`, engine with modes, spans, cache, failure routing); the six Phase 1.9 steps hosted as stages S0–S9 (`run_stages.py`); every run path through it (checks on, checks off, re-runs, resumes, comparisons, data sweeps, workflow jobs); `QSTUDIO_PIPELINE=legacy` revert path; server-side stale marks; the ten-stage stepper in four groups | contract and property tests; golden-run equivalence on every quantum template plus one physics template (all physics templates with `QSTUDIO_EQUIVALENCE_PHYSICS=1`); a replay of past runs (`scripts/middleware_equivalence.py --replay`); `scripts/demo_m1.py` |
| M2 | the spec engine (`spec.py`: four packs, deterministic derivation, lock checks, change rules), versioned specs with approval and the invalidation tree (`specs.py`), S0 lock checks | `test_spec_engine.py`, `test_specs_api.py` (Aiden and automation refused) |
| M3 | tiers 1–3 before a run (`gates.py`), tier 4 after it (`post.py`), the drift-injection suite | `VERIFICATION.md`: every injected fault caught; `test_gates_post.py`, `test_drift_injection.py` |
| M4 | provenance bundles (RFC 8785, Ed25519, fail-closed verification, deterministic export, exact re-run from a bundle) | `test_provenance.py`, `test_provenance_api.py` |
| M5 | Device Profiles from the SDK's calibration snapshots, noise models, drift, the profile store and API; the snapshot hash in the checks cache key | `test_device_profiles.py`, `test_profiles_api.py`; `DEVICE_PROFILES.md` |
| M6 | error control (`control/`: readout mitigation, ZNE, twirling, DD, error-aware layout, the capability matrix); S5 recipe per backend class; a readout-mitigated copy in S8 for the calibrated simulator | `test_error_control.py`; `ERROR_CONTROL.md` (ZNE measured, including where it does not help) |
| M7 | S6 predictive bounds (`bounds.py`) with an empirical band and the multi-objective cost terms | `bench/middleware/predictor.py`; `BENCHMARKS.md` |
| M8 | S2 data-loading table, S3 compression from a spec tolerance; the compile cache measured (a sub-circuit cache not built, with why) | `test_gates_post.py`; `bench/middleware/compile_cache.py` |
| M9 | Aiden's middleware awareness (only for middleware questions), the A/B harness and the Q9 gate on proposal cards | `test_middleware_awareness.py`, `test_aiden_ab.py`; `AIDEN_VS_AUTO.md` |
| M10 | the Run page's stage details, provenance panel, spec panel and Device Profiles panel; the competitor-name check; secret scans on specs and bundles; failure injection | frontend tests; `scripts/check_banned_names.py`; `test_middleware_paths.py` |

**Decisions taken while building (please confirm):**

- **Real hardware and checks off.** A checks-off request on a QPU becomes a checked run (`checks_forced` in the response), under either host. Re-runs, comparisons, data sweeps, resumes and jobs on a QPU run their gates first, and a group never half-starts.
- **Hosting.** The stage objects call the Phase 1.9 code; no logic moved. Per-stage migration commits happen when a stage's logic is rewritten. The flag reverts the whole host.
- **The checks report is unchanged** (`runs.checks`, version 2). The new report is `runs.middleware`, and S8's is `runs.middleware_post`, written when the run ends.
- **Readout mitigation on the simulator.** Calibration shots are sampled at the device's reported readout error on the physical qubits the program measured. The noise model applies the same data, so the result is a rehearsal, not a hardware calibration.
- **Exempt docs are kept off the published site.** The evidence ledger and the research folder are excluded, and two lines in older plans were reworded.
- **The A/B gate.** It applies to the product. The Phase 2.1 card tests turn it off (`QSTUDIO_AIDEN_AB_GATE=off`) because they test how cards are computed, not whether they are shown.

**Fixed after M10 (2026-11-04):**

- The hardware executor now receives the recipe's provider options (`provider_options` on the run's conditions →
  `Sampler(options=…)`). S5 records them in `observe` and passes them once promoted (ERROR_CONTROL.md).
- VQE and QAOA loops on `aer_calibrated` no longer run out of memory: the expectation path measured every qubit
  of the device-wide compile, so the simulator could not drop the idle ones. It now measures only the
  observable's qubits (vqe-h2: 434 MB peak, −1.789 Ha under the device's noise; other backends unchanged).
- The equivalence replay leaves out multiphysics solves unless `--physics` is given, and it cancels a run that
  runs past `--run-timeout` instead of comparing a half-finished record.

**Final verification (2026-11-04, after the fixes above):**

- Unit suite: 3,506 passed (131 skipped); schema and generated-docs checks pass. Slow suite: 261 passed.
- Golden equivalence, templates: 54 of 54 identical on both hosts.
- Replay of past runs (`~/.qstudio/runs.db`, read-only, 187 runs): 120 identical; 29 differed only in MENOS's
  measured times (now ignored by the comparison); 28 multiphysics solves left out (`--physics`); 10 cancelled at the
  300 s limit while the machine was shared. No run differed in its build, checks, events or results.
- Physics equivalence: every `mp-*` template identical except `mp-heater-placement`, whose legacy run (a placement
  sweep) did not finish within an hour on a shared machine and was cancelled, so it was not compared. To re-run it
  alone: `QSTUDIO_EQUIVALENCE_PHYSICS=1 uv run pytest tests/acceptance/test_middleware_equivalence.py -m slow -k mp-heater-placement`.
- Promotion evidence ([PROMOTION.md](PROMOTION.md)): 50 template runs, none blocked by any stage; S1's 5 warnings
  are the existing "checked at run time" note on late-bound stages. S2, S3 and S5 never applied on these
  simulators, so there is no evidence for promoting them yet. Nothing was promoted.

**Known issues (none P0/P1):**

- **P2:** none open.
- **P3:**
  - P̂ is conservative and very pessimistic on deep circuits (QFT: residual up to +0.36). The band shows this, and real comparisons will refine it.
  - Device-profile drift between SDK snapshots cannot happen until the SDK is upgraded, so the drift path is tested with a synthetic change.
  - The physics templates are excluded from the speed benchmark, and only one of them is in the default equivalence set: they are slow classical solvers.
