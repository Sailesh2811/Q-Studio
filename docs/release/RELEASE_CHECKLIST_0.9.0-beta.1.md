# Release checklist: 0.9.0-beta.1

Final verification (Phase 1.12 M7) on `main` at `14ec406`, 2026-10-30, on the
development laptop (Ubuntu 26.04.1, x86_64, 16 threads, 14 GiB RAM, Docker
29.9.2). "This pass" means the command was run on that commit for this
checklist; anything else names the commit and milestone it comes from.

| # | Criterion (prompt §8) | Evidence | Result |
|---|---|---|---|
| 1 | Full test suite and earlier acceptance tests pass; flaky tests fixed; stabilization report written | This pass: `pytest -m "not slow"` in random order, **1915 passed, 99 skipped, 0 failed**; `pytest -m slow` **74 passed**; vitest **279 passed**; Phase 1.5 deploy tests + M0 smoke on a fresh compose stack **3 passed** (first deploy live 35.7 s, whole path 107.4 s). Flake hunt, failure injection (10/10), Playwright default/prod with axe and the live UI deploy ran in M1 (`a67cc4e`), see [STABILIZATION_REPORT.md](./STABILIZATION_REPORT.md) | PASS |
| 2 | Clean-clone test; migrations from empty and from a previous-version snapshot | `scripts/clean_clone_test.sh` passed in M1 (`c02757b`, 628 s); `tests/unit/test_migrations_upgrade.py` (c74b312 fixture, SQLite) passed in this pass's unit run; Postgres upgrade and rollback in M1 (`6662a53`) | PASS |
| 3 | Truth audit and production gate pass; no fake or dev-only content in a production build | This pass: `npx vite build` then `scripts/production_gate.py`: db ok, strings ok, dist ok; `check_mocks --check`: no mock markers; [TRUTH_AUDIT.md](../TRUTH_AUDIT.md) section H (M1) | PASS |
| 4 | Frozen-contract snapshots; CI blocks unreviewed breaking changes | This pass: `scripts/contracts.py check` ok (12 contracts); `tests/unit/test_contracts.py` proves a deliberate break fails and passes only with an `accepted-breaks.yaml` entry; CI step in `ci.yml` (M4 `0e8849c`). The Postgres schema contract ran against a throwaway Postgres in M4/M5 | PASS |
| 5 | Feature flag table with real status; non-ready components off by default; no working code deleted | [FEATURE_FLAGS.md](./FEATURE_FLAGS.md); `tests/unit/test_feature_flags.py` (this pass); production profile `config/platform.production.yaml` turns storage, functions, databases and compute off; Kubernetes refused in production | PASS |
| 6 | The nine decisions implemented as defaults and documented | [PLAN_1_12.md](./PLAN_1_12.md) §7 and §12.3; tests `test_billing_beta.py`, `test_feature_flags.py`, `test_secret_key_rotation.py`, `test_security_scan_gate.py` and the decision tests named in FEATURE_FLAGS (this pass: 193 passed across the release test files); ceph s3-tests result in [S3_COMPATIBILITY.md](../deploy/S3_COMPATIBILITY.md) (`d0f1934`) | PASS |
| 7 | Production refuses missing or development settings with one clear message; `qstudio doctor --cloud` works | This pass: `QSTUDIO_ENV=production QSTUDIO_AUTH=dev python -m qstudio_api.start` exits 2 with one message listing 16 problems, each with its fix; `doctor --cloud` passed inside the API container in the cloud smoke test (database, schema, migration lock, queue, bucket, secret key, OIDC, instances driver, Monitor stores: pass; SMTP: warn; error tracking: skip) | PASS |
| 8 | `production-like` profile and cloud-mode smoke test pass; `deploy/railway/` exists; DEPLOY_TO_RAILWAY.md complete | This pass: `tests/integration/test_cloud_smoke.py` **1 passed** (42 s; no Docker socket, read-only root, Monitor ready with 30/7-day retention, deploy refused honestly with driver `none`); prodlike doc tests 7/7 in M5 (`f52bf10`); [DEPLOY_TO_RAILWAY.md](./DEPLOY_TO_RAILWAY.md) | PASS |
| 9 | `railway` driver passes contract tests; live test if a token is given; honest capability matrix; no token stored | This pass: `test_railway_driver.py`, `test_railway_ops.py` pass; `test_railway_live.py` skips (no `RAILWAY_TEST_TOKEN`); matrix in [RAILWAY_DRIVER.md](./RAILWAY_DRIVER.md) checked against `capabilities()` by a test; history since `4ed4814` scanned: no tokens or keys (only test fixtures such as a fake `0b5c3a71-aaaa-…` token used to test redaction) | PASS (live test not run: no token) |
| 10 | SBOM, licence report and image scan produced; scan gate works | This pass: `scripts/sbom.py --check` (NOTICE current, 307 packages); `tests/unit/test_security_scan_gate.py` proves fixable high/critical findings fail and expired acceptances fail; release images built and scanned in M4/M5; LICENSE (proprietary) and NOTICE agree (`615be42`) | PASS |
| 11 | NOT_COVERED_REGISTER and CLOUD_CONFIG_CHECKLIST exist, verified against the repo, cover Appendix A | This pass: `scripts/check_register.py`: 93 rows (2 Done, 33 Partial, 33 Not built, 8 Flagged off, 12 Needs decision, 5 Needs legal review), every cited file and test exists, every Appendix A item present | PASS |
| 12 | `v0.9.0-beta.1` tagged on `release/phase1`; `phase2` exists | Created locally after this checklist (see below) | PASS (local) |

Also in this pass: every repository check exits 0 (`export_schemas`,
`gen_docs`, `template_metadata`, `release_version`, `gen_env_docs`,
`doc_tests` offline); frontend type-check, biome and build; docs site 142
pages with links and anchors OK; no Docker network left after the stack runs.

## Not verifiable on this machine

- The GitHub CI run of this exact commit, including `release.yml`, which has
  never run (it starts on the first `v*` tag push or a manual dry run).
- Anything that needs Railway: the live driver test, `railway.ts` applied by
  the Railway CLI, Railway's `X-Forwarded-For`, the absence of a Docker socket
  on Railway, bucket reference resolution, IPv6-only private networks.
- GHCR packages are private after the first push; each must be made public
  once by hand.

## Open before a public launch (not blocking the beta tag)

See [KNOWN_ISSUES.md](./KNOWN_ISSUES.md) and
[NOT_COVERED_REGISTER.md](./NOT_COVERED_REGISTER.md). The most important:
the Groq key committed in `backend/qroq.api` (KI-SEC-1) must be revoked and
removed, with history rewritten, before the repository or any image is
public; scan acceptances expire 2026-11-23; OIDC browser sign-in is a pasted
token; real prices are not set (charging is off in the beta).

## After the tag: CI on GitHub, and 0.9.0-beta.2

The first GitHub runs of the tagged commit `b33d1d8` failed: CI run 41009994416 and Release run 41009997593
(*Docs site builds*, *Platform* and *Security scans*). Nothing was published. Criteria 1 and 10 held on the
laptop but not on GitHub:

- the platform job's `test_deploy.py` failed on a real bug: the instance scheduler put new instances to sleep
  seconds after they went live;
- the security scan could not save 7 images because the runner's disk was full;
- the external link check fetched two CSP origins written as code.
- the first Release dry run with these fixes then found that the platform job runs out of disk by the deploy
  smoke test, and that the workflow list's loading skeleton fails axe when it is still on screen.

Causes and fixes are in [KNOWN_ISSUES.md](./KNOWN_ISSUES.md#fixed-after-the-v0-9-0-beta-1-tag-for-0-9-0-beta-2).
The fixes are on `release/phase1` and cherry-picked to `main`. The `v0.9.0-beta.1` tag is unchanged.

Before tagging `v0.9.0-beta.2`, set the version to `0.9.0-beta.2` everywhere (`scripts/release_version.py --check`)
and add `docs/release/RELEASE_NOTES_0.9.0-beta.2.md`. The release workflow's first job checks both. Then run a
Release dry run (Actions → Release → Run workflow on `release/phase1`) and tag only after it is green.

Status on 2026-10-30: not green yet. The last complete dry run (41035064860) failed only on
`results-postgres-bucket.md:44` in the stack doc tests (KNOWN_ISSUES, "Still open"). GitHub Actions then stopped
starting jobs because of the account's billing (run 41073734452). The fixes are not yet on `main`.

## Local gates for the next release (Phase 2.5)

Hosted CI is not relied on (PLAN_2_5 Q11). Before tagging, on the release commit:

1. `make release-check` (`scripts/release_check.sh`): every CI gate locally, niced with two threads and a
   throwaway database per gate. Docker-only gates report SKIPPED without Docker, never PASS.
2. Flaky tests: `scripts/release_check.sh --flaky` adds an optional gate that runs the unit suite
   (`-m "not slow"`) three times with `scripts/flaky_check.py`, each run in a fresh process with fresh temp
   databases, and fails if any test's outcome changes between runs. It is not part of the default run (three
   suite runs take long); run it once per release candidate, or on one file at a time:
   `uv run python scripts/flaky_check.py -n 5 tests/unit/test_batteries.py`. Exit 1 lists the flaky tests;
   tests that fail every run are listed apart (broken, not flaky).
3. Migrations: `tests/unit/test_migration_paths.py` (empty and `v0.9.0-beta.1` databases to head) is in the unit
   run; its PostgreSQL variants need `QSTUDIO_IT_PG_URL` (a throwaway database) and are skipped otherwise.
4. Deploy: `qstudio migrate` (the api pre-deploy command) takes a pre-migrate backup and refuses to migrate in
   production without one ([UPGRADE.md](./UPGRADE.md), [ROLLBACK.md](./ROLLBACK.md)). Confirm the bucket (or
   `QSTUDIO_MIGRATE_BACKUP_DIR`) is configured and the deploy log names the backup.
