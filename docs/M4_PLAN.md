# M4 Plan (status: implemented) — PennyLane adapter + backends, QPU adapters, SDK parity

## Scope (spec §4.4–4.5, acceptance test 7)
- **PennyLane adapter** (`qstudio_compile/pennylane_adapter.py`) lowers a fragment into a PennyLane quantum function, built in the same walk that emits inspectable PennyLane Python:
  - subroutine `call`s map to `qml.ctrl`, `qml.adjoint` and repetition;
  - parameters are bound per run;
  - Qiskit bit order is preserved for counts;
  - `prep` maps to `StatePrep` with reversed wires.
  - Unsupported, with a clear message: classically controlled `if` blocks, `reset`, and gates applied to a qubit after it was measured (true mid-circuit measurement).
- **PennyLane backends:** `pennylane_default` (`default.qubit`) and `pennylane_lightning` (`lightning.qubit`), each with its own condition set.
  - Counts come from finite-shot sampling (seeded).
  - Expectations are exact (analytic) unless the conditions ask for shots.
  - Their targets declare no dynamic-circuit support, so routing never sends feed-forward stages there.
- **IBM Runtime adapter** (`qstudio_exec/ibm.py`):
  - Credentials come only from the environment or `qstudio.toml` (`QISKIT_IBM_TOKEN`, `QISKIT_IBM_INSTANCE`, `QISKIT_IBM_BACKEND`). Without them the target is reported unavailable with the reason.
  - Circuits are transpiled against the device target and run with `SamplerV2`, with counts per classical register.
  - `QSTUDIO_IBM_FAKE_BACKEND=FakeManilaV2` (or another fake) runs the identical code path locally on Qiskit's fake backends, so the adapter is tested without credentials.
- **Amazon Braket stub** (`qstudio_exec/braket.py`): listed as a QPU and always unavailable with an explicit "stub in Phase 1" reason. Running on it raises `BackendUnavailable`.
- **UI:**
  - Backends are grouped Simulators / QPUs, each showing its own condition set.
  - Unavailable QPUs show why.
  - A noise model can be picked for Aer shot-based runs.
- **Test 7 (SDK parity):** acceptance tests 1–3 run on Aer and on PennyLane. The final distributions must match within a total-variation-distance bound at a fixed shot count, and the key outcome must agree (positives, factors 3 × 5, `1011`).

## Verification
- `uv run pytest` (all; `-m parity` for test 7).
- IBM adapter: fake-backend test.
- Unavailable-credential tests.
- Frontend type-check, lint and tests.
- A headless browser run choosing a PennyLane backend.
