"""What MENOS 1.2.0 does on this machine, before it is integrated (Phase 1.6 M0).

Needs an environment with menos[qiskit]==1.2.0 (Qiskit 2.5.2); the repo
environment does not have it until M2. Writes bench/state/results/menos_probe.json.

    python bench/state/menos_probe.py
"""

from __future__ import annotations

import json
import platform
import time
from pathlib import Path
from typing import Any

import menos
import qiskit
from menos.qiskit import MENOSBackend, MENOSEstimator, MENOSSampler
from qiskit import QuantumCircuit
from qiskit.circuit import Parameter
from qiskit.quantum_info import SparsePauliOp

OUT = Path(__file__).resolve().parents[2] / "bench/state/results/menos_probe.json"


def options(**kw: Any) -> menos.RunOptions:
    o = menos.RunOptions()
    for k, v in kw.items():
        setattr(o, k, v)
    return o


def ghz_qasm(n: int) -> str:
    return f'OPENQASM 3.0; include "stdgates.inc"; qubit[{n}] q; bit[{n}] c; h q[0];' + "".join(f"cx q[{i}], q[{i + 1}];" for i in range(n - 1)) + "c = measure q;"


def brickwork_qasm(n: int, layers: int) -> str:
    """Low-entanglement circuit: small RY angles and nearest-neighbour CX layers."""
    lines = [f'OPENQASM 3.0; include "stdgates.inc"; qubit[{n}] q; bit[{n}] c;']
    for layer in range(layers):
        lines += [f"ry(0.{(i * 7 + layer) % 9 + 1}) q[{i}];" for i in range(n)]
        lines += [f"cx q[{i}], q[{i + 1}];" for i in range(layer % 2, n - 1, 2)]
    lines.append("c = measure q;")
    return "".join(lines)


def native(name: str, qasm: str, **kw: Any) -> dict[str, Any]:
    circuit = menos.from_qasm3(qasm, {})
    t0 = time.perf_counter()
    try:
        r = menos.run(circuit, options(**kw))
    except menos.MenosError as exc:
        return {"case": name, "ok": False, "error": type(exc).__name__, "reason": str(exc)[:600]}
    wall = time.perf_counter() - t0
    report = r.explain()
    winner = next((line.split()[1] for line in report.splitlines() if line.startswith("strategy")), None)
    return {
        "case": name,
        "ok": True,
        "wall_s": round(wall, 4),
        "execute_s": r.execute_seconds,
        "strategy": winner,
        "candidates": [line.strip() for line in report.splitlines() if line.startswith("candidate")],
        "replans": list(r.replans),
    }


def main() -> None:
    rows: list[dict[str, Any]] = [
        native("GHZ-50 counts", ghz_qasm(50), shots=1000, seed=1),
        native("brickwork-60 depth 9 counts (low entanglement)", brickwork_qasm(60, 4), shots=1000, seed=1, time_budget_seconds=60.0),
        native("GHZ-40 statevector (expected infeasible)", ghz_qasm(40).replace("c = measure q;", "").replace("bit[40] c;", ""), want_statevector=True),
    ]
    bell = QuantumCircuit(2)
    bell.h(0)
    bell.cx(0, 1)
    measured = bell.measure_all(inplace=False)
    t0 = time.perf_counter()
    counts = MENOSBackend().run(measured, shots=1000, seed_simulator=7).result().get_counts()
    rows.append({"case": "MENOSBackend Bell counts", "ok": True, "wall_s": round(time.perf_counter() - t0, 4), "counts": counts})
    sampled = MENOSSampler().run([measured], shots=500).result()[0].data.meas.get_counts()
    rows.append({"case": "MENOSSampler (SamplerV2) Bell", "ok": True, "counts": sampled, "note": "present in 1.2.0 although the docs' Limitations page says there is no SamplerV2"})
    rows.append({"case": "MENOSEstimator <ZZ> on Bell", "ok": True, "value": float(MENOSEstimator().run([(bell, SparsePauliOp("ZZ"))]).result()[0].data.evs)})
    theta = Parameter("t")
    para = QuantumCircuit(1)
    para.ry(theta, 0)
    try:
        MENOSEstimator().run([(para, SparsePauliOp("Z"), [0.3])]).result()
        rows.append({"case": "MENOSEstimator with parameter values", "ok": True})
    except Exception as exc:
        rows.append({"case": "MENOSEstimator with parameter values", "ok": False, "error": type(exc).__name__, "reason": str(exc)[:300]})
    reset = QuantumCircuit(1, 1)
    reset.h(0)
    reset.measure(0, 0)
    reset.reset(0)
    reset.measure(0, 0)
    try:
        MENOSBackend().run(reset, shots=10).result()
        rows.append({"case": "mid-circuit measure + reset", "ok": True})
    except Exception as exc:
        rows.append({"case": "mid-circuit measure + reset", "ok": False, "error": type(exc).__name__, "reason": str(exc)[:300]})
    result = {
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "menos": menos.__version__,
        "qiskit": qiskit.__version__,
        "machine": platform.platform(),
        "rows": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    for r in rows:
        print(r["case"], "->", {k: v for k, v in r.items() if k not in ("case", "candidates")})


if __name__ == "__main__":
    main()
