# 5 · Shor factors 15

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** factor 15 with Shor's algorithm, with the inverse QFT supplied by a **composite** plugged into Shor's slot. **Workflow:** *Shor (N=15)*.

## The graph

![Shor workflow](/img/shor-canvas.png)

- **IQFT (8)** — a composite holding one *Inverse QFT* block. It exports its **Unitary** output.
- **Shor (N=15)** — the algorithm: 8 counting qubits + 4 work qubits, base `a = 7`.

The composite's Unitary output is wired to Shor's **iqft** slot. (If you leave the slot empty, Shor uses a built-in inverse QFT — the slot is how you substitute your own.)

## Run it

**Run → Run workflow → View results.**

![Shor results](/img/results-shor.png)

- **Measurement distribution** — four equally likely outcomes, `00000000`, `01000000`, `10000000`, `11000000` (each ≈ 25%). These are the multiples of 1/4: the order of 7 modulo 15 is **4**, so the phase is k/4.
- **Factors** — `N 15`, `a 7`, `order 4`, `factors 3 × 5`, `phase 0.25`.

The platform picked a measured outcome, turned the phase into an order with continued fractions, and took `gcd(7² ± 1, 15)` — that is the classical post-processing, run automatically after the quantum stage.

## Look at the composite

Right-click **IQFT (8)** → **Open**. The breadcrumb reads `Shor (N=15) › IQFT (8)` and the canvas shows a single *Inverse QFT* block. Right-click it → **Code** to see the 8-qubit inverse QFT as OpenQASM 3 (depth 16).

![Inside the composite](/img/composite-open.png)

Click the first breadcrumb item to go back.

## Try

- **Shor · nested composites** — the same graph, but the IQFT sits inside a composite *inside* a composite. The result is identical; nesting is just structure.
- Set `a` to `2`, `8`, `11` or `13` (the valid bases for N = 15). Each has order 4 except 11 (order 2) — the factors are always 3 × 5.
- Try `a = 4` — the settings reject it; only N = 15 and its valid bases are supported.
- Run on `pennylane_default` for the same factors.

## Honest limits

Shor here is the textbook N = 15 circuit with modular multiplication built from swaps and flips. Other N are not supported (see [Limits](/project/limits)).

**Next:** [Group a composite](/tutorials/composite).
