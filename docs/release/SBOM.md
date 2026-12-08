# SBOM and third-party licences

Phase 1.12 M4. Qaulium Studio is proprietary (`LICENSE`: all rights reserved). Third-party components keep
their own licences; `NOTICE` lists them by licence and says how every copyleft component is used.

## What is generated

`scripts/sbom.py` writes CycloneDX 1.7 JSON files into `dist/sbom/` (git-ignored) and rewrites `NOTICE`:

| File | Contents | Produced by |
|---|---|---|
| `python.cdx.json` | Python packages the images install: `uv.lock` without the dev group (the API, scheduler and worker images run `uv sync --locked --no-dev`) | `trivy fs` on `uv.lock`, licences added from each package's installed metadata |
| `npm-frontend.cdx.json` | the frontend's npm packages (`frontend/package-lock.json`) | `trivy fs`, licences from the lockfile |
| `npm-docs.cdx.json` | the docs site's npm packages (`docs/package-lock.json`) | `trivy fs`, licences from the lockfile |
| `image-<role>.cdx.json` (`--images`) | one per release image: OS packages, Python packages, Go modules | `trivy image` over a `docker save` archive (trivy never gets the Docker socket) |

Release images (`--images`; defaults are the tags CI's security job builds, `--image <ref>` overrides):

| Role | Default tag | Dockerfile | Railway images with the same contents |
|---|---|---|---|
| api | `qstudio-api:dev` | `deploy/api.Dockerfile` | `deploy/railway/api.Dockerfile`, `scheduler.Dockerfile`, `worker-sim.Dockerfile`, `worker-qpu.Dockerfile` (same base image, same `uv sync --locked --no-dev`; only the start command differs) |
| web | `qstudio-web:dev` | `deploy/web.Dockerfile` | `deploy/railway/web.Dockerfile` (same Caddy base and bundles; different Caddyfile) |
| sandbox | `qstudio-sandbox:latest` | `deploy/sandbox/Dockerfile` | none (laptop only; off in production) |
| logs | `qstudio-logs:dev` | `deploy/monitor/logs.Dockerfile` | none (opt-in observability profile) |

`deploy/worker-gpu.Dockerfile` (MENOS CUDA) is not release-ready and has no SBOM. Images we only reference
(PostgreSQL, Valkey, RustFS, VictoriaMetrics, the OpenTelemetry Collector, engine images of the platform
services) are not built or shipped by us; their licences are reviewed in `docs/deploy/LICENSE_REVIEW.md`.

## Commands

```bash
uv sync --locked                                         # licences are read from the installed packages
uv run python scripts/sbom.py --check                    # NOTICE current? no Docker, no network
uv run python scripts/sbom.py --no-sbom                  # rewrite NOTICE's dependency sections only
uv run python scripts/sbom.py                            # + Python and npm SBOMs (Docker for trivy)
docker build -t qstudio-api:dev -f deploy/api.Dockerfile .   # (and the other images)
uv run python scripts/sbom.py --images                   # + one SBOM per image, NOTICE's image section
uv run python scripts/sbom.py --images --check           # copyleft in the images explained? (no files written)
uv run python scripts/sbom.py --images --image qstudio-railway-api:x --out dist/sbom/railway-api --no-notice
```

trivy's cache is the Docker volume `qstudio-trivy-cache`, shared with the scan gate.

`NOTICE` is rewritten between its markers only. Its image section lists OS packages by name (not version):
base images move with `apk upgrade` / `apt-get` rebuilds (KI-BUILD-1), so `--images --check` only warns when that
section differs, while an unexplained copyleft component fails.

## Copyleft rule (enforced)

Every component whose licence is copyleft (GPL/AGPL, or weak: LGPL, MPL, EPL, CDDL …; an `OR` with a permissive
choice counts as permissive) must have an entry in `COPYLEFT_USES` in `scripts/sbom.py` saying how it is used
(imported unmodified, separate program, base OS, dynamically linked …). Base-OS packages of an image are covered
by that image's `os:<role>` entry. A new copyleft dependency without an entry fails `--check` (backend CI job)
and `--images --check` (security CI job), and shows as `NOT EXPLAINED` in `NOTICE`.

## Tool pins

| Tool | Pin | Where |
|---|---|---|
| trivy | `aquasec/trivy:0.75.0@sha256:af6acf9a…3d855daa` (the same pin as the scan gate) | `TRIVY` in `scripts/security_scan.py`, imported by `scripts/sbom.py` |
| uv | the CI's `astral-sh/setup-uv` version; `uv export --frozen --no-dev` lists the shipped Python packages | `scripts/sbom.py` |
| Python licence metadata | `importlib.metadata` of the environment synced from `uv.lock` | `scripts/sbom.py` |

## CI

| Job | What runs | Gate |
|---|---|---|
| `backend` | `scripts/sbom.py --check` | fails if `NOTICE`'s dependency sections are stale or a copyleft dependency is unexplained |
| `security` | after the image builds: `scripts/sbom.py --images --check`, then `scripts/sbom.py --images` writes every SBOM; uploaded as the `sbom` artifact | fails on an unexplained copyleft component in an image |
| `release.yml` (tags `v*`; manual runs are dry runs) | job `images`: one CycloneDX SBOM per published image (`deploy/railway/*.Dockerfile`, `ghcr.io/<owner>/qstudio-<name>:<version>`); job `sbom`: `scripts/sbom.py --check`, the laptop images (`deploy/*.Dockerfile`) with `--images --check`, the dependency SBOMs; job `release`: every SBOM, `NOTICE`, `LICENSE`, the image list with digests and `SHA256SUMS` attached to the GitHub Release | fails on a stale `NOTICE` or an unexplained copyleft component; nothing is published unless the whole CI passed on the tag |

## Known gaps

- Go binaries (Caddy in the web image, VictoriaLogs in the logs image) record their modules but no licences; the
  module list is in the SBOM and `NOTICE`, the licences are not scanned.
- BusyBox in the logs image is a copied static binary that trivy does not detect; `NOTICE` names it by hand
  (`COPYLEFT_USES["os:logs"]`).
- Debian packages whose copyright file trivy cannot parse (libgcc-s1, libstdc++6, libgomp1, libcrypt1 …) are listed
  as "licence not recorded"; the GCC runtime libraries are explained in `NOTICE` (GCC Runtime Library Exception).

## Not legal advice

The copyleft review records how each component is used today. Before a public or commercial release, a lawyer
should confirm the obligations (source offers for GPL/LGPL base-OS packages and BusyBox, MPL file-level notices);
that item is in `NOT_COVERED_REGISTER.md` ("third-party licence obligations").
