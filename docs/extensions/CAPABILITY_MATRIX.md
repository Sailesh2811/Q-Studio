> **Note (2.0.0):** this matrix describes the first-party extensions of 1.x. The ecosystem was rebuilt: five extensions (`qaulium.architect`, `observatory`, `profiler`, `debugger`, `reliability`); each one's README and `catalog.json` state what it really does. Rows naming retired extensions are historical.

# Capability matrix of the first-party extensions

Status: **Beta** (extensions 1.0.0 with Qaulium Studio 0.9.0-beta.1).

One row per capability in the extension specification (§7). Each row is:
- **Implemented**: it works on the open workflow, a real compile and MENOS, and is tested in
  `tests/unit/test_first_party_extensions.py`.
- **Partial**: some of it works; the row says exactly what doesn't.
- **Blocked**: it needs something that does not exist yet. The row names it, and MENOS needs are filed in
  [../MENOS_REQUESTS.md](../MENOS_REQUESTS.md).

Blocked capabilities are not shown as working. They are either absent or say what they need.

Shared limits, stated once:
- **`workflow.write`**: extensions cannot change the open workflow. The permission exists, but Studio has no
  bridge for it yet. Results come back as reports, files and OpenQASM text.
- **Editor contributions**: `themes`, `snippets`, `formatters` and `linters` are validated by the manifest
  and delivered through the contributions API. Formatters and linters run as service commands of the same
  extension (they need `python`). What the editor does with them is the frontend's part.
- **Custom editors**: the `customEditors` contribution kind is declared in manifests but Studio does not act
  on it yet.
- **MENOS runs static circuits only**: no mid-circuit measurement, reset or classical control. Such
  circuits are refused with MENOS's reason.
- **Instruction provenance**: Qiskit's passes do not keep instruction identity, so a compiled instruction
  cannot be traced back to its source instruction. The per-pass diffs show where each change happened.

## 7.1 Quantum Architect (`qaulium.architect`)

| Capability | Status | Notes |
|---|---|---|
| Designer: gates, multi-qubit and (multi-)controlled gates, parameters, custom gate definitions, classical registers, measurement | Implemented | OpenQASM 3 text with a gate palette, checked and compiled; final state from MENOS |
| Designer: conditional operations, mid-circuit measurement | Partial | Written and validated; MENOS refuses to run them (static circuits only) |
| Designer: drag and drop on the IR, annotations, grouping, fold and unfold, reusable blocks | Blocked | Needs custom editors and `workflow.write` in Studio. Studio's own Composer has drag and drop. |
| Designer: validation | Implemented | |
| Designer: import and export | Implemented | Through the Architect's own OpenQASM import and export |
| Instruction set explorer: name, arity, parameters, definition, exact matrix, qubits it may act on, duration, error | Implemented | From the QTD; "not available" where the target gives nothing |
| Instruction set explorer: decomposition, dependencies, classical interaction | Partial | Shown only where the QTD carries them; no current source fills `decomposition` |
| Instruction set explorer: comparing targets | Implemented | |
| Architecture: topology, directed coupling, native gates per qubit, durations, calibration and readout | Implemented | |
| Architecture: timing, measurement groups, simultaneity | Partial | Shown when the QTD has them; the IBM snapshots in this build have `dt` only |
| Architecture: logical-to-physical mapping | Implemented | The compile's placement is recorded in the QEG (`program.layout`) |
| Computational-model profiles (superconducting, trapped ion, neutral atom, photonic, spin, annealing, analogue, measurement-based) | Implemented | Each is a description in words, labelled "template", with no values |
| Instruction simulator: matrix, input and output states, probabilities, Bloch vectors, parameter sweep, decomposition comparison | Implemented | Exact linear algebra on small systems; an inspection aid |
| Compatibility verdict with reasons | Implemented | |

## 7.2 Compiler Observatory (`qaulium.compiler-observatory`)

| Capability | Status | Notes |
|---|---|---|
| Pipeline over Studio's stages and Qiskit's pass manager stages | Implemented | Through Qiskit's documented callback; TKET pass by pass; a stage that did not run says "not present in this compile" |
| Per stage: passes, time, operations before and after, added and removed instructions, circuit after each change (diff), export | Implemented | Snapshots up to 2,000 operations |
| Revert to an earlier stage | Partial | Any snapshot can be copied out as OpenQASM; it cannot replace the workflow (no `workflow.write`) |
| Instruction-level inspector: source to compiled instruction, responsible pass | Blocked | Qiskit's passes do not keep instruction identity. Needs compiler instrumentation that tags operations. |
| Performance: compile time, per-pass time, counts, depth, SWAPs, peak Python memory, machine | Implemented | Wall-clock on this machine; memory measured with tracemalloc |
| Optimisation lab: targets × levels × compilers × routing methods | Implemented | Each result checked to compute the same operation |
| Lab: compiler versions | Blocked | One Qiskit and one pytket version ship in a build |
| Rule-based recommendations with evidence | Implemented | |
| Custom passes: register, test, benchmark, check equivalence | Partial | The pass harness applies built-in Qiskit passes after the compile and verifies them. Passes contributed by extensions (`compilerPasses`) are declared but not yet run. |

## 7.3 Quantum Profiler (`qaulium.quantum-profiler`)

| Capability | Status | Notes |
|---|---|---|
| Circuit metrics: gates by arity, depth, two-qubit depth, critical path, measurements, resets, SWAPs, native ratio, decomposition overhead | Implemented | |
| Hardware-aware: durations, two-qubit distribution, utilisation, idle time, error exposure | Implemented | Only from the QTD; layers when it has no durations; error exposure labelled an estimate |
| Contention | Blocked | No target description carries it |
| Timeline per qubit | Implemented | As-soon-as-possible schedule from the target's durations |
| Timeline: classical processing intervals | Blocked | MENOS runs static circuits; there are none |
| Bottleneck rules with evidence | Implemented | |
| Comparison: targets, levels | Implemented | |
| Comparison: calibration snapshots, runs | Partial | Runs: MENOS runtime of a stored run. Comparing two calibration snapshots of one device needs two imported QTDs. |
| Resource-efficiency view | Implemented | Says it is Qaulium's model, not a universal roofline, and not comparable across technologies |
| Reports, HTML and JSON | Implemented | |
| Simulator-workbench counters | Implemented | MENOS run: MENOS's own account (engine, reason, time, state memory) and the operating system's counters for the process (CPU, memory, threads, I/O), read before and after the run because MENOS holds the interpreter lock while it runs |

## 7.4 Quantum Debugger (`qaulium.quantum-debugger`)

| Capability | Status | Notes |
|---|---|---|
| Instruction and conditional breakpoints, stepping | Implemented | One MENOS run per step, from the start; the cost is shown |
| Step over and step into hierarchical structures | Partial | Each instruction is labelled with the workflow node it came from. Composite nodes are expanded by the Build Factory before the debugger sees them. |
| Checkpoints, pause | Blocked | MENOS has no checkpoint or per-gate API (MENOS_REQUESTS.md §1, §2) |
| Classical register and feed-forward inspection | Blocked | MENOS runs static circuits (MENOS_REQUESTS.md §5) |
| State inspector: statevector, amplitudes, phases, probabilities, Bloch vectors, reduced density matrices, entanglement, fidelity | Implemented | MENOS's dense engine, checked against exact linear algebra |
| State inspector: full density matrix of a noisy state | Blocked | MENOS returns counts from its exact noisy engine, not the density matrix (MENOS_REQUESTS.md §4) |
| Execution trace of a run | Partial | Events of the stored run (stages, times). Per-instruction events need MENOS (MENOS_REQUESTS.md §2). |
| Shot-level analysis: frequencies, observed vs expected, anomalies, per-bit | Implemented | |
| Individual shots in order | Blocked | MENOS returns counts, not per-shot memory (MENOS_REQUESTS.md §6) |
| Deterministic replay | Implemented | Same seed, same counts |
| Hardware replay | Blocked | Hardware submission is not in this build |
| Error investigation | Implemented | Bad parameters, constructs MENOS refuses, compile mismatches, non-determinism |

## 7.5 Reliability Analyzer (`qaulium.reliability-analyzer`)

| Capability | Status | Notes |
|---|---|---|
| Noise: depolarising (1 and 2 qubit), bit flip, phase flip, amplitude damping, phase damping, thermal relaxation, readout | Implemented | Exact on MENOS; checked against density-matrix evolution |
| Noise: per gate and per qubit, calibration-derived models, export as JSON | Implemented | |
| Noise: correlated multi-qubit noise beyond 2-qubit depolarising | Partial | Any 2-qubit Kraus channel works in the SDK; the designer offers only `depolarizing2` |
| Noise: crosstalk, leakage | Blocked | MENOS qubits are two-level, and channels act only on a gate's own qubits (MENOS_REQUESTS.md §7) |
| Error budget: gates, readout, decoherence, routing, along the circuit, sensitive qubits, alternative compiles | Implemented | Every figure is labelled an estimate |
| Error budget: crosstalk, control | Blocked | No target description has data for them; shown as "not available" |
| Resources, near-term: qubits, ancillas, gates, two-qubit gates, measurements, depth, execution time | Implemented | |
| Resources: T-count, T-depth | Partial | Only when the circuit has an exact Clifford+T form (checked); not for general rotation angles |
| Resources, fault-tolerant: distance, physical qubits, logical error, runtime, magic-state factories | Implemented | Every constant comes from you; formula from Fowler et al. 2012 |
| Verification: exact equivalence, compiled vs source, distributions | Implemented | |
| Experiment reliability: Wilson intervals, homogeneity, drift (5 runs or more), shots needed | Implemented | |
| Experiment reliability: calibration-aware comparison | Blocked | Runs on MENOS have no calibration; hardware runs are not in this build |
| Recommendations with evidence | Implemented | |
| Reports, HTML and JSON | Implemented | |

## Interoperability

| Extension | Capability | Status | Notes |
|---|---|---|---|
| (retired 2.0: Architect covers it) | Export as OpenQASM 2 and 3 with a loss report, checked by reading it back | Implemented | |
| (retired 2.0: Architect covers it) | Check text with Qiskit's reader and MENOS's own | Implemented | |
| (retired 2.0: Architect covers it) | Import onto the canvas | Blocked | Needs `workflow.write`; use the Composer's Import |
| (retired 2.0: Architect, Observatory) | pytket passes, TKET JSON, TKET vs Qiskit compiles, each checked | Implemented | pytket ships with Studio |
| the Cirq and QIR adapters | Conversions | Blocked | Neither library ships with Studio, and installing an extension's dependencies on demand does not exist yet |

## §8: one flow through all five

Implemented. `test_send_to_chain_all_five_describe_one_compile` runs one workflow and target through the
Architect, Observatory, Profiler, Debugger and Reliability Analyzer. It checks they describe the same
compiled circuit, because all of them read one IR, QTD and QEG. Each one's main command is in the Send to
menu.
