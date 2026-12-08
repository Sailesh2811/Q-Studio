"""Circuits as extensions see them: conversion, metrics, a schedule against a target, and exact analysis.

Circuits are Qiskit ``QuantumCircuit`` objects or OpenQASM 3 text (the form QEG stores). Everything here is
computed from the circuit and, where durations matter, from a target description (QTD); nothing is assumed:
an instruction without a duration in the target has no duration here, and the schedule says so.
"""

from __future__ import annotations

from typing import Any

import numpy as np

NOT_GATES = {"barrier", "delay"}
#: Exact state analysis builds 2ⁿ amplitudes (and 2ⁿ × 2ⁿ for a unitary): kept to sizes that fit.
STATE_MAX_QUBITS = 20
UNITARY_MAX_QUBITS = 12


class CircuitError(ValueError):
    pass


def load(circuit: Any) -> Any:
    from qiskit import QuantumCircuit, qasm3

    if isinstance(circuit, QuantumCircuit):
        return circuit
    try:
        return qasm3.loads(str(circuit))
    except Exception as exc:  # noqa: BLE001
        raise CircuitError(f"not OpenQASM 3 this SDK can read: {exc}") from exc


def to_qasm3(circuit: Any) -> str:
    from qiskit import qasm3

    return str(qasm3.dumps(load(circuit)))


def _ops(qc: Any) -> list[tuple[str, list[int], list[int], list[float]]]:
    out = []
    for inst in qc.data:
        op = inst.operation
        qs = [qc.find_bit(q).index for q in inst.qubits]
        cs = [qc.find_bit(c).index for c in inst.clbits]
        params = []
        for p in op.params:
            try:
                params.append(float(p))
            except (TypeError, ValueError):
                params.append(float("nan"))
        out.append((op.name, qs, cs, params))
    return out


def metrics(circuit: Any, basis: list[str] | None = None) -> dict[str, Any]:
    """Counts, depth, parallel depth, critical path (in gates), measurements, resets, SWAPs, native ratio, and
    the qubits in use (``active_qubits``; ``qubits`` is the program's width, a whole device after compiling)."""
    qc = load(circuit)
    ops = [o for o in _ops(qc) if o[0] not in NOT_GATES]
    gates = [o for o in ops if o[0] not in ("measure", "reset")]
    by_arity = {1: 0, 2: 0, "3+": 0}
    for name, qs, _, _ in gates:
        k = len(qs)
        by_arity[1 if k == 1 else 2 if k == 2 else "3+"] += 1
    counts: dict[str, int] = {}
    for name, *_ in ops:
        counts[name] = counts.get(name, 0) + 1
    depth = int(qc.depth(lambda i: i.operation.name not in NOT_GATES))
    two_q_depth = int(qc.depth(lambda i: len(i.qubits) >= 2 and i.operation.name not in NOT_GATES))
    active = sorted({q for _, qs, _, _ in ops for q in qs})
    out = {
        "qubits": qc.num_qubits,
        #: Qubits some instruction acts on (a compile for a device lists all of the device's qubits).
        "active_qubits": len(active),
        "active": active,
        "clbits": qc.num_clbits,
        "gates": len(gates),
        "single_qubit": by_arity[1],
        "two_qubit": by_arity[2],
        "multi_qubit": by_arity["3+"],
        "depth": depth,
        "two_qubit_depth": two_q_depth,
        "measurements": counts.get("measure", 0),
        "resets": counts.get("reset", 0),
        "swaps": counts.get("swap", 0),
        "gate_counts": dict(sorted(counts.items())),
        "critical_path": critical_path(qc),
    }
    if basis is not None:
        native = sum(n for k, n in counts.items() if k in set(basis) | {"measure", "barrier"})
        out["native_ratio"] = round(native / max(1, sum(counts.values())), 4)
        out["not_native"] = sorted(k for k in counts if k not in set(basis) | {"measure", "barrier", "reset", "delay"})
    return out


def critical_path(circuit: Any) -> list[int]:
    """Indices (in the circuit's instruction list) of one longest dependency chain, by instruction count."""
    qc = load(circuit)
    last_on: dict[str, int] = {}
    length: list[int] = []
    prev: list[int] = []
    for i, inst in enumerate(qc.data):
        wires = [f"q{qc.find_bit(q).index}" for q in inst.qubits] + [f"c{qc.find_bit(c).index}" for c in inst.clbits]
        best, arg = 0, -1
        for w in wires:
            j = last_on.get(w)
            if j is not None and length[j] > best:
                best, arg = length[j], j
        counted = 0 if inst.operation.name in NOT_GATES else 1
        length.append(best + counted)
        prev.append(arg)
        for w in wires:
            last_on[w] = i
    if not length:
        return []
    i = int(np.argmax(length))
    path = []
    while i >= 0:
        if qc.data[i].operation.name not in NOT_GATES:
            path.append(i)
        i = prev[i]
    return path[::-1]


def durations_from(qtd: dict[str, Any]) -> dict[tuple[str, tuple[int, ...]], float]:
    """(instruction, qubits) → seconds, from a target description's per-qubit properties (only those it gives)."""
    out: dict[tuple[str, tuple[int, ...]], float] = {}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            if pq.get("duration_s") is not None:
                out[(ins["name"], tuple(pq["qubits"]))] = float(pq["duration_s"])
    return out


def schedule(circuit: Any, qtd: dict[str, Any] | None = None) -> dict[str, Any]:
    """As-soon-as-possible schedule of a *compiled* circuit (physical qubits) against a target's durations.

    Each instruction starts when its qubits and bits are free. Durations come only from the target; when any
    instruction lacks one the schedule is in *layers* (each instruction one step) and says how many lacked one.
    Idle time per qubit is the time between its first and last instruction not spent in one.
    """
    qc = load(circuit)
    dur = durations_from(qtd) if qtd else {}
    timed = bool(dur)
    free: dict[str, float] = {}
    items = []
    missing: dict[str, int] = {}
    for i, inst in enumerate(qc.data):
        name = inst.operation.name
        qs = [qc.find_bit(q).index for q in inst.qubits]
        cs = [qc.find_bit(c).index for c in inst.clbits]
        wires = [f"q{q}" for q in qs] + [f"c{c}" for c in cs]
        start = max([free.get(w, 0.0) for w in wires], default=0.0)
        if name == "barrier":
            for w in wires:
                free[w] = start
            continue
        d = dur.get((name, tuple(qs))) if timed else None
        if timed and d is None:
            missing[name] = missing.get(name, 0) + 1
        length = d if d is not None else (0.0 if timed else 1.0)
        for w in wires:
            free[w] = start + length
        items.append({"index": i, "name": name, "qubits": qs, "clbits": cs, "start": start, "duration": d if timed else None, "end": start + length})
    total = max((it["end"] for it in items), default=0.0)
    per_qubit = {}
    for q in range(qc.num_qubits):
        mine = [it for it in items if q in it["qubits"]]
        if not mine:
            per_qubit[q] = {"busy": 0.0, "idle": 0.0, "first": None, "last": None, "utilisation": 0.0}
            continue
        busy = sum(it["end"] - it["start"] for it in mine)
        first, last = min(it["start"] for it in mine), max(it["end"] for it in mine)
        span = last - first
        per_qubit[q] = {"busy": busy, "idle": max(0.0, span - busy), "first": first, "last": last, "utilisation": round(busy / span, 4) if span else 1.0}
    return {
        "unit": "seconds" if timed else "layers",
        "total": total,
        "items": items,
        "per_qubit": per_qubit,
        "durations_missing": missing,
        "note": None if timed and not missing else ("no target durations: one layer per instruction" if not timed else f"{sum(missing.values())} instruction(s) have no duration in the target and count as 0"),
    }


# -- exact state analysis (small circuits) -------------------------------------------------------------------


def statevector(circuit: Any) -> np.ndarray:
    """The final state of a circuit without measurements, from MENOS's dense engine."""
    from . import engine

    qc = load(circuit).remove_final_measurements(inplace=False)
    if qc.num_qubits > STATE_MAX_QUBITS:
        raise CircuitError(f"{qc.num_qubits} qubits: state analysis is done up to {STATE_MAX_QUBITS}")
    return np.array(engine.run(qc, statevector=True)["statevector"], dtype=complex)


def unitary(circuit: Any) -> np.ndarray:
    from qiskit.quantum_info import Operator

    qc = load(circuit).remove_final_measurements(inplace=False)
    if qc.num_qubits > UNITARY_MAX_QUBITS:
        raise CircuitError(f"{qc.num_qubits} qubits: unitaries are built up to {UNITARY_MAX_QUBITS}")
    return np.asarray(Operator(qc).data)


def probabilities(state: np.ndarray) -> dict[str, float]:
    n = int(np.log2(len(state)))
    p = np.abs(state) ** 2
    return {format(i, f"0{n}b"): float(v) for i, v in enumerate(p) if v > 1e-12}


def reduced_density(state: np.ndarray, keep: list[int]) -> np.ndarray:
    """The density matrix of qubits ``keep`` (Qiskit order: qubit 0 is the least significant bit)."""
    n = int(np.log2(len(state)))
    psi = state.reshape([2] * n)  # axes: qubit n-1 … qubit 0
    axes_keep = [n - 1 - q for q in sorted(keep, reverse=True)]
    axes_trace = [a for a in range(n) if a not in axes_keep]
    psi = np.transpose(psi, axes_keep + axes_trace).reshape(2 ** len(keep), -1)
    return psi @ psi.conj().T


def bloch(state: np.ndarray, qubit: int) -> list[float]:
    rho = reduced_density(state, [qubit])
    return [float(2 * rho[0, 1].real), float(2 * rho[1, 0].imag), float((rho[0, 0] - rho[1, 1]).real)]


def entropy(rho: np.ndarray) -> float:
    """Von Neumann entropy in bits."""
    w = np.linalg.eigvalsh(rho)
    w = w[w > 1e-12]
    return float(-np.sum(w * np.log2(w)))


def entanglement(state: np.ndarray) -> dict[str, Any]:
    """Per-qubit entanglement with the rest (entropy of its reduced state) for a pure state."""
    n = int(np.log2(len(state)))
    return {"per_qubit_entropy": [entropy(reduced_density(state, [q])) for q in range(n)], "purity": 1.0}


def fidelity(a: np.ndarray, b: np.ndarray) -> float:
    return float(abs(np.vdot(a, b)) ** 2)
