# Qaulium Studio release candidate (release notes, draft)

**Draft for the owner.** This is the release candidate of Phase 2.5. Its **name is to be approved by the owner**:
no version number or tag has been chosen, and nothing here creates one. The repository's version is still
`0.9.0b1` (`pyproject.toml`) until the owner decides. Written 2026-11-09 in Phase 2.5 M8, on branch `rh-docs2`
(from `release-hardening` at `ae38184`).

The source of truth for every status below is [FEATURE_DISPOSITION.md](./FEATURE_DISPOSITION.md). The full list of
changes is the Phase 2.5 entry of `CHANGELOG.md`.

## Status words

| Status | Meaning |
|---|---|
| **Shipped** | On in production, tested, documented |
| **Beta** | On in production and labelled Beta in the app: check what it proposes |
| **Not in this release** | Off in production: not in the navigation or the CLI help, and its API answers 404 `not_in_this_release` (or `not_enabled` for the platform services). The code stays, and a laptop install still has it |
| **Experimental** | Shown only off production, with a reason on its card |
| **Does not exist** | Never built: no code |

## What is in it

| Area | Status |
|---|---|
| Canvas, Code view, circuit composer, composites, dynamic circuits, Data Loader | Shipped |
| Projects, templates (quantum and QML), the Python library and `.qgraph.yaml` files, the `qstudio` CLI (`validate`, `build`, `run`, `verify`, `sync`, `login`, `monitor`, `doctor`, `migrate`) | Shipped |
| Runs on MENOS (default), Qiskit Aer and PennyLane; run history, compare, debug, sweeps, verify | Shipped |
| The automated run pipeline (middleware stages S0 to S9) | Shipped. S0 and S1 warn, S7 executes. **S2, S3 and S5 are observe-only: in the 50-run sample they never acted on a template** (`docs/middleware/PROMOTION.md`). S4, S6, S8 and S9 observe |
| Datasets, the Dataset Marketplace, artifacts | Shipped. Uploads are not malware-scanned in production (ClamAV is closed) |
| Multiphysics: the heated-cavity 3D template (`mp-heated-cavity-3d`) | Shipped (the one verified template) |
| Real hardware: IBM Quantum with the organization's own key | Shipped **off by default** in production. An operator turns it on (`QSTUDIO_HARDWARE_ENABLED`). Costs are shown and taken in batteries; every run needs a person's approval of its estimate; caps and kill switches apply |
| Batteries, plans and perks | Shipped. Batteries are spent at beta prices. **No money is charged**: there is no payment provider. Staff assign plans in Qaulium Admin |
| Aiden, the assistant | **Beta**. Every run Aiden offers waits for the person's **Run it** press, recorded on the server |
| Sign-in: email, Google, consent to the Terms and the Privacy Policy (hosted Supabase) | Shipped. The hosted end-to-end test has not been run yet (BUG_TRIAGE BT-07) |
| Monitor (metrics, logs, traces, alarms with webhooks, uptime checks) | Shipped. Not yet run on Railway (register X15) |
| Backups, restore, the restore drill, ledger reconciliation | Shipped (operators) |

## What is not in this release

**Closed in production** (the code stays; a laptop install keeps them):

- deployed workflow instances, and the artifact "deploy as predictor" route (`QSTUDIO_INSTANCES`, until
  `verify-deploy` passes on staging with the Railway driver);
- the platform services Storage (with the S3 gateway), Compute, Databases and Functions, and their templates;
- the code-import sandbox; the Kubernetes drivers; the native Build Factory;
- Amazon Braket (a stub that never ran a job);
- alarm email (SMTP); ClamAV upload scanning; generic OIDC sign-in;
- the in-Studio `/admin/orgs` pages (staff use Qaulium Admin);
- five of the six multiphysics templates (experimental);
- the second home layout and the Aiden customizer.

**Do not exist** (never built; no page in the docs describes them as available):

- quantum error correction (QEC);
- Node Forge;
- an MCP server;
- payments;
- GPU workers.

## Upgrading

- Read [UPGRADE.md](./UPGRADE.md) before you deploy, and keep [ROLLBACK.md](./ROLLBACK.md) at hand.
- `qstudio migrate` now backs up the database before it changes the schema, and refuses a schema newer than the code.
  Rolling back past a migration means restoring that backup ([BACKUP_RESTORE.md](./BACKUP_RESTORE.md)).
- **Breaking for operators of Qaulium Admin:** admin contract **2.0.0** renames the database role to
  `qaulium_admin_contract`. Upgrade Studio and the admin app together, and change the user in the admin app's
  `ADMIN_CONTRACT_DATABASE_URL` ([COMPATIBILITY.md](./COMPATIBILITY.md)).
- Production now refuses to start with settings for a closed feature turned on. The start-up message lists each
  problem and its fix ([ENVIRONMENT.md](./ENVIRONMENT.md), [FEATURE_FLAGS.md](./FEATURE_FLAGS.md)).
- Deploying from an empty Railway project: [DEPLOY_TO_RAILWAY.md](./DEPLOY_TO_RAILWAY.md).

## Known issues

The full list, with workarounds, is [KNOWN_ISSUES.md](./KNOWN_ISSUES.md). The ones to read first:

- **KI-SEC-1:** a Groq API key is still in the git history. It blocks making the repository public until the key is
  rotated and the history decision is taken.
- **KI-SEC-4:** per-address rate limits behind Railway's edge. Caddy now passes the visitor's address (`34bf2a2`),
  but this is not yet verified on Railway.
- **KI-HW-1..4:** limits of the real-hardware path (for example, re-runs and scheduled jobs on a QPU are refused).
- **KI-OPS-1:** API memory grows about 19 MB per hour in the 2-hour soak.

## Caveats, said plainly

- **CI has not run since 2026-10-30.** GitHub Actions is blocked by billing (BUG_TRIAGE BT-05). Every check for this
  candidate ran locally (`scripts/release_check.sh`). Gates that need Docker or PostgreSQL were skipped where those
  were not available, and the release checklist records which.
- **Nothing has been deployed to Railway yet.** The Railway definition says so itself. What no one has verified there
  is listed in `DEPLOY_TO_RAILWAY.md` and register X15.
- **Real hardware:** the IBM adapter is tested on fake devices and recorded jobs. The owner ran 2 real jobs on IBM's
  Open plan (2026-11-06, single circuits). The hardware controls of Phase 2.5 have not run against a real device; the
  owner's one-job check is [LIVE_SMOKE_IBM.md](./LIVE_SMOKE_IBM.md).
- **Aiden:** its live benchmark measured 14 of its 19 tasks (13 passed, 1 failed); 5 were not measured because the
  key was refused ([AIDEN_CAPABILITIES.md](./AIDEN_CAPABILITIES.md)). Free-tier rate limits apply.
- **Hosted sign-in** has not been tested end to end (BT-07), and sign-up emails need custom SMTP in the Supabase
  project (BT-15).
- **Estimates are estimates.** A hardware run's QPU seconds before the run come from IBM's published quick formula
  and are labelled as an estimate; beta prices are placeholders, not calibrated to real costs.
- **The public URL stays locked** until a person signs the security sign-off
  ([SECURITY_SIGNOFF_PACKAGE.md](./SECURITY_SIGNOFF_PACKAGE.md)). Qaulium Admin has had no security review (BT-18).
