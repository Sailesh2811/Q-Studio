"""MRT for thermal flow (Phase 2.0 M4): the heated cavity with MRT at the thermal energy rate s₂ = 1.63 ([L2] §6).

Runs P2 (``cases.heated_cavity``) with ``collision: mrt`` at the same grids and lattice velocities as M3's
regularized study (``m3_grid_study.jsonl``), so the two can be compared run for run, and writes the raw
runs to ``m4_mrt_thermal.jsonl`` (summarised in VERIFICATION.md, "MRT for thermal flow").

Usage: ``uv run python bench/multiphysics/m4_mrt_thermal.py``. Single-threaded; a few tens of MB.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from qstudio_physics import load_limits
from qstudio_physics.cases import parse_case, run_level

OUT = Path(__file__).with_name("m4_mrt_thermal.jsonl")
RUNS = [(1e3, 32, 0.1), (1e4, 32, 0.1), (1e5, 32, 0.1), (1e6, 32, 0.1), (1e4, 64, 0.05)]


def main() -> None:
    lines = []
    for ra, n, u in RUNS:
        rec = {"case": "heated_cavity", "Ra": ra, "n": n, "u_lattice": u, "collision": "mrt"}
        t = time.perf_counter()
        r = run_level(parse_case(rec), limits=load_limits())
        row = {"rec": rec, "t": round(time.perf_counter() - t, 1), "scalars": {k: v[0] for k, v in r.metrics["scalars"].items()}, "steps": r.diagnostics["steps"], "conv": r.diagnostics["converged"], "max_mach": r.diagnostics["max_mach"]}
        print(json.dumps(row), flush=True)
        lines.append(json.dumps(row))
    OUT.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
