"""Primary SDK adapter: Fragment -> qiskit.QuantumCircuit -> transpile -> OpenQASM 3.

The circuit and its inspectable Python source are produced by the same walk
over the fragment, so the emitted code always matches what runs.
"""

from __future__ import annotations

import math
import re
from typing import Any

from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister, qasm3
from qiskit.circuit import Gate, Parameter, ParameterExpression, ParameterVector
from qiskit.circuit.library import StatePreparation, ZGate

from qstudio_nodes import Fragment
from qstudio_nodes.assemble import AssembledStage, all_symbols

from .base import Artifact, CompileOptions, count_multi_qubit
from .compilers import compile_circuit

_SIMPLE = {
    "id", "h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "rx", "ry", "rz", "p", "u",
    "cx", "cy", "cz", "ch", "cp", "crx", "cry", "crz", "rzz", "swap", "cswap", "ccx", "ccz",
}  # fmt: skip
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _num(x: float) -> str:
    if x == 0:
        return "0.0"
    for k in (1, 2, 3, 4, 6, 8):
        if math.isclose(abs(x), math.pi / k, rel_tol=0, abs_tol=1e-15):
            s = "math.pi" if k == 1 else f"math.pi / {k}"
            return s if x > 0 else f"-{s}"
    return repr(float(x))


class _Builder:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.params: dict[str, ParameterVector] = {}
        self.gates: dict[str, Gate] = {}

    # parameters ---------------------------------------------------------------------
    def param(self, p: Any) -> tuple[float | ParameterExpression, str]:
        if isinstance(p, dict):
            name = str(p["sym"])
            if not _IDENT.match(name):
                raise ValueError(f"invalid parameter symbol {name!r}")
            if name not in self.params:
                raise ValueError(f"undeclared parameter symbol {name!r}")
            i, mul, add = int(p.get("i", 0)), float(p.get("mul", 1.0)), float(p.get("add", 0.0))
            expr: ParameterExpression | Parameter = self.params[name][i]
            code = f"{name}[{i}]"
            if mul != 1.0:
                expr, code = expr * mul, f"{_num(mul)} * {code}"
            if add != 0.0:
                expr, code = expr + add, f"{code} + {_num(add)}"
            return expr, code
        return float(p), _num(float(p))

    # circuits -----------------------------------------------------------------------
    def circuit(self, frag: Fragment, var: str, cregs: list[str] | None = None, indent: str = "") -> QuantumCircuit:
        regs: list[Any] = [QuantumRegister(frag.num_qubits, "q")]
        creg_objs: dict[str, ClassicalRegister] = {}
        for name in cregs or []:
            creg_objs[name] = ClassicalRegister(frag.cregs[name], name)
            regs.append(creg_objs[name])
        qc = QuantumCircuit(*regs)
        reg_code = ", ".join([f'QuantumRegister({frag.num_qubits}, "q")'] + [f'ClassicalRegister({frag.cregs[c]}, "{c}")' for c in cregs or []])
        self.lines.append(f"{indent}{var} = QuantumCircuit({reg_code})")
        offsets = {c: 0 for c in creg_objs}
        for op in frag.ops:
            self.op(qc, var, frag, op, creg_objs, offsets, indent)
        return qc

    def subgate(self, name: str, frag: Fragment) -> Gate:
        key = f"g_{name}"
        if key not in self.gates:
            for subname, sub in sorted(frag.subs.items()):
                self.subgate(f"{name}__{subname}", sub)
            self.lines.append(f"\n# subroutine {name}")
            qc = self.circuit(_rename_subs(frag, name), f"_{key}")
            self.gates[key] = qc.to_gate(label=name)
            self.gates[key].name = name
            self.lines.append(f'{key} = _{key}.to_gate(label="{name}")')
            self.lines.append(f'{key}.name = "{name}"')
        return self.gates[key]

    def op(self, qc: QuantumCircuit, var: str, frag: Fragment, op: dict[str, Any], cregs: dict[str, ClassicalRegister], offsets: dict[str, int], indent: str) -> None:
        name, qs = op["op"], list(op.get("q", []))
        emit = self.lines.append
        if name in _SIMPLE:
            vals, codes = zip(*(self.param(p) for p in op.get("p", []))) if op.get("p") else ((), ())
            getattr(qc, name)(*vals, *qs)
            emit(f"{indent}{var}.{name}({', '.join([*codes, *map(str, qs)])})")
        elif name == "mcx":
            qc.mcx(qs[:-1], qs[-1])
            emit(f"{indent}{var}.mcx({qs[:-1]}, {qs[-1]})")
        elif name == "mcz":
            qc.append(ZGate().control(len(qs) - 1, annotated=False), qs)
            emit(f"{indent}{var}.append(ZGate().control({len(qs) - 1}, annotated=False), {qs})")
        elif name == "mcp":
            val, code = self.param(op["p"][0])
            qc.mcp(val, qs[:-1], qs[-1])
            emit(f"{indent}{var}.mcp({code}, {qs[:-1]}, {qs[-1]})")
        elif name == "barrier":
            qc.barrier(*qs)
            emit(f"{indent}{var}.barrier({', '.join(map(str, qs))})")
        elif name == "reset":
            for q in qs:
                qc.reset(q)
                emit(f"{indent}{var}.reset({q})")
        elif name == "prep":
            amps = [float(a) for a in op["amps"]]
            qc.append(state_preparation(amps), qs)
            emit(f"{indent}{var}.append(StatePreparation({amps!r}), {qs})")
        elif name == "measure":
            creg = cregs[op["c"]]
            if "b" in op:  # explicit bit positions (e.g. imported QASM)
                bits = [int(b) for b in op["b"]]
            else:
                start = offsets[op["c"]]
                bits = list(range(start, start + len(qs)))
                offsets[op["c"]] = start + len(qs)
            qc.measure(qs, [creg[b] for b in bits])
            emit(f"{indent}{var}.measure({qs}, [{var}.cregs[{list(cregs).index(op['c'])}][b] for b in {bits}])")
        elif name == "if":
            if op["c"] not in cregs:
                raise ValueError(f"classically controlled block refers to unknown register {op['c']!r} (only allowed at stage level)")
            creg = cregs[op["c"]]
            ref = f"{var}.cregs[{list(cregs).index(op['c'])}]"
            value = int(op["value"])
            if "bit" in op:
                cond: Any = (creg[int(op["bit"])], value)
                ref = f"{ref}[{int(op['bit'])}]"
            else:
                cond = (creg, value)
            emit(f"{indent}with {var}.if_test(({ref}, {value})):")
            with qc.if_test(cond):
                for inner in op["body"]:
                    self.op(qc, var, frag, inner, cregs, offsets, indent + "    ")
        elif name == "call":
            sub_name = str(op["sub"])
            gate: Gate = self.subgate(sub_name, frag.subs[sub_name])
            code = f"g_{sub_name}"
            if op.get("inv"):
                gate, code = gate.inverse(), f"{code}.inverse()"
            ctrl = int(op.get("ctrl", 0))
            if ctrl:
                gate, code = gate.control(ctrl, annotated=False), f"{code}.control({ctrl}, annotated=False)"
            for _ in range(max(1, int(op.get("pow", 1)))):
                qc.append(gate, qs)
                emit(f"{indent}{var}.append({code}, {qs})")
        else:
            raise ValueError(f"Qiskit adapter: unsupported op {name!r}")


def state_preparation(amps: list[float]) -> Gate:
    """Exact state preparation: Qiskit's ``StatePreparation``, or our own when it fails.

    For some vectors (an 8-qubit Gaussian, heavy-tailed densities) Qiskit 2.5.2's
    isometry synthesis reports "Input matrix is not unitary". Then the state is
    prepared by uniformly controlled RY rotations (Möttönen et al. 2004) and a
    diagonal gate for signs: exact, with the same 2ⁿ scaling.
    """
    gate = StatePreparation(amps)
    try:
        gate.definition
        return gate
    except ValueError:
        return rotations_prep(amps)


def rotations_prep(amps: list[float]) -> Gate:
    import numpy as np
    from qiskit.circuit.library import DiagonalGate, UCRYGate

    a = np.asarray(amps, dtype=complex)
    a = a / np.linalg.norm(a)
    n = int(round(math.log2(len(a))))
    mag = np.abs(a)
    qc = QuantumCircuit(n, name="state_prep")
    # Most significant qubit first; each next qubit is rotated conditioned on the ones above it.
    for t in range(n - 1, -1, -1):
        # Index i = high·2^(t+1) + bit_t·2^t + low; the controls are the qubits above t,
        # lowest first, so a UCRY angle index equals `high`.
        weights = (mag**2).reshape(-1, 2, 2**t).sum(axis=2)
        angles = list(2 * np.arctan2(np.sqrt(weights[:, 1]), np.sqrt(weights[:, 0])))
        controls = list(range(t + 1, n))
        if controls:
            qc.append(UCRYGate(angles), [t, *controls])
        else:
            qc.ry(angles[0], t)
    phases = np.where(mag > 1e-15, a / np.where(mag > 1e-15, mag, 1), 1)
    if not np.allclose(phases, phases[0]):
        qc.append(DiagonalGate(list(phases / phases[0])), range(n))
    return qc.to_gate(label="state_prep")


def _rename_subs(frag: Fragment, prefix: str) -> Fragment:
    """Give nested subroutines globally unique names (prefix__name)."""
    if not frag.subs:
        return frag
    mapping = {k: f"{prefix}__{k}" for k in frag.subs}
    ops = [dict(o, sub=mapping[o["sub"]]) if o["op"] == "call" else o for o in frag.ops]
    return Fragment(frag.num_qubits, ops, dict(frag.symbols), dict(frag.cregs), {mapping[k]: v for k, v in frag.subs.items()})


def fragment_to_circuit(frag: Fragment, cregs: list[str] | None = None) -> tuple[QuantumCircuit, str]:
    """Build a QuantumCircuit and the equivalent Python source."""
    b = _Builder()
    for name, size in sorted(all_symbols(frag).items()):
        if not _IDENT.match(name):
            raise ValueError(f"invalid parameter symbol {name!r}")
        b.params[name] = ParameterVector(name, size)
        b.lines.append(f'{name} = ParameterVector("{name}", {size})')
    for name, sub in sorted(frag.subs.items()):
        b.subgate(name, sub)
    b.lines.append("\n# stage circuit")
    qc = b.circuit(frag, "qc", sorted(frag.cregs) if cregs is None else cregs)
    header = [
        "# Generated by qstudio_compile (Qiskit adapter). Rebuilds the stage circuit.",
        "import math",
        "from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister",
        "from qiskit.circuit import ParameterVector",
        "from qiskit.circuit.library import StatePreparation, ZGate",
        "",
    ]
    return qc, "\n".join(header + b.lines) + "\n"


class QiskitAdapter:
    name = "qiskit"

    def lower(self, stage_id: str, assembled: AssembledStage, options: CompileOptions) -> Artifact:
        frag = assembled.fragment
        cregs = sorted(frag.cregs)
        qc, source = fragment_to_circuit(frag, cregs)
        compiled = compile_circuit(qc, options, source=source)
        tqc = compiled.circuit
        source += f"\n# compiled for the selected target with {compiled.compiler}:\n# {compiled.recipe}\n"
        try:
            text = qasm3.dumps(tqc)
        except Exception as exc:  # keep the artifact inspectable even if export fails
            text = f"// OpenQASM 3 export failed: {exc}\n"
        return Artifact(
            stage_id=stage_id,
            sdk=self.name,
            qasm3=text,
            python_source=source,
            native=tqc,
            num_qubits=frag.num_qubits,
            depth=int(tqc.depth()),
            gate_counts={str(k): int(v) for k, v in sorted(tqc.count_ops().items())},
            two_qubit_gates=count_multi_qubit(tqc),
            symbols=all_symbols(frag),
            creg_owner=dict(assembled.creg_owner),
            creg_order=cregs,
            source=qc,
            compile_info={
                "compiler": compiled.compiler,
                "optimization_level": compiled.optimization_level,
                "recipe": compiled.recipe,
                "compile_ms": compiled.compile_ms,
                "cached": compiled.cached,
                "key": compiled.key,
                "check": compiled.check,
                **({"approximate": compiled.approx_info} if compiled.approx_info else {}),
                **({"passes": compiled.passes} if compiled.passes is not None else {}),
            },
            approx_source=compiled.approx_source,
        )
