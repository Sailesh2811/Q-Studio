"""Error-aware layout cost and candidate selection (PLAN §7.1; ledger §2 row 3).

Cost of a routed circuit on a ``Target`` (Studio's own formula; every term is reported):

    cost = Σ_{measured physical q} ε_measure(q)
         + Σ_{2q gates g (not routing SWAPs)} ε_2q(edge(g))
         + Σ_{routing SWAPs s} SWAP_GATE_FACTOR × ε_2q(edge(s))

``ε_2q(edge)`` is the smallest error among the target's two-qubit operations on that pair, in either
direction (a reversed CX costs only extra single-qubit gates). A SWAP is counted as
``SWAP_GATE_FACTOR = 3`` two-qubit gates, since that is how it is decomposed. The cost is
evaluated on the circuit after layout and routing and before basis translation and optimisation
(where SWAPs are still visible); single-qubit gate errors and idle decoherence are not included
(they belong to the S6 predictor). A missing error rate is never guessed: the term is reported
as missing and the candidate is not ranked.

Candidates (each with a fixed seed):

* ``sabre``: Qiskit's preset layout and routing with ``layout_method="sabre"`` (noise-unaware);
* ``sabre+vf2post``: the same, then ``VF2PostLayout`` (re-places the routed circuit on the
  lowest-error isomorphic qubits, scored from the Target) and ``ApplyLayout``;
* ``default``: Qiskit's preset default layout stage (VF2Layout first, SABRE fallback).

:func:`choose_layout` evaluates all, picks the lowest complete cost, and finishes the winner with the
preset translation and optimisation stages.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from qiskit.circuit import QuantumCircuit
from qiskit.transpiler import PassManager, StagedPassManager, Target, generate_preset_pass_manager
from qiskit.transpiler.passes import ApplyLayout, VF2PostLayout
from qiskit.passmanager.flow_controllers import ConditionalController

SWAP_GATE_FACTOR = 3
CANDIDATES = ("sabre", "sabre+vf2post", "default")


@dataclass(frozen=True)
class LayoutCost:
    readout: float
    two_qubit: float
    routing: float
    total: float
    swap_count: int
    two_qubit_count: int
    measured_physical_qubits: tuple[int, ...]
    missing: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing


def edge_error(target: Target, a: int, b: int) -> float | None:
    """Smallest two-qubit error on (a, b) or (b, a) among the target's 2q operations; ``None`` if none."""
    best: float | None = None
    for name in target.operation_names:
        props = target[name]
        if props is None:
            continue
        for qargs in ((a, b), (b, a)):
            p = props.get(qargs)
            if p is not None and p.error is not None:
                best = p.error if best is None else min(best, p.error)
    return best


def _measure_error(target: Target, q: int) -> float | None:
    if "measure" not in target.operation_names:
        return None
    p = target["measure"].get((q,))
    return None if p is None else p.error


def layout_cost(routed: QuantumCircuit, target: Target) -> LayoutCost:
    """Cost terms of a routed (physical, SWAPs still present) circuit; see the module docstring."""
    readout = two = routing = 0.0
    swaps = twoq = 0
    measured: set[int] = set()
    missing: list[str] = []
    for inst in routed.data:
        name = inst.operation.name
        qs = [routed.find_bit(q).index for q in inst.qubits]
        if name == "measure":
            measured.add(qs[0])
        elif len(qs) == 2 and name not in ("barrier",):
            e = edge_error(target, qs[0], qs[1])
            if e is None:
                missing.append(f"2q error on ({qs[0]}, {qs[1]})")
                continue
            if name == "swap":
                swaps += 1
                routing += SWAP_GATE_FACTOR * e
            else:
                twoq += 1
                two += e
    for q in sorted(measured):
        e = _measure_error(target, q)
        if e is None:
            missing.append(f"measure error on {q}")
        else:
            readout += e
    total = readout + two + routing if not missing else math.nan
    return LayoutCost(readout, two, routing, total, swaps, twoq, tuple(sorted(measured)), tuple(dict.fromkeys(missing)))


@dataclass(frozen=True)
class LayoutCandidate:
    name: str
    cost: LayoutCost
    initial_layout: tuple[int, ...]  # physical qubit of each virtual qubit
    routed: QuantumCircuit = field(repr=False)


@dataclass(frozen=True)
class LayoutChoice:
    chosen: LayoutCandidate
    candidates: tuple[LayoutCandidate, ...]
    circuit: QuantumCircuit = field(repr=False)  # the winner, translated and optimised

    def table(self) -> list[dict[str, object]]:
        """Every term for every candidate (for the UI comparison table)."""
        return [
            {
                "candidate": c.name,
                "chosen": c is self.chosen,
                "physical_qubits": c.initial_layout,
                "measured_physical_qubits": c.cost.measured_physical_qubits,
                "readout": c.cost.readout,
                "two_qubit": c.cost.two_qubit,
                "routing": c.cost.routing,
                "swaps": c.cost.swap_count,
                "two_qubit_gates": c.cost.two_qubit_count,
                "total": c.cost.total,
                "missing": c.cost.missing,
            }
            for c in self.candidates
        ]


def _route(circuit: QuantumCircuit, target: Target, candidate: str, level: int, seed: int) -> QuantumCircuit:
    layout_method = None if candidate == "default" else "sabre"
    full = generate_preset_pass_manager(
        level, target=target, layout_method=layout_method, routing_method="sabre", seed_transpiler=seed
    )
    post = None
    if candidate == "sabre+vf2post":
        post = PassManager(
            [
                VF2PostLayout(target=target, seed=seed, strict_direction=False),
                ConditionalController(ApplyLayout(), condition=lambda ps: ps.get("post_layout") is not None),
            ]
        )
    elif candidate not in CANDIDATES:
        raise ValueError(f"unknown layout candidate {candidate!r} ({', '.join(CANDIDATES)})")
    staged = StagedPassManager(
        stages=["init", "layout", "routing"], init=full.init, layout=full.layout, routing=full.routing, post_routing=post
    )
    return staged.run(circuit)


def _initial_layout(routed: QuantumCircuit, num_virtual: int) -> tuple[int, ...]:
    lay = routed.layout
    if lay is None:
        return tuple(range(num_virtual))
    return tuple(lay.initial_index_layout(filter_ancillas=True))[:num_virtual]


def choose_layout(
    circuit: QuantumCircuit,
    target: Target,
    *,
    candidates: Sequence[str] = CANDIDATES,
    optimization_level: int = 3,
    seed: int = 0,
) -> LayoutChoice:
    """Route ``circuit`` with each candidate, score each with :func:`layout_cost`, keep the lowest
    complete cost (ties: first in ``candidates``), then translate and optimise the winner."""
    if not candidates:
        raise ValueError("no layout candidates")
    evaluated = []
    for name in candidates:
        routed = _route(circuit, target, name, optimization_level, seed)
        evaluated.append(LayoutCandidate(name, layout_cost(routed, target), _initial_layout(routed, circuit.num_qubits), routed))
    complete = [c for c in evaluated if c.cost.complete]
    if not complete:
        raise ValueError("no candidate could be costed: " + "; ".join(evaluated[0].cost.missing))
    best = min(complete, key=lambda c: c.cost.total)
    final = generate_preset_pass_manager(
        optimization_level,
        target=target,
        initial_layout=list(best.initial_layout),
        routing_method="sabre",
        seed_transpiler=seed,
    ).run(circuit)
    return LayoutChoice(best, tuple(evaluated), final)
