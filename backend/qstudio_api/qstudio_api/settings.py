"""Every setting the platform reads, and the production start-up check (Phase 1.12, cloud mode).

``SETTINGS`` declares each environment variable the backend reads (a unit test
fails when code reads a ``QSTUDIO_*`` name that is not declared here). Modules
keep reading ``qstudio_config.environ`` themselves; this module does not change how a
setting is used, only checks it.

``validate()`` applies the production rules:

* ``QSTUDIO_ENV=production``: every problem is an **error**. The API, the
  scheduler and the workers call ``enforce()`` first and refuse to start with
  **one** message that lists every missing or invalid setting and the fix for
  each (``SettingsError``).
* ``QSTUDIO_ENV=staging``: the same list, logged as warnings.
* ``development`` (default): nothing is checked; the laptop works as before.

Production refuses development defaults: ``QSTUDIO_AUTH`` off or dev, a dev
auth secret, SQLite, the local object store, values copied from
``.env.example`` or the docs, weak or malformed keys, ``localhost`` URLs and
origins, the Docker socket without an explicit acknowledgement, dev-only
switches, and (checked against the database, ``check_database``) rows made by
``qstudio seed-dev``.

Phase 2.5 ("Close", docs/release/FEATURE_DISPOSITION.md): production also refuses every switch of a feature that
is not in this release there (generic OIDC sign-in, the Docker socket, the Storage/Compute/Databases/Functions
services, the code sandbox, a local-docker instances driver, alarm email, ClamAV, the native Build Factory,
Kubernetes) and every switch that would silently turn a safeguard off (rate limits, HSTS, Batteries, the
platform loops, a malformed provenance key or rate limit). Instances stay closed unless
``QSTUDIO_INSTANCES=on``, which then needs the railway driver (``closed.py``).

Railway's own variable names are accepted for the two managed services:
``DATABASE_URL`` (PostgreSQL) and ``REDIS_URL`` fill ``QSTUDIO_DATABASE_URL``
and ``QSTUDIO_REDIS_URL`` when those are not set (production only, so a
stray ``DATABASE_URL`` in a laptop shell never moves development off SQLite).

``qstudio doctor --cloud`` runs the same checks (``qstudio_api.doctor_cloud``).
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import qstudio_config
import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger("qstudio.settings")

ERROR, WARNING = "error", "warning"
ROLES = ("all", "api", "scheduler", "worker")


@dataclass(frozen=True)
class Setting:
    """One environment variable: what it is for, and whether it is a secret (never logged)."""

    name: str
    group: str
    help: str
    secret: bool = False
    #: "required" | "optional" | "refused" | "" (no production rule)
    production: str = ""

    @property
    def default(self) -> str:
        """The value used when the variable is unset, as documented (``DEFAULTS``, else "(default …)" in the help)."""
        if self.name in DEFAULTS:
            return DEFAULTS[self.name]
        m = re.search(r"\(default ([^;)]+)", self.help)
        return m[1].strip() if m else ""

    @property
    def services(self) -> tuple[str, ...]:
        """Which processes read it (``docs/release/ENVIRONMENT.md``)."""
        return SERVICES.get(self.name) or GROUP_SERVICES.get(self.group, ())


def _s(name: str, group: str, help: str, *, secret: bool = False, production: str = "") -> Setting:
    return Setting(name, group, help, secret, production)


#: Every variable the backend reads. Groups: core, database, queue, objects, secrets, auth, web, email,
#: errors, instances, railway, platform, monitor, limits, engines, runtime (set by the
#: platform inside instance and function containers), kubernetes (not release-ready), dev, cli, host.
SETTINGS: tuple[Setting, ...] = (
    # -- core / process --------------------------------------------------------------------------
    _s("QSTUDIO_ENV", "core", "development (default), staging or production", production="required"),
    _s("QSTUDIO_ROLE", "core", "all (default: HTTP and every background loop), api (HTTP only), scheduler (background loops, /healthz), worker"),
    _s("QSTUDIO_MIGRATE_ON_START", "core", "yes on the api service: run `qstudio migrate` (lock, pre-migrate backup) before serving, when the platform's pre-deploy step does not run (default off; workers never migrate)"),
    _s("QSTUDIO_IMAGE", "core", "set by each Railway image (deploy/railway/<image>.Dockerfile), not by service variables: start.py refuses another role (a copied Custom Start Command)"),
    _s("QSTUDIO_HOST", "core", "address the API listens on (default :: in containers, dual stack)"),
    _s("PORT", "host", "port to listen on; Railway injects it (default 8000)"),
    _s("RAILWAY_DEPLOYMENT_DRAINING_SECONDS", "host", "Railway: seconds between SIGTERM and SIGKILL; the API's graceful-shutdown timeout"),
    _s("WEB_CONCURRENCY", "host", "uvicorn worker processes of the API"),
    _s("QSTUDIO_LOG_JSON", "core", "JSON log lines on stdout (default on in production, off elsewhere)"),
    _s("QSTUDIO_LOG_LEVEL", "core", "log level (default INFO)"),
    _s("QSTUDIO_PORT", "core", "the published web port on a laptop (docker compose)"),
    _s("QSTUDIO_PUBLIC_PORT", "core", "the published web port, for instance and bucket URLs on a laptop"),
    _s("QSTUDIO_REAP_ORPHANS", "core", "fail runs a dead process left queued (default on; with Redis the queue reaper handles them)"),
    _s("QSTUDIO_SEED_CATALOG", "core", "import the curated template/dataset catalog at start (default on)"),
    _s("QSTUDIO_SEEDS_DIR", "core", "where the curated catalog files are"),
    _s("QSTUDIO_SNIPPETS_DIR", "core", "where the built-in snippets are"),
    _s("QSTUDIO_TEMPLATES_DIR", "core", "where the workflow templates are"),
    _s("QSTUDIO_BUILD_FACTORY", "core", "python (default) or native (mypyc build, not release-ready: refused in production)"),
    _s("QSTUDIO_RECHARGE_INTERVAL", "core", "seconds between Batteries recharge ticks"),
    _s("QSTUDIO_RETENTION_INTERVAL", "core", "seconds between retention job passes (artifact policies, runs, logs, caches; retention.py)"),
    _s("QSTUDIO_TRASH_INTERVAL", "core", "seconds between Trash sweeps"),
    _s("QSTUDIO_TRASH_DAYS", "core", "days an item stays in the Trash before it is purged (default 30)"),
    _s("QSTUDIO_RETAIN_RUNS_DAYS", "core", "delete finished runs (and their stored results) older than this many days (default keep)"),
    _s("QSTUDIO_RETAIN_RUN_LOGS_DAYS", "core", "drop the event log of finished runs older than this many days (default keep)"),
    _s("QSTUDIO_RETAIN_CACHE_DAYS", "core", "delete result, stage and middleware cache rows older than this many days (default keep)"),
    _s("QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS", "core", "hours between Batteries ledger reconciliations (default 24)"),
    _s("QSTUDIO_INSTANCE_TICK", "core", "seconds between instance scheduler ticks"),
    _s("QSTUDIO_PLATFORM_LOOPS", "core", "off stops the background loops (tests; refused in production)"),
    # -- database ---------------------------------------------------------------------------------
    _s("QSTUDIO_DATABASE_URL", "database", "PostgreSQL URL (postgresql://user:pass@host:5432/db); without it SQLite", secret=True, production="required"),
    _s("DATABASE_URL", "database", "Railway's PostgreSQL variable; used when QSTUDIO_DATABASE_URL is not set (production)", secret=True),
    _s("QSTUDIO_DB", "database", "SQLite file (development only)", production="refused"),
    _s("QSTUDIO_MIGRATE_BACKUP_DIR", "database", "where `qstudio migrate` writes its pre-migrate backup (default: next to the SQLite file; PostgreSQL: the object store under backups/pre-migrate/)"),
    _s("QSTUDIO_MIGRATE_SKIP_BACKUP", "database", "operator override: the reason `qstudio migrate` may migrate when its backup failed (logged; unset: production refuses)"),
    # -- backups (Phase 2.5 M6; backup.py, docs/release/BACKUP_RESTORE.md) -------------------------
    _s("QSTUDIO_BACKUP", "backup", "off stops the scheduled backups (default on when a destination is set; refused in production)"),
    _s("QSTUDIO_BACKUP_KEY", "backup", "backup encryption key: 32 random bytes, base64, not QSTUDIO_SECRET_KEY (required in production on the scheduler)", secret=True, production="required"),
    _s("QSTUDIO_BACKUP_KEY_PREVIOUS", "backup", "older backup keys (comma list) still accepted for reading after a rotation", secret=True),
    _s("QSTUDIO_BACKUP_S3_ENDPOINT", "backup", "S3 endpoint of the backup bucket (a different bucket from QSTUDIO_S3_BUCKET; required in production on the scheduler)", production="required"),
    _s("QSTUDIO_BACKUP_S3_BUCKET", "backup", "the backup bucket; production refuses Studio's own bucket", production="required"),
    _s("QSTUDIO_BACKUP_S3_ACCESS_KEY", "backup", "backup bucket access key id", secret=True, production="required"),
    _s("QSTUDIO_BACKUP_S3_SECRET_KEY", "backup", "backup bucket secret access key", secret=True, production="required"),
    _s("QSTUDIO_BACKUP_S3_REGION", "backup", "backup bucket region (default us-east-1)"),
    _s("QSTUDIO_BACKUP_S3_ADDRESSING", "backup", "path (default) or virtual addressing for the backup bucket"),
    _s("QSTUDIO_BACKUP_DIR", "backup", "a local backup destination (development, or a laptop's second disk); refused in production", production="refused"),
    _s("QSTUDIO_BACKUP_PREFIX", "backup", "key prefix inside the backup destination (default qstudio-backups/)"),
    _s("QSTUDIO_BACKUP_OBJECT_PREFIXES", "backup", "object-store prefixes backed up (default blobs,results,compile,uploads)"),
    _s("QSTUDIO_BACKUP_INTERVAL_HOURS", "backup", "hours between scheduled backups (default 6: the RPO)"),
    _s("QSTUDIO_BACKUP_ALERT_HOURS", "backup", "alert when the last successful backup is older than this (default 8)"),
    _s("QSTUDIO_BACKUP_STARTUP_GRACE_MIN", "backup", "a fresh deploy with no successful backup yet: minutes before backup-stale fires (default 30; the first backup is taken at the scheduler's start)"),
    _s("QSTUDIO_BACKUP_KEEP_ALL_HOURS", "backup", "keep every backup this many hours (default 48)"),
    _s("QSTUDIO_BACKUP_KEEP_DAILY_DAYS", "backup", "then keep one backup a day for this many days (default 14)"),
    _s("QSTUDIO_BACKUP_KEEP_WEEKLY_WEEKS", "backup", "then keep one backup a week for this many weeks (default 8)"),
    # -- queue / cache ----------------------------------------------------------------------------
    _s("QSTUDIO_REDIS_URL", "queue", "Redis/Valkey URL of the run queues and the event bus", secret=True, production="required"),
    _s("REDIS_URL", "queue", "Railway's Redis variable; used when QSTUDIO_REDIS_URL is not set (production)", secret=True),
    _s("QSTUDIO_REDIS_MAX_CONNECTIONS", "queue", "connection pool size per process"),
    _s("QSTUDIO_EVENTS_STREAM", "queue", "Redis stream of the platform event bus"),
    _s("QSTUDIO_QUEUE_LEASE_S", "queue", "seconds a worker's run lease lasts without a heartbeat; an expired lease is reaped (default 120)"),
    _s("QSTUDIO_QUEUE_MAX_ATTEMPTS", "queue", "deliveries of one run before it is dead-lettered and failed (default 3)"),
    _s("QSTUDIO_QUEUE_REAP_INTERVAL", "queue", "seconds between the scheduler's passes of the queue reaper (default 15)"),
    _s("QSTUDIO_WORKER_DRAIN_S", "queue", "seconds a worker may finish the run in hand after SIGTERM before it hands it back (a simulator run is delivered again at once, a started hardware run failed); keep it under RAILWAY_DEPLOYMENT_DRAINING_SECONDS (default that less 10 s, else 20)"),
    _s("QSTUDIO_SCHEDULER_DRAIN_S", "core", "seconds the scheduler waits on SIGTERM for background-loop passes in progress before giving up its leader lock (default RAILWAY_DEPLOYMENT_DRAINING_SECONDS less 5 s, else 20)"),
    # -- object store -----------------------------------------------------------------------------
    _s("QSTUDIO_S3_ENDPOINT", "objects", "S3-compatible endpoint (Railway bucket: its ENDPOINT)", production="required"),
    _s("QSTUDIO_S3_BUCKET", "objects", "bucket for results, datasets and artifacts", production="required"),
    _s("QSTUDIO_S3_ACCESS_KEY", "objects", "bucket access key id", secret=True, production="required"),
    _s("QSTUDIO_S3_SECRET_KEY", "objects", "bucket secret access key", secret=True, production="required"),
    _s("QSTUDIO_S3_ADDRESSING", "objects", "path (default) or virtual (Railway buckets use virtual-hosted URLs)"),
    _s("QSTUDIO_S3_REGION", "objects", "bucket region (default us-east-1; Railway: auto)"),
    _s("QSTUDIO_S3_PUBLIC_URL", "objects", "public URL of Storage's S3 gateway"),
    _s("QSTUDIO_S3_SSE", "objects", "Storage: encrypt bucket objects at rest (on/off)"),
    _s("QSTUDIO_OBJECTS_DIR", "objects", "local object directory (development only)", production="refused"),
    _s("QSTUDIO_OBJECTS", "objects", "previous: keep the configured store when Storage is on"),
    _s("QSTUDIO_RESULT_INLINE_MAX", "objects", "results above this many bytes go to the object store"),
    _s("QSTUDIO_BLOB_CACHE", "objects", "local cache of dataset blobs"),
    # -- secrets ----------------------------------------------------------------------------------
    _s("QSTUDIO_SECRET_KEY", "secrets", "master key: 32 random bytes, base64 (seals secrets, signs derived tokens)", secret=True, production="required"),
    _s("QSTUDIO_SECRET_KEY_PREVIOUS", "secrets", "old master keys during a rotation (comma list)", secret=True),
    _s("QSTUDIO_WORKLOAD_SECRET", "secrets", "signs workload (instance/function) credentials; 32+ random characters", secret=True, production="required"),
    _s("QSTUDIO_WEBHOOK_SECRET", "runtime", "set by the platform in instance containers", secret=True),
    # -- auth -------------------------------------------------------------------------------------
    _s("QSTUDIO_AUTH", "auth", "off (laptop), dev (test accounts), oidc (generic OIDC: development only, not in this release for production) or supabase; production needs supabase", production="required"),
    _s("QSTUDIO_OIDC_ISSUER", "auth", "OIDC issuer URL; with QSTUDIO_AUTH=oidc (development only: generic OIDC is not in this release for production)"),
    _s("QSTUDIO_OIDC_AUDIENCE", "auth", "OIDC audience (client id) tokens must carry; with QSTUDIO_AUTH=oidc (development only)"),
    _s("QSTUDIO_SUPABASE_URL", "auth", "Supabase project URL (https://your-project-ref.supabase.co); with QSTUDIO_AUTH=supabase", production="required"),
    _s("QSTUDIO_SUPABASE_PUBLISHABLE_KEY", "auth", "Supabase publishable key (public by design; never the secret or service-role key)", production="required"),
    _s("QSTUDIO_GITHUB_CLIENT_ID", "auth", "GitHub OAuth App client id: with the next two, turns on optional Sign in with GitHub (all three or none)"),
    _s("QSTUDIO_GITHUB_CLIENT_SECRET", "auth", "GitHub OAuth App client secret (server side only)", secret=True),
    _s("QSTUDIO_GITHUB_REDIRECT_URI", "auth", "the OAuth App's callback URL, as the browser reaches it, e.g. http://localhost:3000/api/auth/github/callback; its origin is where people return to"),
    _s("QSTUDIO_AUTH_STATUS_TTL", "auth", "seconds an account's status is cached per process (default 5): a suspension takes effect within it"),
    _s("QSTUDIO_ACCOUNT_POLICY_INTERVAL", "auth", "seconds between passes that stop the runs of suspended accounts (default 10)"),
    _s("QSTUDIO_ADMIN_CONTRACT_PASSWORD", "auth", "the admin contract role's password, read only by `qstudio admin-contract enable-login` (24+ random characters)", secret=True),
    _s("QSTUDIO_PAT_DAYS", "auth", "days a CLI personal access token lasts (default 90, at most 365)"),
    _s("QSTUDIO_SOCIAL_PROVIDERS", "auth", "social sign-in buttons to show, e.g. google (each must be enabled in the Supabase project); empty: none"),
    _s("QSTUDIO_SIGNUP_ENABLED", "auth", "on (default) or off: whether new accounts may be created; production refuses on unless TERMS_URL and PRIVACY_URL are set"),
    _s("TERMS_URL", "auth", "the Terms of Service page (https); shown on sign-up, which records the person's consent"),
    _s("PRIVACY_URL", "auth", "the Privacy Policy page (https); shown on sign-up, which records the person's consent"),
    _s("QSTUDIO_E2E_SUPABASE_SERVICE_KEY", "auth", "the dev project's secret key, for the end-to-end test harness only (tests/e2e_supabase); never on a Studio service", secret=True, production="refused"),
    _s("QSTUDIO_SUPABASE_JWT_MODE", "auth", "asymmetric (default: verified locally with the project's JWKS) or legacy-hs256 (verified by the Auth server)"),
    _s("QSTUDIO_DEV_AUTH_SECRET", "auth", "signing secret of dev-mode tokens (development only)", secret=True, production="refused"),
    _s("QSTUDIO_ADMINS", "auth", "platform admins (comma-separated emails)"),
    # -- web --------------------------------------------------------------------------------------
    _s("QSTUDIO_PUBLIC_URL", "web", "the URL users open (https://studio.example.org)", production="required"),
    _s("QSTUDIO_API_PUBLIC_URL", "web", "where clients reach the API (default QSTUDIO_PUBLIC_URL + /api)"),
    _s("QSTUDIO_CORS_ORIGINS", "web", "allowed browser origins (comma list of https origins)", production="required"),
    _s("QSTUDIO_API_UPSTREAM", "web", "web service (Caddy): the API's private address, e.g. api.railway.internal:8080"),
    _s("QSTUDIO_SECURITY_SIGNOFF", "web", "public-URL lock (docs/SECURITY_SIGNOFF.md); untouched by cloud mode"),
    # -- email / errors ---------------------------------------------------------------------------
    _s("QSTUDIO_SMTP_URL", "email", "SMTP server for alarm emails (smtp://, smtps://, smtp+starttls://); alarm email is not in this release: refused in production", secret=True, production="refused"),
    _s("QSTUDIO_SMTP_FROM", "email", "sender address of alarm emails (development only, like QSTUDIO_SMTP_URL)", production="refused"),
    _s("QSTUDIO_SUPPORT_EMAIL", "email", "the support address users are told to write to (account suspended or scheduled for deletion; GET /health); the mailbox must exist before launch (docs: support@qauliumai.com)", production="optional"),
    _s("QSTUDIO_SECURITY_CONTACT_EMAIL", "email", "where security reports go (GET /health, the security docs); the mailbox must exist before launch (docs: security@qauliumai.com)", production="optional"),
    _s("QSTUDIO_ERROR_TRACKING_DSN", "errors", "error-tracking DSN; validated only: no SDK is wired in this release", secret=True, production="optional"),
    # -- instances (Phase 1.5 deployments) --------------------------------------------------------
    _s("QSTUDIO_INSTANCES_CONFIG", "instances", "instances config file (production: config/instances.production.yaml)"),
    _s("QSTUDIO_INSTANCES", "instances", "on or off: whether workflows can be deployed as instances (default on; production: off unless set, and on needs the railway driver; open it only after verify-deploy passes on staging)", production="optional"),
    _s("QSTUDIO_INSTANCES_DRIVER", "instances", "local-docker on a laptop; production: railway (with QSTUDIO_INSTANCES=on), local-docker refused"),
    _s("QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION", "instances", "previous: let production use the Docker socket; refused in production since Phase 2.5 (nothing there may use Docker)", production="refused"),
    _s("QSTUDIO_DOCKER_SOCKET_ACK", "instances", "previous companion of QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION (no effect since Phase 2.5)"),
    _s("QSTUDIO_CONTROL_URL", "instances", "where instance containers call the API back"),
    _s("QSTUDIO_INSTANCE_BASE", "instances", "base image of instance containers (local-docker)"),
    _s("QSTUDIO_INSTANCE_OTLP_ENDPOINT", "instances", "OTLP endpoint given to instances"),
    _s("QSTUDIO_TUNNEL_IMAGE", "instances", "cloudflared image (public-URL lock)"),
    _s("QSTUDIO_TUNNEL_ORIGIN", "instances", "tunnel origin (public-URL lock)"),
    _s("QSTUDIO_RAILWAY_TOKEN", "railway", "Railway token for the railway instances driver", secret=True),
    _s("QSTUDIO_RAILWAY_TOKEN_KIND", "railway", "auto, project or bearer"),
    _s("QSTUDIO_RAILWAY_PROJECT_ID", "railway", "Studio's Railway project"),
    _s("QSTUDIO_RAILWAY_ENVIRONMENT_ID", "railway", "Studio's Railway environment"),
    _s("QSTUDIO_RAILWAY_RUNTIME_IMAGE", "railway", "published instance runtime image (pinned)"),
    _s("QSTUDIO_RAILWAY_REGION", "railway", "region of instance services"),
    _s("QSTUDIO_RAILWAY_DEPLOY_TIMEOUT_S", "railway", "seconds to wait for an instance deployment"),
    _s("QSTUDIO_RAILWAY_MAX_BUNDLE_BYTES", "railway", "largest bundle passed as a variable"),
    # -- batteries, plans, marketplace --------------------------------------------------------------
    _s("QSTUDIO_BATTERIES", "platform", "off turns the Batteries ledger off (refused in production)"),
    _s("QSTUDIO_BATTERIES_CHARGE", "platform", "beta: whether metered usage is charged"),
    _s("QSTUDIO_BATTERIES_CONFIG", "platform", "Batteries config file"),
    _s("QSTUDIO_PLANS_CONFIG", "platform", "plans config file"),
    _s("QSTUDIO_MARKETPLACE_CONFIG", "platform", "marketplace config file"),
    # -- monitor ----------------------------------------------------------------------------------
    _s("OTEL_EXPORTER_OTLP_ENDPOINT", "monitor", "OTLP/HTTP endpoint of the API's own telemetry"),
    _s("QSTUDIO_API_URL", "monitor", "OTLP collector: the API's private URL for span ingest (deploy/railway/otel-collector.yaml)"),
    # -- operations alerts (Phase 2.5 M7; config/alerts.yaml, qstudio_api/ops.py) ---------------------------
    _s("QSTUDIO_ALERTS", "alerts", "off stops the scheduler's operations-alerts loop (default on; production refuses off unless QSTUDIO_ALLOW_NO_ALERTS=yes)"),
    _s("QSTUDIO_METRICS_URL", "alerts", "VictoriaMetrics URL that metrics alerts query (staging)"),
    _s("QSTUDIO_ALERTS_CONFIG", "alerts", "the alert catalogue (default config/alerts.yaml)"),
    _s("QSTUDIO_ALERT_EVAL_S", "alerts", "seconds between evaluations of the alert catalogue on the scheduler (default 60)"),
    _s("QSTUDIO_ALERT_WEBHOOK_URL", "alerts", "https URL that receives a signed JSON POST when an operations alert fires or resolves (Slack-compatible text field); required in production on the scheduler", production="required"),
    _s("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED", "alerts", "the outside checks the owner set up and saw working, comma list of uptime, health-keyword, tls, railway-usage, on-call-webhook, key-rotation (docs/release/OWNER_ACTIONS.md); verify-deploy warns about the others"),
    _s("QSTUDIO_ALLOW_NO_ALERTS", "alerts", "yes lets the scheduler start in production without QSTUDIO_ALERT_WEBHOOK_URL (staging and one-off use only: logged at start, a critical alert in /api/health, doctor --cloud and verify-deploy fail)"),
    _s("QSTUDIO_ALERT_WEBHOOK_SECRET", "alerts", "HMAC-SHA256 key that signs alert webhooks (X-Qstudio-Signature, as Monitor's alarm webhooks); at least 32 characters", secret=True),
    _s("QSTUDIO_ALERT_THRESHOLDS", "alerts", "per-alert threshold overrides, id=value comma list (e.g. queue-backlog=100,database-size=20)"),
    _s("QSTUDIO_KEY_ROTATED_ON", "alerts", "when each key or provider token was last rotated, NAME=YYYY-MM-DD comma list (alert key-rotation-due after 76 days)"),
    # -- real hardware (Phase 2.5 M3; config/hardware.yaml, qstudio_api/hardware.py) ----------------
    _s("QSTUDIO_HARDWARE_ENABLED", "hardware", "on/off: real-QPU runs at all (default on in development, off in staging and production); off: QPU backends are unavailable and every submission is refused"),
    _s("QSTUDIO_HARDWARE_KILL", "hardware", "on: the platform kill switch; new hardware runs are refused and running ones stop at their next provider job, which is cancelled (default off; also settable in the database with PUT /admin/hardware/kill-switch)"),
    _s("QSTUDIO_HARDWARE_CONFIG", "hardware", "the hardware caps file (default config/hardware.yaml): shots per job, jobs and QPU seconds per run, QPU seconds per user, org and platform per day, job timeout, retries"),
    _s("QSTUDIO_HARDWARE_RECONCILE_INTERVAL", "hardware", "seconds between passes of the provider-job reaper (default 300; it also runs at start)"),
    _s("QSTUDIO_LIVE_SMOKE_APPROVED", "hardware", "yes lets the owner's live IBM smoke test run (scripts/live_smoke_ibm.py; never on a service)", production="refused"),
    _s("QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS", "hardware", "the live smoke test's circuit cap; must be 1 (scripts/live_smoke_ibm.py)", production="refused"),
    _s("QSTUDIO_LIVE_SMOKE_MAX_SHOTS", "hardware", "the live smoke test's shot cap; at most 100 (scripts/live_smoke_ibm.py)", production="refused"),
    _s("QSTUDIO_LIVE_SMOKE_MAX_SECONDS", "hardware", "the live smoke test's QPU-second cap; at most 60 (scripts/live_smoke_ibm.py)", production="refused"),
    # -- limits -----------------------------------------------------------------------------------
    _s("QSTUDIO_QUEUE_CAP", "limits", "platform-wide cap on queued runs, overriding config/slo.yaml queue.cap (default 8, measured; off turns the cap off: never in production); 429 queue_full when full"),
    _s("QSTUDIO_SLO_CONFIG", "limits", "the service targets, queue cap and nominal load (default config/slo.yaml)"),
    _s("QSTUDIO_UPLOAD_MAX_MB", "limits", "largest dataset upload"),
    _s("QSTUDIO_UPLOAD_CHUNK_MB", "limits", "upload chunk size"),
    _s("QSTUDIO_TABLE_CACHE_MB", "limits", "dataset table cache"),
    _s("QSTUDIO_ZIP_MAX_BYTES", "limits", "zip bomb guard: total bytes"),
    _s("QSTUDIO_ZIP_MAX_ENTRIES", "limits", "zip bomb guard: entries"),
    _s("QSTUDIO_ZIP_MAX_ENTRY_BYTES", "limits", "zip bomb guard: bytes per entry"),
    _s("QSTUDIO_ZIP_MAX_RATIO", "limits", "zip bomb guard: compression ratio"),
    _s("QSTUDIO_HDF5_DATASET_MAX_BYTES", "limits", "largest HDF5 dataset read"),
    _s("QSTUDIO_IMAGE_MAX_PIXELS", "limits", "largest image read"),
    _s("QSTUDIO_JSON_ARRAY_MAX_BYTES", "limits", "largest JSON array read"),
    _s("QSTUDIO_DATASET_FETCH_MAX_BYTES", "limits", "largest subset imported from a link-out dataset's source"),
    _s("QSTUDIO_SWEEP_MAX_POINTS", "limits", "largest parameter sweep"),
    _s("QSTUDIO_MAX_SIM_QUBITS", "limits", "largest simulation (instances)"),
    # hardening.py (Phase 1.12 M4): body limits, rate limits, proxies, HSTS.
    _s("QSTUDIO_MAX_BODY_MB", "limits", "largest JSON request body (default 16)"),
    _s("QSTUDIO_MAX_UPLOAD_BODY_MB", "limits", "largest upload part or function bundle body (default 64)"),
    _s("QSTUDIO_RATE_LIMITS", "limits", "per-IP and per-principal rate limits (default on; off is refused in production)"),
    _s("QSTUDIO_RATE_LIMIT_STORE", "limits", "where rate-limit counters live: auto, redis or memory (production: auto or redis)"),
    _s("QSTUDIO_TRUSTED_PROXIES", "web", "proxies whose X-Forwarded-For is trusted (default: private ranges)"),
    _s("QSTUDIO_HSTS_MAX_AGE", "web", "Strict-Transport-Security max-age in production"),
    _s("QSTUDIO_CLAMD", "limits", "ClamAV daemon for upload scanning (development only: not in this release, refused in production)", production="refused"),
    # hardening.py, the edge and uvicorn (docs/release/HARDENING.md): per-class limits, timeouts, edge body caps.
    _s("QSTUDIO_RATE_LIMIT_AUTH", "limits", "sign-in limit, e.g. ip=30/60 (requests/seconds)"),
    _s("QSTUDIO_RATE_LIMIT_AUTH_FAILURES", "limits", "failed credentials per IP before 429, e.g. ip=60/300"),
    _s("QSTUDIO_RATE_LIMIT_CLI", "limits", "CLI sign-in starts and polls per IP (/cli/device), e.g. ip=60/60"),
    _s("QSTUDIO_RATE_LIMIT_RUNS", "limits", "run submissions, e.g. ip=600/60,principal=300/60"),
    _s("QSTUDIO_RATE_LIMIT_DEPLOY", "limits", "deploys, e.g. ip=120/60,principal=60/60"),
    _s("QSTUDIO_RATE_LIMIT_MULTIPHYSICS", "limits", "scenario validate/estimate and frame exports, e.g. ip=600/60,principal=300/60"),
    _s("QSTUDIO_HTTP_KEEPALIVE_S", "limits", "uvicorn keep-alive timeout in seconds (default 5)"),
    _s("QSTUDIO_HTTP_LIMIT_CONCURRENCY", "limits", "uvicorn: answer 503 above this many concurrent connections (default unlimited)"),
    _s("QSTUDIO_EDGE_MAX_BODY", "web", "web service (Caddy): largest body to /api, /i, /s (default 100MB)"),
    _s("QSTUDIO_EDGE_MAX_BODY_S3", "web", "web service (Caddy): largest body to /s3 (default 5GB)"),
    _s("QSTUDIO_EDGE_READ_BODY_TIMEOUT", "web", "web service (Caddy): time to read a request body (default 10m)"),
    _s("QSTUDIO_EDGE_TRUSTED_PROXIES", "web", "web service on Railway (Caddy): addresses whose X-Forwarded-For is believed (default private_ranges: Railway's edge)"),
    # -- engines ----------------------------------------------------------------------------------
    _s("QSTUDIO_MENOS_THREADS", "engines", "MENOS threads (default: the CPU quota)"),
    _s("QSTUDIO_PIPELINE", "engines", "how runs pass their stages: middleware (default: the Studio Middleware engine, stages S0–S9) or legacy (the Phase 1.9 pipeline code, kept as a revert path)"),
    _s("QSTUDIO_MIDDLEWARE_CONFIG", "engines", "the run policy file (default: config/middleware.yaml): each stage's mode (observe, warn, enforce), thresholds and cost weights"),
    _s("QSTUDIO_PROVENANCE_SIGNING_KEY", "secrets", "Ed25519 private key (base64 of the raw 32 bytes) that signs provenance bundles; without it bundles are labelled unsigned", secret=True),
    _s("QSTUDIO_PROVENANCE_SIGNING_KEY_ID", "secrets", "the id recorded with each signature (required with QSTUDIO_PROVENANCE_SIGNING_KEY)"),
    _s("QSTUDIO_PROVENANCE_VERIFY_KEYS", "secrets", "JSON map of key id to Ed25519 public key (base64): old bundles stay verifiable after a rotation"),
    _s("QSTUDIO_MENOS_MEMORY_MB", "engines", "MENOS memory budget"),
    _s("QSTUDIO_MENOS_TIME_BUDGET_S", "engines", "MENOS time budget"),
    _s("QSTUDIO_PYTKET_TIME_LIMIT_S", "engines", "pytket compile time limit"),
    _s("QSTUDIO_CALIBRATION_DEVICE", "engines", "Aer noise model device"),
    _s("QSTUDIO_NO_GOMP_PRELOAD", "engines", "skip the libgomp preload"),
    _s("QSTUDIO_NO_TLS_REEXEC", "engines", "skip the libgomp re-exec"),
    _s("QSTUDIO_IBM_FAKE_BACKEND", "dev", "IBM fake backend name (development only)", production="refused"),
    # -- code sandbox -----------------------------------------------------------------------------
    _s("QSTUDIO_SANDBOX", "dev", "code-import sandbox: auto (needs Docker) or off; production needs off", production="required"),
    _s("QSTUDIO_SANDBOX_IMAGE", "dev", "sandbox image"),
    _s("QSTUDIO_SANDBOX_MEMORY", "dev", "sandbox memory limit"),
    _s("QSTUDIO_SANDBOX_TIMEOUT", "dev", "sandbox time limit"),
    _s("QSTUDIO_CIRCUIT_VAR", "runtime", "set inside the sandbox container"),
    # -- set by the platform inside instance / function / job containers --------------------------
    _s("QSTUDIO_DEPLOYMENT", "runtime", "instance runtime: deployment id"),
    _s("QSTUDIO_INSTANCE_TOKEN", "runtime", "instance runtime: token to call the API", secret=True),
    _s("QSTUDIO_INSTANCE_BUNDLE", "runtime", "instance runtime: bundle path"),
    _s("QSTUDIO_INSTANCE_BUNDLE_B64", "runtime", "instance runtime: bundle (railway)"),
    _s("QSTUDIO_INSTANCE_BUNDLE_SHA256", "runtime", "instance runtime: bundle checksum"),
    _s("QSTUDIO_INSTANCE_VARIABLES", "runtime", "instance runtime: variable names"),
    _s("QSTUDIO_INSTANCE_VERSION", "runtime", "instance runtime: version"),
    _s("QSTUDIO_RAILWAY_DEPLOYMENT", "runtime", "instance runtime on Railway"),
    _s("QSTUDIO_JOB_RUN", "runtime", "Compute job runtime"),
    _s("QSTUDIO_JOB_ATTEMPT", "runtime", "Compute job runtime"),
    _s("QSTUDIO_TLS_PREVIOUS", "runtime", "TLS re-exec marker"),
    # -- CLI --------------------------------------------------------------------------------------
    _s("QSTUDIO_CLI_CONFIG", "cli", "where the CLI keeps its settings (URL, org; the token is in the OS keychain)"),
    _s("QSTUDIO_TOKEN", "cli", "the CLI's access token on a machine without a keychain (a personal access token); wins over a stored one", secret=True),
    _s("QSTUDIO_NO_BROWSER", "cli", "set: `qstudio login` prints the approval link instead of opening a browser"),
    _s("QSTUDIO_VERIFY_EMAIL", "cli", "`qstudio verify-deploy`: the email of an already-verified test account of the deployment (never a real person's)"),
    _s("QSTUDIO_VERIFY_PASSWORD", "cli", "`qstudio verify-deploy`: that test account's password (Supabase password sign-in)", secret=True),
    _s("QSTUDIO_VERIFY_TOKEN", "cli", "`qstudio verify-deploy`: an access token for the test account, instead of email and password", secret=True),
    _s("QSTUDIO_VERIFY_ADMIN_URL", "cli", "`qstudio verify-deploy`, optional admin step: the admin app's URL"),
    _s("QSTUDIO_VERIFY_ADMIN_TOKEN", "cli", "`qstudio verify-deploy`, optional admin step: a staff token for the admin app", secret=True),
    _s("QSTUDIO_VERIFY_ADMIN_LOOKUP", "cli", "`qstudio verify-deploy`, optional admin step: the admin app's account lookup path; {email} and {user_id} are filled in"),
    # -- providers (keys read by the API, the workers or the CLI; all optional) --------------------
    _s("QISKIT_IBM_TOKEN", "providers", "IBM Quantum token for the owner's own development use; production refuses it (each organization stores its own key as an org secret)", secret=True, production="refused"),
    _s("IBM_QUANTUM_API", "providers", "accepted as an alias of QISKIT_IBM_TOKEN (the name the IBM Quantum Platform shows the key under); refused in production", secret=True, production="refused"),
    _s("QISKIT_IBM_INSTANCE", "providers", "IBM Quantum instance (hub/group/project or CRN)"),
    _s("OTEL_SERVICE_NAME", "monitor", "OpenTelemetry service name (set per process by the platform)"),
    # -- laptop docker compose (read by docker-compose.yml, not by the backend) ---------------------
    _s("POSTGRES_PASSWORD", "compose", "password of the compose PostgreSQL (scripts/setup_env.py generates it)", secret=True),
    _s("REDIS_PASSWORD", "compose", "password of the compose Valkey (generated)", secret=True),
    _s("S3_ACCESS_KEY", "compose", "access key of the compose RustFS (generated)", secret=True),
    _s("S3_SECRET_KEY", "compose", "secret key of the compose RustFS (generated)", secret=True),
    _s("S3_SSE_MASTER_KEY", "compose", "RustFS master key for Storage encryption at rest (base64 of 32 bytes)", secret=True),
    _s("DOCKER_GID", "compose", "group id of the Docker socket (scripts/setup_env.py detects it; 0 on Docker Desktop)"),
    _s("QSTUDIO_WORKERS", "compose", "replicas of the compose sim worker service (default 2)"),
    _s("QSTUDIO_API_WORKERS", "compose", "uvicorn processes of the compose API (WEB_CONCURRENCY; default 1)"),
    _s("QSTUDIO_WORKER_THREADS", "compose", "OpenMP/MENOS threads per compose worker (default 1)"),
    _s("QSTUDIO_LOOP_WORKERS", "compose", "replicas of the compose loop worker (default 1)"),
    _s("QSTUDIO_SWEEP_WORKERS", "compose", "replicas of the compose sweep worker (default 1)"),
    _s("QSTUDIO_CUDA_ARCH", "compose", "GPU build argument of the optional CUDA image"),
    _s("QSTUDIO_SITE", "compose", "Caddy site address of the laptop web service (default :80)"),
    _s("QSTUDIO_OBSERVABILITY", "compose", "on starts the observability profile's stores (decision 4: off on a laptop)"),
    _s("COMPOSE_PROFILES", "compose", "docker compose profiles; observability turns the Monitor stores on"),
    _s("OTEL_TRACES_EXPORTER", "compose", "otlp or none (Caddy's and the services' trace export)"),
    _s("OTEL_METRIC_EXPORT_INTERVAL", "compose", "OTLP metric export interval in milliseconds"),
    _s("POSTGRES_PORT", "compose", "published PostgreSQL port on 127.0.0.1"),
    _s("REDIS_PORT", "compose", "published Valkey port on 127.0.0.1"),
    _s("S3_PORT", "compose", "published RustFS (S3) port on 127.0.0.1"),
    _s("METRICS_PORT", "compose", "published VictoriaMetrics port on 127.0.0.1"),
    _s("LOGS_PORT", "compose", "published VictoriaLogs port on 127.0.0.1"),
    # -- placeholders in .env.example that no code reads yet (kept so the file names them honestly) --
    *(
        _s(n, "unused", "placeholder: not read by any code yet", secret=n.endswith(("_KEY", "_TOKEN")))
        for n in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "AWS_BRAKET_REGION")
    ),
    # Hardware provider keys no code reads yet: refused in production all the same (the platform holds no shared
    # hardware credential; each organization brings its own, Phase 2.5 M3).
    *(
        _s(n, "unused", "placeholder: not read by any code yet; refused in production (no platform hardware key)", secret=True, production="refused")
        for n in ("IBM_QUANTUM_TOKEN", "AWS_BRAKET_ACCESS_KEY", "AWS_BRAKET_SECRET_KEY", "IONQ_API_KEY", "RIGETTI_API_KEY")
    ),
)

#: Documented defaults where the help text does not say "(default …)". Empty: unset (feature off or derived).
DEFAULTS: dict[str, str] = {
    "QSTUDIO_ENV": "development",
    "QSTUDIO_ROLE": "all",
    "RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "30",
    "WEB_CONCURRENCY": "1",
    "QSTUDIO_PORT": "8080",
    "QSTUDIO_RECHARGE_INTERVAL": "300",
    "QSTUDIO_RETENTION_INTERVAL": "3600",
    "QSTUDIO_TRASH_INTERVAL": "3600",
    "QSTUDIO_INSTANCE_TICK": "30",
    "QSTUDIO_PLATFORM_LOOPS": "on",
    "QSTUDIO_BUILD_FACTORY": "python",
    "QSTUDIO_DB": "~/.qstudio/runs.db",
    "QSTUDIO_REDIS_MAX_CONNECTIONS": "1024",
    "QSTUDIO_S3_ADDRESSING": "path",
    "QSTUDIO_AUTH": "off",
    "QSTUDIO_INSTANCES_CONFIG": "config/instances.yaml",
    "QSTUDIO_INSTANCES_DRIVER": "the instances file's driver (laptop local-docker)",
    "QSTUDIO_CONTROL_URL": "http://api:8000",
    "QSTUDIO_INSTANCE_BASE": "qstudio-api:dev",
    "QSTUDIO_TUNNEL_IMAGE": "cloudflare/cloudflared:2026.9.3",
    "QSTUDIO_RAILWAY_TOKEN_KIND": "auto",
    "QSTUDIO_BATTERIES": "on",
    "QSTUDIO_BATTERIES_CHARGE": "billing.charge in config/batteries.yaml (true)",
    "QSTUDIO_UPLOAD_MAX_MB": "20480",
    "QSTUDIO_UPLOAD_CHUNK_MB": "8",
    "QSTUDIO_TABLE_CACHE_MB": "512",
    "QSTUDIO_ZIP_MAX_BYTES": "4 GiB",
    "QSTUDIO_ZIP_MAX_ENTRIES": "20000",
    "QSTUDIO_ZIP_MAX_ENTRY_BYTES": "512 MiB",
    "QSTUDIO_ZIP_MAX_RATIO": "200",
    "QSTUDIO_IMAGE_MAX_PIXELS": "50000000",
    "QSTUDIO_JSON_ARRAY_MAX_BYTES": "256 MiB",
    "QSTUDIO_DATASET_FETCH_MAX_BYTES": "200 MB (200000000)",
    "QSTUDIO_RATE_LIMIT_STORE": "auto",
    "QSTUDIO_TRUSTED_PROXIES": "loopback and private ranges",
    "QSTUDIO_HSTS_MAX_AGE": "31536000",
    "QSTUDIO_RATE_LIMIT_AUTH": "ip=30/60",
    "QSTUDIO_RATE_LIMIT_AUTH_FAILURES": "ip=60/300",
    "QSTUDIO_RATE_LIMIT_CLI": "ip=60/60",
    "QSTUDIO_RATE_LIMIT_RUNS": "ip=600/60,principal=300/60",
    "QSTUDIO_RATE_LIMIT_DEPLOY": "ip=120/60,principal=60/60",
    "QSTUDIO_RATE_LIMIT_MULTIPHYSICS": "ip=600/60,principal=300/60",
    "QSTUDIO_SANDBOX": "auto",
    "QSTUDIO_SANDBOX_IMAGE": "qstudio-sandbox:latest",
    "QSTUDIO_SANDBOX_MEMORY": "512m",
    "QSTUDIO_SANDBOX_TIMEOUT": "20",
    "QSTUDIO_INSTANCE_BUNDLE": "/instance/bundle.json",
    "OTEL_TRACES_EXPORTER": "none",
}

_PY = ("api", "scheduler", "worker-sim", "worker-qpu")
#: Which processes read a group's variables. "laptop" is the single-machine compose stack; "instance" the
#: runtime containers the platform starts for deployed workflows and functions; "cli" the `qstudio` command.
GROUP_SERVICES: dict[str, tuple[str, ...]] = {
    "core": _PY, "database": (*_PY, "cli"), "queue": _PY, "objects": _PY, "secrets": _PY, "auth": ("api",),
    "web": ("api",), "email": ("api", "scheduler"), "errors": _PY, "instances": ("api", "scheduler"),
    "railway": ("api", "scheduler"), "platform": ("api", "scheduler"), "monitor": ("api", "scheduler"),
    "limits": ("api",), "engines": ("worker-sim", "worker-qpu", "api"), "hardware": ("api", "scheduler", "worker-qpu"), "dev": ("api",),
    "runtime": ("instance",), "kubernetes": ("api", "scheduler"), "cli": ("cli",), "host": _PY,
    "providers": ("worker-qpu", "api", "cli"), "compose": ("laptop",), "unused": (), "backup": ("scheduler", "cli"),
    "alerts": ("scheduler", "cli"),
}
#: Per-variable exceptions to GROUP_SERVICES.
SERVICES: dict[str, tuple[str, ...]] = {
    "PORT": (*_PY, "web"),
    # `qstudio migrate`: the api service's pre-deploy command on Railway, or an operator's CLI.
    "QSTUDIO_MIGRATE_BACKUP_DIR": ("api", "cli"),
    "QSTUDIO_MIGRATE_SKIP_BACKUP": ("api", "cli"),
    "QSTUDIO_API_UPSTREAM": ("web",),
    "QSTUDIO_EDGE_MAX_BODY": ("web",),
    "QSTUDIO_EDGE_MAX_BODY_S3": ("web",),
    "QSTUDIO_EDGE_READ_BODY_TIMEOUT": ("web",),
    "QSTUDIO_EDGE_TRUSTED_PROXIES": ("web",),
    "QSTUDIO_HSTS_MAX_AGE": ("api", "web"),
    "QSTUDIO_PORT": ("laptop",),
    "QSTUDIO_PUBLIC_PORT": ("laptop", "api"),
    "QSTUDIO_API_URL": ("otel-collector",),
    "QSTUDIO_METRICS_URL": ("api", "scheduler", "otel-collector"),
    "OTEL_EXPORTER_OTLP_ENDPOINT": (*_PY, "instance"),
    "OTEL_SERVICE_NAME": (*_PY, "instance"),
    "QSTUDIO_CLI_CONFIG": ("cli",),
    "QSTUDIO_SECRET_KEY": (*_PY, "cli"),
    "QSTUDIO_SECRET_KEY_PREVIOUS": (*_PY, "cli"),
    "QSTUDIO_ENV": (*_PY, "cli"),
    "QSTUDIO_WEBHOOK_SECRET": ("instance",),
    "QSTUDIO_SANDBOX": ("api",),
    "QSTUDIO_DOCKER_SOCKET_ACK": _PY,
    "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION": _PY,
    # /api/health reads it too (the critical alert alerts_not_delivered), so set it on the api as well when used.
    "QSTUDIO_ALLOW_NO_ALERTS": ("api", "scheduler", "cli"),
    "QSTUDIO_OUTSIDE_CHECKS_CONFIRMED": ("api",),
}

BY_NAME: dict[str, Setting] = {s.name: s for s in SETTINGS}

#: Values that appear in .env.example, the docs, the compose files or the test suites as examples or
#: placeholders. Production refuses any of them as a password, key or admin address.
EXAMPLE_VALUES = frozenset(
    {
        "changeme", "change-me", "password", "passw0rd", "secret", "example", "test", "check", "qstudio", "postgres",
        "admin", "minioadmin", "rustfsadmin", "redis", "valkey", "...", "xxx", "todo", "dev", "development",
    }
)
EXAMPLE_ADMINS = frozenset({"admin@example.com", "you@example.com"})
DOCKER_ACK = "accept-docker-socket-risk"
MIN_SECRET_LEN = 16


class SettingsError(RuntimeError):
    """Production refuses to start; the message lists every problem with its fix."""

    def __init__(self, problems: list[Problem], env_name: str = "production") -> None:
        self.problems = problems
        super().__init__(format_problems(problems, env_name))


@dataclass(frozen=True)
class Problem:
    name: str
    message: str
    fix: str
    severity: str = ERROR


def format_problems(problems: list[Problem], env_name: str = "production") -> str:
    errors = [p for p in problems if p.severity == ERROR]
    head = (
        f"Qaulium Studio refuses to start with QSTUDIO_ENV={env_name}: {len(errors)} setting(s) are missing or invalid."
        if errors
        else f"QSTUDIO_ENV={env_name}: {len(problems)} setting(s) to look at."
    )
    lines = [head]
    for p in problems:
        tag = "" if p.severity == ERROR else " (warning)"
        lines.append(f"  - {p.name}{tag}: {p.message}")
        lines.append(f"      fix: {p.fix}")
    lines.append("Every variable is described in docs/release/DEPLOY_TO_RAILWAY.md; check them with `qstudio doctor --cloud`.")
    return "\n".join(lines)


def _env_name(env: Mapping[str, str]) -> str:
    return (env.get("QSTUDIO_ENV") or "development").strip().lower() or "development"


def _get(env: Mapping[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _on(value: str) -> bool:
    return value.strip().lower() in ("1", "on", "true", "yes")


def apply_aliases(env: MutableMapping[str, str] | None = None) -> list[str]:
    """In production, fill QSTUDIO_DATABASE_URL / QSTUDIO_REDIS_URL from Railway's DATABASE_URL / REDIS_URL. Names filled."""
    e = qstudio_config.environ if env is None else env
    if _env_name(e) != "production":
        return []
    filled = []
    for ours, theirs in (("QSTUDIO_DATABASE_URL", "DATABASE_URL"), ("QSTUDIO_REDIS_URL", "REDIS_URL")):
        if not _get(e, ours) and _get(e, theirs):
            e[ours] = _get(e, theirs)
            filled.append(ours)
    return filled


# -- small validators ---------------------------------------------------------------------------------


def _host_is_local(host: str) -> bool:
    h = host.strip("[]").lower().rstrip(".")
    if h in ("localhost", "") or h.endswith((".localhost", ".local")):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified or ip.is_link_local


def _private_network_host(host: str) -> bool:
    """Railway's private network (WireGuard, per project and environment): ``<service>.railway.internal``."""
    return host.lower().rstrip(".").endswith(".railway.internal")


def _url_problem(value: str, *, https: bool = True, allow_private_http: bool = False, path_ok: bool = True) -> str | None:
    try:
        parts = urlsplit(value)
    except ValueError:
        return "is not a URL"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "must be an absolute http(s) URL"
    host = parts.hostname
    if _host_is_local(host):
        return f"points at {host}, a development address (localhost, loopback, .local)"
    if host.endswith(("example.com", "example.org", "example.net")):
        return f"is the documentation's example host {host}"
    if https and parts.scheme != "https" and not (allow_private_http and _private_network_host(host)):
        return "must use https:// (TLS)"
    if not path_ok and parts.path not in ("", "/"):
        return "must be an origin (scheme://host[:port]) without a path"
    return None


def _password_problem(password: str | None, what: str) -> str | None:
    if not password:
        return None
    if password.lower() in EXAMPLE_VALUES:
        return f"the {what} password is an example value from the docs"
    if len(password) < MIN_SECRET_LEN:
        return f"the {what} password is shorter than {MIN_SECRET_LEN} characters"
    return None


def decode_key(raw: str) -> bytes:
    """``QSTUDIO_SECRET_KEY`` as the vault reads it (base64, URL-safe or standard): 32 bytes, else ValueError."""
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except ValueError as exc:
        raise ValueError("is not valid base64") from exc
    if len(key) != 32:
        raise ValueError(f"decodes to {len(key)} bytes, not 32")
    return key


def alert_problems(e: Mapping[str, str], role: str) -> list[tuple[str, str, str, str]]:
    """Production rules for the operations alerts (M7; owner decision 1, Phase 2.5).

    The processes that deliver alerts (roles ``all`` and ``scheduler``) refuse to start without
    ``QSTUDIO_ALERT_WEBHOOK_URL`` (or with ``QSTUDIO_ALERTS=off``): an alert nobody receives is no alert.
    ``QSTUDIO_ALLOW_NO_ALERTS=yes`` lets them start anyway, for staging and one-off use only: a warning here (logged
    at start), a critical alert in ``/api/health`` (``ops.delivery_health``), and a failure in ``qstudio doctor
    --cloud`` and ``qstudio verify-deploy``."""
    out: list[tuple[str, str, str, str]] = []
    url = _get(e, "QSTUDIO_ALERT_WEBHOOK_URL")
    allow_raw = _get(e, "QSTUDIO_ALLOW_NO_ALERTS")
    allow = allow_raw.lower() == "yes"
    if allow_raw and not allow:
        out.append(("QSTUDIO_ALLOW_NO_ALERTS", f"is {allow_raw!r}: the only accepted value is yes", "Remove it, or set it to yes (staging and one-off use only).", ERROR))
    if url and (msg := _url_problem(url, https=True)):
        out.append(("QSTUDIO_ALERT_WEBHOOK_URL", msg, "Use the https URL of the on-call channel's incoming webhook.", ERROR))
    if url and len(_get(e, "QSTUDIO_ALERT_WEBHOOK_SECRET")) < 32:
        out.append(("QSTUDIO_ALERT_WEBHOOK_SECRET", "is missing or shorter than 32 characters: the receiver cannot tell our alerts from forged ones", 'Generate one: python -c "import secrets; print(secrets.token_urlsafe(48))"', WARNING))
    if allow:
        out.append(("QSTUDIO_ALLOW_NO_ALERTS", "is yes: operations alerts may reach nobody (staging and one-off use only); /api/health shows the critical alert alerts_not_delivered and doctor --cloud and verify-deploy fail",
                    "Set QSTUDIO_ALERT_WEBHOOK_URL (and QSTUDIO_ALERT_WEBHOOK_SECRET) on the scheduler, then remove QSTUDIO_ALLOW_NO_ALERTS.", WARNING))
    elif role in ("all", "scheduler"):
        if (_get(e, "QSTUDIO_ALERTS") or "on").lower() in ("0", "off", "false", "no"):
            out.append(("QSTUDIO_ALERTS", "is off: no operations alert is evaluated (backups, queue, spend, ledger)", "Remove QSTUDIO_ALERTS (or, for staging or one-off use only, set QSTUDIO_ALLOW_NO_ALERTS=yes).", ERROR))
        elif not url:
            out.append(("QSTUDIO_ALERT_WEBHOOK_URL", "is not set: operations alerts would only be written to the logs (event=alert.firing), nobody would be told",
                        "Set the on-call channel's incoming webhook (https) and QSTUDIO_ALERT_WEBHOOK_SECRET (CLOUD_CONFIG_CHECKLIST.md §14); for staging or one-off use only, QSTUDIO_ALLOW_NO_ALERTS=yes.", ERROR))
    raw = _get(e, "QSTUDIO_ALERT_THRESHOLDS")
    if raw:
        from .ops import overrides

        try:
            overrides({"QSTUDIO_ALERT_THRESHOLDS": raw})
        except ValueError as exc:
            out.append(("QSTUDIO_ALERT_THRESHOLDS", str(exc).split(": ", 1)[-1], "Write id=number pairs separated by commas, ids from config/alerts.yaml.", ERROR))
    raw = _get(e, "QSTUDIO_OUTSIDE_CHECKS_CONFIRMED")
    if raw:
        from .ops import OUTSIDE_CHECKS, outside_checks

        if unknown := outside_checks({"QSTUDIO_OUTSIDE_CHECKS_CONFIRMED": raw})["unknown"]:
            out.append(("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED", f"names unknown check(s): {', '.join(unknown)}", f"Use ids from docs/release/OWNER_ACTIONS.md: {', '.join(OUTSIDE_CHECKS)}.", WARNING))
    raw = _get(e, "QSTUDIO_KEY_ROTATED_ON")
    if raw:
        from .ops import rotation_dates

        try:
            rotation_dates({"QSTUDIO_KEY_ROTATED_ON": raw})
        except ValueError:
            out.append(("QSTUDIO_KEY_ROTATED_ON", f"is not NAME=YYYY-MM-DD pairs: {raw[:80]!r}", "Write e.g. QSTUDIO_SECRET_KEY=2026-11-01,QSTUDIO_BACKUP_KEY=2026-11-01.", ERROR))
    return out


def backup_problems(e: Mapping[str, str]) -> list[tuple[str, str, str]]:
    """Production rules for the scheduled backups: a key, a separate bucket, a sane schedule (M6)."""
    gen_key = 'python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"'
    out: list[tuple[str, str, str]] = []
    if (_get(e, "QSTUDIO_BACKUP") or "on").lower() in ("0", "off", "false", "no"):
        out.append(("QSTUDIO_BACKUP", "is off: production takes scheduled backups (RPO 6 h)", "Remove QSTUDIO_BACKUP."))
    key = _get(e, "QSTUDIO_BACKUP_KEY")
    if not key:
        out.append(("QSTUDIO_BACKUP_KEY", "is not set: backups are encrypted and production takes them", f"Generate one and keep it in the password manager: {gen_key}"))
    elif msg := key_strength_problem(key):
        out.append(("QSTUDIO_BACKUP_KEY", msg, f"Generate 32 random bytes: {gen_key}"))
    elif key == _get(e, "QSTUDIO_SECRET_KEY"):
        out.append(("QSTUDIO_BACKUP_KEY", "equals QSTUDIO_SECRET_KEY", f"Use a separate key, so the application key alone does not open a backup: {gen_key}"))
    for prev in (p.strip() for p in _get(e, "QSTUDIO_BACKUP_KEY_PREVIOUS").split(",") if p.strip()):
        if msg := key_strength_problem(prev):
            out.append(("QSTUDIO_BACKUP_KEY_PREVIOUS", f"one of its keys {msg}", "List only old QSTUDIO_BACKUP_KEY values."))
    for n in ("QSTUDIO_BACKUP_S3_ENDPOINT", "QSTUDIO_BACKUP_S3_BUCKET", "QSTUDIO_BACKUP_S3_ACCESS_KEY", "QSTUDIO_BACKUP_S3_SECRET_KEY"):
        if not _get(e, n):
            out.append((n, "is not set: production backs up to a separate bucket", "Create a bucket at a second provider (or at least a second bucket) and set its QSTUDIO_BACKUP_S3_* variables (CLOUD_CONFIG_CHECKLIST.md)."))
    ep = _get(e, "QSTUDIO_BACKUP_S3_ENDPOINT")
    if ep and (msg := _url_problem(ep, https=True, allow_private_http=True)):
        out.append(("QSTUDIO_BACKUP_S3_ENDPOINT", msg, "Use the backup bucket's https endpoint."))
    from .backup import same_bucket_problem

    if msg := same_bucket_problem(dict(e)):
        out.append(("QSTUDIO_BACKUP_S3_BUCKET", msg, "Use a different bucket, preferably at another provider."))
    ak = _get(e, "QSTUDIO_BACKUP_S3_ACCESS_KEY")
    if ak and ak == _get(e, "QSTUDIO_S3_ACCESS_KEY"):
        out.append(("QSTUDIO_BACKUP_S3_ACCESS_KEY", "is Studio's own bucket key: one leaked key could delete both the data and its backups", "Give the backup bucket its own credentials."))
    if _get(e, "QSTUDIO_BACKUP_DIR"):
        out.append(("QSTUDIO_BACKUP_DIR", "is set: a local backup directory is development-only", "Remove it; production backs up to QSTUDIO_BACKUP_S3_BUCKET."))
    for n, hi in (("QSTUDIO_BACKUP_INTERVAL_HOURS", 6.0), ("QSTUDIO_BACKUP_ALERT_HOURS", 24.0)):
        v = _get(e, n)
        if v:
            try:
                f = float(v)
            except ValueError:
                out.append((n, f"is {v!r}, not a number of hours", "Set a number of hours, or leave it unset."))
                continue
            if not 0 < f <= hi:
                out.append((n, f"is {v}: production keeps it above 0 and at most {hi:g} (RPO 6 h, alert after 8 h)", f"Set at most {hi:g}, or leave it unset."))
    return out


def key_strength_problem(raw: str) -> str | None:
    """Format and strength of a 32-byte base64 key (a random key has ~28 distinct byte values)."""
    try:
        key = decode_key(raw)
    except ValueError as exc:
        return str(exc)
    if raw.lower() in EXAMPLE_VALUES or len(set(key)) < 16:
        return "is not random (too few distinct bytes: an example or hand-made value)"
    return None


def _yaml(path: Path) -> dict[str, Any]:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _repo_file(rel: str) -> Path | None:
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / rel).exists():
            return base / rel
    return None


# -- the rules --------------------------------------------------------------------------------------


def validate(env: Mapping[str, str] | None = None, *, role: str = "api") -> list[Problem]:
    """Every problem with these settings for their ``QSTUDIO_ENV`` (none in development)."""
    e: dict[str, str] = dict(qstudio_config.environ if env is None else env)
    apply_aliases(e)
    name = _env_name(e)
    if name not in ("development", "staging", "production"):
        return [Problem("QSTUDIO_ENV", f"is {name!r}", "Set QSTUDIO_ENV to development, staging or production.")]
    if name == "development":
        return []
    out = _production_rules(e, role)
    if name == "staging":
        out = [Problem(p.name, p.message, p.fix, WARNING) for p in out]
    return out


def _production_rules(e: dict[str, str], role: str) -> list[Problem]:
    out: list[Problem] = []

    def bad(n: str, message: str, fix: str, severity: str = ERROR) -> None:
        out.append(Problem(n, message, fix, severity))

    gen_key = 'python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"'
    gen_secret = 'python -c "import secrets; print(secrets.token_urlsafe(48))"'

    # role, port, draining
    r = _get(e, "QSTUDIO_ROLE") or "all"
    if r not in ROLES:
        bad("QSTUDIO_ROLE", f"is {r!r}", f"Set one of {', '.join(ROLES)}.")
    for n, lo, hi in (("PORT", 1, 65535), ("RAILWAY_DEPLOYMENT_DRAINING_SECONDS", 0, 3600), ("QSTUDIO_WORKER_DRAIN_S", 0, 3600), ("QSTUDIO_SCHEDULER_DRAIN_S", 0, 3600)):
        v = _get(e, n)
        if v and (not v.isdigit() or not lo <= int(v) <= hi):
            bad(n, f"is {v!r}, not a whole number from {lo} to {hi}", f"Set {n} to a number from {lo} to {hi}, or leave it unset.")

    # Draining (Phase 2.5 M5): a drain time at or past the platform's window means the platform kills the process
    # before the run in hand is handed back; it then waits for its lease to expire instead.
    window = _get(e, "RAILWAY_DEPLOYMENT_DRAINING_SECONDS")
    for n in ("QSTUDIO_WORKER_DRAIN_S", "QSTUDIO_SCHEDULER_DRAIN_S"):
        v = _get(e, n)
        if v and v.isdigit() and window and window.isdigit() and int(v) >= int(window):
            bad(n, f"is {v} s, not under RAILWAY_DEPLOYMENT_DRAINING_SECONDS ({window} s)", f"Set {n} a few seconds under the service's drainingSeconds, or leave it unset (the default is).", WARNING)

    # database
    db = _get(e, "QSTUDIO_DATABASE_URL")
    if not db:
        bad("QSTUDIO_DATABASE_URL", "is not set (production refuses SQLite)", "Set QSTUDIO_DATABASE_URL=${{Postgres.DATABASE_URL}} (Railway reference) or a postgresql:// URL.")
    else:
        p = urlsplit(db)
        if p.scheme not in ("postgresql", "postgres"):
            bad("QSTUDIO_DATABASE_URL", f"has scheme {p.scheme or '(none)'!r}; production needs PostgreSQL", "Use a postgresql://user:password@host:5432/db URL.")
        elif not p.hostname:
            bad("QSTUDIO_DATABASE_URL", "has no host", "Use a postgresql://user:password@host:5432/db URL.")
        elif msg := _password_problem(p.password, "database"):
            bad("QSTUDIO_DATABASE_URL", msg, "Use the generated password of the managed PostgreSQL (Railway: ${{Postgres.DATABASE_URL}}).")
    if _get(e, "QSTUDIO_DB"):
        bad("QSTUDIO_DB", "is set: a SQLite file is development-only (an ephemeral filesystem loses it on redeploy)", "Remove QSTUDIO_DB; use QSTUDIO_DATABASE_URL.")

    # queue / cache
    rd = _get(e, "QSTUDIO_REDIS_URL")
    if not rd:
        bad("QSTUDIO_REDIS_URL", "is not set: production runs execute on worker services through the queue", "Set QSTUDIO_REDIS_URL=${{Redis.REDIS_URL}} (Railway reference) or a redis:// URL.")
    else:
        p = urlsplit(rd)
        if p.scheme not in ("redis", "rediss"):
            bad("QSTUDIO_REDIS_URL", f"has scheme {p.scheme or '(none)'!r}", "Use a redis:// or rediss:// URL.")
        elif msg := _password_problem(p.password, "Redis"):
            bad("QSTUDIO_REDIS_URL", msg, "Use the generated password of the managed Redis (Railway: ${{Redis.REDIS_URL}}).")
        elif not p.password:
            bad("QSTUDIO_REDIS_URL", "has no password", "Use a Redis that requires a password (Railway's does).", WARNING)

    # object store
    for n in ("QSTUDIO_S3_ENDPOINT", "QSTUDIO_S3_BUCKET", "QSTUDIO_S3_ACCESS_KEY", "QSTUDIO_S3_SECRET_KEY"):
        if not _get(e, n):
            bad(n, "is not set (production refuses the local object directory)", "Set it from the bucket's credentials (Railway bucket: ENDPOINT, BUCKET, ACCESS_KEY_ID, SECRET_ACCESS_KEY).")
    ep = _get(e, "QSTUDIO_S3_ENDPOINT")
    if ep and (msg := _url_problem(ep, https=True, allow_private_http=True)):
        bad("QSTUDIO_S3_ENDPOINT", msg, "Use the bucket's https endpoint (Railway: ${{bucket.ENDPOINT}}).")
    sk = _get(e, "QSTUDIO_S3_SECRET_KEY")
    if sk and (sk.lower() in EXAMPLE_VALUES or len(sk) < MIN_SECRET_LEN):
        bad("QSTUDIO_S3_SECRET_KEY", "is an example or a short value", "Use the bucket's generated secret access key.")
    if (_get(e, "QSTUDIO_S3_ADDRESSING") or "path").lower() not in ("path", "virtual", "auto"):
        bad("QSTUDIO_S3_ADDRESSING", f"is {_get(e, 'QSTUDIO_S3_ADDRESSING')!r}", "Set path or virtual (Railway buckets: virtual).")
    if _get(e, "QSTUDIO_OBJECTS_DIR"):
        bad("QSTUDIO_OBJECTS_DIR", "is set: the local object store is development-only", "Remove QSTUDIO_OBJECTS_DIR; set the QSTUDIO_S3_* variables.")

    # keys
    key = _get(e, "QSTUDIO_SECRET_KEY")
    if not key:
        bad("QSTUDIO_SECRET_KEY", "is not set (secrets would be disabled and derived tokens fall back to per-database values)", f"Generate one: {gen_key}")
    elif msg := key_strength_problem(key):
        bad("QSTUDIO_SECRET_KEY", msg, f"Generate 32 random bytes: {gen_key}")
    for prev in (p.strip() for p in _get(e, "QSTUDIO_SECRET_KEY_PREVIOUS").split(",") if p.strip()):
        if msg := key_strength_problem(prev):
            bad("QSTUDIO_SECRET_KEY_PREVIOUS", f"one of its keys {msg}", "List only the old QSTUDIO_SECRET_KEY values (docs/deploy/operators/secret-key-rotation.md).")
    wl = _get(e, "QSTUDIO_WORKLOAD_SECRET")
    if not wl:
        bad("QSTUDIO_WORKLOAD_SECRET", "is not set (production does not fall back to a per-database secret)", f"Generate one: {gen_secret}")
    elif wl.lower() in EXAMPLE_VALUES or len(wl) < 32 or len(set(wl)) < 12:
        bad("QSTUDIO_WORKLOAD_SECRET", "is weak (shorter than 32 characters, or an example)", f"Generate one: {gen_secret}")
    elif key and wl == key:
        bad("QSTUDIO_WORKLOAD_SECRET", "equals QSTUDIO_SECRET_KEY", f"Use a separate random value: {gen_secret}")

    # auth: production signs in through hosted Supabase only (Phase 2.2; generic OIDC is Closed in Phase 2.5).
    auth = (_get(e, "QSTUDIO_AUTH") or "off").lower()
    if auth == "oidc":
        bad("QSTUDIO_AUTH", "is 'oidc': generic OIDC sign-in is not in this release for production (it stays for development)", "Set QSTUDIO_AUTH=supabase with QSTUDIO_SUPABASE_URL and QSTUDIO_SUPABASE_PUBLISHABLE_KEY (docs/release/CLOUD_CONFIG_CHECKLIST.md).")
    elif auth != "supabase":
        bad("QSTUDIO_AUTH", f"is {auth!r}: off (single local user) and dev (self-made test accounts) are development modes", "Set QSTUDIO_AUTH=supabase with QSTUDIO_SUPABASE_URL and QSTUDIO_SUPABASE_PUBLISHABLE_KEY.")
    if auth == "supabase":
        sb_url = _get(e, "QSTUDIO_SUPABASE_URL")
        if not sb_url:
            bad("QSTUDIO_SUPABASE_URL", "is not set", "Set the project URL from the Supabase dashboard (https://your-project-ref.supabase.co).")
        elif msg := _url_problem(sb_url, https=True, allow_private_http=True):
            bad("QSTUDIO_SUPABASE_URL", msg, "Use the project's https URL (https://your-project-ref.supabase.co); only a stand-in on Railway's private network may use http://<service>.railway.internal.")
        pk = _get(e, "QSTUDIO_SUPABASE_PUBLISHABLE_KEY")
        if not pk:
            bad("QSTUDIO_SUPABASE_PUBLISHABLE_KEY", "is not set", "Set the project's publishable key (Project Settings → API Keys).")
        elif looks_like_service_key(pk):
            bad("QSTUDIO_SUPABASE_PUBLISHABLE_KEY", "is a secret (service-role) key", "Use the publishable key; the secret key must never reach Studio.")
        from .legal import SOCIAL_PROVIDERS, signup_problems

        unknown = [p for p in _get(e, "QSTUDIO_SOCIAL_PROVIDERS").lower().split(",") if p.strip() and p.strip() not in SOCIAL_PROVIDERS]
        if unknown:
            bad("QSTUDIO_SOCIAL_PROVIDERS", f"names unknown providers: {', '.join(p.strip() for p in unknown)}", f"Use only {', '.join(sorted(SOCIAL_PROVIDERS))}, each enabled in the Supabase project.")
        for name, message, fix in signup_problems(e):
            bad(name, message, fix)
        if (_get(e, "QSTUDIO_SUPABASE_JWT_MODE") or "asymmetric").lower() not in ("asymmetric", "legacy-hs256"):
            bad("QSTUDIO_SUPABASE_JWT_MODE", f"is {_get(e, 'QSTUDIO_SUPABASE_JWT_MODE')!r}", "Set asymmetric (recommended) or legacy-hs256.")
    for n in SERVICE_KEY_SETTINGS:
        if _get(e, n):
            bad(n, "is set: the Supabase service-role key must never exist in Studio's runtime", f"Remove {n} from this service; only the admin app (server side) and the e2e test harness hold it.")
    if _get(e, "QSTUDIO_DEV_AUTH_SECRET"):
        bad("QSTUDIO_DEV_AUTH_SECRET", "is set: dev-mode token signing is development-only", "Remove QSTUDIO_DEV_AUTH_SECRET.")
    admins = [a.strip().lower() for a in _get(e, "QSTUDIO_ADMINS").split(",") if a.strip()]
    if any(a in EXAMPLE_ADMINS or a.endswith(("@example.com", "@example.org")) for a in admins):
        bad("QSTUDIO_ADMINS", "contains the example address from .env.example", "List the real admins' emails (as their identity provider sends them), or leave it empty.")

    # billing: no payment provider is integrated, so prices stay labelled beta and no money is charged
    # (Phase 2.5, answer Q9). Batteries are still spent; turning beta off would claim real prices.
    try:
        from .batteries import config as battery_config

        billing = battery_config().batteries.get("billing") or {}
    except Exception:  # noqa: BLE001 - the config's own loader reports a broken file
        billing = {}
    if billing.get("beta") is False:
        bad(
            "config/batteries.yaml billing.beta",
            "is false (real prices), but no payment provider is integrated in this release",
            "Keep billing.beta: true. Real prices need a payment provider and the owner's decision first.",
        )

    # web
    pub = _get(e, "QSTUDIO_PUBLIC_URL")
    if not pub:
        bad("QSTUDIO_PUBLIC_URL", "is not set", "Set the https URL users open, e.g. https://studio.your-domain.")
    elif msg := _url_problem(pub, https=True):
        bad("QSTUDIO_PUBLIC_URL", msg, "Set the https URL users open, e.g. https://studio.your-domain.")
    api_pub = _get(e, "QSTUDIO_API_PUBLIC_URL")
    if api_pub and (msg := _url_problem(api_pub, https=True)):
        bad("QSTUDIO_API_PUBLIC_URL", msg, "Leave it unset (QSTUDIO_PUBLIC_URL + /api) or set the API's https URL.")
    origins = [o.strip() for o in _get(e, "QSTUDIO_CORS_ORIGINS").split(",") if o.strip()]
    if not origins:
        bad("QSTUDIO_CORS_ORIGINS", "is not set (the default is http://localhost:3000)", "Set it to QSTUDIO_PUBLIC_URL's origin, e.g. https://studio.your-domain.")
    for o in origins:
        if o == "*":
            bad("QSTUDIO_CORS_ORIGINS", "contains '*'", "List the exact https origins.")
        elif msg := _url_problem(o, https=True, path_ok=False):
            bad("QSTUDIO_CORS_ORIGINS", f"{o!r} {msg}", "List the exact https origins, e.g. https://studio.your-domain.")

    # backups (Phase 2.5 M6): the process that runs the loops takes them, so the destination and key live there.
    if role in ("all", "scheduler"):
        out += [Problem(n, m, f) for n, m, f in backup_problems(e)]
    # operations alerts (Phase 2.5 M7): evaluated on the scheduler; delivered to a webhook.
    out += [Problem(n, m, f, sev) for n, m, f, sev in alert_problems(e, role)]

    # alarm email (Closed in Phase 2.5: untested), error tracking (optional, not wired)
    for n in ("QSTUDIO_SMTP_URL", "QSTUDIO_SMTP_FROM"):
        if _get(e, n):
            bad(n, "is set: alarm email is not in this release (Monitor's email action is untested)", f"Remove {n}; alarms reach people through signed webhooks.")
    for name, what in (("QSTUDIO_SUPPORT_EMAIL", "support"), ("QSTUDIO_SECURITY_CONTACT_EMAIL", "security")):
        value = _get(e, name)
        if not value:
            bad(name, f"is not set: no {what} address is shown", f"Set the {what} mailbox (it must exist before launch), e.g. {what}@qauliumai.com.", WARNING)
        elif not _EMAIL.fullmatch(value):
            bad(name, "is not an email address", f"Set one address, e.g. {what}@qauliumai.com.")
    dsn = _get(e, "QSTUDIO_ERROR_TRACKING_DSN")
    if dsn:
        if msg := _url_problem(dsn, https=True):
            bad("QSTUDIO_ERROR_TRACKING_DSN", msg, "Use the provider's https DSN, or leave it unset.")
        else:
            bad("QSTUDIO_ERROR_TRACKING_DSN", "is set but no error-tracking SDK is wired in this release (JSON logs only; NOT_COVERED_REGISTER)", "Nothing to do now; errors are in the JSON logs on stdout.", WARNING)

    # Docker socket: nothing in production may use it (Phase 2.5: the services that need it are Closed there).
    if _get(e, "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION"):
        bad(
            "QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION",
            "is set: production never uses the Docker socket (it gives the API control of the host; Railway has none)",
            "Remove it (and QSTUDIO_DOCKER_SOCKET_ACK). Instances use the railway driver; Compute, Databases, Functions and the code sandbox are not in this release for production.",
        )
    out.extend(_instances_rules(e))

    # real hardware: the platform holds no shared provider key (each organization brings its own), and the
    # owner's live smoke test never runs on a service (Phase 2.5 M3, MON-1)
    from .hardware import PLATFORM_KEY_NAMES

    for n in PLATFORM_KEY_NAMES:
        if _get(e, n):
            bad(n, "is set: a hardware provider key in the platform's environment would let any organization spend it", f"Remove {n}; each organization stores its own key as an org secret (Settings, Secrets).")
    for n in ("QSTUDIO_LIVE_SMOKE_APPROVED", "QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS", "QSTUDIO_LIVE_SMOKE_MAX_SHOTS", "QSTUDIO_LIVE_SMOKE_MAX_SECONDS"):
        if _get(e, n):
            bad(n, "is set: the live IBM smoke test is the owner's, run by hand on a laptop", f"Remove {n}.")
    from .hardware import _path as hardware_path, validate as validate_hardware

    try:
        hpath = Path(_get(e, "QSTUDIO_HARDWARE_CONFIG")) if _get(e, "QSTUDIO_HARDWARE_CONFIG") else hardware_path()
        hproblems = validate_hardware(_yaml(hpath))
    except (OSError, RuntimeError) as exc:
        hproblems = [str(exc)]
    for p in hproblems:
        bad("QSTUDIO_HARDWARE_CONFIG", f"the hardware caps file is invalid: {p}", "Fix config/hardware.yaml (or the file QSTUDIO_HARDWARE_CONFIG names).")

    # dev-only switches
    if _get(e, "QSTUDIO_IBM_FAKE_BACKEND"):
        bad("QSTUDIO_IBM_FAKE_BACKEND", "is set: IBM runs would use a fake (simulated) device", "Remove it.")
    sandbox = (_get(e, "QSTUDIO_SANDBOX") or "").lower()
    if sandbox not in ("off", "0", "false"):
        bad("QSTUDIO_SANDBOX", f"is {sandbox or 'unset (auto)'!r}: the code-import sandbox (it needs Docker) is not in this release for production", "Set QSTUDIO_SANDBOX=off (code import parses source and never runs it; the sandbox answers 404 not_in_this_release).")
    out.extend(_closed_and_safety_rules(e))
    if _get(e, "QSTUDIO_LOG_JSON") and not _on(_get(e, "QSTUDIO_LOG_JSON")):
        bad("QSTUDIO_LOG_JSON", "turns JSON logs off", "Leave it unset (JSON is the production default).", WARNING)
    return out


def _instances_rules(e: dict[str, str]) -> list[Problem]:
    """Deploying workflows as instances is not part of the desktop edition: the switch is refused."""
    flag = _get(e, "QSTUDIO_INSTANCES").lower()
    if flag in ("1", "on", "true", "yes"):
        return [Problem("QSTUDIO_INSTANCES", "is on: deploying workflows is not part of this edition", "Remove it.")]
    return []


def _closed_and_safety_rules(e: dict[str, str]) -> list[Problem]:
    """Phase 2.5: switches of Closed features, and switches that would silently turn a safeguard off."""
    out: list[Problem] = []

    def bad(n: str, message: str, fix: str) -> None:
        out.append(Problem(n, message, fix))

    # Closed features (not in this release for production; the code stays for development).
    if _get(e, "QSTUDIO_CLAMD"):
        bad("QSTUDIO_CLAMD", "is set: ClamAV upload scanning is not in this release (untested in both profiles)", "Remove it; uploads get the built-in checks (docs/release/NOT_COVERED_REGISTER.md).")
    factory = (_get(e, "QSTUDIO_BUILD_FACTORY") or "python").lower()
    if factory != "python":
        bad("QSTUDIO_BUILD_FACTORY", f"is {factory!r}: only the python Build Factory is in this release (native is not release-ready)", "Remove it or set QSTUDIO_BUILD_FACTORY=python.")
    # Safeguards that must stay on: off would degrade silently.
    if _get(e, "QSTUDIO_RATE_LIMITS") and not _on(_get(e, "QSTUDIO_RATE_LIMITS")):
        bad("QSTUDIO_RATE_LIMITS", "turns rate limits off", "Remove it (rate limits are on by default; tune them with QSTUDIO_RATE_LIMIT_*).")
    store = (_get(e, "QSTUDIO_RATE_LIMIT_STORE") or "auto").lower()
    if store not in ("auto", "redis"):
        bad("QSTUDIO_RATE_LIMIT_STORE", f"is {store!r}: per-process counters let each replica allow the full limit", "Remove it (auto uses Redis) or set redis.")
    from .hardening import LIMIT_VARS, parse_limits

    for var in LIMIT_VARS.values():
        if (v := _get(e, var)):
            try:
                parse_limits(v)
            except ValueError as exc:
                bad(var, f"cannot be read ({exc}); the default would be used without notice", f"Fix it (e.g. ip=60/60,principal=20/60) or remove {var}.")
    hsts = _get(e, "QSTUDIO_HSTS_MAX_AGE")
    if hsts and (not hsts.isdigit() or int(hsts) < 86400):
        bad("QSTUDIO_HSTS_MAX_AGE", f"is {hsts!r}: Strict-Transport-Security would be off or shorter than a day", "Remove it (default 31536000, one year).")
    if _get(e, "QSTUDIO_BATTERIES") and not _on(_get(e, "QSTUDIO_BATTERIES")):
        bad("QSTUDIO_BATTERIES", "turns the Batteries ledger off: nothing would be metered or limited", "Remove it.")
    if _get(e, "QSTUDIO_PLATFORM_LOOPS") and not _on(_get(e, "QSTUDIO_PLATFORM_LOOPS")):
        bad("QSTUDIO_PLATFORM_LOOPS", "stops the background loops (a test switch): hardware reconciliation and alerts would stop", "Remove it.")
    pipeline = (_get(e, "QSTUDIO_PIPELINE") or "middleware").lower()
    if pipeline not in ("middleware", "legacy"):
        bad("QSTUDIO_PIPELINE", f"is {pipeline!r}", "Remove it (middleware) or set legacy (the documented revert path).")
    sign = _get(e, "QSTUDIO_PROVENANCE_SIGNING_KEY")
    if sign:
        try:
            raw = base64.b64decode(sign + "=" * (-len(sign) % 4), validate=True)
        except ValueError:
            raw = b""
        if len(raw) != 32:
            bad("QSTUDIO_PROVENANCE_SIGNING_KEY", "is not the base64 of a raw 32-byte Ed25519 private key", "Generate one (docs/middleware/PROVENANCE.md) or remove it (bundles are then labelled unsigned).")
        if not _get(e, "QSTUDIO_PROVENANCE_SIGNING_KEY_ID"):
            bad("QSTUDIO_PROVENANCE_SIGNING_KEY_ID", "is not set while QSTUDIO_PROVENANCE_SIGNING_KEY is", "Set the key's id (it is recorded with every signature).")
    return out


# -- start-up -----------------------------------------------------------------------------------------


def enforce(role: str = "api", env: MutableMapping[str, str] | None = None) -> list[Problem]:
    """Production: raise ``SettingsError`` listing every problem. Staging: log them. The problems found."""
    e = qstudio_config.environ if env is None else env
    apply_aliases(e)
    problems = validate(e, role=role)
    name = _env_name(e)
    if any(p.severity == ERROR for p in problems):
        raise SettingsError(problems, name)
    for p in problems:
        log.warning("settings: %s: %s (fix: %s)", p.name, p.message, p.fix)
    return problems


def enforce_at_startup(role: str = "api") -> None:
    """``enforce`` for a process entry point: the one message on stderr, then exit 2."""
    try:
        enforce(role)
    except SettingsError as exc:
        raise SystemExit(str(exc)) from None


#: Names under which a Supabase service-role key could be handed to a Studio process: refused in staging and production.
SERVICE_KEY_SETTINGS = ("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SECRET_KEY", "QSTUDIO_E2E_SUPABASE_SERVICE_KEY")


def looks_like_service_key(value: str) -> bool:
    """A Supabase secret key (``sb_secret_…``) or a legacy JWT key whose role is ``service_role``."""
    v = value.strip()
    if v.startswith("sb_secret_"):
        return True
    if v.count(".") == 2 and v.startswith("eyJ"):
        import base64
        import json

        try:
            part = v.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        except (ValueError, TypeError):
            return False
        return isinstance(claims, dict) and claims.get("role") == "service_role"
    return False


def check_identity(env: Mapping[str, str] | None = None) -> list[Problem]:
    """Production (and staging, as warnings): with QSTUDIO_AUTH=supabase the project's signing keys must be
    reachable at start-up, or Studio refuses to start with one clear message."""
    e = dict(qstudio_config.environ if env is None else env)
    name = _env_name(e)
    if name not in ("production", "staging") or (_get(e, "QSTUDIO_AUTH") or "").lower() != "supabase":
        return []
    from .supabase_auth import startup_problem

    msg = startup_problem(e)
    if not msg:
        return []
    return [Problem("QSTUDIO_SUPABASE_URL", msg, "Check the URL and that the project uses asymmetric signing keys (docs/release/CLOUD_CONFIG_CHECKLIST.md).", ERROR if name == "production" else WARNING)]


def enforce_identity() -> None:
    """``check_identity`` at start-up: exit with the message on an error (production), log a warning (staging)."""
    problems = check_identity()
    if any(p.severity == ERROR for p in problems):
        raise SystemExit(format_problems(problems))
    for p in problems:
        log.warning("settings: %s: %s (fix: %s)", p.name, p.message, p.fix)


def check_database(store: Any) -> list[Problem]:
    """Production rules that need the database: no ``qstudio seed-dev`` rows."""
    if _env_name(qstudio_config.environ) != "production":
        return []
    from .seed_dev import seeded_rows

    rows = seeded_rows(store)
    if any(rows.values()):
        found = ", ".join(f"{n} {t}" for t, n in rows.items() if n)
        return [Problem("database", f"holds demo data made by `qstudio seed-dev` ({found})", "Remove it with `python -m qstudio_api.seed_dev --remove` against this database (QSTUDIO_ENV=staging), or use a clean database.")]
    return []


_EMAIL = re.compile(r"[^@\s<>,;]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def contacts(env: Mapping[str, str] | None = None) -> dict[str, str | None]:
    """The configured support and security addresses (``None`` when unset or malformed). No address is built in."""
    e = qstudio_config.environ if env is None else env
    out: dict[str, str | None] = {}
    for key, name in (("support", "QSTUDIO_SUPPORT_EMAIL"), ("security", "QSTUDIO_SECURITY_CONTACT_EMAIL")):
        value = (e.get(name) or "").strip()
        out[key] = value if _EMAIL.fullmatch(value) else None
    return out


def secret_values(env: Mapping[str, str] | None = None) -> list[str]:
    """Values of the declared secret settings that are set (for log redaction); short values are skipped."""
    e = qstudio_config.environ if env is None else env
    out = []
    for s in SETTINGS:
        if s.secret:
            v = (e.get(s.name) or "").strip()
            if len(v) >= 8:
                out.append(v)
                p = urlsplit(v) if "://" in v else None
                if p is not None and p.password and len(p.password) >= 8:
                    out.append(p.password)
    return out
