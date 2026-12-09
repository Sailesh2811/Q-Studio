# Qaulium Quantum Compiler Observatory

Status: Beta. What Qaulium Studio's compiler does to your workflow, measured on a compile that runs now (the workflow is not run). The analysis lives in the SDK (`qaulium_sdk.passes`); this extension lays it out.

- **Pipeline**: nine stages (source program, Qaulium IR, high-level optimisation, qubit mapping, routing, instruction translation, low-level optimisation, instruction scheduling, target executable) as boxes with measured counts and time. Click a stage to see the circuit going in, the circuit coming out, the diff and the passes in it. Below: every pass in order, the transformation history (passes that added or removed instructions), the gate counts after each change, and the source-to-target diff.
- **Mapping and SWAPs**: logical-to-physical qubits and the routing permutation, SWAPs by pass and by physical pair, and each source instruction followed to the compiled instructions it became.
- **Dependencies**: layers, parallelism, one critical path, interacting qubit pairs and independent qubit groups, for the source and the compiled circuit.
- **Time and memory**: wall-clock compile time over repeated fresh compiles, peak Python allocations (tracemalloc), process size, per-pass and per-stage time, and the four optimisation levels compared.
- **Optimisation lab**: targets, levels, compilers, routing and layout methods, each compiled now and checked to compute the same operation; registered algorithms are listed with their measured effect.
- **Routing strategies**: every routing (or layout) method of the installed Qiskit, and pytket if installed.
- **Recommendations**: rules that fire on this compile's numbers; where they suggest an action, the action is tried and its result is in the evidence.
- **Run passes / Register a pass**: apply Qiskit passes, two bundled algorithms (`cancel-adjacent-inverses`, `merge-rotations`) or a pass you wrote (`run(circuit)` taking and returning a Qiskit circuit). A new pass is run in the extension's process on test circuits and must keep their operation before it is saved in the extension's data folder.

Not available or limited: Qiskit does not say which pass-manager stage ran a pass, so stages are assigned by pass order and name; Qiskit keeps no instruction identity, so the source-to-target instruction table is reconstructed and says how many compiled instructions it could not attribute; circuit text is recorded only after passes that change gate counts, up to 2,000 operations.

Permissions: read the open workflow, compile circuits.
