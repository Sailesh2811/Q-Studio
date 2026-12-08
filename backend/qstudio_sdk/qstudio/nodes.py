"""One class per node type, generated from the platform's node manifests.

``Grover(n=3, marked=["101"])``, ``VQC(n=4)``, ``CircuitBlock(num_qubits=2,
ops=[…])``, … Each class knows its ports (``Grover.ports``), so
``grover.out`` and ``grover["in"]`` name them; parameters are validated by
the Build Factory when the graph is built, run or validated.
"""

from __future__ import annotations

from typing import Any

from qstudio_nodes import default_registry

from .graph import Node

#: Words written in capitals in class names.
_ACRONYMS = {"vqc", "vqe", "qaoa", "qft", "iqft", "qpe"}


def class_name(node_type: str) -> str:
    return "".join(p.upper() if p in _ACRONYMS else p.capitalize() for p in node_type.split("_"))


def _make(manifest: Any) -> type[Node]:
    ports = tuple(dict.fromkeys(p.name for p in (*manifest.inputs, *manifest.outputs)))
    doc = f"{manifest.label}: {manifest.description}"
    return type(class_name(manifest.id), (Node,), {"type": manifest.id, "ports": ports, "__doc__": doc, "__module__": __name__})


CLASSES: dict[str, type[Node]] = {m.id: _make(m) for m in default_registry().manifests()}
globals().update({cls.__name__: cls for cls in CLASSES.values()})


def by_type(node_type: str) -> type[Node]:
    try:
        return CLASSES[node_type]
    except KeyError:
        raise ValueError(f"unknown node type {node_type!r}; known: {', '.join(sorted(CLASSES))}") from None


__all__ = ["CLASSES", "by_type", "class_name", *(cls.__name__ for cls in CLASSES.values())]
