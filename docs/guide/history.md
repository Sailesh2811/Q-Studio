# Preview, history, compare, debug

> **Status: Shipped.**

Four tools around a run, each a tab of the open workflow: **Run** shows a preview before you start, **History** keeps every run, **Compare** puts backends side by side, **Debug** steps through a circuit.

## Before you run {#preview}

The **Run** tab compiles the graph for the selected backend before you press *Run workflow* and shows, per stage, the qubits, depth, 2-qubit gates and shots.

![Preview in the Run tab](/img/m3-preview.png)

These are not estimates: the preview uses the same compile as the run (same backend, optimisation level and transpiler seed), so the numbers equal those of the circuit that executes. A stage built from an earlier stage's result is compiled only when the run reaches it; the preview says so instead of guessing.

**Runtime** appears once this exact circuit (same IR) has run on this backend: it is the median wall time of those earlier runs, with the count in its tooltip. Before that the column shows `—`. The **batteries** column is the expected drain ([Batteries](/guide/batteries#what-drains-a-battery)).

## History {#history}

Every run is stored by the backend — graph, IR, backends, condition sets and seeds, package versions, per-stage compiled code (OpenQASM 3 and Python), the event log and the results — with your organization's data on the platform; the **Runs** branch of the Project panel lists this project's runs.

An identical seeded simulator run is **served from cache**: same IR, backend, conditions, seed and package versions as an earlier run of your org, so it is answered at once, marked *cached* in History and *Served from cache* in the Run view, with the earlier run's result and timings. **Recompute anyway** (or Re-run) computes it again. A run in progress can be **cancelled** from the Run view; it stops at its next step.

![History with a diff](/img/m3-history.png)

| action | does |
|---|---|
| **Results** | opens that run's results in the Results tab (a banner says it is from History) |
| **Re-run** | runs the *stored* IR with the stored backends, settings and seeds. Seeded runs reproduce the same counts. If installed package versions differ from that run's, you are told which. |
| select two | shows a **diff**: graph changes (nodes, parameters, edges, modifiers, maps), setup changes (backends, conditions, versions), and results — the total-variation distance between each pair of distributions (0 identical, 1 disjoint) and every numeric output that changed |

## Compare backends {#compare}

The **Compare** tab runs the same IR on several backends — one run each, all kept in History — and overlays the distributions, with each backend's total-variation distance to the first.

![Compare: ideal, calibrated noise, PennyLane](/img/m3-compare.png)

`aer_calibrated` is Aer with a noise model built from a real IBM device's calibration (gate and readout errors, T1/T2, coupling map, basis gates): IBM's snapshot of `ibm_brisbane` from 2025-02-26, shipped with `qiskit-ibm-runtime`. It is a snapshot, not live calibration: use `ibm_runtime` with an account for the real thing. The device and date are shown next to the result.

## Step through a circuit {#debug}

The **Debug** tab shows the state after each block of one circuit: probabilities of every basis state (top 32, with the rest summed) and, up to 5 qubits, the complex amplitudes. Use ← and → to step.

![Stepping through Grover](/img/m3-debug.png)

- Simulated exactly (Aer statevector), up to **20 qubits**.
- A circuit built from earlier stages' results: those stages run first, then the circuit is stepped.
- A measurement collapses the state. With one fixed seed every step follows the same outcome, and the step says so.
- Unbound parameters (θ) must have values — connect them or set bindings.
