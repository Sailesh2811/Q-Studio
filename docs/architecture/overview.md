# Architecture overview

> **Status:** describes the release candidate of Phase 2.5 (`release-hardening`, 2026-11-09). What each feature's
> status is (Shipped, Beta, Not in this release) is in [Feature disposition](/release/FEATURE_DISPOSITION).

The diagrams below are written in Mermaid. They render on GitHub; this docs site shows their source.

## The services

In production, Qaulium Studio runs as a set of services on Railway (the full list, with health checks and replicas,
is [Services](/release/SERVICES)). Every Studio Python service runs the same image with a different role
(`python -m qstudio_api.start <role>`).

```mermaid
flowchart LR
  U[Browser or CLI] -->|HTTPS| W[web: Caddy<br/>app, docs, /api proxy]
  U -->|sign-in| SB[(Supabase<br/>customer project)]
  W --> A[api<br/>HTTP API, WebSockets]
  A -->|verify tokens| SB
  A --> PG[(PostgreSQL)]
  A --> R[(Redis / Valkey<br/>queues, events,<br/>rate limits)]
  A --> B[(Object storage<br/>results, datasets,<br/>artifacts)]
  S[scheduler<br/>background loops,<br/>leader lock] --> PG
  S --> R
  WS[worker-sim<br/>simulator, loop,<br/>sweep jobs] --> R
  WS --> PG
  WS --> B
  WQ[worker-qpu<br/>hardware jobs] --> R
  WQ --> PG
  WQ -->|the organization's<br/>own IBM key| IBM[IBM Quantum]
  A -.-> M[Monitor stores:<br/>metrics, logs,<br/>otel-collector]
  ADM[Qaulium Admin<br/>separate app] -->|admin contract role,<br/>admin_contract schema only| PG
```

| Service | What it does |
|---|---|
| `web` | Caddy: serves the app and the docs, proxies `/api`, sets security headers. The only public service. |
| `api` | The HTTP API and WebSockets. |
| `worker-sim` | Runs simulator, variational-loop and sweep jobs from the queue. |
| `worker-qpu` | Runs real-hardware (IBM Quantum) jobs. Hardware is off by default in production; an operator turns it on. |
| `scheduler` | Every background loop: battery recharges, sweepers, the queue and hardware reapers, the catalog sync, account policy. One replica holds a leader lock; a second waits on standby. |
| PostgreSQL | The platform database, including the append-only batteries ledger. |
| Redis (Valkey-compatible) | Run queues with leases, the event bus, rate-limit counters, cancel flags. |
| Object storage | Run results, datasets and artifacts. |
| Monitor stores | Metrics, logs and the OpenTelemetry collector. |
| `migrate` | The release step: checks the settings, backs up, then migrates. Not a long-running service. |

Outside the platform:

- **Supabase** (hosted) signs people in: email and Google. The API verifies its tokens.
- **IBM Quantum** runs hardware jobs with the organization's own key, stored as an org secret. The platform holds no
  shared IBM key in production.
- **Qaulium Admin** is a separate application in its own repository, for staff. It reaches Studio only through the
  admin contract: one database role that can use the `admin_contract` schema and nothing else
  ([Admin contract](/architecture/ADMIN_CONTRACT)).

There is no MCP server, no Node Forge and no QEC in this release, and no GPU workers.

On a laptop, `qstudio serve` or `docker compose up` runs the same API with SQLite or PostgreSQL. A laptop install also
keeps the features that are not in this release in production (instances, Storage, Compute, Databases, Functions).

## A run, end to end

```mermaid
flowchart TD
  G[Graph JSON from the canvas,<br/>the Python library or a .qgraph.yaml file] --> BF[Build Factory:<br/>graph → DAG → IR, validate, route]
  BF --> IR[IR qstudio-ir/v0.4<br/>deterministic, content hash]
  IR --> MW[Middleware stages S0 to S9]
  MW --> Q[Run queue<br/>Redis, with a lease]
  Q --> X[Worker executes each stage:<br/>compile, then run on the backend]
  X --> L[Batteries ledger:<br/>drain per stage]
  X --> AR[Results and artifacts<br/>in object storage]
  X --> EV[Run events over<br/>the WebSocket]
  AR --> PV[Provenance bundle]
```

1. The canvas, the Code view, the Python library or a `.qgraph.yaml` file gives a [graph](/reference/graph-format).
2. `POST /runs` builds the [IR](/reference/ir), checks the battery, the plan's limits and, for real hardware, the
   person's recorded approval. Admission and the battery debit are atomic per organization.
3. The run passes the middleware stages S0 to S9 (`config/middleware.yaml`). S0 (spec) and S1 (gates) **warn**;
   S7 (execute) **enforces**; the others **observe**. S2 (data loading), S3 (compression) and S5 (error suppression)
   are observe-only and did not act on any template in the 50-run sample (`docs/middleware/PROMOTION.md`). An
   observe stage records what it would do and changes nothing. `QSTUDIO_PIPELINE=legacy` runs the previous code
   path instead.
4. A worker takes the run from the queue under a lease, with a heartbeat. If the worker dies, the lease expires and
   the reaper requeues or fails the run.
5. For each stage, the worker compiles the circuit for the backend (Qiskit or pytket compilers; Qiskit and PennyLane
   adapters) and runs it on MENOS, Aer, PennyLane or IBM Quantum. Classical results pass to later stages through
   the IR's bindings.
6. Each finished stage drains the battery in the ledger. A run's outputs are saved as artifacts, events stream to the
   browser, and a provenance bundle can be built from the record.

## Trust boundaries

The threat model names each place where data crosses from one party to another (TB1 to TB12): the internet and
`web`, `web` and `api`, tenant data, the data stores, Supabase, Groq, model output, IBM Quantum, Qaulium Admin and
CI. The table, with a diagram, is [Threat model: trust boundaries](/THREAT_MODEL#_1-2-trust-boundaries). The
security sign-off package builds on it ([Security sign-off](/release/SECURITY_SIGNOFF_PACKAGE)).

## Packages

| Package | Responsibility |
|---|---|
| `qstudio_nodes` | typed ports and the connection rule table, node manifests and classes, the circuit fragment model, the stage assembler |
| `qstudio_build` | the **Build Factory**: graph → DAG → IR, validation and routing |
| `qstudio_build_native` | a compiled Build Factory with the same interface (not in this release in production) |
| `qstudio_compile` | SDK adapters: fragment → Qiskit or PennyLane code and objects |
| `qstudio_exec` | backends (MENOS, Aer, PennyLane, IBM; the Braket stub), the runner, hybrid loops, hardware controls |
| `qstudio_middleware` | the run stages S0 to S9: contract, policy (observe, warn, enforce), report, specs, provenance, device profiles |
| `qstudio_verify` | unitary equivalence, transpilation checks, statistical tests, assertions |
| `qstudio_physics` | the multiphysics solvers (lattice Boltzmann flow and heat), units, guards |
| `qstudio_sdk` | the Python library: graphs in code, `.qgraph.yaml` files, local runs |
| `qstudio_cli` | the `qstudio` command |
| `qstudio_api` | the FastAPI app, the run store and queue, batteries, datasets, the marketplace, artifacts, the platform services |
| `frontend/` | the Studio web app (React) |
| `packages/` | `q-orbs` and `q-sim-render` (the simulation renderer) |

Each package depends only downward.

## Extension points (entry-point groups)

| Group | Provides | Built-ins |
|---|---|---|
| `qstudio.nodes` | a callable returning node manifests | the JSON files in `qstudio_nodes/manifests/` |
| `qstudio.build_factory` | a Build Factory class | `python` (and `native` if installed) |
| `qstudio.sdk_adapters` | a lowering adapter | `qiskit`, `pennylane` |
| `qstudio.backends` | a backend | `menos`, `aer_*`, `pennylane_*`, `ibm_runtime`, `braket` (a stub, listed nowhere) |

Adding an algorithm needs **no change to the compiler**: see [Add your own node](/architecture/extending).

## Design rules the code follows

- **One rule table.** Connection compatibility lives in `qstudio_nodes/ports.py`; the frontend gets a generated copy,
  so the canvas and the backend cannot disagree.
- **One circuit model.** A block's behaviour is a list of gate operations (the fragment); the composer edits exactly
  that, and every SDK adapter and the QASM writer read it.
- **Nothing silent.** An unsupported feature on a backend is refused with a reason; it is never approximated.
- **The server decides.** Limits, battery checks, hardware approvals and closed features are enforced by the API and
  the workers, never only in the browser.
- **Generated, not duplicated.** The frontend node catalogue, the port table and the reference pages of these docs
  are generated from the code, and tests fail if they go stale.
- **Credentials stay on the server.** Keys come from the server's environment or the organization's sealed secrets.
