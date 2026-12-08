"""Assemble one IR stage into a single SDK-neutral fragment on global qubits.

This is the common lowering step shared by validation (gate/connectivity checks)
and every SDK adapter: node fragments are expanded, their operator slots are
filled with subroutine fragments (or late-bound fragments handed over from an
earlier stage), local qubits are mapped onto the stage's allocation and
classical registers are namespaced per node.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .base import ExpandContext, NodeImpl
from .fragment import Fragment, apply_modifiers
from .registry import Registry, default_registry

InputKey = tuple[str, str]  # (node path, port)


@dataclass
class AssembledStage:
    fragment: Fragment
    #: global creg name -> (node path, local creg name)
    creg_owner: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: node path -> ExpandContext used (for postprocess)
    contexts: dict[str, ExpandContext] = field(default_factory=dict)
    #: (node path, first op index, end op index) in ``fragment.ops``, in order:
    #: which ops each node contributed (the step debugger cuts here).
    spans: list[tuple[str, int, int]] = field(default_factory=list)


class MissingInput(KeyError):
    pass


def safe(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", path)


def stage_prefixes(stage: dict[str, Any]) -> dict[str, str]:
    """Register/subroutine name prefix per node of a stage (unique, deterministic)."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for path in stage.get("nodes", []):
        prefix = safe(path)
        if prefix in used:  # e.g. "a/b" and "a_b"
            prefix = f"{prefix}_{len(used)}"
        used.add(prefix)
        out[path] = prefix
    return out


def node_inputs(stage: dict[str, Any], node: str, values: dict[InputKey, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for inp in stage.get("inputs", []):
        if inp["node"] == node and inp.get("dynamic"):
            # In-circuit feed-forward: the value is the producer's classical
            # register, named after its output port (dynamic-source convention).
            src = inp["from"]
            out[inp["port"]] = {"creg_ref": f"{stage_prefixes(stage)[src['node']]}__{src['port']}"}
        elif inp["node"] == node:
            key = (inp["from"]["node"], inp["from"]["port"])  # values are stored by producer
            if key not in values:
                raise MissingInput(f"stage {stage['id']}: input {node}.{inp['port']} has not been produced yet")
            out[inp["port"]] = values[key]
    return out


class StageAssembler:
    def __init__(self, ir: dict[str, Any], registry: Registry | None = None) -> None:
        self.ir = ir
        self.registry = registry or default_registry()

    def impl(self, path: str) -> NodeImpl:
        return self.registry.get(self.ir["nodes"][path]["type"])

    def context(self, stage: dict[str, Any], path: str, values: dict[InputKey, Any], memo: dict[str, Fragment]) -> ExpandContext:
        entry = self.ir["nodes"][path]
        inputs = node_inputs(stage, path, values)
        operands: dict[str, Fragment] = {}
        for slot, ref in entry.get("operands", {}).items():
            if "sub" in ref:
                frag = self.subroutine(stage, ref["sub"], values, memo)
            else:
                v = inputs.pop(slot, None)
                if v is None:
                    raise MissingInput(f"operator for {path}.{slot} has not been produced yet")
                frag = v if isinstance(v, Fragment) else Fragment.from_json(v)
            # Invocation modifiers (ctrl/inv/power/repeat) from the invoke edge.
            operands[slot] = apply_modifiers(frag, ref.get("modifiers"))
        return ExpandContext(path, dict(entry["params"]), dict(entry.get("widths", {})), operands, inputs)

    def subroutine(self, stage: dict[str, Any], path: str, values: dict[InputKey, Any], memo: dict[str, Fragment]) -> Fragment:
        if path not in memo:
            ctx = self.context(stage, path, values, memo)
            memo[path] = self.impl(path).expand(ctx)
        return memo[path]

    def assemble(self, stage: dict[str, Any], values: dict[InputKey, Any] | None = None) -> AssembledStage:
        values = values or {}
        total = int(stage["num_qubits"])
        out = AssembledStage(Fragment(total))
        memo: dict[str, Fragment] = {}
        prefixes = stage_prefixes(stage)
        for path in stage["nodes"]:
            ctx = self.context(stage, path, values, memo)
            out.contexts[path] = ctx
            frag = self.impl(path).expand(ctx)
            qmap = stage["layout"][path]
            if frag.num_qubits > len(qmap):
                raise ValueError(f"{path} produced {frag.num_qubits} qubits but was allocated {len(qmap)}")
            prefix = prefixes[path]
            sub_names = {name: f"{prefix}__{name}" for name in frag.subs}
            for name, sub in frag.subs.items():
                out.fragment.subs[sub_names[name]] = sub
            for name, size in frag.cregs.items():
                g = f"{prefix}__{name}"
                out.fragment.cregs[g] = size
                out.creg_owner[g] = (path, name)
            start = len(out.fragment.ops)
            out.fragment.ops.extend(_remap(op, qmap, prefix, sub_names) for op in frag.ops)
            out.spans.append((path, start, len(out.fragment.ops)))
            for k, v in frag.symbols.items():
                out.fragment.symbols[k] = v
        return out


def _remap(op: dict[str, Any], qmap: list[int], prefix: str, sub_names: dict[str, str]) -> dict[str, Any]:
    """Local → global: qubits, register names, subroutine names (recursing into if-bodies)."""
    op = dict(op)
    op["q"] = [qmap[q] for q in op.get("q", [])]
    if op["op"] == "measure":
        op["c"] = f"{prefix}__{op['c']}"
    elif op["op"] == "call":
        op["sub"] = sub_names[op["sub"]]
    elif op["op"] == "if":
        if not op.pop("c_global", False):
            op["c"] = f"{prefix}__{op['c']}"
        op["body"] = [_remap(b, qmap, prefix, sub_names) for b in op["body"]]
    return op


def all_symbols(frag: Fragment) -> dict[str, int]:
    """Symbolic parameters used anywhere in a fragment, including its subroutines."""
    out = dict(frag.symbols)
    for sub in frag.subs.values():
        for k, v in all_symbols(sub).items():
            out[k] = max(out.get(k, 0), v)
    return out


def flatten_gates(f: Fragment) -> dict[str, int]:
    """Gate counts with subroutine calls expanded (for validation estimates)."""
    counts: dict[str, int] = {}

    def walk(fr: Fragment, mult: int) -> None:
        for op in fr.ops:
            if op["op"] == "call":
                sub = fr.subs[op["sub"]]
                walk(sub, mult * max(1, int(op.get("pow", 1))))
            else:
                counts[op["op"]] = counts.get(op["op"], 0) + mult

    walk(f, 1)
    return dict(sorted(counts.items()))


def max_gate_width(f: Fragment) -> int:
    """Widest multi-qubit operation (a ``call`` counts as one gate on its qubits)."""
    width = 0
    for op in f.ops:
        if op["op"] not in ("barrier", "measure", "prep"):
            width = max(width, len(op["q"]))
    return width
