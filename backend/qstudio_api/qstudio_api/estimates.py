"""Resource estimates for a built graph: per stage and per node.

Numbers come from the circuits the nodes produce (logical gates, before an
SDK transpiles them for a backend), so depth and gate counts are estimates
(``exact: False``, shown with "~"). Qubit counts are exact. A circuit that
depends on an earlier stage's result is only known at run time and says so;
hybrid stages report their iteration bound instead of a circuit.
"""

from __future__ import annotations

from typing import Any

from qstudio_build import IRDocument
from qstudio_nodes import Fragment
from qstudio_nodes.assemble import MissingInput, StageAssembler
from qstudio_nodes.estimate import estimate_fragment


def estimate_ir(ir: IRDocument) -> dict[str, Any]:
    asm = StageAssembler(ir.data)
    stages: list[dict[str, Any]] = []
    nodes: dict[str, Any] = {}
    for stage in ir.stages:
        sid = stage["id"]
        if stage["engine"] != "quantum":
            entry: dict[str, Any] = {"stage": sid, "engine": stage["engine"]}
            if "bounds" in stage:
                entry["bounds"] = stage["bounds"]
                entry["note"] = f"Runs up to {stage['bounds']['max_iters']} optimiser iterations, each evaluating circuits on the stage's backend."
            for path in stage["nodes"]:
                nodes[path] = {"stage": sid, "engine": stage["engine"]}
            stages.append(entry)
            continue
        try:
            assembled = asm.assemble(stage)
        except MissingInput:
            stages.append({"stage": sid, "engine": "quantum", "qubits": stage["num_qubits"], "late_bound": True, "note": "Part of this circuit is produced by an earlier stage, so it is only known at run time."})
            for path in stage["nodes"]:
                nodes[path] = {"stage": sid, "late_bound": True}
            continue
        stages.append({"stage": sid, "engine": "quantum", **estimate_fragment(assembled.fragment)})
        memo: dict[str, Fragment] = {}
        for path in [*stage["nodes"], *stage.get("subroutines", [])]:
            if path in nodes:
                continue
            try:
                ctx = asm.context(stage, path, {}, memo)
                nodes[path] = {"stage": sid, **asm.impl(path).resource_estimate(ctx)}
            except MissingInput:
                nodes[path] = {"stage": sid, "late_bound": True}
    return {"ir_hash": ir.content_hash, "stages": stages, "nodes": dict(sorted(nodes.items()))}
