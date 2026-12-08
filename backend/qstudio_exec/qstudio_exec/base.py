"""Execution backends: interface, condition sets and registry."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from functools import lru_cache
from importlib.metadata import entry_points
from typing import Any, Protocol

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions


@dataclass
class ConditionSet:
    """Requirements/settings of one execution branch (simulator vs QPU)."""

    shots: int = 2048
    #: None = noiseless; otherwise a noise-model name understood by the backend.
    noise: str | None = None
    optimization_level: int = 1
    credentials_required: bool = False
    max_qubits: int = 30
    seed: int | None = 1234
    #: Wall-clock budget for one simulation attempt (MENOS replans or refuses past it).
    time_budget_seconds: float | None = None
    #: Memory budget for one simulation (MENOS); None = the engine's default.
    memory_budget_mb: int | None = None
    #: Provider-native sampler options (IBM ``SamplerOptions`` groups: ``dynamical_decoupling``,
    #: ``twirling``); None = the provider's defaults. Set by S5 once it is promoted, or by the user.
    provider_options: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        out = asdict(self)
        if out["provider_options"] is None:
            del out["provider_options"]  # unset: the same JSON (and cache keys) as before the field existed
        return out


@dataclass
class RawResult:
    #: global creg name -> {bitstring: count}
    counts: dict[str, dict[str, int]] = field(default_factory=dict)
    #: final-state probabilities for unmeasured stages (statevector backends)
    probabilities: dict[str, float] | None = None
    shots: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


class BackendUnavailable(RuntimeError):
    pass


class Backend(Protocol):
    name: str
    sdk: str
    kind: str  # "simulator" | "qpu"

    def target(self) -> TargetSpec: ...

    def requirements(self) -> ConditionSet: ...

    def compile_options(self, conditions: ConditionSet) -> CompileOptions: ...

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult: ...

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]: ...


@lru_cache(maxsize=1)
def _backend_classes() -> dict[str, Any]:
    # Installed backends cannot change while running; scanning metadata costs milliseconds.
    return {ep.name: ep for ep in entry_points(group="qstudio.backends")}


#: Backends that are not in this release (Phase 2.5 "Close"): still installed and loadable by name (the code stays),
#: never listed, so no picker, list or price table offers them; a run that names one is refused with the reason.
CLOSED_BACKENDS: dict[str, str] = {
    "braket": "Amazon Braket is not in this release (its adapter is a stub that is always unavailable); use ibm_runtime or a simulator.",
}


def backend_names() -> list[str]:
    """The backends this release offers (installed, minus ``CLOSED_BACKENDS``)."""
    return sorted(n for n in _backend_classes() if n not in CLOSED_BACKENDS)


def get_backend(name: str) -> Backend:
    """A fresh backend instance (they hold per-run state, e.g. credentials)."""
    ep = _backend_classes().get(name)
    if ep is not None:
        backend: Backend = ep.load()()
        return backend
    raise LookupError(f"No backend named {name!r} is installed (entry-point group 'qstudio.backends').")
