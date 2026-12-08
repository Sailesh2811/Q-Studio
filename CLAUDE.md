# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Qaulium Studio (Qaulium AI; proprietary licence, version `0.9.0b1`): quantum workflows on a visual canvas. A typed node graph goes through the **Build Factory** (graph → DAG → IR `qstudio-ir/v0.4`, validate, route), then the **run pipeline** (middleware stages S0–S9), then SDK adapters (Qiskit, PennyLane) and a backend: MENOS (own simulator, default), Aer, PennyLane, or IBM Quantum.

Identifiers keep the old working name: package `qstudio*`, env vars `QSTUDIO_*`, CLI `qstudio`. User-visible text says "Qaulium Studio" / "Qaulium AI" / "Qaulium Admin" / "MENOS" (`docs/release/NAMING.md`, enforced by `scripts/check_naming.py`). `Quantum_AI_Studio_Complete_Documentation.pdf` is a frozen legacy document: do not edit it.

**What exists matters.** QEC, Node Forge, an MCP server, GPU workers and payments do **not** exist; do not write code or docs that imply they do. Several features are "Closed" in production (see below). Source of truth for what ships: `docs/release/FEATURE_DISPOSITION.md`.

## Commands

Python 3.12 only (`requires-python >=3.12,<3.13`), managed by `uv`; frontend and docs use npm (Node 24 in CI).

```bash
uv sync                                   # backend; add --extra native for the mypyc Build Factory
cd frontend && npm ci && cd ../docs && npm ci

uv run qstudio serve                      # API on :8000, reachable by deployed instances (NOT plain uvicorn: it binds 127.0.0.1 only)
uv run uvicorn qstudio_api.main:app --port 8000 --reload --reload-dir backend   # dev reload
cd frontend && npm run dev                # UI on :3000, proxies /api → :8000 (vite.config.ts)
cd docs && npm run dev                    # VitePress docs on :5173, forwards /api to QSTUDIO_API_URL
uv run qstudio doctor                     # checks everything a deploy needs, prints the fix

# Tests
uv run pytest                             # default addopts skip -m integration and supabase_e2e
uv run pytest -m "not slow"               # skip simulation-heavy acceptance tests
uv run pytest tests/unit/test_x.py::test_y -p no:randomly   # one test (pytest-randomly shuffles by default)
uv run pytest -m parity                   # cross-SDK statistical parity
uv run pytest -m integration              # needs Postgres/Redis/S3 (docker compose up -d --wait postgres redis s3)
uv run pytest tests/conformance           # golden IR; update with QSTUDIO_UPDATE_GOLDEN=1 then review the diff
uv run pytest bench --benchmark-only      # Build Factory regression benchmarks
uv run mypy backend/qstudio_build/qstudio_build backend/qstudio_nodes/qstudio_nodes

cd frontend
npm run type-check && npm test            # tsc + vitest
npx vitest run src/lib/__tests__/x.test.ts          # one frontend test
npx biome lint src dev ../packages/q-orbs/src ../packages/q-sim-render/src
npx playwright test                       # e2e (e2e/); `npm run test:prod` = production-stack e2e + axe (e2e-prod/)
```

**Pre-commit gate.** CI on GitHub has been blocked by billing since 2026-10-30, so the local run is what counts:
`scripts/release_check.sh --fast` (every gate except slow suites and Playwright; `make release-check` / `release-check-fast` wrap it). It runs niced, 2 threads, a fresh throwaway DB per gate, and reports Docker-only gates as SKIPPED. Run CI's exact lint/test commands before committing (see `.github/workflows/ci.yml`, whose `backend` job is the gate list).

**Generated files: never hand-edit; regenerate, then the matching `--check` runs in CI.**

| Output | Regenerate with |
|---|---|
| `schemas/port-compat.json`, `frontend/src/data/generated/*` | `uv run python scripts/export_schemas.py` (after any manifest or port-rule change) |
| `docs/reference/*.md` (api, cli, nodes, ports, backends, deploy file, limits) | `uv run python scripts/gen_docs.py` |
| component pages and catalog | `scripts/gen_component_docs.py` |
| `docs/release/ENVIRONMENT.md`, `.env.example` | `scripts/gen_env_docs.py` (from `settings.py`) |
| `contracts/*` frozen snapshots | `scripts/contracts.py update` (refuses unaccepted breaks) |
| `tests/conformance/golden/*.json` | `QSTUDIO_UPDATE_GOLDEN=1 uv run pytest tests/conformance` |
| `docs/build_factory_benchmarks.md` | `uv sync --extra native && uv run python bench/run.py` |

Other gate scripts in `scripts/` (all `--check`): `check_mocks` (no mock/demo markers in product code; exceptions in `mock_allowlist.txt` with a reason), `check_no_service_key` (no Supabase service-role key in Studio), `check_admin_separation` (Studio imports no admin code), `check_banned_names` (no competitor names in user-visible text), `check_naming`, `drift_injection`, `doc_tests`, `production_gate` (a production build shows no demo content or localhost), `sbom`, `check_secrets` (gitleaks; allow-list by fingerprint in `.gitleaksignore`).

**Docs samples are executed.** In pages listed by `scripts/doc_tests.py`, every `bash`/`python`/`yaml` block needs a marker comment on the line before it: `<!-- doctest: offline|stack|prodlike|plan -->` or `<!-- doctest: skip reason="…" -->`. Use a `text` block for output. Every user page opens with its status (Shipped, Beta, Not in this release, Experimental). Make no claim beyond what was measured.

## Hazards when running things locally

- Importing `qstudio_api.main` **migrates the database it finds** (`~/.qstudio/runs.db` by default). In any script or ad-hoc Python, set `QSTUDIO_DB` and `QSTUDIO_HOME` to a scratch folder first.
- Frozen contracts (API, CLI, schemas, DB schema, deploy file, config keys): a breaking change needs an entry in `contracts/accepted-breaks.yaml`; read `docs/release/COMPATIBILITY.md`. Released `schemas/*.json` never change; migration steps are append-only (hash-checked).
- `bench/` contains generated files (`bench/q-orbs` JSON): restore only those if a run dirties them; never `git checkout bench/` wholesale.
- `qstudio_exec` installs a `.pth` hook (Linux) that sets `GLIBC_TUNABLES` and re-execs the interpreter once (Qiskit + Aer + PennyLane-Lightning static TLS). Opt out: `QSTUDIO_NO_TLS_REEXEC=1`.
- Bitstrings are Qiskit-ordered everywhere: rightmost character = qubit 0.
- Secrets live in `.env` at the repo root (`.env.example` is generated). Never commit keys; `scripts/setup_env.py` writes a local `.env`.

## Architecture

Uv workspace: `backend/*` are installable packages; dependencies point only downward.

```
qstudio_nodes → qstudio_build → qstudio_compile → qstudio_exec → qstudio_middleware → qstudio_api
qstudio_verify (equivalence, transpile checks, stats), qstudio_physics (LBM flow/heat solvers) are used by the layers above
qstudio_sdk (import name `qstudio`: graphs in code, .qgraph.yaml, local runs), qstudio_cli (`qstudio` command)
```

- **`qstudio_nodes`**: the node model. `ports.py` is the *one* connection-rule table (the frontend gets a generated copy, so canvas and backend cannot disagree). `fragment.py` is the *one* circuit model (a block = a list of gate ops; the composer, every SDK adapter and the QASM writer read it). `library/*.py` define node classes; `manifests/*.json` are their manifests (entry-point group `qstudio.nodes`); `assemble.py` is the stage assembler; `registry.py`, `estimate.py`, `mps.py`, `data.py`.
- **`qstudio_build`**: Build Factory (`factory.py` entry; `dag.py`, `expand.py` composites, `routing.py`, `stages.py`, `canonical.py` content hashing, `datafit.py`, `migrate.py` for old graph versions). Selected with `QSTUDIO_BUILD_FACTORY=python|native`. `qstudio_build_native` is a mypyc build of the same source (opt-in, closed in production).
- **`qstudio_compile`**: lowers fragments to SDK objects/code (`qiskit_adapter.py`, `pennylane_adapter.py`) and picks compilers (`compilers/qiskit.py`, `pytket.py`, `approximate.py`; `compiler.py`, `metrics.py`).
- **`qstudio_exec`**: backends (`menos_backend.py`, `aer.py`, `pennylane_backend.py`, `ibm.py`, `braket.py` is a stub never listed) and `runner.py`, `sweep.py`, `estimation.py`, `hardware.py` (hardware controls and caps), `boundary.py`. Backends are entry-point group `qstudio.backends`; an unsupported feature is **refused with a reason, never approximated**.
- **`qstudio_middleware`**: run stages S0–S9. `engine.py`, `stage.py`, `policy.py` (observe/warn/enforce per `config/middleware.yaml`; S0,S1 warn, S7 enforces, rest observe), `spec.py`, `provenance.py`, `profiles.py` (device profiles), `bounds.py`, `abgate.py`, `control/` (DD, twirling, ZNE, readout, layout).
- **`qstudio_api`** (the big one; `main.py` ~2.7k lines wires FastAPI routers, REST + WebSockets):
  - Run path: `runs.py` (RunService, admission, lease recovery), `pipeline.py` (the Phase 1.9 checks: Build → Validate → Debug checks → Compile → Cost gate → Execute, content-cached), `run_stages.py` (hosts that pipeline inside middleware stages S0–S9; `QSTUDIO_PIPELINE=legacy` reverts), `jobs.py` (LocalJobs thread pool vs RedisJobs with LMOVE leases, heartbeats, reaper, dead letters), `worker.py` (`python -m qstudio_api.worker --kinds sim,loop,sweep|qpu`), `scheduler.py` (background loops, leader lock in `leader.py`), `batteries.py` (append-only ledger; a level is `SUM(delta)`), `hardware.py` (+ `config/hardware.yaml` caps).
  - Persistence: `store.py` (`SqlStore`: SQLite default via `QSTUDIO_DB`, Postgres via `QSTUDIO_DATABASE_URL`; self-migrates in dev, **never in production**: use `qstudio migrate`), `migrate.py`, `objects.py`/`blobs.py` (results, datasets, artifacts), `cache.py`.
  - Config: `settings.py` is the registry of every env var; `QSTUDIO_ENV=development|staging|production`, where production turns every problem into a start-up error. `closed.py` is the single place for "Closed" features (typed 404 `not_in_this_release`; the code stays and still works on a laptop).
  - Entry points: `start.py` (`python -m qstudio_api.start all|api|scheduler|worker`, used by every cloud service), `serve.py` (`qstudio serve`), `doctor.py`/`doctor_cloud.py`.
  - Auth: `auth.py`, `supabase_auth.py` (hosted Supabase tokens), `cli_auth.py`, `vault.py`/`secret_keys.py` (org secrets, e.g. IBM key), `account_enforcer.py`.
  - Subpackages: `projects/`, `datasets/`, `marketplace/`, `artifacts/`, `instances/` (deployed workflow containers; Railway driver), `platform/` (the deploy-file control plane, reconciler, drivers `docker`/`kubernetes`, services `storage|compute|databases|functions|monitor`), `admin_contract/` (the only door for the separate Qaulium Admin app: one DB role on the `admin_contract` schema).
- **`frontend/`**: React 19 + Vite + `@xyflow/react` + Tailwind + CodeMirror, Biome for lint/format, vitest + Playwright. `src/components/*` by area (flow, composer, notebook Flow|Code mode, scenario, simulation, deploy, platform, marketplace…), `src/lib` pure logic (`ports.ts`, `circuit-model.ts`, `qstudio-graph.ts`, `api/`), `src/hooks`, `src/data/generated` (generated, do not edit). `frontend/vercel.ts` and `vite.config.ts` carry the CSP and proxies. `scripts/check_bundle.mjs` / `check_budgets.mjs` gate the production bundle (nothing Closed, size budgets).
- **`packages/`** (JS, consumed by the frontend via `file:`): `q-orbs`, `q-sim-render`.
- **Other trees**: `schemas/` (JSON Schemas for graph/manifest/IR), `contracts/` (frozen snapshots + admin SQL), `config/*.yaml` (platform, plans, batteries, middleware, hardware, alerts, SLOs, banned/exempt names), `templates/` (workflow/dataset/function/stack templates; "Verified" mark comes from acceptance tests), `deploy/` (Dockerfiles, Caddy, Railway, sandbox, otel), `supabase/`, `bench/` (checks, middleware, load, multiphysics, UI), `docs/` (VitePress site, plus plans per phase and `docs/release/*` ops/release records).
- **Tests**: `tests/unit` (~230 files), `conformance` (golden IR; swap test needs the native extra), `acceptance` (`slow`, run simulations, produce template/component verification), `integration` (Docker stack), `e2e_supabase` (hosted dev project), `load`.

### Runtime shape in production

`web` (Caddy: app, docs, `/api` proxy, the only public service) → `api` (HTTP + WebSockets) with `worker-sim`, `worker-qpu` (off by default), `scheduler` (one leader), PostgreSQL, Redis/Valkey (queues, events, rate limits), object storage, and a `migrate` release step. All Studio Python services run one image with a different role. Sign-in is hosted Supabase; Qaulium Admin is a separate repo (`../qualium-admin`).

### Extension points (entry-point groups)
`qstudio.nodes`, `qstudio.build_factory`, `qstudio.sdk_adapters`, `qstudio.backends`. Adding an algorithm needs a node + manifest, no compiler change (`docs/architecture/extending.md`). After changing manifests or port rules run `export_schemas.py`.

### Design rules the code follows
Server enforces limits, battery checks, hardware approvals and closed features (never only the browser). Nothing silent: refuse with a reason. Credentials stay on the server (env or org sealed secrets). Generated, not duplicated. Hardware runs are never resubmitted once started.

## Git conventions

One logical change per commit; message says what and why. `main`, `release/*`, `release-hardening` take merges; commit to your own branch. Conventional style is used (`feat(scope):`, `fix(scope):`, `docs:`). Do not commit or push unless asked. Where AI helped, end the commit message with the `Co-Authored-By:` trailer.

## Where to read more

`docs/project/development.md` (dev guide), `docs/architecture/overview.md`, `docs/release/FEATURE_DISPOSITION.md`, `docs/release/COMPATIBILITY.md`, `docs/release/ENVIRONMENT.md` (env vars), `docs/THREAT_MODEL.md`, `docs/release/KNOWN_ISSUES.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`.
