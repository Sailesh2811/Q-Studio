"""Validate/route: the diamond in the pipeline diagram.

For every stage, check each candidate target (in preference order) for qubit
fit, statevector needs, gate support and connectivity, and pick the first one
that fits. Stages whose circuits depend on upstream results (late-bound
oracles, trained parameters) can only be checked for size here; their gates are
checked again just before execution.
"""

from __future__ import annotations

from typing import Any

from qstudio_nodes.assemble import MissingInput, StageAssembler, flatten_gates, max_gate_width

from .types import Diagnostic, IRDocument, TargetSpec, ValidationReport


def _check_target(stage: dict[str, Any], target: TargetSpec, gates: dict[str, int] | None, width: int | None) -> tuple[list[str], list[str]]:
    """Return (blocking problems, non-blocking notes) for one stage/target pair."""
    problems: list[str] = []
    notes: list[str] = []
    if not target.available:
        problems.append(f"{target.name} is unavailable: {target.unavailable_reason or 'not configured'}")
        return problems, notes
    if stage["engine"] == "classical":
        return problems, notes
    if stage["engine"] == "hybrid":
        if target.kind == "qpu":
            notes.append(f"{target.name}: hybrid stage will submit one job per evaluation")
        return problems, notes
    n = int(stage["num_qubits"])
    if n > target.max_qubits:
        problems.append(f"needs {n} qubits but {target.name} has {target.max_qubits}")
    hints = stage.get("target_hints", {})
    if hints.get("dynamic") and not target.supports_mid_circuit_measure:
        problems.append(f"stage feeds mid-circuit measurements forward and {target.name} does not support dynamic circuits")
    if not hints.get("measured", True) and not target.supports_statevector:
        problems.append(f"stage has no measurement and {target.name} cannot return a statevector")
    if gates is not None and target.basis_gates is not None:
        foreign = sorted(set(gates) - set(target.basis_gates) - {"measure", "barrier"})
        if foreign:
            notes.append(f"{target.name}: gates {', '.join(foreign)} will be decomposed into its basis ({', '.join(target.basis_gates)})")
    if width is not None and width > 2 and target.coupling_map is not None:
        notes.append(f"{target.name}: {width}-qubit operations need routing on its coupling map; expect extra SWAPs")
    return problems, notes


def validate_ir(ir: IRDocument, targets: list[TargetSpec]) -> ValidationReport:
    report = ValidationReport(ok=True)
    assembler = StageAssembler(ir.data)
    for stage in ir.stages:
        gates: dict[str, int] | None = None
        width: int | None = None
        if stage["engine"] == "quantum":
            try:
                frag = assembler.assemble(stage).fragment
                gates, width = flatten_gates(frag), max_gate_width(frag)
            except MissingInput:
                report.warnings.append(
                    Diagnostic("late_bound", f"Stage {stage['id']} depends on upstream results; its gates are checked at run time.", node=stage["nodes"][0], severity="info")
                )
            except Exception as exc:  # node expansion failed: report, don't crash validation
                report.errors.append(Diagnostic("expand_failed", f"Stage {stage['id']}: {exc}", node=stage["nodes"][0]))
                continue
        reasons: list[str] = []
        missing: list[tuple[str, str]] = []
        for target in targets:
            if not target.available and target.missing_secrets:
                missing.extend((target.name, name) for name in target.missing_secrets)
            problems, notes = _check_target(stage, target, gates, width)
            if not problems:
                report.routes[stage["id"]] = target.name
                report.warnings.extend(Diagnostic("routing_note", n, node=stage["nodes"][0], severity="warning") for n in notes)
                break
            reasons.extend(problems)
        else:
            if missing and len({b for b, _ in missing}) == len(targets):
                # Every target only lacks a secret: say which, and offer to add it.
                backend, name = missing[0]
                report.errors.append(
                    Diagnostic(
                        "missing_secret",
                        f"Stage {stage['id']} runs on {backend}, which needs the secret {name}. Add it in Secrets (it is never shown again after saving).",
                        node=stage["nodes"][0],
                        fix={"action": "add_secret", "name": name, "backend": backend},
                    )
                )
                continue
            report.errors.append(
                Diagnostic("no_target", f"Stage {stage['id']} fits no target: " + "; ".join(reasons or ["no targets given"]) + ".", node=stage["nodes"][0])
            )
    report.ok = not report.errors
    return report
