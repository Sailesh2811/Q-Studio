# State of the platform (Phase 1.6, M0)

Written on 2026-10-23 at commit `8c05025`. It is based on running the system, not just reading the code.

Every number below comes from a result file in `bench/state/results/`, produced by the scripts in `bench/state/`:

| script | what it does | result file |
|---|---|---|
| `inventory.py` | one real request per route group | `inventory.json` |
| `measure.py` | timings, 5 runs each | `compose-2workers.json` |
| `walkthrough.py` | persona tasks in a real browser | `walkthroughs.json` |
| `menos_probe.py` | MENOS 1.2.0 on this machine | `menos_probe.json` |

Re-run any of them to check a number.

> **Note (after M1 and M2):** `inventory.json` was re-run once M1 and M2 were built, so it now shows the fixed state. The sandbox answers, and the tunnel is locked (423) rather than merely asking for an acknowledgement (428). The M0 findings below describe the system at `8c05025`.

## Setup

| | |
|---|---|
| machine | AMD Ryzen 7 170, 16 hardware threads, 14 GiB RAM, NVIDIA RTX 3050 Laptop GPU; Linux 7.0, Docker 29.9.2 |
| stack | `docker compose` (project `ci-sim`): Caddy → 1 API process → Redis queue → 2 workers; Postgres 17, Redis 8, RustFS (S3); `QSTUDIO_AUTH=dev`; Batteries on |
| accounts | fresh dev accounts on the Free plan, unless stated |
| browser | Chromium (Playwright 1.58), 1500 × 900 |

The platform image rebuild took **3 min 39 s**. A restart of the API container until `/health` answers takes **2.1–2.6 s**, over 3 restarts.

Image sizes:
- `qstudio-api` (also used by the workers and instances): **1.31 GB**;
- `qstudio-web`: **117 MB**;
- `qstudio-sandbox`: **538 MB**.

---

## 1. Inventory

### HTTP API
The API has **83 HTTP routes** (from the OpenAPI document) plus 1 WebSocket (`/runs/{id}/log`). On top of those:
- `/internal/instances/{id}/usage`, which instances use to report metering;
- each instance's own API (`/v1/health`, `/v1/run`, `/v1/jobs`, …).

`inventory.py` made 107 checks with real payloads. Every route group answers end to end:

| group | routes | result | evidence |
|---|---|---|---|
| platform, catalogue | `/health`, `/auth/config`, `/nodes` (21 nodes), `/ports/compat`, `/backends`, `/sandbox` | works | 2–4 ms each |
| graphs | `validate`, `build`, `compile`, `estimate`, `node-code`, `preview`, `debug` | works | build 4.9 ms, compile 100 ms, debug 276 ms (Grover) |
| export | `qiskit`, `pennylane`, `qasm3`, `notebook` | works | 5–13 ms |
| import | `/qasm/parse`, `/circuits/import` (AST) | works | 4–5 ms |
| import, sandboxed | `/circuits/import` with `sandbox: true` | **broken in compose**: 503 "Docker is not installed on the API host" | see §4, F8 |
| runs | `POST /runs`, WebSocket log, `GET /runs`, `GET /runs/{id}`, rerun, diff, cancel, result cache | works | all 12 templates succeed; an identical seeded run is served from the cache |
| compare | `POST /compare`, `GET /compare/{id}` | **partial**: 3 backends are always refused on Free | §4, F1 |
| accounts | `/me`, `/me/profile`, `/orgs`, members | works; plan limits apply (canvas themes and extra seats are paid perks) | 402 with an `unlocked_by` hint |
| library | create, list, get, patch, delete | works; **the default visibility is refused on Free** | §4, F2 |
| shares | create, list, get, fork, revoke | works | another account can open and fork |
| secrets | put, list, delete | works | the value never appears in `GET /secrets`; another tenant can't see the name |
| batteries | status, config, ledger, usage, budgets, gifts, boosts | works | gift: −1 from the sender, +1 to the receiver, in both ledgers |
| admin | `/admin/orgs`, plan, grant | works (403 unless the user is in `QSTUDIO_ADMINS`) | |
| instances | config, capacity, templates, create, get, list, deployments, logs, metrics, schema, keys, sleep, wake, patch, delete, variables | works | deploy → live in **11.0 s**, wake **2.2 s**, sleep 0.78 s |
| instance runtime | `POST /v1/run` on `<id>.localhost` and `/i/<id>/` | works; no key → 401 | first Grover call 2.59 s, with `x-batteries-used` set |
| tunnel | `POST /v1/instances/{id}/tunnel` without acknowledgement | refused (428), as designed | it is **not locked**: with the acknowledgement it would open (§4, F9) |
| tenancy | another account reading runs, library items, instances, secrets | refused (404) or not listed | |

### CLI (`qstudio`)
All 11 commands were run against the stack.

These worked:
- `login`
- `templates`
- `sizes`
- `deploy --template` (live in 10.8 s)
- `instances ls`
- `keys create` and `keys ls`
- `env set`, `env ls` and `env unset`
- `logs`
- `deploy --instance --file`
- `promote --to staging`
- `instances rm --yes`

Two caveats:
- **`rollback`** answered "No such earlier deployment". The new deployment was the same graph, so there was no earlier version to go back to. Rollback with distinct versions is covered by `tests/integration/test_deploy.py`, and was not repeated here.
- **The CLI only talks to a running API.** It has no `validate`, `build`, `run` or `verify` on local files (§5 of the phase prompt).

### UI
These were exercised in a real browser:
- **Welcome, sign-in and project name**
- **Workspace shell:** rail, project tree with 12 examples, tabs, File menu, top-bar Deploy, the battery widget
- **Canvas:** nodes, edges, and the inspector (via right-click → Settings)
- **Workflow views:** Run (with the pre-run cost table), Results, History (with diff), Compare, Debug (step-through)
- **Export:** Qiskit and notebook downloads
- **Share dialog**, and the share screen with fork
- **Batteries page:** budget, gift, usage, ledger table
- **Deployments and the instance page:** Overview with Try it, Deployments, Keys, Settings including remove

Not exercised in M0, and last verified in their Phase 1.5 milestones:
- the circuit composer;
- the block code panes;
- the Components and Files rail sections;
- the plans page;
- the command palette;
- instance Metrics, Logs and Variables tabs (their APIs answer, see above).

### Backends, nodes, compilers
- **Backends** (entry points in `qstudio_exec`):
  - `aer_statevector`, `aer_shots`, `aer_noisy`, `aer_calibrated`;
  - `pennylane_default`, `pennylane_lightning`;
  - `ibm_runtime`, which is unavailable without a token and says so;
  - `braket`, a labelled stub.
- **Nodes:** 21 in `GET /nodes`.
- **Compilers:** SDK adapters `qiskit` and `pennylane`. There is no pytket and no compiler interface; transpile is called directly in 7 places.

---

## 2. Walkthroughs

Each persona from `docs/CUSTOMERS.md` used a fresh account and the UI only, timed step by step (`walkthroughs.json`).

Some runs were served from the result cache because an earlier attempt had run the same seeded graph. That's why several "run it" steps take under 0.3 s. Uncached timings are in §3.

### Student: open a template, run, step through, change a parameter, re-run
Passed, in 2.7 s of interaction.

| step | time | note |
|---|---|---|
| open Grover, run, read results | 0.3 s | |
| step through in Debug | 0.26 s | "After search (grover)", with the statevector shown |
| change a parameter (marked 101 → 110) | 0.19 s | **friction:** clicking or double-clicking a node opens nothing. Parameters are only reachable through right-click → *Settings*, and nothing on screen says so (F4) |
| re-run, and the result shows 110 | 0.2 s | |

### Researcher: ideal vs noisy, history diff, share link
3 of 4 tasks passed.

| step | time | note |
|---|---|---|
| compare `aer_shots` vs `aer_noisy` | 0.23 s | works once the default selection is changed |
| compare with the default selection | 3.2 s | **bug:** the default is 3 backends, and Free allows 2 runs at once. It is always refused, with "0 run(s) already queued or running … Wait for one to finish", which is wrong advice: waiting never helps (F1) |
| run twice, diff in History | 1.5 s | works. The legend "total-variation distance: 0 same, 1 disjoint" reads like a result rather than a scale (F14) |
| share link | 0.14 s | works |

### Developer: VQC → Grover, export, deploy, key, call the API
All steps completed, in 48 s.

| step | time | note |
|---|---|---|
| run VQC → Grover | 0.24 s (cached); uncached **3.9 s** (§3) | |
| export Qiskit script, export notebook | 0.15 s each | **friction:** every download is followed by a modal "Downloaded …" dialog that has to be closed before anything else can be clicked (F5) |
| deploy as instance, until live | 11.6 s | |
| create key, "Try it" | **32.2 s → 202** | **friction:** on the default `small` size (0.5 CPU), training takes longer than the 30 s synchronous limit, so the first call returns 202 with a job id and no result. The UI shows the 202 but does not follow the job (F6) |
| remove the instance | 2.2 s | |

### Enterprise R&D: org budget, blocked run, ledger
Passed, in 8.6 s.

| step | time | note |
|---|---|---|
| set an org monthly budget | 0.29 s | **friction:** the field's `step` is 0.01, so 0.001 is silently refused by the browser and nothing happens (F7) |
| run until refused | 6.3 s | "This org's monthly budget of 0.01 batteries is used up." |
| ledger by backend | 0.2 s | works |

### Educator: class workspace, gift, read-only link that students fork
3 of 4 tasks passed.

| step | time | note |
|---|---|---|
| create a class or team workspace | — | **gap:** no UI for it. `POST /orgs` exists, but the user menu only offers Batteries, Plans and Sign out (F3) |
| gift a battery to a student | 0.19 s | works; the ledgers show −1 and +1 |
| share link; a second account opens it and forks | 2.9 s | works |

---

## 3. Measurements

Medians of 5 runs; chain-1000 used 3. All runs used `no_cache`, so every one really executed. The default backend was `aer_statevector`, with 2 workers and an otherwise idle stack. Times are in ms.

| graph | nodes | build | compile (API) | submit | queue wait | exec | of which compile | of which simulate | end to end |
|---|---|---|---|---|---|---|---|---|---|
| grover_builtin | 2 | 3.8 | 63.3 | 11.1 | 2.6 | 68.8 | 58.5 | 2.1 | 80.8 |
| custom_oracle_grover | 3 | 4.2 | 65.5 | 11.2 | 2.6 | 72.9 | 62.0 | 2.6 | 84.2 |
| nested_composites | 3 | 3.6 | 63.0 | 9.8 | 2.8 | 67.2 | 56.9 | 2.1 | 77.8 |
| qft_roundtrip | 4 | 3.6 | 62.8 | 10.0 | 2.6 | 71.1 | 59.9 | 2.5 | 81.6 |
| qpe_t_gate | 3 | 4.1 | 65.5 | 10.3 | 2.6 | 71.3 | 60.6 | 2.3 | 82.0 |
| two_stage_bridge | 5 | 3.6 | 62.2 | 10.2 | 2.8 | 134 | 115 | 4.2 | 145 |
| dynamic_feedforward | 4 | 4.0 | 61.6 | 10.4 | 2.7 | 198 | 57.7 | 129 | 209 |
| shor_iqft_composite | 2 | 4.2 | 128 | 9.6 | 1.9 | 221 | 122 | 62.0 | 233 |
| shor_nested_composites | 2 | 3.9 | 126 | 10.1 | 2.7 | 226 | 123 | 62.5 | 240 |
| vqe_demo (hybrid) | 1 | 3.9 | 3.8 | 8.1 | 1.5 | 425 | — | — | 436 |
| qaoa_maxcut (hybrid) | 1 | 3.8 | 3.4 | 7.9 | 1.7 | 536 | — | — | 546 |
| vqc_grover (hybrid + quantum) | 4 | 4.2 | 3.7 | 8.2 | 1.6 | 3,870 | 60.6 | 1.9 | 3,880 |
| chain-10 (QFT/IQFT) | 10 | 4.9 | 66.6 | 10.4 | 2.6 | 75.5 | 63.3 | 3.6 | 87.1 |
| chain-100 | 100 | 9.2 | 106 | 18.0 | 4.3 | 136 | 96.3 | 26.2 | 155 |
| chain-1000 | 1000 | 49.0 | 618 | 71.1 | 10.6 | 862 | 536 | 254 | 997 |

p95 values are in the result file. The largest p95/p50 gap was the Shor compile, 250 vs 128 ms.

What the table says:
- **Compile dominates small runs.** About 60 ms of a 70 ms run is Qiskit transpile, repeated on every run, because nothing caches compiled artifacts. Simulation of these circuits takes 2–4 ms.
- **The Build Factory scales:** 1,000 nodes build in 49 ms. Compile grows to 0.6 s and simulation to 0.25 s, and the whole run finishes in about 1 s.
- **Hybrid stages report no breakdown.** VQE, QAOA and VQC return no `compile_ms` or `run_ms`, so the 3.9 s of VQC → Grover can't be split between transpile, simulate and optimizer from the record. Only a log line every 25 iterations exists.
- **Queue wait is 2–11 ms** on an idle stack. Under load, see `docs/SCALE.md`.

Other measurements:

| | |
|---|---|
| API latency (50 calls each), p50 / p95 | `/health` 1.9 / 2.6 ms, `/nodes` 2.6 / 3.4 ms, `/backends` 2.4 / 2.6 ms |
| instance deploy → live (Grover) | 11.0 s (`measure.py`), 11.1 s (inventory), 11.6 s and 10.8 s (UI, CLI) |
| instance sleep, then wake → live | 0.78 s, then 2.2 s |
| instance metrics endpoint | **1,021 ms** (it reads `docker stats` on each request) |
| first call to a fresh Grover instance | 2.59 s; a cached repeat takes 25 ms |
| VQC → Grover instance on `small` | > 30 s for the first call, so 202 (§2) |

### MENOS 1.2.0 on this machine
Run in a scratch environment with Qiskit 2.5.2 (`menos_probe.json`); it is not integrated yet.

| case | result |
|---|---|
| GHZ-50, 1,000 shots | planner chose **MPS** over stabilizer (dense infeasible: "requires 18014398509481984 bytes, budget is 7752503296"). Execute 0.3 ms; **wall 0.57 s, almost all first-call setup** |
| 60-qubit low-entanglement brickwork (depth 9) | MPS, 4 ms execute, 20 ms wall |
| GHZ-40 statevector | refused with `ResourceExceededError` and a reason per engine: "dense requires 17592186044416 bytes … the MPS engine cannot produce a statevector …" |
| `MENOSBackend` Bell counts | works, 0.7 ms |
| `MENOSSampler` (SamplerV2) | **works**, although the docs' Limitations page says there is no SamplerV2 |
| `MENOSEstimator` ⟨ZZ⟩ | 1.0 |
| `MENOSEstimator` with parameter values | refused: "bind all parameters first" |
| mid-circuit measure and reset | refused: "operation 2 (reset): not a MENOS-supported named gate … Try transpile(qc, backend) first". Transpiling can't help: reset is unsupported |

`explain()` lists each candidate engine as feasible or not, with the reason, the winner, and estimated vs actual memory and time. That is enough to drive the "show the plan" UI.

---

## 4. What went wrong

### Bugs and friction found by running it
| id | finding | who it hurts | severity × impact |
|---|---|---|---|
| F1 | Compare preselects 3 backends; on Free (2 concurrent runs) it is **always** refused, with a wrong "wait for one to finish" message | researcher, student | high |
| F4 | Node parameters are only reachable through right-click → Settings; click and double-click do nothing on algorithm nodes | student, everyone | high |
| F6 | Instance "Try it" returns 202 after 30 s on `small` for VQC → Grover, and the UI doesn't follow the job to its result | developer | high |
| F2 | The library "save" dialog defaults to `private`, which Free refuses (402): the default action fails | student, educator | medium |
| F3 | No UI to create a team or class workspace (API only) | educator, enterprise | medium |
| F9 | The public tunnel can be switched on today. Phase 1.6 requires it locked until a human security sign-off | security | high (policy) |
| F8 | Sandboxed Qiskit import shells out to the `docker` CLI, which the API image doesn't contain. In compose it is always "unavailable", although the Docker socket is mounted (instances use the Docker SDK) | researcher (code import) | medium |
| F5 | Every export download is followed by a blocking modal dialog | developer | low |
| F7 | The budget field's `step=0.01` silently blocks smaller budgets | enterprise | low |
| F14 | The diff legend "total-variation distance: 0 same, 1 disjoint" reads as a result | researcher | low |
| F15 | The product had one name in the app header and another in the docs (resolved 2026-11-09: **Qaulium Studio** everywhere, see `docs/release/NAMING.md`) | everyone | low |

### Design decisions that will block scale or the classical part
| id | finding | where | effect |
|---|---|---|---|
| D1 | **No compiled-artifact cache.** Every run re-transpiles (~60 ms of a 70 ms run); transpile is called in 7 places with levels hard-coded per backend | `qiskit_adapter.py:199`, `aer.py`, `ibm.py`, `debug.py`, `node_code.py`, `export.py`, `preview.py` | the hot path costs ~10× the simulation; no single place to add a compiler choice, a check or a cache |
| D2 | **Classical stages are pass-throughs.** `run_classical` forwards its inputs (`runner.py:341`); classical values are JSON in an in-memory dict, ports have no units or shapes, and there is no array format | `qstudio_exec/runner.py`, `schemas/port-compat.json` | there is no place yet for a real classical node |
| D3 | **Variational loops can't be observed or controlled:** no per-iteration events, no pause, resume or checkpoint, no battery or time cap inside the loop; COBYLA and SPSA only | `library/variational.py`, `library/hybrid.py` | long trainings are opaque and can't be resumed |
| D4 | **`queued` and `running` aren't pushed as events**; the UI learns them from the record. Stage kinds (compile vs route vs simulate vs measure) aren't distinguished in events | `runs.py`, `runner.py` | the UI can't show what the platform is actually doing (needed by Q-Orbs) |
| D5 | ~~Two Build Factories kept in step by hand~~ **Corrected in M4:** the native factory is *generated* from `qstudio_build` at build time (`qstudio_build_native/setup.py` copies and compiles the modules), so the two cannot drift. An IR change is made once; the swap conformance test still runs both | `qstudio_build`, `qstudio_build_native/setup.py` | none; this M0 finding was wrong |
| D6 | **Instance jobs live in replica memory** (`runtime.py:110`); the gateway asks each replica. A sleep or restart loses job results | `instances/runtime.py` | sweeps through `POST /v1/jobs` (§9) need persisted job results |
| D7 | **The UI polls**: deployments every 5 s, instance page every 4 s, batteries every 60 s | `deployments-page.tsx:60`, `instance-page.tsx:79`, `use-batteries.ts:32` | load grows with open tabs, not with work |
| D8 | **One 1.31 GB image** serves API, workers and instances | `deploy/api.Dockerfile` | slower instance builds; SDK stacks can't be isolated if they ever conflict |
| D9 | **The app is dark-only;** there are no light-theme tokens | `styles/index.css`, `index.html` | Q-Orbs' light theme only shows on its demo page until the app gets a light theme |

### Duplicated logic and leftovers
- **Transpile:** called in 7 places (D1).
- **Factory twins** (D5): not a duplication after all; see the correction in the table above.
- **Docker access, two ways:** the CLI in `sandbox.py` and the SDK in `instances/drivers.py` (F8).
- **AI leftovers:**
  - dead `--assistant-*` colour tokens and `assistant.*` Tailwind keys;
  - comments about an "AI card", a "prompt card" and an "intent screen";
  - `Sparkles` as the fallback node icon.

  None is visible as an AI feature, but they go in M1.
- **Stale or leftover names:**
  - `qstudio_build/__init__.py` docstring says `qstudio-ir/v0.1`;
  - `crystalOpen` prop name in `studio-shell.tsx`;
  - ungrammatical port-compat reasons ("a Expectation").

### Tests
| suite | result | flakiness |
|---|---|---|
| `pytest` (default selection) | **326 passed, 6 skipped**, ×3; 119.5 s, 98.7 s, 86.6 s | none: identical results in 3 runs |
| `vitest` | 69 passed ×3 | none |
| `tsc --noEmit`, `biome lint` | clean | |
| `check_mocks.py` | passes | |
| `pytest` under **Qiskit 2.5.2 + menos[qiskit] 1.2.0** (scratch venv) | **339 passed, 5 skipped** (the native factory was installed there); conformance **25 passed**, so golden IR is identical | |

Missing tests:
- **Skipped by default:** the 6 skips are tests that need Docker, the native factory, or the integration stack (`QSTUDIO_IT_*`). They run in CI's integration jobs, not locally.
- **No DOM, component or visual tests:** vitest runs in node, only `*.test.ts`.
- **No browser end-to-end test in CI.** The walkthroughs above are the first scripted ones.
- **No test that a template still produces the right answer.** Golden files pin the IR, not the results.

### Dependencies
- **MENOS 1.2.0 pins `qiskit==2.5.2`;** the platform pins 2.6.0. Qiskit Aer 0.18.0, IBM Runtime 0.50.0 and pytket-qiskit all accept 2.5.2. The whole suite and the golden IR pass on 2.5.2, so the agreed re-pin is safe.
- **MENOS's `noise` extra pins `qiskit-aer==0.17.2`;** the platform uses 0.18.0. Noisy runs therefore stay on Aer and don't use MENOS's noise path.
- **MENOS declares `twine>=7.0.0` as a runtime dependency.** This is a packaging bug, recorded for `docs/menos_issues.md`.

---

## 5. Truth audit re-check
- `scripts/check_mocks.py` passes.
- A fresh search for `fake`, `mock`, `lorem`, `TODO`, `FIXME`, `dummy` and `coming soon` across `frontend/src` and `backend` found only the allow-listed IBM fake device (labelled) and the Braket stub (labelled).
- Every `setTimeout` and `setInterval` in the UI is a debounce, a poll or a "copied" flash. None drives progress or results.
- Nothing fake has come back since `TRUTH_AUDIT.md`.
- The UI polling (D7) is real data, refreshed inefficiently, not fake data.

---

## 6. Ranked fix list

### Fix before the Phase 1.6 features (in M1)
1. **F9:** lock the public tunnel in code until `docs/SECURITY_SIGNOFF.md` exists. Policy for this phase.
2. **F1:** Compare preselects at most the plan's concurrency and queues the rest, or says exactly why not.
3. **F4:** a click on a node opens its parameters; the context menu stays as a shortcut.
4. **F6:** "Try it" follows a 202 to the job's result; the instance page says the call became a job and why.
5. **D4:** push `queued` (with position), `running`, and stage-phase events (compile, simulate, measure). Q-Orbs and the run panel depend on them.
6. **F2:** library save defaults to the most private visibility the plan allows.
7. **F3:** a "New team or class" entry in the user menu, with the plan's seat limit shown up front.
8. **F8:** sandbox through the Docker SDK, like instances. M9's sandbox-escape tests need a working sandbox.
9. **AI leftovers removed;** an empty, documented plugin slot added.
10. **F5, F7, F14, F15:** a non-modal "downloaded" notice, a budget step of 0.000001, clearer legend copy, and one product name in the UI.

### Fix during Phase 1.6 (in the milestone that owns it)
| item | milestone |
|---|---|
| D1: one compiler interface, compile cache | M7 and §11 |
| D3: loop observability and control | M3 |
| D2: classical contract | M6 |
| D5: (corrected: the native factory is generated, nothing to sync) | — |
| D6: persisted instance jobs, for sweeps | M8 |
| D7: replace polling with server-pushed events where a page is open | M11 |
| D8: separate the image only if a stack conflicts (none does today) | M2 |
| D9: Q-Orbs support light; an app light theme is out of scope unless requested | M1 |
