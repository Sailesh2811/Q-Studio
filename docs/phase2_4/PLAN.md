# Phase 2.4 plan: close out 2.3 · quantum error correction · Node Forge

> **Not in this release.** This plan was never approved or built: **quantum error correction (QEC) and Node Forge do not exist** in Qaulium Studio. Only Part 0 (closing out Phase 2.3) was done. Kept as a design record. What ships: [What is in this release](/guide/status).

Status: **draft for approval** (2026-11-04). Nothing beyond Part 0 is built until you approve this plan.
Branch `phase2-4` in its own worktree (`../qstudio-p24`); evidence in [EVIDENCE_LEDGER.md](EVIDENCE_LEDGER.md)
(rows cited as `L#`). Phase 2.3 is the base: [middleware plan](../middleware/PLAN.md).

## 0. Part 0: coexistence and the Phase 2.3 hand-off

### 0.1 Isolation (done)

| What | How |
|---|---|
| Worktree | `/home/hari/QauliumAI/Development/Studio/qstudio-p24`, branch `phase2-4`. No other branch or working tree was checked out, reset, stashed, cleaned or rebased |
| Base | `cff481d` (the tip of `phase2-3`), **not** `d453ec2`: it adds today's three fixes you asked for on your servers (database drift repair `1e462b0`, `scripts/dev.sh` `d2ce290`, "Continue as the local user" `cff481d`). `d453ec2` is its ancestor, so the chain stays `phase2-2 → phase2-3 → phase2-4` |
| Python | its own `.venv` in the worktree (`uv sync --offline`, 1.3 GB; packages are hard-linked from the uv cache) |
| Data | `~/.qstudio-p24/` for everything this phase starts (databases, objects, temp files; `TMPDIR` points there, not at the RAM disk `/tmp`). Your `~/.qstudio/runs.db` is only ever opened **read-only** (the replays) |
| Ports | anything started picks a free port above 8790 and checks it first; your :8000/:3000 and the demo :8765/:3765 are never touched |
| Heavy jobs | one at a time, `nice -n 10`, `OMP_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=1`, `QSTUDIO_MENOS_THREADS=2`, and each waits until the 1-minute load is below 6 (`~/.qstudio-p24/compare/chain.sh`) |
| Docker | nothing started; no prune; no Compose project yet (if Part B needs one: project `qs24`, its own network and volumes) |
| Remote | no push, no merge, no remote operation |

### 0.2 Promotions (§0.3.1 of the brief)

| Stage | Now | Done |
|---|---|---|
| S0 spec | **warn** | `2f4ae05` |
| S1 gates | **warn**; the "checked at run time" note on a late-bound stage is **info** (checks report and run log), not a warning | `2f4ae05` |
| S4 compile, S6 bounds | observe → warn **after** the missing comparisons finish with zero differences (§0.3) | pending |
| S2, S3, S5 | observe until exercised on recorded hardware fixtures | — |
| enforce | only after ≥ 200 runs (or two weeks) in warn with zero false positives, your approval, and a one-line revert (`config/middleware.yaml`) | — |

Tests: `test_the_shipped_policy_matches_the_approved_promotions`; the A/B gate's production default is on and only the
Phase 2.1 card tests turn it off (`tests/unit/test_ab_gate_default.py`); a forced QPU run runs S0/S1 on a good graph.

### 0.3 The missing comparisons (running)

`~/.qstudio-p24/compare/chain.sh`, one job at a time on a quiet machine:

1. `mp-heater-placement`, old vs new host, time limit 4 h.
2. The **11** runs cancelled at the 300 s limit (10 cancellations; the IDs come from matching the replay's records to
   your database by graph, and two past runs share a graph), time limit 1 h each.
3. The **28** multiphysics runs (`--physics-only`), time limit 4 h each.

Each writes a per-run report (`--report`). Results go to [PROMOTION.md](../middleware/PROMOTION.md); any difference in
build, checks, events or results is a bug, fixed before S4/S6 move to warn.

### 0.4 Merge readiness

At the end: `docs/phase2_4/MERGE_READINESS.md` with the branch chain, a dry-run merge into a temporary branch, test
results, and the commands for you to run. No push or merge by me or by Aiden.

## Part A: quantum error correction

### A1. Purpose and limits (shown in the docs and the UI)

- Make QEC **runnable and measurable** in Studio, on simulators first; let Aiden say, with numbers, whether detection
  or correction helps a workload on a device profile; small hardware demonstrations only with your approval and a cap.
- Said plainly: fault-tolerant QEC needs far more qubits and lower error rates than most cloud devices offer; at
  small scale a code can do **worse** than no encoding; cloud devices give **post-processed decoding only**
  (feed-forward only where the backend supports dynamic circuits, L-ibm).
- **Out of scope, refused with the reason:** compiling algorithms into fault-tolerant logical circuits (logical gate
  synthesis, magic-state distillation, lattice surgery).

### A2. Components (built and verified by us; Aiden does not author these)

New library category **Error correction**.

| Node | Type | What |
|---|---|---|
| `qec_code` | classical (data) | a code as stabilizer generators + logical operators; computes n, k, d (brute force, small codes) |
| `qec_encode` | circuit block | encoding circuit for a code |
| `qec_syndrome_round` | circuit block | one round of syndrome extraction (ancillas; flag qubits where the code needs them) |
| `qec_logical_measure` | circuit block | logical measurement |
| `qec_memory_experiment` | subroutine | R rounds + detectors + observables → a detector error model |
| `qec_decode_lookup` | classical | lookup-table decoder (small codes) |
| `qec_decode_matching` | classical | minimum-weight perfect matching (repetition, surface) |
| `qec_metrics` | classical | logical error per round with Wilson interval, the unencoded baseline, sweeps, overhead |

- **Tier 1:** repetition code (bit- and phase-flip, d = 3, 5, 7); [[4,2,2]] detection code (Vaidman, Goldenberg,
  Wiesner 1996); Steane [[7,1,3]] (Steane 1996); rotated surface-code memory d = 3, 5 (Horsman et al. 2012 for the
  layout; simulation only). Citations in L-codes.
- **Tier 2 (Experimental until tests pass):** Shor [[9,1,3]] and other small codes.
- **Simulation.** MENOS cannot run these circuits: it routes reset, mid-circuit measurement and classical control to
  Aer (`menos_backend.py` `unsupported()`), and has no detector annotations (L-menos). The proposal: **Stim** for
  noisy stabilizer sampling with detectors, run in-process in its own worker queue, and Aer's `stabilizer` method as
  the independent cross-check (A3; it runs noisy Clifford circuits with reset and mid-circuit measurement, L-aer).
  Both candidates are Apache-2.0 and run on the pinned numpy/scipy (L-stim, L-pymatching, L-spike; licence review
  in the ledger).
- **Decoding:** **PyMatching** for matching; our own lookup decoder; union-find not in this phase (L-uf).
  Decoding is post-processing; a capability matrix says which backends support dynamic circuits (L-ibm).
- **Noise:** generic circuit-level noise with parameter p (threshold studies), and device-profile noise built from
  **only** what the provider reports (Phase 2.3 profiles: gate errors, readout, T1/T2 idle). Correlated and
  non-Markovian errors are not modelled, and the UI says so.
- **Metrics:** logical error per round with Wilson intervals; the **unencoded baseline at the same physical error rate
  and the same physical-qubit and depth budget**; pseudo-threshold and threshold-crossing estimates from sweeps over p
  and d; overhead (qubits, depth, shots, Batteries). Every result carries provenance (spec, code, noise model, seeds,
  versions; Phase 2.3 signed manifests).

### A3. Verification (deterministic)

- **Validity:** stabilizers commute; logical operators commute with the stabilizers and anticommute pairwise as they
  must; the computed distance equals the documented one (L-codes); the noiseless encoded state has every stabilizer at +1.
- **Correctability:** for d = 3 codes, every single-qubit error is corrected (noiseless syndrome).
- **Analytic:** d = 3 repetition code, independent bit flips p on data qubits, perfect syndrome:
  P_L = 3p²(1−p) + p³ within a binomial tolerance (L-rep); further closed forms where derivable (d = 5: Σ_{k≥3} C(5,k) pᵏ(1−p)^{5−k}).
- **Qualitative:** logical error falls with distance below the observed crossing and rises above it; the crossing is
  compared with published values **with wide tolerance**: the literature gives a range, 0.57 % to "about 1 %"
  depending on the noise model (L-thr), so no single number is quoted or hard-coded.
- **Drift injection:** a swapped stabilizer, a broken logical operator, a wrong detector, an off-by-one round; the
  catch rate is published, as in Phase 2.3.
- **Cross-check:** a memory experiment's logical error rate from Stim vs from Aer's stabilizer method on the same
  noise (independent implementations).

### A4. Aiden's QEC capabilities (through AidenGateway; approvals as in Phase 2.1)

1. **Advisor:** for a workflow and a device profile, three options: nothing; mitigation (Phase 2.3 recipes);
   detection/correction with a candidate code. Each shows qubits, depth, shots, Batteries, the **estimated** error with
   assumptions and interval, feasibility (qubits, connectivity, dynamic circuits), and the reason when QEC would not help.
2. **Workflow builder:** a memory experiment, error-detected state preparation, small Clifford protection, as a
   **draft for approval**.
3. **Parameter proposals:** distance, rounds, decoder, noise model, under a cost cap, as change cards with evidence.
4. **Grounded explanation** of results from provenance (the numeric-faithfulness guard applies).

- **A/B:** a QEC recommendation type is enabled for a workflow class only if, on the benchmark set with paired runs,
  it beats the baseline by the configured margin with an interval excluding zero (Phase 2.3 gate). Otherwise Aiden
  shows the evidence and does not recommend.
- **No auto-apply.** QEC on real hardware needs approval of the estimated cost and a cap; simulator rehearsal first.

## Part B: Node Forge

### B1. When it applies

A deterministic **gap check** first: manifests (id, label, tags, category, port types), and a small local text index
(`assistant/retrieval.py` `TextIndex`; no embedding service). If a node fits, it is offered instead. Authoring starts
only when nothing matches, or when you insist with a reason. Entry point: the node library's empty-search state
("No matching node. Create with Aiden") when Aiden is enabled (`component-palette.tsx`). No chat.

### B2. The pipeline (spec first, tests first, gates decide)

1. **Node Spec**, approved by you before any code exists: type, name, category, typed ports with units, parameter
   JSON Schema, `is_unitary`, modifiers, resource estimate, determinism, citations, acceptance tests.
2. **Frozen tests**, generated from the spec and content-hashed before implementation: equivalence against a
   reference (matrix or circuit), truth tables, analytic expectations, property tests (unitarity, Hermiticity,
   symmetry, scaling), metamorphic tests, boundary and invalid cases, cross-checks against an allowed reference
   library. The implementation step cannot change them (hash checked at every gate).
3. **Implementation** by Aiden through the gateway: deterministic scaffolding (manifest, ports, docs), the model only
   for the logic; at most three repairs, each judged only by the frozen tests; hard token, time and Battery caps,
   previewed first.
4. **Static gates:** an AST allow-list (no `os`, `subprocess`, `socket`, `eval`, `exec`, dynamic import, file access,
   network), a dependency allow-list, size/complexity limits, the secret scan, lint and type check, provenance (model,
   version, prompt hash, inputs, date).
5. **Sandbox:** a container with no network, a read-only filesystem but a temp directory, CPU/memory/time limits; the
   frozen tests run there; a determinism check; declared vs measured resources. Built on the existing sandbox
   (`sandbox.py`: network none, capabilities dropped, read-only root, uid 65534). **Needs Docker: see question Q2.**
6. **Studio Verify:** unitary/assertion checks and the Phase 2.3 tiers.
7. **Draft** in your private draft channel, labelled "AI-generated, unverified" until every gate passes, then
   "Verified draft"; a review page (spec, tests, results, diff, docs, evidence, cost, provenance).
8. **Project channel** on your approval: version `0.1.0`, immutable, content hash, signed provenance (Ed25519, Phase
   2.3). "Verified" only if every gate passed. No independent reference → "Experimental: no independent reference",
   never published to main.

### B3. Publishing to main (the platform's shared library, not git)

Channels **draft → project → main**. Main needs: Verified; docs with citations; a licence from an allowed list; a
clean re-run of all tests in CI; a clean security scan; only allow-listed dependencies; approval by the author **and** a
maintainer (`library_maintainer`, see Q4). Aiden never approves, merges or publishes; every step is a recorded human
action (`platform_audit`). Versions are immutable; yank and deprecate with a reason, takedown, a report button. An
update is a new version through the same pipeline; earlier tests stay as regression tests. Nothing is written to the
Studio git repository; an approved node can be exported as a package or patch for a human pull request.

### B4. Security (adversarial by default)

Tests that must be blocked and logged: reading environment variables or secrets, opening sockets, spawning processes,
escaping the sandbox, exhausting memory/CPU/disk, infinite loops, importing a typosquatted or non-allow-listed package,
writing outside the temp directory, tampering with frozen tests, and prompt injection from dataset text, library docs
or user input into the code-generation step. Tenant isolation for drafts, tests, results and caches. Per-user quotas
and rate limits; every attempt audited and metered in Batteries.

### B5. Evidence

≥ 20 node requests across categories with known references; first-pass success, success after repair, time, requests,
tokens and Batteries per node. Mutation tests (off-by-one, wrong sign, wrong qubit order, missing normalisation): the
frozen tests must reject every mutant the spec can detect; the score and survivors are published in
`docs/phase2_4/NODEFORGE_EVAL.md`. **The benchmark needs a working model key (Q5).**

## Part C: integration, UI, docs

- **UI:** library empty-state action; Node Forge review page; channel badges, filters, version history, yank; an
  **Error correction** panel on the Run page (advisor card with the three options, assumptions, intervals, "QEC would
  not help because…"), a memory-experiment viewer (logical error vs rounds/distance, threshold sweeps); the library
  category; Aiden settings for authoring quotas and a suggestions toggle. No chat; both themes; honest empty states;
  no dead controls (end-to-end matrix); the banned-names check applies.
- **Aiden knowledge pack:** QEC capability matrix, code properties, limits, the Node Forge process. There is no
  `agents/` folder today; it is created (`agents/qec.md`, `agents/node_forge.md`) and loaded like the Phase 2.3
  awareness pack. Aiden refuses unsupported requests with the reason.
- **Metering:** QEC overheads and authoring costs previewed and recorded in the Batteries ledger.
- **Docs:** `docs/error_correction/` (concepts, each code, metrics, limits, tutorials, citations), `docs/node_forge/`
  (process, security model, publishing rules). Original explanations; verified citations.

## Milestones

| | Content | Closes with |
|---|---|---|
| M0 | Part 0 (isolation, promotions, comparisons, merge-readiness skeleton) + this plan + ledger | your approval |
| M1 | code definitions, circuits, Stim/Aer simulation, decoders, verification (A2–A3) | CI green, demo, known issues, no P0/P1 |
| M2 | memory experiments, sweeps, metrics, docs | same |
| M3 | QEC advisor + A/B evaluation | same |
| M4 | Node Forge spec, frozen tests, static gates, sandbox | same |
| M5 | drafts, review, project promotion, signing, channels, maintainer approval, yank | same |
| M6 | UI, quotas, metering | same |
| M7 | adversarial and mutation tests, benchmarks, docs, merge readiness | same |

## Assumptions to confirm

1. "Push to main" means publishing to the platform's **main library channel** after verification and human approval,
   not writing to git `main`.
2. The QEC nodes are built and verified by us; Aiden uses them, and Node Forge only for **missing** nodes.
3. Code families beyond Tier 1 are Experimental until their tests pass.
4. Any real-hardware QEC experiment needs your approval and a spending cap.

## Questions for you

- **Q1. Stim + PyMatching.** Both Apache-2.0 and working on the pinned stack (spike, L-spike). PyMatching pulls in
  matplotlib (~6 more packages). Recommended: an optional extra `qstudio[qec]` with `stim==1.16.0`,
  `pymatching==2.4.0`, installed by default in development and in the API image, so the QEC nodes say "not installed"
  instead of failing where it is absent. Or: plain runtime dependencies. Which?
- **Q2. Docker for Node Forge.** The sandbox must be a container with no network. Earlier phases ruled out pulling
  Docker images (disk space). May I build one small local image (`qs24-forge`, Python slim + the pinned scientific
  stack, roughly 1–1.5 GB) for the sandbox? Without it, Node Forge's execution gate cannot meet the brief.
- **Q3. Allowed licences** for authored nodes published to main: Apache-2.0, MIT, BSD-3-Clause only? Or also others?
- **Q4. `library_maintainer`.** Entitlements today are per organisation (`entitlement_grants`), and the contract
  only accepts perks some plan has. Making it per user needs a contract change, which you said to ask about. Option A:
  an org-level perk "maintainer org" (no contract change; any member of a maintainer org can approve). Option B: a
  per-user grant (contract change, admin repo untouched). Which?
- **Q5. Model for Node Forge.** Authoring and the ≥ 20-request benchmark need a model through AidenGateway. Which
  provider and key, and what token/Battery cap per node and for the benchmark?
- **Q6. Hardware QEC.** None in this phase unless you approve one experiment with a cap; is "none" right?
