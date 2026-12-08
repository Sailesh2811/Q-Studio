"""Generate the original Qaulium AI datasets (CC BY 4.0) of the marketplace (Phase 2.2 D3).

Every dataset here is computed, not downloaded: a fixed configuration and fixed seeds, run on the
simulators and solvers this repository ships, written as CSV with a fixed number of decimals so the
bytes are the same on every run. Each row carries its exact reference beside the computed value:

* ``h2-vqe-energy-curve``: VQE on PennyLane's ``default.qubit`` vs exact diagonalisation, H₂/STO-3G
  Hamiltonians from ``qml.qchem`` (built-in Hartree–Fock; no pyscf or openfermion).
* ``qaoa-maxcut-benchmark``: QAOA (exact statevector) on random and structured graphs of 6–12 nodes,
  optima by brute force, and the analytic p = 1 expectation (Wang, Hadfield, Jiang, Rieffel 2018).
* ``grover-success-sweep``, ``qpe-precision-sweep``, ``amplitude-estimation-sweep``: Qiskit circuits,
  exact statevector probabilities, vs the analytic laws (sin²((2k+1)θ); the Fejér kernel).
* ``quantum-kernel-gram``: fidelity-kernel Gram matrices of two hosted seeds (Iris, Banknote) with
  the Studio's own angle and ZZ feature maps, vs a closed form (angle) and Qiskit's ``zz_feature_map``.
* ``multiphysics-coarse-benchmarks``: the Phase 2.0 solvers on the coarse grids of the frozen
  verification study (``qstudio_physics.verification.COARSE_CHECKS``), with the literature references.

    uv run python scripts/generate_qaulium_datasets.py                 # (re)write every dataset and card
    uv run python scripts/generate_qaulium_datasets.py --check         # rerun; the bytes match the cards
    uv run python scripts/generate_qaulium_datasets.py --only grover-success-sweep

``--check`` is what the reproduction tests run (tests/unit/test_marketplace_datasets.py).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
import math
import platform
import sys
from collections.abc import Callable
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ROOT / "templates" / "datasets"
#: Bump when a generator's output changes on purpose (recorded on the card as the dataset's version).
GENERATOR_VERSION = "1"

Rows = list[list[str]]


def f(x: float, decimals: int = 9) -> str:
    """A float with a fixed number of decimals (round-off below it never reaches the bytes); no "-0"."""
    v = round(float(x), decimals) + 0.0
    return f"{v:.{decimals}f}"


def csv_bytes(header: list[str], rows: Rows) -> bytes:
    out = io.StringIO()
    out.write(",".join(header) + "\n")
    for r in rows:
        if any("," in c or '"' in c or "\n" in c for c in r):
            raise ValueError(f"a cell needs quoting: {r}")
        out.write(",".join(r) + "\n")
    return out.getvalue().encode()


def versions(*packages: str) -> dict[str, str]:
    out = {"python": platform.python_version()}
    for p in packages:
        out[p] = metadata.version(p)
    return out


# -- 1. H2 VQE energy curve ---------------------------------------------------------------------------------

H2_BONDS_ANGSTROM = (0.5, 0.6, 0.7, 0.7414, 0.8, 0.9, 1.0, 1.2, 1.5, 2.0, 2.5)


def h2_vqe(reduced: bool = False) -> dict[str, Any]:
    import pennylane as qml
    from pennylane import qchem
    from scipy.optimize import minimize_scalar

    bonds = H2_BONDS_ANGSTROM[::5] if reduced else H2_BONDS_ANGSTROM
    rows: Rows = []
    hams: list[dict[str, Any]] = []
    for r in bonds:
        mol = qchem.Molecule(["H", "H"], np.array([0.0, 0.0, -r / 2, 0.0, 0.0, r / 2]), unit="angstrom", basis_name="sto-3g")
        H, n = qchem.molecular_hamiltonian(mol)
        coeffs, ops = H.terms()
        mat = qml.matrix(H, wire_order=range(n))
        exact = float(np.linalg.eigvalsh(mat)[0])
        hf = qchem.hf_state(2, n)
        dev = qml.device("default.qubit", wires=n)

        @qml.qnode(dev)
        def energy(theta: float, H: Any = H, hf: Any = hf) -> Any:
            qml.BasisState(hf, wires=range(n))
            qml.DoubleExcitation(theta, wires=[0, 1, 2, 3])
            return qml.expval(H)

        e_hf = float(energy(0.0))
        opt = minimize_scalar(lambda t: float(energy(t)), bounds=(-math.pi / 2, math.pi / 2), method="bounded", options={"xatol": 1e-10})
        e_vqe = float(opt.fun)
        rows.append([f(r, 4), str(n), str(len(coeffs)), f(e_hf), f(e_vqe), f(exact), f(e_vqe - exact), f(opt.x, 6), str(int(opt.nfev))])
        terms = sorted(([f(c, 10), _pauli(op, n)] for c, op in zip(coeffs, ops, strict=True)), key=lambda t: t[1])
        hams.append({"bond_length_angstrom": round(r, 4), "n_qubits": n, "terms": [{"pauli": p, "coefficient": float(c)} for c, p in terms]})
    header = ["bond_length_angstrom", "n_qubits", "n_terms", "e_hartree_fock", "e_vqe", "e_exact", "vqe_minus_exact", "theta", "energy_evaluations"]
    supplement = (json.dumps({"basis": "sto-3g", "units": "hartree", "mapping": "jordan_wigner", "hamiltonians": hams}, indent=1, sort_keys=True) + "\n").encode()
    return {"data": csv_bytes(header, rows), "files": {"hamiltonians.json": supplement}, "versions": versions("pennylane", "numpy", "scipy"), "config": {"bond_lengths_angstrom": list(bonds), "basis": "sto-3g", "ansatz": "Hartree-Fock state + DoubleExcitation(theta) on wires 0-3", "optimizer": "scipy minimize_scalar (bounded, xatol 1e-10) on [-pi/2, pi/2]", "device": "default.qubit (exact expectation)", "exact": "numpy.linalg.eigvalsh of the 16x16 qubit Hamiltonian"}}


def _pauli(op: Any, n: int) -> str:
    """'IXYZ'-style string over wires 0..n-1 (wire 0 first)."""
    import pennylane as qml

    word = qml.pauli.pauli_word_to_string(op, wire_map={i: i for i in range(n)})
    return str(word)


# -- 2. QAOA MaxCut ------------------------------------------------------------------------------------------


def _ring(n: int) -> list[tuple[int, int]]:
    return [(i, (i + 1) % n) for i in range(n)]


def _complete(n: int) -> list[tuple[int, int]]:
    return list(itertools.combinations(range(n), 2))


def _grid(rows: int, cols: int) -> list[tuple[int, int]]:
    e = []
    for r in range(rows):
        for c in range(cols):
            v = r * cols + c
            if c + 1 < cols:
                e.append((v, v + 1))
            if r + 1 < rows:
                e.append((v, v + cols))
    return e


def _petersen() -> list[tuple[int, int]]:
    outer = [(i, (i + 1) % 5) for i in range(5)]
    spokes = [(i, i + 5) for i in range(5)]
    inner = [(5 + i, 5 + (i + 2) % 5) for i in range(5)]
    return outer + spokes + inner


def _random(n: int, p: float, seed: int) -> list[tuple[int, int]]:
    rng = np.random.default_rng(seed)
    pairs = list(itertools.combinations(range(n), 2))
    draws = rng.random(len(pairs))
    edges = [e for e, u in zip(pairs, draws, strict=True) if u < p]
    # Keep it connected and non-trivial: add a ring edge to any isolated vertex.
    deg = np.zeros(n, int)
    for a, b in edges:
        deg[a] += 1
        deg[b] += 1
    for v in range(n):
        if deg[v] == 0:
            edges.append((min(v, (v + 1) % n), max(v, (v + 1) % n)))
    return sorted(set(edges))


QAOA_GRAPHS: list[tuple[str, str, int, Callable[[], list[tuple[int, int]]], int | None]] = [
    ("ring-6", "ring", 6, lambda: _ring(6), None),
    ("ring-8", "ring", 8, lambda: _ring(8), None),
    ("ring-12", "ring", 12, lambda: _ring(12), None),
    ("complete-6", "complete", 6, lambda: _complete(6), None),
    ("grid-3x4", "grid", 12, lambda: _grid(3, 4), None),
    ("petersen-10", "petersen", 10, _petersen, None),
    ("random-6-s11", "erdos-renyi p=0.5", 6, lambda: _random(6, 0.5, 11), 11),
    ("random-8-s12", "erdos-renyi p=0.5", 8, lambda: _random(8, 0.5, 12), 12),
    ("random-10-s13", "erdos-renyi p=0.5", 10, lambda: _random(10, 0.5, 13), 13),
    ("random-12-s14", "erdos-renyi p=0.5", 12, lambda: _random(12, 0.5, 14), 14),
]
QAOA_DEPTHS = (1, 2, 3)


def cut_values(n: int, edges: list[tuple[int, int]]) -> np.ndarray:
    """Cut size of every bitstring z (bit q of the index is vertex q)."""
    idx = np.arange(2**n)
    bits = (idx[:, None] >> np.arange(n)) & 1
    c = np.zeros(2**n)
    for a, b in edges:
        c += bits[:, a] ^ bits[:, b]
    return c


def qaoa_state(n: int, cost: np.ndarray, gammas: np.ndarray, betas: np.ndarray) -> np.ndarray:
    psi = np.full(2**n, 2 ** (-n / 2), dtype=complex)
    for g, b in zip(gammas, betas, strict=True):
        psi = psi * np.exp(-1j * g * cost)
        c, s = math.cos(b), -1j * math.sin(b)
        t = psi.reshape([2] * n)  # axis k is bit n-1-k of the index
        for ax in range(n):
            t0 = np.take(t, 0, axis=ax)
            t1 = np.take(t, 1, axis=ax)
            t = np.stack([c * t0 + s * t1, s * t0 + c * t1], axis=ax)
        psi = t.reshape(-1)
    return psi


def qaoa_expectation(n: int, cost: np.ndarray, params: np.ndarray) -> float:
    p = len(params) // 2
    psi = qaoa_state(n, cost, params[:p], params[p:])
    return float(np.real(np.vdot(psi, cost * psi)))


def analytic_p1(n: int, edges: list[tuple[int, int]], gamma: float, beta: float) -> float:
    """<C> at p = 1 for an unweighted graph (Wang, Hadfield, Jiang, Rieffel, PRA 97, 022304 (2018), Thm 1)."""
    nbr = [set() for _ in range(n)]
    for a, b in edges:
        nbr[a].add(b)
        nbr[b].add(a)
    total = 0.0
    for u, v in edges:
        d, e = len(nbr[u]) - 1, len(nbr[v]) - 1
        lam = len(nbr[u] & nbr[v])
        cg = math.cos(gamma)
        term = 0.5 + 0.25 * math.sin(4 * beta) * math.sin(gamma) * (cg**d + cg**e)
        term -= 0.25 * math.sin(2 * beta) ** 2 * cg ** (d + e - 2 * lam) * (1 - math.cos(2 * gamma) ** lam)
        total += term
    return total


def optimise_qaoa(n: int, cost: np.ndarray, p: int, previous: np.ndarray | None) -> np.ndarray:
    from scipy.optimize import minimize

    neg = lambda x: -qaoa_expectation(n, cost, x)  # noqa: E731
    if p == 1:
        # A 41 x 41 grid over gamma in (0, pi), beta in (0, pi/2), then a local refinement.
        grid = [(g, b) for g in np.linspace(0.02, math.pi - 0.02, 41) for b in np.linspace(0.02, math.pi / 2 - 0.02, 41)]
        start = np.array(max(grid, key=lambda gb: qaoa_expectation(n, cost, np.array(gb))))
    else:
        # INTERP (Zhou, Wang, Choi, Pichler, Lukin, PRX 10, 021067 (2020)): p - 1 optimum interpolated to p.
        assert previous is not None
        q = p - 1
        g0, b0 = previous[:q], previous[q:]

        def interp(v: np.ndarray) -> np.ndarray:
            out = np.zeros(p)
            for i in range(p):
                lo = v[i - 1] if i - 1 >= 0 else 0.0
                hi = v[i] if i < q else 0.0
                out[i] = (i / q) * lo + ((q - i) / q) * hi
            return out

        start = np.concatenate([interp(g0), interp(b0)])
    res = minimize(neg, start, method="L-BFGS-B", options={"maxiter": 2000, "ftol": 1e-15, "gtol": 1e-10})
    return np.asarray(res.x)


def qaoa_maxcut(reduced: bool = False) -> dict[str, Any]:
    graphs = [g for g in QAOA_GRAPHS if g[2] <= 8] if reduced else QAOA_GRAPHS
    depths = QAOA_DEPTHS[:2] if reduced else QAOA_DEPTHS
    rows: Rows = []
    for gid, family, n, make, seed in graphs:
        edges = make()
        cost = cut_values(n, edges)
        best = float(cost.max())
        optimal = cost == best
        prev = None
        for p in depths:
            x = optimise_qaoa(n, cost, p, prev)
            prev = x
            psi = qaoa_state(n, cost, x[:p], x[p:])
            probs = np.abs(psi) ** 2
            ev = float(np.dot(probs, cost))
            ana = analytic_p1(n, edges, x[0], x[1]) if p == 1 else None
            rows.append([
                gid, family, str(n), str(len(edges)), "" if seed is None else str(seed), str(p),
                str(int(best)), str(int(optimal.sum())), f(ev, 6), f(ev / best, 6), f(float(probs[optimal].sum()), 6),
                "" if ana is None else f(ana, 6), " ".join(f(v, 4) for v in x[:p]), " ".join(f(v, 4) for v in x[p:]),
                " ".join(f"{a}-{b}" for a, b in edges),
            ])  # fmt: skip
    header = ["graph", "family", "n_qubits", "n_edges", "graph_seed", "p", "max_cut", "optimal_solutions", "qaoa_expected_cut", "approximation_ratio", "p_optimal", "analytic_p1_expected_cut", "gammas", "betas", "edges"]
    return {"data": csv_bytes(header, rows), "versions": versions("numpy", "scipy"), "config": {"graphs": [g[0] for g in graphs], "depths": list(depths), "simulator": "exact statevector (numpy), cost diagonal, mixer exp(-i beta X) per qubit", "optimizer": "p=1: 41x41 grid then L-BFGS-B; p>1: INTERP initialisation then L-BFGS-B", "optimum": "brute force over all 2^n cuts"}}


# -- 3. algorithm sweeps (Qiskit circuits, exact statevectors) ------------------------------------------------


def _grover_circuit(n: int, marked: int, k: int) -> Any:
    from qiskit import QuantumCircuit

    qc = QuantumCircuit(n)
    qc.h(range(n))

    def phase_on(state: int) -> None:
        zeros = [q for q in range(n) if not (state >> q) & 1]
        if zeros:
            qc.x(zeros)
        qc.h(n - 1)
        qc.mcx(list(range(n - 1)), n - 1)
        qc.h(n - 1)
        if zeros:
            qc.x(zeros)

    for _ in range(k):
        phase_on(marked)  # oracle: -1 on the marked state
        qc.h(range(n))
        phase_on(0)  # diffuser: 2|s><s| - I up to a global phase
        qc.h(range(n))
    return qc


def grover_sweep(reduced: bool = False) -> dict[str, Any]:
    from qiskit.quantum_info import Statevector

    rng = np.random.default_rng(2026)
    rows: Rows = []
    for n in range(2, 5 if reduced else 8):
        N = 2**n
        marked = int(rng.integers(N))
        theta = math.asin(1 / math.sqrt(N))
        k_opt = math.floor(math.pi / (4 * theta))
        for k in range(0, 2 * k_opt + 2):
            p = float(Statevector(_grover_circuit(n, marked, k)).probabilities()[marked])
            exact = math.sin((2 * k + 1) * theta) ** 2
            rows.append([str(n), str(marked), str(k), str(k_opt), f(p), f(exact), f(p - exact)])
    header = ["n_qubits", "marked", "iterations", "optimal_iterations", "success_probability", "analytic_sin2", "difference"]
    return {"data": csv_bytes(header, rows), "versions": versions("qiskit", "numpy"), "config": {"qubits": list(range(2, 5 if reduced else 8)), "marked_seed": 2026, "iterations": "0 .. 2*floor(pi/(4 theta)) + 1", "simulator": "qiskit.quantum_info.Statevector"}}


def _qpe_probs(t: int, controlled_power: Callable[[Any, int, int], None], target_prep: Callable[[Any, int], None], target_qubits: int) -> np.ndarray:
    from qiskit import QuantumCircuit
    from qiskit.circuit.library import QFTGate
    from qiskit.quantum_info import Statevector

    qc = QuantumCircuit(t + target_qubits)
    target_prep(qc, t)
    qc.h(range(t))
    for j in range(t):
        controlled_power(qc, j, t)  # control ancilla j, power 2^j
    qc.append(QFTGate(t).inverse(), range(t))
    return np.asarray(Statevector(qc).probabilities(list(range(t))))


def fejer(M: int, delta: float) -> float:
    """|(1/M) Σ_k e^{2πi k δ}|² = sin²(πMδ) / (M² sin²(πδ)) (1 at integer δ)."""
    s = math.sin(math.pi * delta)
    if abs(s) < 1e-15:
        return 1.0
    return math.sin(math.pi * M * delta) ** 2 / (M * M * s * s)


QPE_PHASES = (0.8125, 0.1, 1 / 3, 0.7)


def qpe_sweep(reduced: bool = False) -> dict[str, Any]:
    rows: Rows = []
    tmax = 5 if reduced else 9
    for phi in QPE_PHASES[:2] if reduced else QPE_PHASES:

        def cpow(qc: Any, j: int, t: int, phi: float = phi) -> None:
            qc.cp(2 * math.pi * phi * 2**j, j, t)

        for t in range(1, tmax):
            M = 2**t
            probs = _qpe_probs(t, cpow, lambda qc, t: qc.x(t), 1)
            y = int(np.argmax(probs))
            est = y / M
            err = min(abs(est - phi), 1 - abs(est - phi))
            p_within = sum(probs[v] for v in range(M) if min(abs(v / M - phi), 1 - abs(v / M - phi)) <= 1 / M + 1e-12)
            rows.append([f(phi, 12), str(t), str(t + 1), str(y), f(est, 12), f(err), f(1 / (2 * M)), f(probs[y]), f(fejer(M, y / M - phi)), f(p_within), f(8 / math.pi**2)])
    header = ["phase", "ancillas", "n_qubits", "most_likely_outcome", "estimate", "abs_error", "half_resolution", "p_most_likely", "analytic_p_most_likely", "p_within_one_step", "bound_8_over_pi2"]
    return {"data": csv_bytes(header, rows), "versions": versions("qiskit", "numpy"), "config": {"phases": list(QPE_PHASES[:2] if reduced else QPE_PHASES), "ancillas": list(range(1, tmax)), "unitary": "P(2 pi phase) on |1>", "simulator": "qiskit.quantum_info.Statevector", "inverse_qft": "qiskit.circuit.library.QFTGate(t).inverse()"}}


AE_AMPLITUDES = (0.1, 0.3, 0.5, 0.85)


def amplitude_estimation_sweep(reduced: bool = False) -> dict[str, Any]:
    from qiskit.circuit.library import UnitaryGate

    rows: Rows = []
    mmax = 5 if reduced else 9
    for a in AE_AMPLITUDES[:2] if reduced else AE_AMPLITUDES:
        th = math.asin(math.sqrt(a))
        A = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])  # RY(2θ): A|0> = cos θ|0> + sin θ|1>
        S0 = np.diag([-1.0, 1.0])  # I - 2|0><0|
        Schi = np.diag([1.0, -1.0])  # -1 on the good state |1>
        Q = -A @ S0 @ A.T @ Schi  # Brassard–Høyer–Mosca–Tapp: eigenphases ±2θ

        def cpow(qc: Any, j: int, t: int, Q: np.ndarray = Q) -> None:
            qc.append(UnitaryGate(np.linalg.matrix_power(Q, 2**j)).control(1), [j, t])

        def prep(qc: Any, t: int, th: float = th) -> None:
            qc.ry(2 * th, t)

        for m in range(1, mmax):
            M = 2**m
            probs = _qpe_probs(m, cpow, prep, 1)
            y = int(np.argmax(probs))
            a_est = math.sin(math.pi * y / M) ** 2
            analytic = 0.5 * (fejer(M, y / M - th / math.pi) + fejer(M, y / M + th / math.pi))
            bound = 2 * math.pi * math.sqrt(a * (1 - a)) / M + math.pi**2 / M**2
            rows.append([f(a, 6), str(m), str(m + 1), str(M - 1), str(y), f(a_est), f(abs(a_est - a)), f(bound), f(probs[y]), f(analytic)])
    header = ["amplitude", "evaluation_qubits", "n_qubits", "oracle_calls", "most_likely_outcome", "estimate", "abs_error", "error_bound", "p_most_likely", "analytic_p_most_likely"]
    return {"data": csv_bytes(header, rows), "versions": versions("qiskit", "numpy"), "config": {"amplitudes": list(AE_AMPLITUDES[:2] if reduced else AE_AMPLITUDES), "evaluation_qubits": list(range(1, mmax)), "algorithm": "canonical (QPE-based) amplitude estimation, Brassard et al. 2002; oracle calls = 2^m - 1 applications of Q", "simulator": "qiskit.quantum_info.Statevector"}}


# -- 4. quantum-kernel Gram matrices -------------------------------------------------------------------------

KERNEL_SETS = (("iris", "species", 5), ("banknote-authentication", "class", 34))


def _hosted_table(seed: str) -> tuple[list[str], list[list[str]]]:
    import csv

    text = (SEEDS / seed / "data.csv").read_text(encoding="utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0], rows[1:]


def kernel_gram(reduced: bool = False) -> dict[str, Any]:
    from qiskit.circuit.library import zz_feature_map
    from qiskit.quantum_info import Statevector
    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_exec.aer import bind
    from qstudio_nodes.library.qml import angle_map, feature_bindings, zz_map

    rows: Rows = []
    used: dict[str, Any] = {}
    for seed, label, stride in KERNEL_SETS:
        header, data = _hosted_table(seed)
        li = header.index(label)
        feats = [i for i in range(len(header)) if i != li]
        X = np.array([[float(r[i]) for i in feats] for r in data])
        lo, hi = X.min(axis=0), X.max(axis=0)
        Xs = (X - lo) / (hi - lo) * math.pi  # min-max over the whole seed to [0, π]
        pick = list(range(0, len(data), stride))[: 8 if reduced else None]
        used[seed] = {"rows": pick, "features": [header[i] for i in feats], "scaling": "min-max over the whole seed to [0, pi]"}
        n = len(feats)
        maps = {
            "angle_ry": (angle_map(n, "ry", 1.0), None),
            "zz_reps2_full": (zz_map(n, 2, "full", 2.0), zz_feature_map(n, reps=2, entanglement="full")),
        }
        for name, (frag, ref) in maps.items():
            qc, _ = fragment_to_circuit(frag)
            V = np.array([Statevector(bind(qc, feature_bindings(frag, Xs[i]))).data for i in pick])
            K = np.abs(V.conj() @ V.T) ** 2
            if ref is not None:
                R = np.array([Statevector(ref.assign_parameters(Xs[i])).data for i in pick])
                Kref = np.abs(R.conj() @ R.T) ** 2
            else:
                # RY angle map: |<φ(x)|φ(y)>|² = Π cos²((x_q − y_q)/2).
                Kref = np.array([[np.prod(np.cos((Xs[i] - Xs[j]) / 2) ** 2) for j in pick] for i in pick])
            for a in range(len(pick)):
                for b in range(a, len(pick)):
                    rows.append([seed, name, str(n), str(pick[a]), str(pick[b]), data[pick[a]][li], data[pick[b]][li], f(K[a, b]), f(Kref[a, b]), f(K[a, b] - Kref[a, b])])
    header = ["dataset", "feature_map", "n_qubits", "row_i", "row_j", "label_i", "label_j", "kernel", "reference_kernel", "difference"]
    return {"data": csv_bytes(header, rows), "versions": versions("qiskit", "numpy"), "config": {"sets": used, "feature_maps": {"angle_ry": "qstudio_nodes angle_map(n, 'ry', scale 1)", "zz_reps2_full": "qstudio_nodes zz_map(n, reps 2, full, alpha 2)"}, "kernel": "|<phi(x_i)|phi(x_j)>|^2 from exact statevectors (upper triangle with the diagonal)", "references": {"angle_ry": "closed form prod cos^2((x-y)/2)", "zz_reps2_full": "qiskit.circuit.library.zz_feature_map(n, reps=2, entanglement='full')"}}}


# -- 5. multiphysics coarse-grid benchmarks -------------------------------------------------------------------


def multiphysics(reduced: bool = False) -> dict[str, Any]:
    from qstudio_physics.cases import parse_case, run_level
    from qstudio_physics.limits import load_limits
    from qstudio_physics.verification import COARSE_CHECKS
    from qstudio_physics.version import SOLVER_VERSION

    rows: Rows = []
    studies = sorted(COARSE_CHECKS)[:1] if reduced else sorted(COARSE_CHECKS)
    for study in studies:
        spec = COARSE_CHECKS[study]
        run = run_level(parse_case(spec["case"]), limits=load_limits())
        got = _flat_metrics(run.metrics)
        case = spec["case"]
        for name, (frozen, target, tol) in spec["values"].items():
            v = got[name]
            rows.append([study, str(case["case"]), str(case["n"]), name, f(v, 8), f(frozen, 8), f(target, 8), f(tol, 8), f(abs(v - target), 8), "true" if abs(v - target) <= tol else "false"])
    header = ["study", "case", "grid_n", "quantity", "value", "frozen_study_value", "reference", "tolerance", "abs_error", "within_tolerance"]
    return {"data": csv_bytes(header, rows), "versions": {**versions("numpy"), "qstudio_physics_solver": str(SOLVER_VERSION)}, "config": {"studies": studies, "cases": {s: COARSE_CHECKS[s]["case"] for s in studies}, "source": "qstudio_physics.verification.COARSE_CHECKS (docs/multiphysics/VERIFICATION.md, M3 benchmarks)"}}


def _flat_metrics(m: dict[str, Any]) -> dict[str, float]:
    out = {k: v[0] if isinstance(v, (list, tuple)) else v for k, v in (m.get("scalars") or {}).items()}
    for prof in ("u_centreline", "v_centreline"):
        if prof in m:
            for pt, v in zip(m[prof]["points"], m[prof]["values"], strict=True):
                out[f"{prof}@{pt:g}"] = v
    return out


GENERATORS: dict[str, Callable[..., dict[str, Any]]] = {
    "h2-vqe-energy-curve": h2_vqe,
    "qaoa-maxcut-benchmark": qaoa_maxcut,
    "grover-success-sweep": grover_sweep,
    "qpe-precision-sweep": qpe_sweep,
    "amplitude-estimation-sweep": amplitude_estimation_sweep,
    "quantum-kernel-gram": kernel_gram,
    "multiphysics-coarse-benchmarks": multiphysics,
}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def generate(dataset: str, reduced: bool = False) -> dict[str, Any]:
    """Run one generator; its files (data.csv first) as bytes, with their sha256."""
    out = GENERATORS[dataset](reduced=reduced)
    files = {"data.csv": out["data"], **out.get("files", {})}
    return {"files": files, "sha256": {k: sha(v) for k, v in files.items()}, "versions": out["versions"], "config": out["config"]}


def write(dataset: str) -> dict[str, Any]:
    """Write the full dataset and update its card (files, checksums, lineage, reduced-run checksum)."""
    res = generate(dataset)
    reduced = generate(dataset, reduced=True)
    folder = SEEDS / dataset
    card = json.loads((folder / "card.json").read_text(encoding="utf-8"))
    for name, data in res["files"].items():
        (folder / name).write_bytes(data)
    card["sha256"] = res["sha256"]["data.csv"]
    card["files"] = [{"path": k, "role": "data" if k == "data.csv" else "supplement", "sha256": res["sha256"][k], "bytes": len(v)} for k, v in res["files"].items()] + [x for x in card.get("files", []) if x.get("role") == "license"]
    card["generator"] = {
        "script": "scripts/generate_qaulium_datasets.py",
        "function": GENERATORS[dataset].__name__,
        "generator_version": GENERATOR_VERSION,
        "config": res["config"],
        "versions": res["versions"],
        "reproduce": f"uv run python scripts/generate_qaulium_datasets.py --check --only {dataset}",
        "reduced_sha256": reduced["sha256"],
    }
    (folder / "card.json").write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # Schema, qubits and the files' checksums, by the same rules as every hosted seed.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fetch_seed_datasets import complete_card

    complete_card(dataset)
    return res


def check(dataset: str, reduced: bool = False) -> list[str]:
    """Rerun a generator; the differences from the card's recorded checksums (empty: byte-for-byte equal)."""
    card = json.loads((SEEDS / dataset / "card.json").read_text(encoding="utf-8"))
    res = generate(dataset, reduced=reduced)
    want = card["generator"]["reduced_sha256"] if reduced else {x["path"]: x["sha256"] for x in card["files"] if x.get("role") != "license"}
    return [f"{dataset}/{k}: {res['sha256'].get(k)} != {v}" for k, v in want.items() if res["sha256"].get(k) != v]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="rerun and compare with the cards' checksums")
    ap.add_argument("--reduced", action="store_true", help="with --check: the reduced configuration")
    ap.add_argument("--only", action="append", choices=sorted(GENERATORS))
    args = ap.parse_args(argv)
    bad = 0
    for ds in args.only or list(GENERATORS):
        if args.check:
            diff = check(ds, args.reduced)
            print(f"{ds}: {'reproduced byte for byte' if not diff else 'DIFFERS ' + '; '.join(diff)}")
            bad += bool(diff)
        else:
            res = write(ds)
            print(f"{ds}: {res['sha256']['data.csv'][:12]} ({len(res['files']['data.csv'])} bytes)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
