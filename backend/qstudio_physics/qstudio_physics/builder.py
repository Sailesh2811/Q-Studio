"""What the scenario builder and the SDK share (PLAN.md §15–16): validation, estimates,
templates, the block catalog and the capability matrix.

* ``validate_scenario(record)`` never raises for a bad scenario: it returns every problem as data
  (``errors`` with path, message, fix and the cells concerned; ``warnings``; each guard with its
  value, limit and source; the lattice mapping; the fields the run will store, with their units).
  A run is allowed only when ``valid`` is true; the worker checks the same guards again.
* ``estimate_run(record)``: cells × steps × the seconds per cell-step **measured on this machine**
  for the module (a short run of the real solver, timed once per process), so the estimate is
  labelled ``"kind": "estimate"`` and says where its number came from.
* ``TEMPLATES``: starting points for the builder, written as block maps (``scenario_map.py``).
* ``CAPABILITIES``: what is supported and what is not, with the guard or reason that says so.
"""

from __future__ import annotations

import platform
import time
from collections.abc import Callable
from functools import cache
from typing import Any, Final

from .errors import PhysicsError, ScenarioError
from .limits import Limits
from .scenario import ALL_BLOCK_TYPES, BLOCK_TYPES, MODULES, FlowScenario, ThermalScenario, parse_flow, parse_species, parse_thermal
from .scenario_map import to_map
from .version import SOLVER_VERSION, SOLVER_VERSION_3D

PARSERS: Final[dict[str, Callable[..., Any]]] = {"flow": parse_flow, "thermal_flow": parse_thermal, "species": parse_species}
#: The node that runs each module.
NODE_OF: Final = {"flow": "lbm_flow", "thermal_flow": "lbm_thermal_flow", "species": "lbm_species"}

#: Supported and unsupported physics (PLAN.md §1, §7, §16): the matrix cited when a request is refused.
CAPABILITIES: Final[dict[str, Any]] = {
    "solver": f"D2Q9 lattice Boltzmann (flow) + D2Q5 (temperature, species), {SOLVER_VERSION}; 3D: D3Q19 (flow) + D3Q7 (temperature), {SOLVER_VERSION_3D}",
    "supported": {
        "dimensions": [2, 3],
        "flow": ["laminar", "incompressible (low Mach)"],
        "modules": {
            "flow": "2D laminar flow: walls, velocity inlets, pressure outlets, moving walls; 3D (nz > 1): closed or periodic boxes with walls and moving walls",
            "thermal_flow": "natural convection (Boussinesq, two-way) in closed or periodic domains: heaters, coolers, walls; 2D and 3D",
            "species": "flow carrying one species (advection-diffusion, first-order sink), one-way coupled; 2D only",
        },
        "collisions": ["regularized (default)", "bgk", "mrt (2D only)"],
    },
    "not_supported": [
        {"feature": "3d_inlets_outlets", "reason": "3D runs are closed or periodic boxes: velocity inlets and pressure outlets are 2D only (block types refused for nz > 1)"},
        {"feature": "3d_species", "reason": "the species module is 2D only (nz must be 1)"},
        {"feature": "3d_mrt", "reason": "the MRT collision is the D2Q9 model; 3D uses regularized or BGK (guard 'collision_3d')"},
        {"feature": "turbulence", "reason": "no turbulence model; laminar flow only, Re <= 1000 (guard 'reynolds_supported')"},
        {"feature": "compressible", "reason": "lattice Boltzmann here is weakly compressible: Mach <= 0.3 is refused above (guard 'mach'); shocks and compressible flow are out of scope"},
        {"feature": "free_surface", "reason": "single phase only"},
        {"feature": "moving_boundary", "reason": "solid blocks are fixed (moving walls slide along a domain edge only)"},
        {"feature": "fsi", "reason": "no fluid-structure interaction"},
        {"feature": "mesh_import", "reason": "geometry is drawn on the lattice (blocks); no mesh import"},
        {"feature": "high_rayleigh", "reason": "Ra > 1e6 is refused (guard 'rayleigh_supported', the benchmark range)"},
        {"feature": "forced_convection_heat", "reason": "thermal_flow has no inlets/outlets in this version (closed or periodic domains)"},
    ],
}

#: Parameters the builder's inspector offers, per module: (name, kind, default unit, unit options, help).
#: ``kind`` is a units.py dimension kind, "number" (dimensionless) or "choice".
_FLOW_PARAMS: Final[list[dict[str, Any]]] = [
    {"name": "Re", "kind": "number", "min": 0, "max": 1000, "help": "Reynolds number U L / nu (or give viscosity)"},
    {"name": "viscosity", "kind": "viscosity", "unit": "m**2/s", "units": ["m**2/s", "mm**2/s", "cm**2/s"], "help": "kinematic viscosity (instead of Re)"},
    {"name": "reference_length", "kind": "length", "unit": "m", "units": ["m", "cm", "mm"], "help": "L of Re (default: grid length)"},
    {"name": "reference_velocity", "kind": "velocity", "unit": "m/s", "units": ["m/s", "cm/s", "mm/s"], "help": "U of Re (default: the fastest inlet or wall)"},
]
_COMMON_PARAMS: Final[list[dict[str, Any]]] = [
    {"name": "collision", "kind": "choice", "options": ["regularized", "bgk", "mrt"], "default": "regularized", "help": "collision operator"},
    {"name": "max_steps", "kind": "integer", "min": 1, "default": 20000, "help": "most steps (the run stops early at steady state)"},
    {"name": "steady_tolerance", "kind": "number", "min": 1e-12, "max": 1e-4, "default": 1e-8, "help": "steady-state residual"},
    {"name": "frames", "kind": "integer", "min": 0, "help": "frames to store (0 = final fields only)"},
]
PARAMETERS: Final[dict[str, list[dict[str, Any]]]] = {
    "flow": [*_FLOW_PARAMS, *_COMMON_PARAMS],
    "species": [
        *_FLOW_PARAMS,
        {"name": "Sc", "kind": "number", "min": 0.1, "max": 10, "help": "Schmidt number nu / D (or give diffusivity)"},
        {"name": "diffusivity", "kind": "diffusivity", "unit": "m**2/s", "units": ["m**2/s", "mm**2/s"], "help": "species diffusivity D"},
        {"name": "Da", "kind": "number", "min": 0, "max": 5, "help": "Damkohler number k L / U (or give rate)"},
        {"name": "rate", "kind": "rate", "unit": "1/s", "units": ["1/s", "1/min"], "help": "first-order rate constant k"},
        *_COMMON_PARAMS,
    ],
    "thermal_flow": [
        {"name": "Ra", "kind": "number", "min": 0, "max": 1e6, "help": "Rayleigh number g beta dT L^3 / (nu kappa)"},
        {"name": "Pr", "kind": "number", "min": 0, "max": 100, "default": 0.71, "help": "Prandtl number nu / kappa"},
        {"name": "reference_length", "kind": "length", "unit": "m", "units": ["m", "cm", "mm"], "help": "L of Ra (the distance between the walls)"},
        {"name": "viscosity", "kind": "viscosity", "unit": "m**2/s", "units": ["m**2/s", "mm**2/s"], "help": "optional: physical time and m/s"},
        {"name": "reference_temperature", "kind": "temperature", "unit": "K", "units": ["K", "degC"], "help": "theta blocks: T at theta = 0"},
        {"name": "temperature_difference", "kind": "temperature_difference", "unit": "K", "units": ["K", "delta_degC"], "help": "theta blocks: dT"},
        {"name": "gravity", "kind": "choice", "options": ["-y", "+y", "-x", "+x"], "default": "-y", "help": "direction of gravity"},
        *_COMMON_PARAMS,
    ],
}
#: Block properties the inspector edits: (property, kind, default unit, unit options).
BLOCK_PROPERTIES: Final[dict[str, list[dict[str, Any]]]] = {
    "solid": [],
    "inlet": [
        {"name": "velocity", "kind": "velocity", "unit": "m/s", "units": ["m/s", "cm/s", "mm/s"], "help": "speed (centreline for parabolic)"},
        {"name": "direction", "kind": "choice", "options": ["+x", "-x", "+y", "-y"], "help": "inward normal"},
        {"name": "profile", "kind": "choice", "options": ["uniform", "parabolic"], "default": "uniform"},
        {"name": "concentration", "kind": "concentration", "unit": "mol/m**3", "units": ["mol/m**3", "mol/L"], "modules": ["species"]},
    ],
    "outlet": [],
    "moving_wall": [
        {"name": "velocity", "kind": "velocity", "unit": "m/s", "units": ["m/s", "cm/s", "mm/s"]},
        {"name": "direction", "kind": "choice", "options": ["+x", "-x", "+y", "-y"], "help": "along the wall"},
    ],
    "heater": [
        {"name": "temperature", "kind": "temperature", "unit": "K", "units": ["K", "degC"], "help": "physical (or give theta)"},
        {"name": "theta", "kind": "number", "help": "dimensionless (T - T_ref)/dT"},
    ],
    "cooler": [
        {"name": "temperature", "kind": "temperature", "unit": "K", "units": ["K", "degC"], "help": "physical (or give theta)"},
        {"name": "theta", "kind": "number", "help": "dimensionless (T - T_ref)/dT"},
    ],
    "emitter": [{"name": "concentration", "kind": "concentration", "unit": "mol/m**3", "units": ["mol/m**3", "mol/L"]}],
}


def catalog() -> dict[str, Any]:
    """Modules, their block types, block properties and parameters (the builder's palette and inspector)."""
    return {
        "modules": list(MODULES),
        "node_of": dict(NODE_OF),
        "block_types": {m: list(t) for m, t in BLOCK_TYPES.items()},
        "all_block_types": list(ALL_BLOCK_TYPES),
        "block_properties": BLOCK_PROPERTIES,
        "parameters": PARAMETERS,
        "solver_version": SOLVER_VERSION,
    }


# -- validation ----------------------------------------------------------------------------------


def _fields(scn: FlowScenario | ThermalScenario) -> list[dict[str, Any]]:
    """The fields a run of this scenario stores, with their units (run.py, frames)."""
    w = [{"name": "uz"}] if scn.nz > 1 else []  # 3D adds u_z (run.py)
    if isinstance(scn, ThermalScenario):
        v = "m/s" if scn.mapping.dt is not None else "kappa/L"
        t = {"name": "T", "unit": "K"} if scn.physical else {"name": "theta", "unit": None}
        return [{"name": "ux", "unit": v}, {"name": "uy", "unit": v}, *({**x, "unit": v} for x in w), {"name": "rho", "unit": "lattice"}, t]
    out = [{"name": "ux", "unit": "m/s"}, {"name": "uy", "unit": "m/s"}, *({**x, "unit": "m/s"} for x in w), {"name": "rho", "unit": "lattice"}]
    if scn.module == "species":
        out.append({"name": "c", "unit": "mol/m**3"})
    return out


def _mapping(scn: FlowScenario | ThermalScenario) -> dict[str, Any]:
    if isinstance(scn, FlowScenario) and scn.species is not None:
        return dict(scn.species.to_json())
    return dict(scn.mapping.to_json())


def validate_scenario(record: Any, *, limits: Limits) -> dict[str, Any]:
    """Every problem of a scenario, as data (see the module docstring). Never raises for a bad scenario."""
    module = record.get("module") if isinstance(record, dict) else None
    out: dict[str, Any] = {"valid": False, "module": module, "errors": [], "warnings": [], "guards": [], "mapping": None, "fields": [], "sha256": None, "node": NODE_OF.get(str(module))}
    if module not in PARSERS:
        out["errors"].append({"code": "invalid_scenario", "path": "scenario.module", "message": f"unknown module {module!r}", "fix": f"use one of {', '.join(MODULES)}"})
        return out
    try:
        scn = PARSERS[str(module)](record, limits=limits, enforce_guards=False)
    except PhysicsError as exc:
        out["errors"].append(exc.to_json())
        return out
    for g in scn.guards:
        row = g.to_json()
        out["guards"].append(row)
        if g.level == "refuse":
            out["errors"].append({"code": "guard_refused", "path": f"guards.{g.name}", "guard": g.name, "message": g.reason, "fix": g.fix, "source": g.source})
        elif g.level == "warn":
            out["warnings"].append({"code": "guard_warning", "path": f"guards.{g.name}", "guard": g.name, "message": g.reason, "fix": g.fix, "source": g.source})
    out["mapping"] = _mapping(scn)
    out["fields"] = _fields(scn)
    out["sha256"] = scn.sha256
    fluid = int((~scn.solid()).sum())
    out["summary"] = {"nx": scn.nx, "ny": scn.ny, "cells": scn.nx * scn.ny * scn.nz, "fluid_cells": fluid, "blocks": len(scn.blocks), "max_steps": scn.max_steps, "collision": scn.collision}
    if scn.nz > 1:
        out["summary"]["nz"] = scn.nz
    out["valid"] = not out["errors"]
    return out


#: The size caps a plan's perks narrow (PLAN.md §18), as guard names.
CAP_GUARDS: Final = ("grid_cells", "steps", "frames")
#: The perk behind each cap guard.
CAP_PERK: Final = {"grid_cells": "sim_grid_cells", "steps": "sim_max_steps", "frames": "sim_frames_stored"}


def cap_refusals(node_type: str, params: dict[str, Any], limits: Limits) -> list[dict[str, Any]]:
    """The size caps (cells, steps, frames) a physics node's own parameters exceed under ``limits``.

    Run admission's check (``qstudio_api.main._admit``): the scenario of an ``lbm_*`` node, or each grid of a
    ``field_metrics`` case. Each row is a refused guard (name, value, limit, source, reason, fix). Other guards
    and malformed records are the Build Factory's (``validate_params``); a scenario wired from another node is
    checked by the worker when it arrives."""
    from .cases import parse_case_within
    from .cases import scenario as case_scenario

    records: list[tuple[str, Any]] = []
    if node_type in NODE_OF.values() and isinstance(params.get("scenario"), dict):
        module = next(m for m, n in NODE_OF.items() if n == node_type)
        records.append((module, params["scenario"]))
    elif node_type == "field_metrics" and params.get("case") is not None:
        try:
            case = parse_case_within(params["case"], limits)
        except PhysicsError:
            return []
        if case.kind == "heater_placement" and not case.active_sites:
            return []
        module = "flow" if case.kind in ("lid_driven_cavity", "lid_driven_cavity_3d") else "species" if case.kind == "channel_reaction" else "thermal_flow"
        records += [(module, case_scenario(case.at(n))) for n in case.grids()[:1]]  # the finest grid is the largest
    out: list[dict[str, Any]] = []
    for module, record in records:
        try:
            scn = PARSERS[module](record, limits=limits, enforce_guards=False)
        except PhysicsError:
            continue
        out += [{**g.to_json(), "perk": CAP_PERK[g.name]} for g in scn.guards if g.name in CAP_GUARDS and g.level == "refuse"]
    return out


# -- estimates -----------------------------------------------------------------------------------

#: Steps of the timing run per module (chosen: long enough to be timed, short enough for a request).
_TIMING_STEPS: Final = 120


@cache
def seconds_per_cell_step(module: str) -> dict[str, Any]:
    """Seconds per cell-step of this module's solver, timed now on this machine (once per process)."""
    record = TEMPLATES[_TIMING_TEMPLATE[module]]["scenario"]
    base = module.removesuffix("_3d")
    scn = PARSERS[base](record, limits=Limits(max_grid_cells=10**9, max_steps=10**9, source="timing run"), enforce_guards=False)
    solver: Any = scn.solver() if base == "flow" else scn.coupled()
    solver.step(5)  # warm-up (allocations, caches)
    t0 = time.perf_counter()
    solver.step(_TIMING_STEPS)
    elapsed = time.perf_counter() - t0
    cells = scn.nx * scn.ny * scn.nz
    cell_steps = cells * _TIMING_STEPS
    return {
        "seconds_per_cell_step": elapsed / cell_steps,
        "measured_on": f"{platform.machine()} {platform.python_implementation()} {platform.python_version()}, this server process",
        "timing_run": {"template": _TIMING_TEMPLATE[module], "cells": cells, "steps": _TIMING_STEPS, "seconds": elapsed},
        "solver_version": SOLVER_VERSION if scn.nz == 1 else SOLVER_VERSION_3D,
    }


def estimate_run(record: Any, *, limits: Limits, battery_rate: float | None = None) -> dict[str, Any]:
    """CPU time (and Batteries, with a rate per simulator second) of a run: an upper bound at ``max_steps``."""
    v = validate_scenario(record, limits=limits)
    out: dict[str, Any] = {"kind": "estimate", "valid": v["valid"], "errors": v["errors"]}
    if v.get("summary") is None:
        return out
    s = v["summary"]
    timing = seconds_per_cell_step(str(v["module"]) + ("_3d" if s.get("nz", 1) > 1 else ""))
    cpu = s["cells"] * s["max_steps"] * timing["seconds_per_cell_step"]
    out.update(
        {
            "cells": s["cells"],
            "steps": s["max_steps"],
            "steps_note": "max_steps: an upper bound; the run stops earlier when it reaches steady state",
            "cpu_seconds": cpu,
            "batteries": cpu * battery_rate if battery_rate is not None else None,
            "basis": {**timing, "rate_batteries_per_second": battery_rate},
        }
    )
    return out


# -- templates -----------------------------------------------------------------------------------


def _channel(nx: int = 96, ny: int = 34, obstacle: bool = False) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [
        {"type": "solid", "rect": [0, 0, nx - 1, 0]},
        {"type": "solid", "rect": [0, ny - 1, nx - 1, ny - 1]},
        {"type": "inlet", "rect": [0, 1, 0, ny - 2], "velocity": {"value": 0.01, "unit": "m/s"}, "direction": "+x", "profile": "parabolic"},
        {"type": "outlet", "rect": [nx - 1, 1, nx - 1, ny - 2]},
    ]
    if obstacle:
        c, h = ny // 2, max(1, ny // 8)
        blocks.append({"type": "solid", "rect": [nx // 4, c - h, nx // 4 + 2 * h - 1, c + h - 1]})
    return {
        "module": "flow",
        "grid": {"nx": nx, "ny": ny, "length": {"value": round(0.1 * (nx - 1) / 63, 9), "unit": "m"}},
        "blocks": blocks,
        "parameters": {"Re": 20, "reference_length": {"value": round(0.1 * (ny - 2) / 63, 9), "unit": "m"}, "max_steps": 20000, "frames": 60},
    }


def _lid_cavity(n: int = 32) -> dict[str, Any]:
    return {
        "module": "flow",
        "grid": {"nx": n + 2, "ny": n + 1, "length": {"value": round(0.1 * (n + 1) / n, 9), "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, 0, n]},
            {"type": "solid", "rect": [n + 1, 0, n + 1, n]},
            {"type": "solid", "rect": [1, 0, n, 0]},
            {"type": "moving_wall", "rect": [1, n, n, n], "velocity": {"value": 0.01, "unit": "m/s"}, "direction": "+x"},
        ],
        "parameters": {"Re": 100, "reference_length": {"value": 0.1, "unit": "m"}, "max_steps": 30000, "frames": 60},
    }


def _heated_cavity(n: int = 32) -> dict[str, Any]:
    big = n + 2
    return {
        "module": "thermal_flow",
        "grid": {"nx": big, "ny": big, "length": {"value": round(0.1 * (big - 1) / n, 9), "unit": "m"}},
        "blocks": [
            {"type": "heater", "rect": [0, 1, 0, n], "temperature": {"value": 30, "unit": "degC"}},
            {"type": "cooler", "rect": [big - 1, 1, big - 1, n], "temperature": {"value": 20, "unit": "degC"}},
            {"type": "solid", "rect": [0, 0, big - 1, 0]},
            {"type": "solid", "rect": [0, big - 1, big - 1, big - 1]},
        ],
        "parameters": {"Ra": 10000, "Pr": 0.71, "reference_length": {"value": 0.1, "unit": "m"}, "viscosity": {"value": 1.5e-5, "unit": "m**2/s"}, "max_steps": 30000, "frames": 60},
    }


def _floor_heater(nx: int = 49, ny: int = 34) -> dict[str, Any]:
    third = nx // 3
    return {
        "module": "thermal_flow",
        "grid": {"nx": nx, "ny": ny, "length": {"value": 1.0, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, third - 1, 0]},
            {"type": "heater", "rect": [third, 0, 2 * third - 1, 0], "theta": 1},
            {"type": "solid", "rect": [2 * third, 0, nx - 1, 0]},
            {"type": "cooler", "rect": [0, ny - 1, nx - 1, ny - 1], "theta": 0},
            {"type": "solid", "rect": [0, 1, 0, ny - 2]},
            {"type": "solid", "rect": [nx - 1, 1, nx - 1, ny - 2]},
        ],
        "parameters": {"Ra": 5000, "Pr": 0.71, "reference_length": {"value": round((ny - 1) / (nx - 1), 9), "unit": "m"}, "max_steps": 30000, "frames": 60},
    }


def _mixing_channel(nx: int = 129, ny: int = 34) -> dict[str, Any]:
    half = (ny - 2) // 2
    return {
        "module": "species",
        "grid": {"nx": nx, "ny": ny, "length": {"value": 0.05, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, nx - 1, 0]},
            {"type": "solid", "rect": [0, ny - 1, nx - 1, ny - 1]},
            {"type": "inlet", "rect": [0, 1, 0, half], "velocity": {"value": 0.01, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, ny - 2], "concentration": {"value": 1, "unit": "mol/m**3"}},
            {"type": "inlet", "rect": [0, half + 1, 0, ny - 2], "velocity": {"value": 0.01, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, ny - 2], "concentration": {"value": 0, "unit": "mol/m**3"}},
            {"type": "outlet", "rect": [nx - 1, 1, nx - 1, ny - 2]},
        ],
        "parameters": {"Re": 10, "reference_length": {"value": round(0.05 * (ny - 2) / (nx - 1), 9), "unit": "m"}, "Sc": 1, "Da": 0.5, "max_steps": 30000, "frames": 60},
    }


def _cube(kind: str, n: int = 16) -> dict[str, Any]:
    """The 3D cubes of ``cases.cube_scenario`` (n fluid cells per side), as builder starting points."""
    from .cases import cube_scenario

    if kind == "lid_driven_cavity_3d":
        rec = cube_scenario(kind, n, {"Re": 100}, {"max_steps": 60000, "frames": 40})
    else:
        rec = cube_scenario(kind, n, {"Ra": 1e4, "Pr": 0.71}, {"max_steps": 30000, "frames": 40})
    return rec


def _template(tid: str, title: str, statement: str, record: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    return tid, {"id": tid, "title": title, "statement": statement, "module": record["module"], "status": "experimental", "scenario": to_map(record)}


TEMPLATES: Final[dict[str, dict[str, Any]]] = dict(
    [
        _template("channel", "Channel flow", "Flow between two walls from a parabolic inlet to an outlet (Poiseuille).", _channel()),
        _template("obstacle", "Flow past a block", "A channel with a square obstacle: the wake behind a bluff body at low Re.", _channel(96, 34, obstacle=True)),
        _template("lid_cavity", "Lid-driven cavity", "A square box whose top wall slides: one primary vortex (Re = 100).", _lid_cavity()),
        _template("heated_cavity", "Heated cavity", "Air in a box, hot left wall (30 °C), cold right wall (20 °C): natural convection at Ra = 1e4.", _heated_cavity()),
        _template("floor_heater", "Floor heater", "A heater in the floor under a cold ceiling (dimensionless θ): rising plumes at Ra = 5000.", _floor_heater()),
        _template("mixing_channel", "Mixing and reaction", "Two streams (c = 1 and c = 0) mix and react (first-order sink) along a channel.", _mixing_channel()),
        _template("lid_cube", "Lid-driven cube (3D)", "A cube whose top face slides along x (Re = 100): the 3D cavity, 16 cells per side.", _cube("lid_driven_cavity_3d")),
        _template("heated_cube", "Heated cube (3D)", "A cube with a hot left face and a cold right face (θ = 1 and 0), the other faces adiabatic: natural convection at Ra = 1e4.", _cube("heated_cavity_3d")),
    ]
)
_TIMING_TEMPLATE: Final = {"flow": "lid_cavity", "thermal_flow": "heated_cavity", "species": "mixing_channel", "flow_3d": "lid_cube", "thermal_flow_3d": "heated_cube"}


def template(tid: str) -> dict[str, Any]:
    if tid not in TEMPLATES:
        raise ScenarioError("template", f"unknown template {tid!r}", f"use one of {', '.join(TEMPLATES)}")
    return TEMPLATES[tid]
