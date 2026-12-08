"""Phase 2.2 Part C, Tier 1: data encodings (feature maps) for QML models and kernels.

Each is a unitary subroutine with free symbols, like the other feature maps (library/qml.py): features are ``x``;
the IQP embedding's pairwise products ``x_i x_j`` are the symbol ``xp`` (pairs i < j, lexicographic), the Pauli
map's pairwise ``(pi - x_i)(pi - x_j)`` the symbol ``xx``; trainable weights are ``theta``. Models bind them per row
(``qml.feature_bindings``). With the ``features`` parameter set, the node binds them itself to those values, so the
encoded state can be measured on its own.

Bit order is Qiskit's (qubit 0 is the least significant bit); feature i goes to qubit i. PennyLane, the reference
in the checks, numbers wire 0 as the most significant bit.
"""

from __future__ import annotations

import math
from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment, sym
from .core import bind_symbols
from .qml import _entangled_pairs, pairs


def pair_products(x: list[float]) -> list[float]:
    """x_i x_j for every pair i < j (lexicographic): the IQP embedding's ``xp``."""
    return [float(x[i]) * float(x[j]) for i, j in pairs(len(x))]


def zz_phis(x: list[float]) -> list[float]:
    """(pi - x_i)(pi - x_j) for every pair i < j: the Pauli map's ``xx``."""
    return [(math.pi - float(x[i])) * (math.pi - float(x[j])) for i, j in pairs(len(x))]


def iqp_embedding(n: int, repeats: int = 1, pattern: list[list[int]] | None = None) -> Fragment:
    """Havlíček et al.'s IQP-style map, as PennyLane's IQPEmbedding: per repeat, H and RZ(x_i) on every qubit, then
    exp(-i x_i x_j Z_i Z_j / 2) (RZZ(x_i x_j)) for each pair of the pattern (default: every pair)."""
    index = {p: k for k, p in enumerate(pairs(n))}
    use = [tuple(sorted((int(a), int(b)))) for a, b in pattern] if pattern is not None else pairs(n)
    f = Fragment(n)
    for _ in range(repeats):
        for q in range(n):
            f.g("h", q)
            f.g("rz", q, params=[sym("x", q)])
        for i, j in use:
            f.g("rzz", i, j, params=[sym("xp", index[(i, j)])])
    f.symbols["x"] = n
    if n > 1:
        f.symbols["xp"] = len(index)
    return f


def qaoa_embedding(n: int, features: int, layers: int, local_field: str = "ry") -> Fragment:
    """Lloyd et al.'s QAOA-style embedding, as PennyLane's QAOAEmbedding: per layer, RX(x_i) on the feature qubits
    (H on the rest), then trainable RZZ couplings (a ring; one pair for 2 qubits) and local fields; the feature
    layer once more at the end. Weights per layer: 1 (1 qubit), 3 (2 qubits) or 2n, flattened row by row."""
    if not 1 <= features <= n:
        raise ValueError(f"the QAOA embedding takes 1..{n} features on {n} qubits (got {features})")
    if local_field not in ("rx", "ry", "rz"):
        raise ValueError("local_field must be rx, ry or rz")
    width = 1 if n == 1 else 3 if n == 2 else 2 * n
    f = Fragment(n)

    def encode() -> None:
        for q in range(features):
            f.g("rx", q, params=[sym("x", q)])
        for q in range(features, n):
            f.g("h", q)

    for layer in range(layers):
        base = layer * width
        encode()
        if n == 1:
            f.g(local_field, 0, params=[sym("theta", base)])
        elif n == 2:
            f.g("rzz", 0, 1, params=[sym("theta", base)])
            f.g(local_field, 0, params=[sym("theta", base + 1)])
            f.g(local_field, 1, params=[sym("theta", base + 2)])
        else:
            for i in range(n):
                f.g("rzz", i, (i + 1) % n, params=[sym("theta", base + i)])
            for i in range(n):
                f.g(local_field, i, params=[sym("theta", base + n + i)])
    encode()
    f.symbols["x"] = features
    f.symbols["theta"] = layers * width
    return f


def _pauli_term(f: Fragment, qubits: list[int], letters: str, angle: dict[str, Any]) -> None:
    """exp(-i angle/2 P) with P = letters[k] on qubits[k] (angle symbolic): basis change, CX ladder, RZ, undo."""
    for q, p in zip(qubits, letters, strict=True):
        if p == "X":
            f.g("h", q)
        elif p == "Y":
            f.g("sdg", q).g("h", q)
    for a, b in zip(qubits, qubits[1:], strict=False):
        f.g("cx", a, b)
    f.g("rz", qubits[-1], params=[angle])
    for a, b in reversed(list(zip(qubits, qubits[1:], strict=False))):
        f.g("cx", a, b)
    for q, p in zip(qubits, letters, strict=True):
        if p == "X":
            f.g("h", q)
        elif p == "Y":
            f.g("h", q).g("s", q)


def pauli_feature_map(n: int, reps: int = 2, paulis: list[str] | None = None, entanglement: str = "full", alpha: float = 2.0) -> Fragment:
    """Havlíček et al.'s Pauli feature map, as Qiskit's ``pauli_feature_map``: per rep, H on every qubit, then for each
    Pauli word P (one or two letters) on each qubit or pair, exp(-i alpha phi P / 2) with phi = x_i for one qubit and
    (pi - x_i)(pi - x_j) for a pair. A word's last letter acts on the first qubit of the pair (Qiskit's label order).
    ``paulis: ["Z"]`` is the Z feature map; ``["Z", "ZZ"]`` the ZZ feature map."""
    words = [w.upper() for w in (paulis or ["Z", "ZZ"])]
    for w in words:
        if not 1 <= len(w) <= 2 or set(w) - set("XYZ"):
            raise ValueError(f"Pauli words have one or two letters from X, Y, Z (got {w!r})")
    index = {p: k for k, p in enumerate(pairs(n))}
    f = Fragment(n)
    for _ in range(reps):
        for q in range(n):
            f.g("h", q)
        for w in words:
            if len(w) == 1:
                for q in range(n):
                    _pauli_term(f, [q], w, sym("x", q, mul=float(alpha)))
            else:
                for i, j in _entangled_pairs(n, entanglement):
                    _pauli_term(f, [i, j], w[::-1], sym("xx", index[(min(i, j), max(i, j))], mul=float(alpha)))
    f.symbols["x"] = n
    if n > 1 and any(len(w) == 2 for w in words):
        f.symbols["xx"] = len(index)
    return f


def bindings_for(frag: Fragment, x: list[float]) -> dict[str, list[float]]:
    """Every feature symbol of these maps, from one row x."""
    out: dict[str, list[float]] = {"x": [float(v) for v in x]}
    if "xp" in frag.symbols:
        out["xp"] = pair_products(x)
    if "xx" in frag.symbols:
        out["xx"] = zz_phis(x)
    return out


class _Encoding(NodeImpl):
    """A feature map with an ``out`` register (for measuring it alone) and a ``unitary`` output (for model slots)."""

    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        raise NotImplementedError

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params.get("n", 2))
        f = self.build(n, ctx.params)
        binds: dict[str, list[float]] = {}
        values = ctx.params.get("features")
        if values is not None:
            given = [float(v) for v in values]
            if len(given) != f.symbols.get("x", 0):
                raise ValueError(f"features has {len(given)} values; this map encodes {f.symbols.get('x', 0)}")
            binds.update(bindings_for(f, given))
        if "theta" in f.symbols and ctx.params.get("weights") is not None:
            w = [float(v) for v in ctx.params["weights"]]
            if len(w) != f.symbols["theta"]:
                raise ValueError(f"weights has {len(w)} values; this embedding has {f.symbols['theta']}")
            binds["theta"] = w
        return bind_symbols(f, binds) if binds else f


class IQPEmbedding(_Encoding):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return iqp_embedding(n, int(params.get("repeats", 1)), params.get("pattern"))


class QAOAEmbedding(_Encoding):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return qaoa_embedding(n, int(params.get("num_features") or n), int(params.get("layers", 1)), str(params.get("local_field", "ry")))


class PauliFeatureMap(_Encoding):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return pauli_feature_map(n, int(params.get("reps", 2)), params.get("paulis"), str(params.get("entanglement", "full")), float(params.get("alpha", 2.0)))
