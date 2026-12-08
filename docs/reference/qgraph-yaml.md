# `.qgraph.yaml` reference

> **Status: Shipped.** The readable file form of a workflow graph (schema `qstudio-graph/v0.3`, `schemas/graph-v0.3.json`).
> The samples on this page are run by the doc tests (`scripts/doc_tests.py`). The canvas, the Python library and the
> CLI all read and write it; the guide is [Code first](/guide/code-first#the-qgraph-yaml-format).

## A complete file

This file builds and runs as it is:

<!-- doctest: offline -->
```bash
cat > grover.qgraph.yaml <<'EOF'
schema: qstudio-graph/v0.3
name: Grover
nodes:
  search:
    type: grover
    params:
      marked: ['101']
      n: 3
  m:
    type: measure
edges:
  measure:
  - search.out -> m.in
EOF
qstudio validate grover.qgraph.yaml
qstudio build grover.qgraph.yaml -o ir.json
python -c "import json; print(json.load(open('ir.json'))['schema'])"
```

`qstudio validate` runs the canvas's own checks; `qstudio build` writes the [IR](/reference/ir). Neither needs a
server or an account.

## Keys

| Key | Required | Meaning |
|---|---|---|
| `schema` | yes | `qstudio-graph/v0.3` (v0.1 and v0.2 files are read too and build to the same IR) |
| `name` | no | A label |
| `nodes` | yes | A map from node id to `{type, params}`. `type` is a node type from the [Node reference](/reference/nodes); `params` follow that node's schema |
| `edges` | no | Edges grouped by kind (`compose`, `invoke`, `measure`, `dataflow`), each written `source.port -> target.port`. An edge with `modifiers` or a `qubit_map` is a map: `{edge: "a.out -> b.in", modifiers: {ctrl: 1}}` |
| `verify` | no | What blocks should do, checked by `qstudio verify` (for example `{kind: truth_table, marked: ['1011']}`) |
| `compile` | no | On the graph or on a node: which compiler and level ([Compilers](/guide/compilers)) |
| `library` | no | Composite definitions used by the graph |
| `layout` | no | Canvas positions `{node: [x, y]}`, kept at the end of the file |

The kind of each edge must match its ports; the [port rules](/reference/ports) list which kinds connect.

## Rules

- **Deterministic:** writing the same graph twice gives the same text, with parameter keys sorted.
- **Round trip:** canvas → file → canvas gives the identical graph (edges may come back in another order).
- **Comments are not kept** when a tool rewrites the file (`qstudio sync`, `Graph.save`).
- A file names node types; a file saved by a newer build may name types this build does not have, and is refused
  with `unknown_node_type`.

## Run it

<!-- doctest: offline timeout="900" -->
```bash
qstudio run grover.qgraph.yaml --backend menos --shots 1000
```

The counts peak at `101`. With an account, `qstudio sync grover.qgraph.yaml` keeps the file and an open canvas in
step ([Code first](/guide/code-first#keep-a-file-and-the-canvas-in-step)).
