"""Structural nodes: circuit blocks, measurement, state preparation, sinks."""

from __future__ import annotations

import math
from typing import Any

from ..base import ExpandContext, NodeImpl, NodeType
from ..fragment import Fragment
from ..ports import Kind, PortSpec


class CircuitBlock(NodeImpl):
    """A user-authored circuit (micro composer, or imported QASM 3 / SDK code).

    params: ``num_qubits``, ``ops`` (fragment ops), ``symbols`` (name -> length),
    optional ``cregs`` (name -> size, when measurements use explicit bits),
    optional ``bindings`` (symbol name -> list of values) for unbound symbols
    when the block runs wired rather than trained, optional ``promoted``
    (name, docs, tags) once it is promoted to a reusable Subroutine.

    Unitarity is detected from the ops: a block that measures, resets,
    prepares a state or contains a classically controlled op is not a gate,
    so it has no ``unitary`` output and cannot be modified or promoted.
    """

    def ports(self, params: dict[str, Any]) -> tuple[list[PortSpec], list[PortSpec]]:
        ins, outs = super().ports(params)
        if not self.is_unitary(params):
            outs = [p for p in outs if p.kind is not Kind.UNITARY]
        for name, size in sorted(params.get("symbols", {}).items()):
            ins.append(PortSpec(name, Kind.PARAMS, arity=int(size), label=f"{name} (θ)", optional=True))
        # A block that measures internally reports its results on a Counts port.
        # With several classical registers the value holds per-register marginals
        # keyed "<creg>:<bits>"; joint (correlated) counts are not yet exposed.
        if any(op.get("op") == "measure" for op in params.get("ops", [])):
            outs.append(PortSpec("counts", Kind.COUNTS))
        return ins, outs

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        frag = self.fragment(params)
        problems = frag.validate()
        if params.get("promoted") and not frag.is_unitary():
            problems.append(
                "only a unitary block can be promoted to a Subroutine; this one contains "
                + ", ".join(frag.non_unitary_ops())
            )
        return problems

    def is_unitary(self, params: dict[str, Any]) -> bool:
        return not _non_unitary(params)

    def non_unitary_reason(self, params: dict[str, Any]) -> str:
        return "it contains " + ", ".join(_non_unitary(params))

    def node_type(self, params: dict[str, Any]) -> NodeType:
        if params.get("promoted") and self.is_unitary(params):
            return NodeType.SUBROUTINE
        return NodeType.CIRCUIT_BLOCK

    def missing_port_reason(self, port: str, direction: str, params: dict[str, Any]) -> str | None:
        if direction == "out" and port == "unitary" and not self.is_unitary(params):
            return (
                f"This circuit block is not unitary ({self.non_unitary_reason(params)}), so it has no Unitary "
                "output and cannot be used as a gate. Remove the measurement/reset, or wire the block on qubits."
            )
        return None

    def fragment(self, params: dict[str, Any]) -> Fragment:
        f = Fragment(int(params["num_qubits"]), ops=[dict(o) for o in params.get("ops", [])])
        f.symbols = {k: int(v) for k, v in params.get("symbols", {}).items()}
        if params.get("cregs"):
            f.cregs = {k: int(v) for k, v in params["cregs"].items()}
        else:
            for op in f.ops:
                if op["op"] == "measure":
                    f.cregs[op["c"]] = f.cregs.get(op["c"], 0) + len(op["q"])
        return f

    def expand(self, ctx: ExpandContext) -> Fragment:
        f = self.fragment(ctx.params)
        values = dict(ctx.params.get("bindings", {}))
        for name in f.symbols:
            if name in ctx.inputs:
                v = ctx.inputs[name]
                values[name] = v["values"] if isinstance(v, dict) else v
        return bind_symbols(f, values) if values else f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        return {"counts": merge_registers(counts)} if counts else {}


class Measure(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        return Fragment(n).measure(list(range(n)), "m")

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        return {"counts": counts.get("m", {})}


class StatePrep(NodeImpl):
    """Prepare a register: zero, uniform, a basis state, or amplitudes.

    If the classical ``data`` input is connected, it is encoded: Counts become
    amplitudes sqrt(p); Bitstrings become a uniform superposition over them.
    """

    def is_unitary(self, params: dict[str, Any]) -> bool:
        # The rotations mode (Phase 2.2 row 28) is a pure gate sequence, so it may be inverted and controlled.
        return params.get("mode") == "rotations" or bool(self.manifest.unitary)

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["out"]
        f = Fragment(n)
        mode = ctx.params.get("mode", "uniform")
        data = ctx.inputs.get("data")
        if data is not None:
            if mode == "rotations":  # Phase 2.2 row 28: as gates, so it stays unitary
                from .advanced import rotation_state_prep

                return rotation_state_prep(encode_amplitudes(n, data), n)
            f.ops.append({"op": "prep", "q": list(range(n)), "amps": encode_amplitudes(n, data)})
            return f
        if mode == "zero":
            return f
        if mode == "uniform":
            for q in range(n):
                f.g("h", q)
        elif mode == "basis":
            bits = str(ctx.params["state"])
            for q in range(n):
                if bits[n - 1 - q] == "1":
                    f.g("x", q)
        elif mode == "amplitude":
            amps = [float(a) for a in ctx.params["amplitudes"]]
            if ctx.params.get("pad_with") is not None and len(amps) < 2**n:
                amps += [float(ctx.params["pad_with"])] * (2**n - len(amps))
            if len(amps) != 2**n:
                raise ValueError(f"amplitude mode needs 2^n = {2**n} amplitudes (got {len(amps)}); set pad_with to pad a shorter vector")
            f.ops.append({"op": "prep", "q": list(range(n)), "amps": normalise(amps)})
        elif mode == "rotations":
            # Phase 2.2 row 28: the same amplitudes as gates (uniformly controlled RY/RZ), so the result is unitary.
            from .advanced import rotation_state_prep

            re = ctx.params["amplitudes"]
            amps = [complex(a, b) for a, b in zip(re, ctx.params.get("amplitudes_imag") or [0.0] * len(re), strict=True)]
            return rotation_state_prep(amps, n)
        else:
            raise ValueError(f"unknown state-prep mode {mode!r}")
        return f


class ResultSink(NodeImpl):
    """Terminal node collecting classical values for display."""


# -- helpers ----------------------------------------------------------------------


def _non_unitary(params: dict[str, Any]) -> list[str]:
    """Non-unitary op names of a block (only the ops are needed, not the width)."""
    ops = params.get("ops", [])
    return Fragment(1, ops=list(ops) if isinstance(ops, list) else []).non_unitary_ops()


def bind_symbols(f: Fragment, values: dict[str, list[float]]) -> Fragment:
    def resolve(p: Any) -> Any:
        if isinstance(p, dict) and "sym" in p and p["sym"] in values:
            return float(p.get("mul", 1.0)) * float(values[p["sym"]][p.get("i", 0)]) + float(p.get("add", 0.0))
        return p

    out = Fragment(f.num_qubits, cregs=dict(f.cregs), subs=dict(f.subs))
    out.symbols = {k: v for k, v in f.symbols.items() if k not in values}
    for op in f.ops:
        op = dict(op)
        if "p" in op:
            op["p"] = [resolve(p) for p in op["p"]]
        out.ops.append(op)
    return out


def merge_registers(counts: dict[str, dict[str, int]]) -> dict[str, int]:
    if len(counts) == 1:
        return next(iter(counts.values()))
    merged: dict[str, int] = {}
    names = sorted(counts)
    for name in names:
        for k, v in counts[name].items():
            merged[f"{name}:{k}"] = v
    return merged


def normalise(amps: list[float]) -> list[float]:
    norm = math.sqrt(sum(a * a for a in amps))
    if norm == 0:
        raise ValueError("amplitude vector is all zeros")
    return [a / norm for a in amps]


def encode_amplitudes(n: int, data: Any) -> list[float]:
    vec = [0.0] * (2**n)
    if isinstance(data, dict):  # Counts
        for bits, c in data.items():
            vec[int(bits, 2)] += float(c)
        vec = [math.sqrt(v) for v in vec]
    elif isinstance(data, list):  # Bitstrings
        for bits in data:
            vec[int(bits, 2)] = 1.0
    else:
        raise ValueError("StatePrep data must be Counts or Bitstrings")
    return normalise(vec)
