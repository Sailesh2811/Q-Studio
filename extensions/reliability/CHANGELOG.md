# Changelog

## 2.0.0 (2026-12-09)

- Noise: generalised amplitude damping, Pauli, coherent over-rotation, correlated two-qubit Pauli, spectator crosstalk, a labelled leakage proxy and custom Kraus channels, with per-gate and per-qubit rules; circuits for large devices run on the qubits they use.
- Noise designer view: rules per gate and qubit, calibration import from a target, validation, preview, comparison of configurations, export (JSON, Qiskit code, Aer `NoiseModel` dictionary when `qiskit-aer` is installed), saved models.
- Error budget: idle-period exposure, a crosstalk analysis, error-sensitive regions and an estimated fidelity with its assumptions.
- Resources: surface-code distance, physical qubits and runtime from cited formulas, 15-to-1 magic-state distillation, rotation synthesis, a named constants preset, execution time for a shot count.
- Verify: unitary, state, Pauli-observable and randomised checks, measured-distribution comparison with an interval and a test, validation of every optimisation level.
- Regression baselines stored in the extension's data folder.
- Across runs: pairwise comparison, dispersion, Spearman drift check, calibration-aware grouping, shot-count analysis and a reproducibility verdict; counts can also be pasted.
- Reusable core in `qaulium_sdk.reliability`.

## 1.0.0

- First release: noise models on MENOS, error budget, resource estimate, verification, reliability across runs, recommendations, saved reports.
