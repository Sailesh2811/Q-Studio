"""SDK-neutral circuit fragments.

A node's ``expand`` produces a :class:`Fragment`: a list of gate operations on
*local* qubit indices (0..n-1). Compilers map local indices onto the stage's
allocated qubits and lower each op to their SDK. Ops are plain JSON-compatible
dicts so fragments can be stored, hashed and shipped between stages.

Op forms::

    {"op": "h", "q": [0]}
    {"op": "rx", "q": [1], "p": [0.5]}
    {"op": "ry", "q": [1], "p": [{"sym": "theta", "i": 3, "mul": 1.0, "add": 0.0}]}
    {"op": "mcx", "q": [0, 1, 2, 3]}             # last qubit is the target
    {"op": "call", "sub": "oracle", "q": [...], "ctrl": 0, "inv": False, "pow": 1}
        # q lists the ``ctrl`` control qubits first, then the subroutine's qubits.
    {"op": "measure", "q": [0, 1], "c": "m"}     # creg name, next free bits in order
    {"op": "measure", "q": [2], "c": "m", "b": [0]}  # explicit bit positions
    {"op": "barrier", "q": [0, 1]}
    {"op": "prep", "q": [0, 1], "amps": [...]}  # state preparation (normalised)
    {"op": "if", "c": "m", "value": 1, "body": [ops]}   # classically controlled block
        # optional "bit": i conditions on one bit of the register; "c_global": True
        # means "c" already names a stage-level register (in-circuit feed-forward)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Param = float | dict[str, Any]

#: Gate name -> (num_qubits or None for variadic, num_params)
GATES: dict[str, tuple[int | None, int]] = {
    "id": (1, 0),
    "h": (1, 0),
    "x": (1, 0),
    "y": (1, 0),
    "z": (1, 0),
    "s": (1, 0),
    "sdg": (1, 0),
    "t": (1, 0),
    "tdg": (1, 0),
    "sx": (1, 0),
    "rx": (1, 1),
    "ry": (1, 1),
    "rz": (1, 1),
    "p": (1, 1),
    "u": (1, 3),
    "cx": (2, 0),
    "cy": (2, 0),
    "cz": (2, 0),
    "ch": (2, 0),
    "cp": (2, 1),
    "crx": (2, 1),
    "cry": (2, 1),
    "crz": (2, 1),
    "rzz": (2, 1),
    "swap": (2, 0),
    "cswap": (3, 0),
    "ccx": (3, 0),
    "ccz": (3, 0),
    "mcx": (None, 0),
    "mcz": (None, 0),
    "mcp": (None, 1),
}

STRUCTURAL = {"call", "measure", "barrier", "reset", "prep", "if"}

#: Ops that make a circuit non-unitary: measurement, reset, state preparation
#: (which resets its qubits) and classically controlled blocks.
NON_UNITARY = {"measure", "reset", "prep", "if"}

#: Invocation modifiers and their identity values.
MODIFIER_DEFAULTS: dict[str, Any] = {"ctrl": 0, "inv": False, "power": 1, "repeat": 1}


def sym(name: str, i: int = 0, mul: float = 1.0, add: float = 0.0) -> dict[str, Any]:
    """An affine reference to a symbolic parameter: ``mul * name[i] + add``."""
    return {"sym": name, "i": i, "mul": mul, "add": add}


@dataclass
class Fragment:
    num_qubits: int
    ops: list[dict[str, Any]] = field(default_factory=list)
    #: Symbol name -> length (e.g. {"theta": 8}); unbound until execution.
    symbols: dict[str, int] = field(default_factory=dict)
    #: Classical registers declared by measure ops: name -> size.
    cregs: dict[str, int] = field(default_factory=dict)
    #: Named subroutines referenced by ``call`` ops (local to this fragment).
    subs: dict[str, Fragment] = field(default_factory=dict)

    # -- builder helpers ----------------------------------------------------------
    def g(self, name: str, *qubits: int, params: list[Param] | None = None) -> Fragment:
        op: dict[str, Any] = {"op": name, "q": list(qubits)}
        if params:
            op["p"] = list(params)
        self.ops.append(op)
        return self

    def call(
        self,
        sub: str,
        qubits: list[int],
        *,
        ctrl: int = 0,
        inv: bool = False,
        pow: int = 1,
    ) -> Fragment:
        self.ops.append(
            {"op": "call", "sub": sub, "q": list(qubits), "ctrl": ctrl, "inv": inv, "pow": pow}
        )
        return self

    def measure(self, qubits: list[int], creg: str) -> Fragment:
        self.cregs[creg] = self.cregs.get(creg, 0) + len(qubits)
        self.ops.append({"op": "measure", "q": list(qubits), "c": creg})
        return self

    def barrier(self, qubits: list[int] | None = None) -> Fragment:
        self.ops.append({"op": "barrier", "q": list(qubits if qubits is not None else range(self.num_qubits))})
        return self

    # -- (de)serialisation ------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"num_qubits": self.num_qubits, "ops": self.ops}
        if self.symbols:
            out["symbols"] = dict(sorted(self.symbols.items()))
        if self.cregs:
            out["cregs"] = dict(sorted(self.cregs.items()))
        if self.subs:
            out["subs"] = {k: v.to_json() for k, v in sorted(self.subs.items())}
        return out

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Fragment:
        return cls(
            num_qubits=int(d["num_qubits"]),
            ops=list(d.get("ops", [])),
            symbols=dict(d.get("symbols", {})),
            cregs=dict(d.get("cregs", {})),
            subs={k: cls.from_json(v) for k, v in d.get("subs", {}).items()},
        )

    # -- analysis ---------------------------------------------------------------
    def validate(self) -> list[str]:
        """Structural sanity check; returns a list of problems."""
        errors: list[str] = []
        for i, op in enumerate(self.ops):
            name = op.get("op")
            qs = op.get("q", [])
            if any((not isinstance(q, int)) or q < 0 or q >= self.num_qubits for q in qs):
                errors.append(f"op {i} ({name}): qubit index out of range 0..{self.num_qubits - 1}")
            if len(set(qs)) != len(qs):
                errors.append(f"op {i} ({name}): repeated qubit")
            if name in STRUCTURAL:
                if name == "call" and op.get("sub") not in self.subs:
                    errors.append(f"op {i}: unknown subroutine {op.get('sub')!r}")
                if name == "if":
                    if not op.get("c_global") and op.get("c") not in self.cregs:
                        errors.append(f"op {i} (if): unknown classical register {op.get('c')!r}")
                    if not isinstance(op.get("value"), int) or op["value"] < 0:
                        errors.append(f"op {i} (if): value must be a non-negative integer")
                    body = Fragment(self.num_qubits, list(op.get("body", [])), dict(self.symbols), dict(self.cregs), self.subs)
                    errors.extend(f"op {i} (if) body: {e}" for e in body.validate() if "unknown classical register" not in e)
                    if any(b.get("op") in ("measure", "if") for b in op.get("body", [])):
                        errors.append(f"op {i} (if): body may not measure or nest conditions")
                continue
            if name not in GATES:
                errors.append(f"op {i}: unsupported gate {name!r}")
                continue
            nq, npar = GATES[name]
            if nq is not None and len(qs) != nq:
                errors.append(f"op {i} ({name}): expects {nq} qubits, got {len(qs)}")
            if nq is None and len(qs) < 2:
                errors.append(f"op {i} ({name}): needs at least 2 qubits")
            if len(op.get("p", [])) != npar:
                errors.append(f"op {i} ({name}): expects {npar} params")
        for name, sub in self.subs.items():
            errors.extend(f"sub {name}: {e}" for e in sub.validate())
        return errors

    def non_unitary_ops(self) -> list[str]:
        """Names of the ops (here or in called subroutines) that break unitarity."""
        found: list[str] = []
        for op in self.ops:
            if not isinstance(op, dict):
                continue
            name = op.get("op")
            if name in NON_UNITARY and name not in found:
                found.append(str(name))
            elif name == "call" and op.get("sub") in self.subs:
                for inner in self.subs[op["sub"]].non_unitary_ops():
                    if inner not in found:
                        found.append(inner)
        return found

    def is_unitary(self) -> bool:
        """True when the fragment is a pure gate sequence (no measure/reset/prep/if)."""
        return not self.non_unitary_ops()

    def gate_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for op in self.ops:
            counts[op["op"]] = counts.get(op["op"], 0) + 1
        return dict(sorted(counts.items()))


def normal_modifiers(mods: dict[str, Any] | None) -> dict[str, Any]:
    """Validated modifiers with identity values dropped (so they hash the same)."""
    out: dict[str, Any] = {}
    for key, value in (mods or {}).items():
        if key not in MODIFIER_DEFAULTS:
            raise ValueError(f"unknown modifier {key!r} (expected ctrl, inv, power or repeat)")
        if key == "inv":
            if not isinstance(value, bool):
                raise ValueError("inv must be true or false")
        elif not isinstance(value, int) or isinstance(value, bool) or value < (0 if key == "ctrl" else 1):
            low = 0 if key == "ctrl" else 1
            raise ValueError(f"{key} must be an integer >= {low}")
        if value != MODIFIER_DEFAULTS[key]:
            out[key] = value
    return dict(sorted(out.items()))


def apply_modifiers(frag: Fragment, mods: dict[str, Any] | None) -> Fragment:
    """``frag`` as a gate with ``controlled(k)``, ``inverse``, ``power(p)``, ``repeat(r)``.

    The result has ``ctrl`` extra qubits first (the controls), then the
    original qubits. ``power`` and ``repeat`` both apply the gate that many
    times; ``repeat`` is kept separate because it is a structural repetition
    (each copy is controlled), while ``power`` is part of the gate itself.
    Only a unitary fragment can be modified.
    """
    m = normal_modifiers(mods)
    if not m:
        return frag
    if not frag.is_unitary():
        raise ValueError("modifiers need a unitary circuit; this one contains " + ", ".join(frag.non_unitary_ops()))
    ctrl = int(m.get("ctrl", 0))
    out = Fragment(frag.num_qubits + ctrl, symbols=dict(frag.symbols), subs={"g": frag})
    for _ in range(int(m.get("repeat", 1))):
        out.call("g", list(range(frag.num_qubits + ctrl)), ctrl=ctrl, inv=bool(m.get("inv", False)), pow=int(m.get("power", 1)))
    return out


def inverse(frag: Fragment) -> Fragment:
    return apply_modifiers(frag, {"inv": True})


def controlled(frag: Fragment, k: int = 1) -> Fragment:
    return apply_modifiers(frag, {"ctrl": k})
