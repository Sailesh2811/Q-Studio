"""Qaulium Studio from Python.

    from qstudio import Graph, Grover, VQC, CircuitBlock, Scenario, edges

Build graphs in code (everything the canvas can do), save them as
``.qgraph.yaml`` for review in Git, and validate, build, run and verify them
on this machine. ``qstudio sync`` keeps a file and an open canvas in step.
"""

from typing import Any

from . import edges, qgraph
from .graph import Edge, Graph, Node, Port, load_doc
from .nodes import *  # noqa: F403  (one class per node type)
from .nodes import CLASSES, by_type
from .scenario import Scenario, SimulationResult, Validation


def sweep_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    """A sweep's points as long-format rows: point, each parameter, output, outcome, count, probability."""
    from qstudio_exec.sweep import rows

    return rows(result)


__all__ = ["CLASSES", "Edge", "Graph", "Node", "Port", "Scenario", "SimulationResult", "Validation", "by_type", "edges", "load_doc", "qgraph", "sweep_rows", *(c.__name__ for c in CLASSES.values())]
