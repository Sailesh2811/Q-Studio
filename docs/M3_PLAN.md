# M3 Plan (status: implemented) — Micro Composer, QASM 3 sync, block import

## Goal (spec §3, acceptance test 3)
Clicking a Circuit Block opens a gate-level composer:
- **Canvas and palette:** qubit wires; a palette of H, X, Y, Z, S, T, RX/RY/RZ, U, CX, CZ, SWAP, CCX, controlled-custom, barrier and measure; θ parameter symbols.
- **Bound to the block:** the qubit count is the block's `QReg[n]`, and θ symbols become node inputs automatically through the existing `CircuitBlock.ports()`.
- **Two-way sync** between the composer and an OpenQASM 3 text view.
- **Live preview:** depth, gate counts, and probabilities for ≤ 12 qubits.

The result becomes the block's behaviour. Blocks can also be imported from OpenQASM 3, Qiskit or PennyLane code.

## Design
- **Model and emitter** (`frontend/src/lib/circuit-model.ts`, pure, vitest):
  - The model is the block's fragment ops (the same JSON the backend runs).
  - It covers ASAP column layout, insert/move/delete, controlled-gate naming (X→cx/ccx/mcx, Z→cz/ccz/mcz, P→cp/mcp, RX/RY/RZ→crx/cry/crz, H→ch, Y→cy), symbol collection, depth and gate counts.
  - The OpenQASM 3 emitter writes θ as scalar `input float[64] theta_0 …`, `ctrl(k) @` for multi-controlled gates, and a `rzz` gate definition.
- **Preview simulator** (`frontend/src/lib/statevector.ts`): a TypeScript statevector for ≤ 12 qubits. Symbols use the block's `bindings` (preview values), or 0 if unset.
- **Two-way sync:**
  - Composer → QASM is emitted locally on every edit.
  - QASM → composer is a debounced parse through the backend's single parser (`POST /qasm/parse`, Qiskit `qasm3.loads`).
  - On a parse error, the composer keeps its circuit and the error is shown in place.
  - The `name_i` ↔ `name[i]` symbol convention is applied by the parser.
- **Import** (`POST /circuits/import {language, source}`):
  - **qasm3:** the existing parser.
  - **qiskit and pennylane:** a safe AST translator that never executes code. It supports `QuantumCircuit(n)`, `qc.<gate>(…)` calls, `Parameter` and `ParameterVector`, `math.pi`/`np.pi` arithmetic, `for i in range(…)` loops, and `qml.<Op>(…, wires=…)` inside a function. Anything else is rejected with the line number.
- **UI:**
  - A Radix Dialog (`components/ui/dialog.tsx`) hosts `components/composer/*`: palette, grid (drag to place, click to select), op inspector (targets, controls, params as number or θ expression), QASM panel, preview and import.
  - Save writes `{num_qubits, ops, symbols, cregs, bindings, source}` to the block; Cancel discards.
  - It opens on double-click, from the right-click "Edit circuit" item, and from Settings → Edit circuit. Blocks inside composites are included.

## Tests
- **vitest:** layout, controlled naming, the QASM emitter, and the statevector (Bell, H⊗n, a marked-state oracle).
- **pytest:** QASM round trip (TS-style emitted text → parse → identical ops), the safe Qiskit/PennyLane importers including rejection of `import os`, `/circuits/import`.
- **Acceptance test 3:** `tests/fixtures/graphs/custom_oracle_grover.json` is a composer-built oracle marking `1011` in Grover's oracle slot. The top count must be `1011`, and vitest checks the composer model produces exactly those ops.
- **Browser:** open the composer, place gates, edit the QASM, save, and run.
