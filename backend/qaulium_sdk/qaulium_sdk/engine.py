"""Run a circuit on MENOS with explicit budgets, and get MENOS's own account of what it did.

This calls MENOS in the calling process (an extension's service process). It never falls back to another
simulator: if MENOS cannot take the circuit, the call is refused with MENOS's or Studio's reason, so a result
is always MENOS's.
"""

from __future__ import annotations

from typing import Any


class EngineRefused(RuntimeError):
    """MENOS will not run this (unsupported construct, or no engine fits the budgets); the message says why."""


def process_counters() -> dict[str, Any]:
    """This process as the operating system reports it now (psutil). A value it does not give is None."""
    import time

    import psutil

    p = psutil.Process()
    with p.oneshot():
        cpu = p.cpu_times()
        mem = p.memory_info()
        try:
            io = p.io_counters()
        except (AttributeError, psutil.Error):  # not on every platform
            io = None
        threads = p.num_threads()
    peak = getattr(mem, "peak_wset", None)  # Windows: the process's peak working set
    if peak is None:
        try:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024  # Linux reports KiB
        except (ImportError, OSError):
            peak = None
    return {"at": time.time(), "cpu_s": cpu.user + cpu.system, "rss_bytes": mem.rss, "peak_rss_bytes": peak, "threads": threads,
            "read_bytes": getattr(io, "read_bytes", None), "write_bytes": getattr(io, "write_bytes", None)}


def counters_between(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """What the operating system measured for this process across one run (MENOS holds the interpreter lock
    during a run, so the process is read before and after it, not during)."""

    def d(k: str) -> Any:
        return None if a.get(k) is None or b.get(k) is None else b[k] - a[k]

    wall = b["at"] - a["at"]
    return {
        "wall_s": wall,
        "cpu_s": d("cpu_s"),
        "cpu_parallelism": (d("cpu_s") / wall) if wall > 0 and d("cpu_s") is not None else None,
        "rss_after_bytes": b["rss_bytes"],
        "rss_change_bytes": d("rss_bytes"),
        "peak_rss_bytes_process_lifetime": b["peak_rss_bytes"],
        "threads_after": b["threads"],
        "read_bytes": d("read_bytes"),
        "write_bytes": d("write_bytes"),
    }


def parse_plan_of(result: Any) -> dict[str, Any]:
    from qstudio_exec.menos_backend import parse_plan

    return parse_plan(result.explain())


def preflight(circuit: Any) -> str | None:
    """None when MENOS can take the circuit, else the reason it cannot."""
    from qstudio_exec.menos_backend import unsupported

    return unsupported(_circuit(circuit))


def _circuit(circuit: Any) -> Any:
    from qiskit import QuantumCircuit, qasm3

    return circuit if isinstance(circuit, QuantumCircuit) else qasm3.loads(str(circuit))


#: How many times composite gates are expanded into their definitions before giving up.
MAX_EXPANSIONS = 8


def _convertible(qc: Any, convert: Any, unsupported: type[Exception]) -> tuple[Any, int]:
    """MENOS's program for ``qc``. Studio's composite gates (an oracle, a modular multiplier) carry a definition
    but no matrix, which MENOS's converter needs; each is expanded into its definition, which is exact, until
    the circuit converts. Returns the program and how many levels were expanded."""
    for level in range(MAX_EXPANSIONS + 1):
        try:
            return convert(qc), level
        except unsupported:
            if level == MAX_EXPANSIONS:
                raise
            expanded = qc.decompose()
            if expanded == qc:
                raise
            qc = expanded
    raise AssertionError("unreachable")


def run(
    circuit: Any,
    *,
    shots: int | None = 1024,
    seed: int | None = None,
    statevector: bool = False,
    time_budget_s: float | None = None,
    memory_budget_mb: int | None = None,
) -> dict[str, Any]:
    """Counts (``shots``) or the statevector (``statevector=True``, no measurements) of ``circuit`` on MENOS.

    Returns ``{"counts"| "statevector", "engine": "menos", "method", "exact", "plan", "execute_seconds", ...}``
    where ``plan`` is MENOS's ``explain()`` parsed (which engine it chose and why).
    """
    import menos
    from menos.qiskit.convert import convert_circuit
    from qstudio_exec.menos_backend import max_threads, parse_plan, warm

    qc = _circuit(circuit)
    why = preflight(qc)
    if why:
        raise EngineRefused(f"MENOS cannot run this circuit: {why}")
    if statevector and qc.cregs:
        qc = qc.remove_final_measurements(inplace=False)
    o = menos.RunOptions()
    if seed is not None:
        o.seed = int(seed)
    o.max_threads = max_threads()
    if time_budget_s:
        o.time_budget_seconds = float(time_budget_s)
    if memory_budget_mb:
        o.memory_budget_bytes = int(memory_budget_mb) * 1024 * 1024
    if statevector:
        o.want_statevector = True
    else:
        o.shots = int(shots or 1024)
    warm()
    program, expanded = _convertible(qc, convert_circuit, menos.UnsupportedFeatureError)
    before = process_counters()
    try:
        result = menos.run(program, o)
    except menos.ResourceExceededError as exc:
        raise EngineRefused(f"MENOS found no engine within the budgets: {exc}") from exc
    after = process_counters()
    plan = parse_plan(result.explain())
    out: dict[str, Any] = {
        "engine": "menos",
        "menos_version": getattr(menos, "__version__", None),
        "method": plan.get("engine"),
        "exact": bool(result.exact),
        "plan": plan,
        "execute_seconds": result.execute_seconds,
        "sample_seconds": result.sample_seconds,
        "state_bytes": result.actual_state_bytes,
        "num_qubits": qc.num_qubits,
        "process": counters_between(before, after),
        "expanded_levels": expanded,
    }
    if statevector:
        out["statevector"] = [complex(a) for a in result.statevector]
    else:
        n = qc.num_clbits
        out["counts"] = {format(int(k, 16), f"0{n}b"): int(v) for k, v in dict(result.counts).items()}
        out["shots"] = int(shots or 1024)
    return out
