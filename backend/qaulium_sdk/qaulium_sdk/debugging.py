"""Shared SDK functions for the debugger extension (extensions/debugger). Core quantum logic lives here, not in the extension.

A :class:`DebugSession` steps a circuit instruction by instruction on exact linear algebra (a dense statevector,
Qiskit's ``quantum_info``) and keeps the state, the classical bits, the call stack of composite gates, the
breakpoints, the checkpoints and an event trace. MENOS is the primary engine for *cross-checking* the state at
a stop (``verify_position``) and for every shot-based analysis (``hardware_view``, ``compare_engines``), through
``sdk.engine``: a circuit MENOS cannot run is refused with MENOS's reason, never approximated.

What is simulator-only and what is observable (the rule every function here follows)
------------------------------------------------------------------------------------
* The statevector, the density matrix, amplitudes, phases, Bloch vectors, reduced states, entanglement
  measures and fidelity to a reference state exist only inside a simulator. A real device never hands them out.
* On hardware only measurement outcomes (counts) are observable, and state estimates from many shots on
  *repeated preparations* in several measurement bases (tomography), which carry statistical error.
  :func:`hardware_view` and :func:`tomography` use counts only.

Pausing and cancelling
----------------------
A session pauses and cancels at **instruction boundaries** (``pause()``/``cancel()`` from another thread, or the
``max_steps``/``time_budget_s`` limits of ``run``). A single MENOS call cannot be interrupted in the middle of a
gate: ``engine.run`` is one atomic call (its ``time_budget_s`` makes it refuse, it does not pause it).

Statelessness
-------------
A session's state is *replayable*: ``to_state()`` is the circuit, the seed and the list of primitive actions
(``over`` / ``into``). ``DebugSession.from_state`` replays them; mid-circuit measurements use a seeded generator,
so replay reproduces every outcome. Checkpoints and "restore" are prefixes of that action list.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

SCHEMA = "qaulium-debug-bundle/v1"
#: Exact stepping keeps 2ⁿ amplitudes in memory and evaluates reduced states at every step.
MAX_QUBITS = 16
#: A full density matrix (2ⁿ × 2ⁿ) is returned only up to this many qubits; larger states give reduced states.
DENSITY_MAX_QUBITS = 6
CONCURRENCE_MAX_QUBITS = 8
SIMULATOR_ONLY = "simulator-only: a real device does not expose this; only counts and repeated-preparation estimates are observable"

CONTROL_FLOW = {"if_else", "while_loop", "for_loop", "switch_case", "break_loop", "continue_loop", "store"}
DIRECTIVES = {"barrier", "delay"}


class DebugError(ValueError):
    """Anything the debugger refuses, with the reason."""


def _prime() -> None:
    """Import MENOS before anything that loads Aer / PennyLane (``qstudio_exec`` does, through ``engine.preflight``):
    on Windows the first LAPACK loaded wins, and MENOS's SVD fails when another one got there first."""
    try:
        import menos  # noqa: F401
    except Exception:  # noqa: BLE001 - MENOS missing is reported where it is needed
        pass


# -- loading --------------------------------------------------------------------------------------------------


def load_circuit(source: Any) -> Any:
    """A Qiskit circuit from a circuit, OpenQASM 3 or OpenQASM 2 text."""
    from qiskit import QuantumCircuit, qasm2, qasm3

    if isinstance(source, QuantumCircuit):
        return source
    text = str(source)
    errors = []
    readers = (qasm2.loads, qasm3.loads) if re.match(r"\s*(//[^\n]*\n\s*)*OPENQASM\s+2", text) else (qasm3.loads, qasm2.loads)
    for reader in readers:
        try:
            return reader(text)
        except Exception as exc:  # noqa: BLE001 - the reader's message is the reason
            errors.append(str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__)
    raise DebugError(f"not OpenQASM this SDK can read: {'; '.join(errors)}")


def _dump(qc: Any) -> str:
    from qiskit import qasm3

    return str(qasm3.dumps(qc))


# -- instructions and their dependencies ----------------------------------------------------------------------


@dataclass
class Op:
    """One instruction of a frame: the Qiskit operation and the *global* qubits and classical bits it acts on."""

    op: Any
    q: list[int]
    c: list[int]
    path: str = ""

    @property
    def name(self) -> str:
        return str(self.op.name)

    @property
    def kind(self) -> str:
        n = self.name
        if n in ("measure", "reset", "barrier", "delay"):
            return n
        if n in CONTROL_FLOW or getattr(self.op, "condition", None) is not None:
            return "control"
        return "gate"

    @property
    def enterable(self) -> bool:
        """A custom or composite gate with a definition (a sub-circuit): ``into`` enters it, ``over`` runs it whole."""
        if self.kind != "gate" or getattr(self.op, "definition", None) is None:
            return False
        return not _is_standard(self.op)

    def params(self) -> list[Any]:
        out: list[Any] = []
        for p in getattr(self.op, "params", []) or []:
            if isinstance(p, np.ndarray):
                out.append(f"matrix{list(p.shape)}")
                continue
            try:
                out.append(round(float(p), 9))
            except Exception:  # noqa: BLE001 - an unbound parameter expression
                out.append(str(p))
        return out


def _is_standard(op: Any) -> bool:
    """A gate of Qiskit's standard library (h, cx, rz, ...): one instruction, never entered."""
    from qiskit.circuit.library.standard_gates import get_standard_gate_name_mapping

    ref = get_standard_gate_name_mapping().get(op.name)
    return ref is not None and isinstance(op, type(ref))


def _ops_of(qc: Any, qmap: list[int] | None = None, cmap: list[int] | None = None, prefix: str = "") -> list[Op]:
    out = []
    for i, ci in enumerate(qc.data):
        q = [qc.find_bit(x).index for x in ci.qubits]
        c = [qc.find_bit(x).index for x in ci.clbits]
        if qmap is not None:
            q = [qmap[k] for k in q]
        if cmap is not None:
            c = [cmap[k] for k in c]
        out.append(Op(ci.operation, q, c, f"{prefix}{i}"))
    return out


def instructions(circuit: Any) -> list[dict[str, Any]]:
    """The top-level instruction list: index, name, qubits, classical bits, parameters, kind and whether ``into`` can enter it."""
    qc = load_circuit(circuit)
    return [{"index": i, "path": o.path, "name": o.name, "kind": o.kind, "qubits": o.q, "clbits": o.c, "params": o.params(), "enterable": o.enterable} for i, o in enumerate(_ops_of(qc))]


def dependencies(circuit: Any) -> dict[str, Any]:
    """Instruction dependency tracking on the top-level list: instruction ``j`` depends on instruction ``i`` when
    ``i`` is the latest earlier instruction on one of ``j``'s qubits or classical bits (a wire). ``layer`` is the
    earliest parallel step (ASAP); instructions of one layer share no wire and could run in either order."""
    qc = load_circuit(circuit)
    ops = _ops_of(qc)
    last: dict[tuple[str, int], int] = {}
    layer: list[int] = []
    rows = []
    for j, o in enumerate(ops):
        wires = [("q", q) for q in o.q] + [("c", c) for c in o.c]
        after = sorted({last[w] for w in wires if w in last})
        la = 1 + max((layer[i] for i in after), default=-1)
        layer.append(la)
        for w in wires:
            last[w] = j
        rows.append({"index": j, "name": o.name, "qubits": o.q, "clbits": o.c, "after": after, "before": [], "layer": la, "via": [f"{k}{n}" for k, n in wires]})
    for r in rows:
        for i in r["after"]:
            rows[i]["before"].append(r["index"])
    depth = (max(layer) + 1) if layer else 0
    # the longest dependency chain: walk back from the deepest instruction through the dependency of the greatest layer
    chain: list[int] = []
    if rows:
        j = max(range(len(rows)), key=lambda k: layer[k])
        while True:
            chain.append(j)
            deps = rows[j]["after"]
            if not deps:
                break
            j = max(deps, key=lambda k: layer[k])
    return {"instructions": rows, "layers": depth, "critical_path": chain[::-1]}


def check(circuit: Any, *, engine: Any = None, max_qubits: int = MAX_QUBITS) -> list[dict[str, Any]]:
    """Invalid-instruction detection, before anything runs. Each issue: ``{"path", "severity", "code", "message"}``
    (severity ``error`` stops stepping at that instruction; ``warning`` and ``info`` do not)."""
    _prime()
    qc = load_circuit(circuit)
    issues: list[dict[str, Any]] = []

    def add(path: str, severity: str, code: str, message: str) -> None:
        issues.append({"path": path, "severity": severity, "code": code, "message": message})

    if qc.num_qubits > max_qubits:
        add("", "error", "too_many_qubits", f"{qc.num_qubits} qubits: the debugger keeps the exact state up to {max_qubits}")
    if qc.num_qubits == 0:
        add("", "error", "no_qubits", "the circuit has no qubits")
    measured_at: dict[int, int] = {}
    written: dict[int, str] = {}
    used = set()

    def walk(ops: list[Op], depth: int) -> None:
        for o in ops:
            used.update(o.q)
            n = o.name
            if o.kind == "control":
                add(o.path, "error", "control_flow", f"{n}: classical control flow is not stepped (the session does not decide branches); remove it or run the circuit on a backend")
                continue
            if depth == 0 and o.kind == "gate":
                for q in o.q:
                    if q in measured_at:
                        add(o.path, "warning", "gate_after_measurement", f"{n} acts on q{q}, measured at instruction {measured_at[q]}: a mid-circuit measurement collapses the state (a sampled branch, replayed from the seed)")
            if o.kind == "measure":
                if depth == 0:
                    measured_at[o.q[0]] = int(o.path.split(".")[0])
                    for c in o.c:
                        if c in written:
                            add(o.path, "warning", "classical_bit_overwritten", f"c{c} is written again; the earlier outcome (instruction {written[c]}) is lost")
                        written[c] = o.path
                continue
            if o.kind != "gate":
                continue
            for p in o.params():
                if isinstance(p, str) and not p.startswith("matrix"):
                    add(o.path, "error", "unbound_parameter", f"{n}({p}): a parameter has no value; bind it before debugging")
                elif isinstance(p, float) and not math.isfinite(p):
                    add(o.path, "error", "non_finite_parameter", f"{n} has a non-finite parameter ({p})")
            if n == "unitary":
                try:
                    m = np.asarray(o.op.to_matrix())
                    if not np.allclose(m @ m.conj().T, np.eye(len(m)), atol=1e-8):
                        add(o.path, "error", "not_unitary", "the matrix of this unitary gate is not unitary")
                except Exception:  # noqa: BLE001
                    add(o.path, "error", "no_matrix", "this unitary gate has no readable matrix")
            elif getattr(o.op, "definition", None) is None and not _has_matrix(o.op):
                add(o.path, "error", "no_simulation_path", f"{n} has neither a matrix nor a definition: an opaque instruction cannot be simulated")
            elif o.enterable and depth < 6:
                try:
                    walk(_ops_of(o.op.definition, o.q, o.c, f"{o.path}."), depth + 1)
                except Exception as exc:  # noqa: BLE001
                    add(o.path, "error", "bad_definition", f"the definition of {n} cannot be read: {exc}")

    walk(_ops_of(qc), 0)
    if engine is not None and qc.num_qubits and not any(i["severity"] == "error" for i in issues):
        try:
            why = engine.preflight(qc)
        except Exception as exc:  # noqa: BLE001
            why = f"preflight failed: {exc}"
        if why:
            add("", "info", "menos_refuses", f"MENOS cannot run the whole circuit ({why}); stepping still works on exact linear algebra, MENOS cross-checks and shots are refused")
    unused = sorted(set(range(qc.num_qubits)) - used)
    if unused and qc.num_qubits:
        add("", "info", "unused_qubits", f"qubits {unused} are never used")
    if not qc.num_clbits:
        add("", "info", "no_measurements", "the circuit has no classical bits: shots and counts do not exist for it (the state can still be stepped)")
    return issues


def _has_matrix(op: Any) -> bool:
    try:
        op.to_matrix()
        return True
    except Exception:  # noqa: BLE001
        return False


# -- breakpoints ----------------------------------------------------------------------------------------------

_COND = re.compile(r"^\s*(p|entropy|purity|bit|fidelity|bloch)\(\s*([^)]*?)\s*\)(?:\.([xyz]))?\s*(>=|<=|==|!=|>|<)\s*(-?[0-9.]+(?:[eE][-+]?\d+)?)\s*$")
CONDITION_HELP = "p(011) > 0.4 · entropy(q2) > 0.5 · purity(q1) < 0.9 · bloch(q0).z > 0.5 · bit(c0) == 1 · fidelity() < 0.99 (against the reference state)"


def _cmp(a: float, op: str, b: float) -> bool:
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b, "==": abs(a - b) < 1e-9, "!=": abs(a - b) >= 1e-9}[op]


@dataclass
class Breakpoint:
    id: int
    at: str | None = None  # an instruction path ("3", "5.1"): stops *before* it runs
    op: str | None = None  # an instruction name ("cx", "measure"): stops before any such instruction
    condition: str | None = None  # a state / classical-register condition; alone it is checked after every step
    enabled: bool = True
    max_hits: int | None = None
    hits: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "at": self.at, "op": self.op, "condition": self.condition, "enabled": self.enabled, "max_hits": self.max_hits, "hits": self.hits}


# -- the session ----------------------------------------------------------------------------------------------


@dataclass
class _Frame:
    ops: list[Op]
    i: int = 0
    label: str = ""


class DebugSession:
    """A stepping debug session over one circuit (exact statevector; mid-circuit measurements are seeded samples)."""

    def __init__(self, circuit: Any, *, seed: int = 0, reference: dict[str, Any] | None = None, engine: Any = None, max_qubits: int = MAX_QUBITS, _normalise: bool = True) -> None:
        _prime()
        qc = load_circuit(circuit)
        if _normalise:  # what replays is what is shown: round-trip once through OpenQASM 3
            try:
                qc = load_circuit(_dump(qc))
            except Exception as exc:  # noqa: BLE001
                raise DebugError(f"the circuit cannot be written as OpenQASM 3 for replay: {str(exc).splitlines()[0][:200]}") from exc
        self.qc = qc
        self.n = qc.num_qubits
        self.seed = int(seed)
        self.max_qubits = max_qubits
        self.engine = engine
        self.issues = check(qc, engine=engine, max_qubits=max_qubits)
        fatal = [i for i in self.issues if i["code"] in ("too_many_qubits", "no_qubits")]
        if fatal:
            raise DebugError(fatal[0]["message"])
        self._errors = {i["path"]: i["message"] for i in self.issues if i["severity"] == "error" and i["path"]}
        self.reference_spec = reference
        self.reference = self._reference(reference)
        self.breakpoints: list[Breakpoint] = []
        self._bp_next = 1
        self.checkpoints: dict[str, dict[str, Any]] = {}
        self._pause, self._cancel = threading.Event(), threading.Event()
        self.failure: dict[str, Any] | None = None
        self.last_stop: dict[str, Any] = {"reason": "initial", "position": None}
        self._skip_path: str | None = None
        self._init_state()

    # -- state ------------------------------------------------------------------------------------------------

    def _init_state(self) -> None:
        from qiskit.quantum_info import Statevector

        self.sv = Statevector.from_int(0, 2**self.n)
        self.clbits: list[int | None] = [None] * self.qc.num_clbits
        self.rng = np.random.default_rng(self.seed)
        self.frames = [_Frame(_ops_of(self.qc), 0, "main")]
        self.actions: list[str] = []
        self.trace: list[dict[str, Any]] = []
        self.measurements: list[dict[str, Any]] = []
        self.executed: list[Op] = []  # unitary operations run so far (for prefix circuits and MENOS checks)
        self.non_unitary = False
        self.failure = None
        self._advance()

    @property
    def psi(self) -> np.ndarray:
        return np.asarray(self.sv.data)

    @property
    def finished(self) -> bool:
        return not self.frames

    def current(self) -> Op | None:
        return self.frames[-1].ops[self.frames[-1].i] if self.frames else None

    @property
    def position(self) -> str | None:
        return self.current().path if self.frames else None

    @property
    def depth(self) -> int:
        return max(0, len(self.frames) - 1)

    def _advance(self) -> None:
        """Pop every finished frame (the composite that was entered is complete) and move its parent on."""
        while self.frames and self.frames[-1].i >= len(self.frames[-1].ops):
            done = self.frames.pop()
            if self.frames:
                parent = self.frames[-1]
                self._event("exit", parent.ops[parent.i], f"left {done.label}")
                parent.i += 1
            else:
                self._event("finish", None, "end of the circuit")

    # -- stepping ---------------------------------------------------------------------------------------------

    def _guard(self) -> Op:
        if self._cancel.is_set():
            raise DebugError("the session was cancelled; reset() or restore a checkpoint to continue")
        o = self.current()
        if o is None:
            raise DebugError("the circuit has finished; restore a checkpoint or reset to run again")
        if o.path in self._errors:
            self.failure = {"action": None, "path": o.path, "message": self._errors[o.path]}
            raise DebugError(f"instruction {o.path} ({o.name}) is invalid: {self._errors[o.path]}")
        return o

    def step_over(self) -> dict[str, Any]:
        """Run the current instruction whole (a composite gate runs as one step) and move on."""
        o = self._guard()
        self._run(o)
        self.failure = None
        self.frames[-1].i += 1
        self.actions.append("over")
        self._skip_path = None
        ev = self._event("step", o, self._detail(o))
        self._advance()
        return ev

    def step_into(self) -> dict[str, Any]:
        """Enter the current instruction if it is a custom/composite gate (its definition becomes the current frame);
        otherwise it is the same as ``step_over``, and the event says so."""
        o = self._guard()
        if not o.enterable:
            ev = self.step_over()
            self.actions[-1] = "into"  # replay as the same primitive
            ev["detail"] += " (not a composite gate: run as one instruction)"
            self.trace[-1]["detail"] = ev["detail"]
            return ev
        try:
            ops = _ops_of(o.op.definition, o.q, o.c, f"{o.path}.")
        except Exception as exc:  # noqa: BLE001
            self.failure = {"action": "into", "path": o.path, "message": str(exc)}
            raise DebugError(f"cannot enter {o.name}: {exc}") from exc
        self.frames.append(_Frame(ops, 0, o.name))
        self.actions.append("into")
        self._skip_path = None
        ev = self._event("enter", o, f"entered {o.name} ({len(ops)} instruction(s))")
        self._advance()
        return ev

    def step_out(self) -> dict[str, Any]:
        """Run to the end of the current composite gate (``over`` steps until the frame is left)."""
        if self.depth == 0:
            raise DebugError("not inside a composite gate: step out needs a frame entered with step into")
        target = len(self.frames) - 1
        steps = 0
        while len(self.frames) > target:
            self.step_over()
            steps += 1
        return {"steps": steps, "position": self.position}

    def _run(self, o: Op) -> None:
        k = o.kind
        if k == "gate":
            try:
                self.sv = self.sv.evolve(o.op, qargs=o.q)
            except Exception as exc:  # noqa: BLE001
                self.failure = {"action": "over", "path": o.path, "message": str(exc)[:300]}
                raise DebugError(f"{o.name} could not be simulated: {str(exc).splitlines()[0][:200]}") from exc
            self.executed.append(o)
        elif k == "measure":
            outcome, p1 = self._measure(o.q[0])
            self.clbits[o.c[0]] = outcome
            self.measurements.append({"n": len(self.measurements), "path": o.path, "qubit": o.q[0], "clbit": o.c[0], "outcome": outcome, "p_one": p1})
            self.non_unitary = True
        elif k == "reset":
            outcome, _ = self._measure(o.q[0])
            if outcome:
                from qiskit.circuit.library import XGate

                self.sv = self.sv.evolve(XGate(), qargs=[o.q[0]])
            self.non_unitary = True
        elif k == "control":
            raise DebugError(f"{o.name}: classical control flow is not stepped")

    def _measure(self, q: int) -> tuple[int, float]:
        """Collapse qubit ``q`` in the computational basis with the session's seeded generator."""
        psi = self.psi.copy()
        idx = np.arange(len(psi))
        one = ((idx >> q) & 1).astype(bool)
        p1 = float(np.sum(np.abs(psi[one]) ** 2))
        outcome = int(self.rng.random() < p1)
        keep = one if outcome else ~one
        psi[~keep] = 0
        norm = math.sqrt(max(p1 if outcome else 1 - p1, 1e-300))
        from qiskit.quantum_info import Statevector

        self.sv = Statevector(psi / norm)
        return outcome, p1

    def _detail(self, o: Op) -> str:
        if o.kind == "measure":
            m = self.measurements[-1]
            return f"measured q{m['qubit']} → c{m['clbit']} = {m['outcome']} (P(1) was {m['p_one']:.6f})"
        q = ",".join(f"q{x}" for x in o.q)
        return f"{o.name} {q}" + (f" {o.params()}" if o.params() else "")

    # -- running with breakpoints ------------------------------------------------------------------------------

    def run(self, *, max_steps: int | None = None, time_budget_s: float | None = None, into: bool = False) -> dict[str, Any]:
        """Run forward until a breakpoint, the end, ``pause()``/``cancel()``, a step or time limit, or an error.
        Boundaries only: a gate is never interrupted half way. ``reason`` is one of breakpoint, finished, paused,
        cancelled, step_limit, time_budget, error."""
        self._pause.clear()
        t0 = time.monotonic()
        steps = 0
        first = True
        while True:
            if self._cancel.is_set():
                return self._stop("cancelled", steps)
            if self.finished:
                return self._stop("finished", steps)
            if self._pause.is_set():
                self._event("pause", self.current(), "paused at an instruction boundary")
                return self._stop("paused", steps)
            if time_budget_s is not None and time.monotonic() - t0 >= time_budget_s:
                return self._stop("time_budget", steps)
            if max_steps is not None and steps >= max_steps:
                return self._stop("step_limit", steps)
            if not (first and self._skip_path == self.position):
                hit = self._hit_before()
                if hit is not None:
                    self._skip_path = self.position
                    return self._stop("breakpoint", steps, hit)
            first = False
            try:
                self.step_into() if into else self.step_over()
            except DebugError as exc:
                self._event("error", self.current(), str(exc))
                return self._stop("error", steps, error=str(exc))
            steps += 1
            hit = self._hit_after()
            if hit is not None:
                return self._stop("breakpoint", steps, hit)

    def _stop(self, reason: str, steps: int, hit: Breakpoint | None = None, error: str | None = None) -> dict[str, Any]:
        self.last_stop = {"reason": reason, "position": self.position, "steps": steps, "breakpoint": hit.to_dict() if hit else None, "error": error}
        if hit is not None:
            self._event("breakpoint", self.current(), f"breakpoint {hit.id}" + (f" ({hit.condition})" if hit.condition else ""))
        return dict(self.last_stop)

    def pause(self) -> None:
        """Ask a running ``run`` (in another thread) to stop at the next instruction boundary."""
        self._pause.set()

    def cancel(self) -> None:
        """Stop for good at the next boundary; the session accepts no step until ``reset()`` or a restore."""
        self._cancel.set()

    def add_breakpoint(self, *, at: Any = None, op: str | None = None, condition: str | None = None, max_hits: int | None = None) -> dict[str, Any]:
        at = None if at in (None, "") else str(at)
        op = op or None
        condition = (condition or "").strip() or None
        if at is None and op is None and condition is None:
            raise DebugError("a breakpoint needs an instruction (at), an instruction name (op) or a condition")
        if at is not None and not re.fullmatch(r"\d+(\.\d+)*", at):
            raise DebugError(f"instruction {at!r}: use its number (3) or its path inside a composite gate (3.1)")
        if condition:
            self._condition(condition)  # parse and range-check now, not at the first hit
        bp = Breakpoint(self._bp_next, at, op, condition, True, max_hits)
        self._bp_next += 1
        self.breakpoints.append(bp)
        return bp.to_dict()

    def remove_breakpoint(self, bp_id: int) -> None:
        self.breakpoints = [b for b in self.breakpoints if b.id != int(bp_id)]

    def _hit_before(self) -> Breakpoint | None:
        o = self.current()
        for b in self.breakpoints:
            if not b.enabled or o is None or (b.at is None and b.op is None):
                continue
            if (b.at is not None and b.at != o.path) or (b.op is not None and b.op != o.name):
                continue
            if b.condition and not self._eval(b.condition):
                continue
            return self._count(b)
        return None

    def _hit_after(self) -> Breakpoint | None:
        for b in self.breakpoints:
            if b.enabled and b.at is None and b.op is None and b.condition and self._eval(b.condition):
                return self._count(b)
        return None

    @staticmethod
    def _count(b: Breakpoint) -> Breakpoint:
        b.hits += 1
        if b.max_hits is not None and b.hits >= b.max_hits:
            b.enabled = False
        return b

    def _condition(self, text: str) -> Any:
        m = _COND.match(text)
        if not m:
            raise DebugError(f"condition {text!r}: use {CONDITION_HELP}")
        name, arg, comp, op, val = m[1], m[2], m[3], m[4], float(m[5])

        def qubit() -> int:
            mm = re.fullmatch(r"q?(\d+)", arg)
            if not mm or int(mm[1]) >= self.n:
                raise DebugError(f"condition {text!r}: {arg!r} is not a qubit of this {self.n}-qubit circuit")
            return int(mm[1])

        if name == "p":
            if not re.fullmatch(r"[01]+", arg) or len(arg) != self.n:
                raise DebugError(f"condition {text!r}: p(...) takes a {self.n}-character bit string (rightmost = qubit 0)")
            k = int(arg, 2)
            return lambda: _cmp(float(abs(self.psi[k]) ** 2), op, val)
        if name == "bit":
            mm = re.fullmatch(r"c?(\d+)", arg)
            if not mm or int(mm[1]) >= self.qc.num_clbits:
                raise DebugError(f"condition {text!r}: {arg!r} is not a classical bit of this circuit")
            c = int(mm[1])
            return lambda: self.clbits[c] is not None and _cmp(float(self.clbits[c]), op, val)  # type: ignore[arg-type]
        if name == "fidelity":
            if self.reference is None:
                raise DebugError(f"condition {text!r}: fidelity() needs a reference state (set one first)")
            return lambda: _cmp(self.fidelity(), op, val)
        q = qubit()
        if name == "entropy":
            return lambda: _cmp(_entropy(_reduced(self.psi, [q])), op, val)
        if name == "purity":
            return lambda: _cmp(_purity(_reduced(self.psi, [q])), op, val)
        if comp is None:
            raise DebugError(f"condition {text!r}: bloch(qN) needs .x, .y or .z")
        axis = "xyz".index(comp)
        return lambda: _cmp(_bloch(self.psi, q)[axis], op, val)

    def _eval(self, text: str) -> bool:
        return bool(self._condition(text)())

    # -- checkpoints, restore, replay ---------------------------------------------------------------------------

    def checkpoint(self, name: str) -> dict[str, Any]:
        """Save the execution state by name. A checkpoint is the action list up to now: restoring replays it."""
        name = (name or f"checkpoint {len(self.checkpoints) + 1}").strip()
        cp = {"name": name, "actions": list(self.actions), "position": self.position, "events": len(self.trace)}
        self.checkpoints[name] = cp
        self._event("checkpoint", self.current(), f"checkpoint {name!r}")
        return {k: v for k, v in cp.items() if k != "actions"} | {"steps": len(cp["actions"])}

    def restore(self, name: str) -> dict[str, Any]:
        if name not in self.checkpoints:
            raise DebugError(f"no checkpoint named {name!r} (have: {', '.join(self.checkpoints) or 'none'})")
        self._cancel.clear()
        self.replay_actions(self.checkpoints[name]["actions"])
        self._event("restore", self.current(), f"restored checkpoint {name!r}")
        return {"name": name, "position": self.position, "steps": len(self.actions)}

    def goto(self, steps: int) -> None:
        """Return to the state after ``steps`` primitive actions (a trace event carries its count)."""
        if not 0 <= int(steps) <= len(self.actions):
            raise DebugError(f"this session has taken {len(self.actions)} step(s); {steps} is out of range")
        self.replay_actions(self.actions[: int(steps)])

    def reset(self) -> None:
        self._cancel.clear()
        self.replay_actions([])

    def replay_actions(self, actions: list[str]) -> None:
        """Rebuild the state by applying ``actions`` (``over`` / ``into``) from the start with the same seed."""
        keep = [e for e in self.trace if e["steps"] <= len(actions)]
        self._init_state()
        for a in actions:
            if a == "into":
                self.step_into()
            elif a == "over":
                self.step_over()
            else:
                raise DebugError(f"unknown action {a!r}")
        self.trace = keep if len(keep) >= len(self.trace) else self.trace
        self._skip_path = None

    # -- the event trace -----------------------------------------------------------------------------------------

    def _event(self, kind: str, o: Op | None, detail: str) -> dict[str, Any]:
        top = None
        if self.n <= self.max_qubits:
            p = np.abs(self.psi) ** 2
            j = int(np.argmax(p))
            top = [format(j, f"0{self.n}b"), float(p[j])]
        ev = {"n": len(self.trace), "type": kind, "steps": len(self.actions), "path": o.path if o else None, "name": o.name if o else None, "qubits": o.q if o else [], "detail": detail,
              "depth": self.depth, "clbits": "".join("?" if b is None else str(b) for b in reversed(self.clbits)), "most_likely": top}
        self.trace.append(ev)
        return ev

    # -- views (simulator-only) ----------------------------------------------------------------------------------

    def fidelity(self) -> float:
        if self.reference is None:
            raise DebugError("no reference state")
        return float(abs(np.vdot(self.reference, self.psi)) ** 2)

    def _reference(self, spec: dict[str, Any] | None) -> np.ndarray | None:
        if not spec:
            return None
        from qiskit.quantum_info import Statevector

        try:
            if spec.get("final"):
                qc = self.qc.remove_final_measurements(inplace=False)
                ref = Statevector(qc).data
            elif spec.get("qasm"):
                ref = Statevector(load_circuit(spec["qasm"]).remove_final_measurements(inplace=False)).data
            elif spec.get("state"):
                ref = np.array([complex(a, b) for a, b in spec["state"]])
            else:
                raise DebugError("a reference is {final: true}, {qasm: …} or {state: [[re, im], …]}")
        except DebugError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DebugError(f"the reference state cannot be computed exactly: {str(exc).splitlines()[0][:200]}") from exc
        if len(ref) != 2**self.n:
            raise DebugError(f"the reference has {len(ref)} amplitudes; this circuit's state has {2**self.n}")
        nrm = float(np.linalg.norm(ref))
        if not math.isclose(nrm, 1.0, abs_tol=1e-6):
            raise DebugError(f"the reference state is not normalised (norm {nrm:.6f})")
        return np.asarray(ref, dtype=complex)

    def registers(self) -> list[dict[str, Any]]:
        """The classical registers and the measurement log. ``?`` is a bit that has not been written."""
        out = []
        regs = list(self.qc.cregs) or ([] if not self.qc.num_clbits else None)
        if regs is None:
            regs = []
        for r in regs:
            idx = [self.qc.find_bit(b).index for b in r]
            bits = [self.clbits[i] for i in idx]
            s = "".join("?" if b is None else str(b) for b in reversed(bits))
            out.append({"name": r.name, "size": len(idx), "bits": s, "value": None if any(b is None for b in bits) else int(s, 2), "clbits": idx})
        return out

    def view(self, qubits: list[int] | None = None, top: int = 32) -> dict[str, Any]:
        """The simulator-only inspector for the current state."""
        psi = self.psi
        n = self.n
        p = np.abs(psi) ** 2
        order = np.argsort(-p)[:top]
        ref = np.angle(psi[int(np.argmax(p))]) if p.max() > 0 else 0.0
        amps = [{"basis": format(int(i), f"0{n}b"), "re": float(psi[i].real), "im": float(psi[i].imag), "magnitude": float(abs(psi[i])), "prob": float(p[i]),
                 "phase": float(np.angle(psi[i])) if p[i] > 1e-12 else None, "relative_phase": float((np.angle(psi[i]) - ref + math.pi) % (2 * math.pi) - math.pi) if p[i] > 1e-12 else None}
                for i in order if p[i] > 1e-12]
        blochs = [{"qubit": q, "x": b[0], "y": b[1], "z": b[2], "length": float(np.linalg.norm(b)), "entropy": _entropy(_reduced(psi, [q])), "purity": _purity(_reduced(psi, [q]))}
                  for q in range(n) for b in [_bloch(psi, q)]]
        keep = sorted({q for q in (qubits or []) if 0 <= q < n})[:4]
        reduced = None
        if keep:
            rho = _reduced(psi, keep)
            reduced = {"qubits": keep, "re": rho.real.tolist(), "im": rho.imag.tolist(), "purity": _purity(rho), "entropy": _entropy(rho)}
        density: dict[str, Any] | None
        if n <= DENSITY_MAX_QUBITS:
            rho = np.outer(psi, psi.conj())
            density = {"re": rho.real.tolist(), "im": rho.imag.tolist(), "purity": 1.0, "basis": [format(i, f"0{n}b") for i in range(2**n)]}
        else:
            density = {"unavailable": f"the full density matrix of {n} qubits has {4**n} entries; showing reduced states (ask for up to 4 qubits)"}
        out: dict[str, Any] = {
            "scope": SIMULATOR_ONLY, "num_qubits": n, "position": self.position, "depth": self.depth, "stack": [f.label for f in self.frames],
            "steps": len(self.actions), "finished": self.finished, "norm": float(np.linalg.norm(psi)),
            "amplitudes": amps, "bloch": blochs, "entanglement": self.entanglement(), "reduced": reduced, "density": density,
            "registers": self.registers(), "clbits": [b for b in self.clbits], "measurements": list(self.measurements),
            "state_is_sampled_branch": self.non_unitary,
        }
        if self.reference is not None:
            f = self.fidelity()
            out["fidelity"] = {"value": f, "trace_distance": math.sqrt(max(0.0, 1 - f)), "note": "pure-state fidelity |<ref|ψ>|², global phase ignored"}
        return out

    def entanglement(self) -> dict[str, Any]:
        """Entanglement of the (pure) simulator state: per-qubit entropy, entropy across each cut {0..k-1 | rest},
        and for up to 8 qubits the pairwise concurrence (Wootters) and mutual information. Meaningful because the
        global state is pure; it is not something a device reports."""
        psi, n = self.psi, self.n
        per = [_entropy(_reduced(psi, [q])) for q in range(n)]
        cuts = [{"cut": f"q0..q{k - 1} | q{k}..q{n - 1}", "entropy": _entropy(_reduced(psi, list(range(k))))} for k in range(1, n)]
        pairs = []
        if n <= CONCURRENCE_MAX_QUBITS:
            for a in range(n):
                for b in range(a + 1, n):
                    rho = _reduced(psi, [a, b])
                    pairs.append({"a": a, "b": b, "concurrence": _concurrence(rho), "mutual_information": per[a] + per[b] - _entropy(rho)})
        return {"per_qubit_entropy": per, "cuts": cuts, "pairs": pairs, "max_entropy": max(per, default=0.0), "scope": SIMULATOR_ONLY}

    # -- cross-checks against other engines -----------------------------------------------------------------------

    def prefix_circuit(self, measure: bool = False) -> Any:
        """The circuit of everything executed so far (unitary operations only; refused after a measurement or reset)."""
        from qiskit import QuantumCircuit

        if self.non_unitary:
            raise DebugError("a measurement or reset has run: the state is a sampled branch of the circuit, and no other engine reproduces it without the same random draws")
        qc = QuantumCircuit(self.n)
        for o in self.executed:
            qc.append(o.op, o.q)
        if measure:
            qc.add_register(_creg(self.n))
            qc.measure(range(self.n), range(self.n))
        return qc

    def verify_position(self) -> dict[str, Any]:
        """The state at this position computed by independent routes: this session, MENOS (``sdk.engine``), Qiskit's
        exact ``Statevector`` and Aer when installed. Reports the fidelity of each with the session's state."""
        from qiskit.quantum_info import Statevector

        engine = self.engine or _sdk_engine()
        rows: list[dict[str, Any]] = [{"engine": "session (exact linear algebra)", "available": True, "fidelity": 1.0, "reason": None}]
        try:
            pre = self.prefix_circuit()
        except DebugError as exc:
            return {"scope": SIMULATOR_ONLY, "rows": rows + [{"engine": e, "available": False, "fidelity": None, "reason": str(exc)} for e in ("MENOS", "Qiskit Statevector", "Aer")]}
        psi = self.psi
        rows.append({"engine": "Qiskit quantum_info.Statevector", "available": True, "fidelity": float(abs(np.vdot(Statevector(pre).data, psi)) ** 2), "reason": None})
        if not pre.data:
            rows.append({"engine": "MENOS", "available": False, "fidelity": None, "reason": "no instruction has run yet: the state is |0…0>"})
        else:
            try:
                why = engine.preflight(pre)
                if why:
                    rows.append({"engine": "MENOS", "available": False, "fidelity": None, "reason": f"MENOS refuses this prefix: {why}"})
                else:
                    r = engine.run(pre, statevector=True)
                    rows.append({"engine": "MENOS", "available": True, "fidelity": float(abs(np.vdot(np.array(r["statevector"], dtype=complex), psi)) ** 2), "reason": None,
                                 "method": r.get("method"), "exact": r.get("exact"), "seconds": r.get("execute_seconds")})
            except Exception as exc:  # noqa: BLE001 - MENOS's refusal is the answer
                rows.append({"engine": "MENOS", "available": False, "fidelity": None, "reason": str(exc)[:240]})
        aer = _aer_statevector(pre)
        rows.append({"engine": "Aer", "available": aer is not None and not isinstance(aer, str), "fidelity": float(abs(np.vdot(aer, psi)) ** 2) if isinstance(aer, np.ndarray) else None,
                     "reason": aer if isinstance(aer, str) else None})
        return {"scope": SIMULATOR_ONLY, "rows": rows, "agree": all(abs(r["fidelity"] - 1) < 1e-9 for r in rows if r["fidelity"] is not None)}

    def hardware_view(self, *, shots: int = 4000, seed: int = 1, qubits: list[int] | None = None, tomography_qubits: list[int] | None = None) -> dict[str, Any]:
        """What you could observe on a device if you stopped here: the executed prefix, repeated ``shots`` times,
        measured in the computational basis (and, for 1-2 chosen qubits, in X/Y/Z for a tomography estimate).
        Counts only: no amplitudes, no phases, no density matrix. Runs on MENOS."""
        pre = self.prefix_circuit(measure=False)
        out = hardware_view(pre, shots=shots, seed=seed, engine=self.engine, qubits=qubits, tomography_qubits=tomography_qubits)
        if tomography_qubits and out.get("tomography") and not out["tomography"].get("refused"):
            ks = sorted(tomography_qubits)
            rho = _reduced(self.psi, ks)
            est = np.array(out["tomography"]["rho_re"]) + 1j * np.array(out["tomography"]["rho_im"])
            out["tomography"]["simulator_truth_for_comparison"] = {"scope": SIMULATOR_ONLY, "trace_distance_to_estimate": _trace_distance(est, rho), "bloch": _bloch(self.psi, ks[0]) if len(ks) == 1 else None}
        return out

    # -- shots drawn in order -----------------------------------------------------------------------------------------

    def sample_sequence(self, shots: int, seed: int | None = None) -> dict[str, Any]:
        """An *ordered* sequence of full-register outcomes drawn from the current state with a seeded generator, and how
        the empirical distribution converges to the exact one as shots accumulate (simulator-generated: MENOS and
        hardware return counts, not the order of shots)."""
        n = self.n
        p = np.abs(self.psi) ** 2
        probs = {format(i, f"0{n}b"): float(v) for i, v in enumerate(p) if v > 0}
        return sequence_from_distribution(probs, shots, self.seed if seed is None else seed)

    # -- state and bundle ------------------------------------------------------------------------------------------------

    def to_state(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "circuit_qasm3": _dump(self.qc), "seed": self.seed, "actions": list(self.actions), "reference": self.reference_spec,
                "breakpoints": [b.to_dict() for b in self.breakpoints], "checkpoints": [{"name": c["name"], "actions": c["actions"]} for c in self.checkpoints.values()],
                "failure": self.failure, "cancelled": self._cancel.is_set(), "skip_path": self._skip_path, "trace": self.trace[-1000:]}

    @classmethod
    def from_state(cls, state: dict[str, Any], *, engine: Any = None, max_qubits: int = MAX_QUBITS) -> DebugSession:
        if state.get("schema") != SCHEMA:
            raise DebugError(f"not a debug session or bundle ({SCHEMA})")
        s = cls(state["circuit_qasm3"], seed=int(state.get("seed") or 0), reference=state.get("reference"), engine=engine, max_qubits=max_qubits, _normalise=False)
        for b in state.get("breakpoints") or []:
            s.add_breakpoint(at=b.get("at"), op=b.get("op"), condition=b.get("condition"), max_hits=b.get("max_hits"))
            s.breakpoints[-1].enabled = bool(b.get("enabled", True))
            s.breakpoints[-1].hits = int(b.get("hits") or 0)
        for c in state.get("checkpoints") or []:
            s.checkpoints[c["name"]] = {"name": c["name"], "actions": list(c["actions"]), "position": None, "events": 0}
        s.replay_actions(list(state.get("actions") or []))
        if state.get("trace"):
            s.trace = list(state["trace"])
        s.failure = state.get("failure")
        s._skip_path = state.get("skip_path")
        if state.get("cancelled"):
            s._cancel.set()
        return s

    def frame_listing(self) -> list[dict[str, Any]]:
        """The call stack: for each open frame its instructions and where it is (``into`` pushes a frame)."""
        return [{"label": f.label, "index": f.i, "ops": [{"path": o.path, "name": o.name, "qubits": o.q, "clbits": o.c, "params": o.params()} for o in f.ops]} for f in self.frames]

    def bundle(self, note: str = "") -> dict[str, Any]:
        """A failure-reproduction bundle: everything needed to rebuild this exact state elsewhere (circuit, seed, the
        steps taken, breakpoints, checkpoints, reference) plus what to expect (position, classical bits, the
        probability distribution, the failure if there was one) and the versions it was made with."""
        p = np.abs(self.psi) ** 2
        order = np.argsort(-p)[:64]
        exp = {"position": self.position, "clbits": list(self.clbits), "probabilities": [[format(int(i), f"0{self.n}b"), round(float(p[i]), 12)] for i in order if p[i] > 1e-12]}
        digest = hashlib.sha256(json.dumps([exp["position"], exp["clbits"], [[k, round(v, 9)] for k, v in exp["probabilities"]]]).encode()).hexdigest()
        return {**self.to_state(), "note": note, "created": time.time(), "versions": _versions(), "stop": self.last_stop, "failure": self.failure, "expected": {**exp, "digest": digest},
                "issues": self.issues, "trace_events": len(self.trace)}


def _creg(n: int) -> Any:
    from qiskit import ClassicalRegister

    return ClassicalRegister(n, "m")


def _versions() -> dict[str, Any]:
    import sys

    import qiskit

    from . import VERSION

    out: dict[str, Any] = {"python": sys.version.split()[0], "numpy": np.__version__, "qiskit": qiskit.__version__, "qaulium_sdk": VERSION}
    try:
        import menos

        out["menos"] = getattr(menos, "__version__", None)
    except Exception:  # noqa: BLE001
        out["menos"] = None
    return out


def reproduce(bundle: dict[str, Any], *, engine: Any = None) -> dict[str, Any]:
    """Rebuild a bundle's session and check it reaches the same state (or the same failure). Probabilities are compared
    to 1e-9; software versions that differ are reported, not failed."""
    checks: list[dict[str, Any]] = []

    def chk(what: str, expected: Any, got: Any, ok: bool) -> None:
        checks.append({"what": what, "expected": expected, "got": got, "ok": bool(ok)})

    fail = bundle.get("failure")
    actions = list(bundle.get("actions") or [])
    state = {**bundle, "actions": []}
    s = DebugSession.from_state(state, engine=engine)
    err = None
    try:
        for a in actions:
            s.step_into() if a == "into" else s.step_over()
        if fail:
            s._guard()
            (s.step_into if fail.get("action") == "into" else s.step_over)()
    except DebugError as exc:
        err = str(exc)
    if fail:
        chk("the failure recurs", fail.get("message"), err, err is not None and (fail.get("message") or "") in err)
    else:
        chk("no new failure", None, err, err is None)
        exp = bundle.get("expected") or {}
        if exp:
            chk("position", exp.get("position"), s.position, exp.get("position") == s.position)
            chk("classical bits", exp.get("clbits"), s.clbits, exp.get("clbits") == s.clbits)
            p = np.abs(s.psi) ** 2
            worst = 0.0
            for k, v in exp.get("probabilities") or []:
                worst = max(worst, abs(float(p[int(k, 2)]) - v))
            chk("probabilities (max difference)", "< 1e-9", worst, worst < 1e-9)
    now = _versions()
    differ = {k: [v, now.get(k)] for k, v in (bundle.get("versions") or {}).items() if now.get(k) != v}
    return {"reproduced": all(c["ok"] for c in checks), "checks": checks, "version_differences": differ, "steps_replayed": len(actions), "seed": bundle.get("seed")}


# -- exact linear-algebra helpers --------------------------------------------------------------------------------


def _reduced(psi: np.ndarray, keep: list[int]) -> np.ndarray:
    n = int(round(math.log2(len(psi))))
    t = psi.reshape([2] * n)
    ak = [n - 1 - q for q in sorted(keep, reverse=True)]
    at = [a for a in range(n) if a not in ak]
    m = np.transpose(t, ak + at).reshape(2 ** len(keep), -1)
    return m @ m.conj().T


def _bloch(psi: np.ndarray, q: int) -> list[float]:
    r = _reduced(psi, [q])
    return [float(2 * r[0, 1].real), float(2 * r[1, 0].imag), float((r[0, 0] - r[1, 1]).real)]


def _entropy(rho: np.ndarray) -> float:
    w = np.linalg.eigvalsh(rho)
    w = w[w > 1e-12]
    return float(max(0.0, -np.sum(w * np.log2(w))))


def _purity(rho: np.ndarray) -> float:
    return float(np.real(np.trace(rho @ rho)))


def _concurrence(rho: np.ndarray) -> float:
    """Wootters' concurrence of a two-qubit state."""
    yy = np.kron(np.array([[0, -1j], [1j, 0]]), np.array([[0, -1j], [1j, 0]]))
    r = rho @ (yy @ rho.conj() @ yy)
    lam = np.sqrt(np.clip(np.sort(np.linalg.eigvals(r).real)[::-1], 0, None))
    return float(max(0.0, lam[0] - lam[1] - lam[2] - lam[3]))


def _trace_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(0.5 * np.abs(np.linalg.eigvalsh((a - b + (a - b).conj().T) / 2)).sum())


def _sdk_engine() -> Any:
    from . import engine

    return engine


_AER_CHILD = r"""
import json, sys
from qiskit import qasm3, transpile
from qiskit_aer import AerSimulator
req = json.load(sys.stdin)
qc = qasm3.loads(req["qasm"])
if req["mode"] == "statevector":
    qc.save_statevector()
    sim = AerSimulator(method="statevector")
    sv = sim.run(transpile(qc, sim)).result().get_statevector().data
    print(json.dumps({"statevector": [[float(z.real), float(z.imag)] for z in sv]}))
else:
    sim = AerSimulator()
    res = sim.run(transpile(qc, sim), shots=req["shots"], seed_simulator=req["seed"]).result().get_counts()
    print(json.dumps({"counts": {k.replace(" ", ""): int(v) for k, v in res.items()}}))
"""


def _aer(qc: Any, mode: str, shots: int = 0, seed: int = 0) -> dict[str, Any] | str:
    """Run Aer in a child process (when installed): Aer and MENOS ship their own LAPACK, and loading both into one
    process makes MENOS's SVD fail; a child also contains any crash. Returns the child's JSON, or the reason."""
    import importlib.util
    import subprocess
    import sys

    if importlib.util.find_spec("qiskit_aer") is None:
        return "Aer is not installed"
    try:
        p = subprocess.run([sys.executable, "-I", "-c", _AER_CHILD], input=json.dumps({"qasm": _dump(qc), "mode": mode, "shots": int(shots), "seed": int(seed)}), capture_output=True, text=True, timeout=180, check=False)
    except Exception as exc:  # noqa: BLE001
        return f"Aer could not be started: {str(exc)[:160]}"
    if p.returncode != 0:
        return "Aer refused: " + ((p.stderr or "").strip().splitlines() or ["failed"])[-1][:200]
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]
    except Exception:  # noqa: BLE001
        return "Aer returned nothing readable"


def _aer_statevector(qc: Any) -> np.ndarray | str | None:
    r = _aer(qc, "statevector")
    return r if isinstance(r, str) else np.array([complex(a, b) for a, b in r["statevector"]])


def sequence_from_distribution(probs: dict[str, float], shots: int, seed: int) -> dict[str, Any]:
    """Shot-by-shot analysis: ``shots`` ordered outcomes drawn from ``probs`` with a seeded generator, the counts, the
    first 50 in order, and the total variation distance to ``probs`` as the number of shots grows (it falls like
    1/sqrt(shots)). Simulator-generated: MENOS and hardware return counts, not the order of shots."""
    keys = list(probs)
    p = np.array([probs[k] for k in keys], dtype=float)
    p = p / p.sum()
    draws = np.random.default_rng(int(seed)).choice(len(keys), size=int(shots), p=p)
    marks = sorted({m for m in (1, 10, 30, 100, 300, 1000, 3000, 10000, 30000, 100000, int(shots)) if m <= int(shots)})
    conv = []
    for m in marks:
        emp = np.bincount(draws[:m], minlength=len(keys)) / m
        conv.append({"shots": m, "tvd": float(0.5 * np.abs(emp - p).sum()), "support": int((emp > 0).sum()), "scale": float(1 / math.sqrt(m))})
    counts = np.bincount(draws, minlength=len(keys))
    return {"scope": SIMULATOR_ONLY + " (this sequence is drawn from the simulator's exact distribution)", "seed": int(seed), "shots": int(shots), "first": [keys[int(i)] for i in draws[:50]],
            "counts": {keys[i]: int(c) for i, c in enumerate(counts) if c}, "convergence": conv}


# -- circuit-level analyses (counts; MENOS through sdk.engine) -----------------------------------------------------


def exact_distribution(qc: Any) -> dict[str, float]:
    """The distribution of the classical register for a circuit whose measurements are terminal, by exact linear
    algebra (independent of MENOS). Refused when a qubit is used after it is measured."""
    from qiskit.quantum_info import Statevector

    meas: dict[int, int] = {}
    done: set[int] = set()
    for ci in qc.data:
        q = [qc.find_bit(x).index for x in ci.qubits]
        name = ci.operation.name
        if name == "measure":
            meas[q[0]] = qc.find_bit(ci.clbits[0]).index
            done.add(q[0])
        elif name not in DIRECTIVES and (set(q) & done):
            raise DebugError("a qubit is used after it is measured: the exact distribution is defined for terminal measurements only")
        elif name == "reset" or getattr(ci.operation, "condition", None) is not None or name in CONTROL_FLOW:
            raise DebugError(f"{name}: the exact distribution is defined for static circuits only")
    if not meas:
        raise DebugError("the circuit measures nothing")
    probs = Statevector(qc.remove_final_measurements(inplace=False)).probabilities_dict()
    out: dict[str, float] = {}
    nb = qc.num_clbits
    for basis, pr in probs.items():
        bits = ["0"] * nb
        for q, c in meas.items():
            bits[nb - 1 - c] = basis[len(basis) - 1 - q]
        k = "".join(bits)
        out[k] = out.get(k, 0.0) + float(pr)
    return out


def analyze_counts(counts: dict[str, int], expected: dict[str, float] | None = None) -> dict[str, Any]:
    """Measurement-distribution analysis from counts. With an ``expected`` distribution (known only for a simulated
    circuit), also the chi-squared test, TVD, 99% intervals and impossible outcomes."""
    from . import verify

    total = sum(counts.values())
    if not total:
        raise DebugError("no counts")
    nb = len(next(iter(counts)))
    freq = {k: v / total for k, v in counts.items()}
    shannon = float(-sum(f * math.log2(f) for f in freq.values() if f > 0))
    marg = []
    for c in range(nb):
        ones = sum(v for k, v in counts.items() if k[nb - 1 - c] == "1")
        lo, hi = verify.wilson(ones, total, 0.95)
        marg.append({"bit": c, "p1": ones / total, "low": lo, "high": hi, "z_expectation": 1 - 2 * ones / total, "z_se": math.sqrt(max(0.0, 1 - (1 - 2 * ones / total) ** 2) / total)})
    corr = []
    for a in range(nb):
        for b in range(a + 1, nb):
            zz = sum(v * (1 - 2 * ((int(k[nb - 1 - a]) + int(k[nb - 1 - b])) % 2)) for k, v in counts.items()) / total
            corr.append({"a": a, "b": b, "zz": zz, "se": math.sqrt(max(0.0, 1 - zz * zz) / total)})
    out: dict[str, Any] = {"shots": total, "outcomes": len(counts), "shannon_entropy_bits": shannon, "effective_outcomes": 2**shannon,
                           "top": sorted(([k, v, v / total] for k, v in counts.items()), key=lambda r: -r[1])[:32], "marginals": marg, "correlations": corr}
    if expected is not None:
        cmp = verify.compare_counts(counts, expected)
        out["against_exact"] = {"passed": cmp.get("passed"), "p_value": cmp.get("p_value"), "tvd": cmp["tvd"], "method": cmp.get("method")}
        out["rows"] = [{"outcome": k, "count": counts.get(k, 0), "frequency": counts.get(k, 0) / total, "exact": expected.get(k, 0.0), "low": cmp["intervals"][k][0], "high": cmp["intervals"][k][1]} for k in sorted(set(counts) | set(expected))]
        out["impossible"] = [[k, v] for k, v in counts.items() if expected.get(k, 0.0) < 1e-12]
    return out


def hardware_view(circuit: Any, *, shots: int = 4000, seed: int = 1, engine: Any = None, qubits: list[int] | None = None, tomography_qubits: list[int] | None = None) -> dict[str, Any]:
    """The hardware-observable view of a circuit: measure the chosen qubits (default all) in the computational basis,
    many shots, counts only. Optionally a tomography estimate of 1-2 qubits from X/Y/Z-basis runs of the same
    preparation. Nothing here reads a statevector."""
    _prime()
    engine = engine or _sdk_engine()
    qc = load_circuit(circuit).remove_final_measurements(inplace=False)
    qs = sorted(set(qubits)) if qubits else list(range(qc.num_qubits))
    if any(not 0 <= q < qc.num_qubits for q in qs):
        raise DebugError(f"qubits must be in 0..{qc.num_qubits - 1}")
    meas = _with_measure(qc, qs, "z")
    why = engine.preflight(meas)
    if why:
        return {"scope": "hardware-observable: counts only", "refused": f"MENOS cannot run this circuit: {why}"}
    try:
        r = engine.run(meas, shots=shots, seed=seed)
    except Exception as exc:  # noqa: BLE001 - MENOS's failure is reported as it is
        return {"scope": "hardware-observable: counts only", "refused": f"MENOS failed on this circuit: {str(exc).splitlines()[0][:200]}"}
    out: dict[str, Any] = {"scope": "hardware-observable: counts only", "engine": "menos", "qubits": qs, "analysis": analyze_counts(r["counts"]), "counts": r["counts"], "seed": seed,
                           "not_observable": ["amplitudes and phases", "the statevector", "the density matrix", "Bloch vectors of a single preparation", "entanglement entropies",
                                              "the state at an intermediate step without re-preparing it and measuring it (each step needs fresh shots)"]}
    if tomography_qubits:
        out["tomography"] = tomography(qc, tomography_qubits, shots=shots, seed=seed, engine=engine)
    return out


def _with_measure(qc: Any, qubits: list[int], basis: str | list[str]) -> Any:
    from qiskit import ClassicalRegister

    c = qc.copy()
    bs = [basis] * len(qubits) if isinstance(basis, str) else list(basis)
    for q, b in zip(qubits, bs, strict=True):
        if b == "x":
            c.h(q)
        elif b == "y":
            c.sdg(q)
            c.h(q)
    c.add_register(ClassicalRegister(len(qubits), "obs"))
    for j, q in enumerate(qubits):
        c.measure(q, c.clbits[-len(qubits) + j])
    return c


_PAULI = {"I": np.eye(2, dtype=complex), "X": np.array([[0, 1], [1, 0]], dtype=complex), "Y": np.array([[0, -1j], [1j, 0]]), "Z": np.diag([1, -1]).astype(complex)}


def tomography(circuit: Any, qubits: list[int], *, shots: int = 4000, seed: int = 1, engine: Any = None) -> dict[str, Any]:
    """Linear-inversion state tomography of one or two qubits of the circuit's output, from counts in the 3^k Pauli
    bases (each setting: ``shots`` repeats of the *same preparation*, on MENOS). The estimate has statistical error
    (reported); linear inversion can give an unphysical matrix (negative eigenvalues are reported, not hidden)."""
    _prime()
    engine = engine or _sdk_engine()
    qc = load_circuit(circuit).remove_final_measurements(inplace=False)
    ks = sorted(set(qubits))
    k = len(ks)
    if k not in (1, 2) or any(not 0 <= q < qc.num_qubits for q in ks):
        return {"refused": "tomography here is for 1 or 2 qubits of the circuit"}
    import itertools

    est: dict[tuple[str, ...], list[tuple[float, float]]] = {}
    for si, setting in enumerate(itertools.product("XYZ", repeat=k)):
        circ = _with_measure(qc, ks, [s.lower() for s in setting])
        why = engine.preflight(circ)
        if why:
            return {"refused": f"MENOS cannot run this circuit: {why}"}
        try:
            counts = engine.run(circ, shots=shots, seed=seed + si)["counts"]
        except Exception as exc:  # noqa: BLE001
            return {"refused": f"MENOS failed on this circuit: {str(exc).splitlines()[0][:200]}"}
        total = sum(counts.values())
        for subset in itertools.product([0, 1], repeat=k):
            if not any(subset):
                continue
            e = sum(v * (1 - 2 * (sum(int(key[k - 1 - j]) for j in range(k) if subset[j]) % 2)) for key, v in counts.items()) / total
            pauli = tuple(setting[j] if subset[j] else "I" for j in range(k))
            est.setdefault(pauli, []).append((e, math.sqrt(max(0.0, 1 - e * e) / total)))
    rho = np.zeros((2**k, 2**k), dtype=complex)
    terms = {}
    ident = np.array([[1]], dtype=complex)
    for pauli, vals in est.items():
        e = float(np.mean([v[0] for v in vals]))
        se = float(np.sqrt(sum(v[1] ** 2 for v in vals)) / len(vals))
        terms["".join(pauli)] = {"value": e, "se": se, "settings": len(vals)}
        m = ident
        for j in range(k - 1, -1, -1):
            m = np.kron(m, _PAULI[pauli[j]])
        rho += e * m
    rho += np.eye(2**k) * 1.0
    rho /= 2**k
    w = np.linalg.eigvalsh((rho + rho.conj().T) / 2)
    return {"scope": "hardware-observable: estimated from counts of repeated preparations", "qubits": ks, "settings": 3**k, "shots_per_setting": shots, "pauli_expectations": terms,
            "rho_re": rho.real.tolist(), "rho_im": rho.imag.tolist(), "eigenvalues": [float(x) for x in w], "physical": bool(w.min() > -1e-9),
            "bloch": [terms["X"]["value"], terms["Y"]["value"], terms["Z"]["value"]] if k == 1 else None,
            "note": "A tomography estimate of the state this preparation produces on average over the shots; it is not a look inside any single run. Error shrinks as 1/sqrt(shots)."}


def compare_engines(circuit: Any, *, shots: int = 4000, seed: int = 1, engine: Any = None) -> dict[str, Any]:
    """Simulator versus reference: MENOS (``sdk.engine``) against exact linear algebra (Qiskit ``quantum_info``, the
    reference) and Aer when installed, on the same circuit. Statevector fidelities for a circuit without
    measurements; counts against the exact distribution and engine-to-engine TVD for a measured one. An engine that
    cannot run the circuit says why; no number is approximated."""
    from qiskit.quantum_info import Statevector

    from . import verify

    _prime()
    engine = engine or _sdk_engine()
    qc = load_circuit(circuit)
    rows: dict[str, dict[str, Any]] = {}
    bare = None
    try:
        bare = qc.remove_final_measurements(inplace=False)
        exact_sv = Statevector(bare).data
    except Exception as exc:  # noqa: BLE001
        raise DebugError(f"the reference (exact linear algebra) cannot take this circuit: {str(exc).splitlines()[0][:200]}") from exc
    rows["exact"] = {"engine": "exact linear algebra (Qiskit quantum_info) — the reference", "available": True}
    # statevectors
    sv: dict[str, np.ndarray | None] = {"exact": exact_sv}
    try:
        why = engine.preflight(bare)
        if why:
            rows["menos"] = {"engine": "MENOS", "available": False, "reason": why}
            sv["menos"] = None
        else:
            r = engine.run(bare, statevector=True)
            sv["menos"] = np.array(r["statevector"], dtype=complex)
            rows["menos"] = {"engine": "MENOS", "available": True, "method": r.get("method"), "exact": r.get("exact"), "seconds": r.get("execute_seconds")}
    except Exception as exc:  # noqa: BLE001
        sv["menos"] = None
        rows["menos"] = {"engine": "MENOS", "available": False, "reason": str(exc)[:240]}
    a = _aer_statevector(bare)
    if isinstance(a, np.ndarray):
        sv["aer"], rows["aer"] = a, {"engine": "Aer", "available": True}
    else:
        sv["aer"], rows["aer"] = None, {"engine": "Aer", "available": False, "reason": a}
    for k, v in sv.items():
        if v is not None:
            rows[k]["state_fidelity"] = float(abs(np.vdot(exact_sv, v)) ** 2)
            rows[k]["max_probability_difference"] = float(np.max(np.abs(np.abs(v) ** 2 - np.abs(exact_sv) ** 2)))
    # counts
    counts: dict[str, dict[str, int]] = {}
    expected = None
    if qc.num_clbits:
        try:
            expected = exact_distribution(qc)
        except DebugError as exc:
            rows["exact"]["counts_note"] = str(exc)
        if rows["menos"].get("available"):
            try:
                counts["menos"] = engine.run(qc, shots=shots, seed=seed)["counts"]
            except Exception as exc:  # noqa: BLE001
                rows["menos"]["counts_note"] = str(exc)[:200]
        ac = _aer_counts(qc, shots, seed)
        if isinstance(ac, dict):
            counts["aer"] = ac
        elif "aer" in rows:
            rows["aer"]["counts_note"] = ac
        if expected is not None:
            for k, c in counts.items():
                cmp = verify.compare_counts(c, expected)
                rows[k].update({"counts_tvd_vs_exact": cmp["tvd"], "chi2_passed_99": cmp.get("passed"), "chi2_p_value": cmp.get("p_value")})
    pair = []
    names = list(counts)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            pair.append({"a": names[i], "b": names[j], "tvd": verify.tvd(verify.normalise(counts[names[i]]), verify.normalise(counts[names[j]]))})
    return {"scope": "simulator comparison", "reference": "exact linear algebra", "engines": list(rows.values()), "pairs": pair, "shots": shots, "seed": seed,
            "note": "Different engines draw different random samples, so their counts agree statistically (chi-squared, TVD ~ 1/sqrt(shots)), not exactly. Statevectors must agree to rounding."}


def _aer_counts(qc: Any, shots: int, seed: int) -> dict[str, int] | str:
    r = _aer(qc, "counts", shots, seed)
    return r if isinstance(r, str) else r["counts"]  # type: ignore[no-any-return]
