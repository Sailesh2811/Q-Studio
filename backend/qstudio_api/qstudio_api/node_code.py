"""Raw code for one canvas block (the per-block Code pane).

The block is expanded exactly as the compiler would expand it inside its stage
(same params, widths and slot operands), then lowered on its *local* qubits to
OpenQASM 3 and equivalent Qiskit Python. A composite shows every block inside
it. If the whole graph does not build, the block is shown on its own.
"""

from __future__ import annotations

import inspect
import textwrap
from typing import Any

from qiskit import qasm3

from qstudio_build import get_build_factory
from qstudio_compile import CompileOptions, compile_circuit
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes import Fragment
from qstudio_nodes.assemble import MissingInput, StageAssembler, stage_prefixes


def _classical_code(node_type: str, params: dict[str, Any]) -> dict[str, Any]:
    """A classical block's Python: its SDK call, then the implementation Studio runs for it (read-only)."""
    from qstudio.source import to_source
    from qstudio_nodes import default_registry

    out: dict[str, Any] = {}
    try:
        out["python"] = to_source(node_type, dict(params or {})) + "\n"
    except (TypeError, ValueError):
        return out
    try:
        cls = type(default_registry().get(node_type))
        run = getattr(cls, "run_classical", None)
        if run is not None:
            out["implementation"] = {"module": cls.__module__, "name": f"{cls.__name__}.run_classical", "source": textwrap.dedent(inspect.getsource(run))}
    except (OSError, TypeError, KeyError, LookupError):  # no source on disk (a compiled build) or an unknown type
        pass
    return out


def _qasm(frag: Fragment) -> tuple[str, int, dict[str, int], str]:
    qc, python = fragment_to_circuit(frag)
    try:
        text = qasm3.dumps(qc)
    except Exception:  # custom instructions without a QASM form: show the decomposition
        text = qasm3.dumps(compile_circuit(qc, CompileOptions(optimization_level=0, basis_gates=["u", "cx", "measure", "reset"], seed=None)).circuit)
    counts = {str(k): int(v) for k, v in sorted(qc.count_ops().items())}
    return text, int(qc.depth()), counts, python


def _check(graph: dict[str, Any]) -> tuple[Any, list[dict[str, Any]]]:
    factory = get_build_factory()
    check = getattr(factory, "check", None)
    if check is None:
        return factory.build(graph), []
    ir, errors, _ = check(graph)
    return ir, [e.to_json() for e in errors]


def node_code(graph: dict[str, Any], node_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {"node": node_id, "isolated": False, "sections": [], "errors": []}
    ir, errors = _check(graph)
    if ir is None:
        own = [e for e in errors if e.get("node") in (node_id, None) or str(e.get("node", "")).startswith(node_id + "/")]
        node = next((n for n in graph.get("nodes", []) if str(n.get("id")) == node_id), None)
        if node is None:
            out["errors"] = [{"code": "unknown_node", "message": f"No block {node_id!r} in this graph."}]
            return out
        ir, alone_errors = _check({**graph, "nodes": [node], "edges": []})
        out["isolated"] = True
        out["errors"] = own
        if ir is None:
            out["errors"] = own or alone_errors
            return out

    paths = [p for p in ir.data["nodes"] if p == node_id or p.startswith(node_id + "/")]
    if not paths:
        out["errors"] = [{"code": "unknown_node", "message": f"No block {node_id!r} in this graph."}]
        return out

    assembler = StageAssembler(ir.data)
    memo: dict[str, Fragment] = {}
    for path in paths:
        entry = ir.data["nodes"][path]
        section: dict[str, Any] = {"path": path, "type": entry["type"], "role": entry["role"], "params": entry["params"]}
        if entry["engine"] != "quantum":
            section["note"] = f"{entry['engine'].capitalize()} block: it runs as its own stage and has no circuit of its own."
            section.update(_classical_code(entry["type"], entry["params"]))
            out["sections"].append(section)
            continue
        stage = next(s for s in ir.stages if path in s["nodes"] or path in s.get("subroutines", []))
        placeholders, values = _placeholder_operands(ir.data, stage, path, assembler, memo)
        if placeholders:
            section["placeholders"] = placeholders
        try:
            ctx = assembler.context(stage, path, values, memo)
            frag = assembler.impl(path).expand(ctx)
        except MissingInput:
            section["note"] = "This block's circuit depends on results from an earlier stage, so it is generated at run time."
            out["sections"].append(section)
            continue
        except Exception as exc:
            section["note"] = f"Could not expand this block: {exc}"
            out["sections"].append(section)
            continue
        external = _declare_external_registers(frag, ir.data, stage, path, assembler, memo)
        text, depth, counts, python = _qasm(frag)
        if external:
            section["note_dynamic"] = (
                "Classical register(s) " + ", ".join(external) + " are measured by another block in the same circuit "
                "(feed-forward); declared here so this block's conditional reads correctly."
            )
        if placeholders:
            section["note_inline"] = (
                "Slot(s) " + ", ".join(placeholders) + " are filled by an earlier stage at run time; "
                "shown here as empty placeholder gates."
            )
        section.update({"num_qubits": frag.num_qubits, "depth": depth, "gate_counts": counts, "qasm3": text, "python": python})
        out["sections"].append(section)
    return out


def _declare_external_registers(
    frag: Fragment, ir: dict[str, Any], stage: dict[str, Any], path: str, assembler: StageAssembler, memo: dict[str, Fragment]
) -> list[str]:
    """A conditional refers to a register another block measures. In the
    single-block view, declare that register with the producer's real size."""
    wanted = {op["c"] for op in frag.ops if op.get("op") == "if" and op.get("c_global")}
    declared: list[str] = []
    for inp in stage.get("inputs", []):
        if inp["node"] != path or not inp.get("dynamic"):
            continue
        producer = inp["from"]["node"]
        prefix = stage_prefixes(stage)[producer]
        name = f"{prefix}__{inp['from']['port']}"
        if name not in wanted:
            continue
        try:
            pf = assembler.impl(producer).expand(assembler.context(stage, producer, {}, memo))
            size = pf.cregs.get(inp["from"]["port"], 1)
        except Exception:
            size = 1
        frag.cregs[name] = max(1, int(size))
        declared.append(name)
    return declared


def _placeholder_operands(
    ir: dict[str, Any], stage: dict[str, Any], path: str, assembler: StageAssembler, memo: dict[str, Fragment]
) -> tuple[list[str], dict[tuple[str, str], Any]]:
    """Operator slots whose subroutine needs run-time data get an empty
    placeholder of the right width, so the block itself can still be shown."""
    entry = ir["nodes"][path]
    missing: list[str] = []
    values: dict[tuple[str, str], Any] = {}
    for slot, ref in sorted(entry.get("operands", {}).items()):
        sub = ref.get("sub")
        if sub is None:  # operator handed over by a hybrid stage
            bound = ref["bound"]
            values[(bound["node"], bound["port"])] = Fragment(int(entry["widths"].get(slot, 1)))
            missing.append(slot)
            continue
        try:
            assembler.subroutine(stage, sub, {}, memo)
        except MissingInput:
            memo[sub] = Fragment(int(entry["widths"].get(slot, 1)))
            missing.append(slot)
    return missing, values
