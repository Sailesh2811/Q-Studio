# Audit — M1 issues and deviations (2026-10-21)

Every claim below was checked by running code in this repo (`uv run …`, Python
3.12.13, qiskit 2.6.0, qiskit-aer 0.18.0, glibc 2.43). "Verified" means a
command or test was executed; "Assumption" means it was not.

## 1. Qiskit Aer and the libgomp preload hook

**Finding (verified).** With the hook disabled (`QSTUDIO_NO_GOMP_PRELOAD=1`),
`import qiskit_aer` fails with

```
ImportError: …/site-packages/qiskit_aer.libs/libgomp-6a29c32d.so.1.0.0:
cannot allocate memory in static TLS block
```

The native library is **qiskit-aer's bundled GNU OpenMP runtime
`libgomp-6a29c32d.so.1.0.0`** (from `qiskit_aer.libs/`, next to its bundled
OpenBLAS/gfortran/quadmath). It fails even for a bare `import qiskit_aer`,
because Aer itself imports NumPy, SciPy and Qiskit before it dlopens its
controller; at that moment `numpy`, `scipy` and `qiskit` are all in
`sys.modules` (checked). Correction to the earlier report: it is not only
"once NumPy has loaded" by user code — Aer loads NumPy itself, so the plain
import always failed here.

**How the hook works.** `backend/qstudio_exec/qstudio_gomp_preload.py` is
installed at the top level of site-packages together with
`qstudio_gomp_preload.pth` (one line: `import qstudio_gomp_preload`), via
`[tool.hatch.build.targets.wheel.force-include]` in
`backend/qstudio_exec/pyproject.toml`. Python's `site` module executes `.pth`
import lines at interpreter start-up, before any user code. `_preload()`:
returns unless `sys.platform` starts with `linux` and
`QSTUDIO_NO_GOMP_PRELOAD` is unset; locates `qiskit_aer` with
`importlib.util.find_spec` (without importing it); and `ctypes.CDLL(…,
RTLD_GLOBAL)`-loads every `libgomp*` file in `qiskit_aer.libs/`. Loading it
before NumPy/OpenBLAS claim the static-TLS surplus succeeds; Aer's later
dlopen reuses the already-mapped library (`/proc/self/maps` shows that exact
file mapped).

**Tests executed** (`tests/unit/test_aer_runtime.py`, all passed):
- hook module present in a fresh interpreter's `sys.modules`;
- `ctypes.CDLL` call count: linux → 1 (`libgomp…`), linux + env=1 → 0,
  darwin → 0, win32 → 0 (platform patched; Linux-only and opt-out verified);
- X on qubit 0 of 2 via `circuit_block → measure`, `run_graph`, on
  `aer_statevector` and `aer_shots`: `{"01": 1000}` exactly;
- H on 1 qubit, 4000 shots, seed 7: `{"0": 2004, "1": 1996}` on both
  backends (asserted within 4σ);
- a block with its own measurement: `{"1": 100}` on `aer_shots`.

**Bugs found while auditing (fixed):**
1. *Circuit blocks with internal measurements could not run on shot
   backends* ("stage has no measurement") and their counts never reached
   Results: the block had no `counts` port. Fix: `CircuitBlock.ports()` adds a
   `counts: Counts` output when its ops contain `measure` (mirrored in
   `frontend/src/lib/ports.ts`).
2. *Segfault under concurrency (not caused by the hook).* Qiskit 2.6 crashes
   when it is first imported inside a short-lived worker thread and then used
   from another thread. Reproducer without any studio code and with the hook
   disabled: 4/6 runs crashed. The API hit this because `qstudio_build` does
   not import Qiskit and the adapter was loaded lazily on a FastAPI worker
   thread. Fix: `qstudio_compile/__init__.py` imports the Qiskit adapter
   eagerly. Regression test `tests/unit/test_threading.py` (verified to fail
   with the fix removed and pass with it).

**Update (M4) — root cause and final fix.** Adding pennylane-lightning (which
bundles a *second* libgomp) showed the preload alone cannot work: any two of
{qiskit `_accelerate`, Aer's libgomp, Lightning's libgomp} fit in glibc's
default 512-byte optional static-TLS surplus, never all three (verified for
every load order). The root fix is the glibc tunable
`glibc.rtld.optional_static_tls` (≥ 4 KiB verified; 64 KiB used), which must be
set before the process starts. The hook now sets it and re-executes the
interpreter once, then removes it from `os.environ` so non-Python children
(e.g. Node, whose threads fail with `pthread_create: Invalid argument` under a
large TLS reserve — observed with Playwright) start with glibc defaults. The
libgomp preload remains only as a fallback when re-exec is disabled
(`QSTUDIO_NO_TLS_REEXEC=1`) or impossible. Tests: `tests/unit/test_aer_runtime.py`.

**Remaining risks.** The hook is environment-specific: it runs on every
interpreter start in this venv (cost: one dlopen). A different Aer wheel with
a renamed lib dir would silently skip the preload (Aer import would then fail
loudly). Joint counts across several classical registers of one block are
reported as per-register marginals (`"<creg>:<bits>"`), not correlated.

## 2. Feed-forward validation

**Location.** `backend/qstudio_build/qstudio_build/stages.py`, diagnostic
code `feedforward` (a stage that depends on itself).

**Why the earlier test produced a generic cycle (verified).** In the built-in
library no node both continues live qubits *and* emits a classical value:
`measure` is the only node with a classical output and it has no QReg output.
With ≤1 QReg input per node and no-cloning enforced, a coherent segment is a
simple chain ending at a Measure, so any classical path from a node of the
chain back into the same chain must also be a node-level cycle — caught first
as `cycle`.

**Executable demonstration (verified).** `tests/unit/test_feedforward.py`
registers two test-only node types (`tests/unit/ffnodes.py`): a mid-circuit
measure (QReg in → QReg out + Bitstrings) and a classically-controlled X
(QReg + Bitstrings in). `prep → mid → condX → measure` with `mid.bits →
condX.bits` yields exactly `["feedforward"]`. The same bits feeding a
*different* circuit builds two stages with one `Bitstrings` binding. Generic
cycle detection still yields `["cycle"]`.

**Supported measurement-controlled operations: none.** Mid-circuit
measurement *inside one circuit block* runs (verified on Aer), but there is no
classically-conditioned op in the fragment model, the Qiskit adapter, or the
QASM importer (`if (c[0]) x q[1];` → `ValueError: unsupported instruction
'if_else'`, verified). Feed-forward is **not** supported.

**Update (M2c, implemented and tested):** `mid_measure` (dynamic source) →
`conditional` (dynamic sink) inside one circuit now compiles to a Qiskit
`if_test` and runs on Aer (`|01⟩ → 11`, `|00⟩ → 00`); stages are flagged
`target_hints.dynamic` and are not routed to targets without mid-circuit
measurement; QASM `if (c[k]) { … }` imports (no `else`). Any other in-circuit
classical edge still reports `feedforward`. See `tests/unit/test_feedforward.py`.

**Originally listed as needed for M2:** a fragment op for conditioned blocks
(`{"op": "if", "c": …, "value": …, "body": …}`) lowered to Qiskit
`if_test`; library nodes for mid-circuit measure and conditional ops; relax
the `feedforward` check to allow in-segment classical edges when the routed
target has `supports_mid_circuit_measure` (dynamic circuits), compiling them
into the same circuit; QASM import of `if_else`; an Aer test that a
conditional X fires exactly when the measured bit is 1.

## 3. Composites

**Backend (verified).** `qstudio_build/expand.py` inlines composites given
inline (`params.graph`) or by library reference (`params.ref` +
`graph.library`). Inner ids become `outer/inner/node`; exported ports are
checked against inner ports in `dag._check_exports`. Tests
(`tests/unit/test_composites.py`): an inline composite-in-composite in
Grover's diffuser slot validates, survives JSON save → reload with an
identical IR hash, and executes (`{"10": 500}`); library-ref recursion →
`recursive_composite`; 300-deep inline nesting → `nesting_too_deep` (limit
256), no stack overflow.

**Duplication.** Yes: each inline instance carries a full copy of its
definition, and every instance (inline or by ref) expands into its own node
paths (`diff/…`, `diff2/…`) and its own subroutine in the IR.

**Frontend.** `resolvePorts` reads ports only from `params.graph` (inline). A
composite that uses `params.ref` shows no ports on the canvas because the
frontend has no library. There is no UI to create composites yet, so the
palette's "Composite" node drops as an empty block that will not build
(`unknown_composite`).

**Risks.** Large inline definitions bloat graph JSON; editing a "shared"
definition does not update copies; nested `to:` fan-out lists are not
order-normalised (they are deterministic as long as the producer is).

## 4. API package

**Verified.** The package is `backend/qstudio_api/qstudio_api/` (`main.py`,
`runs.py`, `qasm.py`, `node_code.py`), distribution `qstudio-api`. Imports
(`qstudio_api.main`), the start command in README and the API error message
(`uv run uvicorn qstudio_api.main:app`), and `tests/unit/test_api.py` all use
it. There is no deployment or CI configuration in the repo (no Dockerfile,
compose, Procfile or `.github/`). The only stale references to `backend/api`
are in `docs/PLAN.md` (lines 30 and 96), the copy of the approved plan.

## 5. Schema generation

`scripts/export_schemas.py` reads `compat_table()` (the port rules in
`qstudio_nodes/ports.py`) and `default_registry().manifests()` (built-in
`qstudio_nodes/manifests/*.json` **plus** any `qstudio.nodes` entry-point
plugins). Outputs: `schemas/port-compat.json`,
`frontend/src/data/generated/port-compat.json`,
`frontend/src/data/generated/node-manifests.json`. The IR, graph and manifest
schemas in `schemas/` are hand-written, not generated.

Verified: two consecutive runs are byte-identical (sha256 unchanged).
Previously only `schemas/port-compat.json` was checked for staleness. Added
`--check` (exit 1 and list stale files), used by
`tests/unit/test_manifests.py::test_generated_files_are_current`; verified
it detects a tampered file. Found and fixed during this audit: `biome format`
over `src/` reformatted the generated JSON, so `src/data/generated` is now
ignored by Biome.

**Minimal CI** (not yet present):
`uv sync --frozen && uv run python scripts/export_schemas.py --check && uv run pytest`
and `cd frontend && npm ci && npm run type-check && npm test`.
Risk: an installed node plugin changes `node-manifests.json`, so the check
is environment-dependent if plugins are present.

## 6. Git repository

Verified: `git init` was run; branch `master`, **no commits**. Nothing is
tracked; 10 untracked top-level entries (228 files with
`--untracked-files=all`), i.e. the whole project is untracked — not empty.
`.gitignore` covers `.venv/`, `__pycache__/`, `*.egg-info/`,
`.pytest_cache/`, `.benchmarks/`, `frontend/node_modules/`, `frontend/dist/`.
No secret-looking files are currently present, but it does **not** ignore
`.env*`, `*.log`, `.mypy_cache/`, `.DS_Store`, `*.pem`/`*.key`, or a local
`qiskit-ibm.json` — recommended additions before M4 adds IBM credentials.
Nothing was committed or deleted.
