## 2.0.0 (2026-12-09)
- Debug session: step over, step into, step out and run, with a call stack for composite and custom gates.
- Breakpoints on an instruction, an instruction name or a condition (probability, entropy, purity, Bloch component, classical bit, fidelity).
- Checkpoints, restore, and replay from a seed; pause and cancel at instruction boundaries.
- Invalid-instruction detection and instruction dependency tracking.
- Inspectors, all labelled simulator-only: statevector, density matrix, reduced states, draggable Bloch sphere, entanglement, fidelity to a reference.
- Hardware-observable view from counts only, with one- and two-qubit tomography estimates.
- Classical register and measurement inspection; execution trace with per-event inspection.
- Shot-level and measurement-distribution analysis; MENOS compared with exact linear algebra and Aer when installed.
- Failure reproduction bundles and a Reproduce command.
- Circuits can be pasted as OpenQASM as well as taken from the open workflow.
- The core lives in the SDK (`qaulium_sdk.debugging`); the extension is a thin service over it.

## 1.0.0
- First release: instructions, state inspector, breakpoints, shots, replay, error investigation, run trace.
