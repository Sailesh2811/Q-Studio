# Phase 1.5 plan

**Status:** approved 2026-10-22 (with the deviations below; Braket stub kept). **M1–M8 done.**

**Inputs:**
- [`TRUTH_AUDIT.md`](./TRUTH_AUDIT.md): what is fake today and what happens to it.
- [`CUSTOMERS.md`](./CUSTOMERS.md): personas and priorities.
- The Phase 1.5 prompt: §0–§8 and the 15 acceptance criteria.

**Already shipped ahead of M1:** Save / Open / autosave of workflows (`frontend/src/lib/workflow-file.ts`, the File menu, New workflow).

**How every milestone works:**
- It ends with green CI and a commit pushed to `origin/main`.
- Its PR text names the persona and metric for each feature, as `CUSTOMERS.md` requires.
- I only claim a test passed if I ran it.

## Facts that shape the plan

**Machine:** 16 CPU, ~8 GB free RAM, 185 GB free disk. **Docker is not installed yet.** You install Docker Engine before M5. Everything up to M4 runs without it.

**Gaps the audit found:**

| Gap | Where | Consequence |
|---|---|---|
| No persistent store | Runs live in an in-memory dict, so reproducibility and history need a database first. | Persistence is pulled forward into M3. |
| No auth | Share/fork "across two accounts" (criterion 6) needs accounts. | Accounts are pulled forward into M4, not M5. |
| Edge kinds are not in the IR | They are re-derived from port kinds, and `normalise_graph` drops unknown edge fields. | M2 must change the graph schema, the IR and the hash together. |
| `circuit_block` always exposes `unitary` | Even after a `measure` or `reset`. | M2 enforces auto-detected unitarity. |
| Subroutine vs Circuit Block depends on wiring | It is decided per edge, and `mixed_use` forbids both on one node. | It becomes a declared type plus explicit invocation edges. |

## Milestones

### M1: Truth cleanup and CI (≈ 1–2 days) — done

What shipped differs from the list below in two places: the Files panel shows each workflow's `.qstudio.json` (live, read-only), and projects became a real concept kept in this browser (welcome → name → workspace, Recent, rename, close) because "Name your project" needs somewhere to keep the name.

**Personas and metric:** all personas; activation (trust).

1. **Remove the QPU designer.** That covers `components/qpu`, `lib/qpu`, `data/processors.ts`, `data/simulations.ts`, the `qpu` tab kind and the sidebar entry. Remove three.js, katex and gsap if nothing else imports them, and check whether `welcome-screen.tsx` or `main.tsx` do.
2. **Remove mock data and views.** That is:
   - `MOCK_NODES` and its navigator groups;
   - the two mock workflows;
   - Bundles;
   - `project-objects.ts`;
   - `FILE_SOURCES` and the fake project tree;
   - the mock run and results views;
   - `serializeCrystal`;
   - the canned chat.
3. **Clean up the chrome.**
   - Remove the dead menus, the version-control dropdown, rail utilities, status icons, the AI prompt card and dead pillar rows.
   - The project selector renames the project, and the run triangle runs the active workflow.
4. **Wire honest replacements.**
   - Intent screen becomes "Name your project".
   - Welcome Templates open the executable examples, labelled **Example**.
   - Docs links to the docs site.
   - Recent comes from autosave.
   - Explorer **Runs** shows the session's real runs, with the empty state "No runs yet. Run your first workflow".
   - The Files panel lists each workflow as `<name>.qstudio.json` (the real Save envelope, read-only view).
5. **Add the mock check.** That is `scripts/check_mocks.py`, `scripts/mock_allowlist.txt`, its pytest test, and a vitest guard (every catalogue node is executable).
6. **Add CI.** That is `.github/workflows/ci.yml` (jobs listed in TRUTH_AUDIT §G).
7. **Update the docs.** The tour, status and limits pages, and the screenshots of anything removed.

**Acceptance:** criterion 1.

### M2: Formal node and edge semantics, IR v0.2 (≈ 4–5 days) — done

What shipped differs from the text below in four places:

- **Node types** are the three quantum types plus two endpoint types, `measurement` (Measure, Mid-circuit Measure) and `classical` (Result), because the measure and dataflow edges need somewhere to end. `NodeKind` stays as the UI category.
- **Resource estimates** are not stored in the IR: they need each node expanded (and late-bound circuits only exist at run time), so `NodeImpl.resource_estimate()` is served by `POST /graphs/estimate` and shown in the node inspector. The IR stays lean and its hash unaffected.
- **Promotion** is a `promoted: {name, docs, tags}` param on the circuit block (unitary only); saving it to a library is M4.
- **A rejected edge no longer also reports its input as unconnected**, so each mistake gives one message.

**Personas and metric:** student, researcher, developer; activation (clear errors).

**Node contract** (`qstudio_nodes/base.py`, manifests):
- Each manifest declares:
  - `node_type`: `algorithm`, `subroutine` or `circuit_block`;
  - `version` as semver;
  - `metadata`: `author`, `license`, `docs`, `tags`.
- `NodeKind` is kept as a UI category, and the reserved kinds are dropped.
- **`resource_estimate(params, widths)`** returns `{qubits, depth, two_qubit_gates, gate_counts, shots, exact: bool}`.
  - The depth and 2-qubit count come from the *transpiled* circuit when a backend is given (reusing the compiler `Artifact.depth` and `gate_counts`).
  - Otherwise they come from a fragment walk (`assemble.flatten_gates`, extended with `ctrl` expansion and 2-qubit counting), marked `exact: false` and shown with "~".
- **Algorithm nodes** declare:
  - `slots` (accepted types, `is_unitary` required, width relation such as `qreg[n] == search_qubits`);
  - `classical_inputs` and `classical_outputs`;
  - `run_plan()` (stages, loops, boundaries), which comes from the existing stage builder.
- **Subroutine and Circuit Block nodes:**
  - `qreg_in[n]` and `qreg_out[n]`;
  - `is_unitary`, computed by a new recursive `Fragment.is_unitary()`. It is false on `measure`, `reset`, `prep` and `if`, and it recurses into `subs`.
  - `inverse()` and `controlled(k)` are available only when unitary.
- **Circuit blocks** auto-detect unitarity from their composer ops or QASM. A non-unitary block loses its `unitary` output port and can only be wired coherently.
- **Promote to Subroutine.** A circuit block can be promoted to a subroutine (name, docs, params, tests). This writes a library entry in M4; in M2 it is the type change plus validation only.
- **Composites** inherit the strictest type of their contents: they are non-unitary if any inner node is non-unitary.
- **Dual-use nodes** (qft, iqft, circuit_block) are no longer classified by wiring. Using one through an invocation edge calls it, and wiring it coherently composes it. The `mixed_use` ban is lifted, because the IR now records each use separately.

**Four edge kinds** (graph `edges[].kind`, inferred when absent):

| `kind` | From → to | Extra fields | Compiler effect |
|---|---|---|---|
| `dataflow` | Params, Counts, Expectation or Values → classical input | — | Execution boundary (today's classical binding). |
| `compose` | `qreg_out[n]` → `qreg_in[m]` | `qubit_map` (required when n≠m; ancillas are listed explicitly) | Same segment; the mapper relaxes the width check only when a valid map exists. |
| `invoke` | Subroutine or Block → slot or Subroutine | `modifiers: {ctrl, inv, power, repeat}` | Inlined or emitted as a gate definition. Modifiers on a non-unitary node are rejected. |
| `measure` | QReg → Measure node → classical | — | Ends the segment and defines shots and result type. |

**Validation rules.** Each rule is enforced in `dag.py` / `stages.py`, has a reason and a fix hint, and has a test:
- A `compose` edge that crosses an execution boundary is rejected: "qubits cannot survive a measurement; use a Measurement edge or remove the boundary". The fix is to insert a Measure node.
- A modifier on a non-unitary node is rejected. The fix is to remove the modifier, or to remove the measure/reset from the block.
- A qubit mismatch with no map is rejected. The fix opens the mapper.
- A cycle is rejected. The fix wraps it in a Loop node.
- A slot type or width mismatch is rejected, with the expected and actual values shown.

**Schema migration:**
- `graph-v0.2` adds `kind`, `qubit_map` and `modifiers` to `edge`.
- `qstudio-ir/v0.2`:
  - adds `edges[] {from, to, kind, modifiers?, qubit_map?}`;
  - adds `node_type`, `is_unitary` and `resource_estimate` per node;
  - adds `modifiers` per operand;
  - keeps every existing v0.1 field. Edge fields are part of `graph_hash` and `content_hash`.
- `qstudio_build/migrate.py` is a pure `v0_1_to_v0_2(graph)` that infers `kind` from port kinds using the existing `ports.edge_class_for`. `PythonBuildFactory.check` calls it first, so v0.1 files, the examples and Save/Load files keep working. The frontend reads both versions and writes v0.2.
- The golden files are regenerated (`QSTUDIO_UPDATE_GOLDEN=1`), and the native factory is rebuilt. `export_schemas.py` regenerates `port-compat.json` and the manifests.

**UI:**
- Edge styles: grey solid with a data icon; a thick coloured wire with a qubit-count label; dashed into a slot with modifier chips; a meter icon, then grey.
- A legend in the canvas corner.
- An edge inspector with a qubit mapper (an n×m grid, ancillas shown) and modifier toggles.
- Inline errors anchored to the offending node or edge, with a **Fix** button where a fix exists.
- The library is split into Algorithms / Subroutines / My Blocks.

**Acceptance:** criterion 2.

### M3: Run store, preview, history, compare, debugger (≈ 4–5 days) — done

As planned, with these specifics: the store is SQLite (`~/.qstudio/runs.db`, `QSTUDIO_DB`) behind a `Store` interface with a schema version for migrations; runtime in the preview is the median of earlier runs of the *same IR* on the same backend (no fitted model across circuits — a model would be a guess); the calibrated-noise backend is `aer_calibrated` (IBM's `ibm_brisbane` snapshot of 2025-02-26 from qiskit-ibm-runtime, configurable); the debugger runs earlier stages first when a circuit depends on them.

**Personas and metric:** researcher, developer, student; retention.

**Persistence:**
- A `Store` interface with SQLite as the default (stdlib, so tests need nothing installed). Postgres is added in M5 behind the same interface (SQLAlchemy + Alembic, with migrations from day one).
- A run record stores:
  - the IR, `ir_hash` and graph;
  - the `RunConfig`, seed and backend;
  - SDK and node versions and the factory name;
  - per-stage transpiled code (QASM 3 and Python);
  - the results and the started and finished timestamps.
- Run ids become UUIDv7.

**Pre-run preview:**
- `POST /graphs/preview` compiles for the selected backend and returns, per stage: qubits, depth, 2-qubit gates, shots and an estimated runtime.
- The runtime is a fitted model from the run history, labelled "~". With no history it is not shown.
- The battery estimate is added in M6.
- A test asserts that the preview equals the metrics of the circuit the run actually executes (criterion 4).

**History:**
- The run panel at the bottom gets tabs: logs, results, history.
- **Re-run exactly** replays the stored IR, config and seed.
- **Diff** shows a graph diff (nodes and params added, removed or changed) and a result diff (total-variation distance on counts, deltas on expectations).

**Compare backends:**
- One IR goes to Aer ideal, Aer with a calibration-derived noise model (`AerSimulator.from_backend(FakeXxxV2)`, labelled with the device and snapshot), and PennyLane.
- The distributions are overlaid and the TVD is shown.

**Step debugger:**
- Probabilities and statevector after each node of a segment, on `aer_statevector`, for ≤ 20 qubits (above that it is refused with a reason).
- It reuses the stage assembler to cut the circuit at node boundaries.

**Acceptance:** criteria 4 and 5.

### M4: Accounts, library, share/fork, templates, export, palette (≈ 4–5 days) — done

What shipped differs from the text below in three places:

- **Projects stay in the browser** (per account); the server keeps runs, the library, share snapshots and forks. Server-side project sync needs conflict handling and comes with M5's storage work — saying "workflows move to the server" now would overstate it.
- **OIDC** tokens are verified by the API (JWKS, issuer, audience — tested with a generated key), but the browser's sign-in redirect is not built: with no identity provider here it could not be tested. It ships with deployment in M5; the welcome screen accepts a pasted token meanwhile. `QSTUDIO_AUTH=off` (one local user) stays the default for a single machine.
- **Shares are snapshots** with a capability link (anyone holding it can view; no account needed); forking requires an account. Templates are now files (`frontend/src/data/templates`) that the UI ships and CI runs.

**Personas and metric:** all personas; activation and growth.

**Accounts (moved forward from M5):**
- Users, orgs and memberships, with `org_id` on every row and row-level checks in one query helper.
- Dev auth is a local HS256 issuer, enabled only with `QSTUDIO_DEV_AUTH=1`.
- OIDC JWT verification against the issuer's JWKS uses the same middleware.
- Workflows move from browser-only to the server store, still exchanging the same `qstudio-workflow/v1` envelope. Autosave remains the offline fallback.

**Library:**
- Promote a block or composite to a library subroutine, with a semver version, tags and a description.
- A `visibility` flag (`private | org | public`) is stored now, so the public registry later is a flag, not a rewrite.

**Share and fork:**
- A read-only share link opens the graph plus its last results.
- **Fork** copies it into the viewer's org.
- The test uses two dev accounts (criterion 6).

**Templates:**
- VQC→Grover, Shor(15) with IQFT, QAOA MaxCut, VQE H₂ and Bernstein–Vazirani.
- Each runs in CI on Aer and PennyLane (criterion 3).
- VQE H₂ needs a real H₂ Hamiltonian: the standard 2-qubit reduced STO-3G coefficients, cited in the template.

**Export:**
- Qiskit `.py`, PennyLane `.py`, OpenQASM 3 and `.ipynb`.
- Tests execute each exported file and compare its results with the platform run (criterion 10).

**Command palette:** Ctrl/Cmd-K for add node, connect, run, search library, open and save.

**Acceptance:** criteria 3, 6 and 10.

### M5: Queue, cache, multi-tenancy, sandbox, observability (≈ 4–5 days, needs Docker) — done

What shipped differs from the text below in these places:

- **Object storage is RustFS 1.0.3**, not MinIO: MinIO no longer publishes pullable images. Any S3-compatible service works (`QSTUDIO_S3_*`).
- **One API/worker image**; workers take `--kinds sim,qpu`. Building a graph takes milliseconds and stays in the API, so there is no build worker.
- **Plain Redis lists and streams** instead of RQ (fewer moving parts; atomic claim is a conditional `UPDATE` in the store). **psycopg with the existing numbered migrations** instead of SQLAlchemy + Alembic, so SQLite and Postgres share one set of queries.
- **The cache is whole-run** (per org), not per IR segment; build output is not cached (it is cheaper to rebuild than to look up). Only results over 1 MiB go to S3; IR and compiled code stay in Postgres.
- **Secrets are per org** (environments arrive with M7), set through the API; there is no secrets screen yet.
- **The sandbox** is used to import Qiskit code the static importer rejects. It is off inside the compose `api` container, which is deliberately not given the Docker socket.
- **QPU adapters:** the Braket stub stays (your decision, 2026-10-22); IBM gained per-org credentials and cancellation between steps. Vendor-side job cancellation and cost capture move to M6 (cost) and M7.
- **OIDC browser redirect** moves to M7 (deployment), where an identity provider is configured.


**Personas and metric:** developer, enterprise; revenue (enabler).

- **`docker-compose.yml`:** api, worker-build, worker-sim-cpu, worker-qpu, postgres, redis, minio, caddy, plus an optional otel-collector.
- **Queue:** a `JobQueue` interface with an in-process implementation (dev and tests) and Redis/RQ. Workers rebuild from the stored IR. The live log uses a Redis stream and then WebSocket/SSE, so there is no tight polling.
- **Cache:** content-addressed by `sha256(IR segment, backend config, seed, SDK versions)` for build output and for results. Results are cached only when deterministic (statevector, or seeded shots). The UI says "served from cache" (criterion 8).
- **Storage:** Postgres for metadata and S3/MinIO for the IR, transpiled code and results.
- **Secrets:** per-environment secrets are encrypted at rest (AES-GCM with a key from `QSTUDIO_SECRET_KEY`) and write-only in the API. Per-org IBM tokens are passed through `RunConfig`, so `ibm.py` stops reading a process-wide environment variable.
- **Sandbox:** imports stay AST-only (as today). Running user code is a separate path: a throwaway container with `--network none`, CPU, memory and time limits, a read-only rootfs and a non-root user. It is disabled when Docker is absent.
- **QPU adapter layer:** IBM Runtime plus a real Braket adapter behind one interface, with retries, queue status, cancellation and cost capture (Braket can only be tested with AWS credentials).
- **Observability:** OpenTelemetry traces and metrics per stage (build ms, transpile ms, queue wait, execution) and structured JSON logs.

**Acceptance:** criterion 8, plus the infrastructure for 7 and 11–14.

### M6: Batteries (≈ 4–5 days) — done

What shipped differs from the text below in these places:

- **"CPU-seconds" are simulator wall-seconds** per stage on a worker (one worker slot). Thread-level CPU time is not measurable per run when Aer uses several threads, and wall time is what the user can predict and what the preview estimates. `gpu_second` is in the config but unused: no GPU backend is installed.
- **QPU prices ship empty.** Real-hardware runs on a metered server are refused until an operator enters the vendor's price with its source and date; nothing is made up. Exact pre-run drains exist for per-shot/per-task prices; per-second prices are charged on the QPU seconds IBM reports.
- **Plans belong to a workspace (org)**; a user's cosmetics come from the best plan among their workspaces. Billing months are anchored per workspace; assigning a plan starts a new month with its recharge.
- **Boosts are for team workspaces.** Projects still live in the browser, so a "public project" cannot be boosted yet. Boost perks add to the plan's (runs at once, history, priority queue).
- **Alerts are in the app** (widget dot, banner); there is no email.
- **A running run is not stopped** when the battery empties; the ledger can dip slightly below zero and the next run is refused. Failed stages are not charged.
- **Top-up** is the stub the spec asks for ("Payments are not enabled; ask your admin").


**Personas and metric:** all personas; revenue.

- **Config:** `batteries.yaml` defines conversion rates (CPU-seconds, GPU-seconds, QPU shots with vendor passthrough plus a platform fee, storage over quota) and `plans.yaml` defines tiers, recharge amounts, rollover caps, perks and colours. The "What does a battery buy?" panel reads this config.
- **Ledger:**
  - An append-only `battery_ledger` table with `org_id`, `user_id`, `delta`, `reason`, `run_id`, `backend`, `stage` and `ts`.
  - The level is always `SUM(delta)`, never a stored number.
  - Monthly recharge is a scheduled job that writes ledger rows. Rollover is capped.
- **Perks enforced in the API:** simulator qubit limit, concurrent runs, private graphs and library, QPU access, history length, seats. The cosmetic perks (badge, ring, canvas themes, node colours, share-link accent) are stored per user and served with the profile.
- **Boosts and gifts:** both are ledger transfers.
  - **Boost** gives a workspace or project the shared perks, and shows its contributors.
  - **Gift** goes to a user or a class, with an animation on the receiver's side.
- **Spend controls:**
  - per-user and per-org budgets and hard caps that block runs (checked at enqueue);
  - alerts at 50, 80 and 100 %;
  - an explicit confirmation for QPU runs above a threshold, showing the exact drain;
  - a low-battery indicator. Top-up is a stub that says "Payments are not enabled; ask your admin". Plans are assigned by an admin.
- **UI:**
  - a battery widget in the top bar (cells, charge, a real recharge countdown);
  - a usage page with a drains-vs-recharges chart, breakdowns, top-draining workflows and "optimise this" hints computed from real cache-hit data;
  - live drain in the run panel and "0 drained · cached" on a cache hit;
  - a perk showcase.
  - Animations respect `prefers-reduced-motion`.

**Acceptance:** criterion 7.

### M7: Instance deployment (≈ 6–8 days, needs Docker) — done

What shipped differs from the text below in these places:

- **Routing is a gateway in the API**, not dynamic Caddy routes: Caddy sends `*.localhost` and `/i/*` to the API, which checks keys and rate limits, wakes sleeping instances, load-balances replicas and records every request (the metrics' source). Instance containers are not published on the host and accept only the gateway (instance token).
- **The API mounts the Docker socket** (compose) so that `docker compose up` alone can deploy (criterion 11). This gives the API container control of Docker on the machine; documented, with how to turn it off.
- **Inputs are node parameters** typed by the manifests (the graph model has no separate input nodes); outputs are the IR's terminals.
- **Jobs and the result cache live in the replica**, in memory (no shared job store yet).
- **Running instances drain batteries per hour by size** while awake (0 asleep), in addition to per-call compute — the "size presets showing the battery drain rate".
- **Variables are per org and environment** (projects still live in the browser); a change applies on the next deploy.
- **The public tunnel** is implemented (cloudflared quick tunnel, opt-in with an acknowledgement) but was not exercised against the internet.


**Personas and metric:** developer, enterprise; revenue.

- **`DeploymentDriver`** provides `deploy`, `scale`, `stop`, `sleep`, `wake`, `logs`, `metrics`, `rollback` and `destroy`.
  - `local-docker` talks to the Docker Engine API (the `docker` SDK): one image per workflow version, built from the IR plus pinned SDKs.
  - `kubernetes` is the interface plus a stub that raises "not implemented".
- **Laptop safety:**
  - per-instance CPU and memory limits;
  - a maximum instance count from config;
  - sleep after 10 minutes idle, and wake on the first request with a visible "waking up" state;
  - the deployments page shows real host capacity (from the Docker `info` and `stats` APIs).
- **Routing:**
  - Caddy (admin API for dynamic routes) serves `http://<name>-<id>.localhost` and `http://localhost:8080/i/<id>/`.
  - Replicas are load-balanced.
  - The **public tunnel** (cloudflared) is off by default, behind a toggle with a warning, and never enabled automatically.
- **Instance API:**
  - `POST /v1/run`, `POST /v1/jobs`, `GET /v1/jobs/{id}`, `GET /v1/jobs/{id}/events` (SSE), `DELETE /v1/jobs/{id}`;
  - `/v1/health`, `/v1/schema`, `/v1/version`;
  - OpenAPI at `/docs`, generated from the workflow's classical inputs and outputs;
  - HMAC-signed webhooks;
  - per-instance API keys (create, name, revoke, last used) with per-key rate limits;
  - every call drains through the ledger and returns `X-Batteries-Used` and `X-Cache` headers.
- **Control plane:** `/v1/instances…`, deployments, rollback, logs, metrics, keys and variables.
- **Railway feel:**
  - a deployments timeline with streaming build logs and status;
  - one-click rollback and a version diff;
  - environments (development, staging, production) with promote;
  - encrypted variables;
  - live logs with search;
  - real charts (requests, p50/p95, errors, cache hit rate, queue wait, batteries);
  - a project board;
  - size presets showing the battery drain rate;
  - generated curl, Python and JS snippets, and a "Try it" panel;
  - deploy from a template.
- **CLI:** `qstudio` (Typer) with `login`, `deploy`, `logs -f`, `rollback`, `keys create`, `env set` and `instances ls`.

**Acceptance:** criteria 11–15.

### M8: Load test and docs (≈ 2 days) — done

What shipped differs from the text below in these places:

- **The load generator is an asyncio script** (`bench/load/load.py`, httpx + websockets, several processes), not Locust: it follows each run over the same WebSocket the canvas uses and reads the server-side queue and execution times from the run record, which Locust's request-centric statistics do not capture. Clients are spread over many dev accounts so that the Free plan's 2-runs-at-once limit holds (multi-tenant load with metering on).
- **1,000 concurrent clients were reached** (0 errors on the default stack, 1 in 2,881 when scaled); throughput is CPU-bound at 17–48 uncached runs/s on this laptop. Six bottlenecks found on the way were fixed and are listed in [SCALE](/SCALE).
- **Docs became interactive** (your request, 2026-10-22): an API playground on a real server, an in-browser circuit lab, a node and port explorer, a cost calculator, live widgets in two tutorials; `npm run dev` proxies `/api` so they work against a local API, and the platform serves the docs at `/docs/`.


- **Load test:** `bench/load/` uses Locust against the compose stack, targeting 1,000 concurrent small simulator runs. `docs/SCALE.md` records only measured numbers: throughput, p50/p95, queue wait and cache-hit effect, with the hardware stated. A laptop with ~8 GB free may not reach 1,000 concurrent; if it doesn't, the document says where it saturated and why.
- **Docs:** the docs site gains pages for semantics, history, library, batteries, deployment and the CLI.

**Acceptance:** criterion 9.

## Acceptance matrix

| # | Criterion | Milestone | Proof |
|---|---|---|---|
| 1 | Truth audit complete, mock CI passes | M1 | `check_mocks --check` in CI, plus the vitest guard |
| 2 | 3 node and 4 edge types end to end; invalid cases rejected | M2 | `tests/unit/test_semantics.py`, one test per rule, plus acceptance graphs |
| 3 | Templates green on Aer and PennyLane | M4 | `tests/acceptance/test_templates.py` (CI job) |
| 4 | Preview matches transpiled metrics | M3 | Test comparing `/graphs/preview` with the executed artifact |
| 5 | History, re-run exactly, diff | M3 | API tests: re-run gives an identical IR hash and seeded results; diff fixtures |
| 6 | Share and fork across two accounts | M4 | Two dev-auth users in an integration test |
| 7 | Ledger, derived levels, perks enforced, caps block, displays match | M6 | ✅ `test_batteries.py`: levels = SUM(ledger); every recharge/drain/cap/storage/gift/boost is a row; each perk refused with the unlocking plan; empty battery and budgets block runs; streamed drain events = ledger rows = the run record's drain; a cache hit records a 0 row and shows "0 drained · cached" (browser check) |
| 8 | Cache hit verified and shown | M5 | ✅ `test_scale.py`: the second identical run reports `X-Cache: hit`, the same result and a `cache_hit` event; the UI shows "Served from cache" (browser check). "0 drained" is checked in `test_batteries.py` (M6) |
| 9 | Load test documented | M8 | ✅ `docs/SCALE.md`, quoting the summaries in `bench/load/results/` (per-run samples alongside, git-ignored) |
| 10 | Exports runnable | M4 | Tests execute the `.py` and `.ipynb` exports (nbclient) and parse the QASM 3 |
| 11 | `docker compose up` and deploy VQC→Grover → URL, docs, key | M7 | ✅ `tests/integration/test_deploy.py` (real container, `*.localhost` resolves, `/docs`, key) |
| 12 | Sync, async + SSE, cancel, signed webhook | M7 | ✅ same, plus `test_instances.py`; the webhook is received on the host and its HMAC verified |
| 13 | Rollback keeps URL and keys; promote works | M7 | ✅ same: URL and key unchanged after rollback, `/v1/version` is v1's IR; production instance from the same image |
| 14 | Sleep and wake; limits enforced; logs and metrics match the container | M7 | ✅ same: containers stop/start, NanoCpus/Memory/read-only from Docker, memory vs `docker stats`, replica cap (unit) |
| 15 | CLI deploys, tails, rolls back, manages keys and vars | M7 | ✅ installed `qstudio` against the compose stack, and the full command set in `test_instances.py` |

## Deviations from the prompt (for your approval)

1. **Milestone order:**
   - Persistence (SQLite behind a `Store` interface) moves into M3, because history and re-run need it.
   - Accounts and orgs move into M4, because share/fork across two accounts needs them.
   - M5 keeps the queue, cache, Postgres, S3, sandbox and observability.
2. **Estimated runtime and cost:**
   - Runtime is shown only once there is run history to fit, and is labelled "~".
   - "Real pricing" for QPUs comes from `batteries.yaml`, which you fill from the vendor's published price list with its date. IBM and AWS do not expose a pricing API, so a hard-coded number would be fake.
3. **"Real calibration-derived noise model":** this uses the calibration snapshots bundled with Qiskit's fake backends, labelled with the device and date. Live calibration needs IBM credentials, and works when a token is set.
4. **Load-test target:** 1,000 concurrent runs is attempted. The result is reported as measured, including if this laptop saturates earlier.

## Open questions

1. ~~Braket~~: kept as the labelled stub (2026-10-22).
2. ~~Docker~~: installed (2026-10-22).
3. ~~Approve~~: approved 2026-10-22.
