# Qaulium Quantum Architect

Design quantum circuits, explore instruction sets and hardware topologies, simulate instructions and check what fits a target. Every number comes from a computation (exact linear algebra, MENOS, Studio's compiler) or from a target description (QTD); where a target gives nothing, the view says "not available".

Status: Beta (version 2.0.0 with Qaulium Studio 0.9.0-beta.1).

## Circuit designer
- Drag gates from the palette onto qubit wires. Gates come from Qiskit's standard gate set (single qubit, rotations and phase, two and three qubit, and the rest), plus measure, reset and barrier.
- Controlled and multi-controlled gates: set "Controls on drop" before dropping a gate, or add controls in the inspector. A control can be open (fires on 0).
- Parameters are numbers or expressions (`pi/2`, `2*theta`, `sqrt(2)`); they are edited in the inspector and checked by the service.
- Custom gates are sub-circuits: select operations and Group into gate, then Edit definition (with named parameters, used as expressions inside). Reusable blocks are saved circuits kept in the extension's data folder; insert one inline or as a gate on chosen qubits.
- Classical registers, measurement into a bit, and conditions: any gate can be conditioned on a register or bit value, and operations can be wrapped in an if-block (with else), written as OpenQASM 3 `if`.
- Compose and decompose: insert blocks; decompose custom gates, one level of Qiskit's definition, fully to one- and two-qubit gates, or into a basis you name. When the circuit is unitary and has at most 12 qubits, the result is checked equal to the original (exact, up to global phase).
- Undo and redo, validation by the SDK after every change (problems are listed and the operations highlighted).
- Import and export (below).

## Instruction set
Instructions of a target with arity, parameters, qubit sets, duration and error ranges as the description gives them; click one for its exact matrix (closed forms where the entries are recognised), unitarity, Hermiticity, Clifford and eigenphases. Compare several targets; see which gates of your circuit are native on each.

## Hardware topology
The connectivity graph of a target with overlays for readout error, T1, T2, frequency and link errors when the description has them; native gates per qubit; for the designed circuit, the compiler's logical-to-physical placement, the qubits after routing, and the links the compiled circuit uses. The drawing positions are computed and carry no physical meaning.

## Simulator
One instruction on an input state, or the designed circuit step by step: probability distribution, amplitudes, a Bloch sphere per qubit, entanglement entropy and the unitary so far, by exact linear algebra (up to 10 qubits, until the first measurement, reset or classical control). MENOS cross-checks the final state and samples counts for circuits with measurements.

## Architecture profiles
Eight labelled models, in words: superconducting, trapped ion, neutral atom, photonic, spin, quantum annealing, analog and measurement-based. They are not devices and carry no calibration or performance numbers. Each says what Studio can and cannot do with that model (annealing, analog and measurement-based models are outside Studio's gate-model pipeline).

## Compatibility
Compiles the open workflow, or the designed circuit, for a target without running it and says whether it fits and exactly why not.

## Interoperability
| Format | Export | Import | Note |
|---|---|---|---|
| OpenQASM 3 | yes | yes | custom gates, registers, if-blocks |
| OpenQASM 2 | yes | yes | refused with the reason when the circuit uses what version 2 cannot hold |
| Qiskit (Python) | yes | no | text only; never executed here, and Python source is never imported |
| Cirq (Python text) | yes | no | generated text, not run here; gates with no exact Cirq form are listed and left out |
| TKET (pytket JSON) | yes | yes | needs pytket and pytket-qiskit; pytket passes can be applied |
| QIR | adapter | no | "not available: needs qiskit-qir" unless that package is installed; not exercised in this build |
| Qaulium IR | n/a | workflow stages | a workflow's IR is a graph of nodes, not a gate list; the open workflow's quantum stages import into the designer |

## Limits
- MENOS runs static circuits: a circuit with mid-circuit measurement or an if-block is designed, validated and exported, and simulated exactly up to its first measurement, but MENOS refuses to run it.
- The designer edits a circuit of its own; it cannot change the open workflow (Studio has no workflow write bridge yet).
- Up to 24 qubits in the designer, 10 for exact state evolution.
- Global phase is not part of a design; imports report when it was dropped.

Permissions: read the open workflow, compile circuits, run MENOS.
