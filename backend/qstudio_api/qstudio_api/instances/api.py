"""Control-plane API for instances (used by the UI and the CLI).

  GET    /v1/instances/config            sizes (with drain per hour), environments, limits
  GET    /v1/capacity                    this machine: CPUs, memory, running replicas, limit
  GET    /v1/deploy/health               qstudio doctor: every deploy precondition, with fixes
  GET    /v1/templates                   workflows that can be deployed in one click
  POST   /v1/instances                   {graph | template, name, environment, size, replicas, backend}
  GET    /v1/instances                   ?environment=&project=
  GET    /v1/instances/{id}              PATCH {size, replicas} · DELETE
  POST   /v1/instances/{id}/deployments  {graph?}: a new version (no graph = redeploy)
  GET    /v1/instances/{id}/deployments  the timeline
  GET    /v1/instances/{id}/deployments/{dep}          one deployment, with its build log
  GET    /v1/instances/{id}/deployments/{dep}/events   the build log as it streams (SSE)
  POST   /v1/instances/{id}/rollback     {deployment_id}: same URL and keys
  POST   /v1/instances/{id}/promote      {environment}
  GET    /v1/instances/{id}/diff?a=&b=   graph diff of two versions
  POST   /v1/instances/{id}/sleep · /wake · /tunnel {on, acknowledge}
  GET    /v1/instances/{id}/logs         ?tail=&q=  (·/logs/stream: SSE follow)
  GET    /v1/instances/{id}/metrics      ?minutes=
  GET    /v1/instances/{id}/schema
  GET/POST /v1/instances/{id}/keys · DELETE /v1/instances/{id}/keys/{key_id}
  GET    /v1/environments/{env}/variables · PUT/DELETE .../{name}
  POST   /internal/instances/{id}/usage  (instances only: their token)
  PUT/GET /internal/instances/{id}/jobs/{job}      a sweep job's record (instances only)
  POST   /internal/instances/{id}/sweep-points/get · /put  the org's point cache (instances only)
  GET    /internal/instances/{id}/datasets/resolve · /tables/{sha}   the org's datasets (instances only)
  POST   /internal/instances/{id}/artifacts      a finished job's artifacts (instances only)

Closed in production unless ``QSTUDIO_INSTANCES=on`` (Phase 2.5, ``closed.py``): every route above answers 404
``not_in_this_release`` first, before authentication or validation. Templates marked ``experimental`` are not
listed in production.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..auth import Principal
from ..closed import listed_template, require_instances
from .control import InstanceError, Instances, config, templates
from .drivers import DriverError
from ..security_gate import signoff


class CreateRequest(BaseModel):
    graph: dict[str, Any] | None = None
    template: str | None = None
    name: str | None = None
    workflow_name: str | None = None
    environment: str = "development"
    project: str | None = None
    size: str = "small"
    replicas: int = 1
    backend: str = "menos"
    conditions: dict[str, dict[str, Any]] = Field(default_factory=dict)


class DeployRequest(BaseModel):
    graph: dict[str, Any] | None = None


class RollbackRequest(BaseModel):
    deployment_id: str


class PromoteRequest(BaseModel):
    environment: str


class PatchRequest(BaseModel):
    size: str | None = None
    replicas: int | None = None


class TunnelRequest(BaseModel):
    on: bool
    acknowledge: bool = False


class KeyRequest(BaseModel):
    name: str = "key"


class VariableRequest(BaseModel):
    value: str


def make_router(instances: Instances, current: Any) -> APIRouter:
    r = APIRouter(dependencies=[Depends(require_instances)])

    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        try:
            return fn(*args, **kw)
        except InstanceError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except DriverError as exc:
            # The driver's message is the reason (never a bare 500).
            err = InstanceError(502, str(exc))
            raise HTTPException(err.status, err.detail) from exc

    @r.get("/v1/instances/config")
    def instances_config(who: Principal = Depends(current)) -> dict[str, Any]:
        cfg = config()
        return {
            "sizes": cfg["sizes"],
            "environments": cfg["environments"],
            "max_replicas": cfg.get("max_replicas", 3),
            "sleep_after_minutes": cfg["sleep_after_minutes"],
            "sync_timeout_s": cfg.get("sync_timeout_s", 30),
            "rate_limit_per_minute": cfg.get("rate_limit_per_minute", 120),
            "driver": instances.driver.name,
            "public_url": signoff(),
        }

    @r.get("/v1/capacity")
    def capacity(who: Principal = Depends(current)) -> dict[str, Any]:
        return instances.capacity()

    @r.get("/v1/deploy/health")
    async def deploy_health(network: bool = True, who: Principal = Depends(current)) -> dict[str, Any]:
        """``qstudio doctor``, run by this API: Docker, image, network, reachability, capacity, machine."""
        from .. import doctor
        from .control import _api_port

        return await asyncio.to_thread(doctor.run, instances, _api_port[0] if _api_port else None, network=network)

    @r.get("/v1/templates")
    def list_templates(who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return [{"id": k, "name": d.get("name"), "description": d.get("description", "")} for k, d in templates().items() if listed_template(d)]

    @r.post("/v1/instances")
    def create(req: CreateRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.create, who, req.model_dump())

    @r.get("/v1/instances")
    def list_(environment: str | None = None, project: str | None = None, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return instances.list(who, environment, project)

    @r.get("/v1/instances/{inst_id}")
    def get(inst_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return instances.view(call(instances.get, who, inst_id))

    @r.patch("/v1/instances/{inst_id}")
    def patch(inst_id: str, req: PatchRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.update, who, inst_id, req.model_dump(exclude_none=True))

    @r.delete("/v1/instances/{inst_id}")
    def delete(inst_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(instances.destroy, who, inst_id)
        return {"deleted": inst_id}

    @r.post("/v1/instances/{inst_id}/deployments")
    def deploy(inst_id: str, req: DeployRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.deploy, who, inst_id, req.graph)

    @r.get("/v1/instances/{inst_id}/deployments")
    def deployments(inst_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return call(instances.deployments, who, inst_id)

    @r.get("/v1/instances/{inst_id}/deployments/{dep_id}")
    def deployment(inst_id: str, dep_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(instances.get, who, inst_id)
        d = instances.deployment(dep_id)
        if d is None or d["instance_id"] != inst_id:
            raise HTTPException(404, "unknown deployment")
        return {k: v for k, v in d.items() if k != "ir"}

    @r.get("/v1/instances/{inst_id}/deployments/{dep_id}/events")
    async def deployment_events(inst_id: str, dep_id: str, who: Principal = Depends(current)) -> StreamingResponse:
        call(instances.get, who, inst_id)

        async def stream() -> Any:
            sent = 0
            while True:
                d = instances.deployment(dep_id)
                if d is None:
                    return
                lines = (d.get("logs") or "").splitlines()
                for line in lines[sent:]:
                    yield f"event: log\ndata: {json.dumps(line)}\n\n"
                sent = max(sent, len(lines))
                if d["status"] not in ("building", "deploying"):
                    yield f"event: status\ndata: {json.dumps({'status': d['status'], 'error': d.get('error'), 'hint': d.get('hint')})}\n\n"
                    return
                await asyncio.sleep(0.4)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @r.post("/v1/instances/{inst_id}/rollback")
    def rollback(inst_id: str, req: RollbackRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.rollback, who, inst_id, req.deployment_id)

    @r.post("/v1/instances/{inst_id}/promote")
    def promote(inst_id: str, req: PromoteRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.promote, who, inst_id, req.environment)

    @r.get("/v1/instances/{inst_id}/diff")
    def diff(inst_id: str, a: str, b: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.diff, who, inst_id, a, b)

    @r.post("/v1/instances/{inst_id}/sleep")
    def sleep(inst_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(instances.get, who, inst_id)
        call(instances.sleep, inst_id, "requested")  # a driver that cannot sleep says why (502), not a bare 500
        return instances.view(call(instances.get, who, inst_id))

    @r.post("/v1/instances/{inst_id}/wake")
    async def wake(inst_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(instances.get, who, inst_id)
        try:
            await asyncio.to_thread(instances.wake, inst_id)
        except InstanceError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except DriverError as exc:
            err = InstanceError(502, f"Waking failed: {exc}")
            raise HTTPException(err.status, err.detail) from exc
        return instances.view(call(instances.get, who, inst_id))

    @r.post("/v1/instances/{inst_id}/tunnel")
    def tunnel(inst_id: str, req: TunnelRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.tunnel, who, inst_id, req.on, req.acknowledge)

    @r.get("/v1/instances/{inst_id}/logs")
    def logs(inst_id: str, tail: int = 200, q: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:
        return {"lines": call(instances.logs, who, inst_id, tail, q)}

    @r.get("/v1/instances/{inst_id}/logs/stream")
    def logs_stream(inst_id: str, tail: int = 50, who: Principal = Depends(current)) -> StreamingResponse:
        call(instances.get, who, inst_id)

        def stream() -> Any:
            try:
                for line in instances.driver.logs(inst_id, tail=tail, follow=True):
                    yield f"data: {json.dumps(line)}\n\n"
            except Exception as exc:
                yield f"event: error\ndata: {json.dumps(str(exc))}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @r.get("/v1/instances/{inst_id}/metrics")
    def metrics(inst_id: str, minutes: int = 60, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.metrics, who, inst_id, minutes)

    @r.get("/v1/instances/{inst_id}/schema")
    def schema(inst_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.schema, who, inst_id)

    @r.get("/v1/instances/{inst_id}/keys")
    def keys(inst_id: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return call(instances.keys, who, inst_id)

    @r.post("/v1/instances/{inst_id}/keys")
    def create_key(inst_id: str, req: KeyRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.create_key, who, inst_id, req.name)

    @r.delete("/v1/instances/{inst_id}/keys/{key_id}")
    def revoke_key(inst_id: str, key_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        call(instances.revoke_key, who, inst_id, key_id)
        return {"revoked": key_id}

    @r.get("/v1/environments/{environment}/variables")
    def variables(environment: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        return instances.variables(who, environment)

    @r.put("/v1/environments/{environment}/variables/{name}")
    def set_variable(environment: str, name: str, req: VariableRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(instances.set_variable, who, environment, name, req.value)

    @r.delete("/v1/environments/{environment}/variables/{name}")
    def delete_variable(environment: str, name: str, who: Principal = Depends(current)) -> dict[str, Any]:
        instances.delete_variable(who, environment, name)
        return {"deleted": name}

    @r.post("/internal/instances/{inst_id}/usage", include_in_schema=False)
    def usage(inst_id: str, body: dict[str, Any], x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        if not instances.check_token(inst_id, x_qstudio_instance_token):
            raise HTTPException(403, "not this instance")
        return {"micro": call(instances.record_usage, inst_id, body)}

    def instance_only(inst_id: str, token: str) -> None:
        if not instances.check_token(inst_id, token):
            raise HTTPException(403, "not this instance")

    @r.put("/internal/instances/{inst_id}/jobs/{job_id}", include_in_schema=False)
    def save_job(inst_id: str, job_id: str, body: dict[str, Any], x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        call(instances.save_job, inst_id, job_id, body)
        return {"saved": job_id}

    @r.get("/internal/instances/{inst_id}/jobs/{job_id}", include_in_schema=False)
    def get_job(inst_id: str, job_id: str, x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        doc = instances.job(inst_id, job_id)
        if doc is None:
            raise HTTPException(404, "unknown job")
        return doc

    @r.post("/internal/instances/{inst_id}/sweep-points/get", include_in_schema=False)
    def points_get(inst_id: str, body: dict[str, Any], x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        keys = [str(k) for k in body.get("keys", [])][:20_000]
        return {"items": call(instances.point_cache, inst_id).get_many(keys)}

    @r.get("/internal/instances/{inst_id}/datasets/resolve", include_in_schema=False)
    def resolve_dataset(inst_id: str, dataset: str = "", version: str = "latest", x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        return call(instances.resolve_dataset, inst_id, dataset, version)  # type: ignore[no-any-return]

    @r.get("/internal/instances/{inst_id}/tables/{table_sha256}", include_in_schema=False)
    def table(inst_id: str, table_sha256: str, x_qstudio_instance_token: str = Header(default="")) -> Response:
        instance_only(inst_id, x_qstudio_instance_token)
        return Response(call(instances.table_bytes, inst_id, table_sha256), media_type="application/vnd.apache.parquet")

    @r.post("/internal/instances/{inst_id}/artifacts", include_in_schema=False)
    def job_artifacts(inst_id: str, body: dict[str, Any], x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        return {"artifact_ids": call(instances.save_job_artifacts, inst_id, body)}

    @r.post("/internal/instances/{inst_id}/sweep-points/put", include_in_schema=False)
    def points_put(inst_id: str, body: dict[str, Any], x_qstudio_instance_token: str = Header(default="")) -> dict[str, Any]:
        instance_only(inst_id, x_qstudio_instance_token)
        items = {str(k): v for k, v in (body.get("items") or {}).items() if str(k).startswith("pt:") and isinstance(v, dict)}
        call(instances.point_cache, inst_id).put_many(items)
        return {"stored": len(items)}

    return r
