# Quantum Architect

Targets, instructions and circuits, from what Qaulium Studio knows about each target (its QTD).

- **Compatibility**: compiles the open workflow for a target (without running it) and says whether it fits, and exactly why not: too many qubits, instructions the target lacks (and that the compiler translated), SWAPs routing added, measurements the target cannot do mid-circuit.
- **Instruction set**: every instruction of a target with its arity, parameters, definition, where it may act, duration and error where the target gives them (else "not available"), exact matrices; compare two targets.
- **Architecture**: the coupling graph and its directed edges, per-qubit calibration (T1, T2, readout), per-edge errors and durations, native instructions per qubit, timing; compare two targets. Technology templates (superconducting, trapped ion, neutral atom, photonic, spin, annealing, analogue, measurement-based) describe computational models in words, with no values, and are labelled templates.
- **Instruction simulator**: the exact matrix of one instruction, an input and output state, probabilities, Bloch vectors, a parameter sweep, and its decomposition on a target checked to be the same operation. An inspection aid on small systems, not a device simulation.
- **Circuit designer**: write a circuit (OpenQASM 3, with a gate palette), check it, see its final state from MENOS and compile it for a target.

Permissions: read the open workflow, compile circuits, run MENOS (for the designer's final state).
