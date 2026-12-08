# Phase 1.9: UI overhaul: Code view · Dataset Marketplace · Run bar with automated checks · Artifacts UI · Welcome screen · Fireball mascot · Production readiness

Approved on 2026-10-26.
- In the same docs-only commit as this plan I write the mascot's first outputs: `docs/mascot/ART_DIRECTION.md`, `docs/mascot/PLAN.md` and `docs/mascot/PROVENANCE.md`. They are kept out of the docs site, like `qml_reference`.
- I then **stop for your approval of the look and the name**. M0–M6 can proceed meanwhile, since they don't depend on the mascot. No mascot code is written until you approve.

After that, each milestone is built, verified, committed and pushed, and I check CI before moving on.

- Your processes on :8000 and :3000 are never touched. I verify on my own :8020 and :3020.
- `docs/ui_reference/*.png` stays untracked and outside the docs site unless you tell me to commit it. One of them is a screenshot of a Google product.

## Context

Phase 1.9 is UI and interaction work on top of what already exists. These facts from the code shape the design:

| Fact | Consequence |
|---|---|
| Projects and workflows live only in **browser localStorage** (`use-workspace.ts`, `workflow-file.ts`). The backend has no project entity. | You chose to move them to the backend (M0). |
| The "example" rows are the 19 bundled template JSONs. `restore()`/`withNewExamples()` offer them to every project. There is **no database seeding**, and "Test" was a name you typed. | §7 is a client-side cleanup plus a Templates gallery, not a database purge. |
| **No light theme**: `class="dark"` and `color-scheme: dark`, and the shell has a hard-coded dark gradient. | §0 requires both themes, so a light token set is added (M0). |
| No virtualization library, and no popover, context-menu or tabs primitive. | One new pinned dependency (`@tanstack/react-virtual`). Radix popover and context-menu are added at the version of the Radix packages already present. |
| **The existing logos are fork leftovers.** `qaulium_logo_white.svg` renders "Langflow". `QauliumLogo.svg` and `public/favicon.svg` look like the Langflow mark. | You chose the **product name in type** for now (see M6). |
| Run, Debug, Compilers and Verify sit in separate tabs or menus. The top-bar ▶ only switches to the Run tab. | This phase adds one run bar and one checked pipeline (M3). |
| A command palette exists (Ctrl/⌘+K), and undo/redo is shared by Flow and Code (`lib/history.ts`). Text cells are **not** in undo. | Extend both (M1). |
| Already exists: compiler comparison (`compare.py`, Qiskit and pytket, estimated fidelity from backend error rates), approximate compression (`compilers/approximate.py`), the transpile check, assertions, Verify with a `verifications` cache, cost confirmation (`confirm_drain`), and the encrypted vault (`vault.py`). | Reused. **No third-party synthesis platform is integrated** (dropped, user decision 2026-11-04), and none is present. |
| **Bug found:** `GET /runs` adds `drained_micro` only when the plan has a history cutoff (`main.py:577-581`). | Fixed in M3 because History needs it. |

## Decisions already made (by you)

| Question | Answer |
|---|---|
| Projects and workflows storage | **Move to backend**: an org-scoped store with soft delete, folders and favorites. localStorage projects are imported once. |
| Logo | **Product name in type**, centred, until you add a real logo file. The leftover SVGs and favicon are flagged in the summary below and not deleted. |

## Assumptions to confirm (your four, answered)

1. **Logo.** The repo has no real company logo. The welcome screen uses the text wordmark from `qaulium-logo.tsx` until you drop a file into `frontend/src/assets/brand/`. It is then swapped in with light and dark variants.
2. **Welcome screen content.** One **Create new project** button under the wordmark, plus real recent projects only when some exist.
3. **Mascot.** It is now governed by your separate mascot prompt, which supersedes and extends §6 (see M7). Name and look are yours to approve from `ART_DIRECTION.md` before the full build.
4. **Rail icons.** They are mapped as in §1 of the prompt; the interpretation is in M1/M2 below.

## Interpretation of the screenshot's ambiguous items

| Screenshot | Ours |
|---|---|
| Cropped "Copy to …" button | **Save a copy ▾**: Duplicate workflow, plus export as `.qgraph.yaml`, Qiskit `.py`, PennyLane `.py`, OpenQASM 3 or `.ipynb`. |
| Rail, 1: list icon | Contents |
| Rail, 2: document with magnifier | Find and replace |
| Rail, 3: `<>` | Snippets |
| Rail, 4: eye | Variables (real values from the last run) |
| Rail, 5: key | Secrets |
| Rail, 6: folder | Files |
| Rail, 7: table | Data viewer |
| `[ ]` beside the run circle | Execution count: `[ ]` until run, a Q-Orb while running, `[n]` when done. This already exists; the M1 tests check it. |
| `…` and chevron in the output gutter | Output menu and collapse |
| Green bars with "name: 100%" | Real progress rows (M1) |

All icons come from lucide, which is already a dependency. The palette and styling are our own tokens; nothing is taken from the screenshot's colours.

---

## M0: Foundations (needed by M1–M8)

### Light theme
- Add a `[data-theme="light"]` token set to `styles/index.css`, covering every existing HSL token, the notebook tokens, `--orb-ink`/`--orb-accent` and `--port-*`.
- A theme setting (System / Light / Dark) goes in the top-bar menu, stored per user.
- Remove the shell's hard-coded gradient.
- Every new screen is tested in both themes. Existing screens get the tokens for free; hard-coded colours found by a grep test are moved to tokens.

### Project and workflow store (backend, migration 13)
New tables:

| Table | Columns |
|---|---|
| `projects` | id, org_id, name, created_by, created, updated, deleted_at |
| `project_workflows` | id, project_id, org_id, name, folder, favorite, doc JSON, revision, template_provenance JSON, created, updated, deleted_at, last_run_id |
| `project_folders` | id, project_id, name, position |
| `user_settings` | user_id, key, value JSON: theme, panel width, cost threshold, recent commands, saved artifact filters |

API:
- `GET/POST /v1/projects`, `PATCH/DELETE /v1/projects/{id}`.
- `GET/POST /v1/projects/{id}/workflows`, `GET/PUT/PATCH/DELETE …/workflows/{wid}`, `POST …/{wid}/restore`, `DELETE …/{wid}?permanent=1&confirm=1`, `GET …/trash`.
- `GET/PUT /v1/me/settings/{key}`.

Rules:
- Every route is org-scoped through `Principal`.
- Saves are optimistic (`base_revision`, 409 on conflict), using the pattern of the existing `workflows.py`.
- Soft-deleted rows are purged after 30 days by the existing hourly sweeper in the API process.
- The **existing** `workflows` table (`qstudio sync` documents) stays as it is.

Frontend changes:
- `use-workspace` reads and writes through the API, keeping localStorage as an offline cache with the same 500 ms autosave.
- **One-time import:** on first load, localStorage projects are uploaded. Unedited template copies are not uploaded (they were never stored anyway). Edited ones go into the M8 triage dialog, which is never automatic.

### Environment
- `QSTUDIO_ENV` = `development` (default) | `staging` | `production`, and `VITE_QSTUDIO_ENV` at build.
- In non-production only, a small environment chip appears in the status bar.

### Dependency
- `@tanstack/react-virtual`, pinned exactly to a release at least 2 weeks old.

---

## M1: Code view: toolbar, command palette, run menu, output menu, progress

### Toolbar
The notebook header becomes a toolbar. The right side keeps the existing status bar (backend picker, connection, batteries).

| Control | Behaviour |
|---|---|
| **Commands** | Opens the palette. |
| **+ Code ▾** | Python node code: opens the node picker with the SDK editor. Circuit block (QASM 3): adds a `circuit_block` node with the QASM editor. From library: opens the library tab of the picker. |
| **+ Text** | Adds a Markdown cell. |
| **Run all ▾** | Run all, Run selected, Run before selected, Run selected and after, Run all ignoring cache, Interrupt. Wires up the existing `"above"` and `"below"` modes, which have no callers today, plus a `no_cache` flag. Every item goes through the M3 pipeline. |
| **Save a copy ▾** | Duplicate (a new project workflow, provenance "Copy of X"), or export. `.qgraph.yaml` goes through a new `POST /graphs/export` format, `qgraph`, reusing the SDK's `qgraph.dumps`. The other formats use the existing `export.py`. |

### Command palette
- The existing `command-palette.tsx` gains Ctrl/⌘+Shift+P (Ctrl/⌘+K stays).
- It becomes a central **command registry** (`lib/commands.ts`): id, title, group, shortcut, `when` and `run`. Every toolbar, menu and rail action registers there, so the palette lists everything with its shortcut.
- Recent commands come first, stored in `user_settings`.

### Text cells
Text cells join the shared undo history: notebook text becomes part of the workflow doc snapshot in `lib/history.ts`.

### Output area
- Collapse chevron, and a `…` menu: Copy, Clear output (client-side, until the next run), Expand to full height, Open in panel (a right-side drawer), Save as artifact (new `POST /v1/artifacts` with `{run_id, node, port}`, recording it with lineage as the recorder does).
- Logs render with an **ANSI SGR parser** (`lib/ansi.ts`, tested): 16/256-colour codes are mapped to theme tokens, not raw colours.
- Optional timestamps, and truncation over 200 lines with "Show more".
- Warnings and errors get **icon + label + style**, never colour alone. Each diagnostic with a `fix` shows its action inline, reusing the canvas fix handlers (`insert_measure`, `fit_features`, `add_secret`, …).

### Progress rows (`<ProgressRow>`)
Real progress only, with name, %, bytes and speed shown only when known, and an indeterminate bar otherwise:

| Source | What is known |
|---|---|
| Uploads | The existing byte-level upload queue |
| Downloads | Signed-URL fetch with `Content-Length` and a stream reader |
| Dataset loading in a run | A new `progress` RunEvent from `load_table`: bytes read of a known blob size |
| Model and artifact loads | The same event from `LoadModel` |

### Cells
Execution count and Q-Orb behaviour are kept, with tests added for `[ ]` → orb → `[n]`.

---

## M2: Rail panels

There is a left icon rail inside the Code view.
- One panel is open at a time.
- Arrow keys move between icons, Enter opens, Esc closes.
- Every icon has a tooltip and an `aria-label`.
- The open panel is remembered per workflow.

| Panel | Real store | Behaviour |
|---|---|---|
| **Contents** | The graph | The existing `outline.tsx`, moved into the rail. |
| **Find and replace** | The graph model | Options: regex, case, whole word. Scope: code (node source via `api.nodeCode`), text (Markdown), outputs (rendered output text; read-only). Results jump to cells. Replace one or all goes through `setNodeParams` and the parse path, as one undo step. A replacement that makes a cell's code fail to parse is refused for that cell, with the reason. |
| **Snippets** | Shipped snippets (`templates/snippets/*.json`: small graph fragments plus wiring hints) and user snippets (new `snippets` table, org-scoped, CRUD at `/v1/snippets`) | Insert merges the fragment into the graph through `lib/notebook/edit.ts`: real nodes, auto-wired to the selected cell when the ports fit. Shipped set: load a dataset, standardize → PCA → angles, encode features (angle / ZZ), Grover oracle + diffuser, parameter sweep, evaluate a model against a baseline, measure all, QFT. "Save selection as snippet". |
| **Variables** | The last run's `result.stages[].outputs` plus params | Per node and port: name, kind, type, shape, size and a preview (table, array, counts, params). Links to the artifact. Empty state: "Run the workflow to see its values." |
| **Secrets** | Per-project secrets, sealed by `vault.py` (new `project_secrets`: project_id, name, ciphertext, notebook_available) | Add, replace and delete. Values are never returned after saving. Each secret has an "Available to notebook" toggle. At run time, available project secrets are merged into `config.credentials`, with project overriding org overriding env. |
| **Files** | The project's workflows, datasets and artifacts | Tree with drag-and-drop upload (existing resumable uploads, with M1 progress rows). Quota meter from `GET /v1/storage` (`stored_bytes` vs the plan limit). Actions: open, download, insert into graph (a Dataset or Load model node). |
| **Data** | `/v1/datasets/{id}/versions/{v}/rows` and tabular artifacts | Virtualized table. Sort and filter run server-side through new `sort` and `filter` query params on `/rows`, computed over the canonical Parquet with pyarrow. Pagination, column statistics from the stored metadata, quick plot (histogram or scatter of real columns), copy as TSV. Opens as a panel or full screen. Reused by Artifacts (M4) and the Marketplace (M5). |

### Missing-secret detection
- Backends report missing credentials as structured data: `target()` gains `missing_secrets: [name]`.
- Routing then emits a `missing_secret` diagnostic `{name, backend}` with fix `{action:"add_secret", name}`, instead of the raw `no_target` text.
- The output shows "IBM Quantum needs QISKIT_IBM_TOKEN" with an **Add secret** button that opens the Secrets panel prefilled.
- Only real cases are covered (IBM today). I don't invent hub tokens: nothing in the platform needs one yet.

---

## M3: Run bar, green Run, automated check pipeline, fidelity target

### The bar (`components/workflow/run-bar.tsx`)
- Docked in the editor column **above** the canvas, replacing the 34 px `VIEWS` strip.
- Flow and Code both sit under it. The Flow|Code switch keeps its centred position just below the bar, and the canvas notices keep their 3.25 rem offset.
- Left to right:
  - Workflow name, version (revision) and save state (Saved / Saving / Unsaved / Conflict).
  - **Build** chip, **Checks** chip, **Results**, **History** (status, time, battery cost; open, compare, re-run exactly).
  - **Fidelity target** input, **Compiler** chip (Auto or the chosen one), ~battery estimate (from `/graphs/preview`).
  - **Run**.
- A `ResizeObserver` collapses items into an overflow `…` menu from the left. Run is never collapsed.
- Breadcrumbs for composites move into the bar's name area.

### Tabs
- The **Debug** and **Compilers** tabs are removed as manual steps.
- Their working features stay:
  - the compiler comparison table appears in the Checks report;
  - the per-node statevector step debugger stays in the notebook's State view and is linked from the Checks report ("Inspect state").
- The Build, Run, Results, History and Compare views stay reachable from the bar.
- The top-bar ▶ is removed, since the green Run replaces it. Ctrl/⌘+Enter runs.

### Green Run
- Click starts the run at once.
- During the pipeline it shows the current stage name with the matching Q-Orb: building, verifying, compiling, then simulating states.
- While executing it becomes **Stop** (cancel).

### Pipeline
Server-side, so the CLI and API get it too: `POST /runs` gains `checks: true` (the UI always sends it) and `fidelity_target`. It runs inside `RunService` before execution:

| # | Stage | What it does |
|---|---|---|
| 1 | **Build** | `_pin` → `factory.check` (graph → DAG → IR) |
| 2 | **Validate** | Edge rules, port types, qubit fit, dataset fit (`datafit`), `validate_ir` routing |
| 3 | **Debug checks** | See below |
| 4 | **Compile** | The chosen compiler, or the default. With a fidelity target, the comparison described under Fidelity target. |
| 5 | **Cost gate** | `preview_cost`; asks for confirmation only above the user's threshold (`user_settings.confirm_above`, defaulting to the existing `confirm_qpu_above`) |
| 6 | **Execute** | The existing path |

Debug checks (stage 3):
- **Verify** on nodes whose `node_hash` has no stored verification and that have a spec. Uses the existing `verifications` table.
- **Assertion** dry-run on MENOS for stages ≤ 20 qubits.
- **Transpile equivalence** (the existing `compile_check`).
- **New static checks:**
  - `unused_node`: no path to any sink or output (warning);
  - `unbound_parameter`: a symbol with no value or sweep (error, with fix "bind or sweep");
  - `qubit_budget`: stage qubits vs target (error).
- **Secrets availability** (`missing_secret`, error).
- **Dataset availability**: the pinned version still exists and was not deleted (error).

Outcomes:
- Each stage emits `pipeline` RunEvents `{stage, status, ms, cached}`. The frontend stepper and Q-Orbs follow those events only.
- **Errors stop the run** with status `blocked`, located by node or edge, with the fix action. **Warnings don't stop it**; they are counted on the Checks chip.

### Checks cache
- New `check_results(org_id, key, report, created)`.
- The key is sha256 of (ir_hash, compile options, fidelity target, backend, check-code version, the verification hashes involved, secret *names* present).
- On a hit, stages 2–4 are skipped. The chip says "**cached**" and the report shows the original timings plus "from cache".

### Checks report
- Stored in a new `runs.checks` JSON column, plus a `checks` report artifact.
- Contents: per stage, per node, per check, with status, message, ms and the compiler comparison table.
- Opens from the Checks chip or from History.

### Overhead benchmark
Overhead is measured on the Grover, VQC-Iris and QAOA templates: checks cold, checks cached, and no checks. Results go in `docs/BENCHMARKS.md`.

### Fidelity target
When set, the Compile stage runs `compare.py` over the backend's candidates:
- Qiskit levels 0–3 and pytket.
- No third-party synthesis-platform candidates (dropped from the product, user decision 2026-11-04).

Selection:
- Rank the candidates that meet the target by fewest two-qubit gates, then depth, then compile time. Pick the cheapest.
- The table (depth, two-qubit gates, estimated fidelity, compile ms, the chosen one marked) goes in the report.
- **If none meets the target**, the run is `blocked` before Execute and shows the closest result with four options:
  - allow approximate compression within a tolerance (the existing `approximate.py`);
  - change the backend;
  - reduce circuit size (opens the stage);
  - lower the target.
- It never runs below the target silently.

Labelling:
- Fidelity is always "**estimated**", with its method. Today that is the product of (1−ε) over the target's reported error rates.
- When the stage has ≤ 12 qubits and a noise model exists (Aer noise conditions), it adds a **density-matrix simulator check** on Aer and reports both numbers.
- An ideal simulator has no error rates. Its fidelity shows as "1 (ideal, no noise model)", so the target is trivially met, and the report says why.

With no target, the default compiler is used and no comparison runs.

---

## M4: Artifacts UI

### Backend (migration 14)
New columns on artifacts: `display_name`, `pinned`, `starred`, `user_tags`. The original `name` and `tags` stay immutable.

New endpoints:
- `PATCH /v1/artifacts/{id}` (rename, tags, pin, star)
- `POST /v1/artifacts/zip` (selected ids → streamed zip, with a size cap)
- `GET/PUT /v1/me/settings/artifact_filters` (saved filters)

Search covers name, tag, type and run, through an index on (org_id, kind, created) plus FTS.

### Views
- Grid and list, virtualized, with keyboard navigation and multi-select (Shift/Ctrl).
- Group by run, node, type or date.
- Saved filters, pinned and starred sections, tags.

### Thumbnails
Generated from real content when an artifact is saved, stored in `preview`:
- counts histogram sparkline;
- the first plot's SVG, downscaled;
- table column sparkline;
- circuit: gate-count strip.

### Viewers
| Artifact | Viewer |
|---|---|
| Counts and probabilities | Histogram (existing `counts-chart`) |
| Tables | The M2 Data viewer |
| Plots | SVG plus a data tab |
| Circuits | `CircuitView` |
| Code | CodeMirror read-only, with highlighting |
| Model | Model card: parameters, architecture (encoder, ansatz, qubits), metrics from linked Evaluate artifacts |
| Report | Rendered report |
| Lineage | A small DAG: artifact → node → run → graph revision → dataset versions |

### Actions
- Open, compare two (side by side plus the existing diff endpoint), download single or as a zip, share link, rename, tag, delete with the dependents warning (existing 409 flow).
- **Drag onto the canvas** creates a node that references the artifact (pinned by sha256):
  - Model → Load model;
  - params → a new `artifact_params` source node that outputs Params;
  - table → a Dataset node from the artifact's table, via the `/v1/datasets` import-from-artifact endpoint;
  - other kinds are refused with the reason.

### Drawer and page
- The **Artifacts drawer** slides in beside the canvas, below the run bar, so it never covers it.
- The full page is the existing `page:artifacts`.
- A storage meter shows quota and battery storage charge (`stored_bytes`, `storage_limits`).

### Performance
Smoothness is measured with 5,000 seeded artifacts in a **test database** (via `seed_dev`, never in production): scroll frame times and filter latency, recorded in BENCHMARKS.

---

## M5: Dataset Marketplace

### Data model (migration 15)
**`listings`** (cross-org, readable by visibility):

| Group | Columns |
|---|---|
| Identity | id, dataset_id, org_id, publisher, visibility (private / org / public), status (draft / checking / published / suspended) |
| Card fields | title, summary, intended_use, limitations, biases, provenance, citation_bibtex, license_spdx, task, domain, verified (bool, plus `verified_by` and `verified_at`; set only when the check suite actually passed) |
| Search | search_vector (FTS5 on SQLite, `tsvector` on Postgres) |
| Usage counts | downloads, uses, adds: real counters starting at 0, incremented by the corresponding actions |
| Featured | featured collections come from `config/marketplace.yaml`; this is editorial, with no fabricated popularity |

Related tables:
- `listing_versions`: listing_id, dataset_version_id, changelog, card JSON (Markdown and JSON export stored with the version), stats cache.
- `listing_reports`: id, listing_id, reporter, reason, status (open / actioned / dismissed), reviewer, notes. The admin review queue is for `QSTUDIO_ADMINS`. Takedown sets the listing to `suspended`.

### Browse
- `GET /v1/marketplace?q&task&domain&license&format&size&features&publisher&verified&fits_qubits&encoder&sort&cursor` gives server-side FTS plus filters.
- **"Fits N qubits"** is computed from the real feature count:
  - angle, basis and ZZ fit if features ≤ N;
  - with PCA they always fit, and the card says "PCA to N".
- Sort by relevance, newest, most downloaded or most used (real counts; new items show 0).
- Sections: Featured (config), Recently added, and **Recommended for this node** when opened from a Dataset node. Recommendation means matching task and fitting the node's downstream qubits, using the existing `datafit` width.

### UI
- Card grid (virtualized) and list view.
- Each card's thumbnail is a **real sparkline** (class balance or the first numeric column's histogram from cached stats).
- Skeletons, sticky filter bar, optimistic filters (abortable fetches), keyboard navigation, and honest empty and error states.

### Detail page tabs
Overview, Schema, Preview (real first rows), Statistics (distributions, class balance, a correlation heatmap computed at publish time and cached with the version), Versions (changelog, SHA-256), Usage (real count, public workflows listed), and a **Compatibility** panel.

### Actions
| Action | Effect |
|---|---|
| **Use in workflow** | Adds a Dataset node pinned to the version, through the existing `datasets.resolve` |
| **Add to my datasets** | Copies the blob reference into the user's org (deduplicated per org, as Part A requires) |
| **Download** | Signed URL with a TTL; the checksum is shown |

### Publish
The flow is: choose dataset/version → card form (required fields enforced server-side) → license → checks:
- format;
- size limits;
- schema detection;
- **PII heuristics**: column names, plus regex and Luhn on sampled values for emails, phone numbers, card numbers and national-ID patterns, reported for you to confirm or fix;
- the existing malware and zip-bomb scan.

Then publish. Rules:
- Public publishing requires an SPDX licence on a redistribution-allowed list (`config/marketplace.yaml`).
- New versions append to the listing.
- Report → admin queue → takedown.

### Seed catalog
- Shipped as **files in the repo** (`templates/datasets/`), each with its pinned SHA-256 and a card.
- They are imported by an idempotent `qstudio marketplace sync-seed` command at startup. This is *catalog content*, not demo data, and it is allowed by the production gate as listings with `publisher = "Qaulium Studio (curated)"`.
- CI imports each seed, downloads it through the marketplace signed URL, checks the checksum and loads it with the Dataset node.
- Every licence is re-verified against its source page during M5. **Anything unclear is dropped.**

Candidate seeds:

| Dataset | Source | Licence to verify |
|---|---|---|
| Iris | UCI | CC BY 4.0 |
| Wine | UCI | CC BY 4.0 |
| Breast Cancer Wisconsin (Diagnostic) | UCI | CC BY 4.0 |
| Optical Recognition of Handwritten Digits | UCI | CC BY 4.0 |
| Banknote Authentication | UCI | CC BY 4.0 |
| Ionosphere | UCI | CC BY 4.0 |
| Connectionist Bench (Sonar) | UCI | CC BY 4.0 |
| Palmer Penguins | palmerpenguins | CC0 |
| Diabetes | scikit-learn | **Uncertain:** it is shipped under BSD-3 inside scikit-learn, but the original source (Efron et al.) states no licence. I'll drop it unless a clear licence is found. |

- The Phase 1.8 `samples.py` records Iris as BSD-3. That will be corrected to the UCI licence.
- The 1.8 QML templates switch to the marketplace seeds. A dropped Diabetes moves the QNN template to another regression seed found in M5, or I ask you.

### Performance
First results under 300 ms locally, measured as p50 and p95 over 100 queries with the catalog plus 2,000 synthetic test listings in a test DB. Recorded in BENCHMARKS.

---

## M6: Minimal welcome screen

- Remove `autumn.png`, the gradients and scrims (the image file stays in the repo unless you say to delete it).
- Plain `--background` colour.
- The centred **text wordmark** (`QauliumLogo` component, scaled), one quiet **Create new project** button, and a small **Recent projects** list only when `/v1/projects` returns any. Nothing else.
- The Templates and Documentation tiles leave the welcome screen. Templates are reached from the project panel (M8) and documentation from the Help menu.
- Fast first paint: no image, and a system font fallback is set while Chivo loads.
- Tested in both themes.
- The brand slot accepts `assets/brand/logo-{light,dark}.svg` when you add them.

---

## M7: Fireball mascot and "Create new project"

Your separate mascot prompt **supersedes and extends §6**. The §6 create-project behaviour is kept:
- name-input reactions;
- the working state only while the real request is in flight;
- success into the canvas, or failure with the real error and Retry.

The mascot work has its own documents and its own seven sub-milestones (MA1–MA7, your M1–M7 of that prompt). They run inside this phase's M7 slot.

### First outputs (written with PLAN_1_9.md, then I wait for your approval of the look and name)
**`docs/mascot/ART_DIRECTION.md`**
- Silhouette sketches as inline SVG files in `docs/mascot/sketches/`, which are original.
- The expression sheet: neutral, happy, curious, concerned, determined, fierce, surprised, exhausted/sleeping.
- The tier sheet: Calm, Focus, Charge, Surge, Overdrive.
- Colour tokens, proportions and motion timing notes.
- A **differentiation checklist** (silhouette, face, palette, proportions, distinguishing features). `docs/mascot/reference/` does not exist yet. If you add references, I'll use them for mood only and add a side-by-side comparison. Without them, the checklist compares against the common fireball-mascot tropes I deliberately avoid.

**`docs/mascot/PLAN.md`**
- Architecture, the state table, `computeTier` thresholds, and the test plan.

**`docs/mascot/PROVENANCE.md`**
- An original-work statement: no third-party assets, sprites, audio or franchise names.

### Design direction (to be drawn and refined in ART_DIRECTION.md)
**Body**
- A round fireball (circle, not teardrop) sitting slightly squashed on its base.
- A **crown of layered tongues**:
  - inner white-hot core;
  - middle gold;
  - outer ember orange.
- The tongues morph by tier, from low and round to tall and sharp.

**Face**
- Large rounded-square eyes with one highlight, and separate brows that do most of the acting.
- A small mouth.
- Two detached **ember wisps** for hands.

**Palette**
- Ember orange → gold → white-hot.
- One brand accent (our `--orb-accent`) used only for energy crackle at Surge and Overdrive.
- The dark theme is the hero case. In light, a darker rim keeps the silhouette readable.

**Personality**
- Friendly and determined.
- "Rage" means focus, never aggression. It never blames the user.

**Name**
The name is **Aiden** (approved 2026-10-26).

### Architecture
**Packaging**
- New workspace package `packages/q-mascot`: a framework-agnostic core plus `q-mascot/react`.
- It depends on `q-orbs`'s exported clock, IntersectionObserver pause, DPR cap and theme helpers. These are made public exports of `q-orbs` with no behaviour change.

**State machine** (three orthogonal axes)
- **activity**: one behaviour per Q-Orb state, plus idle, creating and sleeping.
- **tier**: 0–4.
- **emotion**.
- Parameters are blended between states over 300–600 ms.

**`MascotSignal`**
- Fields: `{state, progress?, elapsedMs, queueWait?, resources?{qubits, depth, shots, batteryRatePerSec}, thinking?{mode, active, chunks}}`.
- Built **only** from the real run event stream, through the same `lib/orb-state.ts` mapping the Q-Orbs use.

**`computeTier(signal, cfg)`**
- A pure function. Thresholds live in `packages/q-mascot/src/tiers.json`.
- Deterministic: no randomness and no effort timers.
- With no live signal the tier is Calm.
- Hysteresis (minimum dwell 1.5 s, configurable) is applied in the state machine, not in `computeTier`.

**Thinking API**
- `thinking = off | on | deep` gives: Surge while active, Overdrive while deep and active, a **primed** simmer while armed and idle, and power-down when turned off.
- An `AIThinkingAdapter` interface turns future AI stream events into `thinking.chunks` pulses.
- Today only the platform's compute-heavy run states drive it. It is tested with synthetic events **in tests only**.
- **No visible AI or thinking toggle** is added.

**Rendering**
- 2D canvas only. Eyes are drawn on canvas too, so snapshots are deterministic.
- Glow sprites are pre-rendered offscreen. There is no `shadowBlur`, no CSS or SVG filters and no WebGL.
- Particles come from pools with no per-frame allocation.
- A fixed-timestep simulation with interpolation, and DPR capped at 2.
- Effects from your catalog:
  - aura layers, additive;
  - seeded crackle polylines (deterministic under a test seed);
  - shockwave rings;
  - speed lines;
  - embers and debris;
  - floor glow and light cracks;
  - crown morph;
  - container-local shake;
  - entry flash.

**Sizes**
- `hero` on the Create-project screen.
- `companion` in the live-run panel while a run is active, placed in that panel's own layout row so it can't overlap the run bar, the switch or menus.
- The two are tuned separately.

**Adaptive quality**
- Frame cost is measured with a rolling average. Particles and effects step down when it is over budget, and back up with hysteresis.

### Safety and accessibility
**Photosensitivity**
- A **flash limiter** in the renderer caps flashes at ≤ 3 per second.
- It also caps flash area and luminance delta, per WCAG 2.3.1's general and red-flash thresholds.
- A photosensitive-safe mode turns off flash, shake and crackle strobing. It is on automatically with `prefers-reduced-motion`, and there is a setting in `user_settings`.

**Reduced motion**
- A static pose per tier and emotion, with intensity shown by aura size and colour only.

**Accessibility**
- The mascot is `aria-hidden`.
- State, progress (real only: optimizing and sweeping), errors and thinking are text in an `aria-live` region.

### Sub-milestones
| | Scope |
|---|---|
| MA1 | Character art and static poses (after your approval) |
| MA2 | Flame, face and emotion rendering |
| MA3 | Tiers, power-up and cool-down beats, hysteresis, the effects catalog |
| MA4 | All 14 Q-Orb state mappings, `MascotSignal` from run events, `computeTier` |
| MA5 | Thinking mode, streaming pulses, `AIThinkingAdapter` |
| MA6 | Interactions and hero/companion integration |
| MA7 | Safety, accessibility, performance, tests, the dev demo `/dev/q-mascot` (excluded from production by the M8 gate) |

MA6 interactions:
- eyes follow the pointer and the focused input;
- lean, hover, click flare, spring drag with a trailing flame, touch;
- a spark per keystroke, plus valid, invalid and duplicate-name reactions, with the reason in text;
- a "locked in" pose while at Surge or above;
- sleeping after 60 s idle.

### Create-project flow (from §6)
- Name validity uses a real check: `GET /v1/projects?name=` for duplicates, plus a length and charset rule.
- `creating` is set only while the `POST /v1/projects` promise is pending.
- Success fires only on the 201, then the transition to the canvas runs.
- Errors show the real message and a Retry.
- The name defaults to "My project" if left empty.

### Tests
- Seeded visual snapshots for every reachable state × tier × emotion, in both themes, with reduced motion.
- `computeTier` and state-machine and hysteresis units.
- "No live signal → nothing above Calm."
- Creating only while the request is in flight, and success only after a real 201.
- **Flash-safety test:** a frame-luminance analysis of the rendered canvas over a recorded Overdrive entry.
- Reduced-motion tests, and a11y tests that the `aria-live` text matches the state.
- An Overdrive performance test with adaptive quality.
- "Every Q-Orb state maps to exactly one mascot behaviour."

### Budgets
- Hero ≤ 1.5 ms of main-thread work per frame at Overdrive; companion ≤ 0.5 ms; 60 fps on this laptop.
- Recorded in BENCHMARKS.

### The mascot prompt's three assumptions, answered
1. **"Thinking"** means both the future AI mode and the platform's compute-heavy states. Until AI ships, only real run states drive it.
2. **Placement:** the companion appears only in the live-run panel while a run is active; the hero only on the Create-project screen.
3. **Name and look** are yours to approve from ART_DIRECTION.md.

### Decision I'm taking that neither prompt covers
§6 asked for "2D canvas plus SVG". The mascot prompt asks for canvas with pre-rendered sprites and no SVG filters. I'm drawing everything on canvas, eyes included, so snapshots and the flash analysis cover one surface. SVG is used only for the sketches in the docs.

---

## M8: Production readiness

### Templates gallery
- Move `frontend/src/data/templates/*.qstudio.json` to **`templates/workflows/`** (repo root).
- Each file gains `id`, `version` (semver), `demonstrates`, `tags`, `qubits` and `backends`.
- The frontend imports them through a Vite alias. The backend's `GET /v1/templates` already reads that directory.
- The `example` flag, `WORKFLOWS`, `withNewExamples`, `restoreExamples` and `FIRST_WORKFLOW` are removed. **Projects start empty.**

The gallery is a modal from the panel's `+` menu and from the empty state. Each card shows:
- title, description, what it demonstrates, tags, qubits and backends;
- **~battery estimate** from `/graphs/preview`, showing "no estimate yet" when there is no history;
- a read-only mini graph preview;
- **Verified (CI date, version)** only when it really passed.

How Verified gets its data:
- The slow backend CI job writes `template-verification.json` (template id, version, git sha, CI run id and date for each template whose tests passed) via a pytest hook, and uploads it as a CI artifact.
- The frontend build job downloads it and embeds it.
- Local and dev builds have no file, so they show **no** Verified mark.

**Use template** creates a normal project workflow:
- `template_provenance = {id, version}`, shown as "Created from template X v1.2";
- no example tag;
- later template updates never touch copies.

### Triage of the current 19 "example" items
All 19 run green in CI today (`test_templates.py`), so all are **templates** and none is a leftover. My proposal:

| Template id | Title | Decision |
|---|---|---|
| grover-search | Grover Search | template |
| bitstring-bridge | Bitstring → Grover Bridge | template |
| custom-oracle-grover | Custom Oracle → Grover | template |
| vqc-grover | VQC → Grover Bridge | template |
| qml-rule-search | QML · learn a rule, then search | template |
| qml-train-run | QML · train a circuit, then run it | template |
| qml-qaoa-grover | QML · QAOA agent → Grover | template |
| qml-vqc-iris | QML · VQC on Iris, against a classical baseline | template |
| qml-qsvm-breast-cancer | QML · Quantum-kernel SVM on breast cancer data | template |
| qml-qnn-diabetes | QML · QNN regression on diabetes progression | template (dataset may change, M5) |
| qml-hybrid-wine | QML · Hybrid quantum-classical classifier on wine | template |
| shor-15 | Shor (N=15) | template |
| shor-nested | Shor · nested composites | template |
| qpe-t-gate | Phase Estimation · T gate | template |
| vqe-h2 | VQE · H₂ molecule | template |
| vqe-demo | VQE · ZZ + X field | template, **id renamed** `vqe-zz-x-field` (old id kept as an alias for shares) |
| qaoa-maxcut | QAOA · MaxCut on a square | template |
| bernstein-vazirani | Bernstein–Vazirani | template |
| dynamic-feedforward | Dynamic circuit · feed-forward | template |

**Items that look like your own work are not deleted.**
- In your screenshot these are Grover Search (2 h ago), VQC on Iris (3 h ago), and the Quantum-kernel SVM and QNN regression rows (10/25/2026). They are **edited copies** stored in your browser's localStorage.
- The import dialog lists every edited copy per project with **Keep as my workflow** (the default) or **Discard**. Nothing is discarded without your click.
- Unedited copies were never stored, so they simply disappear from the list and live in the gallery.

### No seeded content in production
- `qstudio seed-dev` (a CLI command, plus `scripts/seed_dev.py`) creates demo projects, artifacts and listings for development and benchmarks.
- It **refuses** when `QSTUDIO_ENV=production`, and is never called by migrations or startup.
- The marketplace seed sync loads curated catalog listings only (above).

**Cleanup:**
- `scripts/cleanup_examples.py --report` scans the backend `workflows` table (sync documents) and `project_workflows`.
  - Rows **byte-identical** to a shipped template (after normalisation) are listed as removable.
  - Everything else is listed as "possibly user data, kept".
- It deletes only with `--apply --ids …` after you review. I'll run the report and show you the result.

### CI production gate (`scripts/production_gate.py`, a new CI job)
It fails the build when:
1. Running migrations plus startup on an empty DB with `QSTUDIO_ENV=production` creates any rows other than schema metadata and the curated catalog listings.
2. The production bundle's user-visible strings contain `example`, `demo`, `lorem` or `TODO`. It checks JSX text, `aria-*`, `title`, `placeholder` and `alt` attributes in `src/` with an AST pass over the TSX files, with a reviewed allowlist file for legitimate uses (e.g. "e.g."). Dev-only `dev/` pages are excluded from the bundle.
3. The built `dist/` contains `localhost` or `127.0.0.1` URLs. API base URLs come from the environment or a relative path.

### Fresh-account smoke test (Playwright, a new CI `e2e` job)
- Runs the production build (`vite build && vite preview`) plus the API with `QSTUDIO_ENV=production` and a throwaway SQLite.
- "Sign up" is the existing dev-auth login as a new user. There is no self-service signup in the product, so that is the only automatable path.
- Steps: create a project, then assert:
  - Workflows is empty, with "No workflows yet";
  - Datasets shows only curated marketplace listings;
  - Artifacts is empty;
  - no element contains "example".
- It also asserts no console errors.

### Project panel (`project-navigator.tsx` rewritten)
**Rows:** icon, full name, last-run status dot (success / failed / running / never, from `last_run_id`) with a text label, modified time, and an unsaved dot.

**Time labels:** `lib/time-label.ts`, used everywhere (panel, welcome recents, History, artifacts).
- Relative up to 7 days ("just now", "5 min ago", "2 h ago", "3 d ago").
- After that, `Intl.DateTimeFormat` with a localized date.
- A tooltip shows the exact timestamp.

**Names:** ellipsis with a full-name tooltip; the panel is **resizable** (a drag handle, width in `user_settings`); F2 renames inline.

**Navigation:**
- Search box and Ctrl/⌘+P quick open (a palette mode).
- Sort by modified, name or created; folders with drag-and-drop; favorites; multi-select.
- Keyboard: arrows, Enter, F2, Delete, Shift/Ctrl-click.

**Context menu:** Open, Rename, Duplicate, Move to folder, Favorite, Export (four formats plus `.qgraph.yaml`), Delete.
- Delete is a soft delete with an **Undo** toast plus a **Trash** view (restore; "Delete permanently" with confirmation; auto-purge after 30 days).

**Resilience:** virtualized list, skeleton while loading, error state with Retry, and an error boundary around the panel.

**Project switcher:** real projects only, with create, rename and delete. Delete asks you to type the name; projects soft-delete to Trash the same way.

### Hygiene
- No dev labels in production builds; the environment chip shows in non-production only.
- **axe** (`@axe-core/playwright`, pinned) runs on welcome, create project, workspace Flow, Code (each rail panel), Marketplace, Artifacts and Templates, in both themes, with zero serious or critical violations.
- No console errors on the main flows.
- Performance budgets go in BENCHMARKS.
- The Phase 1.6 public-URL security gate is untouched.

---

## M9: Notebook end-to-end matrix, measurements, polish

`frontend/e2e/notebook-matrix.spec.ts` runs against the real API (the CI `e2e` job) and is driven by a **control inventory**:
- `e2e/controls.ts` lists every control id: toolbar items, dropdown items, rail icons, panel actions, cell menu, output menu, run bar items.
- A test asserts that every element marked `data-control` in the rendered Code view is in the inventory. A new control without a test fails CI.

Each control has an assertion of its **real effect**:

| Control | Assertion |
|---|---|
| + Code | The graph gains a node, seen through the API |
| Run items | A run starts, through `/runs` and events |
| Secret save | The DB row is ciphertext and `GET` never returns the value |
| Files upload | The blob exists in the store with the right sha256 |
| Save as artifact | `/v1/artifacts` lists it with lineage |
| Find/replace | Node params changed, and one undo restores them |
| Snippet insert | Real nodes are added |
| Variables | Values equal the run result |
| Data sort | Matches pyarrow |
| Interrupt | The run ends cancelled |

- **Mirroring:** each notebook edit is checked in Flow view, and undo/redo works across both views.
- **Keyboard-only pass:** every rail panel is opened and used without the mouse.
- Measurements are collected in `docs/BENCHMARKS.md`:
  - marketplace latency;
  - artifacts and project panel scroll with 5,000 / 500 items;
  - checks overhead;
  - mascot frame cost (hero at Overdrive, companion, and adaptive-quality steps);
  - welcome first paint.

---

## Files (representative)

| Area | Files |
|---|---|
| New backend | `qstudio_api/projects/{service,api}.py`, `qstudio_api/pipeline.py` (checked run stages, checks cache), `qstudio_api/static_checks.py`, `qstudio_api/marketplace/{service,api,pii,seed}.py`, `qstudio_api/snippets.py`, `qstudio_cli/{seed_dev,marketplace}.py`, `scripts/{production_gate,cleanup_examples}.py` |
| Changed backend | `store.py` (migrations 13–15), `runs.py` (pipeline, `checks` column), `main.py` (routes; `/runs` cost fix; `qgraph` export), `compare.py` (target selection), `routing.py` and `ibm.py` (`missing_secrets`), `datasets/service.py` (rows sort and filter, import from artifact), `artifacts/{service,api,recorder}.py` (patch, zip, thumbnails), `vault.py` (project secrets), `runtime`/`load_table` progress events |
| New frontend | `components/notebook/{toolbar,tool-rail}.tsx`, `components/notebook/rail/{find,snippets,variables,secrets,files,data}.tsx`, `components/workflow/{run-bar,checks-report,pipeline-stepper}.tsx`, `components/marketplace/*`, `components/templates/gallery.tsx`, `components/welcome/create-project.tsx`, `lib/{commands,ansi,time-label}.ts`, `components/ui/{progress-row,popover,context-menu,virtual-list}.tsx`, `packages/q-mascot/*` (new package), `frontend/dev/q-mascot.*` |
| Changed frontend | `notebook-view.tsx`, `code-cell.tsx`, `output-views.tsx`, `workflow-editor.tsx`, `studio-shell.tsx`, `studio-top-bar.tsx`, `project-navigator.tsx`, `use-workspace.ts`, `workflow-file.ts`, `welcome-screen.tsx`, `artifacts-view.tsx`, `table-view.tsx`, `command-palette.tsx`, `styles/index.css` |
| Repo | `templates/workflows/*` (moved), `templates/snippets/*`, `templates/datasets/*`, `config/marketplace.yaml`, `.github/workflows/ci.yml` (`e2e` and `production-gate` jobs, template-verification artifact) |
| Docs | `PLAN_1_9.md`, `docs/mascot/{ART_DIRECTION,PLAN,PROVENANCE}.md` plus `sketches/` (internal, excluded from the docs site), guide pages "Code view", "Running and checks", "Marketplace", "Templates", "Projects", and BENCHMARKS sections |

## New dependencies (exact pins, each released at least 2 weeks before install)
- `@tanstack/react-virtual`
- `@radix-ui/react-popover` and `@radix-ui/react-context-menu`, at the version of the Radix packages already present
- `@axe-core/playwright` (dev only)
- No new Python dependencies: FTS uses SQLite FTS5 and Postgres `tsvector`.

## Verification (every milestone)
- **Commands:** CI's exact steps:
  - `uv run pytest -m "not slow"` plus the slow suite;
  - `export_schemas --check`, `gen_docs --check`;
  - in `frontend/`: type-check, `npx biome lint src dev ../packages/q-orbs/src`, `npm test`, `vite build`;
  - Playwright, the docs build, and, from M8, the production gate.
- **Browser pass:** on :8020/:3020 in both themes and keyboard-only, covering:
  - every new control (M1–M2);
  - a run blocked by an unbound parameter and fixed from the report;
  - a cached re-run showing "cached";
  - a fidelity target that is met, then one that isn't (blocked with options);
  - artifacts drag to canvas;
  - publish, then find, then use a dataset;
  - a fresh project that is empty, and template use with provenance;
  - the mascot states driven by a real create.
- **Release:** commit, push and CI green before the next milestone.

## Not in this phase
- A real logo design: it waits for your file.
- Third-party synthesis-platform integration: dropped (user decision 2026-11-04).
- Hub or external dataset tokens: there is no such integration to need them.
- Self-service sign-up.
- Payments.
- Deleting `autumn.png`, the leftover SVGs or the favicon: kept until you decide.
- Anything outside §1–§7 without asking first.
