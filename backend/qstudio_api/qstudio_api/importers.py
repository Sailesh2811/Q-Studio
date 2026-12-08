"""Import circuit blocks from Qiskit or PennyLane source — without executing it.

The source is parsed with :mod:`ast` and a small, fixed subset is *interpreted*:
imports of the SDK/math modules, numeric assignments, ``for … in range(…)``
loops, ``Parameter``/``ParameterVector``, and gate calls. Anything outside that
subset is rejected with its line number. No user code ever runs on the server.

Parameters become block symbols; ``theta[i]`` and affine expressions
(``2*theta[0] + 0.5``) are supported, matching the fragment model.
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass
from typing import Any

from qstudio_nodes.fragment import GATES

MAX_OPS = 20_000
#: Loop iterations per import, all loops together: a body that emits no gates must not run forever (risk AV-5).
MAX_LOOP_STEPS = 100_000


class ImportRejected(ValueError):
    def __init__(self, node: ast.AST | None, message: str) -> None:
        line = getattr(node, "lineno", None)
        super().__init__(f"line {line}: {message}" if line else message)


@dataclass(frozen=True)
class Sym:
    """Affine reference ``mul * name[i] + add``."""

    name: str
    i: int = 0
    mul: float = 1.0
    add: float = 0.0

    def to_json(self) -> dict[str, Any]:
        return {"sym": self.name, "i": self.i, "mul": self.mul, "add": self.add}


@dataclass(frozen=True)
class SymVector:
    name: str
    size: int


_SAFE_NAME = re.compile(r"[^A-Za-z0-9_]")


def _sym_name(raw: str) -> str:
    name = _SAFE_NAME.sub("_", raw.replace("θ", "theta").replace("φ", "phi").replace("λ", "lam"))
    return name if name and not name[0].isdigit() else f"p_{name}"


class _Interp:
    allowed_modules: dict[str, str] = {}

    def __init__(self) -> None:
        self.env: dict[str, Any] = {"pi": math.pi}
        self.ops: list[dict[str, Any]] = []
        self.symbols: dict[str, int] = {}
        self.num_qubits = 0
        self.cregs: dict[str, int] = {}

    # -- expressions ---------------------------------------------------------------
    def value(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float | str) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in self.env:
                raise ImportRejected(node, f"unknown name {node.id!r}")
            return self.env[node.id]
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in ("math", "np", "numpy") and node.attr == "pi":
                return math.pi
            raise ImportRejected(node, f"unsupported attribute {ast.unparse(node)!r}")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            v = self.value(node.operand)
            return self._neg(v) if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            return self._binop(node, self.value(node.left), self.value(node.right))
        if isinstance(node, ast.List | ast.Tuple):
            return [self.value(e) for e in node.elts]
        if isinstance(node, ast.Subscript):
            base = self.value(node.value)
            idx = self.value(node.slice)
            if isinstance(base, SymVector):
                if not isinstance(idx, int) or not 0 <= idx < base.size:
                    raise ImportRejected(node, f"index {idx} out of range for {base.name}")
                return Sym(base.name, idx)
            if isinstance(base, list) and isinstance(idx, int):
                return base[idx]
            raise ImportRejected(node, "unsupported subscript")
        if isinstance(node, ast.Call):
            return self.call_value(node)
        raise ImportRejected(node, f"unsupported expression {ast.unparse(node)!r}")

    def call_value(self, node: ast.Call) -> Any:
        raise ImportRejected(node, f"unsupported call {ast.unparse(node.func)!r}")

    @staticmethod
    def _neg(v: Any) -> Any:
        return Sym(v.name, v.i, -v.mul, -v.add) if isinstance(v, Sym) else -v

    def _binop(self, node: ast.BinOp, a: Any, b: Any) -> Any:
        op = node.op
        if isinstance(a, int | float) and isinstance(b, int | float):
            if isinstance(op, ast.Add):
                return a + b
            if isinstance(op, ast.Sub):
                return a - b
            if isinstance(op, ast.Mult):
                return a * b
            if isinstance(op, ast.Div):
                return a / b
            if isinstance(op, ast.FloorDiv):
                return a // b
            if isinstance(op, ast.Pow) and abs(b) <= 64:
                return a**b
            if isinstance(op, ast.Mod):
                return a % b
        if isinstance(a, Sym) and isinstance(b, int | float):
            if isinstance(op, ast.Add):
                return Sym(a.name, a.i, a.mul, a.add + b)
            if isinstance(op, ast.Sub):
                return Sym(a.name, a.i, a.mul, a.add - b)
            if isinstance(op, ast.Mult):
                return Sym(a.name, a.i, a.mul * b, a.add * b)
            if isinstance(op, ast.Div):
                return Sym(a.name, a.i, a.mul / b, a.add / b)
        if isinstance(b, Sym) and isinstance(a, int | float):
            if isinstance(op, ast.Add):
                return Sym(b.name, b.i, b.mul, b.add + a)
            if isinstance(op, ast.Sub):
                return Sym(b.name, b.i, -b.mul, a - b.add)
            if isinstance(op, ast.Mult):
                return Sym(b.name, b.i, b.mul * a, b.add * a)
        raise ImportRejected(node, "only affine expressions of a single parameter are supported")

    # -- statements -------------------------------------------------------------------
    def run(self, body: list[ast.stmt]) -> None:
        for stmt in body:
            self.statement(stmt)

    def statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Import | ast.ImportFrom):
            mod = stmt.module if isinstance(stmt, ast.ImportFrom) else None
            names = [mod] if mod else [a.name for a in stmt.names]
            for n in names:
                root = (n or "").split(".")[0]
                if root not in self.allowed_modules:
                    raise ImportRejected(stmt, f"import of {n!r} is not allowed")
            if isinstance(stmt, ast.Import):
                for a in stmt.names:
                    self.env[a.asname or a.name.split(".")[0]] = ("module", a.name)
            else:
                for a in stmt.names:
                    self.env[a.asname or a.name] = ("symbol", a.name)
            return
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            self.env[stmt.targets[0].id] = self.assign_value(stmt.value)
            return
        if isinstance(stmt, ast.For):
            self.loop(stmt)
            return
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            return  # docstring
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            self.gate_call(stmt.value)
            return
        if isinstance(stmt, ast.Pass):
            return
        raise ImportRejected(stmt, f"unsupported statement {type(stmt).__name__}")

    def assign_value(self, node: ast.AST) -> Any:
        return self.value(node)

    def loop(self, stmt: ast.For) -> None:
        if not isinstance(stmt.target, ast.Name) or not (
            isinstance(stmt.iter, ast.Call) and isinstance(stmt.iter.func, ast.Name) and stmt.iter.func.id == "range"
        ):
            raise ImportRejected(stmt, "only `for <name> in range(...)` loops are supported")
        args = [self.value(a) for a in stmt.iter.args]
        if not all(isinstance(a, int) for a in args):
            raise ImportRejected(stmt, "range() arguments must be integers")
        try:
            span = range(*args)
        except (TypeError, ValueError) as exc:
            raise ImportRejected(stmt, f"invalid range(): {exc}") from exc
        if len(span) > MAX_LOOP_STEPS:
            raise ImportRejected(stmt, f"loop of {len(span)} iterations exceeds the {MAX_LOOP_STEPS} an import allows")
        for i in span:
            self._steps = getattr(self, "_steps", 0) + 1
            if self._steps > MAX_LOOP_STEPS:
                raise ImportRejected(stmt, f"loops exceed {MAX_LOOP_STEPS} iterations in total")
            self.env[stmt.target.id] = i
            self.run(stmt.body)
            if len(self.ops) > MAX_OPS:
                raise ImportRejected(stmt, f"circuit exceeds {MAX_OPS} operations")

    def gate_call(self, node: ast.Call) -> None:
        raise ImportRejected(node, f"unsupported call {ast.unparse(node.func)!r}")

    # -- emission ----------------------------------------------------------------------
    def param(self, node: ast.AST, v: Any) -> Any:
        if isinstance(v, Sym):
            self.symbols[v.name] = max(self.symbols.get(v.name, 0), v.i + 1)
            return v.to_json()
        if isinstance(v, int | float):
            return float(v)
        raise ImportRejected(node, "gate parameters must be numbers or parameters")

    def qubit(self, node: ast.AST, v: Any) -> int:
        if not isinstance(v, int) or v < 0:
            raise ImportRejected(node, f"qubit index must be a non-negative integer, got {v!r}")
        self.num_qubits = max(self.num_qubits, v + 1)
        return v

    def emit(self, node: ast.AST, name: str, qubits: list[int], params: list[Any]) -> None:
        if name not in GATES:
            raise ImportRejected(node, f"unsupported gate {name!r}")
        op: dict[str, Any] = {"op": name, "q": qubits}
        if params:
            op["p"] = params
        self.ops.append(op)

    def result(self) -> dict[str, Any]:
        if not self.ops:
            raise ImportRejected(None, "no gates found")
        return {"num_qubits": self.num_qubits, "ops": self.ops, "symbols": dict(sorted(self.symbols.items())), "cregs": self.cregs}


# -- Qiskit ----------------------------------------------------------------------------------

_QISKIT_ALIASES = {"cnot": "cx", "toffoli": "ccx", "fredkin": "cswap", "i": "id", "u3": "u"}


class QiskitImporter(_Interp):
    allowed_modules = {"qiskit": "qiskit", "math": "math", "numpy": "numpy"}

    def __init__(self) -> None:
        super().__init__()
        self.circuit: str | None = None

    def call_value(self, node: ast.Call) -> Any:
        fn = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        args = [self.value(a) for a in node.args]
        if fn == "Parameter":
            return Sym(_sym_name(str(args[0])))
        if fn == "ParameterVector":
            return SymVector(_sym_name(str(args[0])), int(args[1]))
        if fn == "QuantumRegister":
            return ("qreg", int(args[0]))
        if fn == "ClassicalRegister":
            name = str(args[1]) if len(args) > 1 else "c"
            return ("creg", int(args[0]), name)
        if fn == "QuantumCircuit":
            return ("circuit", args)
        raise ImportRejected(node, f"unsupported call {fn!r}")

    def assign_value(self, node: ast.AST) -> Any:
        v = self.value(node)
        if isinstance(v, tuple) and v and v[0] == "circuit":
            for a in v[1]:
                if isinstance(a, int):
                    if self.num_qubits == 0:
                        self.num_qubits = a
                    else:
                        self.cregs["c"] = a
                elif isinstance(a, tuple) and a[0] == "qreg":
                    self.num_qubits += a[1]
                elif isinstance(a, tuple) and a[0] == "creg":
                    self.cregs[a[2]] = a[1]
            if isinstance(node, ast.Call):
                self.circuit = "pending"
        return v

    def statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            fn = stmt.value.func
            if isinstance(fn, ast.Name) and fn.id == "QuantumCircuit" and isinstance(stmt.targets[0], ast.Name):
                if self.circuit not in (None, "pending"):
                    raise ImportRejected(stmt, "only one QuantumCircuit per import")
                self.assign_value(stmt.value)
                self.circuit = stmt.targets[0].id
                self.env[self.circuit] = ("circuit",)
                return
        super().statement(stmt)

    def gate_call(self, node: ast.Call) -> None:
        f = node.func
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == self.circuit):
            raise ImportRejected(node, f"unsupported call {ast.unparse(f)!r}; only methods of the circuit are imported")
        name = _QISKIT_ALIASES.get(f.attr, f.attr)
        args = [self.value(a) for a in node.args]
        if name == "measure_all":
            n = self.num_qubits
            self.cregs["meas"] = n
            for q in range(n):
                self.ops.append({"op": "measure", "q": [q], "c": "meas", "b": [q]})
            return
        if name == "measure":
            qs, cs = args
            qs = qs if isinstance(qs, list) else [qs]
            cs = cs if isinstance(cs, list) else [cs]
            reg = next(iter(self.cregs), "c")
            self.cregs.setdefault(reg, self.num_qubits)
            for q, c in zip(qs, cs, strict=True):
                self.ops.append({"op": "measure", "q": [self.qubit(node, q)], "c": reg, "b": [int(c)]})
            return
        if name in ("barrier", "reset"):
            qs = [q for a in args for q in (a if isinstance(a, list) else [a])] or list(range(self.num_qubits))
            if name == "reset":
                for q in qs:
                    self.ops.append({"op": "reset", "q": [self.qubit(node, q)]})
            else:
                self.ops.append({"op": "barrier", "q": [self.qubit(node, q) for q in qs]})
            return
        if name in ("mcx", "mcp"):
            if name == "mcx":
                controls, target = args[0], args[1]
                params: list[Any] = []
            else:
                params, controls, target = [self.param(node, args[0])], args[1], args[2]
            qs = [self.qubit(node, q) for q in [*controls, target]]
            self.emit(node, name, qs, params)
            return
        if name not in GATES:
            raise ImportRejected(node, f"unsupported gate {f.attr!r}")
        nq, npar = GATES[name]
        if nq is None or len(args) != nq + npar:
            raise ImportRejected(node, f"{f.attr} expects {npar} parameter(s) and {nq} qubit(s)")
        params = [self.param(node, a) for a in args[:npar]]
        self.emit(node, name, [self.qubit(node, q) for q in args[npar:]], params)


# -- PennyLane --------------------------------------------------------------------------------

_PL_GATES: dict[str, tuple[str, int]] = {
    "Hadamard": ("h", 0), "PauliX": ("x", 0), "PauliY": ("y", 0), "PauliZ": ("z", 0),
    "S": ("s", 0), "T": ("t", 0), "SX": ("sx", 0), "Identity": ("id", 0),
    "RX": ("rx", 1), "RY": ("ry", 1), "RZ": ("rz", 1), "PhaseShift": ("p", 1), "U3": ("u", 3),
    "CNOT": ("cx", 0), "CZ": ("cz", 0), "CY": ("cy", 0), "SWAP": ("swap", 0),
    "Toffoli": ("ccx", 0), "CSWAP": ("cswap", 0),
    "CRX": ("crx", 1), "CRY": ("cry", 1), "CRZ": ("crz", 1), "ControlledPhaseShift": ("cp", 1),
    "IsingZZ": ("rzz", 1), "MultiControlledX": ("mcx", 0),
}  # fmt: skip


class PennyLaneImporter(_Interp):
    allowed_modules = {"pennylane": "pennylane", "math": "math", "numpy": "numpy"}

    def __init__(self) -> None:
        super().__init__()
        self.qml: set[str] = set()

    def statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Import):
            for a in stmt.names:
                if a.name == "pennylane":
                    self.qml.add(a.asname or "pennylane")
        if isinstance(stmt, ast.FunctionDef):
            for arg in stmt.args.args:  # function arguments become parameter vectors
                self.env[arg.arg] = SymVector(_sym_name(arg.arg), 64)
            for inner in stmt.body:
                if isinstance(inner, ast.Return):
                    self.measurement(inner.value)
                else:
                    self.statement(inner)
            return
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call) and self._is_qml(stmt.value.func, "device"):
            for kw in stmt.value.keywords:
                if kw.arg == "wires":
                    w = self.value(kw.value)
                    self.num_qubits = max(self.num_qubits, w if isinstance(w, int) else len(w))
            return
        super().statement(stmt)

    def _is_qml(self, f: ast.AST, attr: str | None = None) -> bool:
        return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in self.qml and (attr is None or f.attr == attr)

    def _wires(self, node: ast.Call, positional: list[Any]) -> list[int]:
        for kw in node.keywords:
            if kw.arg == "wires":
                w = self.value(kw.value)
                return [self.qubit(node, x) for x in (w if isinstance(w, list) else [w])]
        if positional:
            w = positional[-1]
            return [self.qubit(node, x) for x in (w if isinstance(w, list) else [w])]
        raise ImportRejected(node, "missing wires=")

    def gate_call(self, node: ast.Call) -> None:
        if not self._is_qml(node.func):
            raise ImportRejected(node, f"unsupported call {ast.unparse(node.func)!r}")
        assert isinstance(node.func, ast.Attribute)
        op = node.func.attr
        args = [self.value(a) for a in node.args]
        if op == "Barrier":
            self.ops.append({"op": "barrier", "q": self._wires(node, args)})
            return
        if op == "Rot":  # RZ(omega) RY(theta) RZ(phi), applied phi first
            phi, theta, omega = args[:3]
            (w,) = self._wires(node, args[3:])
            for name, v in (("rz", phi), ("ry", theta), ("rz", omega)):
                self.emit(node, name, [w], [self.param(node, v)])
            return
        if op not in _PL_GATES:
            raise ImportRejected(node, f"unsupported PennyLane operation qml.{op}")
        name, npar = _PL_GATES[op]
        params = [self.param(node, a) for a in args[:npar]]
        self.emit(node, name, self._wires(node, args[npar:]), params)

    def measurement(self, node: ast.AST | None) -> None:
        if node is None:
            return
        calls = node.elts if isinstance(node, ast.Tuple | ast.List) else [node]
        for call in calls:
            if isinstance(call, ast.Call) and self._is_qml(call.func) and isinstance(call.func, ast.Attribute):
                if call.func.attr in ("probs", "sample", "counts"):
                    wires = self._wires(call, []) if call.keywords else list(range(self.num_qubits))
                    self.cregs["c"] = self.num_qubits
                    for w in wires:
                        self.ops.append({"op": "measure", "q": [w], "c": "c", "b": [w]})
                continue  # expval/var: not part of the circuit block
            raise ImportRejected(call, "unsupported return value")

    def result(self) -> dict[str, Any]:
        out = super().result()
        # Function-argument vectors were sized generously; keep the used length.
        return out


def import_circuit(language: str, source: str) -> dict[str, Any]:
    if len(source) > 200_000:
        raise ImportRejected(None, "source is too large")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ImportRejected(None, f"line {exc.lineno}: syntax error: {exc.msg}") from exc
    interp: _Interp
    if language == "qiskit":
        interp = QiskitImporter()
    elif language == "pennylane":
        interp = PennyLaneImporter()
    else:
        raise ImportRejected(None, f"unknown language {language!r}; use qasm3, qiskit or pennylane")
    interp.run(tree.body)
    return interp.result()
