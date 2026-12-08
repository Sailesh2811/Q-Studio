# Known issues

Started in Phase 1.12 M1 (2026-10-29) on `main`. Every open bug, with severity, how to reproduce it and the
workaround. Severity: **blocker** (must be fixed before the release), **high**, **medium**, **low**.
Items fixed before `v0.9.0-beta.1` are in `STABILIZATION_REPORT.md`; items fixed in Phase 2.5 stay below, marked
fixed with their commit.

**Current as of 2026-11-09** (Phase 2.5, `release-hardening` after the M1 to M6 merges, `ae38184`). Release items
that are decisions or process rather than bugs are tracked in `BUG_TRIAGE.md`, not here: CI blocked by billing
since 2026-10-30 (BT-05), image-scan acceptances that expire on 2026-11-23 (BT-06), hosted sign-in never tested end
to end (BT-07), custom SMTP for sign-up emails (BT-15) and no security review of Qaulium Admin yet (BT-18).

Release-blocking items open: **none in the code**. One item needs the user before any public release: KI-SEC-1.

**Closed features (Phase 2.5, 2026-11-09).** Issues of features that are not in this release for production stay
listed but cannot be reached there: Storage and the S3 gateway (KI-S3-1..5), Functions (KI-FN-1), the Kubernetes
drivers (KI-K8S-1, KI-K8S-2) and the engine images of the closed services (part of KI-SEC-2) are refused at
start-up and answered with a typed 404 in production (`FEATURE_DISPOSITION.md`, `FEATURE_FLAGS.md`). They still
apply to a laptop install. Generic OIDC sign-in, alarm email, ClamAV scanning, the code sandbox, Amazon Braket,
instances (until `QSTUDIO_INSTANCES=on`) and the five experimental multiphysics templates are closed in
production the same way. Aiden ships labelled Beta; which of its capabilities to close is an owner question
(`AIDEN_CAPABILITIES.md`).

| ID | Severity | Area | Summary |
|---|---|---|---|
| KI-SEC-1 | high (blocker for a public repository) | repository | A Groq API key was committed in `backend/qroq.api`: no longer tracked (2026-11-06), still in the history |
| KI-SEC-2 | medium | images | Accepted image findings with an expiry (Caddy, VictoriaLogs, gosu in postgres), 88 high findings without a fixed package, 306 reported in engine images of features off in production |
| KI-K8S-1 | medium (feature closed in production) | Kubernetes drivers | A deleted volume still exists right after `delete` |
| KI-K8S-2 | high (feature closed in production) | Kubernetes drivers | A database helper pod started with `network=False` reached the internet |
| KI-OPS-1 | medium | API | API memory grows ~19 MB/h under the 2-hour soak |
| KI-PERF-1 | low | mascot | Little Fire (the current mascot) has no frame-time budget or test |
| KI-WEB-1 | low | browsers | The production suite was not run in WebKit (Safari) in Phase 2.5 M9: the host lacked WebKit's system libraries. A release-day manual check is in `BROWSER_SUPPORT.md`; a screen-reader smoke test is still to do (`ACCESSIBILITY.md`) |
| KI-BUILD-1 | low | images | Images are pinned by tag, not digest; `apk upgrade`/`apt-get install` are unversioned |
| KI-DB-1 | fixed (Phase 2.5 M1, `af6a662`) | product store | A product schema newer than the code is now refused at start-up and by `qstudio migrate` |
| KI-DB-2 | fixed (`1e462b0`: repaired on startup, backup first) | the user's `~/.qstudio/runs.db` | It is at product schema 19 with a `blender_jobs` table this repository never created |
| KI-DB-3 | fixed (Phase 2.5 M1, `af6a662`) | release step | `qstudio migrate` now backs up before it changes the schema, and production refuses to migrate without a backup |
| KI-SEC-4 | medium (to verify on Railway) | rate limits | Per-IP limits may see Railway's edge, not the client, as the IP. Caddy now trusts forwarded addresses from private ranges (`34bf2a2`); unverified on Railway |
| KI-TEST-4 | low (carried to M7) | tests | Tenant-isolation tests not yet re-run against the production-like profile |
| KI-FN-1 | low (feature closed in production) | Functions tests | Two unexplained single failures of Functions integration tests under heavy machine load |
| KI-PERF-2 | medium (to confirm) | API | API throughput measured ~2.3× below the Phase 1.11 figure on a busy laptop |
| KI-TEST-1 | low | tests | Stack doc tests can run once per stack per 24 h; deleted databases' containers stay (by design) |
| KI-TEST-2 | low | tests | 30 unit tests are not repeat-safe inside one process (`pytest --count 3`) |
| KI-TEST-3 | fixed (M5) | tests | Integration runs leaked per-project Docker networks (`qsn-*`, `qsf-*`); fixed, and a session that leaves one now fails |
| KI-RUN-1 | fixed (Phase 2.5 M1, `7dc58b3`) | workers (cloud) | A worker killed after its draining time left its run `running`; now its lease expires and the queue reaper requeues or fails the run |
| KI-BILL-1 | closed (superseded 2026-11-06) | Batteries | Charging is on: budgets, spend alerts and the low-battery warning trigger; no money is charged |
| KI-SEC-3 | low | secret-key rotation | Derived secrets held outside the database go stale once the previous master key is removed |
| KI-S3-1 | medium (feature closed in production) | Storage (S3 gateway) | Conditional write/delete headers are ignored (the write or delete goes ahead) |
| KI-S3-2 | low | Storage | DeleteBucket refuses a bucket with an unfinished multipart upload |
| KI-S3-3 | low | Storage | CreateBucket can answer 503 SlowDown under load; the SDK retry then gets 409 |
| KI-S3-4 | low | Storage | CompleteMultipartUpload with CRC32/CRC32C checksums answers 500 |
| KI-S3-5 | low | Storage | Smaller S3 deviations (bucket name length, versioning status, PartsCount, lifecycle IDs) |
| KI-HW-1 | low | real hardware | Re-runs, run groups, comparisons, data sweeps and scheduled jobs on a QPU are refused: only `POST /runs` and resume carry a person's approval (Phase 2.5 M3) |
| KI-HW-2 | low | real hardware | The admin app cannot set the platform hardware kill switch (the frozen admin contract has no function for it); Studio's `PUT /admin/hardware/kill-switch` and `QSTUDIO_HARDWARE_KILL` can. The tenant switch works through the contract (`set_entitlement_grant`, perk `qpu`) |
| KI-HW-3 | low | real hardware | A QPU worker thread is held while it polls IBM (bounded by `jobs.result_timeout_seconds`), so a long IBM queue still occupies one `worker-qpu` slot (AV-2) |
| KI-HW-4 | low | real hardware | The production key check at admission looks at the org's secrets only; a key stored only as a project secret is refused at admission even though the worker would use it |

## Fixed in Phase 2.5 M1 (run queue, branch `rh-queue`)

The run-queue items of `BUG_TRIAGE.md` are closed, each with a regression test that failed on `c284402`: BT-04 /
KI-RUN-1 (a worker killed mid-run left its run `running` for good, uncancellable, holding a concurrency slot),
BT-17 (several API processes without Redis cancelled or reaped each other's runs) and BT-16 (the scheduler relied on
running exactly one replica). See the KI-RUN-1 section below, `SERVICES.md` (worker lease and heartbeat, scheduler
leader lock) and the AV-3 and AV-4 rows of `RISK_REGISTER.md`.

## Fixed in Phase 2.5 M1 (data safety, branch `rh-data`)

Each with a regression test that failed before the fix (`BUG_TRIAGE.md` has the test names and commits):

- **KI-DB-3** (P1): `qstudio migrate`, Railway's api pre-deploy command, backs the database up before it changes
  the schema (SQLite: backup API copy next to the file; PostgreSQL: `pg_dump -Fc` to `QSTUDIO_MIGRATE_BACKUP_DIR` or
  the bucket under `backups/pre-migrate/`). Nothing pending or an empty database: no backup. In production a
  failed backup refuses the migration (exit 4) unless `QSTUDIO_MIGRATE_SKIP_BACKUP` gives a reason (logged).
  `tests/unit/test_migrate_safety.py`. Restoring from it: `ROLLBACK.md`.
- **KI-DB-1**: a product schema (or platform namespace) newer than the code is refused at start-up (API, scheduler,
  workers) and by `qstudio migrate` (exit 5), with a message naming the newer release or the backup. No override
  variable: rolling the code back past a migration means restoring the pre-migrate backup.
- **BT-10**: run admission and battery debits are atomic per org (`SqlStore.atomic`: `pg_advisory_xact_lock` on
  PostgreSQL, `BEGIN IMMEDIATE` on SQLite). Two simultaneous starts can no longer both take the last concurrency
  slot; two simultaneous gifts or boosts can no longer overdraw. `tests/unit/test_admission_races.py`. Not changed:
  a running run still drains after each stage, with no reservation (MON-3), so several runs admitted on the same
  level can still take it below zero.
- **BT-08**: the billing docs agree with `config/batteries.yaml` (KI-BILL-1 closed below; register A10 and X10,
  HARDENING, UPGRADE and CLOUD_CONFIG_CHECKLIST updated); `tests/unit/test_billing_docs.py` keeps them so.

## Fixed in Phase 2.5 M3 (real hardware, branch `rh-hardware`)

The hardware-path items of `BUG_TRIAGE.md` are closed, each with a regression test that failed on `2efe6a0`:
BT-01 (loops estimated at 0 and never stopped), BT-02 (QPU work of failed, cancelled or paused stages not charged),
BT-03 (IBM jobs never cancelled, no result timeout), BT-09 (a paused QPU loop could not be resumed) and BT-11 (only
the first QPU backend estimated). See `docs/guide/backends.md` "Real hardware: what the server enforces" and the
updated MON-1, MON-2, MON-5, MON-6, MON-8, MON-10 and AV-2 rows of `RISK_REGISTER.md`. What remains is KI-HW-1..4.

## Fixed after the `v0.9.0-beta.1` tag (for 0.9.0-beta.2)

GitHub CI on the tagged commit `b33d1d8` (CI run 41009994416, Release run 41009997593) failed in three jobs. Nothing
was published: the release workflow stops before the images when CI fails. The fixes are on `release/phase1` and
`main`. The `v0.9.0-beta.1` tag is unchanged. The fixed release will be tagged `v0.9.0-beta.2`.

- **New instances put to sleep seconds after going live (bug, platform job).** The instance scheduler
  (`Instances.tick`, every 30 s) read the workspace battery without first opening its billing period. A new
  workspace gets its first recharge only on its first metered call, so its empty ledger read as an empty battery.
  The scheduler then put the new instance to sleep (on a driver that cannot sleep, such as Railway, it *stopped*
  it, and a stopped instance needs a new deploy). `sleep` stops the replicas before it marks the instance asleep,
  so a request in that window was sent to a replica that was shutting down, and the gateway answered 502:
  `test_deploy.py` got `KeyError: 'instance'` on `/i/<id>/v1/version`. It passed on the laptop only because no
  request fell in that window. Fixed: `tick` calls `ensure_recharged` first, as the gateway's `check_call`
  already did (`tests/unit/test_instances.py::test_a_new_workspace_instance_is_not_put_to_sleep_as_battery_empty`).
  The integration assertion now prints the status, body and instance status when it fails.
- **Security scans could not save 7 images (CI).** `scripts/security_scan.py` kept every `docker save` archive until
  the end, and the runner's disk was already nearly full with the platform and engine images, so `qstudio-api:dev`,
  the compose postgres, rustfs, the otel collector and three engine images were reported `image-missing`. Fixed:
  each image is saved, scanned and its archive deleted before the next one is saved. The CI job also removes the
  runner's unused preinstalled SDKs first. No finding changed state: see KI-SEC-2.
- **External link check (docs job).** `scripts/check_links.py --external` fetched `https://fonts.googleapis.com` and
  `https://fonts.gstatic.com` from the CSP text in `HARDENING.md`, where they are already written as code. The
  origins answer 404. Fixed: URLs inside inline code spans are not links and are no longer fetched. Two other
  bare origins written as code are skipped for the same reason: `http://1.1.1.1` and Railway's GraphQL endpoint.

The first Release dry run with these fixes (`release/phase1`, run 41018308150) passed the docs and security jobs and
`test_deploy.py`, and found two more problems:

- **Platform job out of disk (CI).** By the deploy smoke test the runner had 2.8 GB free, and the doctor check
  (`Disk space`, fails under 3 GB) failed. The platform job now frees the runner's unused SDKs first, like the
  security job.
- **Loading skeleton of the workflow list (bug, accessibility).** `workflow-list.tsx` put `aria-label` on a `div` with
  no role. axe flags this (`aria-prohibited-attr`, serious) whenever it runs while the list is still loading, so the
  e2e-prod a11y test failed in one run and passed in another. The skeleton is now an `<output>` element (implicit role `status`), as other status regions in the app are. Seven other
  `div`/`span` elements carry `aria-label` without a role (`chat-input.tsx`, `functions-page.tsx`,
  `artifacts-view.tsx`, `code-cell.tsx`, `artifact-browser.tsx`, `plans-page.tsx`, `data-viewer.tsx`). **Fixed in
  Phase 2.5 M9 (BT-19)**, with three more found by a source scan; `aria-roles.test.ts` keeps it so.

The second dry run (run 41021535124) passed every job except the platform job's last step, the stack doc tests. That
step was added after the last green CI run and had never run to completion on GitHub. 4 of 80 samples failed:

- **Capacity on a 2-CPU runner (CI).** This private repository's runners have 2 CPUs, and `capacity.reserve` keeps 1
  for a laptop's own work. `promote-staging.md`, the point-in-time restore of `backup-restore.md` and the function of
  `results-postgres-bucket.md` (hence `relation "qml_runs" does not exist`) were refused with 503 `capacity`.
  Reproduced on the laptop with the reserve set so that 1 CPU is usable. The platform job now sets
  `capacity.reserve.cpus` to 0 in its checkout (CPU is a soft limit), before the images are built.
- **Samples that close a pipe early (docs).** The doc tests run each sample in `bash -euo pipefail`. `| head -20` after
  `python3 -m json.tool` (`capacity.md`, `concepts.md`) made `json.tool` exit with EPIPE (exit 32 in CI). `awk '… {print
  $1; exit}'` after a `qstudio` command (`backup-restore.md`, `quickstart.md`, `vqc-grover-api.md`, `guide/deploy.md`)
  does the same where `awk` is gawk, as on GitHub's runners: gawk stops reading at `exit`, Click turns the EPIPE into a
  silent exit 1, and the sample stopped with no message (`backup-restore.md:29`). It passed on the laptop, whose `awk`
  is mawk and reads to the end. The samples now use `sed -n 1,20p` and `awk '… && !n++ {print $1}'`, which read all
  their input. What a reader sees is unchanged.

The third dry run (run 41028157282) confirmed the runner's `awk` is `/usr/bin/gawk` and its CPU count is 2. 86 of 90
stack samples passed. `results-postgres-bucket.md:44` still failed (`relation "qml_runs" does not exist`): training the
VQC function takes about 10 minutes on the runner, which is the whole of the sample's 600 s wait for an `ok`
invocation. `quantum-function-upload.md` hit the same limit (635.6 s) but passed. Also, the polling loops'
`qstudio … | grep -q PATTERN && break` is the same early close: `grep -q` stops at the first match, and when more lines
follow, the CLI's silent EPIPE exit fails the condition under `pipefail`, so the loop polls until its budget runs out.
The loops now use `grep PATTERN >/dev/null`, and the two training waits are 20 minutes (block timeouts 2400 s and 1500 s).

**Still open (2026-10-30).** The fourth dry run (run 41035064860, `c8b63a1`) passed every job except one stack doc-test
sample: `results-postgres-bucket.md:44`, still `relation "qml_runs" does not exist`. Both training waits ran their full
20 minutes on CI without an `ok` invocation, so the function did not succeed at all on CI. It is not slow: the same
template trains in under a minute in the same job's *Functions quantum template* step. On the laptop, these two pages
alone with 2 usable CPUs passed 12/12, each invocation `ok` in 10 to 13 s. The cause is not known. The platform job's
failure step now prints the last function invocations (status, attempt, duration, error), the worker containers and
the runner's memory (`94fa5e4`). The next run failed before any job started: *"The job was not started because recent
account payments have failed or your spending limit needs to be increased"* (run 41073734452). GitHub Actions for
this repository must be unblocked in *Settings → Billing and plans* before CI can run again.

## KI-SEC-1: a Groq API key is committed in `backend/qroq.api`

- **Severity:** high; a blocker before the repository or an image built from it is made public.
- **What:** `backend/qroq.api` (70 bytes, added by `c74b312` on origin/main) holds `GROQ_API = "gsk_…"`. No code reads
  the file (`git grep qroq` finds nothing). The key is also in the git history.
- **Reproduce:** `git show c74b312:backend/qroq.api | sed 's/gsk_[A-Za-z0-9]*/gsk_<redacted>/'` (the file is no longer in the tree; the incident record is `docs/release/INCIDENT_EXPOSED_KEY.md`).
- **Workaround / fix (needs the user):** revoke the key in the Groq console, put a new one only in `.env` (never committed),
  then delete the file (and, if the repository will be public, rewrite history or start a fresh public repository).
  The user said earlier that the repository is private and this is acceptable; M1 did not delete it because it is the
  user's decision. The API never reads it.
- **2026-11-06:** the file is no longer tracked (`git rm --cached`; `.gitignore` now ignores it and every `*.api` file),
  so new commits no longer carry it. It is a different key from the one in `.env`. It remains in earlier commits:
  revoke it in the Groq console before anything is made public.

## KI-SEC-2: image scan findings accepted or without a fix

- **Severity:** medium.
- **What:** `scripts/security_scan.py` (CI *Security scans* job, now with `--engines --pull`) fails on high or critical
  findings that have a fix, unless `config/security-accepted.yaml` accepts them. Each entry needs a reason and an
  `expires` date. An expired or incomplete entry fails the scan, even after its finding is gone.
  - **Accepted until 2026-11-23:** Caddy 2.11.7's Go stdlib and go-jose (`qstudio-web`), VictoriaLogs 1.53.0's Go
    1.27.1 (`qstudio-logs`, 4 advisories), and gosu 1.19 / Go 1.24.6 in the compose `postgres:17.11-alpine`
    (26 advisories). No upstream release fixes any of these yet.
  - **Accepted until 2027-01-23:** brotli in Caddy, and three docs/build-only npm advisories.
  - **Reported, not failing:** 88 high findings in Debian/Alpine packages with no fixed version released (e.g.
    util-linux in `python:3.12.15-slim`). Also 306 high/critical rows in the engine images of Databases, Functions
    and Compute, which are off in the production profile: gosu and WAL-G Go modules in the PostgreSQL/MariaDB images,
    npm's bundled packages in `node:22.23.4-alpine3.24`, libbrotli in DocumentDB. These must be fixed or accepted
    before any of those features is switched on in production.
- **Reproduce:** build the three images as CI does, then
  `uv run python scripts/security_scan.py --engines --pull --report report.md`.
- **Re-checked on 2026-10-30 (after the beta.1 tag):** Caddy 2.11.7 (2026-10-03) and VictoriaLogs v1.53.0
  (2026-10-01) are still the latest releases. go-jose 4.1.6 (the fix for CVE-2026-116587 in v4) was released on
  2026-10-14, but no Caddy release ships it yet, and go-jose v3 has no fixed release. The util-linux, acl,
  ncurses and systemd findings in `qstudio-sandbox`/`qstudio-api` (`python:3.12.15-slim`, Debian 13) have no
  fixed Debian package. So no pin could move and no acceptance changed.
- **Workaround:** none needed for the beta. On 2026-11-24 the scan fails until the entries are renewed with a reason
  or upstream releases land: a Caddy or VictoriaLogs release, or a postgres image with a rebuilt gosu. Debian fixes
  arrive with a base-image rebuild (`docker build --pull`).

## KI-K8S-1: Kubernetes volume still exists right after delete

- **Severity:** medium, but the Kubernetes drivers are **not release-ready** (decision 9): refused unless
  `QSTUDIO_EXPERIMENTAL_KUBERNETES=on`, and the CI job is manual only (`workflow_dispatch`).
- **What:** `tests/integration/test_kubernetes_drivers.py::test_volume_snapshot_and_restore_through_a_helper_pod`,
  `assert not vols.exists("it-data")` fails with `assert not True`: the PersistentVolumeClaim is deleted asynchronously
  (finalizers), and `KubernetesVolumeDriver.delete` returns before it is gone.
- **Reproduce:** CI run 40832601976, job "Kubernetes drivers on kind": Actions → CI → Run workflow (manual), or locally
  with a kind cluster: `QSTUDIO_IT_KUBECONFIG=~/.kube/config uv run pytest -m integration tests/integration/test_kubernetes_drivers.py -k volume`.
- **Workaround:** none needed (flagged off). Fix when the driver is taken up: wait for the PVC to disappear (or report
  "deleting") in `platform/drivers/kubernetes/volumes.py`.

## KI-K8S-2: a helper pod with `network=False` reached the internet

- **Severity:** high for the Kubernetes driver (an isolation promise is not kept), flagged off for the release.
- **What:** `test_a_database_node_with_files_exec_streams_and_run_once` runs a helper pod with `network=False` that tries
  `wget http://1.1.1.1`; on the kind cluster it got the page (output contains Cloudflare's HTML) instead of `no-network`.
  The default-deny NetworkPolicy for helper pods is either not applied to that pod's labels or not enforced by the CNI as
  configured (the cluster uses kindnet, `.github/kind/cluster.yaml`). The failing assertion prints the `appendonlydir`
  listing first, which is why it shows up as "appendonlydir" in the CI log.
- **Reproduce:** as KI-K8S-1, `-k database_node_with_files`.
- **Workaround:** do not enable the Kubernetes drivers. The Docker drivers (laptop) are not affected
  (`tests/integration/test_databases_docker.py` asserts no network for helpers).

## KI-RUN-1: a worker killed mid-run leaves the run `running` (fixed in Phase 2.5 M1)

- **Was:** on SIGTERM a worker takes no new run and finishes the one in hand (`api/worker.py`). If that run outlasted
  the platform's draining time, SIGKILL ended it and its row stayed `running`: `BRPOP` had removed the job, the
  orphan reaper worked only with the local thread pool, cancel only set a flag no live worker read, and the row kept
  a concurrency slot.
- **Fixed (`7dc58b3`, `febc684`):** a worker takes a job with `LMOVE` onto its own processing list, under a lease
  (`QSTUDIO_QUEUE_LEASE_S`, default 120 s) that its heartbeat renews; it acknowledges the job when the run ends. Once
  a dead worker's lease expires, the queue reaper (scheduler every `QSTUDIO_QUEUE_REAP_INTERVAL`, default 15 s, and
  each worker at start) requeues the run (it never started, or it ran on a simulator, loop or sweep worker) or fails
  it with "Worker stopped" (a hardware run that started: never resubmitted; the hardware reaper settles its provider
  jobs). After `QSTUDIO_QUEUE_MAX_ATTEMPTS` deliveries (default 3) the job is dead-lettered (`qstudio:queue:dead`)
  and the run fails. Cancel ends a run that no live lease holds. Failing or cancelling frees the concurrency slot.
- **Regression tests:** `tests/unit/test_run_queue_reliability.py` (in-memory Redis stand-in); against a real Redis
  `tests/integration/test_platform.py::test_redis_reliable_queue_requeues_a_dead_workers_run` (needs Docker).
- **Still true:** a run is lost to the user for up to one lease plus one reaper interval (~135 s by default) before
  it is requeued; a requeued simulator run meters again the stages it recomputes (owner decision, BT-04). Keep the
  draining seconds above the longest run anyway, so a deploy does not restart runs.

## KI-OPS-1: API memory growth in the soak

- **Severity:** medium. From `docs/deploy/RELIABILITY.md` (Phase 1.11 M9): 236 → 282 MB over 126 minutes (~19 MB/h).
  Not re-run in M1. **Workaround:** the compose `restart` policy and worker recycling; a longer soak with allocation
  snapshots is the next step.

## KI-PERF-1: no frame budget for Little Fire

- **Severity:** low. The Aiden mascot's budgets (hero ≤ 1.5 ms, companion ≤ 0.5 ms per frame, `docs/BENCHMARKS.md`) were
  measured on the retired canvas fireball; `frontend/e2e/flamebot.spec.ts` checks flash safety but no frame cost. No
  budget was invented in M1 (phase rule); M1 made the sprite still under reduced motion (see the report).

## KI-BUILD-1: images pinned by tag, not by digest

- **Severity:** low. `deploy/*.Dockerfile` pin base images by exact tag (`python:3.12.15-slim`, `node:24.22.1-alpine`,
  `caddy:2.11.7-alpine`); only the kind node image and GitHub actions are pinned by digest/commit. The web image runs
  `apk upgrade … || true` and the API image `apt-get install libgomp1` without versions, so two builds on different days
  can differ in OS packages. Python (`uv.lock`, `--locked --no-dev`) and npm (`package-lock.json`, `npm ci`) are exact.
  **Workaround (M5, in place):** the release workflow (`.github/workflows/release.yml`) builds every release image
  once from `deploy/railway/*.Dockerfile`, pushes it to GHCR and records its digest (`images-<version>.txt` on the
  GitHub Release); `DEPLOY_TO_RAILWAY.md` deploys by digest. The Railway images (and Monitor's, M5) pin their bases by
  tag and digest. Still open: unversioned OS packages, and the laptop images pinned by tag only.

## KI-DB-1: no "newer than this code" refusal for the product schema (fixed, Phase 2.5 M1)

- **Was:** `store.py` `_migrate` skipped steps up to the stored version and never refused a database whose
  `user_version` (SQLite) / `qstudio_schema` (Postgres) was higher than the code's last step (then 18, now 22). The
  platform namespaces refused only when applying, not in production's check mode.
- **Fixed:** `SchemaAheadError` (`store.py`): opening a store (development, which migrates on open, and production,
  which only checks) and `qstudio migrate` (`--check` too; exit 5) refuse a core schema or a platform namespace ahead
  of the code, before any backup or change, with a message that names the two ways out: run the newer release, or
  restore the backup taken before it migrated. The worker exits 3 with the message. Decision taken without an
  override variable: there are no down-migrations, so running older code on a newer schema is never safe. On a laptop
  this also stops an older checkout on a `~/.qstudio/runs.db` that a newer branch migrated (point `QSTUDIO_DB` at
  another file, or run the newer branch). Tests:
  `tests/unit/test_migrate_safety.py::test_startup_refuses_a_schema_newer_than_the_code`,
  `::test_migrate_refuses_a_schema_newer_than_the_code`,
  `::test_a_platform_namespace_newer_than_the_code_is_refused_by_migrate`.

## KI-DB-2: the user's laptop database is at schema 19

- **Severity:** low; needs the user.
- **What:** a read-only copy of `~/.qstudio/runs.db` (16.7 MB, 94 tables) has `PRAGMA user_version = 19` and a
  `blender_jobs` table (0 rows) that no branch of this repository creates; some other code wrote step 19. The current
  API starts on it without error (the `platform_event_cursors … since` crash is gone after decision 3) and changes no
  row. Since KI-DB-1's fix, a file whose step number is ahead of the code is refused rather than opened.
- **Workaround:** before the next schema change, the user either drops `blender_jobs` and sets `user_version` back to 18
  (after a backup), or keeps it and the step numbering skips 19.

## KI-DB-3: `qstudio migrate` takes no backup before it migrates (fixed, Phase 2.5 M1)

- **Was:** PLAN_1_12 §6.12 said `qstudio migrate` would take a pre-migration backup and refuse to run if that
  failed; it took none, and on Railway it is the `api` pre-deploy command, so a release migrated without a fresh dump
  unless the operator took one.
- **Fixed:** under the migration lock, when anything is pending on a non-empty database, `migrate.backup_before`
  writes a backup first: SQLite, a consistent copy with the backup API, `<file>.pre-migrate-core<N>-<UTC>.sqlite`
  next to the file (or in `QSTUDIO_MIGRATE_BACKUP_DIR`); PostgreSQL, `pg_dump --format=custom` to
  `QSTUDIO_MIGRATE_BACKUP_DIR`, or to the bucket under `backups/pre-migrate/` (a dump on the pre-deploy container's
  disk would be thrown away with it, so production refuses that case). The path or object key is logged and
  printed. If the backup fails, production refuses to migrate (exit 4, nothing changed) unless the operator sets
  `QSTUDIO_MIGRATE_SKIP_BACKUP` to a reason, which is logged; elsewhere it warns and migrates. The Railway Python
  images now install `postgresql-client-18` from the PostgreSQL Debian repository for `pg_dump` (the client must be at
  least the server's major; Railway's Postgres is 18, Debian trixie's client 17: found 2026-11-11, migrate refused).
  Tests: `tests/unit/test_migrate_safety.py` (SQLite backup restorable and at the old version; nothing pending, no
  backup; production with a failing or missing `pg_dump`, mocked: refused). Restoring: `ROLLBACK.md` §2.
- **Still manual:** scheduled backups (DAT-2, Phase 2.5 M6); verifying a built image's `pg_dump --version` against
  the Railway server.

## KI-SEC-4: per-IP rate limits behind Railway's edge

- **Severity:** medium until verified. The API takes the client IP from `X-Forwarded-For` only when the request
  came from a trusted proxy (`QSTUDIO_TRUSTED_PROXIES`, default private ranges: our Caddy). On Railway, Caddy's own
  peer is Railway's edge, whose `X-Forwarded-For` Caddy does not trust by default, so Caddy may forward the edge's
  address and every client then shares one per-IP counter.
- **Reproduce:** on Railway, send requests from two networks and compare the `ip` dimension (or hit
  `QSTUDIO_RATE_LIMIT_AUTH` from one and observe 429 on the other).
- **Workaround:** keep per-IP limits generous (the defaults are); per-credential limits are unaffected. HARDENING.md §5.
- **Phase 2.5 (`34bf2a2`, risk AV-1):** `deploy/railway/Caddyfile` now sets `trusted_proxies` to
  `QSTUDIO_EDGE_TRUSTED_PROXIES` (default `private_ranges`) and reads `X-Forwarded-For`. Not yet verified: the
  staging `verify-deploy` run must show two networks as two addresses. If Railway's edge is not in a private range,
  set `QSTUDIO_EDGE_TRUSTED_PROXIES` to its range.

## KI-TEST-4: tenant isolation not yet re-run on the production-like profile

- **Severity:** low. The isolation tests run in-process (SQLite) in the backend job. M4 did not run them against
  the production-like stack (PostgreSQL, Redis, bucket, OIDC): the cloud smoke test signs in one user.
- **Workaround:** none needed for the code (same code paths); carried to M7's final verification.

## KI-FN-1: a Functions integration test failed once under load

- **Severity:** low.
- **What:** in one random-order run of the whole suite (seed 1012, while Docker image builds and another test suite ran on
  the same laptop), `tests/integration/test_functions_docker.py::test_python_sync_and_async_cold_then_warm_with_logs_and_billing`
  got an invocation answer without `echo` (a handler error or timeout is a 200 with `X-QStudio-Function-Error`); in
  another (integration seed 32, while the production Playwright suite ×3 and a deploy ran),
  `test_secrets_are_injected_at_start_never_in_the_image` failed once (output not kept). Both passed in their file's
  order, in the failing runs' order of the file, and in 3 further random runs of the three Docker-driver files (75/75).
  The first assertion now prints the error header and body, so a recurrence says which.
- **Workaround:** none needed; re-run. If it recurs with `Timeout`, the cold start counts against the 10 s handler timeout
  on a loaded machine.

## KI-PERF-2: API throughput below the Phase 1.11 measurement

- **Severity:** medium until confirmed. `scripts/reliability.py load --target api` on the M1 stack: 1 client 139.9 req/s
  (p50 5.4 ms), 16 clients 145.7 req/s (p95 332 ms); Phase 1.11 M9 recorded 322.6 and 351.2 req/s (p50 2.8 ms, p95
  94.5 ms) on the same laptop. M1 measured while the user's browser and dev server used ~1.3 cores and containerd was
  busy with leftover function containers, so the gap is not attributed yet. No budget exists for it.
- **Reproduce:** on an idle machine, `docker compose up -d --wait`, then
  `uv run python scripts/reliability.py load --web http://127.0.0.1:8080 --email perf@example.com --target api --concurrency 16 --seconds 30`.
- **Workaround:** none needed for the beta; re-measure on an idle machine before setting a budget (M5 or later).

## KI-TEST-1: stack doc tests run once per stack per 24 h

- **Severity:** low (test hygiene, behaviour is by design). Deleted resources keep their name and data for
  `retention.deleted_grace_hours` (24 h, `config/platform.yaml`), so a second `scripts/doc_tests.py --mode stack` on the
  same stack fails with 409 "… is being deleted … its name is taken until …" (M1: 7 of 90 samples on a re-run). The
  stopped containers of deleted databases (`qs-backup-demo-…`, `qs-promote-demo-…`, `qs-fi…-crashdb-…`) stay until then.
  CI starts a fresh stack each time, so it is unaffected.
- **Workaround:** a fresh stack (`docker compose down -v`) or another `QSTUDIO_DOCTEST_EMAIL`/project names.

## KI-TEST-2: some unit tests are not repeat-safe inside one process

- **Severity:** low. With `pytest -m "not slow and not integration" --count 3 -p randomly` (seed 777) 61 of 4,308 runs
  failed, in 30 tests, almost all in the 1st or 2nd repetition: the tests share the session's SQLite database and object
  store (`tests/conftest.py`), so a repetition meets what the earlier one left: capacity held by earlier services
  (`test_databases_api`: "0 GB available … 280 held by running resources"), stage/result cache hits
  (`test_artifacts`, `test_notebook`), immutable library versions (`test_accounts`), recorded telemetry
  (`test_telemetry`), sticky cookies (`test_compute_api`). Every one of them passes in three independent full runs in
  random order (seeds 1012 after its fix, 2024, 777) and each file passes alone, so none fails "sometimes" in a normal run.
- **Workaround:** run repeats as separate processes. Fix (later): per-test unique names or a per-test database for these files.

## KI-TEST-3: integration runs leaked Docker networks (fixed in M5)

- **Status:** fixed in Phase 1.12 M5 (commit `be76571`). Severity was low. Kept here until the release so the row in
  the table stays traceable.
- **Cause:** the Docker integration fixtures (`test_compute_docker.py`, `test_databases_docker.py`,
  `test_functions_docker.py`) swap real drivers into the API's shared platform and then called
  `reconciler.run_once`, which also reconciled resources that unit tests earlier in the same session had left in
  the shared test database (other orgs: projects `sec…`, `p…`). Those got real `qsn-*`/`qsf-*` networks that no
  test removed, until Docker's address pools ran out. `netgc` was not at fault: the leftover resources still hold
  their networks.
- **Fix:** the fixtures reconcile only their own org (`tests/unit/platformkit.py::reconcile_org`). `tests/conftest.py`
  records every network the Docker drivers create in a test session; any still present at the end fails the run,
  and the empty ones are removed (`tests/unit/test_network_guard.py`).
- **Verified:** the pre-fix fixture after `test_m9_security.py` leaked 3 networks (caught by the new check); with the
  fix, unit tests plus the Compute, Databases and Functions Docker files left 0. The 25 networks earlier runs had
  left were removed (28 qstudio-managed networks before, 0 after).
- **If a run is killed midway:** `docker network ls --filter label=qstudio.platform.managed=true`, then
  `docker network rm` the ones with no containers.

## KI-BILL-1: in the beta, spending limits never trigger (closed: superseded 2026-11-06)

- **Was:** with `billing.charge: false` every usage row was written with delta 0 and `meta.would_charge`, so budgets,
  the 50/80/100 % spend alerts and the low-battery warning never fired.
- **Now:** the owner turned charging on on 2026-11-06 and confirmed it for launch on 2026-11-09 (PLAN_2_5 Q9):
  `config/batteries.yaml` `billing.charge: true`. Usage takes batteries at the beta prices, so budgets block runs,
  spend alerts and the low-battery warning fire, and an empty battery refuses a run
  (`tests/unit/test_batteries.py::test_budgets_block_and_alerts_fire`, `::test_empty_battery_blocks_but_cache_hits_pass`).
  **No money is charged**: there is no payment provider, the UI shows batteries only, and production refuses
  `billing.beta: false`. IBM Runtime is priced (`qpu.vendors.ibm_runtime`, $1.60 per QPU second, read 2026-11-02).
  `QSTUDIO_BATTERIES_CHARGE=off` still returns to metering only. `tests/unit/test_billing_docs.py` keeps the release
  docs in line with the configuration.

## KI-SEC-3: derived secrets outside the database after a master-key rotation

- **Severity:** low.
- **What:** after a `QSTUDIO_SECRET_KEY` rotation (`qstudio keys rotate`), derived secrets held outside the database
  go stale once `QSTUDIO_SECRET_KEY_PREVIOUS` is removed: running instances' tokens and webhook secrets, function
  image signatures (labels cannot be re-signed), external alarm and bucket webhook receivers, and warm function
  workers' tokens.
- **Workaround:** redeploy instances and functions and update receivers while the old key is still in
  `QSTUDIO_SECRET_KEY_PREVIOUS` (`docs/deploy/operators/secret-key-rotation.md`).

## KI-S3-1 … KI-S3-5: S3 gateway deviations found by ceph s3-tests (M2)

Storage is off in the production profile for the beta; these apply to the laptop profile. Full results, the
suite commit and the unsupported operations: `docs/deploy/S3_COMPATIBILITY.md` (35.0 % of 894 tests that ran).

- **KI-S3-1 (medium): conditional headers are ignored.** `If-Match` on PutObject and `x-amz-if-match-*` (ETag,
  last-modified time, size) on DeleteObject and DeleteObjects are neither honoured nor refused: the write or delete
  goes ahead (20 s3-tests). Workaround: clients must not rely on conditional writes or deletes against Storage.
  Supporting them, or refusing them with 501, needs a decision (NOT_COVERED_REGISTER).
- **KI-S3-2 (low):** DeleteBucket refuses a bucket with an unfinished multipart upload (`BucketNotEmpty`, by design in
  `storage/controller.py`); Amazon S3 and Ceph RGW delete it. Workaround: abort the uploads first.
- **KI-S3-3 (low):** CreateBucket can answer `503 SlowDown` under load while the bucket is still being created; the
  SDK's automatic retry then gets `409 BucketAlreadyOwnedByYou`. Seen once.
- **KI-S3-4 (low):** CompleteMultipartUpload with CRC32 or CRC32C checksums answers `500 InternalError` on every retry;
  nothing in the API log, so the engine is the likely source. Not traced further.
- **KI-S3-5 (low):** bucket names follow the platform's 1–40 character rule, not S3's 3–63; GetBucketVersioning on a
  never-versioned bucket returns `Suspended` instead of no status; `PartsCount` is missing on `GetObject?partNumber`;
  duplicate or over-long lifecycle rule IDs are accepted; with SSE on, an ETag is not the MD5 (engine behaviour).

