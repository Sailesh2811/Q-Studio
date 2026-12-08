# Desktop edition: what changed from qstudio

This repository is `qstudio` at commit `3ea0728` (`/home/hari/QauliumAI/Development/Studio/qstudio`, imported
as commit `cd5500d` with its tracked files only, without `prompt.txt` and `.env.example`). The interface and
every other feature are as they were. Five things were removed, and a desktop shell was added. The previous
rebuild is kept at the git tag `rebuild-2026-11-22`.

## Removed

### The AI assistant (Aiden chat)
- Backend: `qstudio_api/aiden/`, `qstudio_api/assistant/`, `qstudio_middleware/abgate.py`,
  `qstudio_physics/knowledge.py` and its knowledge pack, `config/aiden_ab.yaml`, `evals/aiden/`; the
  `/v1/assistant*`, `/v1/aiden*` routes; the assistant's settings, rate limit, retention jobs and spend alert;
  `scripts/check_providers.py`; `langchain-groq` and `langchain-core`.
- Frontend: the chat screen and panel, Aiden settings, the workflow offer, the assistant hooks and API clients.
- Kept: the database tables that earlier databases already hold (`assistant_*`; the account purge still
  clears a person's rows in them) and the admin contract's `aiden_usage_daily_v1` view (a frozen contract).

### The assistant's leftovers and the flame mascot (2026-12-05)
- Backend: the `aiden` actor value in the spec engine (`ACTORS` is now `user`, `automation`), the assistant's
  middleware knowledge pack (`qstudio_middleware/data/awareness.yaml`), the Groq list prices in
  `config/batteries.yaml` (`aiden.*`, recorded in `contracts/accepted-breaks.yaml`), the Aiden-vs-Auto A/B eval
  (`evals/`, which imported the removed `aiden` and `abgate` modules) and its CI and release-check gates, the
  `live` pytest marker, and the assistant's mock-allowlist entry.
- Frontend: the flame mascot "Aiden" / Little Fire (`packages/q-flamebot`, `components/mascot/`,
  `welcome/create-mascot.tsx`, `lib/flamebot-prefs.ts`, `lib/photosafe.ts` and the account menu's
  *Photosensitive-safe animation* item, which only drove the mascot), its uses on the start, Create-project,
  Batteries and live-run screens, its dev page, unit and e2e tests, and the e2e screens for the chat.
- Docs: the assistant's guide and design records (`docs/aiden/`, `docs/assistant/`, `guide/assistant.md`,
  `release/AIDEN_CAPABILITIES.md`, `middleware/AIDEN_VS_AUTO.md`, `multiphysics/AGENT_EVALS.md`), the mascot's
  (`docs/mascot/`, `bench/q-mascot/`), and Aiden in the user guide and reference pages. Release records under
  `docs/release/` and the phase plans are left as written.

### Sign-in and accounts sign-in
- Every request is the single local user (`QSTUDIO_AUTH` is fixed to `off`; it is not a setting).
- Removed: Supabase sign-in (`supabase_auth.py`, `supabase/`), generic OIDC, personal access tokens and the CLI
  device flow (`cli_auth.py`), "sign out everywhere", `qstudio login`/`logout` and the keychain dependency;
  in the interface the sign-in screen, security dialog, CLI approval page, Supabase client and token headers.
- Kept for the test suite only: the `dev` mode with `POST /auth/dev/login`, so tests can still act as two users
  and check that organisations stay separate. The application cannot be switched to it.
- Organisations, admin, Batteries (plans and billing), marketplace and sharing are unchanged.

### Deploy
- Removed: `deploy/` (Railway, Caddy, images), both `docker-compose` files, `.dockerignore`, the Railway driver,
  the deploy and instance routes (`/v1/instances`, `/v1/environments`, `/v1/artifacts/{id}/deploy`, the
  instance gateway), `qstudio deploy`, `verify-deploy`, `instances`, `logs`, `rollback`, `promote`, instance
  keys, `env`, `plan`, `apply`, `export`, `doctor --cloud`, the release and image-publishing workflows, Vercel
  configuration, and the deploy buttons and pages in the interface.
- The instances data model stays inside the backend (the run hooks and the account purge still take it as an
  argument); nothing reaches it.

### The Deployments panel and the platform behind it (2026-11-23)
- Interface: the rocket button in the left rail, the Deployments page (`components/platform/`, Services,
  Functions, Databases, Storage, Monitor, Networking, Variables & Secrets), its command-palette entry,
  `lib/api/platform.ts`, `lib/platform-graph.ts`, `lib/server-closed.ts`, and the unused instance and deploy
  calls and types in `lib/api/client.ts`.
- Backend: the whole `qstudio_api/platform/` package (resources, reconciler, event bus, keys, Docker and
  Kubernetes drivers, and the Storage, Compute, Databases, Functions and Monitor services), its routes
  (`/v1/platform/*`, `/s3/*`), its settings (`QSTUDIO_PLATFORM_CONFIG`, the driver, Kubernetes and Monitor
  variables), `config/platform*.yaml`, the `storage`, `db`, `fn`, `monitor`, `service`, `volume`, `job` and
  `exec` CLI commands, `templates/stacks/`, the `deploy-file` contract, `scripts/gen_deploy_docs.py`,
  `scripts/k8s_dns.py`, `scripts/s3_conformance.py`, and the deploy documentation (`docs/deploy/`,
  `docs/guide/deploy.md`).
- Moved out, because other parts use them: the per-module migration runner (`migrations_ns.py`, same
  `platform_migrations` table) and the audit log (`audit.py`, same `platform_audit` table); the
  simulation-size caps to `config/multiphysics.yaml`; the alert-webhook signature into `ops.py`.
- Existing databases keep their platform tables untouched: nothing deletes user data.

### Configuration by environment variables
- New package `backend/qstudio_config`: settings are read from `settings.toml` in the user's configuration
  folder (`~/.config/qaulium-studio/` on Linux, `%USERPROFILE%\AppData\Roaming\Qaulium Studio\` on Windows),
  with the same names as before (`QSTUDIO_MENOS_THREADS = "8"`). No file means every default.
- Every `os.environ` / `os.getenv` read in the backend now goes through it (73 files). `.env` loading and
  `python-dotenv` use, `scripts/setup_env.py`, `gen_env_docs.py`, `production_like_env.py` and
  `docs/release/ENVIRONMENT.md` are gone. The interface reads no `VITE_*` variables; `vite.config.ts` reads none.
- Left on the environment on purpose (each named in `tests/unit/test_desktop_edition.py`): the glibc
  static-TLS hook (glibc reads `GLIBC_TUNABLES` itself), the native-build `setup.py`, and two lines that pass
  the environment, without `PGPASSWORD`, to `pg_dump`.
- The test suite alone points the settings at the process environment (`tests/conftest.py`,
  `tests/subprocess_site/`), so the existing tests keep setting values per test.
- Fonts: Inter, JetBrains Mono and Chivo are bundled (`@fontsource-variable/*`) instead of loaded from Google.

Frozen contracts: every breaking change above is recorded in `contracts/accepted-breaks.yaml`, and the
snapshots were updated with `scripts/contracts.py update`.

## Added: the desktop app

- `desktop/` (Electron 44.10.2, electron-builder 26.18.0): starts the bundled Python server on a free
  loopback port and shows the interface in a window. Links to other sites open in the browser.
- `backend/qstudio_api/qstudio_api/desktop.py`: one loopback address serves the built interface and the API
  (`/api/...`), with a Content-Security-Policy that allows nothing outside it.
- `scripts/build_studio.py linux|win`: CPython 3.12.13 (python-build-standalone, checked against the
  release's SHA-256) with every package of `uv.lock` for that platform (wheels only), the backend in the
  repository's layout, `config/`, `templates/`, `schemas/` and `frontend/dist`.

### Build

```
uv sync
(cd frontend && npm ci && npm run build)
uv run python scripts/build_studio.py linux win
(cd desktop && npm ci && npx electron-builder --linux deb --x64 && npx electron-builder --win nsis --x64)
scripts/test-deb.sh 22.04 24.04       # clean containers, network off
```

Outputs: `out/qaulium-studio_0.9.0-beta.1_amd64.deb` (440,289,228 B) and
`out/qaulium-studio_0.9.0-beta.1_x64.exe` (418,002,047 B). Every module ships byte-compiled, so Python never
writes into the installation folder (and an uninstall leaves nothing behind).

### Windows fixes
- The first `.exe` stopped at start-up: `platform/events.py` and `platform/reconciler.py` used `os.uname()`,
  which Windows does not have. They used `platform.node()` from then on (both files went with the platform on
  2026-11-23), and `test_the_backend_uses_no_posix_only_os_functions` keeps such calls out. The other
  POSIX-only use in the backend is guarded (`migrate.py` falls back to `msvcrt`).
- Checked on Linux with the backend's own code denied every POSIX-only `os` function and module (`fcntl`,
  `resource`, `pwd`, `grp`, `termios`): the server starts, every argument-free GET route answers without a
  server error, and the GHZ workflow succeeds on MENOS. Without the fix, the same check fails with the error
  Windows showed.

## Tested

- Backend, before any change (`3ea0728` as imported): 4,103 passed, 7 failed. After: see the commit message
  of the last commit; the three failures left (`test_check_naming`, `test_check_register`,
  `test_marketplace_datasets::test_the_fetch_cap_is_a_declared_setting_with_its_default`) also failed before.
- Frontend: 79 files / 575 tests before; 65 files / 511 tests after (the 14 removed files tested only removed
  code); type-check, lint and build pass.
- `.deb` on clean Ubuntu 22.04 and 24.04 with networking off: installs; the window opens on the original start
  screen (`out/test-deb-*/window.png`); the server answers within about 6.5 s; `/auth/config` is `off` and
  `/me` is the local user; the assistant, Aiden, instances and CLI sign-in routes answer 404; the GHZ
  workflow runs on MENOS and succeeds; purge removes the app.

## Not verified

- **The Windows `.exe` has been run on Windows once (it stopped with the `os.uname` error, now fixed); the fixed
  build has not been run on Windows yet.** Every package installed for Windows from wheels. Wine
  (10.0) cannot load NumPy 2 (`ucrtbase.crealf` is not implemented in Wine), so the Windows bundle could not be
  checked here; that is a Wine limitation, not evidence about Windows.
- The Playwright suites (`e2e`, `e2e-prod`, `e2e-live`) still mention sign-in, Aiden chat and deploy and were
  not updated or run; `test:dead-controls` still uses inline environment syntax.
- `.github/workflows/ci.yml` still has jobs for the removed compose stack and scripts; CI has not run since
  2026-10-30 (GitHub billing) and this repository has no remote.
- The package is not signed (neither `.deb` nor `.exe`); the maintainer field is `Qaulium AI <unset>`.
