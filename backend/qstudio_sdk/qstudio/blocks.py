"""One block's circuit on its own (the same build the Verify button uses)."""

from __future__ import annotations

from typing import Any

from qstudio_build import get_build_factory
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes.assemble import StageAssembler


def block_circuit(node: dict[str, Any], library: dict[str, Any] | None = None) -> Any:
    """The Qiskit circuit of a block that is one circuit by itself; ValueError otherwise."""
    graph: dict[str, Any] = {"schema": "qstudio-graph/v0.3", "name": "block", "nodes": [{**node, "id": "block"}], "edges": []}
    if library:
        graph["library"] = library
    try:
        ir = get_build_factory().build(graph)
    except Exception as exc:
        raise ValueError(f"this block does not build on its own: {exc}") from exc
    stages = [s for s in ir.stages if s["engine"] == "quantum"]
    if len(stages) != 1:
        raise ValueError("only blocks that are one circuit can be verified (this one runs as a loop or has classical stages)")
    try:
        assembled = StageAssembler(ir.data).assemble(stages[0], {})
    except Exception as exc:
        raise ValueError(f"this block needs inputs from other blocks to build its circuit ({exc}); verify the blocks it is made from") from exc
    qc, _ = fragment_to_circuit(assembled.fragment, sorted(assembled.fragment.cregs))
    if qc.parameters:
        raise ValueError("this block has free parameters (θ); bind them before verifying")
    return qc
