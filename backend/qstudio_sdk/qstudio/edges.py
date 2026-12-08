"""Edges by kind, for readability (``Graph.connect`` infers the kind when you omit it).

    g.connect(*edges.invoke(c2o.oracle, search.oracle, ctrl=1))
"""

from __future__ import annotations

from typing import Any

from .graph import Port

DATAFLOW, COMPOSE, INVOKE, MEASURE = "dataflow", "compose", "invoke", "measure"


def dataflow(source: Port, target: Port) -> tuple[Port, Port, str]:
    """A classical value from one stage to another (a boundary)."""
    return source, target, DATAFLOW


def compose(source: Port, target: Port) -> tuple[Port, Port, str]:
    """Qubits flow on: the next block acts on the same register, in the same circuit."""
    return source, target, COMPOSE


def invoke(source: Port, target: Port, **modifiers: Any) -> tuple[Any, ...]:
    """A block used as an operator in another's slot (an oracle, a unitary), with ctrl/inv/power/repeat."""
    return (source, target, INVOKE, {"modifiers": modifiers}) if modifiers else (source, target, INVOKE)


def measure(source: Port, target: Port) -> tuple[Port, Port, str]:
    """Qubits to classical results."""
    return source, target, MEASURE
