"""SDK adapter interface: lower an assembled stage to a target SDK."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib.metadata import entry_points
from typing import Any, Callable, Protocol

from qstudio_nodes.assemble import AssembledStage


@dataclass
class CompileOptions:
    optimization_level: int = 1
    basis_gates: list[str] | None = None
    coupling_map: list[list[int]] | None = None
    seed: int | None = 1234
    #: SDK-native backend object to transpile against (e.g. an Aer/IBM backend).
    backend: Any = None
    #: Which compiler (qstudio_compile.compilers): "qiskit" (preset levels 0–3) or "pytket".
    compiler: str = "qiskit"
    #: Compiler-specific options (e.g. Qiskit ``approximation_degree``, pytket ``passes``).
    extra: dict[str, Any] = field(default_factory=dict)
    #: Called with each transpiler pass name as it runs (progress reporting only).
    on_pass: Callable[[str], None] | None = field(default=None, repr=False, compare=False)
    #: Record what every pass did (compilers/passes.py); it never changes the compiled circuit.
    record_passes: bool = True
    #: Also keep the circuit after each changing pass (small circuits only); compiles afresh (no cache).
    pass_snapshots: bool = False
    #: The recorder of this compile (set by ``compile_circuit``).
    observer: Any = field(default=None, repr=False, compare=False)


@dataclass
class Artifact:
    """Inspectable raw code for one stage, plus the SDK-native executable."""

    stage_id: str
    sdk: str
    qasm3: str
    python_source: str
    native: Any = field(repr=False)
    num_qubits: int = 0
    depth: int = 0
    gate_counts: dict[str, int] = field(default_factory=dict)
    #: Operations on two or more qubits in the compiled circuit.
    two_qubit_gates: int = 0
    #: Unbound symbolic parameters (name -> length); bound at execution.
    symbols: dict[str, int] = field(default_factory=dict)
    #: global creg name -> (node path, local creg)
    creg_owner: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: The SDK circuit before transpiling (to check the compile changed nothing), when available.
    source: Any = field(default=None, repr=False)
    #: global creg names in the order the SDK reports them
    creg_order: list[str] = field(default_factory=list)
    #: How it was compiled: compiler, level, recipe, compile time, cache hit, cache key.
    compile_info: dict[str, Any] = field(default_factory=dict)
    #: An approximate compile: the approximate circuit before target mapping (its fidelity is checked).
    approx_source: Any = field(default=None, repr=False)

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": self.stage_id,
            "sdk": self.sdk,
            "qasm3": self.qasm3,
            "python": self.python_source,
            "num_qubits": self.num_qubits,
            "depth": self.depth,
            "gate_counts": self.gate_counts,
            "two_qubit_gates": self.two_qubit_gates,
            "symbols": self.symbols,
            **({"compile": {k: v for k, v in self.compile_info.items() if k != "key"}} if self.compile_info else {}),
        }


def count_multi_qubit(circuit: Any) -> int:
    """Gates acting on two or more qubits in a Qiskit circuit (barriers excluded)."""
    return sum(1 for inst in circuit.data if inst.operation.name != "barrier" and len(inst.qubits) >= 2)


class SdkAdapter(Protocol):
    name: str

    def lower(self, stage_id: str, assembled: AssembledStage, options: CompileOptions) -> Artifact: ...


def get_adapter(name: str) -> SdkAdapter:
    for ep in entry_points(group="qstudio.sdk_adapters"):
        if ep.name == name:
            adapter: SdkAdapter = ep.load()()
            return adapter
    raise LookupError(f"No SDK adapter named {name!r} is installed (entry-point group 'qstudio.sdk_adapters').")


def available_adapters() -> list[str]:
    return sorted(ep.name for ep in entry_points(group="qstudio.sdk_adapters"))
