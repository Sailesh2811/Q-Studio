# Core concepts

> **Status: Shipped.** Feature status for this release: [What is in this release](/guide/status).

Seven ideas explain almost everything the platform does.

## 1 · Ports have types

Every connection point on a block is a **port** with a type. The full table is in [Port types and rules](/reference/ports); the essentials:

| type | what flows | looks like |
|---|---|---|
| `QReg[n]` | n live, unmeasured qubits | cyan |
| `Oracle[n]` / `Unitary[n]` | a circuit that will be *called as a gate* | violet |
| `Params[k]` | k real numbers (e.g. trained weights) | amber |
| `Bitstrings`, `Counts` | measurement results | blue |
| `Expectation`, `Values` | objective values, factors, phase, estimates | magenta |

A connection is only allowed between compatible types. When you drag an incompatible pair, the canvas explains why — with the same message the backend would give:

![Rejected connection](/img/invalid-connection.png)

## 2 · Three node types

Every block has a formal **node type** (shown small in its header):

| type | what it is | can it be invoked as a gate, inverted, controlled, powered? |
|---|---|---|
| **Algorithm** | a complete algorithm — Grover, Shor, QPE, AE, VQE, QAOA, VQC… — with named **slots** for circuits | no: it has its own measurement or classical control |
| **Subroutine** | a reusable part — QFT/IQFT, oracle bridges, state preparation, a promoted block | only if it is **unitary** |
| **Circuit block** | your own circuit, from the [composer](/guide/composer) or imported QASM 3 / Qiskit / PennyLane | only if its contents are unitary — detected automatically |

A circuit block that measures, resets, prepares a state or contains a classically controlled op is **not unitary**: its header says *block · not unitary* and it has no `unitary` output. A unitary block can be **promoted to a subroutine** (right-click → *Promote to subroutine…*, give it a name). A composite takes the strictest type of what it contains. Measure is a *measurement* node and Result a *classical* node: they are where qubits end and where values are collected.

## 3 · Four edge kinds

Every connection has one of four kinds. The kind follows from the ports; the canvas draws each differently (open **Edges** at the bottom-right for the legend):

| kind | from → to | drawn as | what it means |
|---|---|---|---|
| **compose** | qubits → qubits | thick cyan wire, with the qubit count | the same qubits continue: both blocks are **one circuit** |
| **invoke** | a block's `Unitary`/`Oracle` → a slot | dashed violet line with a chip | the circuit is **called as a gate**, optionally *inverse*, *controlled by k qubits*, *to the power p*, *repeated r times* |
| **measure** | qubits → a Measure node | cyan wire ending in a meter | the qubits are measured; from here on everything is classical |
| **dataflow** | counts, parameters, bitstrings → a classical input | grey line with a data mark | an **execution boundary**: the upstream part runs first, its result feeds the next |

The platform groups blocks into **stages** — one stage per coherent circuit (everything joined by compose edges), plus one per training loop or classical step. Dataflow edges are the boundaries between stages:

```
State Prep → Measure   |  counts  |   Bitstrings→Oracle → Grover → Measure
└── stage s0 ─────────┘  ───────►  └──────────── stage s1 ──────────────┘
```

**Slots** are inputs that take a *circuit*, not qubits: Grover's `oracle` and `diffuser`, QPE's `unitary`, Shor's `iqft`, VQE's `ansatz`. A slot accepts the gate output of a unitary block, a composite, QFT/IQFT or a bridge node. The same block may sit on a qubit wire *and* be invoked as a gate; each use is a separate edge.

**Rules the platform enforces** (each shown on the offending node or edge, with a fix where one exists):

- qubits cannot cross into or out of a separate stage — measure them first;
- modifiers only on invoke edges, and only when the invoked block is unitary;
- qubits into a register of another width need a **qubit map** (see [Map qubits](/guide/canvas#map-qubits));
- no cycles — feedback goes through a Loop node.

## 4 · Widths are inferred

`QReg[n]` has a width. Leave a width empty and it is inferred from what you connect: a Measure after a 3-qubit Grover becomes 3 qubits. A gate in a slot must match the slot's width (a *controlled by k* modifier adds k qubits). Qubits into a register of another width open the qubit mapper instead of being refused.

## 5 · Training loops are bounded stages, never cycles

VQE, QAOA, VQC and the generic **Variational Loop** run an optimizer (COBYLA or SPSA) for at most `max_iters` iterations *inside one stage*. The graph stays acyclic; the bound is recorded in the IR. Training is seeded, so the same graph and settings give the same trained parameters.

## 6 · Same graph → same IR → same hash

The graph is turned into a versioned, canonical JSON **IR**. Node order, canvas positions and edge ids do not matter; changing a parameter does. The hash can be used later for caching. See [IR reference](/reference/ir).

## 7 · Dual representation: Graph is Notebook, Notebook is Graph

A workflow has two completely synchronized faces: the **Flow canvas** and the **Code notebook** (a Google Colab / Jupyter-style reactive workspace).
- Every node on the canvas maps 1-to-1 to an executable cell in dependency order.
- Cells carry execution counts `[n]`, per-cell run triggers, stage-reused outputs, interactive histograms, 3D rotating Bloch spheres, and parameter sliders (`Interact`).
- Markdown text cells let you interleave narrative explanations with live quantum circuits.
- Edits in Code instantly update the Flow canvas; wiring changes in Flow reconfigure the notebook's cells and connections bar. Both compile to the identical canonical IR.

## Bit order

::: warning Rightmost bit is qubit 0
Everywhere in the platform — counts, QASM, the composer preview — bit strings follow **Qiskit order**: in `1011` the rightmost `1` is qubit 0 and the leftmost is qubit 3.
:::
