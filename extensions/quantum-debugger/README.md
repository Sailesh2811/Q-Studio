# Quantum Debugger

Step through the open workflow's circuit and look inside it, on a simulator.

- **Instructions**: the stage's circuit before compiling, each instruction with its qubits, bits, parameters and the workflow node it came from.
- **State**: simulate up to an instruction on MENOS's dense engine and see the amplitudes and phases, probabilities, each qubit's Bloch vector, reduced density matrices and entanglement (entropy of each qubit's reduced state); checked against exact linear algebra.
- **Breakpoints**: run forward to an instruction, or until a condition on the state holds (p(011) > 0.4, entropy(q2) > 0.5).
- **Shots**: MENOS's counts against the exact distribution: chi-squared test, total variation distance, 99% intervals, outcomes that should not happen, per-bit frequencies.
- **Replay**: the same seed gives the same counts; another seed differs only statistically.
- **Errors**: unbound or bad parameters, constructs MENOS cannot run, the compiled circuit not matching its source, instructions left outside the target's set, non-determinism.
- **Trace**: the events of a stored run on a timeline.

How stepping works: each step is one MENOS run of the circuit up to that instruction (MENOS has no checkpoint or per-gate stepping; the cost is shown). Mid-circuit measurement, resets and classical control are not stepped (MENOS runs static circuits). Only simulators have a state to show; hardware runs can only be reconstructed from their records.

Permissions: read the open workflow, compile circuits, run MENOS, read your runs.
