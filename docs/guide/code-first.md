# Code first: Python, files, CLI

> **Status: Shipped.** The Python package (`qstudio`) and the `qstudio` command are not on PyPI in this release:
> they install from a Qaulium Studio checkout (`uv sync`). Everything they do is also in the
> [HTTP API](/guide/api-usage). Limit: `qstudio deploy` and the other instance commands are not in this release.

Everything the canvas builds can be written in Python, kept in Git as a readable `.qgraph.yaml` file, and run, verified or deployed from a terminal. A file and an open canvas can also stay in step while you edit either.

## The Python library
<!-- doctest: offline timeout="900" -->
```python
from qstudio import Graph, VQC, ClassifierToOracle, Grover, Measure, edges

g = Graph("VQC → Grover")
vqc = g.add(VQC(n=4, dataset={"rule": "all_ones", "bits": [0, 1]}), "vqc")
c2o = g.add(ClassifierToOracle(n=4), "c2o")
search = g.add(Grover(n=4), "search")
m = g.add(Measure(), "m")
g.connect(vqc.weights, c2o.weights)
g.connect(*edges.invoke(c2o.oracle, search.oracle))     # or just g.connect(...): the kind is inferred
g.connect(c2o.num_solutions, search.num_solutions)
g.connect(search.out, m["in"])                          # `in` is a Python keyword

g.validate()                  # the canvas's own checks
g.build()                     # the IR (deterministic)
g.run(backend="menos", shots=4096, seed=7)
g.save("vqc_grover.qgraph.yaml")
```

There is one class per node type, generated from the node manifests, so it always matches the platform: `Grover`, `VQC`, `QFT`, `CircuitBlock`, `BitstringToInt`, …
- `Grover.ports` lists a node's ports.
- `node.out` and `node["in"]` name a port.
- Parameters are checked by the same Build Factory the canvas uses.

The graph above builds to exactly the IR of the canvas's *VQC → Grover* template (`tests/unit/test_code_first.py`).

## The `.qgraph.yaml` format
<!-- doctest: skip reason="an excerpt of the file the Python example saves; a complete file is run in reference/qgraph-yaml.md" -->
```yaml
schema: qstudio-graph/v0.3
name: VQC → Grover
nodes:
  vqc:
    type: vqc
    params:
      dataset:
        bits: [0, 1]
        rule: all_ones
      n: 4
  search:
    type: grover
    params:
      n: 4
edges:
  dataflow:
  - vqc.weights -> c2o.weights
  invoke:
  - c2o.oracle -> search.oracle
verify:
  oracle:
    kind: truth_table
    marked: ['1011']
layout:
  vqc: [0, 40]
  search: [580, 40]
```

- **Nodes:** one block each, in the graph's order, with parameter keys sorted.
- **Edges:** grouped by kind, written `source.port -> target.port`. An edge with `modifiers` or a `qubit_map` is a mapping: `{edge: …, modifiers: {ctrl: 1}}`.
- **`layout`:** canvas positions only, at the end. Moving a block changes one line there, and editing code never touches it.
- **`verify`** (optional): what blocks should do, checked by `qstudio verify`.
- **`compile`** (optional, on the graph or a node): which compiler and level to use. See [Compilers](/guide/compilers).
- **`library`** (optional): composite definitions.

Writing the same graph twice gives the same text. The canvas → file → canvas round trip gives the identical graph (edges may come back in a different order, which means nothing), and the file → IR step is deterministic; both are tested.

Comments you write in a file are not kept when a tool rewrites it (`qstudio sync` writing a canvas edit back, or `Graph.save`).

## The CLI on local files
None of these needs a server or an account. MENOS simulates on this machine.

<!-- doctest: offline timeout="900" -->
```bash
qstudio validate vqc_grover.qgraph.yaml    # the file the Python example above saved
qstudio build vqc_grover.qgraph.yaml -o ir.json
qstudio run vqc_grover.qgraph.yaml --backend menos --shots 4096
```

<!-- doctest: skip reason="verify needs a file with a verify: section" -->
```bash
qstudio verify graph.qgraph.yaml        # exit 1 if a block is not what its spec says (or the file has no verify: section)
```

## Keep a file and the canvas in step
<!-- doctest: skip reason="sync keeps running and watching the file until stopped" -->
```bash
qstudio login --url https://studio.qauliumai.com/api    # shows a code and opens a page where you allow it
qstudio sync graph.qgraph.yaml
```

The file becomes a workflow on the platform. Open it from **Project → Synced files**, or at the link `sync` prints.

From then on:
- **Saving the file** updates the open canvas within about a second.
- **Edits on the canvas** are written back to the file.
- **Both sides edited at once:** the canvas version wins, and your file edit is kept beside it as `graph.conflict.qgraph.yaml`.
- **`verify:` specs:** they belong to the file, and canvas edits keep them.

The link between file and workflow is kept in `.qstudio/sync.json` next to the file.

## Simulation scenarios

A 2D flow, heat or species simulation is an `lbm_flow`, `lbm_thermal_flow` or `lbm_species` node. Its `scenario`
parameter holds the grid, the blocks and the parameters. You can draw a scenario in three places:

- **On the canvas:** use **Edit scenario…** in the node's menu to open the scenario builder.
- **In a notebook:** use the node's cell, which has a *Scenario* area.
- **In Python:** use `qstudio.Scenario`.

<!-- doctest: offline timeout="900" -->
```python
from qstudio import Scenario

s = Scenario("flow", nx=96, ny=34, length=(0.15, "m"))
s.wall(0, 0, 95, 0).wall(0, 33, 95, 33)          # rectangles, corners included
s.inlet(0, 1, 0, 32, velocity=(0.01, "m/s"), direction="+x", profile="parabolic")
s.outlet(95, 1, 95, 32)
s.wall(24, 13, 31, 20)                             # an obstacle
s.set(Re=20, reference_length=(0.05, "m"), max_steps=20000)
print(s.validate())   # every guard: refusals and warnings, each with its reason and fix
result = s.run()      # runs here, after validation; in Jupyter it shows the metrics and the final field
s.graph("Channel").save("channel.qgraph.yaml")
```

**The block map.** In `.qgraph.yaml` the blocks are written as a block map: one line per grid row, top row
first, one character per cell, with a legend that gives each block's settings. Moving one block by one cell
therefore changes one or two lines of the diff. Here is a short example, with the legend written inline (the file
writes each setting on its own line):

<!-- doctest: skip reason="a fragment of a scenario parameter, not a command" -->
```yaml
map:
  legend:
    '#': {type: solid}
    I: {direction: +x, profile: parabolic, type: inlet, velocity: {unit: m/s, value: 0.01}}
    O: {type: outlet}
  rows:
  - '##########'
  - I........O
  - '##########'
```

**Units.** Give quantities as a value and a unit (`(0.01, "m/s")`). The server checks them with pint. Re, Pr, Ra,
Sc and Da are plain numbers.

**Temperatures.** A heater or cooler takes either a physical `temperature` or a dimensionless `theta`. A theta
scenario stores the temperature field as θ, with no unit. It is shown in kelvin only if you also give
`reference_temperature` and `temperature_difference`.

**In the builder.** You can work with the keyboard alone:

| keys | what they do |
|---|---|
| arrows (Shift: 8 cells) | move the cursor |
| Enter | place the selected block |
| Delete | erase the cell |
| 1–7 | choose a block type |
| 0 | choose the eraser |
| R | rotate an inlet or a moving wall |
| N | start a new block |
| I | pick the block under the cursor |
| B | put walls along the open edges |
| Ctrl+Z, Ctrl+Y | undo, redo |

Every action is announced to screen readers. The checks update as you edit:

- The geometry checks run at once.
- The server's unit and guard checks follow a moment later.
- Each problem gives its reason and a fix, and outlines the cells it concerns.

## In GitHub
`templates/github/qstudio.yml` is a workflow for pull requests. Copy it to `.github/workflows/`. It validates every `.qgraph.yaml`, verifies the ones with a `verify:` section, and runs your tests, all on the runner.
