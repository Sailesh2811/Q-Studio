# Qaulium Studio 0.9.0-beta.1 (release notes)

The first tagged release of Qaulium Studio: Phases 1 to 1.12, sealed as a **beta** on the `release/phase1` branch.
Written in Phase 1.12 M5; the tag is created in M7 once every acceptance check passes. These notes are also the body of
the GitHub Release that `.github/workflows/release.yml` creates for the tag.

## Version and licence

| | |
|---|---|
| Release version | `0.9.0-beta.1` (git tag `v0.9.0-beta.1`, images, npm packages, OpenAPI `info.version`, docs) |
| Python packages | `0.9.0b1` (PEP 440 spelling of the same version; `backend/qstudio_api/qstudio_api/version.py` maps one to the other, `scripts/release_version.py --check` keeps them in step) |
| Licence | proprietary, all rights reserved (`LICENSE`); third-party licences and how each component is used in the images: `NOTICE` |
| Branch | `release/phase1` (bug, security and documentation fixes only); new work on `phase2` |

## What is in it

A visual and code-first studio for quantum, classical and hybrid workflows: the Integration Canvas with circuit
composer, OpenQASM 3, dynamic circuits and variational loops; MENOS (default), Aer, PennyLane and IBM Runtime backends;
run history, compare and debugger; the Flow | Code notebook view; datasets, the artifact store and the QML module;
parameter sweeps and verification; deployed workflows as versioned HTTP APIs with keys, scaling and rollback; and the
Phase 1.11 platform (Storage, Databases, Functions, Compute, Monitor) on a laptop. Phase 1.12 made it ready for the cloud:
cloud mode with strict settings validation, `qstudio migrate` and `qstudio doctor --cloud`, the Railway service layout
and driver, hardening, backups, frozen contracts and the release pipeline. The full list by phase is in `CHANGELOG.md`.

## What "beta" means here

* **Billing:** prices are configuration placeholders labelled "Beta prices"; usage is metered into the Batteries ledger
  and **nothing is charged** (`billing.charge: false`). Budgets and spend alerts therefore never trigger (KI-BILL-1).
* **Cloud:** nothing has been deployed to Railway by this phase. `DEPLOY_TO_RAILWAY.md` is complete and rehearsed on the
  production-like profile; the items no one has verified on Railway are listed there (section 14) and in register X15.
* **Sign-in in production:** OIDC, with a token pasted on the sign-in screen; no redirect flow (register X01). Fine for a
  closed beta with known users, not for a public one.
* **Public URL:** locked until a person signs `docs/SECURITY_SIGNOFF.md` (`CLOUD_CONFIG_CHECKLIST.md` step 16).

## Production profile (Railway)

| On | Off (built and tested; not release-ready on Railway) |
|---|---|
| Canvas, runs on `worker-sim` and `worker-qpu`, datasets and artifacts in the bucket, projects, accounts (OIDC), Batteries metering, Monitor with its stores (`metrics`, `logs`, `otel-collector`), the assistant (with a Groq key) | Storage, Databases, Functions, Compute (need the Docker socket; Storage also by decision), the code sandbox, the Quantum AI Agent panel, Kubernetes drivers, the native Build Factory; customer deployments until the `railway` driver is configured (`QSTUDIO_INSTANCES_DRIVER=none` first) |

Every switch, with its default per profile and its tests: `FEATURE_FLAGS.md`.

## Images

On the tag, the release workflow builds every image from `deploy/railway/`, tags it with the version, pushes it to
GitHub Container Registry and records its digest:

| Image | Service |
|---|---|
| `ghcr.io/<owner>/qstudio-api:0.9.0-beta.1` | `api` |
| `ghcr.io/<owner>/qstudio-scheduler:0.9.0-beta.1` | `scheduler` |
| `ghcr.io/<owner>/qstudio-worker-sim:0.9.0-beta.1` | `worker-sim` |
| `ghcr.io/<owner>/qstudio-worker-qpu:0.9.0-beta.1` | `worker-qpu` |
| `ghcr.io/<owner>/qstudio-web:0.9.0-beta.1` | `web` |
| `ghcr.io/<owner>/qstudio-metrics:0.9.0-beta.1` | `metrics` |
| `ghcr.io/<owner>/qstudio-logs:0.9.0-beta.1` | `logs` |
| `ghcr.io/<owner>/qstudio-otel-collector:0.9.0-beta.1` | `otel-collector` |
| `ghcr.io/<owner>/qstudio-instance:0.9.0-beta.1` | runtime of deployed workflows (`QSTUDIO_RAILWAY_RUNTIME_IMAGE`) |

Release assets: `images-0.9.0-beta.1.txt` (each image with its `sha256` digest; deploy by digest), a CycloneDX SBOM per
image and for the Python and npm dependencies, `NOTICE`, `LICENSE` and `SHA256SUMS`. Packages pushed for the first time
are private on GHCR: set each to Public once (`DEPLOY_TO_RAILWAY.md` section 2).

## Upgrading, deploying, rolling back

* From an earlier build (before or after Phase 1.11): `UPGRADE.md`: migrations (18 core steps and the platform
  namespaces), the new required production settings, the sign-in changes (`?token=` only on WebSockets, project-scoped
  access keys, OIDC only in production) and observability now opt-in on a laptop.
* First cloud deployment: `DEPLOY_TO_RAILWAY.md`, with `CLOUD_CONFIG_CHECKLIST.md` for launch day; every variable is in
  `ENVIRONMENT.md`.
* Rollback: `ROLLBACK.md` (code-only redeploy, or the pre-release backup restored into a recreated database).

## Known issues and gaps

* `KNOWN_ISSUES.md`: no release-blocking issue in the code. **KI-SEC-1** (a Groq API key committed in
  `backend/qroq.api`) must be revoked before the repository or any image is made public; the images do not contain it.
  Medium items to know before going live: KI-RUN-1 (a worker killed after its draining time leaves its run `running`),
  KI-DB-3 (`qstudio migrate` takes no backup: take it by hand), KI-SEC-4 (per-IP rate limits may see Railway's edge as
  the client), KI-OPS-1 (API memory growth in the soak).
* `NOT_COVERED_REGISTER.md`: what this release does not cover, with who must act and where it will be built or
  configured.

## How it was verified

The Phase 1.12 acceptance checks (`PLAN_1_12.md` section 12.1), recorded in `STABILIZATION_REPORT.md` and in CI:
unit, conformance and acceptance tests; integration tests on the compose stack; the production-like smoke test (sign-in,
project, run, artifacts, headers, logs without secrets, Monitor ready, `doctor --cloud`) and the doc tests of
`DEPLOY_TO_RAILWAY.md` on the same profile; backup and restore of PostgreSQL in CI; frozen contracts; the scan gate,
SBOMs and `NOTICE`. The release workflow re-runs the whole CI on the tagged commit before it publishes anything.
