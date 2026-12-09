"""Shared SDK functions for the architect extension (extensions/architect). Core quantum logic lives here, not in the extension.

The *design model* is a plain JSON document the Circuit designer edits (no second circuit library):

    {"qubits": 3,
     "cregs": [{"name": "c", "size": 3}],
     "gates": {"bell": {"qubits": 2, "params": [], "ops": [...]}},      # custom gates: sub-circuits on local qubits
     "ops": [op, ...]}

An op is one of

    {"name": "h", "targets": [0]}                                        a standard gate (Qiskit's names), qubits in gate order
    {"name": "rx", "targets": [1], "params": ["pi/2"]}                   parameters are numbers or expressions
    {"name": "x", "targets": [2], "controls": [0, 1], "ctrl_state": [1, 1]}   any gate may take controls (multi-controlled)
    {"name": "bell", "targets": [0, 1]}                                  a custom gate defined in "gates"
    {"name": "measure", "targets": [0], "clbits": [1]} / reset / barrier
    {"name": "if", "condition": {...}, "then": [ops], "else": [ops]}     an if-block (OpenQASM 3 ``if``)
    any gate op may carry "condition": {"creg": "c", "value": 2}  or  {"clbit": 1, "value": 1}

Everything is read and written through Qiskit's circuit model (``to_qiskit`` / ``from_qiskit``), so OpenQASM 2/3,
Qiskit Python, Cirq text, TKET and the simulators all see the same circuit. What a format cannot hold is
refused with the reason, never approximated.
"""

from __future__ import annotations

import ast
import copy
import json
import math
import re
from fractions import Fraction
from typing import Any

import numpy as np

MAX_QUBITS = 24
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
RESERVED = {"measure", "reset", "barrier", "if", "else", "q", "qc", "e", "pi", "tau", "euler", "sqrt", "circuit", "cirq", "else_", "gate", "include", "qubit", "bit", "input", "output"}
NON_GATES = {"delay", "measure", "reset", "global_phase"}
CONSTANTS = {"pi": math.pi, "tau": math.tau, "euler": math.e}
FUNCTIONS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "exp": math.exp, "ln": math.log, "asin": math.asin, "acos": math.acos, "atan": math.atan}


class DesignError(ValueError):
    """The design cannot be built or converted; the message says why."""


# -- parameter expressions ------------------------------------------------------------------------------------------


def _parse_expr(expr: Any) -> ast.AST:
    if isinstance(expr, bool) or not isinstance(expr, (int, float, str)):
        raise DesignError(f"parameter {expr!r} is not a number or an expression")
    try:
        return ast.parse(str(expr).strip().replace("^", "**"), mode="eval").body
    except SyntaxError as exc:
        raise DesignError(f"parameter {expr!r} is not a valid expression") from exc


def _walk(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in CONSTANTS:
            return CONSTANTS[node.id]
        raise DesignError(f"unknown name {node.id!r} in a parameter (known: pi, tau, euler and this gate's own parameters)")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _walk(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
        a, b = _walk(node.left, env), _walk(node.right, env)
        try:
            return {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: a / b, ast.Pow: lambda: a**b}[type(node.op)]()
        except ZeroDivisionError as exc:
            raise DesignError("division by zero in a parameter") from exc
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and len(node.args) == 1 and not node.keywords:
        v = _walk(node.args[0], env)
        if not isinstance(v, (int, float)):
            raise DesignError(f"{node.func.id}() of a gate parameter is not supported; use it only on numbers")
        try:
            return FUNCTIONS[node.func.id](v)
        except ValueError as exc:
            raise DesignError(f"{node.func.id}({v}): {exc}") from exc
    raise DesignError("a parameter may use numbers, pi, tau, euler, + - * / ** ( ), sqrt sin cos tan exp ln asin acos atan, and the gate's own parameters")


def evaluate(expr: Any, env: dict[str, Any] | None = None) -> Any:
    """The value of a parameter expression (a float, or a Qiskit Parameter expression when ``env`` holds Parameters)."""
    return _walk(_parse_expr(expr), env or {})


def nice(x: float) -> Any:
    """A float as ``pi`` text when it is a small rational multiple of pi (so a designer shows ``pi/2``), else the float."""
    if x == 0:
        return 0
    r = x / math.pi
    f = Fraction(r).limit_denominator(16)
    if abs(float(f) - r) < 1e-12 and f != 0:
        num, den = f.numerator, f.denominator
        top = "pi" if abs(num) == 1 else f"{abs(num)}*pi"
        s = top if den == 1 else f"{top}/{den}"
        return ("-" if num < 0 else "") + s
    return float(x)


# -- the gate catalogue (Qiskit's standard gates) --------------------------------------------------------------------


def _std() -> dict[str, Any]:
    from qiskit.circuit.library import get_standard_gate_name_mapping

    return {k: v for k, v in get_standard_gate_name_mapping().items() if k not in NON_GATES}


PALETTE_GROUPS: list[tuple[str, list[str]]] = [
    ("Single qubit", ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "sxdg", "id"]),
    ("Rotations and phase", ["rx", "ry", "rz", "p", "u", "r"]),
    ("Two qubit", ["cx", "cy", "cz", "ch", "swap", "iswap", "dcx", "ecr", "csx", "cp", "crx", "cry", "crz", "rxx", "ryy", "rzz", "rzx"]),
    ("Three qubit", ["ccx", "ccz", "cswap"]),
]


def palette() -> dict[str, Any]:
    """The designer's palette, from Qiskit's gate definitions: name, qubits, parameters, group."""
    std = _std()
    groups = []
    seen = set()
    for title, names in PALETTE_GROUPS:
        items = []
        for n in names:
            if n in std:
                seen.add(n)
                items.append({"name": n, "qubits": std[n].num_qubits, "params": len(std[n].params)})
        groups.append({"title": title, "gates": items})
    rest = [{"name": n, "qubits": g.num_qubits, "params": len(g.params)} for n, g in sorted(std.items()) if n not in seen]
    groups.append({"title": "More standard gates", "gates": rest})
    return {"groups": groups, "other": ["measure", "reset", "barrier", "if"], "max_qubits": MAX_QUBITS}


# -- the model ---------------------------------------------------------------------------------------------------------


def empty(qubits: int = 2, clbits: int = 0) -> dict[str, Any]:
    return {"qubits": qubits, "cregs": [{"name": "c", "size": clbits}] if clbits else [], "gates": {}, "ops": []}


def normalise(model: Any) -> dict[str, Any]:
    if not isinstance(model, dict):
        raise DesignError("the design is not a document")
    m = copy.deepcopy(model)
    m.setdefault("cregs", [])
    m.setdefault("gates", {})
    m.setdefault("ops", [])
    return m


def _cl_total(m: dict[str, Any]) -> int:
    return sum(int(c.get("size", 0)) for c in m.get("cregs") or [])


def _op_qubits(op: dict[str, Any]) -> set[int]:
    qs = {int(q) for q in (op.get("targets") or []) + (op.get("controls") or [])}
    for k in ("then", "else"):
        for s in op.get(k) or []:
            qs |= _op_qubits(s)
    return qs


def check(model: Any) -> list[dict[str, Any]]:
    """Every problem in a design: ``{"severity", "path", "message"}``; ``path`` is the op index (and nested position)."""
    out: list[dict[str, Any]] = []

    def bad(path: list[Any], msg: str, sev: str = "error") -> None:
        out.append({"severity": sev, "path": path, "message": msg})

    try:
        m = normalise(model)
    except DesignError as exc:
        return [{"severity": "error", "path": [], "message": str(exc)}]
    std = _std()
    n = m.get("qubits")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_QUBITS:
        return [{"severity": "error", "path": [], "message": f"the number of qubits must be a whole number from 1 to {MAX_QUBITS}"}]
    names = set()
    for c in m["cregs"]:
        nm, sz = c.get("name"), c.get("size")
        if not isinstance(nm, str) or not IDENT.match(nm) or nm in RESERVED:
            bad([], f"classical register name {nm!r} is not allowed")
        elif nm in names:
            bad([], f"classical register {nm!r} is declared twice")
        if not isinstance(sz, int) or isinstance(sz, bool) or not 1 <= sz <= 64:
            bad([], f"classical register {nm!r} needs a size from 1 to 64")
        names.add(nm)
    gates = m["gates"]
    for gname, g in gates.items():
        if not IDENT.match(gname) or gname in RESERVED or gname in std:
            bad([], f"custom gate name {gname!r} is not allowed (it must be an identifier that is not a standard gate or a keyword)")
        if not isinstance(g, dict) or not isinstance(g.get("qubits"), int) or not 1 <= g["qubits"] <= 8:
            bad([], f"custom gate {gname!r} needs 1 to 8 qubits")
            continue
        for p in g.get("params") or []:
            if not isinstance(p, str) or not IDENT.match(p) or p in CONSTANTS:
                bad([], f"custom gate {gname!r}: parameter name {p!r} is not allowed")
    # custom gates may not call themselves, directly or through each other
    graph = {k: {o.get("name") for o in _flat(v.get("ops") or []) if o.get("name") in gates} for k, v in gates.items() if isinstance(v, dict)}
    state: dict[str, int] = {}

    def cyc(k: str) -> bool:
        if state.get(k) == 1:
            return True
        if state.get(k) == 2:
            return False
        state[k] = 1
        if any(cyc(d) for d in graph.get(k, ())):
            return True
        state[k] = 2
        return False

    for k in list(graph):
        if cyc(k):
            bad([], f"custom gate {k!r} contains itself (directly or through another custom gate)")
            break
    total = _cl_total(m)
    cr = {c.get("name"): c.get("size") for c in m["cregs"]}
    for gname, g in gates.items():
        if isinstance(g, dict) and isinstance(g.get("qubits"), int):
            _check_ops(g.get("ops") or [], g["qubits"], 0, {}, set(g.get("params") or []), m, std, lambda p, s, sev="error", g=gname: bad(["gate", g, *p], s, sev), True)
    _check_ops(m["ops"], n, total, cr, set(), m, std, bad, False)
    if m["ops"] and not any(o.get("name") not in ("barrier",) for o in m["ops"]):
        bad([], "the circuit has only barriers", "warning")
    return out


def _flat(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    res = []
    for o in ops:
        res.append(o)
        res += _flat(o.get("then") or []) + _flat(o.get("else") or [])
    return res


def _check_ops(ops: Any, n: int, total_cl: int, cregs: dict[str, int], pnames: set[str], m: dict[str, Any], std: dict[str, Any], bad: Any, in_def: bool) -> None:
    gates = m["gates"]
    if not isinstance(ops, list):
        bad([], "ops must be a list")
        return
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            bad([i], "an op must be an object")
            continue
        name = op.get("name")
        qs = op.get("targets") or []
        cs = op.get("controls") or []

        def where(msg: str, sev: str = "error", i: int = i) -> None:
            bad([i], msg, sev)

        if name == "if":
            if in_def:
                where("an if-block cannot be part of a custom gate (a gate is unitary)")
            _check_cond(op.get("condition"), total_cl, cregs, where)
            _check_ops(op.get("then") or [], n, total_cl, cregs, pnames, m, std, lambda p, s, sev="error", i=i: bad([i, "then", *p], s, sev), in_def)
            _check_ops(op.get("else") or [], n, total_cl, cregs, pnames, m, std, lambda p, s, sev="error", i=i: bad([i, "else", *p], s, sev), in_def)
            if not op.get("then"):
                where("the if-block has nothing in it", "warning")
            continue
        if not isinstance(qs, list) or not isinstance(cs, list) or not all(isinstance(q, int) and not isinstance(q, bool) for q in qs + cs):
            where("qubits must be whole numbers")
            continue
        for q in qs + cs:
            if not 0 <= q < n:
                where(f"qubit {q} does not exist (the circuit has {n})")
        if len(set(qs + cs)) != len(qs + cs):
            where("a qubit is used twice in one operation")
        if op.get("condition") is not None:
            if in_def:
                where("a condition cannot be part of a custom gate")
            _check_cond(op["condition"], total_cl, cregs, where)
        if name in ("measure", "reset", "barrier"):
            if in_def and name != "barrier":
                where(f"{name} cannot be part of a custom gate (a gate is unitary)")
            if cs:
                where(f"{name} takes no controls")
            if name == "measure":
                cl = op.get("clbits") or []
                if len(cl) != len(qs) or not qs:
                    where("measure needs one classical bit for each qubit")
                for c in cl:
                    if not isinstance(c, int) or not 0 <= c < total_cl:
                        where(f"classical bit {c} does not exist (the circuit has {total_cl}); add a classical register")
            elif name == "reset" and not qs:
                where("reset needs a qubit")
            continue
        if name in std:
            want, nparams = std[name].num_qubits, len(std[name].params)
            pnames_here = pnames
        elif name in gates and isinstance(gates[name], dict) and isinstance(gates[name].get("qubits"), int):
            want, nparams = gates[name]["qubits"], len(gates[name].get("params") or [])
            pnames_here = pnames
        else:
            where(f"unknown gate {name!r}")
            continue
        if len(qs) != want:
            where(f"{name} acts on {want} qubit(s), {len(qs)} given")
        params = op.get("params") or []
        if len(params) != nparams:
            where(f"{name} takes {nparams} parameter(s), {len(params)} given")
        for p in params:
            try:
                evaluate(p, {k: 0.0 for k in pnames_here})
            except DesignError as exc:
                where(str(exc))
        if cs:
            st = op.get("ctrl_state")
            if st is not None and (not isinstance(st, list) or len(st) != len(cs) or any(b not in (0, 1) for b in st)):
                where("ctrl_state needs a 0 or 1 for each control")
        elif op.get("ctrl_state") is not None:
            where("ctrl_state is given without controls", "warning")


def _check_cond(cond: Any, total_cl: int, cregs: dict[str, int], where: Any) -> None:
    if not isinstance(cond, dict):
        where("a condition is {creg, value} or {clbit, value}")
        return
    if "creg" in cond:
        if cond["creg"] not in cregs:
            where(f"classical register {cond['creg']!r} does not exist")
        elif not isinstance(cond.get("value"), int) or not 0 <= cond["value"] < 2 ** cregs[cond["creg"]]:
            where(f"the value must be a whole number from 0 to {2 ** cregs[cond['creg']] - 1} for register {cond['creg']!r}")
    elif "clbit" in cond:
        if not isinstance(cond["clbit"], int) or not 0 <= cond["clbit"] < total_cl:
            where(f"classical bit {cond['clbit']} does not exist")
        if cond.get("value") not in (0, 1):
            where("a bit condition compares with 0 or 1")
    else:
        where("a condition is {creg, value} or {clbit, value}")


def _require_valid(m: dict[str, Any]) -> None:
    errs = [i for i in check(m) if i["severity"] == "error"]
    if errs:
        e = errs[0]
        where = f" (operation {e['path'][0] + 1})" if e["path"] and isinstance(e["path"][0], int) else ""
        raise DesignError(e["message"] + where)


# -- design -> Qiskit ----------------------------------------------------------------------------------------------------


def to_qiskit(model: Any) -> Any:
    """The design as a Qiskit ``QuantumCircuit`` (checks it first; refuses what does not check)."""
    from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister

    m = normalise(model)
    _require_valid(m)
    regs: list[Any] = [QuantumRegister(m["qubits"], "q")] + [ClassicalRegister(int(c["size"]), c["name"]) for c in m["cregs"]]
    qc = QuantumCircuit(*regs)
    _emit(qc, m["ops"], _Defs(m), {}, m)
    return qc


class _Defs:
    """Custom gate definitions as Qiskit circuits (parameters as Parameter objects), built on demand.

    A call binds the definition's parameters to the call's values, so every instance is an ordinary bound gate
    (Qiskit sorts a gate's parameters by name, which is why binding is done by name here, never by position).
    """

    def __init__(self, m: dict[str, Any]) -> None:
        self.m = m
        self.subs: dict[str, tuple[Any, dict[str, Any]]] = {}
        self.plain: dict[str, Any] = {}

    def sub(self, name: str) -> tuple[Any, dict[str, Any]]:
        from qiskit import QuantumCircuit
        from qiskit.circuit import Parameter

        if name not in self.subs:
            g = self.m["gates"][name]
            qc = QuantumCircuit(int(g["qubits"]), name=name)
            env = {p: Parameter(p) for p in g.get("params") or []}
            self.subs[name] = (qc, env)  # registered first: a definition is built once
            _emit(qc, g.get("ops") or [], self, env, self.m)
        return self.subs[name]

    def gate(self, name: str, values: list[Any]) -> Any:
        qc, env = self.sub(name)
        if not env:
            if name not in self.plain:
                self.plain[name] = qc.to_gate()
            return self.plain[name]
        declared = list(self.m["gates"][name].get("params") or [])
        return qc.assign_parameters(dict(zip((env[d] for d in declared), values))).to_gate()


def _gate_for(op: dict[str, Any], defs: _Defs, env: dict[str, Any]) -> Any:
    name = op["name"]
    vals = [evaluate(p, env) for p in op.get("params") or []]
    std = _std()
    g = (type(std[name])(*vals) if vals else std[name].copy()) if name in std else defs.gate(name, vals)
    if op.get("controls"):
        cs = op["controls"]
        st = op.get("ctrl_state")
        g = g.control(len(cs), ctrl_state=sum(int(b) << k for k, b in enumerate(st)) if st else None)
    return g


def _emit(qc: Any, ops: list[dict[str, Any]], defs: _Defs, env: dict[str, Any], m: dict[str, Any]) -> None:
    for op in ops:
        name = op["name"]
        if name == "if":
            _if(qc, op["condition"], op.get("then") or [], op.get("else") or [], defs, env, m)
            continue
        if op.get("condition") is not None:
            plain = {k: v for k, v in op.items() if k != "condition"}
            _if(qc, op["condition"], [plain], [], defs, env, m)
            continue
        qs = [qc.qubits[q] for q in op.get("targets") or []]
        if name == "barrier":
            qc.barrier(*(qs or qc.qubits))
        elif name == "reset":
            for q in qs:
                qc.reset(q)
        elif name == "measure":
            for q, c in zip(qs, op["clbits"]):
                qc.measure(q, qc.clbits[c])
        else:
            g = _gate_for(op, defs, env)
            qc.append(g, [qc.qubits[q] for q in (op.get("controls") or []) + (op.get("targets") or [])])


def _if(qc: Any, cond: dict[str, Any], then: list[dict[str, Any]], other: list[dict[str, Any]], defs: _Defs, env: dict[str, Any], m: dict[str, Any]) -> None:
    c = (next(r for r in qc.cregs if r.name == cond["creg"]), int(cond["value"])) if "creg" in cond else (qc.clbits[cond["clbit"]], int(cond["value"]))
    with qc.if_test(c) as els:
        _emit(qc, then, defs, env, m)
    if other:
        with els:
            _emit(qc, other, defs, env, m)


# -- Qiskit -> design --------------------------------------------------------------------------------------------------------


def from_qiskit(qc: Any) -> dict[str, Any]:
    """A design from a Qiskit circuit, with ``warnings`` (a list under the ``"warnings"`` key) for anything dropped.

    Custom (user-defined) gates are kept as custom gates with their definitions (parameters bound). Global phase
    is not part of a design and is reported when it is not zero.
    """
    from qiskit.circuit import ClassicalRegister

    n = qc.num_qubits
    if n > MAX_QUBITS:
        raise DesignError(f"{n} qubits: the designer handles up to {MAX_QUBITS}")
    cregs, offset = [], {}
    pos = 0
    for r in qc.cregs:
        cregs.append({"name": r.name, "size": r.size})
        offset[r.name] = pos
        pos += r.size
    if qc.num_clbits != pos:
        extra = qc.num_clbits - pos
        raise DesignError(f"{extra} classical bit(s) belong to no register: declare them in a register first")
    warnings: list[str] = []
    gates: dict[str, Any] = {}
    flat = {qc.find_bit(c).index: i for i, c in enumerate(qc.clbits)}
    ops = _ops_of(qc, gates, warnings, list(range(n)), list(range(qc.num_clbits)), top=qc, ClassicalRegister=ClassicalRegister, flat=flat)
    if abs(float(qc.global_phase)) > 1e-12:
        warnings.append(f"global phase {float(qc.global_phase):.6g} rad is not part of a design and was dropped")
    return {"qubits": n, "cregs": cregs, "gates": gates, "ops": ops, "warnings": warnings}


def _ops_of(qc: Any, gates: dict[str, Any], warnings: list[str], qmap: list[int], cmap: list[int], *, top: Any, ClassicalRegister: Any, flat: dict[int, int], local: bool = False) -> list[dict[str, Any]]:
    from qiskit.circuit import ControlledGate, IfElseOp

    std = _std()
    out: list[dict[str, Any]] = []
    for inst in qc.data:
        op = inst.operation
        qs = [qmap[qc.find_bit(q).index] for q in inst.qubits]
        cl = [cmap[qc.find_bit(c).index] for c in inst.clbits]
        name = op.name
        if name == "barrier":
            out.append({"name": "barrier", "targets": qs})
        elif name == "measure":
            if local:
                raise DesignError("a custom gate definition contains a measurement")
            out.append({"name": "measure", "targets": qs, "clbits": cl})
        elif name == "reset":
            if local:
                raise DesignError("a custom gate definition contains a reset")
            out.extend({"name": "reset", "targets": [q]} for q in qs)
        elif isinstance(op, IfElseOp):
            cond = op.condition
            if not (isinstance(cond, tuple) and len(cond) == 2):
                raise DesignError("an if-condition that is an expression (not 'bit == value' or 'register == value') cannot be represented")
            target, value = cond
            if isinstance(target, ClassicalRegister):
                c = {"creg": target.name, "value": int(value)}
            else:
                c = {"clbit": cmap[qc.find_bit(target).index], "value": int(bool(value))}
            blocks = op.blocks
            then = _ops_of(blocks[0], gates, warnings, qs, cl, top=top, ClassicalRegister=ClassicalRegister, flat=flat)
            other = _ops_of(blocks[1], gates, warnings, qs, cl, top=top, ClassicalRegister=ClassicalRegister, flat=flat) if len(blocks) > 1 and blocks[1] is not None else []
            node: dict[str, Any] = {"name": "if", "condition": c, "then": then}
            if other:
                node["else"] = other
            out.append(node)
        elif name in std:
            out.append(_gate_op(name, qs, op, None))
        elif isinstance(op, ControlledGate) and op.base_gate.name in std and op.num_ctrl_qubits >= 1:
            k = op.num_ctrl_qubits
            st = [(int(op.ctrl_state) >> i) & 1 for i in range(k)]
            node = _gate_op(op.base_gate.name, qs[k:], op.base_gate, qs[:k])
            if any(b == 0 for b in st):
                node["ctrl_state"] = st
            out.append(node)
        else:
            d = getattr(op, "definition", None)
            if d is None or not hasattr(d, "data"):
                raise DesignError(f"gate {name!r} has no definition and cannot be represented")
            sub = _ops_of(d, gates, warnings, list(range(op.num_qubits)), [], top=d, ClassicalRegister=ClassicalRegister, flat={}, local=True)
            gname = _register(gates, name if IDENT.match(name) and name not in std and name not in RESERVED else f"gate_{len(gates)}", {"qubits": op.num_qubits, "params": [], "ops": sub})
            node = {"name": gname, "targets": qs}
            if op.params:
                warnings.append(f"custom gate {name!r}: its parameters are kept as the values they were bound to")
            out.append(node)
    return out


def _register(gates: dict[str, Any], name: str, body: dict[str, Any]) -> str:
    k, cand = 0, name
    while cand in gates and gates[cand] != body:
        k += 1
        cand = f"{name}_{k}"
    gates[cand] = body
    return cand


def _gate_op(name: str, targets: list[int], op: Any, controls: list[int] | None) -> dict[str, Any]:
    node: dict[str, Any] = {"name": name, "targets": list(targets)}
    if controls:
        node["controls"] = list(controls)
    ps = []
    for p in op.params:
        try:
            ps.append(nice(float(p)))
        except (TypeError, ValueError):
            ps.append(str(p))
    if ps:
        node["params"] = ps
    return node


# -- text formats: OpenQASM, Qiskit Python, Cirq ---------------------------------------------------------------------------------


FORMATS = [
    {"id": "qasm3", "label": "OpenQASM 3", "ext": "qasm"},
    {"id": "qasm2", "label": "OpenQASM 2", "ext": "qasm"},
    {"id": "qiskit", "label": "Qiskit (Python)", "ext": "py"},
    {"id": "cirq", "label": "Cirq (Python text)", "ext": "py"},
    {"id": "qir", "label": "QIR (LLVM IR)", "ext": "ll"},
    {"id": "tket", "label": "TKET (pytket JSON)", "ext": "json"},
    {"id": "ir", "label": "Qaulium IR", "ext": "json"},
]


def toolchains() -> dict[str, Any]:
    """Which optional toolchains this installation has (a missing one is named, never pretended)."""
    def have(mod: str) -> bool:
        try:
            __import__(mod)
        except Exception:  # noqa: BLE001
            return False
        return True

    return {
        "qiskit": {"available": have("qiskit"), "needs": "qiskit"},
        "pytket": {"available": have("pytket.extensions.qiskit"), "needs": "pytket and pytket-qiskit"},
        "cirq": {"available": have("cirq"), "needs": "cirq", "note": "Cirq text is generated here either way; it can be run only where cirq is installed"},
        "qir": {"available": have("qiskit_qir") or have("pyqir"), "needs": "qiskit-qir (or pyqir)"},
    }


def export(model: Any, fmt: str) -> dict[str, Any]:
    """The design in a format: ``{"format", "text", "available", "reason", "warnings"}``.

    ``text`` is None, with the reason, when the format cannot hold the design or its toolchain is missing.
    """
    res: dict[str, Any] = {"format": fmt, "text": None, "available": True, "reason": None, "warnings": []}
    try:
        qc = to_qiskit(model)
        if fmt in ("tket", "qir") and normalise(model)["gates"]:
            qc = to_qiskit(expand_custom_model(model))
            res["warnings"].append("custom gates are expanded into their operations for this format")
        if fmt in ("qasm3", "qasm2"):
            from . import interop

            text, why = interop.write_qasm(qc, 3 if fmt == "qasm3" else 2)
            if text is None:
                res["reason"] = f"this circuit cannot be written as OpenQASM {fmt[-1]}: {why}"
            res["text"] = text
        elif fmt == "qiskit":
            res["text"], res["warnings"] = to_qiskit_python(model)
        elif fmt == "cirq":
            res["text"], res["warnings"] = to_cirq_text(model)
        elif fmt == "qir":
            res["text"], res["reason"] = to_qir(qc)
            res["available"] = res["text"] is not None or not str(res["reason"]).startswith("not available")
        elif fmt == "tket":
            res["text"], res["reason"] = to_tket_json(qc)
            res["available"] = res["text"] is not None or not str(res["reason"]).startswith("not available")
        elif fmt == "ir":
            res["reason"] = ("not applicable: a Qaulium IR (qstudio-ir/v0.4) is a graph of workflow nodes, not a gate list. Send the circuit to a workflow as an OpenQASM stage, or import a workflow's "
                             "stage circuits into the designer (Import, From the open workflow)")
        else:
            raise DesignError(f"unknown format {fmt!r}")
    except DesignError as exc:
        res["reason"] = str(exc)
    if res["text"] is None and res["reason"] is None:
        res["reason"] = "nothing to write"
    return res


def to_qir(qc: Any) -> tuple[str | None, str | None]:
    """QIR text through qiskit-qir when it is installed; otherwise the reason (no QIR is invented)."""
    try:
        from qiskit_qir import to_qir_module  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return None, "not available: needs qiskit-qir (pip install qiskit-qir); this installation has no QIR toolchain"
    try:
        module, _ = to_qir_module(qc)
        return str(module), None
    except Exception as exc:  # noqa: BLE001 - the toolchain's own refusal is the reason
        return None, f"qiskit-qir cannot convert this circuit: {exc}"


def to_tket_json(qc: Any) -> tuple[str | None, str | None]:
    try:
        from . import interop

        tk = interop.to_tket(qc)
    except ImportError:
        return None, "not available: needs pytket and pytket-qiskit"
    except Exception as exc:  # noqa: BLE001
        return None, f"pytket cannot take this circuit: {type(exc).__name__}: {exc}"
    return json.dumps(tk.to_dict(), indent=1), None


def from_tket_json(text: str) -> dict[str, Any]:
    try:
        from pytket.circuit import Circuit

        from . import interop
    except ImportError as exc:
        raise DesignError("not available: needs pytket and pytket-qiskit") from exc
    try:
        qc = interop.from_tket(Circuit.from_dict(json.loads(text)))
    except Exception as exc:  # noqa: BLE001
        raise DesignError(f"not a pytket circuit this installation can read: {exc}") from exc
    return from_qiskit(qc)


def tket_optimise(model: Any, passes: list[str]) -> dict[str, Any]:
    """Apply pytket passes through the SDK's interop; returns the new design and what each pass did."""
    from . import interop

    try:
        res = interop.tket_optimise(to_qiskit(model), passes)
    except ImportError as exc:
        raise DesignError("not available: needs pytket and pytket-qiskit") from exc
    except interop.InteropError as exc:
        raise DesignError(str(exc)) from exc
    return {"design": from_qiskit(res["circuit"]), "applied": res["applied"]}


def from_text(text: str, fmt: str) -> dict[str, Any]:
    """A design from OpenQASM 2/3 or pytket JSON. Python source (Qiskit or Cirq) is never executed, so it is refused."""
    if fmt in ("qasm", "qasm2", "qasm3", "openqasm"):
        from . import interop

        try:
            qc = interop.read_qasm(text)
        except interop.InteropError as exc:
            raise DesignError(str(exc)) from exc
        return from_qiskit(qc)
    if fmt == "tket":
        return from_tket_json(text)
    if fmt in ("qiskit", "cirq"):
        raise DesignError(f"{fmt} Python source is not imported: reading it would mean running arbitrary code. Export it to OpenQASM from your own environment and import that.")
    if fmt == "qir":
        raise DesignError("QIR import is not available: this installation has no QIR toolchain")
    raise DesignError(f"unknown format {fmt!r}")


# Qiskit Python text ---------------------------------------------------------------------------------------------------------


def _py_expr(expr: Any) -> str:
    node = _parse_expr(expr)

    class T(ast.NodeTransformer):
        def visit_Name(self, n: ast.Name) -> ast.AST:  # noqa: N802
            return ast.copy_location(ast.Name(id={"euler": "e"}.get(n.id, n.id), ctx=ast.Load()), n)

    return ast.unparse(ast.fix_missing_locations(T().visit(node)))


def to_qiskit_python(model: Any) -> tuple[str, list[str]]:
    """Qiskit Python source that builds the design. Custom gates are written out in place (their boundaries are not kept)."""
    m = normalise(model)
    _require_valid(m)
    had_custom = bool(m["gates"])
    m = expand_custom_model(m)
    std = _std()
    from qiskit import QuantumCircuit

    classes: dict[str, str] = {}
    lines: list[str] = []
    warnings = ["custom gates are expanded into their operations: their names and boundaries are not kept"] if had_custom else []

    def emit(ops: list[dict[str, Any]], pad: str) -> None:
        for op in ops:
            nm = op["name"]
            if nm == "if":
                var = _cond_py(op["condition"])
                lines.append(f"{pad}with qc.if_test({var}) as else_:")
                emit(op.get("then") or [], pad + "    ")
                if not op.get("then"):
                    lines.append(f"{pad}    pass")
                if op.get("else"):
                    lines.append(f"{pad}with else_:")
                    emit(op["else"], pad + "    ")
                continue
            if op.get("condition") is not None:
                lines.append(f"{pad}with qc.if_test({_cond_py(op['condition'])}):")
                emit([{k: v for k, v in op.items() if k != "condition"}], pad + "    ")
                continue
            qs = op.get("targets") or []
            if nm == "barrier":
                lines.append(f"{pad}qc.barrier({', '.join(f'q[{x}]' for x in qs)})" if qs else f"{pad}qc.barrier()")
            elif nm == "reset":
                lines.extend(f"{pad}qc.reset(q[{x}])" for x in qs)
            elif nm == "measure":
                lines.extend(f"{pad}qc.measure(q[{x}], qc.clbits[{c}])" for x, c in zip(qs, op["clbits"]))
            else:
                ps = [_py_expr(p) for p in op.get("params") or []]
                cs = op.get("controls") or []
                if not cs and hasattr(QuantumCircuit, nm):
                    lines.append(f"{pad}qc.{nm}({', '.join(ps + [f'q[{x}]' for x in qs])})")
                else:
                    cls = _class_name(std[nm])
                    classes[cls] = cls
                    g = f"{cls}({', '.join(ps)})"
                    if cs:
                        st = op.get("ctrl_state")
                        g += f".control({len(cs)}" + (f", ctrl_state={sum(int(b) << k for k, b in enumerate(st))}" if st else "") + ")"
                    lines.append(f"{pad}qc.append({g}, [{', '.join(f'q[{x}]' for x in cs + qs)}])")

    emit(m["ops"], "")
    head = ["from math import e, pi, sqrt, tau  # noqa: F401", "from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister"]
    if classes:
        head.append(f"from qiskit.circuit.library import {', '.join(sorted(classes))}")
    head += ["", f"q = QuantumRegister({m['qubits']}, 'q')"]
    regs = ["q"]
    for c in m["cregs"]:
        head.append(f"{c['name']} = ClassicalRegister({c['size']}, '{c['name']}')")
        regs.append(c["name"])
    head.append(f"qc = QuantumCircuit({', '.join(regs)})")
    return "\n".join(head + lines) + "\n", warnings


def _class_name(g: Any) -> str:
    return str(getattr(g, "base_class", type(g)).__name__)


def _cond_py(cond: dict[str, Any]) -> str:
    return f"({cond['creg']}, {int(cond['value'])})" if "creg" in cond else f"(qc.clbits[{int(cond['clbit'])}], {int(cond['value'])})"


# Cirq text -----------------------------------------------------------------------------------------------------------------------

_CIRQ_FIXED = {"id": "cirq.I", "h": "cirq.H", "x": "cirq.X", "y": "cirq.Y", "z": "cirq.Z", "s": "cirq.S", "sdg": "(cirq.S ** -1)", "t": "cirq.T", "tdg": "(cirq.T ** -1)",
               "sx": "(cirq.X ** 0.5)", "sxdg": "(cirq.X ** -0.5)", "cz": "cirq.CZ", "swap": "cirq.SWAP", "iswap": "cirq.ISWAP", "ccz": "cirq.CCZ"}
_CIRQ_CTRL = {"cx": ("cirq.X", 1), "cy": ("cirq.Y", 1), "ch": ("cirq.H", 1), "csx": ("(cirq.X ** 0.5)", 1), "ccx": ("cirq.X", 2), "cswap": ("cirq.SWAP", 1)}
_CIRQ_PARAM = {"rx": "cirq.rx({0})", "ry": "cirq.ry({0})", "rz": "cirq.rz({0})", "p": "cirq.ZPowGate(exponent=({0}) / pi)", "u1": "cirq.ZPowGate(exponent=({0}) / pi)",
               "rzz": "cirq.ZZPowGate(exponent=({0}) / pi, global_shift=-0.5)", "rxx": "cirq.XXPowGate(exponent=({0}) / pi, global_shift=-0.5)", "ryy": "cirq.YYPowGate(exponent=({0}) / pi, global_shift=-0.5)"}
_CIRQ_CTRL_PARAM = {"cp": "cirq.ZPowGate(exponent=({0}) / pi)", "crx": "cirq.rx({0})", "cry": "cirq.ry({0})", "crz": "cirq.rz({0})"}


def _cirq_gate(op: dict[str, Any]) -> tuple[str, int] | None:
    """(a Cirq gate expression, controls it adds) for a standard gate, or None when there is no exact Cirq equivalent."""
    nm = op["name"]
    ps = [_py_expr(p) for p in op.get("params") or []]
    if nm in _CIRQ_FIXED:
        return _CIRQ_FIXED[nm], 0
    if nm in _CIRQ_CTRL:
        g, k = _CIRQ_CTRL[nm]
        return g, k
    if nm in _CIRQ_PARAM:
        return _CIRQ_PARAM[nm].format(*ps), 0
    if nm in _CIRQ_CTRL_PARAM:
        return _CIRQ_CTRL_PARAM[nm].format(*ps), 1
    return None


def to_cirq_text(model: Any) -> tuple[str, list[str]]:
    """Cirq Python text for the design. This is generated text: it is not executed here (Cirq may not be installed).

    Gates with no exact Cirq equivalent, barriers, and conditions Cirq cannot express are listed in ``warnings``
    and left out of the text as a comment, never replaced by something similar.
    """
    m = normalise(model)
    _require_valid(m)
    warnings = ["custom gates are expanded into their operations"] if m["gates"] else []
    m = expand_custom_model(m)
    lines: list[str] = []
    cl_names = {}
    pos = 0
    for c in m["cregs"]:
        for i in range(int(c["size"])):
            cl_names[pos] = f"{c['name']}[{i}]"
            pos += 1

    def emit(ops: list[dict[str, Any]], conds: list[str]) -> None:
        for op in ops:
            nm = op["name"]
            if nm == "if":
                c = op["condition"]
                keys = _cirq_keys(c, m, cl_names)
                if keys is None or op.get("else"):
                    warnings.append("an if-block with an else branch, or a register compared with a value other than all ones, has no exact Cirq form and was left out")
                    lines.append("# not exported: if-block (see warnings)")
                    continue
                emit(op.get("then") or [], conds + keys)
                continue
            if op.get("condition") is not None:
                keys = _cirq_keys(op["condition"], m, cl_names)
                if keys is None:
                    warnings.append(f"{nm}: its condition has no exact Cirq form; the operation was left out")
                    lines.append(f"# not exported: {nm} with a condition")
                    continue
                emit([{k: v for k, v in op.items() if k != "condition"}], conds + keys)
                continue
            suffix = f".with_classical_controls({', '.join(repr(k) for k in conds)})" if conds else ""
            qs = [f"q[{x}]" for x in op.get("targets") or []]
            if nm == "barrier":
                warnings.append("barriers have no Cirq operation and were left out")
                continue
            if nm == "reset":
                lines.extend(f"circuit.append(cirq.reset(q[{x}]){suffix})" for x in op["targets"])
                continue
            if nm == "measure":
                lines.extend(f"circuit.append(cirq.measure(q[{x}], key={cl_names[c]!r}){suffix})" for x, c in zip(op["targets"], op["clbits"]))
                continue
            g = _cirq_gate(op)
            if g is None:
                warnings.append(f"gate {nm!r} has no exact Cirq equivalent and was left out")
                lines.append(f"# not exported: {nm} (no exact Cirq equivalent)")
                continue
            expr, added = g
            cs = [f"q[{x}]" for x in op.get("controls") or []]
            st = list(op.get("ctrl_state") or [1] * len(cs)) + [1] * added
            if cs or added:
                expr = f"{expr}.controlled({len(cs) + added}" + (f", control_values={[int(b) for b in st]}" if 0 in st else "") + ")"
            args = cs + qs
            lines.append(f"circuit.append({expr}.on({', '.join(args)}){suffix})")

    emit(m["ops"], [])
    head = ["import cirq", "from math import pi  # noqa: F401", "", f"q = cirq.LineQubit.range({m['qubits']})", "circuit = cirq.Circuit()"]
    return "\n".join(head + lines) + "\n", sorted(set(warnings))


def _cirq_keys(cond: dict[str, Any], m: dict[str, Any], names: dict[int, str]) -> list[str] | None:
    """Measurement keys Cirq must all see as 1 for the condition, or None when it is not an 'all ones' condition."""
    if "clbit" in cond:
        return [names[int(cond["clbit"])]] if int(cond["value"]) == 1 else None
    reg = next(c for c in m["cregs"] if c["name"] == cond["creg"])
    if int(cond["value"]) != 2 ** int(reg["size"]) - 1:
        return None
    return [f"{reg['name']}[{i}]" for i in range(int(reg["size"]))]


# -- transformations: expand, compose, decompose, group -------------------------------------------------------------------------------


def expand_custom_model(model: dict[str, Any], names: set[str] | None = None) -> dict[str, Any]:
    """The design with custom gate calls replaced by their operations (all of them, or only those in ``names``)."""
    m = normalise(model)
    out = dict(m)
    out["ops"] = _expand(m["ops"], m["gates"], names)
    used = {o["name"] for o in _flat(out["ops"]) if o["name"] in m["gates"]}
    out["gates"] = {k: v for k, v in m["gates"].items() if k in used}
    return out


def _expand(ops: list[dict[str, Any]], gates: dict[str, Any], names: set[str] | None) -> list[dict[str, Any]]:
    res: list[dict[str, Any]] = []
    for op in ops:
        if op["name"] == "if":
            node = dict(op)
            node["then"] = _expand(op.get("then") or [], gates, names)
            if op.get("else"):
                node["else"] = _expand(op["else"], gates, names)
            res.append(node)
            continue
        if op["name"] in gates and (names is None or op["name"] in names):
            res.extend(_inline(op, gates, names))
        else:
            res.append(op)
    return res


def _inline(op: dict[str, Any], gates: dict[str, Any], names: set[str] | None) -> list[dict[str, Any]]:
    g = gates[op["name"]]
    declared = g.get("params") or []
    env = dict(zip(declared, [evaluate(p) for p in op.get("params") or []]))
    outer_c = op.get("controls") or []
    outer_st = op.get("ctrl_state") or [1] * len(outer_c)
    body = []
    for sub in _expand(g.get("ops") or [], gates, names):
        new = copy.deepcopy(sub)
        new["targets"] = [op["targets"][q] for q in sub.get("targets") or []]
        if new["name"] == "barrier":
            body.append(new)
            continue
        inner_c = [op["targets"][q] for q in sub.get("controls") or []]
        inner_st = sub.get("ctrl_state") or [1] * len(inner_c)
        if outer_c or inner_c:
            new["controls"] = list(outer_c) + inner_c
            if any(b == 0 for b in list(outer_st) + list(inner_st)):
                new["ctrl_state"] = list(outer_st) + list(inner_st)
        if sub.get("params"):
            new["params"] = [nice(float(evaluate(p, env))) for p in sub["params"]]
        body.append(new)
    if op.get("condition") is not None:
        return [{"name": "if", "condition": op["condition"], "then": body}]
    return body


def _independent(m: dict[str, Any], idx: list[int]) -> str | None:
    """None when the chosen ops can be grouped without reordering anything; else why not."""
    lo, hi = min(idx), max(idx)
    qs: set[int] = set()
    for i in idx:
        qs |= _op_qubits(m["ops"][i])
    for j in range(lo, hi + 1):
        if j not in idx and (_op_qubits(m["ops"][j]) & qs):
            return f"operation {j + 1} lies between the chosen operations and acts on the same qubit(s); choose a run of operations on their qubits"
    return None


def make_gate(model: Any, indexes: list[int], name: str, *, replace: bool = True) -> dict[str, Any]:
    """Turn the chosen operations into a custom gate (a sub-circuit on the qubits they use) and put a call in their place."""
    m = normalise(model)
    idx = sorted({int(i) for i in indexes})
    if not idx or idx[0] < 0 or idx[-1] >= len(m["ops"]):
        raise DesignError("choose operations of the circuit")
    if not IDENT.match(name) or name in RESERVED or name in _std():
        raise DesignError(f"{name!r} is not a usable gate name (an identifier that is not a standard gate or a keyword)")
    if name in m["gates"]:
        raise DesignError(f"a custom gate named {name!r} already exists")
    chosen = [m["ops"][i] for i in idx]
    for o in chosen:
        if o["name"] in ("measure", "reset", "if") or o.get("condition") is not None:
            raise DesignError(f"{o['name']} cannot go into a custom gate: a gate is unitary (no measurement, reset or classical control)")
    why = _independent(m, idx)
    if why:
        raise DesignError(why)
    qs = sorted(set().union(*(_op_qubits(o) for o in chosen)))
    if not qs:
        raise DesignError("the chosen operations use no qubits")
    if len(qs) > 8:
        raise DesignError(f"the chosen operations use {len(qs)} qubits: a custom gate may have up to 8")
    local = {q: i for i, q in enumerate(qs)}
    body = []
    for o in chosen:
        n = copy.deepcopy(o)
        n["targets"] = [local[q] for q in o.get("targets") or []]
        if o.get("controls"):
            n["controls"] = [local[q] for q in o["controls"]]
        body.append(n)
    new = copy.deepcopy(m)
    new["gates"][name] = {"qubits": len(qs), "params": [], "ops": body}
    if replace:
        first = idx[0]
        new["ops"] = [o for i, o in enumerate(m["ops"]) if i not in idx[1:]]
        new["ops"][first] = {"name": name, "targets": qs}
    _require_valid(new)
    return new


def wrap_if(model: Any, indexes: list[int], condition: dict[str, Any], else_indexes: list[int] | None = None) -> dict[str, Any]:
    """Put the chosen operations into an if-block (OpenQASM 3 ``if``), with an optional else branch."""
    m = normalise(model)
    then_i = sorted({int(i) for i in indexes})
    else_i = sorted({int(i) for i in else_indexes or []})
    allx = sorted(set(then_i) | set(else_i))
    if not then_i or allx[-1] >= len(m["ops"]) or allx[0] < 0 or set(then_i) & set(else_i):
        raise DesignError("choose operations for the if-block (and, optionally, different ones for else)")
    why = _independent(m, allx)
    if why:
        raise DesignError(why)
    node: dict[str, Any] = {"name": "if", "condition": condition, "then": [m["ops"][i] for i in then_i]}
    if else_i:
        node["else"] = [m["ops"][i] for i in else_i]
    new = copy.deepcopy(m)
    new["ops"] = [o for i, o in enumerate(m["ops"]) if i not in allx[1:]]
    new["ops"][allx[0]] = node
    _require_valid(new)
    return new


def unwrap_if(model: Any, index: int, keep: str = "then") -> dict[str, Any]:
    """Replace an if-block by one of its branches (the other branch is dropped)."""
    m = normalise(model)
    if not 0 <= index < len(m["ops"]) or m["ops"][index]["name"] != "if":
        raise DesignError("choose an if-block")
    new = copy.deepcopy(m)
    branch = m["ops"][index].get("else" if keep == "else" else "then") or []
    new["ops"][index : index + 1] = copy.deepcopy(branch)
    return new


def compose(a: Any, b: Any, qubit_map: list[int] | None = None, *, mode: str = "inline", name: str | None = None) -> dict[str, Any]:
    """Append design ``b`` to design ``a``, ``b``'s qubit i on ``qubit_map[i]`` of ``a`` (the circuit grows to fit).

    ``mode="inline"`` copies b's operations (b's classical registers are added after a's, renamed if they clash);
    ``mode="gate"`` adds b as one custom gate ``name`` (b must be unitary) and a call to it.
    """
    ma, mb = normalise(a), normalise(b)
    k = mb["qubits"]
    qmap = list(qubit_map) if qubit_map else list(range(k))
    if len(qmap) != k or len(set(qmap)) != k or any(not isinstance(q, int) or q < 0 for q in qmap):
        raise DesignError(f"give {k} distinct qubit numbers for the block's qubits")
    out = copy.deepcopy(ma)
    out["qubits"] = max(ma["qubits"], max(qmap) + 1)
    if out["qubits"] > MAX_QUBITS:
        raise DesignError(f"the result would have {out['qubits']} qubits: the designer handles up to {MAX_QUBITS}")
    if mode == "gate":
        if not name:
            raise DesignError("give the new gate a name")
        whole = make_gate({**mb}, list(range(len(mb["ops"]))), name, replace=False)
        if name in out["gates"] and out["gates"][name] != whole["gates"][name]:
            raise DesignError(f"a different custom gate named {name!r} already exists")
        for g, d in whole["gates"].items():
            if g in out["gates"] and out["gates"][g] != d:
                raise DesignError(f"a different custom gate named {g!r} already exists")
            out["gates"][g] = d
        used = sorted(set().union(*(_op_qubits(o) for o in mb["ops"]))) if mb["ops"] else []
        out["ops"].append({"name": name, "targets": [qmap[q] for q in used]})
        return out
    for g, d in mb["gates"].items():
        if g in out["gates"] and out["gates"][g] != d:
            raise DesignError(f"a different custom gate named {g!r} already exists in the circuit")
        out["gates"][g] = copy.deepcopy(d)
    offset = _cl_total(ma)
    taken = {c["name"] for c in ma["cregs"]}
    rename = {}
    for c in mb["cregs"]:
        nm, k2 = c["name"], 1
        while nm in taken:
            nm = f"{c['name']}_{k2}"
            k2 += 1
        taken.add(nm)
        rename[c["name"]] = nm
        out["cregs"].append({"name": nm, "size": c["size"]})

    def fix(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        res = []
        for o in copy.deepcopy(ops):
            for key in ("targets", "controls"):
                if o.get(key):
                    o[key] = [qmap[q] for q in o[key]]
            if o.get("clbits"):
                o["clbits"] = [offset + c for c in o["clbits"]]
            c = o.get("condition")
            if c:
                o["condition"] = {"creg": rename[c["creg"]], "value": c["value"]} if "creg" in c else {"clbit": offset + c["clbit"], "value": c["value"]}
            if o["name"] == "if":
                o["then"] = fix(o.get("then") or [])
                if o.get("else"):
                    o["else"] = fix(o["else"])
            res.append(o)
        return res

    out["ops"] += fix(mb["ops"])
    return out


def decompose(model: Any, indexes: list[int] | None = None, mode: str = "one_level", basis: list[str] | None = None) -> dict[str, Any]:
    """Decompose operations (all, or the chosen ones).

    ``custom``: replace custom gate calls by their definitions. ``one_level``: Qiskit's definition of each gate
    (a Toffoli into H, T, CX; a controlled gate into its parts). ``full``: repeat until only one- and two-qubit
    standard gates remain. ``basis``: translate into the given gate names (Qiskit's translator, level 0).
    Returns ``{"design", "before", "after", "equivalent"}``; ``equivalent`` is the exact check (up to global phase)
    when the circuit is unitary and has at most 12 qubits, else None.
    """
    m = normalise(model)
    _require_valid(m)
    sel = sorted({int(i) for i in indexes}) if indexes else list(range(len(m["ops"])))
    if any(i < 0 or i >= len(m["ops"]) for i in sel):
        raise DesignError("choose operations of the circuit")
    chosen = [m["ops"][i] for i in sel]
    if mode == "custom":
        names = {o["name"] for o in _flat(chosen)}
        done = _expand(chosen, m["gates"], names & set(m["gates"]))
    else:
        done = _qiskit_decompose(m, chosen, mode, basis)
    new = copy.deepcopy(m)
    ops: list[dict[str, Any]] = []
    inserted = False
    for i, o in enumerate(m["ops"]):
        if i in sel:
            if not inserted:
                ops.extend(done)
                inserted = True
        else:
            ops.append(o)
    new["ops"] = ops
    new["gates"] = {k: v for k, v in m["gates"].items() if _reachable(k, new, m)}
    eq = _equivalent_designs(m, new)
    return {"design": new, "before": len(_flat(m["ops"])), "after": len(_flat(new["ops"])), "equivalent": eq}


def _reachable(name: str, new: dict[str, Any], m: dict[str, Any]) -> bool:
    seen: set[str] = set()
    todo = [o["name"] for o in _flat(new["ops"]) if o["name"] in m["gates"]]
    while todo:
        k = todo.pop()
        if k == name:
            return True
        if k in seen:
            continue
        seen.add(k)
        todo += [o["name"] for o in _flat(m["gates"][k].get("ops") or []) if o["name"] in m["gates"]]
    return False


def _qiskit_decompose(m: dict[str, Any], chosen: list[dict[str, Any]], mode: str, basis: list[str] | None) -> list[dict[str, Any]]:
    from qiskit import transpile

    sub = {**m, "ops": copy.deepcopy(chosen)}
    qc = to_qiskit(sub)
    if mode == "one_level":
        res = qc.decompose(reps=1)
    elif mode == "full":
        res = qc
        for _ in range(12):
            nxt = res.decompose(reps=1)
            if nxt == res:
                break
            res = nxt
            if all(i.operation.name in ("measure", "reset", "barrier") or (i.operation.num_qubits <= 2 and i.operation.name in _std()) for i in res.data):
                break
    elif mode == "basis":
        bad = [b for b in basis or [] if b not in _std()]
        if not basis or bad:
            raise DesignError("give basis gates from the standard set" + (f" (not: {', '.join(bad)})" if bad else ""))
        try:
            res = transpile(qc, basis_gates=list(basis), optimization_level=0)
        except Exception as exc:  # noqa: BLE001
            raise DesignError(f"cannot translate into {basis}: {exc}") from exc
    else:
        raise DesignError(f"unknown decomposition {mode!r} (custom, one_level, full, basis)")
    back = from_qiskit(res)
    # keep custom gate definitions that survive (a custom gate Qiskit left alone)
    for k, v in back["gates"].items():
        m["gates"].setdefault(k, v)
    return back["ops"]


def _equivalent_designs(a: dict[str, Any], b: dict[str, Any]) -> bool | None:
    """Exact equality up to global phase of two unitary designs (None when not checkable)."""
    def unitary(x: dict[str, Any]) -> bool:
        return all(o["name"] not in ("measure", "reset", "if") and o.get("condition") is None for o in _flat(x["ops"]))

    if not (unitary(a) and unitary(b)) or a["qubits"] > 12:
        return None
    from . import verify

    try:
        return bool(verify.equivalent(to_qiskit(a), to_qiskit(b))["equivalent"])
    except Exception:  # noqa: BLE001
        return None


# -- the block library (reusable circuit blocks) ----------------------------------------------------------------------------------------


def block_load(folder: Any) -> dict[str, Any]:
    from pathlib import Path

    p = Path(folder) / "blocks.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def block_save(folder: Any, name: str, model: Any, note: str = "") -> dict[str, Any]:
    """Save a design as a reusable block (checked first; an invalid design is not saved)."""
    from pathlib import Path

    if not IDENT.match(name or ""):
        raise DesignError("a block name is letters, digits and underscores, not starting with a digit")
    m = normalise(model)
    _require_valid(m)
    blocks = block_load(folder)
    blocks[name] = {"design": {k: v for k, v in m.items() if k != "warnings"}, "note": note}
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / "blocks.json").write_text(json.dumps(blocks, indent=1), encoding="utf-8")
    return blocks[name]


def block_delete(folder: Any, name: str) -> bool:
    from pathlib import Path

    blocks = block_load(folder)
    if name not in blocks:
        return False
    del blocks[name]
    (Path(folder) / "blocks.json").write_text(json.dumps(blocks, indent=1), encoding="utf-8")
    return True


# -- analysis ----------------------------------------------------------------------------------------------------------------------------


def summary(model: Any) -> dict[str, Any]:
    """Checks, counts and whether MENOS can run the design, all computed from the circuit."""
    from . import circuit, engine

    issues = check(model)
    res: dict[str, Any] = {"issues": issues, "ok": not any(i["severity"] == "error" for i in issues), "metrics": None, "menos": None}
    if not res["ok"]:
        return res
    qc = to_qiskit(model)
    try:
        res["metrics"] = circuit.metrics(qc)
    except Exception as exc:  # noqa: BLE001 - control flow can defeat the metrics
        res["metrics_reason"] = f"{type(exc).__name__}: {exc}"
    why = engine.preflight(qc)
    res["menos"] = {"can_run": why is None, "reason": why}
    return res


def trace(model: Any, *, max_qubits: int = 10, max_steps: int = 400) -> dict[str, Any]:
    """The state after every operation, by exact linear algebra on the leading unitary part of the design.

    Stops at the first measurement, reset or classical control (a state evolution through those is not a
    single state) and says so. Per step: probabilities, amplitudes (up to 6 qubits), each qubit's Bloch vector
    and entanglement entropy, and (up to 4 qubits) the unitary of the circuit so far.
    """
    from qiskit.quantum_info import Operator, Statevector

    from . import circuit

    m = normalise(model)
    _require_valid(m)
    n = m["qubits"]
    if n > max_qubits:
        raise DesignError(f"{n} qubits: state evolution is shown up to {max_qubits}")
    qc = to_qiskit(m)
    sv = Statevector.from_label("0" * n)
    U = Operator(np.eye(2**n)) if n <= 4 else None
    steps = []
    stopped = None

    def record(label: str, index: int | None) -> None:
        state = np.asarray(sv.data)
        probs = {format(i, f"0{n}b"): float(abs(a) ** 2) for i, a in enumerate(state) if abs(a) ** 2 > 1e-12}
        top = dict(sorted(probs.items(), key=lambda kv: -kv[1])[:64])
        st: dict[str, Any] = {"index": index, "label": label, "probabilities": top, "shown": len(top), "nonzero": len(probs),
                              "bloch": [circuit.bloch(state, q) for q in range(n)],
                              "entropy": [circuit.entropy(circuit.reduced_density(state, [q])) for q in range(n)]}
        if n <= 6:
            st["amplitudes"] = [[float(a.real), float(a.imag)] for a in state]
        if n <= 4 and U is not None:
            st["unitary"] = [[[float(z.real), float(z.imag)] for z in row] for row in np.asarray(U.data)]
        steps.append(st)

    record("initial state |0…0⟩", None)
    for inst in qc.data:
        nm = inst.operation.name
        if nm == "barrier":
            continue
        if nm in ("measure", "reset", "if_else"):
            stopped = f"{'if-block' if nm == 'if_else' else nm}: the state evolution stops before it (not a single pure state from here on)"
            break
        if len(steps) > max_steps:
            stopped = f"more than {max_steps} operations: the evolution is shown up to the first {max_steps}"
            break
        qs = [qc.find_bit(q).index for q in inst.qubits]
        sv = sv.evolve(inst.operation, qargs=qs)
        if U is not None:
            U = U.compose(Operator(inst.operation), qargs=qs)
        record(f"{nm} on {', '.join(f'q{q}' for q in qs)}", len(steps) - 1)
    final = np.asarray(sv.data)
    out: dict[str, Any] = {"qubits": n, "steps": steps, "stopped": stopped, "complete": stopped is None, "method": "exact linear algebra (Qiskit quantum_info)"}
    if stopped is None:
        out["entanglement"] = circuit.entanglement(final)
    out["final_state"] = [[float(a.real), float(a.imag)] for a in final]
    return out


def instruction_info(name: str, params: list[Any] | None = None) -> dict[str, Any]:
    """An instruction's definition: its exact matrix (closed forms where the entries are recognised) and properties."""
    from qiskit.quantum_info import Clifford, Operator

    std = _std()
    if name not in std:
        raise DesignError(f"{name!r} is not a standard instruction with a known matrix")
    g0 = std[name]
    vals = [float(evaluate(p)) for p in params or []]
    if len(vals) != len(g0.params):
        raise DesignError(f"{name} takes {len(g0.params)} parameter(s), {len(vals)} given")
    g = type(g0)(*vals) if vals else g0
    U = np.asarray(Operator(g).data)
    exact = [[_exact(z) for z in row] for row in U]
    all_exact = all(c is not None for row in exact for c in row)
    d = U.shape[0]
    herm = bool(np.allclose(U, U.conj().T, atol=1e-12))
    diag = bool(np.allclose(U, np.diag(np.diag(U)), atol=1e-12))
    ev = np.linalg.eigvals(U)
    info: dict[str, Any] = {
        "name": name, "qubits": g0.num_qubits, "parameters": len(g0.params), "param_values": vals, "dimension": d,
        "matrix": [[[float(z.real), float(z.imag)] for z in row] for row in U],
        "matrix_text": [[(exact[i][j] if exact[i][j] is not None else f"{U[i, j].real:+.6f}{U[i, j].imag:+.6f}i") for j in range(d)] for i in range(d)],
        "exact_text": all_exact if not vals else False,
        "definition_source": "Qiskit's standard gate definition",
        "unitary": bool(np.allclose(U @ U.conj().T, np.eye(d), atol=1e-12)),
        "hermitian": herm, "self_inverse": bool(np.allclose(U @ U, np.eye(d), atol=1e-12)), "diagonal": diag,
        "determinant": [float(np.linalg.det(U).real), float(np.linalg.det(U).imag)],
        "eigenphases_over_pi": sorted(float(np.angle(e) / np.pi) for e in ev),
        "definition_text": FORMS.get(name),
    }
    try:
        Clifford(g)
        info["clifford"] = True
    except Exception:  # noqa: BLE001 - a gate outside the Clifford group (or one Qiskit cannot convert)
        info["clifford"] = False if not vals else None
    return info


FORMS = {
    "id": "I = [[1, 0], [0, 1]]", "x": "X = [[0, 1], [1, 0]]", "y": "Y = [[0, -i], [i, 0]]", "z": "Z = [[1, 0], [0, -1]]", "h": "H = 1/√2 [[1, 1], [1, -1]]",
    "s": "S = diag(1, i) = √Z", "sdg": "S† = diag(1, -i)", "t": "T = diag(1, e^{iπ/4}) = √S", "tdg": "T† = diag(1, e^{-iπ/4})", "sx": "√X = 1/2 [[1+i, 1-i], [1-i, 1+i]]",
    "sxdg": "(√X)† = 1/2 [[1-i, 1+i], [1+i, 1-i]]", "rx": "Rx(θ) = exp(-iθX/2) = [[cos θ/2, -i sin θ/2], [-i sin θ/2, cos θ/2]]", "ry": "Ry(θ) = exp(-iθY/2) = [[cos θ/2, -sin θ/2], [sin θ/2, cos θ/2]]",
    "rz": "Rz(θ) = exp(-iθZ/2) = diag(e^{-iθ/2}, e^{iθ/2})", "p": "P(λ) = diag(1, e^{iλ})", "u": "U(θ, φ, λ) = [[cos θ/2, -e^{iλ} sin θ/2], [e^{iφ} sin θ/2, e^{i(φ+λ)} cos θ/2]]",
    "cx": "CX = |0⟩⟨0|⊗I + |1⟩⟨1|⊗X (control is the first qubit)", "cz": "CZ = diag(1, 1, 1, -1)", "cy": "CY = |0⟩⟨0|⊗I + |1⟩⟨1|⊗Y", "ch": "CH = |0⟩⟨0|⊗I + |1⟩⟨1|⊗H",
    "swap": "SWAP exchanges two qubits", "iswap": "iSWAP: |01⟩ → i|10⟩, |10⟩ → i|01⟩", "ccx": "Toffoli: X on the target when both controls are 1", "cswap": "Fredkin: SWAP of two qubits when the control is 1",
    "ccz": "CCZ: phase -1 on |111⟩", "cp": "CP(λ) = diag(1, 1, 1, e^{iλ})", "rzz": "Rzz(θ) = exp(-iθ Z⊗Z/2)", "rxx": "Rxx(θ) = exp(-iθ X⊗X/2)", "ryy": "Ryy(θ) = exp(-iθ Y⊗Y/2)",
    "ecr": "ECR = 1/√2 (IX - XY)", "crx": "controlled Rx(θ)", "cry": "controlled Ry(θ)", "crz": "controlled Rz(θ)", "csx": "controlled √X", "dcx": "double CX: CX(0,1) then CX(1,0)",
}


def _exact(z: complex) -> str | None:
    """A closed form for an entry that is a combination of 0, ±1, ±1/2, ±1/√2, ±i…, else None."""
    a, b = float(z.real), float(z.imag)
    r2 = 1 / math.sqrt(2)

    def part(x: float) -> str | None:
        for val, txt in ((0.0, "0"), (1.0, "1"), (0.5, "1/2"), (r2, "1/√2"), (math.sqrt(3) / 2, "√3/2"), (0.25, "1/4"), (r2 / 2, "1/(2√2)")):
            if abs(abs(x) - val) < 1e-12:
                return ("-" if x < 0 and val else "") + txt
        return None

    pa, pb = part(a), part(b)
    if pa is None or pb is None:
        return None
    if pb == "0":
        return pa
    if pa == "0":
        sign, mag = ("-" if pb.startswith("-") else ""), pb.lstrip("-")
        return sign + ("i" if mag == "1" else f"i/{mag[2:]}" if mag.startswith("1/") else f"i{mag}")
    if abs(abs(a) - abs(b)) < 1e-12:
        den = {"1/2": "2", "1/√2": "√2", "1/(2√2)": "2√2", "1/4": "4"}.get(pa.lstrip("-"))
        if den:
            return f"({'-' if a < 0 else ''}1{'-' if b < 0 else '+'}i)/{den}" if a > 0 else f"(-1{'-' if b < 0 else '+'}i)/{den}"
    return f"{pa}{'+' if b > 0 else ''}{pb}i"


# -- instruction tables of targets, topology ------------------------------------------------------------------------------------------------


def _stats(vals: list[float]) -> dict[str, float] | None:
    return {"min": float(min(vals)), "median": float(np.median(vals)), "max": float(max(vals)), "n": len(vals)} if vals else None


def instruction_table(qtd: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per instruction of a target description, from the description only (None where it gives nothing)."""
    rows = []
    for i in qtd.get("instructions") or []:
        pq = i.get("per_qubits")
        rows.append({"name": i["name"], "type": i.get("type"), "arity": i.get("arity"), "parameters": i.get("parameters"),
                     "where": None if pq is None else len(pq),
                     "duration_s": _stats([p["duration_s"] for p in pq or [] if p.get("duration_s") is not None]),
                     "error": _stats([p["error"] for p in pq or [] if p.get("error") is not None])})
    return rows


_CONTROLLED = {("x", 1): "cx", ("x", 2): "ccx", ("y", 1): "cy", ("z", 1): "cz", ("z", 2): "ccz", ("h", 1): "ch", ("swap", 1): "cswap", ("sx", 1): "csx", ("p", 1): "cp",
               ("rx", 1): "crx", ("ry", 1): "cry", ("rz", 1): "crz", ("s", 1): "cs", ("sdg", 1): "csdg"}


def compatibility(model: Any, qtd: dict[str, Any]) -> dict[str, Any]:
    """Which gates of a design a target takes natively, by gate name, with the target's durations and errors for them."""
    m = normalise(model)
    _require_valid(m)
    m = expand_custom_model(m)
    used: dict[str, int] = {}
    for o in _flat(m["ops"]):
        if o["name"] == "if":
            continue
        k = len(o.get("controls") or [])
        key = o["name"] if not k else _CONTROLLED.get((o["name"], k), f"{k}-controlled {o['name']}")
        used[key] = used.get(key, 0) + 1
    table = {r["name"]: r for r in instruction_table(qtd)}
    native = qtd.get("instructions") is not None
    rows = []
    for k, cnt in sorted(used.items()):
        r = table.get(k)
        rows.append({"gate": k, "count": cnt, "native": (r is not None) if native else None, "duration_s": (r or {}).get("duration_s"), "error": (r or {}).get("error")})
    return {"target": qtd.get("id"), "target_lists_instructions": native, "gates": rows,
            "width_ok": (None if (qtd.get("qubits") or {}).get("count") is None else m["qubits"] <= qtd["qubits"]["count"]), "target_qubits": (qtd.get("qubits") or {}).get("count")}


def layout_graph(n: int, edges: list[tuple[int, int]], iterations: int = 250) -> dict[int, tuple[float, float]]:
    """Positions in the unit square for a coupling graph (a deterministic force-directed layout; a drawing aid, not geometry)."""
    if n == 0:
        return {}
    rng = np.random.default_rng(1)
    ang = 2 * np.pi * np.arange(n) / n
    pos = np.stack([np.cos(ang), np.sin(ang)], 1) + rng.normal(0, 0.01, (n, 2))
    adj = np.zeros((n, n), bool)
    for a, b in edges:
        if a < n and b < n:
            adj[a, b] = adj[b, a] = True
    k = 1.0 / math.sqrt(n)
    t = 0.1
    for _ in range(iterations):
        d = pos[:, None, :] - pos[None, :, :]
        dist = np.linalg.norm(d, axis=2) + 1e-9
        force = (k * k / dist)[:, :, None] * d / dist[:, :, None]
        disp = force.sum(1)
        att = -(dist**2 / k)[:, :, None] * (adj[:, :, None] * d / dist[:, :, None])
        disp += att.sum(1)
        length = np.linalg.norm(disp, axis=1)[:, None] + 1e-9
        pos += disp / length * np.minimum(length, t)
        t *= 0.985
    lo, hi = pos.min(0), pos.max(0)
    span = np.maximum(hi - lo, 1e-9)
    pos = (pos - lo) / span
    return {i: (float(pos[i, 0]), float(pos[i, 1])) for i in range(n)}


def topology(qtd: dict[str, Any], compiled: Any = None) -> dict[str, Any]:
    """The target's connectivity graph with every per-qubit and per-edge value its description gives.

    ``compiled`` is an optional compiled Qiskit circuit: its layout gives the logical-to-physical mapping and
    its two-qubit gates give the number of uses per edge. Calibration fields are None where the target has none.
    """
    n = (qtd.get("qubits") or {}).get("count")
    conn = qtd.get("connectivity") or {}
    de = conn.get("directed_edges")
    props = {p["index"]: p for p in (qtd.get("qubits") or {}).get("properties") or []}
    native: dict[int, set[str]] = {}
    edge_info: dict[tuple[int, int], dict[str, Any]] = {}
    for i in qtd.get("instructions") or []:
        for pq in i.get("per_qubits") or []:
            qs = tuple(pq["qubits"])
            for q in qs:
                native.setdefault(q, set()).add(i["name"])
            if len(qs) == 2:
                e = edge_info.setdefault(qs, {"gates": []})
                e["gates"].append({"name": i["name"], "error": pq.get("error"), "duration_s": pq.get("duration_s")})
    out: dict[str, Any] = {"target": qtd.get("id"), "all_to_all": bool(conn.get("all_to_all")), "qubits": n, "nodes": [], "edges": [], "calibration": {
        "date": (qtd.get("source") or {}).get("calibration_date"), "reference": (qtd.get("source") or {}).get("calibration_ref"), "kind": (qtd.get("source") or {}).get("kind")}}
    if de is None:
        out["reason"] = "All qubits can interact: no coupling map to draw." if out["all_to_all"] else "The target description gives no coupling map."
        return out
    ids = sorted({q for e in de for q in e} | set(range(n or 0)))
    pos = layout_graph(max(ids) + 1 if ids else 0, [(a, b) for a, b in de])
    for q in ids:
        p = props.get(q, {})
        out["nodes"].append({"id": q, "x": pos[q][0], "y": pos[q][1], "t1_s": p.get("t1_s"), "t2_s": p.get("t2_s"), "readout_error": p.get("readout_error"),
                             "frequency_hz": p.get("frequency_hz"), "native": sorted(native.get(q, []))})
    seen: dict[tuple[int, int], dict[str, Any]] = {}
    for a, b in de:
        k = (min(a, b), max(a, b))
        e = seen.setdefault(k, {"a": k[0], "b": k[1], "directions": [], "gates": []})
        e["directions"].append([a, b])
        e["gates"] += [{**g, "direction": [a, b]} for g in edge_info.get((a, b), {}).get("gates", [])]
    out["edges"] = list(seen.values())
    out["layout"] = "computed force-directed drawing; positions carry no physical meaning"
    if compiled is not None:
        lay = getattr(compiled, "layout", None)
        uses: dict[str, int] = {}
        for inst in compiled.data:
            if inst.operation.name in ("barrier",):
                continue
            qs = [compiled.find_bit(q).index for q in inst.qubits]
            if len(qs) == 2:
                key = f"{min(qs)}-{max(qs)}"
                uses[key] = uses.get(key, 0) + 1
        for e in out["edges"]:
            e["uses"] = uses.get(f"{e['a']}-{e['b']}", 0)
        if lay is not None:
            first = list(lay.initial_index_layout(filter_ancillas=True))
            last = list(lay.final_index_layout(filter_ancillas=True))
            out["mapping"] = [{"logical": i, "initial": first[i], "final": last[i]} for i in range(len(first))]
        else:
            out["mapping"] = None
            out["mapping_reason"] = "no placement was recorded for this compile"
    return out
