"""The Data Loader: classical numbers into a quantum register.

* ``angle`` — one qubit per value, ``ry(value)`` (values are angles in radians);
* ``amplitude`` — the normalised values as the register's amplitudes, exactly
  (state preparation; its depth grows like 2ⁿ);
* ``mps`` — the same amplitudes approximately: ``layers`` staircases of
  two-qubit gates (``qstudio_nodes.mps``). More layers, more depth, higher
  fidelity; smooth data needs few.

``amplitude`` and ``mps`` take up to 2ⁿ values (zero-padded). The loader
prepares from |0…0⟩, so it starts a register and is not a gate.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .. import mps


def values_of(ctx: ExpandContext) -> list[float]:
    data = ctx.inputs.get("data")
    if data is None:
        data = ctx.params.get("data")
    if isinstance(data, dict) and "values" in data:
        data = data["values"]
    if not isinstance(data, list) or not data:
        raise ValueError("the Data Loader needs data: a list of numbers (its data parameter or input)")
    try:
        return [float(x) for x in data]
    except (TypeError, ValueError) as exc:
        raise ValueError("the Data Loader's data must be numbers") from exc


def amplitudes(values: list[float], n: int) -> np.ndarray:
    if len(values) > 2**n:
        raise ValueError(f"{len(values)} values do not fit in the amplitudes of {n} qubits (at most {2**n})")
    vec = np.zeros(2**n)
    vec[: len(values)] = values
    if not np.any(vec):
        raise ValueError("the data is all zeros: it has no amplitudes to load")
    return vec / np.linalg.norm(vec)


def mps_ops(layers: list[list[mps.Gate]]) -> list[dict[str, Any]]:
    """Each two-qubit gate as ≤ 3 CX and single-qubit u gates (Qiskit's KAK decomposition)."""
    from qiskit.circuit.library import CXGate
    from qiskit.synthesis import OneQubitEulerDecomposer, TwoQubitBasisDecomposer

    two = TwoQubitBasisDecomposer(CXGate(), euler_basis="U")
    one = OneQubitEulerDecomposer("U")
    ops: list[dict[str, Any]] = []
    for gates in layers:
        for g in gates:
            qc = _decompose(two, one, g.matrix)
            for inst in qc.data:
                qs = [g.qubits[qc.find_bit(q).index] for q in inst.qubits]
                name = inst.operation.name
                if name == "u":
                    ops.append({"op": "u", "q": qs, "p": [float(p) for p in inst.operation.params]})
                elif name == "cx":
                    ops.append({"op": "cx", "q": qs})
                else:  # pragma: no cover - the decomposers only emit u and cx
                    raise ValueError(f"unexpected gate {name} in the decomposition")
    return ops


def _decompose(two: Any, one: Any, matrix: np.ndarray) -> Any:
    if matrix.shape == (2, 2):
        return one(matrix)
    try:
        return two(matrix)
    except Exception:
        # Qiskit's Weyl decomposition can fail to diagonalise some real matrices;
        # a global phase changes nothing physical and avoids the degenerate case.
        return two(matrix * np.exp(0.37j))


class DataLoader(NodeImpl):
    def validate_params(self, params: dict[str, Any]) -> list[str]:
        kind, n, data = params.get("kind", "mps"), int(params.get("n", 1)), params.get("data")
        if not isinstance(data, list):
            return []  # may come from the data input
        if kind == "angle" and len(data) > n:
            return [f"angle loading uses one qubit per value: {len(data)} values need n = {len(data)}"]
        if kind in ("amplitude", "mps") and len(data) > 2**n:
            return [f"{len(data)} values need n ≥ {math.ceil(math.log2(len(data)))} for {kind} loading"]
        return []

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["out"]
        values = values_of(ctx)
        kind = ctx.params.get("kind", "mps")
        f = Fragment(n)
        if kind == "angle":
            if len(values) > n:
                raise ValueError(f"angle loading uses one qubit per value: {len(values)} values need n = {len(values)}")
            for q, v in enumerate(values):
                f.ops.append({"op": "ry", "q": [q], "p": [v]})
            return f
        amps = amplitudes(values, n)
        if kind == "amplitude":
            f.ops.append({"op": "prep", "q": list(range(n)), "amps": [float(a) for a in amps]})
            return f
        if kind != "mps":
            raise ValueError(f"unknown loading kind {kind!r}; use angle, amplitude or mps")
        layers, _ = mps.prepare(amps, int(ctx.params.get("layers", 2)))
        f.ops.extend(mps_ops(layers))
        return f
