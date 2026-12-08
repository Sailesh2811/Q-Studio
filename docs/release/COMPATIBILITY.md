# Compatibility and deprecation policy

Applies from **`v0.9.0-beta.1`** (the Phase 1 seal) onward. Written in Phase 1.12 M4.

Qaulium Studio follows [semantic versioning](https://semver.org/) for the contracts listed below. Everything
not listed is internal and may change in any release.

## 1. What is frozen

Each contract has a snapshot in `contracts/` and is checked in CI (backend job, step *Frozen contracts*) by
`scripts/contracts.py`. A difference between the code and a snapshot is **classified**:

| Contract (`scripts/contracts.py list`) | Snapshot | Breaking (needs an accepted-breaks entry) | Additive (only `update`) |
|---|---|---|---|
| `openapi-control`: the main API, control plane included (`/v1/…`, `/runs`, `/graphs`, `/v1/platform/…`) | `contracts/openapi-control.json` | path or operation removed; parameter removed or made required; new required parameter; request body made required; request field removed or renamed; new required request field; request type, enum, bounds or pattern narrowed; response field removed or no longer always present; response type widened; response status code or media type removed; authentication added to an open operation | new path or operation; new optional parameter or request field; new response field; new enum value in a response; new status code |
| `routes-extra`: routes outside OpenAPI (WebSockets `/runs/{run_id}/log`, `/workflows/{wf_id}/watch`, `/v1/platform/compute/services/{res_id}/exec`; the instances' internal callbacks) | `contracts/routes-extra.json` | route removed | route added |
| `openapi-instance`: a deployed instance's runtime API (`/v1/run`, `/v1/jobs…`, `/v1/schema`, `/v1/health`, `/v1/version`) | `contracts/openapi-instance.json` | as `openapi-control`, on the envelope (`RunBody`, `JobResult`); the workflow's own inputs and outputs follow its graph | as `openapi-control` |
| `schemas`: released JSON Schemas (`schemas/qstudio-ir-v0.*.json`, `graph-v0.*.json`, `node-manifest-v0.*.json`, `qgraph-workflow-v1.json`) | `contracts/schema-hashes.json` (sha256 per file) | any edit or removal of a released schema file: a change is a **new version file** | a new schema file |
| `port-compat`: which output port kind may feed which input kind | `contracts/port-compat.json` | a port kind removed; an allowed connection refused or its edge kind changed | a new port kind; a connection newly allowed |
| `node-manifests`: every node type | `contracts/node-manifests.json` | node type removed; port removed or its kind, arity or slot changed; `kind`, `node_type`, `engine`, `unitary` changed; a parameter removed, narrowed or made required | new node type, port or optional parameter; wider bounds |
| `deploy-file`: `qstudio.deploy.yaml` (`version: 1`) | `contracts/deploy-file.schema.json` (`DeployFile` and each resource kind's spec, from the pydantic models) | field removed (files are `extra="forbid"`, so a file using it stops loading); new required field; type, enum or bounds narrowed; resource kind removed | new optional field; new resource kind |
| `cli`: every `qstudio` command and parameter | `contracts/cli.json` (`docs/reference/cli.md` is the human view) | command removed or renamed; parameter removed; option spelling removed; parameter made required; new required parameter; type, default, choices, flag/multiple/nargs changed | new command; new optional parameter; new option spelling |
| `db-sqlite`, `db-postgres`: the schema after every migration | `contracts/db-schema.sqlite.json`, `contracts/db-schema.postgres.json` | table or column dropped; column type changed; column made NOT NULL; NOT NULL column without a default added; unique index added, dropped or changed | table, nullable column or plain index added |
| `migrations`: every migration step (product store and each platform namespace) | `contracts/migrations.json` (sha256 per step) | a released step edited, reordered or removed (steps are **append-only**) | a step appended |
| `config-keys`: key paths of `config/*.yaml` (values such as beta prices may change) | `contracts/config-keys.json` | key removed or renamed | key added |

Also pinned, by tests rather than a snapshot:

- **Workflow IR.** The current version is `qstudio-ir/v0.4`. Every earlier version present in the repository
  (`v0.2`, `v0.3`: `tests/fixtures/ir/`) upgrades to the current one, validates and runs
  (`tests/unit/test_file_formats.py`). A stored run keeps its IR; the runner upgrades it on load.
- **IR v0.1 is not read** (decision, `PLAN_1_12.md` §6.3c). The IR is a build output, not a source: a graph of
  any version (`qstudio-graph/v0.1` to `v0.3`) still upgrades and rebuilds to the current IR. On 2026-10-29 the
  only real database checked (the development machine's `~/.qstudio/runs.db`, read-only) held IR v0.2 (37 runs),
  v0.3 (23), v0.4 (81 runs, 3 deployments) and none of v0.1. `upgrade_ir` refuses v0.1 with
  `unknown IR schema 'qstudio-ir/v0.1'`; such a run can be re-run from its graph.
- **Graph JSON** (`qstudio-graph/v0.3`): every template and fixture graph validates against
  `schemas/graph-v0.3.json`; older graphs (`v0.1`, `v0.2`) are read and build to the same IR.
- **Node manifests** (`node-manifest-v0.5`, which added the optional component provenance in Phase 2.2): every
  built-in manifest validates against `schemas/node-manifest-v0.5.json` (`tests/unit/test_manifests.py`). Before
  that, against `schemas/node-manifest-v0.4.json`, and every one without the optional `uncertainty` (added in Phase 2.0, additive)
  also against v0.3 (`tests/unit/test_manifests.py`, `tests/unit/test_classical_uncertainty.py`).
- **`.qgraph.yaml`** (`qstudio-workflow/v1` as text): `schemas/qgraph-workflow-v1.json`, one golden file per
  template in `tests/fixtures/qgraph/` that `qgraph.dumps` must reproduce byte for byte and that round-trips.
- **Forward-safe migrations on existing data:** a copy of the previous release's store
  (`tests/fixtures/db/c74b312.sqlite`) upgrades keeping every row (`test_migrations_upgrade.py`) and ends at
  exactly the frozen schema (`test_contracts.py`).
- **S3 gateway:** by its conformance results (`docs/deploy/S3_COMPATIBILITY.md`, `scripts/s3_conformance.py`).
- **WebSocket message shapes:** by the existing tests of the run log and the watch socket.
- **Admin contract** (`admin_contract` schema, the admin app's only link to Studio): versioned on its own by
  `admin_contract.contract_version()` and pinned by `contracts/admin_contract_v2.sql`, which the admin repository
  vendors (`docs/architecture/ADMIN_CONTRACT.md`). Its migration steps are frozen like any other (`migrations`).
  **2.0.0** (2026-11-09) is a breaking change: the role is renamed from `qualium_admin_contract` to
  `qaulium_admin_contract` by an appended, idempotent migration step with a rename guard; the admin app must move
  to 2.0.0 at the same time (it refuses any other version). No `accepted-breaks.yaml` entry is needed: the frozen
  `migrations` contract sees an appended step (additive), and the role is not part of any snapshot.
  **2.1.0** (2026-11-10) is additive: two functions (`recharge_now`, `set_plan_recharge`), one view
  (`effective_plans_v1`) and one Studio table (`plan_overrides`), as appended steps; no view, column or existing
  function changed (`battery_balances_v1` keeps its columns; its allowance and cap are now the effective ones).
  The file keeps its major-version name, `contracts/admin_contract_v2.sql`; its first line names 2.1.0. The admin
  app checks the exact version, so it moves to 2.1.0 with Studio.

Not contracts (may change in any release): the web UI and its URLs, the Python SDK's internals (`qstudio`
package: only the `.qgraph.yaml` and graph formats it writes are frozen), log formats, metric names, internal
modules, the docs site, prices and plan limits in `config/*.yaml` (beta values; the *keys* are frozen).

**Versions at a glance (2026-11-09, `ae38184`):**

| Contract | Version |
|---|---|
| Workflow IR | `qstudio-ir/v0.4` |
| Graph JSON | `qstudio-graph/v0.3` |
| Node manifests | `node-manifest-v0.5` |
| `.qgraph.yaml` | `qstudio-workflow/v1` |
| Deploy file | `qstudio.deploy.yaml` `version: 1` |
| Admin contract | **2.1.0** (`CONTRACT_VERSION` in `backend/qstudio_api/qstudio_api/admin_contract/pg.py`; `contracts/admin_contract_v2.sql`) |

## 2. Versions

| Release | May contain | May not contain |
|---|---|---|
| **Patch** (`0.9.x`) | bug, security and documentation fixes; additive changes needed by such a fix | any breaking change to a frozen contract; new features |
| **Minor** (`0.x.0`) | new features; additive changes; breaking changes that were **deprecated for at least one minor release** and are listed in `contracts/accepted-breaks.yaml` and the CHANGELOG | an unannounced breaking change |
| **Major** (`1.0.0`, …) | breaking changes, announced as below | — |

**Beta caveats (`0.9.x-beta.*`).** The beta is a frozen *baseline*, not a support promise for production
workloads. During the beta:

- a **security fix** may break a contract in a patch release when no compatible fix exists; it still needs an
  accepted-breaks entry and a CHANGELOG entry marked *Security*, and the release notes say what to change;
- features that are **not in this release** in production (`FEATURE_DISPOSITION.md`, `FEATURE_FLAGS.md`) are **not
  covered** by this policy in production until they are switched on: deployed instances and the instance runtime
  API, Storage and the S3 gateway, Compute, Databases, Functions, the code sandbox, the Kubernetes drivers, the native
  Build Factory, Amazon Braket, alarm email, ClamAV scanning, generic OIDC sign-in, the in-Studio `/admin/orgs`
  routes and the experimental multiphysics templates. Their routes stay in the `openapi-control` snapshot (they
  answer a typed 404 in production), so removing one is still a breaking change;
- Aiden is **Beta**: its chat and settings routes are frozen like any other route, but what it answers is not a
  contract;
- prices and conversion rates are beta values in config and may change in any release (the keys are frozen).

Pre-1.0 semantic versioning allows any change in a minor release; this policy is deliberately stricter.

## 3. How a breaking change is made and announced

1. **Deprecate first** (one minor release before removal): mark the operation `deprecated=True` in FastAPI (it
   shows in OpenAPI), say "deprecated" in the CLI option's help, keep reading the old file field, and add a
   *Deprecated* entry to `CHANGELOG.md` with the replacement and the release that removes it.
2. **Make the change.** `scripts/contracts.py check` fails and names it, e.g.
   `[BREAKING] openapi-control: DELETE /v1/things/{id}: operation removed`.
3. **Record the review** in `contracts/accepted-breaks.yaml`: `contract`, `change` (the exact text printed),
   `reason`, `reviewer`, `release`. An incomplete entry accepts nothing.
4. **Update the snapshots:** `uv run python scripts/contracts.py update` (it refuses a breaking change that is not
   accepted). Commit code, snapshot and entry together.
5. **Announce** under the release in `CHANGELOG.md` (*Changed* / *Removed*, marked **Breaking**) and in the release
   notes, with what users must do.

CI also compares the committed snapshots with those of the base commit (`--against`), so editing a snapshot by
hand does not hide a break.

Schema files and migration steps are never edited after release: a new schema version gets a new file and an
upgrade path (`qstudio_build/migrate.py`); a database change is a new step, written **expand/contract** so the
previous release's code still runs on the new schema (add a column or table; backfill; drop only in a later
release after the code stopped using it). There are no down-migrations: rolling back a release is restoring the
backup taken before `qstudio migrate` and redeploying the previous image (`BACKUP_RESTORE.md`, upgrade guide).

## 4. Support window

| Line | Receives | Until |
|---|---|---|
| `release/phase1` (`0.9.x`) | bug, security and documentation fixes only | 90 days after the next minor release (`0.10.0`), or longer if announced |
| `main` / `phase2` | new work | — |

Data written by a release is readable by every later release in its major version: the database migrates
forward, graphs and IR upgrade on load. A deployed instance keeps running the image it was built with; a newer
platform still serves it through the frozen runtime and control-plane APIs.

## 5. Commands

```bash
uv run python scripts/contracts.py list                   # the contracts and their snapshot files
uv run python scripts/contracts.py check                  # code vs snapshots (CI)
uv run python scripts/contracts.py update                 # after an additive or accepted change
QSTUDIO_CONTRACTS_PG_URL=postgresql://user:pass@host/postgres uv run python scripts/contracts.py check --only db-postgres
```

`check` runs on a scratch database and home directory, never your own. The PostgreSQL contract needs a server
where it may create and drop a database named `qstudio_contracts_<pid>`; without `QSTUDIO_CONTRACTS_PG_URL` it is
skipped locally and required in CI.
