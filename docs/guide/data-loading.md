# Data Loader

> **Status: Shipped.** Stage S2 of the [pipeline](/guide/pipeline) measures a loader's depth against fidelity and records a recommendation; it changes nothing (observe-only).

The **Data Loader** node puts classical numbers into a quantum register. It's in the palette under *input*.

| kind | what it does | qubits | cost |
|---|---|---|---|
| `angle` | one qubit per value, rotated by `ry(value)` (values are angles in radians) | one per value | one gate per qubit |
| `amplitude` | the normalised values become the register's amplitudes, exactly | n for up to 2ⁿ values (zero-padded) | grows like 2ⁿ: 1,022 two-qubit gates at 10 qubits |
| `mps` | the same amplitudes, approximately: `layers` staircases of two-qubit gates | as above | about 3(n − 1) two-qubit gates per layer |

For `mps`, the inspector has a **depth ↔ fidelity** slider (the number of layers). Under it, the node shows:
- its depth and two-qubit gates, as compiled for MENOS;
- the loaded state's fidelity to your data, simulated exactly on MENOS;
- the exact `amplitude` loading of the same data, for comparison.

Smooth data needs few layers. Measured on this machine:

| 12 qubits | 2-qubit gates | depth | fidelity |
|---|---|---|---|
| exact amplitude loading, Gaussian | 4,094 | 4,368 | 1 |
| `mps`, 1 layer | 32 | 65 | 0.99829 |
| `mps`, 2 layers | 58 | 73 | 0.99968 |
| `mps`, 4 layers | 116 | 95 | 0.99992 |

Log-normal and heavy-tailed (Lévy) densities behave alike.

**Where the data comes from:** the `data` parameter, or a list of numbers from an earlier stage through the `data` input. The loader prepares from \|0…0⟩, so it starts a register; it isn't a gate and can't be controlled or inverted.

**From code:** `DataLoader(n=10, kind="mps", data=values, layers=2)`.
