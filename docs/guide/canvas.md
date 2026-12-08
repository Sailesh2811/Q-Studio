# Build on the canvas

> **Status: Shipped.**

## Add blocks

Open **Components** and drag a block onto the canvas. New blocks start with their default parameters. Click a component instead to see its ports, parameters and where it is implemented.

## Connect them

Drag from an **output pin** (right side) to an **input pin** (left side), or to a **slot** (◇ at the bottom).

While you drag, every pin is checked. If the connection is not allowed, a message appears at the top of the canvas and the line snaps back. The rules checked are:

1. **Types** are compatible — see [the rule table](/reference/ports).
2. **Widths**: a gate in a slot must match the slot's width. Qubits into qubits of another width are allowed and open the [qubit mapper](#map-qubits).
3. An input takes **one** connection.
4. A block's qubits go to **one** place (no cloning).
5. The connection would not create a **cycle**.

Each connection is drawn by its [kind](/guide/concepts#_3-·-four-edge-kinds) — open **Edges** at the bottom-right of the canvas for the legend:

| line | kind | meaning |
|---|---|---|
| thick cyan, with a qubit count | compose | same qubits, same circuit |
| dashed violet, with a chip | invoke | a circuit called as a gate from a slot |
| cyan ending in a meter | measure | the qubits are measured |
| grey with a data mark | dataflow | a classical value — an execution boundary |

To remove a connection, click it and press **Delete** or **Backspace**, or use **Delete connection** in its settings.

## Edge settings: invert, control, power, repeat {#edge-settings}

Click a connection (or its chip) to open its settings. For an **invoke** edge — a gate in a slot — you can apply modifiers:

| modifier | effect |
|---|---|
| **Inverse (U†)** | the gate runs backwards |
| **Controlled by k** | the gate only acts when *k* extra control qubits are all 1; the slot must then be *k* qubits wider |
| **Power p** | the gate is applied *p* times as one gate (`U^p`) |
| **Repeat r** | the gate is repeated *r* times |

The chip on the edge shows them (`inv · ctrl 1 · ^2 · ×3`). Modifiers need a **unitary** source: a block that measures or resets cannot be modified, and the panel says so.

![Inverse on QPE's unitary](/img/m2-inverse.png)

For example, the *Phase Estimation · T gate* example reads phase 1/8. With **Inverse** it reads 7/8; with **Power 2**, 1/4.

## Map qubits {#map-qubits}

When you wire a register into one of a different width — 2 qubits into a 1-qubit block, 3 into 5 — the **qubit mapper** opens. Each target qubit takes one source qubit or a fresh **ancilla |0⟩**; unmapped source qubits simply stop there (they are not measured). **In order** fills it in qubit order. The edge's chip then reads `2 → 1 q · mapped`.

![The qubit mapper](/img/m2-mapper.png)

## Problems while you build {#problems}

The graph is checked by the backend about half a second after each change. The status line says `builds ✓`, `checking…`, or how many problems there are. Each problem is drawn on the node (red outline) or edge (red line and `!` chip) it concerns and listed at the bottom of the canvas, with a one-click fix when there is one:

| problem | fix button |
|---|---|
| qubits wired straight into a classical input, or across a stage boundary | **Insert Measure** |
| modifiers on an edge that cannot take them | **Remove modifiers** |
| registers of different widths with no map | **Map qubits** |
| a connection to a port that no longer exists | **Remove connection** |

![A problem on an edge](/img/m2-problem.png)

If the backend is not running, the status line says `checks offline` and nothing is checked until it is back.

## Edit parameters

Right-click a block → **Settings**. The panel shows every parameter of that block, validated against its schema:

- numbers are range-checked; invalid input is outlined and not applied;
- lists of numbers or strings are comma-separated (`101, 110` for bit strings);
- structured parameters — a VQC `dataset`, a VQE `hamiltonian`, QAOA `edges` — are edited as **JSON** (apply with **Ctrl/⌘+Enter** or by clicking away; invalid JSON is outlined and not applied; empty restores the default);
- leave optional widths empty to have them inferred from connections.

The panel also holds the **Compact / Circuit** node-style switch. For a Circuit Block it adds **Edit circuit**. At the bottom it shows the block's **type**, whether it is unitary, and its **resources** from the backend: qubits, `~depth` and `~2-qubit gates`. The `~` marks logical counts, before the circuit is transpiled for a particular backend.

![Settings panel](/img/settings.png)

## Code beside the flow

Right-click a block → **Code**. The screen splits: the canvas on the left, **that block's code** on the right.

![Per-block code panes](/img/code-panes.png)

- Each pane shows only *its own block*, expanded with that block's current parameters, widths and slot contents, as **OpenQASM 3** or **Python (Qiskit)** — toggle at the top-right of the pane.
- Open more blocks and the panes **stack and share the height**. At most **four** are open; opening a fifth closes the oldest.
- Drag the thin bar between panes to resize them; drag the vertical bar between canvas and code to change the split (30–75%).
- Panes refresh when you edit the graph, and close themselves if you delete the block.
- The canvas re-fits so every node stays in view.
- A slot filled by an earlier stage (for example Grover's oracle coming from a bridge) is shown as an empty placeholder gate with a comment explaining why — its real circuit exists only at run time.
- A composite shows all the blocks inside it; blocks nested inside composites work too.
- A pane is a read-only view. To change the circuit, use **Edit circuit** or the block's settings.

## Select, group, delete

- Drag on empty canvas to box-select; **Ctrl/⌘-click** adds to the selection.
- Right-click → **Group as composite** wraps the selection ([Composites](/guide/composites)).
- **Delete**/**Backspace** removes the selected blocks and their connections.

## Two looks for nodes

The **Compact / Circuit** switch (bottom-left, or in Settings) changes how *every* node is drawn. Wiring and handles are identical, so switching never changes your graph. The choice is remembered in your browser only.

| Compact | Circuit |
|---|---|
| title, summary, pins on the edges, slots as sockets along the bottom | qubit wires pass through a gate box; classical ports are drawn as double lines |

## Save, open and autosave {#save-open}

Workflows **autosave to this browser** half a second after each edit. The top bar shows `saved locally · 12:04`, or `not saved locally` if the browser refuses storage (private windows, full storage). Reloading the page brings back every workflow you edited or created.

The **File** menu in the top bar holds the rest:

| item | does |
|---|---|
| New workflow | an empty canvas named "Untitled workflow" (also the `+` in the tab strip and in the Project panel header) |
| Open file… | opens a `.qstudio.json` file — or a bare `qstudio-graph` (v0.2 or v0.1) graph — as a new workflow |
| Save to file | downloads the open workflow as `<name>.qstudio.json` |
| Duplicate / Rename… / Delete… | act on the open workflow; Delete asks first |
| Restore example workflows | brings back any example you deleted |

A saved file is the backend's [graph JSON](/reference/graph-format) plus the canvas layout, so the same file can be sent to the API as it is:

```json
{
  "format": "qstudio-workflow/v1",
  "name": "Grover Search",
  "description": "…",
  "savedAt": "2026-10-21T18:40:00.000Z",
  "graph": { "schema": "qstudio-graph/v0.2", "nodes": [ … ], "edges": [ … ] },
  "layout": { "grover": { "x": 120, "y": 80 }, "measure": { "x": 420, "y": 80 } }
}
```

Opening a file checks it first: every node type must exist in this Studio and every edge must point at real nodes, otherwise you get the reason and nothing is added. Edges whose ports no longer exist on a node are dropped, and you are told how many. Composites keep their inner graphs and positions.

Autosave is per browser. To move work between machines, save it to a file and open it on the other one.

## Seed workflows

The sidebar comes with ready-made graphs, marked `example` until you edit them. Open one, run it, then change it.

| workflow | shows |
|---|---|
| Grover Search | the smallest complete graph |
| Bitstring → Grover Bridge | measure, then use the counts as the next stage's oracle |
| Custom Oracle → Grover | a circuit built in the composer fills Grover's oracle slot |
| VQC → Grover Bridge | training loop → classifier → oracle → Grover |
| Shor (N=15) | an inverse-QFT *composite* in Shor's slot |
| Shor · nested composites | composites inside composites |
| Phase Estimation · T gate | QPE reading a gate's phase (1/8) |
| VQE · ZZ + X field | a bounded variational loop |
| QAOA · MaxCut on a square | graph cut by QAOA |
| Dynamic circuit · feed-forward | mid-circuit measurement driving a conditional gate |
