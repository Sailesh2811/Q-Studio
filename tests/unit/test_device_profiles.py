"""Phase 2.3 M5: Device Profiles, noise models from snapshots, drift (docs/middleware/DEVICE_PROFILES.md).

Only the 5-qubit FakeManilaV2 is instantiated here (memory); the two large
devices are read from their recorded fixtures. No network, no credentials.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from qiskit import QuantumCircuit, transpile
from qiskit.providers.fake_provider import GenericBackendV2
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel
from qiskit_ibm_runtime.fake_provider import FakeManilaV2
from qstudio_middleware.profiles import (
    DEFAULT_DRIFT_FLAG_REL,
    NOISE_MODEL_OMISSIONS,
    PULSE_DATA_IMPLEMENTED,
    SOURCE_LIVE,
    SOURCE_SDK_SNAPSHOT,
    DeviceProfile,
    MemoryProfileStore,
    ProfileError,
    ProfileStore,
    PulseData,
    diff,
    from_backend,
    noise_model,
    snapshot_backend,
    to_target,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "device_profiles"
FIXTURE_NAMES = ("FakeSherbrooke", "FakeTorino", "FakeManilaV2")
SCHEMA_KEYS = {
    "schema_version", "backend", "source", "source_detail", "fetched_at", "calibration_date", "num_qubits",
    "qubits", "gates", "coupling_map", "basis_gates", "dt", "timing_constraints", "unavailable", "content_hash",
}  # fmt: skip


@pytest.fixture(scope="module")
def manila() -> FakeManilaV2:
    return FakeManilaV2()


@pytest.fixture(scope="module")
def manila_profile(manila: FakeManilaV2) -> DeviceProfile:
    return from_backend(manila)


def load_fixture(name: str) -> tuple[dict[str, Any], DeviceProfile]:
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    return data, DeviceProfile.from_dict(data["snapshot"])


def bell() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure([0, 1], [0, 1])
    return qc


def tvd(a: dict[str, int], b: dict[str, int]) -> float:
    na, nb = sum(a.values()), sum(b.values())
    return 0.5 * sum(abs(a.get(k, 0) / na - b.get(k, 0) / nb) for k in set(a) | set(b))


# --------------------------------------------------------------------------- snapshot


def test_snapshot_schema_and_values_come_from_the_backend(manila: FakeManilaV2, manila_profile: DeviceProfile) -> None:
    d = manila_profile.to_dict()
    assert set(d) == SCHEMA_KEYS
    assert d["source"] == SOURCE_SDK_SNAPSHOT
    assert d["source_detail"].startswith("qiskit_ibm_runtime.fake_provider.FakeManilaV2, qiskit-ibm-runtime ")
    assert d["num_qubits"] == 5 and len(d["qubits"]) == 5
    target, props = manila.target, manila.properties()
    assert d["calibration_date"] == props.last_update_date.isoformat()
    q0 = manila_profile.qubits[0]
    assert q0.T1 == target.qubit_properties[0].t1 and q0.T2 == target.qubit_properties[0].t2  # seconds
    assert q0.frequency == target.qubit_properties[0].frequency  # Hz
    assert 1e-6 < q0.T1 < 1e-2 and 1e9 < q0.frequency < 1e10  # SI units, not µs / GHz
    assert q0.readout_error == target["measure"][(0,)].error
    assert q0.prob_meas0_prep1 == props.qubit_property(0)["prob_meas0_prep1"][0]
    assert q0.prob_meas1_prep0 == props.qubit_property(0)["prob_meas1_prep0"][0]
    cx = manila_profile.gate("cx", (0, 1))
    assert cx is not None
    assert cx.error == target["cx"][(0, 1)].error and cx.duration == target["cx"][(0, 1)].duration
    assert d["coupling_map"] == sorted([list(e) for e in manila.coupling_map.get_edges()])
    assert d["basis_gates"] == sorted(target.operation_names)
    assert d["dt"] == manila.dt
    assert d["timing_constraints"] == {"granularity": 16, "min_length": 64, "pulse_alignment": 16, "acquire_alignment": 16}


def test_round_trip_and_content_hash(manila_profile: DeviceProfile) -> None:
    d = json.loads(json.dumps(manila_profile.to_dict()))
    back = DeviceProfile.from_dict(d)
    assert back == manila_profile and back.content_hash == d["content_hash"]
    # fetched_at is not part of the hash; data is
    later = dataclasses.replace(manila_profile, fetched_at="2030-01-01T00:00:00+00:00")
    assert later.content_hash == manila_profile.content_hash
    q = dataclasses.replace(manila_profile.qubits[0], T1=1.0)
    assert dataclasses.replace(manila_profile, qubits=(q, *manila_profile.qubits[1:])).content_hash != manila_profile.content_hash


def test_from_dict_refuses_tampering_and_bad_schema(manila_profile: DeviceProfile) -> None:
    d = manila_profile.to_dict()
    d["qubits"][0]["T1"] = 1.0
    with pytest.raises(ProfileError, match="content_hash mismatch"):
        DeviceProfile.from_dict(d)
    assert DeviceProfile.from_dict(d, verify=False).qubits[0].T1 == 1.0
    with pytest.raises(ProfileError, match="unknown"):
        DeviceProfile.from_dict({**manila_profile.to_dict(), "extra": 1})
    with pytest.raises(ProfileError, match="source"):
        DeviceProfile.from_dict({**manila_profile.body(), "source": "guessed"})
    with pytest.raises(ProfileError, match="schema_version"):
        DeviceProfile.from_dict({**manila_profile.body(), "schema_version": 99})


def test_absent_values_are_null_and_listed_never_defaulted() -> None:
    generic = GenericBackendV2(num_qubits=3, seed=7)
    with pytest.raises(ProfileError, match="pass source"):
        from_backend(generic)
    p = from_backend(generic, source=SOURCE_LIVE, source_detail="test: qiskit GenericBackendV2")
    assert p.calibration_date is None and "calibration_date" in p.unavailable
    for q in p.qubits:
        assert q.prob_meas0_prep1 is None and f"qubits[{q.index}].prob_meas0_prep1" in p.unavailable
        assert q.prob_meas1_prep0 is None and f"qubits[{q.index}].prob_meas1_prep0" in p.unavailable


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_every_null_is_listed_in_unavailable_and_nothing_else(name: str) -> None:
    _, p = load_fixture(name)
    nulls = {"calibration_date"} if p.calibration_date is None else set()
    nulls |= {"dt"} if p.dt is None else set()
    nulls |= {"coupling_map"} if p.coupling_map is None else set()
    for q in p.qubits:
        nulls |= {f"qubits[{q.index}].{f}" for f in ("T1", "T2", "readout_error", "prob_meas0_prep1", "prob_meas1_prep0", "frequency") if getattr(q, f) is None}
    for g in p.gates:
        nulls |= {f"gates[{g.key}].{f}" for f in ("error", "duration") if getattr(g, f) is None}
    assert set(p.unavailable) == nulls
    assert len(p.unavailable) == len(set(p.unavailable))


# --------------------------------------------------------------------------- fixtures


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_fixtures_are_labelled_and_hash_verified(name: str) -> None:
    data, p = load_fixture(name)  # from_dict verifies content_hash
    assert data["sanitization"] == "none needed: SDK-shipped data contains no account identifiers"
    assert data["recorded_at"] == p.fetched_at
    assert data["generator"] == "scripts/record_device_profiles.py"
    assert p.source == SOURCE_SDK_SNAPSHOT
    assert p.source_detail.startswith(f"qiskit_ibm_runtime.fake_provider.{name}, qiskit-ibm-runtime ")
    assert p.calibration_date is not None
    text = json.dumps(data).lower()
    for marker in ("token", "api_key", "apikey", "instance", "crn:", "password"):
        assert marker not in text


def test_fixture_shapes() -> None:
    sizes = {}
    for name in FIXTURE_NAMES:
        _, p = load_fixture(name)
        sizes[name] = (p.num_qubits, {g.name for g in p.gates if len(g.qubits) == 2})
    assert sizes["FakeSherbrooke"] == (127, {"ecr"})
    assert sizes["FakeTorino"] == (133, {"cz"})
    assert sizes["FakeManilaV2"] == (5, {"cx"})
    _, torino = load_fixture("FakeTorino")
    assert all(q.frequency is None for q in torino.qubits)  # the SDK snapshot has no frequencies
    assert "qubits[0].frequency" in torino.unavailable


def test_small_fixture_is_not_stale(manila_profile: DeviceProfile) -> None:
    """The cheap staleness check; ``scripts/record_device_profiles.py --check`` covers all three."""
    _, recorded = load_fixture("FakeManilaV2")
    assert recorded.content_hash == manila_profile.content_hash


# --------------------------------------------------------------------------- noise model


def test_snapshot_target_matches_the_backend_target(manila: FakeManilaV2, manila_profile: DeviceProfile) -> None:
    t = to_target(manila_profile)
    assert set(t.operation_names) == set(manila.target.operation_names)
    assert t.dt == manila.target.dt
    for name in ("cx", "sx", "measure"):
        assert t[name].keys() == manila.target[name].keys()
        for qargs, p in manila.target[name].items():
            assert (t[name][qargs].error, t[name][qargs].duration) == (p.error, p.duration)


def test_noise_model_equals_from_backend_on_the_fake(manila: FakeManilaV2, manila_profile: DeviceProfile) -> None:
    ours, ref = noise_model(manila_profile), NoiseModel.from_backend(manila)
    assert ours == ref  # same basis gates, same per-qubit quantum and readout errors
    assert sorted(ours.basis_gates) == sorted(ref.basis_gates)


def test_bell_distribution_matches_from_backend(manila: FakeManilaV2, manila_profile: DeviceProfile) -> None:
    """Different simulator seeds, 8192 shots each; tolerance TVD <= 0.04.

    Both models are the same channels (previous test), so the only difference is
    sampling: for 4 outcomes and two samples of N = 8192, each probability
    difference has standard deviation <= sqrt(2 * 0.25 / N) ~= 0.0078, so the
    expected TVD is ~0.012 and 0.04 is beyond 4 sigma of any single term.
    """
    qc = transpile(bell(), snapshot_backend(manila_profile), initial_layout=[0, 1], optimization_level=0, seed_transpiler=1)
    ours = AerSimulator(noise_model=noise_model(manila_profile), seed_simulator=11).run(qc, shots=8192).result().get_counts()
    ref = AerSimulator(noise_model=NoiseModel.from_backend(manila), seed_simulator=29).run(qc, shots=8192).result().get_counts()
    assert tvd(ours, ref) <= 0.04
    fidelity = (ours.get("00", 0) + ours.get("11", 0)) / 8192
    assert 0.85 < fidelity < 0.995  # noisy, but a Bell state


def test_no_noise_gives_exact_results(manila_profile: DeviceProfile) -> None:
    model = noise_model(manila_profile, gate_error=False, readout_error=False, thermal_relaxation=False)
    assert model.is_ideal()
    qc = transpile(bell(), snapshot_backend(manila_profile), initial_layout=[0, 1], optimization_level=0, seed_transpiler=1)
    qc.remove_final_measurements()
    qc.save_probabilities_dict(qubits=[0, 1])
    probs = AerSimulator(method="density_matrix", noise_model=model).run(qc).result().data()["probabilities"]
    assert set(probs) == {0, 3}
    assert probs[0] == pytest.approx(0.5, abs=1e-12) and probs[3] == pytest.approx(0.5, abs=1e-12)


def test_asymmetric_readout_uses_prob_meas_values(manila_profile: DeviceProfile) -> None:
    model = noise_model(manila_profile, gate_error=False, thermal_relaxation=False, asymmetric_readout=True)
    q0 = manila_profile.qubits[0]
    assert q0.prob_meas1_prep0 is not None and q0.prob_meas0_prep1 is not None
    probs = model._local_readout_errors[(0,)].probabilities
    assert probs[0][1] == pytest.approx(q0.prob_meas1_prep0) and probs[1][0] == pytest.approx(q0.prob_meas0_prep1)


def test_snapshot_backend_cannot_run(manila_profile: DeviceProfile) -> None:
    with pytest.raises(NotImplementedError):
        snapshot_backend(manila_profile).run(bell())


def test_noise_model_omissions_are_stated() -> None:
    text = " ".join(NOISE_MODEL_OMISSIONS).lower()
    for item in ("crosstalk", "zz", "coherent", "leakage", "correlated", "drift"):
        assert item in text


# --------------------------------------------------------------------------- drift


def _with_qubit(p: DeviceProfile, index: int, **changes: Any) -> DeviceProfile:
    qubits = list(p.qubits)
    qubits[index] = dataclasses.replace(qubits[index], **changes)
    return dataclasses.replace(p, qubits=tuple(qubits))


def test_drift_flags_past_threshold_only(manila_profile: DeviceProfile) -> None:
    q0, q1 = manila_profile.qubits[0], manila_profile.qubits[1]
    assert q0.T1 is not None and q1.readout_error is not None
    new = _with_qubit(manila_profile, 0, T1=q0.T1 * 1.5)
    new = _with_qubit(new, 1, readout_error=q1.readout_error * 1.1)
    report = diff(manila_profile, new)
    assert report.threshold_rel == DEFAULT_DRIFT_FLAG_REL == 0.25
    by_path = {c.path: c for c in report.changes}
    assert set(by_path) == {"qubits[0].T1", "qubits[1].readout_error"}
    assert by_path["qubits[0].T1"].rel == pytest.approx(0.5) and by_path["qubits[0].T1"].flagged
    assert by_path["qubits[1].readout_error"].rel == pytest.approx(0.1) and not by_path["qubits[1].readout_error"].flagged
    assert report.flagged == ("qubits[0].T1",) and report.drifted
    assert diff(manila_profile, new, threshold_rel=0.05).flagged == ("qubits[0].T1", "qubits[1].readout_error")
    assert report.old_hash == manila_profile.content_hash and report.new_hash == new.content_hash


def test_drift_reports_availability_and_structure(manila_profile: DeviceProfile) -> None:
    new = _with_qubit(manila_profile, 2, frequency=None)
    cx = manila_profile.gate("cx", (0, 1))
    new = dataclasses.replace(new, gates=tuple(g for g in new.gates if g is not cx), coupling_map=new.coupling_map[1:])  # type: ignore[index]
    report = diff(manila_profile, new)
    kinds = {c.path: c.kind for c in report.changes}
    assert kinds["qubits[2].frequency"] == "became_unavailable"
    assert kinds["gates[cx(0,1)].error"] == "removed" and kinds["gates[cx(0,1)].duration"] == "removed"
    assert kinds["coupling_map"] == "structure"
    assert all(c.flagged for c in report.changes)
    back = diff(new, manila_profile)
    assert {c.path: c.kind for c in back.changes}["qubits[2].frequency"] == "became_available"
    json.dumps(report.to_dict())  # JSON-ready: no inf / nan


def test_drift_from_zero_and_identity(manila_profile: DeviceProfile) -> None:
    assert diff(manila_profile, manila_profile).changes == ()
    rz = manila_profile.gate("rz", (0,))
    assert rz is not None and rz.error == 0.0
    gates = tuple(dataclasses.replace(g, error=1e-4) if g is rz else g for g in manila_profile.gates)
    change = diff(manila_profile, dataclasses.replace(manila_profile, gates=gates)).changes[0]
    assert change.path == "gates[rz(0)].error" and change.rel is None and change.flagged


def test_drift_refuses_different_backends(manila_profile: DeviceProfile) -> None:
    _, torino = load_fixture("FakeTorino")
    with pytest.raises(ProfileError):
        diff(manila_profile, torino)


# --------------------------------------------------------------------------- store, pulse


def test_memory_store(manila_profile: DeviceProfile) -> None:
    store = MemoryProfileStore()
    assert isinstance(store, ProfileStore)
    assert store.latest("fake_manila") is None and store.history("fake_manila") == []
    later = _with_qubit(manila_profile, 0, T2=1e-4)
    store.put(manila_profile)
    store.put(later)
    assert store.latest("fake_manila") is later
    assert store.history("fake_manila") == [manila_profile, later]
    store.history("fake_manila").clear()  # a copy
    assert len(store.history("fake_manila")) == 2


def test_pulse_data_is_an_empty_unimplemented_interface() -> None:
    assert PULSE_DATA_IMPLEMENTED is False
    assert "Not implemented" in (PulseData.__doc__ or "")
    assert not [n for n in vars(PulseData) if not n.startswith("_")]
