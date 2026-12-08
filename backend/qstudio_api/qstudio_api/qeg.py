"""Qaulium Execution Graphs (QEG v1, ``schemas/qaulium-qeg-v1.json``): the compile-and-run record of one workload.

A QEG is a view over records Qaulium Studio already keeps; it adds nothing that was not measured:

* :func:`from_run`: a stored run (``runs`` table): per stage, the compile (compiler, recipe, time, cache, the
  per-pass records of ``qstudio_compile.compilers.passes``), the compiled program and its metrics, the engine's
  plan (MENOS ``explain``), the stage timings and results; the run's events, checks and middleware report.
* :func:`observe`: a workflow built and compiled for a target **without running it**: per quantum stage, the
  IR operations (the assembled fragment) with the operation range each workflow node produced, the source
  circuit, every pass with the circuit after each change (snapshots), and the compiled program.

What is not recorded is named in ``unavailable`` with the reason, never estimated. In particular, Qiskit's
passes do not keep the identity of an instruction, so a compiled instruction cannot be traced to its source
instruction one by one; the pass snapshots show where each change happened.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

SCHEMA_ID = "qaulium-qeg/v1"
ROOT = Path(__file__).resolve().parents[3]
_SCHEMA = ROOT / "schemas" / "qaulium-qeg-v1.json"

NO_PROVENANCE = "compiled-instruction provenance: Qiskit's passes do not keep instruction identity; the pass snapshots show what each pass changed"
NO_SCHEDULE = "instruction schedule: not computed (durations come from a target description, M8 Profiler)"


class QEGError(ValueError):
    """The workload cannot be described (it does not build, or a stage cannot be compiled); the message says why."""


@lru_cache(maxsize=1)
def schema() -> dict[str, Any]:
    return json.loads(_SCHEMA.read_text(encoding="utf-8"))


def validate(doc: dict[str, Any]) -> None:
    import jsonschema

    try:
        jsonschema.validate(doc, schema())
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "(top level)"
        raise QEGError(f"not a valid QEG v1 at {where}: {exc.message}") from exc


def layout_of(circuit: Any) -> dict[str, Any] | None:
    """The compile's qubit placement, in plain lists (``program.layout`` in the schema), or None without one."""
    lay = getattr(circuit, "layout", None)
    if lay is None:
        return None
    try:
        return {"initial": [int(x) for x in lay.initial_index_layout(filter_ancillas=False)], "final": [int(x) for x in lay.routing_permutation()], "input_qubits": int(lay._input_qubit_count if lay._input_qubit_count is not None else circuit.num_qubits)}
    except Exception:  # noqa: BLE001 - a layout Qiskit cannot express as indices
        return None


def _program(qasm3: str | None, depth: Any, gate_counts: Any, two_qubit: Any, layout: dict[str, Any] | None = None) -> dict[str, Any]:
    counts = {str(k): int(v) for k, v in (gate_counts or {}).items()}
    return {
        "layout": layout,
        "qasm3": qasm3,
        "metrics": {
            "depth": depth,
            "gate_counts": counts,
            "two_qubit_gates": two_qubit,
            "swaps": counts.get("swap", 0),
            "measurements": counts.get("measure", 0),
        },
    }


def _compile_part(info: dict[str, Any] | None) -> dict[str, Any] | None:
    if not info:
        return None
    passes = info.get("passes")
    return {
        "compiler": info.get("compiler"),
        "optimization_level": info.get("optimization_level"),
        "recipe": info.get("recipe"),
        "compile_ms": info.get("compile_ms"),
        "cached": bool(info.get("cached")),
        "passes": passes,
        "passes_unavailable": None if passes is not None else "this compile was made before per-pass recording, or with recording off",
        "check": info.get("check"),
    }


# -- from a stored run -----------------------------------------------------------------------------------------


def from_run(rec: dict[str, Any]) -> dict[str, Any]:
    result = rec.get("result") or {}
    ir = rec.get("ir") or {}
    ir_stages = {s.get("id"): s for s in (ir.get("stages") or [])}
    stages = []
    for st in result.get("stages") or []:
        sid = st.get("id")
        art = st.get("artifact") or {}
        ir_stage = ir_stages.get(sid) or {}
        backend = st.get("backend")
        stages.append(
            {
                "id": sid,
                "engine": st.get("engine"),
                "target": f"backend:{backend}" if backend else None,
                "nodes": list(ir_stage.get("nodes") or []),
                "num_qubits": art.get("num_qubits") or ir_stage.get("num_qubits"),
                "ir_operations": None,
                "source_spans": None,
                "source": None,
                "compile": _compile_part(art.get("compile")),
                "compiled": _program(art.get("qasm3"), art.get("depth"), art.get("gate_counts"), art.get("two_qubit_gates")) if art else None,
                "schedule": None,
                "execution": {
                    "backend": backend,
                    "conditions": st.get("conditions"),
                    "compile_ms": st.get("compile_ms"),
                    "run_ms": st.get("run_ms"),
                    "elapsed_ms": st.get("elapsed_ms"),
                    "engine_report": st.get("metadata"),
                    "transpile_check": st.get("transpile_check"),
                },
                "results": {"outputs": st.get("outputs"), "probabilities": st.get("probabilities"), "assertions": st.get("assertions")},
            }
        )
    doc = {
        "qeg": SCHEMA_ID,
        "kind": "run",
        "run": {
            "id": rec.get("id"),
            "status": rec.get("status"),
            "created": rec.get("created"),
            "started": rec.get("started"),
            "finished": rec.get("finished"),
            "workflow": {"id": rec.get("workflow_id"), "name": rec.get("workflow_name")},
            "rerun_of": rec.get("rerun_of"),
            "cached_from": rec.get("cached_from"),
            "error": rec.get("error"),
            "versions": rec.get("versions"),
        },
        "graph_hash": rec.get("graph_hash"),
        "ir_hash": rec.get("ir_hash"),
        "stages": stages,
        "events": list(rec.get("events") or []),
        "checks": rec.get("checks"),
        "middleware": rec.get("middleware"),
        "unavailable": [
            "IR operations and source spans per node: not stored with a run (observe the workflow to get them)",
            NO_PROVENANCE,
            NO_SCHEDULE,
        ],
    }
    validate(doc)
    return doc


# -- a compile observed without running --------------------------------------------------------------------------


def _options_for(target_id: str) -> tuple[Any, str]:
    """Compile options for a QTD target id, and a line saying what they are."""
    from qstudio_compile.base import CompileOptions

    kind, _, name = target_id.partition(":")
    if kind == "backend":
        from qstudio_exec import backend_names, get_backend

        if name not in backend_names():
            raise QEGError(f"no backend {name!r} on this install")
        b = get_backend(name)
        return b.compile_options(b.requirements()), f"{name}'s own compile options"
    if kind == "sdk":
        import warnings

        from .qtd import _sdk_provider

        p = _sdk_provider()
        if p is None:
            raise QEGError("no SDK snapshots here: qiskit-ibm-runtime is not installed")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            backend = p.backend(name)
        return CompileOptions(optimization_level=1, backend=backend), f"the {name} snapshot's target (its instructions and directed coupling)"
    if kind == "user":
        from .qtd import get

        doc = get(target_id)
        basis = [i["name"] for i in doc.get("instructions") or []] or None
        edges = (doc.get("connectivity") or {}).get("directed_edges")
        return CompileOptions(optimization_level=1, basis_gates=basis, coupling_map=edges), f"the imported description {name!r} (instruction names and directed coupling)"
    raise QEGError(f"{target_id!r}: a target id is backend:<name>, sdk:<name> or user:<name>")


def observe(graph: dict[str, Any], target_id: str = "backend:menos", *, optimization_level: int | None = None, compiler: str | None = None, snapshots: bool = True, circuits: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build ``graph``, then lower and compile each quantum stage for ``target_id``, recording every pass.

    ``circuits``: when a dict is given, it receives ``{stage id: {"source", "compiled"}}`` as Qiskit circuit
    objects (the compiled one with its layout), so a caller in this process need not read the QEG's
    OpenQASM back, which is slow for large circuits. The document itself is unchanged.
    """
    from qiskit import qasm3
    from qstudio_build import get_build_factory
    from qstudio_compile.base import count_multi_qubit
    from qstudio_compile.compiler import lower_assembled
    from qstudio_compile.compilers import CompileError
    from qstudio_nodes.assemble import MissingInput, StageAssembler

    factory = get_build_factory()
    check = getattr(factory, "check", None)
    if check is not None:
        ir_doc, errors, _ = check(graph)
        if ir_doc is None:
            raise QEGError("the workflow does not build: " + "; ".join(str(e.message) for e in errors[:3]))
    else:
        ir_doc = factory.build(graph)
    ir = ir_doc.data
    base, how = _options_for(target_id)
    stages = []
    unavailable = [NO_PROVENANCE, NO_SCHEDULE, "execution and results: observing compiles only; run the workflow for them"]
    for st in ir.get("stages") or []:
        sid = st["id"]
        entry: dict[str, Any] = {"id": sid, "engine": st.get("engine"), "target": target_id, "nodes": list(st.get("nodes") or []), "num_qubits": st.get("num_qubits")}
        if st.get("engine") != "quantum":
            stages.append({**entry, "ir_operations": None, "source_spans": None, "source": None, "compile": None, "compiled": None, "schedule": None, "execution": None, "results": None, "note": "not a quantum stage: nothing is compiled"})
            continue
        try:
            assembled = StageAssembler(ir).assemble(st, {})
        except MissingInput as exc:
            stages.append({**entry, "ir_operations": None, "source_spans": None, "source": None, "compile": None, "compiled": None, "schedule": None, "execution": None, "results": None, "note": f"needs values another stage produces at run time ({exc}); observe it from a run"})
            continue
        from dataclasses import replace

        options = replace(base, record_passes=True, pass_snapshots=snapshots)
        choice = st.get("compile") or {}
        options.compiler = str(compiler or choice.get("compiler") or options.compiler)
        if optimization_level is not None:
            options.optimization_level = int(optimization_level)
        elif "optimization_level" in choice:
            options.optimization_level = int(choice["optimization_level"])
        try:
            art = lower_assembled(sid, assembled, sdk="qiskit", options=options)
        except CompileError as exc:
            raise QEGError(f"stage {sid}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - e.g. Qiskit's TranspilerError: the target cannot take the circuit
            raise QEGError(f"stage {sid} cannot be compiled for {target_id}: {type(exc).__name__}: {exc}") from exc
        src = art.source
        if circuits is not None:
            circuits[sid] = {"source": src, "compiled": art.native}
        try:
            src_text = qasm3.dumps(src) if src is not None else None
        except Exception:  # noqa: BLE001 - kept inspectable without the text
            src_text = None
        stages.append(
            {
                **entry,
                "ir_operations": assembled.fragment.to_json(),
                "source_spans": [{"node": path, "first": a, "end": b} for path, a, b in assembled.spans],
                "source": _program(src_text, int(src.depth()), dict(src.count_ops()), count_multi_qubit(src)) if src is not None else None,
                "compile": {**(_compile_part(art.compile_info) or {}), "options": how},
                "compiled": _program(art.qasm3, art.depth, art.gate_counts, art.two_qubit_gates, layout_of(art.native)),
                "schedule": None,
                "execution": None,
                "results": None,
            }
        )
    doc = {
        "qeg": SCHEMA_ID,
        "kind": "observed-compile",
        "run": None,
        "graph_hash": ir.get("graph_hash"),
        "ir_hash": ir.get("content_hash"),
        "target": target_id,
        "stages": stages,
        "events": [],
        "checks": None,
        "middleware": None,
        "unavailable": unavailable,
    }
    validate(doc)
    return doc
