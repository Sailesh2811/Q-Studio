"""Qiskit Aer simulator backends (statevector, shot-based, noisy)."""

from __future__ import annotations

import qstudio_config

from typing import Any

from qiskit import QuantumCircuit
from qiskit.quantum_info import SparsePauliOp, Statevector
from qiskit_aer import AerSimulator
from qiskit_aer.noise import NoiseModel, depolarizing_error

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions

from .base import ConditionSet, RawResult
from .estimation import physical_label, sampled_expectations


def split_counts(raw: dict[str, int], creg_order: list[str]) -> dict[str, dict[str, int]]:
    """Qiskit joins registers with spaces, last register first."""
    out: dict[str, dict[str, int]] = {name: {} for name in creg_order}
    for key, c in raw.items():
        parts = key.split(" ")
        for name, bits in zip(reversed(creg_order), parts, strict=True):
            out[name][bits] = out[name].get(bits, 0) + int(c)
    return {k: dict(sorted(v.items())) for k, v in out.items()}


#: Gates the noise model puts errors on; noisy runs are compiled into these.
NOISY_BASIS = ("u", "cx")


def noise_model(name: str) -> NoiseModel:
    if name != "depolarizing":
        raise ValueError(f"unknown noise model {name!r}; available: depolarizing")
    model = NoiseModel()
    model.add_all_qubit_quantum_error(depolarizing_error(0.001, 1), ["u", "sx", "x", "rz", "h"])
    model.add_all_qubit_quantum_error(depolarizing_error(0.01, 2), ["cx", "cz", "ecr"])
    return model


def bind(circuit: QuantumCircuit, bindings: dict[str, list[float]]) -> QuantumCircuit:
    if not circuit.parameters:
        return circuit
    values: dict[Any, float] = {}
    for p in circuit.parameters:
        vec = p.vector.name if hasattr(p, "vector") else p.name
        idx = p.index if hasattr(p, "index") else 0
        if vec not in bindings:
            raise ValueError(f"parameter {vec}[{idx}] is unbound")
        values[p] = float(bindings[vec][idx])
    return circuit.assign_parameters(values)


class _AerBase:
    sdk = "qiskit"
    kind = "simulator"
    name = "aer"
    method = "automatic"
    statevector = False
    max_qubits = 30
    default_noise: str | None = None

    def __init__(self) -> None:
        self._sim = AerSimulator(method=self.method)

    def target(self) -> TargetSpec:
        return TargetSpec(self.name, self.kind, self.max_qubits, supports_statevector=self.statevector, supports_mid_circuit_measure=True)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=2048, noise=self.default_noise, optimization_level=1, credentials_required=False, max_qubits=self.max_qubits)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        if conditions.noise:
            # Noise attaches to named gates (see noise_model), so compile into
            # exactly those: otherwise gates such as mcx/u2/p would run noise-free.
            return CompileOptions(
                optimization_level=conditions.optimization_level,
                seed=conditions.seed,
                basis_gates=list(NOISY_BASIS),
            )
        return CompileOptions(optimization_level=conditions.optimization_level, seed=conditions.seed, backend=self._sim)

    def method_for(self, num_qubits: int) -> str:
        return self.method

    def _simulator(self, conditions: ConditionSet, num_qubits: int) -> AerSimulator:
        opts: dict[str, Any] = {"method": self.method_for(num_qubits)}
        if conditions.noise:
            opts["noise_model"] = noise_model(conditions.noise)
        if conditions.seed is not None:
            opts["seed_simulator"] = conditions.seed
        return AerSimulator(**opts)

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        circuit = bind(artifact.native, bindings)
        sim = self._simulator(conditions, circuit.num_qubits)
        if not circuit.cregs:
            if not self.statevector:
                raise ValueError(f"{self.name}: stage {artifact.stage_id} has no measurements")
            probe = circuit.copy()
            probe.save_probabilities_dict()
            data = sim.run(probe).result().data(0)["probabilities"]
            n = circuit.num_qubits
            probs = {format(int(k, 16) if isinstance(k, str) else int(k), f"0{n}b"): float(v) for k, v in data.items()}
            return RawResult(probabilities=dict(sorted(probs.items())), metadata={"method": self.method})
        result = sim.run(circuit, shots=conditions.shots).result()
        counts = split_counts(result.get_counts(0), artifact.creg_order)
        return RawResult(counts=counts, shots=conditions.shots, metadata={"method": self.method_for(circuit.num_qubits), "noise": conditions.noise})

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        circuit = bind(artifact.native, bindings).remove_final_measurements(inplace=False)
        if self.statevector and not conditions.noise:
            state = Statevector(circuit)
            return [float(state.expectation_value(SparsePauliOp(o)).real) for o in observables]
        # Shot-based (and noisy) backends estimate from samples, as hardware would.
        sim = self._simulator(conditions, circuit.num_qubits)
        labels = [physical_label(artifact.native, o) for o in observables]  # unchanged unless compiled onto a layout
        return sampled_expectations(circuit, labels, lambda qc: sim.run(qc, shots=conditions.shots).result().get_counts(0))


class AerStatevector(_AerBase):
    name = "aer_statevector"
    method = "statevector"
    statevector = True


class AerShots(_AerBase):
    """Shot-based; switches to matrix-product-state above 30 qubits."""

    name = "aer_shots"
    method = "automatic"
    max_qubits = 63

    def method_for(self, num_qubits: int) -> str:
        return "matrix_product_state" if num_qubits > 30 else "automatic"


#: The IBM device whose bundled calibration snapshot drives ``aer_calibrated``.
CALIBRATION_DEVICE_ENV = "QSTUDIO_CALIBRATION_DEVICE"
DEFAULT_CALIBRATION_DEVICE = "FakeBrisbane"
_calibrated: dict[str, tuple[Any, AerSimulator]] = {}


def calibrated_simulator(device: str) -> tuple[Any, AerSimulator]:
    """(fake device, Aer simulator with its noise model, basis and coupling map)."""
    if device not in _calibrated:
        from qiskit_ibm_runtime import fake_provider

        cls = getattr(fake_provider, device, None)
        if cls is None:
            raise ValueError(f"unknown calibration device {device!r} (a class in qiskit_ibm_runtime.fake_provider)")
        dev = cls()
        _calibrated[device] = (dev, AerSimulator.from_backend(dev))
    return _calibrated[device]


class AerCalibrated(_AerBase):
    """Aer with a noise model derived from a real IBM device's calibration.

    The calibration is the snapshot IBM ships with qiskit-ibm-runtime (T1/T2,
    gate and readout errors, the coupling map and basis gates of one device on
    one date); results name the device and the snapshot date. It is not live
    calibration: that needs an IBM account (use ``ibm_runtime``).
    """

    name = "aer_calibrated"
    method = "automatic"
    max_qubits = 30

    def __init__(self) -> None:

        self.device = qstudio_config.environ.get(CALIBRATION_DEVICE_ENV, DEFAULT_CALIBRATION_DEVICE)
        self._sim = None  # built lazily: loading a device takes a few seconds

    def _device(self) -> tuple[Any, AerSimulator]:
        return calibrated_simulator(self.device)

    def calibration(self) -> dict[str, Any]:
        dev, _ = self._device()
        props = dev.properties() if hasattr(dev, "properties") else None
        date = getattr(props, "last_update_date", None)
        # The fake class carries the real device's calibration; name the device.
        device = dev.name.replace("fake_", "ibm_", 1)
        return {"device": device, "qubits": dev.num_qubits, "snapshot": date.isoformat() if date else None, "source": f"qiskit-ibm-runtime {dev.name}"}

    def target(self) -> TargetSpec:
        return TargetSpec(self.name, self.kind, self.max_qubits, supports_statevector=False, supports_mid_circuit_measure=True)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=2048, noise=f"calibration:{self.device}", optimization_level=1, credentials_required=False, max_qubits=self.max_qubits)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        _, sim = self._device()
        return CompileOptions(optimization_level=conditions.optimization_level, seed=conditions.seed, backend=sim)

    def _simulator(self, conditions: ConditionSet, num_qubits: int) -> AerSimulator:
        _, sim = self._device()
        return sim

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        circuit = bind(artifact.native, bindings)
        if not circuit.cregs:
            raise ValueError(f"{self.name}: stage {artifact.stage_id} has no measurements")
        _, sim = self._device()
        kwargs: dict[str, Any] = {"shots": conditions.shots}
        if conditions.seed is not None:
            kwargs["seed_simulator"] = conditions.seed
        result = sim.run(circuit, **kwargs).result()
        counts = split_counts(result.get_counts(0), artifact.creg_order)
        return RawResult(counts=counts, shots=conditions.shots, metadata={"noise": "calibration", **self.calibration()})

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        from qiskit import transpile

        circuit = bind(artifact.native, bindings).remove_final_measurements(inplace=False)
        dev, sim = self._device()
        seed = {"seed_simulator": conditions.seed} if conditions.seed is not None else {}
        # Compiled for the device: the circuit spans its physical qubits; the observables follow the layout.
        labels = [physical_label(artifact.native, o) for o in observables]
        # The measurement-basis rotations are added after compiling: into the device's basis gates only (no new
        # layout or routing, so every qubit stays where the compile put it).
        basis = sorted(set(dev.operation_names) - {"measure", "reset", "delay", "barrier"})

        def run(qc: Any) -> dict[str, int]:
            native = transpile(qc, basis_gates=basis, optimization_level=0)
            return sim.run(native, shots=conditions.shots, **seed).result().get_counts(0)

        # Only the observable's qubits are measured, so the simulator drops the device's idle qubits.
        return sampled_expectations(circuit, labels, run, support_only=True)


class AerNoisy(_AerBase):
    name = "aer_noisy"
    method = "density_matrix"
    max_qubits = 14
    default_noise = "depolarizing"
