# Compiler Observatory

What Qaulium Studio's compiler does to your workflow, measured on a real compile (the workflow is not run).

- **Pipeline**: every pass in order (Qiskit through its documented callback; TKET pass by pass): time, operations, two-qubit gates, depth, SWAPs, what it added and removed, and the circuit after each change as a diff you can copy out. The spec's stages (parsing, semantic analysis, IR generation, initialisation, layout, routing, translation, optimisation, scheduling, code generation) are mapped onto Studio and the passes that ran; a stage that did not run says "not present in this compile".
- **Performance**: compile time, per-pass and per-stage time, peak Python memory, counts after each changing pass, and the machine it was measured on.
- **Optimisation lab**: targets × levels × compilers × routing methods, each compiled now and checked to compute the same operation.
- **Recommendations**: deterministic rules (excessive SWAPs, poor mapping, decomposition overhead, excess depth, expensive multi-qubit gates, poor native compatibility, redundant operations, idle time) that fire only on this compile's numbers and say what they saw.
- **Pass harness**: apply extra Qiskit passes after the compile and verify the result is still the same operation.

Not available: tracing each compiled instruction back to its source instruction (Qiskit's passes do not keep instruction identity; the diffs show where each change happened); running passes contributed by other extensions.

Permissions: read the open workflow, compile circuits.
