"""Target descriptions (``qaulium-qtd/v1``): list, get, register, validate; an instruction's exact matrix."""

from __future__ import annotations

from typing import Any

from qstudio_api.qtd import QTDError, get, instruction, list_targets, register, remove, schema, validate

__all__ = ["QTDError", "get", "instruction", "list_targets", "register", "remove", "schema", "unitary", "validate"]

#: Above this many qubits an instruction's matrix is not built here (2ⁿ × 2ⁿ complex numbers).
UNITARY_MAX_QUBITS = 5


def unitary(name: str, params: list[float] | None = None) -> list[list[complex]]:
    """The exact matrix of a standard instruction (Qiskit's definition), for inspection on small sizes."""
    from qiskit.circuit.library import get_standard_gate_name_mapping
    from qiskit.quantum_info import Operator

    std = get_standard_gate_name_mapping().get(name)
    if std is None:
        raise QTDError(f"{name!r} is not a standard instruction with a known matrix")
    params = list(params or [])
    if len(params) != len(std.params):
        raise QTDError(f"{name} takes {len(std.params)} parameter(s), got {len(params)}")
    if std.num_qubits > UNITARY_MAX_QUBITS:
        raise QTDError(f"{name} acts on {std.num_qubits} qubits; matrices are built up to {UNITARY_MAX_QUBITS}")
    gate = type(std)(*params) if params else std
    try:
        return Operator(gate).data.tolist()
    except Exception as exc:  # noqa: BLE001 - measure, reset, delay: not unitary
        raise QTDError(f"{name} is not a unitary operation: {exc}") from exc


def describe(target_id: str) -> dict[str, Any]:
    """Alias of :func:`get` (the name the UI SDK uses)."""
    return get(target_id)
