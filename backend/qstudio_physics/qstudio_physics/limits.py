"""Server-wide caps on simulation size (PLAN.md §18): ``multiphysics`` in ``config/multiphysics.yaml``.

The file is found in ``config/`` of the working directory or of a parent of this package.
``multiphysics.frames`` (M4) sets the frame budget and the API's response cap.

Per-plan perks (``config/plans.yaml``: ``sim_grid_cells``, ``sim_max_steps``, ``sim_frames_stored``; PLAN.md
§18) narrow these caps with :func:`for_plan`: the effective limit is ``min(plan perk, server cap)``, and a
refusal by a cap the plan set says so and offers the upgrade (``guards._caps``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]


@dataclass(frozen=True)
class Limits:
    max_grid_cells: int
    max_steps: int
    source: str = "config/multiphysics.yaml (multiphysics)"
    #: Frames (M4, ``multiphysics.frames``): kept by default, the most a scenario may ask for, the
    #: starting interval in steps, the float32 share, and the API's cap on a frame range or export.
    default_frames: int = 100
    max_frames: int = 1000
    frame_every: int = 100
    raw_every: int = 10
    max_response_bytes: int = 16 * 1024 * 1024
    #: 3D runs (Phase 2.1): the most lattice-node updates a run may ask for, cells × max_steps
    #: (``multiphysics.max_cell_steps_3d``; chosen from the measured 3D throughput, VERIFICATION.md "3D").
    max_cell_steps_3d: int = 20_000_000_000
    #: 3D runs: the most stored frames × cells (``multiphysics.frames.max_cell_frames_3d``; chosen: 100 frames of the
    #: largest grid, 262,144 cells). A 3D run's default frame count is reduced to fit; asking for more is refused.
    max_cell_frames_3d: int = 26_214_400
    #: The plan whose perks narrowed these caps (its display name), or None for the server caps alone.
    plan: str | None = None
    #: Which caps the plan set (``max_grid_cells``, ``max_steps``, ``max_frames``): lower than the server's.
    plan_caps: tuple[str, ...] = ()

    def source_of(self, cap: str) -> str:
        """Where a cap comes from: the plan's perk, or the server configuration."""
        if cap in self.plan_caps:
            return f"the {self.plan} plan ({CAP_PERKS[cap]}, config/plans.yaml)"
        return self.source


#: The cap each plan perk narrows (PLAN.md §18).
CAP_PERKS: dict[str, str] = {"max_grid_cells": "sim_grid_cells", "max_steps": "sim_max_steps", "max_frames": "sim_frames_stored"}


def for_plan(limits: Limits, perks: Mapping[str, object] | None, plan: str | None = None) -> Limits:
    """The caps of one org: each ``min(plan perk, server cap)``. Without perks (billing off) the server caps."""
    if not perks:
        return limits
    changes: dict[str, int] = {}
    for cap, perk in CAP_PERKS.items():
        value = perks.get(perk)
        if value is None or isinstance(value, bool):
            continue
        n = int(value)  # type: ignore[call-overload]
        if n < 1:
            raise RuntimeError(f"plans.yaml: {perk} must be at least 1, got {value!r}")
        if n < getattr(limits, cap):
            changes[cap] = n
    if not changes:
        return limits
    frames = changes.get("max_frames", limits.max_frames)
    return replace(limits, **changes, default_frames=min(limits.default_frames, frames), plan=plan or "current", plan_caps=tuple(c for c in CAP_PERKS if c in changes))


def _config_path() -> Path | None:
    name = "multiphysics.yaml"
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / "config" / name).exists():
            return base / "config" / name
    return None


def limits_from(cfg: dict[str, Any], source: str) -> Limits:
    section = cfg.get("multiphysics")
    if not isinstance(section, dict):
        raise RuntimeError(f"{source} has no 'multiphysics' section (max_grid_cells, max_steps)")
    cells, steps = int(section["max_grid_cells"]), int(section["max_steps"])
    if cells < 1 or steps < 1:
        raise RuntimeError(f"{source}: multiphysics.max_grid_cells and max_steps must be positive")
    frames = section.get("frames") or {}
    if not isinstance(frames, dict):
        raise RuntimeError(f"{source}: multiphysics.frames must be a mapping")
    d = Limits(0, 0)
    values = {
        "default_frames": int(frames.get("default", d.default_frames)),
        "max_frames": int(frames.get("max", d.max_frames)),
        "frame_every": int(frames.get("every", d.frame_every)),
        "raw_every": int(frames.get("raw_every", d.raw_every)),
        "max_response_bytes": int(frames.get("max_response_bytes", d.max_response_bytes)),
        "max_cell_steps_3d": int(section.get("max_cell_steps_3d", d.max_cell_steps_3d)),
        "max_cell_frames_3d": int(frames.get("max_cell_frames_3d", d.max_cell_frames_3d)),
    }
    if values["max_frames"] < 1 or not 0 <= values["default_frames"] <= values["max_frames"] or values["frame_every"] < 1 or values["raw_every"] < 1 or values["max_response_bytes"] < 1:
        raise RuntimeError(f"{source}: multiphysics.frames needs max >= 1, 0 <= default <= max, every >= 1, raw_every >= 1, max_response_bytes >= 1")
    if values["max_cell_steps_3d"] < 1 or values["max_cell_frames_3d"] < 1:
        raise RuntimeError(f"{source}: multiphysics.max_cell_steps_3d and frames.max_cell_frames_3d must be positive")
    return Limits(max_grid_cells=cells, max_steps=steps, source=f"{source} (multiphysics)", **values)


@cache
def load_limits() -> Limits:
    """The configured caps. Without the config file the run is refused, never left unbounded."""
    path = _config_path()
    if path is None or not path.exists():
        raise RuntimeError("config/multiphysics.yaml not found (it holds the multiphysics caps)")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return limits_from(cfg, f"config/{path.name}")
