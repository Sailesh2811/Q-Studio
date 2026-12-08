"""Compare compilers: one graph, one target, every compiler and level side by side.

Each candidate is a real compile of each quantum stage (through the compile
cache), followed by the same transpilation check a run makes. A candidate
whose compile changes what the circuit does is shown as failed, and cannot
be chosen.
"""

from __future__ import annotations

from typing import Any

from qstudio_build import IRDocument
from qstudio_compile import CompileError, available_compilers, lower_assembled
from qstudio_compile.metrics import circuit_metrics, estimated_fidelity
from qstudio_exec import get_backend
from qstudio_exec.runner import compile_check, stage_bindings, stage_options
from qstudio_nodes.assemble import MissingInput, StageAssembler

#: Most candidates one comparison may compile (each is a real compile).
MAX_CANDIDATES = 12


def default_candidates() -> list[dict[str, Any]]:
    return [{"compiler": c["name"], "optimization_level": level} for c in sorted(available_compilers(), key=lambda c: c["name"] != "qiskit") if c["available"] for level in c["levels"]]


def compare(ir: IRDocument, backend_name: str, candidates: list[dict[str, Any]] | None = None, backend: Any = None) -> dict[str, Any]:
    """``backend``: an instance already set up for this run (its secrets); by default a fresh one."""
    backend = backend or get_backend(backend_name)
    if backend.sdk != "qiskit":
        raise ValueError(f"{backend.name} runs circuits as built (no compiler to choose); compare on MENOS, Aer or IBM")
    cond = backend.requirements()
    picks = candidates or default_candidates()
    if len(picks) > MAX_CANDIDATES:
        raise ValueError(f"at most {MAX_CANDIDATES} candidates per comparison")
    assembler = StageAssembler(ir.data)
    stages: list[dict[str, Any]] = []
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            note = "A loop's circuits are built while it runs; it uses the compile choice, but cannot be compared here." if stage["engine"] == "hybrid" else "No circuit."
            stages.append({"stage": stage["id"], "engine": stage["engine"], "note": note})
            continue
        try:
            assembled = assembler.assemble(stage, {})
        except MissingInput:
            stages.append({"stage": stage["id"], "engine": "quantum", "note": "Built from an earlier stage's result; run the workflow, then compare."})
            continue
        bindings = stage_bindings(ir.data, assembled) or None
        current = stage_options(backend.compile_options(cond), stage)
        rows = []
        for pick in picks:
            row: dict[str, Any] = {"compiler": pick["compiler"], "optimization_level": int(pick["optimization_level"])}
            if pick.get("options"):
                row["options"] = dict(pick["options"])
            row["current"] = (row["compiler"], row["optimization_level"], row.get("options") or {}) == (current.compiler, current.optimization_level, current.extra or {})
            options = backend.compile_options(cond)
            options.compiler, options.optimization_level = row["compiler"], row["optimization_level"]
            options.extra = dict(pick.get("options") or {})
            try:
                artifact = lower_assembled(stage["id"], assembled, sdk=backend.sdk, options=options)
            except CompileError as exc:
                rows.append({**row, "error": str(exc)})
                continue
            check = compile_check(artifact, bindings, cond.seed)
            target = getattr(options.backend, "target", None)
            rows.append(
                {
                    **row,
                    **circuit_metrics(artifact.native),
                    "estimated_fidelity": estimated_fidelity(artifact.native, target),
                    "compile_ms": artifact.compile_info.get("compile_ms"),
                    "cached": artifact.compile_info.get("cached", False),
                    "recipe": artifact.compile_info.get("recipe"),
                    "check": {k: check.get(k) for k in ("passed", "method", "reason", "max_difference", "max_infidelity", "confidence", "as_measured", "approximate", "fidelity", "target_fidelity", "engine") if k in check},
                    **({"approximate": artifact.compile_info["approximate"]} if artifact.compile_info.get("approximate") else {}),
                }
            )
        # An approximate candidate's saving, against the same compiler and level compiled exactly.
        exact = {(r["compiler"], r["optimization_level"]): r for r in rows if not r.get("options", {}).get("approximate") and "error" not in r}
        for r in rows:
            base = exact.get((r["compiler"], r["optimization_level"]))
            if r.get("approximate") and base and "error" not in r:
                r["saved_two_qubit_gates"] = base["two_qubit_gates"] - r["two_qubit_gates"]
        stages.append({"stage": stage["id"], "engine": "quantum", "nodes": list(stage["nodes"]), "num_qubits": stage.get("num_qubits"), "candidates": rows})
    return {"ir_hash": ir.content_hash, "backend": backend.name, "stages": stages}
