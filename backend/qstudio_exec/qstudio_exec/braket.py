"""Amazon Braket QPU adapter — a stub in Phase 1.

It is listed so routing, the UI and condition sets treat it like any QPU, but
it always reports itself unavailable with this reason; running on it raises
:class:`BackendUnavailable`. A real adapter would lower the stage through
OpenQASM 3 (``Artifact.qasm3``) into ``braket.circuits.Circuit.from_ir`` and
read credentials from the standard AWS environment/config chain.
"""

from __future__ import annotations

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions

from .base import BackendUnavailable, ConditionSet, RawResult

REASON = "The Amazon Braket adapter is a stub in Phase 1 (not implemented); use ibm_runtime or a simulator."


class BraketStub:
    name = "braket"
    sdk = "qiskit"
    kind = "qpu"

    def target(self) -> TargetSpec:
        return TargetSpec(self.name, self.kind, 0, available=False, unavailable_reason=REASON)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=1000, noise=None, optimization_level=2, credentials_required=True, max_qubits=0)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        raise BackendUnavailable(REASON)

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        raise BackendUnavailable(REASON)

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        raise BackendUnavailable(REASON)
