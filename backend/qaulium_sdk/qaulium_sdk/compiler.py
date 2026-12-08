"""Compile a circuit for a target with Qaulium Studio's compilers, observing every pass as it finishes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

PassHook = Callable[[dict[str, Any]], None]


class _HookedRecorder:
    """A pass recorder that also hands each record to the extension's hook as it is made."""

    def __init__(self, hook: PassHook | None, snapshots: bool) -> None:
        from qstudio_compile.compilers.passes import PassRecorder

        self._inner = PassRecorder(snapshots=snapshots)
        self._hook = hook

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _notify(self, before: int) -> None:
        if self._hook is not None:
            for rec in self._inner.records[before:]:
                self._hook(dict(rec))

    def qiskit(self, stage: str = "qiskit") -> Any:
        inner = self._inner.qiskit(stage)

        def callback(**kw: Any) -> None:
            n = len(self._inner.records)
            inner(**kw)
            self._notify(n)

        return callback

    def tket(self, name: str, tk: Any, apply: Any) -> None:
        n = len(self._inner.records)
        self._inner.tket(name, tk, apply)
        self._notify(n)

    def note(self, stage: str, name: str, ms: float, why: str) -> None:
        n = len(self._inner.records)
        self._inner.note(stage, name, ms, why)
        self._notify(n)


def compile(  # noqa: A001 - the SDK's name for it
    circuit: Any,
    target: str = "backend:menos",
    *,
    optimization_level: int = 1,
    compiler: str = "qiskit",
    seed: int | None = 1234,
    options: dict[str, Any] | None = None,
    on_pass: PassHook | None = None,
    snapshots: bool = False,
) -> dict[str, Any]:
    """Compile ``circuit`` (a Qiskit ``QuantumCircuit`` or OpenQASM 3 text) for ``target`` (a QTD id).

    ``on_pass`` is called with each pass record as the pass finishes. A compile with a hook or snapshots
    always runs (no cache), so the hook sees every pass. Returns the compiled OpenQASM 3, metrics, recipe,
    timings and every pass record.
    """
    from qiskit import QuantumCircuit, qasm3
    from qstudio_api.qeg import _options_for
    from qstudio_compile.compilers import compile_circuit
    from qstudio_compile.metrics import circuit_metrics

    qc = circuit if isinstance(circuit, QuantumCircuit) else qasm3.loads(str(circuit))
    base, how = _options_for(target)
    hooked = on_pass is not None or snapshots
    opts = replace(base, optimization_level=int(optimization_level), compiler=compiler, seed=seed, extra=dict(options or {}), record_passes=True, pass_snapshots=hooked)
    if hooked:
        opts = replace(opts, observer=_HookedRecorder(on_pass, snapshots))
        opts.observer._inner.snapshots = snapshots  # noqa: SLF001
    out = compile_circuit(qc, opts)
    return {
        "target": target,
        "options": how,
        "compiler": out.compiler,
        "optimization_level": out.optimization_level,
        "recipe": out.recipe,
        "compile_ms": out.compile_ms,
        "cached": out.cached,
        "qasm3": qasm3.dumps(out.circuit),
        "metrics": circuit_metrics(out.circuit),
        "source_metrics": circuit_metrics(qc),
        "passes": out.passes,
        "circuit": out.circuit,
    }
