"""The workload a command receives: the open workflow, compiled (not run) for a target, stage by stage."""

from __future__ import annotations

from typing import Any

from . import qeg
from .circuit import load


class WorkloadError(ValueError):
    pass


def with_layout(qc: Any, layout: dict[str, Any] | None) -> Any:
    """Put the compile's qubit placement (``program.layout`` of the QEG) back on a circuit read from OpenQASM,
    which cannot carry it. Without a recorded layout the circuit has none (reading OpenQASM gives a placeholder
    whose qubits belong to no register; it is removed)."""
    from qiskit.circuit import QuantumRegister
    from qiskit.transpiler import Layout, TranspileLayout

    qc._layout = None
    if not layout:
        return qc
    initial, final, n_in = layout["initial"], layout["final"], int(layout["input_qubits"])
    if len(final) != len(initial) or qc.num_qubits > len(initial):
        return qc
    if qc.num_qubits < len(initial):  # OpenQASM lists only the physical qubits used; the device has the rest
        from qiskit.circuit import Qubit

        qc.add_bits([Qubit() for _ in range(len(initial) - qc.num_qubits)])
    regs = [QuantumRegister(n_in, "q")] + ([QuantumRegister(len(initial) - n_in, "ancilla")] if len(initial) > n_in else [])
    virt = [b for r in regs for b in r]
    qc._layout = TranspileLayout(
        initial_layout=Layout({virt[v]: p for v, p in enumerate(initial)}),
        input_qubit_mapping={b: i for i, b in enumerate(virt)},
        final_layout=Layout({qc.qubits[p]: t for p, t in enumerate(final)}),
        _input_qubit_count=n_in,
        _output_qubit_list=list(qc.qubits),
    )
    return qc


def graph_of(payload: Any) -> dict[str, Any]:
    wf = (payload or {}).get("workflow") or {}
    g = wf.get("graph")
    if not isinstance(g, dict):
        raise WorkloadError("no workflow was sent: open a workflow first")
    return g


def stages(payload: Any, target: str = "backend:menos", *, optimization_level: int | None = None, compiler: str | None = None, snapshots: bool = False, observe: Any = qeg.observe) -> dict[str, Any]:
    """``{"qeg", "stages": [{"id", "nodes", "spans", "ops", "source", "compiled", "passes", "compile"}]}`` for each
    compiled stage (``ops``: the IR's assembled operations; ``spans``: the range of them each node produced).

    ``source`` and ``compiled`` are Qiskit circuits (the IR's assembled stage before and after the compiler).
    ``observe`` is the SDK's ``qeg.observe``, or the permission-checked one from ``ctx.sdk``.
    """
    objects: dict[str, Any] = {}
    doc = observe(graph_of(payload), target, optimization_level=optimization_level, compiler=compiler, snapshots=snapshots, circuits=objects)
    out = []
    for st in doc["stages"]:
        if st.get("compiled") is None:
            continue
        have = objects.get(st["id"]) or {}
        source, compiled = have.get("source"), have.get("compiled")
        if compiled is None:  # not from this process: read the recorded program
            source = load(st["source"]["qasm3"]) if st.get("source") and st["source"].get("qasm3") else None
            compiled = with_layout(load(st["compiled"]["qasm3"]), st["compiled"].get("layout"))
        out.append({
            "id": st["id"],
            "nodes": st.get("nodes", []),
            "spans": st.get("source_spans") or [],
            "ops": (st.get("ir_operations") or {}).get("ops") or [],
            "source": source.copy() if source is not None else None,
            "compiled": compiled.copy(),
            "passes": (st.get("compile") or {}).get("passes") or [],
            "compile": st.get("compile") or {},
        })
    if not out:
        notes = [f"{s['id']}: {s.get('note', 'not compiled')}" for s in doc["stages"]]
        raise WorkloadError("the workflow has no quantum stage that compiles on its own" + (f" ({'; '.join(notes)})" if notes else ""))
    return {"qeg": doc, "stages": out}
