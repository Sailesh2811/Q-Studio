## 2.0.0 (2026-12-09)
- Circuit designer view: drag and drop onto qubit wires, controlled and multi-controlled gates (open controls too), parameter expressions, custom gates defined as sub-circuits (group a selection, edit the definition), reusable blocks kept in the extension's data folder, classical registers, measurement, conditions and if-blocks with else, composition and decomposition (checked equal for small unitary circuits), undo and redo, validation by the SDK.
- Import and export: OpenQASM 2 and 3, Qiskit Python text, Cirq Python text, pytket JSON (when pytket is installed). QIR reports "not available: needs qiskit-qir" when that package is missing. The open workflow's quantum stages import with its Qaulium IR hash.
- Instruction set explorer: exact matrices and properties per instruction, native-gate compatibility of the designed circuit, comparison of any number of targets with duration and error ranges.
- Hardware topology view: connectivity graph with calibration overlays, native gates per qubit, logical-to-physical placement and link usage of the compiled circuit.
- Simulator: step-by-step state evolution with probabilities, amplitudes, Bloch spheres, entanglement entropy and unitary, by exact linear algebra, cross-checked against MENOS; counts on MENOS for circuits with measurements.
- Architecture profiles: the eight technology templates now say what each model is, its strengths and constraints, and what Studio can do with it. Still labelled models with no numbers.
- Compatibility verdict also checks a circuit from the designer.
- Reusable logic moved to the SDK (`qaulium_sdk.design`).

## 1.0.0
- First release: compatibility verdict, instruction set explorer, architecture visualiser, instruction simulator, circuit designer, technology templates.
