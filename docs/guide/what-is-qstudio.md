# What is Qaulium Studio?

> What ships and what does not: [What is in this release](/guide/status).

Qaulium Studio is a visual workbench for **quantum-to-quantum workflows**. You draw a graph of blocks — algorithms, circuits, measurements — and connect them. The platform checks the connections, turns the graph into circuits, runs them on a simulator or a quantum computer, and shows the results.

Qaulium Studio runs in your browser at [studio.qauliumai.com](https://studio.qauliumai.com). Besides quantum blocks, the canvas has classical data nodes (datasets, preprocessing), quantum machine learning, and one verified multiphysics template.

## What you can do

| You want to… | How the platform helps |
|---|---|
| Connect one algorithm to another | Typed ports. A measured result can parameterise the next stage; live qubits can flow straight from one block into the next. |
| Work in a Jupyter / Colab notebook | **The Code view**: a cell-by-cell interactive notebook with execution counts `[n]`, per-cell run buttons, live output histograms, Bloch spheres, and interactive parameter exploration (`Interact`). |
| Bridge *large* algorithms | Train a **VQC**, turn its classifier into an **oracle**, feed it to **Grover**. Plug an **inverse QFT** into **Shor**. |
| Customise an algorithm | Attach your own circuit to a slot: a custom oracle for Grover, a custom ansatz for VQE, a custom unitary for phase estimation. |
| Draw a circuit by hand | The [circuit composer](/guide/composer): drag gates onto wires, edit OpenQASM 3, preview probabilities. |
| Import existing code | OpenQASM 3, Qiskit or PennyLane source → a block (the Python is read, never executed). |
| Run it | Simulators (Qiskit Aer, PennyLane) or IBM Quantum hardware, with shots, noise and optimisation level per backend. |
| Inspect everything | Each block's circuit as OpenQASM 3 or Python, the full intermediate representation, per-stage timings. |

## Dual Workflow: Flow Canvas and Interactive Notebook

Qaulium Studio gives you two complementary ways to build, explore, and run quantum programs:

1. **The Flow Canvas (Visual Graph)**: A spatial node-wire diagram where algorithms, circuits, and classical bridges are wired together visually with type safety and immediate port validation.
2. **The Code Notebook (Google Colab / Jupyter-style Environment)**: An interactive, reactive notebook where each node in your workflow appears as an executable cell.
   - **Cell Execution Counts `[n]`**: Run single cells with `Ctrl/⌘+Enter` or run down the dependency chain with `Shift+Enter`.
   - **Stage-Aware Caching**: Running an individual cell only executes that cell and its un-cached dependencies, reusing upstream stages automatically.
   - **Rich Interactive Outputs**: Outputs attach directly beneath each cell just like in Colab or Jupyter notebooks—displaying interactive shot-replay histograms, multi-qubit Bloch spheres (interactive 3D drag-to-rotate), statevector probabilities, and optimization training loss curves.
   - **Interactive Parameter Tuning (`Interact`)**: Built-in interactive sliders let you tweak circuit parameters or gate angles live, re-evaluating the circuit on the fly before committing changes to the graph.
   - **Bi-directional Synchronization**: Changes made in Flow reflect instantly in Code, and edits made in Code update the Flow canvas. Both representations produce the exact same deterministic Intermediate Representation (IR). See [The Code view](/guide/code-view) for complete details.

## The idea in one picture

```
 canvas graph ──► Build Factory ──► IR ──► compile ──► backend
 (typed ports)    check · expand     JSON    Qiskit /      simulator
                  stage · hash       v0.4    PennyLane     or QPU
                       │
                       └─ classical edges become explicit stage boundaries
```

- **Coherent edges** (qubits → qubits) merge blocks into **one circuit**.
- **Classical edges** (counts, parameters, bitstrings) are **execution boundaries**: the upstream stage runs first and its result feeds the next.
- The same graph always produces byte-identical IR and the same hash.

Read [Core concepts](/guide/concepts) next, or jump straight to [Getting started](/guide/getting-started).

## What it is not (yet)

- It does not correct quantum errors: there is no QEC in this release, and the error-control stage only records what it would do ([Error control](/guide/error-control)).
- It does not let you write and publish your own node types (there is no Node Forge), and there is no MCP server.
- Real IBM hardware is off until it is enabled for your organization, and needs your organization's own key ([Hardware runs](/guide/hardware)).
- It charges no money: work is metered in Batteries ([Batteries](/guide/batteries)).
- Everything not in this release is listed in [What is in this release](/guide/status) and [Limits and known gaps](/project/limits).
