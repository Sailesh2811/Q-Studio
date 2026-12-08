"""Routes for the extension SDK's data model: targets (QTD) and execution graphs (QEG).

* ``GET /v1/targets``, ``GET /v1/targets/{id}``: every target and its full QTD v1;
* ``POST /v1/targets``: import a QTD the person supplies (validated; kept as a file);
  ``DELETE /v1/targets/{id}``: remove an imported one;
* ``GET /v1/runs/{run_id}/qeg``: the QEG of a stored run;
* ``POST /v1/qeg/observe``: build and compile a workflow for a target without running it.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import qeg, qtd


class Observe(BaseModel):
    graph: dict[str, Any]
    target: str = "backend:menos"
    optimization_level: int | None = None
    compiler: str | None = None
    snapshots: bool = True


def make_router(current: Any, own_run: Callable[[str, Any], dict[str, Any]]) -> APIRouter:
    r = APIRouter(tags=["model"])

    @r.get("/v1/targets")
    def targets(_who: Any = Depends(current)) -> list[dict[str, Any]]:
        return qtd.list_targets()

    @r.get("/v1/targets/{target_id}")
    def target(target_id: str, _who: Any = Depends(current)) -> dict[str, Any]:
        try:
            return qtd.get(target_id)
        except qtd.QTDError as exc:
            raise HTTPException(404, {"code": "no_target", "message": str(exc)}) from exc

    @r.post("/v1/targets")
    def import_target(body: dict[str, Any], _who: Any = Depends(current)) -> dict[str, Any]:
        try:
            return qtd.register(body)
        except qtd.QTDError as exc:
            raise HTTPException(422, {"code": "invalid_qtd", "message": str(exc)}) from exc

    @r.delete("/v1/targets/{target_id}")
    def remove_target(target_id: str, _who: Any = Depends(current)) -> dict[str, Any]:
        kind, _, name = target_id.partition(":")
        if kind != "user":
            raise HTTPException(409, {"code": "not_imported", "message": "only imported targets (user:<name>) can be removed"})
        try:
            removed = qtd.remove(name)
        except qtd.QTDError as exc:
            raise HTTPException(422, {"code": "invalid_name", "message": str(exc)}) from exc
        if not removed:
            raise HTTPException(404, {"code": "no_target", "message": f"no imported target {name!r}"})
        return {"removed": target_id}

    @r.get("/v1/runs/{run_id}/qeg")
    def run_qeg(run_id: str, who: Any = Depends(current)) -> dict[str, Any]:
        return qeg.from_run(own_run(run_id, who))

    @r.post("/v1/qeg/observe")
    def observe(body: Observe, _who: Any = Depends(current)) -> dict[str, Any]:
        try:
            return qeg.observe(body.graph, body.target, optimization_level=body.optimization_level, compiler=body.compiler, snapshots=body.snapshots)
        except (qeg.QEGError, qtd.QTDError) as exc:
            raise HTTPException(422, {"code": "cannot_observe", "message": str(exc)}) from exc

    return r
