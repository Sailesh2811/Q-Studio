# Dynamic circuits

> **Status: Shipped.** PennyLane backends cannot run dynamic circuits; use Qiskit Aer or MENOS.

A **dynamic circuit** measures some qubits *in the middle of the circuit* and uses the result to decide what happens next — all inside one run, on the same qubits.

## The two nodes

| node | role |
|---|---|
| **Mid-Circuit Measure** | measures chosen qubits (parameter `qubits`, default all) but keeps the register live, and emits a `Bitstrings` output |
| **Conditional** | applies its `ops` (or the circuit in its `body` slot) **when the measured bits equal `value`** |

Wire the register through both, and connect `Mid-Circuit Measure.bits → Conditional.bits`:

```
State Prep ─► Mid-Circuit Measure ─► Conditional ─► Measure
                      └──── bits ───────┘
```

Because the bits stay inside one circuit, the platform compiles this to a real classically controlled operation (`if_test` in Qiskit; `if (c[0] == true) { … }` in OpenQASM 3) instead of a stage boundary.

![A dynamic circuit](/img/dynamic-canvas.png)

With the seed workflow (prepared state `01`, measuring qubit 0, conditional X on qubit 1): qubit 0 is `1`, so X fires and the result is `11`. Change the prepared state to `00` and the result is `00`.

## Across stages

If the same `bits` instead come from an *earlier stage* (the measured result crossed an execution boundary), the Conditional is decided when the next circuit is built: it either includes its ops or not. That is an ordinary classical hand-off, not a dynamic circuit.

## Which backends can run them

Only backends that support mid-circuit measurement. **Qiskit Aer** can; the **PennyLane** backends cannot (they refuse `if`, `reset`, and gates on a qubit after it was measured, with a clear message). Routing never sends a dynamic stage to a backend that can't run it: select Aer, or select both and the stage lands on Aer.

## What is not allowed

Any other classical connection back into the circuit it came from is rejected as a cycle or *feed-forward* error — the check exists so that only this deliberate, supported pattern gets through.
