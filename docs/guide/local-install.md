# Install and run locally

> **Self-hosting.** This page runs Qaulium Studio from a checkout on your own machine. To use Studio, you do not need
> any of this: sign in at [studio.qauliumai.com](https://studio.qauliumai.com) ([Getting started](/guide/getting-started)).

About five minutes from clone to your first result.

## Requirements

| need | version | notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | any recent | installs and pins Python 3.12 for you |
| Node.js | ≥ 20.19 | for the UI and these docs |
| OS | Linux | developed and tested on Linux. macOS and Windows have not been tested. |

No quantum hardware or account is needed — everything runs on local simulators.

## 1 · Install and start the backend

<!-- doctest: skip reason="starts a long-running server" -->
```bash
cd qstudio
uv sync                                            # Python 3.12 + pinned dependencies
uv run uvicorn qstudio_api.main:app --port 8000    # the API
```

Ready when you see `Uvicorn running on http://127.0.0.1:8000`. Check it:

<!-- doctest: offline expect="build_factory" -->
```bash
curl -s ${QSTUDIO_URL:-http://localhost:8000}/health
# {"ok":true,"build_factory":"python",…}
```

Interactive API docs are served at <http://localhost:8000/docs>.

::: tip First start may seem to "restart"
On Linux the backend re-executes Python once at start-up to enlarge a glibc setting that the native quantum libraries need. It is automatic and takes milliseconds. Details: [Troubleshooting](#import-errors-about-static-tls).
:::

## 2 · Start the UI

<!-- doctest: skip reason="installs the frontend and starts its development server" -->
```bash
cd qstudio/frontend
npm install
npm run dev
```

Open <http://localhost:3000>. The dev server forwards `/api/*` to the backend on port 8000.

## Sign-in on a local install

A laptop install does not use Supabase. `QSTUDIO_AUTH` decides how you sign in:

| `QSTUDIO_AUTH` | How you sign in |
|---|---|
| `off` | Not at all: one local user. Keep the API on `127.0.0.1`. |
| `dev` | Any email address, no password. For trying several accounts and for tests. Never on a shared server. |
| `oidc` | A token from your own identity provider. Development only: production refuses it. |
| `supabase` | As on hosted Studio, against your own Supabase project. |

Production refuses `off`, `dev` and `oidc` at start-up. The settings
(`QSTUDIO_AUTH`, `QSTUDIO_SUPABASE_URL`, `QSTUDIO_SOCIAL_PROVIDERS`,
`QSTUDIO_SIGNUP_ENABLED`, `TERMS_URL`, `PRIVACY_URL`) are described in
[Configuration](/reference/configuration). Production refuses to start with sign-up on unless
both document addresses are set.

## 3 · First run

Follow [Your first workflow](/guide/getting-started#your-first-workflow): the steps are the same on a local install.

## Serving these docs

<!-- doctest: skip reason="installs the docs site and starts its development server (CI builds the site in the docs job)" -->
```bash
cd qstudio/docs
npm install
npm run dev        # live-reloading docs at http://localhost:5173
npm run build      # static site in docs/.vitepress/dist — host it anywhere
npm run preview    # serve the built site locally
```

Hosting under a sub-path (for example GitHub Pages at `/qstudio/`): `DOCS_BASE=/qstudio/ npm run build`.

## Troubleshooting a local install

### The UI says the backend is not reachable

Start it, and check it:

<!-- doctest: skip reason="starts a long-running server" -->
```bash
cd qstudio && uv run uvicorn qstudio_api.main:app --port 8000
curl http://localhost:8000/health
```

If the backend is on another port: `QSTUDIO_API_URL=http://localhost:<port> npm run dev` in `frontend/`.
If you serve the UI some other way, set `QSTUDIO_CORS_ORIGINS` on the backend to the UI's origin.

### `npm run dev` in `docs/` shows docs but I can't *use* the platform

The docs server only serves these pages. The platform is the backend and the UI: start both as above.

### Import errors about static TLS {#import-errors-about-static-tls}

`cannot allocate memory in static TLS block` while importing Qiskit Aer, PennyLane Lightning or Qiskit itself is a Linux glibc limit: too little room is reserved for the native libraries together. The backend's start-up hook handles it by setting `GLIBC_TUNABLES=glibc.rtld.optional_static_tls=65536` and re-executing Python once. If you still see it:

- run through `uv run` so the hook (installed with `qstudio-exec`) is active;
- or set it yourself: `export GLIBC_TUNABLES=glibc.rtld.optional_static_tls=65536`;
- don't set `QSTUDIO_NO_TLS_REEXEC=1` unless you have set the tunable yourself.

Programs *started from* Python (Node, etc.) do not inherit the setting, on purpose.
