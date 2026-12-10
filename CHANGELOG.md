# Changelog

All notable changes to Qaulium Studio. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and releases use [semantic versioning](https://semver.org/spec/v2.0.0.html) (`0.9.0-beta.1`; Python packages spell it
`0.9.0b1`, see `docs/release/UPGRADE.md`). What a minor or patch release may change, and how breaking changes are
announced, is in `docs/release/COMPATIBILITY.md`: every accepted breaking change is listed here under its release and
in `contracts/accepted-breaks.yaml`.

## [Unreleased]

New feature work continues on the `phase2` branch; `release/phase1` takes only bug, security and documentation fixes.

### Phase 2.5: release hardening (the release candidate; its name is for the owner to approve)

Phase 2.5 added no features. It made what exists safe to run in production, closed what is not ready, and wrote
down what is true (`docs/release/PLAN_2_5.md`, `FEATURE_DISPOSITION.md`). Draft release notes:
`docs/release/RELEASE_NOTES_rc1_DRAFT.md`. GitHub CI has not run since 2026-10-30 (billing, BUG_TRIAGE BT-05):
every item below was checked locally only (`scripts/release_check.sh`).

- **M0, the record:** a feature disposition (Ship, Finish, Close, Remove) for every screen, command, route and
  service; a bug triage, a risk register, a naming audit and the plan (`10bf2cc`).
- **Names:** the product is Qaulium Studio, the company Qaulium AI, the admin app Qaulium Admin; a naming check
  runs in CI (`46c9668`, `70abd7d`). **Breaking:** admin contract 2.0.0 renames the database role (`2a78285`;
  see *Changed* below). Support and security contacts come from configuration (`ed454a8`).
- **M2, closures:** features that are not ready are off in production, absent from the navigation and the CLI
  help, and their API answers a typed 404 `not_in_this_release` (`4c85fd7`, `ad660eb`, `086e1e7`). Closed in
  production: deployed instances (until `QSTUDIO_INSTANCES=on`), Storage and the S3 gateway, Compute, Databases,
  Functions, the code sandbox, the Kubernetes drivers, the native Build Factory, Amazon Braket (a stub), alarm
  email, ClamAV scanning, generic OIDC sign-in, the in-Studio `/admin/orgs` pages (`4d6a3d6`) and five
  experimental multiphysics templates (`73513e5`). The second home layout and the Aiden customizer are closed
  (`eaa72de`, `64254e1`). Two dead controls were removed with the owner's approval: the WebM export button and
  the unused plugin-slot registry (`22c01b2`, `e6b8020`). They stay available on a laptop install.
- **Sign-in:** production sign-in is hosted Supabase (`df28e30`). Sign-up asks for consent to the Terms and the
  Privacy Policy, sign-ups can be closed, and the sign-in screen offers Google (`e122802`, `6667b22`).
- **Billing:** batteries are spent at the beta prices and **no money is charged**: there is no payment provider,
  and the UI shows batteries only (`188f84f`).
- **M1, data safety:** `qstudio migrate` backs up before it changes the schema and refuses a schema newer than the
  code (`af6a662`); run admission and battery debits are atomic (`0fa6aff`); a reliable run queue with leases and a
  reaper (`7dc58b3`); one API process without Redis (`264bdb7`); a scheduler leader lock (`febc684`); migration
  tests from an empty database and from `v0.9.0-beta.1` (`ab2f70b`); a flaky-test detector (`d812eaf`).
- **M3, real hardware:** every IBM job passes server-side controls: hardware off by default in staging and
  production, platform and per-organization kill switches, caps, the organization's own IBM key in production,
  a person's recorded approval of the estimate, job records with idempotency keys, cancellation and partial
  charging (`287ba10`, `f6fc255`, `183fad8`, `d5a4d76`). The owner's live smoke test is `scripts/live_smoke_ibm.py`
  (`ed418e8`; not run in this repository).
- **M4, Aiden approvals:** Aiden (labelled Beta, `8a583af`) starts nothing that spends without the person's
  server-recorded, signed, single-use approval; its runs are offers with a **Run it** button and a typed "yes"
  starts nothing (`c92f56d`, `d6a4b26`, `8be6f86`).
- **M5, services:** health and readiness checks on every service, worker draining with hand-back, the scheduler's
  loop heartbeat, a release step that checks settings before it migrates (`1e9dcec`, `9399a6b`); circuit breakers,
  bounded retries, timeouts, idempotency keys on battery moves (`30e6eb2`); rate limits counted per process while
  Redis is down (`360b877`); a production image gate (`1f62959`); `qstudio verify-deploy` (`f36897c`).
- **M6, backups:** scheduled encrypted backups, restore into a scratch database, a restore drill, ledger
  reconciliation with checkpoints, and audited retention jobs (`02cfe0d`, `2e43ee1`, `cb2fe37`).
- **Security and privacy:** secret scanning over the whole history and an exposed-key incident record
  (`2efe6a0`); GitHub Actions pinned by commit SHA with read-only default permissions (`5e8e2bf`); Caddy on
  Railway passes the visitor's address (`34bf2a2`; not yet verified on Railway); a marketplace listing no longer
  shows its publisher's email by default (`d4c7f3e`); account purge also deletes the person's Aiden chats in
  shared organizations (`03016bf`); a threat model and a security sign-off package (`737e863`, `8c6ecc7`).
- **M8, documentation:** user, reference, operator and project pages state each feature's status
  (Shipped, Beta, Not in this release); this entry; `CONTRIBUTING.md`; an architecture overview with diagrams.

### Changed

- **Names (2026-11-09):** the product is **Qaulium Studio**, the company **Qaulium AI**, the admin app **Qaulium Admin** (`docs/release/NAMING.md`). Identifiers (`qstudio`, `QSTUDIO_*`, `X-QStudio-*`, `qs.*`) are unchanged.
- **Breaking, admin contract 2.0.0:** the database role `qualium_admin_contract` is renamed `qaulium_admin_contract` (an appended migration step with a rename guard; `docs/architecture/ADMIN_CONTRACT.md`). Upgrade Studio and the admin app together, and update the admin app's `ADMIN_CONTRACT_DATABASE_URL` user.

### Added

- **Start screen (2026-12-09):** the first screen has three panes, like the workspace. Left, the side bar: the
  account (with the battery level when runs are metered, and Sign out), the documentation, the Trash, what
  lives in a project (datasets, marketplace, artifacts, run history; each opens its guide), tools (copy the CLI
  command, keyboard shortcuts), three guide pages, the theme, and at the foot the server's state and the
  version. Middle: a greeting from the clock (by first name after a GitHub sign-in) over a slow interference
  pattern in the accent colour (one still frame under reduced motion, paused in a hidden tab), then the sign-in
  choice, **Continue on this computer** (the local user; kept in the browser until Sign out) or
  **Sign in with GitHub** when the server offers it; once made, **Start** (new project, resume the latest project,
  open a workflow file) and recent projects. Right, the panel: the shipped examples as tiles,
  two to a row, each drawn as its own graph and marked with its category's colour. The browser tab shows the emblem. An
  example picked before the choice opens right after it, and when the server does not answer the screen says so
  with Retry. The workspace's account menu offers Sign out to the local user too (`docs/guide/sign-in.md`).
- **Top bar menus, search and folding rails (2026-12-10).** Beside File and View: **Edit** (undo, redo, add a
  node, rename, duplicate), **Go** (a workflow by name, the left panel's views, the pages, the open workflow's
  views), **Run** (run, run settings, results, runs, the checks report, the workflow's artifacts, compare,
  compilers) and **Help** (the documentation and its guides, the palette, About, which moved here from View).
  A search box in the middle of the bar opens the command palette, which now also lists the panels, the
  pages, the other projects, the theme, the documentation and the layout toggles. **View → Appearance**
  shows or hides the left rail, the left panel (Ctrl/⌘+B), the right panel (Ctrl/⌘+Alt+B) and the right
  rail; each rail also folds to a thin edge with the chevron at its foot, and the status bar has a toggle
  for the right panel beside the one for the left. The rail buttons are 32 px with 17 px icons (from 30 and 16).
- **Workspace: seven areas (2026-12-09).** Everything in the workspace now has one place, by what it is for.
  The far-left rail holds what is used at any step: the left panel's views (Project, Components, Files,
  Datasets, and Extensions, which lists what is installed in the panel and opens an extension's details or
  the registry in the middle, as in VS Code), the Marketplace and Artifacts pages, and at the foot Aiden (Studio's assistant; the
  page says it is not in this release), the account menu (with the theme) and Settings. The left panel shows
  the chosen view. The middle is one tab strip (pages no longer open a second group) and the editor. A new
  right panel, opened from a new far-right rail, is about the open workflow whatever view it is on: the
  **Inspector** (a selected node's or connection's settings, which used to float over the canvas and cover
  it), the workflow's **Artifacts** (was a drawer button on the run bar), its **Runs** (with Re-run exactly)
  and the **Checks** report (was a dialog behind the Checks chip). The run bar keeps the run-time controls,
  with the **Flow | Code** switch fixed at its left (it used to float over the canvas and cover the notebook's
  toolbar) and the view's name instead of the workflow's. The canvas keeps zoom, fit, the node style, the
  edge legend and the build problems. Also: the Run button is the accent colour (the one colour that means
  "go"), labels are no longer all-caps, node type tags read Algorithm / Block / Measure instead of codes,
  the Build chip says "Build ok" or "Build: N problems", the cost chip is absent until there is an estimate,
  the window frame and the breadcrumb are gone, "Marketplace" is one word, and the status bar shows the save
  time. A node selected in Flow keeps its Inspector open in Code (`docs/guide/tour.md`).
- **The Code view shows its code after a reload (2026-12-09).** A cell could show `# can't access property 0,
  sources is undefined` instead of its SDK call, and kept it: a code request cancelled while its reply was still
  arriving read as an empty answer, and the failure was cached by content. A cancelled read now stays a
  cancellation, and a request the view has moved on from no longer writes to the cache.
- **Opening a project no longer bounces back to the start screen (2026-12-09).** When the workspace learned the
  plan from the batteries status it re-read `/me`, and the account briefly counted as "loading", which unmounted
  the studio and showed the start screen again; a template opened from there usually lost its workflow to that
  bounce. The account now keeps its state while `/me` is re-read.
- **Admin contract 2.1.0 (2026-11-10, additive):** `admin_contract.recharge_now` starts a new billing period for one
  org now with its plan's recharge (the effect of assigning the same plan again: the rollover cap applies, then the
  recharge; new ledger rows only), and `admin_contract.set_plan_recharge` changes a plan's monthly recharge and
  rollover cap platform-wide (a new append-only table `plan_overrides`; the admin app always has a second super admin
  approve it). The new view `effective_plans_v1` shows plans.yaml with the overrides; `battery_balances_v1` keeps its
  columns and now shows the effective allowance and cap. Studio merges the newest override per plan over
  `config/plans.yaml` (cached 30 s): periods opened after a change recharge the new amount, ledger rows already
  written never change, and `/batteries` and `/batteries/config` report the effective values. Migration: an
  appended step in `admin_tables` (the table, SQLite and PostgreSQL) and in `admin_contract` (PostgreSQL); steps
  1 and 2 are unchanged. The admin app must move to 2.1.0 with it (it refuses other versions).
- **Aiden hardening (Phase 2.1 M8):** with Aiden off (server or organization) there is no offer and no proposal, and the Run page goes straight to the cost confirmation. Failure modes are tested. `docs/aiden/SECURITY.md` lists every control with its test.
- **Aiden's evaluation (Phase 2.1 M7):**
  - A CI gate holds each benchmark task to its offline request and token budget.
  - `docs/aiden/RESULTS.md` compares live runs with the baseline and the approved targets.
  - `docs/aiden/SAVINGS_EVAL.md` measures Aiden's proposals on Aer with a device's calibration. Estimated cost falls 35 % (shots) to 51–53 % (loops, at the evaluations measured), with the same quality within the error bars.
  - A lean system prompt is used when a request's tools cannot change a graph.
- **Aiden's optimization proposals (Phase 2.1 M6):** after a real quantum computer is chosen, Aiden offers to take over the optimization. **Yes** prepares change cards computed from real data:
  - compile level, from compiles for the device with an equivalence check;
  - shots for your error bar, from the simulator's distribution;
  - a warm start from the simulator's optimum, via the new optional `initial_params` on `vqe` and `qaoa`;
  - the shortest queue, from the providers' status.

  Each card shows its estimated cost change, its quality effect and the uncertainty. Nothing applies until approved, and a cost increase needs its own approval. The run still confirms its cost, and "Stop and revert" is always there. Outcomes are compared with the unoptimised estimate (`/v1/aiden/proposals`, `/v1/aiden/savings`).
- **The Run page (Phase 2.1 M5):**
  - Run (the green button, Ctrl/Cmd+Enter, notebook Run all) opens the run's page at `/runs/<id>` as soon as the run exists, with no dialog first. Back returns to the canvas, and a reload or a shared link re-attaches to the live run.
  - A **Backend panel** lists only the real quantum computers the organization has credentials for, with the provider's own status, queue and last calibration and the price in batteries. Choosing one goes through the cost confirmation, and with none configured it names the missing secret (`GET /v1/backends/available`).
- **Aiden's router (Phase 2.1 M3):**
  - Some answers are computed with no model request: shots from a stated variance, a failed check explained from the Build Factory's errors, a last-run summary, and capability-matrix refusals.
  - In Auto, questions go to the small model.
  - Only the tool groups a message needs are sent.
  - A reply makes at most 5 model requests.
  - Aiden waits briefly for the cheaper model instead of switching to the dearer one.

  `QSTUDIO_AIDEN_ROUTES=off` restores the previous routing. `langchain-core` is pinned directly, and LangSmith tracing is refused in production unless `QSTUDIO_AIDEN_THIRD_PARTY_TRACING=on`.
- **Aiden's memory and settings (Phase 2.1 M2):** three layers with strict scopes.
  - **Chats:** the rolling summary is now extractive and copied verbatim, so the hidden summary request is gone.
  - **Facts from tools:** a central buffer of validated tool results with provenance, per chat. A later reply may quote them, and the grounding check credits them.
  - **Past tasks:** episodic memory per project, holding only proposals with the person's decision.

  Each layer is isolated per org and user, size-capped, expiring, and can be viewed, exported and cleared. A new **Aiden settings** page (account menu) turns Aiden off per organization, caps tokens per day (organization and person) and list-price spend per month, sets retention, and shows usage. The API is `/v1/aiden/settings` and `/v1/aiden/memory/...`.
- **Aiden's gateway (Phase 2.1 M1):** every model request now passes one gateway (`qstudio_api/aiden`):
  - a kill switch (`QSTUDIO_AIDEN`, and per organization);
  - a daily token ledger (`QSTUDIO_ASSISTANT_TPD`);
  - redaction of secrets in everything sent, including the organization's stored secret values;
  - telemetry: OpenTelemetry spans and metrics, an `aiden_usage` table, and an `aiden` Batteries row metered at 0.

  Tool calls pass guards for unknown or missing arguments, repeated calls and instruction-like text in tool output, and every action is audited. A grounding check ends a reply with "Not verified: …" when a number in it has no source. There is a decorator toolkit, every tool declares its cost class, and the CI lint `scripts/check_providers.py` keeps provider clients inside `aiden/providers/`.
- **Aiden, a fixed benchmark (Phase 2.1 M0):**
  - 19 tasks over Aiden's jobs (`evals/aiden/tasks/benchmark.yaml`): explain a failed check, compile, shot and optimiser advice, run summaries, simulation results, refusals. Screens come from real data: templates, Build Factory errors and real MENOS runs (`make_fixtures.py`).
  - Per-request logging (hidden requests counted), list-price cost from Groq's published prices, and p50/p95 latency.
  - Recorded live responses that replay offline, scrubbed of secrets.
  - `docs/aiden/INVENTORY.md` (every model call), `docs/aiden/BASELINE.md` (generated, checked in CI) and `docs/aiden/PLAN_2_1.md`.
- **Simulation window, 3D view:** explore a 3D run like a 3D model: drag to turn it to any angle (from above or
  below), Shift-drag or right-drag to pan, the wheel zooms; comma/period and Page Up/Down turn and tilt from the
  keyboard. A new orbit camera (`q-sim-render` `orbit.ts`) draws it with integer rays, so WebGL2 and the CPU
  reference still match pixel for pixel (three new golden and parity scenes). An **expand** button fills the
  screen with the window and grows the picture with it.
- **Multiphysics, flow solver (Phase 2.0 M1):** the `qstudio-physics` package: a NumPy D2Q9 lattice Boltzmann solver
  with BGK, regularized (default) and MRT collisions, half-way bounce-back walls, Zou–He velocity, pressure and
  moving-wall boundaries and periodic axes; the `pint` physical-to-lattice mapping; guards that refuse or warn with a
  reason and a fix; run diagnostics (conservation, steady-state residual, NaN/Inf stop, convergence). Verified on the
  Taylor–Green vortex and Poiseuille flow with observed order 2 (`docs/multiphysics/VERIFICATION.md`); MRT misses
  order 2 on the walled Poiseuille case, so choosing it raises a warning. The first
  physics node, `lbm_flow`, returns metrics, diagnostics and a field summary (field storage arrives later).
- **Multiphysics, thermal and species (Phase 2.0 M2):** a D2Q5 advection–diffusion solver for temperature and for a
  species with a first-order reaction (second-order source treatment), anti-bounce-back Dirichlet walls and inlets,
  zero-flux walls and outflow; the Guo body force for all three collisions; Boussinesq two-way coupling and species
  one-way coupling; exact energy and species balances, Nusselt numbers from the wall fluxes. Verified with observed
  order 2 on diffusion, advection–diffusion, reaction–diffusion and body-force Poiseuille cases, and on the
  plug-flow limit (`docs/multiphysics/VERIFICATION.md`, "M2 thermal and species"). The stability guards now come
  from a measured stability map (`qstudio_physics/stability_map.json`) instead of published fits. Two nodes,
  `lbm_thermal_flow` (natural convection, closed or periodic domains) and `lbm_species`. The solver version is now
  `qstudio-physics/lbm-d2q9-d2q5/0.2.0`, so earlier cached physics results are not reused.
- **Multiphysics, benchmarks (Phase 2.0 M3):** grid-convergence studies of the lid-driven cavity, the differentially
  heated cavity and a baffled reacting channel (`docs/multiphysics/VERIFICATION.md`, "M3 benchmarks"), against
  Marchi, Suero & Araki (2009) and de Vahl Davis (1983). Two nodes: `field_metrics` runs a benchmark case on one grid
  or on three (diffusive scaling) and gives each metric a GCI uncertainty; `benchmark_compare` checks the metrics
  against a reference table with the tolerance policy and reports a verification status. Three templates,
  `mp-lid-driven-cavity`, `mp-heated-cavity` and `mp-channel-mixing-reaction`; the gallery shows a template's
  Experimental status and reason. A new guard, `resolution_ra`, warns when a heated cavity is coarser than the study
  showed is needed for Nū within de Vahl Davis's accuracy. The solver version is now `qstudio-physics/lbm-d2q9-d2q5/0.3.0`.
- **Multiphysics, frames and fields (Phase 2.0 M4):** the solver nodes store their frames and final fields in the
  run's artifacts as Arrow IPC files with zstd compression (display frames as 8-bit values on one fixed range per
  field, every tenth frame and the last as float32, the final state as float64) with a `frames.json` manifest (grid,
  units, display scale and offset, steps and physical times, Δt, solver version, scenario hash). A new `field_ref`
  output passes them on by reference (`format: ref`), and `field_metrics` reads one on its new `fields` input instead
  of re-running a case. The scenario parameters `frames` and `frame_every` and the `multiphysics.frames` section of
  `config/platform.yaml` set the frame budget; a new guard, `frames`, refuses more than the cap. Runs send small,
  rate-limited `frame` events. New routes serve a finished run's frames and exports (PNG, GIF, npz, CSV, VTK
  ImageData) under `/v1/runs/{id}/frames`, scoped to the run's workspace and, on request, its project. "Re-run
  exactly" reproduces the stored bytes, and their lineage records the solver version and scenario hash. MRT
  natural-convection runs now use Lallemand and Luo's energy rate s₂ = 1.63, which restores the heated cavity's
  stability range (isothermal runs keep s₂ = 1/τ). The solver version is now `qstudio-physics/lbm-d2q9-d2q5/0.4.0`.
- **Simulation window (Phase 2.0 M5):** a run's stored frames play in a 1-bit isometric view: blocks for solid
  cells, the field as ordered (Bayer) dithering in two colours, from the new `@qstudio/q-sim-render` package
  (a WebGL2 renderer and a CPU reference that draw the same pixels; the CPU path is the fallback and the source of
  golden images). Play, pause, step, scrub and jump to the steady state; a field picker; a legend of value ranges with
  units, fixed for the run or auto per frame; a probe readout with units (exact on stored float frames, ±half a
  display step otherwise); Precision view (a smooth greyscale); tracers carried by the stored velocity; a
  keyboard-movable compare divider; Day/Night (at most one swap per 500 ms); rotation, zoom and pan; PNG, GIF, npz, CSV
  and VTI exports. Keyboard controls are announced politely and reduced motion opens paused on the steady frame. Opens
  from run results, the artifacts panel, a solver node's "Open simulation" and a notebook output. New route:
  `GET /v1/runs/{id}/frames/solid` (the solid mask).
- **Diverged simulations keep their frames (Phase 2.0 M5):** a run that stops on NaN/Inf now stores the frames written
  before the stop, marks the manifest `diverged` with the step and cell, and keeps that partial result on the failed
  run, so the frames can be opened, exported and found among the run's artifacts (PLAN.md §7).
- **Scenario builder (Phase 2.0 M6):** a block-world editor for solver scenarios (walls, heaters, coolers, inlets,
  outlets) with mouse and full keyboard control announced through `aria-live`, undo/redo, templates, unit pickers,
  local geometry checks and the server's unit and guard checks (each problem with its reason, fix and cells), and a
  cost estimate timed on the real solver. Scenarios are stored as block maps, one text row per grid row, so a one-cell
  change is a one-line diff in `.qgraph.yaml` and the Code view. Opens from a solver node's "Edit scenario…"; a
  notebook solver cell has a Scenario area. New routes `/v1/multiphysics/{catalog,templates,validate,estimate}` and
  `qstudio.Scenario` in the SDK. Dimensionless thermal walls are stored as θ [–] and shown in K only when a
  reference temperature and difference are given.
- **Aiden runs simulations (Phase 2.0 M6, M8):** tools `create_scenario`, `validate_scenario`, `estimate_run`,
  `run_simulation` (needs a matching validation; runs over 60 CPU s or 1 Battery wait for confirmation in the
  person's next message) and `simulation_results` (units, uncertainty, citations). A multiphysics knowledge pack
  (capability matrix, guards, units, verified tolerances, refusal templates; every number checked against
  VERIFICATION.md and SOURCES.md) is retrieved only on simulation messages. Eval harness `evals/aiden/` (18 cases,
  offline in CI; live mode on request), results in `docs/multiphysics/AGENT_EVALS.md`.
- **Heater-placement flagship (Phase 2.0 M7):** classical-stage sweeps with a per-point cache, nodes `qubo_builder`,
  `qubo_classical` (brute force, simulated annealing), `placement_rank` and `qaoa_qubo` (linear Z terms, x or XY
  mixer), template `mp-heater-placement` (Experimental). Measured result: the pairwise QUBO does not rank placements
  (Kendall τ ≈ 0 against 220 simulated triples) and brute force wins at this size; no quantum advantage is claimed
  (`docs/multiphysics/VERIFICATION.md`, M7).
- **Classical contract:** an optional `uncertainty` on classical output ports (`schemas/node-manifest-v0.4.json`,
  additive), checked at every stage boundary.
- **Config:** `multiphysics.max_grid_cells` and `multiphysics.max_steps` in `config/platform*.yaml` (server-wide caps).
- **Aiden without a model key:** the panel offers fixed starter workflows (Bell, GHZ, Grover, teleportation), labelled
  "Templates (not AI)" and checked by the Build Factory; picking one builds it on the canvas
  (`GET /v1/assistant/starters`). `GET /v1/assistant` now says why there is no model (`reason`).

- **Multiphysics measurements (Phase 2.0 M9):** `bench/multiphysics/solver.py` measures solver throughput (MLUPS),
  the 128² lid-driven cavity's time to steady state (88.9 s), one heater-placement sweep point (18.6 s, 0.186 Batteries)
  and peak memory. The results are in `bench/multiphysics/m9_*.json` and `docs/BENCHMARKS.md`, "Multiphysics
  solver". The NumPy vs Numba decision (Numba not adopted) is in `docs/multiphysics/PLAN.md`, "M9 as built", and the
  security review in `docs/multiphysics/SECURITY_REVIEW.md`.
- **Simulation plan perks (Phase 2.0, finishing M9):** `sim_grid_cells`, `sim_max_steps` and `sim_frames_stored` in
  `config/plans.yaml` (Free 16,384 cells / 200,000 steps / 200 frames; Pro 65,536 / 1,000,000 / 1,000; Team
  262,144 / 5,000,000 / 1,000). Each narrows the server cap in `config/platform.yaml` `multiphysics`; the limit in
  force is the smaller. Validate, estimate, Aiden's tools, run admission (`POST /runs`, 402 `plan_limit` with the
  perk and the plan that unlocks it) and the worker enforce them; a refusal gives the reason and the fix ("upgrade
  the plan, or use a smaller grid: at most 16384 cells (nx = 147, ny = 110 keeps the aspect ratio)"). The
  Batteries page lists them, and the scenario builder's grid sizes and `GET /v1/multiphysics/catalog` `limits`
  follow the org's plan (new `limits.plan`). A benchmark case that leaves `max_steps` unset is bounded by the plan's
  steps instead of refused. Values and their basis: `docs/multiphysics/PLAN.md`, "Plan perks as wired".
- A rate-limit class `multiphysics` (`QSTUDIO_RATE_LIMIT_MULTIPHYSICS`, default `ip=600/60,principal=300/60`) for
  `POST /v1/multiphysics/validate`, `/estimate` and `GET /v1/runs/{id}/frames/export`.
- **Simulation results open by themselves (Phase 2.0):** when a run of a workflow with a multiphysics solver
  (`lbm_flow`, `lbm_thermal_flow`, `lbm_species`, `field_metrics`, which includes the heater sweep) started in
  this tab finishes (the Run button, Ctrl+Enter, a notebook cell, Aiden asking the editor to run, a re-run or a
  resume), its results open: the Simulation window when the run stored frames (also for a diverged run, on its
  partial frames), otherwise Results, which now shows a failed run's error. If the person moved to another view, the
  tab is in the background or a dialog or menu is open, a notice offers "Open results" instead of taking focus. A
  notebook cell keeps its output in place (only frames open). Each outcome is announced politely; the window opens
  without animation under reduced motion. Other workflows behave as before. Cancelled and blocked runs open nothing.
- **3D flow solver (Phase 2.1, milestone 1):** `qstudio_physics.solver3d`: a NumPy D3Q19 lattice Boltzmann flow
  solver (regularized by default, BGK selectable) and a D3Q7 scalar solver for temperature, with half-way bounce-back,
  moving solid walls (bounce-back with the wall-momentum increment), Dirichlet (anti-bounce-back) and adiabatic walls,
  periodic axes, the Guo body force and Boussinesq coupling. Verified with observed order 2 on the Taylor–Green vortex
  in all three coordinate planes, Poiseuille flow in a square duct, 3D diffusion and 3D advection–diffusion; a Couette
  flow is exact for every wall orientation (`docs/multiphysics/VERIFICATION.md`, "3D: solver and analytic tests").
  2D runs are unchanged, bit for bit (a test pins six runs' hashes); 3D results carry their own solver version
  `qstudio-physics/lbm-d3q19-d3q7/0.1.0`.
- **3D benchmarks and guards (Phase 2.1, milestone 2):** scenarios with `grid.nz > 1` (each block a footprint
  extruded over `z: [k0, k1]`; closed or periodic boxes with walls, moving walls, heaters and coolers) run on the 3D
  solver. New 3D guards: `collision_3d` (MRT is 2D only), the τ margin from a measured 3D stability map
  (`qstudio_physics/stability_map_3d.json`; the regularized collision is stable to 1.3–1.5× BGK's Re), `cell_steps`
  (new server key `multiphysics.max_cell_steps_3d`, 2·10¹⁰), `cell_frames` (`multiphysics.frames.max_cell_frames_3d`),
  `verified_range_3d` and `moving_wall_mass` warnings. Benchmark cases `lid_driven_cavity_3d` and `heated_cavity_3d`
  (three grids at ratio 1.5) and references `ku1987` and `tric2000`, taken from open papers that tabulate them. Measured
  on n = 16, 24, 36: the heated cube's Nu₀ = 2.0490 ± 0.0079 against Tric et al.'s 2.0542 at Ra = 10⁴ passes the
  tolerance policy; the lid-driven cube's vortex centre misses Ku et al.'s x by 0.016 (`docs/multiphysics/VERIFICATION.md`,
  "3D benchmarks").
- **3D frames, nodes and builder (Phase 2.1, milestone 3):** 3D runs store their frames in the existing Arrow IPC files
  (whole volume per frame, `grid.nz` in the manifest); the frame API serves slices (`axis`, `layer` on a frame, a range,
  the solid mask, PNG and GIF; npz, CSV and VTI hold the volume). `lbm_flow` and `lbm_thermal_flow` accept 3D scenarios
  (labels "(2D/3D)"); `field_metrics` reads 3D fields (probes and lines take a layer `k`). The scenario builder has a
  depth setting, front and back walls, and a layer range per block; the SDK's `qstudio.Scenario` takes `nz`, `z=(k0, k1)`
  and `close_depth()`; maps keep stacked blocks as plain blocks, so records round-trip. Builder templates `lid_cube` and
  `heated_cube`; workflow templates `mp-heated-cavity-3d` (Verified on Nu₀) and `mp-lid-driven-cavity-3d` (Experimental).
- **3D views in the Simulation window (Phase 2.1, milestone 4):** an axis-aligned slice view (plane picker, layer slider,
  `[` and `]`) on the existing 1-bit renderer, and an isometric 3D view of the solid voxels cut at the slice, with the
  field on the cut plane, in both the WebGL2 renderer and the CPU reference (identical pixels in Chromium and Firefox;
  golden images). 2D views are unchanged.
- **Aiden and 3D (Phase 2.1, milestone 5):** the capability matrix and knowledge pack say 3D laminar flow and heat are
  supported in closed or periodic boxes, with the verified tolerances; 3D inlets and outlets, 3D species and MRT in 3D are
  refused with the matrix; turbulence, compressible flow, free surfaces, multiphase and FSI stay refused. A 3D run's
  results cite the 3D sources and sections.

### Changed

- **Batteries:** IBM Quantum is priced, for metering in the beta (nothing is charged while `billing.charge` is false): 1 battery = $0.10 of vendor cost, IBM's Pay-As-You-Go list price of $1.60 per QPU second (ibm.com/quantum/pricing, read 2026-11-02), plus the 20 % platform fee. Real-QPU runs on Pro and Team are no longer refused as `qpu_unpriced`; they need a token in Secrets and a confirmed estimate.

- The sim worker (`qstudio_api.worker` taking `sim` or `sweep` runs) sets glibc's heap thresholds
  (`qstudio_physics.allocator`). Stepping on its main thread re-faulted the heap every step, and `lbm_flow` ran at
  5.45 MLUPS at 128² instead of 14.02 (Phase 2.0 M9). Results are unchanged.
- The physics manifests declare measured memory: `lbm_flow` 512 MB, `lbm_thermal_flow` 768 MB (was 1,024),
  `lbm_species` 1,024 MB.
- Aiden: a costly run's confirmation id works only in the reply right after the one that asked, and only once; one
  reply starts at most three runs (Phase 2.0 M9 security review).
- The rate-limit class for the AI endpoint is now `assistant` (`QSTUDIO_RATE_LIMIT_ASSISTANT`, was
  `QSTUDIO_RATE_LIMIT_AGENT`); it covers `POST /v1/assistant/chat`.

### Removed

- **Breaking (API):** the Quantum AI agent panel was merged into Aiden, the only agent in the product (user decision
  2026-10-30). `GET /v1/agent/status`, `POST /v1/agent/generate`, `QSTUDIO_AGENT` and `GROQ_MODEL` are gone
  (`contracts/accepted-breaks.yaml`).

### Fixed

- **Aiden:** a question that mentioned running ("I want to run this later…") could expose the run tool, and the model started a run; run tools now come only with an instruction to run now. A plain "yes" to a costly simulation now starts exactly the confirmed run (the model used to ask again). Asking how many shots to use, with no variance given, gets the method instead of invented counts.
- **aer_calibrated:** every variational loop (VQE, QAOA, a Loop node) failed with "observable … has 2 qubits; the circuit has 127". The observables were not mapped through the compiled layout, and the measurement-basis rotations were not in the device's gates. Both now follow the device, as `ibm_runtime` already did.
- **Aiden's shots card** sized shots with the noiseless simulator's probability, which on a noisy device missed the error bar asked for (±0.045 measured for ±0.02). It now uses the worst case, N = ⌈1/(4ε²)⌉.
- **Batteries, real QPU:** a vendor price charged per QPU second used to give a pre-run estimate of 0 batteries, so a real-QPU run started without a cost confirmation. QPU seconds are now estimated with the vendor's published formula (`estimate_seconds` in `config/batteries.yaml`; IBM: 2 + 0.00035 × shots per job). The figure is labelled an estimate, and a real-QPU run on an inexact estimate always needs the person to confirm that figure, whatever `confirm_qpu_above` says.
- **Build Factory:** the following parameter mistakes are now build errors at the node, with the size the register needs. Before, they passed the check and failed only when the run expanded the node:
  - a Bernstein–Vazirani secret, a balanced Deutsch–Jozsa mask or a Grover marked state whose length is not the register width `n` (including the default secret after `n` is changed); with an oracle in the slot they are not used and not checked;
  - QAOA edges that name a qubit outside `0..n-1` or the same qubit twice.
- **Aiden:** a refusal of 3D flow around, past or over a body now cites the capability matrix's 3D inlets/outlets row. Live gpt-oss-20b refused "airflow around a 3D car body" without a citation, and no row matched because the request named no inlet or channel (baseline, `refuse-3d`).
- **Aiden evals:** a number written with narrow-space thousands and followed by a full stop ("5 000 000.") was read as 5000, flagging a number the person had written as unsupported.
- **Aiden evals:** a turn that Groq's rate limit or quota ended is now marked "not measured" rather than counted as a failure. The faithfulness check also credits numbers that came from the person's own screen, and bit strings used as count keys.
- Simulation window: the canvas never grew to fit the window (its size was measured before the canvas area
  existed, so it stayed at 320 x 180 x 2); it now fits the window's width when it opens and when it is resized.
- Aiden: a capability refusal that cites nothing (live gpt-oss-120b refused a free-surface wave with no source)
  now ends with the capability-matrix row it hits, its reason taken from `builder.CAPABILITIES`; the tool guide also
  forbids example values a tool did not give (a guard reply suggested "e.g. Re = 350").
- Heater placement: `placement_rank`'s `qaoa_pick` (simulated again as `sim_qaoa`) was QAOA's best-scoring sample, a
  classical selection that always equals brute force's pick, so it showed brute force's answer as QAOA's. It is now
  QAOA's most frequent feasible sample, as PLAN.md §10 and the heater guide define QAOA's pick.
- Aiden called any Groq rate limit "per-minute", even when it asked to wait 690 s (a longer quota window); the notice
  now names a longer window when the wait exceeds a minute.
- Aiden evals: a live run rewrote the whole results block of `docs/multiphysics/AGENT_EVALS.md`, deleting the notes
  written under each run (and duplicating a section); now only each results file's generated body is refreshed.
- Multiphysics templates showed no simulation:
  - The four `mp-*` templates ran, but their runs listed no frame sets, so the Simulation window and the auto-open after a run had nothing to show. `field_metrics` runs a benchmark case itself and stored no frames. Its case path now stores the frames and final fields of the run at the case's `n`, the finest grid, as the solver nodes do. A new `field_ref` output names them. The coarser grids of a three-grid study are not stored. The metrics are unchanged, byte for byte, with or without frames, and a test checks this.
  - `mp-heater-placement` (version 1.1.0) now simulates the exhaustive best placement, the QAOA pick and the brute-force pick a second time, with frames. Each is shown as its own simulation: `sim_best`, `sim_qaoa` and `sim_brute_force`. `placement_rank` has new outputs `best`, `qaoa_pick` and `brute_force_pick`, and `field_metrics` has a new `placement` input. The sweep points store no frames: a sweep record cannot be opened as a simulation, and 298 stored runs would fill the storage.
  - "Open simulation" is now on `field_metrics` nodes too, not only on the `lbm_*` solvers.
  - `mp-heater-placement` was missing from the template gallery. It is now listed there.
- Aiden's simulations failed with "lbm_flow needs a scenario". Aiden put solver nodes on the canvas without a scenario, and the Build Factory accepted them. Now a solver with no scenario parameter and nothing connected to its `scenario` input fails the build check (`missing_input`), so the editor and `check_workflow` report it before a run. A `field_metrics` node with no case and no fields fails the same check. `build_workflow` and `edit_workflow` refuse such a solver and tell the model to call `create_scenario` with a template of the matching module. Aiden does not fill in a template's scenario on its own, because that would replace the person's own numbers, for example Ra = 1000.
- Accessibility (Phase 2.0 M9):
  - Closing the Simulation window, the scenario builder or any dialog opened from code returned focus to the page body. It now returns to the control that opened it.
  - Eight Simulation window controls and its scrollable panel showed no keyboard focus.
  - The builder's "refuse" and "warn" labels and the window's error lines were under WCAG AA contrast.
  - `theme-tokens.test.ts` read an empty stylesheet and checked nothing.
- Aiden on simulations (the five failures of the hardened live eval; `docs/multiphysics/AGENT_EVALS.md`, fixes 19–22):
  - A unit error on a supported template, refused by citing the capability matrix, now still gets the validation
    (3D boxes and moving walls count as supported; 3D inlets, outlets, species and MRT do not).
  - A solver whose scenario is a template name (`{"template": …}`) is refused with the template's validation verdict
    (its guard and fix) or the `create_scenario` call to make, and a graph refused for a solver's scenario is no longer
    shown as a canvas.
  - `validate_scenario` returns the run estimate and says when no confirmation is needed.
  - The flow stability guards' fix gives computed values (the smallest resolution and grid that pass, the largest Re at
    this resolution; 2D and 3D), and validation results give the grid spacing in mm too.
  - The system prompt still said to refuse 3D; it now names what the capability matrix refuses.
  - `run_simulation` given only the validation id and an empty scenario (`"{}"`) refused to run the scenario this reply
    had just validated (final live run, fix 23).
- Security (Phase 2.0 M9):
  - A large block map (1024 × 1024, 1 MB) cost seconds and hundreds of MiB to check; it is now expanded with arrays.
  - A frame range or GIF read the stored display file once per frame.
  - Export file names carried the graph's node id unescaped into `Content-Disposition`.
  - A frame as JSON was not held to the response cap.
- Scenario counts (`max_steps`, `frames`, grid sizes, …) written as a unitless quantity (`{value: 2000, unit: ""}`)
  or as an integral float (`2000.0`) were refused; they now mean the same integer. Real units and fractions are still
  refused.
- Thermal fields of dimensionless scenarios were labelled kelvin; simulation tracers were invisible at about one pixel
  per cell (Phase 2.0 M6).
- The Re and Ra guards refused a run at exactly the limit because of floating-point round-off (Phase 2.0 M8).
- Aiden: a "yes" could not confirm an expensive run, and edits were checked without the person's datasets, so a
  `feature_width_mismatch` could be reported as fixed (Phase 2.0 M8).

- The stage cache no longer stores or reuses a classical stage whose contract says `deterministic: false`.
- Physics: the MRT collision's energy rate is now s₂ = 1/τ by default (Lallemand & Luo's §6 value 1.63 lost second
  order on the pressure-driven channel). MRT now reaches order 2 there as well, so choosing it no longer raises the
  `collision_verified` warning. Its stability limits were re-measured: unchanged for the lid cavity, but natural
  convection with MRT is now stable only up to Ra ≈ 1e3–1.5e4 (N = 16–64), and the guards refuse above that.
- Physics: a scenario with a pressure outlet now ramps its inlet and wall velocities up at the start. An impulsive
  start left a nearly undamped period-2 oscillation at the Zou–He pressure outlet, so such runs never reported
  `converged` (Phase 2.0 M1's "velocity inlet with pressure outlet converges slowly").
- Aiden (multiphysics, found by the M8 live evals): asked to run a template, gpt-oss placed it on a canvas
  (`create_scenario`, which ends the reply) instead of validating and running it, and then called `run_simulation`
  with the validation id alone, which was refused; a request with no simulation word (a free surface, an ocean wave,
  airflow) got no capability matrix to refuse with. The tool descriptions and the simulation guide now route a run
  through `validate_scenario` → `run_simulation`, a validation id from the same reply runs the scenario it was issued
  for, refused topics reach the capability matrix, and the guide shows the citation forms. The eval checker now
  reads bold numbers (they were skipped: a false pass), thousands grouped by narrow spaces, LaTeX powers, a
  percentage derived from two numbers in the answer, "isn't available" and "brute‑force"; the live harness saves
  each case as it finishes (`docs/multiphysics/AGENT_EVALS.md`).
- Aiden (multiphysics, the five cases gpt-oss-120b still failed): a reply that only said it would validate or run
  now gets one corrective round that must call a read tool (`tool_choice` "required"; never a run or a canvas);
  template names are read with hyphens, case, the `mp-` prefix and common aliases (`lid-driven-cavity` was refused,
  and the model then claimed Re = 1000 passes the guards), and an unknown one says nothing was checked; the heater
  note labels the true best, the brute-force pick and QAOA's pick with their ranks; the theta sentence carries its
  reference; the capability matrix and the best note are never cut from a simulation message's context (at a cold
  start the note was dropped). Verified offline only; a live rerun is pending (`docs/multiphysics/AGENT_EVALS.md`).

## [0.9.0-beta.1] - tagged locally at `b33d1d8` (2026-10-30; not pushed)

The first tagged release: Phases 1 to 1.12, sealed as a **beta**. It is proprietary software (`LICENSE`); third-party
components keep their own licences (`NOTICE`). The release notes are `docs/release/RELEASE_NOTES_0.9.0-beta.1.md`, the
upgrade notes `docs/release/UPGRADE.md`, the rollback procedure `docs/release/ROLLBACK.md`.

**Beta means:** prices are placeholders, metered and **not charged** (`billing.charge: false`); sign-in in production is
OIDC with a pasted token (no redirect flow); nothing has been deployed to Railway yet; the open bugs are in
`docs/release/KNOWN_ISSUES.md` (none release-blocking in code; KI-SEC-1 must be handled before any public repository or
image) and what the release does **not** cover is in `docs/release/NOT_COVERED_REGISTER.md` (93 rows: 2 done, 33 partial,
33 not built, 8 flagged off, 12 needing a decision, 5 needing legal review).

### Added

- **Integration Canvas (Phase 1, M1–M5):** the visual workflow editor with quantum, classical and hybrid nodes, a micro
  circuit composer with two-way OpenQASM 3 sync and block import, dynamic circuits (mid-circuit measurement and
  classically controlled operations), variational loops and an algorithm library; Qiskit Aer, PennyLane and IBM Runtime
  adapters (Amazon Braket listed as unavailable); the Build Factory with an opt-in mypyc native build.
- **Phase 1.5:** saved workflows and projects, three node types and four edge kinds (IR v0.2), run history with re-run,
  diff, preview, compare and a debugger; accounts, library, share and fork, templates, export, the command palette; the
  Batteries usage ledger; **deployed instances** (a workflow as a versioned HTTP API with keys, scaling and rollback);
  load tests and interactive docs.
- **Phase 1.6:** MENOS as the default simulator, Q-Orbs status indicators, loops, verification and a classical contract,
  code-first authoring, a swappable compiler with a compile cache, parameter sweeps, the public-URL **security gate**,
  compression and the Data Loader, benchmarks and pushed events.
- **Phase 1.7:** the Flow | Code switch with a notebook-style Code view (cells, interactive outputs, what-if controls,
  run to a node, stage cache).
- **Phase 1.8:** datasets (resumable uploads, versions, real statistics, upload security), dataset and preprocessing
  nodes with tables by reference (IR v0.4), the artifact store (automatic saving, lineage, retention), the QML module
  (feature maps, ansätze, models, evaluation, export, deploy, templates), datasets and artifacts in the CLI.
- **Phase 1.9:** projects on the platform, the light theme, the code-view tool rail (contents, find and replace,
  snippets, variables, secrets, files, data), the run bar with automated checks, the artifacts browser with lineage
  graph, and the Little Fire assistant (Groq) with its mascot.
- **Phase 1.11:** the deployment platform: resources and `qstudio.deploy.yaml` with plan and apply, events, audit log,
  platform access keys, **Storage** (S3-compatible buckets and gateway), **Databases** (PostgreSQL, MariaDB, Valkey,
  DocumentDB preview; backups and point-in-time recovery), **Functions** (bundles, versions, aliases, triggers),
  **Compute** (services, volumes, jobs, rollout, autoscale, adoption of instances) and **Monitor** (metrics, logs,
  traces, alarms, dashboards, uptime checks); Kubernetes drivers (experimental); the Quantum AI Agent panel.
- **Phase 1.12 (this release's seal):**
  - Cloud mode: `QSTUDIO_ENV=production` validates every setting at start and refuses development defaults with one
    message; `QSTUDIO_ROLE` (`api`, `scheduler`, `worker`); `/healthz` and `/readyz`; graceful shutdown; JSON logs with
    redaction; `qstudio migrate` as a separate release step under a database lock; `qstudio doctor --cloud`.
  - Railway: `deploy/railway/` (eight services, including Monitor's metrics, logs and collector, plus the instance
    runtime image), `.railway/railway.ts`, the production-like compose profile and its smoke test, and the `railway`
    deployment driver for customer workflows (contract-tested on recorded fixtures; live test not yet run).
  - Hardening: security headers and CSP, strict CORS, body and time limits, per-IP and per-credential rate limits,
    token redaction; secret-key rotation with key IDs (`qstudio keys rotate`); platform database backup and restore
    and a bucket copy procedure, tested in CI.
  - Frozen contracts with a breaking-change check (OpenAPI, instance API, IR and graph schemas, node manifests, deploy
    file, CLI, database schema, migrations, config keys); feature flags and the production profile; SBOMs and `NOTICE`;
    the image scan gate.
  - Release engineering: one release version (`scripts/release_version.py`), the release workflow (CI on the tag,
    images on GHCR by digest, SBOMs, `NOTICE`, checksums on a GitHub Release), `ENVIRONMENT.md` generated from
    `settings.py`, a complete `.env.example`, `DEPLOY_TO_RAILWAY.md`, `UPGRADE.md`, `ROLLBACK.md`.

### Changed

- Version `0.1.0` → `0.9.0-beta.1` (PEP 440 `0.9.0b1`) in every package; the API's OpenAPI `info.version` follows it.
- Licence: proprietary. The npm packages are `UNLICENSED` and `private`; the Python packages and node manifests declare
  `LicenseRef-Proprietary` (they said Apache-2.0 before).
- Production migrations no longer run when the API starts; the API refuses a schema behind the code.
- `QSTUDIO_SECRET_KEY` is checked against the database: a changed key without rotation fails closed.
- `?token=` authenticates WebSockets only; HTTP calls need the `Authorization` header.
- Platform access keys are project-scoped by default (decision 7).
- Observability (collector and stores) is opt-in on a laptop (decision 4); Monitor reports when its stores are not
  running.
- Usage is metered at beta prices and not charged (decision 1); log storage has a free allowance and idle warm workers
  are not billed unless reserved (decision 5).
- `.env.example` defaults to `QSTUDIO_AUTH=off` (the single local user) on a laptop.

### Deprecated

- Nothing.

### Removed

- Nothing that worked: components not ready for production are switched off, not deleted (below).
- The separate `release-sbom.yml` workflow; its job is part of `release.yml`.

### Fixed

- Phase 1.12 M1 stabilization (`docs/release/STABILIZATION_REPORT.md`): flaky tests, dev-only dependencies in images,
  migration and rollback paths, the truth audit re-run.
- The web images now build again: `deploy/web.Dockerfile` and `deploy/railway/web.Dockerfile` copy `deploy/csp.json`,
  which the frontend build imports since the CSP change.
- Tests no longer leak Docker networks (KI-TEST-3); a test session that leaves one fails.

### Security

- Public URLs stay locked until a human security sign-off (`docs/SECURITY_SIGNOFF.md`, not present: a person creates
  it). On Railway the sign-off gates adding the `web` domain by hand (register X07).
- KI-SEC-1: a Groq API key is committed in `backend/qroq.api`; it must be revoked before the repository or an image
  is made public (the images do not contain it: `.dockerignore`).
- Accepted image findings with expiry dates in `config/security-accepted.yaml` (KI-SEC-2).

### Flagged off in production (built, tested, not release-ready on Railway)

Storage, Databases, Functions and Compute (they need the Docker socket; Storage also by the user's decision), the code
sandbox, the Quantum AI Agent panel, the Kubernetes drivers (refused always in production), the native Build Factory.
Customer deployments start with the instances driver `none` until the `railway` driver is configured.
`docs/release/FEATURE_FLAGS.md` has the table and the tests.

### Not covered

Payments, a browser OIDC redirect flow, error tracking, the database-backed light mode of Monitor, build workers,
leader election for the scheduler, a run lease for Redis-queued runs, a pre-migration backup inside `qstudio migrate`,
QPU twins and the other Phase 2 items: `docs/release/NOT_COVERED_REGISTER.md`.

[Unreleased]: https://github.com/Nandhan-Golla/Q_Studio_Final/compare/v0.9.0-beta.1...HEAD
[0.9.0-beta.1]: https://github.com/Nandhan-Golla/Q_Studio_Final/releases/tag/v0.9.0-beta.1
