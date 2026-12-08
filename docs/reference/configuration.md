# Configuration

> **Status: current for the release candidate.** **The complete list of settings is
> [ENVIRONMENT.md](/release/ENVIRONMENT)**: it is generated from `settings.py` (`scripts/gen_env_docs.py`) and checked
> in CI, so it is always current. This page explains the common settings for a laptop install. Production
> (`QSTUDIO_ENV=production`) refuses some values at start-up, for example `QSTUDIO_AUTH` other than `supabase` and
> every feature that is not in this release; see [Operator configuration](/deploy/operators/configuration) and
> [FEATURE_FLAGS.md](/release/FEATURE_FLAGS).

## Backend environment variables

| variable | effect |
|---|---|
| `QSTUDIO_BUILD_FACTORY` | `python` (default) or `native`; see [Build Factory](/architecture/build-factory) |
| `QSTUDIO_CORS_ORIGINS` | comma-separated origins allowed to call the API (default `http://localhost:3000`) |
| `QISKIT_IBM_TOKEN` | IBM Quantum API key — enables `ibm_runtime` |
| `QISKIT_IBM_INSTANCE` | IBM instance / CRN (optional) |
| `QISKIT_IBM_BACKEND` | IBM device name; default is the least busy device |
| `QISKIT_IBM_CHANNEL` | default `ibm_quantum_platform` |
| `QISKIT_IBM_MAX_QUBITS` | qubit limit used for routing (default 127) |
| `QSTUDIO_AUTH` | `off` (default on a laptop, one local user), `dev` (sign in with any email — local testing only), `oidc` (development only) or `supabase` (the only mode production accepts); see [Sign in](/guide/sign-in) |
| `QSTUDIO_OIDC_ISSUER`, `QSTUDIO_OIDC_AUDIENCE` | `oidc` mode: your identity provider's issuer URL and this API's audience; tokens are verified against the issuer's JWKS |
| `QSTUDIO_DEV_AUTH_SECRET` | `dev` mode: signing key for dev tokens (default: a random key kept in the database) |
| `QSTUDIO_DB` | where the run history is stored (SQLite file); default `~/.qstudio/runs.db` |
| `QSTUDIO_DATABASE_URL` | `postgresql://…`: use Postgres instead of SQLite (schema migrated on start) |
| `QSTUDIO_REDIS_URL` | `redis://…`: queue runs in Redis for `python -m qstudio_api.worker` processes, and stream run logs through Redis; without it the API runs them on its own thread pool |
| `QSTUDIO_S3_ENDPOINT`, `QSTUDIO_S3_BUCKET`, `QSTUDIO_S3_ACCESS_KEY`, `QSTUDIO_S3_SECRET_KEY`, `QSTUDIO_S3_REGION` | S3-compatible storage for large results (bucket created if missing); without them, files under `QSTUDIO_OBJECTS_DIR` (default `~/.qstudio/objects`) |
| `QSTUDIO_RESULT_INLINE_MAX` | results larger than this many bytes go to object storage (default 1048576) |
| `QSTUDIO_SECRET_KEY` | 32 random bytes, base64: encrypts org secrets (AES-256-GCM). Unset = secrets disabled. A changed key without rotation refuses to start ([rotation](../deploy/operators/secret-key-rotation)) |
| `QSTUDIO_SECRET_KEY_PREVIOUS` | comma list of earlier master keys, accepted for reading and verifying only while `qstudio keys rotate` re-seals under the current key |
| `QSTUDIO_SANDBOX` | `off` disables the code sandbox (default: on when Docker and the image are available). Not in this release on hosted Studio: production requires `off` |
| `QSTUDIO_SANDBOX_IMAGE`, `QSTUDIO_SANDBOX_TIMEOUT`, `QSTUDIO_SANDBOX_MEMORY` | sandbox image (default `qstudio-sandbox:latest`), wall-clock limit in s (20), memory (512m) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | export traces and metrics over OTLP/HTTP (standard `OTEL_*` variables apply); unset = no telemetry leaves the process |
| `QSTUDIO_BATTERIES` | `on` (default) / `off`: metering, plans and perks; with auth off the local user starts on `local_plan` |
| `QSTUDIO_BATTERIES_CONFIG`, `QSTUDIO_PLANS_CONFIG` | paths of `batteries.yaml` and `plans.yaml` (default: `config/` in the working directory). Every plan must define every perk, including the simulation perks `sim_grid_cells`, `sim_max_steps` and `sim_frames_stored` (whole numbers ≥ 1); each narrows the server cap in `platform.yaml` `multiphysics` (`max_grid_cells`, `max_steps`, `frames.max`), and the limit in force is the smaller of the two. With `QSTUDIO_BATTERIES=off` only the server caps apply |
| `QSTUDIO_ADMINS` | comma-separated emails of platform admins, who assign plans and grant batteries outside production (with auth off, the local user); in production Qaulium Admin does this |
| `QSTUDIO_RECHARGE_INTERVAL` | seconds between background checks for due billing months (default 300) |
| `QSTUDIO_INSTANCES_CONFIG` | path of `instances.yaml`: driver, sizes, limits, sleep, rate limit |
| `QSTUDIO_CONTROL_URL` | how instance containers reach the API (compose: `http://api:8000`; default `http://host.docker.internal:8000`) |
| `QSTUDIO_INSTANCE_BASE` | image instances are built from (default `qstudio-api:dev`) |
| `QSTUDIO_PUBLIC_PORT` | port in instance URLs (default 8080) |
| `QSTUDIO_TEMPLATES_DIR` | templates that can be deployed (default: `templates/workflows`) |
| `QSTUDIO_ENV` | `development` (default), `staging` or `production`. Production refuses `qstudio seed-dev` and the UI shows no environment chip |
| `QSTUDIO_SEED_CATALOG` | `off` skips importing the curated dataset catalog (`templates/datasets`) at start-up; on by default, idempotent (each seed once per checksum) |
| `QSTUDIO_SEEDS_DIR` | where the curated dataset catalog is (default: `templates/datasets`) |
| `QSTUDIO_MARKETPLACE_CONFIG` | the marketplace settings file: redistribution licences for public listings, featured collections, size limit (default: `config/marketplace.yaml`) |
| `QSTUDIO_SNIPPETS_DIR` | the shipped notebook snippets (default: `templates/snippets`) |
| `TEMPLATE_VERIFICATION_OUT` | (CI) with the acceptance tests, write which templates passed every test; a release build embeds it as the gallery's Verified marks |
| `QSTUDIO_TUNNEL_IMAGE`, `QSTUDIO_TUNNEL_ORIGIN` | cloudflared image and the origin a public tunnel forwards to |
| `QSTUDIO_INSTANCE_TICK` | seconds between sleep/uptime checks (default 30) |
| `DOCKER_HOST`, `DOCKER_CONTEXT` | which Docker Engine the API drives (the Docker SDK's own variables) |
| `QSTUDIO_LOG_JSON`, `QSTUDIO_LOG_LEVEL` | `1` = one JSON object per log line, with trace ids; level (default `INFO`) |
| `QSTUDIO_CALIBRATION_DEVICE` | IBM device whose bundled calibration snapshot drives `aer_calibrated` (a `Fake…` class in `qiskit_ibm_runtime.fake_provider`); default `FakeBrisbane` |
| `QSTUDIO_IBM_FAKE_BACKEND` | e.g. `FakeManilaV2`: run the IBM adapter on a local fake device, no account |
| `QSTUDIO_NO_TLS_REEXEC` | `1` = don't re-execute Python with the glibc TLS tunable (Linux start-up hook) |
| `QSTUDIO_NO_GOMP_PRELOAD` | `1` = also skip the libgomp preload fallback |

Credentials are read **only** from the environment, never from graphs, the browser or the repository. `.env*`, keys and `qiskit-ibm.json` are git-ignored.

## `qstudio.toml`

Optional, read from the directory the backend starts in. Environment variables win.

```toml
[qstudio]
build_factory = "python"     # or "native"

[qstudio.ibm]                # non-secret IBM settings
backend = "ibm_brisbane"
instance = "crn:…"
channel = "ibm_quantum_platform"
max_qubits = 127
```

## Frontend

| variable | effect |
|---|---|
| `QSTUDIO_API_URL` | where the dev server proxies `/api` (default `http://localhost:8000`) |
| `VITE_QSTUDIO_API` | base URL the browser uses instead of `/api` (e.g. a deployed backend) |

Browser-side preference: the **Compact / Circuit** node style is stored in `localStorage` (`qstudio.nodeStyle`).

## Docs site

| variable | effect |
|---|---|
| `DOCS_BASE` | base path when hosting under a sub-path, e.g. `DOCS_BASE=/qstudio/ npm run build` |

## Development / testing

| variable | effect |
|---|---|
| `QSTUDIO_UPDATE_GOLDEN=1` | rewrite the golden IR files in `tests/conformance/golden/` |
