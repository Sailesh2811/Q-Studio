# Requests to MENOS

Capabilities the first-party extensions need from MENOS that it does not offer yet. Each says what is
missing, why, and what is done instead. See docs/extensions/CAPABILITY_MATRIX.md.

## 1. Checkpoints (save and restore a simulation state)
**Who needs it:** Quantum Debugger (checkpoints, cheap stepping).
**Today:** each step simulates the circuit's prefix from the start, so N steps cost N runs. The debugger
shows this cost.
**Request:** `Result.checkpoint()` and `run(circuit, from_checkpoint=…)` for the dense engine.

## 2. Per-gate stepping and per-instruction events
**Who needs it:** Quantum Debugger (pause, step, per-instruction trace).
**Today:** stepping uses prefixes (see §1); the trace has stage-level events only.
**Request:** a stepping session (`session.step(n)`, `session.state()`), plus an optional event log with
instruction index, time and engine.

## 3. Capabilities API
**Who needs it:** every extension (what can this engine run, before trying).
**Today:** `qstudio_exec.menos_backend.unsupported()` re-implements MENOS's limits, and mistakes show up
only when MENOS refuses.
**Request:** `menos.capabilities()` → supported operations, maximum unitary arity, noise channels, engines
and their limits.

## 4. Density-matrix output
**Who needs it:** Quantum Debugger (state of a noisy circuit), Reliability Analyzer (exact noisy
probabilities without sampling).
**Today:** the exact noisy engine returns sampled counts only; noisy states are not shown.
**Request:** `RunOptions.want_density_matrix` for the exact noisy engine (small systems).

## 5. Mid-circuit measurement, reset and classical control
**Who needs it:** Quantum Architect (running conditional circuits), Quantum Debugger (classical registers,
feed-forward), Quantum Profiler (classical intervals).
**Today:** MENOS runs static circuits; these circuits are refused with MENOS's reason.
**Request:** dynamic circuits on at least the dense engine.

## 6. Per-shot memory
**Who needs it:** Quantum Debugger (individual shots in order, correlations between shots).
**Today:** counts only.
**Request:** `RunOptions.memory = True` → the outcome of each shot.

## 7. Leakage and crosstalk models
**Who needs it:** Reliability Analyzer (noise designer, error budget).
**Today:** qubits are two-level and channels act on a gate's own qubits; both models are left out, with
the reason given.
**Request:** channels on qubits a gate does not act on (crosstalk, applied per gate); qutrit leakage
levels, or a documented leakage approximation.
