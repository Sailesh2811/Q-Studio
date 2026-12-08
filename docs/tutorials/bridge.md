# 3 · Measure, then bridge

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** feed one stage's measurement into the next stage. **Workflow:** *Bitstring → Grover Bridge*.

## The graph

```
State Prep(110) → Measure ──counts──► Bitstrings→Oracle ═oracle═► Grover → Measure
└──────── stage s0 ───────┘  boundary  └───────────── stage s1 ─────────────┘
```

- **State Prep** (`mode = basis`, `state = 110`) prepares the state |110⟩.
- **Measure** turns it into **Counts** — now classical.
- **Bitstrings → Oracle** takes those counts and marks the most frequent outcome (`top_k = 1`) with a phase oracle.
- That oracle fills Grover's `oracle` slot.

## Run and watch the boundary

![Run view with the boundary line](/img/run-bridge.png)

The stage list shows:

```
s0 [quantum] prep, m0 on aer_shots
   ⇄ s0:m0.counts → s1:bridge.bits (Counts)
s1 [quantum] search, m1 on aer_shots
```

Stage 0 ran first. Its counts were handed across the dashed line, and only then was stage 1's circuit built — with an oracle that marks `110`. Results: Grover returns `110` at ~94%.

## Why two stages?

`Counts` cannot flow into live qubits: measuring destroyed the quantum state. So the platform makes the hand-off explicit. If you try to connect **Measure.counts** straight into **Grover.in**, the canvas refuses and explains:

![Rejected connection](/img/invalid-connection.png)

> Counts is a measured classical result; it cannot feed live qubits (QReg). Insert a StatePrep node to re-encode it.

## Try

- Change State Prep's `state` to `011`. The whole chain follows.
- Right-click the **Grover** block → **Code**. It shows an empty placeholder oracle with a comment: the real oracle only exists once stage 0 has run.

**Next:** [VQC → Grover](/tutorials/vqc-grover).
