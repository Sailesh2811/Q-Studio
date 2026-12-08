# 6 · Group a composite

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** build a composite yourself, edit inside it, and take it apart again. **Workflow:** *Phase Estimation · T gate*.

## Start

![The QPE workflow](/img/qpe-canvas.png)

Two blocks feed **Phase Estimation**: a **State Prep** (prepares |1⟩) into `target`, and a **Circuit Block** (a single T gate) whose Unitary goes into the `unitary` slot. Run it first: the phase is **0.125 = 1/8** — a T gate multiplies |1⟩ by e^{2πi/8}.

## Group

Click **State Prep**, **Ctrl/⌘-click** the **Circuit Block**, then right-click either → **Group 2 as composite**.

![The grouped composite](/img/qpe-grouped.png)

The two blocks become **Composite 1** (`2 blocks · 0 in · 2 out`). It has two output ports because two connections left the selection — `out` (the qubits, into `target`) and `unitary` (into the slot). Your wiring was re-attached for you. **Run again: same result, 0.125.**

## Edit inside

Right-click the composite → **Open**. Right-click **State Prep** → **Settings**, change `state` from `1` to `0`, press Enter. Click the first item of the breadcrumb to go back and **run**: the phase is now **0** — |0⟩ is not changed by a T gate. You edited *inside* a composite and the parent graph followed.

## Take it apart

Right-click the composite → **Ungroup**. The two blocks come back and the connections are restored.

## Things to notice

- The graph is hashed from its meaning: grouping changes the hash only through the new structure, never because you moved something.
- Each composite is its own copy: group the same blocks twice and the copies are independent.
- **Code** on the composite lists every block inside it.

**Next:** [Feed-forward](/tutorials/feed-forward).
