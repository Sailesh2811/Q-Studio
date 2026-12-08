"""pytket (Quantinuum's TKET) optimisation passes, then Qiskit for the target.

TKET optimises the circuit independently of the device. Qiskit then maps it
to the target's gates and, for a device, lays it out and routes it, at
optimization level 0 so it adds no optimisation of its own. Levels:

* 0 — no TKET passes (conversion only; subroutine boxes are always expanded);
* 1 — ``SynthesiseTket``;
* 2 — ``FullPeepholeOptimise``;
* 3 — ``FullPeepholeOptimise``, ``CliffordSimp``, ``RemoveRedundancies``.

``options.extra["passes"]`` replaces the level's list with named passes from
``PASSES``. No pass may permute qubits implicitly (``allow_swaps=False``),
so the result is checked against the source like any other compile.

pytket-qiskit 0.79 cannot convert symbolic parameters, so a circuit with
unbound parameters (a loop's circuit) is refused; use Qiskit for those.
A circuit pytket-qiskit cannot convert (a controlled subroutine) is first
unrolled to standard gates by Qiskit at level 0, and the recipe says so.

TKET's passes run in C++ and cannot be interrupted from Python. On a circuit
above ``IN_PROCESS_MAX_GATES`` they run in a separate process, stopped after
``time_limit_s`` (default ``DEFAULT_TIME_LIMIT_S``, or
``QSTUDIO_PYTKET_TIME_LIMIT_S``): some large circuits take TKET minutes.
"""

from __future__ import annotations

import multiprocessing
import qstudio_config
from typing import TYPE_CHECKING, Any

from .base import Compiled, CompileError, target_kwargs, target_text

if TYPE_CHECKING:
    from qiskit import QuantumCircuit

    from ..base import CompileOptions


def _passes() -> dict[str, Any]:
    from pytket import passes as p

    return {
        "SynthesiseTket": p.SynthesiseTket,
        "FullPeepholeOptimise": lambda: p.FullPeepholeOptimise(allow_swaps=False),
        "CliffordSimp": lambda: p.CliffordSimp(allow_swaps=False),
        "RemoveRedundancies": p.RemoveRedundancies,
        "KAKDecomposition": p.KAKDecomposition,
        "CommuteThroughMultis": p.CommuteThroughMultis,
    }


PASSES = ("SynthesiseTket", "FullPeepholeOptimise", "CliffordSimp", "RemoveRedundancies", "KAKDecomposition", "CommuteThroughMultis")
#: Above this many gates, TKET's passes run in a separate process with a time limit.
IN_PROCESS_MAX_GATES = 2000
DEFAULT_TIME_LIMIT_S = 60.0


def _time_limit(extra: dict[str, Any]) -> float:
    value = extra.pop("time_limit_s", None)
    if value is None:
        value = qstudio_config.environ.get("QSTUDIO_PYTKET_TIME_LIMIT_S", DEFAULT_TIME_LIMIT_S)
    limit = float(value)
    if not 0 < limit <= 3600:
        raise CompileError("pytket: time_limit_s must be between 0 and 3600 seconds")
    return limit


def _run_passes(tk_dict: dict[str, Any], names: list[str], conn: Any) -> None:
    """In a child process: apply the passes and send the circuit back."""
    try:
        from pytket import Circuit

        tk = Circuit.from_dict(tk_dict)
        table = _passes()
        for name in names:
            table[name]().apply(tk)
        conn.send(("ok", tk.to_dict()))
    except Exception as exc:  # pragma: no cover - reported to the parent
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _apply_isolated(tk: Any, names: list[str], limit: float) -> Any:
    from pytket import Circuit

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_run_passes, args=(tk.to_dict(), names, child), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(limit):
            raise CompileError(f"pytket: TKET's passes ({', '.join(names)}) did not finish within {limit:g} s on this {tk.n_gates:,}-gate circuit; use Qiskit, a lower level, or a longer time_limit_s")
        status, payload = parent.recv()
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(5)
        parent.close()
    if status != "ok":
        raise CompileError(f"pytket: {payload}")
    return Circuit.from_dict(payload)


#: Standard gates pytket converts directly (used when a circuit must be unrolled first).
UNROLL_BASIS = ["u", "cx", "measure", "reset"]
LEVELS: dict[int, tuple[str, ...]] = {
    0: (),
    1: ("SynthesiseTket",),
    2: ("FullPeepholeOptimise",),
    3: ("FullPeepholeOptimise", "CliffordSimp", "RemoveRedundancies"),
}


class PytketCompiler:
    name = "pytket"
    description = "TKET optimisation passes, then Qiskit maps to the target (level 0)"

    def available(self) -> str | None:
        try:
            import pytket.extensions.qiskit  # noqa: F401
        except ImportError as exc:  # pragma: no cover - pinned dependency
            return f"pytket-qiskit is not installed ({exc})"
        return None

    def compile(self, circuit: QuantumCircuit, options: CompileOptions) -> Compiled:
        from pytket.extensions.qiskit import qiskit_to_tk, tk_to_qiskit
        from qiskit import transpile

        if circuit.parameters:
            raise CompileError("pytket cannot compile a circuit with unbound parameters (pytket-qiskit 0.79 has no symbolic conversion); compile this stage with Qiskit")
        extra = dict(options.extra or {})
        names = extra.pop("passes", None)
        limit = _time_limit(extra)
        if extra:
            raise CompileError(f"pytket: unknown option {next(iter(extra))!r}; known: passes, time_limit_s")
        if names is None:
            names = LEVELS.get(options.optimization_level)
            if names is None:
                raise CompileError(f"pytket: optimization level {options.optimization_level} is not 0–3")
        unknown = [n for n in names if n not in PASSES]
        if unknown:
            raise CompileError(f"pytket: unknown pass {unknown[0]!r}; known: {', '.join(PASSES)}")
        unrolled = False
        try:
            tk = qiskit_to_tk(circuit)
        except Exception:
            # e.g. a controlled subroutine, which pytket-qiskit cannot convert:
            # Qiskit unrolls custom gates to standard ones first (no optimisation).
            try:
                tk = qiskit_to_tk(transpile(circuit, basis_gates=UNROLL_BASIS, optimization_level=0))
                unrolled = True
            except Exception as exc:
                raise CompileError(f"pytket cannot take this circuit: {exc}") from exc
        from pytket.passes import DecomposeBoxes

        DecomposeBoxes().apply(tk)  # subroutines arrive as boxes; TKET optimises their gates
        rec = options.observer
        if names and tk.n_gates > IN_PROCESS_MAX_GATES:
            import time

            t = time.perf_counter()
            tk = _apply_isolated(tk, list(names), limit)
            if rec is not None:
                rec.note("tket", " → ".join(names), (time.perf_counter() - t) * 1000, f"run in a separate process (over {IN_PROCESS_MAX_GATES} gates): the passes are timed together, not one by one")
        else:
            table = _passes()
            for name in names:
                if rec is not None:
                    rec.tket(name, tk, lambda name=name: table[name]().apply(tk))
                else:
                    table[name]().apply(tk)
        optimised = tk_to_qiskit(tk)
        kwargs = target_kwargs(options, stage="qiskit (map to target)")
        out = transpile(optimised, optimization_level=0, **kwargs)
        recipe = ("custom gates unrolled by Qiskit (level 0), then " if unrolled else "") + f"pytket {' → '.join(names) or '(no passes)'}, then transpile(optimization_level=0, seed_transpiler={options.seed}, {target_text(options)})"
        return Compiled(out, self.name, options.optimization_level, recipe)
