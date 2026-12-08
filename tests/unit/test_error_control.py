"""Phase 2.3 M6: error-aware compile and error control, circuit level (docs/middleware/ERROR_CONTROL.md).

Pinned: qiskit 2.5.2, qiskit-aer 0.18.0, qiskit-ibm-runtime 0.50.0. No network, no credentials.
"""

from __future__ import annotations

import copy
import itertools
import math
import re
from pathlib import Path

import numpy as np
import pytest
from qiskit import QuantumCircuit, transpile
from qiskit.circuit import Parameter
from qiskit.circuit.library import CXGate, RZGate, SXGate, XGate
from qiskit.quantum_info import Operator, SparsePauliOp, Statevector
from qiskit.transpiler import InstructionProperties, Target
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel, depolarizing_error
from qiskit_ibm_runtime.fake_provider import FakeManilaV2
from qstudio_middleware.control import capability as cap
from qstudio_middleware.control import dd, layout, readout, twirling, zne
from qstudio_middleware.control.readout import QubitConfusion, ReadoutCalibration, ReadoutMitigationError

ROOT = Path(__file__).resolve().parents[2]
RNG_SEED = 20261104


# ============================================================ helpers


def _cal(pairs: list[tuple[float, float]], shots: int | None = 20000) -> ReadoutCalibration:
    return ReadoutCalibration(tuple(QubitConfusion(a, b, shots, shots) for a, b in pairs))


def _sample(probs: dict[str, float], shots: int, seed: int) -> dict[str, int]:
    keys = list(probs)
    p = np.array([probs[k] for k in keys])
    draw = np.random.default_rng(seed).multinomial(shots, p / p.sum())
    return {k: int(c) for k, c in zip(keys, draw, strict=True) if c}


def _tvd(a: dict[str, float], b: dict[str, float]) -> float:
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b))


CAL4 = [(0.02, 0.05), (0.03, 0.07), (0.01, 0.04), (0.04, 0.06)]
IDEAL4 = {"0000": 0.5, "1111": 0.3, "0101": 0.2}


# ============================================================ readout: recovery


def test_readout_exact_recovery_full_space() -> None:
    cal = _cal(CAL4)
    noisy = readout.apply_readout_noise(IDEAL4, cal)
    res = readout.mitigate_counts({k: v * 1e6 for k, v in noisy.items()}, cal, bootstrap=0)
    assert res.method == "full" and res.converged
    for k in set(res.probabilities) | set(IDEAL4):
        assert res.probabilities.get(k, 0.0) == pytest.approx(IDEAL4.get(k, 0.0), abs=1e-6)


def test_readout_sampled_recovery_valid_probabilities_and_variance() -> None:
    cal = _cal(CAL4)
    noisy = readout.apply_readout_noise(IDEAL4, cal)
    counts = _sample(noisy, 50_000, RNG_SEED)
    res = readout.mitigate_counts(counts, cal, bootstrap=40, seed=1)
    probs = res.probabilities
    assert all(v >= 0 for v in probs.values())
    assert sum(probs.values()) == pytest.approx(1.0, abs=1e-9)
    raw_tvd, mit_tvd = _tvd(res.raw_probabilities, IDEAL4), _tvd(probs, IDEAL4)
    # Stated tolerance: TVD to the ideal ≤ 0.01 at 50k shots, and at least 3x better than raw.
    assert mit_tvd < 0.01 and mit_tvd < raw_tvd / 3, (raw_tvd, mit_tvd)
    assert res.stddev is not None and all(s >= 0 for s in res.stddev.values())
    assert any(s > 0 for s in res.stddev.values())
    assert res.assumptions and "independent" in res.assumptions[0]


def test_mitigated_expectation_with_uncertainty() -> None:
    cal = _cal(CAL4)
    counts = _sample(readout.apply_readout_noise(IDEAL4, cal), 50_000, RNG_SEED + 1)
    ideal = readout.parity_expectation(IDEAL4, [0, 1])
    e = readout.mitigated_expectation(counts, cal, z_on=[0, 1], bootstrap=60, seed=2)
    assert ideal == pytest.approx(0.6)
    assert e.stddev is not None
    assert abs(e.value - ideal) < 4 * e.stddev + 1e-3
    assert abs(e.raw_value - ideal) > 10 * e.raw_stddev  # raw is biased
    assert e.stddev > 0


def test_subspace_path_large_register() -> None:
    n = 14
    cal = _cal([(0.02 + 0.002 * i, 0.04 + 0.001 * i) for i in range(n)])
    rng = np.random.default_rng(RNG_SEED)
    shots = 20_000
    # GHZ ideal; apply independent flips per shot (forward model without the 2^14 vector)
    prep = rng.integers(0, 2, size=shots)
    bits = np.repeat(prep[:, None], n, axis=1)
    p01 = np.array([q.p01 for q in cal.qubits])
    p10 = np.array([q.p10 for q in cal.qubits])
    flip = rng.random((shots, n)) < np.where(bits == 1, p10, p01)
    read = bits ^ flip
    counts: dict[str, int] = {}
    for row in read:
        key = "".join(str(b) for b in row[::-1])  # column i = bit i -> rightmost
        counts[key] = counts.get(key, 0) + 1
    res = readout.mitigate_counts(counts, cal, bootstrap=5, seed=3)
    assert res.method == "subspace" and res.converged
    good = res.probabilities.get("0" * n, 0) + res.probabilities.get("1" * n, 0)
    raw_good = res.raw_probabilities.get("0" * n, 0) + res.raw_probabilities.get("1" * n, 0)
    assert raw_good < 0.7
    assert good > 0.97, good
    assert sum(res.probabilities.values()) == pytest.approx(1.0, abs=1e-9)


def test_subspace_matches_full_on_small_register() -> None:
    cal = _cal(CAL4)
    counts = _sample(readout.apply_readout_noise(IDEAL4, cal), 30_000, RNG_SEED + 2)
    full = readout.mitigate_counts(counts, cal, method="full", bootstrap=0)
    sub = readout.mitigate_counts(counts, cal, method="subspace", hamming_cutoff=None, bootstrap=0)
    for k in IDEAL4:
        assert sub.probabilities[k] == pytest.approx(full.probabilities[k], abs=2e-3)


def test_solver_reports_non_convergence() -> None:
    cal = _cal(CAL4)
    counts = _sample(readout.apply_readout_noise(IDEAL4, cal), 5_000, RNG_SEED)
    res = readout.mitigate_counts(counts, cal, method="subspace", max_iter=1, tol=1e-15, bootstrap=0)
    assert not res.converged and res.warnings


# ============================================================ readout: calibration and limits


def test_calibration_constructors() -> None:
    cal = readout.calibration_from_prep_counts([{"0": 980, "1": 20}], [{"0": 50, "1": 950}])
    assert cal.qubits[0].p01 == pytest.approx(0.02) and cal.qubits[0].p10 == pytest.approx(0.05)
    cal2 = readout.calibration_from_all_states({"00": 900, "01": 60, "10": 40}, {"11": 880, "10": 70, "01": 50})
    # bit 0 is the rightmost character
    assert cal2.qubits[0].p01 == pytest.approx(0.06) and cal2.qubits[1].p01 == pytest.approx(0.04)
    assert cal2.qubits[0].p10 == pytest.approx(0.07) and cal2.qubits[1].p10 == pytest.approx(0.05)


def test_limits_behave_as_documented() -> None:
    one = _cal([(0.03, 0.06)])
    noisy = readout.apply_readout_noise({"1": 1.0}, one)
    r1 = readout.mitigate_counts({k: v * 1e5 for k, v in noisy.items()}, one, bootstrap=0)
    assert r1.method == "full" and r1.probabilities["1"] == pytest.approx(1.0, abs=1e-6)

    with pytest.raises(ReadoutMitigationError, match="no measured qubits"):
        readout.mitigate_counts({"": 100}, ReadoutCalibration(()))
    with pytest.raises(ReadoutMitigationError, match="nothing to mitigate"):
        readout.mitigate_counts({}, one)
    assert readout.choose_method(readout.FULL_SPACE_MAX_QUBITS) == "full"
    assert readout.choose_method(readout.FULL_SPACE_MAX_QUBITS + 1) == "subspace"
    with pytest.raises(ReadoutMitigationError, match="full-space path is limited"):
        readout.choose_method(readout.FULL_SPACE_MAX_QUBITS + 1, "full")
    with pytest.raises(ReadoutMitigationError, match="limited to 64"):
        readout.choose_method(readout.HARD_MAX_QUBITS + 1)
    with pytest.raises(ReadoutMitigationError, match="calibration covers"):
        readout.mitigate_counts({"00": 10}, one)
    with pytest.raises(ReadoutMitigationError, match="dominated by noise"):
        readout.mitigate_counts({"0": 10}, _cal([(0.3, 0.25)]))
    with pytest.raises(ReadoutMitigationError, match="not invertible"):
        readout.mitigate_counts({"0": 10}, _cal([(0.5, 0.5)]))
    n = 13
    many = {format(i, f"0{n}b"): 1 for i in range(readout.SUBSPACE_MAX_STATES + 1)}
    with pytest.raises(ReadoutMitigationError, match="subspace limit"):
        readout.mitigate_counts(many, _cal([(0.01, 0.02)] * n), bootstrap=0)
    with pytest.raises(ReadoutMitigationError, match="not binary"):
        readout.mitigate_counts({"0x1": 3}, one)


# ============================================================ readout: correlated detector

P_IND = [(0.02, 0.05), (0.03, 0.06), (0.02, 0.04)]


def _readout_dist(prepared: str, corr: float) -> dict[str, float]:
    """3-qubit readout: independent flips; with probability ``corr``, when bits 0 and 1 are both
    prepared 1, both read 0 together (a correlated event)."""
    n = len(prepared)

    def indep(prep: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for r in itertools.product("01", repeat=n):
            key = "".join(r)
            p = 1.0
            for i in range(n):
                p01, p10 = P_IND[i]
                s, m = prep[-1 - i], key[-1 - i]
                e = p10 if s == "1" else p01
                p *= e if s != m else 1 - e
            out[key] = p
        return out

    base = indep(prepared)
    if corr and prepared[-1] == "1" and prepared[-2] == "1":
        jumped = indep(prepared[:-2] + "00")
        return {k: (1 - corr) * base[k] + corr * jumped[k] for k in base}
    return base


def _calibration_isolated(shots: int, seed: int) -> ReadoutCalibration:
    rng = np.random.default_rng(seed)
    p0, p1 = [], []
    for p01, p10 in P_IND:
        e0 = int(rng.binomial(shots, p01))
        e1 = int(rng.binomial(shots, p10))
        p0.append({"0": shots - e0, "1": e0})
        p1.append({"0": e1, "1": shots - e1})
    return readout.calibration_from_prep_counts(p0, p1)


@pytest.mark.parametrize("corr,expect", [(0.0, False), (0.08, True)])
def test_correlated_readout_detector(corr: float, expect: bool) -> None:
    shots = 20_000
    cal = _calibration_isolated(shots, RNG_SEED)
    states = readout.joint_preparations(3)
    assert states[:2] == ["000", "111"] and "011" in states
    joint = {s: _sample(_readout_dist(s, corr), shots, RNG_SEED + i) for i, s in enumerate(states)}
    rep = readout.detect_correlated_readout(joint, cal)
    assert rep.flagged is expect
    assert (rep.warning is not None) is expect
    if expect:
        assert {c.prepared for c in rep.checks if c.flagged} == {"111", "011"}


# ============================================================ ZNE

THETA_CIRCUIT_DEPTH = 3


def _zne_circuit() -> QuantumCircuit:
    qc = QuantumCircuit(2)
    qc.ry(0.3, 0)
    qc.ry(0.2, 1)
    for _ in range(THETA_CIRCUIT_DEPTH):
        qc.cx(0, 1)
        qc.rx(0.25, 1)
        qc.cx(1, 0)
        qc.ry(0.15, 0)
    return qc


def _noise(p1: float, p2: float) -> NoiseModel:
    nm = NoiseModel()
    nm.add_all_qubit_quantum_error(depolarizing_error(p1, 1), ["rx", "ry"])
    nm.add_all_qubit_quantum_error(depolarizing_error(p2, 2), ["cx"])
    return nm


def _executor(nm: NoiseModel, seed: int) -> zne.Executor:
    """Runs each circuit with its own simulator seed: one shared seed would correlate the shot
    noise between scale factors and understate the extrapolation's variance."""

    def run(circs: list[QuantumCircuit], shots: int) -> list[tuple[float, float]]:
        out = []
        for i, c in enumerate(circs):
            m = c.copy()
            m.measure_all()
            sim = AerSimulator(noise_model=nm, seed_simulator=seed * 1000 + i)
            out.append(zne.parity_from_counts(sim.run(m, shots=shots).result().get_counts(), [0, 1]))
        return out

    return run


def _exact_noisy(nm: NoiseModel, qc: QuantumCircuit) -> float:
    c = qc.copy()
    c.save_expectation_value(SparsePauliOp("ZZ"), [0, 1])  # type: ignore[attr-defined]
    return float(AerSimulator(method="density_matrix", noise_model=nm).run(c).result().data()["expectation_value"])


IDEAL_ZZ = float(Statevector(_zne_circuit()).expectation_value(SparsePauliOp("ZZ")).real)


@pytest.mark.parametrize("method", ["global", "local"])
@pytest.mark.parametrize("scale", [1.0, 3.0, 5.0, 2.5])
def test_folding_preserves_unitary(method: str, scale: float) -> None:
    qc = _zne_circuit()
    folded, achieved = zne.fold(qc, scale, method, seed=4)
    assert Operator(folded).equiv(Operator(qc))
    d = qc.size()
    assert folded.size() == pytest.approx(achieved * d)
    assert abs(achieved - scale) <= 1.0 / d + 1e-12


def test_folding_refusals_and_measurements() -> None:
    qc = _zne_circuit()
    qc.measure_all()
    folded, _ = zne.fold_global(qc, 3)
    assert folded.count_ops()["measure"] == 2 and folded.data[-1].operation.name == "measure"
    bad = QuantumCircuit(1, 1)
    bad.h(0)
    bad.measure(0, 0)
    bad.x(0)
    with pytest.raises(zne.ZNEError, match="after a measurement"):
        zne.fold_global(bad, 3)
    with pytest.raises(zne.ZNEError, match="≥ 1"):
        zne.fold_global(_zne_circuit(), 0.5)


def test_extrapolators_exact_on_their_models() -> None:
    lam = [1.0, 2.0, 3.0]
    err = [1e-3] * 3
    assert zne.extrapolate(lam, [0.9 - 0.1 * x for x in lam], err, "linear").estimate == pytest.approx(0.9)
    quad = [0.8 - 0.1 * x + 0.01 * x * x for x in lam]
    r = zne.extrapolate(lam, quad, err, "richardson")
    assert r.estimate == pytest.approx(0.8)
    assert r.stderr == pytest.approx(1e-3 * math.sqrt(sum(g * g for g in r.coefficients)))
    assert zne.extrapolate(lam, [0.9 * math.exp(-0.2 * x) for x in lam], err, "exponential").estimate == pytest.approx(0.9)
    with pytest.raises(zne.ZNEError, match="exponential fit refused"):
        zne.extrapolate(lam, [0.1, 0.0, -0.1], err, "exponential")


def test_zne_reduces_bias_under_moderate_depolarizing_noise() -> None:
    nm = _noise(0.002, 0.02)
    res = zne.zne_estimate(_zne_circuit(), _executor(nm, 7), scale_factors=(1, 3, 5), shots=20_000)
    raw_bias = abs(res.raw_value - IDEAL_ZZ)
    zne_bias = abs(res.estimate - IDEAL_ZZ)
    assert raw_bias > 10 * res.raw_stderr  # the noise gives a resolvable bias
    assert zne_bias < raw_bias / 4  # ZNE removes most of it ...
    assert zne_bias < 3 * res.stderr + 0.01  # ... and agrees with the ideal within its uncertainty
    assert res.stderr > res.raw_stderr  # ... at the price of variance
    assert res.num_circuits == 3 and res.total_shots == 60_000 and res.shot_overhead == 3.0
    assert res.max_depth_factor >= 4.5


def test_zne_does_not_help_with_too_few_shots() -> None:
    nm = _noise(0.002, 0.02)
    exact_raw_bias = abs(_exact_noisy(nm, _zne_circuit()) - IDEAL_ZZ)
    raw_err, zne_err, stderrs = [], [], []
    for seed in range(30):
        res = zne.zne_estimate(_zne_circuit(), _executor(nm, 100 + seed), scale_factors=(1, 3, 5), shots=100)
        raw_err.append(res.raw_value - IDEAL_ZZ)
        zne_err.append(res.estimate - IDEAL_ZZ)
        stderrs.append(res.stderr)
    rmse_raw = math.sqrt(float(np.mean(np.square(raw_err))))
    rmse_zne = math.sqrt(float(np.mean(np.square(zne_err))))
    # At 100 shots per point the extrapolation's own noise exceeds the whole bias it removes,
    # so its root-mean-square error over 30 seeds is worse than doing nothing.
    assert float(np.mean(stderrs)) > exact_raw_bias
    assert rmse_zne > rmse_raw, (rmse_raw, rmse_zne)


def test_zne_does_not_recover_ideal_under_strong_noise() -> None:
    nm = _noise(0.01, 0.15)
    rich = zne.zne_estimate(_zne_circuit(), _executor(nm, 7), scale_factors=(1, 3, 5), shots=20_000)
    lin = zne.zne_estimate(_zne_circuit(), _executor(nm, 7), scale_factors=(1, 3, 5), shots=20_000, extrapolator="linear")
    # Signal at λ = 3, 5 is nearly gone: the estimate stays far from the ideal, many σ away.
    assert abs(rich.estimate - IDEAL_ZZ) > 5 * rich.stderr
    assert abs(rich.estimate - IDEAL_ZZ) > 0.2
    # A linear extrapolator (wrong model for exponential decay) barely moves the raw value.
    assert abs(lin.estimate - IDEAL_ZZ) > 0.8 * abs(lin.raw_value - IDEAL_ZZ)


def test_zne_off_by_default() -> None:
    assert zne.ZNE_DEFAULT_ENABLED is False and zne.ZNEConfig().enabled is False

    def boom(circs: list[QuantumCircuit], shots: int) -> list[tuple[float, float]]:
        raise AssertionError("must not run")

    assert zne.maybe_zne(zne.ZNEConfig(), _zne_circuit(), boom) is None


# ============================================================ twirling


def test_twirled_circuits_are_equivalent_and_seeded() -> None:
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.cx(0, 1)
    qc.rz(0.4, 1)
    qc.cz(1, 2)
    qc.cx(2, 0)
    res = twirling.twirl(qc, num_twirls=5, seed=11, shots=1000)
    assert res.num_twirls == 5 and len(res.circuits) == 5 and res.twirled_gate_count == 3
    assert res.shots_per_twirl == 200 and res.total_shots == 1000 and res.circuit_overhead == 5
    ref = Operator(qc)
    for c in res.circuits:
        assert Operator(c).equiv(ref)
    again = twirling.twirl(qc, num_twirls=5, seed=11, shots=1000)
    assert [c.data for c in again.circuits] == [c.data for c in res.circuits]
    assert len({str(c.data) for c in res.circuits}) > 1
    assert res.benefit_label == "benefit not measured in Studio; supported by published literature"


def test_twirling_off_by_default_and_no_2q_gates() -> None:
    assert twirling.TwirlConfig().enabled is False
    assert twirling.maybe_twirl(twirling.TwirlConfig(), QuantumCircuit(1), 100) is None
    qc = QuantumCircuit(1)
    qc.h(0)
    res = twirling.twirl(qc, num_twirls=4)
    assert res.num_twirls == 1 and "no two-qubit gates" in res.note


# ============================================================ dynamical decoupling


def _idle_circuit() -> QuantumCircuit:
    qc = QuantumCircuit(3)
    qc.x(0)
    qc.h(1)
    for _ in range(4):
        qc.cx(1, 2)
        qc.rz(0.3, 2)
    qc.cx(0, 1)
    return qc


def test_dd_padding_preserves_unitary() -> None:
    target = FakeManilaV2().target
    tc = transpile(_idle_circuit(), target=target, seed_transpiler=1, optimization_level=1)
    res = dd.apply_dd(tc, target)
    assert res.status == "applied" and res.circuit is not None
    assert res.dd_gates_added >= 2 and res.circuit.count_ops().get("delay", 0) > 0
    assert Operator(res.circuit).equiv(Operator(tc))  # delays are identities
    assert res.benefit_label == cap.BENEFIT_NOT_MEASURED


def test_dd_without_timing_data_is_unsupported() -> None:
    t = Target(num_qubits=3)
    t.add_instruction(CXGate(), {(0, 1): InstructionProperties(error=0.01), (1, 2): InstructionProperties(error=0.01)})
    t.add_instruction(XGate(), {(q,): InstructionProperties(error=1e-4) for q in range(3)})
    t.add_instruction(SXGate(), {(q,): InstructionProperties(error=1e-4) for q in range(3)})
    t.add_instruction(RZGate(Parameter("t")), {(q,): InstructionProperties(error=0.0) for q in range(3)})
    tc = transpile(_idle_circuit(), target=t, seed_transpiler=1)
    res = dd.apply_dd(tc, t)
    assert res.status == "unsupported" and res.reason.startswith(dd.UNSUPPORTED_NO_TIMING) and res.circuit is None
    assert dd.apply_dd(tc, None).status == "unsupported"
    # XY4 needs a Y gate with a duration; this target has none
    target = FakeManilaV2().target
    tc2 = transpile(_idle_circuit(), target=target, seed_transpiler=1)
    assert dd.apply_dd(tc2, target, sequence="XY4").status == "unsupported"


# ============================================================ layout


def _chain_circuit() -> QuantumCircuit:
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(1, 2)
    qc.measure_all()
    return qc


def test_layout_cost_terms_by_hand() -> None:
    target = FakeManilaV2().target
    routed = QuantumCircuit(5, 2)
    routed.cx(0, 1)
    routed.swap(1, 2)
    routed.measure(0, 0)
    routed.measure(2, 1)
    c = layout.layout_cost(routed, target)
    e01, e12 = layout.edge_error(target, 0, 1), layout.edge_error(target, 1, 2)
    assert e01 is not None and e12 is not None
    m0, m2 = target["measure"][(0,)].error, target["measure"][(2,)].error
    assert c.two_qubit == pytest.approx(e01) and c.routing == pytest.approx(3 * e12)
    assert c.readout == pytest.approx(m0 + m2) and c.total == pytest.approx(e01 + 3 * e12 + m0 + m2)
    assert c.swap_count == 1 and c.measured_physical_qubits == (0, 2) and c.complete
    unknown = QuantumCircuit(5)
    unknown.cx(0, 4)  # not an edge of the chain
    assert not layout.layout_cost(unknown, target).complete
    assert math.isnan(layout.layout_cost(unknown, target).total)


def test_layout_avoids_a_very_bad_measure_qubit() -> None:
    target = FakeManilaV2().target
    qc = _chain_circuit()
    sabre_only = layout.choose_layout(qc, target, candidates=("sabre",))
    bad = sabre_only.chosen.cost.measured_physical_qubits[0]
    worse = copy.deepcopy(target)
    p = worse["measure"][(bad,)]
    worse.update_instruction_properties("measure", (bad,), InstructionProperties(duration=p.duration, error=0.45))
    choice = layout.choose_layout(qc, worse)
    assert bad not in choice.chosen.cost.measured_physical_qubits
    final = choice.circuit.layout.initial_index_layout(filter_ancillas=True)[: qc.num_qubits]
    assert bad not in final
    table = choice.table()
    assert {r["candidate"] for r in table} == set(layout.CANDIDATES)
    assert sum(1 for r in table if r["chosen"]) == 1
    for r in table:
        assert r["total"] == pytest.approx(r["readout"] + r["two_qubit"] + r["routing"])
    # the noise-unaware SABRE candidate keeps the bad qubit, so the cost is what moved the layout
    assert bad in next(r for r in table if r["candidate"] == "sabre")["measured_physical_qubits"]


# ============================================================ capability matrix


def test_provider_option_paths_exist_in_runtime_0_50_0() -> None:
    """Contract test: every provider option path Studio names exists on the installed classes."""
    import qiskit_ibm_runtime

    assert qiskit_ibm_runtime.__version__ == "0.50.0"
    result = cap.verify_provider_option_paths()
    assert result and all(result.values()), [k for k, v in result.items() if not v]
    from qiskit_ibm_runtime.options import EstimatorOptions, SamplerOptions

    e = EstimatorOptions()
    e.resilience.measure_mitigation = True
    e.resilience.zne_mitigation = True
    e.dynamical_decoupling.enable = True
    e.dynamical_decoupling.sequence_type = "XY4"
    e.twirling.enable_gates = True
    assert not hasattr(SamplerOptions(), "resilience")


def test_capability_matrix_shape_and_rules() -> None:
    m = cap.CAPABILITY_MATRIX
    pairs = {(c.technique, c.backend_class) for c in m}
    assert len(pairs) == len(m) == len(cap.TECHNIQUES) * len(cap.BACKEND_CLASSES)
    for c in m:
        assert c.status in cap.STATUSES and c.reason and c.evidence
    for t in ("dynamical_decoupling", "pauli_twirling"):
        for bc in cap.BACKEND_CLASSES:
            assert cap.get_capability(t, bc).benefit_label == "benefit not measured in Studio; supported by published literature"
    for t in ("zne", "pauli_twirling"):
        assert not any(cap.get_capability(t, bc).default_on for bc in cap.BACKEND_CLASSES)
    legal = {"automated_recipe_selection", "context_aware_dd", "constant_cost_readout_mitigation"}
    assert set(cap.release_excluded()) == legal
    for c in m:
        if c.technique in legal:
            assert c.status == "needs_legal_review" and not c.default_on and c.release_excluded
            assert c.implemented_in is None
    assert cap.get_capability("readout_mitigation_expectations", "ibm_hardware").provider_options == (
        "EstimatorOptions.resilience.measure_mitigation",
    )
    assert "readout_mitigation_distributions" in cap.defaults_for("ibm_hardware")
    assert "zne" not in cap.defaults_for("simulator_noisy")
    assert cap.get_capability("dynamical_decoupling", "simulator_noisy").status == "unsupported"
    md = cap.matrix_markdown()
    assert md.count("\n") == len(cap.TECHNIQUES) + 1


def test_capability_evidence_ids_exist_in_ledger() -> None:
    text = (ROOT / "docs/middleware/EVIDENCE_LEDGER.md").read_text(encoding="utf-8")
    rows = set(re.findall(r"^\| (\d+[a-z]?) \|", text, flags=re.M))
    for c in cap.CAPABILITY_MATRIX:
        for ev in c.evidence:
            mt = re.fullmatch(r"ledger §2 row (\w+)", ev)
            if mt:
                assert mt.group(1) in rows, ev
            else:
                assert ev in ("ledger §3", "ledger §4"), ev
