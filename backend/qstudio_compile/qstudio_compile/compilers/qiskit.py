"""Qiskit's preset pass managers, levels 0–3."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from qiskit import transpile

from .base import Compiled, CompileError, target_kwargs, target_text

if TYPE_CHECKING:
    from qiskit import QuantumCircuit

    from ..base import CompileOptions

#: Options passed through to ``transpile`` (anything else is refused). Approximate
#: synthesis goes through ``approximate`` instead, so its fidelity is measured.
PASSTHROUGH = {"layout_method": str, "routing_method": str}


class QiskitCompiler:
    name = "qiskit"
    description = "Qiskit preset pass manager, optimization level 0–3"

    def available(self) -> str | None:
        return None

    def compile(self, circuit: QuantumCircuit, options: CompileOptions) -> Compiled:
        kwargs = target_kwargs(options)
        kwargs["optimization_level"] = options.optimization_level
        extra: dict[str, Any] = {}
        for key, value in (options.extra or {}).items():
            if key not in PASSTHROUGH:
                raise CompileError(f"qiskit: unknown option {key!r}; known: {', '.join(sorted(PASSTHROUGH))}")
            extra[key] = PASSTHROUGH[key](value)
        out = transpile(circuit, **kwargs, **extra)
        args = ", ".join([f"optimization_level={options.optimization_level}", f"seed_transpiler={options.seed}", *(f"{k}={v!r}" for k, v in sorted(extra.items())), target_text(options)])
        return Compiled(out, self.name, options.optimization_level, f"transpile(qc, {args})")
