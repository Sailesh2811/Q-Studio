"""Phase 2.1 (3D flow + heat), milestone 1: the 3D analytic order studies and the 3D throughput.

Every figure in VERIFICATION.md, "3D: solver and analytic tests", comes from the files this script writes:

- ``mlups``    → ``d3_mlups.json``: million lattice-node updates per second (all nodes, solid ones included) of the
  D3Q19 flow solver (BGK, regularized) and the coupled D3Q19 + D3Q7 thermal solver on a closed n³ box with a moving
  lid (flow) or a heated and a cooled wall (thermal), n = 16, 24, 32, 48, 64: a 5-step warm-up, then the median of
  5 blocks (each at least about 2·10⁶ node updates);
- ``analytic`` → ``d3_analytic.jsonl``: one line per case and grid (``tests/unit/physicskit3d.py``): A2-3D
  (Taylor–Green in the xy, yz and zx planes), A1-3D (square duct), A3-3D (diffusion), A4-3D (advected sine).

    uv run python bench/multiphysics/d3_analytic.py mlups
    uv run python bench/multiphysics/d3_analytic.py analytic
"""

from __future__ import annotations

import json
import platform
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1] / "tests" / "unit"))


def _env() -> dict[str, object]:
    return {"python": platform.python_version(), "numpy": np.__version__, "machine": platform.machine(), "processor": platform.processor() or None, "date": datetime.now(UTC).date().isoformat()}


def mlups() -> None:
    from qstudio_physics.allocator import tune_allocator
    from qstudio_physics.solver import Grid
    from qstudio_physics.solver3d import Buoyancy3D, Collision3D, CoupledSolver3D, FlowSolver3D, ScalarSolver3D

    tune_allocator()
    rows = []
    for n in (16, 24, 32, 48, 64):
        g = Grid(n, n, n)
        solid = np.zeros(g.shape, dtype=bool)
        solid[0] = solid[-1] = True
        solid[:, 0] = solid[:, -1] = True
        solid[:, :, 0] = solid[:, :, -1] = True
        wall = np.zeros((3, *g.shape))
        wall[0][1:-1, -1, :] = 0.05
        hot = np.full(g.shape, np.nan)
        hot[:, :, 0], hot[:, :, -1] = 1.0, 0.0
        makers = {
            "flow-bgk": lambda: FlowSolver3D(g, Collision3D("bgk", 0.6), solid=solid, wall_velocity=wall),
            "flow-regularized": lambda: FlowSolver3D(g, Collision3D("regularized", 0.6), solid=solid, wall_velocity=wall),
            "thermal-regularized": lambda: CoupledSolver3D(
                FlowSolver3D(g, Collision3D("regularized", 0.6), solid=solid), ScalarSolver3D(g, 0.7, solid=solid, wall_value=hot, phi0=0.5), buoyancy=Buoyancy3D(1e-5, 0.5)
            ),
        }
        block = max(5, int(2e6 / g.cells))
        for name, make in makers.items():
            s = make()
            s.step(5)
            rates = []
            for _ in range(5):
                t = time.perf_counter()
                s.step(block)
                rates.append(g.cells * block / (time.perf_counter() - t) / 1e6)
            row = {"solver": name, "n": n, "cells": g.cells, "block_steps": block, "mlups_median": statistics.median(rates), "mlups": rates}
            print(json.dumps(row))
            rows.append(row)
    (HERE / "d3_mlups.json").write_text(json.dumps({"env": _env(), "rows": rows}, indent=1) + "\n")


def analytic() -> None:
    from physicskit3d import advected_sine_3d, diffusion_3d, duct_poiseuille, taylor_green_3d

    out = HERE / "d3_analytic.jsonl"
    out.write_text("")

    def emit(row: dict[str, object]) -> None:
        print(json.dumps(row), flush=True)
        with out.open("a") as fh:
            fh.write(json.dumps(row) + "\n")

    for collision in ("bgk", "regularized"):
        for plane in ("xy", "yz", "zx"):
            for n in (16, 32, 64, 128) if plane == "xy" else (16, 32, 64):
                t = time.perf_counter()
                emit({"case": "A2-3D taylor-green", "collision": collision, "plane": plane, "n": n, "error": taylor_green_3d(n, collision, plane=plane), "seconds": time.perf_counter() - t})
    for collision in ("bgk", "regularized"):
        for h in (8, 16, 32, 64):
            t = time.perf_counter()
            err, steps = duct_poiseuille(h, collision)
            emit({"case": "A1-3D duct", "collision": collision, "n": h, "error": err, "steps": steps, "seconds": time.perf_counter() - t})
    for n in (16, 32, 64):
        t = time.perf_counter()
        emit({"case": "A3-3D diffusion", "n": n, "error": diffusion_3d(n), "seconds": time.perf_counter() - t})
    for n in (16, 32, 64):
        t = time.perf_counter()
        emit({"case": "A4-3D advected sine", "n": n, "error": advected_sine_3d(n), "seconds": time.perf_counter() - t})


if __name__ == "__main__":
    {"mlups": mlups, "analytic": analytic}[sys.argv[1]]()
