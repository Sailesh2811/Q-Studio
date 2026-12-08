"""PennyLane simulator backends: default.qubit and lightning.qubit."""

from __future__ import annotations

from collections import Counter
from functools import reduce
from typing import Any

import numpy as np
import pennylane as qml

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions
from qstudio_compile.pennylane_adapter import PennyLaneProgram

from .base import ConditionSet, RawResult

_PAULI = {"X": qml.PauliX, "Y": qml.PauliY, "Z": qml.PauliZ}


def observable(label: str) -> Any:
    """Qiskit-ordered Pauli label -> PennyLane observable (char n-1-q acts on wire q)."""
    n = len(label)
    terms = [_PAULI[c](n - 1 - i) for i, c in enumerate(label) if c != "I"]
    if not terms:
        return None
    return terms[0] if len(terms) == 1 else reduce(lambda a, b: a @ b, terms)


def counts_from_samples(samples: np.ndarray, program: PennyLaneProgram) -> dict[str, dict[str, int]]:
    """Samples of the measured wires -> counts per classical register (Qiskit bit order)."""
    samples = np.asarray(samples, dtype=int)
    if samples.ndim == 1:
        samples = samples[:, None]
    out: dict[str, dict[str, int]] = {}
    for reg in sorted(program.cregs):
        size = program.cregs[reg]
        cols = [(bit, j) for j, (r, bit, _w) in enumerate(program.measured) if r == reg]
        bits = np.zeros((samples.shape[0], size), dtype=int)
        for bit, j in cols:
            bits[:, bit] = samples[:, j]
        keys = ["".join(map(str, row[::-1])) for row in bits]
        out[reg] = dict(sorted(Counter(keys).items()))
    return out


class _PennyLaneBase:
    sdk = "pennylane"
    kind = "simulator"
    name = "pennylane"
    device_name = "default.qubit"
    max_qubits = 26

    def __init__(self) -> None:
        self._qnodes: dict[tuple[Any, ...], Any] = {}

    def target(self) -> TargetSpec:
        return TargetSpec(self.name, self.kind, self.max_qubits, supports_statevector=True, supports_mid_circuit_measure=False)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=2048, noise=None, optimization_level=0, credentials_required=False, max_qubits=self.max_qubits)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        return CompileOptions(optimization_level=conditions.optimization_level, seed=conditions.seed)

    def _device(self, n: int, seed: int | None) -> Any:
        return qml.device(self.device_name, wires=n, seed=seed) if seed is not None else qml.device(self.device_name, wires=n)

    @staticmethod
    def _program(artifact: Artifact) -> PennyLaneProgram:
        if not isinstance(artifact.native, PennyLaneProgram):
            raise ValueError(f"{artifact.sdk} artifact cannot run on a PennyLane backend")
        return artifact.native

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        if conditions.noise:
            raise ValueError(f"{self.name} runs noiseless; choose aer_noisy for noise models")
        program = self._program(artifact)
        n = program.num_qubits
        dev = self._device(n, conditions.seed)
        if not program.measured:
            @qml.qnode(dev)
            def probs() -> Any:
                program.qfunc(bindings)
                return qml.probs(wires=list(reversed(range(n))))

            vec = np.asarray(probs())
            return RawResult(
                probabilities={format(i, f"0{n}b"): float(p) for i, p in enumerate(vec) if p > 1e-12},
                metadata={"device": self.device_name},
            )
        wires = [w for _, _, w in program.measured]

        @qml.qnode(dev, shots=int(conditions.shots))
        def sample() -> Any:
            program.qfunc(bindings)
            return qml.sample(wires=wires)

        counts = counts_from_samples(np.asarray(sample()), program)
        return RawResult(counts=counts, shots=conditions.shots, metadata={"device": self.device_name})

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        if conditions.noise:
            raise ValueError(f"{self.name} runs noiseless; choose aer_noisy for noise models")
        program = self._program(artifact)
        key = (id(program), tuple(observables))
        cached = self._qnodes.get(key)
        # ids can be reused after garbage collection: only trust the entry if
        # it was built for this very program object.
        qnode = cached[1] if cached is not None and cached[0] is program else None
        if qnode is None:
            dev = self._device(program.num_qubits, conditions.seed)
            obs = [observable(label) for label in observables]
            measured = [o for o in obs if o is not None]

            @qml.qnode(dev)
            def expvals(params: dict[str, list[float]]) -> Any:
                program.qfunc(params)
                return [qml.expval(o) for o in measured]

            qnode = (expvals, obs)
            self._qnodes[key] = (program, qnode)
        fn, obs = qnode
        values = iter(np.atleast_1d(np.asarray(fn(bindings), dtype=float)).tolist() if any(o is not None for o in obs) else [])
        return [1.0 if o is None else float(next(values)) for o in obs]


class PennyLaneDefault(_PennyLaneBase):
    name = "pennylane_default"
    device_name = "default.qubit"


class PennyLaneLightning(_PennyLaneBase):
    name = "pennylane_lightning"
    device_name = "lightning.qubit"
    max_qubits = 30
