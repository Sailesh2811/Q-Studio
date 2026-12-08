"""3D scenarios, guards, cases and benchmark references (Phase 2.1; PLAN.md "3D as built", milestone 2)."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_physics import GuardRefused
from qstudio_physics.cases import cube_scenario, parse_case, parse_case_within
from qstudio_physics.errors import ScenarioError
from qstudio_physics.limits import Limits, load_limits
from qstudio_physics.scenario import parse_flow, parse_thermal
from qstudio_physics.solver3d import CoupledSolver3D, FlowSolver3D


def lid(n: int = 6, **params: Any) -> dict[str, Any]:
    return cube_scenario("lid_driven_cavity_3d", n, {"Re": 50}, {"max_steps": 60, "frames": 4, "frame_every": 20, **params})


def heated(n: int = 6, **params: Any) -> dict[str, Any]:
    return cube_scenario("heated_cavity_3d", n, {"Ra": 1e3, "Pr": 0.71}, {"max_steps": 60, "frames": 4, "frame_every": 20, **params})


def guards(rec: dict[str, Any], parse: Any = parse_flow) -> dict[str, str]:
    return {g.name: g.level for g in parse(rec, limits=load_limits(), enforce_guards=False).guards}


def test_cube_scenarios_parse_to_3d_solvers() -> None:
    scn = parse_flow(lid(), limits=load_limits())
    assert scn.nz == 8 and scn.is3d
    s = scn.solver()
    assert isinstance(s, FlowSolver3D)
    solid = scn.solid()
    assert solid.shape == (8, 8, 8)
    assert solid[1:-1, 1:-1, 1:-1].sum() == 0 and solid[0].all() and solid[-1].all()
    # the lid is solid with a velocity along +x on the top face
    w = scn.wall_velocity()
    assert (w[0][1:-1, -1, :] > 0).all() and w[1:].max() == 0
    tscn = parse_thermal(heated(), limits=load_limits())
    assert isinstance(tscn.coupled(), CoupledSolver3D)
    assert tscn.mapping.scalar_cs2 == 0.25 and tscn.mapping.tau_g == pytest.approx(tscn.mapping.kappa_lattice / 0.25 + 0.5)


def test_3d_guards() -> None:
    g = guards(lid())
    assert g["dimensions"] == "ok" and g["collision_3d"] == "ok" and g["cell_steps"] == "ok" and g["moving_wall_mass"] == "ok"
    assert guards(lid(collision="mrt"))["collision_3d"] == "refuse"
    # a lid that stops short of the side walls leaks mass at its ends: warned
    rec = lid()
    rec["blocks"][3]["rect"] = [1, 7, 6, 7]
    rec["blocks"].insert(0, {"type": "solid", "rect": [0, 7, 0, 7], "z": [1, 6]})
    rec["blocks"].insert(0, {"type": "solid", "rect": [7, 7, 7, 7], "z": [1, 6]})
    assert guards(rec)["moving_wall_mass"] == "warn"
    # the 3D node-update cap
    small = Limits(max_grid_cells=10**6, max_steps=10**9, max_cell_steps_3d=1000)
    res = {r.name: r for r in parse_flow(lid(), limits=small, enforce_guards=False).guards}
    assert res["cell_steps"].level == "refuse" and "max_steps" in (res["cell_steps"].fix or "")
    with pytest.raises(GuardRefused):
        parse_flow(lid(), limits=small)
    assert guards(heated(), parse_thermal)["verified_range_3d"] == "ok"
    assert guards(cube_scenario("heated_cavity_3d", 6, {"Ra": 1e5, "Pr": 0.71}, {"max_steps": 60}), parse_thermal)["verified_range_3d"] == "warn"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r["blocks"].append({"type": "inlet", "rect": [0, 3, 0, 3], "velocity": {"value": 1, "unit": "m/s"}, "direction": "+x"}), "not available in 3D"),
        (lambda r: r["blocks"].pop(), "face has cells in no block"),
        (lambda r: r["blocks"][0].update(z=[0, 9]), "nz = 8"),
        (lambda r: r["blocks"][3].update(direction="+y"), "moves along it"),
        (lambda r: r["grid"].update(nz=2), "nz >= 3"),
        (lambda r: r.update(module="species"), "two-dimensional"),
    ],
)
def test_3d_scenario_errors(change: Any, message: str) -> None:
    rec = lid()
    change(rec)
    with pytest.raises(ScenarioError, match=message):
        parse_flow(rec, limits=load_limits()) if rec.get("module") != "species" else __import__("qstudio_physics").parse_species(rec, limits=load_limits())


def test_2d_records_refuse_layers() -> None:
    from physicskit import cavity_scenario

    rec = cavity_scenario()
    rec["blocks"][0]["z"] = [0, 0]
    with pytest.raises(ScenarioError, match="unknown fields"):
        parse_flow(rec, limits=load_limits())


def test_3d_frames_are_capped_by_cells() -> None:
    from qstudio_physics.guards import frames_3d

    lim = Limits(max_grid_cells=10**6, max_steps=10**7, max_cell_frames_3d=10_000)
    assert frames_3d(None, 512, lim) == 19 and frames_3d(5, 512, lim) == 5
    res = {r.name: r for r in parse_flow(lid(frames=50), limits=lim, enforce_guards=False).guards}
    assert res["cell_frames"].level == "refuse" and "at most 19 frames" in (res["cell_frames"].fix or "")
    rec = lid()
    del rec["parameters"]["frames"]
    assert {r.name: r.level for r in parse_flow(rec, limits=lim, enforce_guards=False).guards}["cell_frames"] == "ok"


def test_3d_cases_and_references() -> None:
    from qstudio_physics.references import lookup

    c = parse_case({"case": "heated_cavity_3d", "n": 36, "Ra": 1e4, "estimate": "gci-3grid"})
    assert c.grids() == [36, 24, 16]
    with pytest.raises(ScenarioError, match="multiple of 18"):
        parse_case({"case": "lid_driven_cavity_3d", "n": 24, "Re": 100, "estimate": "gci-3grid"})
    # the default step bound fits the 3D node-update cap on the finest grid
    lim = Limits(max_grid_cells=10**6, max_steps=10**7, max_cell_steps_3d=10**8)
    assert parse_case_within({"case": "lid_driven_cavity_3d", "n": 16, "Re": 100}, lim).max_steps == 10**8 // 18**3
    # the tables as transcribed (SOURCES.md B7, B8)
    assert lookup("tric2000", 1e4)["Nu_0"].value == 2.0542 and lookup("tric2000", 1e3)["Nu_0"].value == 1.07
    ku = lookup("ku1987", 100.0)
    assert (ku["x_vortex"].value, ku["y_vortex"].value, ku["x_vortex"].e_ref) == (0.6, 0.75, 0.005)
