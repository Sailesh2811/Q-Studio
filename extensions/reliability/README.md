# Qaulium Quantum Reliability Analyzer

How reliable a workload is likely to be on a target, and how reliable its results have been. Every number is labelled **computed** (exact from the circuit or a target description), **simulated** (a noise model run on MENOS), **measured** (counts of runs) or **estimated** (a model under assumptions that are listed with it). A theoretical estimate is never shown as a measurement.

## What it does

- **Noise**: simulate a noise model exactly on MENOS (density-matrix engine) and compare with the ideal distribution (total variation distance with a shot-noise interval, Hellinger fidelity). Channels: depolarizing, two-qubit depolarizing, bit flip, phase flip, amplitude damping, phase damping, thermal relaxation, generalised amplitude damping, Pauli, coherent over-rotation, correlated two-qubit Pauli, spectator crosstalk, a *leakage proxy*, your own Kraus operators, and readout error; per gate and per qubit. The model can come from the target's recorded calibration, one channel from the form, or a model document.
- **Noise designer** (a view): add rules gate by gate and qubit by qubit, import a target's calibration as rules, validate, preview on the open workflow, keep several configurations and compare them, export (JSON `qaulium-noise-model/v1`, generated Qiskit code, and the Aer `NoiseModel` as a dictionary when `qiskit-aer` is installed), and keep named models in the extension's data folder.
- **Error budget** (an estimate): single- and two-qubit gate error, readout, decoherence, idle-period exposure, routing overhead, a crosstalk analysis (computed from the schedule and coupling map; an error figure only if you give a strength), error-sensitive regions, and an estimated fidelity with its assumptions.
- **Resources**: near-term counts for the compiled circuit (qubits, ancillas, gates, two-qubit gates, depth, measurements, execution time from the target's recorded durations); T-count and T-depth only where an exact Clifford+T form exists. A fault-tolerant **model**: surface-code distance and physical qubits from p_L ≈ A (p/p_th)^((d+1)/2) (Fowler, Mariantoni, Martinis & Cleland, 2012), runtime, 15-to-1 magic-state distillation levels (Bravyi & Kitaev, 2005), and rotation synthesis (Ross & Selinger, 2016). The constants are yours, or the named preset `fowler2012`.
- **Verify**: the compile against its source, every optimisation level, exact unitary and state comparison, Pauli-observable comparison, randomised testing on random inputs, and comparison of measured distributions (bootstrap interval and a Monte Carlo test).
- **Regression**: keep the workflow's circuit and its compile as a named baseline and compare later versions (text, equivalence, metrics, exact output distribution).
- **Across runs**: Wilson intervals, pairwise run comparison, shot-noise dispersion, drift (from 5 runs), calibration-aware grouping when the runs' records carry a calibration, shot-count analysis and a reproducibility verdict from stated rules.
- **Recommendations** (fixed rules over the budget) and **Report** (HTML and JSON).

## What it does not do

- MENOS qubits have two levels: leakage to a third level cannot be simulated; `leakage_proxy` is a labelled stand-in.
- A target description has no crosstalk, leakage or control-error data; those strengths are yours.
- Calibration figures are the recorded snapshot's, not a live device's.
- Exact checks stop at 12 qubits (unitary), 20 (state) and 16 (randomised).
- Spectator crosstalk cannot be exported to an Aer `NoiseModel`.

Permissions: read the open workflow, compile circuits, run circuits on MENOS, read your runs.
