# 1 · Grover search

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** run the smallest complete graph and understand its result. **Workflow:** *Grover Search*.

## The graph

Two blocks: **Grover Search** (`n = 3`, searching for `101`) → **Measure**.

![Grover search workflow](/img/workspace.png)

Click the Grover block, right-click → **Settings**. You will see `n = 3` and `marked = [101]`. With no oracle connected, the block builds its own phase oracle for the bit strings in `marked`.

## Run it

1. **Run** tab → backend `aer_shots` → **Run workflow**.
2. **View results**.

![Results](/img/results-grover.png)

`101` should hold about **94%** of the 2048 shots; the other seven outcomes share the rest. That matches the textbook: with 8 items, 2 Grover iterations give a success probability of 94.5%.

## Look inside

Right-click the Grover block → **Code**. In the OpenQASM 3 pane you will see the oracle and diffuser as named gates, applied twice in a row after a layer of Hadamards. That is the whole algorithm.

## Try

- Change `marked` to `110` in Settings, run again — the peak moves.
- Set `n` to `4`, `marked` to `1011`. The number of iterations (`auto`) becomes 3; the peak rises to ~96%.
- Change **iterations** from `auto` to `1`: the peak falls — Grover overshoots and undershoots if you stop at the wrong time.
- Delete the **Measure** block and run on `aer_statevector`: with nothing measured, Results shows the **exact** final-state probabilities (`1011` = 96.1% for the 4-qubit case) instead of sampled counts.

**Next:** [Your own oracle](/tutorials/custom-oracle).

## Run it here

Connected to a running API, this runs the same workflow from the docs. Change
`marked` in the graph and run again:

<ApiPlayground template="grover-search" actions="run,preview" />
