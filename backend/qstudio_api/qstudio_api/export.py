"""Export a workflow's circuits as files that run without Qaulium Studio.

Formats: a Qiskit script, a PennyLane script, OpenQASM 3 (one file per
circuit) and a Jupyter notebook (the Qiskit script, cell by cell). Each
quantum stage becomes one circuit. A circuit built from an earlier stage's
result (a measured bridge, a trained classifier) needs that result, so the
export then uses a stored run of the same IR; training stages themselves are
not exported, their results are baked into the circuits that use them.

The scripts reproduce the platform: the Qiskit script transpiles and samples
exactly as ``aer_shots`` does (same optimisation level and seeds), so its
counts equal the platform's; the PennyLane script samples on default.qubit
with the same seed.
"""

from __future__ import annotations

import json
import re
import textwrap
from typing import Any

from qiskit import qasm3

from qstudio_build import IRDocument
from qstudio_compile import CompileOptions, compile_circuit, lower_assembled
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_exec.runner import stage_bindings, values_from_result
from qstudio_nodes.assemble import AssembledStage, MissingInput, StageAssembler

FORMATS = ("qiskit", "pennylane", "qasm3", "notebook")


class ExportError(ValueError):
    pass


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workflow"


def _stages(ir: IRDocument, run: dict[str, Any] | None) -> tuple[list[tuple[dict[str, Any], AssembledStage, dict[str, list[float]]]], list[str]]:
    """(stage, assembled, bindings) for every quantum stage; notes for the rest."""
    values = values_from_result(run.get("result")) if run else {}
    asm = StageAssembler(ir.data)
    out, notes, late = [], [], []
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            notes.append(f"Stage {stage['id']} ({stage['engine']}: {', '.join(stage['nodes'])}) ran in Qaulium Studio; its results are built into the circuits below.")
            continue
        try:
            assembled = asm.assemble(stage, values)
        except MissingInput:
            late.append(stage["id"])
            continue
        choice = stage.get("compile") or {}
        if choice:
            how = f"{choice.get('compiler', 'qiskit')}" + (f" level {choice['optimization_level']}" if "optimization_level" in choice else "")
            notes.append(f"Stage {stage['id']} is compiled with {how} in Qaulium Studio; this file compiles it its own way, so gate counts can differ (the circuit is the same).")
        bindings = stage_bindings(ir.data, assembled)
        missing = [s for s in assembled.fragment.symbols if s not in bindings]
        if missing:
            raise ExportError(f"Stage {stage['id']} has parameters without values ({', '.join(missing)}); bind them first.")
        out.append((stage, assembled, bindings))
    if late:
        raise ExportError(
            f"Stage{'s' if len(late) > 1 else ''} {', '.join(late)} {'are' if len(late) > 1 else 'is'} built from an earlier stage's result. "
            "Run the workflow first: the export then uses that run's results."
        )
    if not out:
        raise ExportError("This workflow has no circuit stage to export (only training or classical steps).")
    return out, notes


def _conditions(run: dict[str, Any] | None, backend: str) -> tuple[int, int, int]:
    """(shots, seed, optimisation level) from the run's settings, else the defaults."""
    cond = ((run or {}).get("config") or {}).get("conditions", {}).get(backend, {})
    return int(cond.get("shots", 2048)), int(cond.get("seed", 1234)), int(cond.get("optimization_level", 1))


def _header(name: str, ir: IRDocument, run: dict[str, Any] | None, needs: str, notes: list[str]) -> str:
    lines = [
        f"{name} — exported from Qaulium Studio.",
        f"IR {ir.content_hash}" + (f" · results of run {run['id']}" if run else ""),
        f"Needs: {needs}. Prints the counts of every circuit as JSON.",
        "Bit order: rightmost bit is qubit 0 (Qiskit order).",
        *notes,
    ]
    return '"""' + "\n".join(lines) + '\n"""'


_QISKIT_RUNTIME = '''
def split_counts(counts, names):
    """Qiskit joins registers with spaces, last register first."""
    out = {name: {} for name in names}
    for key, c in counts.items():
        for name, bits in zip(reversed(names), key.split(" ")):
            out[name][bits] = out[name].get(bits, 0) + int(c)
    return {k: dict(sorted(v.items())) for k, v in out.items()}


def bind(circuit, values):
    if not circuit.parameters:
        return circuit
    return circuit.assign_parameters({p: float(values[p.vector.name][p.index]) for p in circuit.parameters})


def run_all():
    sim = AerSimulator(method="automatic")
    out = {}
    for sid, build in STAGES.items():
        qc = build()
        tqc = transpile(qc, backend=sim, optimization_level=OPTIMIZATION_LEVEL, seed_transpiler=SEED)
        tqc = bind(tqc, BINDINGS[sid])
        if not tqc.cregs:  # unmeasured: final-state probabilities
            probe = tqc.copy()
            probe.save_probabilities_dict()
            data = AerSimulator(method="automatic", seed_simulator=SEED).run(probe).result().data(0)["probabilities"]
            n = tqc.num_qubits
            out[sid] = {format(int(k, 16) if isinstance(k, str) else int(k), f"0{n}b"): float(v) for k, v in sorted(data.items())}
            continue
        counts = AerSimulator(method="automatic", seed_simulator=SEED).run(tqc, shots=SHOTS).result().get_counts(0)
        out[sid] = split_counts(counts, [c.name for c in qc.cregs])
    return out
'''


def _qiskit_parts(name: str, ir: IRDocument, run: dict[str, Any] | None) -> tuple[list[tuple[str, str]], list[str]]:
    """The Qiskit export as (markdown, code) cells, plus notes; the script joins the code."""
    stages, notes = _stages(ir, run)
    shots, seed, opt = _conditions(run, "aer_shots")
    cells: list[tuple[str, str]] = [
        (f"# {name}\n\nExported from Qaulium Studio · IR `{ir.content_hash}`" + (f" · results of run `{run['id']}`" if run else "") + "\n\n" + "\n\n".join(notes),
         "import json\n\nfrom qiskit import transpile\nfrom qiskit_aer import AerSimulator\n\n"
         f"SHOTS = {shots}\nSEED = {seed}\nOPTIMIZATION_LEVEL = {opt}\nSTAGES = {{}}\nBINDINGS = {{}}"),
    ]
    for stage, assembled, bindings in stages:
        sid = stage["id"]
        _, source = fragment_to_circuit(assembled.fragment, sorted(assembled.fragment.cregs))
        body = textwrap.indent(source.strip(), "    ")
        code = f"def build_{sid}():\n{body}\n    return qc\n\n\nSTAGES[{sid!r}] = build_{sid}\nBINDINGS[{sid!r}] = {json.dumps(bindings)}"
        cells.append((f"## Stage {sid}\n\nNodes: {', '.join(stage['nodes'])} · {stage['num_qubits']} qubits", code))
    cells.append(("## Run every circuit\n\nSame transpilation and seeds as the platform's `aer_shots` backend.", _QISKIT_RUNTIME.strip() + "\n\n\nprint(json.dumps(run_all(), sort_keys=True))"))
    return cells, notes


def export_qiskit(name: str, ir: IRDocument, run: dict[str, Any] | None) -> str:
    cells, notes = _qiskit_parts(name, ir, run)
    head = _header(name, ir, run, "qiskit, qiskit-aer", notes)
    code = "\n\n\n".join(c for _, c in cells)
    code = code.replace('\n\nprint(json.dumps(run_all(), sort_keys=True))', '\n\nif __name__ == "__main__":\n    print(json.dumps(run_all(), sort_keys=True))')
    return f"#!/usr/bin/env python3\n{head}\n\n{code}\n"


def export_notebook(name: str, ir: IRDocument, run: dict[str, Any] | None) -> str:
    cells: list[dict[str, Any]] = []
    for md, code in _qiskit_parts(name, ir, run)[0]:
        cells.append({"cell_type": "markdown", "metadata": {}, "source": md.splitlines(keepends=True)})
        cells.append({"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": code.splitlines(keepends=True)})
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
        "cells": [dict(c, id=f"cell-{i}") for i, c in enumerate(cells)],
    }
    return json.dumps(nb, indent=1) + "\n"


_PENNYLANE_RUNTIME = '''
def counts_from_samples(samples, measured, cregs):
    """Samples of the measured wires -> counts per classical register (Qiskit bit order)."""
    samples = np.asarray(samples, dtype=int)
    if samples.ndim == 1:
        samples = samples[:, None]
    out = {}
    for reg in sorted(cregs):
        bits = np.zeros((samples.shape[0], cregs[reg]), dtype=int)
        for j, (r, bit, _wire) in enumerate(measured):
            if r == reg:
                bits[:, bit] = samples[:, j]
        out[reg] = dict(sorted(Counter("".join(map(str, row[::-1])) for row in bits).items()))
    return out


def run_all():
    out = {}
    for sid, build in STAGES.items():
        circuit, measured, cregs, n = build()
        result = circuit(BINDINGS[sid])
        if measured:
            out[sid] = counts_from_samples(result, measured, cregs)
        else:
            out[sid] = {format(i, f"0{n}b"): float(p) for i, p in enumerate(result) if p > 1e-12}
    return out
'''


def export_pennylane(name: str, ir: IRDocument, run: dict[str, Any] | None) -> str:
    stages, notes = _stages(ir, run)
    shots, seed, _ = _conditions(run, "pennylane_default")
    parts = [
        f"#!/usr/bin/env python3\n{_header(name, ir, run, 'pennylane, numpy', notes)}",
        f"import json\nfrom collections import Counter\n\nimport numpy as np\n\nSHOTS = {shots}\nSEED = {seed}\nSTAGES = {{}}\nBINDINGS = {{}}",
    ]
    for stage, assembled, bindings in stages:
        sid = stage["id"]
        try:
            art = lower_assembled(sid, assembled, sdk="pennylane", options=CompileOptions(optimization_level=0, seed=seed))
        except ValueError as exc:
            raise ExportError(f"Stage {sid} cannot be written for PennyLane: {exc}") from exc
        source = art.python_source.strip()
        n = assembled.fragment.num_qubits
        source = source.replace(f'qml.device("default.qubit", wires={n})', f'qml.device("default.qubit", wires={n}, seed=SEED)')
        source = source.replace("@qml.qnode(dev, shots=1024)", "@qml.qnode(dev, shots=SHOTS)")
        program = art.native
        body = textwrap.indent(source, "    ")
        parts.append(
            f"def build_{sid}():\n{body}\n    return circuit, {program.measured!r}, {dict(program.cregs)!r}, {n}\n\n\n"
            f"STAGES[{sid!r}] = build_{sid}\nBINDINGS[{sid!r}] = {json.dumps(bindings)}"
        )
    parts.append(_PENNYLANE_RUNTIME.strip())
    parts.append('if __name__ == "__main__":\n    print(json.dumps(run_all(), sort_keys=True))')
    return "\n\n\n".join(parts) + "\n"


def export_qasm3(name: str, ir: IRDocument, run: dict[str, Any] | None) -> list[tuple[str, str]]:
    stages, notes = _stages(ir, run)
    files = []
    for stage, assembled, bindings in stages:
        qc, _ = fragment_to_circuit(assembled.fragment, sorted(assembled.fragment.cregs))
        if qc.parameters:
            qc = qc.assign_parameters({p: float(bindings[p.vector.name][p.index]) for p in qc.parameters})
        try:
            text = qasm3.dumps(qc)
        except Exception:  # gates OpenQASM 3 cannot express directly: decompose first
            text = qasm3.dumps(compile_circuit(qc, CompileOptions(optimization_level=0, basis_gates=["u", "cx", "measure", "reset"], seed=None)).circuit)
        head = [f"// {name} — stage {stage['id']} ({', '.join(stage['nodes'])}), exported from Qaulium Studio", f"// IR {ir.content_hash}", *(f"// {n}" for n in notes)]
        files.append((f"{_slug(name)}-{stage['id']}.qasm", "\n".join(head) + "\n" + text))
    return files


def export(name: str, ir: IRDocument, fmt: str, run: dict[str, Any] | None) -> list[dict[str, str]]:
    slug = _slug(name)
    if fmt == "qiskit":
        return [{"filename": f"{slug}_qiskit.py", "media_type": "text/x-python", "content": export_qiskit(name, ir, run)}]
    if fmt == "pennylane":
        return [{"filename": f"{slug}_pennylane.py", "media_type": "text/x-python", "content": export_pennylane(name, ir, run)}]
    if fmt == "notebook":
        return [{"filename": f"{slug}.ipynb", "media_type": "application/x-ipynb+json", "content": export_notebook(name, ir, run)}]
    if fmt == "qasm3":
        return [{"filename": f, "media_type": "text/plain", "content": c} for f, c in export_qasm3(name, ir, run)]
    raise ExportError(f"Unknown format {fmt!r}; choose one of {', '.join(FORMATS)}.")
