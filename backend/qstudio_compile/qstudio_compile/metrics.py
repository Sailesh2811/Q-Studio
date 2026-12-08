"""Figures for a compiled circuit: size, depth, 2-qubit gates, estimated fidelity."""

from __future__ import annotations

from typing import Any

#: Not gates: they cost nothing on a device.
_FREE = frozenset({"barrier", "delay"})


def circuit_metrics(circuit: Any) -> dict[str, Any]:
    ops = [inst for inst in circuit.data if inst.operation.name not in _FREE]
    return {
        "depth": int(circuit.depth(lambda inst: inst.operation.name not in _FREE)),
        "gates": sum(1 for inst in ops if inst.operation.name != "measure"),
        "two_qubit_gates": sum(1 for inst in ops if len(inst.qubits) >= 2),
        "measurements": sum(1 for inst in ops if inst.operation.name == "measure"),
        "swaps": sum(1 for inst in ops if inst.operation.name == "swap"),
    }


def estimated_fidelity(circuit: Any, target: Any) -> dict[str, Any] | None:
    """Π(1 − ε) over the circuit's operations, from the target's reported error rates.

    None when the target reports no error rates (an ideal simulator). Operations
    without a reported rate count as error-free, and the result says how many
    there were, so the estimate is never presented as more complete than it is.
    """
    if target is None:
        return None
    product, rated, unrated = 1.0, 0, 0
    for inst in circuit.data:
        name = inst.operation.name
        if name in _FREE:
            continue
        qargs = tuple(circuit.find_bit(q).index for q in inst.qubits)
        try:
            props = target[name].get(qargs) if name in target.operation_names else None
        except Exception:
            props = None
        error = getattr(props, "error", None)
        if error is None:
            unrated += 1
            continue
        product *= max(0.0, 1.0 - float(error))
        rated += 1
    if rated == 0:
        return None
    return {"value": product, "rated_ops": rated, "unrated_ops": unrated}
