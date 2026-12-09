# Qaulium Quantum Debugger

Step through the open workflow's circuit (or OpenQASM you paste) and look inside it, on a simulator, while keeping clear what a real device could show.

## Simulator-only and hardware-observable

- **Simulator-only** (every such view is labelled): the statevector, amplitudes and phases, the density matrix, reduced states, Bloch vectors, entanglement measures, fidelity to a reference. They exist inside a simulator. A real device exposes none of them, and an unknown hardware state cannot be inspected directly.
- **Hardware-observable**: measurement outcomes (counts), and estimates built from many shots of repeated preparations, such as one- and two-qubit tomography. The **Hardware view** uses counts only and lists what is not observable.

## Debug session

- Stepping: **step over** (a custom or composite gate runs whole), **step into** (enter its definition), **step out**, **run**. A call stack shows where you are.
- Breakpoints: before an instruction, before an instruction name (`cx`, `measure`), or on a condition: `p(011) > 0.4`, `entropy(q2) > 0.5`, `purity(q1) < 0.9`, `bloch(q0).z > 0.5`, `bit(c0) == 1`, `fidelity() < 0.99`. Conditions can be combined with an instruction.
- Checkpoints: save and restore by name. Restoring replays from the seed, so mid-circuit measurement outcomes repeat exactly.
- Pause and cancel: at instruction boundaries only. The view runs forward in chunks of 25 instructions and stops between them. A single MENOS call cannot be paused in the middle of a gate.
- Invalid instructions are found before anything runs: unbound or non-finite parameters, opaque instructions with no matrix or definition, non-unitary matrices, classical control flow, too many qubits; warnings for gates after a measurement and overwritten bits.
- Dependencies: each instruction depends on the latest earlier one on each of its qubits and classical bits; parallel layers and the longest chain are shown.
- Classical registers and the measurement log (a mid-circuit measurement is a seeded sample that collapses the simulated state).
- Inspectors: statevector (probability bars coloured by phase, amplitude table), Bloch sphere (draggable SVG), density matrix and reduced states, entanglement (per-qubit entropy, entropy across cuts, pairwise concurrence), fidelity to a reference state.
- Engines: the state at a step recomputed by MENOS, Qiskit's exact `Statevector` and Aer (when installed), with the fidelity of each. Whole-circuit **Engines** tab: MENOS against exact linear algebra and Aer, statevector and counts.
- Trace: every step, entry/exit, measurement, breakpoint, checkpoint and pause as an event; *Inspect* returns to the state after it.
- Bundle and **Reproduce**: circuit, seed, steps, breakpoints, checkpoints, reference and the failure or expected state, to rebuild the same state or failure elsewhere.

Other tabs: **Instructions** (before compiling, with dependencies and checks), **Shots** (MENOS counts against the exact distribution: chi-squared, TVD, 99% intervals, anomalies, per-bit and pair statistics, convergence of an ordered sample), **Replay** (same seed, same counts), **Errors** (compiler and support checks), **Run trace** (events of a stored run).

## How it works, and what it cannot do

Stepping uses exact statevector linear algebra (up to 16 qubits), because MENOS has no per-gate or checkpoint API. MENOS is the primary engine for the cross-check at a step and for every shot-based analysis, through the SDK's engine module; a circuit it cannot run is refused with its reason. Aer, when installed, runs in a child process.

- Classical control flow (if, while, for) is refused with a reason.
- MENOS returns counts, not shots in order. The ordered shot sample is drawn by the SDK from the exact distribution and labelled simulator-generated.
- After a mid-circuit measurement no other engine is compared, and the hardware view is refused.
- A hardware run can be reconstructed from its program and records; it does not replay the device's physics.

Permissions: read the open workflow, compile circuits, run MENOS, read your runs.
