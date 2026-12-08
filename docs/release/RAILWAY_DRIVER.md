# The `railway` deployment driver

Phase 1.12 M3 (prompt §4b, plan `PLAN_1_12.md` §5). Code: `backend/qstudio_api/qstudio_api/instances/railway.py`
(driver and client), `railway_ops.py` (every GraphQL document), `bundlevar.py` (the bundle in variables).
Tests: `tests/unit/test_railway_driver.py`, `tests/unit/test_railway_ops.py`, the fake API in
`tests/unit/railwaykit.py`, and the optional live test `tests/integration/test_railway_live.py`.

The driver deploys customers' workflow instances to Railway through Railway's public GraphQL API
(`https://backboard.railway.com/graphql/v2`). It implements the existing `DeploymentDriver` interface
(`instances/drivers.py`), so the control plane, gateway, keys, metering and the UI are unchanged.

## How an instance maps to Railway

| Studio | Railway |
|---|---|
| Deployment target | Studio's own Railway project and environment (`QSTUDIO_RAILWAY_PROJECT_ID`, `QSTUDIO_RAILWAY_ENVIRONMENT_ID`). Instances run **beside the API**, so the API reaches them over the private network and no public domain is needed (user decision Q2/Q3, 2026-10-29) |
| Workflow instance `<id>` | One service named `qsi-<id>`, found by that name before it is ever created |
| Instance version (graph, IR, settings) | Service variables: `QSTUDIO_INSTANCE_BUNDLE_B64` (gzip + base64 of the bundle) and `QSTUDIO_INSTANCE_BUNDLE_SHA256`, plus the instance's own variables and secrets, `PORT=8000`, `QSTUDIO_DEPLOYMENT`, `QSTUDIO_INSTANCE_VERSION` |
| Image | One published runtime image for every instance, `QSTUDIO_RAILWAY_RUNTIME_IMAGE` (public GHCR, e.g. `ghcr.io/<owner>/qstudio-instance:<version>`). No per-instance image is built; the runtime reads the bundle from the variables (`runtime.py`) |
| Start, health | `startCommand` = `uvicorn qstudio_api.instances.runtime:app --host :: --port 8000 --no-access-log`; Railway's deploy-time healthcheck on `/v1/health`; then the API checks the replica itself at `http://qsi-<id>.railway.internal:8000` (including that the replica reaches the API back) |
| Size | Per-replica limits `vCPUs` and `memoryGB` from `sizes` in the instances config |
| Replicas, region | `numReplicas`; `region` from `QSTUDIO_RAILWAY_REGION` (optional; Railway's default otherwise) |
| Instance → API | `QSTUDIO_CONTROL_URL`, the API's private address, e.g. `http://api.railway.internal:8000` |
| Endpoint used by the gateway | `http://qsi-<id>.railway.internal:8000` (Railway balances across replicas) |
| Rollback | The earlier version's reference carries its own bundle: the driver re-applies that runtime image and those variables and starts a new deployment (works after Railway's image retention, 24 h to 360 h by plan, has expired) |
| Destroy | `serviceDelete` with the environment id (always passed) |

## Configuration

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `QSTUDIO_INSTANCES_DRIVER` | no | instances config `driver:` | `railway` selects this driver (overrides the config file) |
| `QSTUDIO_INSTANCES_CONFIG` | production | `config/instances.yaml` | `config/instances.production.yaml` sets `driver: railway` |
| `QSTUDIO_RAILWAY_TOKEN` | yes | none | A Railway token. Read from the environment only; never stored, logged or returned |
| `QSTUDIO_RAILWAY_TOKEN_KIND` | no | `auto` | `project` (header `Project-Access-Token`), `bearer` (header `Authorization: Bearer`; also accepts `account` or `workspace`), or `auto` (detected, see Auth) |
| `QSTUDIO_RAILWAY_PROJECT_ID` | yes | none | Studio's Railway project |
| `QSTUDIO_RAILWAY_ENVIRONMENT_ID` | yes | none | The environment Studio's API runs in |
| `QSTUDIO_RAILWAY_RUNTIME_IMAGE` | yes | none | The runtime image with a pinned version tag or digest (`:latest` and untagged refused) |
| `QSTUDIO_CONTROL_URL` | yes | none | The API's private address, `http://<api service>.railway.internal:<port>` (a public URL is refused) |
| `QSTUDIO_RAILWAY_REGION` | no | Railway's | A region id from Railway's `regions` list, e.g. `europe-west4-drams3a` |
| `QSTUDIO_RAILWAY_MAX_BUNDLE_BYTES` | no | `32768` | Largest encoded bundle (base64 text) the driver sends; above it the deploy is refused, never truncated |
| `QSTUDIO_RAILWAY_DEPLOY_TIMEOUT_S` | no | `900` | How long a deploy waits for Railway to report `SUCCESS` |

`available()` lists every missing or invalid setting in one message. `qstudio doctor` runs a **Railway
driver** check only when this driver is selected: settings complete, runtime image reference present,
token kind detected, project and environment reachable (reads only; `--offline` skips the token check).

### Selection and production

- `QSTUDIO_INSTANCES_DRIVER`, else `driver:` in the instances config, picks the driver.
- With `QSTUDIO_ENV=production` the API **refuses to start**:
  - with no driver configured (set `driver: railway`, or `none` to turn deployment off);
  - with an unknown driver name;
  - with `local-docker`, which is development-only (it needs the Docker socket, which Railway does not give),
    unless `QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION=1` is set. That override exists for a single host you control;
    the production gate and the production end-to-end suite use it because they run on one CI machine.
- Production uses `config/instances.production.yaml` (`driver: railway`).

## Auth

| Token | Header | Probe used by `auto` |
|---|---|---|
| Project token (one environment of one project; preferred) | `Project-Access-Token: <token>` | `ProbeProjectToken` (`projectToken { projectId environmentId }`) |
| Account or workspace token | `Authorization: Bearer <token>` | `ProbeProject` (`project(id) { id name }`) |

`auto` tries the project probe first, then the bearer probe. Railway answers a token sent with the wrong
header with HTTP 200 and `Not Authorized` or `Project Token not found` (observed 2026-10-29). The driver maps
these to messages that name the likely kind:

- `TOKEN_KIND=project` and the project probe fails: "probably an account or workspace token: set
  QSTUDIO_RAILWAY_TOKEN_KIND=bearer".
- `TOKEN_KIND=bearer` and the bearer probe fails: "probably a project token (set
  QSTUDIO_RAILWAY_TOKEN_KIND=project)".
- `auto` and both fail: "accepted neither as a project token nor as an account/workspace token".
- A project token for another project or environment is refused: instances must run beside the API.

The token appears in no log line, error, audit row or `repr`; any echo of it in a Railway error is replaced by
`<redacted>` (test `test_the_token_never_appears_in_logs_errors_or_repr`).

## Errors, rate limits, retries, idempotency

- Every answer's `errors` is read whatever the HTTP status. HTTP 200 with errors: `RailwayGraphQLError`, or
  `RailwayAuthError` for the authorization messages. HTTP 400: `RailwayRequestInvalid` (the pinned documents are
  out of date). `traceId` is read at the error's top level and in `extensions`.
- HTTP 429: wait `Retry-After` (seconds or an HTTP date) and resend; reads and writes alike, since a refused
  request did not run. A wait over 120 s, or more than 5 attempts, raises `RailwayRateLimited`.
- Reads retry with exponential backoff and jitter (0.5 s doubling, at most 30 s, 5 attempts) on connection
  errors, timeouts and HTTP 5xx.
- Writes are retried **only when they were never sent** (connection refused or connect timeout). A write that
  was sent but got no answer, or got HTTP 5xx, raises `RailwayAmbiguousWrite`: Railway has no idempotency keys
  and "if you received a 200, the mutation ran".
- Re-apply reads before it writes, so running a deploy again is always safe and resumes where it stopped:
  the service is looked up by name before `serviceCreate`; settings are compared before
  `serviceInstanceUpdate`; variables are compared before `variableCollectionUpsert`; and the service variable
  `QSTUDIO_RAILWAY_DEPLOYMENT=<studio deployment>=<railway deployment>` lets a re-run reuse a Railway
  deployment it already started instead of starting a second one.
- Partial failure: a service created by a deploy that then fails (Railway `FAILED`/`CRASHED`, unhealthy, a
  public domain that cannot be removed, an ambiguous create that did run) is deleted again, logged and audited
  (`railway.service_cleanup`). A failed update of an existing service leaves the running deployment serving.
  Railway's last build and deploy log lines are copied into the deployment's log.

## Public-URL lock

The driver never creates a domain: no domain-creating operation is pinned. After every create and after
every deployment it lists the service's domains (`ServiceDomains`) and deletes every service domain
(Railway-generated `*.up.railway.app`) and custom domain it finds, writing one audit row per domain
(`railway.public_domain_removed`, actor `driver:railway`, in `platform_audit`). If a delete fails, the deploy
fails with the domain named. Whether Railway generates a domain for an image service on its own is
unverified; the live test reports it.

## Bundle size

The bundle (graph, IR and run settings) is sent as one Railway variable. Railway documents no maximum variable
size. The driver refuses an encoded bundle over `QSTUDIO_RAILWAY_MAX_BUNDLE_BYTES` (default 32 KiB of base64
text) with `RailwayBundleTooLarge`; it never truncates. The 19 shipped templates encode to 0.8 to 2.5 KiB
(measured 2026-10-29). The live test measures the largest variable Railway accepts.

## Capability matrix

Returned by `RailwayDriver.capabilities()` and in `GET /v1/capacity` (`capabilities`); a test keeps this
table and the code equal.

| Capability | Status | How, or why not |
|---|---|---|
| `deploy` | Supported | `serviceCreate` (once) + `variableCollectionUpsert` + `serviceInstanceUpdate` + `serviceInstanceDeployV2` |
| `redeploy` | Supported | `serviceInstanceDeployV2` with the same variables |
| `rollback` | Supported | Re-apply the earlier version's runtime image and bundle variables, then `serviceInstanceDeployV2` |
| `scale_replicas` | Supported | `serviceInstanceUpdate` `numReplicas`, then a redeploy |
| `size_limits` | Supported | `serviceInstanceLimitsUpdate` `vCPUs`/`memoryGB` per replica |
| `region` | Supported | `serviceInstanceUpdate` `region` (`QSTUDIO_RAILWAY_REGION`) |
| `healthcheck` | Supported | `healthcheckPath` `/v1/health`, then the API checks the replica over the private network |
| `variables` | Supported | `variableCollectionUpsert` (`replace`, `skipDeploys`) on the instance's service |
| `logs` | Supported | `deploymentLogs` (follow = polling every 5 s); `buildLogs` on a failed deploy |
| `stop` | Supported | `deploymentStop` on the active deployments |
| `destroy` | Supported | `serviceDelete` with the environment |
| `private_endpoint` | Supported | `http://qsi-<id>.railway.internal:8000` |
| `public_domain` | Not supported | Public-URL lock: never created; any found is deleted |
| `tunnel` | Not supported | Would be a public URL (lock); turning a tunnel off is a no-op |
| `sleep_wake` | Not supported | Railway's serverless sleep starts only after 5 min without outbound traffic, applies only at the next deployment, and the first request may fail: it cannot honour sleep and wake on demand. Instead the scheduler **stops** an idle instance or one whose batteries ran out (`deploymentStop`; status `stopped`, the gateway answers 503 saying why; deploying a version or rolling back starts it again). Fixed in M2 (was KI-RW-1); test `test_a_driver_that_cannot_sleep_stops_idle_and_empty_instances` |
| `queue_depth_scaling` | Not supported | Railway documents no queue-depth or metric autoscaling |
| `exec` | Not supported | Railway's public API has no exec into a running replica |
| `per_replica_metrics` | Not supported | No per-replica CPU/memory query is pinned; Monitor gets instance telemetry over OTLP |
| `instance_volumes` | Not supported | Instances are stateless; Railway volumes also forbid replicas |
| `capacity` | Not supported | Capacity and plan limits are Railway's; only the running replica count is reported |

Unsupported operations raise `RailwayNotSupported` with "… is not supported by the railway driver: (the reason)";
the API returns it as a 502 with that message. Nothing is faked.

## Pinned operations

Checked against Railway's introspected schema fetched **2026-10-29** (standard IntrospectionQuery,
unauthenticated, 704 types). The documents are the constants in `railway_ops.py`; `test_railway_ops.py`
validates each against the committed snapshot `tests/fixtures/railway/schema.json` (35 types: the fields the
documents select and every argument, input, enum and scalar type they need, made by
`scripts/railway_schema_trim.py`), and executes a hand-written answer per operation
(`tests/fixtures/railway/responses.json`) against it. A test keeps this table and the code equal.

| Operation | Kind | Root field (signature as introspected) | Variables sent | Selected fields |
|---|---|---|---|---|
| `ProbeProjectToken` | query | `projectToken: ProjectToken!` | none | `projectId environmentId` |
| `ProbeProject` | query | `project(id: String!): Project!` | `projectId` | `id name` |
| `ProbeEnvironment` | query | `environment(id: String!, projectId: String): Environment!` | `id, projectId` | `id name projectId` |
| `ProjectServices` | query | `project(id: String!): Project!` → `services(after, before, first: Int, last): ProjectServicesConnection!` | `projectId`, `first: 100`, `after` | `edges { node { id name } } pageInfo { hasNextPage endCursor }` |
| `EnvironmentInstances` | query | `environment(id: String!): Environment!` → `serviceInstances(after, before, first: Int, last): EnvironmentServiceInstancesConnection!` | `environmentId`, `first: 100`, `after` | `edges { node { serviceId serviceName numReplicas latestDeployment { id status } } } pageInfo { hasNextPage endCursor }` |
| `ServiceInstance` | query | `serviceInstance(environmentId: String!, serviceId: String!): ServiceInstance!` | both | `id serviceName numReplicas region startCommand healthcheckPath healthcheckTimeout restartPolicyType restartPolicyMaxRetries source { image } latestDeployment { id status } activeDeployments { id status }` |
| `ServiceVariables` | query | `variables(environmentId: String!, projectId: String!, serviceId: String, unrendered: Boolean): EnvironmentVariables!` | all, `unrendered: true` | scalar (name → value map) |
| `Deployment` | query | `deployment(id: String!): Deployment!` | `id` | `id status serviceId createdAt` |
| `DeploymentLogs` | query | `deploymentLogs(deploymentId: String!, endDate: DateTime, filter: String, limit: Int, startDate: DateTime): [Log!]!` | `deploymentId, limit, startDate` | `timestamp message severity` |
| `BuildLogs` | query | `buildLogs(deploymentId: String!, endDate: DateTime, filter: String, limit: Int, startDate: DateTime): [Log!]!` | `deploymentId, limit` | `timestamp message severity` |
| `ServiceDomains` | query | `domains(environmentId: String!, projectId: String!, serviceId: String!): AllDomains!` | all | `serviceDomains { id domain } customDomains { id domain }` |
| `ServiceCreate` | mutation | `serviceCreate(input: ServiceCreateInput!): Service!` | `input { projectId environmentId name source { image } variables }` | `id name` |
| `ServiceInstanceUpdate` | mutation | `serviceInstanceUpdate(environmentId: String, input: ServiceInstanceUpdateInput!, serviceId: String!): Boolean!` | `environmentId, serviceId, input { numReplicas startCommand healthcheckPath healthcheckTimeout restartPolicyType restartPolicyMaxRetries region source { image } }` (only the fields that differ) | Boolean |
| `ServiceInstanceLimitsUpdate` | mutation | `serviceInstanceLimitsUpdate(input: ServiceInstanceLimitsUpdateInput!): Boolean!` | `input { environmentId serviceId vCPUs memoryGB }` | Boolean |
| `VariableCollectionUpsert` | mutation | `variableCollectionUpsert(input: VariableCollectionUpsertInput!): Boolean!` | `input { projectId environmentId serviceId variables replace skipDeploys: true }` | Boolean |
| `ServiceInstanceDeployV2` | mutation | `serviceInstanceDeployV2(commitSha: String, environmentId: String!, serviceId: String!): String!` | `environmentId, serviceId` | the deployment id |
| `DeploymentStop` | mutation | `deploymentStop(id: String!): Boolean!` | `id` | Boolean |
| `ServiceDelete` | mutation | `serviceDelete(environmentId: String, id: String!): Boolean!` | `id, environmentId` (always) | Boolean |
| `ServiceDomainDelete` | mutation | `serviceDomainDelete(id: String!): Boolean!` | `id` | Boolean |
| `CustomDomainDelete` | mutation | `customDomainDelete(id: String!): Boolean!` | `id` | Boolean |

Not used, on purpose:

- `deploymentRollback(id: String!): Boolean!` exists, but it only works inside Railway's image retention
  window, and whether it restores the earlier deployment's **variables** (which carry our bundle) is not
  documented. Rolling back by re-applying the earlier version is exact and has no window (plan §5.1).
- `serviceDomainCreate`, `customDomainCreate`: the public-URL lock.
- Subscriptions (`deploymentLogs`, `deployment`): their transport is not documented; logs are polled.
- `volumeCreate` and the other volume operations: instances have no volumes.

To change the set: edit `railway_ops.py`, fetch a fresh introspection (no token needed), run
`uv run python scripts/railway_schema_trim.py <introspection.json> --date <YYYY-MM-DD>`, update this table,
and run the tests.

## Tests

| Test | What | Network |
|---|---|---|
| `tests/unit/test_railway_ops.py` | Every document validates against the snapshot; every answer fixture fits the schema; this doc pins every operation | none |
| `tests/unit/test_railway_driver.py` | Against the fake API: create → deploy → healthy → scale → rollback → logs → destroy; re-apply idempotency and resuming; HTTP 200 errors; HTTP 400; 429 with `Retry-After` (reads and writes); read retries and ambiguous writes; token kinds (auto, wrong kind each way, wrong environment); partial failure cleanup; public-domain removal and audit; bundle too large; unsupported operations; production selection; doctor; token hygiene | none |
| `tests/integration/test_railway_live.py` | Optional, needs `RAILWAY_TEST_TOKEN`, `RAILWAY_TEST_PROJECT_ID`, `RAILWAY_TEST_ENVIRONMENT_ID` (optional `RAILWAY_TEST_TOKEN_KIND`, `RAILWAY_TEST_IMAGE`). Creates `qsi-livetest-<random>` from `traefik/whoami:v1.11.0` with the pinned operations, waits for it to deploy, checks no domain is left, reads logs, measures the largest accepted variable, and deletes the service in a `finally` block | Railway |

The fake (`tests/unit/railwaykit.py`) accepts only the pinned documents, checks the token header as Railway
does, and executes every answer it gives against the snapshot, so its answers cannot drift from Railway's schema.

## Open questions (need a live run or Railway's answer)

1. Exact error text when a project token is sent as Bearer, or an account token as `Project-Access-Token`
   (the driver matches `Not Authorized` and `Project Token not found`, observed without a token).
2. Which mutations a project token may run (`serviceCreate`, `serviceDelete`, `serviceInstanceLimitsUpdate`).
   If one is refused, use an account or workspace token scoped to Studio's workspace.
3. Whether `serviceCreate` with an image source generates a public domain (the lock removes it either way).
4. `serviceCreate` with `environmentId` of a non-fork environment creates the service in **every** non-fork
   environment of the project (schema description). Instance services may therefore also appear, without
   deployments, in Studio's other environments; `serviceDelete` is always called with the environment id, and
   whether that removes the service from the other environments is unverified.
5. The largest variable Railway accepts (the live test prints it); the default limit may then be raised.
6. Whether `numReplicas` changes apply without a redeploy (the driver always redeploys after scaling).
7. `ServiceVariables` with a project token returns secret values in plain text to the driver, which only
   compares them; Railway "sealed" variables would hide them but then cannot be compared, so they are not used.
