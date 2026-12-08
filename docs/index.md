---
aside: false
---

# Qaulium Studio

A visual platform for quantum workflows. Wire algorithms, circuits and trained models together through typed ports, compile them once, and run them on MENOS, Qiskit Aer, PennyLane or IBM Quantum. Everything the canvas builds is also a Python graph and a readable `.qgraph.yaml` file.

<div class="qs-tiles">
  <a class="qs-tile" href="./guide/getting-started"><strong>Get started</strong><span>Sign in at studio.qauliumai.com and run your first workflow in two minutes.</span></a>
  <a class="qs-tile" href="./guide/canvas"><strong>Build workflows</strong><span>Nodes, typed ports, composites, the circuit composer, data loading.</span></a>
  <a class="qs-tile" href="./guide/code-view"><strong>Code Notebook</strong><span>Colab/Jupyter-style cell execution, live Bloch spheres, interact sliders.</span></a>
  <a class="qs-tile" href="./tutorials/qml"><strong>QML workflows</strong><span>Train a quantum model, then hand what it learned to Grover or a circuit.</span></a>
  <a class="qs-tile" href="./guide/compilers"><strong>Compile and verify</strong><span>Qiskit or pytket, approximate compiles, every compile checked.</span></a>
  <a class="qs-tile" href="./guide/sweeps"><strong>Sweeps</strong><span>One circuit at many parameter values, compiled once, cost up front.</span></a>
  <a class="qs-tile" href="./guide/api-usage"><strong>Use the API</strong><span>Personal access tokens, the HTTP API and the graph format.</span></a>
</div>

## What is Qaulium Studio?

It is a workbench for quantum programs built from parts. Instead of one long script, a workflow is a graph with two synchronized views:

1. **Build & Edit (Flow or Code):** Arrange blocks on the visual **Flow** canvas, or edit them in the **Code** view—a Jupyter/Google Colab-style interactive notebook. Each node is an executable cell with execution count `[n]`, connection badges, and live markdown notes.
2. **Compile:** The graph becomes a deterministic IR, split into stages, then lower-level circuits for the target you pick, mathematically verified against the original.
3. **Run:** Each stage runs on the backend that fits it (Aer, PennyLane, IBM Quantum QPU). Cell runs leverage stage-level caching, only executing dirty nodes.
4. **Read & Inspect:** Rich output views appear directly beneath notebook cells—interactive shot histograms, 3D rotating Bloch spheres, statevector tables, parameter sliders (`Interact`), and training convergence plots.

<div class="qs-steps">
  <span>Sign in</span><i>→</i><span>Open a template</span><i>→</i><span>Run</span><i>→</i><span>Change a parameter</span><i>→</i><span>Compare</span>
</div>

## Your first workflow

1. Open **[studio.qauliumai.com](https://studio.qauliumai.com)** and sign in.
2. Click **Create new project** and give it a name. It opens on **Grover Search**, one of the bundled examples.
3. Open **Run** and click **Run workflow**. In a few seconds the results show `101` at about 94%.

[Getting started](/guide/getting-started) walks through it with pictures.

## Where to go next

| I want to… | Go to |
|---|---|
| sign in and run a first workflow | [Get started](/guide/getting-started) |
| learn the screen | [Tour of the interface](/guide/tour) |
| understand stages, boundaries and bit order | [Core concepts](/guide/concepts) |
| follow a worked example | [Examples](/tutorials/) |
| train a quantum model and use it | [QML workflows](/tutorials/qml) |
| choose how circuits are compiled | [Compilers](/guide/compilers) |
| scan parameters | [Parameter sweeps](/guide/sweeps) |
| see what ships in this release | [What is in this release](/guide/status) |
| sign in, passwords and two-step verification | [Sign in](/guide/sign-in) |
| run on IBM Quantum hardware | [Hardware runs](/guide/hardware) |
| use Studio from my own code | [Using the API](/guide/api-usage), [Code first](/guide/code-first) |
| fix something | [Troubleshooting](/project/troubleshooting), [FAQ](/guide/faq) |

::: info This release
Qaulium Studio **0.9 (beta)**. MENOS is the default simulator; Qiskit Aer, PennyLane and IBM Quantum hardware (with
your own IBM key) are available as backends. See
[What is in this release](/guide/status).
:::
