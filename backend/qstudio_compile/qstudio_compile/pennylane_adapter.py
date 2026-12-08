"""PennyLane adapter: Fragment -> PennyLane quantum function.

The quantum function and its inspectable PennyLane source are produced by the
same walk over the fragment. Wires are the stage's global qubit indices;
Qiskit bit order is preserved when counts are assembled by the backend
(bitstring character ``n-1-k`` is classical bit ``k``).

Not supported (rejected with a clear message):
* classically controlled ``if`` blocks and ``reset`` (dynamic circuits),
* a gate on a qubit after that qubit was measured (true mid-circuit measurement).
Terminal measurements become samples of the measured wires.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pennylane as qml
from qiskit import qasm3

from qstudio_nodes import Fragment
from qstudio_nodes.assemble import AssembledStage, all_symbols

from .base import Artifact, CompileOptions, count_multi_qubit
from .compilers import CompileError
from .qiskit_adapter import fragment_to_circuit

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: fragment op -> (PennyLane op name, number of params)
_SIMPLE: dict[str, str] = {
    "id": "Identity", "h": "Hadamard", "x": "PauliX", "y": "PauliY", "z": "PauliZ",
    "s": "S", "t": "T", "sx": "SX", "rx": "RX", "ry": "RY", "rz": "RZ",
    "p": "PhaseShift", "u": "U3", "cx": "CNOT", "cy": "CY", "cz": "CZ", "ch": "CH",
    "cp": "ControlledPhaseShift", "crx": "CRX", "cry": "CRY", "crz": "CRZ",
    "rzz": "IsingZZ", "swap": "SWAP", "cswap": "CSWAP", "ccx": "Toffoli",
}  # fmt: skip
_ADJOINT = {"sdg": "S", "tdg": "T"}
_MULTI_CONTROLLED = {"ccz": "PauliZ", "mcx": "PauliX", "mcz": "PauliZ", "mcp": "PhaseShift"}


class UnsupportedForPennyLane(ValueError):
    pass


@dataclass
class PennyLaneProgram:
    """What the PennyLane backends execute."""

    num_qubits: int
    qfunc: Callable[[dict[str, list[float]]], None]
    #: (creg, bit, wire) for every terminal measurement, in op order
    measured: list[tuple[str, int, int]] = field(default_factory=list)
    cregs: dict[str, int] = field(default_factory=dict)


def _num(x: float) -> str:
    for k in (1, 2, 4, 8):
        if math.isclose(abs(x), math.pi / k, abs_tol=1e-15):
            s = "math.pi" if k == 1 else f"math.pi / {k}"
            return s if x > 0 else f"-{s}"
    return repr(float(x))


def _wl(labels: list[str]) -> str:
    return "[" + ", ".join(labels) + "]"


class _Walker:
    """Applies ops to PennyLane (when ``bindings`` is given) and/or emits code.

    ``wires`` are the real wire numbers used when applying; ``labels`` are how
    those wires are written in the emitted code (``3`` at stage level, ``w[0]``
    inside an emitted subroutine).
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.subs: list[str] = []
        self.defined: set[str] = set()

    def param(self, p: Any, bindings: dict[str, list[float]] | None) -> tuple[float, str]:
        if isinstance(p, dict):
            name, i = str(p["sym"]), int(p.get("i", 0))
            if not _IDENT.match(name):
                raise UnsupportedForPennyLane(f"invalid parameter symbol {name!r}")
            mul, add = float(p.get("mul", 1.0)), float(p.get("add", 0.0))
            code = f"params[{name!r}][{i}]"
            if mul != 1.0:
                code = f"{_num(mul)} * {code}"
            if add != 0.0:
                code = f"{code} + {_num(add)}"
            if bindings is None:
                return 0.0, code
            if name not in bindings or i >= len(bindings[name]):
                raise UnsupportedForPennyLane(f"parameter {name}[{i}] is unbound")
            return mul * float(bindings[name][i]) + add, code
        return float(p), _num(float(p))

    def body(self, frag: Fragment, wires: list[int], labels: list[str], bindings: dict[str, list[float]] | None, indent: str, emit: bool) -> None:
        for op in frag.ops:
            self.op(frag, op, wires, labels, bindings, indent, emit)

    def op(self, frag: Fragment, op: dict[str, Any], wires: list[int], labels: list[str], bindings: dict[str, list[float]] | None, indent: str, emit: bool) -> None:
        name = op["op"]
        local = list(op.get("q", []))
        qs = [wires[q] for q in local]
        ql = [labels[q] for q in local]
        apply = bindings is not None

        def out(line: str) -> None:
            if emit:
                self.lines.append(indent + line)

        if name == "measure":
            return
        if name == "barrier":
            if apply:
                qml.Barrier(wires=qs)
            out(f"qml.Barrier(wires={_wl(ql)})")
            return
        if name in ("if", "reset"):
            raise UnsupportedForPennyLane(
                f"'{name}' (dynamic circuit) is not supported by the PennyLane adapter; run this stage on a Qiskit backend"
            )
        vals: list[float] = []
        codes: list[str] = []
        for p in op.get("p", []):
            v, c = self.param(p, bindings)
            vals.append(v)
            codes.append(c)
        if name in _SIMPLE:
            if apply:
                getattr(qml, _SIMPLE[name])(*vals, wires=qs)
            out(f"qml.{_SIMPLE[name]}({', '.join([*codes, f'wires={_wl(ql)}'])})")
        elif name in _ADJOINT:
            if apply:
                qml.adjoint(getattr(qml, _ADJOINT[name]))(wires=qs)
            out(f"qml.adjoint(qml.{_ADJOINT[name]})(wires={_wl(ql)})")
        elif name in _MULTI_CONTROLLED:
            base = _MULTI_CONTROLLED[name]
            if apply:
                qml.ctrl(getattr(qml, base), control=qs[:-1])(*vals, wires=qs[-1])
            out(f"qml.ctrl(qml.{base}, control={_wl(ql[:-1])})({', '.join([*codes, f'wires={ql[-1]}'])})")
        elif name == "prep":
            amps = [float(a) for a in op["amps"]]
            # Qiskit amplitude index: qubit 0 is the least significant bit.
            if apply:
                qml.StatePrep(amps, wires=list(reversed(qs)))
            out(f"qml.StatePrep({amps!r}, wires={_wl(list(reversed(ql)))})")
        elif name == "call":
            self.call(frag, op, qs, ql, bindings, indent, emit)
        else:
            raise UnsupportedForPennyLane(f"PennyLane adapter: unsupported op {name!r}")

    def call(self, frag: Fragment, op: dict[str, Any], qs: list[int], ql: list[str], bindings: dict[str, list[float]] | None, indent: str, emit: bool) -> None:
        sub_name = str(op["sub"])
        sub = frag.subs[sub_name]
        k = int(op.get("ctrl", 0))
        fn_name = "sub_" + re.sub(r"[^A-Za-z0-9_]", "_", sub_name)
        if emit and fn_name not in self.defined:
            self.defined.add(fn_name)
            inner = _Walker()
            inner.defined = self.defined
            inner.subs = self.subs
            inner.body(sub, list(range(sub.num_qubits)), [f"w[{i}]" for i in range(sub.num_qubits)], None, "    ", emit=True)
            self.subs.append("\n".join([f"def {fn_name}(w, params):", *(inner.lines or ["    pass"])]) + "\n")

        targets = qs[k:]

        def apply() -> None:
            self.body(sub, targets, [str(t) for t in targets], bindings, "", emit=False)

        fn: Callable[[], Any] = apply
        code = fn_name
        if op.get("inv"):
            fn = qml.adjoint(fn)
            code = f"qml.adjoint({code})"
        if k:
            fn = qml.ctrl(fn, control=qs[:k])
            code = f"qml.ctrl({code}, control={_wl(ql[:k])})"
        for _ in range(max(1, int(op.get("pow", 1)))):
            if bindings is not None:
                fn()
            if emit:
                self.lines.append(f"{indent}{code}({_wl(ql[k:])}, params)")


def check_supported(frag: Fragment) -> None:
    """Reject dynamic features and real mid-circuit measurement up front."""
    measured: set[int] = set()

    for i, op in enumerate(frag.ops):
        name = op["op"]
        if name in ("if", "reset"):
            raise UnsupportedForPennyLane(
                f"op {i} ('{name}') needs dynamic circuits, which the PennyLane backends do not support here; run this stage on a Qiskit backend"
            )
        if name == "measure":
            measured.update(op["q"])
        elif name != "barrier" and measured.intersection(op.get("q", [])):
            raise UnsupportedForPennyLane(
                f"op {i} ('{name}') acts on a qubit after it was measured (mid-circuit measurement); run this stage on a Qiskit backend"
            )


def terminal_measurements(frag: Fragment) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    cursor: dict[str, int] = {}
    for op in frag.ops:
        if op["op"] != "measure":
            continue
        reg = str(op["c"])
        for j, q in enumerate(op["q"]):
            bit = int(op["b"][j]) if "b" in op else cursor.get(reg, 0)
            cursor[reg] = bit + 1
            out.append((reg, bit, int(q)))
    return out


class PennyLaneAdapter:
    name = "pennylane"

    def lower(self, stage_id: str, assembled: AssembledStage, options: CompileOptions) -> Artifact:
        if options.compiler != "qiskit" or options.extra:
            raise CompileError("the PennyLane backend runs the circuit as built; a compiler choice applies to the Qiskit-based backends (MENOS, Aer, IBM)")
        frag = assembled.fragment
        check_supported(frag)
        measured = terminal_measurements(frag)
        n = frag.num_qubits

        wires = list(range(n))
        labels = [str(w) for w in wires]

        def qfunc(bindings: dict[str, list[float]]) -> None:
            _Walker().body(frag, wires, labels, bindings, "", emit=False)

        walker = _Walker()
        walker.body(frag, wires, labels, None, "    ", emit=True)
        subs, body = walker.subs, walker.lines
        sampled = [w for _, _, w in measured]
        ret = f"qml.sample(wires={sampled})" if measured else f"qml.probs(wires={list(reversed(range(n)))})"
        source = "\n".join(
            [
                "# Generated by qstudio_compile (PennyLane adapter). Wires are the stage's qubits.",
                "import math",
                "import pennylane as qml",
                "",
                *subs,
                f'dev = qml.device("default.qubit", wires={n})',
                "",
                "",
                "@qml.qnode(dev, shots=1024)" if measured else "@qml.qnode(dev)",
                "def circuit(params):",
                *(body or ["    pass"]),
                f"    return {ret}",
                "",
                f"# symbols: {all_symbols(frag) or 'none'}; counts use Qiskit bit order (bit 0 rightmost)",
                "",
            ]
        )
        qc, _ = fragment_to_circuit(frag, sorted(frag.cregs))
        try:
            text = qasm3.dumps(qc)
        except Exception as exc:
            text = f"// OpenQASM 3 export failed: {exc}\n"
        program = PennyLaneProgram(n, qfunc, measured, dict(frag.cregs))
        return Artifact(
            stage_id=stage_id,
            sdk=self.name,
            qasm3=text,
            python_source=source,
            native=program,
            num_qubits=n,
            depth=int(qc.depth()),
            gate_counts={str(k): int(v) for k, v in sorted(qc.count_ops().items())},
            two_qubit_gates=count_multi_qubit(qc),
            symbols=all_symbols(frag),
            creg_owner=dict(assembled.creg_owner),
            creg_order=sorted(frag.cregs),
        )
