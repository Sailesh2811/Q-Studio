"""Calibrate the predictor (docs/middleware/PLAN.md §7.2): P̂ against exact noisy fidelity on a circuit corpus.

    uv run python bench/middleware/predictor.py           # measure; write the calibration file and the BENCHMARKS section
    uv run python bench/middleware/predictor.py --check   # CI: the recorded file matches a fresh measurement

Each corpus circuit is compiled (seeded) onto the calibrated device that
``aer_calibrated`` simulates (the calibration snapshot the SDK ships). For each,
P̂ (``qstudio_middleware.bounds.estimate``) is compared with the exact success probability under the device's noise model:
⟨ψ|ρ|ψ⟩ (density matrix on the active qubits) × the measured qubits' readout terms. The
residuals (fidelity − P̂) give the interval S6 reports. Everything is
deterministic: same snapshot, same seeds, same numbers.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "backend" / "qstudio_middleware" / "qstudio_middleware" / "data" / "predictor_calibration.json"


def corpus() -> list[tuple[str, Any]]:
    from qiskit import QuantumCircuit
    from qiskit.circuit.library import QFT

    out = []
    for n in range(2, 7):
        qc = QuantumCircuit(n, n)
        qc.h(0)
        for i in range(n - 1):
            qc.cx(i, i + 1)
        qc.measure(range(n), range(n))
        out.append((f"ghz-{n}", qc))
    for n in (3, 4, 5):
        qc = QuantumCircuit(n, n)
        qc.x(0)
        qc.compose(QFT(n), inplace=True)
        qc.measure(range(n), range(n))
        out.append((f"qft-{n}", qc))
    import numpy as np

    rng = np.random.default_rng(7)
    for n, layers in ((3, 3), (4, 3), (4, 6), (5, 4), (6, 3)):
        qc = QuantumCircuit(n, n)
        for _ in range(layers):
            for q in range(n):
                qc.ry(float(rng.uniform(0, np.pi)), q)
            for q in range(0, n - 1, 2):
                qc.cx(q, q + 1)
            for q in range(1, n - 1, 2):
                qc.cx(q, q + 1)
        qc.measure(range(n), range(n))
        out.append((f"layered-{n}x{layers}", qc))
    return out


def measure() -> dict[str, Any]:
    from qiskit import transpile

    from qstudio_exec.aer import DEFAULT_CALIBRATION_DEVICE, calibrated_simulator
    from qstudio_middleware.bounds import estimate, exact_fidelity
    from qstudio_middleware.profiles import from_backend

    dev, _ = calibrated_simulator(DEFAULT_CALIBRATION_DEVICE)
    profile = from_backend(dev)
    rows = []
    for name, qc in corpus():
        compiled = transpile(qc, backend=dev, optimization_level=1, seed_transpiler=11)
        est = estimate(compiled, profile)
        exact = exact_fidelity(compiled, profile)
        fid = exact["success"]
        rows.append({"circuit": name, "p_hat": round(est.p_hat, 6), "exact": round(fid, 6), "residual": round(fid - est.p_hat, 6), "hellinger": round(exact["hellinger"], 6), "two_qubit": est.two_qubit, "depth": est.depth})
    res = sorted(r["residual"] for r in rows)

    def q(p: float) -> float:
        return res[min(len(res) - 1, max(0, round(p * (len(res) - 1))))]

    return {
        "device": f"{profile.backend} ({profile.calibration_date}, {profile.source})",
        "profile_hash": profile.content_hash,
        "measured": time.strftime("%Y-%m-%d"),
        "n": len(rows),
        "residual_q05": q(0.05), "residual_q95": q(0.95),
        "residual_mean": round(statistics.mean(res), 6), "residual_mae": round(statistics.mean(abs(r) for r in res), 6),
        "rows": rows,
    }


def main() -> int:
    res = measure()
    if "--check" in sys.argv:
        old = json.loads(OUT.read_text())
        same = {k: v for k, v in old.items() if k != "measured"} == {k: v for k, v in res.items() if k != "measured"}
        print("predictor calibration " + ("current" if same else "STALE: run bench/middleware/predictor.py"))
        return 0 if same else 1
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
    for r in res["rows"]:
        print(f"  {r['circuit']:14} P̂ {r['p_hat']:.4f}  exact {r['exact']:.4f}  residual {r['residual']:+.4f}  (Hellinger {r['hellinger']:.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
