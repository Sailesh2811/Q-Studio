"""Artifact routes (control plane, ``/v1``), scoped to the caller's org.

  GET    /v1/artifacts                       ?run_id=&workflow_id=&kind=&tag=&q=&since=&until=&node=&limit=&offset=
  GET    /v1/artifacts/{id}                  the row, its lineage and what depends on it
  GET    /v1/artifacts/{id}/content          the bytes, for previews (up to 2 MB)
  GET    /v1/artifacts/{id}/download?ttl=    a signed, time-limited URL (also the share link)
  GET    /v1/artifacts/{id}/lineage
  POST   /v1/artifacts/{id}/rerun            re-run the producing run exactly (cache bypassed)
  GET    /v1/artifacts/{id}/reproduced?run_id=   did that re-run produce identical bytes?
  POST   /v1/artifacts/{id}/resume           a checkpoint artifact: a new run whose loop resumes from it
  GET    /v1/artifacts/{a}/compare/{b}       a result diff
  GET    /v1/artifacts/{id}/export?format=   a model as a Qiskit or PennyLane script, or OpenQASM 3
  DELETE /v1/artifacts/{id}?confirm=1        409 with the dependents unless confirmed
  GET    /v1/retention?workflow_id=          PUT /v1/retention   POST /v1/retention/enforce
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from pydantic import BaseModel

from ..auth import Principal
from ..closed import require_instances
from ..blobs import DEFAULT_URL_TTL_S
from .service import ArtifactError, Artifacts


class RetentionRequest(BaseModel):
    mode: str
    n: int | None = None
    days: float | None = None
    workflow_id: str | None = None


def _decode(data: bytes, fmt: str) -> Any:
    if fmt == "json":
        return json.loads(data)
    return data.decode("utf-8", errors="replace")


def compare(a: dict[str, Any], a_data: bytes, b: dict[str, Any], b_data: bytes) -> dict[str, Any]:
    """What changed between two artifacts, by what they hold."""
    out: dict[str, Any] = {"a": a, "b": b, "identical": a["sha256"] == b["sha256"]}
    if a["format"] == "json" and b["format"] == "json":
        va, vb = json.loads(a_data), json.loads(b_data)
        if a["kind"] in ("counts", "probabilities") and isinstance(va, dict) and isinstance(vb, dict):
            ta, tb = sum(va.values()) or 1, sum(vb.values()) or 1
            keys = sorted(set(va) | set(vb), key=lambda k: -abs(va.get(k, 0) / ta - vb.get(k, 0) / tb))
            out["diff"] = {
                "type": "distribution",
                "rows": [{"outcome": k, "a": va.get(k, 0), "b": vb.get(k, 0), "share_a": va.get(k, 0) / ta, "share_b": vb.get(k, 0) / tb} for k in keys[:64]],
                "total_variation": 0.5 * sum(abs(va.get(k, 0) / ta - vb.get(k, 0) / tb) for k in set(va) | set(vb)),
            }
            return out
        xa = va.get("values") if isinstance(va, dict) else va
        xb = vb.get("values") if isinstance(vb, dict) else vb
        if isinstance(xa, list) and isinstance(xb, list) and all(isinstance(x, (int, float)) for x in xa + xb):
            out["diff"] = {"type": "vector", "rows": [{"index": i, "a": xa[i] if i < len(xa) else None, "b": xb[i] if i < len(xb) else None} for i in range(max(len(xa), len(xb)))], "max_abs": max((abs(p - q) for p, q in zip(xa, xb, strict=False)), default=0.0)}
            return out
        if isinstance(va, dict) and isinstance(vb, dict):
            keys = sorted(set(va) | set(vb))
            out["diff"] = {"type": "fields", "rows": [{"key": k, "a": va.get(k), "b": vb.get(k)} for k in keys if va.get(k) != vb.get(k)][:200]}
            return out
    ta, tb = a_data.decode("utf-8", errors="replace"), b_data.decode("utf-8", errors="replace")
    lines = list(difflib.unified_diff(ta.splitlines(), tb.splitlines(), a["name"], b["name"], lineterm="", n=2))
    out["diff"] = {"type": "text", "lines": lines[:2000], "truncated": len(lines) > 2000}
    return out


def make_router(
    artifacts: Artifacts,
    current: Any,
    rerun: Callable[[str, Principal], dict[str, Any]],
    resume: Callable[[str, dict[str, Any], Principal], dict[str, Any]],
    deploy: Callable[[str, dict[str, Any], Principal], dict[str, Any]] | None = None,
    own_run: Callable[[str, Principal], dict[str, Any]] | None = None,
) -> APIRouter:
    r = APIRouter()

    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        try:
            return fn(*args, **kw)
        except ArtifactError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    @r.get("/v1/artifacts")
    def list_artifacts(
        run_id: str | None = None,
        workflow_id: str | None = None,
        kind: str | None = None,
        tag: str | None = None,
        q: str | None = None,
        since: float | None = None,
        until: float | None = None,
        node: str | None = None,
        limit: int = 200,
        offset: int = 0,
        starred: bool | None = None,
        pinned: bool | None = None,
        kinds: str | None = None,
        who: Principal = Depends(current),
    ) -> dict[str, Any]:
        return call(artifacts.list, who.org_id, run_id=run_id, workflow_id=workflow_id, kind=kind, tag=tag, q=q, since=since, until=until, node=node, limit=limit, offset=offset, starred=starred, pinned=pinned, kinds=[k for k in (kinds or "").split(",") if k] or None)  # type: ignore[no-any-return]

    @r.patch("/v1/artifacts/{art_id}")
    def patch_artifact(art_id: str, body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> dict[str, Any]:
        """Rename, tag, pin or star an artifact (its content and recorded name never change)."""
        return call(artifacts.patch, who.org_id, art_id, body)  # type: ignore[no-any-return]

    @r.post("/v1/artifacts/zip")
    def zip_artifacts(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Response:
        """Several artifacts as one zip, with a manifest of their checksums and lineage."""
        ids = body.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise HTTPException(422, "ids: a list of artifact ids")
        name, data = call(artifacts.zip, who.org_id, ids)
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"})

    @r.post("/v1/artifacts", status_code=201)
    def save_output(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> dict[str, Any]:
        """Save one output of a run: {run_id, node, port, name?, tags?}."""
        if own_run is None:
            raise HTTPException(501, "saving outputs is not available here")
        rec = own_run(str(body.get("run_id") or ""), who)  # 404 for another org's run, before anything else
        node, port = body.get("node"), body.get("port")
        if not isinstance(node, str) or not isinstance(port, str):
            raise HTTPException(422, "name the node and port to save")
        tags = body.get("tags") if isinstance(body.get("tags"), list) else []
        return call(artifacts.save_output, rec, node, port, body.get("name"), [str(t) for t in tags])  # type: ignore[no-any-return]

    @r.get("/v1/artifacts/{art_id}")
    def get_artifact(art_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(artifacts.get, who.org_id, art_id)  # type: ignore[no-any-return]

    @r.get("/v1/artifacts/{art_id}/content")
    def artifact_content(art_id: str, who: Principal = Depends(current)) -> Response:
        row, data = call(artifacts.content, who.org_id, art_id)
        # Shown inside the studio only: never as a page of the API's own origin.
        return Response(data, media_type=row["media_type"], headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})

    @r.get("/v1/artifacts/{art_id}/download")
    def artifact_download(art_id: str, ttl: int = DEFAULT_URL_TTL_S, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(artifacts.download, who.org_id, art_id, ttl)  # type: ignore[no-any-return]

    @r.get("/v1/artifacts/{art_id}/lineage")
    def artifact_lineage(art_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(artifacts.lineage, who.org_id, art_id)  # type: ignore[no-any-return]

    @r.post("/v1/artifacts/{art_id}/rerun")
    def artifact_rerun(art_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        row = call(artifacts.get, who.org_id, art_id)
        if not row["run_id"]:
            raise HTTPException(409, "this artifact was not produced by a run")
        return {**rerun(row["lineage"].get("served_from_cache") or row["run_id"], who), "artifact": art_id}

    @r.get("/v1/artifacts/{art_id}/reproduced")
    def artifact_reproduced(art_id: str, run_id: str = "", who: Principal = Depends(current)) -> dict[str, Any]:
        row = call(artifacts.get, who.org_id, art_id)
        if not run_id:
            raise HTTPException(422, "Name the re-run to check (?run_id=…).")
        found = call(artifacts.list, who.org_id, run_id=run_id, kind=row["kind"], limit=500)["items"]
        twin = next((a for a in found if a["name"] == row["name"] and a["node"] == row["node"] and a["port"] == row["port"]), None)
        if twin is None:
            return {"match": None, "artifact": None, "note": "that run has not produced this artifact (yet)"}
        return {"match": twin["sha256"] == row["sha256"], "artifact": twin}

    @r.post("/v1/artifacts/{art_id}/resume")
    def artifact_resume(art_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        row, data = call(artifacts.content, who.org_id, art_id)
        if row["kind"] != "checkpoint":
            raise HTTPException(409, "only a loop checkpoint artifact can be resumed")
        state = json.loads(data)
        return {**resume(row["run_id"], {state["stage"]: state["state"]}, who), "artifact": art_id}

    @r.get("/v1/artifacts/{art_id}/export")
    def artifact_export(art_id: str, format: str = "qiskit", who: Principal = Depends(current)) -> Response:  # noqa: A002 - the query parameter's name
        from .model_export import ExportError, export_model

        row, data = call(artifacts.content, who.org_id, art_id)
        if row["kind"] != "model":
            raise HTTPException(409, "only a model artifact can be exported as a circuit")
        try:
            filename, media, text = export_model(json.loads(data), format)
        except ExportError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(text, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Content-Type-Options": "nosniff"})

    @r.post("/v1/artifacts/{art_id}/deploy", dependencies=[Depends(require_instances)])
    def artifact_deploy(art_id: str, body: dict[str, Any], who: Principal = Depends(current)) -> dict[str, Any]:
        row = call(artifacts.get, who.org_id, art_id)
        if row["kind"] != "model":
            raise HTTPException(409, "only a model artifact can be deployed as a predictor")
        if deploy is None:
            raise HTTPException(503, "deployments are not available on this platform")
        return deploy(art_id, body, who)

    @r.get("/v1/artifacts/{a}/compare/{b}")
    def artifact_compare(a: str, b: str, who: Principal = Depends(current)) -> dict[str, Any]:
        ra, da = call(artifacts.content, who.org_id, a)
        rb, db = call(artifacts.content, who.org_id, b)
        return compare(ra, da, rb, db)

    @r.delete("/v1/artifacts/{art_id}")
    def delete_artifact(art_id: str, confirm: bool = False, who: Principal = Depends(current)) -> dict[str, Any]:
        return call(artifacts.delete, who.org_id, art_id, confirm)  # type: ignore[no-any-return]

    @r.get("/v1/retention")
    def get_retention(workflow_id: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:
        return artifacts.policy(who.org_id, workflow_id)

    @r.put("/v1/retention")
    def put_retention(req: RetentionRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        policy = {"mode": req.mode, **({"n": req.n} if req.n is not None else {}), **({"days": req.days} if req.days is not None else {})}
        out = call(artifacts.set_policy, who.org_id, policy, req.workflow_id)
        return {"policy": out, "enforced": artifacts.enforce(who.org_id, req.workflow_id)}

    @r.post("/v1/retention/enforce")
    def enforce_retention(workflow_id: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:
        return artifacts.enforce(who.org_id, workflow_id)

    return r
