"""Variational loops, before and after the M3 executor, on this machine.

    uv run python bench/loops/compare.py --label new-menos --backend menos
    # the same script against older checkouts (git worktrees), for the "before" rows

Runs VQE on H₂ (the template, COBYLA, 100 iterations) and a 4-qubit VQC
(COBYLA, 60 iterations), median of --repeat runs after a warm-up, through the
platform's runner on whatever code the current environment has installed.
Appends one row per case to bench/loops/results.json (in --out).
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from qstudio_exec import RunConfig, run_graph

HERE = Path(__file__).resolve().parent


def cases(root: Path) -> dict[str, dict[str, Any]]:
    h2 = json.loads((root / "templates/workflows/vqe-h2.qstudio.json").read_text())["graph"]
    h2["nodes"][0]["params"].update(max_iters=100, optimizer="cobyla")
    vqc = {
        "schema": h2["schema"],
        "name": "VQC 4 qubits",
        "nodes": [{"id": "vqc", "type": "vqc", "params": {"n": 4, "max_iters": 60, "optimizer": "cobyla"}}],
        "edges": [],
    }
    return {"VQE H2 (2 qubits, 100 iterations)": h2, "VQC (4 qubits, 16 samples, 60 iterations)": vqc}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--backend", default="menos")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--root", default=str(HERE.parents[1]), help="the checkout whose templates to use")
    ap.add_argument("--out", default=str(HERE / "results.json"))
    a = ap.parse_args()
    commit = subprocess.run(["git", "-C", a.root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", a.root, "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout.strip():
        commit += "+uncommitted"
    rows = []
    for name, graph in cases(Path(a.root)).items():
        cfg = RunConfig(backends=[a.backend], conditions={a.backend: {"seed": 7}})
        run_graph(graph, cfg)  # warm-up
        times, res = [], None
        for _ in range(a.repeat):
            t = time.perf_counter()
            res = run_graph(graph, cfg)
            times.append((time.perf_counter() - t) * 1000)
        assert res is not None
        out = next(v for k, v in res["stages"][0]["outputs"].items() if isinstance(v, dict) and "evaluations" in v)
        iterations = out.get("iterations", len(out["history"]))
        ms = statistics.median(times)
        rows.append({
            "label": a.label,
            "commit": commit,
            "backend": a.backend,
            "case": name,
            "ms": round(ms, 1),
            "iterations": iterations,
            "evaluations": out["evaluations"],
            "ms_per_iteration": round(ms / max(1, iterations), 2),
            "value": out["value"],
        })
        print(rows[-1], flush=True)
    path = Path(a.out)
    old = json.loads(path.read_text()) if path.exists() else {"rows": []}
    old["rows"] = [r for r in old["rows"] if r["label"] != a.label] + rows
    old["when"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    path.write_text(json.dumps(old, indent=1) + "\n")


if __name__ == "__main__":
    main()
