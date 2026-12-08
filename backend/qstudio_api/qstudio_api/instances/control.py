"""The control plane for deployed instances.

An **instance** is a named, addressable service in one environment
(development, staging, production) of an org. Its URL is
``http://<id>.localhost`` (and ``/i/<id>/``); its id never changes, so
neither do its URL and keys across deployments and rollbacks.

A **deployment** is one immutable version: the graph, its IR, and the image
built from them. Deploying builds an image (logs stream to the timeline),
starts the new replicas, waits for their health checks, then retires the old
ones. Rollback starts an earlier deployment's image again; promote copies a
deployment to the same-named instance of another environment, image and all.

Laptop safety: per-size CPU and memory limits, a cap on running replicas,
and idle instances go to sleep (containers stopped) until the next request.
A running replica drains its size's batteries per hour into the ledger;
a sleeping one drains nothing. Every number here comes from the database,
the ledger or the Docker API.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import qstudio_config
import re
import secrets
import statistics
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from qstudio_build import get_build_factory
from qstudio_exec import backend_names, get_backend

from .. import secret_keys
from ..auth import Principal
from ..buildinfo import checkout_root, running_source
from ..batteries import Batteries, BatteryError, batteries, micro, plan_limit, stage_cost
from ..batteries import enabled as batteries_enabled
from ..diff import graph_diff
from ..security_gate import signoff
from ..store import SqlStore, uuid7
from ..sweeps import SqlPointCache
from ..vault import VaultError, seal, unseal
from .drivers import DeploymentDriver, DriverError, Spec, driver_name, make_driver, unreachable
from .hints import hint_for
from .interface import input_schema, output_schema

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
VAR_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
#: Variables an instance may not override (its own wiring).
RESERVED_VARS = {"QSTUDIO_MENOS_THREADS", "QSTUDIO_MENOS_MEMORY_MB", "QSTUDIO_MENOS_TIME_BUDGET_S", "OPENBLAS_NUM_THREADS", "QSTUDIO_INSTANCE_TOKEN", "QSTUDIO_CONTROL_URL", "QSTUDIO_WEBHOOK_SECRET", "QSTUDIO_INSTANCE_VARIABLES", "QSTUDIO_MAX_SIM_QUBITS", "QSTUDIO_INSTANCE_BUNDLE", "HOME", "PATH"}
_JSON = ("conditions", "graph", "ir")


class InstanceError(Exception):
    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        hint = extra.pop("hint", None) or hint_for(message)
        self.detail = {"message": message, **({"hint": hint} if hint else {}), **extra}


def _config_path() -> Path:
    if qstudio_config.environ.get("QSTUDIO_INSTANCES_CONFIG"):
        return Path(qstudio_config.environ["QSTUDIO_INSTANCES_CONFIG"])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / "config" / "instances.yaml").exists():
            return base / "config" / "instances.yaml"
    raise RuntimeError("config/instances.yaml not found; set QSTUDIO_INSTANCES_CONFIG")


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    cfg = yaml.safe_load(_config_path().read_text())
    for key in ("sizes", "environments", "max_running_instances", "sleep_after_minutes"):
        if key not in cfg:
            raise RuntimeError(f"instances.yaml lacks {key!r}")
    return cfg


def templates_dir() -> Path | None:
    if qstudio_config.environ.get("QSTUDIO_TEMPLATES_DIR"):
        return Path(qstudio_config.environ["QSTUDIO_TEMPLATES_DIR"])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        for rel in ("templates/workflows", "templates"):
            if (base / rel).is_dir() and any((base / rel).glob("*.qstudio.json")):
                return base / rel
    return None


#: Renamed templates: the old id still names the template (links and scripts that used it keep working).
TEMPLATE_ALIASES = {"vqe-demo": "vqe-zz-x-field", "qml-qnn-diabetes": "qml-qnn-penguins"}


def templates() -> dict[str, dict[str, Any]]:
    d = templates_dir()
    if d is None:
        return {}
    out = {}
    for p in sorted(d.glob("*.qstudio.json")):
        doc = json.loads(p.read_text())
        out[p.name.removesuffix(".qstudio.json")] = doc
    return out


#: The port this API process listens on (set from the first request; compose sets the URL).
_api_port: list[int] = []
#: ``host:port`` this process also listens on inside the instances network (set by ``qstudio serve``).
_gateway_listener: list[str] = []


def control_url() -> str:
    """How instance containers reach this API.

    Compose sets QSTUDIO_CONTROL_URL (``http://<project>-api:8000``, an alias unique per stack). An API started with
    ``qstudio serve`` listens on the instances network's gateway too, and that
    address is used. Otherwise ``host.docker.internal``, which only answers if
    the API listens beyond loopback (the deploy preflight says so if not).
    """
    if qstudio_config.environ.get("QSTUDIO_CONTROL_URL"):
        return qstudio_config.environ["QSTUDIO_CONTROL_URL"]
    if _gateway_listener:
        return f"http://{_gateway_listener[0]}"
    return f"http://host.docker.internal:{_api_port[0] if _api_port else 8000}"


def public_port() -> str:
    """The port in instance URLs: QSTUDIO_PUBLIC_PORT (compose: Caddy's), else this API's own."""
    return qstudio_config.environ.get("QSTUDIO_PUBLIC_PORT") or str(_api_port[0] if _api_port else 8000)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s or "instance")[:24].strip("-")


class Instances:
    def __init__(self, store: SqlStore, batteries_: Batteries, driver: DeploymentDriver | None = None) -> None:
        self.store = store
        self.batteries = batteries_
        #: Set by Compute: env bound by reference for the instance behind a workflow service (decision 6).
        self.bound_env: Any = None
        cfg = config()
        self.driver: DeploymentDriver = driver or make_driver(driver_name(cfg), cfg.get("network", "qstudio-instances"))
        if getattr(self.driver, "audit_hook", False) is None:
            # Drivers that report security-relevant actions (railway: a public domain it removed).
            self.driver.audit_hook = self._driver_audit  # type: ignore[attr-defined]
        self._logs: dict[str, list[str]] = {}
        self._rr: dict[str, int] = {}
        self._windows: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._waking: dict[str, threading.Event] = {}
        self._stop = threading.Event()
        #: Replica URLs being drained before a scale-down (Compute): the gateway sends them no new requests.
        self.draining: set[str] = set()
        #: The org's datasets and artifacts (set by the API): deploys pin Dataset
        #: nodes, and instances read tables and save job artifacts through them.
        self.datasets: Any = None
        self.artifacts: Any = None
        #: ``(org, graph) -> graph`` pinning Dataset and Load model nodes (set by the API).
        self.resolve_graph: Any = None

    def _driver_audit(self, instance_id: str, action: str, detail: dict[str, Any], result: str) -> None:
        """A driver's action in the platform audit log (never a secret value)."""
        from .. import audit

        row = self.row(instance_id)
        audit.ensure(self.store)
        audit.record(
            self.store,
            actor=f"driver:{self.driver.name}",
            org_id=row["org_id"] if row else "system",
            action=action,
            result=result,
            resource={"kind": "instance", "id": instance_id, "name": row["name"] if row else None, "environment": row["environment"] if row else None},
            detail=detail,
        )

    # -- secrets derived per instance ---------------------------------------------------------
    def _material(self) -> bytes:
        return secret_keys.material(self.store, "instance_secret").encode()

    def token(self, instance_id: str, material: bytes | None = None) -> str:
        return hmac.new(material or self._material(), f"instance:{instance_id}".encode(), hashlib.sha256).hexdigest()

    def webhook_secret(self, instance_id: str, material: bytes | None = None) -> str:
        return "whsec_" + hmac.new(material or self._material(), f"webhook:{instance_id}".encode(), hashlib.sha256).hexdigest()[:40]

    def webhook_secrets(self, instance_id: str) -> list[str]:
        """The current webhook secret, then those of the keys in QSTUDIO_SECRET_KEY_PREVIOUS (rotation)."""
        return [self.webhook_secret(instance_id, m.encode()) for m in secret_keys.materials(self.store, "instance_secret")]

    def check_token(self, instance_id: str, token: str) -> bool:
        """Running instances keep the token they started with; during a key rotation old tokens still pass."""
        return any(hmac.compare_digest(self.token(instance_id, m.encode()), token or "") for m in secret_keys.materials(self.store, "instance_secret"))

    # -- rows ----------------------------------------------------------------------------------
    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for k in _JSON:
            if isinstance(out.get(k), str):
                out[k] = json.loads(out[k])
        return out

    def row(self, instance_id: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT * FROM instances WHERE id = ?", (instance_id,))
        return self._decode(rows[0]) if rows else None

    def get(self, who: Principal, instance_id: str) -> dict[str, Any]:
        inst = self.row(instance_id)
        if inst is None or inst["org_id"] != who.org_id:
            raise InstanceError(404, "unknown instance")
        return inst

    def deployment(self, dep_id: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT * FROM deployments WHERE id = ?", (dep_id,))
        if not rows:
            return None
        d = self._decode(rows[0])
        if d["id"] in self._logs:
            d["logs"] = "\n".join(self._logs[d["id"]])
        d["hint"] = hint_for(d.get("error"))
        return d

    def view(self, inst: dict[str, Any], base_url: str | None = None) -> dict[str, Any]:
        dep = self.deployment(inst["current_deployment"]) if inst.get("current_deployment") else None
        size = config()["sizes"].get(inst["size"], {})
        port = public_port()
        host_url = f"http://{inst['id']}.localhost" + ("" if port == "80" else f":{port}")
        return {
            **{k: v for k, v in inst.items() if k not in ("uptime_charged_at",)},
            "url": host_url,
            "path_url": f"{(base_url or f'http://localhost:{port}').rstrip('/')}/i/{inst['id']}/",
            "docs_url": f"{host_url}/docs",
            "version": dep["version"] if dep else None,
            "ir_hash": dep["ir_hash"] if dep else None,
            "size_spec": size,
            "drain_per_hour": round(float(size.get("batteries_per_hour", 0)) * int(inst["replicas"]), 6),
            "webhook_secret": self.webhook_secret(inst["id"]),
        }

    def list(self, who: Principal, environment: str | None = None, project: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM instances WHERE org_id = ?", [who.org_id]
        if environment:
            sql += " AND environment = ?"
            args.append(environment)
        if project:
            sql += " AND project = ?"
            args.append(project)
        return [self.view(self._decode(r)) for r in self.store.query(sql + " ORDER BY created", tuple(args))]

    # -- create / deploy -------------------------------------------------------------------------
    def _graph_for(self, body: dict[str, Any]) -> tuple[dict[str, Any], str]:
        if body.get("template"):
            docs = templates()
            doc = docs.get(TEMPLATE_ALIASES.get(str(body["template"]), str(body["template"])))
            if doc is None:
                raise InstanceError(404, f"no template {body['template']!r}; templates: {', '.join(docs) or 'none installed'}")
            return doc["graph"], doc.get("name") or str(body["template"])
        graph = body.get("graph")
        if not isinstance(graph, dict) or not graph.get("nodes"):
            raise InstanceError(422, "send a graph (the workflow) or a template name")
        return graph, str(body.get("workflow_name") or graph.get("name") or "workflow")

    def _check_backend(self, who: Principal, backend: str) -> None:
        if backend not in backend_names():
            raise InstanceError(422, f"unknown backend {backend!r}")
        if get_backend(backend).kind == "qpu" and batteries_enabled() and not self.batteries.perks(who.org_id)["qpu"]:
            raise plan_limit("qpu", True, self.batteries.plan_of(who.org_id)[0], f"Real-QPU backends ({backend}) are not in your plan.")

    def create(self, who: Principal, body: dict[str, Any]) -> dict[str, Any]:
        cfg = config()
        graph, wf_name = self._graph_for(body)
        environment = str(body.get("environment") or "development")
        if environment not in cfg["environments"]:
            raise InstanceError(422, f"environment must be one of {', '.join(cfg['environments'])}")
        size = str(body.get("size") or "small")
        if size not in cfg["sizes"]:
            raise InstanceError(422, f"size must be one of {', '.join(cfg['sizes'])}")
        replicas = int(body.get("replicas") or 1)
        if not 1 <= replicas <= int(cfg.get("max_replicas", 3)):
            raise InstanceError(422, f"replicas must be 1 to {cfg.get('max_replicas', 3)}")
        backend = str(body.get("backend") or "menos")
        self._check_backend(who, backend)
        name = slugify(str(body.get("name") or wf_name))
        if not NAME.match(name):
            raise InstanceError(422, "an instance name is lowercase letters, digits and dashes")
        ok, reason = self.driver.available()
        if not ok:
            raise InstanceError(503, f"Instances cannot be deployed here: {reason}")
        inst_id = f"{name}-{secrets.token_hex(2)}"
        now = time.time()
        self.store.execute(
            "INSERT INTO instances (id, org_id, user_id, name, environment, project, status, size, replicas, backend, conditions, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (inst_id, who.org_id, who.user_id, name, environment, body.get("project"), "deploying", size, replicas, backend, json.dumps(body.get("conditions") or {}), now, now),
        )
        self.deploy(who, inst_id, graph)
        return self.view(self.row(inst_id) or {})

    def _build_ir(self, graph: dict[str, Any]) -> Any:
        factory = get_build_factory()
        check = getattr(factory, "check", None)
        if check is not None:
            ir, errors, _ = check(graph)
            if ir is None:
                raise InstanceError(422, "This workflow does not build.", errors=[e.to_json() for e in errors])
            return ir
        return factory.build(graph)

    def deploy(self, who: Principal, inst_id: str, graph: dict[str, Any] | None = None, *, source: str = "deploy", from_dep: dict[str, Any] | None = None) -> dict[str, Any]:
        inst = self.get(who, inst_id)
        if from_dep is not None:
            graph, ir_data, ir_hash, image = from_dep["graph"], from_dep["ir"], from_dep["ir_hash"], from_dep["image"]
        else:
            if graph is None:
                cur = self.deployment(inst["current_deployment"]) if inst.get("current_deployment") else None
                if cur is None:
                    raise InstanceError(422, "nothing to redeploy: send a graph")
                graph = cur["graph"]
            if self.resolve_graph is not None:
                # Dataset and Load model nodes are pinned to exact versions in the deployed graph and IR.
                graph = self.resolve_graph(inst["org_id"], graph)
            ir = self._build_ir(graph)
            ir_data, ir_hash, image = ir.data, ir.content_hash, None
        busy = self.store.query("SELECT id FROM deployments WHERE instance_id = ? AND status IN ('building', 'deploying')", (inst_id,))
        if busy:
            raise InstanceError(409, "a deployment of this instance is already in progress")
        version = int(self.store.query("SELECT COALESCE(MAX(version), 0) AS v FROM deployments WHERE instance_id = ?", (inst_id,))[0]["v"]) + 1
        dep_id = f"d-{uuid7()}"
        self.store.execute(
            "INSERT INTO deployments (id, instance_id, version, status, source, from_deployment, graph, ir, ir_hash, image, logs, created_by, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (dep_id, inst_id, version, "building" if image is None else "deploying", source, from_dep["id"] if from_dep else None, json.dumps(graph), json.dumps(ir_data), ir_hash, image, "", who.user_id, time.time()),
        )
        self._logs[dep_id] = []
        threading.Thread(target=self._run_deployment, args=(dep_id,), name=f"deploy-{dep_id}", daemon=True).start()
        return self.deployment(dep_id) or {}

    def _log(self, dep_id: str, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            self._logs.setdefault(dep_id, []).append(f"{stamp} {line}")

    def env_for(self, inst: dict[str, Any], dep_id: str) -> dict[str, str]:
        variables = self.variables_values(inst["org_id"], inst["environment"])
        env = {k: v for k, v in variables.items() if k not in RESERVED_VARS}
        if self.bound_env is not None:
            # Values bound by reference at deploy time (a workflow service's env, e.g. a database's
            # private_url; decision 6). They win over environment variables of the same name.
            env.update({k: v for k, v in self.bound_env(inst).items() if k not in RESERVED_VARS})
        env.update(
            {
                "QSTUDIO_INSTANCE_TOKEN": self.token(inst["id"]),
                "QSTUDIO_CONTROL_URL": control_url(),
                "QSTUDIO_WEBHOOK_SECRET": self.webhook_secret(inst["id"]),
                "QSTUDIO_INSTANCE_VARIABLES": ",".join(sorted(env)),
                "QSTUDIO_DEPLOYMENT": dep_id,
            }
        )
        otlp = qstudio_config.environ.get("QSTUDIO_INSTANCE_OTLP_ENDPOINT")
        if otlp:
            # Monitor's traces: the instance exports its spans to the platform's collector, marked with its org.
            env.update({"OTEL_EXPORTER_OTLP_ENDPOINT": otlp, "OTEL_SERVICE_NAME": f"instance-{inst['id']}", "OTEL_RESOURCE_ATTRIBUTES": f"qstudio.org={inst['org_id']},qstudio.instance={inst['id']}"})
        size = config()["sizes"].get(inst["size"], {})
        sim = size.get("simulation") or {}
        env["QSTUDIO_MENOS_THREADS"] = str(max(1, int(float(size.get("cpus", 1)))))
        env["OPENBLAS_NUM_THREADS"] = "1"
        if sim.get("memory_budget_mb"):
            env["QSTUDIO_MENOS_MEMORY_MB"] = str(int(sim["memory_budget_mb"]))
        if sim.get("time_budget_s"):
            env["QSTUDIO_MENOS_TIME_BUDGET_S"] = str(float(sim["time_budget_s"]))
        if batteries_enabled():
            env["QSTUDIO_MAX_SIM_QUBITS"] = str(self.batteries.perks(inst["org_id"])["sim_qubits"])
        return env

    def spec(self, inst: dict[str, Any], dep: dict[str, Any]) -> Spec:
        size = config()["sizes"][inst["size"]]
        return Spec(inst["id"], dep["id"], int(dep["version"]), dep["image"], int(inst["replicas"]), float(size["cpus"]), int(size["memory_mb"]), self.env_for(inst, dep["id"]))

    def _capacity_check(self, extra: int, inst_id: str | None = None) -> None:
        limit = int(config()["max_running_instances"])
        running = self.driver.running()
        if running + extra > limit:
            raise InstanceError(503, f"{running} replica(s) already running; this machine is set to at most {limit} (instances.yaml max_running_instances). Put an instance to sleep or scale one down.", capacity={"running": running, "limit": limit})

    def recover(self, older_than_s: float = 0) -> list[str]:
        """At startup: deployments a previous API process left in progress cannot finish; say so.

        Their build threads died with that process, and an in-progress row
        would otherwise block every later deploy of the instance (409).
        """
        rows = self.store.query(
            "SELECT d.id, d.instance_id, i.current_deployment FROM deployments d LEFT JOIN instances i ON i.id = d.instance_id WHERE d.status IN ('building', 'deploying') AND d.created <= ?",
            (time.time() - older_than_s,),
        )
        now = time.time()
        stmts: list[tuple[str, tuple[Any, ...]]] = []
        for r in rows:
            if r["id"] in self._logs:
                continue  # running in this process
            stmts.append(("UPDATE deployments SET status = 'failed', error = ?, finished = ? WHERE id = ?", ("The API restarted during this deployment, so it did not finish.", now, r["id"])))
            if not r["current_deployment"]:
                stmts.append(("UPDATE instances SET status = 'failed', updated = ? WHERE id = ? AND status = 'deploying'", (now, r["instance_id"])))
        stmts.append(("UPDATE instances SET status = 'sleeping', updated = ? WHERE status = 'waking'", (now,)))
        self.store.execute_many(stmts)
        return [r["id"] for r in rows if r["id"] not in self._logs]

    def _preflight(self, log: Any) -> None:
        """Before building: can a container on the instances network reach this API? (fails in seconds, not after a build)"""
        probe = getattr(self.driver, "probe", None)
        if probe is None:
            return
        url = control_url()
        log(f"checking that instances can reach the platform API at {url}")
        ok, error = probe(url)
        if not ok:
            raise DriverError(unreachable(url, error or "no answer"))
        stale = self.base_image_stale()
        if stale:
            log(f"warning: {stale}")

    def base_image_stale(self) -> str | None:
        """Why the instance base image does not match this API's sources, or ``None`` (also when unknown)."""
        image_source = getattr(self.driver, "image_source", None)
        mine = running_source()
        if image_source is None or mine is None or checkout_root() is None:
            return None
        try:
            theirs = image_source()
        except Exception:
            return None
        if theirs == mine:
            return None
        built = f"built from sources {theirs}" if theirs else "built before images recorded their sources"
        return (
            f"the instance base image is stale ({built}; this checkout is {mine}): instances may rebuild the workflow "
            "with older node definitions. Rebuild it: docker build -f deploy/api.Dockerfile -t qstudio-api:dev ."
        )

    def _run_deployment(self, dep_id: str) -> None:
        dep = self.deployment(dep_id)
        assert dep is not None
        inst = self.row(dep["instance_id"])
        assert inst is not None
        log = lambda line: self._log(dep_id, line)  # noqa: E731
        try:
            self._preflight(log)
            image = dep["image"]
            if image is None:
                bundle = {
                    "instance_id": inst["id"],
                    "name": inst["name"],
                    "environment": inst["environment"],
                    "version": dep["version"],
                    "deployment_id": dep_id,
                    "graph": dep["graph"],
                    "ir": dep["ir"],
                    "ir_hash": dep["ir_hash"],
                    "backend": inst["backend"],
                    "conditions": inst.get("conditions") or {},
                    "max_jobs": config()["sizes"][inst["size"]]["max_jobs"],
                    "sync_timeout_s": config().get("sync_timeout_s", 30),
                }
                image = self.driver.build(inst["id"], int(dep["version"]), bundle, log)
                self.store.execute("UPDATE deployments SET image = ?, status = 'deploying' WHERE id = ?", (image, dep_id))
                dep["image"] = image
            else:
                log(f"reusing image {image} (no rebuild)")
            previous_running = inst["status"] == "live"
            if not previous_running:
                self._capacity_check(int(inst["replicas"]))
            log(f"starting {inst['replicas']} replica(s) of version {dep['version']}")
            spec = self.spec(inst, dep)
            if dep["source"] == "rollback":
                self.driver.rollback(spec, log)
            else:
                self.driver.deploy(spec, log)
            now = time.time()
            if previous_running:
                self.charge_uptime(inst, now)
            self.store.execute_many(
                [
                    ("UPDATE deployments SET status = 'superseded' WHERE instance_id = ? AND status = 'live'", (inst["id"],)),
                    ("UPDATE deployments SET status = 'live', finished = ? WHERE id = ?", (now, dep_id)),
                    ("UPDATE instances SET status = 'live', current_deployment = ?, updated = ?, uptime_charged_at = ?, last_request = ? WHERE id = ?", (dep_id, now, now, now, inst["id"])),
                ]
            )
            log(f"live: version {dep['version']}")
        except Exception as exc:
            msg = exc.detail["message"] if isinstance(exc, InstanceError) else str(exc)
            log(f"failed: {msg}")
            self.store.execute("UPDATE deployments SET status = 'failed', error = ?, finished = ? WHERE id = ?", (msg, time.time(), dep_id))
            if not inst.get("current_deployment"):
                self.store.execute("UPDATE instances SET status = 'failed', updated = ? WHERE id = ?", (time.time(), inst["id"]))
        finally:
            with self._lock:
                lines = self._logs.pop(dep_id, [])
            self.store.execute("UPDATE deployments SET logs = ? WHERE id = ?", ("\n".join(lines), dep_id))

    def deployments(self, who: Principal, inst_id: str) -> list[dict[str, Any]]:
        self.get(who, inst_id)
        rows = self.store.query("SELECT id, instance_id, version, status, source, from_deployment, ir_hash, image, error, created_by, created, finished FROM deployments WHERE instance_id = ? ORDER BY version DESC", (inst_id,))
        return [{**r, "hint": hint_for(r.get("error"))} for r in rows]

    def wait_deployment(self, dep_id: str, timeout_s: float = 600) -> dict[str, Any]:
        end = time.time() + timeout_s
        while time.time() < end:
            d = self.deployment(dep_id)
            if d and d["status"] not in ("building", "deploying"):
                return d
            time.sleep(0.2)
        raise InstanceError(504, "deployment did not finish in time")

    def rollback(self, who: Principal, inst_id: str, dep_id: str) -> dict[str, Any]:
        self.get(who, inst_id)
        target = self.deployment(dep_id)
        if target is None or target["instance_id"] != inst_id:
            raise InstanceError(404, "unknown deployment of this instance")
        if not target.get("image"):
            raise InstanceError(409, "that deployment never produced an image (it failed while building)")
        if target["status"] not in ("live", "superseded"):
            raise InstanceError(409, f"that deployment never ran (it is {target['status']}); roll back to a version that was live")
        return self.deploy(who, inst_id, source="rollback", from_dep=target)

    def promote(self, who: Principal, inst_id: str, to_env: str) -> dict[str, Any]:
        """Copy this instance's live deployment to the same-named instance of another environment."""
        inst = self.get(who, inst_id)
        if to_env not in config()["environments"] or to_env == inst["environment"]:
            raise InstanceError(422, f"promote to another environment: {', '.join(e for e in config()['environments'] if e != inst['environment'])}")
        dep = self.deployment(inst["current_deployment"]) if inst.get("current_deployment") else None
        if dep is None or dep["status"] != "live":
            raise InstanceError(409, "this instance has no live deployment to promote")
        rows = self.store.query("SELECT id FROM instances WHERE org_id = ? AND name = ? AND environment = ?", (who.org_id, inst["name"], to_env))
        if rows:
            target_id = rows[0]["id"]
        else:
            target_id = f"{inst['name'][:24]}-{secrets.token_hex(2)}"
            now = time.time()
            self.store.execute(
                "INSERT INTO instances (id, org_id, user_id, name, environment, project, status, size, replicas, backend, conditions, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (target_id, who.org_id, who.user_id, inst["name"], to_env, inst.get("project"), "deploying", inst["size"], inst["replicas"], inst["backend"], json.dumps(inst.get("conditions") or {}), now, now),
            )
        d = self.deploy(who, target_id, source="promote", from_dep=dep)
        return {"instance": self.view(self.row(target_id) or {}), "deployment": d}

    def diff(self, who: Principal, inst_id: str, a: str, b: str) -> dict[str, Any]:
        self.get(who, inst_id)
        da, db = self.deployment(a), self.deployment(b)
        if not da or not db or da["instance_id"] != inst_id or db["instance_id"] != inst_id:
            raise InstanceError(404, "unknown deployment of this instance")
        return {"a": {"id": a, "version": da["version"], "ir_hash": da["ir_hash"]}, "b": {"id": b, "version": db["version"], "ir_hash": db["ir_hash"]}, "same_ir": da["ir_hash"] == db["ir_hash"], "graph": graph_diff(da["graph"], db["graph"])}

    def update(self, who: Principal, inst_id: str, body: dict[str, Any]) -> dict[str, Any]:
        inst = self.get(who, inst_id)
        cfg = config()
        fields: dict[str, Any] = {}
        if "size" in body:
            if body["size"] not in cfg["sizes"]:
                raise InstanceError(422, f"size must be one of {', '.join(cfg['sizes'])}")
            fields["size"] = body["size"]
        if "replicas" in body:
            n = int(body["replicas"])
            if not 1 <= n <= int(cfg.get("max_replicas", 3)):
                raise InstanceError(422, f"replicas must be 1 to {cfg.get('max_replicas', 3)}")
            fields["replicas"] = n
        if not fields:
            return self.view(inst)
        if inst["status"] == "live":
            self.charge_uptime(inst, time.time())
            if fields.get("replicas", inst["replicas"]) > inst["replicas"]:
                self._capacity_check(fields["replicas"] - inst["replicas"])
        dep = self.deployment(inst["current_deployment"]) if inst.get("current_deployment") else None
        if dep and inst["status"] == "live" and "size" not in fields:
            # Scale first; the row records what actually runs.
            try:
                self.driver.scale(self.spec({**inst, **fields}, dep), lambda line: None)
            except DriverError as exc:
                raise InstanceError(502, f"Scaling to {fields['replicas']} replica(s) failed: {exc}") from exc
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.store.execute(f"UPDATE instances SET {sets}, updated = ? WHERE id = ?", (*fields.values(), time.time(), inst_id))
        inst = self.row(inst_id) or inst
        if dep and inst["status"] == "live" and "size" in fields:
            # New limits need new containers: redeploy the same image.
            self.deploy(who, inst_id, source="resize", from_dep=dep)
        return self.view(inst)

    def destroy(self, who: Principal, inst_id: str) -> None:
        inst = self.get(who, inst_id)
        if inst["status"] == "live":
            self.charge_uptime(inst, time.time())
        try:
            self.driver.destroy(inst_id)
        except DriverError:
            pass
        self.store.execute_many(
            [
                ("DELETE FROM instances WHERE id = ?", (inst_id,)),
                ("UPDATE instance_keys SET revoked = ? WHERE instance_id = ? AND revoked IS NULL", (time.time(), inst_id)),
            ]
        )
        self.collect_images()

    def collect_images(self) -> list[str]:
        """Remove images no existing instance's deployments use (promote and rollback share them)."""
        rows = self.store.query("SELECT DISTINCT d.image, d.status, i.id AS live FROM deployments d LEFT JOIN instances i ON i.id = d.instance_id WHERE d.image IS NOT NULL", ())
        # A failed deployment's image never ran and cannot be rolled back to.
        used = {r["image"] for r in rows if r["live"] and r["status"] != "failed"}
        removed = []
        for image in sorted({r["image"] for r in rows} - used):
            try:
                self.driver.remove_image(image)
                removed.append(image)
            except DriverError:
                pass  # still in use by a container being replaced; the next removal retries
        return removed

    # -- sleep / wake --------------------------------------------------------------------------------
    def sleep(self, inst_id: str, reason: str = "idle") -> None:
        inst = self.row(inst_id)
        if inst is None or inst["status"] != "live":
            return
        self.charge_uptime(inst, time.time())
        self.driver.sleep(inst_id)
        self.store.execute("UPDATE instances SET status = 'sleeping', updated = ? WHERE id = ?", (time.time(), inst_id))

    def wake(self, inst_id: str) -> None:
        """Start a sleeping instance and wait for its health check (one waker per instance)."""
        with self._lock:
            ev = self._waking.get(inst_id)
            leader = ev is None
            if leader:
                ev = self._waking[inst_id] = threading.Event()
        assert ev is not None
        if not leader:
            ev.wait(float(config().get("wake_timeout_s", 60)))
            return
        try:
            inst = self.row(inst_id)
            if inst is None or inst["status"] != "sleeping":
                return
            self._capacity_check(int(inst["replicas"]))
            self.store.execute("UPDATE instances SET status = 'waking', updated = ? WHERE id = ?", (time.time(), inst_id))
            self.driver.wake(inst_id, self.token(inst_id), float(config().get("wake_timeout_s", 60)))
            now = time.time()
            self.store.execute("UPDATE instances SET status = 'live', updated = ?, uptime_charged_at = ?, last_request = ? WHERE id = ?", (now, now, now, inst_id))
        except Exception:
            self.store.execute("UPDATE instances SET status = 'sleeping', updated = ? WHERE id = ? AND status = 'waking'", (time.time(), inst_id))
            raise
        finally:
            with self._lock:
                self._waking.pop(inst_id, None)
            ev.set()

    def endpoint(self, inst_id: str) -> str:
        urls = self.driver.endpoints(inst_id)
        if self.draining:
            urls = [u for u in urls if u not in self.draining] or urls
        if not urls:
            raise InstanceError(503, "no replica is running")
        with self._lock:
            i = self._rr.get(inst_id, 0)
            self._rr[inst_id] = i + 1
        return urls[i % len(urls)]

    # -- batteries ------------------------------------------------------------------------------------
    def charge_uptime(self, inst: dict[str, Any], now: float) -> int:
        """Ledger the drain of a live instance since it was last charged."""
        since = inst.get("uptime_charged_at")
        self.store.execute("UPDATE instances SET uptime_charged_at = ? WHERE id = ?", (now, inst["id"]))
        if not batteries_enabled() or since is None or now <= float(since):
            return 0
        size = config()["sizes"].get(inst["size"], {})
        hours = (now - float(since)) / 3600
        amount = micro(hours * float(size.get("batteries_per_hour", 0)) * int(inst["replicas"]))
        if amount <= 0:
            return 0
        self.batteries.write(
            inst["org_id"],
            -amount,
            "instance_uptime",
            user_id=inst.get("user_id"),
            meta={"instance": inst["id"], "size": inst["size"], "replicas": inst["replicas"], "basis": f"{hours * 3600:.0f} s × {inst['replicas']} replica(s) × {size.get('batteries_per_hour')}/h ({inst['size']})"},
        )
        return amount

    # -- instance sweep jobs (kept here so they outlive the instance's sleep or restart) --------
    def save_job(self, inst_id: str, job_id: str, doc: dict[str, Any]) -> None:
        if self.row(inst_id) is None:
            raise InstanceError(404, "unknown instance")
        now = time.time()
        text = json.dumps(doc, separators=(",", ":"))
        self.store.execute(
            "INSERT INTO instance_jobs (id, instance_id, status, doc, created, updated) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET status = excluded.status, doc = excluded.doc, updated = excluded.updated",
            (job_id, inst_id, str(doc.get("status")), text, now, now),
        )

    def job(self, inst_id: str, job_id: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT doc, updated FROM instance_jobs WHERE id = ? AND instance_id = ?", (job_id, inst_id))
        if not rows:
            return None
        return {**json.loads(rows[0]["doc"]), "saved": rows[0]["updated"]}

    def point_cache(self, inst_id: str) -> SqlPointCache:
        inst = self.row(inst_id)
        if inst is None:
            raise InstanceError(404, "unknown instance")
        return SqlPointCache(self.store, inst["org_id"])

    # -- datasets and artifacts for instances (their token, their org only) ----------------------
    def _org(self, inst_id: str) -> tuple[str, dict[str, Any]]:
        inst = self.row(inst_id)
        if inst is None:
            raise InstanceError(404, "unknown instance")
        return inst["org_id"], inst

    def resolve_dataset(self, inst_id: str, dataset: str, version: str) -> dict[str, Any]:
        """A Dataset node's pinned version, for a request that chose another one."""
        org, _ = self._org(inst_id)
        if self.datasets is None:
            raise InstanceError(503, "datasets are not available on this platform")
        return dict(self.datasets._resolve(org, {"dataset_id": dataset, "version": int(version) if version.isdigit() else version}))

    def table_bytes(self, inst_id: str, table_sha256: str) -> bytes:
        """A dataset version's Parquet table, if it belongs to the instance's org."""
        org, _ = self._org(inst_id)
        if self.datasets is None or not self.store.query("SELECT 1 FROM dataset_versions WHERE org_id = ? AND table_sha256 = ? LIMIT 1", (org, table_sha256)):
            raise InstanceError(404, "no such table")
        return bytes(self.datasets.blobs.read(org, table_sha256))

    def save_job_artifacts(self, inst_id: str, body: dict[str, Any]) -> list[str]:
        """A finished instance job's artifacts, saved like a run's (lineage names the instance)."""
        org, inst = self._org(inst_id)
        if self.artifacts is None:
            return []
        from ..artifacts import recorder

        status = str(body.get("status") or "succeeded")
        rec = {
            "id": str(body["job_id"]),
            "org_id": org,
            "user_id": inst.get("user_id"),
            "status": status,
            "error": body.get("error"),
            "workflow_id": f"instance:{inst_id}",
            "workflow_name": f"{inst['name']} ({inst['environment']})",
            "ir": body.get("ir") or {},
            "ir_hash": (body.get("ir") or {}).get("content_hash"),
            "graph_hash": (body.get("ir") or {}).get("graph_hash"),
            "config": {"backends": [inst["backend"]], "conditions": body.get("conditions") or {}},
            "backends": [inst["backend"]],
            "versions": body.get("versions") or {},
            "created": body.get("created"),
            "started": body.get("started"),
            "finished": body.get("finished"),
        }
        result = body.get("result")
        items = recorder.build(rec, result, status, {"micro_batteries": body.get("micro"), "batteries": (body.get("micro") or 0) / 1_000_000})
        ctx = recorder.context(rec, result)
        ctx.lineage.update(instance={"id": inst_id, "name": inst["name"], "environment": inst["environment"], "deployment": body.get("deployment")}, job=rec["id"], inputs=body.get("inputs") or {})
        out = self.artifacts.save(ctx, items, complete=status == "succeeded")
        return [a["id"] for a in out["saved"]]

    def record_usage(self, inst_id: str, body: dict[str, Any]) -> int:
        """A stage of an instance call finished (or it was a cache hit): ledger it."""
        inst = self.row(inst_id)
        if inst is None:
            raise InstanceError(404, "unknown instance")
        amount = 0
        if body.get("cached"):
            if batteries_enabled():
                self.batteries.write(inst["org_id"], 0, "cache_hit", meta={"instance": inst_id, "job_id": body.get("job_id"), "key_id": body.get("key_id"), "basis": "served from the instance's cache"})
        elif body.get("stage"):
            stage = body["stage"]
            if batteries_enabled():
                amount, basis = stage_cost(stage, body.get("kind"), body.get("usage"))
                self.batteries.write(
                    inst["org_id"],
                    -amount,
                    "drain",
                    backend=stage.get("backend"),
                    stage=stage.get("id"),
                    meta={"instance": inst_id, "job_id": body.get("job_id"), "key_id": body.get("key_id"), "engine": stage.get("engine"), "basis": basis, "feature": "instance"},
                )
        self.store.execute(
            "INSERT INTO instance_usage (id, instance_id, ts, job_id, key_id, cached, queue_ms, micro) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"u-{uuid7()}", inst_id, time.time(), body.get("job_id"), body.get("key_id"), int(bool(body.get("cached"))), body.get("queue_ms"), amount),
        )
        return amount

    def can_sleep(self) -> bool:
        """Whether the driver can sleep and wake instances (the railway driver reports it cannot)."""
        caps = getattr(self.driver, "capabilities", None)
        if not callable(caps):
            return True
        return (caps().get("sleep_wake") or {}).get("supported") is not False

    def stop_instance(self, inst_id: str, reason: str) -> None:
        """Stop an instance whose driver cannot sleep it (KI-RW-1): no replica runs, nothing drains.

        Status ``stopped``: the gateway answers 503 saying why; deploying a version (or rolling back)
        starts it again. Waking is not possible, because the driver cannot.
        """
        inst = self.row(inst_id)
        if inst is None or inst["status"] != "live":
            return
        self.charge_uptime(inst, time.time())
        self.driver.stop(inst_id)
        self.store.execute("UPDATE instances SET status = 'stopped', updated = ? WHERE id = ? AND status = 'live'", (time.time(), inst_id))
        logging.getLogger("qstudio.instances").warning("instance %s stopped (%s): the %s driver cannot sleep it; deploy or roll back to start it again", inst_id, reason, getattr(self.driver, "name", "?"))

    def tick(self) -> None:
        """Charge uptime; put idle instances (and those of empty batteries) to sleep, or stop them where the driver cannot sleep."""
        now = time.time()
        idle_after = float(config()["sleep_after_minutes"]) * 60
        sleeps = self.can_sleep()
        for r in self.store.query("SELECT * FROM instances WHERE status = 'live'", ()):
            inst = self._decode(r)
            self.charge_uptime(inst, now)
            idle = now - float(inst.get("last_request") or inst["updated"])
            empty = False
            if batteries_enabled():
                # Open the workspace's billing period first, as the gateway's check_call does: a new
                # workspace has no recharge row until then, and its empty ledger is not an empty battery.
                self.batteries.ensure_recharged(inst["org_id"], now)
                empty = self.batteries.level(inst["org_id"]) <= 0
            if idle > idle_after or empty:
                reason = "battery empty" if empty else "idle"
                try:
                    if sleeps:
                        self.sleep(inst["id"], reason)
                    else:
                        self.stop_instance(inst["id"], reason)
                except DriverError as exc:
                    logging.getLogger("qstudio.instances").warning("instance %s could not be put to rest (%s): %s", inst["id"], reason, exc)

    def start_scheduler(self, interval_s: float = 30) -> None:
        from ..lifecycle import draining, loops

        loops.register("instances", interval_s)

        def loop() -> None:
            while not self._stop.wait(interval_s) and not draining.is_set():
                with loops.tick("instances", interval_s):
                    try:
                        self.tick()
                    except Exception:
                        import logging

                        logging.getLogger("qstudio.instances").exception("instance tick failed")

        threading.Thread(target=loop, name="qstudio-instances", daemon=True).start()

    # -- API keys --------------------------------------------------------------------------------------
    @staticmethod
    def _hash(raw: str) -> str:
        return hashlib.sha256(raw.encode()).hexdigest()

    def create_key(self, who: Principal, inst_id: str, name: str) -> dict[str, Any]:
        self.get(who, inst_id)
        name = name.strip() or "key"
        raw = "qsk_" + secrets.token_urlsafe(32)
        key_id = f"k-{uuid7()}"
        self.store.execute(
            "INSERT INTO instance_keys (id, instance_id, org_id, name, prefix, hash, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key_id, inst_id, who.org_id, name[:80], raw[:10], self._hash(raw), time.time()),
        )
        return {"id": key_id, "name": name[:80], "prefix": raw[:10], "key": raw, "note": "Shown once. Store it now; only its prefix is kept."}

    def keys(self, who: Principal, inst_id: str) -> list[dict[str, Any]]:
        self.get(who, inst_id)
        return self.store.query("SELECT id, name, prefix, created, last_used, revoked FROM instance_keys WHERE instance_id = ? ORDER BY created", (inst_id,))

    def revoke_key(self, who: Principal, inst_id: str, key_id: str) -> None:
        self.get(who, inst_id)
        if not self.store.count("UPDATE instance_keys SET revoked = ? WHERE id = ? AND instance_id = ? AND revoked IS NULL", (time.time(), key_id, inst_id)):
            raise InstanceError(404, "unknown or already revoked key")

    def verify_key(self, inst_id: str, raw: str) -> dict[str, Any] | None:
        if not raw.startswith("qsk_"):
            return None
        rows = self.store.query("SELECT * FROM instance_keys WHERE hash = ?", (self._hash(raw),))
        if not rows or rows[0]["instance_id"] != inst_id or rows[0]["revoked"] is not None:
            return None
        self.store.execute("UPDATE instance_keys SET last_used = ? WHERE id = ?", (time.time(), rows[0]["id"]))
        return rows[0]

    def allow(self, key_id: str) -> tuple[bool, int]:
        """Sliding one-minute window per key (per API process). (allowed, remaining)."""
        limit = int(config().get("rate_limit_per_minute", 120))
        now = time.time()
        with self._lock:
            w = self._windows.setdefault(key_id, deque())
            while w and w[0] < now - 60:
                w.popleft()
            if len(w) >= limit:
                return False, 0
            w.append(now)
            return True, limit - len(w)

    # -- variables (per org and environment, encrypted) ------------------------------------------------
    def set_variable(self, who: Principal, environment: str, name: str, value: str) -> dict[str, Any]:
        if environment not in config()["environments"]:
            raise InstanceError(422, f"environment must be one of {', '.join(config()['environments'])}")
        if not VAR_NAME.match(name) or name in RESERVED_VARS:
            raise InstanceError(422, "Variable names are UPPER_SNAKE_CASE and not reserved by the platform.")
        if not value or len(value) > 8192:
            raise InstanceError(422, "A value is 1 to 8192 characters.")
        try:
            sealed = seal(who.org_id, f"env:{environment}:{name}", value)
        except VaultError as exc:
            raise InstanceError(exc.status, str(exc)) from exc
        now = time.time()
        self.store.execute(
            "INSERT INTO env_variables (org_id, environment, name, ciphertext, created, updated) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (org_id, environment, name) DO UPDATE SET ciphertext = excluded.ciphertext, updated = excluded.updated",
            (who.org_id, environment, name, sealed, now, now),
        )
        return {"environment": environment, "name": name, "updated": now, "note": "Redeploy this environment's instances to apply it."}

    def variables(self, who: Principal, environment: str) -> list[dict[str, Any]]:
        return self.store.query("SELECT name, created, updated FROM env_variables WHERE org_id = ? AND environment = ? ORDER BY name", (who.org_id, environment))

    def delete_variable(self, who: Principal, environment: str, name: str) -> None:
        self.store.execute("DELETE FROM env_variables WHERE org_id = ? AND environment = ? AND name = ?", (who.org_id, environment, name))

    def variables_values(self, org_id: str, environment: str) -> dict[str, str]:
        rows = self.store.query("SELECT name, ciphertext FROM env_variables WHERE org_id = ? AND environment = ?", (org_id, environment))
        return {r["name"]: unseal(org_id, f"env:{environment}:{r['name']}", r["ciphertext"]) for r in rows}

    # -- observability -------------------------------------------------------------------------------
    def record_request(self, inst_id: str, method: str, path: str, status: int, ms: float, key_id: str | None) -> None:
        self.store.execute(
            "INSERT INTO instance_requests (id, instance_id, ts, method, path, status, ms, key_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"r-{uuid7()}", inst_id, time.time(), method, path[:200], status, round(ms, 2), key_id),
        )
        self.store.execute("UPDATE instances SET last_request = ? WHERE id = ?", (time.time(), inst_id))

    def metrics(self, who: Principal, inst_id: str, minutes: int = 60) -> dict[str, Any]:
        """Per-minute requests, p50/p95 latency, errors, cache hits, queue wait and batteries; live container stats."""
        inst = self.get(who, inst_id)
        minutes = max(5, min(minutes, 24 * 60))
        since = time.time() - minutes * 60
        reqs = self.store.query("SELECT ts, status, ms, path FROM instance_requests WHERE instance_id = ? AND ts >= ? ORDER BY ts", (inst_id, since))
        usage = self.store.query("SELECT ts, cached, queue_ms, micro FROM instance_usage WHERE instance_id = ? AND ts >= ? ORDER BY ts", (inst_id, since))
        ledger = self.store.query("SELECT ts, delta, reason, meta FROM battery_ledger WHERE org_id = ? AND ts >= ? AND reason IN ('drain', 'cache_hit', 'instance_uptime')", (inst["org_id"], since))
        buckets: dict[int, dict[str, Any]] = {}
        # At most 72 buckets per window (1 min for an hour, 5 for 6 h, 20 for a day);
        # percentiles are computed per bucket from its own requests.
        bucket_s = max(60, (minutes * 60) // 72 // 60 * 60)

        def bucket(ts: float) -> dict[str, Any]:
            k = int(ts // bucket_s) * bucket_s
            return buckets.setdefault(k, {"t": k, "requests": 0, "errors": 0, "latencies": [], "jobs": 0, "cache_hits": 0, "queue_ms": [], "batteries": 0})

        for r in reqs:
            b = bucket(r["ts"])
            b["requests"] += 1
            b["errors"] += int(r["status"] >= 500)
            b["latencies"].append(float(r["ms"]))
        jobs: set[str] = set()
        for u in usage:
            b = bucket(u["ts"])
            b["cache_hits"] += int(u["cached"])
            if u["queue_ms"] is not None:
                b["queue_ms"].append(float(u["queue_ms"]))
                b["jobs"] += 1
            elif u["cached"]:
                b["jobs"] += 1
        for row in ledger:
            meta = json.loads(row.get("meta") or "{}")
            if meta.get("instance") == inst_id:
                bucket(row["ts"])["batteries"] += -int(row["delta"])

        def pct(values: list[float], q: float) -> float | None:
            if not values:
                return None
            s = sorted(values)
            return round(s[min(len(s) - 1, int(q * len(s)))], 2)

        series = []
        for k in sorted(buckets):
            b = buckets[k]
            series.append(
                {
                    "t": k,
                    "requests": b["requests"],
                    "errors": b["errors"],
                    "p50_ms": pct(b["latencies"], 0.5),
                    "p95_ms": pct(b["latencies"], 0.95),
                    "jobs": b["jobs"],
                    "cache_hits": b["cache_hits"],
                    "queue_ms": round(statistics.mean(b["queue_ms"]), 2) if b["queue_ms"] else None,
                    "batteries": batteries(b["batteries"]),
                }
            )
        all_lat = [float(r["ms"]) for r in reqs]
        jobs_total = sum(b["jobs"] for b in buckets.values())
        hits = sum(b["cache_hits"] for b in buckets.values())
        try:
            containers = self.driver.metrics(inst_id) if inst["status"] == "live" else []
        except DriverError:
            containers = []
        return {
            "minutes": minutes,
            "bucket_s": bucket_s,
            "since": since,
            "series": series,
            "totals": {
                "requests": len(reqs),
                "errors": sum(1 for r in reqs if r["status"] >= 500),
                "client_errors": sum(1 for r in reqs if 400 <= r["status"] < 500),
                "p50_ms": pct(all_lat, 0.5),
                "p95_ms": pct(all_lat, 0.95),
                "jobs": jobs_total,
                "cache_hit_rate": round(hits / jobs_total, 3) if jobs_total else None,
                "batteries": batteries(sum(b["batteries"] for b in buckets.values())),
            },
            "containers": containers,
            "status": inst["status"],
        }

    def logs(self, who: Principal, inst_id: str, tail: int = 200, q: str | None = None) -> list[str]:
        self.get(who, inst_id)
        try:
            lines = list(self.driver.logs(inst_id, tail=max(1, min(tail, 5000))))
        except DriverError:
            lines = []
        if q:
            ql = q.lower()
            lines = [line for line in lines if ql in line.lower()]
        return lines

    def capacity(self) -> dict[str, Any]:
        ok, reason = self.driver.available()
        out: dict[str, Any] = {"driver": self.driver.name, "available": ok, "reason": reason, "limit": int(config()["max_running_instances"])}
        if ok:
            try:
                out.update(self.driver.capacity())
            except DriverError as exc:
                out["reason"] = str(exc)
        return out

    def schema(self, who: Principal, inst_id: str) -> dict[str, Any]:
        inst = self.get(who, inst_id)
        dep = self.deployment(inst["current_deployment"]) if inst.get("current_deployment") else None
        if dep is None:
            raise InstanceError(409, "not deployed yet")
        return {"inputs": input_schema(dep["graph"]), "outputs": output_schema(dep["ir"]), "backend": inst["backend"]}

    def tunnel(self, who: Principal, inst_id: str, on: bool, acknowledge: bool) -> dict[str, Any]:
        """Opt-in public URL. Off by default; turning it on requires acknowledging the warning."""
        inst = self.get(who, inst_id)
        gate = signoff()
        if on and not gate["signed"]:
            raise InstanceError(423, gate["reason"])
        if on and not acknowledge:
            raise InstanceError(428, "A public URL makes this instance reachable from the internet by anyone who learns the address (API keys still apply). Send acknowledge: true to turn it on.")
        origin = qstudio_config.environ.get("QSTUDIO_TUNNEL_ORIGIN", control_url())
        try:
            url = self.driver.tunnel(inst_id, origin, f"{inst_id}.localhost", on)
        except DriverError as exc:
            raise InstanceError(502, f"tunnel: {exc}") from exc
        self.store.execute("UPDATE instances SET tunnel_url = ?, updated = ? WHERE id = ?", (url, time.time(), inst_id))
        return self.view(self.row(inst_id) or inst)


__all__ = ["Instances", "InstanceError", "config", "templates", "BatteryError"]
