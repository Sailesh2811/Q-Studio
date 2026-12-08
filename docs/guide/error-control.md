# Error control

> **Status: Shipped as observe-only.** Stage S5 (Error suppression) works out which error-suppression and
> mitigation techniques fit your run's backend and **records** them. In this release it applies nothing and passes
> nothing to the hardware: S5 is in observe mode in this release. On the ideal
> simulators S5 is skipped. **No benefit is claimed:** Studio has not measured one for these techniques.
>
> Quantum error correction (QEC) is **not in this release**: there is no QEC node, template or code.

## What S5 records

For each run, the Stage details of S5 list the recipe for the backend's class: each technique, whether it would be
applied, and its benefit label. The table is static (`backend/qstudio_middleware/qstudio_middleware/control/`);
it is not chosen or ranked from calibration data.

| Technique | Ideal simulator | Noisy simulator | IBM hardware | On by default |
|---|---|---|---|---|
| Error-aware layout | not applicable | Studio's code | Studio's code | noisy simulator, IBM hardware |
| Dynamical decoupling | not applicable | not applicable (no idle noise modelled) | IBM's option | IBM hardware, when the device reports timing data |
| Readout mitigation (distributions) | not applicable | Studio's code | Studio's code | noisy simulator, IBM hardware |
| Readout mitigation (expectation values) | not applicable | Studio's code | IBM's option | noisy simulator, IBM hardware |
| Pauli twirling | not applicable | Studio's code | IBM's option | off |
| Zero-noise extrapolation | not applicable | Studio's code | IBM's option | off |

"On by default" is what the recipe would use **once S5 is promoted**. Today, for IBM hardware, S5 only records
the options it would pass; the Stage details say "nothing is passed until S5 is promoted". It also records the
estimated layout cost of each candidate layout, and leaves the compile unchanged.

Options you set yourself in a run's conditions (`provider_options`) are passed as you give them, and S5 does not
add its own.

## What is not included

- **QEC** (encoding logical qubits, decoding syndromes): not in this release.
- Pulse-level control: out of scope.
- Choosing or ranking recipes per device from calibration data: excluded pending legal review.
- Any measured improvement: the "benefit" labels say "benefit not measured in Studio" where they apply.

