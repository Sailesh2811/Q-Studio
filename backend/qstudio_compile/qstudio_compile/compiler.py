"""Entry point: IR stage (+ upstream values) -> Artifact for a chosen SDK."""

from __future__ import annotations

from typing import Any

from qstudio_nodes import Registry
from qstudio_nodes.assemble import AssembledStage, InputKey, StageAssembler

from .base import Artifact, CompileOptions, get_adapter


def compile_stage(
    ir: dict[str, Any],
    stage: dict[str, Any],
    *,
    sdk: str = "qiskit",
    values: dict[InputKey, Any] | None = None,
    options: CompileOptions | None = None,
    registry: Registry | None = None,
) -> Artifact:
    if stage["engine"] != "quantum":
        raise ValueError(f"stage {stage['id']} is {stage['engine']}; only quantum stages compile to circuits")
    assembled = StageAssembler(ir, registry).assemble(stage, values)
    return lower_assembled(stage["id"], assembled, sdk=sdk, options=options)


def lower_assembled(stage_id: str, assembled: AssembledStage, *, sdk: str = "qiskit", options: CompileOptions | None = None) -> Artifact:
    problems = assembled.fragment.validate()
    if problems:
        raise ValueError(f"stage {stage_id}: " + "; ".join(problems))
    return get_adapter(sdk).lower(stage_id, assembled, options or CompileOptions())
