"""Phase 2.0 M9: solver throughput, time to steady state, one sweep point and peak memory (PLAN.md §19).

Every figure in the multiphysics section of ``docs/BENCHMARKS.md`` comes from the JSON files this script writes:

- ``mlups``  → ``m9_mlups.json``: million lattice-node updates per second (every node of the grid, solid ones
  included) of ``lbm_flow``, ``lbm_thermal_flow`` and ``lbm_species`` at 64² and 128², the solver's ``step`` only:
  a 20-step warm-up, then the median of 5 blocks of 200 steps (the method of the M1 note in VERIFICATION.md);
- ``steady`` → ``m9_steady.json``: wall time to steady state of the 128-cell lid-driven cavity at the template's
  Re = 100 (``mp-lid-driven-cavity``), one grid, the default lattice velocity, through ``cases.run_level``;
- ``sweep``  → ``m9_sweep_point.json``: one point of the ``mp-heater-placement`` sweep (n = 16, Ra = 10⁴, three
  heaters), wall time and its Battery cost at ``rates.simulator_second`` (``config/batteries.yaml``);
- ``memory`` → ``m9_memory.json``: peak resident memory of one run of each solver (a fresh process each, frames
  recorded into an in-memory store as a runner would) at 128², 256² and 512² (the server cap, 262,144 cells),
  for a fixed number of steps; the figure the physics manifests' ``resources.memory_mb`` is set from.

The square scenarios are built here (``square``) so that "64²" means a 64 × 64 grid. Run on an idle machine,
one measurement at a time::

    uv run python bench/multiphysics/solver.py mlups
    uv run python bench/multiphysics/solver.py steady
    uv run python bench/multiphysics/solver.py sweep
    uv run python bench/multiphysics/solver.py memory
"""

from __future__ import annotations

import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import yaml  # type: ignore[import-untyped]

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
MODULES = ("flow", "thermal_flow", "species")
NODE = {"flow": "lbm_flow", "thermal_flow": "lbm_thermal_flow", "species": "lbm_species"}


def machine() -> dict[str, Any]:
    cpu = ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        cpu = platform.processor()
    mem_gib = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                mem_gib = round(int(line.split()[1]) / 1024**2, 1)
    except OSError:
        pass
    from qstudio_physics.version import SOLVER_VERSION

    return {
        "cpu": cpu,
        "logical_cpus": __import__("os").cpu_count(),
        "mem_gib": mem_gib,
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "numpy": np.__version__,
        "solver_version": SOLVER_VERSION,
        "threads": "one process, NumPy's default BLAS threads (the stencil is element-wise, so single-threaded)",
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def square(module: str, n: int) -> dict[str, Any]:
    """An ``n`` × ``n`` scenario of ``module``: closed lid-driven box (flow), side-heated box (thermal), and a
    walled channel with a split-concentration inlet and a pressure outlet (species)."""
    m = n - 1
    if module == "flow":
        return {
            "module": "flow",
            "grid": {"nx": n, "ny": n, "length": {"value": 1.0, "unit": "m"}},
            "blocks": [
                {"type": "solid", "rect": [0, 0, 0, m]},
                {"type": "solid", "rect": [m, 0, m, m]},
                {"type": "solid", "rect": [1, 0, m - 1, 0]},
                {"type": "moving_wall", "rect": [1, m, m - 1, m], "velocity": {"value": 1.0, "unit": "m/s"}, "direction": "+x"},
            ],
            "parameters": {"Re": 100, "reference_length": {"value": 1.0, "unit": "m"}, "reference_velocity": {"value": 1.0, "unit": "m/s"}, "max_steps": 10},
        }
    if module == "thermal_flow":
        return {
            "module": "thermal_flow",
            "grid": {"nx": n, "ny": n, "length": {"value": 1.0, "unit": "m"}},
            "blocks": [
                {"type": "heater", "rect": [0, 1, 0, m - 1], "theta": 1.0},
                {"type": "cooler", "rect": [m, 1, m, m - 1], "theta": 0.0},
                {"type": "solid", "rect": [0, 0, m, 0]},
                {"type": "solid", "rect": [0, m, m, m]},
            ],
            "parameters": {"Ra": 1e4, "Pr": 0.71, "reference_length": {"value": 1.0, "unit": "m"}, "max_steps": 10},
        }
    half = n // 2
    return {
        "module": "species",
        "grid": {"nx": n, "ny": n, "length": {"value": 1.0, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, m, 0]},
            {"type": "solid", "rect": [0, m, m, m]},
            {"type": "inlet", "rect": [0, 1, 0, half], "velocity": {"value": 1.5, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, m - 1], "concentration": {"value": 1.0, "unit": "mol/m**3"}},
            {"type": "inlet", "rect": [0, half + 1, 0, m - 1], "velocity": {"value": 1.5, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, m - 1], "concentration": {"value": 0.0, "unit": "mol/m**3"}},
            {"type": "outlet", "rect": [m, 1, m, m - 1]},
        ],
        "parameters": {
            "Re": 10,
            "Sc": 1,
            "Da": 1,
            "reference_length": {"value": 1.0, "unit": "m"},
            "reference_velocity": {"value": 1.0, "unit": "m/s"},
            "damkohler_length": {"value": 1.0, "unit": "m"},
            "max_steps": 10,
        },
    }


def _stepper(module: str, record: dict[str, Any]) -> Any:
    from qstudio_physics import load_limits, parse_flow, parse_species, parse_thermal

    limits = load_limits()
    if module == "flow":
        return parse_flow(record, limits=limits).solver()
    parse = parse_thermal if module == "thermal_flow" else parse_species
    return parse(record, limits=limits).coupled()


def _write(name: str, payload: dict[str, Any]) -> None:
    path = HERE / name
    path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print("wrote", path.relative_to(ROOT))


def _mlups_rows(grids: list[int], blocks: int, steps: int, warmup: int) -> list[dict[str, Any]]:
    from qstudio_physics.collision import make_collision
    from qstudio_physics.solver import FlowSolver, Grid

    cases: list[tuple[str, str, int, Any]] = [(NODE[m], m, n, None) for m in MODULES for n in grids]
    # Control: the M1 measurement's case (periodic 128² box, regularized, τ = 0.8), to compare with VERIFICATION.md.
    cases.append(("FlowSolver (periodic box, control)", "flow", 128, "periodic"))
    rows = []
    for label, module, n, kind in cases:
        s = FlowSolver(Grid(n, n, 1), make_collision("regularized", 0.8)) if kind == "periodic" else _stepper(module, square(module, n))
        s.step(warmup)
        times = []
        for _ in range(blocks):
            t = time.perf_counter()
            s.step(steps)
            times.append(time.perf_counter() - t)
        med = statistics.median(times)
        rows.append({"node": label, "module": module, "grid": [n, n], "cells": n * n, "collision": "regularized", "block_seconds": [round(x, 4) for x in times], "ms_per_step": round(1000 * med / steps, 3), "mlups": round(n * n * steps / med / 1e6, 2)})
    return rows


def cmd_mlups_child(mode: str) -> None:
    """One process: ``default`` (glibc's heap settings) or ``worker`` (``tune_allocator``, as the sim worker)."""
    applied = None
    if mode == "worker":
        from qstudio_physics.allocator import tune_allocator

        applied = tune_allocator()
    rows = _mlups_rows([64, 128], blocks=5, steps=200, warmup=20)
    print(json.dumps({"mode": mode, "allocator_tuned": applied, "rows": rows}))


def cmd_mlups() -> None:
    out = []
    for mode in ("default", "worker"):
        p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "mlups-child", mode], capture_output=True, text=True, check=True)
        res = json.loads(p.stdout.strip().splitlines()[-1])
        for r in res["rows"]:
            r["heap"] = mode
            print(mode, r["node"], f"{r['grid'][0]}²", r["mlups"], "MLUPS", flush=True)
        out.append(res)
    _write(
        "m9_mlups.json",
        {
            "kind": "qstudio.bench.mlups/v1",
            "method": "step() only, on the process's main thread; a 20-step warm-up, then the median of 5 blocks of 200 steps; MLUPS counts every node. One fresh process per heap mode: 'default' = glibc defaults, 'worker' = qstudio_physics.allocator.tune_allocator() as the sim worker applies it",
            "machine": machine(),
            "results": out,
        },
    )


def cmd_steady(n: int = 128, re: float = 100.0) -> None:
    from qstudio_physics import load_limits
    from qstudio_physics.allocator import tune_allocator
    from qstudio_physics.cases import parse_case, run_level

    heap = "worker" if tune_allocator() else "default"
    case = parse_case({"case": "lid_driven_cavity", "Re": re, "n": n})
    t = time.perf_counter()
    r = run_level(case, limits=load_limits())
    wall = time.perf_counter() - t
    d = r.diagnostics
    cells = (n + 2) * (n + 1)
    row = {
        "case": "lid_driven_cavity",
        "template": "mp-lid-driven-cavity",
        "Re": re,
        "n": n,
        "grid": [n + 2, n + 1],
        "u_lattice": d["mapping"]["inputs"].get("U_lat"),
        "tau": next((r["value"] for r in d["mapping"]["rows"] if r["symbol"] == "tau"), None),
        "steady_tolerance": case.steady_tolerance,
        "steps": d["steps"],
        "converged": d["converged"],
        "wall_seconds": round(wall, 2),
        "mlups_overall": round(cells * d["steps"] / wall / 1e6, 2),
        "heap": heap,
    }
    print(json.dumps(row), flush=True)
    _write("m9_steady.json", {"kind": "qstudio.bench.steady/v1", "method": "cases.run_level: parse, run to steady state (residual check every 100 steps), metrics; one run", "machine": machine(), "results": [row]})


def _battery_rate() -> float:
    cfg = yaml.safe_load((ROOT / "config/batteries.yaml").read_text(encoding="utf-8"))
    return float(cfg["rates"]["simulator_second"])


def cmd_sweep(sites: list[int], repeats: int = 3) -> None:
    from qstudio_physics import load_limits
    from qstudio_physics.allocator import tune_allocator
    from qstudio_physics.cases import parse_case, run_level

    heap = "worker" if tune_allocator() else "default"
    tpl = json.loads((ROOT / "templates/workflows/mp-heater-placement.qstudio.json").read_text(encoding="utf-8"))
    case_rec = next(n["params"]["case"] for n in tpl["graph"]["nodes"] if n.get("type") == "field_metrics")
    rate = _battery_rate()
    walls, steps = [], []
    for _ in range(repeats):
        case = parse_case({**case_rec, "active_sites": sites})
        t = time.perf_counter()
        r = run_level(case, limits=load_limits())
        walls.append(time.perf_counter() - t)
        steps.append(r.diagnostics["steps"])
    med = statistics.median(walls)
    row = {
        "template": "mp-heater-placement",
        "case": {**case_rec, "active_sites": sites},
        "steps": steps,
        "wall_seconds": [round(w, 2) for w in walls],
        "median_wall_seconds": round(med, 2),
        "battery_rate_per_second": rate,
        "batteries": round(med * rate, 4),
        "heap": heap,
    }
    print(json.dumps(row), flush=True)
    _write("m9_sweep_point.json", {"kind": "qstudio.bench.sweep-point/v1", "method": f"cases.run_level on one placement, {repeats} runs, median; Batteries = wall seconds × rates.simulator_second", "machine": machine(), "results": [row]})


_CHILD = r"""
import json, resource, sys
from qstudio_physics import load_limits, run_flow, run_thermal_flow, run_species
from qstudio_physics.frames import MemoryFieldStore
from qstudio_physics.allocator import tune_allocator
tune_allocator()
sys.path.insert(0, sys.argv[3])
from solver import square
module, n = sys.argv[1], int(sys.argv[2])
base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rec = square(module, n)
rec["parameters"]["max_steps"] = int(sys.argv[4])
rec["parameters"]["steady_tolerance"] = 1e-12
frames = int(sys.argv[5])
rec["parameters"]["frames"] = frames
rec["parameters"]["frame_every"] = max(1, int(sys.argv[4]) // frames)
store = MemoryFieldStore()
run = {"flow": run_flow, "thermal_flow": run_thermal_flow, "species": run_species}[module]
out = run(rec, limits=load_limits(), store=store)
stored = sum(len(b) for b in store._data.values()) if hasattr(store, "_data") else None
print(json.dumps({"base_kib": base, "peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "steps": out["metrics"]["steps"]["value"], "stored_bytes": stored}))
"""


def cmd_memory(grids: list[int], steps: int = 400, frames: int = 100, worst_steps: int = 2000, worst_frames: int = 1000) -> None:
    """Every module and grid with the default frame count, then each module at the largest grid with the most
    frames a scenario may ask for (``multiphysics.frames.max``): the worst case the manifests must cover."""
    rows = []
    plan = [(m, n, steps, frames) for m in MODULES for n in grids] + [(m, max(grids), worst_steps, worst_frames) for m in MODULES]
    for module, n, nsteps, nframes in plan:
        if True:
            p = subprocess.run([sys.executable, "-c", _CHILD, module, str(n), str(HERE), str(nsteps), str(nframes)], capture_output=True, text=True)
            if p.returncode:
                raise SystemExit(p.stderr)
            r = json.loads(p.stdout.strip().splitlines()[-1])
            rows.append(
                {
                    "node": NODE[module],
                    "grid": [n, n],
                    "cells": n * n,
                    "steps": r["steps"],
                    "frames_asked": nframes,
                    "import_baseline_mib": round(r["base_kib"] / 1024, 1),
                    "peak_rss_mib": round(r["peak_kib"] / 1024, 1),
                    "run_mib": round((r["peak_kib"] - r["base_kib"]) / 1024, 1),
                    "stored_frame_bytes": r["stored_bytes"],
                }
            )
            print(rows[-1], flush=True)
    _write("m9_memory.json", {"kind": "qstudio.bench.memory/v1", "method": "one fresh process per row: ru_maxrss after importing the solver (baseline) and after one run with frames recorded into an in-memory field store (frames_asked frames, one every steps/frames_asked; 100 is the default count, 1000 the most a scenario may ask for), with the sim worker's heap settings (tune_allocator)", "machine": machine(), "results": rows})


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    what = argv[0]
    if what == "mlups":
        cmd_mlups()
    elif what == "mlups-child":
        cmd_mlups_child(argv[1])
    elif what == "steady":
        cmd_steady()
    elif what == "sweep":
        cmd_sweep([0, 5, 10])
    elif what == "memory":
        cmd_memory([128, 256, 512])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
