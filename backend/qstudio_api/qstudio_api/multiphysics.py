"""Multiphysics scenario endpoints (Phase 2.0 M6): what the scenario builder and the SDK share.

* ``GET /v1/multiphysics/catalog``: modules, block types, block properties and parameters with their
  units (the builder's palette and inspector), and the capability matrix;
* ``GET /v1/multiphysics/templates``: the builder's starting points (block maps);
* ``POST /v1/multiphysics/validate``: every problem of a scenario as data: errors and warnings with
  reason, fix and the cells concerned, each guard with its value, limit and source, the lattice
  mapping, and the fields the run will store with their units. Units are checked with pint here,
  so the builder's live feedback is the server's own check;
* ``POST /v1/multiphysics/estimate``: CPU seconds (and Batteries when billing is on) at max_steps,
  from a timing run of the solver on this server.

Nothing here runs a simulation: runs go through ``POST /runs`` like any workflow, and the worker
checks the same guards again before it allocates anything.

Every check here uses the caller's limits: the server caps narrowed by the org's plan perks
(``sim_grid_cells``, ``sim_max_steps``, ``sim_frames_stored``; PLAN.md §18) while metering is on.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import Principal

#: A scenario record is small (the block map is nx · ny characters); bigger bodies are refused.
MAX_SCENARIO_BYTES = 2 * 1024 * 1024


class ScenarioRequest(BaseModel):
    scenario: dict[str, Any]


def limits_for(sim: dict[str, Any] | None) -> Any:
    """The caps in force for an org: ``min(plan perk, server cap)`` each (``Batteries.sim_limits``), or the
    server caps alone when ``sim`` is None (metering off)."""
    from qstudio_physics.limits import for_plan, load_limits

    return for_plan(load_limits(), sim, (sim or {}).get("plan"))


def _size_check(scenario: dict[str, Any]) -> None:
    import json

    if len(json.dumps(scenario, separators=(",", ":"))) > MAX_SCENARIO_BYTES:
        raise HTTPException(413, f"the scenario is larger than {MAX_SCENARIO_BYTES // (1024 * 1024)} MB")


def make_router(current: Any, battery_rate: Callable[[], float | None], plan_limits: Callable[[Principal], dict[str, Any] | None] = lambda _who: None) -> APIRouter:
    r = APIRouter()

    def _limits(who: Principal) -> Any:
        return limits_for(plan_limits(who))

    @r.get("/v1/multiphysics/catalog")
    def catalog(who: Principal = Depends(current)) -> dict[str, Any]:
        """Modules, block types and properties, parameters with units, the grid limits, the capability matrix."""
        from qstudio_physics.builder import CAPABILITIES
        from qstudio_physics.builder import catalog as build_catalog

        lim = _limits(who)
        limits = {"max_grid_cells": lim.max_grid_cells, "max_steps": lim.max_steps, "max_frames": lim.max_frames, "grid": {"min": 8, "max": 1024}}
        # Which of these the plan set (the rest are the server's), so the builder can say "upgrade" for those.
        limits["plan"] = {"name": lim.plan, "caps": list(lim.plan_caps)} if lim.plan_caps else None
        return {**build_catalog(), "capabilities": CAPABILITIES, "limits": limits}

    @r.get("/v1/multiphysics/templates")
    def templates(who: Principal = Depends(current)) -> dict[str, Any]:
        """The scenario builder's starting points."""
        from qstudio_physics.builder import TEMPLATES

        return {"templates": list(TEMPLATES.values())}

    @r.post("/v1/multiphysics/validate")
    def validate(req: ScenarioRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        """Errors, warnings, guards, mapping and stored fields of a scenario (never runs it)."""
        from qstudio_physics.builder import validate_scenario

        _size_check(req.scenario)
        return validate_scenario(req.scenario, limits=_limits(who))

    @r.post("/v1/multiphysics/estimate")
    def estimate(req: ScenarioRequest, who: Principal = Depends(current)) -> dict[str, Any]:
        """CPU seconds and Batteries of a run at max_steps (an upper bound), measured on this server."""
        from qstudio_physics.builder import estimate_run

        _size_check(req.scenario)
        return estimate_run(req.scenario, limits=_limits(who), battery_rate=battery_rate())

    return r
