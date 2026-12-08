"""Resource estimates from SDK-neutral fragments.

Everything here is computed from the circuit as the node produces it, before
an SDK transpiles it into a target's basis. Qubit counts are exact; depth and
gate counts are *logical* (a multi-controlled gate counts once), so they are
reported with ``exact: False`` and shown with "~". The pre-run preview (M3)
adds the transpiled numbers for a chosen backend.
"""

from __future__ import annotations

from typing import Any

from .fragment import Fragment

#: Walking stops after this many gate applications (deep powers of large
#: subroutines); the estimate then says it is a lower bound.
MAX_OPS = 2_000_000


class _Walk:
    def __init__(self, num_qubits: int) -> None:
        self.level = [0] * num_qubits
        self.counts: dict[str, int] = {}
        self.multi = 0
        self.ops = 0
        self.truncated = False
        self.measured = False

    def apply(self, name: str, qubits: list[int]) -> None:
        if self.ops >= MAX_OPS:
            self.truncated = True
            return
        self.ops += 1
        self.counts[name] = self.counts.get(name, 0) + 1
        if len(qubits) >= 2:
            self.multi += 1
        if qubits:
            depth = max(self.level[q] for q in qubits) + 1
            for q in qubits:
                self.level[q] = depth

    def walk(self, frag: Fragment, ops: list[dict[str, Any]], qmap: list[int], controls: list[int]) -> None:
        for op in ops:
            if self.truncated:
                return
            name = str(op.get("op"))
            qs = [qmap[i] for i in op.get("q", [])]
            if name == "barrier":
                continue
            if name == "call":
                sub = frag.subs[str(op["sub"])]
                c = int(op.get("ctrl", 0))
                times = max(1, int(op.get("pow", 1)))
                for _ in range(times):
                    self.walk(sub, sub.ops, qs[c:], [*controls, *qs[:c]])
                continue
            if name == "if":
                self.walk(frag, list(op.get("body", [])), qmap, controls)
                continue
            if name == "measure":
                self.measured = True
                for q in qs:
                    self.apply("measure", [q])
                continue
            label = f"c{len(controls)}-{name}" if controls else name
            self.apply(label, [*controls, *qs])


def estimate_fragment(frag: Fragment) -> dict[str, Any]:
    """``{qubits, depth, two_qubit_gates, gate_counts, measured, unitary, exact}``."""
    w = _Walk(frag.num_qubits)
    w.walk(frag, frag.ops, list(range(frag.num_qubits)), [])
    out: dict[str, Any] = {
        "qubits": frag.num_qubits,
        "depth": max(w.level, default=0),
        "two_qubit_gates": w.multi,
        "gate_counts": dict(sorted(w.counts.items())),
        "measured": w.measured,
        "unitary": frag.is_unitary(),
        "exact": False,
    }
    if w.truncated:
        out["truncated"] = True
    return out
