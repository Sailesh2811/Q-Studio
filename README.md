# Qaulium Studio

Quantum workflows on a visual canvas, by Qaulium AI: typed node graph → Build Factory (DAG → `qstudio-ir/v0.4`
→ validate/route) → the run pipeline (stages S0–S9) → SDK adapters (Qiskit, PennyLane) → simulator (MENOS by
default) or IBM Quantum backends.

**Status:** release candidate (name to be approved by the owner). What ships and what does not:
`docs/guide/status.md` (summary) and `docs/release/FEATURE_DISPOSITION.md` (source of truth). Deploying instances and the deployment platform's services are not in this release on hosted
(production) Studio; QEC, Node Forge and an MCP server do not exist. Batteries are spent; no money is charged.
Contributing: `CONTRIBUTING.md`. The original plan is `docs/PLAN.md`.

```
backend/qstudio_nodes    node model: typed ports, manifests, algorithm library, stage assembler
backend/qstudio_build    Build Factory (python reference impl; native wheel in M5)
backend/qstudio_compile  SDK adapters (qiskit; pennylane/cirq in M4)
backend/qstudio_exec     backends (Aer statevector/shots/noisy) + stage router
backend/qstudio_api      FastAPI service
schemas/                 graph, node-manifest and IR JSON Schemas; generated port-compat.json
frontend/                the Studio UI (copied from Studio_V3_mock_ui/app)
tests/                   unit, conformance (golden IR), acceptance
```

## Legacy design PDF

`Quantum_AI_Studio_Complete_Documentation.pdf` at the repository root is a **legacy document**: an early design
manual, kept unchanged as a record. It uses the product's former working name; the product is **Qaulium Studio**
by **Qaulium AI** (`docs/release/NAMING.md`). It is not maintained and may not match the code. The current
documentation is the site in `docs/` (below); `scripts/build_docs_pdf.py` now writes
`Qaulium_Studio_Complete_Documentation.pdf` and never overwrites the legacy file.

## Docs

Full user documentation (tour, guide, tutorials, reference, architecture, status) is in `docs/` —
a VitePress site:

```bash
cd docs && npm install
npm run dev          # http://localhost:5173 (live-reloading, with search)
npm run dev:host     # the same, reachable from other machines on your network
npm run serve        # production build + server on :4173 (--host), to host it
npm run build        # static site in docs/.vitepress/dist, host it anywhere
```

The docs are interactive: an API playground that runs workflows on your server
(with the live log), a circuit lab that simulates in the browser, a node and
port explorer, and a cost calculator. `dev`, `dev:host` and `serve` forward
`/api` to `QSTUDIO_API_URL` (default `http://localhost:8000`), so start the API
and the playground works. `docker compose up` also serves the docs at
`http://localhost:8080/docs/`, wired to its own API.

The reference pages (nodes, ports, backends, HTTP API, CLI) and the widgets'
data are generated from the code: `uv run python scripts/gen_docs.py`
(and `--check` in CI).

## Run

```bash
uv sync                                          # Python 3.12, pinned deps
uv run qstudio serve                             # API on :8000 (also reachable by deployed instances)
cd frontend && npm install && npm run dev        # UI on :3000, proxies /api → :8000
```

Open **Grover Search** or **Bitstring → Grover Bridge** (executable workflows) and use Run.

Executable seed workflows: Grover Search, Bitstring → Grover Bridge, VQC → Grover Bridge,
Shor (N=15) with an IQFT composite, Shor with nested composites, Phase Estimation, VQE,
QAOA MaxCut, and a dynamic-circuit (mid-circuit measure → conditional) demo.

Circuit composer: right-click a Circuit Block → **Edit circuit** (or double-click). Drag gates
onto wires, edit parameters (numbers, `pi` expressions, or symbols like `theta[0]`, which become the
block's θ inputs), edit the OpenQASM 3 text directly (two-way sync), preview probabilities (≤ 12
qubits), or import OpenQASM 3 / Qiskit / PennyLane code. Python imports are parsed, never executed.

Composites: select blocks (Ctrl-click) → right-click → **Group as composite**; right-click a
composite → **Open** (breadcrumb at the top to go back) or **Ungroup**.

On the canvas: drag nodes from Project → Components → Quantum nodes; right-click a
block for **Code** (opens that block's QASM 3 / Python beside the canvas, up to 4
stacked panes), **Settings** and **Delete**. The Compact / Circuit switch on the
canvas toolbar (also in Settings) swaps how nodes are drawn.

Interactive Notebook mode (Flow | Code): switch between the graphical canvas (**Flow**) and a
Google Colab / Jupyter-style reactive notebook (**Code**). Each node is represented as an executable
code cell with execution counts `[n]`, per-cell run triggers (`Ctrl/⌘+Enter`, `Shift+Enter`),
real-time interactive outputs (shot-replay histograms, 3D rotating Bloch spheres, statevector tables,
and training loss curves), live parameter exploration sliders (`Interact`), and text cells for Markdown notes.

### Deploying workflows (laptop install only)

Deploying instances is not in this release on hosted (production) Studio. On a laptop, deployed instances are Docker containers that call the API back, so start
the API with `qstudio serve` (not plain `uvicorn`, which listens on
127.0.0.1 only and makes every deploy fail). `uv run qstudio doctor` checks
everything a deploy needs and prints the fix for anything wrong. For the
whole platform in containers:

```bash
uv run python scripts/setup_env.py   # writes .env: passwords, secret key, your Docker group
docker compose up -d --build --wait  # http://localhost:8080
uv run qstudio doctor --url http://localhost:8080/api
```

Why deploys used to fail here, and every fix: `docs/deploy/DEPLOY_DIAGNOSIS.md`.

## Test

```bash
uv run pytest                    # all (add -m "not slow" to skip simulations)
cd frontend && npm test && npm run type-check
```

After changing node manifests or port rules: `uv run python scripts/export_schemas.py`
(regenerates `schemas/port-compat.json` and the frontend catalogue data).

## Notes

- Bitstrings use Qiskit order: the rightmost character is qubit 0.
- Build Factory selection: `QSTUDIO_BUILD_FACTORY=python|native` or `[qstudio] build_factory` in `qstudio.toml`.
- `qstudio-exec` installs a `.pth` start-up hook for Linux: glibc ≥ 2.4x reserves too little
  static TLS for Qiskit + Aer + PennyLane-Lightning together, so the hook sets
  `GLIBC_TUNABLES=glibc.rtld.optional_static_tls=65536` and re-executes the interpreter once
  (child processes start clean). Opt out with `QSTUDIO_NO_TLS_REEXEC=1`, or set the tunable
  yourself. Details: `docs/AUDIT.md` §1.

## Build Factory benchmarks (M5)

```bash
uv run python bench/run.py                  # needs the native extra; rewrites docs/build_factory_benchmarks.md
uv run pytest bench --benchmark-only        # pytest-benchmark regression suite
uv sync --extra native                      # opt-in mypyc-compiled Build Factory
QSTUDIO_BUILD_FACTORY=native uv run ...     # select it (default: python)
```

The pure-Python Build Factory builds a 10k-node graph in ~0.4 s (after removing a schema
re-validation hotspot that made it ~25× slower). The mypyc build of the same source is ~1.2×
faster — below the spec's 2× bar — so it is opt-in only. Numbers and the decision:
`docs/build_factory_benchmarks.md`. Swap test 8 (`tests/conformance/test_swap.py`) runs when the
native extra is installed and is reported as skipped otherwise.

## Backends

| name | kind | SDK | notes |
|---|---|---|---|
| `aer_statevector`, `aer_shots`, `aer_noisy` | simulator | Qiskit | noise model selectable for Aer |
| `pennylane_default`, `pennylane_lightning` | simulator | PennyLane | no dynamic circuits / mid-circuit measurement |
| `ibm_runtime` | QPU | Qiskit Runtime | off by default in production; each organization's own key, the org secret `QISKIT_IBM_TOKEN`; in development also (+ optional `QISKIT_IBM_INSTANCE`, `QISKIT_IBM_BACKEND`); `QSTUDIO_IBM_FAKE_BACKEND=FakeManilaV2` runs the same path on a local fake device |
| `braket` | QPU | — | not in this release: a stub, listed nowhere |
