# Feature flags (Phase 1.12, M2)

Every switch that turns a part of Qaulium Studio on or off, with its default in the two profiles, what it
controls and the tests that check it. Written 2026-10-29 on `main`. The table is checked against the profile files
by `tests/unit/test_feature_flags.py` (every flag below is named there; the `features.*` defaults are compared with
`config/platform.yaml` and `config/platform.production.yaml`).

**Profiles.**

| Profile | How it is chosen | Files |
|---|---|---|
| **laptop** | the default: `qstudio serve` or `docker compose up` on one machine with Docker | `config/platform.yaml`, `config/instances.yaml`, `config/batteries.yaml` |
| **production** | `QSTUDIO_ENV=production` (Railway, no Docker socket). The API then reads `config/platform.production.yaml` unless `QSTUDIO_PLATFORM_CONFIG` names another file (`platform/pricing.py::_config_path`); the instances file is `QSTUDIO_INSTANCES_CONFIG=config/instances.production.yaml` (without it, production refuses to start: `instances/drivers.py::driver_name`) | `config/platform.production.yaml`, `config/instances.production.yaml`, `config/batteries.yaml` |

`config/platform.production.yaml` is `config/platform.yaml` with only `features:` changed (enforced by
`test_production_profile_is_the_laptop_file_with_only_features_changed`).

**Phase 2.5 "Close" (2026-11-09).** A feature that is not in this release for production is off by default
there, left out of the UI's navigation and the CLI's `--help`, answered by its API with a typed 404
(`{code, message, hint}`; `not_enabled` for the platform services, `not_in_this_release` for the rest), and
production refuses at start-up any setting that would turn it on (`settings.py`). The code stays; a laptop keeps
everything. Closed in production: Storage and the S3 gateway, Compute, Databases, Functions, instances (until
`QSTUDIO_INSTANCES=on`), the code-import sandbox, the Kubernetes drivers, the native Build Factory, Amazon Braket
(listed nowhere), alarm email, ClamAV scanning, generic OIDC sign-in, the five experimental multiphysics
templates. GPU workers do not exist (only the `QSTUDIO_CUDA_ARCH` build argument of an optional image). Tests:
`tests/unit/test_closed_in_production.py` (API), `test_cli_closed.py` (CLI), vitest `closed-areas.test.tsx` (UI),
`test_cloud_settings.py` (start-up). The server lists what clients hide in `GET /v1/platform/config` → `closed`. A service whose feature is off gets the
driver `none` whatever its `QSTUDIO_*_DRIVER` says (`platform/drivers/select.py`), so nothing of it touches Docker.

## 1. Platform services (`config/platform*.yaml`, `features:`)

"Off" means: every route of the service answers **404 `not_enabled`** first, before authentication or validation
(in production the hint says *not in this release*; the S3 gateway at `/s3` answers **503 `ServiceUnavailable`**;
Compute's exec WebSocket sends `{"code": "not_enabled"}` and closes), its Deployment-area page is left out of the
navigation, production refuses `true` at start-up, creating a resource of its kinds is refused with 404 `not_enabled`, its
driver is `none`, its background jobs do not start and its tick is a no-op. Tested in production profile by
`test_off_services_answer_the_documented_off_response` and `test_off_services_get_no_driver_and_start_nothing`.

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `features.storage` | on | **off** (user decision for the Railway beta; Studio's own datasets and artifacts use the configured S3 bucket directly, `QSTUDIO_S3_*`) | Buckets, the S3 gateway `/s3/...`, bucket keys, lifecycle, notifications | unit: test_storage_gateway (12), test_storage_lifecycle (10), test_storage_sigv4 (13); integration: test_storage_s3 (12), test_storage_compat (37); vitest storage-page; ceph s3-tests: `docs/deploy/S3_COMPATIBILITY.md` |
| `features.functions` | on | **off** (driver needs the Docker socket) | Functions: bundles, versions, aliases, invoke, triggers, DLQ | unit: test_functions_core (48), test_functions_api (2); integration: test_functions_docker (14); vitest functions-page |
| `features.databases` | on | **off** (driver needs the Docker socket) | Databases: PostgreSQL, MariaDB, Valkey, DocumentDB (preview); backups, PITR, console | unit: test_databases_api (7), _backups (10), _controller (13), _engines (9); integration: test_databases_docker (6); vitest databases-page |
| `features.compute` | on | **off** (driver needs the Docker socket) | Services, volumes, jobs, exec, adoption of Phase 1.5 instances; also Monitor's container telemetry | unit: test_compute_api (10), _adoption (6), _autoscale (8), _jobs (7), _rollout (19), _volumes (8), _workflow (3); integration: test_compute_docker (5); vitest services-page |
| `features.monitor` | on (stores opt-in, §3) | **on**: its stores and collector run as their own services, defined in `deploy/railway/{metrics,logs,otel-collector}.Dockerfile` and `.railway/railway.ts` (one volume per store) and in the production-like profile; `QSTUDIO_METRICS_URL`, `QSTUDIO_LOGS_URL`, `OTEL_EXPORTER_OTLP_ENDPOINT` (X02, M5) | Metrics, logs, traces, alarms, dashboards, uptime checks | unit: test_monitor_api (23), test_monitor_core (35), test_railway_files (monitor services); integration: test_monitor_stack (5), test_cloud_smoke (Monitor ready with the configured retention on the production-like profile); vitest monitor-page |

## 2. Drivers

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `QSTUDIO_INSTANCES` | on | **off** (Closed: opens only after `verify-deploy` passes on staging with the railway driver; then `on`, which needs the railway driver) | Whether workflows can be deployed as instances. Off: every instances route, the `/i/<id>/` gateway and predictor deploys answer 404 `not_in_this_release`; the driver is `none`; the Deploy button, "Deploy as instance…", the Overview's Deployments and Health tabs and the CLI's instance commands are left out | test_closed_in_production, test_cloud_settings (`test_instances_are_closed_by_default_in_production`), test_railway_driver, test_cli_closed; vitest closed-areas |
| `QSTUDIO_INSTANCES_DRIVER` (or `driver:` in the instances file) | `local-docker` | `none` while instances are closed; `railway` (`config/instances.production.yaml`) with `QSTUDIO_INSTANCES=on`; `local-docker` always refused (the old `QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION` override is refused too) | Where Phase 1.5 instances run | test_instances (23), test_deploy_m0, test_railway_driver (38), test_railway_ops (43), test_feature_flags; integration test_deploy, test_deploy_smoke |
| `QSTUDIO_COMPUTE_DRIVER` | `local-docker` | `none` (Compute off) | Compute's containers, volumes, networks; Monitor's container telemetry | test_feature_flags, test_compute_* |
| `QSTUDIO_DATABASE_DRIVER` | `local-docker` | `none` (Databases off) | Database nodes and their network | test_feature_flags, test_databases_* |
| `QSTUDIO_FUNCTIONS_DRIVER` | `local-docker` | `none` (Functions off) | Function workers and gateways | test_feature_flags, test_functions_* |
| `QSTUDIO_EXPERIMENTAL_KUBERNETES` | off | refused (always) | Allows `kubernetes` as any driver above. **Kubernetes is not release-ready** (decision 9): without this flag `kubernetes` is refused at start with a clear message; with `QSTUDIO_ENV=production` it is refused even with the flag | test_feature_flags (`test_kubernetes_is_refused_unless_explicitly_experimental`); contract tests test_kubernetes_driver_contracts (43, fake API); integration test_kubernetes_drivers (7) runs only in the manual CI job (KI-K8S-1, KI-K8S-2) |
| `QSTUDIO_SANDBOX` | `auto` (on when Docker and the image are there) | `off`, required (Closed: `GET /sandbox` and sandbox imports answer 404 `not_in_this_release`; needs Docker) | The code-import sandbox | test_sandbox (9), test_closed_in_production |
| `QSTUDIO_BUILD_FACTORY` | `python` | `python`; `native` refused at start-up (Closed) | `native` selects the mypyc Build Factory (not release-ready: its swap test is skipped in CI) | test_swap (skipped in CI), test_cloud_settings |

## 3. Observability (decision 4)

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `QSTUDIO_OBSERVABILITY` + `COMPOSE_PROFILES=observability` | **off** (opt-in: `uv run python scripts/setup_env.py --observability`) | on (stores as the Railway services `metrics`, `logs`, `otel-collector`; `QSTUDIO_METRICS_URL` / `QSTUDIO_LOGS_URL` / `OTEL_EXPORTER_OTLP_ENDPOINT` set as in `DEPLOY_TO_RAILWAY.md` section 6) | The compose services `otel-collector`, `metrics`, `logs` (about 700 MiB of limits); the store URLs and OTLP export of the API, workers and instances; Caddy's trace export (`OTEL_TRACES_EXPORTER`, `none` when off) | test_feature_flags (`test_observability_stack_is_an_opt_in_compose_profile`, `test_setup_env_observability_switch`, `test_monitor_says_honestly_that_its_stores_are_not_running`); the CI stack starts with `--observability` |

Off, Monitor stays on and says so: `GET /v1/platform/monitor/status` reports each store as *not configured, so nothing
is collected or kept*, metric and log queries answer 503 `store_unavailable` with how to start the stack. The laptop
"light mode" (logs and basic metrics in the platform database) is **not built** (user answer to Q5: register).

## 4. Billing (decisions 1 and 5)

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `QSTUDIO_BATTERIES` | on | on | The Batteries ledger at all (off: nothing metered) | test_batteries (21) |
| `billing.charge` (`config/batteries.yaml`; override `QSTUDIO_BATTERIES_CHARGE`) | **true** | **true** | On since 2026-11-06 (the owner's decision), confirmed for launch 2026-11-09: usage takes batteries at the beta prices, and **no money is charged** (no payment provider; the UI shows batteries only). Off: each usage row is written with delta 0 and `meta.would_charge`; credits, plan limits and perks unchanged | test_billing_beta (10) |
| `billing.beta` (`config/batteries.yaml`) | **true** | **true (required)** | Prices are beta placeholders. Production refuses `false` until a payment provider is integrated (answer Q9) | test_cloud_settings::test_production_refuses_real_prices_without_a_payment_provider |
| `billing.beta` (`config/batteries.yaml`) | true | true | Every answer that shows a price carries `billing: {beta, charging, note}`; the UI shows "Beta prices" (with charging off: "Beta prices · metered, not charged") | test_billing_beta, vitest beta-price |
| `free.log_gb` (`config/platform*.yaml`) | not set (null) | not set (null) | Free allowance of ingested logs per org and billing period; only usage beyond it is priced | test_billing_beta |
| `prices.warm_worker_hour` (`config/platform*.yaml`) | not set (null) | not set (null) | Keep-warm: idle workers held by `concurrency.reserved` are metered per worker-hour; unreserved idle workers are never billed | test_billing_beta |

No price is calibrated to real costs; all are beta placeholders, and the two new keys have no value until the
operator chooses one (no invented numbers).

## 4a. Real hardware (Phase 2.5 M3)

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `QSTUDIO_HARDWARE_ENABLED` | **on** (development default) | **off** (default outside development; set `on` to offer hardware) | Real-QPU runs at all. Off: `ibm_runtime` is unavailable with the reason and every hardware submission answers 503 `hardware_disabled` | test_hardware (`test_hardware_is_off_by_default_in_production_and_says_why`, `test_with_hardware_off_every_submission_is_refused`) |
| `QSTUDIO_HARDWARE_KILL` (and `hardware_kill` in `platform_settings`, `PUT /admin/hardware/kill-switch`) | off | off | The platform kill switch: new hardware runs refused (503 `kill_switch`); running loops stop at their next job, a job waiting at the provider is cancelled | test_hardware (`test_a_kill_switch_refuses_new_hardware_runs`, `test_a_kill_switch_stops_a_running_loop_at_the_next_job`, `test_a_kill_switch_cancels_the_job_in_flight`) |
| Tenant kill switch: entitlement grant `qpu: false` (`PUT /admin/orgs/{org}/hardware/kill-switch`, or the admin contract's `set_entitlement_grant`) | off | off | One organization's hardware runs, as the platform switch | test_hardware (same tests, `tenant`) |
| `QSTUDIO_HARDWARE_CONFIG` (`config/hardware.yaml`) | the file | the file | The caps (shots per job, jobs and QPU seconds per run, QPU seconds per user, org and platform per day), job timeout, retries, approval lifetime; validated at start | test_hardware (caps tests), test_cloud_settings |
| `QISKIT_IBM_TOKEN`, `IBM_QUANTUM_API` (and the unused provider-key placeholders) | read as a fallback (owner's own key) | **refused**: the server will not start with one; the adapter never reads the environment; each organization stores its own key | Who pays for hardware | test_hardware (`test_production_refuses_to_start_with_a_platform_hardware_key`, `test_in_production_the_adapter_never_reads_the_environment_token`) |
| `QSTUDIO_LIVE_SMOKE_*` | unset (the owner sets them by hand for `scripts/live_smoke_ibm.py`) | **refused** | The owner's live IBM smoke test | test_live_smoke_script |

## 5. Other switches

| Flag | Laptop | Production | Controls | Tests |
|---|---|---|---|---|
| `QSTUDIO_AUTH` | `off` (single local user) | `supabase` required (hosted Supabase, Phase 2.2); `oidc` refused (generic OIDC is Closed for production, kept for development) | Sign-in | test_security, test_accounts, test_supabase_auth, test_cloud_settings |
| `QSTUDIO_PLATFORM_CONFIG` | `config/platform.yaml` | `config/platform.production.yaml` (automatic with `QSTUDIO_ENV=production`) | Which platform file is read | test_feature_flags |
| `QSTUDIO_INSTANCES_CONFIG` | `config/instances.yaml` | `config/instances.production.yaml` | Which instances file is read | test_feature_flags |
| `QSTUDIO_PLATFORM_LOOPS` | on | on (scheduler role) | Reconciler, event relay, service jobs | (tests run with it off and drive loops by hand) |
| `QSTUDIO_SEED_CATALOG` | on | on | Seeding the public catalog at start | test_marketplace |
| `QSTUDIO_CLAMD` | unset (built-in checks only) | unset; refused at start-up (Closed: untested; uploads get the built-in checks, register) | Malware scan of dataset uploads | test_datasets, test_cloud_settings |
| `QSTUDIO_SMTP_URL`, `QSTUDIO_SMTP_FROM` | unset (email actions recorded as not sent) | refused at start-up (Closed: alarm email is untested); email actions refused (422) | Monitor alarm email | test_cloud_settings, test_closed_in_production |
| `QSTUDIO_AIDEN_AB_GATE` | `enforce` | `enforce`; any other value refused at start-up | Aiden's proposal types are shown only after beating Auto | test_ab_gate_default, test_cloud_settings |
| `QSTUDIO_AIDEN` | on | on | Aiden's kill switch (`off` stops every model request) | test_aiden_* |
| `GROQ_API_KEY` | presence turns the assistant on | same | Aiden, the assistant (Little Fire); without a key it offers starter workflows labelled "Templates (not AI)" | test_assistant_api, test_assistant_starters |
| `QSTUDIO_MONITOR_PRIVATE_TARGETS`, `QSTUDIO_STORAGE_WEBHOOK_PRIVATE`, `QSTUDIO_IBM_FAKE_BACKEND` | off | refused when on (M3 settings validation) | Development switches | test_cloud_settings |

## 6. Phase 1.11 components and the agent panel

Release-ready means: tested in CI, and usable in the production profile. Evidence is the test files above (counts
collected 2026-10-29) and the M1 run in `STABILIZATION_REPORT.md`.

| Component | Built | Tested | Release-ready | Flagged off (production) | Evidence |
|---|---|---|---|---|---|
| Storage | yes (`platform/services/storage/`) | yes: 35 unit, 49 integration on the compose stack, vitest; ceph s3-tests run in M2 | laptop yes; **not on Railway for the beta** | **yes** (`features.storage: false`) | STABILIZATION_REPORT §3 (47 passed); `docs/deploy/S3_COMPATIBILITY.md` |
| Databases | yes (`platform/services/databases/`) | yes: 39 unit, 6 Docker integration, vitest | laptop yes; production no (Docker socket) | **yes** | integration test_databases_docker passed in M1 and on refreshed engine images in M2 |
| Functions | yes (`platform/services/functions/`) | yes: 50 unit, 14 Docker integration, vitest | laptop yes; production no (Docker socket) | **yes** | KI-FN-1 (one unexplained failure under load) |
| Compute upgrades (services, volumes, jobs, rollout, autoscale, adoption) | yes (`platform/services/compute/`) | yes: 61 unit, 5 Docker integration, vitest | laptop yes; production no (Docker socket) | **yes** | integration test_compute_docker |
| Monitor | yes (`platform/services/monitor/`) | yes: 58 unit, 5 stack integration, vitest; the cloud smoke test sees it ready on the production-like profile | **yes**, with its stores as Railway services (`deploy/railway/`, X02 done in M5; not yet run on Railway itself, X15); container telemetry only with Compute | no (on) | test_monitor_stack on the CI stack (observability profile); test_cloud_smoke on the production-like profile |
| Kubernetes drivers | yes (`platform/drivers/kubernetes/`); instances driver is a stub | contract tests on a fake API (43); real-cluster tests (7) failed twice (KI-K8S-1/2) and run only manually | **no: not release-ready** | **yes** (refused unless `QSTUDIO_EXPERIMENTAL_KUBERNETES=on`; always refused in production) | decision 9; CI job `kubernetes` is `workflow_dispatch` only |
