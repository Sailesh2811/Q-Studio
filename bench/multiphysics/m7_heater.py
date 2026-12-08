"""The M7 heater-placement flagship, measured (docs/multiphysics/VERIFICATION.md, "M7").

``run`` runs the template ``mp-heater-placement`` end to end through the runner (the same graph the gallery opens):
the model sweep (empty set, 12 singles, 66 pairs), ``qubo_builder``, ``qubo_classical``, ``qaoa_qubo`` on MENOS,
the exhaustive sweep of all 220 three-heater placements and ``placement_rank``. Sweep points go through a
file-backed point cache (``CACHE``, not committed), so later runs reuse every simulation. Each run appends one line
to ``m7_heater_runs.jsonl`` (the report, each stage's wall time and Battery cost at the configured simulator rate),
and ``points`` writes every simulated placement to ``m7_heater_points.jsonl``.

``stability`` re-simulates a subset of the triples on the finer grid (n = 32) to check that the ranking holds
(``m7_heater_n32.jsonl``). ``report`` prints the tables of VERIFICATION.md from those files.

Usage::

    uv run python bench/multiphysics/m7_heater.py run [--qaoa '{"p": 2, "mixer": "x"}'] [--seed 11] [--label x-p2]
    uv run python bench/multiphysics/m7_heater.py points
    uv run python bench/multiphysics/m7_heater.py stability
    uv run python bench/multiphysics/m7_heater.py report

Single process, one simulation at a time (each well under 100 MB).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
TEMPLATE = ROOT / "templates/workflows/mp-heater-placement.qstudio.json"
CACHE = Path(os.environ.get("QSTUDIO_M7_CACHE", HERE / "m7_cache.jsonl"))
RUNS = HERE / "m7_heater_runs.jsonl"
POINTS = HERE / "m7_heater_points.jsonl"
N32 = HERE / "m7_heater_n32.jsonl"
#: Batteries per simulator-second (config/batteries.yaml ``rates.simulator_second``), read at run time.


def battery_rate() -> float:
    import yaml

    return float(yaml.safe_load((ROOT / "config/batteries.yaml").read_text())["rates"]["simulator_second"])


class FileCache:
    """The point cache, as JSON lines (key, value): every computed point is appended once."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    row = json.loads(line)
                    self.data[row["key"]] = row["value"]

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        return {k: self.data[k] for k in keys if k in self.data}

    def put_many(self, items: dict[str, Any]) -> None:
        with self.path.open("a") as f:
            for k, v in items.items():
                if k not in self.data:
                    self.data[k] = v
                    f.write(json.dumps({"key": k, "value": v}, separators=(",", ":")) + "\n")


def graph(qaoa: dict[str, Any] | None) -> dict[str, Any]:
    g = json.loads(TEMPLATE.read_text())["graph"]
    for node in g["nodes"]:
        if node["type"] == "qaoa_qubo" and qaoa:
            node["params"].update(qaoa)
    return g


def cmd_run(args: argparse.Namespace) -> None:
    from qstudio_exec import RunConfig
    from qstudio_exec.runner import environment_versions, run_graph

    qaoa = json.loads(args.qaoa) if args.qaoa else {}
    cache = FileCache(CACHE)
    events: list[dict[str, Any]] = []

    def emit(e: dict[str, Any]) -> None:
        events.append(e)
        if e["type"] in ("sweep_point", "stage_end", "error") and (e["type"] != "sweep_point" or e.get("done", 0) % 10 == 0):
            print(e["message"], flush=True)

    t = time.perf_counter()
    result = run_graph(graph(qaoa), RunConfig(point_cache=cache, conditions={"menos": {"seed": args.seed}}), emit=emit)
    wall = time.perf_counter() - t
    rate = battery_rate()
    nodes = {n["id"]: n["type"] for n in graph(None)["nodes"]}
    stages = []
    for s in result["stages"]:
        node = s.get("node") or next((k.split(".")[0] for k in s.get("outputs", {})), None)
        stages.append({"stage": s["id"], "node": node, "type": nodes.get(node or ""), "elapsed_ms": s.get("elapsed_ms"), "batteries": round((s.get("elapsed_ms") or 0) / 1000 * rate, 6), "param_sweep": s.get("param_sweep"), "circuit_calls": s.get("circuit_calls")})
    outputs = {k: v for s in result["stages"] for k, v in (s.get("outputs") or {}).items()}
    report = outputs["rank.report"]
    qaoa_out = outputs.get("qaoa.result")
    qubo = outputs.get("qubo.qubo")
    row = {
        "label": args.label,
        "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "qaoa_params": qaoa,
        "seed": args.seed,
        "wall_s": round(wall, 2),
        "battery_rate": rate,
        "stages": stages,
        "report": report,
        "qaoa": {k: v for k, v in (qaoa_out or {}).items() if k != "counts"},
        "qubo_checks": (qubo or {}).get("checks"),
        "penalty_A": (qubo or {}).get("penalty_A"),
        "machine": {"platform": platform.platform(), "processor": platform.processor(), "python": platform.python_version()},
        "versions": environment_versions(),
    }
    with RUNS.open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps({k: row[k] for k in ("label", "wall_s")}), json.dumps(report["candidates"], indent=1))


def cmd_points(_: argparse.Namespace) -> None:
    cache = FileCache(CACHE)
    rows = []
    for key, v in cache.data.items():
        m = v["outputs"]["metrics"]
        if m.get("kind") != "qstudio.case-metrics/v1" or m["case"]["case"] != "heater_placement":
            continue
        g = m["grids"][0]
        rows.append({
            "key": key,
            "n": m["case"]["n"],
            "sites": m["case"]["active_sites"],
            **{k: m["metrics"][k]["value"] for k in ("J", "hotspot", "theta_mean")},
            "steps": g.get("steps"),
            "converged": g.get("converged"),
            "simulated": g.get("simulated", True),
            "elapsed_ms": v.get("elapsed_ms"),
            "warnings": sorted({x["name"] for x in g.get("guards", []) if x.get("level") != "ok"}),
        })
    rows.sort(key=lambda r: (r["n"], len(r["sites"]), r["sites"]))
    POINTS.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{len(rows)} points → {POINTS.name}")


def cmd_stability(args: argparse.Namespace) -> None:
    """Re-simulate a subset of the triples at n = 32: the n = 16 top 10, every candidate pick, and 10 evenly spaced ranks."""
    from qstudio_physics import load_limits
    from qstudio_physics.cases import parse_case, run_level

    pts = [json.loads(line) for line in POINTS.read_text().splitlines()]
    triples = sorted((p for p in pts if p["n"] == 16 and len(p["sites"]) == 3), key=lambda p: (p["J"], p["sites"]))
    chosen = [tuple(p["sites"]) for p in triples[:10]]
    for run in (json.loads(line) for line in RUNS.read_text().splitlines()):
        for c in run["report"]["candidates"].values():
            if c.get("feasible"):
                chosen.append(tuple(c["sites"]))
    step = len(triples) // 10
    chosen += [tuple(triples[i]["sites"]) for i in range(10, len(triples), step)]
    done = {tuple(json.loads(line)["sites"]) for line in N32.read_text().splitlines()} if N32.exists() else set()
    base = json.loads(TEMPLATE.read_text())["graph"]["nodes"][0]["params"]["case"]
    for sites in dict.fromkeys(chosen):
        if sites in done:
            continue
        t = time.perf_counter()
        r = run_level(parse_case({**base, "n": args.n, "active_sites": list(sites)}), limits=load_limits())
        row = {"n": args.n, "sites": list(sites), **{k: v[0] for k, v in r.metrics["scalars"].items()}, "steps": r.diagnostics["steps"], "converged": r.diagnostics["converged"], "elapsed_s": round(time.perf_counter() - t, 2)}
        with N32.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(row, flush=True)


def model_ranks() -> dict[tuple[int, ...], int]:
    """Each triple's rank among the 220 by the pairwise model (1 = smallest Ĵ), from the n = 16 points."""
    import itertools

    pts = {tuple(p["sites"]): p["J"] for p in (json.loads(line) for line in POINTS.read_text().splitlines()) if p["n"] == 16}
    j0 = pts[()]

    def model(s: tuple[int, ...]) -> float:
        return j0 + sum(pts[(i,)] - j0 for i in s) + sum(pts[(i, j)] - pts[(i,)] - pts[(j,)] + j0 for i, j in itertools.combinations(s, 2))

    triples = sorted((s for s in pts if len(s) == 3), key=lambda s: (model(s), s))
    return {s: k + 1 for k, s in enumerate(triples)}


def cmd_report(_: argparse.Namespace) -> None:
    import statistics

    from scipy.stats import kendalltau, spearmanr

    runs = [json.loads(line) for line in RUNS.read_text().splitlines()]
    mr = model_ranks()
    pts = [json.loads(line) for line in POINTS.read_text().splitlines()]
    sims = [p for p in pts if p["simulated"]]
    for size in (1, 2, 3):
        group = [p for p in sims if len(p["sites"]) == size]
        secs = [p["elapsed_ms"] / 1000 for p in group]
        steps = [p["steps"] for p in group]
        print(f"size {size}: {len(group)} runs, s median {statistics.median(secs):.1f} min {min(secs):.1f} max {max(secs):.1f} total {sum(secs):.0f}; steps median {statistics.median(steps)} min {min(steps)} max {max(steps)}; converged {sum(p['converged'] for p in group)}; warnings {sorted({w for p in group for w in p['warnings']})}")
    for size in (0, 1, 2, 3):
        js = [p["J"] for p in pts if len(p["sites"]) == size]
        print(f"J size {size}: min {min(js):.6f} max {max(js):.6f}")
    print("model ranks of picks:")
    for r in runs:
        for name, c in r["report"]["candidates"].items():
            if c.get("feasible"):
                print(" ", r["label"], r["seed"], name, c["sites"], "true", c["true_rank"], "model", mr[tuple(c["sites"])])
    print("| run | QAOA p, mixer, init | shots | iterations | feasible fraction | most frequent feasible (true rank) | best sampled feasible (true rank) | QAOA stage s |")
    print("|---|---|---|---|---|---|---|---|")
    for r in runs:
        q, c = r["qaoa"], r["report"]["candidates"]
        if not q:  # the first run's row predates recording qaoa.result (a fix in this script); rerun to get it
            continue
        mf, bf = c.get("qaoa.most_frequent_feasible"), c.get("qaoa.best_feasible")
        qs = next(s for s in r["stages"] if s["type"] == "qaoa_qubo")
        print(f"| {r['label']} (seed {r['seed']}) | {q['p']}, {q['mixer']}, {q['init']} | {q['shots']} | {q['iterations']} | {q['feasible_fraction']:.3f} | {mf['sites'] if mf else '-'} ({mf['true_rank'] if mf else '-'}) | {bf['sites'] if bf else '-'} ({bf['true_rank'] if bf else '-'}) | {qs['elapsed_ms'] / 1000:.1f} |")
    first = runs[0]
    print(json.dumps(first["report"]["model_error"], indent=1))
    print(json.dumps({k: v for k, v in first["report"].items() if k in ("best", "worst", "truth_sweep", "model_sweep")}, indent=1))
    for s in first["stages"]:
        print(s["stage"], s["type"], s["elapsed_ms"], s["batteries"])
    if N32.exists():
        fine = {tuple(json.loads(line)["sites"]): json.loads(line) for line in N32.read_text().splitlines()}
        pts = {tuple(p["sites"]): p for p in (json.loads(line) for line in POINTS.read_text().splitlines()) if p["n"] == 16 and len(p["sites"]) == 3}
        common = sorted(fine)
        a = [pts[s]["J"] for s in common]
        b = [fine[s]["J"] for s in common]
        print("n32 subset", len(common), "kendall", kendalltau(a, b).statistic, "spearman", spearmanr(a, b).statistic)
        print("best n16 in subset", min(common, key=lambda s: pts[s]["J"]), "best n32", min(common, key=lambda s: fine[s]["J"]))
        for s in sorted(common, key=lambda s: fine[s]["J"])[:12]:
            print(s, round(pts[s]["J"], 6), round(fine[s]["J"], 6), fine[s]["steps"], fine[s]["elapsed_s"])


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--qaoa", default="")
    r.add_argument("--seed", type=int, default=11)
    r.add_argument("--label", default="template")
    sub.add_parser("points")
    s = sub.add_parser("stability")
    s.add_argument("--n", type=int, default=32)
    sub.add_parser("report")
    args = ap.parse_args()
    {"run": cmd_run, "points": cmd_points, "stability": cmd_stability, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
