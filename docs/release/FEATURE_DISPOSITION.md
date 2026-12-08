# Feature disposition, Phase 2.5

Status: **first pass, for owner review; Close rows implemented on `rh-closures` (2026-11-09)**: a row marked
"Closed — commit …" is off by default in production, absent from navigation, settings, docs and CLI help, and
answered by its API with a typed 404; its tests are `tests/unit/test_closed_in_production.py` (API),
`tests/unit/test_cli_closed.py` (CLI), vitest `closed-areas.test.tsx` and `experimental.test.ts` (UI) and
`tests/unit/test_cloud_settings.py` (start-up refusals). Original status: Branch `release-hardening` (base `fe4b980`, not yet confirmed). Written 2026-11-09 from a read of the code, config, tests and docs. **No tests were run for this table**, so "tests" means tests that exist in the repository, not tests that are green. GitHub CI has been blocked by billing since 2026-10-30 (BUG_TRIAGE BT-05), so nothing from Phase 2.0 onward has been through CI.

Part A covers what users see (screens, controls, CLI). Part B covers what operators see (API routes, background work, integrations, middleware stages, content, flags). Each row says whether its status was **verified** (the code was read) or **assumed** (taken from test names or docs).

## Dispositions

| Disposition | Meaning | Rules |
|---|---|---|
| **Ship** | Complete, tested, documented, observable, secured, metered | Must meet the Definition of Done below |
| **Finish** | Small gap that fits this phase without redesign | Otherwise it becomes Close |
| **Close** | Not ready for production | Flag off by default, removed from navigation and docs ("not in this release"), the API answers a typed 404/501, the CLI hides it, a test proves no entry point is reachable; **the code stays** |
| **Remove** | Dead, duplicated or misleading | **Only with owner approval** |

**Definition of Done for Ship:** works end to end in the production-like profile and on staging; unit, integration and end-to-end tests; user and operator docs; structured logs, metrics and a runbook entry; clear failure messages; authorization enforced on the server; limits from config; metered in Batteries where relevant; accessible; no dead controls. Most rows marked Ship today meet the code and test parts but **not yet** staging, runbook and metrics; those are delivered by milestones M5 to M8 rather than per row.

## Summary

| | Part A: UI and CLI (99 rows) | Part B: backend and services | 
|---|---|---|
| Ship | 55 | 58 |
| Finish | 30 (most need only a UI test or a doc page) | 15 |
| Close | 4, plus 8 already off in production | 13 |
| Remove (needs approval) | 2: the always-disabled WebM export button; the unused plugin-slot registry | 3 options: in-Studio `/admin/orgs`, the Kubernetes instances stub, the legacy pipeline after 2.5 |

**Things the brief assumes that do not exist:** QEC, Node Forge (both were in the Phase 2.4 plan, which was never approved or built), an MCP server (Phase 2.0 decided against it), GPU workers, payments. They are recorded as missing, not built, since this phase adds no features.

**Most important calls for the owner:**
1. **Hardware loops:** a variational loop on IBM hardware is priced at 0 before it starts and has no cap while running (BT-01, P0). Proposal: fix it in M3; until then refuse loops on paid QPUs.
2. **In-Studio `/admin/orgs` routes** can change plans and batteries without the admin app's roles, four-eyes approval or audit log. Proposal: Close in production (keep for the laptop), Remove later with approval.
3. **Production identity mode:** the Railway file and production-like profile say `oidc`; Phase 2.2 chose hosted Supabase. One must be picked (Finish).
4. **Already off in production, proposed Close:** Storage/S3 gateway, Compute, Databases, Functions, the code sandbox, the Kubernetes drivers, the native Build Factory, Braket (a stub), SMTP alarm email (untested), ClamAV scanning, and 5 of the 6 multiphysics templates (experimental).
5. **Instances in production:** they work on local Docker; the Railway driver is tested only against fakes. Finish (verify on staging) or Close in production.
6. **Middleware:** S2, S3 and S5 never act on the templates (skipped in 50 of 50 runs). They ship as observe-only and the docs and UI must say so. S4 and S6 stay observe; nothing moves to enforce without approval.
7. **Home page:** two layouts (Classic and Start) with no test or doc; pick one and Close the other.
8. **Top up button** only says payments are off: replace it with a plain note (a dead control).

---

## Part A: UI and CLI

### A1. Sign-in and account

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Sign-in screen (Supabase, local accounts, OIDC token) | `components/auth/auth-screen.tsx`, `lib/auth.ts`, `lib/supabase.ts`, `App.tsx:59-65` | vitest `local-sign-in.test.tsx`, `supabase-session.test.ts`; backend `test_supabase_auth`, `test_accounts`, `test_security` | working, verified (shown for every mode except `off`, `App.tsx:59`) | Finish | No user guide page on signing in; only `guide/self-host.md` mentions it |
| Sign-in side animation | `components/auth/live-run.tsx` | none | working, verified: a looped run with pre-sampled counts (`live-run.tsx` header), not labelled as an illustration | Finish | Label it "illustration" so it cannot be read as a real run |
| Two-step sign-in (TOTP), Account → Security… | `components/auth/security-dialog.tsx`, menu at `studio-top-bar.tsx:791` (Supabase only) | backend `test_supabase_auth` (aal2), `test_admin_contract`; no UI test | working, verified gating; flow assumed | Finish | No UI test, no guide doc (A18 partial) |
| CLI approval page `/cli/approve?code=` | `components/auth/cli-approve.tsx`, `App.tsx:89` | backend `test_cli_auth`; no UI test | working (backend verified by tests; UI assumed) | Finish | Add a UI test |
| Organisation switch (account menu) | `studio-top-bar.tsx:722-728` | backend `test_accounts`; no UI test | working, assumed | Finish | No UI test, no guide doc |
| New team or class… | `studio-top-bar.tsx:788` | backend `test_accounts`; no UI test | working, assumed | Finish | No guide doc (only in `STATE_OF_THE_PLATFORM.md`) |
| Theme (system/light/dark) | `hooks/use-theme.ts`, `lib/theme.ts`, `studio-top-bar.tsx:732-746` | `theme-tokens.test.ts` | working | Ship | Tested, `guide/projects.md` |
| Photosensitive-safe animation | `lib/photosafe.ts`, `studio-top-bar.tsx:749-760` | `flamebot.test.ts`, `q-orbs.spec.ts` (reduced motion) | working | Ship | Tested, documented (`guide/running.md`, `projects.md`) |
| Sign out | `studio-top-bar.tsx:796` | assumed via `local-sign-in.test.tsx` | working, assumed | Ship | Trivial |

### A2. Home, projects, links

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Welcome screen (Create project, Ask Aiden, recent projects, Retry, Docs link) | `components/welcome/welcome-screen.tsx` | e2e-prod `a11y.spec.ts`, `fresh-account.spec.ts`; e2e `create-project.spec.ts` | working, verified | Ship | Tested, `guide/getting-started.md` |
| Home layout switch "Start" / "Classic" (Start shows templates on the home page) | `welcome-screen.tsx:17-75, 284, 301`; `start-templates.tsx`, `template-preview.tsx` | none | working, verified; two layouts, Classic is default | Close | Two home pages for one job, no test, no doc. Owner picks one; hide the other |
| Create project screen (name, free name check, mascot, pixel ships) | `create-project-screen.tsx`, `create-mascot.tsx`, `pixel-fleet.tsx` | `create-project.spec.ts`, `create-mascot.test.ts`, `free-name.test.ts`, `a11y.spec.ts` | working | Ship | Tested, `guide/projects.md` |
| Project menu: switch, new, rename, close, delete | `studio-top-bar.tsx:155-196` | backend `test_projects`; e2e-prod `run-options.spec.ts` (trash) | working | Ship | `guide/projects.md` |
| Project Trash (restore) | `studio/project-trash-dialog.tsx` | `run-options.spec.ts` ("a deleted project comes back from the Trash"), `test_projects` | working | Ship | Tested and documented |
| Shared link page `?share=` (read-only view, Fork) | `welcome/share-screen.tsx`, `App.tsx:93-107` | backend share tests in `test_accounts`, `test_security`; no UI test | working, assumed | Finish | Add a UI test; doc is `guide/sharing.md` |
| Run page link `/runs/<id>` | `lib/run-route.ts`, `App.tsx:149-163` | `run-page.spec.ts`, `run-route.test.ts` | working | Ship | Tested |
| Legacy triage dialog (old browser projects moved to the platform) | `studio/triage-dialog.tsx`, `lib/legacy-import.ts` | `legacy-import.test.ts` | working | Ship | One-time migration; consider Remove in a later phase once no browser copies remain |

### A3. Workspace shell

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Activity rail (Project, Components, Files, Datasets + Marketplace, Artifacts, Deployments buttons) | `studio/studio-rail.tsx:18-24` | e2e `view-switch.spec.ts`, e2e-prod `notebook-matrix.spec.ts` (indirect) | working, verified | Finish | `guide/tour.md:19` says "three panels"; the rail has four panels and three page buttons. Fix the doc |
| Project panel (workflows, folders, synced files, components, recent runs) | `studio/project-navigator.tsx`, `workflow-list.tsx`, `recent-runs.tsx` | `sidebar-parts.test.tsx`, `history.test.ts` | working | Ship | `guide/projects.md` |
| Components panel and My library (composites) | `studio/component-palette.tsx`, `component-detail.tsx` | `composite.test.ts`; backend `test_composites` | working | Ship | `guide/canvas.md`, `composites.md`, `sharing.md` |
| Files panel (each workflow as read-only `.qstudio.json`) | `studio/studio-file-tree.tsx`, `studio-editor.tsx` (read-only, verified line 20) | none found | working, verified | Finish | No test. Same name as the notebook's "Files" panel (uploads), which confuses. Rename or document; it duplicates File → Save to file (Remove candidate only if owner agrees) |
| Tab bar, status bar (toggle sidebar), save-state indicator, conflict notice | `studio-tab-bar.tsx`, `studio-status-bar.tsx`, `studio-shell.tsx:86` | assumed via e2e | working, assumed | Ship | Core shell |
| Command palette (Mod+K) | `studio/command-palette.tsx`, `lib/commands.tsx`, commands at `studio-shell.tsx:454-552` | none found | working, verified | Finish | No test; documented in `guide/code-view.md`, `templates.md` |
| Templates gallery (File → Browse templates) | `templates/templates-gallery.tsx` | backend `test_templates`, `test_template_metadata`; no UI test | working, assumed | Finish | Add a UI test; doc `guide/templates.md` |
| File menu: New, Open file, Save to file, Duplicate, Rename, Delete (with Undo) | `studio-top-bar.tsx:393-421`, `studio-shell.tsx:99` | `workflow-file.test.ts`, `workflow-draft.test.ts`, `legacy-import.test.ts` | working | Ship | `guide/projects.md` |
| Export (graph YAML, Qiskit, PennyLane, OpenQASM 3, Jupyter) | `studio-top-bar.tsx:66-71, 427-433` | backend `test_export` | working, assumed | Ship | `guide/code-view.md`, `sharing.md` |
| Share link… (File menu) | `studio-top-bar.tsx:423` | backend only (see share row) | working, assumed | Finish | Same gap as the share page |
| Gift card (a gift of batteries arriving) | `batteries/gift-card.tsx` | backend `test_batteries`; no UI test | working, assumed | Finish | Add a UI test; doc `guide/batteries.md` |

### A4. Workflow editor

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Flow canvas (nodes, edges, node and edge inspectors, node style) | `components/flow/*` | `param-value.test.ts`, `ports.test.ts`, `notebook-graph.test.ts`, e2e `view-switch.spec.ts` | working | Ship | `guide/canvas.md` |
| Flow / Code view switch | `workflow/view-switch.tsx` | `view-switch.spec.ts` | working | Ship | Tested |
| Code view (notebook: toolbar, cells, outline, connections bar, node picker, shortcuts, interact panel, output) | `components/notebook/*` | e2e-prod `notebook-matrix.spec.ts` (fails if a `data-control` is untested, `e2e-prod/controls.ts`); ~15 `notebook-*.test.ts` | working | Ship | Best-covered area; `guide/code-view.md` |
| Notebook rail: Find and replace, Snippets, Variables, Secrets, Files, Data | `notebook/rail/*` | `notebook-matrix.spec.ts` (one test each), `notebook-find.test.ts` | working | Ship | `guide/code-view.md` |
| Circuit composer | `components/composer/*` | `circuit-model.test.ts` | working, assumed for UI | Ship | `guide/composer.md`; model tested, no UI-level test (small risk) |
| Block code panes (Flow view) | `workflow/block-code-panes.tsx` | none found | working, assumed | Finish | No test |
| Run bar: Run/Stop (Mod+Enter), Build chip, Results, History, Fidelity target, Compiler chip, Cost chip, overflow menu | `workflow/run-bar.tsx` | `run-page.spec.ts`, `run-options.spec.ts`, `stage-stepper.test.tsx` | working | Ship | `guide/running.md` |
| Checks report, "Choose another backend", "Add secret" fixes | `workflow/checks-report.tsx` | `run-options.spec.ts` | working | Ship | Tested |
| Run view (live run, stage stepper, loop progress, engine plan, run preview) | `workflow/workflow-live-run-view.tsx` and parts | `run-page.spec.ts`, `stage-stepper.test.tsx`, `progress.test.ts`, `run-pulse.test.ts` | working | Ship | `guide/running.md` |
| Backend panel: real quantum computers (IBM, Braket) | `workflow/backend-panel.tsx` | `backend-panel.test.tsx`, `run-options.spec.ts`; backend `test_qpu_adapters` (fake backends only) | partial: shown only when configured (verified line 61); never run on live hardware (A10); IBM priced since 2026-11-02 (`config/batteries.yaml`), Braket unpriced | Braket: **Closed — commit 4c85fd7** (listed nowhere). IBM: Close (owner decides) | Keep IBM off unless configured, label "not verified on live hardware". Owner decides |
| Aiden offer on the Run page | `workflow/aiden-offer.tsx` | `aiden-offer.test.tsx`, `run-page.spec.ts` | working | Ship | Tested |
| Middleware panels (Spec, Stage details, Provenance, Device profiles) | `components/middleware/*`, used in `workflow-live-run-view.tsx:459-519` | `middleware-panels.test.tsx`; backend `test_specs_api`, `test_provenance_api`, `test_device_profiles`, `test_middleware_*` | working; most stages in observe mode (`docs/phase2_4/MERGE_READINESS.md`) | Finish | No user guide page (only `docs/middleware/DEVICE_PROFILES.md`) |
| Circuit sweep panel and sweep results | `workflow/sweep-panel.tsx`, `sweep-results.tsx` | `sweep-panel.test.ts`; backend `test_sweeps`, `test_classical_sweep` | working | Ship | `guide/sweeps.md` |
| Data sweep (dataset version × split seed) | `workflow/data-sweep.tsx` | backend `test_dataset_nodes`; no UI test | working, assumed | Finish | Add a UI test; doc `guide/datasets.md` |
| Results view | `workflow/workflow-live-results-view.tsx` | `simulation-auto-open.spec.ts`, `simulation-auto-open.test.tsx` | working | Ship | `guide/running.md` |
| History view | `workflow/run-history-view.tsx` | `history.test.ts` | working | Ship | `guide/history.md` |
| Compare view (backends side by side) | `workflow/compare-view.tsx` (`api.compare`) | backend compare tests in `test_runs`, `test_compilers`; no UI test | working, assumed | Finish | Add a UI test |
| Compilers view | `workflow/compilers-view.tsx` | backend `test_compilers`; no UI test | working, assumed | Finish | Add a UI test; doc `guide/compilers.md` |
| Debug view (statevector step-through, ≤20 qubits) | `workflow/debug-view.tsx` (`POST /graphs/debug`) | backend `test_runs` (assumed); no UI test | working, assumed | Finish | Add a UI test; only a mention in `guide/running.md` |
| Verify dialog | `workflow/verify-dialog.tsx` | backend `test_verify`; no UI test | working, assumed | Finish | Add a UI test; doc `guide/verify.md` |
| Artifacts (editor view and page) | `components/artifacts/*` | `notebook-matrix.spec.ts` ("save as artifact lists it"); backend `test_artifacts` | working | Ship | `guide/artifacts.md` |

### A5. Simulation and scenario

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Simulation window (playback, fields, probe, 3D, export npz/CSV/VTI) | `components/simulation/*`, `packages/q-sim-render` | `simulation-window.spec.ts`, `simulation-3d.spec.ts`, `sim-render.spec.ts`, `simulation-view.test.tsx`, `sim-render*.test.ts` | working | Ship | Documented (`guide/artifacts.md`, `reference/nodes.md`) |
| WebM export button | `simulation/simulation-view.tsx:1582-1589` | none | **dead control**: `disabled` always; server answers 501 (X18) | Remove (needs owner approval) | Never usable this release; the tooltip is honest but the button is noise |
| Scenario builder (window and notebook cell) | `components/scenario/*` | `scenario-builder.spec.ts`, `scenario-builder.test.tsx`, `scenario-model.test.ts` | working | Ship | `guide/heater-placement.md`, `code-first.md` |

### A6. Data and marketplace

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Datasets panel and dataset page (resumable upload, versions, params) | `components/datasets/*`, `lib/datasets/upload.ts` | `datasets-upload.test.ts`, `notebook-matrix.spec.ts` (upload); backend `test_datasets` | working | Ship | `guide/datasets.md`. Uploads not ClamAV-scanned in production (F12) |
| Data viewer (sort on server) | `data/data-viewer.tsx` | `notebook-matrix.spec.ts` | working | Ship | Tested |
| Marketplace (browse, listing page, use in workflow, publish, new version) | `components/marketplace/*` | `run-options.spec.ts`, `fresh-account.spec.ts`, `a11y.spec.ts`; backend `test_marketplace`, `test_marketplace_datasets` | working | Ship | `guide/marketplace.md`. Seed licences need legal review (A25) |
| Marketplace admin queue (reports, takedown) | `marketplace/admin-queue.tsx` | backend `test_marketplace`; no UI test | working, assumed | Finish | Add a UI test |

### A7. Aiden (assistant)

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Chat screen (from home) and build handoff | `chat/chat-screen.tsx`, `App.tsx:207-230` | `message-list.test.tsx`, `starter-templates.test.tsx`, `assistant-v2.test.ts`, `assistant-math.test.ts`; backend `test_assistant_*`, `test_aiden_*` | working with `GROQ_API_KEY`; without it, says so and offers "Templates (not AI)" (verified `chat-screen.tsx:239`) | Ship as **Beta** (label: commit 8a583af; capabilities: owner question, `AIDEN_CAPABILITIES.md`) | `guide/assistant.md`. KI-SEC-1 (old key in history) is separate |
| Assistant side panel (Mod+I) | `chat/assistant-panel.tsx` | same as above | working (verified `assistant-panel.tsx:392`) | Ship | Same |
| Chats menu and Notes dialog (memory) | `chat/chat-memory.tsx` | backend `test_aiden_memory`; no UI test | working, assumed | Finish | Add a UI test |
| Dress Aiden (bot customizer, saved in the browser) | `chat/bot-customizer.tsx`, `lib/cosmetics.ts` | none | working, assumed | Close | No test, no doc, cosmetic. Hide for the release unless owner wants it |
| Aiden settings page | `aiden/aiden-settings-page.tsx` | `aiden-settings-page.test.tsx` | working | Ship | `guide/assistant.md` |
| Little Fire mascot | `packages/q-flamebot`, `mascot/*` | `flamebot.spec.ts`, `flamebot.test.ts`, `fire-anime.test.ts` | working; no frame budget (KI-PERF-1, F15); design approval open (A26) | Finish | Frame budget test; owner approval |

### A8. Deployments (platform area)

Production profile turns `storage`, `functions`, `databases`, `compute` off (`FEATURE_FLAGS.md` §1). Since
`ad660eb` their pages are left out of the navigation (and the Create menu) when the server says off; their calls
get 404 `not_enabled`.

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Deploy button, Deploy as instance, instance page, health panel | `studio-top-bar.tsx:253`, `deploy/*`, `platform/overview-page.tsx` | e2e `deployment-area.spec.ts`; backend `test_instances`, `test_deploy_m0`, `test_railway_driver`; integration `test_deploy` | working on a laptop; the Railway driver is unverified live | Ship laptop / **Closed in production — commits 4c85fd7, ad660eb** | `QSTUDIO_INSTANCES` off by default in production: opens only after `verify-deploy` passes on staging with the railway driver |
| Overview, board, Create menu, plan/apply/export | `platform/overview-page.tsx`, `board.tsx`, `create-menu.tsx` | `board-and-create.test.tsx`, `deployment-area.spec.ts` | working | Ship | Create menu items of off kinds stay selectable (labelled, `create-menu.tsx:500-511`); server refuses. Acceptable |
| Services (Compute: services, volumes, jobs) | `platform/services-page.tsx` | `services-page.test.tsx`; backend `test_compute_*` | laptop working; flag-off in production; `platform-area.tsx` mapped no flag for Services (fixed) | Ship laptop / **Closed in production — commits 4c85fd7, ad660eb** | `Services: "compute"` added; the section is left out while Compute and instances are both off |
| Functions | `platform/functions-page.tsx` | `functions-page.test.tsx`; backend `test_functions_*` | laptop working; flag-off in production | Ship laptop / **Closed in production — commits 4c85fd7, ad660eb** | F04; left out of the navigation when off |
| Databases | `platform/databases-page.tsx`, `databases-console.tsx` | `databases-page.test.tsx`; backend `test_databases_*` | same | Ship laptop / **Closed in production — commits 4c85fd7, ad660eb** | F04 |
| Storage | `platform/storage-*.tsx` | `storage-page.test.tsx`; backend `test_storage_*` | same; S3 gaps KI-S3-1..5 | Ship laptop / **Closed in production — commits 4c85fd7, ad660eb** | F05 |
| Monitor (metrics, logs, traces, alarms, dashboards) | `platform/monitor-*.tsx` | `monitor-page.test.tsx`; backend `test_monitor_*` | working; on in production, not yet run on Railway (X15) | Ship | Caveat X15 in release notes |
| Networking (public exposure locked) | `platform/networking-page.tsx` | `support-pages.test.tsx`, `deployment-area.spec.ts` | working | Ship | Lock is A46 |
| Variables & Secrets, API keys | `platform/variables-page.tsx` | `support-pages.test.tsx` | working | Ship | Tested |
| Usage | `platform/usage-page.tsx` | `support-pages.test.tsx` | working | Ship | Tested |
| Docs links | `platform/docs-page.tsx` | `deployment-area.spec.ts` (links exist) | working | Ship | Tested |

### A9. Batteries and plans

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Battery widget and Batteries page (usage chart, cells, beta price note) | `components/batteries/*` | `battery-cells.test.tsx`, `beta-price.test.tsx`, `batteries.test.ts`; backend `test_batteries`, `test_billing_beta` | working; prices are placeholders (A22) | Ship | `guide/batteries.md` |
| "Top up" button | `batteries/batteries-page.tsx:130-138` | none | **fake control**: it only toggles the line "Payments are not enabled" (honest, but a button that does nothing) | Close | Replace with a static note until payments exist (A20, A21) |
| Plans and perks page, Change plan (admin assigns; others "ask an admin") | `batteries/plans-page.tsx`, `change-plan.tsx:210-255` | backend `test_batteries`, `test_billing_beta`; no UI test | working, verified honest text for non-admins | Finish | Add a UI test |

### A10. Extension points

| Capability | Where | Tests | Status (evidence) | Disposition | Reason |
|---|---|---|---|---|---|
| Plugin slots (`PluginSlot`, `registerPlugin`) | `frontend/src/plugins/registry.tsx`, `plugins/README.md` | `orb-state.test.ts:12` (asserts nothing is registered) | **dead code**: `PluginSlot` is rendered nowhere and nothing registers (verified by search) | Remove (needs owner approval) | Not user-visible; README says "no AI features in Phase 1.6", out of date |

---

### A11. CLI (`qstudio`)

All commands below call real API endpoints or real modules. I found **no stub commands** (verified by reading
`main.py` and the command list of each module; bodies of `storage.py`, `databases.py`, `functions.py`,
`compute.py` read in part, rest assumed). Reference doc for every command: `docs/reference/cli.md`.
"Doc tests" = samples run by `scripts/doc_tests.py` (stack mode needs a running platform).

| Command(s) | Where | Tests | Status | Disposition | Reason |
|---|---|---|---|---|---|
| `login`, `logout` (device flow, keychain) | `main.py:141-230`, `credentials.py` | `test_cli_auth`; integration `test_deploy`; doc tests | working | Ship | |
| `deploy`, `instances ls/rm`, `logs`, `rollback`, `keys create/ls/revoke`, `env set/ls/unset` | `main.py:232-580` | `test_instances` (CliRunner), integration `test_deploy` | working on a laptop | Ship laptop / **Closed in production — commit 086e1e7** (left out of `--help`; with `promote`, `templates`, `sizes`, `doctor`) | Instances are closed in production |
| `promote` | `main.py:490` | API in `test_deploy`; CLI only via doc test (`tutorials/promote-staging.md`) | working | Ship | |
| `keys rotate` | `main.py:518` | `test_secret_key_rotation` | working | Ship | |
| `serve` | `main.py:287` | none (doc sample skipped in `guide/deploy.md:44`) | working, assumed | Finish | Add a smoke test (import and `--help`) |
| `doctor`, `doctor --cloud` | `main.py:304-377` | `test_cloud_doctor`; doc tests offline | working | Ship | |
| `migrate` | `main.py:380` | `test_cloud_migrate`, `test_cloud_doctor` | working; no pre-migration backup (KI-DB-3, X06) | Ship | Known issue already documented |
| `admin-contract` | `main.py:390` | `test_admin_contract` | working (operator only) | Ship | |
| `seed-dev` | `main.py:400` | `test_seed_dev` | working (refused in production) | Ship | Dev only |
| `templates` | `main.py:410` | doc test | working | Ship | |
| `sizes` | `main.py:417` | none | working, assumed | Finish | Add a test |
| `plan`, `apply`, `export` | `main.py:608-650` | `test_platform_api` (plan, apply); doc tests (`export`) | working | Ship | |
| `validate`, `build`, `run`, `verify`, `sync` | `local.py` | `test_code_first` | working | Ship | `guide/code-first.md` |
| `dataset upload/list/pull` | `data.py:69-160` | none (`guide/datasets.md` is not in the doc-test list) | working, assumed | Finish | Add CLI tests or doc-test the samples |
| `artifacts list/get/lineage` | `data.py:170-229` | none (`guide/artifacts.md` not doc-tested) | working, assumed | Finish | Same |
| `storage mb/ls/cp/rm/presign` | `storage.py:64-180` | doc tests stack (`deploy/guides/storage.md`); backend storage tests | laptop working; flag-off in production | Ship laptop / **Closed in production — commit 086e1e7** | |
| `storage migrate-objects` | `storage.py:183` | none | working, assumed | Finish | Operator tool with no test |
| `db create/ls/show/connect-string/backup/backups/restore/sql/rm` | `databases.py` | `test_databases_api` (`db rm`); doc tests stack | laptop working; flag-off in production | Ship laptop / **Closed in production — commit 086e1e7** | |
| `fn deploy/ls/show/invoke/logs/invocations/versions/alias/triggers/dlq/rm` | `functions.py` | `test_functions_api` (deploy, invoke, rm); doc tests stack | laptop working; flag-off in production | Ship laptop / **Closed in production — commit 086e1e7** | |
| `service *`, `job *` | `compute.py:72-305` | `test_compute_api` (`service show`); doc tests stack (`guides/compute.md`) | laptop working; flag-off in production | Ship laptop / **Closed in production — commit 086e1e7** | |
| `volume ls/create/resize/snapshot/snapshots/restore/rm` | `compute.py:191-248` | `test_compute_api` (`volume rm` only) | laptop working, assumed; flag-off in production | Finish on laptop / **Closed in production — commit 086e1e7** | Only `rm` is tested; no doc sample |
| `exec` | `compute.py:322` | `test_compute_api` (`exec_url`) | laptop working; flag-off in production | Ship laptop / **Closed in production — commit 086e1e7** | |
| `monitor status/metrics/logs/traces`, `monitor alarms ls/create/history/secret`, `monitor uptime ls/create` | `monitor.py` | `test_monitor_api` (CliRunner, all of them) | working | Ship | |

---

### A12. Dead or fake controls found

| File:line | What | Proposed |
|---|---|---|
| `frontend/src/components/simulation/simulation-view.tsx:1582-1589` | "WebM" export button, always `disabled` (server 501, X18) | Remove (needs owner approval) |
| `frontend/src/components/batteries/batteries-page.tsx:130-138` | "Top up" button only reveals "Payments are not enabled" | **Done — Phase 2.5 M9 (`rh-polish`)**: a static note, no button |
| `frontend/src/plugins/registry.tsx` (whole file) | `PluginSlot` never rendered, nothing registered; only a test imports it (`lib/__tests__/orb-state.test.ts:12`) | Remove (needs owner approval) |
| `frontend/src/components/platform/platform-area.tsx:52-57` | Services has no flag entry, so it shows no "off" badge in production although Compute is off | **Done — commit ad660eb**: `Services: "compute"`; off sections are left out |
| `frontend/src/components/platform/create-menu.tsx:500-511` | Items of off kinds stay clickable (labelled "turned off on this server"); the dialog opens and the server refuses | **Done — commit ad660eb**: off kinds are not offered |
| `frontend/src/components/auth/live-run.tsx` | Looped "run" with pre-sampled counts, not labelled as an illustration | Finish: label it |
| `frontend/src/components/welcome/welcome-screen.tsx:44-75, 284` | Second home layout ("Start") beside "Classic": duplicate entry point | Close (owner picks one) |

Checked and **not** dead (intentional): `platform/board.tsx:200,278` (`onNodeClick={noop}` keeps nodes clickable;
the node's own button opens it), `notebook/code-cell.tsx:363` (fixed Progress area), `flow/node-style.tsx:30`
(default context), `chat/chat-input.tsx:156-160` (disabled only when the assistant is off, with a reason).

### A13. Doc drift noticed (for the docs owner)

- `docs/guide/tour.md:19` says the left rail has three panels; it has four (Project, Components, Files, Datasets)
  plus Marketplace, Artifacts and Deployments buttons.
- Two different panels are called "Files": the rail's (read-only workflow JSON) and the notebook rail's (uploads).
- Fixed in Phase 2.5 M1 (BT-08): `NOT_COVERED_REGISTER.md` X10 and `KNOWN_ISSUES.md` KI-BILL-1 said charging was
  off while `FEATURE_FLAGS.md` §4 said `billing.charge` is true since 2026-11-06; they now agree
  (`tests/unit/test_billing_docs.py`). The UI handles both (`batteries/beta-price.tsx:10-12`).
- `frontend/src/plugins/README.md` still talks about Phase 1.6 and "no AI features".
- No user guide page for: sign-in and two-step sign-in, teams/organisations, middleware panels, Debug view.

### A14. Counts

One row can cover several controls or commands (for example one CLI row covers all `db` subcommands).

| Disposition | UI rows | CLI rows | Total |
|---|---|---|---|
| Ship | 43 | 12 | 55 |
| Finish | 24 (incl. Services badge) | 6 | 30 |
| Close | 4 | 0 | 4 |
| Remove (needs owner approval) | 2 | 0 | 2 |
| Ship on laptop / Close in production (already flagged off) | 3 | 5 | 8 |
| **Rows** | **76** | **23** | **99** |


---

## Part B: backend, services, integrations, content

### B1. API routes, by router module

There are about 450 route handlers in total. Counts come from decorators per file (verified with grep).

| Capability | Where | Tests | Status | Disposition | Reason |
|---|---|---|---|---|---|
| Graph tooling: `/nodes`, `/ports/compat`, `/graphs/validate|build|compile|estimate|preview|debug|node-code|compile/compare`, `/compilers`, `/nodes/code`, `/nodes/parse`, `/nodes/data-loader/preview` | `main.py` | test_api, test_build, test_compilers, test_code_first, test_ports | working (verified routes exist; tests assumed) | Ship | Core canvas path. The cloud smoke builds and runs through it. |
| Runs: `POST/GET /runs`, `/runs/{id}`, rerun, cancel, stale, diff, `sweep.{fmt}`, `/graphs/sweep/estimate`, `/runs/data-sweep`, `/compare` | `main.py`, `run_stages.py`, `pipeline.py` | test_runs, test_pipeline, test_sweeps, test_cloud_smoke | working | Ship | Run path covered end to end on the production-like profile. |
| Run pause and resume | `main.py:1282-1298` | test_loops (assumed) | working on laptop; not in the cloud smoke | Finish | Add one pause/resume step to the cloud smoke, because Redis workers handle it differently. |
| WS `/runs/{id}/log` (live run events) | `main.py:1460` | test_ws_tickets | working | Ship | WebSocket tickets are tested. The Redis stream relay is used in cloud mode. |
| SSE `GET /events` (org change stream) | `events.py`, `main.py:1018` | test_events (fingerprint logic only) | partial: the stream itself is untested | Finish | Add one test that opens the stream. |
| Workflow files: `/workflows` CRUD and WS `/workflows/{id}/watch` | `main.py:2130-2179`, `workflows.py` | test_code_first and others (assumed) | working; the watch polls the database every 0.5 s per socket | Ship | Note the polling cost in the docs. |
| Code import: `/qasm/parse`, `/circuits/import` (static, never runs code) | `qasm.py`, `importers.py` | test_importers, test_pennylane | working | Ship | The parser never runs user code. |
| Code-import sandbox: `GET /sandbox` and running Qiskit code in a container | `sandbox.py` | test_sandbox (9) | flag-off in production (`QSTUDIO_SANDBOX=off` is required) | **Closed — commit 4c85fd7** | It needs the Docker socket. `GET /sandbox` and sandbox imports answer 404 `not_in_this_release` in production. |
| Session and accounts: `/auth/config`, `/auth/ws-ticket`, `/me/auth-refresh`, `/auth/sign-out-everywhere`, `/me`, `/me/profile`, `/orgs`, members | `main.py`, `auth.py`, `supabase_auth.py` | test_accounts, test_security, test_supabase_auth, e2e_supabase/test_hosted_login (network) | working with oidc on the production-like profile; Supabase only in unit tests and a manual e2e | Finish | Production should use Supabase (Phase 2.2 decision), but the Railway file and the production-like profile still say `oidc`. See section 7. |
| `/auth/dev/login` | `main.py:1636` | many tests | working; 404 unless `QSTUDIO_AUTH=dev` (verified) | Ship | It is development only and guarded. |
| CLI sign-in: device flow and personal access tokens (8 routes) | `cli_auth.py` | test_cli_auth | working in unit tests; not in the cloud smoke | Finish | Add a device-flow step to the cloud smoke. |
| Subroutine library and Verify: `/library*`, `/verify`, `/verify/status` | `library.py`, `verify.py` | test_verify, test_api | working | Ship | |
| Share links and fork: `/shares*` | `shares.py` | test_api, test_security | working | Ship | |
| Export to Qiskit, PennyLane, QASM and notebook: `/graphs/export` | `export.py` | test_export, test_notebook | working | Ship | |
| Org secrets: `/secrets*` (write-only, AES-GCM) | `vault.py` | test_security, test_secret_key_rotation | working | Ship | KI-SEC-3 is low risk and documented. |
| Batteries (user side): `/batteries`, config, ledger, usage, budgets, gifts, boosts, `/orgs/{id}/boosts` | `batteries.py`, `main.py:1953-2050` | test_batteries (21), test_billing_beta (10), test_sim_plan_limits | working; charging has been on since 2026-11-06; there is no payment processor (verified: no Stripe or similar) | Ship | Beta prices only. Plans are assigned by staff. |
| In-Studio platform admin: `/admin/orgs`, `/admin/orgs/{id}/plan`, `/admin/orgs/{id}/grant` (`QSTUDIO_ADMINS`) | `main.py:2055-2100`; used by `frontend/src/lib/api/client.ts:1819` | test_batteries (assumed) | working, but it duplicates the admin app without its audit log, roles or four-eyes approval | Close (or Remove, **needs owner approval**) | It is a second path that can change plans and batteries without the admin app's controls. |
| `/v1/storage` (what a workspace stores) | `main.py:326` | 1 test file | working | Ship | |
| Backends: `/backends`, `/v1/backends/available` | `main.py` | test_backends_available | working; Braket is listed as unavailable | Ship | Braket is handled in section 3. |
| Health: `/health`, `/healthz`, `/readyz`; scheduler `/healthz` and `/readyz` | `main.py`, `scheduler.py`, `lifecycle.py` | test_cloud_smoke, test_cloud_lifecycle | working | Ship | |
| Workflow specs (5 routes) | `specs.py` | test_specs_api, test_spec_engine | working | Ship | |
| Provenance bundles (4 routes) | `provenance_api.py` | test_provenance_api, test_provenance | working | Ship | |
| Device profiles (5 routes) | `profiles_api.py` | test_profiles_api, test_device_profiles, test_drift_injection | working on recorded IBM fixtures only | Ship | Snapshots are real or absent; nothing is interpolated. |
| Snippets (3 routes, 8 shipped) | `snippets.py`, `templates/snippets` | test_api (assumed) | working | Ship | |
| Simulation frames (5 routes) | `frames.py` | test_frames, test_template_frames | working | Ship | |
| Multiphysics scenarios (4 routes) | `multiphysics.py` | test_multiphysics_api | working | Ship | The physics templates themselves are in section 5. |
| Projects, folders, Trash, user settings (23 routes) | `projects/api.py` | test_projects | working; the cloud smoke creates a project | Ship | |
| Datasets, uploads, signed blobs (19 routes) | `datasets/api.py`, `blobs.py` | test_datasets, test_dataset_nodes, test_file_formats | working; ClamAV off, so uploads are not malware-scanned (register) | Ship | The ClamAV gap is in the register. |
| Artifacts and retention (18 routes) | `artifacts/api.py` | test_artifacts, test_cloud_smoke | working; the model's "deploy as predictor" route depends on instances | Ship, except deploy-predictor: **Closed in production — commit 4c85fd7** | Answers 404 `not_in_this_release` while instances are closed. |
| Dataset Marketplace (17 routes) and catalog seed | `marketplace/` | test_marketplace, test_marketplace_datasets | working | Ship | |
| Aiden chat (9 routes, SSE chat stream) | `assistant/api.py` | test_assistant_api, test_assistant_v2, test_assistant_starters, test_assistant_think, test_aiden_approvals | working with `GROQ_API_KEY`; without it, starters labelled "Templates (not AI)". Phase 2.5 M4: runs Aiden offers start only from the person's **Run it** press (`approve`, recorded in `aiden_approvals`); a typed yes starts nothing | Finish | See Groq in section 3. UX change: every Aiden run needs a click. |
| Aiden settings, memory, usage (6) and proposals (6) | `aiden/api.py`, `aiden/proposals_api.py` | test_aiden_* (14 files) | working in unit tests; live evals need a key | Finish | Same gap as above. |
| Instances: control plane (37 routes), gateway `/i/<id>/` and `<id>.localhost`, deployed runtime API `/v1/run`, `/v1/jobs*`, SSE `/v1/jobs/{id}/events` | `instances/` | test_instances (23), test_deploy_m0, test_railway_driver (38), test_railway_ops (43); integration test_deploy, test_deploy_smoke, test_railway_live (network) | partial: works on the laptop (local-docker); Railway is tested only with fakes here | **Closed in production — commit 4c85fd7** (`QSTUDIO_INSTANCES` off by default; local-docker refused) | Opens only after `verify-deploy` passes on staging with the railway driver (one recorded `test_railway_live` pass). |
| Platform core `/v1/platform` (projects, environments, keys, events, IaC; 18 routes) | `platform/api.py` | test_platform_api, test_platform_core, test_platform_events_keys | working; it is the base for Monitor | Ship | |
| Storage service: buckets (21 routes) and S3 gateway `/s3/...` | `platform/services/storage/` | 35 unit, 49 integration, ceph s3-tests | flag-off in production (`features.storage: false`; 404 `not_enabled`, `/s3` gives 503) | **Closed — commit 4c85fd7** | Every route answers first; production refuses turning it on. KI-S3-1..5 are open. |
| Compute: services, volumes, jobs, exec WebSocket (25 routes) | `platform/services/compute/` | 61 unit, 5 Docker integration | flag-off in production (needs the Docker socket) | **Closed — commit 4c85fd7** | Every route answers first; production refuses turning it on. |
| Databases (38 routes, console WebSocket) | `platform/services/databases/` | 39 unit, 6 Docker integration | flag-off in production | **Closed — commit 4c85fd7** | Every route answers first; production refuses turning it on. |
| Functions: bundles, invoke, triggers, DLQ (24 routes) | `platform/services/functions/` | 50 unit, 14 Docker integration | flag-off in production; KI-FN-1 flake | **Closed — commit 4c85fd7** | Every route answers first; production refuses turning it on. |
| Monitor: metrics, logs, traces, alarms, uptime (18 routes, SSE) | `platform/services/monitor/` | 58 unit, test_monitor_stack, test_cloud_smoke | working on the production-like profile; not yet run on Railway (X15) | Ship | Its email alarm action is untested (section 3). |

### B2. Background work

| Capability | Where | Tests | Status | Disposition | Reason |
|---|---|---|---|---|---|
| Process roles `all`, `api`, `scheduler`, `worker`; draining | `lifecycle.py`, `start.py`, `scheduler.py` | test_cloud_lifecycle, test_cloud_smoke | working | Ship | |
| Orphan run reaper at start (`QSTUDIO_REAP_ORPHANS`) | `main.py` → `runs.reap_orphans` | test_runs (assumed) | working for a single process; KI-RUN-1: a worker killed after draining leaves its run `running`, and nothing reaps it with Redis queues | Finish | Add a Redis-mode reaper (heartbeat plus timeout). |
| Run queue: LocalJobs (laptop thread pool), RedisJobs, and `worker.py --kinds sim,qpu` | `jobs.py`, `worker.py` | test_cloud_smoke (worker-sim runs a job), test_scale | sim worker verified in the smoke (assumed); the qpu worker has never run a real QPU job here | Ship (sim) / Finish (qpu, with IBM) | |
| Middleware run engine (stages S0–S9; legacy path behind `QSTUDIO_PIPELINE=legacy`) | `run_stages.py`, `pipeline.py`, `backend/qstudio_middleware` | test_middleware_engine, test_pipeline, test_middleware_equivalence (slow) | working | Ship | Section 4 has the stages. |
| Batteries recharge scheduler | `batteries.py:937` | test_batteries | working | Ship | |
| Instance scheduler tick and recovery | `instances/control.py` | test_instances | working on the laptop | same as Instances | |
| Platform reconciler and event relay | `platform/reconciler.py`, `platform/events.py` | test_platform_reconciler, test_platform_events_keys | working; starts only when a service is on (Monitor is on in production) | Ship | |
| Storage, Functions build, Compute job/autoscale/rollout, and Database backup/PITR loops | `platform/services/*` | per-service tests | flag-off in production | **Closed — commit 4c85fd7** | They follow their services. |
| Monitor collector, alarms, uptime checks | `platform/services/monitor/service.py` | test_monitor_core | working | Ship | |
| Artifact retention sweeper; Trash sweeper | `artifacts/service.py`, `projects/service.py` | test_artifacts, test_projects | working | Ship | |
| Account enforcer (suspended or deleted accounts lose their runs) | `account_enforcer.py` | test_account_purge, test_admin_contract | working; runs only when auth is not `off` | Ship | |
| Marketplace catalog seed sync | `main.py` thread `marketplace-seed-sync` | test_marketplace | working | Ship | |
| Railway instances driver | `instances/railway.py`, `railway_ops.py` | fake-API tests (81); `test_railway_live` needs network | partial (unverified live) | Finish | Same gap as Instances. |
| Kubernetes drivers (platform services) and the Kubernetes instances driver | `platform/drivers/kubernetes/`, `instances/drivers.py:456` (a stub: "interface only") | 43 contract tests; 7 real-cluster tests failed twice (KI-K8S-1, KI-K8S-2) | stub or experimental; always refused in production | **Closed — commit 4c85fd7** | Production also refuses `QSTUDIO_EXPERIMENTAL_KUBERNETES` at start-up. The instances stub could be a Remove candidate (**needs owner approval**). |
| Native Build Factory (mypyc), `QSTUDIO_BUILD_FACTORY=native` | `backend/qstudio_build_native` | test_swap (skipped in CI) | experimental | **Closed — commit 4c85fd7** | Production refuses `QSTUDIO_BUILD_FACTORY=native` at start-up. |
| GPU workers | none (only `QSTUDIO_CUDA_ARCH`, a build argument for an optional CUDA image) | none | **missing**: no GPU worker kind, queue or scheduler | n/a: missing; "not in this release" (FEATURE_FLAGS.md) | Physics runs on CPU. Nothing to close. |
| Object storage (local files or S3 for results, datasets and artifacts) | `objects.py`, `blobs.py` | test_cloud_smoke (bucket), test_storage_s3 | working | Ship | |
| Redis/Valkey (queues, events, cancel flags, rate limits) | `jobs.py`, `hardening.py` | test_cloud_smoke | working | Ship | KI-SEC-4: per-IP limits behind Railway's edge are unverified. |

### B3. Integrations

| Capability | Where | Tests | Status | Disposition | Reason |
|---|---|---|---|---|---|
| IBM Quantum (Qiskit Runtime) QPU adapter | `backend/qstudio_exec/qstudio_exec/ibm.py`; token from org secrets or `QISKIT_IBM_TOKEN` | test_qpu_adapters, test_rail_backend; fake devices through `QSTUDIO_IBM_FAKE_BACKEND` (refused in production) | partial: CI covers fake devices and recorded fixtures only; the owner ran 2 real jobs on the IBM Open plan (2026-11-06, single circuits). Variational loops on hardware are unsafe (BUG_TRIAGE BT-01, P0) | Finish | Fix BT-01/02/03 (M3), then one capped live smoke run by the owner. |
| Amazon Braket | `qstudio_exec/braket.py` | listed in test_backends_available | **stub**: always unavailable (verified docstring) | **Closed — commit 4c85fd7** | Listed nowhere (`CLOSED_BACKENDS`); a run naming it gets 404 `not_in_this_release`. |
| Groq model API for Aiden (gpt-oss-20b, free tier) | `aiden/providers/groq.py`, `aiden/gateway.py`; kill switch `QSTUDIO_AIDEN` | unit tests with fakes; live benchmark scored 14/19 at m7 | partial: quality 14/19; KI-SEC-1: a Groq key is still in git history (blocker for a public repository); free-tier rate limits | Finish | Rotate the key, and decide whether 14/19 is good enough for the release. |
| MCP server | none: grep hits for "mcp" are the multi-controlled-phase gate | none | **missing** (Phase 2.0 decision: "agent = Aiden (no MCP)") | n/a: report as missing | |
| Identity: Supabase hosted (`QSTUDIO_AUTH=supabase`) | `supabase_auth.py`, `auth.py` | test_supabase_auth; e2e_supabase (network, manual) | working in code; the Railway file and the production-like profile use it since `df28e30` | Finish | Run the hosted e2e once. |
| Identity: generic OIDC | `auth.py` | test_accounts, test_security (the smoke test now uses a Supabase stand-in) | working | Ship for development / **Closed in production — commits 4c85fd7, df28e30** | Production refuses `QSTUDIO_AUTH=oidc` (owner: production auth is hosted Supabase). |
| Identity: dev and off modes | `auth.py` | many tests | working; production refuses them (settings) | Ship | |
| Sign-up with email verification | Supabase hosted; `frontend/src/components/auth/auth-screen.tsx` (signUp); `auth.py:222` refuses an unconfirmed email with 403 `email_unverified` | test_supabase_auth (unit) | partial: verification depends on the Supabase dashboard ("Confirm email") and custom SMTP; the built-in mailer reaches team members only, 2 per hour (`doctor_cloud.py:208`) | Finish | Configure custom SMTP, then run the hosted e2e (CLOUD_CONFIG_CHECKLIST). |
| Email (SMTP) for Monitor alarms | `platform/services/monitor/actions.py`; `QSTUDIO_SMTP_URL` | **none**: no test mentions SMTP (verified with grep) | off unless configured; untested | **Closed — commit 4c85fd7** | Production refuses `QSTUDIO_SMTP_URL`/`_FROM` and email actions; webhooks stay. |
| ClamAV upload scan (`QSTUDIO_CLAMD`) | `datasets/security.py` | test_datasets | off in both profiles (register) | **Closed — commit 4c85fd7** | Production refuses `QSTUDIO_CLAMD` at start-up. |
| OpenTelemetry export and JSON logs | `telemetry.py` | test_telemetry, test_cloud_smoke | working | Ship | |
| Payments | none | none | **missing** by design: plans are assigned by staff | n/a | |

### B4. Middleware stages (`config/middleware.yaml`, verified)

Every stage is called on every run unless `QSTUDIO_PIPELINE=legacy`. "Does it act" comes from the 50-run sample
in `docs/middleware/PROMOTION.md` (2026-11-04). That table still shows S0 and S1 as observe because they were
promoted after it was measured (`2f4ae05`).

| Stage | Mode now | Does it act (PROMOTION.md, 50 template runs) | Tests | Disposition | Reason |
|---|---|---|---|---|---|
| S0 spec | warn | passed 50 | test_spec_engine, test_middleware_engine | Ship | Promoted with approval. |
| S1 gates | warn | passed 45, warned 5 (late-bound notes, now info) | test_gates_post | Ship | |
| S2 load | observe | **skipped 50/50** | test_middleware_paths | Ship as observe-only | It never acts on the templates. |
| S3 compress | observe | **skipped 50/50** | test_compression | Ship as observe-only | Same. |
| S4 compile | observe | passed 50 | test_middleware_equivalence | Ship as observe; Finish for warn | The equivalence runs are unfinished (10 of 11 timed-out runs and 28 physics runs). |
| S5 suppress (error control) | observe | **skipped 50/50** | test_error_control | Ship as observe-only | It acts only on hardware or noisy profiles. |
| S6 bounds | observe | passed 50 | test_middleware_equivalence | Ship as observe; Finish for warn | Same as S4. |
| S7 execute | enforce | passed 50 | everything that runs | Ship | |
| S8 post | observe | skipped 50 before the run; passed 40, skipped 10 after it | test_gates_post | Ship | |
| S9 provenance | observe | skipped in the stage report; bundles are built after the run by `provenance_api.py` | test_provenance | Ship | |
| Legacy pipeline (`QSTUDIO_PIPELINE=legacy`) | revert path | n/a | test_pipeline | Ship (kept) | It is the documented revert path. It could be removed after 2.5 (**needs owner approval**). |

### B5. Content

| Capability | Where | Tests | Status | Disposition | Reason |
|---|---|---|---|---|---|
| Nodes: 103 manifests, 25 library modules | `backend/qstudio_nodes` | test_manifests, test_algorithms, test_primitives, test_qml, test_semantics, conformance/golden | working | Ship | |
| Quantum and QML templates: 61 | `templates/workflows` | `tests/acceptance/test_templates.py`: every template must have a check (`test_every_template_has_a_check`); non-dataset templates run on aer_shots and pennylane_default (dynamic-circuit ones are refused on PennyLane with a stated reason); dataset ones run on MENOS; all marked `slow` | working (tests assumed green) | Ship | Confirm the slow suite ran on this tip. |
| Multiphysics templates: 6 | `templates/workflows/mp-*` | `test_physics_template` (slow); 5 of 6 skip because their file is marked `experimental` (verified) | 1 verified (`mp-heated-cavity-3d`); 5 experimental | Ship 1; **Closed 5 in production — commits 73513e5 (left out of the production bundle), 4c85fd7 (listing)** | They are never marked Verified. |
| Sample datasets: 30 | `templates/datasets` | test_datasets, the QML template tests | working | Ship | |
| Function template (1) and stack templates (2) | `templates/functions`, `templates/stacks` | functions tests | flag-off in production | **Closed — commit 4c85fd7** | They follow Functions. |
| Multiphysics solvers (D2Q9/D2Q5 LBM, 3D, GCI, units) | `backend/qstudio_physics` | 18 test_physics_* files | working | Ship | |
| Aiden tools: build, check, edit, update, inspect, open and list workflows; lookup_nodes; estimate_run; run_workflow; run_simulation; create and validate scenario; simulation_results; last_run; list_datasets; read; remember; spend; action (19) | `assistant/tools.py` and others | test_assistant_*, test_aiden_*, test_aiden_approvals | working with a key | Finish; ship as **Beta** (8a583af) | m7 measured 14 of 19 tasks (13 passed); 5 were not measured (key refused), so none is closed: owner question in `AIDEN_CAPABILITIES.md`. M4: `run_workflow` and `run_simulation` (cost class spend) are `@requires_approval`: they only offer, and run after the person's recorded approval (decision per tool in `docs/aiden/SECURITY.md`). |
| Aiden optimization proposals with an A/B gate against Auto | `aiden/proposals.py`, `QSTUDIO_AIDEN_AB_GATE` | test_aiden_proposals, test_aiden_ab, test_ab_gate_default | working | Ship | |
| Batteries, plans (free, pro, team) and perks | `batteries.py`, `config/plans.yaml`, `config/batteries.yaml` | test_batteries, test_billing_beta | working; beta prices not calibrated (FEATURE_FLAGS §4) | Ship | It is labelled beta. |

### B6. Features the brief assumes: do they exist?

| Assumed feature | Exists? | Evidence (verified) | Disposition |
|---|---|---|---|
| QEC (quantum error correction) | **No** | Only `docs/phase2_4/PLAN.md` Part A ("draft for approval… nothing beyond Part 0 is built") and docs. No node, template or code. The `phase2-4` branch has no QEC commit. | Missing. Remove its claims from the brief. |
| Node Forge (user-authored nodes, sandbox, publishing channels) | **No** | Only named in `docs/phase2_4/PLAN.md`. Nearby but different things exist: the subroutine Library (save circuit blocks private, org or public), Snippets, and the static Qiskit importer. | Missing |
| MCP server | **No** | No MCP package or server; Phase 2.0 decision "no MCP". | Missing |
| Functions or sandbox for user code | **Yes**, laptop only | Platform Functions (Docker workers) and the code-import sandbox; both are off in production. | Close (already) |
| Instance deployment ("deploy an instance, call its API") | **Yes**, partial | Instances, the gateway and the runtime `/v1/run` and `/v1/jobs` work on local-docker. Production uses the Railway driver, which is unverified live; the production-like profile uses `none`. | Finish, or Close in production |
| Login and sign-up with email verification | **Yes**, partial | Supabase sign-up plus the server-side `email_unverified` check. Needs dashboard settings and custom SMTP. Production profiles still say oidc. | Finish |
| Admin app functions (`../qualium-admin`) | **Yes** | A FastAPI and Jinja app with 20 routes: login with mandatory TOTP, set-password, reauth, accounts (masked email, audited reveal), actions, approvals (four-eyes), access, plans, staff, audit with export. Actions: grant_plan, adjust_batteries, set_entitlement_grant, set_spend_cap, set_account_status, force_sign_out, send_password_reset, create_invite, decide_pending, set_access_mode, request_account_deletion, confirm_auth_deleted, invite_staff, set_staff_role. Tests (5 files) need a throwaway PostgreSQL; `staff_e2e` needs the hosted project. Its last commit vendors the Phase 2.3 table shapes. | Finish: deploy it and run staff_e2e once; check the contract version against this tip |

### B7. Flags and config: findings

| Finding | Evidence | Proposed action |
|---|---|---|
| The production auth mode disagrees with the Phase 2.2 decision (Supabase) | `deploy/railway/.railway/railway.ts:39` `QSTUDIO_AUTH: "oidc"`; the production-like compose uses `oidc`; FEATURE_FLAGS §5 says "oidc required" | **Done — commits 4c85fd7, df28e30**: Supabase; production refuses `oidc` |
| FEATURE_FLAGS.md is missing flags that exist in `settings.py` | `QSTUDIO_PIPELINE`, `QSTUDIO_MIDDLEWARE_CONFIG`, `QSTUDIO_AIDEN`, `QSTUDIO_AIDEN_ROUTES`, `QSTUDIO_AIDEN_AB_GATE`, `QSTUDIO_ADMINS`, `QSTUDIO_SUPABASE_URL`, `QSTUDIO_SMTP_URL`, `QSTUDIO_REAP_ORPHANS` (grep: 0 matches each) | Finish: add them, and extend test_feature_flags |
| PROMOTION.md shows S0 and S1 as observe; the config has them at warn | `config/middleware.yaml` vs `docs/middleware/PROMOTION.md` | Finish: note the promotion in PROMOTION.md |
| The production profile turns off Storage, Functions, Databases and Compute | `config/platform.production.yaml` | Matches the Close dispositions above |

### B8. Counts (rows in sections 1–5; a split row counts once, by its first disposition)

| Disposition | Rows |
|---|---|
| Ship | 58 (including 4 "Ship as observe-only" stages) |
| Finish | 15 (including the instance tick, which follows Instances) |
| Close | 13 (plus the parts of split rows: deploy-predictor in production, 5 experimental physics templates) |
| Remove (needs owner approval) | 0 firm; 3 options noted (in-Studio `/admin/orgs`, the Kubernetes instances stub, the legacy pipeline after 2.5) |
| Missing (assumed by the brief, not built) | QEC, Node Forge, MCP server, GPU workers, payments |

