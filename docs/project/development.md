# Develop and test

## Layout

```
backend/
  qstudio_nodes/     ports, manifests, node library, fragment model, stage assembler
  qstudio_build/     Build Factory (python reference)
  qstudio_build_native/   mypyc build of the same source (opt-in)
  qstudio_compile/   SDK adapters (qiskit, pennylane)
  qstudio_exec/      backends and the runner
  qstudio_api/       FastAPI app
frontend/            the Studio UI (React 19, Vite, @xyflow/react, Tailwind)
schemas/             graph, manifest and IR JSON Schemas; generated port-compat.json
scripts/             export_schemas.py (frontend data), gen_docs.py (reference pages)
bench/               Build Factory benchmarks
tests/               unit/, conformance/ (golden IR), acceptance/, fixtures/graphs
docs/                this site
```

## Setup

<!-- doctest: skip reason="installs the dependencies (CI does this in every job)" -->
```bash
uv sync                         # backend (Python 3.12, pinned versions in uv.lock)
cd frontend && npm install      # UI
cd ../docs && npm install       # docs
```

## Run the checks

<!-- doctest: skip reason="the full test suite; CI and scripts/release_check.sh run it" -->
```bash
uv run pytest                              # everything
uv run pytest -m "not slow"                # skip simulations (fast)
uv run pytest -m parity                    # SDK parity (acceptance test 7)
uv run pytest tests/conformance            # golden IR (+ swap test if native installed)

cd frontend
npm run type-check && npm test && npx biome lint src

uv run mypy backend/qstudio_build/qstudio_build backend/qstudio_nodes/qstudio_nodes
uv run python scripts/export_schemas.py --check   # generated frontend data current?
uv run python scripts/gen_docs.py --check         # generated reference pages current?
```

Markers: `slow` (runs simulations), `parity` (cross-SDK), `qpu` (needs real credentials — none by default).

## Generated files

| file(s) | regenerate with | source |
|---|---|---|
| `schemas/port-compat.json`, `frontend/src/data/generated/*` | `uv run python scripts/export_schemas.py` | port rules + node manifests |
| `docs/reference/*.md` | `uv run python scripts/gen_docs.py` | the same, plus the backend registry and OpenAPI |
| `tests/conformance/golden/*.json` | `QSTUDIO_UPDATE_GOLDEN=1 uv run pytest tests/conformance` | the Python Build Factory |
| `docs/build_factory_benchmarks.md` | `uv sync --extra native && uv run python bench/run.py` | timings on this machine |

Tests fail when the first three go stale, so a forgotten regeneration can't ship.

## A suggested CI job

<!-- doctest: skip reason="what CI runs; scripts/release_check.sh runs the same gates" -->
```bash
uv sync --frozen
uv run python scripts/export_schemas.py --check
uv run python scripts/gen_docs.py --check
uv run pytest
(cd frontend && npm ci && npm run type-check && npm test)
(cd docs && npm ci && npm run build)
```

## Conventions

- Bit strings are Qiskit-ordered everywhere (rightmost bit = qubit 0).
- Backend packages are typed (`py.typed`); mypy is clean on the build and node packages.
- Frontend code follows Biome formatting; generated data is excluded.
- A feature isn't done until it is exercised: unit tests for logic, an end-to-end run on a simulator, and — for UI — a browser-driven check.

## Running the backend while editing

<!-- doctest: skip reason="starts a long-running server" -->
```bash
uv run uvicorn qstudio_api.main:app --port 8000 --reload --reload-dir backend
```

(Restart it after changing code if you aren't using `--reload`: the API runs the code it was started with.)

## Docs tests and link checks

The deployment docs' command and code samples are run, so they cannot rot
(`scripts/doc_tests.py`). A sample is tested when the line before its fence is
an HTML comment marker, which the site does not render:

| marker | runs | where |
|---|---|---|
| `<!-- doctest: offline -->` | bash or Python, against the API started in-process (SQLite, no Docker, background loops off) | CI backend job |
| `<!-- doctest: plan -->` | a YAML deploy file (or a list of resources), checked with `POST /v1/platform/plan` on that API | CI backend job |
| `<!-- doctest: stack -->` | bash or Python, against a running platform (`QSTUDIO_DOCTEST_URL`); skipped without it | CI platform job, on the compose stack |
| `<!-- doctest: prodlike -->` | bash, from the repository root, against the production-like compose profile; the page's samples start and stop it (`QSTUDIO_DOCTEST_PRODLIKE=1`, Docker); skipped without it | CI production-like job, after the cloud smoke test |
| `<!-- doctest: skip reason="…" -->` | never; the reason is listed in the report | — |

Options: `expect="text"` (the output must contain it) and `timeout="600"`. In
the pages the script lists (`TESTED`), every `bash`, `sh`, `python` and `yaml`
sample needs a marker, or the run fails. The blocks of one page run in order in
one scratch directory (where `templates/` and `scripts/` point at the
repository's), sharing exported variables; the CLI is already logged in, and
`QSTUDIO_URL`, `QSTUDIO_WEB` and `QSTUDIO_CLI_CONFIG` are set. The address
`you@example.com` in a sample is replaced by the run's own. In stack mode the
run asks for the `team` plan (when its address is in `QSTUDIO_ADMINS`) and
removes everything it created at the end.

<!-- doctest: skip reason="the doc-test runner itself" -->
```bash
uv run python scripts/doc_tests.py --list                     # every marked sample and every skip reason
uv run python scripts/doc_tests.py                            # offline and plan samples
QSTUDIO_DOCTEST_URL=http://127.0.0.1:8080/api QSTUDIO_DOCTEST_EMAIL=doctest@example.com \
  uv run python scripts/doc_tests.py --mode stack             # needs QSTUDIO_ADMINS=doctest@example.com in .env
uv run python scripts/doc_tests.py --mode stack --page tutorials/backup-restore
```

**Links.** `npx vitepress build docs` fails on a link to a page that does not
exist (VitePress), and on a `#anchor` that is not on its page
(`docs/.vitepress/linkcheck.mts`, run at the end of every build). External links
are checked by `python3 scripts/check_links.py --external` in the CI docs job:
each URL is tried up to three times; only a definite 404 or 410 on every try
fails the job, while timeouts, network errors, 429, 5xx and refusals by bot
filters are reported as warnings (`--strict` fails on those too).

**Generated references.** `scripts/gen_docs.py` writes the HTTP API and CLI
references and, through `scripts/gen_deploy_docs.py`, the `qstudio.deploy.yaml`
reference (from the pydantic models the API validates with) and the limits page
(from `config/platform.yaml` and `config/instances.yaml`); `--check` in CI fails
when any of them is stale.

## Tests or lint fail

- *generated files are stale* → `uv run python scripts/export_schemas.py` and `uv run python scripts/gen_docs.py`.
- Golden IR mismatch after an intentional change → `QSTUDIO_UPDATE_GOLDEN=1 uv run pytest tests/conformance`, then review the diff.
