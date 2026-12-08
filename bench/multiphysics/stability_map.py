"""Measure the stability map that sets the solver's guards (Phase 2.0 M2; PLAN.md §3, §7).

Three sweeps, each a deterministic run of the real solvers; the raw runs are written to
``backend/qstudio_physics/qstudio_physics/stability_map.json`` and summarised in
``docs/multiphysics/VERIFICATION.md`` ("Stability map"):

* **flow**: lid-driven cavity (the [L3 Fig. 3] benchmark set-up), lid speed U_lat = 0.05 (our
  default), N × N nodes with ``Re = U_lat (N − 1)/ν_lat``; for each collision and N, the largest
  stable Re by bracketing then bisection in log Re (ratio 1.15);
* **thermal**: differentially heated cavity, Pr = 0.71, buoyancy velocity U_b,lat = 0.05 (the
  thermal default), N fluid nodes per side; the largest stable Ra the same way (ratio 1.25);
* **scalar**: D2Q5 on a periodic 32² lattice, uniform velocity along x and along the diagonal,
  over a grid of ``τ_g − ½`` and ``U_lat``.

A run is **unstable** if NaN/Inf appears or the speed (flow) exceeds 1 (lattice units), or
the scalar's deviation grows past 10× its initial amplitude, within the run length:
10 lid traversals (flow), 20 buoyancy times L/U_b (thermal), 5000 steps (scalar). A run that
reaches a steady residual below 1e−7 earlier is stable. These criteria are chosen; a run stable
for this length could still diverge later, which is why the guards keep a margin (VERIFICATION.md).

Usage: ``uv run python bench/multiphysics/stability_map.py [flow|thermal|scalar ...]``; ``flow:mrt`` (or
``thermal:mrt``) re-measures one collision and replaces only its rows (M3: MRT with s₂ = 1/τ; M4: the
thermal sweep builds its collision with ``thermal=True``, so MRT natural convection runs at s₂ = 1.63).
Single-threaded; it needs a few tens of MB.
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
from qstudio_physics.boundary import ZouHe
from qstudio_physics.collision import make_collision
from qstudio_physics.coupling import Buoyancy, CoupledSolver
from qstudio_physics.errors import Diverged
from qstudio_physics.scalar import ScalarSolver
from qstudio_physics.solver import FlowSolver, Grid
from qstudio_physics.version import SOLVER_VERSION

OUT = Path(__file__).resolve().parents[2] / "backend/qstudio_physics/qstudio_physics/stability_map.json"
COLLISIONS = ("bgk", "regularized", "mrt")
U_LID = 0.05
U_B = 0.05
PR = 0.71


def cavity_flow(n: int, re: float, collision: str) -> dict[str, Any]:
    nu = U_LID * (n - 1) / re
    tau = 3.0 * nu + 0.5
    solid = np.zeros((1, n, n), dtype=bool)
    solid[0, 0, :] = solid[0, :, 0] = solid[0, :, -1] = True
    i = np.arange(1, n - 1)
    lid = ZouHe("top", (np.zeros_like(i), np.full_like(i, n - 1), i), "velocity", ux=U_LID, uy=0.0)
    s = FlowSolver(Grid(n, n), make_collision(collision, tau), solid=solid, boundaries=[lid])
    steps = int(10 * (n - 1) / U_LID)
    return _run(s, steps, {"Re": re, "tau": tau})


def cavity_thermal(n: int, ra: float, collision: str) -> dict[str, Any]:
    big = n + 2
    solid = np.zeros((1, big, big), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = solid[0, :, 0] = solid[0, :, -1] = True
    wv = np.full((1, big, big), np.nan)
    wv[0, 1:-1, 0], wv[0, 1:-1, -1] = 1.0, 0.0
    nu = U_B * n * math.sqrt(PR / ra)
    kappa = nu / PR
    tau, tau_g = 3.0 * nu + 0.5, 3.0 * kappa + 0.5
    flow = FlowSolver(Grid(big, big), make_collision(collision, tau, thermal=True), solid=solid)
    sc = ScalarSolver(Grid(big, big), tau_g, solid=solid, wall_value=wv, periodic=(False, False), phi0=0.5)
    cs = CoupledSolver(flow, sc, buoyancy=Buoyancy(U_B * U_B / n, 0.5), scalar_name="T")
    steps = int(20 * n / U_B)
    return _run(cs, steps, {"Ra": ra, "tau": tau, "tau_g": tau_g})


def _run(s: Any, steps: int, row: dict[str, Any]) -> dict[str, Any]:
    t = time.perf_counter()
    try:
        d = s.run(steps, check_every=100, steady_tolerance=1e-7)
        stable = d.max_speed <= 1.0
        row.update(stable=stable, steps=d.steps, reason="steady" if d.converged else ("ran" if stable else "speed > 1"), max_speed=d.max_speed)
    except Diverged as exc:
        row.update(stable=False, steps=exc.step, reason="nan", max_speed=None)
    row["seconds"] = round(time.perf_counter() - t, 2)
    print(json.dumps(row), flush=True)
    return row


def bracket(run: Any, start: float, cap: float, grow: float, ratio: float) -> dict[str, Any]:
    """Largest stable value: grow from ``start`` by ``grow`` until unstable (or ``cap``), then bisect in log."""
    runs: list[dict[str, Any]] = []
    lo, hi, x = None, None, start
    while x <= cap:
        r = run(x)
        runs.append(r)
        if r["stable"]:
            lo, x = x, x * grow
        else:
            hi = x
            break
    if lo is None:
        return {"runs": runs, "max_stable": None, "min_unstable": hi, "capped": False}
    if hi is None:
        return {"runs": runs, "max_stable": lo, "min_unstable": None, "capped": True}
    while hi / lo > ratio:
        mid = math.sqrt(lo * hi)
        r = run(mid)
        runs.append(r)
        lo, hi = (mid, hi) if r["stable"] else (lo, mid)
    return {"runs": runs, "max_stable": lo, "min_unstable": hi, "capped": False}


def flow_map(cols: tuple[str, ...] = COLLISIONS) -> list[dict[str, Any]]:
    out = []
    for n in (32, 64, 96):
        for col in cols:
            print(f"# flow N={n} {col}", flush=True)
            res = bracket(lambda re, n=n, col=col: cavity_flow(n, re, col), 25.0, 6400.0, 2.0, 1.15)
            out.append({"collision": col, "N": n, "u_lattice": U_LID, **res})
    return out


def thermal_map(cols: tuple[str, ...] = COLLISIONS) -> list[dict[str, Any]]:
    out = []
    for n in (16, 32, 64):
        for col in cols:
            print(f"# thermal N={n} {col}", flush=True)
            res = bracket(lambda ra, n=n, col=col: cavity_thermal(n, ra, col), 1e3, 1e8, math.sqrt(10.0), 1.25)
            out.append({"collision": col, "N": n, "Pr": PR, "u_lattice": U_B, **res})
    return out


def scalar_map() -> list[dict[str, Any]]:
    n = 32
    x = np.arange(n, dtype=np.float64)
    xx, yy = np.meshgrid(x, x)
    checker = np.where((xx + yy) % 2 == 0, 1.0, -1.0)
    dev0 = 0.1 * np.sin(2 * np.pi * xx / n) + 0.01 * checker
    amp0 = float(np.abs(dev0).max())
    rows = []
    for direction in ("x", "diagonal"):
        for margin in (0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.3):
            for u in (0.0, 0.02, 0.05, 0.1, 0.2, 0.3, 0.4):
                ux = np.full((1, n, n), u)
                uy = np.full((1, n, n), u if direction == "diagonal" else 0.0)
                sc = ScalarSolver(Grid(n, n), 0.5 + margin, phi0=(1.0 + dev0)[None], u0=(ux, uy))
                stable, steps = True, 0
                with np.errstate(over="ignore", invalid="ignore"):
                    for _ in range(50):
                        sc.step(ux, uy, 100)
                        steps += 100
                        dev = sc.phi() - 1.0
                        if not np.isfinite(dev).all() or float(np.abs(dev).max()) > 10 * amp0:
                            stable = False
                            break
                rows.append({"direction": direction, "tau_g_margin": margin, "u_lattice": u, "cell_peclet": u / (margin / 3.0), "stable": stable, "steps": steps})
        print(f"# scalar {direction} done", flush=True)
    return rows


def main() -> None:
    which = sys.argv[1:] or ["flow", "thermal", "scalar"]
    data: dict[str, Any] = json.loads(OUT.read_text()) if OUT.exists() else {}
    data["meta"] = {
        "solver_version": SOLVER_VERSION,
        "generated_by": "bench/multiphysics/stability_map.py",
        "date": time.strftime("%Y-%m-%d"),
        "machine": f"{platform.processor() or platform.machine()} / {platform.system()} {platform.release()} / Python {platform.python_version()} / NumPy {np.__version__}",
        "criterion": "unstable: NaN/Inf, or speed > 1 (flow), or scalar deviation > 10x its initial amplitude, within 10 lid traversals (flow), 20 L/U_b (thermal) or 5000 steps (scalar); steady below 1e-7 counts as stable",
    }
    for name in which:
        if ":" in name:  # e.g. flow:mrt re-measures one collision and replaces its rows
            sweep, col = name.split(":")
            rows = {"flow": flow_map, "thermal": thermal_map}[sweep]((col,))
            data[sweep] = sorted([r for r in data[sweep] if r["collision"] != col] + rows, key=lambda r: (r["N"], COLLISIONS.index(r["collision"])))
        else:
            data[name] = {"flow": flow_map, "thermal": thermal_map, "scalar": scalar_map}[name]()
        OUT.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
