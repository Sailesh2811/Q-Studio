# M2 Plan (status: implemented — see commits cf5c933, db29dc1 and the M2d/e commit) — Bridging, Variational Loops, Algorithm Library, Dynamic Circuits, Composite UI

## Context
M1 is done and pushed as `4cc2e6d` on `origin/main`. It delivered:
- the typed node model and the Build Factory (DAG → stages → deterministic IR);
- the Qiskit adapter, Aer backends and the stage router;
- FastAPI;
- the canvas with compact/circuit styles and per-block code panes.

The audit fixes are also in (`docs/AUDIT.md`).

M2 delivers the algorithm-bridging core of the spec:
- variational training as a bounded **Loop** stage;
- the **VQC → Grover** bridge;
- **Shor(15)** with an **IQFT composite** in its slot;
- the rest of the algorithm library.

**Decisions confirmed:**
- **Dynamic circuits are in:** mid-circuit measure feeding classically-controlled ops.
- **Composite UI is in:** group the selection as a composite, and open it to edit.
- **Shor is N=15 only.**

Acceptance tests targeted: **1** (VQC→Grover), **2** (Shor 15), **4** (deep nesting in an algorithm slot), plus regression of 5, 6 and 8.

**Reused as-is:**
- `Runner.run_hybrid` and `HybridContext` (`qstudio_exec/runner.py`, `qstudio_nodes/base.py`);
- hybrid-bound operands and stage dependencies (`qstudio_build/stages.py`);
- `StageAssembler` and `node_inputs` (`qstudio_nodes/assemble.py`);
- `phase_oracle`, `diffuser`, `qft` and `grover_iterations` (`qstudio_nodes/library/primitives.py`);
- `fragment_to_circuit` (`qstudio_compile/qiskit_adapter.py`);
- composite expansion (`qstudio_build/expand.py`);
- `node_code` (`qstudio_api/node_code.py`).

## M2a — Variational engine + hybrid stage bounds
- **`qstudio_nodes/library/variational.py`** (new):
  - `optimize(objective, x0, method, maxiter, tol, seed, log)` wraps SciPy COBYLA, plus an SPSA implementation. It returns the parameters, the value, the history and the number of evaluations.
  - Ansatz builders `real_amplitudes(n, reps)` and `qaoa_layer(...)` produce symbolic fragments. They use `sym("theta", i)`; data feature maps use `sym("x", i)`.
- **Symbol conventions:** an ansatz or body slot must expose symbol `theta`, and a feature map must expose `x`. This is checked in `validate_params` and when operands are resolved, with clear messages.
- **Observables:** `HybridContext.evaluate(fragment, bindings, observables)` already exists. Each backend gets correct expectations:
  - `aer_statevector` stays exact.
  - Shot-based and noisy Aer backends gain sampling-based expectations: Pauli basis rotations, sample, then parity. This lives in a new `qstudio_exec/estimation.py` helper.
- **IR:** hybrid stages carry `bounds: {max_iters, optimizer}` from node params. This is the "Loop unrolls into a bounded stage" requirement. Changes go in `stages.py` and `schemas/qstudio-ir-v0.1.json`, with the IR version kept and the optional field documented.
- **Progress logging:** progress is logged every N evaluations through `ctx.log` and streams into the WebSocket run log.

## M2b — Algorithm library (manifests + classes; no compiler changes)
Each node is a manifest in `qstudio_nodes/manifests/` plus a class in `library/`, with a glyph in `frontend/src/components/flow/node-glyphs.tsx`.

| Node | Engine | Ports / slots | Behaviour |
|---|---|---|---|
| `loop` | hybrid | slot `body: Unitary[n]` (uses `theta`); out `params: Params`, `value: Expectation` | Minimise ⟨H⟩ for `hamiltonian` param `[[coef,"ZZI"],…]` within `max_iters` |
| `vqe` | hybrid | optional slot `ansatz`; out `energy`, `params` | Loop specialised to a Hamiltonian, with RealAmplitudes as the default ansatz |
| `qaoa` | hybrid | out `params`, `energy`, `counts`, `best: Bitstrings` | MaxCut on `edges`, `p` layers; samples at the optimum |
| `vqc` | hybrid | optional slots `feature_map` (`x`) and `ansatz` (`theta`); out `weights: Params`, `loss: Expectation` | Trains on inline `dataset {X, y}`; readout is the sign of ⟨Z_r⟩. `weights` value = `{values, model:{feature_map, ansatz, readout}}` |
| `classifier_to_oracle` | hybrid | in `weights: Params`; out `oracle: Oracle[n]`, `positives: Bitstrings`, `num_solutions: Values` | Evaluates the classifier on all 2ⁿ basis states and emits a phase oracle on the positives |
| `shor` | quantum (wired, own registers) | slot `iqft: Unitary[t]` (default IQFT); out `counts`, `factors: Values` | N=15, a∈{2,7,8,11,13} (other values rejected). Controlled `amod15` powers via `call ctrl/pow`; continued fractions in `postprocess` |
| `qpe` | quantum | in `target: QReg[m]`, slots `unitary: Unitary[m]`, optional `iqft`; out `out` (passthrough), `counts`, `phase: Values` | t counting qubits; measures counting internally |
| `amplitude_estimation` | quantum | slots `state_prep: Unitary[n]`, `oracle: Oracle[n]`; out `counts`, `estimate: Values` | Canonical QAE (QPE on Q = A S₀ A† S_χ) |
| `bernstein_vazirani` | quantum | in/out `QReg[n]`, optional slot `oracle` | Phase-oracle BV for the `secret` param |
| `deutsch_jozsa` | quantum | in/out `QReg[n]`, optional slot `oracle` | `function`: constant0, constant1, or balanced with a mask |

- **Shared requirement:** `postprocess` must work for nodes that measure internally. Today it is driven by `creg_owner`, so no change is needed. `stages.py` already marks a stage `measured` from Counts outputs.
- **Shor detail:** `t=8` counting and 4 work qubits, `a=7` by default. The slot width is bound to `t`. `factors` output = `{"N":15,"a":7,"order":r,"factors":[3,5]}`, or a clear "no factor found" with the measured phases.

## M2c — Dynamic circuits (mid-circuit measure → classically-controlled ops)
- **Fragment op** `{"op":"if","c":<creg>,"value":<int>,"body":[ops]}`. It is validated in `fragment.validate()`, lowered with `qc.if_test((creg, value))` in the Qiskit adapter (with matching generated Python), and imported from QASM `if_else` in `qstudio_api/qasm.py`.
- **New nodes:**
  - `mid_measure`: QReg in → QReg out (passthrough) + `bits: Bitstrings`, measuring into its own creg.
  - `conditional`: QReg in/out + `bits: Bitstrings` in. It applies a gate list (or its `body: Unitary` slot) when the bits equal `value`.
- **Build Factory** (`stages.py`): an in-segment classical edge is allowed only when it is Bitstrings from a node flagged `dynamic_source` to a node flagged `dynamic_sink` (manifest flags). The input then resolves at assembly to `{"creg_ref": <global creg>}`. Any other in-segment classical edge still reports `feedforward`. Stages with such edges get `target_hints.dynamic = true`.
- **Routing:** `routing.py` rejects targets without `supports_mid_circuit_measure` for dynamic stages.
- **Assembler:** `assemble.py` passes `creg_ref` inputs through so the conditional's `if` names the producer's global creg.
- **Tests:** a conditional X fires iff the measured bit is 1 (Aer, deterministic: prep |1⟩ → mid-measure → cond-X on a fresh qubit → counts `11`; with |0⟩ → `00`). The existing feed-forward test is updated: test-only nodes still give `feedforward`, and real dynamic nodes build.

## M2d — Composite UI (frontend)
- **Group as composite:** a multi-selection right-click menu item. `frontend/src/lib/composite.ts` (new) moves the selected nodes and their internal edges into `params.graph`. Every edge crossing the boundary becomes an exported input/output port. Kind and width come from the port, names come from `node.port`, and duplicates get a suffix. The boundary edges are rewired to the new composite node. Pure function, unit-tested with vitest.
- **Open:** right-click → Open on a composite shows its inner graph in the same editor with a breadcrumb (`Workflow / diff / core`). Edits write back into the parent's `params.graph`, and exported ports re-derive from boundary edges. "Ungroup" inlines the composite back.
- **Composite visuals:** the composite node shows a nested-boxes glyph and an inner-node count. Code on a composite already lists its inner blocks (node-code).
- **Palette:** the "Composite" palette item is replaced by these actions, which removes the empty-composite risk from the audit.

## M2e — Seeds, frontend surfacing, results
- **New executable workflows** (in `quantum-flows.ts`, plus `tests/fixtures/graphs/*.json` mirrors):
  - VQC → Grover Bridge
  - Shor (15) with an IQFT composite
  - Nested composites in Shor's IQFT slot (composite(composite(iqft)))
  - QPE (phase of a T gate)
  - VQE on H₂-like ZZ+X Hamiltonian
  - QAOA MaxCut on 4 nodes
  - Dynamic circuit demo
- **Results:** Values outputs render as key/value cards (factors, phase, estimate). Hybrid stages show the loss/energy history as a sparkline from `history`. The Run log shows training progress lines.
- **Generated data:** `scripts/export_schemas.py` regenerates manifests, and the `--check` test keeps them in sync.

## Tests
- **Unit tests:**
  - optimizer (converges on a quadratic);
  - sampled-vs-exact expectation (within 4σ);
  - each new node's `expand` against a Qiskit reference (QPE phase, BV secret, DJ constant/balanced, QAE estimate, Shor order 4 for a=7);
  - `if` op lowering;
  - composite grouping (vitest).
- **Acceptance tests, `@slow`:**
  1. **VQC → Grover.** The 4-qubit VQC is trained on the toy dataset (positive iff x₀=x₁=1, so M=4). Training accuracy must be ≥ 0.9. The total probability on the classifier's positive states after Grover must be ≥ 0.8 and well above M/16 = 0.25.
  2. **Shor.** The result is `factors == [3,5]`, with the IQFT supplied by the composite in the slot.
  4. **Deep nesting.** composite(composite(iqft)) in Shor's slot compiles. The stage unitary equals the reference, and factoring still succeeds.
- **Goldens:** regenerated for the new fixtures, and the conformance suite stays parametrised over factories (test 8 readiness).
- **Determinism:** hybrid stages are seeded, so same graph and seed give the same IR hash and the same trained parameters.

## Verification
- `uv run pytest`: all green, including `-m slow`.
- `uv run python scripts/export_schemas.py --check`
- `cd frontend && npm run type-check && npm test && npx biome lint src`
- **Headless browser run (Playwright):**
  - open VQC → Grover, run it, and see training progress plus the boundary lines;
  - in Results, the amplified states are above chance;
  - Shor shows factors 3 × 5;
  - group three nodes into a composite, open it, edit it, go back, and run.
- **Commit and push** after each sub-milestone (a–e) to `origin/main`.

## Risks
- **VQC trainability:** acceptance does not depend on perfect accuracy, because the oracle marks whatever the classifier predicts. If needed I'll raise `reps` or switch to SPSA restarts.
- **Hybrid run time:** stages default to `aer_statevector`; shot-based training is allowed but slow.
- **Dynamic circuits are Qiskit/Aer only in M2:** the PennyLane adapter in M4 must lower `if` too, or reject it clearly.
