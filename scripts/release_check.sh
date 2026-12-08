#!/usr/bin/env bash
# Every CI gate, run locally with one command (Phase 2.5, answer Q11): the release must not depend on
# hosted CI. Usage: scripts/release_check.sh [repo-dir] [--fast] [--flaky] [--dead-controls]
#   repo-dir  the checkout to test (default: this script's repository)
#   --fast    skip the slow acceptance suite and the frontend end-to-end tests
#   --flaky   also run the flaky-test detector: the unit suite three times in fresh processes
#             (scripts/flaky_check.py); optional, not part of the default run
#   --dead-controls  also run the dead-control matrix on the production build (frontend/e2e-prod/
#             dead-controls.spec.ts, 15-20 min; docs/release/DEAD_CONTROLS.md); optional, like CI's own job
# Runs niced with two threads and a throwaway database; prints a summary table and exits non-zero if any
# gate failed. Gates that need Docker (PostgreSQL contracts, the platform suite) are reported as SKIPPED
# when no Docker daemon is reachable, never as passed.
set -u
# Run from a frozen copy: bash reads a script as it goes, so editing this file during a long run would break
# that run (it did once). The copy is re-executed with the original path recorded.
if [ -z "${QSTUDIO_RELEASE_CHECK_FROZEN:-}" ]; then
  frozen="$(mktemp "${TMPDIR:-/tmp}/release_check.XXXXXX.sh")"
  cp "$0" "$frozen"
  QSTUDIO_RELEASE_CHECK_FROZEN="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" exec bash "$frozen" "$@"
fi
ROOT="$(cd "$(dirname "$QSTUDIO_RELEASE_CHECK_FROZEN")/.." && pwd)"
FAST=0
FLAKY=0
DEAD=0
for a in "$@"; do
  case "$a" in
    --fast) FAST=1 ;;
    --flaky) FLAKY=1 ;;
    --dead-controls) DEAD=1 ;;
    *) ROOT="$(cd "$a" && pwd)" ;;
  esac
done
cd "$ROOT"

WORK="${QSTUDIO_RELEASE_CHECK_DIR:-$(mktemp -d)}"
mkdir -p "$WORK"
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 QSTUDIO_MENOS_THREADS=2
export QSTUDIO_HOME="$WORK/home" UV_PROJECT_ENVIRONMENT="$ROOT/.venv"
# Each gate gets its own fresh database (set in gate()): a database shared across gates kept dataset rows
# whose blobs lived in an earlier gate's deleted objects folder, which broke later tests.
# A private temp folder: a shared one let another process clean up files a run was still using (a SQLite
# "disk I/O error" in a gate run on a busy machine, 2026-11-09).
export TMPDIR="$WORK/tmp"
mkdir -p "$TMPDIR"
export QSTUDIO_E2E_PORT="${QSTUDIO_E2E_PORT:-4865}"  # never reuse another session's dev server
PY="uv run --offline python"
RESULTS=()
FAILED=0

gate() { # gate <name> <command...>
  local name="$1"; shift
  local log="$WORK/$(echo "$name" | tr -c 'a-zA-Z0-9' '_').log"
  local t0=$SECONDS
  echo "=== $name"
  local db="$WORK/db-$(echo "$name" | tr -c 'a-zA-Z0-9' '_').db"
  rm -f "$db"
  if QSTUDIO_DB="$db" nice -n 10 bash -c "$*" >"$log" 2>&1; then
    RESULTS+=("PASS|$name|$((SECONDS - t0))s|")
  else
    RESULTS+=("FAIL|$name|$((SECONDS - t0))s|$log")
    FAILED=1
    tail -n 15 "$log"
  fi
}
skip() { RESULTS+=("SKIPPED|$1|0s|$2"); }

DOCKER=0
docker info >/dev/null 2>&1 && DOCKER=1

gate "uv sync" "uv sync --offline --locked"
gate "Mock markers" "$PY scripts/check_mocks.py --check"
gate "No Supabase service-role key in Studio" "$PY scripts/check_no_service_key.py --check"
gate "Studio references no admin code" "$PY scripts/check_admin_separation.py --check"
if [ $DOCKER = 1 ] && [ -n "${QSTUDIO_CONTRACTS_PG_URL:-}" ]; then
  gate "Admin contract SQL is current" "$PY scripts/admin_contract_sql.py --check"
else
  skip "Admin contract SQL is current" "needs PostgreSQL (QSTUDIO_CONTRACTS_PG_URL and Docker)"
fi
gate "No competitor names" "$PY scripts/check_banned_names.py --check"
[ -f scripts/check_naming.py ] && gate "Product naming" "$PY scripts/check_naming.py --check"
[ -f scripts/check_secrets.py ] && gate "No secrets in the tree" "$PY scripts/check_secrets.py --check"
gate "Drift injection" "$PY scripts/drift_injection.py --check"
gate "Component docs current" "$PY scripts/gen_component_docs.py --check"
gate "Schemas current" "$PY scripts/export_schemas.py --check"
gate "Reference docs current" "$PY scripts/gen_docs.py --check"
gate "Doc tests (offline)" "$PY scripts/doc_tests.py"
gate "Template metadata current" "$PY scripts/template_metadata.py --check"
gate "Register and checklist match" "$PY scripts/check_register.py"
gate "Release version consistent" "$PY scripts/release_version.py --check"
if [ $DOCKER = 1 ] && [ -n "${QSTUDIO_CONTRACTS_PG_URL:-}" ]; then
  gate "Frozen contracts (with PostgreSQL)" "$PY scripts/contracts.py check --require db-postgres"
else
  gate "Frozen contracts (SQLite only)" "$PY scripts/contracts.py check"
fi
gate "NOTICE and copyleft explained" "$PY scripts/sbom.py --check"
gate "Backend unit and conformance tests" "$PY -m pytest -m 'not slow' -q -p no:cacheprovider"
if [ $FLAKY = 1 ]; then
  gate "Flaky tests (unit suite, 3 fresh runs)" "$PY scripts/flaky_check.py -n 3 tests -- -m 'not slow'"
fi
if [ $FAST = 0 ]; then
  gate "Backend acceptance tests (slow)" "$PY -m pytest -m slow -q -p no:cacheprovider"
  gate "Check overhead gate" "$PY bench/checks/overhead.py --check"
  gate "Middleware overhead, predictor" "$PY bench/middleware/overhead.py --check && $PY bench/middleware/predictor.py --check"
fi
if [ $DOCKER = 1 ]; then
  gate "Caddy configurations parse" "for f in deploy/Caddyfile deploy/railway/Caddyfile; do docker run --rm -e PORT=8080 -e QSTUDIO_API_UPSTREAM=api.railway.internal:8000 -v \"\$PWD/\$f:/etc/caddy/Caddyfile:ro\" caddy:2.11.7-alpine@sha256:eb4d35b7452d1ab6171fbdbe8d9275b2301dad6dad92115d91e19fb9b24d510f caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile || exit 1; done"
else
  skip "Caddy configurations parse" "needs Docker"
fi
if [ $DOCKER = 1 ]; then
  gate "Platform suite (Postgres, Redis, S3)" "$PY -m pytest -m integration -q -p no:cacheprovider"
else
  skip "Platform suite (Postgres, Redis, S3)" "needs Docker"
fi

# Frontend (CI's frontend job).
FE="cd frontend &&"
[ -d frontend/node_modules ] || gate "npm ci" "$FE npm ci --prefer-offline --no-audit --no-fund"
gate "Frontend type-check" "$FE npm run type-check"
gate "Frontend lint" "$FE npx biome lint src dev ../packages/q-orbs/src ../packages/q-sim-render/src"
gate "Frontend unit tests" "$FE rm -rf node_modules/.vitest-cache && npm test"
gate "Frontend build" "$FE npx vite build"
gate "Production bundle: nothing closed" "$FE node scripts/check_bundle.mjs dist"
gate "Production bundle: performance budgets" "$FE node scripts/check_budgets.mjs dist"
if [ $FAST = 0 ]; then
  gate "Frontend end-to-end (Playwright)" "$FE npx playwright test"
fi
if [ $DEAD = 1 ]; then
  gate "Dead-control matrix (production build)" "$FE npm run test:dead-controls"
fi

# Docs (CI's docs job): the site builds with no dead link or #anchor (docs/.vitepress/linkcheck.mts), and the
# spelling check. codespell (GPL-2.0) is a CI-only tool that is never a project dependency: used when installed.
DOCS="cd docs &&"
[ -d docs/node_modules ] || gate "Docs npm ci" "$DOCS npm ci --prefer-offline --no-audit --no-fund"
gate "Docs site build and link check" "$DOCS npx vitepress build"
if command -v codespell >/dev/null 2>&1; then
  gate "Spelling (codespell)" "codespell docs README.md CHANGELOG.md SECURITY.md CONTRIBUTING.md"
else
  skip "Spelling (codespell)" "codespell is not installed (CI-only tool; pipx run --spec codespell==2.4.1 codespell)"
fi

echo
echo "| Result | Gate | Time | Log or reason |"
echo "|---|---|---|---|"
for r in "${RESULTS[@]}"; do
  IFS='|' read -r s n t l <<<"$r"
  echo "| $s | $n | $t | $l |"
done
echo
echo "Repository: $ROOT ($(git rev-parse --short HEAD))   Docker: $([ $DOCKER = 1 ] && echo yes || echo no)   Logs: $WORK"
exit $FAILED
