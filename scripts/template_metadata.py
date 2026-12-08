"""Each workflow template's gallery metadata, written into its file.

    uv run python scripts/template_metadata.py --check   # CI: every file is current
    uv run python scripts/template_metadata.py --write   # after editing a template

`id`, `version`, `demonstrates` and `tags` are editorial (below). `qubits` and
`backends` are derived, never typed: qubits is the widest circuit the graph
builds (a quantum stage's width, or a node's `n`); backends are the ones the
acceptance tests run the template on (tests/acceptance/test_templates.py),
minus the ones that refuse it by design. Bump a template's `version` when its
graph changes: a Verified mark is for one version only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "templates" / "workflows"

# The acceptance tests' backends (kept equal by tests/unit/test_template_metadata.py).
CIRCUIT_BACKENDS = ["aer_shots", "pennylane_default"]
DATASET_BACKENDS = ["menos"]
REFUSED = {("dynamic-feedforward", "pennylane_default"), ("teleportation", "pennylane_default"), ("entanglement-swapping", "pennylane_default")}
REFUSED |= {("iterative-qpe", "pennylane_default")}  # Tier 1, batch 2: dynamic circuits
# Graphs made only of these classical physics nodes run in-process on any backend.
PHYSICS_NODES = {"lbm_flow", "lbm_thermal_flow", "lbm_species", "field_metrics", "benchmark_compare"}
#: The heater-placement flagship (M7): physics sweeps, a QUBO and QAOA, run on MENOS by its tests.
PLACEMENT_NODES = PHYSICS_NODES | {"qubo_builder", "qubo_classical", "placement_rank", "qaoa_qubo"}

META: dict[str, dict[str, Any]] = {
    "grover-search": {"demonstrates": "Amplitude amplification with a built-in phase oracle: the marked item comes out on top.", "tags": ["grover", "search", "oracle"]},
    "bitstring-bridge": {"demonstrates": "Turning measured bitstrings into a phase oracle, so one stage's result drives a Grover search.", "tags": ["grover", "oracle", "multi-stage"]},
    "custom-oracle-grover": {"demonstrates": "A hand-built oracle block plugged into Grover's slot.", "tags": ["grover", "oracle", "composite"]},
    "vqc-grover": {"demonstrates": "A trained variational classifier becomes an oracle; Grover then finds the inputs it accepts.", "tags": ["qml", "vqc", "grover", "multi-stage"]},
    "qml-rule-search": {"demonstrates": "Learning a rule with a VQC, then searching for the states that satisfy it.", "tags": ["qml", "vqc", "grover"]},
    "qml-train-run": {"demonstrates": "A training loop whose trained circuit is then run and measured.", "tags": ["qml", "training", "loop"]},
    "qml-qaoa-grover": {"demonstrates": "QAOA proposes good cuts; Grover amplifies the best ones.", "tags": ["qml", "qaoa", "grover", "optimisation"]},
    "qml-vqc-iris": {"demonstrates": "A variational classifier on a real dataset, scored on held-out rows against a classical baseline.", "tags": ["qml", "vqc", "classification", "dataset"]},
    "qml-qsvm-breast-cancer": {"demonstrates": "A quantum-kernel SVM (ZZ feature map) after PCA, against a classical SVM.", "tags": ["qml", "kernel", "classification", "dataset"]},
    "qml-qnn-penguins": {"demonstrates": "QNN regression on a real dataset, with R² and error against a linear baseline.", "tags": ["qml", "qnn", "regression", "dataset"]},
    "qml-hybrid-wine": {"demonstrates": "A hybrid model: a parameterised circuit feeding a classical head, on three classes.", "tags": ["qml", "hybrid", "classification", "dataset"]},
    "shor-15": {"demonstrates": "Shor's period finding factoring 15.", "tags": ["shor", "factoring", "qft"]},
    "shor-nested": {"demonstrates": "The same factoring, built from nested composite blocks.", "tags": ["shor", "factoring", "composite"]},
    "qpe-t-gate": {"demonstrates": "Phase estimation reading the T gate's phase (1/8) exactly.", "tags": ["qpe", "phase", "qft"]},
    "vqe-h2": {"demonstrates": "VQE reaching the H₂ molecule's ground energy.", "tags": ["vqe", "chemistry", "optimisation"]},
    "vqe-zz-x-field": {"demonstrates": "VQE on a two-qubit ZZ coupling in a transverse X field.", "tags": ["vqe", "optimisation", "ising"]},
    "qaoa-maxcut": {"demonstrates": "QAOA solving MaxCut on a 4-node square.", "tags": ["qaoa", "maxcut", "optimisation"]},
    "bernstein-vazirani": {"demonstrates": "Recovering a hidden bit string with one query.", "tags": ["oracle", "textbook"]},
    "dynamic-feedforward": {"demonstrates": "A mid-circuit measurement steering a later gate (a dynamic circuit).", "tags": ["dynamic", "mid-circuit", "feed-forward"]},
    # Phase 2.2 Part C, Tier 1 (docs/components/CATALOG.md): one runnable template per component.
    "simon-mask": {"demonstrates": "Simon's algorithm: a hidden XOR-mask from a few queries and a GF(2) solve.", "tags": ["oracle", "textbook", "phase-2.2"]},
    "quantum-counting": {"demonstrates": "Counting the marked items by phase estimation of the Grover iterate.", "tags": ["search", "qpe", "phase-2.2"]},
    "teleportation": {"demonstrates": "Teleporting a qubit with real feed-forward corrections (a dynamic circuit).", "tags": ["protocol", "dynamic", "phase-2.2"]},
    "superdense-coding": {"demonstrates": "Two classical bits through one qubit of a shared Bell pair.", "tags": ["protocol", "phase-2.2"]},
    "entanglement-swapping": {"demonstrates": "Entangling two qubits that never interact (a dynamic circuit).", "tags": ["protocol", "dynamic", "phase-2.2"]},
    "swap-test": {"demonstrates": "The overlap of two states from one ancilla.", "tags": ["utility", "phase-2.2"]},
    "ghz-state": {"demonstrates": "A GHZ state: all zeros or all ones, never in between.", "tags": ["state", "benchmark", "phase-2.2"]},
    "graph-state": {"demonstrates": "A graph state from Hadamards and CZs.", "tags": ["state", "benchmark", "phase-2.2"]},
    "draper-adder": {"demonstrates": "Addition in the Fourier basis, without carry qubits.", "tags": ["arithmetic", "qft", "phase-2.2"]},
    "trotter-evolution": {"demonstrates": "Hamiltonian time evolution by a Trotter–Suzuki product formula.", "tags": ["hamiltonian", "simulation", "phase-2.2"]},
    "quantum-walk": {"demonstrates": "A discrete-time quantum walk on a cycle.", "tags": ["walk", "phase-2.2"]},
    # Phase 2.2 Part C, Tier 1, batch 2.
    "iterative-qpe": {"demonstrates": "Phase estimation with one reused ancilla and feed-forward (a dynamic circuit).", "tags": ["qpe", "dynamic", "phase-2.2"]},
    "amplitude-amplification": {"demonstrates": "Amplitude amplification of an arbitrary state preparation.", "tags": ["search", "amplification", "phase-2.2"]},
    "amplitude-estimation-iterative": {"demonstrates": "Amplitude estimation without phase estimation, with a confidence interval.", "tags": ["estimation", "hybrid", "phase-2.2"]},
    "iqp-embedding": {"demonstrates": "The IQP feature map on fixed features, checked against PennyLane.", "tags": ["encoding", "qml", "phase-2.2"]},
    "qaoa-embedding": {"demonstrates": "The QAOA embedding with fixed weights, checked against PennyLane.", "tags": ["encoding", "qml", "phase-2.2"]},
    "pauli-feature-map": {"demonstrates": "A Pauli feature map with Z and XY terms, checked against Qiskit.", "tags": ["encoding", "qml", "phase-2.2"]},
    "amplitude-embedding": {"demonstrates": "Data loaded into amplitudes, padded and normalised.", "tags": ["encoding", "state", "phase-2.2"]},
    "integer-comparator": {"demonstrates": "Comparing a register with a constant, with no ancilla.", "tags": ["arithmetic", "phase-2.2"]},
    "phase-adder": {"demonstrates": "Adding a constant in the Fourier basis.", "tags": ["arithmetic", "qft", "phase-2.2"]},
    "qft-multiplier": {"demonstrates": "Multiplying two registers in the Fourier basis.", "tags": ["arithmetic", "qft", "phase-2.2"]},
    "quantum-volume": {"demonstrates": "A quantum-volume model circuit and its heavy outputs.", "tags": ["benchmark", "phase-2.2"]},
    "hilbert-schmidt-test": {"demonstrates": "How close two gates are, from one circuit.", "tags": ["utility", "compiling", "phase-2.2"]},
    "state-fidelity": {"demonstrates": "The overlap of two prepared states by compute-uncompute.", "tags": ["utility", "phase-2.2"]},
    "vqd-excited-states": {"demonstrates": "Excited-state energies by variational quantum deflation.", "tags": ["vqe", "excited-states", "phase-2.2"]},
    "qaoa-maxsat": {"demonstrates": "QAOA on a satisfiability problem built from its clauses.", "tags": ["qaoa", "optimisation", "phase-2.2"]},
    "vqe-h2-uccsd": {"demonstrates": "VQE for H2 with the UCCSD ansatz from the Hartree–Fock state.", "tags": ["vqe", "chemistry", "phase-2.2"]},
    "qml-trainable-kernel": {"demonstrates": "A quantum kernel trained for kernel-target alignment, then an SVM on it.", "tags": ["qml", "kernel", "phase-2.2"]},
    "qml-pegasos-qsvc": {"demonstrates": "A quantum-kernel SVM trained by Pegasos sub-gradient steps.", "tags": ["qml", "kernel", "phase-2.2"]},
    "qml-qnn-classifier": {"demonstrates": "A sampler-style QNN classifier on real data.", "tags": ["qml", "qnn", "phase-2.2"]},
    "qml-quantum-kernel": {"demonstrates": "A fidelity kernel matrix, symmetric and positive semidefinite.", "tags": ["qml", "kernel", "phase-2.2"]},
    # Phase 2.0 physics templates (docs/multiphysics/PROBLEMS.md P1-P3; Phase 2.1 3D: P5, P6). "experimental" holds the reason a
    # template cannot be verified yet (docs/multiphysics/VERIFICATION.md, M3); its acceptance test then skips.
    "mp-lid-driven-cavity": {"demonstrates": "A lattice Boltzmann flow solver checked against a published benchmark, with a three-grid uncertainty on every value.", "tags": ["physics", "cfd", "benchmark"], "experimental": "against Marchi et al. (2009) at Re = 100 on n = 16, 32, 64, 31 of 39 values lie within U + e_ref, but 19 fail the policy (observed order undefined or outside 1.5-2.5, or outside the tolerance); the centreline RMS errors do fall at order 2 (VERIFICATION.md, M3)."},
    "mp-heated-cavity": {"demonstrates": "Natural convection (flow and heat, two-way coupled) checked against de Vahl Davis's benchmark, with a three-grid uncertainty.", "tags": ["physics", "heat transfer", "benchmark"], "experimental": "at Ra = 1e4 on n = 16, 32, 64 all 7 values lie within U + e_ref of de Vahl Davis (1983), but the observed orders of u_max (0.88) and w_max (4.68) are outside the frozen band 1.5-2.5 (VERIFICATION.md, M3)."},
    "mp-heater-placement": {"demonstrates": "A coupled simulation → QUBO → QAOA pipeline, measured against the exhaustive truth (298 heat-transfer simulations, each cached by content), with the best placement and each method's pick simulated again to watch.", "tags": ["physics", "heat transfer", "optimisation", "qaoa"], "experimental": "optimality is reported, not asserted. Measured on n = 16 (VERIFICATION.md, M7): the pairwise model's ranking is uncorrelated with the 220 simulations (Kendall tau -0.02); QAOA's pick (x mixer, p = 2) ranked 202nd of 220, brute force on the QUBO 5th, and the exhaustive search finds the best exactly."},
    "mp-lid-driven-cavity-3d": {"demonstrates": "A 3D lattice Boltzmann flow solver (D3Q19) checked against a published 3D benchmark, with a three-grid uncertainty.", "tags": ["physics", "cfd", "benchmark", "3d"], "experimental": "at Re = 100 on n = 16, 24, 36 the main vortex centre converges (p = 2.18 in x, 1.53 in y; Richardson 0.618, 0.759), and y lies within U + e_ref of Ku et al. (1987) as Rahmati and Ashrafizaadeh (2009) tabulate it, but x = 0.616 is 0.016 from their 0.6, beyond U + e_ref = 0.0073; the reference gives the centre to one or two digits (VERIFICATION.md, 3D benchmarks)."},
    "mp-heated-cavity-3d": {"demonstrates": "3D natural convection (D3Q19 flow, D3Q7 temperature) checked against a published 3D benchmark, with a three-grid uncertainty.", "tags": ["physics", "heat transfer", "benchmark", "3d"]},
    "mp-channel-mixing-reaction": {"demonstrates": "Flow carrying a reacting species: outlet mixing, conversion and pressure drop, each with a grid-convergence uncertainty.", "tags": ["physics", "mixing", "reaction"], "experimental": "no external benchmark; on n = 8, 16, 32 the conversion, pressure drop and outlet concentration converge at order 2.0-2.2, but the mixing index's observed order 2.57 is outside the frozen band 1.5-2.5 (VERIFICATION.md, M3)."},
    # Studio polish round (2026-11-06).
    "deutsch-jozsa": {"demonstrates": "Telling a constant function from a balanced one with a single query.", "tags": ["oracle", "textbook"]},
    "hhl-linear-solver": {"demonstrates": "Solving a linear system with the HHL algorithm.", "tags": ["linear-algebra", "qpe", "textbook"]},
    "monte-carlo-option-pricing": {"demonstrates": "Estimating an expectation value with quadratically fewer samples.", "tags": ["estimation", "finance", "amplitude-estimation"]},
    "minimum-finding": {"demonstrates": "Grover-based optimisation: finding a minimum.", "tags": ["search", "grover", "optimisation"]},
    "hamiltonian-phase-estimation": {"demonstrates": "Measuring the energy spectrum of a Hamiltonian.", "tags": ["qpe", "hamiltonian", "chemistry"]},
    "thermal-partition-function": {"demonstrates": "Computing a thermal property with amplitude estimation.", "tags": ["hamiltonian", "simulation", "amplitude-estimation"]},
    "bayesian-network": {"demonstrates": "Probabilistic inference by sampling a Bayesian network.", "tags": ["inference", "sampling"]},
    "adiabatic-ising": {"demonstrates": "Adiabatic evolution to the ground state of an optimisation problem.", "tags": ["optimisation", "adiabatic", "ising"]},
    "circuit-assertions": {"demonstrates": "Testing a circuit with probability and expectation assertions.", "tags": ["testing", "state"]},
    "qdrift-evolution": {"demonstrates": "Randomised Hamiltonian simulation (qDRIFT).", "tags": ["hamiltonian", "simulation"]},
    "commuting-evolution": {"demonstrates": "Exact time evolution of a Hamiltonian whose terms commute.", "tags": ["hamiltonian", "simulation"]},
}
VERSION = {t: "1.0.0" for t in META} | {"mp-heater-placement": "1.1.0"}  # 1.1.0: the picks are simulated again with frames


def derived(template: str, doc: dict[str, Any]) -> dict[str, Any]:
    """qubits from the built graph; backends from the acceptance tests."""
    from qstudio_build import get_build_factory

    from qstudio_api.main import datasets

    graph = doc["graph"]
    uses_data = any(n.get("type") == "dataset" for n in graph.get("nodes", []))
    ir, errors, _ = get_build_factory().check(datasets.resolve_graph("local", graph))
    if ir is None:
        raise SystemExit(f"{template}: does not build: {[e.message for e in errors]}")
    widths = [int(s["num_qubits"]) for s in ir.stages if isinstance(s.get("num_qubits"), int)]

    def walk(g: dict[str, Any]) -> None:
        for n in g.get("nodes", []):
            p = n.get("params") or {}
            if isinstance(p.get("n"), int) and not isinstance(p.get("n"), bool):
                widths.append(p["n"])
            if isinstance(p.get("graph"), dict):
                walk(p["graph"])

    walk(graph)
    physics = bool(graph.get("nodes")) and all(n.get("type") in PHYSICS_NODES for n in graph["nodes"])
    placement = not physics and bool(graph.get("nodes")) and all(n.get("type") in PLACEMENT_NODES for n in graph["nodes"])
    if placement:
        backends: list[str] = ["menos"]  # tests/unit/test_classical_sweep.py and the slow flagship test run it on MENOS
    elif physics:
        backends = []  # classical, in-process: no quantum backend is involved ("any")
    else:
        backends = DATASET_BACKENDS if uses_data else [b for b in CIRCUIT_BACKENDS if (template, b) not in REFUSED]
    return {"qubits": max(widths) if widths else None, "backends": backends}


def expected(path: Path) -> dict[str, Any]:
    template = path.name.removesuffix(".qstudio.json")
    if template not in META:
        raise SystemExit(f"{template}: add it to META in {Path(__file__).name}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {"id": template, "version": VERSION[template], **META[template], **derived(template, doc)}


def with_meta(text: str, meta: dict[str, Any]) -> str:
    """The file with its metadata lines after the description (the rest kept byte for byte)."""
    lines = [ln for ln in text.splitlines(keepends=True) if not any(ln.startswith(f'  "{k}": ') for k in meta)]
    at = next(i for i, ln in enumerate(lines) if ln.startswith('  "description": '))
    block = [f'  "{k}": {json.dumps(v, ensure_ascii=False)},\n' for k, v in meta.items()]
    return "".join(lines[: at + 1] + block + lines[at + 1 :])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = ap.parse_args()
    paths = sorted(DIR.glob("*.qstudio.json"))
    stale = []
    for path in paths:
        meta = expected(path)
        doc = json.loads(path.read_text(encoding="utf-8"))
        if any(doc.get(k) != v for k, v in meta.items()):
            stale.append(path)
            if args.write:
                text = with_meta(path.read_text(encoding="utf-8"), meta)
                assert {k: json.loads(text)[k] for k in meta} == meta
                path.write_text(text, encoding="utf-8")
    if args.check and stale:
        print("stale:", ", ".join(p.name for p in stale), "\nrun: uv run python scripts/template_metadata.py --write")
        return 1
    print(f"wrote {len(stale)}" if args.write else f"current: {len(paths)}")
    return 0


if __name__ == "__main__":
    # Sample datasets resolve in a throwaway workspace, never the user's.
    tmp = tempfile.mkdtemp(prefix="qstudio-templates-")
    os.environ.setdefault("QSTUDIO_DB", str(Path(tmp) / "runs.db"))
    os.environ.setdefault("QSTUDIO_OBJECTS_DIR", str(Path(tmp) / "objects"))
    os.environ.setdefault("QSTUDIO_SEED_CATALOG", "off")
    os.environ.setdefault("QSTUDIO_BATTERIES", "off")
    sys.exit(main())
