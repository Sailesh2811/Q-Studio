## 2.0.0 (2026-12-09)
- Pipeline view: nine stages as boxes with measured counts and time; selecting a stage shows its input, output, diff and passes.
- Transformation history and gate counts after each change; source-to-target diff.
- Qubit mapping, SWAP insertion analysis and a reconstructed source-to-target instruction mapping that reports what it could not attribute.
- Dependency analysis of the source and compiled circuits.
- Compile time over repeated fresh compiles, peak Python allocations and process size; optimisation levels compared.
- Optimisation laboratory with layout methods; routing and layout strategy comparison (Qiskit's installed methods, pytket if installed).
- Custom passes: register a Python `run(circuit)`, checked for the same operation on test circuits, saved in the extension's data folder, run in the pass harness and listed in the laboratory. Two bundled algorithms.
- Recommendations try the action they suggest and cite the measured result.

## 1.0.0
- First release: pipeline, performance, optimisation lab, recommendations, pass harness.
