"""Pre-run preview: the numbers of the circuits that will actually run.

Each quantum stage is routed and compiled exactly as the run will do it (same
backend, condition set, optimisation level and transpiler seed), so qubits,
depth and gate counts here equal the executed artifact's. Runtime is only
estimated from history: the median of earlier successful runs of the *same*
IR on the same backend, labelled with how many runs it is based on. With no
history there is no runtime figure — never a guess.
"""

from __future__ import annotations

import statistics
from typing import Any

from qstudio_build import IRDocument
from qstudio_compile import CompileError, lower_assembled
from qstudio_exec import RunConfig, RunError, Runner
from qstudio_exec.runner import stage_options
from qstudio_nodes.assemble import MissingInput, StageAssembler

from .store import Store


def _history(store: Store | None, ir_hash: str, org_id: str | None) -> dict[tuple[str, str], list[float]]:
    """(stage id, backend) -> past wall times in ms (this org's runs only)."""
    out: dict[tuple[str, str], list[float]] = {}
    if store is None:
        return out
    for rec in store.results_for(ir_hash, org_id=org_id):
        for stage in (rec.get("result") or {}).get("stages", []):
            ms = stage.get("elapsed_ms")
            if ms is not None and stage.get("backend"):
                out.setdefault((stage["id"], stage["backend"]), []).append(float(ms))
    return out


def preview(ir: IRDocument, config: RunConfig, store: Store | None = None, org_id: str | None = None) -> dict[str, Any]:
    runner = Runner(ir, config)
    try:
        routes = runner.route()
    except RunError as exc:
        return {"ir_hash": ir.content_hash, "ok": False, "error": str(exc), "stages": []}
    history = _history(store, ir.content_hash, org_id)
    asm = StageAssembler(ir.data)
    stages: list[dict[str, Any]] = []
    for stage in ir.stages:
        sid = stage["id"]
        backend_name = routes.get(sid)
        entry: dict[str, Any] = {"stage": sid, "engine": stage["engine"], "backend": backend_name}
        past = history.get((sid, backend_name or ""), [])
        if past:
            entry["runtime_ms"] = {"median": round(statistics.median(past), 1), "runs": len(past)}
        if stage["engine"] == "hybrid":
            if "bounds" in stage:
                entry["bounds"] = stage["bounds"]
            from qstudio_nodes.library.qml import training_work

            work = training_work(ir.data, stage)
            if work:
                entry["work"] = work
            stages.append(entry)
            continue
        if stage["engine"] != "quantum" or backend_name is None:
            stages.append(entry)
            continue
        backend = runner.backends[backend_name]
        cond = runner.conditions(backend)
        try:
            assembled = asm.assemble(stage)
        except MissingInput:
            entry.update(qubits=stage["num_qubits"], late_bound=True, note="Built from an earlier stage's result; compiled when the run reaches it.")
            stages.append(entry)
            continue
        options = stage_options(backend.compile_options(cond), stage)
        try:
            artifact = lower_assembled(sid, assembled, sdk=backend.sdk, options=options)
        except CompileError as exc:
            entry.update(qubits=stage["num_qubits"], error=str(exc))
            stages.append(entry)
            continue
        measured = bool(stage.get("target_hints", {}).get("measured"))
        entry.update(
            sdk=artifact.sdk,
            qubits=artifact.num_qubits,
            depth=artifact.depth,
            two_qubit_gates=artifact.two_qubit_gates,
            gate_counts=artifact.gate_counts,
            shots=cond.shots if measured else None,
            optimization_level=options.optimization_level,
            compiler=options.compiler,
            seed=cond.seed,
        )
        stages.append(entry)
    return {"ir_hash": ir.content_hash, "ok": True, "routes": routes, "stages": stages}
