"""Phase 2.0 M7: the heater-placement case, the QUBO, the classical solvers, the XY mixer and the ranking.

Fast tests use synthetic objectives or a tiny grid (n = 8, a few hundred steps); the measured flagship
(n = 16, 298 simulations) is ``bench/multiphysics/m7_heater.py`` and the slow test in
``tests/acceptance/test_heater_placement_slow.py``.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from qiskit.circuit.library import RXXGate, RYYGate
from qiskit.quantum_info import Operator, Statevector
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes.fragment import Fragment
from qstudio_nodes.library.qubo import (
    STATEMENT,
    all_bits,
    brute_force,
    build_qubo,
    ising_energy,
    model_value,
    placements,
    qubo_energy,
    rank_report,
    simulated_annealing,
)
from qstudio_nodes.library.variational import _rxx, _ryy, dicke_amplitudes, qaoa_ising
from qstudio_physics import load_limits
from qstudio_physics.cases import (
    HEATER_SITES,
    parse_case,
    run_case,
    scenario,
    site_cells,
)
from qstudio_physics.errors import ScenarioError
from qstudio_physics.scenario import parse_thermal

# -- the case -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("n", [8, 16, 32])
def test_sites_are_twelve_disjoint_segments_of_length_l_over_8(n: int) -> None:
    cells: set[tuple[int, int]] = set()
    for s in range(HEATER_SITES):
        i0, j0, i1, j1 = site_cells(n, s)
        seg = {(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)}
        assert len(seg) == n // 8
        assert not seg & cells
        cells |= seg
        if s < 6:  # bottom row, x ∈ [s/8, (s+1)/8]: cell centres (i − ½)/n
            assert j0 == j1 == 0 and (i0 - 0.5) / n > s / 8 and (i1 - 0.5) / n < (s + 1) / 8
        else:  # left column, y ∈ [(m+1)/8, (m+2)/8]
            m = s - 6
            assert i0 == i1 == 0 and (j0 - 0.5) / n > (m + 1) / 8 and (j1 - 0.5) / n < (m + 2) / 8


def test_a_placement_is_an_ordinary_thermal_scenario() -> None:
    rec = scenario(parse_case({"case": "heater_placement", "n": 16, "active_sites": [0, 5, 9]}))
    scn = parse_thermal(rec, limits=load_limits())
    assert scn.mapping is not None
    heaters = [b for b in rec["blocks"] if b["type"] == "heater"]
    assert [b["rect"] for b in heaters] == [site_cells(16, 0), site_cells(16, 5), site_cells(16, 9)]


@pytest.mark.parametrize("bad", [[12], [1, 1], [-1], "0,1", [0.5]])
def test_bad_site_sets_are_refused(bad: object) -> None:
    with pytest.raises(ScenarioError):
        parse_case({"case": "heater_placement", "n": 16, "active_sites": bad})


def test_n_must_keep_each_site_on_whole_cells() -> None:
    with pytest.raises(ScenarioError):
        parse_case({"case": "heater_placement", "n": 12, "active_sites": [0]})


def test_no_heater_is_derived_not_simulated() -> None:
    out = run_case({"case": "heater_placement", "n": 16, "active_sites": []}, limits=load_limits())
    assert out["metrics"]["J"]["value"] == 0.25
    assert out["grids"][0]["simulated"] is False


def test_a_short_run_is_deterministic_and_reports_j_and_hotspot() -> None:
    rec = {"case": "heater_placement", "n": 8, "active_sites": [2], "max_steps": 300}
    a = run_case(rec, limits=load_limits())
    b = run_case(rec, limits=load_limits())
    assert a["metrics"] == b["metrics"]
    j, hot = a["metrics"]["J"]["value"], a["metrics"]["hotspot"]["value"]
    assert 0 < j < 0.25 and 0 < hot < 1  # warming has started, nowhere reaches the heater's θ = 1


# -- the QUBO -----------------------------------------------------------------------------------------


def _synthetic(n: int, seed: int, three_body: float = 0.0) -> dict[tuple[int, ...], float]:
    """J(S) of every S up to size 3: pairwise, plus an optional three-body term."""
    rng = np.random.default_rng(seed)
    a = rng.normal(-0.02, 0.01, n)
    b = np.triu(rng.normal(0.0, 0.004, (n, n)), 1)
    c = rng.normal(0, 1, (n, n, n))
    out: dict[tuple[int, ...], float] = {}
    for k in range(4):
        for s in itertools.combinations(range(n), k):
            v = 0.25 + sum(a[i] for i in s) + sum(b[i, j] for i, j in itertools.combinations(s, 2))
            if k == 3:
                v += three_body * c[s]
            out[s] = float(v)
    return out


def _points(js: dict[tuple[int, ...], float], sizes: tuple[int, ...]) -> dict[tuple[int, ...], dict[str, float]]:
    return {s: {"J": v} for s, v in js.items() if len(s) in sizes}


def test_the_pairwise_model_reproduces_its_inputs_and_a_pairwise_truth_exactly() -> None:
    js = _synthetic(12, 1)
    q = build_qubo(_points(js, (0, 1, 2)), 12, 3)
    assert q["checks"]["inputs_reproduced_max_abs_error"] < 1e-14
    for s in itertools.combinations(range(12), 3):
        assert model_value(q, s) == pytest.approx(js[s], abs=1e-14)


def test_the_penalty_makes_the_minimum_feasible_and_the_ising_map_is_exact() -> None:
    q = build_qubo(_points(_synthetic(12, 2), (0, 1, 2)), 12, 3)
    assert q["checks"]["penalty"]["bitstrings"] == 4096
    assert q["checks"]["penalty"]["minimum_is_feasible"] is True
    assert q["checks"]["ising_max_abs_error"] < 1e-9
    x = all_bits(12)
    e = qubo_energy(x, np.array(q["linear"]), np.array(q["quadratic"]), q["offset"])
    assert np.allclose(ising_energy(1 - 2 * x, q["ising"]), e)
    feasible = x.sum(axis=1) == 3
    # On feasible bitstrings the penalised QUBO equals the model; elsewhere it costs more than any gain.
    model = qubo_energy(x, np.array(q["objective"]["linear"]), np.array(q["objective"]["quadratic"]), q["objective"]["offset"])
    assert np.allclose(e[feasible], model[feasible])
    assert e[~feasible].min() > e[feasible].min()


def test_a_missing_pair_is_named() -> None:
    pts = _points(_synthetic(5, 3), (0, 1, 2))
    del pts[(1, 3)]
    with pytest.raises(ValueError, match="lacks 1 of the 16"):
        build_qubo(pts, 5, 2)


def test_brute_force_and_seeded_annealing_find_the_model_optimum() -> None:
    js = _synthetic(12, 4)
    q = build_qubo(_points(js, (0, 1, 2)), 12, 3)
    best = min(itertools.combinations(range(12), 3), key=lambda s: js[s])
    bf = brute_force(q)
    assert tuple(bf["sites"]) == best and bf["evaluations"] == 4096
    sa = simulated_annealing(q, sweeps=200, restarts=10, seed=7, t_ratio=1e-4)
    assert tuple(sa["sites"]) == best
    assert sa == {**simulated_annealing(q, sweeps=200, restarts=10, seed=7, t_ratio=1e-4), "runtime_ms": sa["runtime_ms"]}


def test_the_rank_report_measures_the_model_error_against_the_truth() -> None:
    js = _synthetic(8, 5, three_body=0.002)
    q = build_qubo(_points(js, (0, 1, 2)), 8, 3)
    truth = _points(js, (3,))
    best = min(truth, key=lambda s: truth[s]["J"])
    rep = rank_report(truth, q, {"pick": {"sites": list(best)}, "bad": {"sites": [0, 1]}}, None)
    assert rep["exhaustive"] and rep["placements"] == math.comb(8, 3)
    assert rep["candidates"]["pick"]["true_rank"] == 1 and rep["candidates"]["pick"]["gap_to_best"] == 0
    assert rep["candidates"]["bad"]["true_rank"] is None
    err = [model_value(q, s) - truth[s]["J"] for s in truth]
    assert rep["model_error"]["max_abs"] == pytest.approx(max(abs(e) for e in err))
    assert -1 <= rep["model_error"]["kendall_tau"] < 1
    assert rep["statement"] == STATEMENT and "cheaper and exact" in STATEMENT


def test_placements_reads_a_sweep_record() -> None:
    rec = {"kind": "qstudio.sweep/v1", "points": [{"values": {"case.active_sites": [2, 0]}, "value": {"metrics": {"J": {"value": 0.1}}, "converged": True}, "cached": True, "elapsed_ms": 3.0}]}
    assert placements(rec, "J") == {(0, 2): {"J": 0.1, "cached": True, "elapsed_ms": 3.0, "converged": True}}


# -- QAOA circuits ------------------------------------------------------------------------------------


def _unitary(frag: Fragment, theta: list[float]) -> Operator:
    qc, _ = fragment_to_circuit(frag)
    return Operator(qc.assign_parameters({p: theta[i] for i, p in enumerate(qc.parameters)}) if qc.parameters else qc)


@pytest.mark.parametrize("angle", [0.37, -1.2, 2.9])
def test_rxx_and_ryy_decompositions_match_qiskit(angle: float) -> None:
    for build, gate in ((_rxx, RXXGate), (_ryy, RYYGate)):
        f = Fragment(2)
        build(f, 0, 1, angle)
        assert Operator(gate(angle)).equiv(_unitary(f, []))


def test_the_xy_mixer_keeps_the_hamming_weight() -> None:
    n, k = 5, 2
    rng = np.random.default_rng(0)
    h = rng.normal(size=n).tolist()
    jj = [[i, j, float(rng.normal())] for i, j in itertools.combinations(range(n), 2)]
    for init in ("basis", "dicke"):
        f = qaoa_ising(n, h, jj, 2, mixer="xy", init=init, k=k)
        qc, _ = fragment_to_circuit(f)
        state = Statevector(qc.assign_parameters(dict(zip(qc.parameters, rng.uniform(-2, 2, 4), strict=True))))
        weights = [i.bit_count() for i in range(2**n)]
        off = sum(abs(a) ** 2 for i, a in enumerate(state.data) if weights[i] != k)
        assert off < 1e-12


def test_the_dicke_state_is_uniform_over_weight_k() -> None:
    amps = np.array(dicke_amplitudes(6, 3))
    assert np.count_nonzero(amps) == 20 and np.isclose(np.sum(amps**2), 1.0)


def test_the_x_cost_layer_is_the_ising_phase() -> None:
    """At β = 0 the circuit is |+⟩ⁿ times exp(−iγ H): each basis amplitude carries the phase −γ E(z)."""
    n = 3
    h = [0.3, -0.5, 0.2]
    jj = [[0, 1, 0.7], [1, 2, -0.4]]
    gamma = 0.81
    qc, _ = fragment_to_circuit(qaoa_ising(n, h, jj, 1, mixer="x"))
    state = Statevector(qc.assign_parameters(dict(zip(qc.parameters, [gamma, 0.0], strict=True)))).data
    for idx in range(2**n):
        z = [1 - 2 * ((idx >> q) & 1) for q in range(n)]
        e = sum(h[q] * z[q] for q in range(n)) + sum(c * z[i] * z[j] for i, j, c in jj)
        ratio = state[idx] / state[0]
        e0 = sum(h) + sum(c for _, _, c in jj)
        assert np.isclose(ratio, np.exp(-1j * gamma * (e - e0)))


def test_qaoa_pick_is_the_most_frequent_sample_not_the_classical_best_scoring_one() -> None:
    """PLAN.md §10 "M7 as built" item 10: QAOA's pick is its most frequent feasible sample. The best-scoring sample is
    a classical selection that always lands on the model optimum (= brute force); simulating it as "QAOA's pick"
    would credit QAOA with brute force's answer."""
    from qstudio_nodes.library.qubo import picks

    report = {
        "best": {"sites": [0, 1, 5], "J": 0.1},
        "candidates": {
            "qaoa.most_frequent_feasible": {"sites": [1, 10, 11], "J": 0.3, "true_rank": 202},
            "qaoa.best_feasible": {"sites": [0, 5, 11], "J": 0.2, "true_rank": 5},
            "classical.brute_force": {"sites": [0, 5, 11], "J": 0.2, "true_rank": 5},
        },
    }
    out = picks(report)
    assert out["qaoa_pick"]["sites"] == [1, 10, 11] and out["qaoa_pick"]["true_rank"] == 202
    assert "most frequent" in out["qaoa_pick"]["label"]
    assert out["brute_force_pick"]["sites"] == [0, 5, 11]
