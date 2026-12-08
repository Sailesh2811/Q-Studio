# Artifacts

> **Status: Shipped.** Limit: **Deploy as predictor** is not in this release on hosted Studio (it needs instances, which are closed there).

Every run saves what it produced, automatically, as **artifacts**. Nothing needs to be switched on. A run that fails or is cancelled keeps what it finished, marked *incomplete*.

Open them from:
- a workflow's **Artifacts** tab;
- the **Artifacts** page (the archive icon in the left rail), for the whole workspace;
- the "N artifacts saved · open" link when a run ends;
- "Saved as artifacts · open" under a notebook cell's output.

## What is saved

| kind | what |
|---|---|
| Counts, Probabilities | every measured output, with its probabilities |
| Plot, Plot data | a histogram of each count, a curve of each loss history, and the curve or heatmap of a sweep. Each plot is an SVG with its data saved beside it |
| Expectation, Parameters, Model | objective values, trained parameters, trained models |
| Table | a dataset Table's descriptor: dataset version, split and steps (not its rows) |
| Sweep table | a sweep's points as Parquet and CSV |
| Code | each stage's OpenQASM 3 and the code the SDK ran (transpiled), plus the whole workflow as standalone Qiskit and PennyLane scripts |
| IR | the compiled IR |
| Report | settings, backends, timings, each stage's MENOS plan, the battery cost, notes |
| Checkpoint | a variational loop's state when its run stopped early |
| Saved | what a **Save to Artifacts** node named |
| Fields, Frames | a simulation's stored final fields and frames ([below](#simulation-frames-and-fields)) |

**Statevectors** are not saved: the backends return samples or exact probabilities, not amplitudes. The report says so. The notebook's State view computes the exact statevector of a circuit when you ask.

<span id="save-to-artifacts"></span>**Save to Artifacts** (palette → Output) saves whatever is wired into it, under a name and tags you choose:
- as JSON;
- as CSV or Parquet, for counts, records or columns.

## Where it came from

Each artifact records its **lineage**:
- the node and port that produced it, the stage and the backend;
- the run, and the workflow;
- the graph version (the graph's content hash) and the IR hash;
- the dataset versions the run read, with their checksums;
- the SDK and runtime versions;
- the conditions and the seed each stage ran with (a backend's default seed when you set none).

**Re-run exactly** runs the recorded IR again with the same backends, conditions and seeds, without the cache. When the new run ends, it shows whether the artifact came back with **identical bytes**. If a library version changed since, the lineage shows which one.

## Properties

- **Immutable and deduplicated.** Rows never change. The same bytes are stored once per workspace, however many artifacts name them.
- **Cached runs.** A run served from the cache gets artifacts that point at the original run's artifacts, marked *from cache*. No bytes are stored again.
- **Incomplete runs and resume.** A cancelled or failed run keeps the artifacts of the stages it finished, marked *incomplete*. A loop that stopped early keeps a **checkpoint** artifact; **Resume from checkpoint** starts a new run that continues from that iteration.
- **Compare.** Tick two artifacts and press **Compare**:
  - counts and probabilities: outcome by outcome, with the total variation distance;
  - parameters: element by element;
  - code and text: as a line diff.
- **Download and share.** Downloads and share links are signed URLs. A download link lasts 15 minutes, a share link 24 hours.
- **Delete.** If something depends on the artifact (a deployment, a cached copy), you see what first. Its bytes are removed once nothing else uses them.
- **No secrets.** No stored secret value is ever written into an artifact: any that appears is replaced with `[redacted secret]`, and the artifact is tagged *redacted*.

## Retention

Each workspace has a policy, and a workflow may override it (**Retention…** in the Artifacts view):
- **Keep everything**, the default.
- **Keep the last N versions** of each output (one version per run).
- **Delete after N days.**

The policy runs after every run and once an hour. Artifacts that something depends on are always kept, and the result says why. Nothing is deleted except by the policy or by you.

## Storage

Artifacts count towards your plan's storage, with each distinct blob counted once. Above the plan's quota, storage is charged in Batteries each month. At the plan's hard limit, a run still succeeds, but its artifacts are not saved, and the run log says how much space they needed.

## From the terminal

<!-- doctest: skip reason="the run and artifact ids are placeholders for your own" -->
```bash
qstudio artifacts list --run <run id>           # or --workflow, --kind counts, --tag paper
qstudio artifacts get art_… --out counts.json   # checked against its SHA-256
qstudio artifacts lineage art_…
```

## API

| | |
|---|---|
| `GET /v1/artifacts` | filters: `run_id`, `workflow_id`, `kind`, `tag`, `q`, `since`, `until`, `node` |
| `GET /v1/artifacts/{id}` | the artifact, its lineage and dependents |
| `GET /v1/artifacts/{id}/content` | the bytes, for previews (up to 2 MB) |
| `GET /v1/artifacts/{id}/download?ttl=` | a signed URL |
| `GET /v1/artifacts/{id}/lineage` | |
| `POST /v1/artifacts/{id}/rerun` | then `GET …/reproduced?run_id=` |
| `POST /v1/artifacts/{id}/resume` | a checkpoint artifact |
| `GET /v1/artifacts/{a}/compare/{b}` | |
| `DELETE /v1/artifacts/{id}?confirm=true` | 409 with the dependents unless confirmed |
| `GET`, `PUT /v1/retention`, `POST /v1/retention/enforce` | |

Every route is limited to your workspace.

## Simulation frames and fields

A simulation node (`lbm_flow`, `lbm_thermal_flow`, `lbm_species`) stores its frames and final fields with the run's
artifacts, as Arrow IPC files with zstd compression:

| Artifact | Kind | What it holds |
|---|---|---|
| `….field_ref field reference` | Fields | the reference the node passed on (checksums of the files below, grid, fields, units) |
| `….field_ref frames manifest` | Frames | `frames.json`: the grid, each field's unit and display scale/offset, every frame's step and physical time, Δt, the solver version and the scenario hash |
| `….field_ref display frames (uint8)` | Frames | every frame, 8 bits per value on one fixed range per field |
| `….field_ref raw frames (float32)` | Frames | every 10th frame and the last, as stored floats |
| `….field_ref final fields (float64)` | Fields | the final state and the solid-cell mask |

The scenario's `frames` parameter sets how many frames are kept (default 100, at most 1000; 0 keeps only the final
fields). They are spread evenly over the run: the interval starts at `frame_every` steps and doubles whenever the
budget is full. While the run goes on, its log shows small `frame` notices; the frames can be fetched once it has
finished:

| | |
|---|---|
| `GET /v1/runs/{id}/frames` | the run's frame sets and their manifests |
| `GET /v1/runs/{id}/frames/{i}?field=&format=` | one frame: `u8` (display values, with scale and offset in the `X-QStudio-Frame` header), `f32` (stored floats, raw frames only) or `json` |
| `GET /v1/runs/{id}/frames/range?start=&stop=&field=` | consecutive display frames, back to back |
| `GET /v1/runs/{id}/frames/export?format=` | `png` or `gif` (a simple gray or blue-white-red colour map), `npz`, `csv` or `vti` (VTK ImageData); `webm` is not built (501) |
| `GET /v1/runs/{id}/frames/solid` | the solid mask (blocks), one byte per cell, 1 = solid |

Each route takes `node` when a run has several simulation nodes, and `project_id` to require the run to belong to that
project. Another workspace's run answers 404. Responses over 16 MB (`multiphysics.frames.max_response_bytes` in
`config/platform.yaml`) answer 413: ask for fewer frames, one field or a smaller scale.

**The Simulation window** plays the frames: open it with **Open simulation** on a frames or fields artifact, under a
run's Results, from a solver node's right-click menu on the canvas, or from the node's output in the notebook. It
draws the grid as isometric blocks (solid cells raised) and the field in two colours, ink density standing for the
value; the legend gives each density step's value range with units, and says whether the range is the run's fixed
range or this frame's own (Auto range). Point at a cell for its value, or place the probe (click, or type its column
and row): on a frame stored as floats the probe shows the exact value, otherwise the 8-bit value and its error bound.
**Precision** shows the same values as a smooth greyscale; **Tracers** moves dots with the stored velocity;
**Compare** splits the view between two fields with a divider you can drag or move with the arrow keys; **Night**
swaps the two colours (at most twice a second). The canvas region takes the keyboard: Space plays or pauses, the
arrows step frames, Home and End jump, S goes to the steady state, N, P, T and R toggle Night, Precision, Tracers and
rotate, plus and minus zoom, Shift with the arrows pans and 0 resets the view; each change is announced to screen
readers. With reduced motion set in the system, the window opens paused on the steady (or last) frame and tracers stay
still. It uses WebGL2 when the browser has it and otherwise the CPU renderer, which draws the same pixels, and says
which. Its exports are the ones above plus **PNG · this view** (the two-colour picture, made in the browser).

A **3D run** opens on one slice (pick the plane and move it with the slider or the bracket keys). **3D view** shows
the whole box cut at that slice, which you explore like a 3D model: drag to turn it (any angle around, and from above
or below), Shift-drag or right-drag to pan, and the mouse wheel zooms; from the keyboard, comma and period turn it,
Page Up and Page Down tilt it, R turns it 45° and 0 resets the view. The **expand** button beside Close fills the
screen with the window and grows the picture with it; press it again to restore the size.

A run that **diverges** (NaN or Inf) stops and fails, but the frames written before the stop are kept: the window says
"Run diverged at step n", and the final fields are the last frame kept.

**Re-run exactly** on any of these artifacts recomputes the run with the cache bypassed; the solver is deterministic,
so `…/reproduced` reports identical bytes. The lineage of each records the solver version and the scenario hash.
