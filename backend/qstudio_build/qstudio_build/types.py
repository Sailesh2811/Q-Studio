"""Public types of the Build Factory interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from .canonical import canonical_json

IR_SCHEMA = "qstudio-ir/v0.4"
GRAPH_SCHEMA = "qstudio-graph/v0.3"
#: Older graph schemas the factory upgrades on input (see migrate.py).
LEGACY_GRAPH_SCHEMAS = ("qstudio-graph/v0.1", "qstudio-graph/v0.2")
#: IR versions a stored run may carry; ``migrate.upgrade_ir`` brings them to IR_SCHEMA.
LEGACY_IR_SCHEMAS = ("qstudio-ir/v0.2", "qstudio-ir/v0.3")


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    node: str | None = None
    edge: str | None = None
    #: Node paths involved (cycles, nesting chains).
    path: tuple[str, ...] = ()
    severity: str = "error"
    #: A suggested one-click fix the UI can apply: ``{"action": ..., ...}``.
    #: Actions: insert_measure, remove_modifiers, open_qubit_mapper,
    #: remove_edge, use_loop, fit_features (a Table's width vs a model's),
    #: add_secret (a backend needs a secret that is not set).
    fix: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message, "severity": self.severity}
        if self.fix is not None:
            out["fix"] = dict(self.fix)
        if self.node is not None:
            out["node"] = self.node
        if self.edge is not None:
            out["edge"] = self.edge
        if self.path:
            out["path"] = list(self.path)
        return out


class BuildError(Exception):
    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        self.diagnostics = diagnostics
        super().__init__("; ".join(d.message for d in diagnostics))


@dataclass(frozen=True)
class IRDocument:
    """An immutable IR document. ``data`` is the JSON body including the hash."""

    data: dict[str, Any]

    @property
    def content_hash(self) -> str:
        return str(self.data["content_hash"])

    @property
    def stages(self) -> list[dict[str, Any]]:
        return list(self.data["stages"])

    def to_json(self) -> str:
        return canonical_json(self.data)


@dataclass(frozen=True)
class TargetSpec:
    """Capabilities of an execution target used for validation and routing."""

    name: str
    kind: str  # "simulator" | "qpu"
    max_qubits: int
    basis_gates: tuple[str, ...] | None = None  # None = any gate
    coupling_map: tuple[tuple[int, int], ...] | None = None  # None = all-to-all
    supports_statevector: bool = False
    supports_mid_circuit_measure: bool = False
    available: bool = True
    unavailable_reason: str | None = None
    #: Secret names whose absence makes it unavailable (e.g. QISKIT_IBM_TOKEN), so the UI can offer "Add secret".
    missing_secrets: tuple[str, ...] = ()


@dataclass
class ValidationReport:
    ok: bool
    errors: list[Diagnostic] = field(default_factory=list)
    warnings: list[Diagnostic] = field(default_factory=list)
    #: stage id -> chosen target name
    routes: dict[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [d.to_json() for d in self.errors],
            "warnings": [d.to_json() for d in self.warnings],
            "routes": dict(sorted(self.routes.items())),
        }


class BuildFactory(Protocol):
    """The stable Build Factory interface (python and native implement it)."""

    name: str

    def build(self, graph: dict[str, Any]) -> IRDocument: ...

    def validate(self, ir: IRDocument, targets: list[TargetSpec]) -> ValidationReport: ...
