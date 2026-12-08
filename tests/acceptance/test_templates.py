"""Acceptance criterion 3: every bundled template runs green on Aer and PennyLane.

The templates are the files the UI ships (templates/workflows), so a
template that breaks fails CI. Each one is checked for its actual purpose,
not only that it runs.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from conftest import ROOT
from qstudio_exec import RunConfig, RunError, run_graph

TEMPLATES = ROOT / "templates" / "workflows"
BACKENDS = ["aer_shots", "pennylane_default"]
H2_GROUND = -1.8572750302023795  # exact electronic ground energy of the template's Hamiltonian


def results(run: dict[str, Any]) -> dict[str, Any]:
    return {f"{r['node']}.{r['port']}": r["value"] for r in run["results"]}


def peak(counts: dict[str, int]) -> tuple[str, float]:
    total = sum(counts.values())
    state = max(counts, key=counts.__getitem__)
    return state, counts[state] / total


def check_peak(port: str, state: str, share: float = 0.85) -> Callable[[dict[str, Any]], None]:
    def check(r: dict[str, Any]) -> None:
        top, p = peak(r[port])
        assert top == state and p >= share, (top, p)

    return check


def check_vqc_grover(r: dict[str, Any]) -> None:
    positives = r["c2o.positives"]
    assert sorted(positives) == ["0011", "0111", "1011", "1111"]
    counts = r["m.counts"]
    assert sum(counts.get(s, 0) for s in positives) / sum(counts.values()) >= 0.9


def check_factors(r: dict[str, Any]) -> None:
    assert r["shor.factors"]["factors"] == [3, 5]


def check_energy(target: float, tolerance: float) -> Callable[[dict[str, Any]], None]:
    def check(r: dict[str, Any]) -> None:
        assert abs(r["vqe.energy"]["value"] - target) <= tolerance, r["vqe.energy"]["value"]

    return check


def check_vqe_demo(r: dict[str, Any]) -> None:
    # Exact ground energy is -√2; with sampled expectations (aer_shots) the
    # optimiser gets within shot noise of a lower bound, not to the exact value.
    assert r["vqe.energy"]["value"] < -1.0


def check_rule_search(r: dict[str, Any]) -> None:
    """The VQC learns "qubits 0 and 1 are 1"; Grover then finds exactly those states (3 and 7)."""
    assert sorted(r["decide.positives"]) == ["011", "111"], r["decide.positives"]
    assert sorted(r["decode.values"]["integers"][:2]) == [3, 7]
    assert sum(r["decode.values"]["probabilities"][:2]) >= 0.9


def check_two_peaks(port: str, states: list[str], share: float) -> Callable[[dict[str, Any]], None]:
    def check(r: dict[str, Any]) -> None:
        counts = r[port]
        assert sum(counts.get(s, 0) for s in states) / sum(counts.values()) >= share, counts

    return check


def check_evaluation(rows: int, metric: str, at_least: float | None = None, above_zero: bool = False) -> Callable[[dict[str, Any]], None]:
    """A QML template: Evaluate ran on the held-out test rows, beside its classical baseline, and the model learned."""

    def check(r: dict[str, Any]) -> None:
        m = r["ev.metrics"]
        assert m["split"] == "test" and m["rows"] == rows, m["rows"]
        assert m["comparison"]["metric"] == ("mse" if metric in ("mse", "r2") else metric) and m["comparison"]["winner"] in ("quantum", "classical", "tie")
        if at_least is not None:
            assert m[metric] >= at_least, (metric, m[metric])
        if above_zero:
            assert m[metric] is not None and m[metric] > 0, (metric, m[metric])

    return check


def check_vqc_iris(r: dict[str, Any]) -> None:
    check_evaluation(30, "accuracy", 0.85)(r)
    boundary = r["ev.metrics"]["decision_boundary"]
    assert len(boundary["z"]) == 20 and boundary["features"] == ["petal_length_cm", "petal_width_cm"]


def check_placement(r: dict[str, Any]) -> None:
    """The heater-placement flagship: an exhaustive truth, every candidate ranked, the model error measured and the
    statement that brute force wins at this size (PROBLEMS.md P4; optimality is reported, not asserted)."""
    rep = r["rank.report"]
    assert rep["exhaustive"] and rep["placements"] == 220
    assert {"qaoa.most_frequent_feasible", "classical.brute_force", "classical.simulated_annealing"} <= set(rep["candidates"])
    assert rep["model_error"]["max_abs"] >= 0 and "cheaper and exact" in rep["statement"]
    assert r["qubo.qubo"]["checks"]["penalty"]["minimum_is_feasible"]


def check_swap_test(r: dict[str, Any]) -> None:
    import math

    # |psi> = Rz(phi) Ry(theta)|0>: amplitudes cos(theta/2) e^(-i phi/2) and sin(theta/2) e^(i phi/2)
    a, b = (0.4, 0.0), (1.3, 0.5)
    ka = (math.cos(a[0] / 2) * complex(math.cos(-a[1] / 2), math.sin(-a[1] / 2)), math.sin(a[0] / 2) * complex(math.cos(a[1] / 2), math.sin(a[1] / 2)))
    kb = (math.cos(b[0] / 2) * complex(math.cos(-b[1] / 2), math.sin(-b[1] / 2)), math.sin(b[0] / 2) * complex(math.cos(b[1] / 2), math.sin(b[1] / 2)))
    exact = abs(ka[0].conjugate() * kb[0] + ka[1].conjugate() * kb[1]) ** 2
    o = r["st.overlap"]
    assert abs(o["overlap"] - exact) <= 5 * o["stderr"] + 0.02, (exact, o)


def check_ghz(r: dict[str, Any]) -> None:
    c = r["m.counts"]
    assert set(c) <= {"0000", "1111"} and min(c.get("0000", 0), c.get("1111", 0)) > 0.4 * sum(c.values()), c


def check_trotter(r: dict[str, Any]) -> None:
    import numpy as np
    from qiskit.quantum_info import SparsePauliOp
    from scipy.linalg import expm

    h = SparsePauliOp.from_list([("ZZ", 1.0), ("XI", 0.5), ("IX", 0.5)]).to_matrix()
    probs = abs(expm(-1j * h)[:, 0]) ** 2
    c = r["m.counts"]
    shots = sum(c.values())
    got = np.array([c.get(format(i, "02b"), 0) / shots for i in range(4)])
    assert 0.5 * float(abs(got - probs).sum()) < 0.06, (got, probs)  # 8 second-order steps + sampling


def check_walk(r: dict[str, Any]) -> None:
    p = r["walk.distribution"]["probabilities"]
    assert len(p) == 8 and abs(sum(p) - 1) < 1e-9 and max(p) < 0.7, p


def check_amplification(r: dict[str, Any]) -> None:
    import math

    # A = RY(1.0) on q0, then RY(1.6) on q1 controlled by q0: a = P(q1 = 1) = sin^2(0.5) sin^2(0.8)
    theta = math.asin(math.sin(0.5) * math.sin(0.8))
    c = r["m.counts"]
    p = sum(v for k, v in c.items() if k[0] == "1") / sum(c.values())
    assert abs(p - math.sin(5 * theta) ** 2) < 0.04, (p, math.sin(5 * theta) ** 2)


def check_ae_interval(r: dict[str, Any]) -> None:
    lo, hi = r["ae.estimate"]["confidence_interval"]
    assert lo <= 0.3 <= hi and hi - lo < 0.02, r["ae.estimate"]


def _tvd(counts: dict[str, int], probs: Any) -> float:
    n = len(next(iter(counts)))
    shots = sum(counts.values())
    return 0.5 * sum(abs(counts.get(format(i, f"0{n}b"), 0) / shots - float(probs[i])) for i in range(2**n))


def _pl_probs(ops: Callable[[], None], n: int) -> list[float]:
    """PennyLane probabilities re-indexed to Qiskit order (wire w = qubit w)."""
    import pennylane as qml

    @qml.qnode(qml.device("default.qubit", wires=n))
    def circ() -> Any:
        ops()
        return qml.probs(wires=list(reversed(range(n))))

    return [float(p) for p in circ()]


def check_iqp_embedding(r: dict[str, Any]) -> None:
    import pennylane as qml

    probs = _pl_probs(lambda: qml.IQPEmbedding([0.3, 1.1, -0.7], wires=range(3)), 3)
    assert _tvd(r["m.counts"], probs) < 0.08, (r["m.counts"], probs)


def check_qaoa_embedding(r: dict[str, Any]) -> None:
    import pennylane as qml

    probs = _pl_probs(lambda: qml.QAOAEmbedding([0.4, 1.2], [[0.1, 0.7, -0.3]], wires=range(2)), 2)
    assert _tvd(r["m.counts"], probs) < 0.08, (r["m.counts"], probs)


def check_pauli_feature_map(r: dict[str, Any]) -> None:
    from qiskit.circuit.library import pauli_feature_map
    from qiskit.quantum_info import Statevector

    probs = Statevector(pauli_feature_map(2, reps=2, paulis=["Z", "XY"]).assign_parameters([0.5, 1.3])).probabilities()
    assert _tvd(r["m.counts"], probs) < 0.08, (r["m.counts"], probs)


def check_quantum_volume(r: dict[str, Any]) -> None:
    import numpy as np
    from qiskit import QuantumCircuit
    from qiskit.circuit.library import UnitaryGate
    from qiskit.quantum_info import Statevector

    from qstudio_nodes.library.circuits import qv_layers

    qc = QuantumCircuit(3)
    for layer in qv_layers(3, 3, 1):
        for qa, qb, mat in layer:
            qc.append(UnitaryGate(mat), [qa, qb])
    probs = Statevector(qc).probabilities()
    heavy = {format(i, "03b") for i in range(8) if probs[i] > np.median(probs)}
    c = r["m.counts"]
    assert sum(v for k, v in c.items() if k in heavy) / sum(c.values()) > 2 / 3 and _tvd(c, probs) < 0.08, (c, probs)


def check_hst(r: dict[str, Any]) -> None:
    import numpy as np

    u = np.array([[np.cos(0.3), -1j * np.sin(0.3)], [-1j * np.sin(0.3), np.cos(0.3)]])
    v = np.diag([np.exp(-0.2j), np.exp(0.2j)])
    exact = abs(np.trace(v.conj().T @ u)) ** 2 / 4
    o = r["hst.overlap"]
    assert abs(o["overlap"] - exact) <= 4 * o["stderr"] + 0.01, (exact, o)


def check_state_fidelity(r: dict[str, Any]) -> None:
    import math

    o = r["fid.fidelity"]
    assert abs(o["fidelity"] - math.cos(0.3) ** 2) <= 4 * o["stderr"] + 0.01, o


def check_vqd(r: dict[str, Any]) -> None:
    e = r["vqd.energies"]["values"]
    assert abs(e[0] + 2**0.5) < 0.1 and abs(e[1] + 1.0) < 0.1, e  # exact: -sqrt(2), -1


def check_vqe_h2_uccsd(r: dict[str, Any]) -> None:
    import numpy as np
    from qiskit.quantum_info import SparsePauliOp

    doc = json.loads((TEMPLATES / "vqe-h2-uccsd.qstudio.json").read_text(encoding="utf-8"))
    terms = next(n for n in doc["graph"]["nodes"] if n["id"] == "vqe")["params"]["hamiltonian"]
    mat = SparsePauliOp.from_list([(p, c) for c, p in terms]).to_matrix()
    sector = [i for i in range(16) if bin(i).count("1") == 2]
    exact = float(np.linalg.eigvalsh(mat[np.ix_(sector, sector)])[0])
    assert abs(r["vqe.energy"]["value"] - exact) < 0.05, (r["vqe.energy"]["value"], exact)


def check_kernel_psd(r: dict[str, Any]) -> None:
    import numpy as np

    k = r["q.kernel"]
    m = np.array(k["matrix"])
    assert k["rows"] == 18 and np.allclose(m, m.T) and k["psd_projected"] and k["min_eigenvalue"] >= -1e-9, k["min_eigenvalue"]


# -- Studio polish round (2026-11-06): templates for components no template used ------------------------------


def _within(estimate: float, exact: float, shots: int, z: float = 4.5) -> bool:
    import math

    return abs(estimate - exact) <= z * math.sqrt(max(exact * (1 - exact), 1e-12) / shots) + 1e-12


def check_hhl(r: dict[str, Any]) -> None:
    import numpy as np

    x = np.linalg.solve(np.array([[1.0, -1 / 3], [-1 / 3, 1.0]]), np.array([1.0, 0.0]))
    exact = x**2 / (x**2).sum()
    s = r["hhl.solution"]
    assert all(_within(g, w, s["accepted_shots"]) for g, w in zip(s["probabilities"], exact, strict=True)), (s, exact)


def check_option_price(r: dict[str, Any]) -> None:
    exact = (35 * 5 + 21 * 10 + 7 * 15 + 1 * 20) / 128  # E[max(S - 95, 0)] on the template's distribution
    lo, hi = r["mc.estimate"]["interval"]
    assert lo - 1e-9 <= exact <= hi + 1e-9, (r["mc.estimate"], exact)


def check_hamiltonian_pe(r: dict[str, Any]) -> None:
    import numpy as np

    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms

    lam = np.linalg.eigvalsh(hamiltonian_matrix(parse_terms([[0.5, "ZZ"], [0.3, "XI"], [0.3, "IX"], [0.1, "II"]])))
    e = r["hpe.energies"]
    peaks = [t for t in e["top"] if t["probability"] >= 0.15]
    assert peaks and all(min(abs(t["energy"] - x) for x in lam) <= e["resolution"] + 1e-9 for t in peaks), (peaks, lam)


def check_partition(r: dict[str, Any]) -> None:
    import numpy as np

    from qstudio_nodes.library.advanced import ising_energies

    exact = float(np.exp(-0.5 * ising_energies(3, [0.5, -0.2, 0.1], [[0, 1, 1.0], [1, 2, -0.7]])).sum())
    lo, hi = r["pf.partition"]["interval"]
    assert lo - 1e-9 <= exact <= hi + 1e-9, (r["pf.partition"], exact)


def check_bayes(r: dict[str, Any]) -> None:
    from qstudio_nodes import default_registry

    net = default_registry().get("quantum_bayesian_inference").manifest.defaults()["network"]
    cpt = {n["name"]: n["cpt"] for n in net}

    def joint(x: int) -> float:  # bit k is node k (rain, sprinkler, wet), as in test_components.py
        rain, spr, wet = x & 1, (x >> 1) & 1, (x >> 2) & 1
        pr = cpt["rain"][0] if rain else 1 - cpt["rain"][0]
        ps = cpt["sprinkler"][rain] if spr else 1 - cpt["sprinkler"][rain]
        pw = cpt["wet"][spr + 2 * rain]
        return pr * ps * (pw if wet else 1 - pw)

    wet = [x for x in range(8) if (x >> 2) & 1]
    pe = sum(joint(x) for x in wet)
    post = r["bayes.posterior"]
    for name, bit in (("rain", 0), ("sprinkler", 1)):
        exact = sum(joint(x) for x in wet if (x >> bit) & 1) / pe
        assert _within(post["posterior"][name]["p1"], exact, post["accepted_shots"]), (name, post, exact)


def check_adiabatic(r: dict[str, Any]) -> None:
    s = r["adia.solution"]
    assert s["best"] in s["ground_states"] and s["success_probability"] >= 0.75, s


def _evolved_probs(terms: list[list[Any]], t: float) -> list[float]:
    import numpy as np
    from scipy.linalg import expm

    from qstudio_nodes.library.advanced import hamiltonian_matrix, parse_terms

    psi = expm(-1j * t * hamiltonian_matrix(parse_terms(terms)))[:, 0]
    return [float(abs(a) ** 2) for a in psi]


def check_qdrift(r: dict[str, Any]) -> None:
    probs = _evolved_probs([[1.0, "ZZ"], [0.5, "XI"], [0.5, "IX"]], 1.0)
    assert _tvd(r["m.counts"], probs) < 0.08, (r["m.counts"], probs)  # qDRIFT's error (TVD about 0.01 at N = 2000, measured) plus shot noise


def check_commuting(r: dict[str, Any]) -> None:
    probs = _evolved_probs([[0.7, "XX"], [-0.4, "YY"], [0.3, "ZZ"]], 1.0)
    assert _tvd(r["m.counts"], probs) < 0.05, (r["m.counts"], probs)


CHECKS: dict[str, Callable[[dict[str, Any]], None]] = {
    "qml-vqc-iris": check_vqc_iris,
    "qml-qsvm-breast-cancer": check_evaluation(20, "accuracy", 0.65),
    "qml-qnn-penguins": check_evaluation(69, "r2", above_zero=True),
    "qml-hybrid-wine": check_evaluation(35, "accuracy", 0.45),
    "grover-search": check_peak("readout.counts", "101"),
    "bitstring-bridge": check_peak("m1.counts", "110"),
    "custom-oracle-grover": check_peak("m.counts", "1011"),
    "vqc-grover": check_vqc_grover,
    "qml-rule-search": check_rule_search,
    "qml-train-run": check_peak("m.counts", "101", 0.95),
    "qml-qaoa-grover": check_two_peaks("m.counts", ["0101", "1010"], 0.85),
    "shor-15": check_factors,
    "shor-nested": check_factors,
    "qpe-t-gate": lambda r: r["qpe.phase"]["phase"] == 0.125 or pytest.fail(str(r["qpe.phase"])),
    "vqe-h2": check_energy(H2_GROUND, 0.02),
    "vqe-zz-x-field": check_vqe_demo,
    "qaoa-maxcut": lambda r: sorted(r["qaoa.best"]) == ["0101", "1010"] or pytest.fail(str(r["qaoa.best"])),
    "bernstein-vazirani": lambda r: r["readout.counts"] == {"1011": 2048} or pytest.fail(str(r["readout.counts"])),
    "dynamic-feedforward": lambda r: r["m.counts"] == {"11": 2048} or pytest.fail(str(r["m.counts"])),
    "mp-lid-driven-cavity": lambda r: check_benchmark(r, "marchi2009"),
    "mp-heated-cavity": lambda r: check_benchmark(r, "de_vahl_davis1983"),
    "mp-lid-driven-cavity-3d": lambda r: check_benchmark(r, "ku1987"),
    "mp-heated-cavity-3d": lambda r: check_benchmark(r, "tric2000"),
    "mp-heater-placement": check_placement,
    # Phase 2.2 Part C, Tier 1 templates (each component's own check is in test_components.py).
    "simon-mask": lambda r: r["simon.mask"]["mask"] == "110" or pytest.fail(str(r["simon.mask"])),
    "quantum-counting": lambda r: r["count.count"]["rounded"] == 1 or pytest.fail(str(r["count.count"])),
    "teleportation": lambda r: r["tele.fidelity"]["fidelity"] == 1.0 or pytest.fail(str(r["tele.fidelity"])),
    "superdense-coding": lambda r: r["sdc.decoded"]["correct"] or pytest.fail(str(r["sdc.decoded"])),
    "entanglement-swapping": lambda r: r["swap.fidelity"]["fidelity"] == 1.0 or pytest.fail(str(r["swap.fidelity"])),
    "swap-test": check_swap_test,
    "ghz-state": check_ghz,
    "graph-state": lambda r: len(r["m.counts"]) == 16 or pytest.fail(str(r["m.counts"])),
    "draper-adder": lambda r: set(r["m.counts"]) == {"11"} or pytest.fail(str(r["m.counts"])),
    "trotter-evolution": check_trotter,
    "quantum-walk": check_walk,
    # Phase 2.2 Part C, Tier 1, batch 2.
    "iterative-qpe": lambda r: r["qpe.phase"]["phase"] == 5 / 16 or pytest.fail(str(r["qpe.phase"])),
    "amplitude-amplification": check_amplification,
    "amplitude-estimation-iterative": check_ae_interval,
    "iqp-embedding": check_iqp_embedding,
    "qaoa-embedding": check_qaoa_embedding,
    "pauli-feature-map": check_pauli_feature_map,
    "amplitude-embedding": lambda r: _tvd(r["m.counts"], [1 / 9, 4 / 9, 4 / 9, 0.0]) < 0.06 or pytest.fail(str(r["m.counts"])),
    "integer-comparator": lambda r: set(r["m.counts"]) == {"1"} or pytest.fail(str(r["m.counts"])),
    "phase-adder": lambda r: set(r["m.counts"]) == {"001"} or pytest.fail(str(r["m.counts"])),
    "qft-multiplier": lambda r: set(r["m.counts"]) == {"0110"} or pytest.fail(str(r["m.counts"])),
    "quantum-volume": check_quantum_volume,
    "hilbert-schmidt-test": check_hst,
    "state-fidelity": check_state_fidelity,
    "vqd-excited-states": check_vqd,
    "qaoa-maxsat": lambda r: r["qaoa.result"]["best_sampled"]["cost"] == 0 or pytest.fail(str(r["qaoa.result"])),
    "vqe-h2-uccsd": check_vqe_h2_uccsd,
    "qml-trainable-kernel": check_evaluation(12, "accuracy", 0.65),
    "qml-pegasos-qsvc": check_evaluation(12, "accuracy", 0.65),
    "qml-qnn-classifier": check_evaluation(12, "accuracy", 0.65),
    "qml-quantum-kernel": check_kernel_psd,
    "mp-channel-mixing-reaction": lambda r: check_grid_study(r, ("mixing_index", "conversion", "pressure_drop")),
    # Studio polish round (2026-11-06).
    "deutsch-jozsa": lambda r: (r["m.counts"] and "000" not in r["m.counts"]) or pytest.fail(str(r["m.counts"])),
    "hhl-linear-solver": check_hhl,
    "monte-carlo-option-pricing": check_option_price,
    "minimum-finding": lambda r: (r["dh.minimum"]["index"] == 3 and r["dh.minimum"]["value"] == 1.0) or pytest.fail(str(r["dh.minimum"])),
    "hamiltonian-phase-estimation": check_hamiltonian_pe,
    "thermal-partition-function": check_partition,
    "bayesian-network": check_bayes,
    "adiabatic-ising": check_adiabatic,
    "circuit-assertions": lambda r: set(r["m.counts"]) == {"000", "111"} or pytest.fail(str(r["m.counts"])),
    "qdrift-evolution": check_qdrift,
    "commuting-evolution": check_commuting,
}

def check_benchmark(r: dict[str, Any], reference: str) -> None:
    """A physics benchmark template: every compared quantity within U + e_ref, observed orders in the frozen band
    (docs/multiphysics/VERIFICATION.md, "M3 benchmarks"), converged on all three grids."""
    m, c = r["metrics.metrics"], r["compare.comparison"]
    assert m["converged"], [g["converged"] for g in m["grids"]]
    assert c["reference"]["id"] == reference and c["compared"] > 0
    assert c["verification_status"] == "verified", c["reasons"]


def check_grid_study(r: dict[str, Any], names: tuple[str, ...]) -> None:
    """A physics template without an external benchmark: each metric carries a three-grid uncertainty whose observed
    order lies in the frozen band (docs/multiphysics/VERIFICATION.md, "M3 benchmarks")."""
    from qstudio_physics.verification import ORDER_BAND

    m = r["metrics.metrics"]
    assert m["converged"], [g["converged"] for g in m["grids"]]
    for name in names:
        unc = m["metrics"][name].get("uncertainty")
        assert unc is not None, (name, m["study"][name]["reason"])
        assert ORDER_BAND[0] <= unc["p"] <= ORDER_BAND[1], (name, unc)


#: Templates a backend refuses by design, and the reason it must give.
REFUSED = {
    ("dynamic-feedforward", "pennylane_default"): "does not support dynamic circuits",
    ("teleportation", "pennylane_default"): "needs dynamic circuits",
    ("entanglement-swapping", "pennylane_default"): "needs dynamic circuits",
    ("iterative-qpe", "pennylane_default"): "needs dynamic circuits",
}


def template_ids() -> list[str]:
    return sorted(p.name.removesuffix(".qstudio.json") for p in TEMPLATES.glob("*.qstudio.json"))


def test_every_template_has_a_check() -> None:
    assert set(template_ids()) == set(CHECKS)


def uses_datasets(template: str) -> bool:
    graph = json.loads((TEMPLATES / f"{template}.qstudio.json").read_text(encoding="utf-8"))["graph"]
    return any(n["type"] == "dataset" for n in graph["nodes"])


def is_physics(template: str) -> bool:
    return template.startswith("mp-")


@pytest.mark.slow
@pytest.mark.parametrize("template", [t for t in template_ids() if is_physics(t)])
def test_physics_template(template: str) -> None:
    """Physics templates are classical and in-process: one run, checked against its benchmark or grid study.
    An Experimental template (its file says why) skips, so it is never marked Verified."""
    doc = json.loads((TEMPLATES / f"{template}.qstudio.json").read_text(encoding="utf-8"))
    if doc.get("experimental"):
        pytest.skip(f"Experimental: {doc['experimental']}")
    run = run_graph(doc["graph"], RunConfig(backends=["menos"]))
    # Every stage output, not only the terminal results: the benchmark check reads field_metrics' metrics too.
    CHECKS[template]({k: v for s in run["stages"] for k, v in (s.get("outputs") or {}).items()})


@pytest.mark.slow
@pytest.mark.parametrize("template", [t for t in template_ids() if uses_datasets(t)])
def test_qml_template_runs_on_menos_with_its_sample_dataset(template: str) -> None:
    """QML templates read real sample datasets (imported into the workspace on first use) and run on MENOS."""
    from qstudio_api.main import datasets

    graph = datasets.resolve_graph("local", json.loads((TEMPLATES / f"{template}.qstudio.json").read_text(encoding="utf-8"))["graph"])
    run = run_graph(graph, RunConfig(backends=["menos"], load_table=lambda sha: datasets.table_by_sha("local", sha)))
    CHECKS[template](results(run))


@pytest.mark.slow
@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("template", [t for t in template_ids() if not uses_datasets(t) and not is_physics(t)])
def test_template_runs(template: str, backend: str) -> None:
    graph = json.loads((TEMPLATES / f"{template}.qstudio.json").read_text(encoding="utf-8"))["graph"]
    refusal = REFUSED.get((template, backend))
    if refusal:
        with pytest.raises(RunError, match=refusal):
            run_graph(graph, RunConfig(backends=[backend]))
        return
    CHECKS[template](results(run_graph(graph, RunConfig(backends=[backend]))))


class _DictCache(dict):  # type: ignore[type-arg]
    def get_many(self, keys: list[str]) -> dict[str, Any]:
        return {k: self[k] for k in keys if k in self}

    def put_many(self, items: dict[str, Any]) -> None:
        self.update(items)


@pytest.mark.slow
def test_heater_placement_pipeline_with_twelve_sites() -> None:
    """Phase 2.0 M7: the heater-placement graph with all twelve sites, 79 + 220 points (247 s measured on the M1 machine).

    The n = 8 grid with every simulation capped at 2000 steps, so the 298 runs fit a CI job. Capped runs are not at
    steady state, so this checks the pipeline (sweeps, point cache, QUBO, QAOA on MENOS, both baselines, the
    exhaustive ranking), not the physics; the measured flagship on n = 16 is ``bench/multiphysics/m7_heater.py``
    (docs/multiphysics/VERIFICATION.md, "M7")."""
    graph = json.loads((TEMPLATES / "mp-heater-placement.qstudio.json").read_text(encoding="utf-8"))["graph"]
    for node in graph["nodes"]:
        if node["type"] == "field_metrics":
            node["params"]["case"].update(n=8, max_steps=2000)
    cache = _DictCache()
    run = run_graph(graph, RunConfig(backends=["menos"], point_cache=cache, conditions={"menos": {"seed": 11}}))
    outputs = {k: v for s in run["stages"] for k, v in (s.get("outputs") or {}).items()}
    check_placement(outputs)
    assert len(cache) == 299  # 1 + 12 + 66 + 220 points, each stored once
    assert outputs["rank.report"]["model_sweep"]["points"] == 79
    qaoa = outputs["qaoa.result"]
    assert (qaoa["n"], qaoa["k"], qaoa["p"], qaoa["mixer"]) == (12, 3, 2, "x")
