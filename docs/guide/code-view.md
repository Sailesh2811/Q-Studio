# The Code view

> **Status: Shipped.**

Every workflow can be read and edited as a notebook. The **Flow | Code** switch at the top of the canvas flips between the two. They are two views of **one graph**: an edit in either shows in the other, and both compile to the same IR (the same hash).

## The toolbar

The toolbar runs along the top left of the Code view. Every item calls the same function as its command in the [command palette](#the-command-palette).

| item | does |
|---|---|
| **Commands** | opens the command palette (Ctrl/⌘+Shift+P) |
| **+ Code** | adds a code cell after the selected one; you pick its node. The ▾ beside it offers **Python** (a node, written in the SDK), **Circuit block (QASM 3)** (a Circuit Block, edited as OpenQASM 3) and **From library** (an algorithm, a subroutine or a block you saved) |
| **+ Text** | adds a Text cell after the selected one |
| **Run all** | runs the whole graph. While a run is live the button becomes **Interrupt**. The ▾ beside it lists the run choices below |
| **Save a copy** ▾ | **Duplicate this workflow**, or export it: Graph (`.qgraph.yaml`), Qiskit script (`.py`), PennyLane script (`.py`), OpenQASM 3 (`.qasm`), Jupyter notebook (`.ipynb`) |

The **Run all** menu:

| item | shortcut | runs |
|---|---|---|
| **Run all** | Ctrl/⌘+F9 | the whole graph |
| **Run selected** | Ctrl/⌘+Enter | the selected cell and everything it depends on |
| **Run before selected** | Ctrl/⌘+F8 | the cells before the selected one (and what they depend on) |
| **Run selected and after** | Ctrl/⌘+F10 | the whole graph, expecting new output from the selected cell on; unchanged stages above it come from the stage cache |
| **Run all ignoring cache** | | the whole graph, reusing nothing |
| **Interrupt** | Ctrl/⌘+M I | stops the live run |

The items that need a selection are greyed out until a code cell is selected. If a Text cell is selected, the code cell above it counts as the selection. While a run is live, only **Interrupt** is available.

## The command palette

Press **Ctrl/⌘+K** or **Ctrl/⌘+Shift+P** (or click **Commands**) to open the command palette. It lists every action the toolbars, menus and panels have registered, with its shortcut, recently used first.

- Type to filter. Every word you type must match the command's group, name or keywords.
- **↑** / **↓** move, **Enter** runs, **Esc** closes.
- At most 60 matches are listed at a time.
- The last 8 commands you ran are marked *recent* and listed first.

| group | commands |
|---|---|
| File | New workflow, Open file…, Save to file, Duplicate workflow, Rename workflow…, Deploy as instance…, Share link…, Browse templates |
| Export | Qiskit script, PennyLane script, OpenQASM 3, Jupyter notebook |
| View | each of the workflow's views (Run, and the others) |
| Add node | every node in the palette, searchable by its description |
| Workflow | each workflow of the project: opens it |
| Go to | Deployments |
| Run, Notebook, Save a copy | in the Code view: the Run all menu, the add-cell items, Keyboard shortcuts, and the Save a copy items |

**Ctrl/⌘+P** opens the same palette limited to the *Workflow* group: a quick way to open another workflow by name.

## One cell per node

Each node is one cell, in the order the graph runs:

- Cells follow the graph's dependency order. Nodes with no order between them keep their creation order, so cells never jump around between sessions.
- A **composite** is a section with its inner cells under it. Fold it with the arrow by its name; sections nest to any depth.
- **Text** cells hold notes in Markdown. They are saved with the workflow but sit beside the graph, so the compiler never sees them.
- **Contents**, in the [tool rail](#the-tool-rail), lists the sections and the headings in Text cells.

What a cell holds depends on the node:

| node | cell | what an edit does |
|---|---|---|
| a library node (Grover, QFT, VQE, QAOA…) | its call in the Python SDK, e.g. `Grover(n=3, marked=["101"])` | sets the node's parameters |
| a Circuit Block | the circuit as Qiskit code, or as OpenQASM 3 | replaces the circuit (as the composer would) |
| a composite | a section heading | — (edit its inner cells) |

Under a library node's call, **Generated circuit** shows the Qiskit or QASM 3 it expands to. That part is read-only.

### Edits are read, never run

The server **parses** an edited cell and never executes it.

- An SDK call must be exactly one call to that node's class, with each argument a plain value (numbers, strings, lists, dicts, `True`, `False`, `None`). Its parameters are then checked like any others.
- Qiskit and QASM text go through the same importers the composer uses.

An edit that does not parse is underlined, with the reason. The node keeps its last valid settings until the cell parses again.

## Connections are not code

Connections are never written into cells. Each cell has a **connections bar**: its inputs (`in[3] ← Prep.out · compose`), then its outputs (`out → Measure.in · measure`). The line next to each one is drawn the way the canvas draws that kind of edge.

- Click a connection to jump to the cell at the other end.
- Its Flow button shows that edge on the canvas.
- Connections are made and changed in Flow. In Code the bar is read-only.

The compiler wires cells together from the graph's edges, exactly as it does for the canvas.

### When an edit no longer fits a connection

An edit can change a node's ports: fewer qubits, or a θ symbol removed. The connections that no longer fit are then **kept and marked invalid**:

- they are red in the cell's bar and on the canvas;
- the cell lists them, with the reason.

Nothing is deleted. Fix the code, or change the connection in Flow, and the mark goes away. Until then the graph does not validate, so it cannot run.

## Running cells

The round button beside a cell runs **that cell and everything it depends on**. It goes through the same path as **Run**: validation, the queue, a sandboxed worker, and battery metering.

- **Run all** runs the whole graph (see [the toolbar](#the-toolbar) for the other choices).
- **Ctrl/⌘+Enter** runs the cell you are in.
- **Shift+Enter** runs it and moves to the next cell.
- While its stage runs, the cell's round button becomes a stop button.

The backend list at the top right offers simulators only. QPU runs need a cost confirmation, so they start from **Run**.

### Reusing what did not change

On a seeded simulator, each finished stage is kept by its content: its nodes, the values flowing into it, the conditions and seed, and the package versions. Running the next cell reuses the stages it shares with the last run, and each reused output is tagged *reused*.

- Reused stages cost nothing.
- Hardware runs, and runs without a seed, are never reused.
- **Run all ignoring cache** (in the Run all menu) computes everything again, reusing nothing. In the Run view, **Recompute anyway** (shown when a result came from the cache) does the same.

### Outputs, drawn by what they are

Under each cell, attached to it as in Colab, is what its node produced. If the node has no outputs of its own (Grover feeding a Measure), you see what its stage measured. Each value is drawn by what it is, detected automatically:

| value | view |
|---|---|
| counts | an interactive histogram: hover a bar for its exact numbers, sort by count or bitstring, show counts or probabilities, keep the top 8/16/32, and **replay** the shots arriving one by one (in a shuffled order, since the order they ran in is not recorded; the end is exactly the run's counts) |
| training (a value with a history) | the curve over every evaluation, hover to read any step, the best value marked, plus the final numbers as tiles |
| parameters | signed bars, hover for each value |
| bitstrings, numbers | chips and tiles |

Two more tabs, for nodes that act on qubits:

- **State**: the exact state right after the node, simulated by the step debugger. Up to 5 qubits you get every amplitude with its phase, and a **Bloch sphere per qubit** (drag to turn them). An entangled qubit's arrow is shorter than 1, and its length is shown. Above 5 qubits you get the most likely basis states.
- **Circuit**: the node's gates as a diagram, expanded as the compiler expands it.

### The output menu

The **…** button at the left of an output opens its menu:

| item | does |
|---|---|
| **Copy output** | copies the outputs (as JSON) and the log lines (without colour codes) to the clipboard |
| **Clear output** | hides this run's output for the cell; the next run shows its new output |
| **Expand to full height** | removes the height limit, so a long output does not scroll inside the cell. **Limit the height** puts it back |
| **Open in a panel** | shows the output in a panel on the right, next to the notebook. **Close** closes it |
| **Save *port* as artifact** | one item per output port of a finished run: saves that value as an [artifact](/guide/artifacts), with **Open** in the confirmation |

The arrow above the menu collapses the output; the band then says *Output hidden*.

### Logs

The log lines a stage printed appear under its outputs, as they stream:

- Terminal colours (ANSI codes) are kept and mapped to the theme. Bold, dim, italic and underline are kept too.
- **Timestamps** shows each line's time, in seconds since the run started.
- A long log shows its first 200 lines; **Show *N* more lines** shows the rest.
- Warnings and errors start with an icon and the word *Warning:* or *Error:*, not colour alone. When the line names a node or stage, **Show in Flow** beside it switches to Flow with that node selected.

### Progress

While a run is live, a cell whose node loads a dataset table shows a progress row per table: its name, a bar, and the numbers that are known.

- A percentage and *done of total* appear only when the total size is known.
- A speed appears once two reports a measurable time apart exist.
- Without a known total, the bar is indeterminate: a moving band, never an invented number. With *reduce motion* set, the band stands still.
- When the table has arrived, the row says *done*.

Uploads and downloads in the [Files panel](#files) use the same rows.

`[n]` counts executions in this session. When you change a cell, it and every cell downstream are dimmed and tagged **stale** until they run again.

### Interact: what if?

Cells whose node has settings you can turn get an **Interact** band, like a notebook's `interact()`. The controls are found from the node's own definition:

- bounded numbers become sliders;
- on/off settings become checkboxes;
- fixed choices become menus;
- a Circuit Block's free θ angles become angle sliders.

Settings that set a width (`n`, `num_qubits`) are left out, because changing them would break the node's connections.

Moving a control re-runs the cell (and what it needs) on the notebook's simulator and redraws the result under the controls. The graph is **not** changed: **Apply to node** writes the values into the node (one undo step), and **Reset** goes back.

θ angles are computed as a sweep the first time you touch one: 25 points from −π to π, run once (reused stages and points come from the cache). After that, scrubbing the slider is instant: it shows the computed point. Angles that cannot be swept (inside a training loop) re-run live instead.

The status at the top right is the real state of the platform:

- **Connected**: the API answers.
- **Busy**: a run from this notebook is in progress.
- **Disconnected**: the API does not answer.

It also shows the batteries this session's runs used.

## The tool rail

A column of icons runs down the left edge of the Code view. Each opens a panel beside the cells; one panel is open at a time. Click the icon again, or press **Esc** in the panel, to close it. With the keyboard, **↑** / **↓** move between the icons and **Enter** or **Space** opens one.

| panel | what it holds |
|---|---|
| **Contents** | composite sections and Text-cell headings, nested; click one to jump to it |
| **Find and replace** | search across cells, and replace in code and text |
| **Snippets** | ready-made groups of nodes to insert |
| **Variables** | what the last run produced, per node |
| **Secrets** | the project's secrets, such as QPU tokens |
| **Files** | the project's workflows, the workspace's datasets, this workflow's artifacts |
| **Data** | a dataset's rows, in the data viewer |

### Find and replace

- Type in **Find**; matches are listed per cell with their line number. Click one to jump to its cell.
- **Aa** matches case, **W** whole words, **.\*** treats the query as a regular expression (an invalid one is reported, with the reason).
- **Code**, **Text** and **Outputs** choose where to search. Code and Text are on by default. Outputs are searched but never edited.
- **Replace** beside a match replaces that one; **Replace all** replaces every match.

A replacement in code is parsed back into the node's settings, as if you had typed it in the cell. If the new code would not parse, that cell is left unchanged and the report names it, with the reason. The changed cells are saved as one graph edit.

### Snippets

A snippet is a small group of real nodes, with the connections between them. **Insert** adds its nodes after the selected cell and connects the selected cell's output to the snippet when the ports fit. Nothing is pasted as loose code. If a connection does not fit, the nodes are still added and the notice lists what was not connected.

Snippets shipped with the release are marked *shipped* and cannot be deleted:

| snippet | nodes |
|---|---|
| Encode features as angles | Angle encoder (4 features) |
| Evaluate a model against a classical baseline | Classical baseline, Evaluate |
| Grover search with an oracle from bitstrings | Bitstrings → Oracle, Grover (3 qubits), Measure |
| Load a dataset | Dataset |
| Prepare features for qubits | Standardize, PCA (4 features), Scale to angles |
| QFT, then measure | QFT (3 qubits), Measure |
| A circuit to sweep over θ | Circuit Block (RY(θ) on one qubit), Measure |
| ZZ feature map | ZZ feature map (4 qubits, 2 repetitions, full entanglement) |

**Save selected cell as snippet** saves the selected code cell's node, with its settings, under a title you give. Your snippets are marked *yours*, are shared with your organisation, and can be deleted with the bin icon. A snippet holds at most 40 nodes. The search box matches titles, descriptions and tags.

### Variables

Variables lists what the **last run** produced, grouped by node: each output, then the node's parameters. Each row shows the name, its kind (the port's type, or *parameter*), its type, shape and size, and a preview of the value. Click a node's name to jump to its cell; **artifacts** opens the artifacts that run saved for it.

It is not a live kernel: it shows the graph's last result. Before the first run the panel says to run the workflow.

### Secrets

Secrets holds the project's secrets, for example a QPU token such as `QISKIT_IBM_TOKEN`.

- Names are upper case: letters, digits and `_`, starting with a letter, at most 64 characters. Values are 1 to 8192 characters.
- Values are encrypted at rest (AES-256-GCM), bound to the project and the name. A value is **never shown again** after you save it: the list shows the name, dots and when it was saved. To change a value, type the name again with the new value and press **Replace**.
- **Available to notebook** decides whether this project's runs receive the secret. You can turn it on or off for each secret in the list.
- A run gets its secrets in memory only. If the same name is set in several places, the **project's** secret wins over the **organisation's**, which wins over the server's **environment**.
- Secrets are sealed (encrypted) before they are stored; nothing is stored in the clear.
- Secrets belong to a project. A workflow that is not in a project has none.

When a run cannot start because a backend needs a secret that is not set, the error names the stage, the backend and the secret, and offers **Add secret**. It opens this panel with the name filled in.

A backend that lacks only a secret, such as IBM Quantum without `QISKIT_IBM_TOKEN`, can still be chosen in the Run view; it is listed as *needs QISKIT_IBM_TOKEN*. The canvas's build check then shows the missing secret with **Add secret**, and so does the Run view. Once the project (or the organisation) has the secret, the build check and the run's checks count it.

### Files

Files lists, from the platform's own stores:

- **Workflows** of this project: **Open**.
- **Datasets** of the workspace, with the latest version and its size: **Open**, **Insert** (adds a Dataset node set to that version), **Download**.
- **Artifacts of this workflow** (the 50 most recent): **Open**, **Download**, and **Insert** for a trained model (adds a Load model node).

**Upload**, or dropping files on the panel, uploads them as [datasets](/guide/datasets). A file in a format the platform does not read is refused with a message. Uploads and downloads show [progress rows](#progress). A meter at the top shows the workspace's storage against its plan.

### Data

Data opens the data viewer on any dataset of the workspace. Pick the dataset and a version (or *latest*). If the selected cell is a Dataset node, its dataset opens first.

- Every row is there: sorting and filters (=, ≠, <, ≤, >, ≥, contains, is missing, is present) run on the server over all rows, and rows load as you scroll.
- Column statistics and histograms come from the statistics computed at upload.
- A quick plot draws one column against another from the rows loaded so far, and says how many.
- **Copy** copies the loaded rows (up to 5000) as tab-separated text.
- **Full screen** opens the viewer over the whole window; **Esc** closes it.

## Switching views

The view you used last is remembered for each workflow.

- **Flow → Code**: the selected node's cell opens in view and highlighted.
- **Code → Flow**: the cell you were in becomes the selected node, centred on the canvas. A cell inside a composite opens that composite first.

Undo and redo (**Ctrl/⌘+Z**, **Ctrl/⌘+Shift+Z**) are shared: they step through the same graph history in both views. Inside a cell's editor, the editor's own undo applies to the text you are typing.

## Keyboard

| keys | does |
|---|---|
| Ctrl/⌘+Enter | run the cell |
| Shift+Enter | run the cell, go to the next |
| Ctrl/⌘+M B / A | add a code cell below / above |
| Ctrl/⌘+M D | delete the cell (asks first, listing the connections that go with it) |
| Ctrl/⌘+M M / Y | turn the cell into Text / Code |
| Ctrl/⌘+M H | all shortcuts |
| Ctrl/⌘+F9 | run all |
| Ctrl/⌘+F8 | run the cells before this one |
| Ctrl/⌘+F10 | run this cell and the ones after |
| Ctrl/⌘+M I | interrupt the run |
| Ctrl/⌘+K, Ctrl/⌘+Shift+P | command palette (also the search box in the top bar) |
| Ctrl/⌘+P | open a workflow by name |
| Ctrl/⌘+B, Ctrl/⌘+Alt+B | show or hide the left panel, the right panel |
| Ctrl/⌘+P | open a workflow by name |
| ↑ ↓ (or K J) | previous / next cell (when not typing) |
| Enter / Esc | start / stop editing the cell |

Ctrl/⌘+M starts a two-key shortcut: press M with Ctrl or ⌘, release, then the letter within 1.5 seconds.

`+ Code` adds a node. It starts unconnected and appears in Flow too, at a free spot; connect it there. Deleting a cell deletes its node, after a confirmation that lists the connections that go with it.
