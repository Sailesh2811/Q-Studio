"""Approximate compiles: fewer gates for a known, measured fidelity cost.

``options.extra["approximate"]`` asks for one, before the chosen compiler maps
the circuit to the target (exactly, as any compile):

* ``{"method": "mps", "fidelity": 0.99, "max_layers": 12}`` — MPS
  resynthesis: the circuit's output state from |0…0⟩ is rebuilt by the fewest
  staircase layers of two-qubit gates that reach ``fidelity``
  (``qstudio_nodes.mps``), then measured as the original was;
* ``{"method": "qiskit", "degree": 0.99}`` — Qiskit's synthesis with
  ``approximation_degree`` (1 = exact), at optimization level 3.

Either is valid only for a stage whose input is |0…0⟩ and whose
measurements, if any, are at the end, which is every stage the runner
compiles. The fidelity cost is measured afterwards on MENOS
(``qstudio_exec.runner.compile_check``), never assumed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from .base import CompileError

if TYPE_CHECKING:
    from qiskit import QuantumCircuit

#: MPS resynthesis needs the exact output state (2ⁿ amplitudes).
MPS_MAX_QUBITS = 20
_NON_UNITARY = {"reset", "if_else", "while_loop", "for_loop", "switch_case", "box"}


def spec_of(extra: dict[str, Any]) -> dict[str, Any] | None:
    spec = extra.get("approximate")
    if spec is None:
        return None
    if not isinstance(spec, dict) or spec.get("method") not in ("mps", "qiskit"):
        raise CompileError('approximate: give {"method": "mps", "fidelity": …} or {"method": "qiskit", "degree": …}')
    if spec["method"] == "mps":
        f = float(spec.get("fidelity", 0.99))
        if not 0.5 <= f <= 1.0:
            raise CompileError("approximate: fidelity must be between 0.5 and 1")
        return {"method": "mps", "fidelity": f, "max_layers": int(spec.get("max_layers", 12))}
    d = float(spec.get("degree", 0.99))
    if not 0.0 <= d <= 1.0:
        raise CompileError("approximate: degree must be between 0 and 1")
    out = {"method": "qiskit", "degree": d}
    if spec.get("fidelity") is not None:
        out["min_fidelity"] = float(spec["fidelity"])  # refuse a result below it
    return out


def approximate(circuit: QuantumCircuit, spec: dict[str, Any]) -> tuple[QuantumCircuit, dict[str, Any]]:
    """The approximate circuit (on the same qubits and bits) and what was done."""
    if circuit.parameters:
        raise CompileError("an approximate compile needs every parameter bound")
    if any(inst.operation.name in _NON_UNITARY for inst in circuit.data):
        raise CompileError("an approximate compile needs a circuit without resets or branches")
    body = circuit.remove_final_measurements(inplace=False)
    if any(inst.operation.name == "measure" for inst in body.data):
        raise CompileError("an approximate compile needs measurements at the end only")
    measures = [inst for inst in circuit.data if inst.operation.name == "measure"]
    if spec["method"] == "qiskit":
        from qiskit import transpile

        approx = transpile(body, basis_gates=["u", "cx"], optimization_level=3, approximation_degree=spec["degree"], seed_transpiler=1)
        info = {"method": "qiskit", "degree": spec["degree"], **({"min_fidelity": spec["min_fidelity"]} if "min_fidelity" in spec else {})}
    else:
        from qiskit.circuit.library import UnitaryGate
        from qiskit.quantum_info import Statevector

        from qstudio_nodes import mps

        n = body.num_qubits
        if n > MPS_MAX_QUBITS:
            raise CompileError(f"MPS resynthesis needs the exact output state: at most {MPS_MAX_QUBITS} qubits, this stage has {n}")
        state = np.asarray(Statevector(body).data)
        layers, predicted = mps.layers_for(state, spec["fidelity"], spec["max_layers"])
        from qiskit import QuantumCircuit

        approx = QuantumCircuit(*body.qregs)
        for gates in layers:
            for g in gates:
                approx.append(UnitaryGate(g.matrix, check_input=False), [body.qubits[q] for q in g.qubits])
        # Into u and CX here, exactly (~1e-13): with cp in a target's basis, Qiskit 2.5.2
        # synthesises two-qubit unitaries with an XX decomposer that is off by ~2e-5.
        from qiskit import transpile

        approx = transpile(approx, basis_gates=["u", "cx"], optimization_level=0)
        info = {"method": "mps", "target_fidelity": spec["fidelity"], "layers": len(layers), "predicted_fidelity": predicted}
    out = circuit.copy_empty_like()
    out.compose(approx, qubits=list(range(circuit.num_qubits)), inplace=True)
    for inst in measures:
        out.append(inst.operation, inst.qubits, inst.clbits)
    return out, info
