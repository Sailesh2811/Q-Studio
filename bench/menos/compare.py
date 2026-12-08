"""MENOS vs Aer on this machine: every template, plus GHZ-50 and a 60-qubit low-entanglement circuit.

    uv run python bench/menos/compare.py [--repeat 5]

Template rows time the whole run (compile + simulate) through the platform's
runner, median of --repeat runs after one warm-up run each. The large-circuit
rows time the backend's own `run` on an already-compiled circuit. Writes
bench/menos/results.json; docs/BENCHMARKS.md quotes only that file.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import time
from pathlib import Path
from typing import Any

from qiskit import QuantumCircuit

from qstudio_compile import Artifact
from qstudio_exec import get_backend
from qstudio_exec.base import ConditionSet
from qstudio_exec.runner import RunConfig, run_graph

ROOT = Path(__file__).resolve().parents[2]


def timed(fn: Any, repeat: int, cold: dict[str, float] | None = None) -> tuple[float, Any]:
    if cold is not None:  # the first run with an empty compile cache: compile included
        from qstudio_compile import compilers as cc

        cc.clear_cache()
        t = time.perf_counter()
        fn()
        cold["ms"] = round((time.perf_counter() - t) * 1000, 1)
    else:
        fn()  # warm-up (MENOS calibrates on first use; Aer loads its simulator)
    times, out = [], None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times), out


def ghz(n: int) -> QuantumCircuit:
    qc = QuantumCircuit(n, n)
    qc.h(0)
    for i in range(n - 1):
        qc.cx(i, i + 1)
    qc.measure(range(n), range(n))
    return qc


def brickwork(n: int, layers: int) -> QuantumCircuit:
    qc = QuantumCircuit(n, n)
    for layer in range(layers):
        for i in range(n):
            qc.ry(0.1 * ((i * 7 + layer) % 9 + 1), i)
        for i in range(layer % 2, n - 1, 2):
            qc.cx(i, i + 1)
    qc.measure(range(n), range(n))
    return qc


def artifact(qc: QuantumCircuit) -> Artifact:
    creg = qc.cregs[0].name
    return Artifact(stage_id="s0", sdk="qiskit", qasm3="", python_source="", native=qc, num_qubits=qc.num_qubits, creg_owner={creg: ("n", "c")}, creg_order=[creg])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--out", default="bench/menos/results.json", help="where to write (Phase 1.6 M11: results-m11.json)")
    a = ap.parse_args()
    rows: list[dict[str, Any]] = []
    for f in sorted((ROOT / "tests/fixtures/graphs").glob("*.json")):
        g = json.loads(f.read_text())
        row: dict[str, Any] = {"case": f.stem}
        for b in ("menos", "aer_shots"):
            cfg = RunConfig(backends=[b], conditions={b: {"seed": 7}})
            cold: dict[str, float] = {}
            ms, res = timed(lambda g=g, cfg=cfg: run_graph(g, cfg), a.repeat, cold)
            engines = [(s.get("metadata") or {}).get("method") for s in res["stages"] if s["engine"] == "quantum"]
            row[b] = {"ms": round(ms, 1), "cold_ms": cold["ms"], "engines": engines}
        rows.append(row)
        print(row, flush=True)
    for name, qc in (("GHZ-50 (1024 shots)", ghz(50)), ("brickwork-60, depth 9 (1024 shots)", brickwork(60, 4))):
        row = {"case": name}
        for b in ("menos", "aer_shots"):
            backend = get_backend(b)
            cond = ConditionSet(shots=1024, seed=7)
            try:
                ms, raw = timed(lambda backend=backend, qc=qc, cond=cond: backend.run(artifact(qc), cond, {}), a.repeat)
                row[b] = {"ms": round(ms, 1), "engines": [raw.metadata.get("method")]}
            except Exception as exc:  # recorded, never hidden
                row[b] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        rows.append(row)
        print(row, flush=True)
    from qstudio_compile.compilers import cache_stats

    out = {
        "compile_cache": cache_stats(),
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "machine": {"platform": platform.platform(), "cpus": os.cpu_count(), "cpu": platform.processor() or "see docs/BENCHMARKS.md"},
        "repeat": a.repeat,
        "threads": {"menos": "QSTUDIO_MENOS_THREADS or all cores", "aer": "default"},
        "rows": rows,
    }
    path = ROOT / a.out
    path.write_text(json.dumps(out, indent=1) + "\n")
    print(path)


if __name__ == "__main__":
    main()
