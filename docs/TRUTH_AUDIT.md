# Truth audit: Phase 1.5, rule zero

**Date:** 2026-10-21. **Re-run:** 2026-10-29 for Phases 1.8–1.12, see section H at the end (rows A–G below
keep their original wording; stale statements in them are corrected where marked "2026-10-29").

**Baseline:** commit `27d5ae6` (the docs site), plus the Save/Load change described below.

**Method:**
- a full read of `frontend/src` and `backend/`;
- `grep` for mock markers (`mock`, `fake`, `placeholder`, `canned`, `illustrative`, `dummy`, `Math.random`, `setTimeout`/`setInterval`);
- a check of every `onClick` handler in the studio chrome.

Where a line number is given, it was read from the file at this baseline.

**Status legend:**
- **done**: fixed in the Save/Load commit (`baf05de`).
- **done (M1)**: fixed in the Phase 1.5 M1 cleanup.
- **approved**: agreed, lands in the milestone named in the row.

**Decisions taken on 2026-10-21:**
- The QPU designer is removed entirely.
- Dead mock UI is removed, and everything that can be wired is wired.

The last commit that contains the QPU designer is `baf05de`. It stays recoverable from git history (`git show baf05de:frontend/src/components/qpu/...`).

**2026-10-22:** M1 approved and done. The Braket stub stays (E1).

## Summary

| Area | Real | Fake today | After M1 |
|---|---|---|---|
| **Backend** (`backend/`) | All of it: Build Factory, compilers, Aer, PennyLane, IBM Runtime, API. | Nothing is passed off as real. Two intentional, clearly labelled stand-ins: the Braket stub and the IBM fake device. | Unchanged, and both stand-ins are allow-listed in the CI check with a reason. |
| **Workflow canvas** | Canvas, typed ports, inspector, composites, composer, code panes, live run and results for the 10 executable examples. | 16 mock nodes, 2 mock workflows, the timer-driven "mock run", hard-coded results statistics. | Only executable nodes and examples. |
| **Studio chrome** | Tabs, rail panel switching, sidebar resize, status-bar sidebar toggle, Collapse all. Since this change also the File menu, New workflow, and the tab-bar `+`. | Top-bar menus, version control, bell, debug and run buttons, window controls; rail utility icons; sidebar Search and Refresh; the "Default" dropdown; status-bar icons; the AI prompt card; dead pillar rows. | Wired or removed. |
| **Entry screens** | Welcome → workspace. | Canned "AI" chat that claims to scaffold work and then discards the prompt; inert Templates, Docs and Recent cards. | Welcome becomes a plain "Name your project" step. Templates open real examples, Docs links to the docs site, Recent comes from autosave. |
| **QPU designer** | Parametric 3D/2D chip geometry. | Solver, telemetry, fidelities, queue, agent "crew", validation durations. Nothing leaves the page. | **Removed** (≈17.7k lines). |

## A. Fake data shown as real

| # | Where | What it pretends | Evidence | Action | Status |
|---|---|---|---|---|---|
| A1 | `data/node-catalog.ts` `MOCK_NODES` (16 nodes) | Runnable components: "AI", "Optimization", "Data", a QPU device, and `model claude-opus-5` | No `backendType`. `fields` are display strings. The `implementation` paths and `validation` text are not enforced. | Remove the nodes and the navigator's "(mock)" groups. | **done** (M1) |
| A2 | `data/workflows.ts` and `data/crystal-flows.ts`: "Portfolio Optimization", "VQE Sweep" | Real workflows edited "2 hours ago" and "Yesterday" | Built from mock nodes, so they run only on the fake run path. | Remove. (A working VQE example already exists.) | **done** (M1) |
| A3 | `data/workflows.ts` `updatedLabel: "Just now"` on every example | An edit time | A constant that never changed. | Replaced with a real `updatedAt` that is set on edit. Untouched examples show "example". | **done** |
| A4 | `data/project-objects.ts` `RESOURCES` | Datasets and models such as "128 rows" or "6×6" | Constants; no files exist. | Remove the Resources branch until there is real storage. | **done** (M1) |
| A5 | `data/project-objects.ts` `RUNS` | Run history: run-0040…0042, "best −1.8423", one failed run | Constants. | Wire the Runs branch to the session's real runs now, and to the server history in M3. Honest empty state: "No runs yet. Run your first workflow". | **done** (M1) |
| A6 | `data/project-objects.ts` `MEASUREMENT_COUNTS`, `RESULT_ARTIFACTS` | Counts (0110 = 31.2 %) and "counts.json 4096 shots" | Constants. | Remove. Results always come from a real run record. | **done** (M1) |
| A7 | `components/workflow/workflow-results-view.tsx:48` | "best cost −1.8423", "iterations 184", "shots 4096" | Hard-coded and shown after the fake run. | Remove the view; the live results view stays. | **done** (M1) |
| A8 | `data/editor-content.ts` `FILE_SOURCES`, `data/project-tree.ts` | A project on disk: `.py`, `qaulium.toml`, `runs/run-0042.json` with `"best_cost": -1.8423`, README | Fiction. The file says itself that nothing in it is executed. | Removed. The Files panel lists the real workflows, each as `<name>.qstudio.json`, showing exactly what Save writes. | **done** (M1) |
| A9 | `data/bundles.ts` | Installable vendor packs (Qiskit, Cirq, PennyLane, Braket, IonQ, Anthropic, scikit-learn, pandas) with "Beta" badges | Every bundle contains only mock nodes. Vendor names that are not wired (Cirq, IonQ, Anthropic, scikit-learn, pandas). | Remove Bundles. The library in M4 replaces it. | **done** (M1) |
| A10 | `data/templates.ts`, `data/documentation.ts`, `data/recent-projects.ts` | Template, docs and recent-project cards | No `onClick`; recent items are "2 hours ago", "Last week". | Templates open the executable examples, Docs links to the docs site, Recent comes from the autosave registry. Anything that cannot be wired is removed. | **done** (M1) |
| A11 | `data/pillars.ts:29` and the hints "0 gates", "local", "none" | Hybrid Workflows, Quantum + AI, Hardware, Resources, "QPU: Connect a physical device", Analysis, AI Assistant | The file says "Every entry is a UI placeholder". | Remove dead rows. Keep only rows that open something real: the components palette and the library. | **done** (M1) |
| A12 | `data/processors.ts` | 10 vendor machines with `fidelity` 99.7, `t1` and other numbers | The header says "mock configurations". | Removed together with the QPU designer. | **done** (M1) |

## B. Fake progress, randomness, timers

| # | Where | What it pretends | Action | Status |
|---|---|---|---|---|
| B1 | `hooks/use-chat-thread.ts:10` | An assistant that "scaffolded the circuits, workflow stages and a local simulator". It streams a canned reply 2 words per 42 ms, and the prompt is then discarded (`App.tsx` never reads `session.prompt`). | Remove. The intent screen becomes "Name your project", and the name is the real project name. | **done** (M1) |
| B2 | `components/workflow/workflow-run-view.tsx:18` `STAGE_MS = 420` | A run: stages advance on a timer with fake per-stage milliseconds, behind a "local-statevector" dropdown that does nothing | Remove. With no mock nodes left, every workflow uses the live run path. | **done** (M1) |
| B3 | `components/qpu/qpu-task-panel.tsx` | Uploading → Queued → Running on a "solver pool" with a random task id | Removed with the QPU designer. | **done** (M1) |
| B4 | `lib/qpu/telemetry.ts` (`Math.random`) | T1/T2, readout error, queue depth, `uptimeHours = 40 + rand*600` | Removed with the QPU designer. | **done** (M1) |
| B5 | `components/qpu/qpu-solver-columns.tsx` `jitter()`, `lib/qpu/agent/calibrate.ts` | Solver output that churns digits, and calibration "fits" with injected noise | Removed with the QPU designer. | **done** (M1) |
| B6 | `lib/qpu/chip-validation.ts` | A "dummy validation suite" with hard-coded durations | Removed with the QPU designer. | **done** (M1) |
| B7 | `lib/qpu/sim/solver.ts` | An FDTD solve. The file says "This is a **mock**". | Removed with the QPU designer. | **done** (M1) |

These timers are legitimate and are kept:
- the 300 ms screen transition;
- the entry fade;
- the 4 s connection-rejection toast;
- the composer and code-pane debounces;
- the 500 ms autosave debounce.

## C. Controls that do nothing

| # | Where | Control | Action | Status |
|---|---|---|---|---|
| C1 | `studio-top-bar.tsx` | **File** menu | Wired: New workflow, Open file…, Save to file, Duplicate, Rename…, Delete…, Restore examples. | **done** |
| C2 | `studio-top-bar.tsx` | Edit, Selection, View, Go, Terminal, Run, Git, Help menus | Remove. The M4 command palette (Ctrl/Cmd-K) holds the real actions. | **done** (M1) |
| C3 | `studio-top-bar.tsx` | Version control dropdown (invented branches; Commit, Push, Update do nothing) | Remove. | **done** (M1) |
| C4 | `studio-top-bar.tsx` | Project selector, "config", bell, debug, run triangle, More, window controls | The project selector opens Rename project / Close project. The run triangle opens the open workflow's Run view (where the backend is chosen). The rest are removed. | **done** (M1) |
| C5 | `studio-sidebar.tsx` | Header actions: Search, New file, Refresh | New file is now **New workflow** (done). Search and Refresh are removed until M4 library search. | **done** (New: Save/Load commit; rest: M1) |
| C6 | `studio-tab-bar.tsx` | `+` and the "Default" dropdown | `+` is now New workflow (done). "Default" is removed. | **done** (`+`: Save/Load commit; rest: M1) |
| C7 | `studio-rail.tsx` | Utility icons: Search, Version control, Run, Data, Toggle panels | Remove. | **done** (M1) |
| C8 | `studio-status-bar.tsx` | Toggle panel, Version control, History, "UTF-8", "Code Navigation Help" | Remove. The breadcrumb and the sidebar toggle stay. | **done** (M1) |
| C9 | `studio-ai-prompt.tsx` | Floating "Send a prompt or run a command…" card with `build` and `claude-opus-5` pills (all `<span>`s) | Remove. | **done** (M1) |
| C10 | `chat-composer.tsx` | Attach and the `claude-opus-5` model dropdown | Removed with B1. | **done** (M1) |
| C11 | `qpu-chrome.tsx` | View, Add Structure, Script, Save Image | Removed with the QPU designer. | **done** (M1) |
| C12 | `workflow-editor.tsx:249-255` | The "executable · / mock ·" tag. One mock node silently switches the workflow to the fake run path (`isExecutable`). | Removed once no mock path remains. A vitest guard asserts that every catalogue node is executable. | **done** (M1) |

## D. Dead code and unwired API

| # | Where | Finding | Action | Status |
|---|---|---|---|---|
| D1 | `lib/serialize-crystal.ts` `serializeCrystal()` | Dead. It also serialises the display `fields`, not `params`. | Remove it, keeping `executionOrder` if still used. Save/Load uses the new `lib/workflow-file.ts`. | **done** (M1) |
| D2 | `lib/api/client.ts` `build`, `compile` | No caller in the UI. | Keep: the M3 pre-run preview (`compile` → transpiled metrics) and the M4 export use them. | approved (keep) |
| D3 | `types.ts` `CrystalGraph.library`, `toQStudioGraph(library)` | Never populated. | Replaced by the M4 personal library model. | **done** (M4) |
| D4 | `use-studio-session.ts` | Workflow state lived only in React state, so a reload lost every edit. | **Wired:** autosave to `localStorage` (`qstudio.workflows.v1`) and Save/Open of `.qstudio.json` files. | **done** |

## E. Backend

| # | Where | Finding | Action | Status |
|---|---|---|---|---|
| E1 | `qstudio_exec/braket.py` `BraketStub` | An intentional stub. It always reports `available=False` with a reason, and running on it raises `BackendUnavailable`. It is listed in the UI as **unavailable**, never as working. | Keep and allow-list in the CI check. It becomes a real adapter in M5 (the QPU adapter layer). | kept (decision 2026-10-22) |
| E2 | `qstudio_exec/ibm.py` `QSTUDIO_IBM_FAKE_BACKEND` | Opt-in through an environment variable. It runs real transpilation and the Runtime Sampler against Qiskit's local fake device, and the backend name in results says which device. | Keep and allow-list. It is a test harness, labelled as such. | approved (keep) |
| E3 | `qstudio_api/node_code.py:71-131` | The code view shows empty "placeholder gates" for slots filled at run time. | Display only, and the response labels it. Keep and allow-list. | approved (keep) |
| E4 | `qstudio_nodes/base.py:33` `NodeKind` `CLASSICAL_SOLVER`, `MULTIPHYSICS`, `AI` | Reserved enum values that no manifest uses. | Remove in M2, which replaces node kinds with the three formal node types. | **done** (2026-10-29: none of the three names exists in `backend/` any more) |
| E5 | `qstudio_api/runs.py` | The run store keeps `ir_hash` but not the IR, config, seed or versions, so "reproducible" is only partly true. Runs are lost on restart. | M3: persistent run records with everything needed to re-run exactly. | **done** (M3) |
| E6 | `qstudio_api` (whole app) | There is no authentication, so anyone who can reach the port can run jobs. | M4: accounts (dev / OIDC JWT) and org tenancy; `off` stays the single-machine default and the docs say so. API keys come with M7. | **partly done** (M4) |
| E7 | `qstudio_api/assistant/` | The assistant chat. It is a real model call (Groq through LangChain, `openai/gpt-oss-20b` by default) streamed to the chat screen. The reasoning shown is the model's own reasoning stream. Without `GROQ_API_KEY` it answers 503 "not configured" and the screen says so; it never returns canned replies. | Allow-listed under `ai-feature`. | approved (2026-10-26) |

**No canned responses.** No backend endpoint returns a canned response. Every result comes from a real compile or simulation.

## F. Names in the UI that are not wired

These are removed or labelled:
- **Cirq, IonQ, Anthropic, scikit-learn, pandas** appear only in Bundles (A9). They are removed.
- **Braket** stays listed as unavailable (E1).
- **"claude-opus-5"** appears in the prompt card, the chat composer and a mock node (A1, B1, C9). It is removed.
- **IBM Quantum** is real, given credentials. With no token it shows as unavailable, with the reason.

## G. CI mock-marker check (shipped in M1)

**`scripts/check_mocks.py`** follows the same pattern as `export_schemas.py`: `--check` sets the exit code, and a pytest test runs it.

**What it fails on:**
- `TODO_MOCK`, `fakeData`, `MOCK_` identifiers, `lorem ipsum`;
- imports of anything under `tests/fixtures` from outside `tests/`;
- `Math.random` outside an allow-listed id generator;
- strings like `"(mock)"` or `"mock component"`.

**Where it looks:** `frontend/src` and `backend/`.

**`scripts/mock_allowlist.txt`** lists every exception as `path  rule  # reason`; an entry without a reason, or one that no longer matches anything, fails the check. In 2026-10 it held E1 and E2 only (E3 uses no marker word); on 2026-10-29 it holds six entries: E1, E2, the Aer calibration snapshot, the assistant's two files (E7) and the Quantum AI agent (H3). The agent's entry went with the agent on 2026-10-30 (H15).

**Frontend guard** (vitest):
- every `NODE_CATALOG` entry has a `backendType`;
- every bundled example is executable and labelled "example".

**CI.** In Phase 1.5, `.github/workflows/ci.yml` ran the list below. On 2026-10-29 it has the jobs backend (these checks plus
doc tests, template metadata and the acceptance tests), platform (integration on Postgres, Redis, S3 and the compose
stack), security (pip-audit, npm audit, trivy), frontend, orbs (Playwright), production-gate, release-build, e2e
(production stack, axe), docs, and kubernetes (manual only). The Phase 1.5 list:
- `uv run pytest -m "not slow"`
- `export_schemas --check`
- `gen_docs --check`
- `check_mocks --check`
- `npm run type-check`
- `npm test`
- `biome lint`
- templates on Aer and PennyLane (acceptance criterion 3), added in M4

## What M1 changed (summary)

- **Deleted:** the QPU designer (≈17.7k lines, plus the three.js, katex and gsap dependencies), 16 mock nodes, 2 mock workflows, Bundles, fake Explorer data, fake files, the timer-driven run and results views, the canned chat, `serializeCrystal`.
- **Chrome:** only working controls remain: project menu, File menu, autosave state, Run, three rail panels (Project, Components, Files), sidebar New/Collapse, tab `+`, status-bar sidebar toggle and breadcrumb.
- **Projects:** "Name your project" replaces the chat. Projects were kept in this browser (`qstudio.projects.v1`); since Phase 1.9 they live on the backend (`/v1/projects`). Recent lists them with real edit times, Templates open the examples.
- **Honest data:** Runs shows this session's real runs ("No runs yet. Run your first workflow" otherwise); an example reads "example" until its graph or layout really changes.
- **Guards:** `NodeDefinition.backendType` is required, so a mock node can't be expressed; vitest asserts every catalogue node and every example is real; `scripts/check_mocks.py --check` runs in pytest and in `.github/workflows/ci.yml`.

## H. Re-run 2026-10-29 (Phases 1.8–1.12)

**Baseline:** `main` at `4ed4814` (Phase 1.11 merged with origin/main's Quantum AI Agent) plus the Phase 1.12 M1
changes. **Method:** `scripts/check_mocks.py --check`, `scripts/production_gate.py` (fresh production database, visible
strings of the build, no localhost in `dist`), the production-stack Playwright suite (`frontend/e2e-prod`, fresh account
+ axe), a read of the code merged since the last audit, and the M0 audit (`docs/release/PLAN_1_12.md` §3.3).

**Results:** `check_mocks`: no mock markers (6 allow-list entries, each with a reason). `production_gate`: `db: ok`,
`strings: ok`, `dist: ok`. `e2e-prod`: 19/19 (with the new agent test).

| # | Where | Finding | Action | Status |
|---|---|---|---|---|
| H1 | `backend/qstudio_api/qstudio_api/agent.py` (`/v1/agent/status`) | Always answered `available: true`, provider "Built-in Synthesizer" or "Groq LPU (Active)"; with no key it was not AI at all | Status says `mode: "templates"`, `available: false`, provider **"Templates (not AI)"**, with the reason; `enabled` follows `QSTUDIO_AGENT` | **done** (M1; `tests/unit/test_agent.py`) |
| H2 | `agent.py` `/v1/agent/generate` | Without a key it returned keyword-picked starter graphs as "Built-in Synthesizer"; when the AI call failed it silently substituted one; `summary.gates` invented `+6` per Grover node and `qubits` was at least 2 | Each response says `source: "ai"` or `"template"` and why (`note`); counts come from the graph, unknown ones are `null` ("—" in the panel) | **done** (M1) |
| H3 | `agent.py:349` (before M1) | The Groq URL was written `"op" + "enai"`, hiding the word from `check_mocks` (`ai-feature`) | Written plainly; allow-list entry with a reason; a test guards it | **done** (M1) |
| H4 | `agent.py` provider selection | An xAI (Grok) key was sent to Groq's endpoint and reported as "Groq LPU" | An `xai-` key is refused (never sent anywhere; status says why); a `gsk_` key under the Grok name is used for Groq | **done** (M1) |
| H5 | `agent.py` docstring, panel | "validated with the Q-Studio compiler" with nothing validating; the panel showed ticked "Computing gate operations / Validating compiler IR" while waiting | Drafts get the Build Factory's real check (`check`); the loading row says only what is happening | **done** (M1) |
| H6 | `frontend/src/components/agent/quantum-agent-panel.tsx` | "Groq LPU Active" shown whatever the server said; "Run" button only switched the view | Label from `/v1/agent/status`; button reads "Apply and open Run" | **done** (M1) |
| H7 | `quantum-agent-dialog.tsx` | Unreferenced (dead) component with the old labels | Deleted on 2026-10-30 with the rest of the agent (H15) | **done** |
| H8 | The panel itself | Opened by default for everyone, no flag, no tests | `QSTUDIO_AGENT` (on in the laptop profile, off with `QSTUDIO_ENV=production`); the panel and its run-bar toggle render only when the server says it is enabled; vitest + Playwright (prod stack, axe) | **done** (M1) |
| H9 | `.env.example`, `docker-compose.yml` | `IBM_QUANTUM_TOKEN`, `AWS_BRAKET_*`, `IONQ_API_KEY`, `RIGETTI_API_KEY`, `GEMINI_API_KEY` (and `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` outside `scripts/q_agent.py`) are read by no code | Marked "not read yet" in both files (not removed) | **done** (M1) |
| H10 | `scripts/q_agent.py` | A standalone CLI that calls OpenAI/Anthropic/Groq/xAI; `scripts/` is outside `check_mocks`' scan roots | Not part of the product or any image; listed here. Later (2026-11-01): deleted, Aiden is the only agent | **done** |
| H11 | `backend/qroq.api` | A committed Groq key (unused by any code) | Needs the user: revoke, then delete (KNOWN_ISSUES KI-SEC-1) | open (high) |
| H12 | Phase 1.8–1.11 screens (datasets, marketplace, artifacts, deployment platform) | No fake data found by the gate; the marketplace shows only the curated catalog (`_curated`); demo content exists only through `qstudio seed-dev`, which refuses `QSTUDIO_ENV=production` (`api/seed_dev.py:35`) | — | ok |
| H13 | `docs/deploy/quickstart.md`, `docs/guide/self-host.md` | Said the default is `QSTUDIO_AUTH=dev`; `.env.example` and compose default to `off` since origin/main `56fd1eb`/`32966a0` | Corrected | **done** (M1) |
| H14 | Little Fire under reduced motion | The sprite redrew every frame (and, with the app's reduced-motion CSS, started a transition each time), so the page never settled; this is what timed out the axe checks in CI | Still sprite under reduced motion, redrawn only when its expression changes (`packages/q-flamebot/src/react.tsx`) | **done** (M1) |
| H15 | H1–H8 | Two AI surfaces beside the canvas: the agent panel and Aiden | The agent was merged into Aiden (user decision 2026-10-30): `agent.py`, its routes, its flag and the panel are deleted. Aiden keeps H2's honest label: without a key it offers fixed starter workflows as "Templates (not AI)", each checked by the Build Factory (`backend/qstudio_api/qstudio_api/assistant/starters.py`, `tests/unit/test_assistant_starters.py`) | **done** |

