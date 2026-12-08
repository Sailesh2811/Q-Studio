# IR — `qstudio-ir/v0.4`

> **Status: Shipped.** The current IR is `qstudio-ir/v0.4`; it is a frozen contract: a new version is added, never changed in place. The example below is an older v0.2 document: v0.4 has the same shape, plus the additions named in the next paragraph.

The Build Factory's output: a versioned, canonical JSON document describing *what will run*, independent of any SDK. Schema: `schemas/qstudio-ir-v0.4.json`. v0.3 added the classical contract on classical nodes and a `boundary` on every stage-to-stage binding; v0.4 adds the `Table` and `Model` port kinds and the `ref` boundary format, which carries a dataset Table by reference. A stored v0.2 or v0.3 IR is upgraded when it is re-run. Get one with `POST /graphs/build`.

## Guarantees

- **Deterministic** — the same graph produces byte-identical JSON (sorted keys, fixed separators, ASCII).
- **Content hash** — `content_hash` is the SHA-256 of the canonical document without that key. `graph_hash` is the hash of the normalised input graph.
- **Explicit boundaries** — classical hand-offs between stages are listed in `bindings`.
- **Explicit edges** — every connection is listed in `edges` with its formal kind (`compose`, `invoke`, `measure`, `dataflow`), its modifiers and qubit map.

## Shape

A condensed real example (the *Bitstring → Grover Bridge*):

```json
{
  "schema": "qstudio-ir/v0.2",
  "graph_hash": "sha256:…", "content_hash": "sha256:…",
  "nodes": {
    "bridge": { "type": "bitstrings_to_oracle", "node_type": "subroutine", "is_unitary": true,
                "engine": "quantum", "role": "subroutine", "widths": {"oracle": 3} },
    "search": { "type": "grover", "node_type": "algorithm", "is_unitary": false, "role": "wired",
                "widths": {"in": 3, "out": 3, "oracle": 3, "diffuser": 3},
                "operands": { "oracle": { "sub": "bridge" } } }
  },
  "edges": [
    { "from": {"node": "bridge", "port": "oracle"}, "to": {"node": "search", "port": "oracle"}, "kind": "invoke" },
    { "from": {"node": "m0", "port": "counts"}, "to": {"node": "bridge", "port": "bits"}, "kind": "dataflow" },
    { "from": {"node": "prep", "port": "out"}, "to": {"node": "m0", "port": "in"}, "kind": "measure" },
    { "from": {"node": "search", "port": "out"}, "to": {"node": "m1", "port": "in"}, "kind": "measure" }
  ],
  "stages": [
    { "id": "s0", "engine": "quantum", "nodes": ["prep", "m0"], "depends_on": [],
      "num_qubits": 3, "layout": { "prep": [0,1,2], "m0": [0,1,2] }, "inputs": [] },
    { "id": "s1", "engine": "quantum", "nodes": ["search", "m1"], "subroutines": ["bridge"],
      "depends_on": ["s0"], "num_qubits": 3,
      "inputs": [ { "node": "bridge", "port": "bits", "kind": "Counts",
                    "from": { "stage": "s0", "node": "m0", "port": "counts" } } ] }
  ],
  "bindings": [ { "from": {"stage":"s0","node":"m0","port":"counts"},
                  "to":   {"stage":"s1","node":"bridge","port":"bits"}, "kind": "Counts" } ],
  "terminals": [ { "stage": "s1", "node": "m1", "port": "counts", "kind": "Counts" } ]
}
```

## Fields

| field | meaning |
|---|---|
| `nodes` | every node after composite expansion, keyed by **path** (`outer/inner/node`), with resolved `params` (defaults filled, widths inferred), `widths`, `node_type`, `is_unitary`, `role` and slot `operands` |
| `node_type` | `algorithm`, `subroutine`, `circuit_block`, `measurement`, `classical` ([concepts](/guide/concepts#_2-·-three-node-types)) |
| `is_unitary` | whether the node is a pure gate, i.e. may be invoked and modified |
| `role` | `wired` (on qubit wires — and possibly also invoked as a gate), `subroutine` (only called as a gate by a slot), `hybrid` (training / bridge stage), `classical` |
| `operands` | slot → `{"sub": node}` (a gate built in this circuit) or `{"bound": {node, port}}` (an operator produced by an earlier stage), plus the invoke edge's `modifiers` |
| `edges` | every connection: `from`, `to`, `kind`, and `modifiers` (invoke) or `qubit_map` (compose) when set |
| `stages[].engine` | `quantum` (one circuit), `hybrid` (bounded optimiser loop), `classical` |
| `stages[].nodes` | the blocks in the stage, in topological order |
| `stages[].layout` | each node's global qubit indices — qubit allocation per coherent segment |
| `stages[].num_qubits` | qubits in the stage's circuit |
| `stages[].inputs` | classical values the stage needs and where they come from |
| `stages[].bounds` | hybrid stages: `{max_iters, optimizer}` — the unrolled loop bound |
| `stages[].target_hints` | `num_qubits`, `measured`, `statevector_ok`, `dynamic` — what routing checks |
| `bindings` | the explicit classical hand-offs (execution boundaries) |
| `terminals` | classical outputs nobody consumes — what **Results** displays |

An input with `"dynamic": true` is *feed-forward inside one circuit* (see [Dynamic circuits](/guide/dynamic-circuits)); it is not an execution boundary and has no entry in `bindings`.

## From v0.1

v0.2 adds `edges`, each node's `node_type` and `is_unitary`, and modifiers on operands; every v0.1 field is unchanged. Graphs in `qstudio-graph/v0.1` are upgraded on input and give the same `graph_hash` as before. Content hashes changed once, with the schema string.
