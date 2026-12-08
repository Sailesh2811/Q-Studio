# Parameter sweeps

> **Status: Shipped.**

A sweep runs one circuit at many parameter values: an energy landscape, a rotation scan, a calibration curve. The circuit is compiled and checked once; each point then only binds its values and runs.

## What can be swept
Any element of a circuit block's symbols, named `node.symbol[i]`. A one-element symbol can be named `node.symbol`.

The Run view's **Sweep parameters** panel lists them. In code, a block declares its symbols:

<!-- doctest: skip reason="a fragment: one node of a Python graph" -->
```python
rot = CircuitBlock(num_qubits=2, symbols={"theta": 2}, ops=[
    {"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]},
    {"op": "cx", "q": [0, 1]},
    {"op": "ry", "q": [1], "p": [{"sym": "theta", "i": 1}]},
], bindings={"theta": [0.0, 0.0]})
```

An element you don't sweep keeps its binding.

## Describing the points
```json
{"params": {
   "rot.theta[0]": {"range": {"start": 0, "stop": 3.1416, "num": 13}},
   "rot.theta[1]": {"grid": [0, 0.8, 1.6, 2.4, 3.2]}},
 "sample": {"n": 30, "seed": 1}}
```

| axis | means |
|---|---|
| `grid: [values]` | these values |
| `range: {start, stop, num}` or `{start, stop, step}` | evenly spaced values |
| `list: [values]` | paired by position with the other `list` axes, which must have the same length |

- **Grid and range axes are crossed:** every combination is a point. The pairs of the `list` axes are crossed with them.
- **`sample`** keeps `n` of those points, chosen with `seed`; the same seed gives the same points.
- **Limits:** a sweep computes at most 10,000 points. It may describe up to 10,000,000 before sampling.

## Cost before you start
The panel shows the number of points, how many are **new**, and *~time* and *~batteries* for those.

- **The figure is measured:** one new point runs now, timed three times, and the median is multiplied by the new points. The measured point is kept, so the sweep doesn't compute it again.
- **Cached points cost nothing.**
- **The API:** `POST /graphs/sweep/estimate` gives the same figures.

## Running
**Run sweep · N points** in the Run view, or:
- the API: `POST /runs` with a `sweep` field;
- the library: `g.run(sweep={...})`;
- the CLI: `qstudio run graph.qgraph.yaml --sweep sweep.yaml --csv points.csv`.

**What happens:**
- **Compiled once.** The stage is compiled once with the swept symbols left symbolic, and checked once, at seeded random values.
- **Each point equals a single run.** It runs with the run's seed, so it gives exactly what a single run with those values gives.
- **IBM devices:** the points go as **one Sampler job**, so there's one queue wait, not one per point.
- **Progress:** the orb fills as points finish, and the run panel shows points done, and how many came from the cache.
- **Pause, cancel and resume** happen between chunks of points. Finished points are checkpointed, so **Resume** only computes the rest. A worker that stops mid-sweep resumes the same way.

**Overlapping sweeps:**
- Each point of a deterministic run (a simulator with a seed) is kept in your org's point cache. It's keyed by the IR, its values, the conditions, the seed and the package versions.
- A sweep that overlaps an earlier one only computes its new points.
- An identical sweep is served whole from the result cache.

**Sweeps have their own workers**, so a long sweep never holds up a single run.

## Results
The Results view shows, for an output and an outcome you pick, **P(outcome)** at every point:
- against one parameter as a line;
- against two as a heatmap;
- any other parameters held at a value you choose.

A table lists the points, with the most likely outcome of each.

**Export:** **CSV** and **Parquet** (`GET /runs/{id}/sweep.csv`, `/sweep.parquet`) hold one row per point, output and outcome: `point, <each parameter>, cached, output, outcome, count, probability`. In Python, `qstudio.sweep_rows(result)` gives the same rows.

## On an instance
An instance takes a sweep too: `POST /v1/jobs` with `{"sweep": {...}}`.

**Kept by the platform:**
- Its record and points are kept by the platform, not only by the replica running it, so `GET /v1/jobs/{id}` answers after the instance sleeps, restarts or is redeployed.
- A job whose replica stopped reporting (no progress for 60 s) is shown as `interrupted`.
- Submitting it again reuses every point already computed.

## Sweeping a physics node
A deterministic classical node that runs in-process (`field_metrics`, for example) can be swept too. Each point runs the node with one of its parameters replaced. Name the parameter by its path in the node's parameters:

```json
{"params": {"metrics.case.active_sites": {"subsets": {"of": 12, "sizes": [1, 2]}}}}
```

| axis | means |
|---|---|
| `list: [values]` | these values; any JSON, e.g. lists of site numbers |
| `subsets: {of, sizes}` | every subset of `0 … of−1` with one of these sizes, smallest first |
| `grid`, `range` | numbers, as for circuits |

**Inside a graph.** A run carries one sweep, and the nodes after a swept stage can't use its results. So a classical node can also carry its own sweep as its `sweep` parameter, with paths relative to the node:

```json
{"id": "model_sweep", "type": "field_metrics",
 "params": {"case": {"case": "heater_placement", "n": 16, "Ra": 10000, "Pr": 0.71},
            "sweep": {"params": {"case.active_sites": {"subsets": {"of": 12, "sizes": [0, 1, 2]}}},
                      "keep": ["case", "metrics", "converged"]}}}
```

- The node runs once per point, and each output goes on as a **sweep record** (`qstudio.sweep/v1`): the points, their values and that output's value. `qubo_builder` and `placement_rank` read sweep records; the template `mp-heater-placement` uses two.
- `keep` (optional) names the fields of each point's record that go on, so 220 records fit the 1 MB limit between stages. The point cache keeps every field.

**The point cache.** Each point is keyed by the node's type and contract, the point's parameters, the node's inputs and the package and solver versions. A point any earlier sweep computed with the same inputs is reused, in a `sweep` parameter and a run's sweep alike.

**Cost before you start.** For a run's sweep, the cost preview runs **one** new point and multiplies its time by the new points (a simulation is long, so it isn't timed three times). A node's `sweep` parameter has no preview yet.

**Results.** A classical sweep's CSV and Parquet rows are `point, <each parameter>, cached, output, outcome, value`: one row per point and metric (`outcome` is the metric's name). The Results view's chart shows circuit sweeps only.

## Limits
- **One stage per sweep:** a sweep varies one circuit stage, or one classical node. A stage that uses its results (for example a classical decoder after it) can't follow it yet; the run says so.
- **Not loops:** a variational loop sets its own parameters, so it can't be swept.
- **No assertion nodes:** they're checked on single runs, so the swept stage can't contain them.
