# Tour of the interface

> **Status: Shipped.** Screenshots may show an earlier layout of the same screens.

## Welcome and projects

![Welcome screen](/img/welcome.png)

The start screen has three panes, like the workspace ([Sign in](/guide/sign-in) describes the choice it opens with).

- **Left, the side bar:** who is signed in (with the battery level when the server meters runs, and **Sign out**), **Documentation** (this site), **Deleted projects** when the Trash holds any; **In a project**: **Datasets**, **Marketplace**, **Artifacts** and **Run history**, each opening its guide here, since they live inside a project; **Tools**: **Command-line tool** copies `uv run qstudio --help`, and **Keyboard shortcuts** lists the notebook's keys; **Learn**: the tour, getting started and the concepts page; and the theme. At the foot, this copy's version and whether its server answers.
- **Middle:** a greeting from the clock, then the sign-in choice. Once made, **Start** (**New project** asks for a name, then opens the workspace; **Resume** opens your latest project; **Open a workflow file…** adds a saved `.qstudio.json` to your latest project, or to a new one) and **Recent projects** with their real last-edit times.
- **Right, the panel:** the shipped examples as tiles, two to a row, each drawn as its own graph and marked with its category's colour. **Featured** first; **All** or a category shows every one. Picking one creates a new project holding it (named after the example).

## The workspace

![The workspace](/img/workspace.png)

| area | what it is |
|---|---|
| **Top bar** | the project menu (rename, switch, close), the **File**, **Edit**, **View**, **Go**, **Run** and **Help** menus, a search box in the middle (it opens the command palette: commands, workflows, nodes, panels, projects, the theme, the documentation), and the battery level when runs are metered. At the right end, the **Aiden** button opens Aiden's panel. |
| **Left rail** (far left) | what is used at any step: the left panel's views, **Project**, **Components** (the node palette with search), **Files** (each workflow as the `.qstudio.json` that Save writes, read-only; not the Code view's **Files** panel for uploads), **Datasets** and **Extensions** (what is installed, with search and Install from file; an extension's details, the registry and the VS Code marketplace open in the middle, as in VS Code); the **Marketplace** and **Artifacts** pages; and at the foot **Aiden** (opens Aiden's panel at the right; Aiden is not in this release), the account menu (sign-in, batteries, the theme, Sign out) and **Settings**. |
| **Left panel** | the view the rail chose. **Project**: **Workflows** and their folders, **Synced files**, **Components** (drag onto the canvas, click for details) and **Recent runs** (kept on the platform). In the Code view: the notebook's tools (contents, find and replace, snippets, variables, secrets, files, data). |
| **Tab strip** | each open workflow or page is a tab, in one row; `+` creates a new workflow. |
| **Run bar** (top of the canvas) | **Flow \| Code** (the visual canvas or the interactive notebook of the same workflow), the view menu (Canvas, Run, Results, History, Compare…), the save state, the **Build** and **Checks** chips, **Results**, **History**, the fidelity target, the compiler, the estimated cost, and **Run**. |
| **Canvas / Notebook** | where you build and run. In Flow: pan/zoom the node graph; zoom, fit and the **Compact / Circuit** node style at the bottom left, the edge legend at the bottom right, build problems at the bottom. In Code: edit and execute cells sequentially. |
| **Right panel** | about the open workflow, whatever view it is on: the **Inspector** (the selected node's or connection's settings; opens when you select one), its **Artifacts**, its **Runs** (with **Re-run exactly**) and **Checks**: the last run's stages and report, the earlier runs' reports on request, and what the checks cover. |
| **Aiden** (right of the right panel) | Aiden's panel, opened by the **Aiden** button in the top bar, the rail or **View → Appearance**. Aiden is not in this release: the panel says so, that it is coming and that it is in pilot trials, and its message box is off. |
| **Right rail** (far right) | the four buttons that open those panels; the active one is filled, clicking it again closes the panel. Off while no workflow is open. Both rails fold to a thin edge with the chevron at their foot (or **View → Appearance**); the edge's chevron unfolds them. |
| **Status bar** | the left panel's toggle (Ctrl/⌘+B), the save time, `5 nodes · 4 edges` for the open graph (or the composite you are inside), and the right panel's toggle (Ctrl/⌘+Alt+B). |

The editor always keeps at least 440 px. A panel that would not fit closes the other right-hand panel (the right panel or Aiden), then hides the left panel; a window that shrinks with panels open gives Aiden up first, then the right panel, then the left panel. Nothing is drawn over anything else. The Run, Results, History and other views fill the editor: on a wide editor the Run view puts the controls at the left and the run's status, stages and log at the right, and Results flows in two columns.

Every block in the Studio is a backend node: everything you can drag can be built, compiled and run.

## Flow vs Code: Visual Canvas & Interactive Notebook

At the left of the run bar, the **Flow | Code** toggle switches between two synchronized representations of the exact same workflow:

- **Flow (Visual Canvas)**: Wire algorithms together with drag-and-drop ease, inspect port compatibilities, and manage multi-stage data pipelines.
- **Code (Interactive Notebook)**: A Google Colab / Jupyter-style reactive notebook where every node is an executable code cell:
  - **Gutter Run Button & `[n]` Execution Count**: Run any cell with `Ctrl/⌘+Enter` or run through dependencies with `Shift+Enter`.
  - **Connections Bar**: Read-only port summary showing inputs and outputs without cluttering code.
  - **Live Cell Outputs**: Interactive histograms with shot replay, 3D Bloch spheres, statevector tables, and loss curves render directly below the code cell.
  - **Interact Sliders**: Live "what-if" parameter exploration with real-time simulator re-evaluation.
  - **Text Cells**: Add Markdown documentation, math formulas, and architecture notes throughout the notebook.

## Components: the block library

![Component library and canvas](/img/palette-and-canvas.png)

Open **Components** in the Project panel (or the Components rail panel, which adds search). Each row is a block with its own glyph. **Drag a row onto the canvas** to add it. The full catalogue with every port and parameter is in the [node reference](/reference/nodes).

## The node

A block shows its name, a one-line summary of its parameters, **input pins on the left**, **output pins on the right** and, for algorithms that take a circuit, **slots along the bottom** (shown with a ◇).

- Pin colour = port family (cyan qubits, violet operators, amber parameters, blue counts/bitstrings, magenta results).
- Hover a pin to see its exact type and width, e.g. `in · QReg[3]`.
- Two looks, same wiring — switch with **Compact / Circuit** (bottom-left). Circuit style draws wires through a gate box.

![Circuit node style](/img/circuit-style.png)

## Right-click menu

![Context menu](/img/context-menu.png)

| item | does |
|---|---|
| **Code** | opens this block's circuit beside the canvas ([details](/guide/canvas#code-beside-the-flow)) |
| **Settings** | edits its parameters |
| **Edit circuit** | (Circuit Blocks) opens the [composer](/guide/composer) |
| **Open** / **Ungroup** | (composites) enter or dissolve it |
| **Group as composite** | wraps the selected blocks into one |
| **Delete** | removes the block and its connections |

## Run and Results

![Run view](/img/run-grover.png)

The **Run** view has the backend picker, the backend's condition set, and the live stage list — including the dashed **boundary** lines where a classical result crosses from one stage to the next. **Results** shows what came out. See [Run and read results](/guide/running).
