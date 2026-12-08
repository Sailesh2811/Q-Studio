"""The compiler interface: a Qiskit circuit in, a circuit for the target out."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from qiskit import QuantumCircuit

    from ..base import CompileOptions


class CompileError(ValueError):
    """The chosen compiler cannot take this circuit (the message says why)."""


@dataclass
class Compiled:
    circuit: QuantumCircuit
    compiler: str
    optimization_level: int
    #: How the circuit was compiled, in one line (shown with the artifact).
    recipe: str
    compile_ms: float = 0.0
    #: Served from the compile cache (no compile ran).
    cached: bool = False
    #: The transpilation check stored with a cached compile, if any.
    check: dict[str, Any] | None = field(default=None)
    #: The cache key (None when the circuit could not be named reliably).
    key: str | None = None
    #: An approximate compile: the approximate circuit before target mapping, and how it was made.
    approx_source: Any = field(default=None, repr=False)
    approx_info: dict[str, Any] | None = None
    #: What each pass did (compilers/passes.py), when recorded; a cache hit carries the original compile's.
    passes: list[dict[str, Any]] | None = None


class Compiler(Protocol):
    name: str
    #: One line for the compiler picker.
    description: str

    def available(self) -> str | None:
        """None when usable, else the reason it is not (missing package, no credentials)."""
        ...

    def compile(self, circuit: QuantumCircuit, options: CompileOptions) -> Compiled: ...


def target_kwargs(options: CompileOptions, stage: str = "qiskit") -> dict[str, Any]:
    """``transpile`` keyword arguments for the target in ``options``."""
    kwargs: dict[str, Any] = {"seed_transpiler": options.seed}
    if options.backend is not None:
        kwargs["backend"] = options.backend
    else:
        kwargs["basis_gates"] = options.basis_gates or ["u", "cx", "measure", "reset"]
        if options.coupling_map:
            kwargs["coupling_map"] = options.coupling_map
    report = options.on_pass
    record = options.observer.qiskit(stage) if options.observer is not None else None
    if report is not None or record is not None:

        def callback(**kw: Any) -> None:
            if record is not None:
                record(**kw)
            if report is not None:
                report(type(kw["pass_"]).__name__)

        kwargs["callback"] = callback
    return kwargs


def target_text(options: CompileOptions) -> str:
    return "backend=<target>" if options.backend is not None else f"basis_gates={options.basis_gates or ['u', 'cx', 'measure', 'reset']!r}"
