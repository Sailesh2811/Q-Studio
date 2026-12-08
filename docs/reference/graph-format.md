# Graph JSON format

What the canvas sends to the backend and what `POST /graphs/*` and `POST /runs` accept. Schema: `schemas/graph-v0.3.json` (v0.3 adds optional `compile` options per graph and node; v0.1 and v0.2 graphs are accepted and build to the same IR). As a readable file: [`.qgraph.yaml`](/guide/code-first#the-qgraph-yaml-format). Graphs written as `qstudio-graph/v0.1` (by earlier builds) are still accepted and upgraded: v0.2 only adds optional edge fields, and a v0.1 graph builds to exactly the same IR.

```json
{
  "schema": "qstudio-graph/v0.2",
  "name": "optional label",
  "nodes": [ { "id": "search", "type": "grover", "params": { "n": 3, "marked": ["101"] } } ],
  "edges": [ { "id": "optional", "source": "search", "sourcePort": "out",
               "target": "readout", "targetPort": "in" } ],
  "library": { }
}
```

## Nodes

| field | meaning |
|---|---|
| `id` | unique within its graph; must not contain `/` (reserved for nesting paths) |
| `type` | a node type id — see [Nodes](/reference/nodes) (`grover`, `circuit_block`, `composite`, …) |
| `params` | the node's parameters; defaults are filled in and widths inferred when building |
| `version` | optional pin, e.g. `"0.1.0"`; the build fails if it doesn't match the installed manifest |

Extra fields such as canvas `position` are allowed and ignored.

## Edges

`source`/`sourcePort` is an **output** port; `target`/`targetPort` an **input** port or slot. `id` is optional and only used to point error messages at an edge. Three optional fields (v0.2):

| field | on | meaning |
|---|---|---|
| `kind` | any edge | `compose`, `invoke`, `measure` or `dataflow`. The kind follows from the ports; if you write it, it must match (`edge_kind_mismatch` otherwise). It is checked, not hashed. |
| `modifiers` | invoke edges | `{"ctrl": k, "inv": true, "power": p, "repeat": r}`; all optional. The invoked node must be unitary. `ctrl` adds *k* control qubits, so the slot must be *k* wider. Identity values (`ctrl 0`, `inv false`, `power 1`, `repeat 1`) are dropped before hashing. |
| `qubit_map` | compose edges | one entry per **target** qubit: the source qubit it takes, or `null` for a fresh ancilla `|0⟩`. Required when the two registers differ in width; source qubits not listed stop there. |

```json
{ "source": "t", "sourcePort": "unitary", "target": "qpe", "targetPort": "unitary",
  "modifiers": { "inv": true, "power": 2 } }
{ "source": "prep", "sourcePort": "out", "target": "block", "targetPort": "in",
  "qubit_map": [1, null, 0] }
```

## Circuit blocks

```json
{ "id": "oracle", "type": "circuit_block",
  "params": { "num_qubits": 4,
              "ops": [ { "op": "x", "q": [2] },
                       { "op": "mcz", "q": [0, 1, 2, 3] },
                       { "op": "x", "q": [2] } ] } }
```

`ops` is the list of gate operations the composer edits (controls first, target last in `q`):

| op | form |
|---|---|
| gates | `{"op": "rz", "q": [1], "p": [0.5]}` — names: `id h x y z s sdg t tdg sx rx ry rz p u cx cy cz ch cp crx cry crz rzz swap cswap ccx ccz mcx mcz mcp` |
| symbol parameter | `"p": [{"sym": "theta", "i": 0, "mul": 2.0, "add": 0.25}]` = 2·theta[0] + 0.25 (declare in `symbols`) |
| measurement | `{"op": "measure", "q": [2], "c": "c", "b": [2]}` — qubit 2 into bit 2 of register `c` |
| barrier / reset | `{"op": "barrier", "q": [0, 1]}`, `{"op": "reset", "q": [0]}` |
| classical condition | `{"op": "if", "c": "c", "value": 1, "bit": 0, "body": [ … ]}` |

Other params: `symbols` (`{"theta": 2}`), `cregs` (`{"c": 4}`), `bindings` (preview/fixed values for symbols), `promoted` (`{"name": "T gate", "docs": "…"}` — the block is a Subroutine; only allowed when it is unitary).

A block is **unitary** when it has no `measure`, `reset`, `prep` or `if` op. Only a unitary block has a `unitary` output.

## Composites

An inline composite holds its own graph and declares its ports:

```json
{ "id": "iqft8", "type": "composite",
  "params": { "label": "IQFT (8)",
    "graph": {
      "nodes": [ { "id": "inv", "type": "iqft", "params": { "n": 8 } } ],
      "edges": [],
      "inputs":  [],
      "outputs": [ { "name": "unitary", "kind": "Unitary", "arity": 8, "from": ["inv", "unitary"] } ]
    } } }
```

Input ports use `"to": ["innerNode", "port"]`; output ports use `"from": [...]`. Inner nodes may be composites themselves, to any depth (limit 256).

Alternatively `params.ref` names an entry in the graph's top-level `library` (`{"name": {nodes, edges, inputs, outputs}}`), so several instances share one definition. The canvas always writes inline graphs.

## Determinism

Building normalises the graph first: nodes and edges are sorted, canvas fields, edge ids and declared edge kinds are dropped, identity modifiers removed. Any graph with the same meaning gives the same IR and hash.
