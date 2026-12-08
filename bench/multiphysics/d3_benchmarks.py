"""Phase 2.1 (3D flow + heat), milestone 2: the 3D benchmark grid studies (VERIFICATION.md, "3D benchmarks").

Runs ``qstudio_physics.cases`` on the 3D cubes at n = 16, 24, 36 (ratio 1.5) under diffusive scaling (the lattice
velocity is 0.1 on n = 16 and falls as 1/n, so τ is the same on every grid), one line per grid in
``d3_benchmarks.jsonl``; ``report`` prints the tables (three-grid GCI, ``qstudio_physics.gci``) from those lines.

    uv run python bench/multiphysics/d3_benchmarks.py run lid            # lid-driven cube, Re = 100
    uv run python bench/multiphysics/d3_benchmarks.py run heated1e3 heated1e4
    uv run python bench/multiphysics/d3_benchmarks.py report
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "d3_benchmarks.jsonl"
GRIDS = (16, 24, 36)
STUDIES = {
    "lid": {"case": "lid_driven_cavity_3d", "Re": 100},
    "heated1e3": {"case": "heated_cavity_3d", "Ra": 1e3, "Pr": 0.71},
    "heated1e4": {"case": "heated_cavity_3d", "Ra": 1e4, "Pr": 0.71},
}


def run(names: list[str]) -> None:
    from qstudio_physics.allocator import tune_allocator
    from qstudio_physics.cases import parse_case_within, run_level
    from qstudio_physics.limits import load_limits

    tune_allocator()
    lim = load_limits()
    done = {(r["study"], r["n"]) for r in (json.loads(x) for x in OUT.read_text().splitlines() if x.strip())} if OUT.exists() else set()
    for name in names:
        for n in GRIDS:
            if (name, n) in done:
                continue
            rec = {**STUDIES[name], "n": n, "u_lattice": 0.1 * 16 / n}
            t = time.perf_counter()
            r = run_level(parse_case_within(rec, lim), limits=lim)
            row = {
                "study": name,
                "n": n,
                "u_lattice": rec["u_lattice"],
                "steps": r.diagnostics["steps"],
                "converged": r.diagnostics["converged"],
                "mass_residual": r.diagnostics["mass_residual"],
                "seconds": time.perf_counter() - t,
                "scalars": {k: v[0] for k, v in r.metrics["scalars"].items()},
                "profiles": {p: r.metrics[p]["values"] for p in ("u_centreline", "v_centreline") if p in r.metrics},
            }
            print(json.dumps(row), flush=True)
            with OUT.open("a") as fh:
                fh.write(json.dumps(row) + "\n")


def report() -> None:
    from qstudio_physics.gci import three_grid

    rows = [json.loads(line) for line in OUT.read_text().splitlines() if line.strip()]
    for name in STUDIES:
        got = {r["n"]: r for r in rows if r["study"] == name}
        if not all(n in got for n in GRIDS):
            continue
        print(f"\n## {name}: steps {', '.join(str(got[n]['steps']) for n in GRIDS)}; seconds {', '.join(f'{got[n]['seconds']:.0f}' for n in GRIDS)}")
        fine, mid, coarse = (got[n] for n in reversed(GRIDS))
        for q in fine["scalars"]:
            e = three_grid(fine["scalars"][q], mid["scalars"][q], coarse["scalars"][q], grids=tuple(reversed(GRIDS)), r=1.5)
            print(q, [got[n]["scalars"][q] for n in GRIDS], json.dumps(e.to_json()))


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2:])
    else:
        report()
