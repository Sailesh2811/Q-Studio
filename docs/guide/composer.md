# Circuit composer

> **Status: Shipped.** Imported Qiskit and PennyLane code is read, never run. Running code in a sandbox container is not in this release on hosted Studio.

A **Circuit Block** is a circuit you author yourself. The composer is where you draw it. Whatever you build here *is* the block's behaviour — it is saved as the same gate list the backend runs, with nothing translated.

## Open it

- **double-click** a Circuit Block, or
- right-click → **Edit circuit**, or
- right-click → **Settings** → **Edit circuit**.

![The composer](/img/composer.png)

## The four areas

| area | use |
|---|---|
| **Left — gate palette** | Drag a gate onto a wire (or click to add it on the selected wire). H, X, Y, Z, S, S†, T, T†, √X, RX, RY, RZ, P, U, CX, CZ, SWAP, CCX, RZZ, Measure, Barrier, Reset. The **Controlled** builder adds up to 8 controls to X, Z or P, and 1 control to Y, H, RX, RY, RZ or SWAP. |
| **Centre — circuit** | Wires `q0…` with gates in columns. Click a gate to select it; drag it to another wire or column; **Delete** removes it. |
| **Bottom of centre — inspector** | For the selected gate: its wires, number of controls, and its parameters. |
| **Right — OpenQASM 3 / Import, and Preview** | The circuit as text (editable), code import, and a live probability preview. |

The header holds the **qubit count** (`−` / `+`, 1–20) and live depth / op count. The count is the block's `QReg[n]` width: it can't shrink below a wire that is in use.

## Parameters and θ symbols

Gate angles accept:

| you type | meaning |
|---|---|
| `0.5` | a number |
| `pi/2`, `-(pi+1)*2` | arithmetic with `pi` |
| `theta[0]`, `2*theta[1] + pi/4` | a **symbol** used affinely |

Symbols are **inputs of the block**. Add `theta[0]` and the block grows a `theta (θ)` input on the canvas; connect a `Params` output (for example a trained weight vector) to it, or give preview values in the composer. Remove the last use and the input — and any connection to it — disappears.

## OpenQASM 3, both ways

The text view is regenerated from the circuit on every edit. Edit the text and, after a short pause, it is parsed by the backend's parser and the circuit updates. A parse error is shown under the text and **the circuit keeps its last valid version**.

```c
OPENQASM 3.0;
include "stdgates.inc";
input float[64] theta_0;      // theta[0]
qubit[3] q;
h q[0];
ctrl(2) @ z q[0], q[1], q[2]; // a Z with two controls
rz(2.0*theta_0 + 0.25) q[1];
```

Conventions: a symbol `name[i]` is written `name_i`; a conditional on one bit is `if (c[k] == true) { … }`; `else` branches are not supported.

## Import code

**Import** tab → choose the language → paste → **Replace circuit**.

| language | understood |
|---|---|
| OpenQASM 3 | everything Qiskit's importer reads; custom `gate` definitions are expanded |
| Qiskit (Python) | `QuantumCircuit(n)`, gate methods (`h`, `cx`, `rz`, `mcx`, `measure`, `measure_all`, `barrier` …), `Parameter`, `ParameterVector`, `math.pi`, `for i in range(…)` |
| PennyLane (Python) | `qml.device`, a QNode function, `qml.Hadamard`, `CNOT`, `RX/RY/RZ`, `Rot`, `Toffoli`, `IsingZZ` …, `return qml.probs/sample/counts` |

::: warning Python is read, never run
Imports parse the Python syntax tree and interpret a small fixed subset. `import os`, `open(...)`, `while` loops, huge loops and unknown calls are rejected with a line number. Unusual code (helper functions, custom classes, other libraries) therefore won't import.
:::

## Live preview

For up to **12 qubits** the Preview shows the probabilities of the state **before measurement** (top 8). Symbols use the values you type in the Preview fields — they are for preview only and are not saved. Measurements, resets and classically controlled blocks are listed as "not simulated".

## Save or cancel

**Save to block** writes the circuit to the block (and removes connections to inputs that no longer exist). **Cancel** discards everything. Save is disabled while any gate uses a wire outside the register.
