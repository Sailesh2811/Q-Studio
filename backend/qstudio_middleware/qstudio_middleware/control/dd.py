"""Dynamical decoupling as a Qiskit pass (ledger §2 rows 2, 2a; Viola, Knill, Lloyd, PRL 82, 2417 (1999)).

Builds ``PassManager([ALAPScheduleAnalysis(target=…), PadDynamicalDecoupling(target=…, dd_sequence=…)])``
for a circuit already transpiled to ``target``. On IBM hardware the provider-native option
(``options.dynamical_decoupling``) is the default; this pass is the cross-check, and the way to apply
DD where only a ``Target`` exists.

**Needs timing data.** If the target has no duration for any instruction the circuit uses (or for
the DD gates), the result is ``status="unsupported"`` with reason "unsupported: no timing data".
Durations are never guessed.

Benefit: :data:`~qstudio_middleware.control.capability.BENEFIT_NOT_MEASURED` (PLAN §15, C4). The
simulator's noise model has no coherent or ZZ idle noise, so DD cannot show a gain there; only
correctness (same unitary) is tested.

Overhead: no extra shots or circuits; extra single-qubit gates in idle windows.
"""

from __future__ import annotations

from dataclasses import dataclass

from qiskit.circuit import QuantumCircuit
from qiskit.circuit.library import XGate, YGate
from qiskit.transpiler import PassManager, Target
from qiskit.transpiler.passes import ALAPScheduleAnalysis, PadDynamicalDecoupling

from .capability import BENEFIT_NOT_MEASURED

DD_SEQUENCES = ("XX", "XY4")
UNSUPPORTED_NO_TIMING = "unsupported: no timing data"


@dataclass(frozen=True)
class DDResult:
    status: str  # "applied" | "unsupported"
    reason: str
    circuit: QuantumCircuit | None
    sequence: str
    dd_gates_added: int
    benefit_label: str = BENEFIT_NOT_MEASURED


def _sequence(name: str) -> list:
    if name == "XX":
        return [XGate(), XGate()]
    if name == "XY4":
        return [XGate(), YGate(), XGate(), YGate()]
    raise ValueError(f"unknown DD sequence {name!r} ({', '.join(DD_SEQUENCES)})")


def missing_durations(circuit: QuantumCircuit, target: Target, extra_ops: tuple[str, ...] = ()) -> list[str]:
    """Instructions (``name(qubits)``) the circuit uses, plus ``extra_ops`` on every used qubit,
    that have no duration in ``target``."""
    missing: list[str] = []
    used: set[int] = set()

    def dur(name: str, qargs: tuple[int, ...]) -> float | None:
        if name not in target.operation_names:
            return None
        props = target[name]
        p = props.get(qargs) if props is not None else None
        if p is None and props is not None and None in props:
            p = props[None]
        return None if p is None else p.duration

    for inst in circuit.data:
        name = inst.operation.name
        qargs = tuple(circuit.find_bit(q).index for q in inst.qubits)
        used.update(qargs)
        if name in ("barrier", "delay"):
            continue
        if dur(name, qargs) is None:
            missing.append(f"{name}{qargs}")
    for op in extra_ops:
        for q in sorted(used):
            if dur(op, (q,)) is None:
                missing.append(f"{op}({q},)")
    return list(dict.fromkeys(missing))


def build_dd_pass_manager(target: Target, sequence: str = "XX") -> PassManager:
    """ALAP scheduling then DD padding, both reading durations from ``target``."""
    return PassManager(
        [ALAPScheduleAnalysis(target=target), PadDynamicalDecoupling(target=target, dd_sequence=_sequence(sequence))]
    )


def apply_dd(circuit: QuantumCircuit, target: Target | None, *, sequence: str = "XX") -> DDResult:
    """Pad idle windows of a target-transpiled circuit with a DD sequence, or say why not."""
    seq = _sequence(sequence)
    if target is None:
        return DDResult("unsupported", f"{UNSUPPORTED_NO_TIMING} (no target)", None, sequence, 0)
    if target.num_qubits is None or circuit.num_qubits > target.num_qubits:
        return DDResult("unsupported", "circuit is not transpiled to this target", None, sequence, 0)
    seq_names = tuple(dict.fromkeys(g.name for g in seq))
    missing = missing_durations(circuit, target, seq_names)
    if missing:
        shown = ", ".join(missing[:5]) + (" …" if len(missing) > 5 else "")
        return DDResult("unsupported", f"{UNSUPPORTED_NO_TIMING} for {shown}", None, sequence, 0)
    out = build_dd_pass_manager(target, sequence).run(circuit)
    before = sum(circuit.count_ops().get(n, 0) for n in seq_names)
    after = sum(out.count_ops().get(n, 0) for n in seq_names)
    return DDResult("applied", "padded idle windows (ALAP schedule)", out, sequence, after - before)
