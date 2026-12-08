"""Pauli twirling (optional, off by default; ledger §2 row 8; PLAN §15 "Also decided").

A thin, seeded wrapper over Qiskit 2.5.2's
``pauli_twirl_2q_gates(circuit, twirling_gate=None, seed=None, num_twirls=None, target=None)``.
Each returned circuit implements the same unitary as the input (up to global phase); averaging
results over the twirls turns coherent two-qubit gate errors into Pauli (stochastic) errors.
Wallman and Emerson, PRA 94, 052325 (2016).

Benefit: :data:`~qstudio_middleware.control.capability.BENEFIT_NOT_MEASURED` (PLAN §15, C4). The
simulator's noise model is already Pauli/depolarizing, so twirling cannot show a gain there; only
correctness is tested.

Overhead: ``num_twirls`` circuits instead of one. Studio splits the shot budget across them
(``shots_per_twirl = ceil(shots / num_twirls)``), so total shots grow by at most ``num_twirls − 1``
from rounding; the cost is extra compilation and job submissions, not shots.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from qiskit.circuit import QuantumCircuit, pauli_twirl_2q_gates
from qiskit.transpiler import Target

from .capability import BENEFIT_NOT_MEASURED

TWIRLING_DEFAULT_ENABLED = False
DEFAULT_NUM_TWIRLS = 8
DEFAULT_SEED = 0
TWIRLABLE_DEFAULT = ("cx", "cz", "ecr", "iswap")


@dataclass(frozen=True)
class TwirlConfig:
    enabled: bool = TWIRLING_DEFAULT_ENABLED
    num_twirls: int = DEFAULT_NUM_TWIRLS
    seed: int = DEFAULT_SEED


@dataclass(frozen=True)
class TwirlResult:
    circuits: tuple[QuantumCircuit, ...]
    num_twirls: int
    seed: int
    twirled_gate_count: int  # 2q gates per circuit that were dressed
    shots_requested: int
    shots_per_twirl: int
    total_shots: int
    circuit_overhead: int  # circuits submitted instead of one
    benefit_label: str = BENEFIT_NOT_MEASURED
    note: str = ""


def twirl(
    circuit: QuantumCircuit,
    *,
    num_twirls: int = DEFAULT_NUM_TWIRLS,
    seed: int = DEFAULT_SEED,
    shots: int = 4000,
    target: Target | None = None,
    twirling_gate: str | list[str] | None = None,
) -> TwirlResult:
    """Return ``num_twirls`` seeded twirled copies of ``circuit`` and the overhead."""
    if num_twirls < 1:
        raise ValueError("num_twirls must be ≥ 1")
    if shots < 1:
        raise ValueError("shots must be ≥ 1")
    names = (
        set(TWIRLABLE_DEFAULT)
        if twirling_gate is None
        else {twirling_gate} if isinstance(twirling_gate, str) else set(twirling_gate)
    )
    count = sum(1 for inst in circuit.data if inst.operation.name in names)
    if count == 0:
        return TwirlResult(
            (circuit.copy(),), 1, seed, 0, shots, shots, shots, 1,
            note="no two-qubit gates to twirl; the circuit is returned unchanged",
        )
    out = pauli_twirl_2q_gates(circuit, twirling_gate=twirling_gate, seed=seed, num_twirls=num_twirls, target=target)
    circuits = tuple(out) if isinstance(out, list) else (out,)
    per = math.ceil(shots / len(circuits))
    return TwirlResult(circuits, len(circuits), seed, count, shots, per, per * len(circuits), len(circuits))


def maybe_twirl(config: TwirlConfig, circuit: QuantumCircuit, shots: int, target: Target | None = None) -> TwirlResult | None:
    """Twirl only when enabled (off by default); ``None`` means "not applied"."""
    if not config.enabled:
        return None
    return twirl(circuit, num_twirls=config.num_twirls, seed=config.seed, shots=shots, target=target)
