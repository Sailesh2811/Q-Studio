"""What assertion nodes check, on the exact state of the circuit where they sit.

An assertion node does not change the circuit (it compiles to nothing). The
runner simulates the circuit up to the node exactly and calls
``check_assertion`` on that state. Bitstrings name the asserted qubits in
the listed order, rightmost first (as Qiskit and the canvas print them).

* ``assert_classical`` — the qubits are in one basis state (optionally a
  given ``value``): no superposition left on them.
* ``assert_uniform`` — measuring the qubits gives every outcome with equal
  probability (e.g. after Hadamards); phases are not constrained.
* ``assert_probability`` — P(``bitstring``) compared with ``p`` by ``op``.
* ``assert_expectation`` — ⟨``pauli``⟩ lies in [``low``, ``high``]; the label
  is in Qiskit order (character n−1−q acts on qubit q of the register).
"""

from __future__ import annotations

from typing import Any

from qiskit.quantum_info import SparsePauliOp, Statevector

#: Numerical slack for "exactly" (the state comes from an exact simulation).
TOL = 1e-9


class AssertionFailed(AssertionError):
    pass


def _probabilities(state: Statevector, qubits: list[int]) -> dict[str, float]:
    return {k: float(v) for k, v in state.probabilities_dict(qargs=qubits).items() if v > TOL}


def check_assertion(spec: dict[str, Any], state: Statevector) -> dict[str, Any]:
    """The check's result (``passed``, what was measured, a message); never silent."""
    n = state.num_qubits
    qubits = [int(q) for q in spec.get("qubits") or range(n)]
    if any(q < 0 or q >= n for q in qubits):
        raise ValueError(f"asserted qubits {qubits} are outside the register of {n}")
    check = spec["check"]
    if check == "assert_classical":
        probs = _probabilities(state, qubits)
        top = max(probs, key=probs.get)
        want = spec.get("value")
        passed = probs[top] >= 1 - 1e-7 and (not want or top == want)
        msg = f"qubits {qubits} are in |{top}⟩ with probability {probs[top]:.6f}"
        if not passed:
            msg = (f"qubits {qubits} are not in a single basis state: " + ", ".join(f"|{k}⟩ {v:.4f}" for k, v in sorted(probs.items(), key=lambda kv: -kv[1])[:4])) if probs[top] < 1 - 1e-7 else f"qubits {qubits} are in |{top}⟩, not |{want}⟩"
        return {"passed": bool(passed), "measured": {"state": top, "probability": probs[top]}, "message": msg}
    if check == "assert_uniform":
        probs = state.probabilities(qargs=qubits)
        target = 1 / len(probs)
        worst = float(abs(probs - target).max())
        passed = worst <= 1e-7
        msg = f"all {len(probs)} outcomes on qubits {qubits} have probability {target:.6f}" if passed else f"not uniform on qubits {qubits}: probabilities range {probs.min():.4f}–{probs.max():.4f} (uniform is {target:.4f})"
        return {"passed": bool(passed), "measured": {"max_deviation": worst}, "message": msg}
    if check == "assert_probability":
        bits = str(spec["bitstring"])
        if len(bits) != len(qubits):
            raise ValueError(f"bitstring {bits!r} has {len(bits)} bits for {len(qubits)} qubits")
        prob = _probabilities(state, qubits).get(bits, 0.0)
        op, p = str(spec.get("op", ">")), float(spec["p"])
        passed = {">": prob > p, ">=": prob >= p - TOL, "<": prob < p, "<=": prob <= p + TOL}[op]
        return {"passed": bool(passed), "measured": {"probability": prob}, "message": f"P({bits}) = {prob:.6f}, asserted {op} {p}"}
    if check == "assert_expectation":
        label = str(spec["pauli"])
        if len(label) != len(qubits):
            raise ValueError(f"Pauli label {label!r} has {len(label)} factors for {len(qubits)} qubits")
        value = float(state.expectation_value(SparsePauliOp(label), qargs=qubits).real)
        low, high = float(spec["low"]), float(spec["high"])
        passed = low - TOL <= value <= high + TOL
        return {"passed": bool(passed), "measured": {"expectation": value}, "message": f"⟨{label}⟩ = {value:.6f}, asserted in [{low}, {high}]"}
    raise ValueError(f"unknown assertion {check!r}")
