"""OpenQASM 3 (and Qiskit circuit) -> circuit-block ops.

The micro composer emits QASM 3 locally; parsing goes through Qiskit's importer
here so there is exactly one parser.
"""

from __future__ import annotations

import math
import re
from typing import Any

from qiskit import ClassicalRegister, QuantumCircuit, qasm3
from qiskit.circuit import ParameterExpression, ParameterVectorElement

from qstudio_nodes.fragment import GATES

_ALIASES = {"cnot": "cx", "toffoli": "ccx", "fredkin": "cswap", "i": "id", "phase": "p", "cphase": "cp", "u3": "u", "U": "u"}
_MC = {"mcx": "mcx", "mcx_gray": "mcx", "mcx_recursive": "mcx", "mcx_vchain": "mcx", "mcphase": "mcp"}


_INDEXED = re.compile(r"^(.+)_(\d+)$")
_CK = re.compile(r"^c\d+(x|z|p)$")


def _param(p: Any, symbols: dict[str, int]) -> Any:
    if isinstance(p, ParameterExpression) and p.parameters:
        if len(p.parameters) != 1:
            raise ValueError(f"parameter expression {p} uses several symbols; only affine single-symbol expressions are supported")
        (sym,) = tuple(p.parameters)
        if isinstance(sym, ParameterVectorElement):
            name, idx = sym.vector.name, sym.index
        elif m := _INDEXED.match(sym.name):  # composer convention: theta_3 == theta[3]
            name, idx = m.group(1), int(m.group(2))
        else:
            name, idx = sym.name, 0
        symbols[name] = max(symbols.get(name, 0), idx + 1)
        # affine fit: value = mul * x + add
        add = float(p.bind({sym: 0}))
        mul = float(p.bind({sym: 1})) - add
        if not math.isclose(float(p.bind({sym: 2})), 2 * mul + add, abs_tol=1e-9):
            raise ValueError(f"parameter expression {p} is not affine")
        return {"sym": name, "i": idx, "mul": mul, "add": add}
    return float(p)


def circuit_to_ops(qc: QuantumCircuit) -> dict[str, Any]:
    qindex = {q: i for i, q in enumerate(qc.qubits)}
    creg_of: dict[Any, tuple[str, int]] = {}
    cregs: dict[str, int] = {}
    for reg in qc.cregs:
        cregs[reg.name] = reg.size
        for i, bit in enumerate(reg):
            creg_of[bit] = (reg.name, i)
    ops: list[dict[str, Any]] = []
    symbols: dict[str, int] = {}

    def emit(inst: Any, qargs: list[int], cargs: list[Any], ops: list[dict[str, Any]] = ops) -> None:
        name = _ALIASES.get(inst.name, inst.name)
        name = _MC.get(name, name)
        if m := _CK.match(name):  # Qiskit names ctrl(k) @ g as c<k>g (c3z, c4x, …)
            name = {"x": "mcx", "z": "mcz", "p": "mcp"}[m.group(1)]
        if name == "measure":
            reg, bit = creg_of[cargs[0]]
            ops.append({"op": "measure", "q": qargs, "c": reg, "b": [bit]})
        elif name == "if_else":
            target, value = inst.condition
            if len(inst.blocks) > 1 and inst.blocks[1] is not None and len(inst.blocks[1].data):
                raise ValueError("if/else with an else branch is not supported; use two conditions")
            if isinstance(target, ClassicalRegister):
                op_if: dict[str, Any] = {"op": "if", "q": [], "c": target.name, "value": int(value)}
            else:
                reg, bit = creg_of[target]
                op_if = {"op": "if", "q": [], "c": reg, "bit": bit, "value": int(value)}
            body_circ = inst.blocks[0]
            sub_q = {q: qargs[i] for i, q in enumerate(body_circ.qubits)}
            body: list[dict[str, Any]] = []
            for sub in body_circ.data:
                emit(sub.operation, [sub_q[q] for q in sub.qubits], list(sub.clbits), body)
            op_if["body"] = body
            ops.append(op_if)
        elif name == "barrier":
            ops.append({"op": "barrier", "q": qargs})
        elif name == "reset":
            ops.append({"op": "reset", "q": qargs})
        elif name in GATES:
            op: dict[str, Any] = {"op": name, "q": qargs}
            if inst.params:
                op["p"] = [_param(p, symbols) for p in inst.params]
            ops.append(op)
        elif inst.definition is not None:
            sub_q = {q: qargs[i] for i, q in enumerate(inst.definition.qubits)}
            for sub in inst.definition.data:
                emit(sub.operation, [sub_q[q] for q in sub.qubits], list(sub.clbits), ops)
        else:
            raise ValueError(f"unsupported instruction {inst.name!r}")

    for ci in qc.data:
        emit(ci.operation, [qindex[q] for q in ci.qubits], list(ci.clbits))
    return {"num_qubits": qc.num_qubits, "ops": ops, "symbols": dict(sorted(symbols.items())), "cregs": cregs}


def parse_qasm3(source: str) -> dict[str, Any]:
    return circuit_to_ops(qasm3.loads(source))
