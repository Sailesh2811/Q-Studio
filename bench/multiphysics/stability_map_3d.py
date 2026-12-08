"""Measure the 3D stability map that sets the 3D τ-margin guards (Phase 2.1; VERIFICATION.md, "3D stability").

The 2D method (``stability_map.py``) on the 3D solvers, with the 3D cases' geometry (``cases.cube_scenario``: n fluid
cells per side inside a solid frame):

* **flow3d**: lid-driven cube, lid speed U_lat = 0.05 along +x, ``Re = U_lat n / ν_lat``; for BGK and the
  regularized collision and n = 12, 16, 24: the largest stable Re by bracketing (ratio 1.5 up from Re = 100) then
  bisection in log Re (to a ratio of 1.15);
* **thermal3d**: differentially heated cube, Pr = 0.71, U_b,lat = 0.05; the largest stable Ra the same way (ratio 4 up
  from 1e4, then to 1.25), Ra ≤ 1e8.

A run is **unstable** if NaN/Inf appears or the speed exceeds 1 (lattice units) within 10 lid traversals (flow) or
20 buoyancy times n/U_b (thermal); a run whose steady residual stays below 1e−7 earlier is stable (criteria chosen in
M2, unchanged). Output: ``backend/qstudio_physics/qstudio_physics/stability_map_3d.json`` (every run).

    uv run python bench/multiphysics/stability_map_3d.py flow3d thermal3d
"""

from __future__ import annotations

import json
import math
import platform
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from qstudio_physics.errors import Diverged
from qstudio_physics.solver import Grid
from qstudio_physics.solver3d import Buoyancy3D, Collision3D, CoupledSolver3D, FlowSolver3D, ScalarSolver3D
from qstudio_physics.lattice3d import CS2_D3Q7
from qstudio_physics.version import SOLVER_VERSION_3D

OUT = Path(__file__).resolve().parents[2] / "backend/qstudio_physics/qstudio_physics/stability_map_3d.json"
U = 0.05
PR = 0.71
NS = (12, 16, 24)


def _frame(n: int) -> np.ndarray:
    big = n + 2
    solid = np.zeros((big, big, big), dtype=bool)
    solid[0] = solid[-1] = True
    solid[:, 0] = solid[:, -1] = True
    solid[:, :, 0] = solid[:, :, -1] = True
    return solid


def _watch(stepper: Any, flow: FlowSolver3D, steps: int) -> tuple[bool, str, int]:
    try:
        diag = stepper.run(steps, check_every=100, residual_every=100, steady_tolerance=1e-7, consecutive=3)
    except Diverged as exc:
        return False, f"NaN/Inf at step {exc.step}", flow.t
    if diag.max_speed > 1.0:
        return False, f"speed {diag.max_speed:.3g} > 1", flow.t
    return True, "converged" if diag.converged else "ran the full length", flow.t


def flow_run(n: int, re: float, collision: str) -> dict[str, Any]:
    nu = U * n / re
    tau = 3.0 * nu + 0.5
    big = n + 2
    solid = _frame(n)
    wall = np.zeros((3, big, big, big))
    wall[0][1:-1, -1, :] = U
    s = FlowSolver3D(Grid(big, big, big), Collision3D(collision, tau), solid=solid, wall_velocity=wall)
    t = time.perf_counter()
    stable, why, steps = _watch(s, s, int(10 * n / U))
    return {"kind": "flow3d", "collision": collision, "n": n, "Re": re, "tau_margin": tau - 0.5, "stable": stable, "why": why, "steps": steps, "seconds": time.perf_counter() - t}


def thermal_run(n: int, ra: float, collision: str) -> dict[str, Any]:
    nu = U * n * math.sqrt(PR / ra)
    kappa = nu / PR
    tau, tau_g = 3.0 * nu + 0.5, kappa / CS2_D3Q7 + 0.5
    big = n + 2
    solid = _frame(n)
    hot = np.full(solid.shape, np.nan)
    hot[1:-1, 1:-1, 0], hot[1:-1, 1:-1, -1] = 1.0, 0.0
    g = Grid(big, big, big)
    cs = CoupledSolver3D(FlowSolver3D(g, Collision3D(collision, tau), solid=solid), ScalarSolver3D(g, tau_g, solid=solid, wall_value=hot, phi0=0.5), buoyancy=Buoyancy3D(U * U / n, 0.5))
    t = time.perf_counter()
    stable, why, steps = _watch(cs, cs.flow, int(20 * n / U))
    return {"kind": "thermal3d", "collision": collision, "n": n, "Ra": ra, "tau_margin": tau - 0.5, "tau_g_margin": tau_g - 0.5, "stable": stable, "why": why, "steps": steps, "seconds": time.perf_counter() - t}


def _search(run: Any, start: float, up: float, fine: float, cap: float) -> list[dict[str, Any]]:
    rows = []
    lo, hi = None, None
    v = start
    while v <= cap:
        r = run(v)
        rows.append(r)
        print(json.dumps(r), flush=True)
        if r["stable"]:
            lo = v
            v *= up
        else:
            hi = v
            break
    if lo is None or hi is None:
        return rows
    while hi / lo > fine:
        mid = math.sqrt(lo * hi)
        r = run(mid)
        rows.append(r)
        print(json.dumps(r), flush=True)
        if r["stable"]:
            lo = mid
        else:
            hi = mid
    return rows


def main(kinds: list[str]) -> None:
    data = json.loads(OUT.read_text()) if OUT.exists() else {"meta": {}, "flow3d": [], "thermal3d": []}
    for kind in kinds:
        rows: list[dict[str, Any]] = []
        for collision in ("bgk", "regularized"):
            for n in NS:
                if kind == "flow3d":
                    rows += _search(lambda re, n=n, c=collision: flow_run(n, re, c), 100.0, 1.5, 1.15, 5000.0)
                else:
                    rows += _search(lambda ra, n=n, c=collision: thermal_run(n, ra, c), 1e4, 4.0, 1.25, 1e8)
        data[kind] = rows
    data["meta"] = {"solver": SOLVER_VERSION_3D, "U_lat": U, "Pr": PR, "n": list(NS), "python": platform.python_version(), "numpy": np.__version__, "criteria": "unstable: NaN/Inf or speed > 1 within 10 lid traversals (flow) / 20 buoyancy times (thermal); stable early when the steady residual stays below 1e-7"}
    OUT.write_text(json.dumps(data, indent=1) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:] or ["flow3d", "thermal3d"])
