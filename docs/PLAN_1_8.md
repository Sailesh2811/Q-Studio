# Phase 1.8: Datasets in workflows · Artifact Store · QML module

On approval, this file becomes `docs/PLAN_1_8.md` and is added to the docs sidebar (Project group). That doc is committed alone. After that, each milestone is built, verified, committed and pushed, and I check CI before moving on. Your processes on :8000 and :3000 are never touched; I verify on my own :8020 and :3020.

## Context and decisions

Two things are missing today. Workflows can't use real data: the VQC only takes an inline `{X, y}` or a toy truth table (`library/hybrid.py:130`). And nothing a run produces is kept as an addressable, lineage-tracked object; there is only the run row, plus `results/{org}/{run}.json` when the result is large.

This phase adds datasets, an automatic artifact store, and a QML module built on both.

### What you decided

| Question | Your answer | What this plan does |
|---|---|---|
| Who owns the third-party QML reference site? | A third party | Full clean-room rules apply. |
| How to capture the site | Headless browser | I opened it as an anonymous visitor in headless Chromium. Everything sits behind a sign-in screen. The only public content is a login form with email, password, "Forgot your password?" and "Create your account". The page loads 4 JS bundles plus a Google Fonts stylesheet. |
| Then what (the site is behind a login) | **Skip parity, use the checklist** | Part B builds against the prompt's own checklist. The site is recorded as unobserved. |
| Passing large data between nodes | **By reference** | New `ref` boundary form; classical contract and IR go from v0.3 to v0.4 (A-M2). |
| Malware scanning | **Built-in checks, plus ClamAV only if configured** | See A-M1 security. |

### Facts from the code this plan builds on

- **Storage**
  - `ObjectStore` in `qstudio_api/objects.py` has `put`/`get`/`delete` with a Local driver and an S3 driver (boto3; MinIO in docker-compose). It has no streaming and no list.
  - SQL is raw `sqlite3`/psycopg in `store.py`. `SCHEMA_VERSION=10`, migrations are append-only, and every table has `org_id`.
- **Tenancy:** `auth.py` provides a `Principal(user, org, role)`, and the org is the tenant.
- **Batteries**
  - `batteries.py` charges storage over `storage_quota_gb` (`plans.yaml`: 1, 10, 100 GB) through `stored_bytes()`.
  - `stored_bytes()` currently counts only run results.
- **Classical values**
  - Values are serialized in `qstudio_exec/boundary.py`, as json, npy (`allow_pickle=False`) or Arrow.
  - There is a **1 MB per-binding** limit (`stages.py:28`).
  - Port kinds are `QReg, Oracle, Unitary, Params, Bitstrings, Counts, Expectation, Values, Any`; there is no table kind. Rejection reasons live in `ports.py` `_REJECT`, which is exported to `port-compat.json`.
- **Runs**
  - `RunService` has `start`, `cancel`, `pause`, `resume` and `execute`.
  - Variational checkpoints are stored in `runs.checkpoint` (SPSA and Adam resume exactly).
  - There is a per-stage cache and a whole-run cache. `StageResult.artifact` already holds compiled QASM3 and Python for each stage.
- **Instances:** `instances/interface.py` builds the input schema from manifest params. There is no file or dataset input yet.
- **CLI:** Typer, `qstudio_cli/main.py`, with sub-apps added via `add_typer`.
- **Missing pieces**
  - No upload endpoint (`python-multipart` is not a dependency).
  - No settings class: config is `QSTUDIO_*` env vars plus `config/*.yaml`.
  - No pandas, no scikit-learn.
  - No kernel nodes, no ZZ map, no evaluation node.
- **Frontend**
  - No router: global pages are `page:` tabs (`use-workspace.openPage`, `studio-shell.tsx`), and sidebar panels are `PanelId`s.
  - The canvas accepts palette drops only.
  - The name `StageArtifact` is already taken in `client.ts`, so the new type is called `StoredArtifact` to avoid a clash.

---

# PART A: Datasets and the Artifact Store

## A-M1: Dataset storage, versions, upload, metadata

### Storage layer (new `qstudio_api/blobs.py`)

The new `BlobStore` interface wraps the existing drivers. They gain streaming and presigning; `put`, `get` and `delete` stay unchanged.

```python
class BlobStore(Protocol):
    def put_stream(self, key: str, chunks: Iterable[bytes], content_type: str) -> int: ...
    def open(self, key: str) -> BinaryIO: ...
    def size(self, key: str) -> int | None: ...
    def delete(self, key: str) -> None: ...
    def presign(self, key: str, ttl_s: int, filename: str) -> str: ...
```

- **Local driver:** `presign` returns `/v1/blobs/{token}`. The token is an HMAC over `(org, key, expiry, filename)` signed with `QSTUDIO_SECRET_KEY`.
- **S3 driver:** a native presigned GET.
- **Key layout:** `blobs/{org}/{sha256}`.
  - Deduplication is **per org**. Deduplicating across orgs would reveal that another tenant holds the same file.
  - Blobs are refcounted through the rows that use them.

### Tables (migration to SCHEMA_VERSION 11)

| Table | Columns |
|---|---|
| `datasets` | id, org_id, name, description, tags, created_by, created_at |
| `dataset_versions` | id, dataset_id, org_id, version (1, 2, …), sha256, bytes, format, metadata JSON, created_at |
| `uploads` | id, org_id, filename, size, sha256_expected, received, parts JSON, expires_at |

- The pair (dataset, sha256) is unique, so re-uploading the same bytes returns the existing version.
- `uploads` tracks resumable upload sessions.

### Upload protocol

Chunks are sent as raw `PUT` bodies, so no new multipart dependency is needed.

1. `POST /v1/uploads {filename, size, sha256}` → `{upload_id, chunk_bytes}`.
2. `PUT /v1/uploads/{id}/parts/{n}` (raw body; any part may be retried).
3. `GET /v1/uploads/{id}` returns the parts already received. This is what makes uploads resumable.
4. `POST /v1/uploads/{id}/complete {dataset_id?|name}`:
   - concatenates the parts;
   - **verifies the sha256** against what the client declared;
   - runs the security checks;
   - deduplicates, then creates the dataset version.

Limits:
- Max file size comes from `max_upload_mb` in a new `plans.yaml` perk, with the env cap `QSTUDIO_UPLOAD_MAX_MB` on top.
- The storage quota is checked before the upload starts and again on complete.

### Formats (`qstudio_api/datasets/readers.py`, one reader each)

| Format | Reader |
|---|---|
| CSV/TSV, JSON/JSONL, Parquet, Arrow/Feather | pyarrow (already pinned) |
| `.npy`/`.npz` | numpy with `allow_pickle=False` |
| HDF5 | `h5py` (new pin): datasets only; external links and filter plugins refused |
| PNG/JPEG, and a `.zip` "image folder" | `Pillow` (new pin): label = subfolder name, images loaded as arrays |

- **Refused:** pickle, `.pt`/`.joblib`, `.npy` holding object arrays, and anything whose magic bytes don't match its declared type or whose type is unknown.

### Real metadata (computed with `pyarrow.compute` on the whole file)

- Rows, columns, dtypes, missing values per column.
- Statistics: min/max/mean/std/quantiles for numeric columns, top values for text columns, histograms.
- Class balance once a label column is chosen.
- A paginated preview at `GET /v1/datasets/{id}/versions/{v}/rows?offset&limit`.

### Security (built in)

- Uploaded files are **never executed or imported**.
- Magic bytes must match the extension.
- Zip archives:
  - limits on file count, total uncompressed size and compression ratio, and nesting depth of 0;
  - absolute paths, `..`, symlinks and encrypted entries refused.
- Pillow's `MAX_IMAGE_PIXELS` bomb guard.
- A limit on HDF5 dataset size.
- **ClamAV:** the upload is scanned only when `QSTUDIO_CLAMD` is set. Each version records `scan: "clamav" | "builtin-only"`, and the UI says which one ran.

### Dataset page and panel (frontend)

- A **Datasets** sidebar panel (new `PanelId`) and a `page:dataset:<id>` tab.
- The tab shows: description, tags, version history, the workflows that use the dataset (by scanning saved workflow docs for its id), download through a signed URL, schema, statistics, preview, and class balance.
- Drag and drop:
  - Dropping an OS file onto the canvas uploads it (a new branch in `onDrop` for `Files`) and places a Dataset node pinned to the new version.
  - Dropping a dataset from the panel places a node pinned to that dataset's latest version.
- Upload progress is real, measured in bytes.

## A-M2: Dataset and Preprocessing nodes, splits, IR (v0.3 → v0.4)

### IR and contract changes (you approved passing by reference)

- **New port kinds**
  - `Table`: a dataset split bundle.
  - `Model`: a trained model.
  - Compatibility: `Table → Table|Any` and `Model → Model|Any`.
  - Both are **rejected into `QReg`/`Unitary`/`Oracle`**, with reasons in `_REJECT` (for example "Table is classical data; it cannot feed live qubits. Use an encoder (feature map) node.").
  - These edges carry classical dataflow only. A `coherent_boundary` diagnostic still applies, as before.
- **Boundary format `ref`:** `{blob: sha256, rows, columns, split}`.
  - The bytes stay in the blob store, and workers stream them.
  - The 1 MB limit applies to the reference, not the data.
  - Updates: `boundary.py`, `stages.py` and `docs/CLASSICAL_CONTRACT.md` (v0.4, recording this as the "offload to object storage" step the contract already announces).
- `schemas/` gets v0.4, with an upgrader from v0.3 so old graphs still load.

### Dataset node (`dataset.json`, `node_type: classical`, output only)

- **Params:**
  - `dataset_id`, `version` (an integer, or the string `"latest"` set explicitly);
  - `features[]`, `label`;
  - `split: {train, val, test, stratify, seed}`, `shuffle_seed`, `subsample`;
  - `schema` (a snapshot of column names, dtypes and the version's sha256, written when you pin the version).
- **"latest":** resolved to a concrete version and sha256 at build time. The resolved value goes into the IR, so the IR hash changes when a new version appears. That is honest: the data changed.
- **Outputs:**
  - `train`, `val` and `test` (Table);
  - `info` (a record: shapes, class counts per split).
- **Splits:** deterministic seeded permutation, stratified with a per-class split.
  - The split indices are a function of `(sha256, split params)` only, so the same graph gives the same split and the same IR hash.
  - The sha256 is in the params, so it is in the node's cache key.

### Preprocessing nodes (classical, composable, `Table → Table`)

| Node | What it does |
|---|---|
| `standardize` | zero mean, unit variance |
| `minmax_angle` | scale to `[lo, hi]` (default `[0, π]`) |
| `one_hot` | one-hot encode categorical columns |
| `pca` | numpy SVD, down to n features |
| `select_features` | keep the named columns |
| `impute` | fill missing values: drop, mean, median or constant |
| `balance` | seeded random over- or under-sampling of the **train split only** |

- Every node is **fit on the train split and applied to val and test**, so nothing leaks. The docs state this.
- Each emits `stats_before` and `stats_after` records.

### Fit check (build-time diagnostic `feature_width_mismatch`)

- The schema snapshot plus the preprocessing chain give the feature count at build time.
- That count is compared with the downstream encoder or model `n`.
- The message is exact, for example "Dataset gives 30 features; ZZ Feature Map (n=4) accepts 4."
- The `fix` options are: insert PCA → 4, insert Select features, or set the encoder's n to 30 (shown only when it is within the qubit limit).
- Nothing is ever truncated silently.

### Notebook

- `detect()` gains a `table` view: schema, statistics, a paginated preview and class balance.
- Dataset and preprocessing cells show it as their output.
- Downstream cells read the data through graph edges only, as in Phase 1.7.

## A-M3: Artifact store, lineage, auto-save, retention, UI

### Tables

| Table | Columns |
|---|---|
| `artifacts` | id, org_id, kind, name, tags, sha256, bytes, format, preview JSON, `complete` bool, `cached_from` (artifact id), created_at |
| `lineage` | one row per artifact: node path, run_id, workflow_id, graph version (the saved document's revision), ir_hash, dataset versions, SDK and runtime versions, seed, backend, conditions |
| `artifact_refs` | dependency edges between artifacts, between artifacts and deployments, and between artifacts and datasets, for "what depends on this" |

Rows are immutable, and blobs are content-addressed (deduplicated per org).

### Auto-save (new `qstudio_api/artifacts/recorder.py`)

`RunService.execute` calls the recorder at the end of every run: succeeded, failed and cancelled.

**What gets recorded**

| Category | Artifacts |
|---|---|
| Results | counts and probabilities; expectations |
| State | the statevector, up to `QSTUDIO_ARTIFACT_MAX_AMPLITUDES` (default 2^16); otherwise a note explaining why it was skipped |
| Sweeps | tables as Parquet and CSV (the existing sweep export code) |
| Training | parameters, `Model`, optimizer state and checkpoints |
| Code | transpiled QASM3, Qiskit and PennyLane (`StageArtifact` plus `export.py`); compiled IR |
| Report | settings, backend, MENOS plan explanation, battery cost (the run's drain rows) |

**Plots**
- Plots are saved as **SVG plus their data JSON**, drawn server-side by a small pure-Python SVG writer (no matplotlib).
- They cover histograms, loss curves, heatmaps, and the Phase B plots.

**Save to Artifacts node**
- A sink node that names, tags and picks the format for whatever is wired into it.

**Run outcomes**
- **Failed or cancelled runs:** their artifacts are marked `complete=false`, and the latest checkpoint becomes an artifact. **Resume from artifact** starts a new run whose loop starts from that checkpoint, using the existing resume path.
- **Cache hits:** no new blobs; the rows point at the earlier artifacts (`cached_from`), and the UI says "from cache".

**Secrets**
- The report never includes the environment or variables.
- Before saving, any string that matches a stored secret value is redacted. A test enforces this.

### Re-run exactly

`POST /v1/artifacts/{id}/rerun` re-runs the recorded graph version with the same seed, backend, conditions and dataset versions, with the cache bypassed. The UI then shows whether the new artifact's sha256 matches the original.

### Retention and quota

**Policy per workspace**
- Keep all, keep the last N versions per (workflow, node, kind), or expire after N days. There is an optional override per workflow.
- ("Project" means the org/workspace here. The backend has no other project entity.)

**Enforcement**
- On every write, and by an hourly sweeper in the API process.
- Never deleted: artifacts with dependents (deployments, other artifacts) and artifacts in a deployment's lineage. They are reported as kept, with the reason.

**Explicit delete**
- `DELETE` first returns the list of dependents with a 409 status; deletion then needs `?confirm=1`.

**Storage metering**
- `stored_bytes()` adds the deduplicated bytes of datasets and artifacts, so storage over the quota is charged by the existing `_open_period` metering.
- A hard plan limit refuses new uploads, with a clear message. Run artifacts over the limit are not saved, the run says so, and the run itself still succeeds.

### UI

- **Artifacts:** a per-workflow panel (a new `VIEWS` entry, "Artifacts") and a global `page:artifacts` tab.
  - Search, and filters by kind, tag, run and date.
  - Previews: tables, SVG plots, circuits (reusing `CircuitView`) and text.
  - **Compare two:** a result diff, with count deltas, parameter deltas and a text diff.
  - Download, share link (a signed URL with a TTL), and delete with the dependents check.
- The Run panel and each notebook cell link to the artifacts they produced.
- Empty states: "No artifacts yet: run this workflow".
- Q-Orbs use existing states only, and only while real work happens:
  - `building` while an upload is processed or artifacts are saved;
  - `cached` when an upload is deduplicated.

## A-M4: API, CLI, notebook and instances

**API**
- Datasets: `POST/GET /v1/datasets`, `GET /v1/datasets/{id}`, `GET /v1/datasets/{id}/versions`, `…/rows`, `…/download`.
- Artifacts: `GET /v1/artifacts` (with filters), `GET /v1/artifacts/{id}`, `…/download`, `…/lineage`, `…/rerun`, `DELETE`.
- Retention: `GET/PUT /v1/retention`.
- All routes are org-scoped through `Principal`, and `docs/reference/api.md` is regenerated.

**CLI** (a Typer sub-app in each of `qstudio_cli/datasets.py` and `artifacts.py`)
- `qstudio dataset upload|list|pull`. Upload is chunked and resumes after an interruption.
- `qstudio artifacts list|get|lineage`.

**Instances**
- The input schema gains, for each Dataset node, `{"dataset": "ds_…@3"}` **or** an inline `{"rows": [...]}`, capped at 256 KB.
- `GET /v1/schema` documents both forms.
- Job results include `artifact_ids`.

**Sweeps**
- A Dataset node's `version` and `split.seed` become sweepable discrete axes.

## Part A tests

- **Per format:** readers, metadata, statistics and preview for CSV, TSV, Parquet, JSONL, NPY/NPZ, HDF5, Feather, and an image zip.
- **Rejections:** pickle, object `.npy`, a type mismatch, and zip bombs (ratio, count, `..` path, symlink).
- **Uploads:** chunk resume, and a wrong sha256 rejected.
- **Deduplication:** the same bytes give the same version; changed bytes give v2.
- **Splits:** the same graph twice gives identical splits and an identical `ir_hash`; stratified class ratios hold; nothing leaks from preprocessing.
- **Fit check:** a feature/qubit mismatch produces the diagnostic with its fixes.
- **Auto-save:** a run saves counts, parameters, plots, code and a report, each with full lineage; re-run exactly reproduces the sha256.
- **Cancel and resume:** a cancelled loop keeps its checkpoint artifact and resumes from it.
- **Cache:** a cached run references the existing artifacts.
- **Tenant isolation:** org B gets 404 on org A's datasets, artifacts, blobs and signed URLs, including an expired or tampered token.
- **Retention:** keep-last-N and expiry delete exactly the expected rows, and keep rows that have dependents.
- **Quota:** refusal at the limit, and battery storage charge over quota.
- **Secret redaction.**
- **Frontend:** vitest for the table view and the upload client; Playwright for drop-to-upload and the artifacts panel.

---

# PART B: QML module (built against the checklist; the reference site is unobserved)

## B-M1: Capture record, feature matrix, gap analysis (docs only)

**`docs/qml_reference/FEATURE_MATRIX.md`**
- **What was observed:** only the public sign-in page (date, method: headless Chromium as an anonymous visitor). It is described in our own words.
- **No screenshot is committed.** Criterion 9 forbids images from the site in the repo, so the capture stays outside the repo.
- Every checklist item is marked **unclear: not observable (behind login)**, with no guesses.
- The matrix is therefore our own checklist, with a gap analysis against our platform:

| Checklist item | Ours today | Plan |
|---|---|---|
| Dataset selection and upload | missing | Part A |
| Angle encoding | partial (builder `angle_encoding`, not a node) | `angle_encoder` node |
| Amplitude / basis encoding | partial (`data_loader`, `state_prep`) | `amplitude_encoder` (not unitary in general, so marked that way), `basis_encoder` |
| ZZ feature map | missing | `zz_feature_map` |
| Variational ansätze | partial (`real_amplitudes` builder) | `real_amplitudes`, `efficient_su2`, `strongly_entangling` nodes |
| VQC classifier | partial (binary, inline toy data, training accuracy only) | VQC v2: `Table` input, multi-class one-vs-rest, mini-batches |
| QNN regression | missing | `qnn_regressor` |
| Quantum kernel / QSVM | missing | `quantum_kernel` (fidelity kernel matrix), `qsvm` (scikit-learn `SVC(kernel="precomputed")`) |
| Hybrid models | partial (hybrid engine) | `hybrid_head`: quantum expectation features feeding a classical linear or logistic head, trained jointly |
| Training controls | partial (optimizer, max iterations) | add learning rate, epochs, batch size, seed |
| Loss and metric displays | partial (loss curve) | per-iteration loss and metric curves |
| Evaluation (accuracy, confusion matrix, ROC, learning curves) | missing | `evaluate` node |
| Classical baselines | missing | `classical_baseline` node |
| Hardware vs simulator, noise | have | reuse |
| Model save and export | partial (weights output, circuit export) | `Model` artifacts, export, deploy |
| Circuit diagrams, Bloch spheres | have | reuse |
| Decision boundary, kernel matrix, confusion matrix plots | missing | B-M4 |
| Tutorials and templates | partial (4 templates on toy data) | B-M4 |

**Points that clash with our design rules (flagged for you):**
- **Template data.** Templates need real data that is always available in CI. I propose seeding them from datasets that ship *inside scikit-learn* (Iris, Breast Cancer Wisconsin, Wine), imported once as ordinary dataset versions labelled with their source and license. They are real data, not demo or synthetic data.
- **Decision-boundary plots cost a run each:** a 25×25 grid is 625 model evaluations. They show a battery estimate marked `~` and are opt-in, never automatic.

## B-M2: QML nodes and evaluation

**Encoders and ansätze**
- Subroutine nodes (`unitary: true`, symbols `x`/`theta`), checked by the existing Verify step: the unitary check plus a spec test per node.
- They plug into the existing VQC `feature_map`/`ansatz` slots.

**Models (hybrid engine, through the Variational Loop executor and MENOS)**
- VQC v2 (backward compatible: with no `data` input it keeps the inline dataset), `qnn_regressor`, `quantum_kernel`, `qsvm` and `hybrid_head`.
- They take `train`/`val` Tables and output a `Model` plus `loss` and `metrics`.

**`evaluate` node**
- Input: a `Model` and the `test` Table. Real predictions are computed on the held-out split.
- Classification: accuracy, precision, recall, F1 (per class and macro), confusion matrix, ROC and AUC (from scores).
- Regression: MSE, MAE, R².

**`classical_baseline` node**
- Logistic regression, SVM (RBF) or a small MLP, using scikit-learn (new exact pin).
- It runs on the **same Tables**, so the split is identical.
- Feeds an `evaluate` comparison view that shows the winner honestly, including when the classical model wins.

## B-M3: Training UX, model artifacts, export, deploy

**Training**
- Live loss and metric curves per real iteration (the `iteration` events gain a `metrics` field).
- Pause, resume, cancel and checkpoint (existing), plus checkpoint artifacts.
- A **battery cost preview** before training: `~` iterations × samples × per-evaluation cost, from `/graphs/preview`.
- The Q-Orbs `optimizing` state is tied to real iterations (already the case).

**Model artifacts**
- Contents: parameters, encoder and ansatz fragments, readout, the preprocessing fit (means, PCA components, …), class labels and input schema.
- **Load model** node: an artifact reference that outputs a `Model`.
- **Predict** node.

**Export:** parameters plus the bound circuit as Qiskit, PennyLane or QASM 3, through `export.py`.

**Deploy as an API**
- A one-click "Deploy predictor" builds a Load model → Predict graph and deploys it with the existing instance flow.
- The instance's `/v1/schema` input is the model's feature schema; the output is labels and scores.

## B-M4: Templates, visualizations, parity report

**Templates** (each a `*.qstudio.json` run end to end in CI on MENOS by `tests/acceptance/test_templates.py`)
- VQC on Iris (2 classes, PCA → 4).
- Quantum-kernel SVM on Breast Cancer (PCA → 4).
- QNN regression on a scikit-learn regression set.
- Hybrid head on Wine.
- Each template includes a classical baseline on the same split. A template that doesn't run doesn't ship.

**Visualizations** (built from real results, saved as SVG plus data artifacts, and shown in the notebook and the Artifacts panel)
- Circuit diagram, 2-D decision boundary (opt-in), loss curve, kernel-matrix heatmap, confusion matrix, ROC curve.

**`docs/qml_reference/PARITY_REPORT.md`**
- Every checklist row, with status *implemented / implemented differently (why) / excluded (why)*, linked to its test or template.
- A header states that the reference site was not observed beyond its login page, so this is checklist parity and not site parity.

**Provenance**
- `docs/qml_reference/PROVENANCE.md`: clean-room statement, plus licenses of the scikit-learn bundled datasets.
- A review checklist item in `CONTRIBUTING.md`/the PR template: "No code, text, images, styling or branding from third-party reference sites".

## M5: Tests and security checks

- The full pytest (fast and slow), vitest, Playwright (Chromium, Firefox and WebKit in CI), and the docs build.
- `gen_docs --check` and `export_schemas --check`.
- Security tests from Part A (isolation, signed URLs, zip bombs, pickle, secret redaction).
- A grep test: no hard-coded placeholder metrics in the new UI components.
- Acceptance tests mapped to criteria 1–10.

## New dependencies (exact pins, each released at least 2 weeks before install)

- `h5py`, `Pillow` (API readers).
- `scikit-learn` (nodes: baselines, the SVC for QSVM, and the bundled datasets for templates).
- No new frontend dependencies are planned.

## Files (representative)

| Area | Files |
|---|---|
| New backend | `qstudio_api/blobs.py`, `qstudio_api/datasets/{readers,metadata,security,routes}.py`, `qstudio_api/artifacts/{recorder,lineage,retention,svg,routes}.py`, `qstudio_cli/{datasets,artifacts}.py`, `qstudio_nodes/library/{data,preprocess,qml,evaluate}.py` plus their manifests |
| Changed backend | `store.py` (migration 11), `objects.py` (streaming, presign), `ports.py`, `boundary.py`, `stages.py`, `runs.py` (recorder hook), `batteries.py` (`stored_bytes`), `instances/interface.py`, `hybrid.py` (VQC v2), `config/plans.yaml` (`max_upload_mb`) |
| New frontend | `components/datasets/*`, `components/artifacts/*`, `lib/api` additions, `viz/table-view.tsx`, `viz/{confusion,roc,heatmap,boundary}.tsx` |
| Changed frontend | `studio-flow-canvas.tsx` (file drop), `studio-shell.tsx`, `studio-sidebar.tsx`, `workflow-editor.tsx` (Artifacts view), `output-views.tsx` (`table` view), `qstudio-catalog.ts` (icons and categories for new nodes) |
| Docs | `PLAN_1_8.md`, `CLASSICAL_CONTRACT.md` v0.4, guide pages "Datasets", "Artifacts", "QML", and `qml_reference/{FEATURE_MATRIX,PARITY_REPORT,PROVENANCE}.md` |

## Verification (every milestone)

- `uv run pytest` (fast plus slow), `npm test`, `npx tsc -b`, `biome check`, Playwright, `npm run docs:build`, and `export_schemas --check`.
- A real-browser pass on :8020/:3020:
  - upload CSV, Parquet, NPY and an image zip; check the statistics against an independent pyarrow/numpy computation;
  - build Dataset → PCA → VQC → Evaluate plus a baseline; run, cancel, resume;
  - inspect artifacts and lineage; re-run exactly; deploy the predictor and call it.
- Commit, push, CI green before the next milestone.

## Not in this phase

- Observing the reference site behind its login.
- Payments.
- Cross-org deduplication.
- A light theme.
- Any change outside Parts A and B without asking first.
