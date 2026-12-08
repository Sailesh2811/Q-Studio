# Device Profiles (Phase 2.3, M5)

A Device Profile is a snapshot of one backend's calibration: its qubits, its gates and its layout. The
middleware uses it to build a noise model for rehearsals, to choose layouts, and to notice drift. The code is
`backend/qstudio_middleware/qstudio_middleware/profiles.py`; the plan is `PLAN.md` §6, with conditions C3 and Q4
in §15 and ledger rows 10 and 11.

## Snapshot schema (version 1)

| Field | Type | Unit / meaning |
|---|---|---|
| `schema_version` | int | `1` |
| `backend` | string | The backend's name, e.g. `fake_sherbrooke` |
| `source` | string | `"snapshot shipped with the SDK, not live"` or `"live"` |
| `source_detail` | string | Where exactly, e.g. `qiskit_ibm_runtime.fake_provider.FakeSherbrooke, qiskit-ibm-runtime 0.50.0` |
| `fetched_at` | ISO 8601, UTC | When Studio read it |
| `calibration_date` | ISO 8601 or null | When the provider says it calibrated (`properties().last_update_date`) |
| `num_qubits` | int | |
| `qubits[]` | list | One entry per qubit, by `index` |
| `qubits[].T1`, `qubits[].T2` | float or null | **seconds** |
| `qubits[].readout_error` | float or null | probability; the `measure` instruction's error on that qubit |
| `qubits[].prob_meas0_prep1`, `qubits[].prob_meas1_prep0` | float or null | probabilities, from `properties()` |
| `qubits[].frequency` | float or null | **hertz** |
| `gates[]` | list | One entry per instruction and qubit tuple that has calibration data |
| `gates[].name`, `gates[].qubits` | string, list of int | e.g. `ecr`, `[0, 1]` |
| `gates[].error` | float or null | probability |
| `gates[].duration` | float or null | **seconds** |
| `coupling_map` | list of `[control, target]` or null | Directed edges |
| `basis_gates` | list of string | Every instruction the target supports, sorted (includes `measure`, `delay`, control flow) |
| `dt` | float or null | **seconds** per sample |
| `timing_constraints` | object | `granularity`, `min_length`, `pulse_alignment`, `acquire_alignment`, in units of `dt` |
| `unavailable` | list of string | The path of every value the source does not give |
| `content_hash` | string | sha256 of the canonical JSON (sorted keys, compact separators) of every field above except `fetched_at` and `content_hash` |

**Absent values are null and listed in `unavailable`**, e.g. `qubits[3].frequency`, `gates[reset(0)].error`,
`calibration_date`. Nothing is guessed or defaulted. Instructions that are ideal everywhere in the source
(`delay`, control flow) have no `gates[]` entries; they appear only in `basis_gates`.

Where each value comes from (`from_backend(backend)`, any Qiskit `BackendV2`):

- gate `error` and `duration`: `target[op][qargs]` (`InstructionProperties`);
- `readout_error`: `target["measure"][(q,)].error`;
- `T1`, `T2`, `frequency`: `target.qubit_properties`;
- `prob_meas0_prep1`, `prob_meas1_prep0`, `calibration_date`: `backend.properties()` if the backend has it, else unavailable.

A snapshot is content-hashed, so caches keyed on it go stale when the calibration changes. `fetched_at` is not
hashed: two reads of the same calibration have the same hash.

## Sources

- **SDK snapshots (the default).** `qiskit_ibm_runtime.fake_provider` ships recorded calibration data for its fake
  devices. Profiles built from them say `source: "snapshot shipped with the SDK, not live"`. They are the
  provider's published data, but old: see the calibration dates below.
- **Live (Q4, not done).** One read-only call (`target` / `properties()`) for at most three backends, no jobs and
  no QPU time, run **once, by the user, with their own token**, given only through the SDK's documented
  environment variable `QISKIT_IBM_TOKEN` and set for that one command. The result is stored as a sanitized
  fixture with `source: "live"`. Until that happens, Studio uses SDK snapshots only. Studio's code never
  creates an IBM service connection to build a profile; `from_backend` reads whatever backend it is handed.

Every fixture records its source, its date and its sanitization, and never holds credentials or account
identifiers (C3).

## Fixtures

`tests/fixtures/device_profiles/<Class>.json`, written by `scripts/record_device_profiles.py` from the installed
`qiskit-ibm-runtime` 0.50.0. Each file holds `recorded_at`, `sanitization` (`"none needed: SDK-shipped data
contains no account identifiers"`), `generator` and the `snapshot`.

| Fixture | Qubits | Two-qubit gate | Provider-reported calibration date | Unavailable |
|---|---|---|---|---|
| `FakeSherbrooke` | 127 | `ecr` | 2025-02-26T14:43:10-05:00 | `reset` errors (127) |
| `FakeTorino` | 133 | `cz` | 2025-02-26T15:26:08-05:00 | qubit frequencies (133), `reset` errors (133) |
| `FakeManilaV2` | 5 | `cx` | 2024-05-27T15:27:23-03:00 | `reset` errors (5) |

```bash
uv run --offline python scripts/record_device_profiles.py          # (re)record; unchanged content is left as is
uv run --offline python scripts/record_device_profiles.py --check  # fails if a fixture is stale vs the installed SDK
```

The `--check` compares content hashes, so upgrading `qiskit-ibm-runtime` (which changes `source_detail` and
possibly the data) makes it fail until the fixtures are re-recorded.

## Noise model

`noise_model(profile)` rebuilds a Qiskit `Target` from the snapshot (`to_target`) and passes it to Qiskit Aer's
`NoiseModel.from_backend`, so it has exactly that function's semantics:

- on each calibrated gate, a depolarizing error plus a thermal relaxation error (from T1, T2 and the gate's duration);
- thermal relaxation on `delay` instructions;
- a single-qubit readout error per qubit. By default it is symmetric, from the measure error, as
  `from_backend` does. With `asymmetric_readout=True` it uses `prob_meas1_prep0` and `prob_meas0_prep1` where
  both are available.

The test suite checks that the model built from the FakeManilaV2 snapshot is equal (`==`) to
`NoiseModel.from_backend(FakeManilaV2())`, and that a Bell circuit's distributions under the two agree within a
total variation distance of 0.04 at 8192 shots each.

**What the noise model does not model** (`NOISE_MODEL_OMISSIONS`, shown verbatim):

- crosstalk and ZZ coupling between qubits
- coherent (unitary) errors such as over-rotation and miscalibration
- leakage out of the computational subspace
- correlated (multi-qubit) readout errors
- drift of the calibration over time (the model is one fixed snapshot)

So the benefit of techniques that act on these effects (for example dynamical decoupling against ZZ, or
twirling against coherent errors) cannot be shown on this simulator.

## Drift

`diff(old, new, threshold_rel=0.25)` compares two snapshots of the same backend. The threshold is the policy's
`thresholds.drift_flag_rel`; the caller passes it in. The report lists each changed field with its old and new
value and `rel = |new - old| / |old|`, and the paths that are flagged:

- `changed`: flagged when `rel` exceeds the threshold. A change from exactly 0 has no relative size (`rel` is null) and is flagged;
- `became_unavailable` / `became_available`: a value turned null, or appeared. Always flagged;
- `added` / `removed`: a qubit or gate entry appeared or disappeared. Always flagged;
- `structure`: `num_qubits`, `coupling_map`, `basis_gates` or `timing_constraints` changed. Always flagged.

Unchanged fields are not listed; `compared` counts every field compared.

## Store and extension points

- `ProfileStore` is the interface: `put(snapshot)`, `latest(backend)`, `history(backend)` (oldest first).
  `MemoryProfileStore` implements it in memory; the API's SQL store implements it with org scoping.
- `PulseData` is an empty, documented interface for future pulse-level partners. **It is not implemented**;
  Studio works at circuit level only.
