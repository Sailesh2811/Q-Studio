# Circuit lab

Write gates, see the probabilities. This runs the canvas composer's own
statevector simulator in your browser — no server needed — so the numbers are
the ones the composer's live preview shows.

<CircuitLab />

## Interference, step by step

Start from **Phase kickback**: the target qubit is prepared in |−⟩, so the
CNOT writes a phase onto the control instead of flipping the target, and the
final Hadamard turns that phase into a definite 1 on qubit 0. Delete the
`x 1` line and the effect disappears.

<CircuitLab preset="Grover (2 qubits, marks 11)" />

One Grover iteration on 2 qubits finds the marked state with certainty:
the oracle (`cz`) flips the sign of |11⟩, the diffuser reflects about the
mean. Change the oracle (e.g. `x 0` before and after the first `cz`) to mark
another state.

Paste the OpenQASM into a [Circuit Block](/guide/composer) to use it in a
workflow.
