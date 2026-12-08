# The Qaulium Extension SDK

Status: **0.2.0.** The data model, the Python SDK and the UI SDK exist and are tested. The extension host
(M3) loads extensions, runs their Python in processes of their own and answers their views' messages
after checking permissions. Writing an extension: [AUTHORING.md](AUTHORING.md).

Extensions use the SDK and nothing else from Qaulium Studio, so Studio's internals can change without
breaking them. Everything works on one shared data model; an extension never keeps its own circuit format,
target format or simulator.

## Compatibility

- `qaulium_sdk.VERSION` / `@qaulium/ext-sdk` `VERSION`: the SDK's own version (semver, now `0.2.0`). The
  distributions themselves carry the Studio release version, like every package of this repository.
- `API_VERSION` (`0.2`; 0.2 only added modules to 0.1): the contract an extension declares in its manifest.
- Within one major version, functions, methods and fields are only **added**. Removing one, or changing what
  it means, is a new major version, announced one minor release before.
- The JSON documents are versioned by their own ids: `qstudio-ir/v0.4`, `qaulium-qtd/v1`, `qaulium-qeg/v1`.

## The data model

### IR: `qstudio-ir/v0.4` (`schemas/qstudio-ir-v0.4.json`)

The Build Factory's output: nodes, edges, stages (each with its engine, qubit layout and compile choice) and
a content hash. It is node-level; the gate operations of a stage are its *assembled fragment* (see QEG).

### QTD: target descriptions, `qaulium-qtd/v1` (`schemas/qaulium-qtd-v1.json`)

One description per target, built only from what Studio already knows:

| id | source.kind | Built from |
|---|---|---|
| `backend:menos` | `menos` | MENOS's backend: the native instruction set it compiles to (`MENOS_BASIS`), statevector support, and a note on what MENOS itself runs |
| `backend:<name>` | `simulator` / `provider` | that backend's `TargetSpec` and compile options |
| `sdk:<name>` | `sdk-snapshot` | a device snapshot shipped with `qiskit-ibm-runtime` (68 at present), read by `profiles.from_backend`: qubits, directed coupling, per-instruction duration and error, T1/T2/readout per qubit, `dt`, and the snapshot's content hash as `calibration_ref` |
| `user:<name>` | `user-imported` / `user-authored-template` | a file the person imported (`POST /v1/targets`), validated against the schema |

Rules:
- A fact the source does not give is `null` and is named in `unavailable`, for example "measurement
  groups: not in the snapshot". Nothing is estimated to fill a gap.
- Instruction arity and parameter count come from Qiskit's standard gate of the same name
  (`definition` says so). `qaulium_sdk.qtd.unitary(name, params)` gives its exact matrix, up to 5 qubits.
- An SDK snapshot is a **recorded** device at one date, not a live device:
  `capabilities.available` is `false` with the reason.
- MENOS runs static circuits with terminal measurements. Studio's `menos` route sends other stages to Aer
  as a recorded fallback, so the MENOS description says `mid_circuit_measure: false` and explains this in
  `notes`.

### QEG: execution graphs, `qaulium-qeg/v1` (`schemas/qaulium-qeg-v1.json`)

The compile-and-run record of one workload, as a view over existing records.

**`kind: "run"`** (`GET /v1/runs/{id}/qeg`). Built from a stored run. For each stage:
- the compile: compiler, recipe, time, cache, and the record of every pass;
- the compiled OpenQASM 3 and its metrics;
- MENOS's plan;
- timings and results.

It also carries the run's events, checks and middleware report.

**`kind: "observed-compile"`** (`POST /v1/qeg/observe`). Builds a workflow and compiles it for a target
without running it. For each quantum stage:
- the **IR operations** (the assembled fragment);
- **source spans**: the operation range each workflow node produced (`ops[first:end]`);
- the source circuit;
- every pass with the **circuit after each change** (`snapshot`, for circuits up to 2,000 operations);
- the compiled program, with the compile's qubit placement (`layout`: initial, final, input qubits), which OpenQASM cannot carry.

**Pass records** (`qstudio_compile/compilers/passes.py`) are measured while the compile runs:
- `pass`, `kind` (analysis or transformation), `ms` (wall-clock, this machine);
- `ops`, `two_qubit`, `depth` (null above 20,000 operations, and for circuits with control flow, where
  Qiskit gives no single depth), `swaps` and `gate_counts`;
- `added` / `removed` against the previous circuit (the first pass is compared with the compiler's input).

Qiskit passes come from its documented `transpile(callback=)` hook. TKET passes are applied and timed one
by one; above 2,000 gates they run in a separate process and are recorded together as `unobserved`. A cache
hit carries the original compile's record.

Not recorded, and said in `unavailable`:
- **Compiled-instruction provenance.** Qiskit's passes do not keep instruction identity, so the snapshots
  show where each change happened instead.
- **The instruction schedule.** It needs target durations; the Profiler builds it from a QTD in M8.

## Python SDK (`backend/qaulium_sdk`, import `qaulium_sdk`)

```text
qaulium_sdk.ir.build(graph) -> IR            qaulium_sdk.ir.parse(text) / emit(ir) / diff(a, b)
qaulium_sdk.qtd.list_targets() / get(id) / register(doc) / validate(doc) / unitary(name, params)
qaulium_sdk.qeg.from_run(record) / observe(graph, target, optimization_level=, compiler=, snapshots=)
qaulium_sdk.compiler.compile(circuit | qasm3, target, optimization_level=, compiler=, on_pass=hook, snapshots=)
qaulium_sdk.engine.preflight(circuit) -> reason | None
qaulium_sdk.engine.run(circuit | qasm3, shots=, seed=, statevector=, time_budget_s=, memory_budget_mb=)

# added in 0.2
qaulium_sdk.workload.stages(payload, target, optimization_level=, compiler=, snapshots=)
    -> {"qeg", "stages": [{"id", "nodes", "spans", "ops", "source", "compiled", "passes", "compile"}]}
qaulium_sdk.circuit.load / to_qasm3 / metrics / critical_path / schedule(circuit, qtd) / statevector /
    unitary / probabilities / reduced_density / bloch / entropy / entanglement / fidelity
qaulium_sdk.verify.equivalent / compiled_matches / compare_counts / tvd / normalise / wilson / shots_for
qaulium_sdk.noise.kraus(channel, params) / build(circuit, model) / run(circuit, model, shots=, seed=)
qaulium_sdk.interop.read_qasm / write_qasm(circuit, 2|3) / menos_reads / menos_run_qasm3 /
    to_tket / from_tket / tket_optimise(circuit, passes)
qaulium_sdk.report.kv / table / bars / text / code / items / report / to_html / save
```

- `workload.stages` gives Qiskit circuits for each compiled stage of the open workflow. A compiled circuit
  carries the compile's qubit placement (from the QEG's `program.layout`, since OpenQASM drops it), so
  `verify.compiled_matches(source, compiled)` checks a routed compile correctly.
- `noise.run` simulates Kraus channels exactly on MENOS (`NoiseMethod.Exact`). Leakage and crosstalk onto
  qubits a gate does not act on cannot be represented; they are refused.
- `report` is what a service command returns for a view to draw; `save` writes it as HTML and JSON.
- Permissions (checked by the host): `workload.stages` and `compiler.compile` need `compiler.compile`;
  `engine.run`, `noise.run`, `circuit.statevector` and `interop.menos_run_qasm3` need `engine.run`.

- `compiler.compile(..., on_pass=hook)` calls the hook with each pass record as the pass finishes, and
  always compiles afresh (no cache), so the hook sees every pass.
- `engine.run` runs MENOS in the calling process and returns MENOS's `explain()` plan with the counts or
  the statevector.
  - It **never falls back** to another simulator: what MENOS cannot run is refused with the reason
    (`EngineRefused`), so a result is always MENOS's.
  - Running through Studio's worker pool (queue, batteries, run record) comes with the extension host in M3.

## UI SDK (`packages/qaulium-ext-sdk`, `@qaulium/ext-sdk`)

TypeScript types for QTD and QEG (`model.ts`) and `createClient()`:
- `call(method, params)` posts `{qaulium: 1, kind: "call", id, method, params}` to the host frame and
  resolves with its `result`;
- `on(name, listener)` receives host events;
- answers from anything but the host frame are ignored.

The methods and the permission each needs are listed in [AUTHORING.md](AUTHORING.md). Compiling a circuit and
running MENOS are available to service code; a view asks for them through one of its service commands.

## HTTP routes (used by the UI and the host)

| Route | What |
|---|---|
| `GET /v1/targets` | every target, briefly |
| `GET /v1/targets/{id}` | its QTD |
| `POST /v1/targets`, `DELETE /v1/targets/user:{name}` | import or remove a QTD |
| `GET /v1/runs/{id}/qeg` | a run's QEG |
| `POST /v1/qeg/observe` | `{graph, target, optimization_level?, compiler?, snapshots?}`: an observed compile |
