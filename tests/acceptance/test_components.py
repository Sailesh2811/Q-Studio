"""Phase 2.2 Part C: the checks that earn a component its "Verified" mark (docs/components/CATALOG.md).

``COMPONENT_CHECKS`` maps each manifest's ``provenance.check`` to a test against an analytic result, an exact
simulation or a reference implementation, with the tolerance the manifest states. With
``COMPONENT_VERIFICATION_OUT`` set (CI), the run writes which components passed, keyed by component id with the
sha256 of the manifest that passed; the UI shows the mark only for that exact manifest.

Every check runs real circuits through Studio's own pipeline (``run_graph``) or compares a node's circuit as an
operator; nothing is mocked.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from itertools import product
from typing import Any

import numpy as np
import pytest

from qstudio_exec import RunConfig, run_graph
from qstudio_nodes import default_registry

pytestmark = pytest.mark.slow


def run_node(node_type: str, params: dict[str, Any], backend: str = "aer_shots", shots: int = 2000, seed: int = 7) -> dict[str, Any]:
    g = {"nodes": [{"id": "a", "type": node_type, "params": params}], "edges": []}
    run = run_graph(g, RunConfig(backends=[backend], conditions={backend: {"shots": shots, "seed": seed}}))
    return {r["port"]: r["value"] for r in run["results"] if r["node"] == "a"}


def fragment_operator(node_type: str, params: dict[str, Any], widths: dict[str, int] | None = None) -> np.ndarray:
    """The node's circuit as a unitary matrix (Qiskit's qubit order)."""
    from qiskit.quantum_info import Operator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.base import ExpandContext

    impl = default_registry().get(node_type)
    full = {**impl.manifest.defaults(), **params}
    ctx = ExpandContext(node_id="a", params=full, widths=widths or {}, operands={}, inputs={})
    qc, _ = fragment_to_circuit(impl.expand(ctx))
    return np.asarray(Operator(qc).data)


# -- the checks ---------------------------------------------------------------------------------------------


def simon_recovers_mask() -> None:
    for n in range(2, 6):
        for mask in {"1" * n, "1" + "0" * (n - 1), "0" * (n - 1) + "1", format(random.Random(n).randrange(1, 2**n), f"0{n}b")}:
            out = run_node("simon", {"n": n, "mask": mask}, shots=400)
            assert out["mask"]["mask"] == mask, (n, mask, out["mask"])


def quantum_counting_matches_brute_force() -> None:
    rng = random.Random(3)
    n = 3  # t = 6 resolves every count 1..3 of N = 8 to the nearest integer (and keeps the circuit small)
    for m in (1, 2, 3):
        marked = sorted({format(rng.randrange(2**n), f"0{n}b") for _ in range(40)})[:m]
        out = run_node("quantum_counting", {"n": n, "t": 6, "marked": marked}, shots=1000)
        assert out["count"]["rounded"] == len(marked), (marked, out["count"])


def teleportation_fidelity_one() -> None:
    for theta, phi in [(0.0, 0.0), (math.pi, 0.0), (1.1, 0.7), (2.3, -1.9), (math.pi / 2, math.pi / 4)]:
        out = run_node("teleportation", {"theta": theta, "phi": phi}, shots=1000)
        assert out["fidelity"]["fidelity"] == 1.0, (theta, phi, out)


def superdense_decodes_all_messages() -> None:
    for msg in ("00", "01", "10", "11"):
        out = run_node("superdense_coding", {"message": msg}, shots=500)
        assert set(out["counts"]) == {out["counts"] and next(iter(out["counts"]))} and out["decoded"]["correct"], (msg, out)


def entanglement_swapping_bell_fidelity_one() -> None:
    for seed in (1, 2, 3):
        out = run_node("entanglement_swapping", {}, shots=1000, seed=seed)
        assert out["fidelity"]["fidelity"] == 1.0, out


def _product_state(pairs: list[list[float]]) -> np.ndarray:
    v = np.array([1.0 + 0j])
    for theta, phi in pairs:  # Ry(theta) then Rz(phi) on |0>
        q = np.array([math.cos(theta / 2) * np.exp(-1j * phi / 2), math.sin(theta / 2) * np.exp(1j * phi / 2)])
        v = np.kron(q, v)
    return v


def swap_test_matches_analytic_overlap() -> None:
    rng = random.Random(5)
    for k in (1, 2):
        a = [[rng.uniform(0, math.pi), rng.uniform(-math.pi, math.pi)] for _ in range(k)]
        b = [[rng.uniform(0, math.pi), rng.uniform(-math.pi, math.pi)] for _ in range(k)]
        exact = abs(np.vdot(_product_state(a), _product_state(b))) ** 2
        out = run_node("swap_test", {"k": k, "a": a, "b": b}, shots=20000)["overlap"]
        assert abs(out["overlap"] - exact) <= 4 * out["stderr"] + 1e-9, (k, exact, out)


def ghz_exact_state() -> None:
    for n in (2, 3, 5):
        u = fragment_operator("ghz", {"n": n}, {"in": n, "out": n})
        state = u[:, 0]
        target = np.zeros(2**n, complex)
        target[0] = target[-1] = 1 / math.sqrt(2)
        assert np.allclose(state, target, atol=1e-9)


def graph_state_stabilizers() -> None:
    from qiskit.quantum_info import SparsePauliOp, Statevector

    n, edges = 5, [[0, 1], [1, 2], [2, 3], [3, 4], [0, 4], [1, 3]]
    u = fragment_operator("graph_state", {"n": n, "edges": edges}, {"in": n, "out": n})
    sv = Statevector(np.ascontiguousarray(u[:, 0]))
    for v in range(n):
        label = ["I"] * n
        label[n - 1 - v] = "X"
        for i, j in edges:
            if v in (i, j):
                w = j if v == i else i
                label[n - 1 - w] = "Z"
        assert abs(sv.expectation_value(SparsePauliOp("".join(label))) - 1) < 1e-9


def draper_adder_truth_table() -> None:
    for n in (1, 2, 3):
        u = fragment_operator("draper_adder", {"n": n}, {"a": n, "b": n, "a_out": n, "b_out": n})
        for a, b in product(range(2**n), repeat=2):
            index_in = a | (b << n)  # qubits 0..n-1 hold a, n..2n-1 hold b
            out = u[:, index_in]
            k = int(np.argmax(abs(out)))
            assert abs(abs(out[k]) - 1) < 1e-9 and k == (a | (((a + b) % 2**n) << n)), (n, a, b, k)


def trotter_error_scaling() -> None:
    from qiskit.quantum_info import SparsePauliOp
    from scipy.linalg import expm

    terms = [[1.0, "ZZ"], [0.6, "XI"], [0.6, "IX"], [0.3, "YY"]]
    exact = expm(-1j * 1.0 * SparsePauliOp.from_list([(p, c) for c, p in terms]).to_matrix())

    def err(order: int, steps: int) -> float:
        u = fragment_operator("trotter_evolution", {"n": 2, "hamiltonian": terms, "time": 1.0, "steps": steps, "order": order}, {"in": 2, "out": 2})
        # compare up to a global phase
        phase = np.vdot(u.flatten(), exact.flatten())
        phase /= abs(phase)
        return float(np.linalg.norm(u * phase - exact, 2))

    for order, steps in ((1, (8, 16, 32)), (2, (4, 8, 16)), (4, (2, 4, 8))):
        errs = [err(order, s) for s in steps]
        slope = np.polyfit(np.log(steps), np.log(errs), 1)[0]
        assert abs(slope + order) < 0.3, (order, errs, slope)


def _exact_walk(m: int, steps: int) -> np.ndarray:
    size = 2**m
    psi = np.zeros((size, 2), complex)
    psi[0, 0], psi[0, 1] = 1 / math.sqrt(2), 1j / math.sqrt(2)
    h = np.array([[1, 1], [1, -1]]) / math.sqrt(2)
    for _ in range(steps):
        psi = psi @ h.T
        nxt = np.zeros_like(psi)
        nxt[:, 1] = np.roll(psi[:, 1], 1)  # coin 1: +1
        nxt[:, 0] = np.roll(psi[:, 0], -1)  # coin 0: -1
        psi = nxt
    return (abs(psi) ** 2).sum(axis=1)


def quantum_walk_matches_exact_simulation() -> None:
    for m, steps in ((3, 3), (3, 5), (4, 6)):
        out = run_node("quantum_walk_cycle", {"m": m, "steps": steps}, shots=20000)
        got = np.array(out["distribution"]["probabilities"])
        tvd = 0.5 * float(np.abs(got - _exact_walk(m, steps)).sum())
        assert tvd < 0.03, (m, steps, tvd)


# -- Tier 1, batch 2 ----------------------------------------------------------------------------------------


def run_graph_results(graph: dict[str, Any], backend: str = "aer_shots", shots: int = 2000, seed: int = 7) -> dict[str, Any]:
    run = run_graph(graph, RunConfig(backends=[backend], conditions={backend: {"shots": shots, "seed": seed}}))
    return {f"{r['node']}.{r['port']}": r["value"] for r in run["results"]}


def block(node_id: str, n: int, ops: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": node_id, "type": "circuit_block", "params": {"num_qubits": n, "ops": ops}}


def edge(src: str, sport: str, dst: str, dport: str, kind: str) -> dict[str, Any]:
    return {"id": f"{src}.{sport}->{dst}.{dport}", "source": src, "sourcePort": sport, "target": dst, "targetPort": dport, "kind": kind}


def node_operator(node_type: str, params: dict[str, Any], widths: dict[str, int] | None = None, operands: dict[str, Any] | None = None) -> np.ndarray:
    """Like ``fragment_operator``, with slot operands (Fragments) filled in."""
    from qiskit.quantum_info import Operator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.base import ExpandContext

    impl = default_registry().get(node_type)
    full = {**impl.manifest.defaults(), **params}
    ctx = ExpandContext(node_id="a", params=full, widths=widths or {}, operands=operands or {}, inputs={})
    qc, _ = fragment_to_circuit(impl.expand(ctx))
    return np.asarray(Operator(qc).data)


def qpe_phase_within_resolution() -> None:
    """Both modes of QPE read the eigenphase to within 2^-t: exactly for dyadic phases (T, S, a phase gate, a
    controlled phase on its |11> eigenvector), and to the nearest t-bit value for a non-dyadic one."""
    two_pi = 2 * math.pi
    cases = [
        ([{"op": "t", "q": [0]}], 1, [{"op": "x", "q": [0]}], 3, 1 / 8),
        ([{"op": "s", "q": [0]}], 1, [{"op": "x", "q": [0]}], 3, 1 / 4),
        ([{"op": "p", "q": [0], "p": [two_pi * 5 / 16]}], 1, [{"op": "x", "q": [0]}], 4, 5 / 16),
        ([{"op": "cp", "q": [0, 1], "p": [two_pi * 13 / 32]}], 2, [{"op": "x", "q": [0]}, {"op": "x", "q": [1]}], 5, 13 / 32),
        ([{"op": "p", "q": [0], "p": [two_pi * 0.3]}], 1, [{"op": "x", "q": [0]}], 5, 0.3),
    ]
    for ops, m, prep, t, phase in cases:
        for mode in ("iterative", "textbook"):
            g = {
                "nodes": [block("prep", m, prep), block("u", m, ops), {"id": "qpe", "type": "qpe", "params": {"m": m, "t": t, "mode": mode}}],
                "edges": [edge("prep", "out", "qpe", "target", "compose"), edge("u", "unitary", "qpe", "unitary", "invoke")],
            }
            r = run_graph_results(g, shots=1000)
            got = r["qpe.phase"]["phase"]
            assert abs(got - phase) <= 2**-t + 1e-12, (mode, ops, got, phase)
            if (phase * 2**t).is_integer():
                assert got == phase and len(r["qpe.counts"]) == 1, (mode, ops, r["qpe.counts"])


def amplitude_amplification_matches_formula() -> None:
    from qstudio_nodes import Fragment

    preps = [
        Fragment(1).g("ry", 0, params=[0.5]),
        Fragment(2).g("ry", 0, params=[0.7]).g("cx", 0, 1).g("ry", 1, params=[0.4]),
        Fragment(3).g("h", 0).g("ry", 1, params=[1.9]).g("cx", 1, 2).g("rz", 2, params=[0.3]).g("ry", 2, params=[0.25]),
    ]
    for a_op in preps:
        n = a_op.num_qubits
        psi0 = node_operator("amplitude_amplification", {"n": n, "iterations": 0}, operands={"state_prep": a_op})[:, 0]
        oracles: list[tuple[Any, Callable[[int], bool]]] = [(None, lambda i, n=n: bool((i >> (n - 1)) & 1))]
        if n > 1:  # an oracle slot marking |0...01> (qubit 0 set, others clear)
            orc = Fragment(n)
            for q in range(1, n):
                orc.g("x", q)
            orc.g("mcz" if n > 2 else "cz", *range(n)) if n > 1 else orc.g("z", 0)
            for q in range(1, n):
                orc.g("x", q)
            oracles.append((orc, lambda i: i == 1))
        for oracle, good in oracles:
            a = sum(abs(psi0[i]) ** 2 for i in range(2**n) if good(i))
            theta = math.asin(math.sqrt(a))
            for k in range(6):
                ops = {"state_prep": a_op, **({"oracle": oracle} if oracle is not None else {})}
                psi = node_operator("amplitude_amplification", {"n": n, "iterations": k}, operands=ops)[:, 0]
                p = sum(abs(psi[i]) ** 2 for i in range(2**n) if good(i))
                assert abs(p - math.sin((2 * k + 1) * theta) ** 2) < 1e-9, (n, k, p, a)


def amplitude_estimation_qpe_free_covers_known_probabilities() -> None:
    for method in ("iterative", "max_likelihood", "faster"):
        for a in (0.1, 0.3, 0.5, 0.75):
            out = run_node("amplitude_estimation_qpe_free", {"method": method, "probability": a, "shots": 200, "alpha": 0.05}, seed=11)["estimate"]
            lo, hi = out["confidence_interval"]
            assert lo <= a <= hi and out["oracle_calls"] > 0 and out["confidence"] == 0.95, (method, a, out)
            if method == "iterative":
                t_lo, t_hi = math.asin(math.sqrt(lo)), math.asin(math.sqrt(hi))
                assert t_hi - t_lo <= 2 * 0.01 + 1e-9, (a, t_lo, t_hi)  # the angle interval is at most 2 epsilon wide
    # a two-qubit state preparation through the slot; the objective is qubit 1, a = P(q1 = 1)
    a_ops = [{"op": "ry", "q": [0], "p": [1.2]}, {"op": "cry", "q": [0, 1], "p": [1.4]}]
    exact = math.sin(0.6) ** 2 * math.sin(0.7) ** 2
    for method in ("iterative", "max_likelihood", "faster"):
        g = {
            "nodes": [block("A", 2, a_ops), {"id": "ae", "type": "amplitude_estimation_qpe_free", "params": {"method": method, "n": 2, "objective_qubits": [1]}}],
            "edges": [edge("A", "unitary", "ae", "state_prep", "invoke")],
        }
        out = run_graph_results(g, seed=5)["ae.estimate"]
        lo, hi = out["confidence_interval"]
        assert lo <= exact <= hi, (method, exact, out)



def _phase_equal(u: np.ndarray, v: np.ndarray, tol: float = 1e-9) -> bool:
    """u == v up to a global phase."""
    k = int(np.argmax(abs(v.flatten())))
    if abs(v.flatten()[k]) < 1e-12:
        return bool(np.allclose(u, v, atol=tol))
    ph = u.flatten()[k] / v.flatten()[k]
    return bool(abs(abs(ph) - 1) < tol and np.allclose(u, ph * v, atol=tol))


def _reverse_bits(i: int, n: int) -> int:
    return int(format(i, f"0{n}b")[::-1], 2)


def _pl_state(ops: Callable[[], None], n: int, reindex: bool = True) -> np.ndarray:
    """A PennyLane circuit's state; with ``reindex``, in Qiskit order with wire w as qubit w."""
    import pennylane as qml

    dev = qml.device("default.qubit", wires=n)

    @qml.qnode(dev)
    def circ() -> Any:
        ops()
        return qml.state()

    s = np.asarray(circ())
    return np.array([s[_reverse_bits(i, n)] for i in range(2**n)]) if reindex else s


def encodings_match_references(only: str) -> None:
    """``only``: iqp, qaoa or pauli (one component each)."""
    import pennylane as qml
    from qiskit.circuit.library import pauli_feature_map
    from qiskit.quantum_info import Operator

    rng = np.random.default_rng(4)
    for n in (1, 2, 3, 4):
        x = rng.uniform(-math.pi, math.pi, n)
        for repeats in (1, 2) if only == "iqp" else ():
            for pat in [None] + ([[[0, n - 1]]] if n > 1 else []):
                extra = {"pattern": pat} if pat else {}
                got = fragment_operator("iqp_embedding", {"n": n, "repeats": repeats, "features": list(x), **extra}, {"in": n, "out": n})[:, 0]
                ref = _pl_state(lambda: qml.IQPEmbedding(x, wires=range(n), n_repeats=repeats, **extra), n)  # noqa: B023
                assert _phase_equal(got, ref), ("iqp", n, repeats, pat)
        for feats in sorted({n, max(1, n - 1)}) if only == "qaoa" else ():
            for layers in (1, 2):
                for field in ("rx", "ry", "rz"):
                    width = 1 if n == 1 else 3 if n == 2 else 2 * n
                    w = rng.uniform(-math.pi, math.pi, (layers, width))
                    params = {"n": n, "num_features": feats, "layers": layers, "local_field": field, "features": list(x[:feats]), "weights": list(w.flatten())}
                    got = fragment_operator("qaoa_embedding", params, {"in": n, "out": n})[:, 0]
                    ref = _pl_state(lambda: qml.QAOAEmbedding(x[:feats], w, wires=range(n), local_field=field[1].upper()), n)  # noqa: B023
                    assert _phase_equal(got, ref), ("qaoa", n, feats, layers, field)
        for paulis in (["Z"], ["X"], ["Y"], ["Z", "ZZ"], ["XY"], ["YZ", "X"]) if only == "pauli" else ():
            for ent in ("full", "linear"):
                if n == 1 and any(len(p) == 2 for p in paulis):
                    continue
                got = fragment_operator("pauli_feature_map", {"n": n, "reps": 2, "paulis": paulis, "entanglement": ent, "features": list(x)}, {"in": n, "out": n})
                ref = np.asarray(Operator(pauli_feature_map(n, reps=2, paulis=paulis, entanglement=ent).assign_parameters(list(x))).data)
                assert _phase_equal(got, ref), ("pauli", n, paulis, ent)


def state_prep_modes_exact() -> None:
    import pennylane as qml

    rng = np.random.default_rng(6)
    for n in (1, 2, 3, 4):
        size = 2**n
        assert np.allclose(fragment_operator("state_prep", {"n": n, "mode": "zero"}, {"out": n})[:, 0], np.eye(size)[0], atol=1e-9)
        assert np.allclose(fragment_operator("state_prep", {"n": n, "mode": "uniform"}, {"out": n})[:, 0], np.ones(size) / math.sqrt(size), atol=1e-9)
        bits = format(int(rng.integers(size)), f"0{n}b")
        assert _phase_equal(fragment_operator("state_prep", {"n": n, "mode": "basis", "state": bits}, {"out": n})[:, 0], np.eye(size)[int(bits, 2)])
        for length, pad in ((size, None), (max(1, size - 3), 0.25), (max(1, size - 1), 0.0)):
            v = rng.normal(size=length)
            params = {"n": n, "mode": "amplitude", "amplitudes": list(v), **({"pad_with": pad} if pad is not None else {})}
            got = fragment_operator("state_prep", params, {"out": n})[:, 0]
            # PennyLane puts amplitude k on index k with wire 0 most significant: wire w is qubit n - 1 - w here
            ref = _pl_state(lambda: qml.AmplitudeEmbedding(v, wires=range(n), normalize=True, pad_with=pad), n, reindex=False)  # noqa: B023
            assert _phase_equal(got, ref), (n, length, pad)


def arithmetic_truth_tables(only: str) -> None:
    """``only``: comparator, adder or multiplier (one component each)."""
    import pennylane as qml
    from qiskit.circuit.library import IntegerComparatorGate, MultiplierGate
    from qiskit.quantum_info import Operator

    def perm_ok(u: np.ndarray, mapping: Callable[[int], int], size: int) -> None:
        for i in range(size):
            col = u[:, i]
            k = int(np.argmax(abs(col)))
            assert abs(abs(col[k]) - 1) < 1e-9 and k == mapping(i), (i, k, mapping(i))

    for n in (1, 2, 3, 4):
        for value in range(2**n + 1) if only == "comparator" else ():
            for geq in (True, False):
                u = fragment_operator("integer_comparator", {"n": n, "value": value, "geq": geq}, {"x": n, "target": 1, "x_out": n, "target_out": 1})
                perm_ok(u, lambda i, n=n, value=value, geq=geq: i ^ (int(((i % 2**n) >= value) == geq) << n), 2 ** (n + 1))
                if value < 2**n:
                    ref = np.asarray(Operator(IntegerComparatorGate(n, value, geq=geq)).data)
                    for x in range(2**n):  # target in |0>: the same state as Qiskit's gate gives
                        assert _phase_equal(u[:, x], ref[:, x]), (n, value, geq, x)
        for k in (-5, -1, 0, 1, 3, 2**n + 1) if only == "adder" else ():
            u = fragment_operator("phase_adder", {"n": n, "k": k}, {"in": n, "out": n})
            perm_ok(u, lambda i, n=n, k=k: (i + k) % 2**n, 2**n)
        if n <= 3 and only == "adder":
            # PennyLane's PhaseAdder acts in the Fourier basis, so QFT^-1 . PhaseAdder . QFT is our adder; its x_wires[0]
            # is the most significant bit, which is how its matrix indexes basis states too
            u = fragment_operator("phase_adder", {"n": n, "k": 3}, {"in": n, "out": n})
            wires = list(range(n))
            ref = qml.matrix(qml.prod(qml.adjoint(qml.QFT(wires=wires)), qml.PhaseAdder(3, x_wires=wires), qml.QFT(wires=wires)), wire_order=wires)
            assert _phase_equal(u, np.asarray(ref)), ("PennyLane PhaseAdder", n)
    if only != "multiplier":
        return
    for n, m in ((1, 2), (2, 4), (2, 3), (1, 1)):
        u = fragment_operator("qft_multiplier", {"n": n, "m": m}, {"a": n, "b": n, "r": m, "a_out": n, "b_out": n, "r_out": m})

        def mult(i: int, n: int = n, m: int = m) -> int:
            a, b, r = i % 2**n, (i >> n) % 2**n, i >> (2 * n)
            return a | (b << n) | (((r + a * b) % 2**m) << (2 * n))

        perm_ok(u, mult, 2 ** (2 * n + m))
    u = fragment_operator("qft_multiplier", {"n": 2, "m": 4}, {"a": 2, "b": 2, "r": 4, "a_out": 2, "b_out": 2, "r_out": 4})
    ref = np.asarray(Operator(MultiplierGate(2, 4)).data)
    for i in range(16):  # r = 0: the out-of-place product, as MultiplierGate
        assert _phase_equal(u[:, i], ref[:, i]), i


def _random_block(rng: np.random.Generator, n: int, depth: int = 3) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    for _ in range(depth):
        for q in range(n):
            for g in ("ry", "rz", "rx"):
                ops.append({"op": g, "q": [q], "p": [float(rng.uniform(-math.pi, math.pi))]})
        for q in range(n - 1):
            ops.append({"op": "cx", "q": [q, q + 1]})
    ops.append({"op": "s", "q": [0]})
    ops.append({"op": "u", "q": [n - 1], "p": [float(v) for v in rng.uniform(-math.pi, math.pi, 3)]})
    return ops


def overlap_tests_match_analytic(only: str) -> None:
    """``only``: hst or fidelity."""
    from qiskit.quantum_info import Operator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes import Fragment

    def unitary(ops: list[dict[str, Any]], n: int) -> np.ndarray:
        qc, _ = fragment_to_circuit(Fragment(n, ops=ops))
        return np.asarray(Operator(qc).data)

    rng = np.random.default_rng(9)
    for n in (1, 2) if only == "hst" else ():
        for same in (False, True):
            u_ops = _random_block(rng, n)
            v_ops = u_ops if same else _random_block(rng, n)
            exact = abs(np.trace(unitary(v_ops, n).conj().T @ unitary(u_ops, n))) ** 2 / 4**n
            g = {
                "nodes": [block("U", n, u_ops), block("V", n, v_ops), {"id": "hst", "type": "hilbert_schmidt_test", "params": {"n": n}}],
                "edges": [edge("U", "unitary", "hst", "u", "invoke"), edge("V", "unitary", "hst", "v", "invoke")],
            }
            o = run_graph_results(g, shots=20000)["hst.overlap"]
            assert abs(o["overlap"] - exact) <= 4 * o["stderr"] + 1e-9, (n, same, exact, o)
            if same:
                assert o["overlap"] == 1.0, o
    for n in (1, 2, 3) if only == "fidelity" else ():
        a_ops, b_ops = _random_block(rng, n), _random_block(rng, n)
        exact = abs(np.vdot(unitary(b_ops, n)[:, 0], unitary(a_ops, n)[:, 0])) ** 2
        g = {
            "nodes": [block("A", n, a_ops), block("B", n, b_ops), {"id": "fid", "type": "state_fidelity", "params": {"n": n}}],
            "edges": [edge("A", "unitary", "fid", "a", "invoke"), edge("B", "unitary", "fid", "b", "invoke")],
        }
        o = run_graph_results(g, shots=20000)["fid.fidelity"]
        assert abs(o["fidelity"] - exact) <= 4 * o["stderr"] + 1e-9, (n, exact, o)


def benchmark_circuits_structure_and_distributions() -> None:
    from qiskit import QuantumCircuit
    from qiskit.circuit.library import UnitaryGate, fourier_checking, hidden_linear_function, iqp
    from qiskit.quantum_info import Operator

    from qstudio_nodes.library.circuits import qv_layers

    def bench(params: dict[str, Any], n: int) -> np.ndarray:
        return fragment_operator("benchmark_circuit", params, {"in": n, "out": n})

    def sampled_tvd(params: dict[str, Any], n: int, probs: np.ndarray) -> float:
        g = {"nodes": [{"id": "b", "type": "benchmark_circuit", "params": params}, {"id": "m", "type": "measure", "params": {}}], "edges": [edge("b", "out", "m", "in", "measure")]}
        c = run_graph_results(g, shots=8000)["m.counts"]
        got = np.array([c.get(format(i, f"0{n}b"), 0) / 8000 for i in range(2**n)])
        return 0.5 * float(abs(got - probs).sum())

    a = [[1, 3, 2], [3, 0, 1], [2, 1, 5]]
    u = bench({"family": "iqp", "n": 3, "interactions": a}, 3)
    assert _phase_equal(u, np.asarray(Operator(iqp(a)).data))
    assert sampled_tvd({"family": "iqp", "n": 3, "interactions": a}, 3, abs(u[:, 0]) ** 2) < 0.05
    adj = [[1, 1, 0, 0], [1, 0, 1, 1], [0, 1, 1, 0], [0, 1, 0, 0]]
    u = bench({"family": "hidden_linear_function", "n": 4, "adjacency": adj}, 4)
    assert _phase_equal(u, np.asarray(Operator(hidden_linear_function(adj)).data))
    assert sampled_tvd({"family": "hidden_linear_function", "n": 4, "adjacency": adj}, 4, abs(u[:, 0]) ** 2) < 0.05
    f, gv = [1, -1, -1, 1, 1, 1, -1, 1], [1, 1, -1, -1, 1, -1, 1, 1]
    u = bench({"family": "fourier_checking", "n": 3, "f": f, "g": gv}, 3)
    assert _phase_equal(u, np.asarray(Operator(fourier_checking(f, gv)).data))
    fhat = [sum(f[x] * (-1) ** bin(x & y).count("1") for x in range(8)) / 8 for y in range(8)]
    assert abs(abs(u[0, 0]) ** 2 - sum(gv[y] * fhat[y] for y in range(8)) ** 2 / 8) < 1e-9
    for n, seed in ((3, 1), (3, 2), (4, 3), (4, 4), (5, 5)):
        params = {"family": "quantum_volume", "n": n, "seed": seed}
        u = bench(params, n)
        ref = QuantumCircuit(n)
        for layer in qv_layers(n, n, seed):
            assert len(layer) == n // 2 and len({q for qa, qb, _ in layer for q in (qa, qb)}) == 2 * (n // 2)
            for qa, qb, mat in layer:
                ref.append(UnitaryGate(mat), [qa, qb])
        assert _phase_equal(u, np.asarray(Operator(ref).data), tol=1e-8), (n, seed)
        probs = abs(u[:, 0]) ** 2
        heavy = probs > np.median(probs)
        assert probs[heavy].sum() > 2 / 3, (n, seed, probs[heavy].sum())
        assert sampled_tvd(params, n, probs) < 0.05



def vqd_matches_exact_spectrum() -> None:
    from qiskit.quantum_info import SparsePauliOp

    for ham, k in (([[1.0, "ZZ"], [0.5, "XI"], [0.5, "IX"]], 3), ([[1.0, "ZZI"], [1.0, "IZZ"], [0.7, "XII"], [0.7, "IXI"], [0.7, "IIX"]], 2)):
        n = len(ham[0][1])
        exact = np.linalg.eigvalsh(SparsePauliOp.from_list([(p, c) for c, p in ham]).to_matrix())[:k]
        out = run_node("vqd", {"n": n, "hamiltonian": ham, "k": k, "reps": 2, "max_iters": 400}, backend="aer_statevector")["energies"]
        assert np.allclose(out["values"], exact, atol=1e-4), (n, exact, out["values"])
        assert all(o < 1e-3 for ovs in out["overlaps"] for o in ovs), out["overlaps"]


QAOA_CASES: list[dict[str, Any]] = [
    {"problem": "maxcut", "n": 6, "edges": [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [5, 0], [0, 3], [1, 4]]},
    {"problem": "maxsat", "n": 5, "clauses": [[1, 2, -3], [-1, 3, 4], [2, -4, 5], [-2, -3, -5], [1, -2, 4], [3, 4, -5], [-1, 2, 5]]},
    {"problem": "tsp", "distances": [[0, 2, 9, 10], [2, 0, 6, 4], [9, 6, 0, 3], [10, 4, 3, 0]]},
    {"problem": "qubo", "qubo": [[-3, 2, 0, 1, 0], [0, -2, 1, 0, 2], [0, 0, -4, 2, 1], [0, 0, 0, -1, 1], [0, 0, 0, 0, -2]]},
]


def qaoa_problem_approximation_ratio() -> None:
    from itertools import permutations

    from qstudio_nodes.library.variational_ext import build_cost, tour_of

    for case in QAOA_CASES:
        n, z, objective = build_cost(case)
        costs = []
        for bits in product((0, 1), repeat=n):
            b = list(bits)
            diag = sum(c * (-1) ** sum(b[q] for q in key) for key, c in z.items())  # the Hamiltonian's diagonal
            assert abs(diag - objective(b)) < 1e-9, (case["problem"], b)
            costs.append(objective(b))
        c_opt, c_worst = min(costs), max(costs)
        if case["problem"] == "maxcut":  # the objective itself, by brute force over the cuts
            assert c_opt == -max(sum(1 for i, j in case["edges"] if (s >> i) & 1 != (s >> j) & 1) for s in range(2**n))
        if case["problem"] == "tsp":  # the optimum is the shortest tour, and every optimum bitstring encodes one
            d = case["distances"]
            m = len(d)
            best_tour = min(sum(d[a][b] for a, b in zip((0, *perm), (*perm, 0), strict=True)) for perm in permutations(range(1, m)))
            assert c_opt == best_tour
            assert all(tour_of(list(bits), m) for bits, c in zip(product((0, 1), repeat=n), costs, strict=True) if c == c_opt)
        out = run_node("qaoa_problem", {**case, "p": 3, "max_iters": 300}, backend="aer_statevector", shots=4000)["result"]
        ratio = (c_worst - out["energy"]) / (c_worst - c_opt)
        assert ratio >= 0.75 and out["best_sampled"]["cost"] == c_opt, (case["problem"], ratio, out["best_sampled"], c_opt)
    # a custom number-keeping mixer: XX + YY on a ring, from a weight-3 state; every sample keeps three 1s
    ring = [(q, (q + 1) % 6) for q in range(6)]
    terms = []
    for i, j in ring:
        for pp in "XY":
            label = ["I"] * 6
            label[5 - i] = label[5 - j] = pp
            terms.append([0.5, "".join(label)])
    out = run_node("qaoa_problem", {**QAOA_CASES[0], "p": 2, "mixer": "custom", "mixer_terms": terms, "initial_state": "000111", "max_iters": 100}, backend="aer_statevector")
    assert all(b.count("1") == 3 for b in out["counts"]), out["counts"]


def _qchem_terms(symbols: list[str], coords: list[list[float]], **active: Any) -> tuple[int, list[list[Any]]]:
    """A molecular qubit Hamiltonian from pennylane.qchem's own Hartree–Fock (no pyscf), as Studio Pauli terms."""
    import pennylane as qml

    h, n = qml.qchem.molecular_hamiltonian(qml.qchem.Molecule(symbols, np.array(coords)), **active)
    terms = []
    for c, op in zip(*h.terms(), strict=True):
        word = op.pauli_rep
        assert word is not None and len(word) == 1
        (pw, coef), = word.items()
        label = ["I"] * n
        for w, p in pw.items():
            label[n - 1 - int(w)] = p
        terms.append([float(np.real(c * coef)), "".join(label)])
    return n, terms


def chemistry_ansatz_vqe_reaches_exact() -> None:
    import pennylane as qml
    from qiskit.circuit.library import excitation_preserving
    from qiskit.quantum_info import Operator, SparsePauliOp

    from qstudio_nodes.library.chemistry import excitations

    rng = np.random.default_rng(2)
    for n, e in ((4, 2), (6, 2), (6, 4)):
        s, d = excitations(e, n)
        ps, pd = qml.qchem.excitations(e, n)
        assert [list(x) for x in ps] == s and [list(x) for x in pd] == d
        sw, dw = qml.qchem.excitations_to_wires(ps, pd)
        hf = qml.qchem.hf_state(e, n)
        th = rng.uniform(-1, 1, len(s) + len(d))
        for kind, ref in (
            ("uccsd", lambda: qml.UCCSD(th, wires=range(n), s_wires=sw, d_wires=dw, init_state=hf)),  # noqa: B023
            ("all_singles_doubles", lambda: qml.AllSinglesDoubles(th, wires=range(n), hf_state=hf, singles=ps, doubles=pd)),  # noqa: B023
        ):
            got = _bound_state("chemistry_ansatz", {"ansatz": kind, "n": n, "electrons": e}, n, th)
            assert _phase_equal(got, _pl_state(ref, n)), (kind, n, e)
    for n in (2, 3, 4):
        f_params = {"ansatz": "excitation_preserving", "n": n, "electrons": 0, "reps": 2}
        th = rng.uniform(-1, 1, 3 * n + 2 * n * (n - 1) // 2)  # reps = 2: three RZ layers, two of pair angles
        got = _bound_operator("chemistry_ansatz", f_params, n, th)
        ref = np.asarray(Operator(excitation_preserving(n, reps=2, entanglement="full").assign_parameters(th)).data)
        assert _phase_equal(got, ref), ("excitation_preserving", n)
    molecules = [
        (["H", "H"], [[0.0, 0.0, -0.6614], [0.0, 0.0, 0.6614]], {}),
        (["Li", "H"], [[0.0, 0.0, 0.0], [0.0, 0.0, 3.0]], {"active_electrons": 2, "active_orbitals": 3}),
    ]
    for symbols, coords, active in molecules:
        n, terms = _qchem_terms(symbols, coords, **active)
        mat = SparsePauliOp.from_list([(p, c) for c, p in terms]).to_matrix()
        sector = [i for i in range(2**n) if bin(i).count("1") == 2]  # two (active) electrons
        exact = float(np.linalg.eigvalsh(mat[np.ix_(sector, sector)])[0])
        for kind in ("uccsd", "all_singles_doubles"):
            g = {
                "nodes": [
                    {"id": "ans", "type": "chemistry_ansatz", "params": {"ansatz": kind, "n": n, "electrons": 2}},
                    {"id": "vqe", "type": "vqe", "params": {"n": n, "hamiltonian": terms, "optimizer": "lbfgsb", "max_iters": 200, "initial_params": [0.0] * (len(excitations(2, n)[0]) + len(excitations(2, n)[1]))}},
                ],
                "edges": [edge("ans", "unitary", "vqe", "ansatz", "invoke")],
            }
            got = run_graph_results(g, backend="aer_statevector")["vqe.energy"]["value"]
            assert abs(got - exact) < 1e-5, (symbols, kind, got, exact)


def _bound_operator(node_type: str, params: dict[str, Any], n: int, theta: Any) -> np.ndarray:
    from qiskit.quantum_info import Operator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.base import ExpandContext
    from qstudio_nodes.library.core import bind_symbols

    impl = default_registry().get(node_type)
    ctx = ExpandContext(node_id="a", params={**impl.manifest.defaults(), **params}, widths={"in": n, "out": n}, operands={}, inputs={})
    qc, _ = fragment_to_circuit(bind_symbols(impl.expand(ctx), {"theta": [float(t) for t in theta]}))
    return np.asarray(Operator(qc).data)


def _bound_state(node_type: str, params: dict[str, Any], n: int, theta: Any) -> np.ndarray:
    return _bound_operator(node_type, params, n, theta)[:, 0]



def _dataset_pipeline(sample: str, label: str, model: dict[str, Any], rows: int | None, baseline: str = "svm_rbf", features: list[str] | None = None, extra: tuple[dict[str, Any], ...] = (), extra_edges: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    """Dataset (a hosted sample, seeded split) -> standardize -> PCA(2) -> angles -> model ``q``, a classical baseline
    ``b`` and Evaluate ``ev`` on the test split."""
    d: dict[str, Any] = {"sample": sample, "label": label, "split": {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": baseline != "ridge", "seed": 3}}
    if rows:
        d["subsample"] = {"rows": rows, "seed": 1}
    if features:
        d["features"] = features
    nodes = [
        {"id": "d", "type": "dataset", "params": d},
        {"id": "st", "type": "standardize", "params": {}},
        {"id": "p", "type": "pca", "params": {"n_components": 2}},
        {"id": "s", "type": "minmax_angle", "params": {}},
        model,
        {"id": "b", "type": "classical_baseline", "params": {"model": baseline}},
        {"id": "ev", "type": "evaluate", "params": {"split": "test"}},
        *extra,
    ]
    flow = [("d", "st"), ("st", "p"), ("p", "s"), ("s", "q"), ("s", "b"), ("s", "ev")]
    edges = [edge(a, "data", b, "data", "dataflow") for a, b in flow] + [edge("q", "model", "ev", "model", "dataflow"), edge("b", "model", "ev", "baseline", "dataflow"), *extra_edges]
    return {"nodes": nodes, "edges": edges}


def run_dataset_graph(graph: dict[str, Any], backend: str = "aer_statevector") -> tuple[dict[str, Any], Callable[[str], Any]]:
    """Every stage output of a graph that reads hosted sample datasets (imported into the test workspace)."""
    from qstudio_api.main import datasets

    def load(sha: str) -> Any:
        return datasets.table_by_sha("local", sha)

    run = run_graph(datasets.resolve_graph("local", graph), RunConfig(backends=[backend], load_table=load, conditions={backend: {"seed": 7}}))
    return {k: v for s in run["stages"] for k, v in (s.get("outputs") or {}).items()}, load


ANGLE_FM = ({"id": "fm", "type": "angle_encoder", "params": {"n": 2, "rotation": "ry"}},)
ANGLE_FM_EDGE = (edge("fm", "unitary", "q", "feature_map", "invoke"),)


def quantum_kernel_symmetric_psd_and_exact() -> None:
    from qiskit.quantum_info import Statevector

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.data import TableData, matrix
    from qstudio_nodes.library.core import bind_symbols
    from qstudio_nodes.library.qml import feature_bindings, zz_map

    for psd in (False, True):
        g = _dataset_pipeline("breast_cancer", "diagnosis", {"id": "q", "type": "quantum_kernel", "params": {"n": 2, "shots": 4000, "enforce_psd": psd}}, 30)
        g["nodes"] = [n for n in g["nodes"] if n["id"] not in ("b", "ev")]
        g["edges"] = [e for e in g["edges"] if e["target"] not in ("b", "ev")]
        out, load = run_dataset_graph(g)
        K = np.array(out["q.kernel"]["matrix"])
        assert np.allclose(K, K.T, atol=1e-12)
        if psd:
            assert out["q.kernel"]["min_eigenvalue"] >= -1e-9 and np.linalg.eigvalsh(K)[0] >= -1e-9, out["q.kernel"]["min_eigenvalue"]
            continue
        assert np.allclose(np.diag(K), 1.0)
        table = TableData.of(out["s.data"])
        X = matrix(table.frames(load)["train"], table.features)
        fm = zz_map(2)
        states = []
        for x in X.tolist():
            qc, _ = fragment_to_circuit(bind_symbols(fm, feature_bindings(fm, x)))
            states.append(Statevector(qc).data)
        for i in range(len(X)):
            for j in range(i + 1, len(X)):
                exact = abs(np.vdot(states[j], states[i])) ** 2
                err = math.sqrt(max(exact * (1 - exact), 1e-4) / 4000)
                assert abs(K[i, j] - exact) <= 5 * err, (i, j, K[i, j], exact)


def trainable_kernel_aligns_and_classifies() -> None:
    out, _ = run_dataset_graph(_dataset_pipeline("breast_cancer", "diagnosis", {"id": "q", "type": "trainable_kernel", "params": {"n": 2, "shots": 1024}}, 60))
    w = out["q.weights"]
    assert w["alignment_after"] > w["alignment_before"], w
    K = np.array(out["q.kernel"]["matrix"])
    assert np.allclose(K, K.T) and np.allclose(np.diag(K), 1.0)
    m = out["ev.metrics"]
    assert m["accuracy"] >= m["baseline"]["accuracy"] - 0.10, (m["accuracy"], m["baseline"]["accuracy"])
    # The trained map's exact kernel (statevector) is PSD: a Gram matrix of states
    from qstudio_nodes import Fragment
    from qstudio_nodes.library.qml_ext import exact_kernel

    fm = Fragment.from_json(out["q.model"]["feature_map"])
    from qiskit.quantum_info import SparsePauliOp, Statevector

    from qstudio_compile.qiskit_adapter import fragment_to_circuit

    def evaluate(frag: Any, bind: dict[str, Any], labels: list[str]) -> list[float]:
        from qstudio_nodes.library.core import bind_symbols

        qc, _ = fragment_to_circuit(_bind_all(frag, bind, bind_symbols))
        sv = Statevector(qc)
        return [float(sv.expectation_value(SparsePauliOp(lbl)).real) for lbl in labels]

    X = np.array(out["q.model"]["train_x"])[:12]
    Kx = exact_kernel(evaluate, fm, X, None)
    assert np.allclose(Kx, Kx.T) and np.linalg.eigvalsh(Kx)[0] >= -1e-9, np.linalg.eigvalsh(Kx)[0]


def _bind_all(frag: Any, bind: dict[str, Any], bind_symbols: Callable[..., Any]) -> Any:
    out = bind_symbols(frag, bind)
    out.subs = {k: _bind_all(v, bind, bind_symbols) for k, v in frag.subs.items()}
    return out


def pegasos_qsvc_matches_svm() -> None:
    peg, _ = run_dataset_graph(_dataset_pipeline("breast_cancer", "diagnosis", {"id": "q", "type": "pegasos_qsvc", "params": {"n": 2, "shots": 1024}}, 60, extra=ANGLE_FM, extra_edges=ANGLE_FM_EDGE))
    svc, _ = run_dataset_graph(_dataset_pipeline("breast_cancer", "diagnosis", {"id": "q", "type": "qsvm", "params": {"n": 2, "shots": 1024}}, 60, extra=ANGLE_FM, extra_edges=ANGLE_FM_EDGE))
    a_peg, a_svc, a_rbf = peg["ev.metrics"]["accuracy"], svc["ev.metrics"]["accuracy"], peg["ev.metrics"]["baseline"]["accuracy"]
    assert abs(a_peg - a_svc) <= 0.10 + 1e-12 and a_peg >= a_rbf - 0.10, (a_peg, a_svc, a_rbf)


def qnn_classifier_gradients_and_accuracy() -> None:
    for mode in ("expectation", "probabilities"):
        out, _ = run_dataset_graph(_dataset_pipeline("breast_cancer", "diagnosis", {"id": "q", "type": "qnn_classifier", "params": {"n": 2, "output": mode}}, 60))
        check = out["q.weights"]["gradient_check"]
        assert check["rule_applies"] and check["max_abs_difference"] < 1e-6, check
        m = out["ev.metrics"]
        assert m["accuracy"] >= m["baseline"]["accuracy"] - 0.10, (mode, m["accuracy"], m["baseline"]["accuracy"])


def qnn_regressor_fits_reference() -> None:
    g = _dataset_pipeline("penguins", "body_mass_g", {"id": "q", "type": "qnn_regressor", "params": {"n": 2, "max_iters": 60}}, None, baseline="ridge", features=["bill_length_mm", "bill_depth_mm", "flipper_length_mm"])
    out, _ = run_dataset_graph(g)
    m = out["ev.metrics"]
    assert m["r2"] is not None and m["r2"] >= m["baseline"]["r2"] - 0.15, (m["r2"], m["baseline"]["r2"])



# -- Tier 2 (library/advanced.py): each against an exact numpy/scipy reference ---------------------------------
#
# Most of these read the node's own circuit (its ``expand``) exactly, as a statevector or an operator, because the
# runner's compile check builds a full operator per circuit, which is slow at 9-10 qubits; each also runs once
# end to end through run_graph at a smaller size where that is cheap.


def node_fragment(node_type: str, params: dict[str, Any], widths: dict[str, int] | None = None) -> tuple[Any, Any, Any]:
    from qstudio_nodes.base import ExpandContext

    impl = default_registry().get(node_type)
    full = {**impl.manifest.defaults(), **params}
    assert impl.validate_params(full) == [], impl.validate_params(full)
    ctx = ExpandContext(node_id="a", params=full, widths=widths or {}, operands={}, inputs={})
    return impl, ctx, impl.expand(ctx)


def operator_of(frag: Any) -> np.ndarray:
    from qiskit.quantum_info import Operator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit

    qc, _ = fragment_to_circuit(frag)
    return np.asarray(Operator(qc).data)


def final_state(frag: Any) -> np.ndarray:
    """The exact state just before the final measurements."""
    from qiskit.quantum_info import Statevector

    from qstudio_compile.qiskit_adapter import fragment_to_circuit

    qc, _ = fragment_to_circuit(frag)
    qc.remove_final_measurements()
    return np.asarray(Statevector(qc).data)


def register_probs(state: np.ndarray, qubits: list[int]) -> dict[str, float]:
    """Exact outcome probabilities of measuring ``qubits`` (the first is the rightmost character)."""
    probs = np.abs(state) ** 2
    out: dict[str, float] = {}
    for idx in np.flatnonzero(probs > 1e-15):
        key = "".join(str((int(idx) >> q) & 1) for q in reversed(qubits))
        out[key] = out.get(key, 0.0) + float(probs[idx])
    return out


def exact_counts(probs: dict[str, float]) -> dict[str, int]:
    return {b: round(p * 1e9) for b, p in probs.items()}


def within_stderr(estimate: float, exact: float, shots: int, z: float = 4.5) -> bool:
    return abs(estimate - exact) <= z * math.sqrt(max(exact * (1 - exact), 1e-12) / shots) + 1e-12


def hhl_solution_direction() -> None:
    from qstudio_nodes.library.advanced import matrix_param

    def fidelity(params: dict[str, Any]) -> float:
        _, ctx, frag = node_fragment("hhl", params)
        a, b = matrix_param(ctx.params), np.asarray(ctx.params["b"], dtype=float)
        n, t = int(ctx.params["n"]), int(ctx.params["t"])
        psi = final_state(frag)
        post = psi[1 << (n + t) :][: 2**n]  # flag = 1 and the clock back at 0
        x = np.linalg.solve(a, b)
        return float(abs(np.vdot(x / np.linalg.norm(x), post / np.linalg.norm(post))))

    rng = np.random.default_rng(0)
    q, _ = np.linalg.qr(rng.normal(size=(4, 4)))
    a4 = q @ np.diag(np.array([-1.0, 1.0, 2.0, 3.0]) * 0.5) @ q.T
    grid = [
        {},  # 2x2 real, eigenvalues 2/3 and 4/3
        {"matrix": [[1.0, 0.0], [0.0, 1.0]], "matrix_imag": [[0.0, 0.25], [-0.25, 0.0]], "b": [0.6, 0.8], "t": 4, "time": 2 * math.pi / (16 * 0.25), "c": 0.25},
        {"n": 2, "matrix": a4.tolist(), "b": rng.normal(size=4).tolist(), "t": 3, "time": 2 * math.pi / (8 * 0.5), "c": 0.5, "steps": 16},
    ]
    for params in grid:
        assert fidelity(params) >= 0.999, (params, fidelity(params))
    off_grid = fidelity({"matrix": [[1.1, 0.35], [0.35, 0.7]], "b": [0.3, 1.0], "t": 5, "time": 0.0, "c": 0.0})
    assert off_grid >= 0.99, off_grid  # off-grid eigenvalues cost fidelity (0.9994 here at t = 5; stated on the page)
    out = run_node("hhl", {}, shots=4000)["solution"]
    x = np.linalg.solve(np.array([[1.0, -1 / 3], [-1 / 3, 1.0]]), np.array([1.0, 0.0]))
    exact = x**2 / (x**2).sum()
    for got, want in zip(out["probabilities"], exact, strict=True):
        assert within_stderr(got, want, out["accepted_shots"]), (out, exact)


def block_encoding_top_left_block() -> None:
    from qstudio_nodes.library.advanced import hamiltonian_matrix, lcu_ancillas, lcu_select, parse_terms, pauli_matrix, ucr_angles

    for raw in ([[0.5, "ZI"], [-0.3, "XX"], [0.2, "IY"]], [[0.4, "III"], [-0.25, "XYZ"], [0.3, "ZZI"], [-0.1, "IXI"], [0.6, "YIY"]]):
        terms = parse_terms(raw)
        n, m = len(terms[0][1]), lcu_ancillas(terms)
        w = n + m
        u = fragment_operator("block_encoding", {"method": "lcu", "hamiltonian": raw, "width": w}, {"in": w, "out": w})
        alpha = sum(abs(c) for c, _ in terms)
        assert np.abs(u[: 2**n, : 2**n] - hamiltonian_matrix(terms) / alpha).max() <= 1e-9
        sel = operator_of(lcu_select(n, terms, m))
        for k, (c, p) in enumerate(terms):
            blk = sel[k * 2**n : (k + 1) * 2**n, k * 2**n : (k + 1) * 2**n]
            assert np.abs(blk - math.copysign(1, c) * pauli_matrix(p)).max() <= 1e-9, (k, p)
    rng = np.random.default_rng(4)
    for n in (1, 2):
        a = rng.normal(size=(2**n, 2**n))
        w = 2 * n + 1
        u = fragment_operator("block_encoding", {"method": "fable", "matrix": a.tolist(), "width": w}, {"in": w, "out": w})
        alpha = 2**n * np.abs(a).max()
        assert np.abs(u[: 2**n, : 2**n] - a / alpha).max() <= 1e-9
        tol = 0.05
        uc = fragment_operator("block_encoding", {"method": "fable", "matrix": a.tolist(), "width": w, "compression": tol}, {"in": w, "out": w})
        angles = [2 * math.acos(a[i, j] / np.abs(a).max()) for i in range(2**n) for j in range(2**n)]
        dropped = float(sum(abs(v) for v in ucr_angles(angles) if abs(v) <= tol))
        assert np.linalg.norm(uc - u, 2) <= dropped / 2 + 1e-12, (n, dropped)


def qsvt_polynomial_of_singular_values() -> None:
    from qstudio_nodes.library.advanced import chebyshev_eval

    rng = np.random.default_rng(8)
    polys = [[0.0, 0.8], [0.2, 0.0, 0.5], [0.0, 0.4, 0.0, 0.3], [0.0, 0.6, 0.0, -0.2, 0.0, 0.1], [0.1, 0.0, -0.3, 0.0, 0.4], [0.0, 0.5, 0.0, 0.2, 0.0, -0.1, 0.0, 0.05]]
    for i, coeffs in enumerate(polys):
        n = 1 if i % 2 == 0 else 2
        for hermitian in (True, False):
            a = rng.normal(size=(2**n, 2**n))
            if hermitian:
                a = a + a.T
            w = 2 * n + 2
            u = fragment_operator("qsvt", {"method": "fable", "matrix": a.tolist(), "polynomial": coeffs, "width": w}, {"in": w, "out": w})
            wl, s, vh = np.linalg.svd(a / (2**n * np.abs(a).max()))
            fs = np.diag(chebyshev_eval(coeffs, s))
            ref = wl @ fs @ vh if (len(coeffs) - 1) % 2 else vh.conj().T @ fs @ vh
            assert np.abs(u[: 2**n, : 2**n] - ref).max() <= 1e-8, (coeffs, hermitian, np.abs(u[: 2**n, : 2**n] - ref).max())
    # LCU-encoded Hermitian A: f(A / alpha) by eigendecomposition
    terms = [[0.5, "Z"], [0.3, "X"]]
    u = fragment_operator("qsvt", {"method": "lcu", "hamiltonian": terms, "polynomial": [0.0, 0.4, 0.0, 0.3], "width": 3}, {"in": 3, "out": 3})
    ev, vec = np.linalg.eigh(np.array([[0.5, 0.3], [0.3, -0.5]]) / 0.8)
    ref = vec @ np.diag(chebyshev_eval([0.0, 0.4, 0.0, 0.3], ev)) @ vec.T
    assert np.abs(u[:2, :2] - ref).max() <= 1e-8


def hpe_eigenvalues_match_exact() -> None:
    from qstudio_nodes.library.advanced import HamiltonianPhaseEstimation, hamiltonian_matrix, parse_terms

    two = [[0.5, "ZZ"], [0.3, "XI"], [0.3, "IX"], [0.1, "II"]]
    for raw, n in (([[0.7, "X"], [0.3, "Z"], [0.2, "I"]], 1), (two, 2)):
        ev, vec = np.linalg.eigh(hamiltonian_matrix(parse_terms(raw)))
        for j in range(2**n):
            impl, ctx, frag = node_fragment("hamiltonian_phase_estimation", {"n": n, "hamiltonian": raw, "state": vec[:, j].real.tolist()})
            t = int(ctx.params["t"])
            probs = register_probs(final_state(frag), list(range(n, n + t)))
            out = impl.postprocess(ctx, {"c": exact_counts(probs)})["energies"]
            assert abs(out["energy"] - ev[j]) <= out["resolution"] + 1e-6, (raw, j, ev[j], out["energy"])  # one of the two nearest grid points
    # a superposition of two eigenstates: each eigenvalue appears with its weight (two nearest grid points >= 8/pi^2)
    ev, vec = np.linalg.eigh(hamiltonian_matrix(parse_terms(two)))
    state = (vec[:, 0] + vec[:, 3]).real / math.sqrt(2)
    _, ctx, frag = node_fragment("hamiltonian_phase_estimation", {"n": 2, "hamiltonian": two, "state": state.tolist()})
    t, time = int(ctx.params["t"]), HamiltonianPhaseEstimation.time(ctx.params)
    probs = register_probs(final_state(frag), list(range(2, 2 + t)))
    step = 2 * math.pi / (2**t * time)
    for e in (ev[0], ev[3]):
        near = sum(p for b, p in probs.items() if abs(-2 * math.pi * ((int(b, 2) + 2 ** (t - 1)) % 2**t - 2 ** (t - 1)) / 2**t / time - e) < step)
        assert near >= 0.5 * 8 / math.pi**2 - 1e-6, (e, near)
    # end to end, an eigenvalue on the grid (-0.4) is read exactly
    out = run_node("hamiltonian_phase_estimation", {"state": vec[:, 1].real.tolist()}, shots=500)["energies"]
    assert abs(ev[1] + 0.4) < 1e-9 and abs(out["energy"] - ev[1]) < 1e-9, out


def qdrift_channel_within_bound() -> None:
    from scipy.linalg import expm
    from scipy.stats import chisquare

    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms, pauli_matrix, qdrift_sequence

    raw = [[1.0, "ZZ"], [0.6, "XI"], [-0.6, "IX"], [0.3, "YY"], [0.2, "II"]]
    terms = parse_terms(raw)
    lam, t = sum(abs(c) for c, _ in terms), 0.5
    exact = expm(-1j * t * hamiltonian_matrix(terms))
    for seed in (1, 2, 3):  # each sampled circuit is exactly its product of exponentials
        samples = 20
        u = fragment_operator("qdrift_evolution", {"n": 2, "hamiltonian": raw, "time": t, "samples": samples, "seed": seed}, {"in": 2, "out": 2})
        ref = np.eye(4, dtype=complex)
        for k in qdrift_sequence(terms, samples, seed):
            c, p = terms[k]
            ref = expm(-1j * math.copysign(1, c) * lam * t / samples * pauli_matrix(p)) @ ref
        assert np.abs(u - ref).max() <= 1e-9
    seq = qdrift_sequence(terms, 4000, 9)
    observed = np.bincount(seq, minlength=len(terms))
    assert chisquare(observed, 4000 * np.array([abs(c) for c, _ in terms]) / lam).pvalue > 1e-4
    rng = np.random.default_rng(2)
    states = [np.eye(4)[0], np.array([1, 1, 0, 0]) / math.sqrt(2)] + [v / np.linalg.norm(v) for v in rng.normal(size=(3, 4)) + 1j * rng.normal(size=(3, 4))]
    errs = []
    for samples in (25, 50, 100, 200, 400):  # the exact qDRIFT channel: N draws of sum_k p_k V_k . V_k^dagger
        tau = lam * t / samples
        step = sum(abs(c) / lam * np.kron(v, v.conj()) for c, p in terms for v in [expm(-1j * math.copysign(1, c) * tau * pauli_matrix(p))])
        channel = np.linalg.matrix_power(step, samples)
        worst = 0.0
        for psi in states:
            rho = np.outer(psi, psi.conj())
            out = (channel @ rho.reshape(-1)).reshape(4, 4)
            target = exact @ rho @ exact.conj().T
            worst = max(worst, float(np.abs(np.linalg.eigvalsh(out - target)).sum()))
        assert worst <= 2 * lam**2 * t**2 / samples, (samples, worst)
        errs.append(worst)
    slope = np.polyfit(np.log([25, 50, 100, 200, 400]), np.log(errs), 1)[0]
    assert abs(slope + 1) < 0.3, (errs, slope)


def commuting_evolution_exact() -> None:
    from scipy.linalg import expm

    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms

    sets = [
        (2, [[0.7, "XX"], [-0.4, "YY"], [0.3, "ZZ"], [0.2, "II"], [0.5, "ZZ"]]),
        (3, [[0.5, "ZZI"], [-0.3, "IZZ"], [0.8, "ZIZ"], [0.25, "ZII"]]),
        (4, [[0.6, "XZZX"], [-0.2, "YXXY"], [0.4, "ZIIZ"], [0.1, "IIII"]]),
    ]
    for n, raw in sets:
        u = fragment_operator("commuting_evolution", {"n": n, "hamiltonian": raw, "time": 1.3}, {"in": n, "out": n})
        assert np.abs(u - expm(-1.3j * hamiltonian_matrix(parse_terms(raw)))).max() <= 1e-9, raw
    impl = default_registry().get("commuting_evolution")
    assert impl.validate_params({"n": 2, "hamiltonian": [[1.0, "XI"], [1.0, "ZI"]]})


def _mc_interval_holds(node: str, params: dict[str, Any], exact: float, key: str) -> float:
    """Checks that the top outcome's interval holds the exact value; returns the exact coverage over all outcomes."""
    impl, ctx, frag = node_fragment(node, params)
    t = int(ctx.params["t"])
    n_work = frag.num_qubits - t
    probs = register_probs(final_state(frag), list(range(n_work, n_work + t)))
    lo, hi = impl.postprocess(ctx, {"c": exact_counts(probs)})[key]["interval"]
    assert lo - 1e-9 <= exact <= hi + 1e-9, (node, params, exact, lo, hi)
    cover = 0.0
    for b, p in probs.items():
        lo, hi = impl.postprocess(ctx, {"c": {b: 1}})[key]["interval"]
        cover += p if lo - 1e-9 <= exact <= hi + 1e-9 else 0.0
    return cover


def qmc_expectation_within_interval() -> None:
    xs = np.arange(8)
    normal = np.exp(-0.5 * ((xs - 3.2) / 1.5) ** 2)
    skewed = 0.6**xs
    cases = [
        (3, normal / normal.sum(), xs.astype(float)),
        (3, skewed / skewed.sum(), (xs**2).astype(float)),
        (2, np.ones(4) / 4, np.array([0.1, 0.9, 0.3, 0.5])),
    ]
    for n, p, v in cases:
        exact = float(p @ v)
        params = {"n": n, "probabilities": p.tolist(), "values": v.tolist(), "t": 5}
        cover = _mc_interval_holds("monte_carlo_estimation", params, exact, "estimate")
        assert cover >= 8 / math.pi**2 - 1e-9, (n, cover)
    p = np.array([0.1, 0.2, 0.3, 0.4])
    out = run_node("monte_carlo_estimation", {"n": 2, "probabilities": p.tolist(), "values": [0.0, 1.0, 2.0, 3.0], "t": 3}, shots=1000)["estimate"]
    assert out["interval"][0] - 1e-9 <= float(p @ [0, 1, 2, 3]) <= out["interval"][1] + 1e-9, out


def partition_function_matches_exact() -> None:
    from qstudio_nodes.library.advanced import ising_energies

    rng = np.random.default_rng(6)
    h4 = rng.uniform(-1, 1, 4).round(3).tolist()
    c4 = [[0, 1, 0.8], [1, 2, -0.5], [2, 3, 0.6], [0, 3, -0.3]]
    for n, h, cpl, beta in ((3, [0.5, -0.2, 0.1], [[0, 1, 1.0], [1, 2, -0.7]], 0.5), (3, [0.5, -0.2, 0.1], [[0, 1, 1.0], [1, 2, -0.7]], 1.0), (4, h4, c4, 0.4)):
        exact = float(np.exp(-beta * ising_energies(n, h, cpl)).sum())
        _mc_interval_holds("partition_function", {"n": n, "h": h, "couplings": cpl, "beta": beta, "t": 5}, exact, "partition")
    out = run_node("partition_function", {"n": 2, "h": [0.3, -0.4], "couplings": [[0, 1, 0.5]], "beta": 0.7, "t": 4}, shots=1000)["partition"]
    exact = float(np.exp(-0.7 * ising_energies(2, [0.3, -0.4], [[0, 1, 0.5]])).sum())
    assert out["interval"][0] - 1e-9 <= exact <= out["interval"][1] + 1e-9, (out, exact)


def bayes_posterior_matches_classical() -> None:
    net = [
        {"name": "rain", "parents": [], "cpt": [0.2]},
        {"name": "sprinkler", "parents": ["rain"], "cpt": [0.4, 0.01]},
        {"name": "wet", "parents": ["sprinkler", "rain"], "cpt": [0.0, 0.9, 0.8, 0.99]},
    ]

    def joint(x: int) -> float:
        r, s, w = x & 1, (x >> 1) & 1, (x >> 2) & 1
        pr = 0.2 if r else 0.8
        ps = net[1]["cpt"][r] if s else 1 - net[1]["cpt"][r]
        pw1 = net[2]["cpt"][s + 2 * r]
        return pr * ps * (pw1 if w else 1 - pw1)

    _, _, frag = node_fragment("quantum_bayesian_inference", {"network": net, "evidence": {}, "query": ["rain"]})
    probs = np.abs(final_state(frag)) ** 2
    assert max(abs(probs[x] - joint(x)) for x in range(8)) <= 1e-12

    def exact_posterior(evidence: dict[int, int], q: int) -> tuple[float, float]:
        ok = [x for x in range(8) if all((x >> k) & 1 == v for k, v in evidence.items())]
        pe = sum(joint(x) for x in ok)
        return sum(joint(x) for x in ok if (x >> q) & 1) / pe, pe

    for evidence, rounds in (({"wet": 1}, 0), ({"wet": 1, "sprinkler": 0}, 0), ({"wet": 1, "sprinkler": 0}, 1)):
        ev = {["rain", "sprinkler", "wet"].index(k): v for k, v in evidence.items()}
        out = run_node("quantum_bayesian_inference", {"network": net, "evidence": evidence, "query": ["rain"], "amplification": rounds}, shots=20000)["posterior"]
        want, pe = exact_posterior(ev, 0)
        assert within_stderr(out["posterior"]["rain"]["p1"], want, out["accepted_shots"]), (evidence, rounds, out, want)
        theta = math.asin(math.sqrt(pe))
        assert within_stderr(out["acceptance"], math.sin((2 * rounds + 1) * theta) ** 2, 20000), (evidence, rounds, out["acceptance"], pe)


def qpca_matches_classical_pca() -> None:
    from qstudio_nodes.library.advanced import qpca_density

    rng = np.random.default_rng(12)
    data4 = rng.normal(size=(4, 4)) @ np.diag([2.0, 1.0, 0.5, 0.2])
    for params in ({}, {"n": 2, "m": 2, "data": data4.tolist(), "t": 4}):
        _, ctx, frag = node_fragment("quantum_pca", params)
        p = ctx.params
        n, m, t = int(p["n"]), int(p["m"]), int(p["t"])
        probs = register_probs(final_state(frag), list(range(n + m, n + m + t)))
        lam = np.linalg.eigvalsh(qpca_density(p["data"], bool(p["center"]))[0])
        step = 1 / (2**t - 1)
        top = int(max(probs, key=lambda b: probs[b]), 2) * step
        assert abs(top - lam.max()) <= step + 1e-9, (top, lam)
        for e in lam:  # phase estimation: the two clock values around e carry >= 8/pi^2 of e's weight
            nearest = {math.floor(e / step + 1e-9), math.ceil(e / step - 1e-9)}
            near = sum(pr for b, pr in probs.items() if int(b, 2) in nearest)
            assert near >= 8 / math.pi**2 * e - 1e-6, (e, near, lam)
        assert abs(sum(probs.values()) - 1) < 1e-9
    pytest.xfail("quantum PCA's density-matrix exponentiation (exp(-i rho t) from copies of rho) is not implemented: exp(-i rho t) is built from rho's classical Pauli decomposition")


def qrom_lookup_and_state_prep() -> None:
    from qstudio_nodes.base import ExpandContext

    rng = np.random.default_rng(3)
    for n, w in ((1, 2), (2, 3), (3, 4)):
        data = [int(v) for v in rng.integers(0, 2**w, 2**n)]
        u = fragment_operator("qrom", {"n": n, "w": w, "data": data}, {"address": n, "address_out": n, "data": w})
        for addr in range(2**n):
            col = u[:, addr]
            assert abs(abs(col[addr + (data[addr] << n)]) - 1) < 1e-9, (n, addr, data)
        amps = rng.normal(size=2**n) + 1j * rng.normal(size=2**n)
        amps /= np.linalg.norm(amps)
        state = u[:, : 2**n] @ amps
        want = np.zeros(2 ** (n + w), complex)
        for addr in range(2**n):
            want[addr + (data[addr] << n)] = amps[addr]
        assert np.abs(state - want).max() < 1e-9
        impl = default_registry().get("qrom")
        est = impl.resource_estimate(ExpandContext(node_id="a", params={"n": n, "w": w, "data": data}, widths={}, operands={}, inputs={}))
        set_bits = sum(bin(d).count("1") for d in data)
        assert est["qubits"] == n + w and est["gate_counts"].get("mcx" if n > 1 else "cx", 0) == set_bits, est
    for n in (1, 2, 3, 4):  # the State Prep node's rotations mode (row 28 extends it, not a new node)
        amps = rng.normal(size=2**n) + 1j * rng.normal(size=2**n)
        amps /= np.linalg.norm(amps)
        u = fragment_operator("state_prep", {"n": n, "mode": "rotations", "amplitudes": amps.real.tolist(), "amplitudes_imag": amps.imag.tolist()}, {"out": n})
        assert np.abs(u[:, 0] - amps).max() < 1e-9 and np.abs(u.conj().T @ amps - np.eye(2**n)[0]).max() < 1e-9
    assert default_registry().get("state_prep").is_unitary({"mode": "rotations"})


def _ansatz_state(n: int, reps: int, theta: list[float]) -> np.ndarray:
    from qiskit.quantum_info import Statevector

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes.fragment import Fragment
    from qstudio_nodes.library.advanced import emit_gates, hea_gates

    f = Fragment(n)
    emit_gates(f, hea_gates(n, reps), "theta")
    qc, _ = fragment_to_circuit(f)
    return np.asarray(Statevector(qc.assign_parameters(theta)).data)


def variational_evolution_matches_exact() -> None:
    from scipy.linalg import expm

    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms

    raw = [[1.0, "ZZ"], [0.5, "XI"], [0.5, "IX"]]  # 2-site transverse-field Ising chain
    h = hamiltonian_matrix(parse_terms(raw))
    # A generic start: at all-zero parameters the RZ gates act trivially on |0>, the metric is singular there and
    # real-time McLachlan cannot leave the point correctly (0.71 fidelity from |00>; stated on the page).
    start = np.random.default_rng(5).uniform(-1, 1, 8).round(6).tolist()
    psi0 = _ansatz_state(2, 1, start)
    for method, steps in (("varqite", 20), ("varqrte", 10), ("pvqd", 10)):  # VarQITE diverges at dt = 0.1 (stated)
        params = {"n": 2, "hamiltonian": raw, "method": method, "time": 1.0, "steps": steps, "reps": 1, "initial_params": start}
        out = run_node("variational_time_evolution", params, backend="aer_statevector")
        worst = 1.0
        for point in out["trajectory"]["points"]:
            t = point["time"]
            if method == "varqite":
                want = expm(-t * h) @ psi0
                want /= np.linalg.norm(want)
            else:
                want = expm(-1j * t * h) @ psi0
            worst = min(worst, abs(np.vdot(want, _ansatz_state(2, 1, point["params"]))) ** 2)
        assert worst >= 0.99, (method, worst)
    out = run_node("variational_time_evolution", {"n": 2, "hamiltonian": raw, "method": "varqite", "time": 1.0, "steps": 20}, backend="aer_statevector")
    want = expm(-h)[:, 0] / np.linalg.norm(expm(-h)[:, 0])  # imaginary time also works from |00> (all-zero parameters)
    assert abs(np.vdot(want, _ansatz_state(2, 1, out["trajectory"]["points"][-1]["params"]))) ** 2 >= 0.99


def adapt_vqe_exact_with_fewer_parameters() -> None:
    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms

    chains = [  # (Hamiltonian, reference): a Néel reference for the XXZ chain, where |000> is an eigenvector
        ([[-1.0, "ZZI"], [-1.0, "IZZ"], [-1.0, "XII"], [-1.0, "IXI"], [-1.0, "IIX"]], "000"),
        ([[1.0, "XXI"], [1.0, "IXX"], [1.0, "YYI"], [1.0, "IYY"], [0.5, "ZZI"], [0.5, "IZZ"], [0.3, "ZII"], [-0.2, "IIZ"]], "101"),
    ]
    for raw, reference in chains:
        exact = float(np.linalg.eigvalsh(hamiltonian_matrix(parse_terms(raw)))[0])
        out = run_node("adapt_vqe", {"n": 3, "hamiltonian": raw, "reference": reference, "gradient_tolerance": 1e-5}, backend="aer_statevector")["energy"]
        assert abs(out["value"] - exact) <= 1e-6, (raw, out, exact)
        fixed = None  # the smallest RealAmplitudes that gets within 1e-4 (a looser bar than ADAPT's), best of two starts
        for reps in range(1, 6):
            best = min(run_node("vqe", {"n": 3, "hamiltonian": raw, "reps": reps, "optimizer": "lbfgsb", "max_iters": 300}, backend="aer_statevector", seed=s)["energy"]["value"] for s in (7, 8))
            if best - exact <= 1e-4:
                fixed = 3 * (reps + 1)
                break
        assert fixed is None or out["parameters"] < fixed, (raw, out["parameters"], fixed)


def durr_hoyer_finds_minimum() -> None:
    rng = np.random.default_rng(21)
    for n in (3, 4):
        size = 2**n
        paper = math.ceil(22.5 * math.sqrt(size) + 1.4 * math.log2(size) ** 2)
        first_hit = []
        for run in range(20):
            values = rng.permutation(size).astype(float).tolist()
            best = int(np.argmin(values))
            out = run_node("durr_hoyer_minimum", {"n": n, "values": values, "max_queries": 3 * paper, "seed": run}, backend="aer_shots", shots=256)["minimum"]
            hits = [h["queries"] for h in out["history"] if h["index"] == best]
            first_hit.append(hits[0] if hits else math.inf)
        curve = [float(np.mean([q <= b for q in first_hit])) for b in range(0, 3 * paper + 1, max(1, paper // 8))]
        assert all(b >= a for a, b in zip(curve, curve[1:], strict=False))
        at_paper = float(np.mean([q <= paper for q in first_hit]))
        assert at_paper >= 0.5 and curve[-1] >= 0.95, (n, at_paper, curve)


def adiabatic_success_curve() -> None:
    from scipy.linalg import expm

    from qstudio_nodes.library.advanced import ising_energies, pauli_matrix

    n, h, cpl = 3, [0.5, -0.2, 0.1], [[0, 1, 1.0], [1, 2, -0.7]]
    e = ising_energies(n, h, cpl)
    hp = np.diag(e).astype(complex)
    hx = -sum(pauli_matrix("".join("X" if n - 1 - k == q else "I" for k in range(n))) for q in range(n))
    ground = np.isclose(e, e.min())
    curve = []
    for total in (0.5, 2.0, 5.0, 10.0, 20.0):
        steps = max(10, int(10 * total))
        _, _, frag = node_fragment("adiabatic_evolution", {"n": n, "h": h, "couplings": cpl, "time": total, "steps": steps})
        psi = final_state(frag)
        ref = np.ones(2**n, complex) / math.sqrt(2**n)
        fine = 4000
        for k in range(fine):
            s = (k + 0.5) / fine
            ref = expm(-1j * (total / fine) * ((1 - s) * hx + s * hp)) @ ref
        fid = abs(np.vdot(ref, psi)) ** 2
        p_circ, p_exact = float((abs(psi) ** 2)[ground].sum()), float((abs(ref) ** 2)[ground].sum())
        assert fid >= 1 - 1e-3 and abs(p_circ - p_exact) <= 0.01, (total, fid, p_circ, p_exact)
        curve.append(p_circ)
    assert all(b > a for a, b in zip(curve, curve[1:], strict=False)) and curve[-1] >= 0.95, curve
    out = run_node("adiabatic_evolution", {"n": n, "h": h, "couplings": cpl, "time": 5.0, "steps": 50}, shots=4000)["solution"]
    assert within_stderr(out["success_probability"], curve[2], 4000), (out, curve)


COMPONENT_CHECKS: dict[str, Callable[[], None]] = {
    "simon.recovers_mask": simon_recovers_mask,
    "quantum_counting.matches_brute_force": quantum_counting_matches_brute_force,
    "teleportation.fidelity_one": teleportation_fidelity_one,
    "superdense.decodes_all_messages": superdense_decodes_all_messages,
    "entanglement_swapping.bell_fidelity_one": entanglement_swapping_bell_fidelity_one,
    "swap_test.matches_analytic_overlap": swap_test_matches_analytic_overlap,
    "ghz.exact_state": ghz_exact_state,
    "graph_state.stabilizers": graph_state_stabilizers,
    "draper_adder.truth_table": draper_adder_truth_table,
    "trotter.error_scaling": trotter_error_scaling,
    "quantum_walk.matches_exact_simulation": quantum_walk_matches_exact_simulation,
    # Tier 1, batch 2
    "qpe.phase_within_resolution": qpe_phase_within_resolution,
    "amplitude_amplification.matches_formula": amplitude_amplification_matches_formula,
    "amplitude_estimation_qpe_free.covers_known_probabilities": amplitude_estimation_qpe_free_covers_known_probabilities,
    "iqp_embedding.matches_pennylane": lambda: encodings_match_references("iqp"),
    "qaoa_embedding.matches_pennylane": lambda: encodings_match_references("qaoa"),
    "pauli_feature_map.matches_qiskit": lambda: encodings_match_references("pauli"),
    "state_prep.modes_exact": state_prep_modes_exact,
    "integer_comparator.truth_table": lambda: arithmetic_truth_tables("comparator"),
    "phase_adder.truth_table": lambda: arithmetic_truth_tables("adder"),
    "qft_multiplier.truth_table": lambda: arithmetic_truth_tables("multiplier"),
    "hilbert_schmidt_test.matches_analytic": lambda: overlap_tests_match_analytic("hst"),
    "state_fidelity.matches_analytic": lambda: overlap_tests_match_analytic("fidelity"),
    "benchmark_circuits.structure_and_distributions": benchmark_circuits_structure_and_distributions,
    "vqd.matches_exact_spectrum": vqd_matches_exact_spectrum,
    "qaoa_problem.approximation_ratio": qaoa_problem_approximation_ratio,
    "chemistry_ansatz.vqe_reaches_exact": chemistry_ansatz_vqe_reaches_exact,
    "quantum_kernel.symmetric_psd_and_exact": quantum_kernel_symmetric_psd_and_exact,
    "trainable_kernel.aligns_and_classifies": trainable_kernel_aligns_and_classifies,
    "pegasos_qsvc.matches_svm": pegasos_qsvc_matches_svm,
    "qnn_classifier.gradients_and_accuracy": qnn_classifier_gradients_and_accuracy,
    "qnn_regressor.fits_reference": qnn_regressor_fits_reference,
    # Tier 2 (library/advanced.py)
    "hhl.solution_direction": hhl_solution_direction,
    "block_encoding.top_left_block": block_encoding_top_left_block,
    "qsvt.polynomial_of_singular_values": qsvt_polynomial_of_singular_values,
    "hpe.eigenvalues_match_exact": hpe_eigenvalues_match_exact,
    "qdrift.channel_within_bound": qdrift_channel_within_bound,
    "commuting_evolution.exact": commuting_evolution_exact,
    "qmc.expectation_within_interval": qmc_expectation_within_interval,
    "partition_function.matches_exact": partition_function_matches_exact,
    "bayes.posterior_matches_classical": bayes_posterior_matches_classical,
    "qpca.matches_classical_pca": qpca_matches_classical_pca,
    "qrom.lookup_and_state_prep": qrom_lookup_and_state_prep,
    "variational_evolution.matches_exact": variational_evolution_matches_exact,
    "adapt_vqe.exact_with_fewer_parameters": adapt_vqe_exact_with_fewer_parameters,
    "durr_hoyer.finds_minimum": durr_hoyer_finds_minimum,
    "adiabatic.success_curve": adiabatic_success_curve,
}


def components() -> list[tuple[str, str]]:
    """(component id, check id) for every manifest with provenance."""
    return sorted((m.id, m.provenance["check"]) for m in default_registry().manifests() if m.provenance)


def test_every_component_has_its_check() -> None:
    assert {check for _, check in components()} == set(COMPONENT_CHECKS)


@pytest.mark.parametrize(("component", "check"), components())
def test_component(component: str, check: str) -> None:
    COMPONENT_CHECKS[check]()
