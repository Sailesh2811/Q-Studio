"""Interoperability: reading and writing OpenQASM 2 and 3 (with what each loses), MENOS's own OpenQASM 3
reader, and pytket circuits. Conversions go through the shared circuit model; nothing here keeps a second one.
"""

from __future__ import annotations

import re
from typing import Any

from .circuit import load


class InteropError(ValueError):
    pass


def qasm_version(text: str) -> int:
    m = re.search(r"OPENQASM\s+(\d+)", text or "")
    if not m:
        raise InteropError("no `OPENQASM 2.0;` or `OPENQASM 3.0;` header")
    v = int(m.group(1))
    if v not in (2, 3):
        raise InteropError(f"OpenQASM {v} is not supported (2 and 3 are)")
    return v


def read_qasm(text: str) -> Any:
    """A Qiskit circuit from OpenQASM 2 or 3 text (Qiskit's readers)."""
    from qiskit import qasm2, qasm3

    try:
        if qasm_version(text) == 2:
            return qasm2.loads(text, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
        return qasm3.loads(text)
    except InteropError:
        raise
    except Exception as exc:  # noqa: BLE001 - the reader's message says where
        raise InteropError(f"Qiskit cannot read it: {exc}") from exc


def write_qasm(circuit: Any, version: int) -> tuple[str | None, str | None]:
    """``(text, None)``, or ``(None, why)`` when the circuit cannot be written in that version."""
    from qiskit import qasm2, qasm3

    qc = load(circuit)
    try:
        return (str(qasm2.dumps(qc)) if version == 2 else str(qasm3.dumps(qc))), None
    except Exception as exc:  # noqa: BLE001 - e.g. control flow in OpenQASM 2
        return None, f"{type(exc).__name__}: {exc}"


def menos_reads(text: str) -> str | None:
    """None when MENOS's own OpenQASM 3 reader accepts ``text``, else its reason."""
    import menos

    try:
        menos.from_qasm3(text)
    except Exception as exc:  # noqa: BLE001 - MENOS's UnsupportedFeatureError and parse errors
        return f"{type(exc).__name__}: {exc}"
    return None


def menos_run_qasm3(text: str, *, shots: int = 4000, seed: int | None = 1) -> dict[str, Any]:
    """Counts of OpenQASM 3 text read by MENOS's own reader (not Qiskit's) and run on MENOS."""
    import menos

    from .engine import parse_plan_of

    c = menos.from_qasm3(text)
    o = menos.RunOptions()
    o.shots = int(shots)
    if seed is not None:
        o.seed = int(seed)
    r = menos.run(c, o)
    n = max(1, int(c.num_clbits()))
    return {"counts": {format(int(k, 16), f"0{n}b"): int(v) for k, v in dict(r.counts).items()}, "shots": int(shots), "engine": "menos", "plan": parse_plan_of(r)}


# -- pytket --------------------------------------------------------------------------------------------------

TKET_PASSES = ["FullPeepholeOptimise", "PeepholeOptimise2Q", "CliffordSimp", "RemoveRedundancies", "KAKDecomposition", "SynthesiseTket", "CommuteThroughMultis", "DecomposeBoxes"]


def to_tket(circuit: Any) -> Any:
    from pytket.extensions.qiskit import qiskit_to_tk

    return qiskit_to_tk(load(circuit))


def from_tket(tk: Any) -> Any:
    from pytket.extensions.qiskit import tk_to_qiskit

    return tk_to_qiskit(tk)


def tket_optimise(circuit: Any, passes: list[str]) -> dict[str, Any]:
    """Apply pytket passes in order to a circuit (measurements kept); the result, and its tket JSON."""
    import pytket.passes as P

    unknown = [p for p in passes if p not in TKET_PASSES]
    if unknown:
        raise InteropError(f"unknown pass(es) {unknown}; available: {TKET_PASSES}")
    tk = to_tket(circuit)
    applied = []
    for name in passes:
        changed = getattr(P, name)().apply(tk)
        applied.append({"pass": name, "changed": bool(changed)})
    return {"circuit": from_tket(tk), "applied": applied, "tket_json": tk.to_dict()}
