# Status: M1–M5 implemented (see docs/M2–M4_PLAN.md, docs/AUDIT.md, docs/build_factory_benchmarks.md)

# Qaulium Studio — Phase 1 / Channel 1 Plan (Quantum↔Quantum Integration Canvas)

## Context
Product Design v3, Decision 1 calls for an Integration Canvas. In it, quantum nodes connect through real typed connections, large algorithms bridge into one another (VQC→Grover, IQFT inside Shor), and Circuit Blocks are authored in a micro composer. The graph is compiled by a swappable Build Factory (Graph→DAG→JSON IR→validate/route), lowered to SDK code and run on a simulator or a QPU.

Today the only UI is `Studio_V3_mock_ui/app`, a front-end mock with no backend:
- Stack: React 19, Vite 7, TypeScript strict, Tailwind 3.4 with HSL tokens, `@xyflow/react` 12, and Biome.
- It already has a node graph with port *colours*, but connections are unvalidated (no `isValidConnection`).
- Nodes carry only `{definition}`, with no per-instance params.
- There is no modal, no circuit composer, no fetch layer and no tests.
- The run view is a timer mock.

This plan builds the backend from scratch and integrates it into a copy of that UI, following its conventions.

**Decisions confirmed:**
- **Repo:** a new repo at `Studio/qstudio/`. The mock UI is copied into `frontend/` and the original stays untouched.
- **Port types:** extend the existing port families rather than replace them.
- **UI entry:** upgrade the existing `WorkflowEditor` (Build/Code/Run/Results).
- **Python tooling:** a uv workspace on Python 3.12.

The §9 assumptions in the spec are taken as stated.

## Repo layout (`/home/hari/QauliumAI/Development/Studio/qstudio/`)
```
pyproject.toml (uv workspace root), uv.lock
backend/qstudio_nodes/   node base classes, manifests/*.json, algorithm library
backend/qstudio_build/   BuildFactory protocol, python impl, native/ (M5), conformance
backend/qstudio_compile/ SdkAdapter protocol; qiskit/, pennylane/, cirq/ (optional)
backend/qstudio_exec/    Backend protocol, aer/, pennylane/, ibm_runtime/, braket (stub), router
backend/api/             FastAPI app
schemas/qstudio-ir-v0.1.json, schemas/graph-v0.1.json, schemas/node-manifest-v0.1.json
frontend/                copy of Studio_V3_mock_ui/app
bench/  tests/ (unit, conformance golden JSON, acceptance)  docs/
```
SDK pins go in each package's `pyproject.toml`. At implementation time I'll use the latest stable versions of `qiskit` 2.x, `qiskit-aer`, `qiskit-ibm-runtime`, `pennylane` + `pennylane-lightning`, `amazon-braket-sdk` (optional extra), `fastapi`, `uvicorn`, `pydantic` v2, `jsonschema` and `pytest`. Each version is checked with `uv` and pinned with `==`.

## Core design

### Port type system (`qstudio_nodes/ports.py`, mirrored in `frontend/src/types.ts`)
`PortSpec = {family, kind, arity}`. The frontend keeps the existing colour families:

| family (existing colour) | kinds | edge class |
|---|---|---|
| `qubits` | `QReg[n]` | coherent |
| `operator` | `Oracle[n]`, `Unitary[n]` | coherent (subroutine) |
| `params` | `Params[k]` | classical |
| `classical` | `Bitstrings`, `Counts` | classical (forces boundary) |
| `result` | `Expectation` | classical |

- A single shared `compat(src, dst) -> ok | reason` table is implemented in Python. It is exported as JSON (`schemas/port-compat.json`) and consumed by the frontend, so both sides give the same rejection text, e.g. "Counts is a measured classical result; it cannot feed live qubits (QReg). Insert a StatePrep node."
- Arity is checked. `n` can be symbolic (`n` bound from node params), and the check is resolved at build time.

### Node model (`qstudio_nodes`)
- Each node is a JSON manifest: `id`, `version`, `kind` (algorithm/circuit_block/composite/measure/state_prep/loop), `ports`, `slots`, a `params` JSON Schema, and `implementations: {qiskit: "module:attr", pennylane: ...}`. A Python class subclasses `NodeImpl` and implements `expand(ctx) -> Fragment`.
- A **Fragment** is the SDK-neutral circuit IR: gate ops (name, qubits, params as literals or symbols), sub-calls (`call` of an Oracle/Unitary with `controlled`/`inverse`/`power` modifiers), and measurement ops.
- Nodes are discovered via the entry-point group `qstudio.nodes`. Adding an algorithm means adding a manifest and a class, with no compiler change.
- Library:
  - **Algorithms:** VQC, VQE, QAOA, Grover, Shor (N=15 order finding with modular multiplication for a∈{2,7,8,11,13}), QFT/IQFT, QPE, Amplitude Estimation, Bernstein–Vazirani, Deutsch–Jozsa.
  - **Other node kinds:** CircuitBlock, Composite, Measure, StatePrep, Loop.
  - **Bridge nodes:** `ClassifierToOracle`, which takes `Params` plus a feature map/ansatz and emits an `Oracle` marking the basis states the classifier labels positive, and `BitstringsToOracle`.

### Build Factory (`qstudio_build`)
- **The protocol:** `build(graph) -> IRDocument` and `validate(ir, targets) -> ValidationReport`.
- **Implementation selection:** the impl is chosen through config `qstudio.build_factory = "python" | "native"`, read from env `QSTUDIO_BUILD_FACTORY` or `qstudio.toml`. It resolves via the entry-point group `qstudio.build_factory`.
- **Pipeline:**
  1. Validate the graph against the schema.
  2. Expand composites recursively. Nested ids are path-prefixed (`comp1/inner2/node`), and the recursion is depth-unbounded with cycle protection.
  3. Resolve slots: slot edges/attachments go into the parent's slot map.
  4. Detect cycles with Tarjan's SCC. A cycle is rejected with the node path listed.
  5. Unroll Loop nodes into bounded stage groups (`max_iters`, convergence criterion carried as metadata).
  6. Run a deterministic topological sort (Kahn's algorithm with a lexicographic tiebreak).
  7. Partition into **stages**: connected components over coherent edges form one coherent segment, and each classical edge is an execution boundary.
  8. Allocate qubits per segment.
  9. Emit the IR.
- **IR `qstudio-ir/v0.1`:**
  - Top-level fields: `{schema, graph_hash, stages:[{id, segment, qubits:{alloc, map}, ops|algorithm_refs, params, inputs:[classical bindings from stage.port], outputs, target_hints}], bindings, content_hash}`.
  - It is serialised as canonical JSON (sorted keys, no floats beyond repr-stable formatting, fixed separators), and `content_hash` is the sha256 of the canonical body.
- **validate/route:** checks qubit fit, gate support against `TargetSpec.basis_gates` and `coupling_map` (flagged with a routing-cost estimate, since the transpiler routes), and simulator limits (≤30 qubits statevector, otherwise shots/QPU). It picks a backend per stage and returns `ValidationReport{errors, warnings, routes}`.

### Compile (`qstudio_compile`)
- `SdkAdapter.lower(stage, bound_params) -> Artifact{qasm3, python_source, native_obj}`.
- **Qiskit is primary:** Fragment → `QuantumCircuit`. Sub-calls become `Gate`, with `.control()`/`.inverse()`/`.power()` applied. Then `transpile(optimization_level)` and `qasm3.dumps`. The generated Python source is template-emitted so it is inspectable.
- **PennyLane:** Fragment → QNode function (`qml.ctrl`, `qml.adjoint`).
- **Cirq:** an optional adapter behind an extra.

### Exec (`qstudio_exec`)
- **Backend protocol:** `requirements() -> ConditionSet` and `run(artifact, shots) -> StageResult`.
- **ConditionSet** fields: shots, noise_model, opt_level, credentials_required, max_qubits.
- **Implementations:**
  - AerStatevector, AerShots (with an optional noise model)
  - PennyLaneDefault, PennyLaneLightning
  - IBMRuntime (credentials only from env `QISKIT_IBM_TOKEN`/config)
  - BraketStub (raises NotConfigured with clear text)
- **Router:** this is the runner. It executes stages in topological order and passes classical outputs into downstream bindings. Loop stages run an optimizer (scipy COBYLA/SPSA) that calls the inner stage. Per-stage logs and timings are recorded.

### API (`backend/api`, FastAPI)
- `POST /graphs/validate` → per-edge/per-node errors
- `POST /graphs/build` → IR + hash
- `POST /graphs/compile` → raw code per stage
- `POST /runs` → run id
- `GET /runs/{id}`
- `WS /runs/{id}/log`

Runs execute in a thread pool with an in-memory run store; persistence is out of scope.

### Frontend (`frontend/`, following existing conventions)
- **`types.ts` / `node-catalog.ts`:**
  - Add `PortSpec` arity/kind, per-instance `data.params`, and `slots`.
  - Add the quantum algorithm library entries in the catalog (single-edit rule kept).
  - The catalog is generated from backend manifests through `npm run sync-manifests`, which writes `src/data/qstudio-nodes.generated.ts`, so the two sides cannot drift.
- **`components/flow/studio-flow-canvas.tsx`:** add `isValidConnection` using the compat table. The rejected reason shows in a toast/tooltip near the cursor.
- **`components/flow/flow-node.tsx`:**
  - Port labels show their arity.
  - Slot rows (e.g. Grover: oracle, diffuser) accept CircuitBlock/Composite attachments.
  - Edge styling is solid for coherent edges and dashed with a boundary marker for classical ones.
- **Modals:** add `@radix-ui/react-dialog`, wrapped as `components/ui/dialog.tsx` in the cva/`cn()` style.
- **New `components/composer/`, the micro composer:**
  - qubit wires bound to `QReg[n]`
  - a gate palette (H, X, Y, Z, S, T, RX/RY/RZ, U, CX, CZ, SWAP, CCX, controlled-custom, barrier, measure, θ symbols → exposed as node input ports)
  - drag/drop onto a time-slot grid
  - a param editor
  - two-way QASM 3 sync: emit locally, and parse via backend `POST /qasm/parse` (qiskit `qasm3.loads`) so there is a single parser
  - a live stats pane (depth, gate counts) and probabilities preview for ≤12 qubits, from a small TS statevector sim
  - Hooked from CircuitBlock node double-click and from the sidebar "Build → Circuit" pillar.
- **New `lib/api/client.ts`:** a fetch client plus WebSocket, with a Vite `server.proxy` from `/api` to `:8000`.
- **`workflow-editor.tsx` views:**
  - **Code:** IR JSON, per-stage QASM 3 and Python.
  - **Run:** real backend selection (simulator/QPU with their condition sets), live WS log with stage boundaries.
  - **Results:** counts histograms and expectation values from the real run. The README's "mock" labels are removed where real.
- **Seeded workflows:** VQC→Grover bridge, Shor(15)+IQFT composite, Custom-oracle Grover, Nested composites.
- **Tests:** add vitest for the compat table, the QASM emit, and the TS statevector preview.

### Concrete acceptance semantics
1. **VQC→Grover:**
   - **Stage 1 (Loop):** VQC is trained on a toy 4-bit dataset where label = parity-like rule, using a ZZ feature map with basis encoding and a RealAmplitudes ansatz.
   - **Boundary:** `Params[k]` flows into `ClassifierToOracle`. That node evaluates the classifier on all 16 basis states (a classical-handoff stage) and builds a phase oracle on the positive set.
   - **Stage 2:** Grover with iterations = ⌊π/4·√(N/M)⌋.
   - **Assertion:** total probability on the marked states is significantly greater than M/16.
2. **Shor:** N=15, with `IQFT` as a CompositeNode in the `qft` slot. Classical post-processing uses continued fractions, and the result is factors {3,5}.
3. **Custom oracle:**
   - The composer-built CircuitBlock marks |1011⟩ through X-gates plus a multi-controlled Z.
   - It is attached to Grover's `oracle` slot.
   - The top count must be `1011`. The graph JSON is fixture-saved exactly as the composer emits it.
4. **Nesting:** Composite(Composite(CircuitBlock)) in Grover's diffuser slot compiles, and its unitary is checked equal to the reference.
5. **Invalid connections:**
   - `Counts→QReg` is rejected with the expected message text in both the API and the TS compat table.
   - A cycle is rejected with its path.
6. **Determinism:** build twice, and build in a fresh process, gives the same `content_hash`. A node-order shuffle of the input graph gives the same hash.
7. **SDK parity:** tests 1–3 run on Aer and PennyLane, compared with a chi-square/TVD threshold at a fixed shot count and seed.
8. **Swap test:** the conformance suite (golden IR JSON) is parametrised over `python` and `native`.

## Milestones
Each milestone ends with green tests and a short demo. `docs/PLAN.md` is written first as a copy of this plan, and I'll confirm with you before M2 large builds.
- **M1:**
  - Repo skeleton, uv workspace, schemas (graph, manifest, IR v0.1), port compat.
  - Python Build Factory (DAG, cycles, topo, stages, canonical hash).
  - Qiskit adapter, Aer backends, FastAPI build/validate/run.
  - Grover with the built-in oracle end to end.
  - Frontend copied, with `isValidConnection`, the API client, and a real Run view.
  - Tests 5, 6, plus golden IR fixtures.
- **M2:** Classical boundaries + router bindings, Loop node + optimizer, CompositeNode (any depth), slots, Shor/QFT/IQFT/QPE/VQC + ClassifierToOracle, and the rest of the algorithm library. Tests 1, 2, 4.
- **M3:** Dialog primitive, micro composer, QASM3 two-way sync (`/qasm/parse`), TS preview sim, CircuitBlock import (QASM3/Qiskit/PennyLane code). Test 3 plus vitest.
- **M4:** PennyLane adapter + backends, IBM Runtime adapter (env creds, skipped in CI without a token), Braket stub, per-target ConditionSets in the UI. Test 7.
- **M5:**
  - `bench/` with generated graphs of 10, 100, 1k and 10k nodes and depth-50 nesting, run under pytest-benchmark.
  - A mypyc build of hot modules (`dag.py`, `toposort.py`, `canonical.py`) as `qstudio_build_native` wheel, with Cython as the fallback and Rust/PyO3 only if both fall short of 2×.
  - The native wheel is kept only if it is ≥2× faster.
  - Results recorded in `docs/build_factory_benchmarks.md`. Test 8.

## Extension points (stubbed, not implemented)
- Port families reserve `tensor`/`field`/`text`.
- Node `kind` enum reserves `classical_solver`, `multiphysics` and `ai`.
- Adapter/backend registries are entry-point based.
- The IR has `stage.engine` (`quantum` now; `classical` reserved).

## Verification
- `uv run pytest` passes for unit, conformance (python + native), and acceptance 1–8. Acceptance tests are marked `@pytest.mark.slow`, and PennyLane parity has its own marker.
- `uv run uvicorn api.main:app` together with `cd frontend && npm run dev`, then in the browser:
  - open each seeded workflow, try a Counts→QReg drag and see the rejection reason;
  - open the composer from a CircuitBlock, edit gates, and check that the QASM view syncs;
  - Run on Aer, and confirm that stages/boundaries stream in the log and Results show real counts (Grover peak, Shor factors 3×5).
- `npm run type-check && npm run lint && npx vitest run` in `frontend/`.
- `python bench/run.py` writes the benchmark table, and setting `QSTUDIO_BUILD_FACTORY=native` keeps the golden tests green.
