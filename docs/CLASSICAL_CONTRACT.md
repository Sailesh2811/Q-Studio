# The classical-side contract (IR v0.4)

Phase 2 will add classical nodes: preprocessing, ML models, optimizers, postprocessing. This document fixes now how they talk to the quantum side, so that adding them changes no IR, file format or API.

One reference node, `bitstring_to_int`, proves the contract end to end. Phase 1.8 adds the Dataset and preprocessing nodes, which use it for dataset Tables (see "Tables by reference" below).

## The ClassicalNode interface
A classical node is a node whose manifest has `"engine": "classical"` and a `classical` contract:

```json
"classical": {
  "inputs":  [{"name": "counts", "dtype": "counts", "shape": null, "unit": "shots", "format": "json"}],
  "outputs": [{"name": "values", "dtype": "record", "format": "json", "fields": {
      "most_likely":   {"dtype": "int64",   "shape": [],   "unit": null},
      "integers":      {"dtype": "int64",   "shape": [-1], "unit": null,          "format": "npy"},
      "probabilities": {"dtype": "float64", "shape": [-1], "unit": "probability", "format": "npy"}}}],
  "resources": {"cpu": 0.1, "gpu": 0, "memory_mb": 64},
  "image": "in-process",
  "deterministic": true,
  "loop_safe": true
}
```

| field | meaning |
|---|---|
| `inputs`, `outputs` | Typed ports. `dtype` is one of `int64`, `float64`, `bool`, `str`, `counts` (bitstring → count), `record` (named `fields`) `table` (Arrow, inline) or `table` with format `ref` (a dataset Table, by reference). `shape` is `[]` for a scalar, `-1` for any length, or `null` when the value is not an array. `unit` is physical or statistical (`shots`, `probability`, `Ha`, `s`) or `null`. `format` is how the value crosses a boundary. |
| `resources` | CPU (cores), GPU (count) and memory (MB) one execution needs. The scheduler reserves them when the node runs in its own container. |
| `image` | `in-process` runs the node inside the worker that runs the stage. A container image reference runs it in a separate container, under the same sandbox rules as user code: no network, and CPU, memory and time limits. |
| `deterministic` | The same inputs always give the same outputs. Only deterministic stages are served from the result cache: the runner's stage cache neither stores nor reuses a stage holding a node with `deterministic: false` (enforced since Phase 2.0 M1, `runner._stage_cache_key`). |
| `loop_safe` | May run inside a Variational Loop's iteration (see "Loop feedback" below). It must then be deterministic and in-process. |

The schema is `schemas/node-manifest-v0.4.json`, property `classical` (v0.4 adds the optional `uncertainty` below; every manifest without it is also valid v0.3). A node implements `run_classical(ctx: ClassicalContext) -> {port: value}`, where `ctx` carries `node_id`, `params`, the decoded `inputs` and `load_table` (reads a dataset version's rows by checksum, for Table inputs).

The runner enforces the contract on every execution (`qstudio_exec/runner.py`, `boundary.py`):
- inputs are checked against their declared dtype and shape before the node runs;
- every output must be declared, and is checked against its dtype and shape;
- every output is serialized in its declared format, must read back identically, and must fit the boundary's `max_bytes`;
- a violation fails the run with the port and the reason, e.g. `classical contract: decode.values.integers: declared int64, got float64`.

## Uncertainty (optional, manifest v0.4)
An output port may declare the error estimate its values can carry. It is optional and additive: a port without it is checked exactly as before.

```json
"outputs": [{"name": "metrics", "dtype": "record", "format": "json",
             "uncertainty": {"kind": "discretization", "method": "gci-2grid",
                             "unit": "same-as-value", "observed_order": true}}]
```

| field | meaning |
|---|---|
| `kind` | `discretization`: a numerical (grid) error estimate. |
| `method` | `gci-2grid` or `gci-3grid`: a grid convergence index from two or three grids (docs/multiphysics/PLAN.md §8, after the NASA NPARC grid-convergence page, SOURCES.md V2); `none`: the port declares that its values carry no estimate. |
| `unit` | `same-as-value`, or the unit of `u`. |
| `observed_order` | `true` when the order `p` comes from a grid study, `false` for a nominal order. |

At run time a value with an estimate is an object `{"value": x, "uncertainty": {"u": U, "method": "gci-2grid", "grids": [64, 128], "p": 1.98, "Fs": 3.0}}`, reported as `x ± U`. It may stand for a scalar port's value, or appear anywhere inside a record (for example one metric of a `metrics` record). `boundary.py` (`check_uncertainty`) checks every such object against the declaration: `u` finite and ≥ 0, the declared method, two or three positive grid sizes to match it, `p` and `Fs` numbers if present, no other fields; a port declaring `none` may not carry one; a value with an estimate crosses as JSON. A value without an estimate is always valid: the UI then shows "uncertainty not estimated", never a default. `lbm_flow`, `lbm_thermal_flow` and `lbm_species` declare `none` on their metrics; `field_metrics` (Phase 2.0 M3) declares `gci-3grid` and attaches an estimate from its three-grid runs wherever the observed order is defined.

## Boundaries
A boundary is where a value leaves one stage for another. Since IR v0.3, every stage-to-stage binding carries one:

```json
{"from": {"stage": "s0", "node": "m", "port": "counts"},
 "to":   {"stage": "s1", "node": "decode", "port": "counts"},
 "kind": "Counts",
 "boundary": {"type": "measure_to_classical", "format": "json", "max_bytes": 1000000, "where": "same_worker"}}
```

| boundary type | when | data | serialization | size limit | where it runs |
|---|---|---|---|---|---|
| `measure_to_classical` | a measurement's results go to a classical stage | counts (bitstring → int) | JSON | 1 MB per binding; a larger value is refused with its size | same worker if the consumer is `in-process`, else a separate container |
| `dataflow` | a classical value (parameters, values, an oracle's marked states) goes from one stage to the next | scalars and small lists; arrays; tables; dataset Tables | JSON for scalars and small lists; `.npy` (NumPy's own format: dtype and shape kept, no pickle) for arrays; Arrow IPC for tables; `ref` for a dataset Table | 1 MB per binding (for `ref`, of the descriptor, whatever the dataset's size) | as above |
| `loop_feedback` | inside a Variational Loop: the cost (and gradient) back to the optimizer, new parameters to the circuit | float64 vectors | `.npy` (in memory; nothing leaves the worker) | 64 KB per iteration | always the same worker, inside the M3 executor |

The consumer's contract decides the format of each input; JSON is the default. `where` follows the consumer's `image`.

## Tables by reference (v0.4)
A dataset can be far larger than any boundary. A `Table` port (a dataset's train / validation / test splits) therefore crosses as a **descriptor**, never as rows. The descriptor names:
- the dataset version by content hash (`source.sha256`, `source.table_sha256`);
- the feature and label columns, and the classes;
- the split (ratios, stratified, seed), the shuffle seed and any subsample;
- every preprocessing step with the parameters it fitted on the training split (means, ranges, PCA components, categories, fill values).

The rows stay in the blob store. Any stage rebuilds them from the descriptor (`qstudio_nodes.data.TableData.frames`, using `ctx.load_table`), replaying the steps exactly. That has three consequences:
- the stage cache stores and keys on the descriptor;
- the run record shows the descriptor and no data;
- the same graph always sees the same rows.

```json
{"from": {"stage": "s0", "node": "d", "port": "data"}, "to": {"stage": "s1", "node": "p", "port": "data"},
 "kind": "Table", "boundary": {"type": "dataflow", "format": "ref", "max_bytes": 1000000, "where": "same_worker"}}
```

Each Dataset node is pinned before building: the API resolves its version (including `"latest"`) to a concrete version, checksums and column schema (`params.resolved`). So the IR, and its hash, name exactly the data a run reads.

**The fit check.** From the column schema, the Build Factory derives each Table's feature count through every preprocessing step, and compares it with what a model takes (`feature_width_mismatch`). The message names both numbers and offers the fixes: insert PCA, insert Select features, set the model's n, or One-hot encode text columns. Nothing is truncated or padded silently.

## Fields by reference (Phase 2.0 M4)
A simulation's fields are far larger than a boundary too. The physics solvers (`lbm_flow`, `lbm_thermal_flow`, `lbm_species`) therefore have a `field_ref` output: a `record` with format `ref`, the same `ref` format as a Table, carrying a **field reference** (`qstudio.field-ref/v1`) instead of a Table descriptor:
- the SHA-256 of the frames manifest and of each stored file (display frames, raw frames, final fields), which live in the run's artifact store (Arrow IPC with zstd; `qstudio_physics/frames.py`);
- the grid, the field names and units, the frame count, the solver (name, version, collision) and the scenario SHA-256.

`field_metrics` takes it on its optional `fields` input and reads the stored final fields through the runner's field store (`ctx.field_store`), so nothing is re-run. As with Tables, the stage cache stores and keys on the reference, and the run record shows the reference and no data. A cached stage whose referenced files were deleted (retention) is recomputed instead of reused. This is additive: no schema changed (`format: ref` and `dtype: record` already existed), and the solvers' earlier outputs are unchanged.

```json
{"kind": "qstudio.field-ref/v1", "stored": true, "manifest_sha256": "…", "manifest_bytes": 3720,
 "files": {"display": {"sha256": "…", "bytes": 709850, "dtype": "uint8"}, "raw": {"sha256": "…", "bytes": 778394, "dtype": "float32"},
           "final": {"sha256": "…", "bytes": 354266, "dtype": "float64"}},
 "grid": {"nx": 128, "ny": 128, "nz": 1, "dx": {"value": 0.00787, "unit": "m"}, "origin": {"x": 0.0, "y": 0.0, "unit": "m"}},
 "fields": ["ux", "uy", "rho"], "units": {"ux": "m/s", "uy": "m/s", "rho": "lattice"}, "dtype": "float64", "frames": 51,
 "module": "flow", "solver": {"name": "numpy-d2q9", "version": "qstudio-physics/lbm-d2q9-d2q5/0.4.0", "collision": "regularized"},
 "scenario_sha256": "…"}
```

Outside a runner (a node called directly) there is no store, and the output says so: `{"kind": "qstudio.field-ref/v1", "stored": false, "reason": "…"}`.

## Loop feedback and classical nodes
The M3 executor (`qstudio_nodes/library/optimizers.py`) is the model for the quantum–classical loop:
1. the circuit is compiled once;
2. each iteration binds parameters, evaluates on the backend, and hands the cost to the optimizer;
3. checkpoints, pause, resume and caps all happen at iteration boundaries.

A Phase 2 classical node with `loop_safe: true` runs at that boundary, inside the same worker: a cost function, a regularizer, a learned optimizer step. Its inputs and outputs are float64 vectors under the 64 KB per-iteration limit. A node that is not loop-safe can only run before or after a loop, as its own stage.

## The reference node: `bitstring_to_int`
It decodes measured bitstrings into the integers they stand for, most likely first, with their probabilities; `signed: true` reads them as two's complement.

```python
from qstudio import Graph, Grover, Measure, BitstringToInt

g = Graph("decode")
s = g.add(Grover(n=3, marked=["101"]), "search")
m = g.add(Measure(), "m")
d = g.add(BitstringToInt(), "decode")
g.connect(s.out, m["in"])
g.connect(m.counts, d.counts)
g.run()["stages"][-1]["outputs"]["decode.values"]["most_likely"]   # 5
```

The run record shows how each part crossed: `integers` and `probabilities` as `.npy` (192 bytes each for 8 outcomes), and `most_likely` as JSON. `tests/unit/test_classical.py` covers it end to end.

## Versions and migration
| schema | change | upgrade |
|---|---|---|
| `qstudio-graph/v0.3` | optional `compile` options (graph and node, used by the M7 compiler); nothing required | v0.1 and v0.2 graphs are accepted and renamed; all three build to the same IR (tested) |
| `qstudio-ir/v0.3` | `classical` on classical nodes; `boundary` on every binding; optional `compile` on a quantum or hybrid stage (the graph's and its nodes' choice, M7) | `qstudio_build.migrate.upgrade_ir` derives both for a stored v0.2 IR. The runner calls it on load, so old runs re-run (tested with a real v0.2 IR in `tests/fixtures/ir/`) |
| `qstudio-ir/v0.4` | the `Table` and `Model` port kinds; the `ref` boundary format | a v0.3 IR has neither, so `upgrade_ir` only re-derives the same contracts and boundaries |
| `node-manifest-v0.3` | optional `classical` contract; `table` dtype with format `ref`, port kinds `Table` and `Model` (additive) | none needed |
| (no schema change; Phase 2.0 M4) | a `record` with format `ref` may carry a field reference (`qstudio.field-ref/v1`); new optional ports `field_ref` (solvers) and `fields` (`field_metrics`) | none needed |
| `node-manifest-v0.4` | optional `uncertainty` on classical output ports (additive, Phase 2.0); a new schema file, as released schemas are immutable (`docs/release/COMPATIBILITY.md`) | none needed: a v0.3 manifest is a valid v0.4 manifest |

The native (mypyc) Build Factory is generated from the same source at build time, so the change was made once.
