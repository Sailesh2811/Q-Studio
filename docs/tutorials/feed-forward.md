# 7 · Feed-forward

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** measure a qubit in the middle of a circuit and use the result to decide a gate — all in one run. **Workflow:** *Dynamic circuit · feed-forward*.

## The graph

![Dynamic circuit](/img/dynamic-canvas.png)

```
State Prep (|01⟩) → Mid-Circuit Measure (q0) → Conditional (X on q1 if bits == 1) → Measure
                          └──────── bits ───────────────┘
```

Qubit 0 is prepared in `1`. The **Mid-Circuit Measure** reads it (and the register stays live). The **Conditional** applies an X to qubit 1 *only if* the measured bits equal `1`.

## Run it

**Run → Run workflow → View results**:

![Results](/img/results-dynamic.png)

The result is `11` with 100%: q0 measured `1`, so the X fired and flipped q1 too.

Now open **State Prep → Settings**, change `state` to `00`, and run again: `00`. The gate does not fire.

## See the real circuit

Open **Code** on the two blocks — each pane shows its own block:

- **Mid-Circuit Measure** measures the qubit into a register:

  ```c
  bit[1] bits;
  bits[0] = measure q[0];
  ```

- **Conditional** reads that register (declared in its pane with a note, since another block measures it):

  ```c
  bit[1] mid__bits;
  if (mid__bits == 1) {
    x q[1];
  }
  ```

The two live in the *same* circuit; the register is shared, which is what makes it a dynamic circuit.

## Backend note

Only Qiskit Aer can run this. If you pick a PennyLane backend, the run is refused with *"stage feeds mid-circuit measurements forward and pennylane_default does not support dynamic circuits"* — nothing is silently approximated.

**Next:** [Same graph, other SDK](/tutorials/sdk-parity).
