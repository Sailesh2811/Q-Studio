#!/usr/bin/env python3
"""Competitive workloads (Phase 1.6 M10), measured on MENOS on this machine.

    uv run python bench/competitive/run.py            # all three, writes results/*.json
    uv run python bench/competitive/run.py --only loading

For each workload and each way of compiling it: depth and 2-qubit gates (as
compiled for MENOS), accuracy against the exact answer, simulation time and
the battery cost that time would drain (``rates.simulator_second``). Exact
answers come from MENOS's exact engines (``result.exact`` is recorded); a
row that cannot be computed says why instead of showing a number.

* kicked-Ising Floquet dynamics, 1-D chain, 20 / 40 / 60 qubits:
  ⟨Z⟩ of the middle qubit after T kicks;
* QAOA MaxCut, p = 1, on seeded random 3-regular graphs of 12 and 20 nodes:
  the expected cut, against the true maximum (brute force);
* data loading: a Gaussian, a log-normal and a heavy-tailed (Lévy) density
  on 8 to 12 qubits: exact amplitude loading against MPS layers.
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path
from typing import Any

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import SparsePauliOp

from qstudio_compile import CompileError, CompileOptions, compile_circuit
from qstudio_compile.metrics import circuit_metrics
from qstudio_exec.menos_backend import MENOS_BASIS, warm

HERE = Path(__file__).parent
RATE = 0.01  # batteries per simulator second (config/batteries.yaml, rates.simulator_second)

COMPILES: dict[str, dict[str, Any]] = {
    "qiskit L1 (default)": {"compiler": "qiskit", "optimization_level": 1},
    "qiskit L3": {"compiler": "qiskit", "optimization_level": 3},
    "pytket L2": {"compiler": "pytket", "optimization_level": 2, "extra": {"time_limit_s": 120}},
    "MPS resynthesis, fidelity ≥ 0.99": {"compiler": "qiskit", "optimization_level": 1, "extra": {"approximate": {"method": "mps", "fidelity": 0.99}}},
    "Qiskit approximate, degree 0.95": {"compiler": "qiskit", "optimization_level": 1, "extra": {"approximate": {"method": "qiskit", "degree": 0.95}}},
}


def compile_for_menos(qc: QuantumCircuit, how: dict[str, Any]) -> tuple[QuantumCircuit, float]:
    opts = CompileOptions(compiler=how["compiler"], optimization_level=how["optimization_level"], basis_gates=list(MENOS_BASIS), seed=1234, extra=dict(how.get("extra") or {}))
    t = time.perf_counter()
    out = compile_circuit(qc, opts)
    return out.circuit, time.perf_counter() - t


def menos_expectation(qc: QuantumCircuit, label: str) -> tuple[float, float, bool]:
    """(⟨P⟩, simulation seconds, exact) on MENOS's native API."""
    import menos
    from menos.qiskit._observable_convert import convert_observable
    from menos.qiskit.convert import convert_circuit

    body = qc.remove_final_measurements(inplace=False)
    o = menos.RunOptions()
    o.seed = 1234
    o.expectation = convert_observable(SparsePauliOp(label), body.num_qubits)
    t = time.perf_counter()
    r = menos.run(convert_circuit(body), o)
    return float(complex(r.expectation_value).real), time.perf_counter() - t, bool(r.exact)


def menos_state(qc: QuantumCircuit) -> tuple[np.ndarray, float]:
    import menos
    from menos.qiskit.convert import convert_circuit

    o = menos.RunOptions()
    o.want_statevector = True
    t = time.perf_counter()
    r = menos.run(convert_circuit(qc.remove_final_measurements(inplace=False)), o)
    return np.asarray(r.statevector), time.perf_counter() - t


def row(name: str, compiled: QuantumCircuit | None, compile_s: float, **values: Any) -> dict[str, Any]:
    m = circuit_metrics(compiled) if compiled is not None else {}
    out = {"compile": name, "depth": m.get("depth"), "two_qubit_gates": m.get("two_qubit_gates"), "compile_s": round(compile_s, 4), **values}
    if values.get("run_s") is not None:
        out["batteries"] = round(values["run_s"] * RATE, 8)
    return out


# -- kicked Ising ---------------------------------------------------------------------------------


def kicked_ising(n: int, steps: int, j: float = np.pi / 4, b: float = 0.7, h: float = 0.4) -> QuantumCircuit:
    qc = QuantumCircuit(n)
    for _ in range(steps):
        for q in range(0, n - 1, 2):
            qc.rzz(2 * j, q, q + 1)
        for q in range(1, n - 1, 2):
            qc.rzz(2 * j, q, q + 1)
        for q in range(n):
            qc.rz(2 * h, q)
            qc.rx(2 * b, q)
    return qc


def bench_ising(steps: int = 4) -> dict[str, Any]:
    out = []
    for n in (20, 40, 60):
        qc = kicked_ising(n, steps)
        label = "".join("Z" if q == n // 2 else "I" for q in reversed(range(n)))
        exact, run_s, is_exact = menos_expectation(qc, label)
        for name, how in COMPILES.items():
            try:
                compiled, cs = compile_for_menos(qc, how)
            except CompileError as exc:
                out.append(row(name, None, 0.0, qubits=n, error=str(exc)))
                continue
            value, rs, ex = menos_expectation(compiled, label)
            out.append(row(name, compiled, cs, qubits=n, steps=steps, z_mid=value, z_exact=exact, abs_error=abs(value - exact), run_s=round(rs, 4), exact_engine=ex, reference_exact=is_exact))
    return {"workload": "kicked-Ising Floquet, 1-D", "observable": "<Z> of the middle qubit", "rows": out}


# -- QAOA MaxCut ----------------------------------------------------------------------------------


def regular3(n: int, seed: int) -> list[tuple[int, int]]:
    import networkx as nx

    return [tuple(sorted(e)) for e in nx.random_regular_graph(3, n, seed=seed).edges()]


def max_cut(n: int, edges: list[tuple[int, int]]) -> int:
    best = 0
    ea = np.array(edges)
    for start in range(0, 2**n, 2**16):
        xs = np.arange(start, min(2**n, start + 2**16))
        bits = (xs[:, None] >> np.arange(n)) & 1
        cut = (bits[:, ea[:, 0]] != bits[:, ea[:, 1]]).sum(axis=1)
        best = max(best, int(cut.max()))
    return best


def qaoa(n: int, edges: list[tuple[int, int]], gamma: float, beta: float) -> QuantumCircuit:
    qc = QuantumCircuit(n)
    qc.h(range(n))
    for a, b in edges:
        qc.rzz(-gamma, a, b)
    qc.rx(2 * beta, range(n))
    return qc


def expected_cut(qc: QuantumCircuit, edges: list[tuple[int, int]]) -> tuple[float, float]:
    n = qc.num_qubits
    total, seconds = 0.0, 0.0
    for a, b in edges:
        label = "".join("Z" if q in (a, b) else "I" for q in reversed(range(n)))
        zz, s, _ = menos_expectation(qc, label)
        total += (1 - zz) / 2
        seconds += s
    return total, seconds


def bench_qaoa() -> dict[str, Any]:
    out = []
    # p = 1 angles for 3-regular graphs (Farhi et al. 2014: ratio 0.6924 on large-girth 3-regular graphs).
    gamma, beta = 0.6155, 0.3927
    for n in (12, 20):
        edges = regular3(n, seed=7)
        best = max_cut(n, edges)
        qc = qaoa(n, edges, 2 * gamma, beta)
        exact, _ = expected_cut(qc, edges)
        for name, how in COMPILES.items():
            try:
                compiled, cs = compile_for_menos(qc, how)
            except CompileError as exc:
                out.append(row(name, None, 0.0, nodes=n, error=str(exc)))
                continue
            value, rs = expected_cut(compiled, edges)
            out.append(row(name, compiled, cs, nodes=n, edges=len(edges), expected_cut=value, exact_expected_cut=exact, max_cut=best, ratio=value / best, abs_error=abs(value - exact), run_s=round(rs, 4)))
    return {"workload": "QAOA MaxCut p=1, random 3-regular (seed 7)", "angles": {"gamma": gamma, "beta": beta}, "rows": out}


# -- data loading ---------------------------------------------------------------------------------


def densities(n: int) -> dict[str, np.ndarray]:
    x = np.linspace(0, 1, 2**n, endpoint=False) + 0.5 / 2**n
    shifted = np.maximum(x - 0.02, 1e-9)
    return {
        "gaussian": np.exp(-(((x - 0.5) / 0.12) ** 2) / 2),
        "log-normal": np.exp(-((np.log(x * 4 + 1e-3)) ** 2) / (2 * 0.5**2)) / (x * 4 + 1e-3),
        "levy (heavy tail)": np.where(x > 0.02, np.sqrt(0.05 / (2 * np.pi)) * np.exp(-0.05 / (2 * shifted)) / shifted**1.5, 0.0),
    }


def bench_loading() -> dict[str, Any]:
    from qstudio_compile.qiskit_adapter import state_preparation
    from qstudio_nodes import mps
    from qstudio_nodes.library.loaders import mps_ops

    out = []
    for n in (8, 10, 12):
        for name, dens in densities(n).items():
            target = np.sqrt(dens) / np.linalg.norm(np.sqrt(dens))
            exact = QuantumCircuit(n)
            exact.append(state_preparation(list(target)), range(n))
            variants: list[tuple[str, QuantumCircuit]] = [("exact amplitude", exact)]
            for layers in (1, 2, 4):
                found, _ = mps.prepare(target, layers)
                qc = QuantumCircuit(n)
                for op in mps_ops(found):
                    getattr(qc, op["op"])(*op.get("p", []), *op["q"])
                variants.append((f"MPS, {layers} layer(s)", qc))
            for label, qc in variants:
                compiled, cs = compile_for_menos(qc, COMPILES["qiskit L1 (default)"])
                state, rs = menos_state(compiled)
                fidelity = float(abs(np.vdot(target, state)) ** 2)
                out.append(row(label, compiled, cs, qubits=n, density=name, fidelity=fidelity, run_s=round(rs, 4)))
    return {"workload": "data loading (amplitude encoding of a density)", "rows": out}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=["ising", "qaoa", "loading"])
    args = parser.parse_args()
    warm()
    machine = {"python": platform.python_version(), "machine": platform.machine(), "processor": platform.processor() or platform.uname().processor, "date": time.strftime("%Y-%m-%d")}
    (HERE / "results").mkdir(exist_ok=True)
    for name, fn in (("ising", bench_ising), ("qaoa", bench_qaoa), ("loading", bench_loading)):
        if args.only and args.only != name:
            continue
        t = time.perf_counter()
        result = {**fn(), "machine": machine, "wall_s": None}
        result["wall_s"] = round(time.perf_counter() - t, 1)
        (HERE / "results" / f"{name}.json").write_text(json.dumps(result, indent=1) + "\n")
        print(f"{name}: {len(result['rows'])} rows in {result['wall_s']} s")


if __name__ == "__main__":
    main()
