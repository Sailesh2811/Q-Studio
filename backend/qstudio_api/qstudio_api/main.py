"""FastAPI service for the Integration Canvas.

Routes (no prefix; the frontend dev server proxies ``/api/*`` here):
  GET  /health, /nodes, /ports/compat, /backends
  POST /graphs/validate, /graphs/build, /graphs/compile, /graphs/estimate, /graphs/node-code
  POST /graphs/preview  -> per-stage compiled metrics (+ runtime from history)
  POST /graphs/debug    -> state after each node of one circuit (<= 20 qubits)
  POST /runs            -> {run_id}
  GET  /runs            -> history (filter by workflow_id, project_id, compare_id)
  GET  /runs/{id}       -> the full record (graph, config, versions, results)
  POST /runs/{id}/rerun -> the same IR and config, exactly (never served from cache)
  POST /runs/{id}/cancel
  GET  /runs/{a}/diff/{b}
  POST /compare         -> one run per backend; GET /compare/{id}
  WS   /runs/{id}/log   -> streams run events (replays history first)
  POST /qasm/parse      -> circuit-block ops from OpenQASM 3 text
  POST /circuits/import -> circuit-block ops from QASM 3 / Qiskit / PennyLane (never executed
                           in the API; see the sandbox for code the parser cannot read)
  GET  /secrets, PUT/DELETE /secrets/{name} -> org secrets (values are write-only)
  /v1/uploads, /v1/datasets, /v1/blobs -> datasets (see datasets/api.py)
  /v1/artifacts, /v1/retention -> artifacts (see artifacts/api.py)
  /v1/projects, /v1/me/settings -> projects, workflows, folders, Trash, user settings (see projects/api.py)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import qstudio_config

import re
import threading
import time
from collections.abc import Callable
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from qstudio_build import BuildError, IRDocument, get_build_factory
from qstudio_compile import CompileError, CompileOptions, available_compilers, compile_stage
from qstudio_exec import CLOSED_BACKENDS, RunConfig, RunError, backend_names, get_backend
from qstudio_exec.runner import stage_after, stage_options
from qstudio_exec.sweep import SweepError
from qstudio_nodes import compat_table, default_registry
from qstudio_nodes.assemble import MissingInput

from . import closed, environment, hardening, lifecycle, settings
from .auth import Accounts, Principal, auth_mode, principal_dependency, principal_for_websocket
from .batteries import BatteryError, is_platform_admin, preview_cost
from .batteries import enabled as batteries_enabled
from .cache import cache_key
from . import sweeps
from .runs import DONE, STOPPED, RunService, config_from_json
from .store import PostgresStore, open_store, uuid7
from .telemetry import RequestIdMiddleware, instrument, setup
from .vault import VaultError
from .version import RELEASE

# Production: refuse to start, with one message listing every missing or invalid setting (settings.py).
settings.enforce_at_startup(lifecycle.role())
setup("qstudio-api")
#: Background loops run here only with QSTUDIO_ROLE=all (default) or scheduler (lifecycle.py), and only in the
#: process holding the scheduler's leader lock (leader.py, BT-16): each loop is registered with ``_on_leader`` and
#: started at the end of this module by the leader, or later by a standby replica when it takes over.
_loops = lifecycle.runs_loops()
_loop_starters: list[Callable[[], None]] = []


def _on_leader(start: Callable[[], None]) -> None:
    _loop_starters.append(start)


def _platform_loops_on() -> bool:
    return qstudio_config.environ.get("QSTUDIO_PLATFORM_LOOPS", "on").lower() not in ("0", "off", "false", "no")


app = FastAPI(title="Qaulium Studio · Integration Canvas API", version=RELEASE)
from .log_buffer import install as _install_log_buffer  # noqa: E402

_install_log_buffer()  # the server's own lines for the Output tab (GET /v1/log)
instrument(app)
app.add_middleware(
    CORSMiddleware,
    # Exact origins, the methods and headers the web app sends, no credentials (hardening.py, HARDENING.md).
    allow_origins=hardening.cors_origins(),
    allow_methods=hardening.CORS_METHODS,
    allow_headers=hardening.CORS_HEADERS,
    expose_headers=hardening.CORS_EXPOSE,
)
store = open_store()  # production: SchemaBehindError if `qstudio migrate` has not run; SchemaAheadError for a newer schema (store.py)
if _db_problems := settings.check_database(store):
    raise SystemExit(settings.format_problems(_db_problems))
from . import audit as _audit  # noqa: E402

_audit.ensure(store)  # the audit log's own namespace (migrations_ns.py): applied here in development, checked in production
settings.enforce_identity()  # QSTUDIO_AUTH=supabase in production: the signing keys must be reachable now
from .secret_keys import enforce as enforce_secret_key  # noqa: E402

enforce_secret_key(store, "qstudio-api")  # fails closed on a changed QSTUDIO_SECRET_KEY (docs/deploy/operators/secret-key-rotation.md)
from . import hardware as hw  # noqa: E402

hw.config()  # config/hardware.yaml is validated at start: a bad file refuses to start, with the reason
runs = RunService(store)
if lifecycle.serves_api() and runs.jobs.kind == "local" and (_queue_problem := lifecycle.local_queue_problem()):
    # BT-17: `uvicorn --workers N` (WEB_CONCURRENCY) with private thread pools; start.py refuses it earlier.
    raise SystemExit(_queue_problem)
# Runs an earlier process left queued or running can never finish: fail them now,
# or they hold concurrency slots for good (QSTUDIO_REAP_ORPHANS=off keeps them).
if qstudio_config.environ.get("QSTUDIO_REAP_ORPHANS", "on").lower() not in ("0", "off", "false", "no"):
    runs.reap_orphans()
batteries = runs.batteries
from . import admin_contract  # noqa: E402

# The admin contract (Phase 2.2 B1): Studio-owned tables (and, on PostgreSQL, the admin_contract schema),
# and the plan catalog the contract validates against, rewritten from config/plans.yaml at every start.
admin_contract.ensure(store)
admin_contract.sync_plans(store, __import__("qstudio_api.batteries", fromlist=["config"]).config())
accounts = Accounts(store)
if _loops:
    _on_leader(lambda: batteries.start_scheduler(float(qstudio_config.environ.get("QSTUDIO_RECHARGE_INTERVAL", "300"))))


def _hardware_reconcile_loop(interval_s: float) -> None:
    """The orphan reaper for provider jobs (hardware.py): once at start, then on a schedule."""
    if interval_s > 0:
        lifecycle.loops.register("hardware-reconcile", interval_s)
    while not lifecycle.draining.is_set():
        with lifecycle.loops.tick("hardware-reconcile", max(interval_s, 1.0)) if interval_s > 0 else contextlib.nullcontext():
            try:
                runs.reconcile_hardware()
            except Exception:  # keep the loop alive; the next tick retries
                logging.getLogger("qstudio.hardware").exception("hardware reconciliation failed")
        if interval_s <= 0:
            return
        time.sleep(interval_s)


def _queue_reap_loop(interval_s: float) -> None:
    """The queue reaper (runs.py ``reap_expired_leases``, BT-04): jobs and running rows whose worker's lease expired."""
    lifecycle.loops.register("queue-reaper", interval_s)
    while not lifecycle.draining.is_set():
        with lifecycle.loops.tick("queue-reaper", interval_s):
            try:
                runs.reap_expired_leases()
            except Exception:  # keep the loop alive; the next tick retries
                logging.getLogger("qstudio.jobs").exception("queue reaper failed")
        time.sleep(interval_s)


if _loops and _platform_loops_on():
    _on_leader(lambda: threading.Thread(target=_hardware_reconcile_loop, args=(float(qstudio_config.environ.get("QSTUDIO_HARDWARE_RECONCILE_INTERVAL", "300")),), name="qstudio-hardware-reconcile", daemon=True).start())
if _loops and runs.jobs.kind == "redis":
    from .jobs import reap_interval  # noqa: E402

    _on_leader(lambda: threading.Thread(target=_queue_reap_loop, args=(reap_interval(),), name="qstudio-queue-reaper", daemon=True).start())


@app.exception_handler(BatteryError)
async def _battery_error(_request: Any, exc: BatteryError) -> JSONResponse:
    # queue_full (backpressure.py) says when to try again, as the rate limits do (hardening.py).
    retry = exc.detail.get("retry_after_s")
    headers = {"Retry-After": str(int(retry))} if isinstance(retry, (int, float)) else None
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail}, headers=headers)


#: Every endpoint that computes or touches stored data depends on this.
current = principal_dependency(accounts)


# -- deployed instances: control plane, gateway, scheduler ------------------------------------------

from .instances.control import Instances  # noqa: E402
from .instances.gateway import Gateway, note_port, target  # noqa: E402

instances = Instances(store, batteries)
gateway = Gateway(instances)
# Deployments a previous process left in progress cannot finish: mark them failed so they don't
# block the next deploy. With several API processes, only rows old enough to be dead are touched.
# Split roles (api replicas + one scheduler) count as several processes.
_single = int(qstudio_config.environ.get("WEB_CONCURRENCY") or 1) <= 1 and lifecycle.role() == "all"
instances.recover(older_than_s=0 if _single else 1800)

# -- datasets and signed downloads ----------------------------------------------------------------

from .blobs import Blobs  # noqa: E402
from .datasets import Datasets  # noqa: E402
from .datasets.api import make_router as datasets_router  # noqa: E402

blobs = Blobs(runs.objects, store)
datasets = Datasets(store, blobs, batteries.storage_limits)
runs.table_loader = datasets.table_by_sha
runs.table_describer = datasets.describe_table
app.include_router(datasets_router(datasets, blobs, current))

# -- the desktop app's own settings (settings.toml) and About ------------------------------------------------------

from .app_settings_api import make_router as app_settings_router  # noqa: E402

app.include_router(app_settings_router(current))

# -- the extension SDK's data model: targets (QTD) and execution graphs (QEG) -----------------------------------

from .model_api import make_router as model_router  # noqa: E402

app.include_router(model_router(current, lambda run_id, who: _own_run(run_id, who)))

# -- extensions: packages, the store, service processes, contributions (docs/extensions/) ------------------------

from .extensions_api import Extensions  # noqa: E402
from .extensions_api import make_router as extensions_router  # noqa: E402

extensions = Extensions()
app.include_router(extensions_router(extensions, current))
app.router.add_event_handler("shutdown", extensions.supervisor.stop_all)

# VS Code-compatible extensions (VSIX / Open VSX) run in a separate Node host process (docs/extension-system/).
# Every route needs a signed-in principal like the extension routes above: installing an extension runs code.
from pathlib import Path as _VsxPath  # noqa: E402

from .vsx_api import make_router as vsx_router  # noqa: E402

_vsx_base = qstudio_config.environ.get("QSTUDIO_DB")
app.include_router(
    vsx_router(_VsxPath(_vsx_base).expanduser().parent if _vsx_base else _VsxPath.home() / ".qstudio", prefix="/v1/vsx"),
    dependencies=[Depends(current)],
)

from .updates_api import Updates  # noqa: E402
from .updates_api import make_router as updates_router  # noqa: E402

updates = Updates(extensions)
app.include_router(updates_router(updates, current))
if _loops:
    _on_leader(updates.start)  # checks only with an update address set and checks on (Settings → Network)
app.router.add_event_handler("shutdown", updates.stop)

# -- artifacts: everything a run produces, saved automatically ----------------------------------------

from .artifacts import Artifacts  # noqa: E402
from .artifacts import hooks as artifact_hooks  # noqa: E402
from .artifacts.api import make_router as artifacts_router  # noqa: E402


def _secret_values(org_id: str) -> list[str]:
    try:
        return list(runs.vault.values(org_id).values())
    except VaultError:
        return []  # secrets are off: there are none to leak


artifacts = Artifacts(store, blobs, batteries.storage_limits, _secret_values)
runs.on_finished, runs.on_cached = artifact_hooks(artifacts, (lambda run_id: batteries.drained([run_id]).get(run_id)) if batteries_enabled() else None)
from .post import with_post  # noqa: E402

runs.on_finished = with_post(runs.on_finished, store)  # stage S8: Tier-4 checks on the result (post.py)
instances.datasets, instances.artifacts = datasets, artifacts


def _pin(org_id: str, graph: dict[str, Any]) -> dict[str, Any]:
    return artifacts.resolve_models(org_id, datasets.resolve_graph(org_id, graph))


instances.resolve_graph = _pin
if _loops and auth_mode() != "off":
    from . import account_enforcer  # noqa: E402

    # Suspended or deleted accounts: their queued and running runs stop (Phase 2.2 A3).
    _on_leader(lambda: account_enforcer.start(store, runs, float(qstudio_config.environ.get("QSTUDIO_ACCOUNT_POLICY_INTERVAL", "10")), instances=instances))


def _resume_from(run_id: str, checkpoint: dict[str, Any], who: Principal) -> dict[str, Any]:
    """A new run of the stored IR and config whose loops resume from ``checkpoint``."""
    rec = _own_run(run_id, who)
    ir, config = IRDocument(rec["ir"]), config_from_json(rec.get("config") or {})
    workflow = {"id": rec.get("workflow_id"), "name": rec.get("workflow_name"), "project_id": rec.get("project_id")}
    new_id = _direct(
        "rerun", who, rec.get("graph"), ir, config,
        lambda i, c: runs.start(i, c, graph=rec.get("graph"), workflow=workflow, rerun_of=run_id, org_id=who.org_id, user_id=who.user_id, use_cache=False, checkpoint=checkpoint),
        admit=lambda: _admit(who, ir, config, use_cache=False), workflow_id=rec.get("workflow_id"),
    )
    return {"run_id": new_id, "resumed_from": sorted(checkpoint)}


app.include_router(artifacts_router(artifacts, current, lambda run_id, who: rerun(run_id, who), _resume_from, None, lambda run_id, who: _own_run(run_id, who)))

# -- simulation frames and fields (Phase 2.0 M4): stored in the org's artifact blobs, served per run ----------

from .frames import BlobFieldStore, Frames  # noqa: E402
from .frames import make_router as frames_router  # noqa: E402

runs.field_store_for = lambda org: BlobFieldStore(blobs, org, batteries.storage_limits)
app.include_router(frames_router(Frames(blobs), current, lambda run_id, who: _own_run(run_id, who)))

# -- multiphysics scenarios (Phase 2.0 M6): validate, estimate, templates, catalog ---------------------

from .multiphysics import make_router as multiphysics_router  # noqa: E402

app.include_router(multiphysics_router(current, lambda: batteries.simulator_rate() if batteries_enabled() else None, lambda who: batteries.sim_limits(who.org_id)))

# -- projects, their workflows and the Trash; per-user settings ----------------------------------

from .projects import Projects  # noqa: E402
from .projects.api import make_router as projects_router  # noqa: E402

projects = Projects(store)
app.include_router(projects_router(projects, current, runs.project_secrets))
if _loops:
    # Data safety (Phase 2.5 M6), on the scheduler leader: the retention jobs (artifact policies and the Trash as
    # before, plus the configurable ones, each audited), scheduled encrypted backups, the daily ledger check.
    from . import backup as backup_mod  # noqa: E402
    from . import ledger_check, retention  # noqa: E402

    _on_leader(lambda: retention.start(
        store, {"projects": projects, "artifacts": artifacts, "objects": runs.objects},
        float(qstudio_config.environ.get("QSTUDIO_RETENTION_INTERVAL", "3600")), float(qstudio_config.environ.get("QSTUDIO_TRASH_INTERVAL", "3600")),
    ))
    # The first backup right after start, once this process's own health is good (owner decision 6).
    _on_leader(lambda: backup_mod.start_scheduler(store, runs.objects, ready=lambda: lifecycle.readiness(store, runs.jobs, runs.objects)[0]))
    _on_leader(lambda: ledger_check.start(store))
    # Phase 2.5 M7: the operations alerts (config/alerts.yaml) and the queue gauges, on the leader only (ops.py).
    from . import ops as ops_alerts  # noqa: E402

    if _platform_loops_on():  # off in unit tests (conftest), which drive ops.Evaluator by hand
        _on_leader(lambda: ops_alerts.start(store, runs.jobs))


@app.get("/v1/storage")
def storage(who: Principal = Depends(current)) -> dict[str, Any]:
    """What this workspace stores (datasets, artifacts, run results), its plan's limits, and the free quota before storage drains batteries."""
    limits = batteries.storage_limits(who.org_id)
    q = store.query
    ds = q("SELECT COALESCE(SUM(b), 0) AS b FROM (SELECT DISTINCT sha256 AS s, bytes AS b FROM dataset_versions WHERE org_id = ? UNION SELECT DISTINCT table_sha256 AS s, table_bytes AS b FROM dataset_versions WHERE org_id = ?) AS blobs", (who.org_id, who.org_id))
    arts = q("SELECT COALESCE(SUM(b), 0) AS b FROM (SELECT DISTINCT sha256 AS s, bytes AS b FROM artifacts WHERE org_id = ?) AS blobs", (who.org_id,))
    res = q("SELECT COALESCE(SUM(result_bytes), 0) AS b FROM runs WHERE org_id = ? AND cached_from IS NULL", (who.org_id,))
    quota = None
    if batteries_enabled():
        from .batteries import config as battery_config

        quota = (battery_config().plans["plans"].get(batteries.plan_of(who.org_id)[0]) or {}).get("storage_quota_gb")
    return {
        **limits,
        "datasets": int(ds[0]["b"]),
        "artifacts": int(arts[0]["b"]),
        "results": int(res[0]["b"]),
        "free_quota": int(float(quota) * 1e9) if quota is not None else None,
        "metered": batteries_enabled(),
    }

# -- run with checks: Build → Validate → Debug checks → Compile → Cost gate → Execute -----------------

from .pipeline import Hooks, Pipeline  # noqa: E402


def _secret_names(who: Principal, project_id: str | None) -> list[str]:
    names = [r["name"] for r in runs.vault.names(who.org_id)]
    if project_id:
        names += [f"project:{r['name']}" for r in runs.project_secrets.names(who.org_id, project_id) if r["notebook"]]
    return names


def _credentials(who: Principal, project_id: str | None) -> dict[str, str]:
    """What a run of this user's would get: the org's secrets, then the project's (as runs.py merges them)."""
    try:
        creds = runs.vault.values(who.org_id)
        if project_id:
            creds.update(runs.project_secrets.values(who.org_id, project_id))
    except VaultError:
        return {}
    return creds


def _confirm_above(who: Principal) -> float | None:
    value = projects.get_setting(who, "confirm_above")
    return float(value) if isinstance(value, (int, float)) else None


pipeline = Pipeline(
    runs,
    Hooks(
        build=lambda graph, who: _build(graph, who),
        admit=lambda who, ir, config, use_cache, confirm, points, hardware_ok=False: _admit(who, ir, config, use_cache, confirm, points=points, hardware_ok=hardware_ok),
        secret_names=_secret_names,
        confirm_above=_confirm_above,
        credentials=_credentials,
        sweep_points=lambda ir, config: int(sweeps.check(ir, config)["points"]),
    ),
)

def _gates(graph: dict[str, Any] | None, config: RunConfig, who: Principal, *, error: Callable[[list[dict[str, Any]]], Exception] | None = None) -> tuple[bool, Callable[[IRDocument, RunConfig], list[dict[str, Any]]]]:
    """(uses a real QPU, its gates): validation and the debug checks, run before any real-hardware run
    (docs/middleware/PLAN.md §15 Q6). A failed gate raises ``error(errors)`` (HTTP 422 by default)."""
    from .pipeline import Request as PipelineRequest

    preq = PipelineRequest(graph=graph or {}, backends=list(config.backends), conditions=dict(config.conditions or {}), stage_backends=dict(config.stage_backends or {}), no_cache=True, sweep=config.sweep or None, stop_after=config.stop_after or None)

    def gates(ir: IRDocument, cfg: RunConfig) -> list[dict[str, Any]]:
        from .gates import tier_checks

        items = [*pipeline._validate(ir, preq, cfg, who), *pipeline._debug_checks(ir, preq, who), *tier_checks(graph or {})[0]]
        errors = [{"code": i.get("check"), "message": i.get("message"), **({"node": i["node"]} if i.get("node") else {})} for i in items if i.get("status") == "error"]
        if errors:
            raise (error(errors) if error else HTTPException(422, {"errors": errors, "message": "A real-hardware run always runs its checks, and they failed."}))
        return items

    return pipeline._uses_qpu(preq), gates


def _save_stages(run_id: str, report: dict[str, Any]) -> None:
    runs.store.update(run_id, middleware=report)


def _blocked_error(error: Callable[[list[dict[str, Any]]], Exception] | None) -> Callable[[Any], Exception]:
    """A direct run stopped by a stage in enforce mode: the caller's error (HTTP 422 by default)."""

    def make(blocked: Any) -> Exception:
        errors = [{"code": i.get("check"), "message": i.get("message"), **({"node": i["node"]} if i.get("node") else {}), **({"field": i["field"]} if i.get("field") else {})} for i in blocked.result.items if i.get("status") == "error"] or [{"code": blocked.stage, "message": str(blocked)}]
        return error(errors) if error else HTTPException(422, {"errors": errors, "message": str(blocked), "stage": blocked.stage})

    return make


def _direct(kind: str, who: Principal, graph: dict[str, Any] | None, ir: IRDocument, config: RunConfig, start: Callable[[IRDocument, RunConfig], str], *, admit: Callable[[], None] | None = None, off: tuple[str, str] | None = None, error: Callable[[list[dict[str, Any]]], Exception] | None = None, gated: list[dict[str, Any]] | None = None, workflow_id: str | None = None) -> str:
    """One run whose IR is built (a job, a resume, a member of a group), through the stages: gates on
    real hardware, then ``admit``, then ``start``. ``gated``: the items of gates already run for it (a
    group gates and admits every member before starting any; ``admit`` is then None)."""
    from .run_stages import run_direct

    from .run_stages import spec_check

    hardware, gates = _gates(graph, config, who, error=error)
    run_id, _ = run_direct(
        kind, who.org_id, hardware=hardware, gates=(lambda i, c: gated) if gated is not None else gates, off=off,
        spec=lambda: spec_check(runs.store, who.org_id, workflow_id, graph), on_block=_blocked_error(error), graph=graph,
        prepare=lambda: (ir, config, 1), admit=lambda i, c, p: admit() if admit else None, start=start, save=_save_stages,
    )
    return run_id


from .specs import SpecService  # noqa: E402
from .specs import make_router as specs_router  # noqa: E402

specs = SpecService(store)
app.include_router(specs_router(specs, current))

from .provenance_api import ProvenanceService  # noqa: E402
from .provenance_api import make_router as provenance_router  # noqa: E402


def _rerun_bundle(manifest: dict[str, Any], entries: dict[str, bytes], who: Principal) -> dict[str, Any]:
    """Re-run a bundle's run exactly: its IR and configuration, as recorded (its hashes were checked)."""
    ir, config = IRDocument(json.loads(entries["ir.json"])), config_from_json(json.loads(entries["config.json"]) or {})
    graph = json.loads(entries["graph.json"])
    source = runs.store.get(str(manifest.get("run_id")))
    of = source["id"] if source and source.get("org_id") == who.org_id else None
    new_id = _direct(
        "rerun", who, graph, ir, config,
        lambda i, c: runs.start(i, c, graph=graph, workflow={"id": None, "name": (graph or {}).get("name")}, rerun_of=of, org_id=who.org_id, user_id=who.user_id, use_cache=False),
        admit=lambda: _admit(who, ir, config, use_cache=False),
    )
    return {"run_id": new_id, "ir_hash": ir.content_hash}


provenance = ProvenanceService(store, runs.objects)
app.include_router(provenance_router(provenance, current, lambda run_id, who: _own_run(run_id, who), _rerun_bundle))

from .profiles_api import SqlProfileStore  # noqa: E402
from .profiles_api import make_router as profiles_router  # noqa: E402


def _drift_rel() -> float:
    from qstudio_middleware import load_policy

    return float((load_policy().data.get("thresholds") or {}).get("drift_flag_rel") or 0.25)


device_profiles = SqlProfileStore(store)
app.include_router(profiles_router(device_profiles, store, current, _drift_rel))

from .snippets import Snippets  # noqa: E402
from .snippets import make_router as snippets_router  # noqa: E402

app.include_router(snippets_router(Snippets(store), current))

from .marketplace.api import make_router as marketplace_router  # noqa: E402
from .marketplace.service import Marketplace  # noqa: E402

marketplace = Marketplace(store, datasets, blobs, is_platform_admin)
app.include_router(marketplace_router(marketplace, current))



log = logging.getLogger("qstudio.marketplace")


#: The database lock held while one process imports the curated catalog (leader.py's compare-and-set lock).
CATALOG_LOCK = "catalog-sync"


def _sync_catalog() -> None:
    """The curated catalog (templates/datasets), imported once per checksum; never demo data.

    Held under CATALOG_LOCK (a long TTL: hosted seeds upload to object storage), so the scheduler and API replicas
    starting together never import the same seed twice; a process that finds the lock taken leaves it to the holder.
    """
    from .leader import Leadership

    lock = Leadership(store, CATALOG_LOCK, ttl_s=900)
    try:
        if not lock.try_acquire():
            log.info("marketplace catalog: another process is importing it")
            return
        res = marketplace.sync_seeds()
        log.info("marketplace catalog: %s new, %s updated, %s skipped", res.get("synced", 0), res.get("updated", 0), len(res["skipped"]))
        for s in res["skipped"]:
            log.warning("marketplace seed %s skipped: %s", s["seed"], s["reason"])
    except Exception:  # a broken seed must not stop the API
        log.exception("marketplace seed sync failed")
    finally:
        with contextlib.suppress(Exception):
            lock.release()


def catalog_import_mode(role: str, env: Any = None) -> str | None:
    """Who imports the curated catalog: the loops' leader ("leader"), an API-only process at start ("start"), or
    nobody (workers; QSTUDIO_SEED_CATALOG=off). The API does it too so a deployment without a scheduler service
    still lists the catalog for every account and plan."""
    env = qstudio_config.environ if env is None else env
    if str(env.get("QSTUDIO_SEED_CATALOG", "on")).lower() in ("0", "off", "false", "no"):
        return None
    if role in ("all", "scheduler"):
        return "leader"
    return "start" if role == "api" else None


_catalog_mode = catalog_import_mode(lifecycle.role())
if _catalog_mode == "leader":
    _on_leader(lambda: threading.Thread(target=_sync_catalog, name="marketplace-seed-sync", daemon=True).start())
elif _catalog_mode == "start":
    app.router.add_event_handler("startup", lambda: threading.Thread(target=_sync_catalog, name="marketplace-seed-sync", daemon=True).start())


def _start_loops() -> None:
    for start in _loop_starters:
        try:
            start()
        except Exception:  # noqa: BLE001 - one loop failing to start must not keep the others down
            logging.getLogger("qstudio.lifecycle").exception("a background loop failed to start")


#: The scheduler's leader lock (BT-16): None in a process that runs no loops (role api).
leadership = None
if _loops:
    from .leader import Leadership  # noqa: E402

    leadership = Leadership(store, "scheduler")
    # The leader starts every loop now; a standby replica starts them when it takes over an expired lock.
    leadership.run(_start_loops)
    app.router.add_event_handler("shutdown", leadership.stop)


@app.middleware("http")
async def instance_gateway(request: Any, call_next: Any) -> Any:
    """<id>.localhost and /i/<id>/ go to the instance; everything else to the API."""
    note_port(request)
    return await call_next(request)


def _is_gateway(scope: dict[str, Any]) -> bool:
    """Requests the instance gateway serves: the workload's own headers and limits apply."""
    from starlette.requests import Request as _Request

    request = _Request(scope)
    return target(request) is not None


# Outermost: security headers, request-body limits, rate limits (hardening.py).
hardening.install(app, is_gateway=_is_gateway)
# Outside even that: the request id (X-Request-Id), so a 429 or 413 carries one too (telemetry.py, Phase 2.5 M7).
app.add_middleware(RequestIdMiddleware)


class GraphRequest(BaseModel):
    graph: dict[str, Any]
    backends: list[str] = Field(default_factory=lambda: ["menos"])
    #: Validate: whose secrets a backend that lacks only a secret may use (the org's always count).
    project_id: str | None = None


class CompilerCompareRequest(BaseModel):
    graph: dict[str, Any]
    backend: str = "menos"
    #: [{compiler, optimization_level, options?}]; default: every available compiler at levels 0–3.
    candidates: list[dict[str, Any]] | None = None


class WorkflowRef(BaseModel):
    """Which workflow a run belongs to (for history); all optional."""

    id: str | None = None
    name: str | None = None
    project_id: str | None = None


class RunRequest(BaseModel):
    graph: dict[str, Any]
    backends: list[str] = Field(default_factory=lambda: ["menos"])
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    stage_backends: dict[str, str] = Field(default_factory=dict)
    workflow: WorkflowRef | None = None
    #: Recompute even if an identical deterministic run is cached.
    no_cache: bool = False
    #: The exact drain (millionths of a battery) the user confirmed for a costly QPU run.
    confirm_drain: int | None = None
    #: A parameter sweep of one circuit stage: {params: {"node.symbol[i]": {grid|list|range}}, sample?: {n, seed}}.
    sweep: dict[str, Any] | None = None
    #: Run only up to the stage holding this node path (the notebook's "run this cell").
    stop_after: str | None = None
    #: Build → Validate → Debug checks → Compile → Cost gate → Execute (pipeline.py); the UI always asks for it.
    checks: bool = False
    #: An estimated-fidelity target: compilers are compared and the cheapest that meets it is used.
    fidelity_target: float | None = Field(default=None, gt=0, le=1)
    #: Allow approximate compression within this tolerance (offered when no compiler meets the target).
    allow_approximate: float | None = Field(default=None, gt=0, lt=0.5)
    #: A real-hardware run: the approval a person gave its estimate (``POST /hardware/approvals``), checked and used once.
    approval_id: str | None = None


class ResumeRequest(BaseModel):
    """Resuming a paused real-hardware loop: the confirmed drain and the person's approval of the remaining work."""

    confirm_drain: int | None = None
    approval_id: str | None = None


class HardwareApprovalRequest(BaseModel):
    """What a person approves: a new run (the same fields as ``POST /runs``) or resuming a stored run (``run_id``)."""

    graph: dict[str, Any] | None = None
    backends: list[str] = Field(default_factory=lambda: ["menos"])
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    stage_backends: dict[str, str] = Field(default_factory=dict)
    sweep: dict[str, Any] | None = None
    stop_after: str | None = None
    run_id: str | None = None
    #: The drain (millionths of a battery) the person saw; it must be the server's current estimate.
    confirm_drain: int | None = None


class KillSwitchRequest(BaseModel):
    on: bool
    reason: str = ""


class SweepEstimateRequest(BaseModel):
    graph: dict[str, Any]
    sweep: dict[str, Any]
    backends: list[str] = Field(default_factory=lambda: ["menos"])
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    stage_backends: dict[str, str] = Field(default_factory=dict)


class CompareRequest(BaseModel):
    graph: dict[str, Any]
    backends: list[str]
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    workflow: WorkflowRef | None = None


class DebugRequest(BaseModel):
    graph: dict[str, Any]
    stage: str | None = None
    seed: int = 1234


class QasmRequest(BaseModel):
    source: str


class NodeCodeRequest(BaseModel):
    graph: dict[str, Any]
    node: str


def _build(graph: dict[str, Any], who: Principal | None = None) -> tuple[IRDocument | None, list[dict[str, Any]], list[dict[str, Any]]]:
    if who is not None:
        # Dataset and Load model nodes are pinned to the org's exact data and models before building.
        graph = _pin(who.org_id, graph)
    factory = get_build_factory()
    check = getattr(factory, "check", None)
    if check is not None:
        ir, errors, warnings = check(graph)
        return ir, [e.to_json() for e in errors], [w.to_json() for w in warnings]
    try:
        return factory.build(graph), [], []
    except BuildError as exc:
        return None, [d.to_json() for d in exc.diagnostics], []


def _targets(names: list[str], credentials: Callable[[], dict[str, str]] | None = None) -> list[Any]:
    """The backends' targets; one that lacks only a secret is looked at again with ``credentials()``."""
    out = []
    try:
        for n in names:
            b = get_backend(n)
            t = b.target()
            if t.missing_secrets and credentials is not None and hasattr(b, "configure"):
                b.configure(credentials())
                t = b.target()
            out.append(t)
    except LookupError as exc:
        raise HTTPException(400, str(exc)) from exc
    return out


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "build_factory": get_build_factory().name,
        "auth": auth_mode(),
        "environment": environment.current(),
        "store": "postgres" if isinstance(store, PostgresStore) else "sqlite",
        "jobs": runs.jobs.kind,
        # Worker services with a fresh heartbeat, by kind (null with the in-process pool). 0 for sim: runs wait.
        "workers": _live_workers(),
        "objects": runs.objects.kind,
        # Configured addresses only (QSTUDIO_SUPPORT_EMAIL, QSTUDIO_SECURITY_CONTACT_EMAIL); null when unset.
        "contacts": settings.contacts(),
        # Phase 2.5 M6: the backup and ledger alert conditions (``alert`` is set when one holds; docs/release/BACKUP_RESTORE.md).
        "data_safety": _data_safety(),
        # Owner decision 3: the outside checks the owner confirmed (QSTUDIO_OUTSIDE_CHECKS_CONFIRMED) and the rest.
        "outside_checks": _outside_checks(),
    }


def _live_workers() -> dict[str, int] | None:
    from .jobs import KINDS

    try:
        counts = {k: runs.jobs.live_workers(k) for k in KINDS}
    except Exception:  # noqa: BLE001 - the queue unreachable: /health still answers (readyz reports Redis)
        return None
    return None if any(v is None for v in counts.values()) else {k: int(v) for k, v in counts.items() if v is not None}


def _outside_checks() -> dict[str, list[str]]:
    from . import ops as ops_alerts

    oc = ops_alerts.outside_checks()
    return {"confirmed": oc["confirmed"], "unconfirmed": oc["unconfirmed"]}


def _data_safety() -> dict[str, Any]:
    from . import backup as backup_mod
    from . import ledger_check

    out: dict[str, Any] = {}
    try:
        b = backup_mod.status(store)
        out["backup"] = {k: b[k] for k in ("configured", "enabled", "age_s", "alert_after_s", "stale", "waiting_for_first", "grace_until")} | ({"alert": b["alert"]} if "alert" in b else {}) | {"last_id": (b["last_success"] or {}).get("id")}
    except Exception as exc:  # noqa: BLE001 - health must answer
        out["backup"] = {"error": type(exc).__name__}
    try:
        out["ledger"] = ledger_check.health(store)
    except Exception as exc:  # noqa: BLE001
        out["ledger"] = {"error": type(exc).__name__}
    try:
        from . import ops as ops_alerts

        # Phase 2.5 M7: the scheduler's leader lock and its alerts loop (alert: scheduler_down); the external
        # uptime check alerts on a non-empty data_safety.alerts (config/alerts.yaml, health-alerts-present).
        out["scheduler"] = ops_alerts.scheduler_health(store)
    except Exception as exc:  # noqa: BLE001
        out["scheduler"] = {"error": type(exc).__name__}
    try:
        from . import ops as ops_alerts

        # Owner decision 1: QSTUDIO_ALLOW_NO_ALERTS=yes, or a staging/production scheduler with no webhook, is the
        # critical alert alerts_not_delivered.
        out["alert_delivery"] = ops_alerts.delivery_health(store)
    except Exception as exc:  # noqa: BLE001
        out["alert_delivery"] = {"error": type(exc).__name__}
    out["alerts"] = [v["alert"] for v in out.values() if isinstance(v, dict) and v.get("alert")]
    try:
        from . import ops as ops_alerts

        # Owner decision 4: metrics alerts whose series were never confirmed in the metrics store (a count, not an
        # alert: any still unverified after the first staging run is a go/no-go item, OWNER_ACTIONS.md).
        out["alerts_unverified"] = ops_alerts.unverified_count(store)
    except Exception:  # noqa: BLE001
        out["alerts_unverified"] = None
    return out


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    """Liveness: the process answers. Touches no dependency (Railway and compose may restart on failure)."""
    return {"ok": True, "role": lifecycle.role()}


@app.get("/readyz")
def readyz(response: Response) -> dict[str, Any]:
    """Readiness: database, schema at head, queue, object store; 503 with the reasons (and while draining)."""
    ok, checks = lifecycle.readiness(store, runs.jobs, runs.objects)
    if not ok:
        response.status_code = 503
    return {"ok": ok, "role": lifecycle.role(), "checks": checks}


def _drain() -> None:
    """SIGTERM: uvicorn stops accepting and waits for in-flight requests (--timeout-graceful-shutdown); /readyz says 503."""
    lifecycle.draining.set()
    logging.getLogger("qstudio.lifecycle").info("draining: shutdown requested, finishing in-flight requests")


app.router.add_event_handler("startup", lifecycle.draining.clear)
app.router.add_event_handler("shutdown", _drain)


def _own_run(run_id: str, who: Principal) -> dict[str, Any]:
    """A run of the caller's active org, or 404 (never reveal other orgs' runs)."""
    rec = runs.get(run_id)
    if rec is None or rec.get("org_id") != who.org_id:
        raise HTTPException(404, "unknown run")
    cutoff = batteries.history_cutoff(who.org_id)
    if cutoff is not None and rec["created"] < cutoff:
        from .batteries import plan_limit

        plan = batteries.plan_of(who.org_id)[0]
        days = batteries.perks(who.org_id)["history_days"]
        raise plan_limit("history_days", int((time.time() - rec["created"]) // 86400) + 1, plan, f"This run is older than your plan's {days}-day history.")
    return rec


def _admit(who: Principal, ir: IRDocument, config: RunConfig, use_cache: bool, confirm_drain: int | None = None, new_runs: int = 1, points: int = 1, hardware_ok: bool = False) -> None:
    """Refuse a run the org's plan, battery or budget does not allow (a cache hit always passes).

    A real-hardware run is refused unless ``hardware_ok`` (its start or resume checked a person's recorded
    approval): switches, the org's own key and the caps first, whether Batteries are on or off; then the
    battery checks; then the approval (hardware.py)."""
    qpus = [n for n in dict.fromkeys([*config.backends, *config.stage_backends.values()]) if get_backend(n).kind == "qpu"]
    creds = _credentials(who, None) if qpus else {}
    hw_names = hw.hardware_backends(config, creds) if qpus else []
    if qpus:
        runs.hardware.check_open(who.org_id, who.user_id, config, creds)
    drain = None
    if batteries_enabled():
        key = cache_key(ir, config)
        if use_cache and key and not hw_names and runs.cache.lookup(who.org_id, key) is not None:
            return
        names = list(dict.fromkeys([*config.backends, *config.stage_backends.values()]))
        kinds = {n: get_backend(n).kind for n in names}
        shots = {}
        for n in names:
            cond = get_backend(n).requirements()
            # A sweep on a QPU samples every point: its shots are per point.
            shots[n] = int(config.conditions.get(n, {}).get("shots", cond.shots)) * points
        qpu = batteries.qpu_estimate(ir.data, config, points, hw_names) if hw_names else None
        drain = batteries.check_start(who, ir.stages, kinds, shots, confirm_drain, new_runs, qpu=qpu).get("qpu")
        _admit_simulations(who, ir)
    if hw_names and not hardware_ok:
        raise runs.hardware.approval_required(runs.hardware.estimate(ir.data, config, points, hw_names), drain)
    # Owner decision 2: the platform's queue cap and the org's fair share of it (429 queue_full with Retry-After);
    # checked again, atomically, when the queued row is written (Batteries.admit_write).
    from . import backpressure

    backpressure.precheck(store, who.org_id, new_runs)


#: Physics nodes whose own parameters carry a simulation's size (a scenario, or a benchmark case).
_SIM_NODES = ("lbm_flow", "lbm_thermal_flow", "lbm_species", "field_metrics")


def _admit_simulations(who: Principal, ir: IRDocument) -> None:
    """Refuse a simulation over the org's plan perks before it queues (PLAN.md §18): the grid cells, steps and
    frames of each physics node's scenario (or case) against min(plan perk, server cap), with the reason and the
    fix. A scenario wired from another node is checked by the worker with the same limits (RunConfig.sim_limits)."""
    nodes = [(path, e) for path, e in (ir.data.get("nodes") or {}).items() if isinstance(e, dict) and e.get("type") in _SIM_NODES]
    sim = batteries.sim_limits(who.org_id) if nodes else None
    if not sim:
        return
    from qstudio_physics.builder import cap_refusals

    from .batteries import plan_limit
    from .multiphysics import limits_for

    limits = limits_for(sim)
    for path, entry in nodes:
        for g in cap_refusals(str(entry["type"]), dict(entry.get("params") or {}), limits):
            message = f"{path}: {g['reason']} Fix: {g['fix']}."
            if "plan" in g["source"]:
                raise plan_limit(g["perk"], int(g["value"]), sim["plan_key"], message)
            raise HTTPException(422, message)


@app.get("/nodes")
def nodes() -> list[dict[str, Any]]:
    return [m.to_json() for m in default_registry().manifests()]


@app.get("/ports/compat")
def ports_compat() -> dict[str, Any]:
    return compat_table()


@app.get("/v1/backends/available")
async def backends_available(who: Principal = Depends(current)) -> dict[str, Any]:
    """Real quantum computers this org can run on: only providers whose credentials it has (the Secrets store or
    the server's environment), each with the provider's own live status and queue, and the configured price.
    Nothing is invented: a provider that cannot be reached says so."""
    from . import batteries as bat

    try:
        creds = runs.vault.values(who.org_id)
    except VaultError:
        creds = {}
    out: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for name in backend_names():
        b = get_backend(name)
        if b.kind != "qpu":
            continue
        if hasattr(b, "configure"):
            b.configure(creds)
        configured = bool(getattr(b, "configured", lambda: False)())
        if not configured:
            t = b.target()
            missing.append({"name": name, "needs": list(t.missing_secrets), "reason": t.unavailable_reason})
            continue
        entry: dict[str, Any] = {"name": name, "provider": getattr(b, "sdk", None), "status": None, "status_error": None}
        if hasattr(b, "device_status"):
            try:
                entry["status"] = await asyncio.wait_for(asyncio.to_thread(b.device_status), 15)
            except Exception as exc:  # unreachable, refused or slow: said plainly, never guessed
                entry["status_error"] = f"the provider did not report its status ({type(exc).__name__})"
        price = bat.qpu_price(name)
        if price and price.get("price_per_second_usd"):
            per_s = float(price["price_per_second_usd"]) * (1 + price["platform_fee"]) / price["usd_per_battery"]
            est = price.get("estimate_seconds") or {}
            entry["price"] = {
                "basis": "per QPU second",
                "vendor_usd_per_second": float(price["price_per_second_usd"]),
                "platform_fee": price["platform_fee"],
                "batteries_per_second": round(per_s, 6),
                "estimate": f"QPU seconds ≈ {est.get('per_job')} + {est.get('per_execution')} × shots per job (the vendor's published formula; an estimate)" if est else None,
                "source": price.get("source"),
            }
        elif price:
            entry["price"] = {"basis": "per shot and task", "source": price.get("source")}
        else:
            entry["price"] = None
        entry["billable"] = bool(getattr(b, "billable", lambda: False)())
        out.append(entry)
    return {"backends": out, "not_configured": missing}




@app.get("/backends")
def backends() -> list[dict[str, Any]]:
    out = []
    for name in backend_names():
        b = get_backend(name)
        t = b.target()
        out.append(
            {
                "name": name,
                "kind": b.kind,
                "sdk": b.sdk,
                "available": t.available,
                "unavailable_reason": t.unavailable_reason,
                # Secrets it lacks (none of the environment's): adding them in Secrets sets it up.
                "missing_secrets": list(t.missing_secrets),
                "max_qubits": t.max_qubits,
                "statevector": t.supports_statevector,
                "conditions": b.requirements().to_json(),
            }
        )
    return out


@app.post("/graphs/validate")
def validate(req: GraphRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        return {"ok": False, "errors": errors, "warnings": warnings, "routes": {}}
    report = get_build_factory().validate(ir, _targets(req.backends, lambda: _credentials(who, req.project_id))).to_json()
    return {**report, "warnings": warnings + report["warnings"], "ir_hash": ir.content_hash}


@app.post("/graphs/build")
def build(req: GraphRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    return {"ir": ir.data, "warnings": warnings}


@app.post("/graphs/compile")
def compile_graph(req: GraphRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    backend = get_backend(req.backends[0])
    cond = backend.requirements()
    stages = []
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            stages.append({"stage": stage["id"], "engine": stage["engine"], "note": "Runs as a hybrid/classical step; no standalone circuit."})
            continue
        try:
            options: CompileOptions = stage_options(backend.compile_options(cond), stage)
            stages.append(compile_stage(ir.data, stage, sdk=backend.sdk, options=options).to_json())
        except MissingInput:
            stages.append({"stage": stage["id"], "engine": "quantum", "note": "Circuit depends on upstream results; it is compiled at run time."})
        except CompileError as exc:
            stages.append({"stage": stage["id"], "engine": "quantum", "error": str(exc)})
    return {"ir_hash": ir.content_hash, "backend": backend.name, "stages": stages, "warnings": warnings}


class LoaderPreviewRequest(BaseModel):
    params: dict[str, Any]


@app.post("/nodes/data-loader/preview")
def data_loader_preview(req: LoaderPreviewRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """A Data Loader's depth and 2-qubit gates (compiled for MENOS) and its loading fidelity, measured on MENOS."""
    from .loaders import preview

    try:
        return preview(req.params)
    except (ValueError, BuildError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/events")
async def org_events(request: Request, who: Principal = Depends(current)) -> StreamingResponse:
    """Server-sent events when the org's instances, their usage or its batteries change (no polling in the page)."""
    from .events import stream

    return StreamingResponse(stream(runs.store, who.org_id, request.is_disconnected), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/compilers")
def compilers() -> list[dict[str, Any]]:
    """The compilers this platform can use, and why one is unavailable."""
    return available_compilers()


@app.post("/graphs/compile/compare")
def compare_compilers(req: CompilerCompareRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Every compiler and level on one target: depth, gates, 2-qubit gates, ~fidelity, compile time, check."""
    from .compare import compare

    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    if req.backend not in backend_names():
        raise HTTPException(404, f"no backend {req.backend!r}")
    try:
        return {**compare(ir, req.backend, req.candidates), "warnings": warnings}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/graphs/estimate")
def estimate(req: GraphRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Per-stage and per-node resource estimates (qubits, ~depth, ~2-qubit gates)."""
    from .estimates import estimate_ir

    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    return {**estimate_ir(ir), "warnings": warnings}


@app.post("/graphs/node-code")
def graph_node_code(req: NodeCodeRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    from .node_code import node_code

    return node_code(req.graph, req.node)


class NodeSourcesRequest(BaseModel):
    nodes: list[dict[str, Any]]


class NodeParseRequest(BaseModel):
    type: str
    source: str


@app.post("/nodes/code")
def nodes_code(req: NodeSourcesRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Each node as its SDK call (the Code view's cells)."""
    from .node_source import node_sources

    return {"sources": node_sources(req.nodes)}


@app.post("/nodes/parse")
def nodes_parse(req: NodeParseRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Params from an edited SDK call. The text is parsed, never run."""
    from .node_source import parse_node_source

    return parse_node_source(req.type, req.source)


def _check_backends(names: list[str]) -> None:
    for name in names:
        if name in CLOSED_BACKENDS:
            raise HTTPException(404, {"code": closed.CODE, "message": CLOSED_BACKENDS[name], "hint": "Choose a backend from GET /backends."})
        if name not in backend_names():
            raise HTTPException(400, f"unknown backend {name!r}")


@app.post("/graphs/preview")
def graph_preview(req: RunRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """What will run: per stage the compiled qubits, depth, 2-qubit gates and shots."""
    from .preview import preview

    ir, errors, warnings = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    _check_backends([*req.backends, *req.stage_backends.values()])
    config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends)
    out = preview(ir, config, runs.store, org_id=who.org_id)
    if batteries_enabled() and out.get("ok"):
        key = cache_key(ir, config)
        cached = bool(key and not req.no_cache and runs.cache.lookup(who.org_id, key))
        out["cost"] = preview_cost(out["stages"], cached)
    return {**out, "warnings": warnings}


@app.post("/graphs/debug")
def graph_debug(req: DebugRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    from .debug import DebugError, debug_stage

    ir, errors, _ = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors})
    try:
        return debug_stage(ir, req.stage, seed=req.seed)
    except DebugError as exc:
        raise HTTPException(422, {"errors": [{"code": "debug", "message": str(exc)}]}) from exc


@app.post("/runs")
def start_run(req: RunRequest, response: Response, who: Principal = Depends(current), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict[str, Any]:
    """Queue a run. ``X-Cache``: ``hit`` (served from cache), ``miss``, ``bypass`` (no_cache) or ``uncacheable`` (not deterministic).

    With ``checks``, the run is created at once (status ``checking``) and its checks run first
    (pipeline.py); follow it on its event log like any run.

    ``Idempotency-Key``: a repeat of the same request with the same key (a retry, a double click, a refresh)
    returns the first request's run and starts nothing (``X-Idempotent-Replay: true``); the same key with a
    different request is refused (422). A real-hardware run needs ``approval_id`` (``POST /hardware/approvals``);
    an approval starts one run, and using it again returns that run."""
    run_id = uuid7()
    if idempotency_key:
        prior = hw.claim_request(runs.store, who.org_id, who.user_id, idempotency_key, hw.request_fingerprint(req.graph, req.backends, req.conditions, req.stage_backends, req.sweep, req.stop_after) + f":{req.checks}:{req.no_cache}:{req.approval_id}", run_id)
        if prior is not None:
            response.headers["X-Idempotent-Replay"] = "true"
            return {"run_id": prior, "idempotent_replay": True}
    try:
        return _start_run(req, response, who, run_id)
    except BaseException:
        if idempotency_key:
            hw.release_request(runs.store, who.org_id, who.user_id, idempotency_key, run_id)
        raise


def _start_run(req: RunRequest, response: Response, who: Principal, new_id: str) -> dict[str, Any]:
    from .pipeline import Request as PipelineRequest
    from .run_stages import run_direct

    preq = PipelineRequest(
        graph=req.graph, backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends,
        workflow=req.workflow.model_dump() if req.workflow else None, no_cache=req.no_cache, confirm_drain=req.confirm_drain,
        sweep=req.sweep or None, stop_after=req.stop_after or None, fidelity_target=req.fidelity_target, allow_approximate=req.allow_approximate,
    )
    def prepare() -> tuple[IRDocument, RunConfig, int]:
        ir, errors, _ = _build(req.graph, who)
        if ir is None:
            raise HTTPException(422, {"errors": errors})
        _check_backends([*req.backends, *req.stage_backends.values()])
        config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends, sweep=req.sweep or None, stop_after=req.stop_after or None, reuse_stages=not req.no_cache)
        if config.stop_after:
            try:
                stage_after(ir.data, config.stop_after)
            except RunError as exc:
                raise HTTPException(422, {"errors": [{"code": "stop_after", "message": str(exc)}]}) from exc
        sweep_points = 1
        if config.sweep:
            try:
                sweep_points = sweeps.check(ir, config)["points"]
            except SweepError as exc:
                raise HTTPException(422, {"errors": [{"code": "sweep", "message": str(exc)}]}) from exc
        return ir, config, sweep_points

    from .run_stages import spec_check

    wid = req.workflow.id if req.workflow else None
    approved = False
    creds = _credentials(who, None) if req.approval_id else {}
    hw_names = hw.hardware_backends(RunConfig(backends=req.backends, stage_backends=req.stage_backends), creds) if req.approval_id else []
    if hw_names:
        # A person approved this exact request and estimate (hardware.py): check it, admit, then bind it to this run.
        ir, config, points = prepare()
        est = runs.hardware.estimate(ir.data, config, points, hw_names)
        approval = runs.hardware.check_approval(req.approval_id, who.org_id, who.user_id, _request_fp(req), est)
        if approval.get("run_id"):
            response.headers["X-Idempotent-Replay"] = "true"
            return {"run_id": approval["run_id"], "idempotent_replay": True}
        _admit(who, ir, config, False, req.confirm_drain, points=points, hardware_ok=True)
        used = runs.hardware.consume(req.approval_id, new_id)
        if used != new_id:  # a concurrent request with the same approval won: its run is this request's run
            response.headers["X-Idempotent-Replay"] = "true"
            return {"run_id": used, "idempotent_replay": True}
        approved = True
        preq.hardware_approved = True
    # Real-hardware runs always run their checks (docs/middleware/PLAN.md §15 Q6), whatever the request says.
    forced = not req.checks and pipeline._uses_qpu(preq)
    if forced and not approved:
        # The same answers as a checks-off request had before (a plan limit or an unconfirmed QPU price is
        # refused at once; real hardware without an approval too), then the checked run.
        ir, config, points = prepare()
        _admit(who, ir, config, not req.no_cache, req.confirm_drain, points=points)
    if req.checks or forced:
        _check_backends([*req.backends, *req.stage_backends.values()])
        # A full queue answers 429 queue_full now, not after the checks (owner decision 2); the checks' admission
        # (Batteries.admit_write) checks again when the run is queued.
        from . import backpressure

        backpressure.precheck(store, who.org_id)
        run_id = pipeline.start(preq, who, run_id=new_id)
        response.headers["X-Cache"] = "checking"
        return {"run_id": run_id, "checking": True, **({"checks_forced": "Real-hardware runs always run their checks."} if forced else {})}

    run_id, ir = run_direct(
        "unchecked", who.org_id, hardware=False, prepare=prepare, spec=lambda: spec_check(runs.store, who.org_id, wid, req.graph), on_block=_blocked_error(None), graph=req.graph,
        admit=lambda ir, config, points: _admit(who, ir, config, not req.no_cache, req.confirm_drain, points=points),
        start=lambda ir, config: runs.start(ir, config, graph=req.graph, workflow=req.workflow.model_dump() if req.workflow else None, org_id=who.org_id, user_id=who.user_id, use_cache=not req.no_cache, run_id=new_id),
        save=_save_stages,
    )
    rec = runs.store.get(run_id) or {}
    if rec.get("cached_from"):
        response.headers["X-Cache"] = "hit"
    else:
        response.headers["X-Cache"] = "uncacheable" if not rec.get("cache_key") else "bypass" if req.no_cache else "miss"
    return {"run_id": run_id, "ir_hash": ir.content_hash, "cached_from": rec.get("cached_from")}


@app.post("/graphs/sweep/estimate")
def sweep_estimate(req: SweepEstimateRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Before a sweep starts: its points, how many are new, and ~time and ~batteries (one point measured now)."""
    ir, errors, _ = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors})
    _check_backends([*req.backends, *req.stage_backends.values()])
    config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends, sweep=req.sweep)
    try:
        return sweeps.estimate(ir, config, sweeps.SqlPointCache(runs.store, who.org_id), batteries.simulator_rate() if batteries_enabled() else None)
    except SweepError as exc:
        raise HTTPException(422, {"errors": [{"code": "sweep", "message": str(exc)}]}) from exc
    except RunError as exc:
        raise HTTPException(422, {"errors": [{"code": "sweep", "message": str(exc)}]}) from exc


@app.get("/runs/{run_id}/sweep.{fmt}")
def sweep_export(run_id: str, fmt: str, who: Principal = Depends(current)) -> Response:
    """A sweep's results as long-format rows (point, each parameter, output, outcome, count, probability)."""
    rec = _own_run(run_id, who)
    result = rec.get("result") or {}
    try:
        if fmt == "csv":
            body: str | bytes = sweeps.export_csv(result)
            media = "text/csv"
        elif fmt == "parquet":
            body, media = sweeps.export_parquet(result), "application/vnd.apache.parquet"
        else:
            raise HTTPException(404, "export as sweep.csv or sweep.parquet")
    except SweepError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="sweep-{run_id}.{fmt}"'})


@app.get("/runs")
def list_runs(workflow_id: str | None = None, project_id: str | None = None, compare_id: str | None = None, limit: int = 50, who: Principal = Depends(current)) -> list[dict[str, Any]]:
    rows = runs.store.list(org_id=who.org_id, workflow_id=workflow_id, project_id=project_id, compare_id=compare_id, limit=limit)
    cutoff = batteries.history_cutoff(who.org_id)
    if cutoff is not None:
        rows = [r for r in rows if r["created"] >= cutoff]
    if batteries_enabled():
        # Every row says what it drained (it used to only when the plan had a history cutoff).
        drained = batteries.drained([r["id"] for r in rows])
        for r in rows:
            r["drained_micro"] = drained.get(r["id"])
    return rows


@app.get("/runs/{run_id}")
def get_run(run_id: str, ir: bool = False, who: Principal = Depends(current)) -> dict[str, Any]:
    rec = _own_run(run_id, who)
    if not ir:
        rec.pop("ir", None)
    return rec


@app.get("/runs/{run_id}/stale")
def run_stale_marks(run_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
    """Why this run's results are stale, if they are: the cause, the node and what lies downstream of it."""
    from .stale import StaleMarks

    _own_run(run_id, who)
    return StaleMarks(runs.store).for_entity(who.org_id, "run", run_id)


@app.post("/runs/{run_id}/rerun")
def rerun(run_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    """Run the stored IR with the stored config (backends, conditions, seeds)."""
    rec = _own_run(run_id, who)
    if not rec.get("ir"):
        raise HTTPException(409, "this run has no stored IR to re-run")
    from qstudio_exec import environment_versions

    changed = sorted(k for k, v in environment_versions().items() if (rec.get("versions") or {}).get(k) != v)
    workflow = {"id": rec.get("workflow_id"), "name": rec.get("workflow_name"), "project_id": rec.get("project_id")}
    ir, config = IRDocument(rec["ir"]), config_from_json(rec.get("config") or {})
    new_id = _direct(
        "rerun", who, rec.get("graph"), ir, config,
        lambda i, c: runs.start(i, c, graph=rec.get("graph"), workflow=workflow, rerun_of=run_id, org_id=who.org_id, user_id=who.user_id, use_cache=False),
        admit=lambda: _admit(who, ir, config, use_cache=False), workflow_id=rec.get("workflow_id"),
    )
    return {"run_id": new_id, "ir_hash": rec["ir_hash"], "versions_changed": changed}


@app.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    """Cancel a queued run at once, or a running one at its next step."""
    _own_run(run_id, who)
    return {"run_id": run_id, "status": runs.cancel(run_id)}


@app.post("/runs/stop-all")
def stop_all_simulations(who: Principal = Depends(current)) -> dict[str, Any]:
    """Stop every queued or running simulator run the caller started in their active org (one switch).

    Queued runs, and running ones no worker holds, end at once (`stopped`): their concurrent-run places free up
    immediately. A run a worker is executing stops at its next step (`stopping`). Runs on real hardware are left
    alone (`skipped_hardware`): a job already sent to a provider is not withdrawn by this switch.
    """
    rows = store.query(
        "SELECT id, backends FROM runs WHERE org_id = ? AND user_id = ? AND status IN ('queued', 'running')",
        (who.org_id, who.user_id),
    )
    stopped: list[str] = []
    stopping: list[str] = []
    hardware = 0
    for r in rows:
        names = r["backends"]
        if isinstance(names, str):
            try:
                names = json.loads(names)
            except ValueError:
                names = []
        if any(n in backend_names() and get_backend(n).kind == "qpu" for n in names or []):
            hardware += 1
            continue
        (stopped if runs.cancel(r["id"]) == "cancelled" else stopping).append(r["id"])
    if stopped or stopping:
        logging.getLogger("qstudio.runs").info("stop-all: %d stopped, %d stopping (org %s)", len(stopped), len(stopping), who.org_id)
    return {"stopped": stopped, "stopping": stopping, "skipped_hardware": hardware}


@app.post("/runs/{run_id}/pause")
def pause_run(run_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    """Pause a running variational loop at its next iteration; its checkpoint is kept."""
    _own_run(run_id, who)
    return {"run_id": run_id, "status": runs.pause(run_id)}


@app.post("/runs/{run_id}/resume")
def resume_run(run_id: str, body: ResumeRequest | None = Body(default=None), who: Principal = Depends(current)) -> dict[str, Any]:
    """Queue a paused, cancelled or failed run again; loops continue from their checkpoints.

    A real-hardware run needs its cost confirmed again (``confirm_drain``) and a person's approval of the
    work left (``approval_id`` from ``POST /hardware/approvals`` with ``run_id``); each resume uses its own."""
    rec = _own_run(run_id, who)
    body = body or ResumeRequest()
    ir, config = IRDocument(rec["ir"]), config_from_json(rec.get("config") or {})
    approved = False
    hw_names = hw.hardware_backends(config, _credentials(who, rec.get("project_id"))) if body.approval_id else []
    if hw_names:
        est = runs.hardware.estimate(ir.data, config, 1, hw_names)
        runs.hardware.check_approval(body.approval_id, who.org_id, who.user_id, hw.run_fingerprint(rec), est)
        approved = True
    _admit(who, ir, config, use_cache=False, confirm_drain=body.confirm_drain, hardware_ok=approved)
    if approved and not runs.hardware.bind_resume(body.approval_id or "", run_id):
        raise HTTPException(409, {"code": "approval_used", "message": "This approval was already used (or expired). Confirm the resume again."})
    try:
        return {"run_id": run_id, "status": runs.resume(run_id)}
    except RunError as exc:
        raise HTTPException(409, str(exc)) from exc


def _request_fp(req: Any) -> str:
    return hw.request_fingerprint(req.graph or {}, req.backends, req.conditions, req.stage_backends, req.sweep, req.stop_after)


@app.post("/hardware/approvals")
def create_hardware_approval(req: HardwareApprovalRequest, who: Principal = Depends(current), user_action: str | None = Header(default=None, alias=hw.USER_ACTION_HEADER)) -> dict[str, Any]:
    """Record a person's approval of a real-hardware run's estimate (a new run, or resuming ``run_id``).

    Only the confirm button makes this request (with the ``X-QStudio-User-Action: approve-hardware`` header);
    Nothing else can create an approval. The server computes the estimate itself, and ``confirm_drain`` must be
    the figure the person saw. The approval is bound to this request (or run) and this estimate, expires after
    ``approvals.ttl_seconds`` (config/hardware.yaml), and starts one run."""
    if user_action != hw.USER_ACTION:
        raise HTTPException(403, {"code": "approval_not_user", "message": "A hardware approval is given by a person with the confirm button."})
    if req.run_id:
        rec = _own_run(req.run_id, who)
        if not rec.get("ir"):
            raise HTTPException(409, "this run has no stored IR")
        ir, config, points = IRDocument(rec["ir"]), config_from_json(rec.get("config") or {}), 1
        fingerprint, target = hw.run_fingerprint(rec), {"run_id": req.run_id, "action": "resume"}
        creds = _credentials(who, rec.get("project_id"))
    else:
        if req.graph is None:
            raise HTTPException(422, "give the run's graph and settings, or run_id")
        built, errors, _ = _build(req.graph, who)
        if built is None:
            raise HTTPException(422, {"errors": errors})
        _check_backends([*req.backends, *req.stage_backends.values()])
        ir = built
        config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends, sweep=req.sweep or None, stop_after=req.stop_after or None)
        points = int(sweeps.check(ir, config)["points"]) if config.sweep else 1
        fingerprint = _request_fp(req)
        creds = _credentials(who, None)
        target = {"action": "start", "graph": str(req.graph.get("name") or ""), "backends": list(req.backends), "stage_backends": dict(req.stage_backends)}
    runs.hardware.check_open(who.org_id, who.user_id, config, creds)
    hw_names = hw.hardware_backends(config, creds)
    if not hw_names:
        return {"approval_id": None, "required": False}
    est = runs.hardware.estimate(ir.data, config, points, hw_names)
    if est["micro"] is not None and req.confirm_drain != est["micro"]:
        detail = runs.hardware.approval_required(est, batteries.qpu_estimate(ir.data, config, points, hw_names) if batteries_enabled() else None).detail
        # The same answer as an unconfirmed run (code confirm_drain, with the current figure), so the confirm panel shows it.
        raise HTTPException(409, {**detail, "mismatch": True, "message": "The estimate you confirmed is not the current one. Confirm the new estimate."})
    approval = runs.hardware.create_approval(who.org_id, who.user_id, fingerprint, target, est, via="user")
    return {"approval_id": approval["id"], "expires": approval["expires"], "estimate": est, "required": True}


@app.get("/hardware")
def hardware_status(who: Principal = Depends(current)) -> dict[str, Any]:
    """Real hardware on this server for this org: the switches, the caps and today's QPU seconds."""
    c = hw.config()["caps"]
    return {
        **runs.hardware.switches(),
        "org_kill": runs.hardware.org_killed(who.org_id),
        "caps": c,
        "today": {"user": runs.hardware.used_today(org_id=who.org_id, user_id=who.user_id), "org": runs.hardware.used_today(org_id=who.org_id)},
    }


@app.put("/admin/hardware/kill-switch")
def hardware_kill_switch(req: KillSwitchRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """The platform kill switch for real hardware (platform admins): new runs refused, running ones stopped at their next job."""
    if not is_platform_admin(who):
        raise HTTPException(403, "platform admins only")
    return runs.hardware.set_global_kill(req.on, f"user:{who.user_id}")


@app.put("/admin/orgs/{org_id}/hardware/kill-switch")
def org_hardware_kill_switch(org_id: str, req: KillSwitchRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """One organization's kill switch for real hardware (platform admins): an entitlement grant ``qpu: false``."""
    if not is_platform_admin(who):
        raise HTTPException(403, "platform admins only")
    return runs.hardware.set_org_kill(org_id, req.on, f"user:{who.user_id}", req.reason)


@app.get("/runs/{a}/diff/{b}")
def diff_runs(a: str, b: str, who: Principal = Depends(current)) -> dict[str, Any]:
    from .diff import run_diff

    return run_diff(_own_run(a, who), _own_run(b, who))


@app.post("/compare")
def compare(req: CompareRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """The same IR on several backends, one run each, grouped for comparison."""
    if len(req.backends) < 2:
        raise HTTPException(400, "pick at least two backends to compare")
    _check_backends(req.backends)
    ir, errors, _ = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors})
    compare_id = uuid7()
    workflow = req.workflow.model_dump() if req.workflow else None
    configs = {name: RunConfig(backends=[name], conditions={k: v for k, v in req.conditions.items() if k == name}) for name in dict.fromkeys(req.backends)}
    # Real-hardware members run their gates first: a failed gate starts none of the group.
    gated = {name: (lambda hw_g: hw_g[1](ir, config) if hw_g[0] else None)(_gates(req.graph, config, who)) for name, config in configs.items()}
    for config in configs.values():
        _admit(who, ir, config, use_cache=True, new_runs=len(configs))
    off = ("Skipped: a backend comparison runs the same IR on each backend without checks.", "not_applicable")
    started = []
    for name, config in configs.items():
        started.append({"backend": name, "run_id": _direct("unchecked", who, req.graph, ir, config, lambda i, c: runs.start(i, c, graph=req.graph, workflow=workflow, compare_id=compare_id, org_id=who.org_id, user_id=who.user_id), off=off, gated=gated[name], workflow_id=(workflow or {}).get("id"))})
    return {"compare_id": compare_id, "ir_hash": ir.content_hash, "runs": started}


class DataSweepRequest(BaseModel):
    graph: dict[str, Any]
    #: The Dataset node to vary.
    node: str
    #: Dataset versions to run on (each a number, or "latest").
    versions: list[int | str] = Field(default_factory=list)
    #: Split seeds to run with.
    seeds: list[int] = Field(default_factory=list)
    backends: list[str] = Field(default_factory=lambda: ["menos"])
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    workflow: WorkflowRef | None = None


#: Most runs one data sweep may start.
DATA_SWEEP_MAX = 50


@app.post("/runs/data-sweep")
def data_sweep(req: DataSweepRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """The whole graph once per dataset version × split seed: one run each, grouped as one sweep.

    Unlike a circuit sweep (one stage, re-bound), changing the data changes
    every stage after it, so each point is its own run, with its own artifacts.
    """
    node = next((n for n in req.graph.get("nodes", []) if n.get("id") == req.node), None)
    if node is None or node.get("type") != "dataset":
        raise HTTPException(422, f"{req.node!r} is not a Dataset node of this graph")
    params = node.get("params") or {}
    versions = list(dict.fromkeys(req.versions)) or [params.get("version")]
    seeds = list(dict.fromkeys(req.seeds)) or [int((params.get("split") or {}).get("seed", 0))]
    points = [(v, s) for v in versions for s in seeds]
    if len(points) > DATA_SWEEP_MAX:
        raise HTTPException(422, f"{len(points)} runs; a data sweep starts at most {DATA_SWEEP_MAX} (fewer versions or seeds)")
    _check_backends(req.backends)
    sweep_id = uuid7()
    workflow = req.workflow.model_dump() if req.workflow else None
    config = RunConfig(backends=req.backends, conditions=req.conditions)
    planned = []
    for version, seed in points:
        graph = json.loads(json.dumps(req.graph))
        target = next(n for n in graph["nodes"] if n["id"] == req.node)
        target.setdefault("params", {}).update(version=version, split={**(target["params"].get("split") or {}), "seed": seed})
        target["params"].pop("resolved", None)
        ir, errors, _ = _build(graph, who)
        if ir is None:
            raise HTTPException(422, {"errors": errors, "message": f"version {version}, seed {seed}: the graph does not build"})
        planned.append((version, seed, graph, ir))
    # Real-hardware points run their gates first: a failed gate starts none of the sweep.
    gated = [(lambda hw_g: hw_g[1](ir, config) if hw_g[0] else None)(_gates(graph, config, who)) for _, _, graph, ir in planned]
    for _, _, _, ir in planned:
        _admit(who, ir, config, use_cache=True, new_runs=len(planned))
    off = ("Skipped: a data sweep runs each dataset version and seed without checks.", "not_applicable")
    started = [
        {"version": version, "seed": seed, "run_id": _direct("unchecked", who, graph, ir, RunConfig(backends=req.backends, conditions=req.conditions), lambda i, c, graph=graph: runs.start(i, c, graph=graph, workflow=workflow, compare_id=sweep_id, org_id=who.org_id, user_id=who.user_id), off=off, gated=items, workflow_id=(workflow or {}).get("id"))}
        for (version, seed, graph, ir), items in zip(planned, gated, strict=True)
    ]
    return {"sweep_id": sweep_id, "node": req.node, "points": started}


def _scalars(result: dict[str, Any] | None) -> dict[str, float]:
    """A run's numeric outputs, flattened (``node.port`` or ``node.port.field``), for a sweep table."""
    out: dict[str, float] = {}
    for t in (result or {}).get("results") or []:
        key, value = f"{t['node']}.{t['port']}", t.get("value")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = float(value)
        elif isinstance(value, dict) and not value.get("$table"):
            for k, v in value.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("evaluations", "iterations"):
                    out[f"{key}.{k}"] = float(v)
    return out


@app.get("/runs/data-sweep/{sweep_id}")
def get_data_sweep(sweep_id: str, node: str = "", who: Principal = Depends(current)) -> dict[str, Any]:
    """Each point's dataset version, split seed, status and numeric results."""
    members = sorted(runs.store.list(org_id=who.org_id, compare_id=sweep_id, limit=DATA_SWEEP_MAX), key=lambda r: r["created"])
    if not members:
        raise HTTPException(404, "unknown sweep")
    if not node:
        raise HTTPException(422, "name the Dataset node (?node=…)")
    points = []
    for summary in members:
        rec = runs.get(summary["id"]) or summary
        ds = next((n for n in (rec.get("graph") or {}).get("nodes", []) if n.get("id") == node), {}).get("params") or {}
        resolved = ((rec.get("ir") or {}).get("nodes") or {}).get(node, {}).get("params", {}).get("resolved") or {}
        points.append(
            {
                "run_id": rec["id"],
                "status": rec.get("status"),
                "error": rec.get("error"),
                "version": resolved.get("version", ds.get("version")),
                "seed": (ds.get("split") or {}).get("seed"),
                "results": _scalars(rec.get("result")) if rec.get("status") == "succeeded" else {},
            }
        )
    return {"sweep_id": sweep_id, "node": node, "points": points, "done": all(p["status"] in ("succeeded", "failed", "cancelled") for p in points)}


@app.get("/compare/{compare_id}")
def get_compare(compare_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    """Each backend's distributions, and their TVD to the first backend's."""
    from .diff import distributions, tvd

    members = sorted(runs.store.list(org_id=who.org_id, compare_id=compare_id, limit=50), key=lambda r: r["created"])
    if not members:
        raise HTTPException(404, "unknown comparison")
    out = []
    reference: dict[str, dict[str, float]] | None = None
    for summary in members:
        rec = runs.get(summary["id"]) or summary
        dists = distributions(rec.get("result"))
        if reference is None and rec.get("status") == "succeeded":
            reference = dists
        out.append(
            {
                "run_id": rec["id"],
                "backend": (rec.get("backends") or ["?"])[0],
                "status": rec.get("status"),
                "error": rec.get("error"),
                "distributions": dists,
                "metadata": [s.get("metadata") for s in (rec.get("result") or {}).get("stages", []) if s.get("metadata")],
            }
        )
    for entry in out:
        if reference is not None and entry["status"] == "succeeded":
            entry["tvd_to_first"] = {k: tvd(reference[k], v) for k, v in entry["distributions"].items() if k in reference}
    return {"compare_id": compare_id, "runs": out, "done": all(e["status"] in DONE for e in out)}


@app.websocket("/runs/{run_id}/log")
async def run_log(ws: WebSocket, run_id: str) -> None:
    await ws.accept()
    try:
        who = principal_for_websocket(accounts, ws)
    except HTTPException as exc:
        await ws.send_json({"type": "error", "message": str(exc.detail)})
        await ws.close(code=1008)  # policy violation: not signed in
        return
    stored = runs.store.get(run_id)
    if stored is None or stored.get("org_id") != who.org_id:
        await ws.send_json({"type": "error", "message": "unknown run"})
        await ws.close()
        return
    try:
        if stored["status"] in STOPPED:
            await _replay(ws, run_id)
            return
        # Live: relay events as they arrive (blocking reads, off the event loop).
        cursor, sent = "", 0
        while True:
            aevents = getattr(runs.jobs, "aevents", None)
            if aevents is not None:
                events, cursor = await aevents(run_id, cursor, 1000)
            else:
                events, cursor = await asyncio.to_thread(runs.jobs.events, run_id, cursor, 1000)
            for e in events:
                await ws.send_json(e)
                if e.get("type") == "status":
                    await ws.close()
                    return
                sent += 1
            if not events:
                rec = runs.store.get(run_id)
                if rec is not None and rec["status"] in STOPPED:
                    # Its live events are gone (e.g. expired); finish from the store.
                    await _replay(ws, run_id, skip=sent)
                    return
    except WebSocketDisconnect:
        return


async def _replay(ws: WebSocket, run_id: str, skip: int = 0) -> None:
    rec = runs.store.get(run_id) or {}
    for e in (rec.get("events") or [])[skip:]:
        await ws.send_json(e)
    await ws.send_json({"type": "status", "status": rec.get("status", "failed")})
    await ws.close()


class ImportRequest(BaseModel):
    language: str
    source: str
    #: Qiskit only: run the code in the isolated sandbox instead of parsing it.
    sandbox: bool = False


@app.post("/circuits/import")
def circuits_import(req: ImportRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Circuit-block ops from OpenQASM 3, Qiskit or PennyLane source.

    Source is parsed, never executed by the API. With ``sandbox`` (Qiskit), the
    code runs in a container with no network and CPU/memory/time limits, and
    only the OpenQASM 3 it prints comes back.
    """
    from .importers import ImportRejected, import_circuit
    from .qasm import parse_qasm3
    from .sandbox import SandboxError, run_qiskit, status

    if req.sandbox:
        if closed.production():
            raise closed.not_in_this_release("Running imported code in the sandbox", SANDBOX_HINT)
        if req.language != "qiskit":
            raise HTTPException(422, {"errors": [{"code": "sandbox", "message": "The sandbox imports Qiskit code only."}]})
        try:
            out = run_qiskit(req.source)
            return {**parse_qasm3(out["qasm3"]), "imported_via": "sandbox", "qasm3": out["qasm3"]}
        except SandboxError as exc:
            raise HTTPException(exc.status, {"errors": [{"code": "sandbox", "message": str(exc)}]}) from exc
        except Exception as exc:
            raise HTTPException(422, {"errors": [{"code": "import_failed", "message": str(exc)}]}) from exc
    try:
        if req.language == "qasm3":
            return parse_qasm3(req.source)
        return import_circuit(req.language, req.source)
    except ImportRejected as exc:
        sandbox = req.language == "qiskit" and status()["available"]
        raise HTTPException(422, {"errors": [{"code": "import_rejected", "message": str(exc)}], "sandbox_available": sandbox}) from exc
    except Exception as exc:
        raise HTTPException(422, {"errors": [{"code": "import_failed", "message": str(exc)}]}) from exc


#: The code-import sandbox needs the Docker socket: not in this release for production (Phase 2.5).
SANDBOX_HINT = "Paste OpenQASM 3, Qiskit or PennyLane source: it is parsed, never run. The sandbox runs on a laptop install only."


@app.get("/sandbox")
def sandbox_status(who: Principal = Depends(current)) -> dict[str, Any]:
    """Whether Qiskit code can be imported by running it in an isolated container."""
    from .sandbox import status

    if closed.production():
        raise closed.not_in_this_release("The code-import sandbox", SANDBOX_HINT)

    return status()


@app.post("/qasm/parse")
def qasm_parse(req: QasmRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    from .qasm import parse_qasm3

    try:
        return parse_qasm3(req.source)
    except Exception as exc:
        raise HTTPException(422, {"errors": [{"code": "qasm_parse", "message": str(exc)}]}) from exc


# -- accounts ------------------------------------------------------------------------------------


class DevLoginRequest(BaseModel):
    email: str | None = None
    name: str | None = None
    #: Sign in as the built-in local user (the projects made with sign-in off).
    local: bool = False


class OrgRequest(BaseModel):
    name: str


class MemberRequest(BaseModel):
    email: str
    role: str = "member"


@app.get("/auth/config")
def auth_config() -> dict[str, Any]:
    """There is no sign-in: always ``off`` (the single local user); ``dev`` only in the test suite."""
    from . import github_auth

    mode = auth_mode()
    out: dict[str, Any] = {"mode": mode}
    if github_auth.config() is not None:
        out["github"] = True  # the account menu offers "Sign in with GitHub"
    return out


_GITHUB_LOG = logging.getLogger("qstudio.auth")


def _github_back(cfg: Any, **fragment: str) -> RedirectResponse:
    """Back to the app. The result rides in the URL fragment: it never reaches a server, a log or a Referer."""
    from urllib.parse import urlencode

    resp = RedirectResponse(f"{cfg.app_origin}/#{urlencode(fragment)}", status_code=303)
    resp.delete_cookie("qs_gh_nonce", path="/")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/auth/github/login")
def github_login() -> Response:
    """Send the browser to GitHub to sign in (Sign in with GitHub). 404 when GitHub sign-in is not set up."""
    from . import github_auth

    cfg = github_auth.config()
    if cfg is None:
        raise HTTPException(404, {"code": "not_configured", "message": "GitHub sign-in is not set up on this server"})
    url, nonce = github_auth.begin(accounts, cfg)
    resp = RedirectResponse(url, status_code=303)
    resp.set_cookie(github_auth.NONCE_COOKIE, nonce, max_age=github_auth.STATE_TTL, httponly=True, samesite="lax", secure=cfg.secure, path="/")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/auth/github/callback")
def github_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None) -> Response:
    """GitHub sends the browser here. Verify the state and nonce, sign the person in, go back to the app."""
    from . import github_auth

    cfg = github_auth.config()
    if cfg is None:
        raise HTTPException(404, {"code": "not_configured", "message": "GitHub sign-in is not set up on this server"})
    try:
        github_auth.check_state(accounts, state, request.cookies.get(github_auth.NONCE_COOKIE))
        if error or not code:
            raise github_auth.GitHubAuthError("denied", f"GitHub returned error={error!r}")
        token = github_auth.sign_in(accounts, github_auth.fetch_profile(cfg, code))
    except github_auth.GitHubAuthError as exc:
        _GITHUB_LOG.warning("GitHub sign-in failed (%s): %s", exc.code, exc.detail)
        return _github_back(cfg, github_error=exc.code)
    return _github_back(cfg, github_session=token)


class WsTicketRequest(BaseModel):
    path: str


@app.post("/auth/ws-ticket")
def ws_ticket(req: WsTicketRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """A single-use, 30-second ticket for one WebSocket path (use it as ?ticket=, instead of the token)."""
    from .auth import issue_ws_ticket

    return issue_ws_ticket(accounts, who, req.path)


@app.post("/auth/dev/login")
def dev_login(req: DevLoginRequest) -> dict[str, Any]:
    if auth_mode() != "dev":
        raise HTTPException(404, "dev sign-in is only available with QSTUDIO_AUTH=dev")
    if req.local:
        token = accounts.dev_login(None, None, local=True)
        return {**token, **accounts.principal(token["user_id"], None).to_json()}
    email = (req.email or "").strip()
    if "@" not in email or len(email) > 200:
        raise HTTPException(422, "a dev sign-in needs an email address")
    token = accounts.dev_login(email, req.name)
    return {**token, **accounts.principal(token["user_id"], None).to_json()}


@app.get("/me")
def me(who: Principal = Depends(current)) -> dict[str, Any]:
    out: dict[str, Any] = {**who.to_json(), "auth": auth_mode(), "provider": who.provider, "batteries": batteries_enabled(), "profile": batteries.effective_profile(who), "platform_admin": is_platform_admin(who)}
    if batteries_enabled():
        plan_key, _ = batteries.plan_of(who.org_id)
        from .batteries import config as battery_config

        plan = battery_config().plan(plan_key)
        out["plan"] = {"key": plan_key, "name": plan["name"], "color": plan["color"]}
    return out


class ProfileRequest(BaseModel):
    badge: bool | None = None
    ring: bool | None = None
    canvas_theme: str | None = None
    node_color: str | None = None
    share_accent: str | None = None


@app.put("/me/profile")
def me_profile(req: ProfileRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Cosmetic perks: each needs a plan that includes it; settings outside it are refused."""
    batteries.set_profile(who, req.model_dump(exclude_unset=True))
    return batteries.effective_profile(who)


@app.post("/orgs")
def create_org(req: OrgRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    name = req.name.strip()
    if not name or len(name) > 80:
        raise HTTPException(422, "an organisation needs a name (up to 80 characters)")
    return accounts.create_org(name, who.user_id)


@app.get("/orgs/{org_id}/members")
def org_members(org_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
    if who.role_in(org_id) is None:
        raise HTTPException(404, "unknown organisation")
    return accounts.members(org_id)


@app.post("/orgs/{org_id}/members")
def add_member(org_id: str, req: MemberRequest, who: Principal = Depends(current)) -> list[dict[str, Any]]:
    if who.role_in(org_id) != "admin":
        raise HTTPException(403, "only an org admin can add members")
    if req.role not in ("admin", "member"):
        raise HTTPException(422, "role must be admin or member")
    user = accounts.user_by_email(req.email)
    if user is None:
        raise HTTPException(404, "no user with that email has signed in yet")
    members = accounts.members(org_id)
    if not any(m["id"] == user["id"] for m in members):
        batteries.check_seat(org_id, len(members))
    accounts.add_member(org_id, user["id"], req.role)
    return accounts.members(org_id)


# -- library -------------------------------------------------------------------------------------

from .library import Library, LibraryError  # noqa: E402
from .shares import ShareError, Shares  # noqa: E402

library = Library(store)
shares = Shares(store)


class LibraryRequest(BaseModel):
    name: str
    version: str = "1.0.0"
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    visibility: str = "private"
    node: dict[str, Any]


def _library_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except LibraryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post("/library")
def library_create(req: LibraryRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    if req.visibility == "private":
        batteries.check_private_library(who.org_id)
    if req.node.get("type") == "circuit_block" and (req.node.get("params") or {}).get("promoted") and not verifications.passed(who.org_id, req.node):
        # A Subroutine is reused as a known unitary: it must have passed Verify first.
        raise HTTPException(409, "Promoting a block to a Subroutine needs a passing verification of this exact version first: use Verify on the block, then save it.")
    return _library_call(library.create, who, req.model_dump())


# -- verification (Verify button, badges) ------------------------------------------------------
from .verify import Verifications, VerifyError  # noqa: E402

verifications = Verifications(store)


class VerifyRequest(BaseModel):
    graph: dict[str, Any]
    node: str
    #: What the block should do: truth_table {marked}, circuit {qasm3} or matrix {matrix}.
    spec: dict[str, Any]


class VerifyStatusRequest(BaseModel):
    graph: dict[str, Any]


@app.post("/verify")
def verify_block(req: VerifyRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Check one block's circuit against a spec (exact, up to global phase) and record the result."""
    try:
        return verifications.verify(who, req.graph, req.node, req.spec)
    except VerifyError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post("/verify/status")
def verify_status(req: VerifyStatusRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Per node: verified, failed or none, for the version of the block in this graph."""
    return verifications.status(who, req.graph)


@app.get("/library")
def library_list(q: str | None = None, scope: str = "all", who: Principal = Depends(current)) -> list[dict[str, Any]]:
    return _library_call(library.list, who, q, scope)


@app.get("/library/{item_id}")
def library_get(item_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    return _library_call(library.get, who, item_id)


@app.patch("/library/{item_id}")
def library_update(item_id: str, body: dict[str, Any], who: Principal = Depends(current)) -> dict[str, Any]:
    if body.get("visibility") == "private":
        batteries.check_private_library(who.org_id)
    return _library_call(library.update, who, item_id, body)


@app.delete("/library/{item_id}")
def library_delete(item_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    _library_call(library.delete, who, item_id)
    return {"deleted": item_id}


# -- share links and forks -----------------------------------------------------------------------


class ShareRequest(BaseModel):
    doc: dict[str, Any]
    run_id: str | None = None


def _share_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except ShareError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post("/shares")
def share_create(req: ShareRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Share a snapshot; a run's results go with it only if that run is of this exact graph."""
    run_id = req.run_id
    note = None
    if run_id is not None:
        rec = _own_run(run_id, who)
        ir, _, _ = _build(req.doc.get("graph") or {})
        if ir is None or rec.get("ir_hash") != ir.content_hash or rec.get("status") != "succeeded":
            run_id, note = None, "The latest run was of a different version of this graph, so no results were attached."
    out = _share_call(shares.create, who, req.doc, run_id)
    return {**out, "run_id": run_id, **({"note": note} if note else {})}


@app.get("/shares")
def share_list(who: Principal = Depends(current)) -> list[dict[str, Any]]:
    return shares.mine(who)


@app.get("/shares/{token}")
def share_read(token: str) -> dict[str, Any]:
    """Public to whoever holds the link: the snapshot and its run's results."""
    out = _share_call(shares.read, token)
    run = out.get("run")
    if run and (run.get("result") or {}).get("offloaded"):
        full = runs.get(run["id"])
        run["result"] = full["result"] if full else run["result"]
    owner = store.query("SELECT owner_id FROM shares WHERE token = ?", (token,))
    accent = None
    if owner:
        try:
            accent = batteries.effective_profile(accounts.principal(owner[0]["owner_id"], None))["share_accent"]
        except HTTPException:
            accent = None
    return {**out, "accent": accent}


@app.post("/shares/{token}/fork")
def share_fork(token: str, who: Principal = Depends(current)) -> dict[str, Any]:
    return _share_call(shares.fork, who, token)


@app.delete("/shares/{token}")
def share_revoke(token: str, who: Principal = Depends(current)) -> dict[str, Any]:
    _share_call(shares.revoke, who, token)
    return {"revoked": token}


# -- export --------------------------------------------------------------------------------------


class ExportRequest(BaseModel):
    graph: dict[str, Any]
    format: str
    name: str = "workflow"
    #: A run of this graph whose results feed circuits built from earlier stages.
    run_id: str | None = None
    #: Canvas positions, kept in a ``.qgraph.yaml`` export.
    layout: dict[str, Any] | None = None
    description: str | None = None


@app.post("/graphs/export")
def graph_export(req: ExportRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Files that run the workflow's circuits without Qaulium Studio, or the graph as ``.qgraph.yaml``."""
    from .export import ExportError, export

    if req.format == "qgraph":
        # The graph itself, as the CLI's `qstudio sync` keeps it: nothing is built or run.
        from qstudio.qgraph import dumps

        name = req.name or req.graph.get("name") or "workflow"
        text = dumps({"graph": req.graph, "layout": req.layout or {}, "name": name, "description": req.description or ""})
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workflow"
        return {"ir_hash": None, "run_id": None, "files": [{"filename": f"{slug}.qgraph.yaml", "content": text, "media_type": "application/yaml"}]}

    ir, errors, _ = _build(req.graph, who)
    if ir is None:
        raise HTTPException(422, {"errors": errors})
    run = None
    if req.run_id:
        run = _own_run(req.run_id, who)
        if run.get("ir_hash") != ir.content_hash:
            raise HTTPException(409, "that run was of a different version of this graph; run it again first")
        if run.get("status") != "succeeded":
            raise HTTPException(409, "that run did not succeed")
    try:
        files = export(req.name, ir, req.format, run)
    except ExportError as exc:
        raise HTTPException(422, {"errors": [{"code": "export", "message": str(exc)}]}) from exc
    return {"ir_hash": ir.content_hash, "run_id": run["id"] if run else None, "files": files}


# -- secrets -------------------------------------------------------------------------------------


class SecretRequest(BaseModel):
    value: str


def _vault_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except VaultError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


def _admin(who: Principal) -> None:
    if who.role_in(who.org_id) != "admin":
        raise HTTPException(403, "only an org admin can change secrets")


@app.get("/secrets")
def secrets_list(who: Principal = Depends(current)) -> list[dict[str, Any]]:
    """Names and dates of this org's secrets; values are never returned."""
    return runs.vault.names(who.org_id)


@app.put("/secrets/{name}")
def secrets_put(name: str, req: SecretRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Store (or replace) a secret, encrypted at rest. Runs of this org receive it at execution."""
    _admin(who)
    return _vault_call(runs.vault.put, who.org_id, name, req.value)


@app.delete("/secrets/{name}")
def secrets_delete(name: str, who: Principal = Depends(current)) -> dict[str, Any]:
    _admin(who)
    runs.vault.delete(who.org_id, name)
    return {"deleted": name}


# -- batteries -----------------------------------------------------------------------------------


def _need_batteries() -> None:
    if not batteries_enabled():
        raise HTTPException(404, "Batteries are off on this server (QSTUDIO_BATTERIES=off, or authentication is off).")


@app.get("/batteries")
def battery_status(who: Principal = Depends(current)) -> dict[str, Any]:
    """The active org's charge (from the ledger), plan, perks, period, alerts, gifts and boosts."""
    return batteries.status(who)


@app.get("/batteries/config")
def battery_config_view(who: Principal = Depends(current)) -> dict[str, Any]:
    """What a battery buys (batteries.yaml) and the plans with their perks (plans.yaml, with admin recharge overrides)."""
    from .batteries import billing, effective_plans
    from .batteries import config as battery_config

    # The plans with any admin override of a plan's recharge and rollover cap (admin contract 2.1.0).
    return {**battery_config().to_json(), "plans": effective_plans(store), "enabled": batteries_enabled(), "billing": billing()}


@app.get("/batteries/ledger")
def battery_ledger(limit: int = 100, who: Principal = Depends(current)) -> list[dict[str, Any]]:
    _need_batteries()
    return batteries.ledger(who.org_id, limit)


@app.get("/batteries/usage")
def battery_usage(days: int = 30, who: Principal = Depends(current)) -> dict[str, Any]:
    """Drains vs recharges per day, breakdowns, and the top draining workflows with hints."""
    _need_batteries()
    return batteries.usage(who.org_id, days)


class BudgetRequest(BaseModel):
    #: A member's id, or null for the org-wide budget.
    user_id: str | None = None
    #: Batteries per billing month; null removes the budget.
    monthly_cap: float | None = None


@app.put("/batteries/budgets")
def battery_budget(req: BudgetRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    _need_batteries()
    if who.role_in(who.org_id) != "admin":
        raise HTTPException(403, "only an org admin can set budgets")
    if req.user_id and not any(m["id"] == req.user_id for m in accounts.members(who.org_id)):
        raise HTTPException(404, "not a member of this org")
    from .batteries import batteries as to_batteries

    return {("org" if k == "" else k): to_batteries(v) for k, v in batteries.set_budget(who.org_id, req.user_id, req.monthly_cap).items()}


class GiftRequest(BaseModel):
    amount: float
    #: A user (their personal workspace receives it) ...
    to_email: str | None = None
    #: ... or an org (a class, a team) you belong to.
    to_org: str | None = None
    note: str = ""


def _once(who: Principal, key: str | None, scope: str, fingerprint: str, new_id: str, do: Callable[[str], dict[str, Any]], replay: Callable[[str], dict[str, Any] | None]) -> dict[str, Any]:
    """An ``Idempotency-Key`` on a request that moves Batteries (Phase 2.5 M5): the first request with the key does
    the work under ``new_id``; a repeat (a retry, a double click) gets the first one's result and moves nothing
    again. The same key on a different request is refused (422). Keys share the run-start table (``run_requests``,
    ``hardware.claim_request``), namespaced by ``scope``; ``run_id`` holds the id of what the first request made."""
    if not key:
        return do(new_id)
    prior = hw.claim_request(store, who.org_id, who.user_id, f"{scope}:{key}", f"{scope}:{fingerprint}", new_id)
    if prior is not None:
        done = replay(prior)
        if done is None:
            raise HTTPException(409, {"code": "idempotency_in_progress", "message": "The first request with this Idempotency-Key is still being handled; retry shortly."})
        return {**done, "replayed": True}
    try:
        return do(new_id)
    except BaseException:
        hw.release_request(store, who.org_id, who.user_id, f"{scope}:{key}", new_id)  # a failed request gives its key back
        raise


def _gift_replay(gift_id: str) -> dict[str, Any] | None:
    from .batteries import batteries as as_batteries

    rows = store.query("SELECT id, amount, to_org FROM gifts WHERE id = ?", (gift_id,))
    return {"id": rows[0]["id"], "batteries": as_batteries(rows[0]["amount"]), "to_org": rows[0]["to_org"]} if rows else None


@app.post("/batteries/gifts")
def battery_gift(req: GiftRequest, who: Principal = Depends(current), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict[str, Any]:
    """Give Batteries to a user or an org. ``Idempotency-Key`` (recommended): a repeat gives nothing twice."""
    _need_batteries()
    if bool(req.to_email) == bool(req.to_org):
        raise HTTPException(422, "gift to one user (to_email) or one org (to_org)")
    if req.to_email:
        user = accounts.user_by_email(req.to_email)
        if user is None:
            raise HTTPException(404, "no user with that email has signed in yet")
        personal = next((o for o in accounts.orgs_of(user["id"]) if o["personal"]), None)
        if personal is None:
            raise HTTPException(404, "that user has no personal workspace")
        to_org, to_user = personal["id"], user["id"]
    else:
        if who.role_in(str(req.to_org)) is None:
            raise HTTPException(404, "you can gift to an org you belong to (a class or team), or to a user by email")
        to_org, to_user = str(req.to_org), None
    fingerprint = json.dumps([to_org, to_user, req.amount, req.note], separators=(",", ":"))
    return _once(who, idempotency_key, "gift", fingerprint, f"g-{uuid7()}", lambda gid: batteries.gift(who, to_org, to_user, req.amount, req.note, gift_id=gid), _gift_replay)


@app.post("/batteries/gifts/{gift_id}/seen")
def battery_gift_seen(gift_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    _need_batteries()
    batteries.gift_seen(who, gift_id)
    return {"seen": gift_id}


class BoostRequest(BaseModel):
    to_org: str
    amount: float


@app.post("/batteries/boosts")
def battery_boost(req: BoostRequest, who: Principal = Depends(current), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict[str, Any]:
    """Move batteries from the active org into a team workspace; its boost level adds perks.
    ``Idempotency-Key`` (recommended): a repeat moves nothing twice."""
    _need_batteries()
    if idempotency_key:
        from .batteries import batteries as as_batteries

        def replay(boost_id: str) -> dict[str, Any] | None:
            rows = store.query("SELECT id, amount, to_org FROM boosts WHERE id = ?", (boost_id,))
            return {"id": rows[0]["id"], "batteries": as_batteries(rows[0]["amount"]), **batteries.boost_state(rows[0]["to_org"])} if rows else None

        fingerprint = json.dumps([req.to_org, req.amount], separators=(",", ":"))
        return _once(who, idempotency_key, "boost", fingerprint, f"b-{uuid7()}", lambda bid: batteries.boost(who, req.to_org, req.amount, boost_id=bid), replay)
    return batteries.boost(who, req.to_org, req.amount)


@app.get("/orgs/{org_id}/boosts")
def org_boosts(org_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
    _need_batteries()
    if who.role_in(org_id) is None:
        raise HTTPException(404, "unknown organisation")
    return batteries.boost_state(org_id)


# -- platform admin (plans are assigned here; there are no payments) -----------------------------


def _platform_admin(who: Principal) -> None:
    # Closed in production (Phase 2.5, answer Q4): Qaulium Admin, with its roles, four-eyes approvals and audit
    # log, is the only admin interface there. These routes stay for a laptop or a staging server.
    if (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production":
        raise HTTPException(404, {"code": "not_in_this_release", "message": "Not found.", "hint": "Plans and batteries are managed in Qaulium Admin."})
    if not is_platform_admin(who):
        raise HTTPException(403, "platform admins only (QSTUDIO_ADMINS)")


@app.get("/admin/orgs")
def admin_orgs(who: Principal = Depends(current)) -> list[dict[str, Any]]:
    _platform_admin(who)
    _need_batteries()
    out = []
    for org in store.query("SELECT id, name, personal, created FROM orgs ORDER BY created", ()):
        plan, _ = batteries.plan_of(org["id"])
        out.append({**org, "plan": plan, "level": batteries.level(org["id"]) / 1_000_000})
    return out


class PlanRequest(BaseModel):
    plan: str


@app.put("/admin/orgs/{org_id}/plan")
def admin_plan(org_id: str, req: PlanRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    """Assign a plan: perks change now, and a new billing period starts with its recharge."""
    _platform_admin(who)
    _need_batteries()
    if not store.query("SELECT 1 FROM orgs WHERE id = ?", (org_id,)):
        raise HTTPException(404, "unknown organisation")
    return batteries.set_plan(org_id, req.plan, who.user_id)


class GrantRequest(BaseModel):
    amount: float
    note: str = ""


@app.post("/admin/orgs/{org_id}/grant")
def admin_grant(org_id: str, req: GrantRequest, who: Principal = Depends(current)) -> dict[str, Any]:
    _platform_admin(who)
    _need_batteries()
    if not store.query("SELECT 1 FROM orgs WHERE id = ?", (org_id,)):
        raise HTTPException(404, "unknown organisation")
    batteries.grant(org_id, req.amount, req.note, who.user_id)
    return {"org_id": org_id, "level": batteries.level(org_id) / 1_000_000}


# -- workflow documents (qstudio sync <-> the canvas) ---------------------------------------
from .workflows import WorkflowError, Workflows  # noqa: E402

workflows = Workflows(store)


class WorkflowCreate(BaseModel):
    doc: dict[str, Any]
    #: Where it came from (e.g. the synced file's name).
    source: str | None = None


class WorkflowSave(BaseModel):
    doc: dict[str, Any]
    #: The version this edit was based on; an older one is refused with the current document.
    base_version: int


def _workflow_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except WorkflowError as exc:
        if exc.status == 409:
            return JSONResponse({"detail": {"message": str(exc), "conflict": True, "current": exc.current}}, status_code=409)
        raise HTTPException(exc.status, str(exc)) from exc


@app.get("/workflows")
def workflows_list(who: Principal = Depends(current)) -> Any:
    return workflows.list(who)


@app.post("/workflows")
def workflows_create(req: WorkflowCreate, who: Principal = Depends(current)) -> Any:
    return _workflow_call(workflows.create, who, req.doc, req.source)


@app.get("/workflows/{wf_id}")
def workflows_get(wf_id: str, who: Principal = Depends(current)) -> Any:
    return _workflow_call(workflows.get, who, wf_id)


@app.put("/workflows/{wf_id}")
def workflows_save(wf_id: str, req: WorkflowSave, who: Principal = Depends(current)) -> Any:
    return _workflow_call(workflows.save, who, wf_id, req.doc, req.base_version)


@app.delete("/workflows/{wf_id}")
def workflows_delete(wf_id: str, who: Principal = Depends(current)) -> Any:
    _workflow_call(workflows.delete, who, wf_id)
    return {"deleted": wf_id}


@app.websocket("/workflows/{wf_id}/watch")
async def workflows_watch(ws: WebSocket, wf_id: str) -> None:
    """Pushes the document each time its version changes (the canvas follows a synced file)."""
    await ws.accept()
    try:
        who = principal_for_websocket(accounts, ws)
    except HTTPException as exc:
        await ws.send_json({"type": "error", "message": str(exc.detail)})
        await ws.close(code=1008)  # policy violation: not signed in
        return
    try:
        seen = -1
        while True:
            version = await asyncio.to_thread(workflows.version, who.org_id, wf_id)
            if version is None:
                await ws.send_json({"type": "error", "message": "unknown workflow"})
                await ws.close()
                return
            if version != seen:
                seen = version
                await ws.send_json({"type": "version", **(await asyncio.to_thread(workflows.get, who, wf_id))})
            await asyncio.sleep(0.5)
    except (WebSocketDisconnect, HTTPException):
        return
