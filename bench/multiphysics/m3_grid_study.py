"""The M3 grid-convergence studies of P1–P3 (docs/multiphysics/VERIFICATION.md, "M3 benchmarks").

Each run is one resolution of a benchmark case (``qstudio_physics.cases``), run to steady state; its
metrics are appended as one JSON line to ``bench/multiphysics/m3_grid_study.jsonl`` (the raw data
behind every table of the M3 section). ``--report`` prints those tables from the raw file.

Grids use diffusive scaling (PROBLEMS.md, tolerance policy item 1): ``U_lat`` halves as ``n`` doubles,
so τ is the same on every grid of a study.

Usage::

    uv run python bench/multiphysics/m3_grid_study.py run p1 [p2 p3 ...]   # append runs (skips existing)
    uv run python bench/multiphysics/m3_grid_study.py report               # print the tables
    uv run python bench/multiphysics/m3_grid_study.py freeze               # the coarse-grid CI table

Single-threaded, one run at a time; the largest grid (P2 at n = 128) needs well under 100 MB.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Any

from qstudio_physics import load_limits
from qstudio_physics.cases import parse_case, run_level
from qstudio_physics.gci import three_grid
from qstudio_physics.references import de_vahl_davis1983, marchi2009

OUT = Path(__file__).with_name("m3_grid_study.jsonl")


def _levels(case: dict[str, Any], grids: list[int], u_coarse: float) -> list[dict[str, Any]]:
    """Records for ``grids`` (coarse → fine) under diffusive scaling from ``u_coarse`` on the coarsest."""
    return [{**case, "n": n, "u_lattice": u_coarse * grids[0] / n} for n in grids]


STUDIES: dict[str, list[dict[str, Any]]] = {
    "p1": _levels({"case": "lid_driven_cavity", "Re": 100}, [32, 64, 128], 0.1),
    "p1-template": _levels({"case": "lid_driven_cavity", "Re": 100}, [16, 32, 64], 0.1),
    "p1-acoustic": [{"case": "lid_driven_cavity", "Re": 100, "n": n} for n in (32, 64, 128)],
    "p2": [r for ra in (1e3, 1e4, 1e5, 1e6) for r in _levels({"case": "heated_cavity", "Ra": ra}, [32, 64, 128], 0.1)],
    # Same grid, half the lattice velocity (so a different τ): the sensitivity that made us use diffusive scaling.
    "p2-u-sensitivity": [{"case": "heated_cavity", "Ra": 1e5, "n": 32, "u_lattice": 0.05}],
    "p2-template": _levels({"case": "heated_cavity", "Ra": 1e4}, [16, 32, 64], 0.1),
    # The channel's coarsest grid runs at a mean U_lat of 0.05: at 0.1 the n = 8 grid diverged (the baffle gaps double the speed).
    "p3": _levels({"case": "channel_reaction", "Re": 10, "Sc": 10, "Da": 1}, [16, 32, 64], 0.05),
    "p3-template": _levels({"case": "channel_reaction", "Re": 10, "Sc": 10, "Da": 1}, [8, 16, 32], 0.05),
}


def _key(rec: dict[str, Any]) -> str:
    return json.dumps(rec, sort_keys=True)


def load() -> list[dict[str, Any]]:
    if not OUT.exists():
        return []
    return [json.loads(line) for line in OUT.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(names: list[str]) -> None:
    done = {_key(r["rec"]) for r in load()}
    for name in names:
        for rec in STUDIES[name]:
            if _key(rec) in done:
                continue
            t = time.perf_counter()
            r = run_level(parse_case(rec), limits=load_limits())
            d = r.diagnostics
            line = {"rec": rec, "t": round(time.perf_counter() - t, 1), "metrics": r.metrics, "steps": d["steps"], "conv": d["converged"], "resid": d["steady_residual"], "mass": d.get("mass_residual"), "max_mach": d.get("max_mach")}
            with OUT.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line) + "\n")
            done.add(_key(rec))
            print(name, rec, line["t"], "s", d["steps"], "steps", "converged" if d["converged"] else "NOT converged", flush=True)


def _flat(m: dict[str, Any]) -> dict[str, float]:
    out = {k: v[0] for k, v in m["scalars"].items()}
    for prof in ("u_centreline", "v_centreline"):
        if prof in m:
            for pt, v in zip(m[prof]["points"], m[prof]["values"], strict=True):
                out[f"{prof}@{pt:g}"] = v
    return out


def table(name: str, ref: dict[str, Any], *, rel: bool) -> None:
    rows = {_key(r["rec"]): r for r in load()}
    recs = [rows.get(_key(rec)) for rec in STUDIES[name]]
    if any(r is None for r in recs):
        print(f"\n{name}: incomplete ({sum(r is not None for r in recs)}/{len(recs)} runs)")
        return
    for start in range(0, len(recs), 3):
        trio = recs[start : start + 3]
        ns = [r["rec"]["n"] for r in trio]  # type: ignore[index]
        flat = [_flat(r["metrics"]) for r in trio]  # type: ignore[index]
        param = {k: v for k, v in trio[0]["rec"].items() if k in ("Re", "Ra")}  # type: ignore[index]
        refs = ref(**param) if callable(ref) else ref
        print(f"\n{name} {param} n = {ns}, U_lat = {[r['rec']['u_lattice'] for r in trio]}, steps {[r['steps'] for r in trio]}, seconds {[r['t'] for r in trio]}")  # type: ignore[index]
        head = "| quantity | " + " | ".join(f"n = {n}" for n in ns) + " | reference ± e_ref | error (finest) | p (errors) | p (GCI) | U (GCI) | within U + e_ref |"
        print(head)
        print("|" + "---|" * (head.count("|") - 1))
        for q, r in refs.items():
            if q not in flat[0]:
                continue
            vals = [f[q] for f in flat]
            errs = [v - r.value for v in vals]
            pe = [math.log(abs(errs[i] / errs[i + 1]), 2) if errs[i + 1] != 0 and errs[i] != 0 else float("nan") for i in range(2)]
            e = three_grid(vals[2], vals[1], vals[0], grids=(ns[2], ns[1], ns[0]))
            ok = e.u is not None and abs(errs[2]) <= e.u + r.e_ref
            err = f"{errs[2] / r.value:+.2%}" if rel else f"{errs[2]:+.2e}"
            p = "–" if e.p is None else f"{e.p:.2f}"
            u = "–" if e.u is None else f"{e.u:.2e}"
            print(f"| {q} | " + " | ".join(f"{v:.5g}" for v in vals) + f" | {r.value:.6g} ± {r.e_ref:.2g} | {err} | {pe[0]:.2f}, {pe[1]:.2f} | {p} | {u} | {'yes' if ok else 'no'} |")


def grid_table(name: str) -> None:
    """A study without a reference (P3): values, observed order, Richardson value and U."""
    rows = {_key(r["rec"]): r for r in load()}
    recs = [rows.get(_key(rec)) for rec in STUDIES[name]]
    if any(r is None for r in recs):
        print(f"\n{name}: incomplete ({sum(r is not None for r in recs)}/{len(recs)} runs)")
        return
    ns = [r["rec"]["n"] for r in recs]  # type: ignore[index]
    flat = [_flat(r["metrics"]) for r in recs]  # type: ignore[index]
    print(f"\n{name} n = {ns}, U_lat = {[r['rec']['u_lattice'] for r in recs]}, steps {[r['steps'] for r in recs]}, seconds {[r['t'] for r in recs]}, converged {[r['conv'] for r in recs]}")  # type: ignore[index]
    head = "| quantity | " + " | ".join(f"n = {n}" for n in ns) + " | p | Richardson | U (GCI) |"
    print(head)
    print("|" + "---|" * (head.count("|") - 1))
    for q in flat[0]:
        vals = [f[q] for f in flat]
        e = three_grid(vals[2], vals[1], vals[0], grids=(ns[2], ns[1], ns[0]))
        fmt = lambda x: "–" if x is None else f"{x:.4g}"  # noqa: E731
        print(f"| {q} | " + " | ".join(f"{v:.6g}" for v in vals) + f" | {fmt(e.p)} | {fmt(e.extrapolated)} | {fmt(e.u)} |")


def freeze() -> None:
    """Print the coarse-grid regression table of ``qstudio_physics/verification.py`` from the template studies.

    For the coarsest grid of each study: its value, and the tolerance the study gives it,
    ``U₃ = F_s |f₃ − f₂| rᵖ/(rᵖ − 1)`` (the GCI of [V2] applied to the coarse value: its error is rᵖ times
    that of the middle grid, derived from e = C hᵖ), plus e_ref of the reference where there is one.
    Quantities whose observed order is undefined are left out.
    """
    from qstudio_physics.gci import FS_THREE_GRID

    rows = {_key(r["rec"]): r for r in load()}
    refs = {"p1-template": lambda Re: marchi2009(float(Re)), "p2-template": lambda Ra: de_vahl_davis1983(float(Ra)), "p3-template": None}
    print("COARSE_CHECKS = {")
    for name, ref in refs.items():
        trio = [rows[_key(rec)] for rec in STUDIES[name]]
        flat = [_flat(r["metrics"]) for r in trio]
        param = {k: v for k, v in trio[0]["rec"].items() if k in ("Re", "Ra")}
        table_ = ref(**param) if ref else {}
        print(f"    {name!r}: {{\"case\": {trio[0]['rec']!r}, \"values\": {{")
        for q in flat[0]:
            f3, f2, f1 = flat[0][q], flat[1][q], flat[2][q]
            e = three_grid(f1, f2, f3, grids=(trio[2]["rec"]["n"], trio[1]["rec"]["n"], trio[0]["rec"]["n"]))
            if e.p is None:
                continue
            rp = 2.0**e.p
            u3 = FS_THREE_GRID * abs(f3 - f2) * rp / (rp - 1.0)
            r = table_.get(q)
            target, tol = (r.value, u3 + r.e_ref) if r else (e.extrapolated, u3)
            print(f"        {q!r}: ({f3!r}, {target!r}, {tol!r}),")
        print("    }},")
    print("}")


def report() -> None:
    table("p1", lambda Re: marchi2009(float(Re)), rel=False)
    table("p1-template", lambda Re: marchi2009(float(Re)), rel=False)
    table("p2", lambda Ra: de_vahl_davis1983(float(Ra)), rel=True)
    table("p2-template", lambda Ra: de_vahl_davis1983(float(Ra)), rel=True)
    grid_table("p3")
    grid_table("p3-template")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "run":
        run(sys.argv[2:])
    elif len(sys.argv) == 2 and sys.argv[1] == "report":
        report()
    elif len(sys.argv) == 2 and sys.argv[1] == "freeze":
        freeze()
    else:
        sys.exit(__doc__)
