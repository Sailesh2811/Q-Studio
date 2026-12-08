"""Step-through debugger: the state after each node of one circuit.

The stage is assembled as for a run, then simulated once per node boundary
(the ops of every node up to and including that one) on Aer's statevector
method. If the stage is built from earlier stages' results, those stages run
first, so the debugger sees the same circuit the run would.

Mid-circuit measurements collapse the state: with one fixed seed every prefix
draws the same outcomes, so the steps follow one consistent branch, and the
step says so. Limited to ``MAX_QUBITS`` (2^20 amplitudes).
"""

from __future__ import annotations

from typing import Any

from qiskit_aer import AerSimulator

from qstudio_build import IRDocument
from qstudio_compile import CompileOptions, compile_circuit
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_exec import RunConfig, Runner
from qstudio_exec.aer import bind
from qstudio_nodes import Fragment
from qstudio_nodes.assemble import StageAssembler

MAX_QUBITS = 20
#: Basis states listed per step (the rest is summed).
TOP = 32
#: Amplitudes (complex) are included for registers up to this width.
AMPLITUDE_QUBITS = 5


class DebugError(ValueError):
    pass


def _state_after(prefix: Fragment, bindings: dict[str, list[float]], seed: int) -> list[complex]:
    qc, _ = fragment_to_circuit(prefix)
    qc = bind(qc, bindings)
    sim = AerSimulator(method="statevector", seed_simulator=seed)
    tqc = compile_circuit(qc, CompileOptions(optimization_level=0, seed=seed, backend=sim)).circuit
    tqc.save_statevector()
    return list(sim.run(tqc, shots=1).result().get_statevector(0).data)


def _summary(state: list[complex], n: int) -> dict[str, Any]:
    probs = [(i, abs(a) ** 2) for i, a in enumerate(state)]
    probs = [(i, p) for i, p in probs if p > 1e-10]
    probs.sort(key=lambda x: (-x[1], x[0]))
    top = probs[:TOP]
    out: dict[str, Any] = {
        "probabilities": [{"state": format(i, f"0{n}b"), "p": round(p, 8)} for i, p in top],
        "rest": round(sum(p for _, p in probs[TOP:]), 8),
        "support": len(probs),
    }
    if n <= AMPLITUDE_QUBITS:
        out["amplitudes"] = [{"state": format(i, f"0{n}b"), "re": round(a.real, 8), "im": round(a.imag, 8)} for i, a in enumerate(state)]
    return out


def debug_stage(ir: IRDocument, stage_id: str | None = None, config: RunConfig | None = None, seed: int = 1234) -> dict[str, Any]:
    quantum = [s for s in ir.stages if s["engine"] == "quantum"]
    if not quantum:
        raise DebugError("This graph has no circuit to step through (only training or classical stages).")
    stage = next((s for s in quantum if s["id"] == stage_id), None) if stage_id else quantum[0]
    if stage is None:
        raise DebugError(f"Stage {stage_id!r} is not a circuit stage.")
    n = int(stage["num_qubits"])
    if n > MAX_QUBITS:
        raise DebugError(f"Stage {stage['id']} has {n} qubits; the debugger shows states up to {MAX_QUBITS} qubits.")

    runner = Runner(ir, config or RunConfig(backends=["aer_statevector", "aer_shots"]))
    ran_before: list[str] = []
    if any(not i.get("dynamic") for i in stage["inputs"]) or any("bound" in ir.data["nodes"][p].get("operands", {}).get(slot, {}) for p in stage["nodes"] for slot in ir.data["nodes"][p].get("operands", {})):
        result = runner.run(stop_before=stage["id"])
        ran_before = [s["id"] for s in result["stages"]]

    assembled = StageAssembler(ir.data).assemble(stage, runner.values)
    frag = assembled.fragment
    bindings = runner._bindings(stage, assembled)
    missing = [s for s in frag.symbols if s not in bindings]
    if missing:
        raise DebugError(f"Parameters {', '.join(missing)} have no values; connect them or set bindings before debugging.")

    nodes = ir.data["nodes"]
    steps: list[dict[str, Any]] = [{"node": None, "label": "start", "qubits": [], **_summary([1.0 + 0j] + [0j] * (2**n - 1), n)}]
    collapsed = False
    for path, start, end in assembled.spans:
        ops = frag.ops[start:end]
        measured = any(op["op"] == "measure" for op in ops)
        prefix = Fragment(n, ops=frag.ops[:end], symbols=dict(frag.symbols), cregs=dict(frag.cregs), subs=dict(frag.subs))
        state = _state_after(prefix, bindings, seed)
        collapsed = collapsed or measured
        step: dict[str, Any] = {
            "node": path,
            "label": nodes[path]["type"],
            "node_type": nodes[path].get("node_type"),
            "qubits": stage["layout"][path],
            "ops": len(ops),
            **_summary(state, n),
        }
        if measured:
            step["note"] = "Measured here: the state collapses to one outcome (one seeded branch)."
        elif collapsed:
            step["note"] = "After a measurement: this follows the same seeded branch."
        steps.append(step)
    return {
        "ir_hash": ir.content_hash,
        "stage": stage["id"],
        "stages": [s["id"] for s in quantum],
        "qubits": n,
        "seed": seed,
        "ran_before": ran_before,
        "steps": steps,
    }
